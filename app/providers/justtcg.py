import csv
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.domain import Price, clean_text, money, object_fields, utc_timestamp
from app.models import QuotaUsage
from app.providers.http import BudgetStop, JsonClient, ProviderError

SOURCE = "justtcg"
BASE = "https://api.justtcg.com/v1/"
FINISH = {"normal": "normal", "holofoil": "holo", "holo": "holo", "reverse holofoil": "reverse"}


def read_crosswalk(path: Path) -> dict[str, tuple[str, str]]:
    result = {}
    used = set()
    with path.open(encoding="utf-8", newline="") as config:
        for row in csv.DictReader(config):
            printing, card, product, evidence = (
                row[k].strip()
                for k in (
                    "provider_card_id",
                    "justtcg_card_id",
                    "tcgplayer_id",
                    "evidence",
                )
            )
            cross = ("cardId", card) if card else ("tcgplayerId", product)
            if (
                not printing
                or not evidence
                or printing in result
                or cross in used
                or bool(card) == bool(product)
                or (card and not re.fullmatch(r"[A-Za-z0-9._-]{1,130}", card))
                or (product and not re.fullmatch(r"[0-9]{1,40}", product))
            ):
                raise ValueError("Crosswalk requires unique reviewed printing and product IDs")
            result[printing] = cross
            used.add(cross)
    return result


def reserve_quota(sessions: sessionmaker, config: Settings, now: datetime) -> None:
    bounds = (
        ("minute", now.replace(second=0, microsecond=0), config.justtcg_minute_cap),
        ("day", now.replace(hour=0, minute=0, second=0, microsecond=0), config.justtcg_daily_cap),
        (
            "month",
            now.replace(day=1, hour=0, minute=0, second=0, microsecond=0),
            config.justtcg_monthly_cap,
        ),
    )
    with sessions.begin() as session:
        for period, start, cap in bounds:
            row = insert(QuotaUsage).values(
                provider=SOURCE, period_type=period, period_start=start, calls=1
            )
            reserved = session.scalar(
                row.on_conflict_do_update(
                    index_elements=["provider", "period_type", "period_start"],
                    set_={"calls": QuotaUsage.calls + 1},
                    where=QuotaUsage.calls < cap,
                ).returning(QuotaUsage.calls)
            )
            if reserved is None:
                raise BudgetStop(SOURCE, f"{period}_quota_reached")


def client(
    config: Settings,
    *,
    budget: int,
    reserve: Callable[[], None],
    **kwargs,
) -> JsonClient:
    if not config.justtcg_api_key:
        raise ProviderError(SOURCE, "api_key_required")
    return JsonClient(
        SOURCE,
        BASE,
        config,
        interval=60 / config.justtcg_minute_cap,
        budget=budget,
        headers={"x-api-key": config.justtcg_api_key.get_secret_value()},
        reserve=reserve,
        **kwargs,
    )


def batch(
    http: JsonClient,
    identifiers: list[tuple[str, str]],
    include_history: bool,
) -> dict[tuple[str, str], list[Price]]:
    params = (
        {"include_price_history": "true", "priceHistoryDuration": "30d"}
        if include_history
        else {
            "include_price_history": "false",
        }
    )
    response = object_fields(
        http.request(
            "cards",
            params=params,
            body=[{key: value, "condition": "NM"} for key, value in identifiers],
        )
    )
    if not isinstance(response.get("data"), list):
        raise ProviderError(SOURCE, "cards_batch_schema_changed")
    fetched = datetime.now(UTC)
    requested = set(identifiers)
    result = {}
    for item in response["data"]:
        card = object_fields(item)
        if str(card.get("game", "")).casefold() != "pokemon" or not isinstance(
            card.get("variants"), list
        ):
            continue
        keys = {("cardId", str(card.get("id"))), ("tcgplayerId", str(card.get("tcgplayerId")))}
        for key in requested.intersection(keys):
            if key in result:
                raise ProviderError(SOURCE, "ambiguous_crosswalk_response")
            result[key] = _prices(card["variants"], fetched, include_history)
    return result


def _prices(variants: list, fetched: datetime, history: bool) -> list[Price]:
    prices = []
    for item in variants:
        row = object_fields(item)
        condition = str(row.get("condition", "")).casefold()
        finish = FINISH.get(str(row.get("printing", "")).casefold())
        if condition not in {"nm", "near mint"} or finish is None:
            continue
        provider_id = clean_text(row.get("id"), 130)
        amount, updated = money(row.get("price")), utc_timestamp(row.get("lastUpdated"))
        if amount is not None and row.get("priceStatus", "current") == "current":
            prices.append(
                Price(
                    SOURCE,
                    finish,
                    amount,
                    fetched,
                    fetched,
                    updated,
                    "near_mint",
                    provider_id=provider_id,
                    price_type="market_estimate",
                )
            )
        if history and isinstance(row.get("priceHistory"), list):
            for point in row["priceHistory"]:
                value = object_fields(point)
                when, older_amount = utc_timestamp(value.get("t")), money(value.get("p"))
                if when and when <= fetched and older_amount is not None:
                    prices.append(
                        Price(
                            SOURCE,
                            finish,
                            older_amount,
                            when,
                            fetched,
                            when,
                            "near_mint",
                            "provider_history",
                            provider_id,
                            "market_estimate",
                        )
                    )
    return prices
