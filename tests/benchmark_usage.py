"""Opt-in synthetic benchmark. See docs/benchmarks.md for the isolated test setup."""

import asyncio
import json
import os
from math import ceil
from pathlib import Path
from time import perf_counter

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import make_url

from app import analytics as q
from app.main import create_app

pytestmark = pytest.mark.postgres
CONCURRENCY = 4
REQUESTS = 40
PATH = "/api/v1/rankings/usage?start=2025-01-01&end=2025-02-01&limit=15"
OUTPUT = Path(".local/usage-benchmark")


def seed(conn, size):
    """Cycle through the 12 fixture lists in separate 100-entry January events."""
    statements = [
        """CREATE TEMP TABLE samples ON COMMIT DROP AS
           SELECT row_number() OVER (ORDER BY d.id) AS sample, d.id AS original,
                  e.wins, e.losses, e.ties, e.archetype, e.dropped, d.source_hash
           FROM decks d JOIN entries e ON e.id=d.entry_id
           WHERE e.eligible AND d.validation_status='valid'""",
        """INSERT INTO tournaments (id,source,source_id,name,game,format,starts_at,
              completion_status,reported_players,fetched_at)
           SELECT 1000+n,'fixture','bench-'||n,'Synthetic event '||n,'PTCG','STANDARD',
              timestamptz '2025-01-01 12:00 UTC' + (n%28)*interval '1 day','finished',100,
              timestamptz '2025-02-01 UTC' FROM generate_series(1,:events) AS n""",
        """CREATE TEMP TABLE batch ON COMMIT DROP AS
           SELECT 10000+n AS id, 1001+(n-1)/100 AS tournament, 1+(n-1)%100 AS finish_position, s.*
           FROM generate_series(1,:size) AS n JOIN samples s ON s.sample=1+(n-1)%12""",
        """INSERT INTO entries (id,tournament_id,source_key,finish_position,wins,losses,ties,
                                archetype,dropped,eligible)
           SELECT id,tournament,'bench-'||id,finish_position,wins,losses,ties,archetype,dropped,true
           FROM batch""",
        """INSERT INTO decks (id,entry_id,total_quantity,validation_status,source_hash,fetched_at)
           SELECT id,id,60,'valid',source_hash,timestamptz '2025-02-01 UTC' FROM batch""",
        """INSERT INTO deck_items (deck_id,source_ref_id,quantity)
           SELECT b.id,i.source_ref_id,i.quantity FROM batch b
           JOIN deck_items i ON i.deck_id=b.original""",
    ]
    for sql in statements:
        conn.execute(text(sql), {"events": size // 100, "size": size})
    conn.execute(text("ANALYZE tournaments, entries, decks, deck_items, source_card_refs"))


def separate(db, filters, sort, name, limit, offset):
    data, paging = q.page(
        db,
        q.COHORT + q.STATS + q.USAGE_SELECT,
        {**filters.sql_params(), "name": name},
        q.USAGE_ORDER[sort],
        limit,
        offset,
    )
    return data, paging, q.cohort_summary(db, filters)


async def measure(app, engine, size):
    statements = []

    def count(*args):
        statements.append(1)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False), base_url="http://test"
    ) as client:
        warm = await asyncio.gather(*(client.get(PATH) for _ in range(CONCURRENCY)))
        report = warm[0].raise_for_status().json()
        assert (
            report["cohort"]["valid_decks"] == size
            and report["cohort"]["copies_total"] == size * 60
        )
        assert all(response.json() == report for response in warm)

        async def worker():
            times = []
            for _ in range(REQUESTS // CONCURRENCY):
                start = perf_counter()
                response = await client.get(PATH)
                times.append(
                    (
                        (perf_counter() - start) * 1000,
                        response.status_code == 200 and response.json() == report,
                    )
                )
            return times

        event.listen(engine, "before_cursor_execute", count)
        try:
            start = perf_counter()
            results = await asyncio.gather(*(worker() for _ in range(CONCURRENCY)))
            elapsed = perf_counter() - start
        finally:
            event.remove(engine, "before_cursor_execute", count)
    timings = sorted(ms for group in results for ms, ok in group if ok)
    assert timings, "No valid responses during the timed run"
    return report, {
        "queries_per_request": len(statements) / REQUESTS,
        "p50_ms": round(timings[ceil(len(timings) * 0.5) - 1], 2),
        "p95_ms": round(timings[ceil(len(timings) * 0.95) - 1], 2),
        "requests_s": round(REQUESTS / elapsed, 2),
        "error_rate": 1 - len(timings) / REQUESTS,
    }


@pytest.mark.skipif(
    make_url(os.getenv("TEST_DATABASE_URL") or "postgresql://localhost").host
    not in ("127.0.0.1", "localhost", "::1"),
    reason="local test server only",
)
@pytest.mark.parametrize("size", [1000, 10000])
def test_usage_scale(demo_pg, size, monkeypatch):
    engine, config = demo_pg
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT current_schema()")).startswith("tcg_test_")
        seed(conn, size)
        version = conn.scalar(text("SHOW server_version"))
    app = create_app(config, engine=engine)
    combined = q.usage_page
    result = {
        "decks": size,
        "postgres": version,
        "concurrency": CONCURRENCY,
        "requests_each": REQUESTS,
    }
    baseline = None
    for label, runner in [("separate", separate), ("shared", combined)]:
        monkeypatch.setattr(q, "usage_page", runner)
        report, metrics = asyncio.run(measure(app, engine, size))
        if baseline is None:
            baseline = report
        assert report == baseline
        assert metrics["error_rate"] == 0
        result[label] = metrics
    assert result["shared"]["queries_per_request"] == result["separate"]["queries_per_request"] - 1
    result["items"] = report["cohort"]["deck_items"]
    filters = q.Filters.model_validate(report["filters"])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with engine.connect() as conn:
        for label, sql in {
            "shared": q.usage_query("usage"),
            "page": "SELECT *,COUNT(*) OVER () AS page_total FROM ("
            + q.COHORT
            + q.STATS
            + q.USAGE_SELECT
            + ") results ORDER BY "
            + q.USAGE_ORDER["usage"]
            + " LIMIT :page_limit OFFSET :page_offset",
            "summary": q.COHORT_PRICING + q.COHORT_SELECT,
        }.items():
            plan = conn.scalar(
                text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql),
                {**filters.sql_params(), "name": None, "page_limit": 15, "page_offset": 0},
            )[0]
            (OUTPUT / f"{size}-{label}.json").write_text(
                json.dumps(plan, indent=2), encoding="utf8"
            )
            result[label + "_plan"] = {
                "ms": plan["Execution Time"],
                **{
                    k: plan["Plan"].get(k, 0)
                    for k in ("Shared Hit Blocks", "Shared Read Blocks", "Temp Written Blocks")
                },
            }
    print(json.dumps(result))
    (OUTPUT / f"{size}.json").write_text(json.dumps(result, indent=2), encoding="utf8")
