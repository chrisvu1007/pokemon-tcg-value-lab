from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import discovery, ingest, live, pricing
from app.config import Settings
from app.domain import CatalogCard, Event, Standing, parse_deck
from app.ingest import last_completed_cutoff, run_ingest
from app.providers import http, tcgdex
from app.resolver import Rules, resolve_refs, store_card
from app.storage import store_event

pytestmark = pytest.mark.postgres
START = datetime(2026, 12, 1, 12, tzinfo=UTC)


class Clock(datetime):
    now_utc = START

    @classmethod
    def now(cls, tz=None):
        return cls.now_utc


@pytest.fixture
def private(empty_pg, monkeypatch):
    engine, settings = empty_pg
    for module in (live, ingest, tcgdex, http, pricing, discovery):
        monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(Clock, "now_utc", START)
    monkeypatch.setattr(Settings, "analytics_now", lambda self: Clock.now_utc)
    monkeypatch.setattr(http, "sleep", lambda _: None)
    monkeypatch.setattr(http, "monotonic", lambda: 0)

    def offline(*args, **kwargs):
        pytest.fail("Unmocked provider request")

    monkeypatch.setattr(httpx.Client, "request", offline)
    config = settings.model_copy(update={"data_mode": "live", "price_provider": "tcgdex"})
    return engine, config


def seed_printings(engine, config, count=25):
    rules = Rules.load(config.config_dir)
    cards = []
    with Session(engine) as session, session.begin():
        for i in range(1, count + 1):
            name = f"Sample {i}"
            cards.append(dict(name=name, set="SVI", number=str(i), count=1))
            store_card(
                session,
                rules,
                CatalogCard(
                    "tcgdex", f"sv01-{i}", "sv01", "Sample", str(i), name, "trainer", START
                ),
            )
        cards[0]["count"] += 60 - count
        deck = parse_deck("limitless", {"trainer": cards})
        event = Event(
            "limitless", "sample", "Example", "STANDARD", START - timedelta(days=1), 8, "finished"
        )
        store_event(session, event, [Standing("one", 1, 2, 0, 0, None, False, deck)], START)
        resolve_refs(session, rules)


def quote(key, priced=True):
    return httpx.Response(
        200,
        json={
            "id": key,
            "name": "Sample " + key.split("-")[1],
            "localId": key.split("-")[1],
            "category": "Trainer",
            "set": {"id": "sv01", "name": "Sample"},
            "pricing": {
                "tcgplayer": {
                    "unit": "USD",
                    "updated": Clock.now_utc.isoformat(),
                    "normal": {"marketPrice": 1} if priced else {},
                }
            },
        },
    )


def test_energy_equivalents_and_special_energy(private):
    engine, config = private
    rules = Rules.load(config.config_dir)
    with Session(engine) as session, session.begin():
        for key, name in [
            ("mee-013", "Basic Psychic Energy"),
            ("xy12-95", "Psychic Energy"),
            ("sv10.5w-086", "Ignition Energy"),
        ]:
            set_id, number = key.split("-")
            card = tcgdex.parse_card(
                {
                    "id": key,
                    "name": name,
                    "localId": number,
                    "category": "Energy",
                    "energyType": "Normal",
                    "set": {"id": set_id, "name": "Sample"},
                },
                key,
                START,
            )
            store_card(session, rules, card)
        energy = session.execute(
            text("""SELECT c.basic_energy, count(*) FROM card_printings p
            JOIN card_identities c ON p.identity_id=c.id GROUP BY c.id ORDER BY c.basic_energy""")
        ).all()
        assert energy == [(False, 1), (True, 2)]


def test_private_deck_quotes_cache_and_scope(private, monkeypatch):
    import asyncio

    from app.main import create_app

    engine, config = private
    seed_printings(engine, config, 3)
    with engine.begin() as conn:
        conn.execute(text("UPDATE entries SET archetype='Demo'"))
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path)
        return quote(path.split("/")[-1])

    monkeypatch.setattr(httpx.Client, "request", respond)
    config = config.model_copy(
        update={
            "allow_deck_quotes": True,
            "price_provider": "none",
            "max_price_calls": 2,
            "min_support": 1,
        }
    )
    app = create_app(config, engine=engine)

    async def check():
        base = "http://127.0.0.1:18165"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=base
        ) as client:
            path = "/api/v1/recommendations"
            url = path + "/1/quote"
            headers = {"origin": base, "x-deck-quote": "refresh"}
            assert (await client.post(url)).status_code == 403
            assert (await client.post(path + "/999/quote", headers=headers)).json()["counts"][
                "price_requests"
            ] == 0
            assert (await client.get(path)).json()["data"]["picks"] == []
            assert not calls
            assert (await client.post(url, headers=headers)).json()["status"] == "partial"
            assert len(calls) == 2
            assert (await client.get(path)).json()["data"]["picks"] == []
            assert (await client.post(url, headers=headers)).json()["counts"]["price_requests"] == 1
            assert (await client.post(url, headers=headers)).json()["counts"]["price_requests"] == 0
            assert len(set(calls)) == len(calls) == 3
            assert float((await client.get(path)).json()["data"]["picks"][0]["cost"]) == 60
            Clock.now_utc += timedelta(days=8)
            assert (await client.get(path)).json()["data"]["picks"] == []
            assert (await client.post(url, headers=headers)).json()["counts"]["price_requests"] == 2

    asyncio.run(check())


