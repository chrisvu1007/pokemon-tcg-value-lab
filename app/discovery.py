"""Durable event discovery. The writer lock serializes window creation and resume."""

from datetime import UTC, datetime, timedelta
from functools import partial

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert

from app.ingest import Run, last_completed_cutoff
from app.models import EventWindow, EventWork, IngestJob, Tournament
from app.providers import limitless
from app.storage import store_event


def _window(run: Run, full: bool) -> EventWindow:
    with run.sessions.begin() as session:
        window = session.scalar(
            select(EventWindow).where(
                EventWindow.format == run.format, EventWindow.completed_at.is_(None)
            )
        )
        if window is None:
            start = run.cutoff - timedelta(days=run.config.ingest_days)
            previous = last_completed_cutoff(session, run.format)
            if previous and not full:
                # Catch up after an outage even when the last cutoff predates
                # the normal lookback. Keep the per-run page and event caps.
                start = min(
                    previous, max(start, previous - timedelta(days=run.config.overlap_days))
                )
            window = EventWindow(
                format=run.format,
                start_at=start,
                cutoff=run.cutoff,
                min_players=run.config.min_event_players,
            )
            session.add(window)
            session.flush()
        session.expunge(window)
        return window


def _discover(run, window, http, page_limit):
    # Re-read a page on resume to catch shifting offsets. Deduplicate by stable ID,
    # including completed items. With a one-page cap, continue from the saved cursor.
    page = window.next_page
    overlap = page > 1 and page_limit > 1
    if overlap:
        page -= 1
    for _ in range(page_limit):
        items, short = limitless.listing_page(http, run.format, page)
        keys = [item.id for item in items]
        if overlap and window.anchor and not set(keys).intersection(window.anchor):
            # Lost the boundary. Start a fresh pass without losing already queued work.
            with run.sessions.begin() as session:
                saved = session.get(EventWindow, window.id)
                saved.next_page, saved.anchor = 1, []
            run.track("discovery_rescans")
            return
        if not overlap and not short and keys == window.anchor:
            run.track("repeated_pages")
            return
        overlap = False
        rows = [
            dict(window_id=window.id, source_id=i.id, starts_at=i.starts_at, players=i.players)
            for i in items
            if window.start_at <= i.starts_at < window.cutoff and i.players >= window.min_players
        ]
        # Limitless lists newest first. Do not assume a single old outlier ends the window.
        exhausted = short or (bool(items) and all(i.starts_at < window.start_at for i in items))
        with run.sessions.begin() as session:
            if rows:
                session.execute(insert(EventWork).values(rows).on_conflict_do_nothing())
            saved = session.get(EventWindow, window.id)
            saved.next_page, saved.anchor, saved.exhausted = page + 1, keys, exhausted
        window.anchor = keys
        run.progress(page=page)
        if exhausted:
            return
        page += 1


def _import(run, window, http, item, *, recent=False):
    event, standings, quarantined, reason, _ = limitless.inspect_event(
        http, item, run.format, run.cutoff if recent else window.cutoff, window.min_players
    )
    with run.sessions.begin() as session:
        if event is not None:
            counts = store_event(session, event, standings, datetime.now(UTC), quarantined)
        else:
            counts = {"skipped_events": 1, f"excluded_{reason}": 1}
        # A crash before the job wrapper finishes must not spend the next run's cap twice.
        if not recent:
            session.get(EventWork, (window.id, item.id)).done = True
    if recent:
        run.track("recent_events" if event is not None else "recent_skipped")
    run.counters.update(counts)


