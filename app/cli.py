import argparse
import json
import logging
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import analytics as q
from app.config import Settings
from app.db import DatasetError, RefreshLocked, engine_for, verify_dataset
from app.exports import RANK_COLUMNS, ranking_records, safe_cell
from app.ingest import run_ingest


def _filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", choices=("STANDARD", "EXPANDED"), default="STANDARD")
    parser.add_argument("--start", help="Inclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--end", help="Exclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--min-event-players", type=int)
    parser.add_argument("--archetype")
    parser.add_argument("--min-support", type=int)
    parser.add_argument("--include-basic-energy", action="store_true")
    parser.add_argument("--price-as-of", help="ISO timestamp with a UTC offset")


def _ingestion_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", choices=("STANDARD", "EXPANDED"), default="STANDARD")
    parser.add_argument("--days", type=int)
    parser.add_argument("--max-tournaments", type=int)
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--min-event-players", type=int)
    parser.add_argument("--max-calls", "--max-price-calls", dest="max_price_calls", type=int)
    parser.add_argument(
        "--full",
        action="store_true",
        help="Start from the configured window instead of the overlap",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Report the plan without network or database writes"
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tcg", description="Pokémon TCG value analytics")
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser(
        "preflight", help="Inspect one public tournament and up to 12 catalog references"
    )
    probe.add_argument("--mode", choices=("live",), default="live")
    probe.add_argument("--format", choices=("STANDARD", "EXPANDED"), default="STANDARD")
    seed = commands.add_parser("seed", help="Load the deterministic synthetic dataset")
    seed.add_argument("--mode", choices=("fixture",), default="fixture")
    _ingestion_args(seed)
    stages = commands.add_parser("ingest", help="Run one ingestion stage")
    stages.add_argument("stage", choices=("tournaments", "catalog", "prices"))
    _ingestion_args(stages)
    refresh = commands.add_parser("refresh", help="Run the scheduled ingestion pipeline")
    _ingestion_args(refresh)
    resolve = commands.add_parser(
        "resolve", help="Reapply reviewed mappings or export unresolved rows"
    )
    actions = resolve.add_subparsers(dest="resolve_action", required=True)
    _ingestion_args(actions.add_parser("cards"))
    unresolved = actions.add_parser("export-unmatched")
    unresolved.add_argument("--output", type=Path, required=True)
    quality = commands.add_parser("quality", help="Summarize cohort quality and refresh status")
    _filters(quality)
    export = commands.add_parser("export", help="Export a filtered analytics result as CSV")
    export.add_argument("dataset", choices=("rankings", "unpriced"))
    export.add_argument("--output", type=Path, required=True)
    export.add_argument(
        "--limit", type=int, choices=range(1, 10001), metavar="1-10000", default=10000
    )
    _filters(export)
    return parser


def _configured(args: argparse.Namespace) -> Settings:
    keys = {
        "days": "ingest_days",
        "max_tournaments": "max_tournaments",
        "max_pages": "max_pages",
        "max_price_calls": "max_price_calls",
        "min_event_players": "min_event_players",
    }
    overrides = {
        key: getattr(args, arg) for arg, key in keys.items() if getattr(args, arg, None) is not None
    }
    return Settings(**overrides)


def _write_csv(path: Path, records: list[dict], columns: tuple[str, ...]) -> None:
    import pandas as pd

    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame.from_records(records, columns=columns).to_csv(path, index=False, encoding="utf-8")
    print(json.dumps({"path": str(path), "rows": len(records)}))


def _query_filters(config: Settings, args: argparse.Namespace) -> q.Filters:
    return q.Filters.from_settings(
        config,
        format=args.format,
        start=args.start,
        end=args.end,
        archetype=args.archetype,
        min_event_players=args.min_event_players,
        min_support=args.min_support,
        include_basic_energy=args.include_basic_energy,
        price_as_of=args.price_as_of,
    )


def _read_command(session: Session, config: Settings, args: argparse.Namespace) -> int:
    verify_dataset(session, config.data_mode)
    if args.command == "resolve":
        records = q.rows(
            session,
            """
            SELECT r.source, r.raw_name, r.raw_set, r.raw_number, r.category, r.status, r.reason,
                   COUNT(DISTINCT di.deck_id) AS decks, SUM(di.quantity) AS copies
            FROM source_card_refs r JOIN deck_items di ON di.source_ref_id = r.id
            WHERE r.identity_id IS NULL GROUP BY r.id ORDER BY copies DESC, r.id
        """,
            {},
        )
        _write_csv(
            args.output,
            [{k: safe_cell(v) for k, v in row.items()} for row in records],
            (
                "source",
                "raw_name",
                "raw_set",
                "raw_number",
                "category",
                "status",
                "reason",
                "decks",
                "copies",
            ),
        )
        return 0
    filters = _query_filters(config, args)
    cohort = q.cohort_summary(session, filters)
    if args.command == "quality":
        print(
            json.dumps(
                {
                    "data_mode": config.data_mode,
                    "filters": filters.model_dump(mode="json"),
                    "cohort": cohort,
                    **q.quality(session, filters),
                },
                default=str,
                indent=2,
            )
        )
        return 0
    if args.dataset == "unpriced":
        records, _ = q.page(
            session,
            f"SELECT * FROM ({q.CARDS_SQL}) cards WHERE decks_with_card > 0",
            {
                **filters.sql_params(),
                "name": None,
                "set_code": None,
                "category": None,
                "unpriced": True,
            },
            "decks_with_card DESC, id",
            args.limit,
            0,
        )
        columns = (
            "data_mode",
            "start",
            "end",
            "format",
            "price_as_of",
            "price_provider",
            "id",
            "display_name",
            "category",
            "decks_with_card",
            "price_status",
        )
        scope = {**filters.model_dump(mode="json"), "data_mode": config.data_mode}
        _write_csv(
            args.output,
            [
                {key: safe_cell(({**scope, **record}).get(key)) for key in columns}
                for record in records
            ],
            columns,
        )
        return 0
    records, _ = q.page(
        session, q.RANKING_SQL, filters.sql_params(), q.RANK_ORDER["value"], args.limit, 0
    )
    _write_csv(
        args.output,
        ranking_records(records, config.data_mode, filters, cohort["valid_decks"]),
        RANK_COLUMNS,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = _configured(args)
        logging.basicConfig(level=config.log_level, format="%(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)
        if args.command == "preflight":
            from app.preflight import run_preflight

            report = run_preflight(config, args.format)
            print(json.dumps(report, default=str, indent=2, ensure_ascii=False))
            return 0 if report["tournament"]["checked"] else 2
        operation = {
            "seed": "seed",
            "refresh": "refresh",
            "ingest": getattr(args, "stage", None),
            "resolve": "resolve" if getattr(args, "resolve_action", None) == "cards" else None,
        }.get(args.command)
        if operation == "seed" and config.data_mode != "fixture":
            raise ValueError("seed requires DATA_MODE=fixture and a separate database")
        if operation and args.dry_run:
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "operation": operation,
                        "mode": config.data_mode,
                        "format": args.format,
                        "full": args.full,
                        "days": config.ingest_days,
                        "max_pages": config.max_pages,
                        "max_tournaments": config.max_tournaments,
                        "price_provider": config.provider,
                        "max_price_calls": config.max_price_calls,
                    },
                    indent=2,
                )
            )
            return 0
        engine = engine_for(config)
        try:
            if operation:
                result = run_ingest(engine, config, operation, args.format, full=args.full)
                print(json.dumps(result, default=str))
                return {"succeeded": 0, "partial": 2, "failed": 1}[result["status"]]
            with Session(engine) as session:
                return _read_command(session, config, args)
        finally:
            engine.dispose()
    except ValidationError as exc:
        logging.error(
            "Invalid configuration or filters: %s",
            [
                {"field": ".".join(map(str, item["loc"])), "message": item["msg"]}
                for item in exc.errors(include_input=False, include_context=False)
            ],
        )
    except (DatasetError, RefreshLocked, ValueError) as exc:
        logging.error("%s", exc)
    except (SQLAlchemyError, OSError) as exc:
        logging.error("Operation failed: %s", type(exc).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
