"""Handcrafted, synthetic records. The Prism Courier alternate art shares the original's effect."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.config import FIXTURE_NOW
from app.domain import CatalogCard, Event, Price, Standing, fingerprint, parse_deck

# Each tuple defines an invented printing, its category and a synthetic market amount.
CARDS = (
    ("LAB", "001", "Prism Courier", "pokemon", "0.80"),
    ("LAB", "002", "Prism Courier", "pokemon", "2.40"),
    ("LAB", "003", "Granite Drake", "pokemon", "3.25"),
    ("LAB", "004", "Ember Fox", "pokemon", "1.45"),
    ("LAB", "005", "Circuit Owl", "pokemon", "1.10"),
    ("LAB", "006", "Signal Beacon", "trainer", "0.08"),
    ("LAB", "007", "Supply Cache", "trainer", "0.32"),
    ("LAB", "008", "Field Survey", "trainer", "1.20"),
    ("LAB", "009", "Quick Pass", "trainer", "0.65"),
    ("LAB", "010", "Switch Line", "trainer", "0.48"),
    ("LAB", "011", "Route Map", "trainer", "1.75"),
    ("LAB", "012", "Tool Bench", "trainer", "2.50"),
    ("LAB", "013", "Signal Boost", "trainer", "0.95"),
    ("LAB", "P-014", "Soft Light", "trainer", None),
    ("LAB", "015", "Cold Case", "trainer", "0.55"),
    ("LAB", "016", "Water Energy", "energy", "0.05"),
    ("ALT", "007", "Prism Courier", "pokemon", "0.50"),
)
SET_IDS = {"LAB": "f01", "ALT": "f02"}
CARD_DATA = {(row[0], row[1]): row[2:] for row in CARDS}


def catalog() -> list[CatalogCard]:
    return [
        CatalogCard(
            provider="fixture",
            provider_id=f"{SET_IDS[code]}-{number}",
            set_code=SET_IDS[code],
            set_name="Foundry Circuit" if code == "LAB" else "Studio Reprints",
            local_id=number,
            name=name,
            category=group,
            fetched_at=FIXTURE_NOW,
            rarity="Common",
            variants={"normal": True, "reverse": code == "ALT"},
            standard=True,
            expanded=True,
            basic_energy=group == "energy",
        )
        for code, number, name, group, _ in CARDS
    ]


def prices() -> list[tuple[str, Price]]:
    events = []
    for code, number, _, _, amount in CARDS:
        if amount is None:
            continue
        print_id = f"{SET_IDS[code]}-{number}"
        observed = FIXTURE_NOW - timedelta(days=14 if number == "015" else 1)
        events.append(
            (print_id, Price("fixture", "normal", Decimal(amount), observed, observed, observed))
        )
        if print_id in {"f01-001", "f01-006", "f02-007"}:
            prior = observed - timedelta(days=4)
            events.append(
                (
                    print_id,
                    Price(
                        "fixture", "normal", Decimal(amount) + Decimal("0.10"), prior, prior, prior
                    ),
                )
            )
        if code == "ALT":
            events.append(
                (
                    print_id,
                    Price("fixture", "reverse", Decimal("0.20"), observed, observed, observed),
                )
            )
    return events


def deck_payload(index: int) -> dict[str, list[dict]]:
    deck: dict[str, list[dict]] = {"pokemon": [], "trainer": [], "energy": []}

    def add(number: str, count: int, code: str = "LAB") -> None:
        name, group, _ = CARD_DATA[(code, number)]
        row = {"name": name, "count": count, "set": code, "number": number}
        if number == "016":
            row["provider_id"] = "f01-016"
        deck[group].append(row)

    for number in range(6, 14):
        add(f"{number:03d}", 2 if index == 0 and number == 6 else 4)
    if index == 0:
        add("006", 2)
        add("001", 2)
        add("007", 2, "ALT")
    else:
        add("001" if index < 8 else "002", 4)
    add("003", 3)
    add("004" if index % 2 == 0 else "005", 3)
    if 4 <= index < 8:
        add("P-014", 2)
    if 8 <= index:
        add("015", 2)
    if index == 10:
        deck["pokemon"].append({"name": "Prism Courier", "count": 1})
    if index == 11:
        deck["trainer"].append(
            {"name": "Uncatalogued Signal", "count": 1, "set": "ZZZ", "number": "001"}
        )
    count = sum(row["count"] for group in deck.values() for row in group)
    add("016", 60 - count)
    return deck


def tournaments() -> list[tuple[Event, list[Standing]]]:
    events = []
    for group, (day, name, archetype) in enumerate(
        [
            (8, "Foundry Open", "Prism Relay"),
            (15, "Circuit Cup", "Granite Guard"),
            (22, "Night League", "Night Circuit"),
        ]
    ):
        event_id = f"synthetic-{group + 1}"
        event = Event(
            "fixture",
            event_id,
            name,
            "STANDARD",
            datetime(2025, 2, day, 18, tzinfo=UTC),
            8,
            "finished",
            "Synthetic",
        )
        standings = []
        for place in range(1, 9):
            index = group * 4 + place - 1
            payload = deck_payload(index) if place <= 4 else None
            if place == 5:
                payload = deck_payload(group * 4)
                payload["energy"][0]["count"] -= 1
            if place == 6 and group == 1:
                payload = {"pokemon": "not an array"}
            wins, losses, ties = 5 - min(place, 5), min(place, 5) - 1, int(place == 3)
            if group == 2 and place == 3:
                wins, losses = 0, 0
            if group == 2 and place == 4:
                wins = losses = ties = None
            standings.append(
                Standing(
                    fingerprint("fixture", event_id, place),
                    place,
                    wins,
                    losses,
                    ties,
                    archetype,
                    place == 8,
                    parse_deck("fixture", payload, multi=(place == 6 and group == 2)),
                )
            )
        events.append((event, standings))
    return events