def test_prices_rotate_across_days(private, monkeypatch):
    engine, config = private
    seed_printings(engine, config)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path.split("/")[-1])
        return quote(calls[-1])

    monkeypatch.setattr(httpx.Client, "request", respond)
    day1 = run_ingest(engine, config, "prices")
    Clock.now_utc += timedelta(days=1)
    day2 = run_ingest(engine, config, "prices")
    assert len(set(calls[:20])) == 20
    assert len(set(calls[:25])) == 25
    assert day1["status"] == "partial" and day1["counts"]["price_remaining"] == 5
    assert day2["status"] == "succeeded" and day2["counts"]["price_remaining"] == 0
    assert day2["counts"]["price_attempted"] == 5
    assert day2["counts"]["price_min_daily_calls"] == 4
    run_ingest(engine, config, "prices")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM price_observations")) == len(calls) == 25


def test_daily_prices_keep_validity_skip_duplicates_and_leave_gaps(private, monkeypatch):
    engine, config = private
    config = config.model_copy(update={"price_collect_daily": True})
    seed_printings(engine, config, 1)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path)
        # A new observation is legitimate even when the provider timestamp is unchanged.
        result = quote(path.split("/")[-1]).json()
        result["pricing"]["tcgplayer"]["updated"] = START.isoformat()
        return httpx.Response(200, json=result)

    monkeypatch.setattr(httpx.Client, "request", respond)
    for day in (0, 1, 3):
        Clock.now_utc = START + timedelta(days=day)
        counts = run_ingest(engine, config, "prices")["counts"]
        assert counts["price_newly_priced"] == counts["price_requests"] == 1
        assert counts["price_daily_sample_shortfall"] == 0
        Clock.now_utc += timedelta(hours=1)
        assert run_ingest(engine, config, "prices")["counts"]["price_requests"] == 0
    assert len(calls) == 3
    with engine.connect() as conn:
        days = conn.scalars(text("SELECT snapshot_day FROM price_observations ORDER BY 1")).all()
    assert days == [(START + timedelta(days=day)).date() for day in (0, 1, 3)]


def test_daily_prices_rotate_under_cap_and_preserve_retry_delay(private, monkeypatch):
    engine, config = private
    config = config.model_copy(update={"price_collect_daily": True, "max_price_calls": 1})
    seed_printings(engine, config, 3)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path.split("/")[-1])
        return quote(calls[-1], priced=calls[-1] != "sv01-1")

    monkeypatch.setattr(httpx.Client, "request", respond)
    for hour in (0, 12, 13, 14, 24, 25, 26, 36, 37, 38):
        Clock.now_utc = START + timedelta(hours=hour)
        counts = run_ingest(engine, config, "prices")["counts"]
        assert counts["price_requests"] <= 1
        assert counts["price_daily_sample_shortfall"] == 2
    # The first miss defers for 24 hours even though UTC midnight intervenes.
    # After a second miss it defers for 48 hours while successful cards rotate.
    assert calls == ["sv01-1", "sv01-2", "sv01-3", "sv01-1", "sv01-2", "sv01-3"]


def listing(i, starts=START - timedelta(days=1)):
    return dict(id=str(i), date=starts.isoformat(), game="PTCG", format="STANDARD", players=8)


def mock_events(monkeypatch, events):
    seen = []

    def respond(self, method, path, params=None, **kwargs):
        if path == "tournaments":
            start = (params["page"] - 1) * 50
            return httpx.Response(200, json=events[start : start + 50])
        _, key, endpoint = path.split("/")
        if endpoint == "details":
            seen.append(key)
            event = next(row for row in events if row["id"] == key)
            return httpx.Response(
                200, json=dict(event, name="Sample", isPublic=True, platform="PTCGL", finished=True)
            )
        return httpx.Response(200, json=[dict(player=f"p{i}", placing=i + 1) for i in range(8)])

    monkeypatch.setattr(httpx.Client, "request", respond)
    return seen


def test_capped_event_window_resumes(private, monkeypatch):
    engine, config = private
    events = [listing(i) for i in range(25)]
    seen = mock_events(monkeypatch, events)
    first = run_ingest(engine, config, "tournaments")
    assert len(seen) == 20
    assert first["status"] == "partial"
    assert first["counts"]["events_remaining"] == 5
    with Session(engine) as session:
        assert last_completed_cutoff(session, "STANDARD") is None
    events.insert(0, listing("new", START + timedelta(hours=1)))
    Clock.now_utc += timedelta(days=1)
    second = run_ingest(engine, config, "tournaments")
    assert second["status"] == "succeeded"
    assert len(set(seen)) == len(seen) == 25
    with Session(engine) as session:
        assert last_completed_cutoff(session, "STANDARD") == START
        assert session.scalar(text("SELECT count(*) FROM tournaments")) == 25
    run_ingest(engine, config, "tournaments")
    assert "new" in seen


