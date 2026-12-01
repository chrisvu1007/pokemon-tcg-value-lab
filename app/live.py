from collections import defaultdict
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import islice

from sqlalchemy import select, text

from app.domain import Price, utc_timestamp
from app.ingest import IngestIssue, Run, last_completed_cutoff, resolve_cached
from app.models import CardPrinting, CardSet, IngestJob
from app.providers import justtcg, limitless, tcgdex
from app.providers.http import ProviderError
from app.resolver import Rules, collector_key, store_card
from app.storage import store_event, store_prices

OBSERVED_PRINTINGS = """
SELECT p.id, p.provider_card_id, SUM(di.quantity) AS copies
FROM deck_items di JOIN decks d ON d.id = di.deck_id
JOIN entries e ON e.id = d.entry_id JOIN tournaments t ON t.id = e.tournament_id
JOIN source_card_refs r ON r.id = di.source_ref_id
JOIN card_printings p ON p.identity_id = r.identity_id
WHERE e.eligible AND t.format = :format AND p.provider = 'tcgdex'
GROUP BY p.id ORDER BY copies DESC, p.id
"""

OBSERVED_REFS = """
SELECT r.raw_set, r.raw_number, r.language, SUM(di.quantity) AS copies
FROM deck_items di JOIN decks d ON d.id = di.deck_id
JOIN entries e ON e.id = d.entry_id JOIN tournaments t ON t.id = e.tournament_id
JOIN source_card_refs r ON r.id = di.source_ref_id
WHERE e.eligible AND t.format = :format AND r.source = 'limitless'
GROUP BY r.id ORDER BY copies DESC, r.id
"""


def _tournaments(run: Run, full: bool) -> None:
    config, cutoff = run.config, run.cutoff
    earliest = cutoff - timedelta(days=config.ingest_days)
    with run.sessions() as session:
        previous = last_completed_cutoff(session, run.format)
        if previous and not full:
            earliest = max(earliest, previous - timedelta(days=config.overlap_days))
        pending = session.scalars(
            select(IngestJob)
            .where(
                IngestJob.source == "limitless",
                IngestJob.stage == "tournaments",
                IngestJob.status.in_(("failed", "running")),
                IngestJob.checkpoint["format"].as_string() == run.format,
            )
            .order_by(IngestJob.next_retry_at.nulls_first(), IngestJob.object_key)
        ).all()
        remembered = [
            limitless.Listing(
                job.object_key,
                utc_timestamp(job.checkpoint["starts_at"]),
                job.checkpoint["players"],
            )
            for job in pending
            if utc_timestamp(job.checkpoint.get("starts_at"))
        ]
    budget = config.max_pages + 2 * config.max_tournaments + 8
    with limitless.client(config, budget=budget, record=run.track) as http:
        seen = set()

        def collect(item: limitless.Listing) -> None:
            if (
                item.id in seen
                or not earliest <= item.starts_at < cutoff
                or item.players < config.min_event_players
            ):
                return
            seen.add(item.id)

            def import_event() -> None:
                event, standings, quarantined, reason, _ = limitless.inspect_event(
                    http,
                    item,
                    run.format,
                    cutoff,
                    config.min_event_players,
                )
                if event is None:
                    run.track("skipped_events")
                    run.track(f"excluded_{reason}")
                    return
                with run.sessions.begin() as session:
                    run.counters.update(
                        store_event(session, event, standings, datetime.now(UTC), quarantined)
                    )

            run.job(
                "limitless",
                "tournaments",
                item.id,
                import_event,
                checkpoint={
                    "starts_at": item.starts_at.isoformat(),
                    "format": run.format,
                    "players": item.players,
                },
            )

        for item in remembered:
            collect(item)
            if run.counters["events"] >= config.max_tournaments:
                return
            if http.stopped:
                raise IngestIssue("limitless:provider_requests_stopped")
        for page, listings in limitless.listing_pages(http, run.format, config.max_pages):
            run.progress(page=page, window_start=earliest.isoformat())
            for item in listings:
                collect(item)
                if run.counters["events"] >= config.max_tournaments:
                    return
                if http.stopped or http.calls >= budget:
                    raise IngestIssue("limitless:provider_requests_stopped")


