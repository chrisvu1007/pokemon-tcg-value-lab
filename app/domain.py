import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

GROUPS = {"pokemon", "trainer", "energy"}
PRICE_MARKETS = {"fixture": "synthetic", "tcgdex": "tcgplayer", "justtcg": "justtcg"}


def fingerprint(*values: object) -> str:
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def text_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def name_key(value: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFC", value).split())
    parts = re.split(r"(\b(?:ex|EX)\b)", normalized)
    return "".join(part if part in {"ex", "EX"} else part.casefold() for part in parts)


def clean_text(value: object, limit: int = 200) -> str | None:
    if isinstance(value, str) and value.strip() and len(value.strip()) <= limit:
        cleaned = " ".join(value.split())
        if not any(unicodedata.category(char) == "Cc" for char in cleaned):
            return cleaned
    return None


def nonnegative(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 2_147_483_647 else None


def optional_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def utc_timestamp(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
        except (ValueError, OverflowError):
            return None
    if type(value) in (int, float, Decimal):
        try:
            seconds = float(value) / (1000 if abs(value) >= 100_000_000_000 else 1)
            return datetime.fromtimestamp(seconds, UTC)
        except (ValueError, OverflowError, OSError):
            return None
    return None


def money(value: object) -> Decimal | None:
    if type(value) not in (int, float, Decimal, str):
        return None
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and Decimal("0.0001") <= amount < Decimal("99999999.99995"):
            return amount.quantize(Decimal("0.0001"))
    except InvalidOperation:
        pass
    return None


@dataclass(frozen=True)
class RawRef:
    source: str
    name: str
    set_code: str | None
    number: str | None
    category: str
    language: str = "en"
    provider_id: str | None = None

    @property
    def key(self) -> str:
        return fingerprint(
            self.source,
            name_key(self.name),
            text_key(self.set_code) if self.set_code else None,
            text_key(self.number) if self.number else None,
            self.category,
            self.language,
            self.provider_id,
        )


@dataclass(frozen=True)
class DeckList:
    status: str
    lines: tuple[tuple[RawRef, int], ...] = ()

    @property
    def total(self) -> int:
        return sum(quantity for _, quantity in self.lines)

    @property
    def key(self) -> str:
        return fingerprint(self.status, sorted((ref.key, quantity) for ref, quantity in self.lines))


def parse_deck(source: str, payload: object, multi: bool = False) -> DeckList:
    if multi or isinstance(payload, list):
        return DeckList("multi_deck")
    if payload is None:
        return DeckList("missing")
    if not isinstance(payload, dict) or not payload or not set(payload).issubset(GROUPS):
        return DeckList("malformed")
    lines: dict[str, tuple[RawRef, int]] = {}
    for group, cards in payload.items():
        if not isinstance(cards, list):
            return DeckList("malformed")
        for card in cards:
            if not isinstance(card, dict):
                return DeckList("malformed")
            quantity = nonnegative(card.get("count"))
            name = clean_text(card.get("name"))
            if quantity is None or not 1 <= quantity <= 60 or name is None:
                return DeckList("malformed")
            number = card.get("number")
            if type(number) is int:
                number = str(number)
            ref = RawRef(
                source,
                name,
                clean_text(card.get("set"), 64),
                clean_text(number, 32),
                group,
                provider_id=clean_text(card.get("provider_id"), 100)
                if source == "fixture"
                else None,
            )
            lines[ref.key] = (ref, lines.get(ref.key, (ref, 0))[1] + quantity)
    rows = tuple(lines.values())
    total = sum(quantity for _, quantity in rows)
    return DeckList("valid" if total == 60 else "wrong_size", rows)


@dataclass(frozen=True)
class Event:
    source: str
    source_id: str
    name: str
    format: str
    starts_at: datetime
    reported_players: int
    completion: str
    platform: str | None = None
    source_url: str | None = None


@dataclass(frozen=True)
class Standing:
    key: str
    placing: int | None
    wins: int | None
    losses: int | None
    ties: int | None
    archetype: str | None
    dropped: bool | None
    deck: DeckList


@dataclass(frozen=True)
class CatalogCard:
    provider: str
    provider_id: str
    set_code: str
    set_name: str
    local_id: str
    name: str
    category: str
    fetched_at: datetime
    language: str = "en"
    rarity: str | None = None
    variants: dict[str, bool] = field(default_factory=dict)
    image_url: str | None = None
    standard: bool | None = None
    expanded: bool | None = None
    basic_energy: bool = False
    regulation_mark: str | None = None
    updated_at: datetime | None = None
    tcgplayer_id: str | None = None


@dataclass(frozen=True)
class Price:
    provider: str
    variant: str
    amount: Decimal
    observed_at: datetime
    fetched_at: datetime
    provider_as_of: datetime | None
    condition: str = "unspecified"
    origin: str = "snapshot"
    provider_id: str | None = None
    price_type: str = "market"


def object_fields(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}