@pytest.mark.parametrize("delay", [0, 24])
def test_bad_events_do_not_block_daily_backfill(private, monkeypatch, delay):
    engine, config = private
    config = config.model_copy(update={"max_tournaments": 2, "recent_tournaments": 1})
    seen = mock_events(monkeypatch, [listing(i) for i in range(4)])
    with monkeypatch.context() as patch:

        def broken(*args, **kwargs):
            raise ValueError("bad event")

        patch.setattr(discovery, "_import", broken)
        first = run_ingest(engine, config, "tournaments")
        assert first["counts"]["events_remaining"] == 4
    engine.dispose()
    Clock.now_utc += timedelta(hours=delay)
    second = run_ingest(engine, config, "tournaments")
    assert seen == ["2", "3"]
    assert second["counts"]["events_remaining"] == 2
    assert second["status"] == "partial"
    Clock.now_utc += timedelta(days=1)
    assert run_ingest(engine, config, "tournaments")["status"] == "succeeded"
    assert seen == ["2", "3", "0", "1"]


def test_exact_cap_completes(private, monkeypatch):
    engine, config = private
    mock_events(monkeypatch, [listing(i) for i in range(20)])
    result = run_ingest(engine, config, "tournaments")
    assert result["status"] == "succeeded"
    with Session(engine) as session:
        assert last_completed_cutoff(session, "STANDARD") == START


def test_missing_quote_backoff_and_rotation(private, monkeypatch):
    engine, config = private
    seed_printings(engine, config, 2)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path)
        return quote(path.split("/")[-1], priced=path.endswith("-2"))

    monkeypatch.setattr(httpx.Client, "request", respond)
    result = run_ingest(engine, config, "prices")
    assert result["status"] == "succeeded"
    assert result["counts"]["price_missing"] == 1
    assert result["counts"]["price_remaining"] == 0
    for days in (1, 2):
        later = run_ingest(engine, config, "prices")
        assert later["counts"]["price_deferred"] == 1
        Clock.now_utc += timedelta(days=days)
        run_ingest(engine, config, "prices")
    assert calls == ["cards/sv01-1", "cards/sv01-2", "cards/sv01-1", "cards/sv01-1"]


@pytest.mark.parametrize("code", [429, 503])
def test_direct_retry_after_survives_restart(private, monkeypatch, code):
    engine, config = private
    seed_printings(engine, config, 3)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path)
        if len(calls) == 2:
            return httpx.Response(code, headers={"Retry-After": "600"})
        return quote(path.split("/")[-1])

    monkeypatch.setattr(httpx.Client, "request", respond)
    result = run_ingest(engine, config, "prices")
    assert result["status"] == "partial"
    assert result["counts"]["price_remaining"] == 2
    assert result["counts"]["price_failed"] == 1
    assert result["counts"]["price_requests"] == 2
    engine.dispose()
    Clock.now_utc += timedelta(minutes=6)
    assert run_ingest(engine, config, "prices")["status"] != "succeeded"
    assert len(calls) == 2
    Clock.now_utc += timedelta(minutes=5)
    assert run_ingest(engine, config, "prices")["status"] == "succeeded"
    assert calls[2:] == ["cards/sv01-3", "cards/sv01-2"]
    with Session(engine) as session:
        assert session.scalar(text("SELECT COUNT(*) FROM price_observations")) == 3


def test_retries_consume_price_budget(private, monkeypatch):
    engine, config = private
    seed_printings(engine, config, 2)
    config = config.model_copy(update={"max_price_calls": 2})
    statuses = iter([503, 200])

    def respond(self, method, path, **kwargs):
        if next(statuses) == 503:
            return httpx.Response(503)
        return quote(path.split("/")[-1])

    monkeypatch.setattr(httpx.Client, "request", respond)
    counts = run_ingest(engine, config, "prices")["counts"]
    assert counts["price_requests"] == 2 and counts["price_retries"] == 1
    assert counts["price_attempted"] == 1 and counts["price_remaining"] == 1


def test_page_cap_is_unknown_until_short_page(private, monkeypatch):
    engine, config = private
    config = config.model_copy(update={"max_pages": 1})
    events = [listing(i) for i in range(51)]
    for e in events[:49]:
        e["players"] = 1
    seen = mock_events(monkeypatch, events)
    first = run_ingest(engine, config, "tournaments")
    assert first["counts"]["events_remaining"] == 0
    assert first["counts"]["discovery_complete"] == 0
    assert first["status"] == "partial"
    events.insert(0, listing("later", START + timedelta(hours=1)))
    second = run_ingest(engine, config, "tournaments")
    assert second["status"] == "succeeded" and seen == ["49", "50"]