def _catalog(run: Run, rules: Rules, prices_from_catalog: dict[int, list[Price]]) -> None:
    config = run.config
    with run.sessions() as session:
        latest = session.execute(
            select(
                CardSet.provider_set_id,
                CardPrinting.local_number,
                CardPrinting.provider_card_id,
                CardPrinting.fetched_at,
            )
            .join(CardSet, CardSet.id == CardPrinting.set_id)
            .where(
                CardPrinting.provider == "tcgdex",
                CardPrinting.language == "en",
            )
        ).all()
        refs = session.execute(text(OBSERVED_REFS), {"format": run.format}).all()
    by_set = defaultdict(list)
    for row in latest:
        by_set[row.provider_set_id].append(row)
    validated_sets = {}
    visited = set()
    seen_equivalences = set()
    fresh_enough = datetime.now(UTC) - timedelta(days=config.catalog_cache_days)

    with tcgdex.client(config, budget=config.catalog_max_calls, record=run.track) as http:

        def hydrate(
            card_id: str, set_id: str | None = None, local: str | None = None, pad: bool = False
        ) -> None:
            if card_id in visited:
                return
            visited.add(card_id)
            group = rules.equivalences.get(("tcgdex", card_id, "en"))
            if group:
                seen_equivalences.add(group.key)

            def import_card() -> None:
                card, payload = tcgdex.card(http, card_id)
                if set_id and (
                    card.set_code != set_id or collector_key(card.local_id, pad) != local
                ):
                    raise ProviderError("tcgdex", "full_card_does_not_match_set_index")
                with run.sessions.begin() as session:
                    printing_id = store_card(session, rules, card)
                    if set_id and validated_sets[set_id][1]:
                        card_set = session.scalar(
                            select(CardSet).where(
                                CardSet.provider == "tcgdex",
                                CardSet.language == "en",
                                CardSet.provider_set_id == set_id,
                            )
                        )
                        card_set.release_date = validated_sets[set_id][1]
                if run.operation == "refresh" and config.provider == "tcgdex":
                    prices_from_catalog[printing_id] = tcgdex.market_prices(
                        payload, card.fetched_at
                    )
                run.track("catalog_printings")

            run.job("tcgdex", "catalog", card_id, import_card, cache_days=config.catalog_cache_days)

        for ref in refs:
            alias = rules.alias("limitless", ref.raw_set, ref.language)
            if not alias or not ref.raw_number:
                run.track("catalog_refs_without_approved_set_number")
                continue
            local = collector_key(ref.raw_number, alias.decimal_padding)
            already = [
                p
                for p in by_set[alias.set_id]
                if collector_key(p.local_number, alias.decimal_padding) == local
                and p.fetched_at >= fresh_enough
            ]
            if len(already) == 1:
                run.track("cache_hits")
                group = rules.equivalences.get(("tcgdex", already[0].provider_card_id, "en"))
                if group:
                    seen_equivalences.add(group.key)
                continue
            if alias.set_id not in validated_sets:
                success = run.job(
                    "tcgdex",
                    "catalog_set",
                    alias.set_id,
                    lambda: validated_sets.update(
                        {
                            alias.set_id: tcgdex.set_index(
                                http, alias.set_id, alias.decimal_padding
                            ),
                        }
                    ),
                )
                if not success:
                    validated_sets[alias.set_id] = ({}, None)
            ids = validated_sets[alias.set_id][0].get(local, [])
            if len(ids) == 1:
                hydrate(ids[0], alias.set_id, local, alias.decimal_padding)
            else:
                run.track("catalog_refs_without_unique_printing")
            if http.stopped or http.calls >= config.catalog_max_calls:
                raise IngestIssue("tcgdex:catalog_request_budget_or_cooldown")
        for (provider, card_id, language), group in rules.equivalences.items():
            if provider == "tcgdex" and language == "en" and group.key in seen_equivalences:
                hydrate(card_id)
                if http.stopped or http.calls >= config.catalog_max_calls:
                    raise IngestIssue("tcgdex:catalog_request_budget_or_cooldown")


