import json
import logging
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from time import perf_counter

from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import sessionmaker

from app import fixtures
from app.analytics import collection_totals
from app.config import Format, Settings
from app.db import refresh_lock, verify_dataset
from app.models import Dataset, EventWindow, IngestJob, IngestRun
from app.resolver import Rules, regroup_cached, resolve_refs, store_card
from app.storage import fixture_printing_ids, store_event, store_prices

LOG = logging.getLogger("tcg.ingest")


class IngestIssue(RuntimeError):
    """A safe, operator-facing ingestion error code."""


class Run:
    def __init__(self, engine: Engine, config: Settings, operation: str, fmt: Format) -> None:
        self.sessions = sessionmaker(engine)
        self.config = config
        self.operation = operation
        self.format = fmt
        self.cutoff = config.analytics_now()
        self.stage = "initialize"
        self.cursor: dict = {}
        self.counters: Counter[str] = Counter()
        self.errors: list[dict[str, str]] = []
        self.successful_stages = 0
        self.start_time = perf_counter()
        with self.sessions.begin() as session:
            verify_dataset(session, config.data_mode)
            session.execute(
                insert(Dataset).values(id=1, mode=config.data_mode).on_conflict_do_nothing()
            )
            session.execute(
                update(IngestRun)
                .where(IngestRun.status == "running")
                .values(
                    status="interrupted",
                    finished_at=datetime.now(UTC),
                )
            )
            run = IngestRun(
                mode=config.data_mode,
                operation=operation,
                started_at=datetime.now(UTC),
                cutoff=self.cutoff,
                stage=self.stage,
                status="running",
                checkpoint={"format": fmt},
                counters={},
                errors=[],
            )
            session.add(run)
            session.flush()
            self.id = run.id

    def progress(self, **cursor: object) -> None:
        self.cursor.update(cursor)
        with self.sessions.begin() as session:
            session.execute(
                update(IngestRun)
                .where(IngestRun.id == self.id)
                .values(
                    stage=self.stage,
                    checkpoint={"format": self.format, **self.cursor},
                    counters=dict(self.counters),
                    errors=self.errors,
                )
            )

    def rate_guard(self, source: str) -> dict:
        """Share long provider cooldowns across stages and process restarts."""
        key = (source, "cooldown", "provider")
        with self.sessions() as session:
            row = session.get(IngestJob, key)
            if row and row.next_retry_at > datetime.now(UTC):
                raise IngestIssue(f"{source}:cooldown_active")

        def defer(seconds: float) -> None:
            until = datetime.now(UTC) + timedelta(seconds=min(seconds, 86400 * 365))
            with self.sessions.begin() as session:
                previous = session.get(IngestJob, key)
                if previous and previous.next_retry_at >= until:
                    return
                session.merge(
                    IngestJob(
                        source=source,
                        stage="cooldown",
                        object_key="provider",
                        attempts=0,
                        status="deferred",
                        checkpoint={},
                        next_retry_at=until,
                    )
                )

        return {"defer": defer}

    def track(self, counter: str) -> None:
        self.counters[counter] += 1

    def issue(self, exc: Exception) -> str:
        self.track("errors")
        code = str(exc) if isinstance(exc, IngestIssue) else type(exc).__name__
        error = {"stage": self.stage, "code": code}
        if len(self.errors) < 40:
            self.errors.append(error)
        LOG.warning("%s", json.dumps({"run_id": self.id, **error}))
        return code

    def execute(self, stage: str, work: Callable[[], None]) -> None:
        self.stage = stage
        self.progress()
        start = perf_counter()
        try:
            work()
            self.successful_stages += 1
        except Exception as exc:
            self.issue(exc)
        self.progress()
        LOG.info(
            "%s",
            json.dumps(
                {
                    "run_id": self.id,
                    "stage": stage,
                    "duration_s": round(perf_counter() - start, 3),
                    "counters": dict(self.counters),
                }
            ),
        )

    def job(
        self,
        source: str,
        stage: str,
        key: str,
        work: Callable[[], None],
        *,
        checkpoint: dict | None = None,
        cache_days: int = 0,
    ) -> bool:
        now = datetime.now(UTC)
        identity = (source, stage, key)
        with self.sessions.begin() as session:
            row = session.get(IngestJob, identity)
            if row and row.next_retry_at and row.next_retry_at > now:
                self.track("deferred_jobs")
                return False
            if (
                cache_days
                and row
                and row.status == "succeeded"
                and row.last_success_at
                and row.last_success_at >= now - timedelta(days=cache_days)
            ):
                self.track("cache_hits")
                return True
            if row is None:
                row = IngestJob(
                    source=source, stage=stage, object_key=key, attempts=0, checkpoint={}
                )
                session.add(row)
            row.attempts += 1
            row.status = "running"
            row.checkpoint = checkpoint or {}
        try:
            work()
        except Exception as exc:
            code = self.issue(exc)
            with self.sessions.begin() as session:
                row = session.get(IngestJob, identity)
                row.status = "failed"
                row.last_error = code
                row.next_retry_at = datetime.now(UTC) + timedelta(
                    minutes=min(2 ** min(row.attempts, 6), 60)
                )
            self.progress(object_key=key)
            return False
        with self.sessions.begin() as session:
            row = session.get(IngestJob, identity)
            row.status = "succeeded"
            row.last_success_at = datetime.now(UTC)
            row.last_error = None
            row.next_retry_at = None
        self.progress(object_key=key)
        return True

    def finish(self) -> dict:
        status = "succeeded"
        if self.counters["errors"] and (
            not self.successful_stages
            or (
                self.operation == "prices"
                and not self.counters["price_newly_priced"]
                and not self.counters["price_missing"]
            )
        ):
            status = "failed"
        elif any(
            self.counters[k]
            for k in (
                "errors",
                "deferred_jobs",
                "window_incomplete",
                "catalog_incomplete",
                "price_remaining",
                "price_failed_deferred",
            )
        ):
            status = "partial"
        with self.sessions.begin() as session:
            # The writer lock still covers the snapshot. Commit it with the terminal
            # status so a later mapping change never rewrites a previous measurement.
            if status != "failed" and self.operation != "prices":
                self.cursor["coverage"] = collection_totals(session, self.format)
            session.execute(
                update(IngestRun)
                .where(IngestRun.id == self.id)
                .values(
                    checkpoint={"format": self.format, **self.cursor},
                    finished_at=datetime.now(UTC),
                    status=status,
                )
            )
        return {
            "run_id": self.id,
            "status": status,
            "data_mode": self.config.data_mode,
            "operation": self.operation,
            "cutoff": self.cutoff,
            "counts": dict(self.counters),
            "checkpoint": {"format": self.format, **self.cursor},
            "errors": self.errors,
            "duration_seconds": round(perf_counter() - self.start_time, 3),
        }


