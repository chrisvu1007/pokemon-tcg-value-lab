from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import analytics as q
from app.config import FIXTURE_NOW
from app.db import DatasetError, RefreshLocked, refresh_lock, verify_dataset
from app.domain import Price, parse_deck
from app.fixtures import deck_payload, tournaments
from app.ingest import IngestIssue, Run, run_ingest
from app.models import IngestJob
from app.providers.http import BudgetStop
from app.providers.justtcg import reserve_quota
from app.storage import store_event, store_prices

pytestmark = pytest.mark.postgres


def _table_counts(session):
    return q.one(
        session,
        """
        SELECT (SELECT count(*) FROM tournaments) AS tournaments,
               (SELECT count(*) FROM entries) AS entries,
               (SELECT count(*) FROM decks) AS decks,
               (SELECT count(*) FROM deck_items) AS items,
               (SELECT count(*) FROM source_card_refs) AS refs,
               (SELECT count(*) FROM card_identities) AS identities,
               (SELECT count(*) FROM card_printings) AS printings,
               (SELECT count(*) FROM price_observations) AS prices
    """,
        {},
    )


def test_fresh_migration_counts_and_idempotent_refresh(demo_pg):
    engine, settings = demo_pg
    with Session(engine) as session:
        before = _table_counts(session)
        assert before == dict(
            tournaments=3,
            entries=24,
            decks=24,
            items=194,
            refs=19,
            identities=16,
            printings=17,
            prices=20,
        )
        assert (
            session.scalar(
                text("""
            SELECT COUNT(*) FROM ((SELECT d.id FROM decks d JOIN deck_items i ON i.deck_id = d.id
               WHERE d.validation_status = 'valid' GROUP BY d.id HAVING SUM(i.quantity) <> 60)) wrong
        """)
            )
            == 0
        )
    for _ in range(2):
        rerun = run_ingest(engine, settings)
        assert rerun["status"] == "succeeded"
        assert rerun["counts"]["unchanged_decks"] == 24
        assert rerun["counts"]["inserted_prices"] == 0
    engine.dispose()
    with Session(engine) as session:
        assert _table_counts(session) == before


def test_corrected_upstream_deck_replaces_rows_transactionally(demo_pg):
    engine, _ = demo_pg
    event, original = tournaments()[0]
    revised = deck_payload(0)
    revised["pokemon"] = [row for row in revised["pokemon"] if row["number"] != "004"]
    revised["energy"][0]["count"] += 3
    changed = [replace(original[0], deck=parse_deck("fixture", revised)), *original[1:]]
    with Session(engine) as session, session.begin():
        update = store_event(session, event, changed, FIXTURE_NOW)
        assert update["updated_decks"] == 1 and update["unchanged_decks"] == 7
    with Session(engine) as session:
        got = q.one(
            session,
            """
            SELECT SUM(di.quantity) AS copies, COUNT(*) FILTER (WHERE r.raw_name = 'Ember Fox') AS fox
            FROM deck_items di JOIN source_card_refs r ON r.id = di.source_ref_id WHERE di.deck_id = 1
        """,
            {},
        )
        assert got == {"copies": 60, "fox": 0}


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO deck_items VALUES (1, 999999, 1)",
        "UPDATE deck_items SET quantity = 0 WHERE deck_id = 1",
        "INSERT INTO deck_items SELECT * FROM deck_items LIMIT 1",
        "UPDATE decks SET total_quantity = 59 WHERE id = 1",
        "UPDATE price_observations SET amount = -1 WHERE id = 1",
    ],
)
def test_sql_constraints(demo_pg, statement):
    engine, _ = demo_pg
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(statement))


def test_value_metrics_dates_and_cardinality(demo_pg):
    engine, settings = demo_pg
    filters = q.Filters.from_settings(settings)
    params = filters.sql_params()
    with Session(engine) as session:
        cohort = q.cohort_summary(session, filters)
        assert cohort["valid_decks"] == 12
        assert (cohort["matched_refs"], cohort["distinct_refs"]) == (17, 19)
        assert (cohort["priced_identities"], cohort["mapped_identities"]) == (14, 16)
        assert cohort["mapped_copies"] == 718
        rankings, pagination = q.page(session, q.RANKING_SQL, params, q.RANK_ORDER["value"], 25, 0)
        assert pagination["total"] == 13
        signal = rankings[0]
        assert signal["display_name"] == "Signal Beacon"
        assert signal["value_score"] == 1000
        assert signal["usage_rate"] == 1 and signal["copies_total"] == 48
        assert signal["match_denominator"] == 40 and signal["match_win_rate"] == Decimal("0.675")
        assert (signal["wins"], signal["losses"], signal["ties"]) == (27, 13, 3)
        assert (signal["top_placements"], signal["top_denominator"]) == (6, 12)
        prisms = [r for r in rankings if r["display_name"] == "Prism Courier"]
        assert {(r["decks_with_card"], r["copies_total"]) for r in prisms} == {(8, 32), (4, 16)}
        assert prisms[0]["price"]["provider_card_id"] == "f02-007"
        assert prisms[0]["price_usd"] == Decimal("0.50")
        assert prisms[0]["value_score"].quantize(Decimal("0.001")) == Decimal("133.333")
        assert not {"Water Energy", "Cold Case", "Soft Light"} & {
            row["display_name"] for row in rankings
        }
        count = q.one(
            session,
            f"""
            SELECT COUNT(*) AS rows, COUNT(DISTINCT id) AS identities, MAX(decks_with_card) AS max_support
            FROM ({q.RANKING_SQL}) results
        """,
            params,
        )
        assert (
            count["rows"] == count["identities"] and count["max_support"] <= cohort["valid_decks"]
        )
        early = q.Filters.from_settings(settings, price_as_of=FIXTURE_NOW - timedelta(days=3))
        earlier, _ = q.page(
            session, q.RANKING_SQL, early.sql_params(), q.RANK_ORDER["value"], 25, 0
        )
        assert next(r for r in earlier if r["id"] == signal["id"])["price_usd"] == Decimal("0.18")


