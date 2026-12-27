"""A shared printing queue for both direct and batched market observations."""

from datetime import UTC, datetime, timedelta
from math import ceil

from sqlalchemy import text

from app.analytics import COHORT_PRICING, Filters
from app.db import refresh_lock
from app.ingest import IngestIssue, Run
from app.models import PriceAttempt
from app.providers import justtcg, tcgdex
from app.storage import store_prices

DEMAND = """
WITH used AS (
    SELECT r.identity_id, SUM(di.quantity) AS copies, MIN(t.starts_at) AS first_use
    FROM deck_items di JOIN decks d ON d.id = di.deck_id
    JOIN entries e ON e.id = d.entry_id JOIN tournaments t ON t.id = e.tournament_id
    JOIN source_card_refs r ON r.id = di.source_ref_id
    WHERE e.eligible AND t.format = :format GROUP BY r.identity_id
), latest AS (
    SELECT DISTINCT ON (printing_id, variant, condition, price_type)
        printing_id, observed_at, provider_as_of
    FROM price_observations
    WHERE provider = :provider AND currency = 'USD' AND variant IN ('normal','holo')
      AND observed_at <= :now AND price_type IN ('market','market_estimate')
    ORDER BY printing_id, variant, condition, price_type, observed_at DESC, id DESC
), quotes AS (
    SELECT printing_id, MAX(observed_at) AS observed,
        MAX(LEAST(observed_at, provider_as_of)) FILTER (WHERE provider_as_of <= :now) AS valid_at
    FROM latest GROUP BY printing_id
)
SELECT p.id, p.provider_card_id, u.copies, u.first_use, q.valid_at, a.retry_at, a.outcome,
       greatest(a.attempted_at, q.observed) AS attempted
FROM used u JOIN card_printings p ON p.identity_id = u.identity_id
LEFT JOIN quotes q ON q.printing_id = p.id
LEFT JOIN price_attempts a ON a.printing_id = p.id AND a.provider = :provider
WHERE p.provider = 'tcgdex' AND p.language = 'en'
"""


def save_quotes(session, provider, printing_id, points, now, age, *, failed=False):
    """Commit a printing's attempt and all its observations together."""
    attempt = session.get(PriceAttempt, (provider, printing_id))
    if attempt is None:
        attempt = PriceAttempt(provider=provider, printing_id=printing_id, misses=0)
        session.add(attempt)
    valid = any(
        p.variant in {"normal", "holo"}
        and p.provider_as_of is not None
        and now - age <= p.provider_as_of <= now
        and now - age <= p.observed_at <= now
        for p in points
    )
    attempt.attempted_at = now
    if failed:
        attempt.outcome = "failed"
        attempt.retry_at = now + timedelta(minutes=5)
    elif valid:
        attempt.outcome = "priced"
        attempt.misses = 0
        attempt.retry_at = None
    else:
        attempt.outcome = "missing"
        attempt.retry_at = now + timedelta(days=2 ** min(attempt.misses, 2))
        attempt.misses += 1
    inserted = store_prices(session, [(printing_id, p) for p in points])
    return attempt.outcome, inserted


def _queue(rows, now, age, *, daily=False):
    # New work is FIFO by first tournament use. After a full freshness
    # interval, retries compete by age even with a one-request budget.
    first, repeats = [], []
    for row in rows:
        if row.attempted is None:
            first.append(row)
        elif row.retry_at and row.retry_at > now:
            continue
        elif row.attempted.date() == now.date() and row.retry_at is None:
            continue
        elif (
            daily
            or row.retry_at
            or not row.valid_at
            or row.valid_at <= now - age + timedelta(days=1)
        ):
            repeats.append(row)
    aged = [r for r in repeats if r.attempted <= now - age]
    ordinary = [r for r in repeats if r.attempted > now - age]
    ordinary.sort(
        key=lambda r: (bool(r.valid_at and r.valid_at >= now - age), r.attempted, -r.copies, r.id)
    )
    # Older attempts outrank recent arrivals. Break equal ages in favor of
    # never-attempted work, then popularity, then a deterministic database ID.
    priority = first + aged
    priority.sort(
        key=lambda r: (r.attempted or r.first_use, r.attempted is not None, -r.copies, r.id)
    )
    return priority + ordinary


def quote_deck(engine, config, deck_id: int) -> dict:
    """Fill only gaps on a local Standard list. Never widen the ordinary refresh."""
    return quote_lists(engine, config, [deck_id])


def quote_lists(engine, config, deck_ids: list[int]) -> dict:
    if not (config.app_env == "local" and config.data_mode == "live" and config.allow_deck_quotes):
        raise ValueError("Private deck quotes are disabled")
    if not 1 <= len(deck_ids) <= 20:
        raise ValueError("Select between one and twenty lists")
    scoped = config.model_copy(update={"price_provider": "tcgdex"})
    with refresh_lock(engine):
        run = Run(engine, scoped, "prices", "STANDARD")
        run.progress(deck_ids=deck_ids)
        run.execute("prices", lambda: prices(run, {}, deck_ids=deck_ids))
        return run.finish()