def resolve_cached(run: Run, rules: Rules) -> None:
    with run.sessions.begin() as session:
        regroup_cached(session, rules)
        run.counters.update(resolve_refs(session, rules))


def _fixture_tournaments(run: Run) -> None:
    for event, standings in fixtures.tournaments():
        if event.format != run.format:
            continue
        with run.sessions.begin() as session:
            run.counters.update(store_event(session, event, standings, run.cutoff))
        run.progress(object_key=event.source_id)


def _fixture_catalog(run: Run, rules: Rules) -> None:
    with run.sessions.begin() as session:
        for card in fixtures.catalog():
            store_card(session, rules, card)
            run.track("catalog_printings")


def _fixture_prices(run: Run) -> None:
    if run.config.provider == "none":
        return
    with run.sessions.begin() as session:
        ids = fixture_printing_ids(session)
        rows = [(ids[key], price) for key, price in fixtures.prices() if key in ids]
        run.counters["inserted_prices"] += store_prices(session, rows)


def run_ingest(
    engine: Engine,
    config: Settings,
    operation: str = "refresh",
    fmt: Format = "STANDARD",
    *,
    full: bool = False,
) -> dict:
    rules = Rules.load(config.config_dir)
    with refresh_lock(engine):
        run = Run(engine, config, operation, fmt)
        if config.data_mode == "live":
            from app.live import run_live

            run_live(run, rules, full=full)
        else:
            if operation in {"seed", "refresh", "tournaments"}:
                run.execute("tournaments", lambda: _fixture_tournaments(run))
            if operation in {"seed", "refresh", "catalog"}:
                run.execute("catalog", lambda: _fixture_catalog(run, rules))
            if operation in {"seed", "refresh", "catalog", "resolve"}:
                run.execute("resolve", lambda: resolve_cached(run, rules))
            if operation in {"seed", "refresh", "prices"}:
                run.execute("prices", lambda: _fixture_prices(run))
        return run.finish()


def last_completed_cutoff(session, fmt: Format) -> datetime | None:
    # Legacy successful runs may have silently hit their cap.
    return session.scalar(
        select(EventWindow.cutoff)
        .where(EventWindow.format == fmt, EventWindow.completed_at.is_not(None))
        .order_by(EventWindow.cutoff.desc())
        .limit(1)
    )