def _recent(run, window, http):
    """Sample newer events without changing the fixed backfill boundary or progress."""
    items, _ = limitless.listing_page(http, run.format, 1)
    mature = run.cutoff - limitless.INFERENCE_AGE
    candidates = [
        item
        for item in items
        if window.cutoff <= item.starts_at <= mature and item.players >= window.min_players
    ]
    if not candidates:
        return
    with run.sessions() as session:
        retries = dict(
            session.execute(
                select(IngestJob.object_key, IngestJob.next_retry_at).where(
                    IngestJob.source == "limitless",
                    IngestJob.stage == "tournaments",
                    IngestJob.object_key.in_([item.id for item in candidates]),
                    IngestJob.next_retry_at.is_not(None),
                )
            ).all()
        )
        stored = set(
            session.scalars(
                select(Tournament.source_id).where(
                    Tournament.source == limitless.SOURCE,
                    Tournament.source_id.in_([item.id for item in candidates]),
                )
            )
        )
    newest = sorted(candidates, key=lambda item: (item.starts_at, item.id), reverse=True)
    for item in sorted(
        newest, key=lambda item: retries.get(item.id, datetime.min.replace(tzinfo=UTC))
    ):
        if item.id in stored:
            continue
        if item.id in retries and retries[item.id] > datetime.now(UTC):
            run.track("deferred_jobs")
            continue
        if http.stopped or run.counters["recent_attempts"] >= run.config.recent_tournaments:
            break
        run.track("recent_attempts")
        run.job(
            "limitless",
            "tournaments",
            item.id,
            partial(_import, run, window, http, item, recent=True),
            checkpoint={
                "format": run.format,
                "recent": True,
                "starts_at": item.starts_at.isoformat(),
            },
        )


def _summarize(run, window):
    with run.sessions.begin() as session:
        saved = session.get(EventWindow, window.id)
        total, pending = session.execute(
            select(func.count(), func.count().filter(EventWork.done.is_(False))).where(
                EventWork.window_id == window.id
            )
        ).one()
        complete = saved.exhausted and pending == 0
        if complete:
            saved.completed_at = datetime.now(UTC)
            saved.completed_run_id = run.id
        run.counters.update(
            dict(
                events_discovered=total,
                events_remaining=pending,
                discovery_complete=int(saved.exhausted),
                window_incomplete=int(not complete),
            )
        )


def tournaments(run: Run, full: bool) -> None:
    config = run.config
    window = _window(run, full)
    run.progress(
        window_id=window.id,
        window_start=window.start_at.isoformat(),
        window_end=window.cutoff.isoformat(),
        min_players=window.min_players,
    )
    budget = config.max_pages + 2 * config.max_tournaments + 8
    try:
        with limitless.client(
            config, budget=budget, record=run.track, **run.rate_guard("limitless")
        ) as http:
            sample = bool(
                config.recent_tournaments and window.cutoff <= run.cutoff - limitless.INFERENCE_AGE
            )
            if not window.exhausted:
                _discover(run, window, http, config.max_pages - int(sample))
            if sample and not http.stopped:
                _recent(run, window, http)
            with run.sessions() as session:
                work = session.execute(
                    select(
                        EventWork.source_id,
                        EventWork.starts_at,
                        EventWork.players,
                        IngestJob.next_retry_at,
                    )
                    .outerjoin(
                        IngestJob,
                        and_(
                            IngestJob.source == "limitless",
                            IngestJob.stage == "tournaments",
                            IngestJob.object_key == EventWork.source_id,
                        ),
                    )
                    .where(EventWork.window_id == window.id, EventWork.done.is_(False))
                    # Drain untried work first, then rotate failures by oldest retry.
                    .order_by(
                        IngestJob.next_retry_at.asc().nulls_first(),
                        EventWork.starts_at.desc(),
                        EventWork.source_id,
                    )
                ).all()
            for row in work:
                if (
                    run.counters["events"] >= config.max_tournaments
                    or (
                        config.recent_tournaments
                        and run.counters["event_attempts"] + run.counters["recent_attempts"]
                        >= config.max_tournaments
                    )
                    or http.stopped
                    or http.calls >= budget
                ):
                    break
                if row.next_retry_at and row.next_retry_at > datetime.now(UTC):
                    run.track("deferred_jobs")
                    continue
                run.track("event_attempts")
                item = limitless.Listing(row.source_id, row.starts_at, row.players)
                run.job(
                    "limitless",
                    "tournaments",
                    item.id,
                    partial(_import, run, window, http, item),
                    checkpoint={
                        "format": run.format,
                        "window_id": window.id,
                        "starts_at": item.starts_at.isoformat(),
                        "players": item.players,
                    },
                )
    finally:
        _summarize(run, window)