def prices(run: Run, catalog: dict, *, deck_ids: list[int] | None = None) -> None:
    config, counts = run.config, run.counters
    provider = config.provider
    if provider == "none":
        run.track("pricing_disabled")
        return
    now = datetime.now(UTC)
    days = config.price_max_age_days
    age = timedelta(days=days)
    with run.sessions() as session:
        params = {"format": run.format, "provider": provider, "now": now}
        demand = DEMAND
        if deck_ids is not None:
            # Reuse any eligible reviewed alternative before requesting a printing.
            filters = Filters.from_settings(config, format=run.format, price_as_of=now)
            ids = session.scalars(
                text(
                    COHORT_PRICING
                    + """
                SELECT cp.id FROM scoped_items si
                JOIN card_printings cp ON cp.identity_id = si.identity_id
                JOIN card_identities ci ON ci.id = si.identity_id
                LEFT JOIN reference_prices rp ON rp.identity_id = si.identity_id
                WHERE si.deck_id = ANY(:targets) AND rp.id IS NULL
                  AND (cp.id = si.printing_id OR
                       (ci.equivalence_method='reviewed_reprints' AND cp.legal_standard))
                  AND NOT (ci.basic_energy AND cp.provider_card_id LIKE 'mee-%'
                           AND EXISTS (SELECT FROM card_printings alt
                               WHERE alt.identity_id=ci.id AND alt.legal_standard
                               AND alt.provider_card_id LIKE 'xy12-%'))
                  AND lower(coalesce(cp.rarity,'')) !~ '(illustration|secret|rainbow|hyper|shiny|alternate art|ultra rare)'
                GROUP BY cp.id ORDER BY min(array_position(CAST(:targets AS integer[]), si.deck_id)), cp.id
            """
                ),
                {**filters.sql_params(), "targets": deck_ids},
            ).all()
            params["ids"] = ids
            demand += " AND p.id = ANY(:ids)"
        rows = session.execute(text(demand), params).all()
    batch_size = 1
    crosswalk = {}
    counts["price_printings"] = len(rows)
    if provider == "justtcg":
        if not config.justtcg_api_key:
            raise IngestIssue("justtcg:api_key_required")
        crosswalk = justtcg.read_crosswalk(config.config_dir / "price_crosswalk.csv")
        rows = [r for r in rows if r.provider_card_id in crosswalk]
        batch_size = config.justtcg_batch_size
    daily_calls = config.max_price_calls
    if provider == "justtcg":
        daily_calls = min(daily_calls, config.justtcg_daily_cap)
    capacity = daily_calls * batch_size
    counts["price_missing_crosswalk"] = counts["price_printings"] - len(rows)
    reused = [catalog[r.id] for r in rows if r.id in catalog]
    # Daily sampling is independent of the quote's eligibility window.
    # Private on-demand quotes remain limited to missing coverage.
    daily = config.price_collect_daily and deck_ids is None
    due = _queue([r for r in rows if r.id not in catalog], now, age, daily=daily)
    if daily:
        counts["price_daily_sample_shortfall"] = max(0, len(rows) - capacity)
    if deck_ids is not None:
        # Finish earlier candidates first under a shared cap. Shared printings
        # occur once even if all twenty lists use them.
        priority = {key: index for index, key in enumerate(ids)}
        due.sort(key=lambda row: priority[row.id])
    counts.update(
        dict(
            price_callable=len(rows),
            price_daily_call_cap=daily_calls,
            price_due=len(due) + len(reused),
            price_remaining=len(due),
            price_catalog_reused=len(reused),
            price_attempted=len(reused),
            price_newly_priced=reused.count("priced"),
            price_missing=reused.count("missing"),
            price_failed=0,
            price_requests=0,
            price_retries=0,
            price_deferred=sum(
                bool(r.retry_at and r.retry_at > now and r.id not in catalog) for r in rows
            ),
            price_failed_deferred=sum(
                bool(r.outcome == "failed" and r.retry_at and r.retry_at > now) for r in rows
            ),
            price_min_daily_calls=ceil(len(rows) / (days * batch_size)),
            price_capacity_shortfall=max(0, len(rows) - capacity * days),
        )
    )
    if counts["price_capacity_shortfall"]:
        run.track("price_freshness_infeasible")
    if not due:
        return

    def record(key):
        run.track(key)
        run.track("price_" + key)

    options = dict(budget=config.max_price_calls, record=record, **run.rate_guard(provider))
    if provider == "tcgdex":
        client = tcgdex.client(config, **options)
    else:

        def reserve():
            justtcg.reserve_quota(run.sessions, config, datetime.now(UTC))

        client = justtcg.client(config, reserve=reserve, **options)
    with client as http:
        for offset in range(0, len(due), batch_size):
            if http.stopped or http.calls >= config.max_price_calls:
                break
            block = due[offset : offset + batch_size]
            before = http.calls
            try:
                if provider == "tcgdex":
                    metadata, payload = tcgdex.card(http, block[0].provider_card_id)
                    quotes = [tcgdex.market_prices(payload, metadata.fetched_at)]
                else:
                    ids = [crosswalk[r.provider_card_id] for r in block]
                    results = justtcg.batch(http, ids, config.justtcg_import_history)
                    quotes = [results.get(key, []) for key in ids]
            except IngestIssue as exc:
                run.issue(exc)
                if http.calls == before:
                    break
                quotes = None
            stamp = datetime.now(UTC)
            outcomes = []
            with run.sessions.begin() as session:
                for i, row in enumerate(block):
                    outcome, inserted = save_quotes(
                        session,
                        provider,
                        row.id,
                        quotes[i] if quotes is not None else [],
                        stamp,
                        age,
                        failed=quotes is None,
                    )
                    outcomes.append((outcome, inserted))
            for outcome, inserted in outcomes:
                counts["inserted_prices"] += inserted
                counts["price_attempted"] += 1
                if outcome != "failed":
                    counts["price_remaining"] -= 1
                if outcome == "missing":
                    run.track("missing_price")
                run.track("price_newly_priced" if outcome == "priced" else "price_" + outcome)
            run.progress()
    if counts["price_remaining"] and http.calls >= config.max_price_calls:
        run.track("price_budget_reached")
