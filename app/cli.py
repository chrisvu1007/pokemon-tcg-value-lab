import argparse
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import analytics as q
from app.config import Settings
from app.db import DatasetError, RefreshLocked, engine_for, verify_dataset
from app.domain import utc_timestamp
from app.exports import RANK_COLUMNS, ranking_records, safe_cell
from app.ingest import run_ingest


def _filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", choices=("STANDARD", "EXPANDED"), default="STANDARD")
    parser.add_argument("--start", help="Inclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--end", help="Exclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--min-event-players", type=int)
    parser.add_argument("--archetype")
    parser.add_argument("--min-support", type=int)
    parser.add_argument("--include-basic-energy", action="store_true")
    parser.add_argument("--price-as-of", help="ISO timestamp with a UTC offset")


def _ingestion_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", choices=("STANDARD", "EXPANDED"), default="STANDARD")
    parser.add_argument("--days", type=int)
    parser.add_argument("--max-tournaments", type=int)
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--min-event-players", type=int)
    parser.add_argument("--max-calls", "--max-price-calls", dest="max_price_calls", type=int)
    parser.add_argument(
        "--full",
        action="store_true",
        help="Start from the configured window instead of the overlap",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Report the plan without network or database writes"
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tcg", description="Pokémon TCG value analytics")
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser(
        "preflight", help="Inspect one public tournament and up to 12 catalog references"
    )
    probe.add_argument("--mode", choices=("live",), default="live")
    probe.add_argument("--format", choices=("STANDARD", "EXPANDED"), default="STANDARD")
    seed = commands.add_parser("seed", help="Load the deterministic synthetic dataset")
    seed.add_argument("--mode", choices=("fixture",), default="fixture")
    _ingestion_args(seed)
    stages = commands.add_parser("ingest", help="Run one ingestion stage")
    stages.add_argument("stage", choices=("tournaments", "catalog", "prices"))
    _ingestion_args(stages)
    refresh = commands.add_parser("refresh", help="Run the scheduled ingestion pipeline")
    _ingestion_args(refresh)
    resolve = commands.add_parser(
        "resolve", help="Reapply reviewed mappings or export unresolved rows"
    )
    actions = resolve.add_subparsers(dest="resolve_action", required=True)
    _ingestion_args(actions.add_parser("cards"))
    unresolved = actions.add_parser("export-unmatched")
    unresolved.add_argument("--output", type=Path, required=True)
    quality = commands.add_parser("quality", help="Summarize cohort quality and refresh status")
    _filters(quality)
    status = commands.add_parser("status", help="Verify the stored dataset and latest run")
    _filters(status)
    status.add_argument("--expect-db", required=True)
    status.add_argument("--expect-mode", choices=("fixture", "live"), required=True)
    status.add_argument("--run-id", type=int, required=True)
    status.add_argument("--min-decks", type=int, default=0)
    status.add_argument("--min-priced", type=int, default=0)
    status.add_argument(
        "--check-days",
        type=int,
        choices=range(1, 367),
        metavar="1-366",
        help="Report completed UTC days without a successful refresh and return 2 for gaps",
    )
    status.add_argument("--since", help="Minimum attempt start time, ISO timestamp with offset")

    export = commands.add_parser("export", help="Export a filtered analytics result as CSV")
    export.add_argument("dataset", choices=("rankings", "unpriced"))
    export.add_argument("--output", type=Path, required=True)
    export.add_argument(
        "--limit", type=int, choices=range(1, 10001), metavar="1-10000", default=10000
    )
    _filters(export)
    return parser


def _configured(args: argparse.Namespace) -> Settings:
    keys = {
        "days": "ingest_days",
        "max_tournaments": "max_tournaments",
        "max_pages": "max_pages",
        "max_price_calls": "max_price_calls",
        "min_event_players": "min_event_players",
    }
    overrides = {
        key: getattr(args, arg) for arg, key in keys.items() if getattr(args, arg, None) is not None
    }
    return Settings(**overrides)


def _write_csv(path: Path, records: list[dict], columns: tuple[str, ...]) -> None:
    import pandas as pd

    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame.from_records(records, columns=columns).to_csv(path, index=False, encoding="utf-8")
    print(json.dumps({"path": str(path), "rows": len(records)}))


def _query_filters(config: Settings, args: argparse.Namespace) -> q.Filters:
    return q.Filters.from_settings(
        config,
        format=args.format,
        start=args.start,
        end=args.end,
        archetype=args.archetype,
        min_event_players=args.min_event_players,
        min_support=args.min_support,
        include_basic_energy=args.include_basic_energy,
        price_as_of=args.price_as_of,
    )


def daily_check(session: Session, config: Settings, fmt: str, days: int) -> dict:
    """Inspect completed UTC days independently of dashboard cohort filters."""
    today = (
        config.analytics_now().date() if config.data_mode == "live" else datetime.now(UTC).date()
    )
    start = today - timedelta(days=days)
    params = {
        "mode": config.data_mode,
        "format": fmt,
        "start": start,
        "end": today,
        "provider": config.provider,
    }
    # A bounded job can run exactly on time and still have an open backfill.
    # Group starts and successful finishes independently for midnight crossings.
    activity = session.execute(
        text("""
        SELECT DISTINCT (started_at AT TIME ZONE 'UTC')::date AS attempted,
            CASE WHEN status='succeeded' THEN (finished_at AT TIME ZONE 'UTC')::date END AS completed
        FROM ingest_runs
        WHERE mode=:mode AND checkpoint->>'format'=:format AND operation='refresh'
          AND started_at < CAST(:end AS date) AT TIME ZONE 'UTC'
          AND (started_at >= CAST(:start AS date) AT TIME ZONE 'UTC'
               OR finished_at >= CAST(:start AS date) AT TIME ZONE 'UTC')
    """),
        params,
    )
    attempted, successful = set(), set()
    for began, ended in activity:
        if start <= began < today:
            attempted.add(began)
        if ended is not None and start <= ended < today:
            successful.add(ended)
    # Provider observations are shared across formats. Imported points cannot
    # establish when this installation collected snapshots.
    snapshots = None
    if config.data_mode == "live" and config.provider != "none":
        snapshots = list(
            session.scalars(
                text("""
            SELECT DISTINCT snapshot_day FROM price_observations
            WHERE provider=:provider AND origin='snapshot'
              AND snapshot_day >= :start AND snapshot_day < :end
            ORDER BY snapshot_day
        """),
                params,
            )
        )
    expected = [start + timedelta(days=i) for i in range(days)]
    return dict(
        start=start,
        end_exclusive=today,
        attempted_refresh_days=sorted(attempted),
        missing_attempt_days=[day for day in expected if day not in attempted],
        successful_refresh_days=sorted(successful),
        missing_refresh_days=[day for day in expected if day not in successful],
        snapshot_provider=config.provider if snapshots is not None else None,
        snapshot_days=snapshots,
    )


def _read_command(session: Session, config: Settings, args: argparse.Namespace) -> int:
    verify_dataset(session, config.data_mode)
    if args.command == "resolve":
        records = q.rows(
            session,
            """
            SELECT r.source, r.raw_name, r.raw_set, r.raw_number, r.category, r.status, r.reason,
                   COUNT(DISTINCT di.deck_id) AS decks, SUM(di.quantity) AS copies
            FROM source_card_refs r JOIN deck_items di ON di.source_ref_id = r.id
            WHERE r.identity_id IS NULL GROUP BY r.id ORDER BY copies DESC, r.id
        """,
            {},
        )
        _write_csv(
            args.output,
            [{k: safe_cell(v) for k, v in row.items()} for row in records],
            (
                "source",
                "raw_name",
                "raw_set",
                "raw_number",
                "category",
                "status",
                "reason",
                "decks",
                "copies",
            ),
        )
        return 0
    filters = _query_filters(config, args)
    cohort = q.cohort_summary(session, filters)
    if args.command == "status":
        actual = session.execute(
            text("SELECT current_database(), mode FROM dataset WHERE id=1")
        ).first()
        quality = q.quality(session, filters, include_examples=False)
        latest = quality["last_run"]
        if (
            not actual
            or actual[0] != args.expect_db
            or actual[1] != args.expect_mode
            or not latest
            or latest["id"] != args.run_id
        ):
            raise ValueError("Unexpected database, dataset mode, or latest run ID")
        daily = (
            daily_check(session, config, filters.format, args.check_days)
            if args.check_days
            else None
        )
        print(
            json.dumps(
                dict(
                    database=actual[0],
                    data_mode=actual[1],
                    format=filters.format,
                    start=filters.start,
                    end=filters.end,
                    cohort=cohort,
                    last_run=latest,
                    daily_check=daily,
                    last_completed_window=quality["last_completed_window"],
                    last_price_run=quality["last_price_run"],
                    pending_window=quality["pending_window"],
                    last_successful_refresh=quality["last_successful_refresh"],
                ),
                default=str,
            )
        )
        if args.since:
            since = utc_timestamp(args.since)
            if not since or latest["started_at"] < since:
                raise ValueError("Invalid timestamp or latest run predates --since")
        if cohort["valid_decks"] < args.min_decks or cohort["priced_identities"] < args.min_priced:
            raise ValueError("Cohort below the requested coverage threshold")
        if latest["status"] == "succeeded" and daily and daily["missing_refresh_days"]:
            return 2
        return {"succeeded": 0, "partial": 2, "running": 2}.get(latest["status"], 1)
    if args.command == "quality":
        print(
            json.dumps(
                {
                    "data_mode": config.data_mode,
                    "filters": filters.model_dump(mode="json"),
                    "cohort": cohort,
                    **q.quality(session, filters),
                },
                default=str,
                indent=2,
            )
        )
        return 0
    if args.dataset == "unpriced":
        records, _ = q.page(
            session,
            f"SELECT * FROM ({q.CARDS_SQL}) cards WHERE decks_with_card > 0",
            {
                **filters.sql_params(),
                "name": None,
                "set_code": None,
                "category": None,
                "unpriced": True,
            },
            "decks_with_card DESC, id",
            args.limit,
            0,
        )
        columns = (
            "data_mode",
            "start",
            "end",
            "format",
            "price_as_of",
            "price_provider",
            "id",
            "display_name",
            "category",
            "decks_with_card",
            "price_status",
        )
        scope = {**filters.model_dump(mode="json"), "data_mode": config.data_mode}
        _write_csv(
            args.output,
            [
                {key: safe_cell(({**scope, **record}).get(key)) for key in columns}
                for record in records
            ],
            columns,
        )
        return 0
    records, _ = q.page(
        session, q.RANKING_SQL, filters.sql_params(), q.RANK_ORDER["value"], args.limit, 0
    )
    _write_csv(
        args.output,
        ranking_records(records, config.data_mode, filters, cohort["valid_decks"]),
        RANK_COLUMNS,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = _configured(args)
        logging.basicConfig(level=config.log_level, format="%(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)
        if args.command == "preflight":
            from app.preflight import run_preflight

            report = run_preflight(config, args.format)
            print(json.dumps(report, default=str, indent=2, ensure_ascii=False))
            return 0 if report["tournament"]["checked"] else 2
        operation = {
            "seed": "seed",
            "refresh": "refresh",
            "ingest": getattr(args, "stage", None),
            "resolve": "resolve" if getattr(args, "resolve_action", None) == "cards" else None,
        }.get(args.command)
        if operation == "seed" and config.data_mode != "fixture":
            raise ValueError("seed requires DATA_MODE=fixture and a separate database")
        if operation and args.dry_run:
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "operation": operation,
                        "mode": config.data_mode,
                        "app_env": config.app_env,
                        "catalog_max_calls": config.catalog_max_calls,
                        "format": args.format,
                        "full": args.full,
                        "days": config.ingest_days,
                        "max_pages": config.max_pages,
                        "max_tournaments": config.max_tournaments,
                        "recent_tournaments": config.recent_tournaments,
                        "price_provider": config.provider,
                        "price_collect_daily": config.price_collect_daily,
                        "max_price_calls": config.max_price_calls,
                    },
                    indent=2,
                )
            )
            return 0
        engine = engine_for(config)
        try:
            if operation:
                result = run_ingest(engine, config, operation, args.format, full=args.full)
                print(json.dumps(result, default=str))
                return {"succeeded": 0, "partial": 2, "failed": 1}[result["status"]]
            with Session(engine) as session:
                session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                return _read_command(session, config, args)
        finally:
            engine.dispose()
    except ValidationError as exc:
        logging.error(
            "Invalid configuration or filters: %s",
            [
                {"field": ".".join(map(str, item["loc"])), "message": item["msg"]}
                for item in exc.errors(include_input=False, include_context=False)
            ],
        )
    except (DatasetError, RefreshLocked, ValueError) as exc:
        logging.error("%s", exc)
    except (SQLAlchemyError, OSError) as exc:
        logging.error("Operation failed: %s", type(exc).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