def test_deck_replacement_costs_and_plan(demo_pg):
    engine, settings = demo_pg
    params = q.Filters.from_settings(settings).sql_params()
    with Session(engine) as session:
        costs, pages = q.page(session, q.DECKS_SQL, params, "id", 25, 0)
        assert pages["total"] == 12
        assert len({row["id"] for row in costs}) == len(costs)
        assert sum(row["complete_estimate"] is not None for row in costs) == 4
        assert costs[0]["complete_estimate"] == Decimal("48.72")
        partial = next(row for row in costs if row["archetype"] == "Granite Guard")
        assert partial["priced_copies"] == 58 and partial["known_subtotal"] > 0
        assert partial["complete_estimate"] is None
        archetypes = q.rows(session, q.ARCHETYPES_SQL, params)
        prism = next(row for row in archetypes if row["archetype"] == "Prism Relay")
        assert prism["median_complete_cost"] == Decimal("48.195")
        explain = session.execute(
            text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + q.RANKING_SQL), params
        ).scalar_one()
        assert explain[0]["Plan"]["Actual Rows"] == 13


def test_overlap_and_dataset_mode(demo_pg):
    engine, settings = demo_pg
    with refresh_lock(engine), pytest.raises(RefreshLocked):
        run_ingest(engine, settings)
    with Session(engine) as session, pytest.raises(DatasetError, match="differs"):
        verify_dataset(session, "live")


def test_tied_ranking_scores_break_on_stable_identity(demo_pg):
    engine, settings = demo_pg
    with engine.begin() as connection:
        connection.execute(
            text("""
            UPDATE price_observations SET amount = 0.32
            WHERE printing_id IN (
                SELECT id FROM card_printings WHERE provider_card_id IN ('f01-007', 'f01-010')
            )
        """)
        )
    with Session(engine) as session:
        ranking, _ = q.page(
            session,
            q.RANKING_SQL,
            q.Filters.from_settings(settings).sql_params(),
            q.RANK_ORDER["value"],
            25,
            0,
        )
    assert [row["display_name"] for row in ranking[1:3]] == ["Supply Cache", "Switch Line"]
    assert ranking[1]["value_score"] == ranking[2]["value_score"]
    assert ranking[1]["id"] < ranking[2]["id"]


def test_unknown_price_source_time_and_same_day_snapshot_dedup(demo_pg):
    engine, settings = demo_pg
    latest = FIXTURE_NOW - timedelta(hours=1)
    with Session(engine) as session, session.begin():
        printing = session.scalar(
            text("SELECT id FROM card_printings WHERE provider_card_id='f01-006'")
        )
        points = [
            (printing, Price("fixture", "normal", Decimal("0.10"), latest, latest, None)),
            (
                printing,
                Price(
                    "fixture",
                    "normal",
                    Decimal("0.20"),
                    latest + timedelta(minutes=1),
                    latest,
                    latest,
                ),
            ),
        ]
        assert store_prices(session, points) == 1
    with Session(engine) as session:
        params = q.Filters.from_settings(settings).sql_params()
        identity = session.scalar(
            text("SELECT identity_id FROM card_printings WHERE id=:id"), {"id": printing}
        )
        stats = q.one(session, q.CARD_STATS_SQL, {**params, "identity": identity})
        assert stats["price"] is None and stats["price_status"] == "unknown_source_time"
        assert stats["decks_with_card"] == 12


def test_failed_job_records_and_resumes(empty_pg):
    engine, settings = empty_pg
    identity = ("fixture", "catalog", "example")

    def fail():
        raise IngestIssue("example_failure")

    with refresh_lock(engine):
        run = Run(engine, settings, "catalog", "STANDARD")
        run.execute("catalog", lambda: run.job(*identity, fail))
        assert run.finish()["status"] == "partial"
        with run.sessions.begin() as session:
            row = session.get(IngestJob, identity)
            assert row.status == "failed" and row.last_error == "example_failure"
            row.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
        next_run = Run(engine, settings, "catalog", "STANDARD")
        next_run.execute("catalog", lambda: next_run.job(*identity, lambda: None))
        assert next_run.finish()["status"] == "succeeded"
        with next_run.sessions() as session:
            row = session.get(IngestJob, identity)
            assert row.status == "succeeded" and row.attempts == 2 and row.last_error is None


def test_quota_reservation_rolls_back_all_periods(empty_pg):
    engine, settings = empty_pg
    daily_one = settings.model_copy(update={"justtcg_daily_cap": 1})
    sessions = sessionmaker(engine)
    start = datetime(2025, 1, 5, 12, tzinfo=UTC)
    reserve_quota(sessions, daily_one, start)
    with pytest.raises(BudgetStop, match="day_quota_reached"):
        reserve_quota(sessions, daily_one, start + timedelta(minutes=1))
    with sessions() as session:
        assert session.execute(
            text("SELECT calls FROM quota_usage ORDER BY period_type")
        ).scalars().all() == [1, 1, 1]