def _tcgdex_prices(run: Run, rows: list) -> None:
    config = run.config
    with tcgdex.client(config, budget=config.max_price_calls, record=run.track) as http:
        for row in rows:
            if http.stopped:
                raise IngestIssue("tcgdex:pricing_requests_stopped")
            if http.calls >= config.max_price_calls:
                run.track("price_budget_reached")
                return

            def import_prices() -> None:
                metadata, payload = tcgdex.card(http, row.provider_card_id)
                points = tcgdex.market_prices(payload, metadata.fetched_at)
                with run.sessions.begin() as session:
                    run.counters["inserted_prices"] += store_prices(
                        session, [(row.id, price) for price in points]
                    )
                if not points:
                    run.track("missing_price")

            run.job("tcgdex", "prices", row.provider_card_id, import_prices)


def _justtcg_prices(run: Run, rows: list) -> None:
    config = run.config
    if not config.justtcg_api_key:
        raise IngestIssue("justtcg:api_key_required")
    crosswalk = justtcg.read_crosswalk(config.config_dir / "price_crosswalk.csv")
    mapped = [
        (row.id, crosswalk[row.provider_card_id])
        for row in rows
        if row.provider_card_id in crosswalk
    ]
    run.counters["price_missing_crosswalk"] += len(rows) - len(mapped)
    if not mapped:
        return
    iterator = iter(mapped)

    def reserve() -> None:
        justtcg.reserve_quota(run.sessions, config, datetime.now(UTC))

    with justtcg.client(
        config, budget=config.max_price_calls, reserve=reserve, record=run.track
    ) as http:
        for block_number in range(config.max_price_calls):
            block = list(islice(iterator, config.justtcg_batch_size))
            if not block or http.calls >= config.max_price_calls:
                return

            def import_prices() -> None:
                quotes = justtcg.batch(
                    http, [identity for _, identity in block], config.justtcg_import_history
                )
                with run.sessions.begin() as session:
                    points = [(key, p) for key, identity in block for p in quotes.get(identity, [])]
                    run.counters["inserted_prices"] += store_prices(session, points)
                run.counters["missing_price"] += sum(
                    not quotes.get(identity) for _, identity in block
                )

            run.job(
                "justtcg", "prices", f"{run.format}:{block[0][0]}:{block_number}", import_prices
            )
            if http.stopped:
                raise IngestIssue("justtcg:pricing_requests_stopped")


def _prices(run: Run, prices_from_catalog: dict[int, list[Price]]) -> None:
    provider = run.config.provider
    if provider == "none":
        run.track("pricing_disabled")
        return
    with run.sessions() as session:
        rows = session.execute(text(OBSERVED_PRINTINGS), {"format": run.format}).all()
    if provider == "tcgdex":
        with run.sessions.begin() as session:
            points = [
                (row.id, point) for row in rows for point in prices_from_catalog.get(row.id, ())
            ]
            run.counters["inserted_prices"] += store_prices(session, points)
            run.counters["price_points_from_catalog"] += len(points)
            today = datetime.now(UTC).date()
            saved = set(
                session.execute(
                    text("""
                SELECT DISTINCT printing_id FROM price_observations
                WHERE provider = 'tcgdex' AND snapshot_day = :today
            """),
                    {"today": today},
                ).scalars()
            )
        _tcgdex_prices(
            run, [row for row in rows if row.id not in saved and row.id not in prices_from_catalog]
        )
    elif provider == "justtcg":
        _justtcg_prices(run, rows)


def run_live(run: Run, rules: Rules, *, full: bool) -> None:
    operation = run.operation
    prices_from_catalog: dict[int, list[Price]] = {}
    if operation in {"tournaments", "refresh"}:
        run.execute("tournaments", partial(_tournaments, run, full))
    if operation in {"catalog", "refresh"}:
        run.execute("catalog", partial(_catalog, run, rules, prices_from_catalog))
    if operation in {"catalog", "refresh", "resolve"}:
        run.execute("resolve", partial(resolve_cached, run, rules))
    if operation in {"prices", "refresh"}:
        run.execute("prices", partial(_prices, run, prices_from_catalog))
