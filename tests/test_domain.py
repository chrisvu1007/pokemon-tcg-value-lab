from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.domain import money, name_key, parse_deck, utc_timestamp
from app.exports import safe_cell
from app.fixtures import deck_payload
from app.resolver import collector_key, same_card_name


def test_collector_and_name_normalization():
    assert collector_key(" 001 ", False) == "001"
    assert collector_key(" 001 ", True) == "1"
    assert collector_key("TG01", True) == "tg01"
    assert collector_key("P-014", True) == "p-014"
    assert name_key("  Ember   Fox ") == "ember fox"
    assert name_key("Pokémon ex") != name_key("Pokémon EX")


def test_deck_totals_duplicate_art_and_missing_identifiers():
    deck = parse_deck("fixture", deck_payload(0))
    assert deck.status == "valid"
    assert deck.total == 60
    assert [n for ref, n in deck.lines if ref.name == "Signal Beacon"] == [4]
    assert [n for ref, n in deck.lines if ref.name == "Prism Courier"] == [2, 2]
    other = parse_deck("fixture", deck_payload(10))
    assert other.status == "valid"
    assert sum(n for ref, n in other.lines if ref.number is None) == 1


def test_confirmed_basic_energy_spelling_requires_same_fixed_type_and_metadata():
    assert same_card_name("limitless", "Grass Energy", "Basic Grass Energy", True)
    assert not same_card_name("limitless", "Grass Energy", "Basic Fire Energy", True)
    assert not same_card_name("limitless", "Grass Energy", "Basic Grass Energy", False)
    assert not same_card_name("limitless", "Other Energy", "Basic Other Energy", True)


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        (None, "missing"),
        ([], "multi_deck"),
        ({"pokemon": []}, "wrong_size"),
        ({"pokemon": [{"name": "Bad", "count": True}]}, "malformed"),
        ({"unexpected": []}, "malformed"),
    ],
)
def test_invalid_deck_preserves_classification(payload, status):
    assert parse_deck("fixture", payload).status == status


def test_time_money_and_csv_cells():
    stamp = datetime(2025, 1, 1, tzinfo=UTC)
    assert utc_timestamp("2024-12-31T18:00:00-06:00") == stamp
    assert utc_timestamp(1735689600000) == utc_timestamp(1735689600) == stamp
    assert utc_timestamp("2025-01-01T00:00:00") is None
    assert money("1.23456") == Decimal("1.2346")
    assert all(money(value) is None for value in [None, True, "NaN", "Infinity", -1, 0, "0.000001"])
    assert safe_cell(" =SUM(A1)") == "' =SUM(A1)"
    assert safe_cell(10) == 10


def test_mode_and_quota_config_guard():
    with pytest.raises(ValidationError):
        Settings(data_mode="live", price_provider="fixture")
    with pytest.raises(ValidationError):
        Settings(data_mode="live", app_env="production", enable_public_live_data=False)
    with pytest.raises(ValidationError):
        Settings(justtcg_monthly_cap=1001)
    assert Settings(data_mode="live", price_provider=None, app_env="local").provider == "none"
