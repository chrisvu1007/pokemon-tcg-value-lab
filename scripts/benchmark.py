import argparse
import json
from pathlib import Path
from time import perf_counter

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import analytics as q
from app.config import settings
from app.db import engine_for, verify_dataset


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan-output", type=Path)
    args = parser.parse_args()
    config = settings()
    engine = engine_for(config)
    filters = q.Filters.from_settings(config)
    statement = text(
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "
        + q.RANKING_SQL
        + " ORDER BY "
        + q.RANK_ORDER["value"]
    )
    try:
        with Session(engine) as db:
            verify_dataset(db, config.data_mode)
            version = db.scalar(text("SHOW server_version"))
            cohort = q.cohort_summary(db, filters)
            start = perf_counter()
            result = db.scalar(statement, filters.sql_params())[0]
            elapsed_ms = 1000 * (perf_counter() - start)
            node = result["Plan"]
            print(
                json.dumps(
                    {
                        "mode": config.data_mode,
                        "postgres": version,
                        "valid_decks": cohort["valid_decks"],
                        "deck_items": cohort["deck_items"],
                        "node": node["Node Type"],
                        "rows": node["Actual Rows"],
                        "planning_ms": result["Planning Time"],
                        "execution_ms": result["Execution Time"],
                        "wall_ms": round(elapsed_ms, 3),
                        "shared_hit": node.get("Shared Hit Blocks", 0),
                        "shared_read": node.get("Shared Read Blocks", 0),
                    },
                    indent=2,
                )
            )
            if args.plan_output:
                args.plan_output.parent.mkdir(parents=True, exist_ok=True)
                args.plan_output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
