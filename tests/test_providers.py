import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from app.config import Settings
from app.providers import http as network
from app.providers import justtcg, limitless, tcgdex
from app.providers.http import BudgetStop, JsonClient, ProviderError, retry_after_seconds


def test_http_retries_and_rate_budget(monkeypatch):
    clock = [0.0]
    waits = []
    statuses = iter((429, 503, 200))
    counters = []

    def wait(seconds):
        waits.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(network, "monotonic", lambda: clock[0])
    monkeypatch.setattr(network, "sleep", wait)
    mock = httpx.MockTransport(
        lambda _: httpx.Response(
            next(statuses), json={"amount": 1.57}, headers={"Retry-After": "3"}
        ),
    )
    with JsonClient(
        "mock",
        "https://example.com/",
        Settings(),
        interval=0,
        budget=3,
        transport=mock,
        record=counters.append,
    ) as client:
        assert client.request("cards") == {"amount": Decimal("1.57")}
        with pytest.raises(BudgetStop):
            client.request("cards")
    assert waits == [3, 3]
    assert counters == ["requests", "requests", "retries", "requests", "retries"]


def test_http_fatal_no_retry_and_safe_code():
    mock = httpx.MockTransport(lambda _: httpx.Response(401, text="upstream secret or identity"))
    with JsonClient(
        "mock", "https://example.com/", Settings(), interval=0, budget=9, transport=mock
    ) as client:
        with pytest.raises(ProviderError, match="^mock:http_error:401$"):
            client.request("cards")
        assert client.calls == 1


def test_one_unavailable_card_does_not_stop_unrelated_catalog_requests():
    statuses = iter((503, 200))
    config = Settings(request_attempts=1)
    mock = httpx.MockTransport(lambda _: httpx.Response(next(statuses), json={"id": "other"}))
    with JsonClient(
        "mock", "https://example.com/", config, interval=0, budget=3, transport=mock
    ) as client:
        with pytest.raises(ProviderError, match="503"):
            client.request("card/first")
        assert client.request("card/other") == {"id": "other"}


def test_retry_after_http_date_and_reported_quota():
    now = datetime(2025, 1, 1, tzinfo=UTC)
    assert (
        retry_after_seconds(httpx.Headers({"Retry-After": "Wed, 01 Jan 2025 00:00:09 GMT"}), now)
        == 9
    )
    assert retry_after_seconds(httpx.Headers({"RateLimit": '"50-in-5min"; r=0; t=230'}), now) == 230
    assert (
        retry_after_seconds(httpx.Headers({"RateLimit": '"50-in-5min"; r=49; t=230'}), now) is None
    )


def test_limitless_terminates_on_repeated_pages():
    calls = []
    listing = [
        {
            "id": str(i),
            "game": "PTCG",
            "format": "STANDARD",
            "players": 8,
            "date": "2025-01-01T00:00:00Z",
        }
        for i in range(50)
    ]

    def handle(request):
        calls.append(request.url.params["page"])
        return httpx.Response(200, json=listing)

    with JsonClient(
        "limitless",
        limitless.BASE,
        Settings(),
        interval=0,
        budget=5,
        transport=httpx.MockTransport(handle),
    ) as client:
        pages = list(limitless.listing_pages(client, "STANDARD", 5))
    assert [len(items) for _, items in pages] == [50]
    assert calls == ["1", "2"]


def test_limitless_rejects_schema_drift():
    mock = httpx.MockTransport(lambda _: httpx.Response(200, json={"unexpected": []}))
    with JsonClient(
        "limitless", limitless.BASE, Settings(), interval=0, budget=5, transport=mock
    ) as client:
        with pytest.raises(ProviderError, match="listing_not_array"):
            list(limitless.listing_pages(client, "STANDARD", 1))