def test_interrupted_window_keeps_event_commit(private, monkeypatch):
    engine, config = private
    events = [listing(1), listing(2)]
    mock_events(monkeypatch, events)
    original = discovery._import

    def crash(*args):
        original(*args)
        raise KeyboardInterrupt()

    with monkeypatch.context() as patch:
        patch.setattr(discovery, "_import", crash)
        with pytest.raises(KeyboardInterrupt):
            run_ingest(engine, config, "tournaments")
    engine.dispose()
    seen = mock_events(monkeypatch, events)
    assert run_ingest(engine, config, "tournaments")["status"] == "succeeded"
    assert seen == ["2"]
    with Session(engine) as session:
        assert session.scalar(text("SELECT count(*) FROM tournaments")) == 2
        assert session.scalar(text("SELECT status FROM ingest_runs WHERE id=1")) == "interrupted"


def test_catalog_quote_survives_crash_before_pricing(private, monkeypatch):
    engine, config = private
    seed_printings(engine, config, 1)
    Clock.now_utc += timedelta(days=31)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path)
        if path == "tournaments":
            return httpx.Response(200, json=[])
        if path == "sets/sv01":
            return httpx.Response(
                200, json={"id": "sv01", "cards": [{"id": "sv01-1", "localId": "1"}]}
            )
        return quote("sv01-1")

    def crash(*args):
        raise KeyboardInterrupt()

    monkeypatch.setattr(httpx.Client, "request", respond)
    with monkeypatch.context() as patch:
        patch.setattr(live, "prices", crash)
        with pytest.raises(KeyboardInterrupt):
            run_ingest(engine, config)
    with Session(engine) as session:
        assert last_completed_cutoff(session, "STANDARD") == Clock.now_utc
        assert session.scalar(text("SELECT count(*) FROM price_observations")) == 1
    assert run_ingest(engine, config, "prices")["status"] == "succeeded"
    assert calls == ["tournaments", "sets/sv01", "cards/sv01-1"]


def test_disabled_and_failed_refresh_status(private, monkeypatch):
    from app import analytics

    engine, config = private
    config = config.model_copy(update={"price_provider": "none"})
    seed_printings(engine, config, 1)

    def respond(self, method, path, **kwargs):
        assert path == "tournaments"
        return httpx.Response(200, json=[])

    monkeypatch.setattr(httpx.Client, "request", respond)
    initial = run_ingest(engine, config)
    assert initial["status"] == "succeeded" and initial["counts"]["requests"] == 1
    Clock.now_utc += timedelta(days=1)

    def fail(*args):
        raise ingest.IngestIssue("test")

    monkeypatch.setattr(live, "prices", fail)
    assert run_ingest(engine, config)["status"] == "partial"
    assert run_ingest(engine, config, "prices")["status"] == "failed"
    with Session(engine) as session:
        report = analytics.quality(session, analytics.Filters.from_settings(config))
        assert report["last_run"]["status"] == "failed"
        assert report["last_successful_refresh"]["id"] == initial["run_id"]
        assert report["last_completed_window"]["cutoff"] == Clock.now_utc


def test_existing_dataset_upgrade_and_rollback(demo_pg):
    from alembic import command
    from alembic.config import Config

    from app.config import ROOT

    engine, _ = demo_pg
    cfg = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        for _ in range(2):
            command.downgrade(cfg, "20261129_0001")
            assert conn.scalar(text("SELECT to_regclass('event_windows')")) is None
            assert conn.scalar(text("SELECT count(*) FROM decks")) == 24
            command.upgrade(cfg, "head")
            assert conn.scalar(text("SELECT count(*) FROM price_observations")) == 20
            assert conn.scalar(text("SELECT count(*) FROM price_attempts")) == 0


def test_api_cli_and_database_agree_on_pending_window(private, monkeypatch, capsys):
    import asyncio
    import json

    from app import cli
    from app.main import create_app

    engine, config = private
    config = config.model_copy(update={"max_tournaments": 1})
    mock_events(monkeypatch, [listing(1), listing(2)])
    with monkeypatch.context() as patch:
        patch.setattr(cli, "_configured", lambda args: config)
        patch.setattr(cli, "engine_for", lambda config: engine)
        assert cli.main(["ingest", "tournaments"]) == 2
        result = json.loads(capsys.readouterr().out)
        with engine.connect() as conn:
            name = conn.scalar(text("SELECT current_database()"))
        args = [
            "status",
            "--expect-db",
            name,
            "--expect-mode",
            "live",
            "--run-id",
            str(result["run_id"]),
        ]
        assert cli.main(args) == 2
        status = json.loads(capsys.readouterr().out)
        assert cli.main(args + ["--since", "2027-01-01T00:00:00Z"]) == 1
        assert cli.main(args + ["--min-decks", "1"]) == 1
        assert cli.main(args[:-1] + ["99999"]) == 1

    async def get_quality():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(create_app(config, engine=engine)), base_url="http://test"
        ) as client:
            return (await client.get("/api/v1/quality")).json()["data"]

    api = asyncio.run(get_quality())
    assert api["last_run"]["status"] == status["last_run"]["status"] == "partial"
    assert api["pending_window"]["remaining"] == status["pending_window"]["remaining"] == 1
    assert api["last_completed_window"] is None and api["last_successful_refresh"] is None
    assert api["last_run"]["counters"] == result["counts"]


