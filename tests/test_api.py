import asyncio
import csv
from io import StringIO
from urllib.parse import urlencode

import httpx
import pytest

from app.main import create_app

pytestmark = pytest.mark.postgres


def test_championship_filter(requests, demo_pg):
    from sqlalchemy import text

    engine, _ = demo_pg
    path = "/api/v1/tournaments?important_only=true"
    with engine.begin() as db:
        db.execute(text("UPDATE tournaments SET reported_players=256, platform='in_person'"))
    assert requests(path).json()["data"] == []
    with engine.begin() as db:
        db.execute(
            text("""
            INSERT INTO championships
                (tournament_id,country,tier,division,official,in_person,standings_url,top_n)
            SELECT min(id),'US','regional','masters',true,true,'https://example.org',16
            FROM tournaments WHERE format='STANDARD'
        """)
        )
    assert len(requests(path).json()["data"]) == 1
    for change in (
        "official=false",
        "in_person=false",
        "division='seniors'",
        "country='JP'",
        "tier='local'",
        "standings_url=''",
    ):
        with engine.begin() as db:
            db.execute(text("UPDATE championships SET " + change))
        assert requests(path).json()["data"] == []
        with engine.begin() as db:
            db.execute(
                text("""UPDATE championships SET official=true,in_person=true,
                division='masters',country='US',tier='regional',standings_url='https://example.org'""")
            )
    with engine.begin() as db:
        db.execute(text("UPDATE tournaments SET reported_players=255"))
    assert requests(path).json()["data"] == []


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


def test_recommendation_cost_and_contents(requests):
    path = "/api/v1/recommendations"
    report = requests(path).json()
    result = report["data"]
    assert result["priced_lists"] == 2
    assert requests(path + "?options_only=true").json()["data"]["picks"] == []
    (pick,) = result["picks"]
    assert pick["efficient"] and pick["archetype"] == "Prism Relay"
    assert pick["list_submissions"] == 2
    assert pick["submissions"] == 4 and pick["events"] == 1
    assert 0 < pick["shared_copies"] < 60
    assert sum(item["quantity"] for item in pick["items"]) == 60
    assert sum(
        float(item["unit_price"]) * item["quantity"] for item in pick["items"]
    ) == pytest.approx(float(pick["cost"]))
    budget = f"{float(pick['cost']):.2f}"
    assert requests(path + "?budget=" + budget).json()["data"]["picks"] == [pick]
    for query in [
        "budget=0",
        "price_provider=none",
        "min_support=5",
        "pokemon=Field+Survey",
        "archetype=Night+Circuit",
        "archetype=Granite+Guard",
        "budget=1&mode=performance",
    ]:
        assert requests(path + "?" + query).json()["data"]["picks"] == []
    for query in ["budget=-1", "budget=1.001", "mode=invalid", "limit=0"]:
        assert requests(path + "?" + query).status_code == 422


def test_shortlist_seeks_unpriced_archetypes(demo_pg):
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.quote_shortlist import shortlist

    engine, config = demo_pg
    with Session(engine) as session:
        ids = shortlist(session, config, 10)
        assert len(ids) == 2 and len(set(ids)) == 2
        assert set(
            session.scalars(
                text("""SELECT archetype FROM entries e JOIN decks d
            ON d.entry_id=e.id WHERE d.id=ANY(:ids)"""),
                {"ids": ids},
            )
        ) == {"Granite Guard", "Night Circuit"}


def test_energy_quotes_required_even_for_old_bookmarks(requests, demo_pg):
    from sqlalchemy import text

    engine, _ = demo_pg
    path = "/api/v1/recommendations"
    with engine.begin() as db:
        db.execute(
            text("""DELETE FROM price_observations WHERE printing_id IN
            (SELECT p.id FROM card_printings p JOIN card_identities c ON c.id=p.identity_id
             WHERE c.basic_energy)""")
        )
    assert not requests(path).json()["data"]["picks"]
    assert not requests(path + "?own_basic_energy=true").json()["data"]["picks"]


def test_rotation_protects_shared_core_before_tech(requests, demo_pg):
    from collections import Counter

    from sqlalchemy import text

    from app.recommendations import rotation_risk

    common = Counter({(1, 0): 8, **{(i, 0): 3 for i in range(2, 12)}})
    marks = dict.fromkeys(range(1, 12), "exposed")
    heavy = rotation_risk([(1, 0)], common, 10, marks)
    light = rotation_risk([(i, 0) for i in range(2, 12)], common, 10, marks)
    assert heavy[0] > light[0] and heavy[1] == {1}
    engine, _ = demo_pg
    with engine.begin() as db:
        db.execute(
            text("""UPDATE card_printings SET regulation_mark =
            CASE WHEN name IN ('Circuit Owl','Granite Drake') OR provider_card_id='f01-001'
                 THEN 'H' ELSE 'I' END""")
        )
    path = "/api/v1/recommendations"
    normal, careful = requests(path, path + "?rotation=true")
    pick = careful.json()["data"]["picks"][0]
    assert float(pick["cost"]) > float(normal.json()["data"]["picks"][0]["cost"])
    assert pick["core_exposed"] == 1 and pick["exposed_copies"] == 3
    assert not any(c["name"] == "Circuit Owl" for c in pick["items"])
    assert all(c["exposure"] == "retained" for c in pick["items"] if c["name"] == "Prism Courier")


