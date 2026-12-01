import asyncio
import csv
from io import StringIO

import httpx
import pytest

from app.main import create_app

pytestmark = pytest.mark.postgres


@pytest.fixture
def requests(demo_pg, monkeypatch):
    engine, config = demo_pg

    def prohibited(*args, **kwargs):
        pytest.fail("GET attempted to query an upstream provider")

    monkeypatch.setattr(httpx.Client, "request", prohibited)
    app = create_app(config, engine=engine)

    def get(*paths):
        async def collect():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test"
            ) as client:
                return [await client.get(path) for path in paths]

        result = asyncio.run(collect())
        return result[0] if len(result) == 1 else result

    return get


def test_routes_with_details_and_sanitized_payloads(requests):
    paths = [
        "/health/live",
        "/health/ready",
        "/",
        "/methodology",
        "/docs",
        "/openapi.json",
        "/api/v1/tournaments",
        "/api/v1/tournaments/1",
        "/api/v1/cards",
        "/api/v1/cards/1",
        "/api/v1/cards/1/stats",
        "/api/v1/cards/1/prices",
        "/api/v1/decks",
        "/api/v1/decks/1",
        "/api/v1/archetypes",
        "/api/v1/quality",
    ]
    responses = requests(*paths)
    assert [
        (path, res.status_code)
        for path, res in zip(paths, responses, strict=True)
        if res.status_code != 200
    ] == []
    for response in responses[6:]:
        assert response.json()["data_mode"] == "fixture"
        assert response.json()["sources"] == [
            {"name": "Handcrafted synthetic fixtures", "url": None}
        ]
        assert '"source_key"' not in response.text and '"player"' not in response.text
    history = responses[11].json()["data"]
    assert len(history) == 5 and len({row["printing_id"] for row in history}) == 2
    assert all(row["origin"] == "snapshot" for row in history)


def test_api_404_422_and_empty_window(requests):
    missing, bad, inverted, bad_currency, wrong_provider, wrong_sort, empty = requests(
        "/api/v1/cards/99999",
        "/api/v1/decks?limit=101",
        "/api/v1/quality?start=2025-06-01&end=2025-05-01",
        "/api/v1/quality?currency=EUR",
        "/api/v1/quality?price_provider=tcgdex",
        "/api/v1/rankings/value?sort=unsupported",
        "/api/v1/rankings/value?start=2020-01-01&end=2020-01-02",
    )
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "not_found"
    assert all(
        item.status_code == 422
        for item in (bad, inverted, bad_currency, wrong_provider, wrong_sort)
    )
    assert empty.status_code == 200 and empty.json()["data"] == []
    assert (
        empty.json()["cohort"]["valid_decks"] == 0
        and empty.json()["cohort"]["price_coverage"] is None
    )


def test_csv_scope_and_pages(requests):
    one, two, past, csv_response = requests(
        "/api/v1/rankings/value?limit=1",
        "/api/v1/rankings/value?limit=1&offset=1",
        "/api/v1/rankings/value?limit=1&offset=90",
        "/api/v1/rankings/value.csv?limit=1",
    )
    assert one.json()["data"][0]["id"] != two.json()["data"][0]["id"]
    assert past.json()["data"] == []
    assert past.json()["pagination"]["total"] == one.json()["pagination"]["total"]
    assert csv_response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(StringIO(csv_response.text)))
    assert len(rows) == 1
    assert rows[0]["display_name"] == one.json()["data"][0]["display_name"] == "Signal Beacon"
    assert rows[0]["data_mode"] == "fixture" and rows[0]["eligible_decks"] == "12"
    assert rows[0]["market"] == "synthetic" and rows[0]["start_utc"] == "2025-02-01"


def test_filtered_price_exclusions(requests):
    disabled, only_unpriced, energy, zero_record = requests(
        "/api/v1/rankings/value?price_provider=none",
        "/api/v1/cards?unpriced=true",
        "/api/v1/rankings/value?include_basic_energy=true",
        "/api/v1/cards/6/stats?start=2020-01-01&end=2020-01-02",
    )
    assert disabled.json()["data"] == []
    assert {card["display_name"] for card in only_unpriced.json()["data"]} == {
        "Soft Light",
        "Cold Case",
    }
    assert any(card["basic_energy"] for card in energy.json()["data"])
    zero = zero_record.json()["data"]
    assert (
        zero["usage_rate"] is None
        and zero["match_win_rate"] is None
        and zero["match_denominator"] == 0
    )