def test_one_call_budget_ages_repeats_and_reports_shortfall(private, monkeypatch):
    engine, config = private
    config = config.model_copy(update={"max_price_calls": 1})
    seed_printings(engine, config, 8)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path)
        return quote(path.split("/")[-1])

    monkeypatch.setattr(httpx.Client, "request", respond)
    result = run_ingest(engine, config, "prices")
    assert result["counts"]["price_min_daily_calls"] == 2
    assert result["counts"]["price_capacity_shortfall"] == 1
    Clock.now_utc += timedelta(days=8)
    with engine.begin() as conn:
        conn.execute(text("UPDATE tournaments SET starts_at=:stamp"), {"stamp": Clock.now_utc})
    run_ingest(engine, config, "prices")
    assert calls == ["cards/sv01-1", "cards/sv01-1"]


def test_successful_catalog_reuse_and_no_duplicate_calls(private, monkeypatch):
    engine, config = private
    seed_printings(engine, config, 1)
    Clock.now_utc += timedelta(days=31)
    calls = []

    def respond(self, method, path, **kwargs):
        calls.append(path)
        if path == "tournaments":
            return httpx.Response(200, json=[])
        if path == "sets/sv01":
            return httpx.Response(
                200, json={"id": "sv01", "cards": [{"id": "sv01-1", "localId": "1"}]}
            )
        return quote("sv01-1", priced=False)

    monkeypatch.setattr(httpx.Client, "request", respond)
    result = run_ingest(engine, config)
    assert result["status"] == "succeeded"
    assert result["counts"]["price_catalog_reused"] == 1
    assert result["counts"]["price_missing"] == 1
    assert result["counts"]["price_requests"] == 0
    assert calls == ["tournaments", "sets/sv01", "cards/sv01-1"]


def test_failed_quote_cannot_become_success_during_backoff(private, monkeypatch):
    engine, config = private
    seed_printings(engine, config, 1)
    config = config.model_copy(update={"request_attempts": 1})
    monkeypatch.setattr(httpx.Client, "request", lambda *args, **kwargs: httpx.Response(503))
    assert run_ingest(engine, config, "prices")["status"] == "failed"
    second = run_ingest(engine, config, "prices")
    assert second["status"] == "partial"
    assert second["counts"]["price_failed_deferred"] == 1
    assert second["counts"]["price_requests"] == 0


def test_batched_quotes_count_printings_separately_from_requests(private, monkeypatch):
    from pydantic import SecretStr

    from app.providers import justtcg

    engine, config = private
    seed_printings(engine, config, 4)
    config = config.model_copy(
        update={
            "price_provider": "justtcg",
            "justtcg_api_key": SecretStr("mock"),
            "max_price_calls": 1,
            "justtcg_batch_size": 2,
        }
    )
    monkeypatch.setattr(justtcg, "datetime", Clock)
    monkeypatch.setattr(
        justtcg, "read_crosswalk", lambda _: {f"sv01-{n}": ("cardId", str(n)) for n in range(1, 4)}
    )

    def respond(self, method, path, json=None, **kwargs):
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "game": "Pokemon",
                        "id": row["cardId"],
                        "variants": [
                            {
                                "condition": "NM",
                                "printing": "Normal",
                                "price": 1,
                                "lastUpdated": START.isoformat(),
                            }
                        ],
                    }
                    for row in json
                ]
            },
        )

    monkeypatch.setattr(httpx.Client, "request", respond)
    first = run_ingest(engine, config, "prices")
    counts = first["counts"]
    assert first["status"] == "partial" and counts["price_missing_crosswalk"] == 1
    assert (
        counts["price_requests"] == 1
        and counts["price_attempted"] == counts["price_newly_priced"] == 2
    )
    second = run_ingest(engine, config, "prices")
    assert second["status"] == "succeeded" and second["counts"]["price_attempted"] == 1
    run_ingest(engine, config, "resolve")
    from app import analytics

    with Session(engine) as session:
        status = analytics.quality(session, analytics.Filters.from_settings(config))
        assert status["last_price_run"]["id"] == second["run_id"]
        assert status["last_run"]["operation"] == "resolve"


def test_catch_up_after_outage(private, monkeypatch):
    engine, config = private
    events = []
    seen = mock_events(monkeypatch, events)
    run_ingest(engine, config, "tournaments")
    Clock.now_utc += timedelta(days=45)
    events.append(listing(1, START + timedelta(days=3)))
    result = run_ingest(engine, config, "tournaments")
    assert result["status"] == "succeeded" and seen == ["1"]