def test_family_evidence_and_variant_filters(requests, demo_pg):
    from sqlalchemy import text

    engine, _ = demo_pg
    with engine.begin() as db:
        db.execute(text("UPDATE tournaments SET source='limitless'"))
        db.execute(
            text("""UPDATE entries SET archetype=CASE
            WHEN archetype <> 'Prism Relay' THEN 'Basic Box'
            WHEN finish_position IN (1,3) THEN 'Dragapult'
            ELSE 'Dragapult Blaziken' END""")
        )
        db.execute(text("UPDATE card_printings SET regulation_mark='H'"))
    path = "/api/v1/recommendations?family=Dragapult&min_support=4"
    combined, split, variant, summary = requests(
        path,
        path + "&split_variants=true",
        path + "&archetype=Dragapult+Blaziken",
        "/api/v1/archetypes?group_by=family&family=Dragapult",
    )
    assert summary.json()["data"][0]["decks"] == 4
    assert len(combined.json()["data"]["picks"]) == 1
    assert len(split.json()["data"]["picks"]) == 2
    (pick,) = variant.json()["data"]["picks"]
    assert pick["family"] == "Dragapult" and pick["reviewed"]
    assert pick["variant_submissions"] == 2 and pick["submissions"] == 4
    assert float(pick["strength"]) == pytest.approx(5.5 / 7)
    assert float(pick["variant_strength"]) == pytest.approx(5 / 7)
    assert pick["sibling_copies"] == 57
    assert pick["shared_copies"] != pick["sibling_copies"]
    owl = next(c for c in pick["items"] if c["name"] == "Circuit Owl")
    assert owl["variant_core_exposed"] and not owl["core_exposed"]
    assert owl["inclusion"] == 0.5 and owl["variant_inclusion"] == 1
    assert not requests(path + "&archetype=Basic+Box").json()["data"]["picks"]


def test_recommendation_performance_without_prices(requests):
    path = "/api/v1/recommendations?mode=performance&price_provider=none"
    result = requests(path).json()["data"]
    assert result["priced_lists"] == 0
    assert len(result["picks"]) == 3
    assert all(p["cost"] is None and p["efficient"] is None for p in result["picks"])
    (pick,) = requests(path + "&archetype=Prism+Relay&pokemon=circuit+owl").json()["data"]["picks"]
    assert any(item["name"] == "Circuit Owl" for item in pick["items"])
    assert pick["submissions"] == 4
    assert 0 < pick["shared_copies"] < 60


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


@pytest.mark.parametrize("path,valid", [("tournaments/1", 4), ("decks/1", 1)])
def test_detail_scope_on_shared_utc_day(requests, demo_pg, path, valid):
    from sqlalchemy import text

    engine, _ = demo_pg
    with engine.begin() as conn:
        conn.execute(
            text("""UPDATE tournaments SET starts_at = (
            SELECT starts_at FROM tournaments WHERE id=1
        ), quarantined_entries=2 WHERE id=2""")
        )
    report = requests(f"/api/v1/{path}").json()
    assert report["cohort"]["tournaments"] == 1
    assert report["cohort"]["reported_players"] == 8
    assert report["cohort"]["quarantined_entries"] == 0
    assert report["cohort"]["valid_decks"] == valid
    assert requests("/api/v1/tournaments").json()["cohort"]["tournaments"] == 3


def test_usage_without_prices_matches_card_details_and_keeps_denominator(requests):
    base = "/api/v1/rankings/usage?min_support=1&include_basic_energy=true"
    regular, disabled, detail, searched, first, second, past = requests(
        base,
        base + "&price_provider=none",
        "/api/v1/cards/1/stats",
        base + "&name=sIgNaL",
        base + "&limit=1",
        base + "&limit=1&offset=1",
        base + "&offset=100",
    )
    rows = disabled.json()["data"]
    assert rows == regular.json()["data"]
    assert len(rows) == disabled.json()["cohort"]["mapped_identities"] == 16
    assert sum(row["copies_total"] for row in rows) == disabled.json()["cohort"]["mapped_copies"]
    assert rows == sorted(
        rows, key=lambda row: (-row["decks_with_card"], -row["copies_total"], row["id"])
    )
    assert first.json()["data"] + second.json()["data"] == rows[:2]
    assert past.json()["data"] == [] and past.json()["pagination"]["total"] == len(rows)
    card = next(row for row in rows if row["id"] == 1)
    assert {k: detail.json()["data"][k] for k in card} == card
    assert searched.json()["data"] == [r for r in rows if "signal" in r["display_name"].lower()]
    assert searched.json()["data"] and searched.json()["cohort"]["valid_decks"] == 12
    assert all("price" not in r and r["decks_with_card"] <= 12 for r in rows)


