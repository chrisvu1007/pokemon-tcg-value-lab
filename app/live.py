from collections import defaultdict
from datetime import UTC, datetime, timedelta
from functools import partial

from sqlalchemy import select, text

from app.discovery import tournaments
from app.ingest import IngestIssue, Run, resolve_cached
from app.models import CardPrinting, CardSet
from app.pricing import prices, save_quotes
from app.providers import tcgdex
from app.providers.http import ProviderError
from app.resolver import Rules, collector_key, store_card

OBSERVED_REFS = """
SELECT r.raw_set, r.raw_number, r.language, SUM(di.quantity) AS copies
FROM deck_items di JOIN decks d ON d.id = di.deck_id
JOIN entries e ON e.id = d.entry_id JOIN tournaments t ON t.id = e.tournament_id
JOIN source_card_refs r ON r.id = di.source_ref_id
WHERE e.eligible AND t.format = :format AND r.source = 'limitless'
GROUP BY r.id ORDER BY copies DESC, r.id
"""


def _catalog(run: Run, rules: Rules, prices_from_catalog: dict[int, str]) -> None:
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

    with tcgdex.client(
        config, budget=config.catalog_max_calls, record=run.track, **run.rate_guard("tcgdex")
    ) as http:

        def at_capacity() -> bool:
            if http.stopped:
                raise IngestIssue("tcgdex:catalog_provider_stopped")
            if http.calls < config.catalog_max_calls:
                return False
            run.track("catalog_incomplete")
            return True

        def hydrate(
            card_id: str, set_id: str | None = None, local: str | None = None, pad: bool = False
        ) -> bool:
            if card_id in visited:
                return True
            if at_capacity():
                return False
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
                        points = tcgdex.market_prices(payload, card.fetched_at)
                        outcome, inserted = save_quotes(
                            session,
                            "tcgdex",
                            printing_id,
                            points,
                            card.fetched_at,
                            timedelta(days=config.price_max_age_days),
                        )
                if run.operation == "refresh" and config.provider == "tcgdex":
                    prices_from_catalog[printing_id] = outcome
                    run.counters["inserted_prices"] += inserted
                    run.counters["price_points_from_catalog"] += len(points)
                run.track("catalog_printings")

            run.job("tcgdex", "catalog", card_id, import_card, cache_days=config.catalog_cache_days)
            return True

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
                if at_capacity():
                    return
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
                if not hydrate(ids[0], alias.set_id, local, alias.decimal_padding):
                    return
            else:
                run.track("catalog_refs_without_unique_printing")
            if http.stopped:
                raise IngestIssue("tcgdex:catalog_provider_stopped")
        for (provider, card_id, language), group in rules.equivalences.items():
            if provider == "tcgdex" and language == "en" and group.key in seen_equivalences:
                if not hydrate(card_id):
                    return
                if http.stopped:
                    raise IngestIssue("tcgdex:catalog_provider_stopped")


def run_live(run: Run, rules: Rules, *, full: bool) -> None:
    operation = run.operation
    prices_from_catalog: dict[int, str] = {}
    if operation in {"tournaments", "refresh"}:
        run.execute("tournaments", partial(tournaments, run, full))
    if operation in {"catalog", "refresh"}:
        run.execute("catalog", partial(_catalog, run, rules, prices_from_catalog))
    if operation in {"catalog", "refresh", "resolve"}:
        run.execute("resolve", partial(resolve_cached, run, rules))
    if operation in {"prices", "refresh"}:
        run.execute("prices", partial(prices, run, prices_from_catalog))
