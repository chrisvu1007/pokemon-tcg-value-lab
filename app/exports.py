import csv
from collections.abc import Iterable, Mapping
from io import StringIO
from typing import Any

from app.analytics import Filters

RANK_COLUMNS = (
    "data_mode",
    "start_utc",
    "end_utc_exclusive",
    "format",
    "min_event_players",
    "archetype",
    "min_support",
    "top_k",
    "include_basic_energy",
    "price_as_of",
    "price_floor_usd",
    "price_max_age_days",
    "eligible_decks",
    "id",
    "display_name",
    "category",
    "decks_with_card",
    "usage_rate",
    "copies_total",
    "match_win_rate",
    "match_denominator",
    "value_score",
    "price_usd",
    "price_provider",
    "market",
    "currency",
    "variant",
    "condition",
    "price_type",
    "provider_card_id",
    "price_observed_at",
    "price_provider_as_of",
    "origin",
    "basis",
)


def safe_cell(value: Any) -> Any:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def ranking_records(
    records: Iterable[Mapping],
    mode: str,
    filters: Filters,
    eligible_decks: int,
) -> list[dict]:
    prefix = {
        "data_mode": mode,
        "start_utc": filters.start,
        "end_utc_exclusive": filters.end,
        "format": filters.format,
        "min_event_players": filters.min_event_players,
        "archetype": filters.archetype,
        "min_support": filters.min_support,
        "top_k": filters.top_k,
        "include_basic_energy": filters.include_basic_energy,
        "price_as_of": filters.price_as_of.isoformat(),
        "price_floor_usd": filters.price_floor_usd,
        "price_max_age_days": filters.price_max_age_days,
        "eligible_decks": eligible_decks,
    }
    result = []
    for row in records:
        price = row["price"]
        combined = {
            **prefix,
            **row,
            **{
                key: price[key]
                for key in (
                    "market",
                    "currency",
                    "variant",
                    "condition",
                    "price_type",
                    "provider_card_id",
                    "origin",
                    "basis",
                )
            },
            "price_provider": price["provider"],
            "price_observed_at": price["observed_at"],
            "price_provider_as_of": price["provider_as_of"],
        }
        result.append({key: safe_cell(combined.get(key)) for key in RANK_COLUMNS})
    return result


def rankings_csv(records: list[dict], mode: str, filters: Filters, eligible_decks: int) -> str:
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=RANK_COLUMNS)
    writer.writeheader()
    writer.writerows(ranking_records(records, mode, filters, eligible_decks))
    return stream.getvalue()


def usage_csv(report: dict, sort: str, name: str | None) -> str:
    filters = report["filters"]
    cohort = report["cohort"]
    scope = {
        "data_mode": report["data_mode"],
        "start_utc": filters.start,
        "end_utc_exclusive": filters.end,
        "format": filters.format,
        "min_event_players": filters.min_event_players,
        "archetype": filters.archetype,
        "min_support": filters.min_support,
        "top_k": filters.top_k,
        "include_basic_energy": filters.include_basic_energy,
        "eligible_decks": cohort["valid_decks"],
        "fully_mapped_decks": cohort["fully_mapped_decks"],
        "copy_mapping_coverage": cohort["copy_mapping_coverage"],
        "mapping_coverage": cohort["mapping_coverage"],
        "sort": sort,
        "name_filter": name,
        **report["pagination"],
    }
    fields = [
        *scope,
        "id",
        "display_name",
        "category",
        "basic_energy",
        "decks_with_card",
        "usage_rate",
        "copies_total",
        "avg_copies_when_included",
        "event_count_with_card",
        "decks_with_record",
        "record_coverage",
        "wins",
        "losses",
        "ties",
        "match_denominator",
        "match_win_rate",
        "top_placements",
        "top_denominator",
        "top_k_rate",
    ]
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    for row in report["data"]:
        values = {**scope, **row}
        writer.writerow({key: safe_cell(values[key]) for key in fields})
    return stream.getvalue()