def test_usage_export_and_filters(requests):
    base = "/api/v1/rankings/usage"
    query = "?sort=copies&limit=2&min_support=1&price_provider=none"
    page, export, invalid, excluded, empty, archetypes = requests(
        base + query,
        base + ".csv" + query,
        base + "?sort=price",
        base + "?min_support=13",
        base + ".csv?name=%25",
        "/api/v1/archetypes",
    )
    assert invalid.status_code == 422 and excluded.json()["data"] == []
    rows = list(csv.DictReader(StringIO(export.text)))
    assert len(rows) == 2 and rows[0]["eligible_decks"] == "12"
    assert rows[0]["data_mode"] == "fixture" and rows[0]["sort"] == "copies"
    assert int(export.headers["x-total-count"]) == page.json()["pagination"]["total"]
    assert [int(row["id"]) for row in rows] == [r["id"] for r in page.json()["data"]]
    assert "price_usd" not in rows[0]
    assert empty.text.startswith("data_mode,") and len(empty.text.splitlines()) == 1
    a = archetypes.json()["data"][0]

    narrowed = requests(
        base + "?" + urlencode({"archetype": a["archetype"], "sort": "win_rate", "min_support": 1})
    ).json()
    assert narrowed["cohort"]["valid_decks"] == a["decks"] < 12
    assert narrowed["data"] and all(r["decks_with_card"] <= a["decks"] for r in narrowed["data"])


def test_quality_mapping_totals(requests):
    report = requests("/api/v1/quality").json()
    c = report["cohort"]
    reasons = report["data"]["unresolved_reasons"]
    assert sum(row["copies"] for row in reasons) == c["copies_total"] - c["mapped_copies"]
    assert sum(row["distinct_refs"] for row in reasons) == c["distinct_refs"] - c["matched_refs"]
    assert 0 < c["fully_mapped_decks"] < c["valid_decks"]
    assert float(c["full_mapping_coverage"]) == pytest.approx(c["fully_mapped_decks"] / 12)
    empty = requests("/api/v1/quality?format=EXPANDED").json()["cohort"]
    assert empty["fully_mapped_decks"] == 0 and empty["full_mapping_coverage"] is None


def test_usage_query_matches_separate_queries(demo_pg):
    from sqlalchemy.orm import Session

    from app import analytics as q
    from app.schemas import Cohort

    engine, config = demo_pg
    with Session(engine) as db:
        for options, name, offset in (
            ({}, None, 0),
            ({"archetype": "Granite Guard", "min_support": 1}, "signal", 1),
            ({"price_provider": "none"}, None, 999),
            ({"format": "EXPANDED"}, None, 0),
        ):
            filters = q.Filters.from_settings(config, **options)
            expected = q.cohort_summary(db, filters)
            for sort, order in q.USAGE_ORDER.items():
                rows, paging = q.page(
                    db,
                    q.COHORT + q.STATS + q.USAGE_SELECT,
                    {**filters.sql_params(), "name": name},
                    order,
                    4,
                    offset,
                )
                data, page, cohort = q.usage_page(db, filters, sort, name, 4, offset)
                assert (data, page) == (rows, paging)
                assert Cohort.model_validate(cohort) == Cohort.model_validate(expected)


def test_card_profile_groups_count_decks_including_absences(requests):
    page = requests("/api/v1/rankings/usage?min_support=1").json()
    row = next(card for card in page["data"] if card["decks_with_card"] < 12)
    url = f"/api/v1/cards/{row['id']}"
    profile, standalone, empty = requests(url, url + "/stats", url + "?format=EXPANDED")
    stats = profile.json()["data"]["stats"]
    assert stats == standalone.json()["data"]
    groups = stats["archetype_usage"]
    assert len(groups) == 3 and all(group["decks"] == 4 for group in groups)
    assert sum(group["decks_with_card"] for group in groups) == row["decks_with_card"]
    assert empty.json()["data"]["stats"]["archetype_usage"] == []


def test_collection_history_is_observed_at_run_time(requests, demo_pg):
    from sqlalchemy import text

    from app.ingest import run_ingest

    engine, config = demo_pg
    url = "/api/v1/collection/history"
    first = requests(url).json()["data"][0]
    assert first["coverage"] == dict(
        tournaments=3,
        valid_decks=12,
        fully_mapped_decks=10,
        distinct_refs=19,
        matched_refs=17,
        copies_total=720,
        mapped_copies=718,
    )
    with engine.begin() as conn:
        conn.execute(text("UPDATE entries SET eligible=false"))
    result = run_ingest(engine, config, "tournaments", "EXPANDED")
    assert result["checkpoint"]["coverage"]["copies_total"] == 0
    run_ingest(engine, config, "resolve")
    latest = requests(url + "?limit=1").json()
    assert latest["pagination"]["total"] == 2
    assert latest["data"][0]["coverage"]["valid_decks"] == 0
    assert requests(url + "?offset=1").json()["data"] == [first]
    assert requests(url + "?format=EXPANDED").json()["pagination"]["total"] == 1
    with engine.begin() as conn:
        conn.execute(text('UPDATE ingest_runs SET checkpoint=\'{"format":"STANDARD"}\''))
    assert requests(url).json()["data"][0]["coverage"] is None
    assert requests(url + "?format=bad").status_code == 422
