import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.config import Format, Settings
from app.domain import (
    Event,
    Standing,
    clean_text,
    fingerprint,
    nonnegative,
    object_fields,
    parse_deck,
    utc_timestamp,
)
from app.providers.http import JsonClient, ProviderError

SOURCE = "limitless"
BASE = "https://play.limitlesstcg.com/api/"
LIMIT = 50
INFERENCE_AGE = timedelta(hours=6)
EVENT_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


@dataclass(frozen=True)
class Listing:
    id: str
    starts_at: datetime
    players: int


def client(config: Settings, *, budget: int, **kwargs) -> JsonClient:
    key = config.limitless_api_key
    headers = {"X-Access-Key": key.get_secret_value()} if key else {}
    return JsonClient(SOURCE, BASE, config, interval=6.1, budget=budget, headers=headers, **kwargs)


def listing_page(http: JsonClient, fmt: Format, page: int) -> tuple[list[Listing], bool]:
    seen = set()
    data = http.request(
        "tournaments", params={"game": "PTCG", "format": fmt, "limit": LIMIT, "page": page}
    )
    if not isinstance(data, list):
        raise ProviderError(SOURCE, "listing_not_array")
    new = []
    for row in data:
        if not isinstance(row, dict):
            raise ProviderError(SOURCE, "listing_item_not_object")
        if row.get("game") != "PTCG" or row.get("format") != fmt:
            continue
        key, stamp, players = (
            row.get("id"),
            utc_timestamp(row.get("date")),
            nonnegative(row.get("players")),
        )
        if (
            not isinstance(key, str)
            or not EVENT_ID.fullmatch(key)
            or stamp is None
            or players is None
        ):
            raise ProviderError(SOURCE, "listing_item_invalid_identifier_date_or_size")
        if key not in seen:
            new.append(Listing(key, stamp, players))
            seen.add(key)
    return new, len(data) < LIMIT


def listing_pages(http: JsonClient, fmt: Format, pages: int) -> Iterator[tuple[int, list[Listing]]]:
    seen = set()
    for page in range(1, pages + 1):
        items, short = listing_page(http, fmt, page)
        new = [item for item in items if item.id not in seen]
        seen.update(item.id for item in new)
        if not new:
            return
        yield page, new
        if short:
            return


def inspect_event(
    http: JsonClient,
    item: Listing,
    fmt: Format,
    cutoff: datetime,
    min_players: int,
) -> tuple[Event | None, list[Standing], int, str | None, dict]:
    details = http.request(f"tournaments/{item.id}/details")
    if not isinstance(details, dict):
        raise ProviderError(SOURCE, "details_not_object")
    stats: dict = {"details_fields": sorted(details), "states": dict(http.rate_headers)}
    if details.get("isPublic") is not True:
        return None, [], 0, "public_visibility_unverified", stats
    if (
        details.get("id") != item.id
        or details.get("game") != "PTCG"
        or details.get("format") != fmt
    ):
        return None, [], 0, "event_context_mismatch", stats
    name = clean_text(details.get("name"))
    starts_at = utc_timestamp(details.get("date"))
    players = nonnegative(details.get("players"))
    platform = clean_text(details.get("platform"), 40)
    if name is None or starts_at is None or players is None:
        raise ProviderError(SOURCE, "details_missing_required_fields")
    if starts_at != item.starts_at or starts_at >= cutoff or players < min_players:
        return None, [], 0, "event_date_or_size_mismatch", stats
    if details.get("isOnline") is not False and platform not in {"PTCGL", "PTCGO"}:
        return None, [], 0, "physical_rules_platform_unverified", stats
    if details.get("finished") is False or (
        details.get("finished") is not True and cutoff - starts_at < INFERENCE_AGE
    ):
        return None, [], 0, "completion_unverified", stats
    payload = http.request(f"tournaments/{item.id}/standings")
    if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
        raise ProviderError(SOURCE, "standings_not_object_array")
    stats.update(
        standings_count=len(payload),
        standings_fields=sorted(payload[0]) if payload else [],
        rate_headers=dict(http.rate_headers),
    )
    if not payload or len(payload) != players:
        return None, [], 0, "standings_count_differs_from_reported_players", stats
    placing = [nonnegative(row.get("placing")) for row in payload]
    if details.get("finished") is not True and (1 not in placing or not all(placing)):
        return None, [], 0, "final_placing_unverified", stats
    keys = [
        fingerprint(SOURCE, item.id, row["player"]) if clean_text(row.get("player"), 200) else None
        for row in payload
    ]
    duplicates = Counter(keys)
    result = []
    sample_schema: dict[str, list[str]] = {}
    listed = 0
    for row, key, place in zip(payload, keys, placing, strict=True):
        decklist = row.get("decklist")
        listed += int(decklist is not None or row.get("decklists") is not None)
        if not sample_schema and isinstance(decklist, dict):
            sample_schema = {
                group: sorted(items[0])
                if isinstance(items, list) and items and isinstance(items[0], dict)
                else []
                for group, items in decklist.items()
                if group in {"pokemon", "trainer", "energy"}
            }
        if key is None or duplicates[key] != 1:
            continue
        record = object_fields(row.get("record"))
        drop = nonnegative(row.get("drop"))
        result.append(
            Standing(
                key,
                place or None,
                nonnegative(record.get("wins")),
                nonnegative(record.get("losses")),
                nonnegative(record.get("ties")),
                clean_text(object_fields(row.get("deck")).get("name"), 160),
                drop is not None if "drop" in row else None,
                parse_deck(
                    SOURCE,
                    decklist,
                    multi=(
                        details.get("multideck") is True
                        or row.get("decklists") is not None
                        or row.get("decks") is not None
                    ),
                ),
            )
        )
    stats.update(decklist_fields=sample_schema, with_decklists=listed)
    return (
        Event(
            SOURCE,
            item.id,
            name,
            fmt,
            starts_at,
            players,
            "finished" if details.get("finished") is True else "inferred_finished",
            platform,
            f"https://play.limitlesstcg.com/tournament/{item.id}",
        ),
        result,
        len(payload) - len(result),
        None,
        stats,
    )
