from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import islice

from app.config import Format, Settings
from app.domain import RawRef
from app.providers import limitless, tcgdex
from app.providers.http import JsonClient, ProviderError
from app.resolver import Rules, collector_key, same_card_name

SAMPLE_SIZE = 12


def _check_catalog(http: JsonClient, refs: list[RawRef], rules: Rules) -> dict:
    sets: dict = {}
    matches = []
    priced = 0
    eligible_prices = 0
    variants: Counter[str] = Counter()
    for ref in refs:
        output = {
            "name": ref.name,
            "set": ref.set_code,
            "number": ref.number,
            "category": ref.category,
            "status": "unmatched",
        }
        matches.append(output)
        alias = rules.alias(ref.source, ref.set_code, ref.language)
        if alias is None or ref.number is None:
            output["reason"] = "unverified_set_or_missing_collector"
            continue
        if http.stopped:
            output["reason"] = "provider_requests_stopped"
            continue
        try:
            if alias.set_id not in sets:
                sets[alias.set_id] = tcgdex.set_index(http, alias.set_id, alias.decimal_padding)[0]
            number = collector_key(ref.number, alias.decimal_padding)
            ids = sets[alias.set_id].get(number, [])
            if len(ids) != 1:
                output.update(
                    status="ambiguous" if len(ids) > 1 else "unmatched",
                    reason="collector_number_not_unique_or_missing",
                )
                continue
            metadata, payload = tcgdex.card(http, ids[0])
            if (
                metadata.set_code != alias.set_id
                or collector_key(metadata.local_id, alias.decimal_padding) != number
                or not same_card_name(ref.source, ref.name, metadata.name, metadata.basic_energy)
                or metadata.category != ref.category
            ):
                output["reason"] = "metadata_identity_mismatch"
                continue
            output.update(status="approved_alias", provider_card_id=metadata.provider_id)
            points = tcgdex.market_prices(payload, metadata.fetched_at)
            ordinary = [point for point in points if point.variant in {"normal", "holo"}]
            priced += bool(ordinary)
            variants.update(point.variant for point in ordinary)
            fresh = [
                point
                for point in ordinary
                if point.provider_as_of is not None
                and metadata.fetched_at - timedelta(days=7)
                <= point.provider_as_of
                <= metadata.fetched_at
            ]
            eligible_prices += bool(fresh)
            if ordinary:
                output["price"] = {
                    "currency": "USD",
                    "market": "TCGplayer via TCGdex",
                    "variants": [point.variant for point in ordinary],
                    "source_times": [point.provider_as_of for point in ordinary],
                }
        except ProviderError as exc:
            output["reason"] = str(exc)
    mapped = sum(row["status"] == "approved_alias" for row in matches)
    return {
        "requests": http.calls,
        "last_http_status": http.last_status,
        "last_rate_headers": http.rate_headers,
        "sample_refs": len(refs),
        "matched_refs": mapped,
        "mapping_target": 0.90,
        "mapping_coverage": mapped / len(refs) if refs else None,
        "mapped_with_ordinary_usd_price": priced,
        "mapped_with_fresh_source_time": eligible_prices,
        "price_availability": priced / mapped if mapped else None,
        "price_target": 0.70,
        "price_variants": dict(variants),
        "sample": matches,
    }


def run_preflight(config: Settings, fmt: Format) -> dict:
    config = config.model_copy(update={"request_attempts": 1})
    cutoff = datetime.now(UTC)
    report = {
        "cutoff_utc": cutoff,
        "game": "PTCG",
        "format": fmt,
        "mode": "live",
        "tournament": {"checked": False, "listing_page": 1, "listing_size": 0},
        "catalog": {},
        "quotas": {
            "limitless_interval_seconds": 6.1,
            "justtcg_configured": bool(config.justtcg_api_key),
            "justtcg_entitlement": "unverified; no calls made",
            "justtcg_caps": [
                config.justtcg_minute_cap,
                config.justtcg_daily_cap,
                config.justtcg_monthly_cap,
            ],
        },
        "licensing": {
            "tournaments": "Public API terms reviewed; redistribution rights unconfirmed",
            "catalog": "TCGdex database repository MIT; downstream art and markets carry separate rights",
            "prices": "Private sample only; publication rights unconfirmed",
            "persistence": "none",
        },
    }
    tournament = report["tournament"]
    refs = []
    with limitless.client(config, budget=3) as http:
        try:
            listing_page = next(limitless.listing_pages(http, fmt, 1), None)
            listings = listing_page[1] if listing_page else []
            tournament.update(
                listing_size=len(listings),
                listing_http_status=http.last_status,
                listing_rate_headers=http.rate_headers,
            )
            item = next(
                (
                    item
                    for item in listings
                    if item.players >= config.min_event_players
                    and cutoff - timedelta(days=config.ingest_days)
                    <= item.starts_at
                    <= cutoff - limitless.INFERENCE_AGE
                ),
                None,
            )
            if item:
                event, standings, unknown, reason, observed = limitless.inspect_event(
                    http,
                    item,
                    fmt,
                    cutoff,
                    config.min_event_players,
                )
                valid = [standing for standing in standings if standing.deck.status == "valid"]
                tournament.update(
                    observed,
                    checked=event is not None,
                    event_id=item.id,
                    event_starts_at=item.starts_at,
                    completion=event.completion if event else None,
                    exclusion=reason,
                    quarantined=unknown,
                    valid_decks=len(valid),
                    dropped=sum(st.dropped is True for st in standings),
                    eligible_deck_rate=len(valid) / observed["standings_count"]
                    if observed.get("standings_count")
                    else None,
                )
                by_ref = {ref.key: ref for standing in valid for ref, _ in standing.deck.lines}
                refs = list(islice(by_ref.values(), SAMPLE_SIZE))
            else:
                tournament["exclusion"] = "no_eligible_candidate_on_first_page"
        except ProviderError as exc:
            tournament["error"] = str(exc)
        tournament["requests"] = http.calls
    if refs:
        rules = Rules.load(config.config_dir)
        with tcgdex.client(config, budget=2 * SAMPLE_SIZE) as http:
            report["catalog"] = _check_catalog(http, refs, rules)
    return report