def test_quarantined_refresh_preserves_last_good_event_and_retries(private, monkeypatch):
    engine, config = private
    events = [listing(1)]
    mock_events(monkeypatch, events)
    assert run_ingest(engine, config, "tournaments")["status"] == "succeeded"
    Clock.now_utc += timedelta(days=1)
    respond = httpx.Client.request

    def bad_standings(self, method, path, **kwargs):
        if path.endswith("/standings"):
            return httpx.Response(
                200, json=[{"player": "duplicate", "placing": i + 1} for i in range(8)]
            )
        return respond(self, method, path, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(httpx.Client, "request", bad_standings)
        result = run_ingest(engine, config, "tournaments")
    assert result["status"] == "partial"
    assert result["errors"][0]["code"] == "AllStandingsQuarantined"
    assert result["counts"]["events_remaining"] == 1
    with Session(engine) as session:
        assert session.scalar(text("SELECT count(*) FROM entries")) == 8
        assert session.scalar(text("SELECT quarantined_entries FROM tournaments")) == 0
        assert session.scalar(text("SELECT fetched_at FROM tournaments")) == START
        assert last_completed_cutoff(session, "STANDARD") == START
        retry_at = session.scalar(
            text("""
            SELECT next_retry_at FROM ingest_jobs
            WHERE source='limitless' AND stage='tournaments' AND object_key='1'
        """)
        )
    assert retry_at > Clock.now_utc
    assert run_ingest(engine, config, "tournaments")["counts"]["deferred_jobs"] == 1
    Clock.now_utc = retry_at + timedelta(seconds=1)
    assert run_ingest(engine, config, "tournaments")["status"] == "succeeded"


def test_status_detects_missed_complete_utc_day_after_restart(private, monkeypatch, capsys):
    import json

    from app import cli

    engine, config = private
    config = config.model_copy(update={"price_provider": "none"})
    mock_events(monkeypatch, [])
    run_ingest(engine, config)
    engine.dispose()
    Clock.now_utc += timedelta(days=2)
    latest = run_ingest(engine, config)
    Clock.now_utc += timedelta(days=1)
    with engine.connect() as conn:
        db = conn.scalar(text("SELECT current_database()"))
    monkeypatch.setattr(cli, "engine_for", lambda config: engine)
    monkeypatch.setattr(cli, "_configured", lambda args: config)
    args = ["status", "--expect-db", db, "--expect-mode", "live", "--run-id", str(latest["run_id"])]
    assert cli.main(args + ["--check-days", "3"]) == 2
    audit = json.loads(capsys.readouterr().out)["daily_check"]
    assert audit["missing_refresh_days"] == ["2026-12-02"]
    assert audit["successful_refresh_days"] == ["2026-12-01", "2026-12-03"]
    assert audit["snapshot_days"] is None
    assert cli.main(args + ["--check-days", "1"]) == 0


def test_daily_check_counts_snapshot_days_separately(private, monkeypatch):
    from app.cli import daily_check

    engine, config = private
    seed_printings(engine, config, 2)
    config = config.model_copy(update={"max_price_calls": 1})
    monkeypatch.setattr(
        httpx.Client, "request", lambda self, method, path, **kwargs: quote(path.split("/")[-1])
    )
    run_ingest(engine, config, "prices")
    engine.dispose()
    Clock.now_utc += timedelta(days=2)
    run_ingest(engine, config, "prices")
    Clock.now_utc += timedelta(days=1)
    with Session(engine) as session:
        audit = daily_check(session, config, "STANDARD", 3)
        assert audit["successful_refresh_days"] == []
        assert len(audit["missing_refresh_days"]) == 3
        assert audit["snapshot_days"] == [START.date(), (START + timedelta(days=2)).date()]


def test_daily_sample_and_backfill_share_budget_without_moving_cutoff(private, monkeypatch):
    engine, config = private
    config = config.model_copy(
        update={"max_tournaments": 5, "recent_tournaments": 2, "max_pages": 2}
    )
    events = [listing(i) for i in range(10)]
    seen = mock_events(monkeypatch, events)
    first = run_ingest(engine, config, "tournaments")
    assert first["counts"]["events_remaining"] == 5
    events[:0] = [
        listing("immature", START + timedelta(hours=23)),
        listing("early", START + timedelta(hours=1)),
        listing("later", START + timedelta(hours=2)),
        listing("last", START + timedelta(hours=4)),
    ]
    Clock.now_utc += timedelta(days=1)
    second = run_ingest(engine, config, "tournaments")
    assert len(seen) == 10 and seen[5:7] == ["last", "later"]
    assert second["counts"]["recent_events"] == 2
    assert second["counts"]["events_remaining"] == 2
    assert second["checkpoint"]["coverage"]["tournaments"] == 10
    assert second["checkpoint"]["window_end"] == START.isoformat()
    assert second["status"] == "partial"
    third = run_ingest(engine, config, "tournaments")
    assert seen[10] == "early" and "immature" not in seen and len(set(seen)) == len(seen) == 13
    assert third["status"] == "succeeded"
    assert third["checkpoint"]["coverage"]["tournaments"] == 13
    with Session(engine) as session:
        assert last_completed_cutoff(session, "STANDARD") == START
        assert session.scalar(text("SELECT count(*) FROM event_work")) == 10


def test_recent_cooldown_preserves_sample_slot(private, monkeypatch):
    engine, config = private
    config = config.model_copy(update={"max_tournaments": 2, "recent_tournaments": 1})
    events = [listing(i) for i in range(5)]
    seen = mock_events(monkeypatch, events)
    run_ingest(engine, config, "tournaments")
    Clock.now_utc += timedelta(days=1)
    events[:0] = [listing("bad", START + timedelta(hours=2)), listing("ok", START)]
    original = discovery._import

    def fail_one(run, window, http, item, **kwargs):
        if item.id == "bad":
            raise ValueError("bad event")
        original(run, window, http, item, **kwargs)

    monkeypatch.setattr(discovery, "_import", fail_one)
    run_ingest(engine, config, "tournaments")
    result = run_ingest(engine, config, "tournaments")
    assert seen == ["0", "1", "2", "ok", "3"]
    assert result["counts"]["recent_attempts"] == 1
    assert result["counts"]["events_remaining"] == 1


def test_recent_slots_must_leave_backfill_capacity():
    for pages, cap in [(1, 5), (2, 2)]:
        with pytest.raises(ValueError, match="backfill slot"):
            Settings(_env_file=None, max_pages=pages, max_tournaments=cap, recent_tournaments=2)


def test_reviewed_numeric_set_aliases_keep_name_and_collision_guards(private):
    engine, config = private
    rules = Rules.load(config.config_dir)
    event = Event(
        "limitless", "alias", "Example", "STANDARD", START - timedelta(days=1), 8, "finished"
    )
    cards = [
        dict(name="Example A", set="30C", number="2", count=15),
        dict(name="Example B", set="MEP", number="52", count=15),
        dict(name="Mismatch", set="MEP", number="86", count=15),
        dict(name="Collision", set="MEP", number="3", count=15),
    ]
    deck = parse_deck("limitless", {"trainer": cards})
    with Session(engine) as session, session.begin():
        store_event(session, event, [Standing("one", 1, 2, 0, 0, None, False, deck)], START)
        for code, number, name in [
            ("30th", "002", "Example A"),
            ("mep", "052", "Example B"),
            ("mep", "086", "Other"),
            ("mep", "003", "Collision"),
            ("mep", "3", "Collision"),
        ]:
            store_card(
                session,
                rules,
                CatalogCard(
                    "tcgdex", code + "-" + number, code, "Example", number, name, "trainer", START
                ),
            )
        session.flush()
        counts = resolve_refs(session, rules)
        session.flush()
        assert counts == {"approved_alias": 2, "unmatched": 1, "ambiguous": 1}
        reasons = dict(
            session.execute(text("SELECT raw_number,reason FROM source_card_refs")).all()
        )
        assert reasons == {
            "2": None,
            "52": None,
            "86": "catalog_name_or_category_mismatch",
            "3": "collector_number_collision",
        }
        assert not rules.alias("limitless", "SVP", "en").decimal_padding


def test_scheduled_week_with_outage_and_missed_day(private, monkeypatch, capsys):
    """Real CLI, database and history API. Synthetic clock and upstream responses."""
    import asyncio
    import json

    from app import cli
    from app.main import create_app
    from app.models import EventWindow, EventWork

    engine, config = private
    config = config.model_copy(
        update={
            "max_tournaments": 5,
            "recent_tournaments": 2,
            "max_pages": 2,
            "catalog_max_calls": 50,
            "price_provider": "none",
            "max_price_calls": 5,
        }
    )
    monkeypatch.setattr(cli, "_configured", lambda args: config)
    monkeypatch.setattr(cli, "engine_for", lambda cfg: engine)
    # Model the saved cursor and queue size, without copying any private deck data.
    cutoff = START.replace(hour=2)
    events = [listing(f"old{i}", cutoff - timedelta(hours=i + 7)) for i in range(137)]
    with Session(engine) as db, db.begin():
        window = EventWindow(
            format="STANDARD",
            start_at=cutoff - timedelta(days=30),
            cutoff=cutoff,
            min_players=8,
            next_page=4,
            anchor=[],
            exhausted=False,
        )
        db.add(window)
        db.flush()
        db.add_all(
            EventWork(
                window_id=window.id,
                source_id=row["id"],
                starts_at=datetime.fromisoformat(row["date"]),
                players=8,
                done=i < 14,
            )
            for i, row in enumerate(events)
        )

    calls = []
    imported = []

    def respond(self, method, path, params=None, **kwargs):
        assert method == "GET"
        calls.append(path)
        if path == "tournaments":
            if day == 3:
                return httpx.Response(429, headers={"Retry-After": "3600"})
            start = (params["page"] - 1) * 50
            return httpx.Response(200, json=events[start : start + 50])
        if path == "sets/sv01":
            return httpx.Response(
                200,
                json={
                    "id": "sv01",
                    "cards": [{"id": f"sv01-{i}", "localId": str(i)} for i in range(1, 61)],
                },
            )
        if path.startswith("cards/sv01-"):
            return quote(path.split("/")[1])
        _, key, endpoint = path.split("/")
        assert key not in {f"old{i}" for i in range(14)}
        if endpoint == "details":
            row = next(row for row in events if row["id"] == key)
            return httpx.Response(
                200, json=dict(row, name="Sample", isPublic=True, platform="PTCGL", finished=True)
            )
        assert endpoint == "standings"
        imported.append(key)
        records = []
        for i in range(8):
            first = 1 + 15 * (i % 4)
            cards = [
                dict(name=f"Sample {n}", set="SVI", number=str(n), count=4)
                for n in range(first, first + 15)
            ]
            records.append(dict(player=f"player{i}", placing=i + 1, decklist={"trainer": cards}))
        return httpx.Response(200, json=records)

    monkeypatch.setattr(httpx.Client, "request", respond)
    remaining = 123
    runs = []
    for day in range(1, 8):
        Clock.now_utc = cutoff + timedelta(days=day)
        events[:0] = [
            listing(f"day{day}-{i}", Clock.now_utc - timedelta(hours=8 + i)) for i in range(2)
        ]
        if day == 4:
            continue
        calls.clear()
        # The CLI disposes its connection pool at the end of every call.
        assert cli.main(["refresh"]) == 2
        report = json.loads(capsys.readouterr().out)
        counts = report["counts"]
        assert counts["pricing_disabled"] == 1 and report["status"] == "partial"
        assert report["checkpoint"]["window_end"] == cutoff.isoformat()
        catalog = sum(path.startswith(("cards/", "sets/")) for path in calls)
        assert catalog <= 50 and calls.count("tournaments") <= 2
        assert len([p for p in calls if p.endswith("/details")]) <= 5
        if day == 3:
            assert calls == ["tournaments"] and counts["errors"] and not counts.get("events")
        else:
            assert counts["recent_events"] == 2 and counts["event_attempts"] == 3
            assert counts["events"] == 5
            remaining -= 3
        assert counts["events_remaining"] == remaining
        totals = report["checkpoint"]["coverage"]
        assert totals["valid_decks"] == 8 * len(imported)
        assert totals["copies_total"] == 60 * totals["valid_decks"]
        assert totals["matched_refs"] == (49 if day == 1 else 60)
        assert catalog == {1: 50, 2: 12}.get(day, 0)
        assert counts.get("catalog_incomplete", 0) == int(day == 1)
        if day == 1:
            assert report["errors"] == []
        runs.append(report)
        with capsys.disabled():
            print(
                f"Day {day}: events={counts.get('events', 0)} pending={remaining} "
                f"catalog={catalog} matched={totals['matched_refs']}/60 decks={totals['valid_decks']}"
            )
    assert len(set(imported)) == len(imported) == 25 and remaining == 108
    Clock.now_utc += timedelta(days=1)
    with Session(engine) as db:
        assert db.scalar(text("SELECT count(*) FROM price_observations")) == 0
        assert db.scalar(text("SELECT count(*) FROM price_attempts")) == 0
        assert db.scalar(text("SELECT count(*) FROM tournaments")) == 25
        assert last_completed_cutoff(db, "STANDARD") is None
        check = cli.daily_check(db, config, "STANDARD", 7)
        assert len(check["missing_refresh_days"]) == 7

    async def history():
        app = create_app(config, engine=engine)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            response = await client.get("/api/v1/collection/history")
            return response.raise_for_status().json()["data"]

    recorded = asyncio.run(history())
    assert [row["coverage"] for row in recorded] == [
        r["checkpoint"]["coverage"] for r in reversed(runs)
    ]
    assert [row["started_at"][:10] for row in recorded] == [
        (cutoff + timedelta(days=d)).date().isoformat() for d in [7, 6, 5, 3, 2, 1]
    ]
    assert check["missing_attempt_days"] == [(cutoff + timedelta(days=4)).date()]
    assert len(check["attempted_refresh_days"]) == 6


def test_daily_audit_separates_midnight_start_and_finish(private, monkeypatch):
    from app.cli import daily_check

    engine, config = private
    mock_events(monkeypatch, [])
    run_ingest(engine, config)
    with engine.begin() as conn:
        conn.execute(
            text("""
            UPDATE ingest_runs SET started_at='2026-12-01 23:59:00+00',
                                   finished_at='2026-12-02 00:01:00+00'
        """)
        )
    Clock.now_utc += timedelta(days=2)
    with Session(engine) as session:
        check = daily_check(session, config, "STANDARD", 1)
        previous = START.date() + timedelta(days=1)
        assert check["missing_attempt_days"] == [previous]
        assert check["successful_refresh_days"] == [previous]
        assert check["missing_refresh_days"] == []
        two_days = daily_check(session, config, "STANDARD", 2)
        assert two_days["attempted_refresh_days"] == [START.date()]
        assert two_days["successful_refresh_days"] == [previous]