def test_standings_use_final_placing_and_quarantine_missing_and_duplicate_players():
    starts = datetime(2025, 1, 1, tzinfo=UTC)
    details = {
        "id": "event",
        "game": "PTCG",
        "format": "STANDARD",
        "name": "Example event",
        "players": 4,
        "date": starts.isoformat(),
        "isPublic": True,
        "platform": "PTCGL",
    }
    data = [
        {
            "player": "unused-private-handle",
            "name": "unused-name",
            "country": "US",
            "placing": 1,
            "record": {"wins": 4, "losses": 1, "ties": 2},
            "drop": None,
            "deck": {"name": "Example archetype"},
            "decklist": {
                "energy": [{"name": "Water Energy", "set": "ABC", "number": "007", "count": 60}]
            },
        },
        {"player": "duplicate", "placing": 2},
        {"player": "duplicate", "placing": 3},
        {"name": "unkeyed", "placing": 4},
    ]
    mock = httpx.MockTransport(
        lambda req: httpx.Response(200, json=details if req.url.path.endswith("details") else data)
    )
    with JsonClient(
        "limitless", limitless.BASE, Settings(), interval=0, budget=4, transport=mock
    ) as client:
        event, standings, quarantined, reason, diagnostics = limitless.inspect_event(
            client,
            limitless.Listing("event", starts, 4),
            "STANDARD",
            starts + timedelta(hours=9),
            4,
        )
    assert event.completion == "inferred_finished"
    assert reason is None and quarantined == 3 and diagnostics["with_decklists"] == 1
    assert len(standings) == 1
    assert len(standings[0].key) == 64 and standings[0].deck.status == "valid"
    retained = json.dumps(asdict(standings[0]))
    assert all(
        value not in retained for value in ("unused-private-handle", "unused-name", "country")
    )


def test_tcgdex_exact_metadata_and_usd_variant_timestamps():
    now = datetime(2025, 1, 1, tzinfo=UTC)
    payload = {
        "id": "set-007",
        "localId": "007",
        "name": "Water Energy",
        "category": "Energy",
        "energyType": "Normal",
        "set": {"id": "set", "name": "Sample set"},
        "legal": {"standard": True},
        "pricing": {
            "tcgplayer": {
                "unit": "USD",
                "updated": "2025-01-01T00:00:00Z",
                "holofoil": {"marketPrice": 1.75, "productId": 123},
                "normal": {"marketPrice": 0},
            },
            "cardmarket": {"unit": "EUR", "normal": {"marketPrice": 10}},
        },
    }
    card = tcgdex.parse_card(payload, "set-007", now)
    assert card.basic_energy and card.standard and card.local_id == "007"
    points = tcgdex.market_prices(payload, now)
    assert [(p.variant, p.amount, p.provider_as_of, p.provider_id) for p in points] == [
        ("holo", Decimal("1.7500"), now, "123"),
    ]
    payload["pricing"]["tcgplayer"]["unit"] = "EUR"
    assert tcgdex.market_prices(payload, now) == []


def test_justtcg_posts_reviewed_identifier_and_keeps_original_history_times():
    hit = []

    def handle(request):
        hit.append((request.method, json.loads(request.content)))
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "known-card",
                        "game": "Pokemon",
                        "tcgplayerId": "321",
                        "variants": [
                            {
                                "id": "known-card-normal",
                                "condition": "Near Mint",
                                "printing": "Normal",
                                "price": "0.17",
                                "lastUpdated": 1735689600,
                                "priceHistory": [{"p": 0.19, "t": 1735603200}],
                            },
                            {"condition": "Damaged", "printing": "Normal", "price": 0.01},
                        ],
                    },
                    {"id": "unknown", "game": "Pokemon", "variants": []},
                ]
            },
        )

    with JsonClient(
        "justtcg",
        justtcg.BASE,
        Settings(),
        interval=0,
        budget=1,
        transport=httpx.MockTransport(handle),
    ) as client:
        result = justtcg.batch(client, [("tcgplayerId", "321")], True)
    assert hit == [("POST", [{"tcgplayerId": "321", "condition": "NM"}])]
    snapshot, history = result["tcgplayerId", "321"]
    assert snapshot.origin == "snapshot" and snapshot.condition == "near_mint"
    assert history.origin == "provider_history"
    assert history.observed_at == datetime(2024, 12, 31, tzinfo=UTC)
