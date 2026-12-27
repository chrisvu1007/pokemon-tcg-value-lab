"""Private, bounded batch price check for representative Standard decklists."""

import argparse
import json

from sqlalchemy.orm import Session

from app.analytics import Filters, rows
from app.config import settings
from app.db import engine_for, verify_dataset
from app.pricing import quote_lists
from app.recommendations import LISTS


def shortlist(session, config, limit):
    filters = Filters.from_settings(
        config, price_provider="fixture" if config.data_mode == "fixture" else "tcgdex"
    )
    candidates = rows(session, LISTS, filters.sql_params())
    # Favor distinct archetypes, then minimize missing identities. Multiple
    # copies of one identity need only one price.
    covered = {r["family"] for r in candidates if r["cost"] is not None}
    best = {}
    for row in candidates:
        kind = row["family"]
        if row["submissions"] < filters.min_support or row["cost"] is not None:
            continue
        key = (
            kind in covered,
            row["missing_ids"],
            -row["strength"],
            -row["list_strength"],
            row["deck_id"],
        )
        if kind not in best or key < best[kind]:
            best[kind] = key
    return [key[-1] for key in sorted(best.values())[:limit]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=10)
    parser.add_argument("--include", type=int, nargs="*", default=[])
    args = parser.parse_args()
    config = settings()
    if config.app_env != "local" or config.data_mode != "live" or not config.allow_deck_quotes:
        parser.error("Requires local live mode with private quotes enabled")
    engine = engine_for(config)
    try:
        with Session(engine) as session:
            verify_dataset(session, "live")
            ids = list(dict.fromkeys(args.include + shortlist(session, config, args.limit)))[
                : args.limit
            ]
        print(json.dumps({"deck_ids": ids, "request_cap": config.max_price_calls}), flush=True)
        if args.execute and ids:
            result = quote_lists(engine, config, ids)
            print(json.dumps(result, default=str))
            return {"succeeded": 0, "partial": 2, "failed": 1}[result["status"]]
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
