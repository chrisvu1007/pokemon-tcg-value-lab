from decimal import Decimal

from app.collection import aliases
from app.recommendations import purchase_cost


def test_print_matches():
    _, prints = aliases()
    assert "sv06-200" in prints["sv06-130"]
    assert "sv08.5-165" in prints["sv06-130"]
    assert "me01-054" not in prints.get("sv06-080", [])


def test_no_double_credit_across_printings():
    cards = [(1, 2), (2, 1), (3, 1)]
    prices = [Decimal("1.50"), None, Decimal("0.30")]
    owned = {1: 2}
    result = purchase_cost(cards, prices, owned, {2: 1})
    assert result["allocation"] == {1: 1, 2: 1, 3: 0}
    assert result["cost"] == Decimal("1.80")
    assert result["priced_copies"] == 2
    assert owned == {1: 2}
    assert purchase_cost(cards, prices, {}, {})["cost"] is None
    assert purchase_cost(cards, prices, {1: 8, 3: 1}, {2: 1})["cost"] == 0
