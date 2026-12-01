import re
from datetime import UTC, date, datetime
from urllib.parse import urlparse

from app.config import Settings
from app.domain import (
    GROUPS,
    CatalogCard,
    Price,
    clean_text,
    money,
    object_fields,
    optional_bool,
    utc_timestamp,
)
from app.providers.http import JsonClient, ProviderError
from app.resolver import collector_key

SOURCE = "tcgdex"
BASE = "https://api.tcgdex.net/v2/en/"
KEY = re.compile(r"[A-Za-z0-9._-]{1,100}")
ORDINARY_VARIANTS = {"normal": "normal", "holofoil": "holo"}
ALL_VARIANTS = {**ORDINARY_VARIANTS, "reverse-holofoil": "reverse"}


def client(config: Settings, *, budget: int, **kwargs) -> JsonClient:
    return JsonClient(SOURCE, BASE, config, interval=0.4, budget=budget, **kwargs)


def set_index(
    http: JsonClient, set_id: str, padding: bool
) -> tuple[dict[str, list[str]], date | None]:
    if not KEY.fullmatch(set_id):
        raise ProviderError(SOURCE, "invalid_set_id")
    data = http.request(f"sets/{set_id}")
    if (
        not isinstance(data, dict)
        or data.get("id") != set_id
        or not isinstance(data.get("cards"), list)
    ):
        raise ProviderError(SOURCE, "set_reference_schema_changed")
    index: dict[str, list[str]] = {}
    for row in data["cards"]:
        ref = object_fields(row)
        local = clean_text(ref.get("localId"), 32)
        key = ref.get("id")
        if not local or not isinstance(key, str) or not KEY.fullmatch(key):
            raise ProviderError(SOURCE, "card_reference_schema_changed")
        index.setdefault(collector_key(local, padding), []).append(key)
    try:
        release = date.fromisoformat(data.get("releaseDate"))
    except (TypeError, ValueError):
        release = None
    return index, release


def parse_card(data: object, expected_id: str, fetched_at: datetime) -> CatalogCard:
    payload = object_fields(data)
    set_data = object_fields(payload.get("set"))
    set_id, set_name = clean_text(set_data.get("id"), 64), clean_text(set_data.get("name"))
    name, category = clean_text(payload.get("name")), clean_text(payload.get("category"), 16)
    local_id = clean_text(payload.get("localId"), 32)
    normalized_category = category.casefold() if category else None
    if (
        payload.get("id") != expected_id
        or not all((set_id, set_name, local_id, name))
        or normalized_category not in GROUPS
    ):
        raise ProviderError(SOURCE, "card_metadata_schema_changed")
    legal = object_fields(payload.get("legal"))
    variants = {
        key: value
        for key, value in object_fields(payload.get("variants")).items()
        if type(value) is bool
    }
    image = clean_text(payload.get("image"), 400)
    parsed_url = urlparse(image or "")
    return CatalogCard(
        SOURCE,
        expected_id,
        set_id,
        set_name,
        local_id,
        name,
        normalized_category,
        fetched_at,
        rarity=clean_text(payload.get("rarity"), 80),
        variants=variants,
        image_url=image
        if parsed_url.scheme == "https" and parsed_url.hostname == "assets.tcgdex.net"
        else None,
        standard=optional_bool(legal.get("standard")),
        expanded=optional_bool(legal.get("expanded")),
        regulation_mark=clean_text(payload.get("regulationMark"), 12),
        basic_energy=normalized_category == "energy"
        and str(payload.get("energyType")).casefold() in {"basic", "normal"},
        updated_at=utc_timestamp(payload.get("updated")),
    )


def card(http: JsonClient, card_id: str) -> tuple[CatalogCard, dict]:
    if not KEY.fullmatch(card_id):
        raise ProviderError(SOURCE, "invalid_card_id")
    payload = http.request(f"cards/{card_id}")
    return parse_card(payload, card_id, datetime.now(UTC)), payload


def market_prices(payload: dict, fetched_at: datetime) -> list[Price]:
    market = object_fields(object_fields(payload.get("pricing")).get("tcgplayer"))
    if market.get("unit") != "USD":
        return []
    source_time = utc_timestamp(market.get("updated"))
    rows = []
    for upstream, variant in ALL_VARIANTS.items():
        item = object_fields(market.get(upstream))
        amount = money(item.get("marketPrice"))
        if amount is None:
            continue
        product = item.get("productId")
        rows.append(
            Price(
                SOURCE,
                variant,
                amount,
                fetched_at,
                fetched_at,
                source_time,
                provider_id=str(product) if type(product) is int and product > 0 else None,
            )
        )
    return rows
