from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, Field
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import analytics as q
from app import schemas as s
from app.collection import catalog, resolve_owned
from app.config import ROOT, Format, PriceProvider, Settings, settings
from app.db import DatasetError, RefreshLocked, engine_for, verify_dataset
from app.exports import rankings_csv, usage_csv
from app.pricing import quote_deck
from app.recommendations import recommend

STATIC = ROOT / "app" / "static"


@dataclass(frozen=True)
class Paging:
    limit: Annotated[int, Query(ge=1, le=100)] = 25
    offset: Annotated[int, Query(ge=0, le=1000000)] = 0


def _missing(entity: str, key: int) -> HTTPException:
    return HTTPException(404, detail={"code": "not_found", "entity": entity, "id": key})


def _available(session: Session, identity: int) -> dict:
    data = q.one(
        session,
        """
        SELECT id, display_name, category, basic_energy, equivalence_method, evidence, identity_version
        FROM card_identities c WHERE c.id = :id
        AND EXISTS (SELECT 1 FROM card_printings p WHERE p.identity_id = c.id)
    """,
        {"id": identity},
    )
    if data is None:
        raise _missing("card", identity)
    return data


def _sources(config: Settings, filters: q.Filters) -> list[dict]:
    if config.data_mode == "fixture":
        return [{"name": "Handcrafted synthetic fixtures"}]
    sources = [
        {"name": "Limitless championship results", "url": "https://limitlesstcg.com/tournaments"},
        {"name": "Limitless Labs Masters standings", "url": "https://labs.limitlesstcg.com/"},
        {"name": "TCGdex English card catalog", "url": "https://tcgdex.dev/"},
    ]
    if not filters.important_only:
        sources.append(
            {
                "name": "Limitless Play community tournaments",
                "url": "https://play.limitlesstcg.com/",
            }
        )
    if filters.price_provider == "tcgdex":
        sources.append(
            {
                "name": "TCGdex TCGplayer USD market observations",
                "url": "https://tcgdex.dev/markets-prices",
            }
        )
    if filters.price_provider == "justtcg":
        sources.append({"name": "JustTCG USD market estimates", "url": "https://justtcg.com/"})
    return sources


def create_app(config: Settings | None = None, *, engine: Engine | None = None) -> FastAPI:
    config = config or settings()
    db = engine if engine is not None else engine_for(config, read_only=True)
    private_quotes = (
        config.app_env == "local" and config.data_mode == "live" and config.allow_deck_quotes
    )
    app = FastAPI(title="Pokémon TCG Value Lab", version="0.1.0", docs_url=None, redoc_url=None)
    if config.app_env == "production" and config.data_mode == "live" and config.pages_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[config.pages_origin],
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )
    app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")

    def database() -> Iterator[Session]:
        with Session(db) as session:
            try:
                session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                verify_dataset(session, config.data_mode)
            except (SQLAlchemyError, DatasetError) as exc:
                raise HTTPException(503, detail={"code": "database_not_ready"}) from exc
            yield session

    def filters_from_query(
        start: date | None = None,
        end: date | None = None,
        format: Format = "STANDARD",
        min_event_players: Annotated[int | None, Query(ge=1, le=10000)] = None,
        important_only: bool = False,
        archetype: Annotated[str | None, Query(min_length=1, max_length=160)] = None,
        family: Annotated[str | None, Query(min_length=1, max_length=160)] = None,
        min_support: Annotated[int | None, Query(ge=1, le=100000)] = None,
        price_as_of: AwareDatetime | None = None,
        price_provider: PriceProvider | None = None,
        currency: Annotated[str, Query(pattern="^USD$")] = "USD",
        include_basic_energy: bool = False,
    ) -> q.Filters:
        try:
            return q.Filters.from_settings(
                config,
                start=start
                if start or not important_only
                else (end or config.date_window()[1]) - timedelta(days=180),
                important_only=important_only,
                end=end,
                format=format,
                min_event_players=min_event_players,
                archetype=archetype,
                family=family,
                min_support=min_support if min_support is not None or not important_only else 3,
                price_as_of=price_as_of,
                price_provider=(
                    "tcgdex"
                    if private_quotes and price_provider is None and config.provider == "none"
                    else price_provider
                ),
                currency=currency,
                include_basic_energy=include_basic_energy,
            )
        except ValueError as exc:
            issues = getattr(exc, "errors", None)
            message = issues()[0]["msg"] if issues else str(exc)
            raise HTTPException(
                422, detail={"code": "invalid_filters", "message": message}
            ) from exc

    Db = Annotated[Session, Depends(database)]
    Params = Annotated[q.Filters, Depends(filters_from_query)]
    Pages = Annotated[Paging, Depends()]

    def context(
        session: Session,
        filters: q.Filters,
        deck_scope: int | None = None,
        *,
        event_scope: int | None = None,
        cohort: dict | None = None,
    ) -> dict:
        warnings = [
            "Market observations exclude shipping, taxes and fees.",
            "Entry match records describe association within the selected cohort.",
        ]
        if config.data_mode == "fixture":
            warnings.append(
                "All events, cards, match records and prices in this dataset are synthetic."
            )
        else:
            if not filters.important_only:
                warnings.append("Limitless Play data covers community tournaments, mostly online.")
            warnings.append("Championship data samples published top 16 lists only.")
        if filters.price_provider == "none":
            warnings.append("Price collection is disabled for this request.")
        return {
            "data_mode": config.data_mode,
            "filters": filters,
            "as_of": filters.price_as_of,
            "cohort": cohort
            if cohort is not None
            else q.cohort_summary(session, filters, deck_scope, event_scope=event_scope),
            "sources": _sources(config, filters),
            "warnings": warnings,
        }

    def paginated(
        session: Session,
        filters: q.Filters,
        pagination: Paging,
        query: str,
        order: str,
        **params,
    ) -> dict:
        data, paging = q.page(
            session,
            query,
            {**filters.sql_params(), **params},
            order,
            pagination.limit,
            pagination.offset,
        )
        return {**context(session, filters), "data": data, "pagination": paging}

    @app.get("/", include_in_schema=False)
    def home(request: Request) -> FileResponse:
        return FileResponse(
            STATIC / ("index.html" if "view" in request.query_params else "menu.html")
        )

    @app.get("/collection", include_in_schema=False)
    def collection_page() -> FileResponse:
        return FileResponse(STATIC / "collection.html")

    @app.get("/explorer", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/recommend", include_in_schema=False)
    def deck_finder() -> FileResponse:
        return FileResponse(STATIC / "recommend.html")

    @app.get("/api/v1/collection/cards")
    def collection_cards(session: Db, filters: Params) -> dict:
        quotes = {}
        if filters.price_provider != "none":
            rows = q.rows(
                session,
                q.COHORT_PRICING
                + """
                SELECT p.provider_card_id, f.amount
                FROM fresh_prices f JOIN card_printings p ON f.printing_id=p.id
                WHERE f.variant_rank=1
                """,
                filters.sql_params(),
            )
            quotes = {row["provider_card_id"]: str(row["amount"]) for row in rows}
        return {"mode": config.data_mode, "cards": catalog(session)[0], "quotes": quotes}

    @app.post("/api/v1/recommendations", response_model=s.Result[s.Shortlist])
    @app.get("/api/v1/recommendations", response_model=s.Result[s.Shortlist])
    def recommendations(
        session: Db,
        filters: Params,
        budget: Annotated[Decimal | None, Query(ge=0, le=1000000, decimal_places=2)] = None,
        pokemon: Annotated[str | None, Query(min_length=1, max_length=160)] = None,
        mode: Literal["value", "performance"] = "value",
        rotation: bool = False,
        split_variants: bool = False,
        limit: Annotated[int, Query(ge=1, le=20)] = 5,
        options_only: bool = False,
        inventory: dict[str, Annotated[int, Field(strict=True, ge=1, le=9999)]] | None = None,
    ) -> dict:
        try:
            owned, groups = resolve_owned(session, inventory) if inventory else ({}, {})
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        data = recommend(
            session,
            filters,
            budget,
            pokemon,
            mode,
            0 if options_only else limit,
            rotation,
            split_variants,
            owned,
            groups,
        )
        data["quote_limit"] = (
            config.max_price_calls
            if private_quotes
            and filters.price_provider == "tcgdex"
            and filters.format == "STANDARD"
            else 0
        )
        return {**context(session, filters), "data": data}

    if private_quotes:

        @app.post("/api/v1/recommendations/{deck_id}/quote")
        def update_quote(deck_id: int, request: Request) -> dict:
            if (
                request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
                or request.headers.get("origin") != str(request.base_url).rstrip("/")
                or request.headers.get("x-deck-quote") != "refresh"
            ):
                raise HTTPException(403, "Local same-origin requests only")
            writer = engine if engine is not None else engine_for(config)
            try:
                result = quote_deck(writer, config, deck_id)
                return {k: result[k] for k in ("status", "counts", "run_id")}
            except RefreshLocked as exc:
                raise HTTPException(409, "Collector busy. Try again later.") from exc
            finally:
                if engine is None:
                    writer.dispose()

    @app.get("/methodology", include_in_schema=False)
    def methodology() -> FileResponse:
        return FileResponse(STATIC / "methodology.html")

    @app.get("/docs", include_in_schema=False)
    def documentation() -> Response:
        assets = "/static/vendor/swagger-ui"
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title=f"{app.title} API",
            swagger_js_url=f"{assets}/swagger-ui-bundle.js",
            swagger_css_url=f"{assets}/swagger-ui.css",
            swagger_favicon_url="data:,",
        )

    @app.get("/health/live", response_model=s.Health)
    def live() -> dict:
        return {"status": "alive", "data_mode": config.data_mode}

    @app.get("/health/ready", response_model=s.Health)
    def ready(_session: Db) -> dict:
        return {"status": "ready", "data_mode": config.data_mode}

    @app.get("/api/v1/tournaments", response_model=s.Page[s.Tournament])
    def tournaments(session: Db, filters: Params, pagination: Pages) -> dict:
        return paginated(session, filters, pagination, q.EVENTS_SQL, "starts_at DESC, id")

    @app.get("/api/v1/tournaments/{tournament_id}", response_model=s.Result[s.Tournament])
    def tournament(tournament_id: int, session: Db, filters: Params) -> dict:
        event = q.one(
            session,
            "SELECT starts_at, format, reported_players FROM tournaments WHERE id = :id",
            {"id": tournament_id},
        )
        if event is None:
            raise _missing("tournament", tournament_id)
        start = event["starts_at"].date()
        event_filters = filters.model_copy(
            update={
                "start": start,
                "end": start + timedelta(days=1),
                "format": event["format"],
                "min_event_players": max(
                    1, min(filters.min_event_players, event["reported_players"])
                ),
                "archetype": None,
                "family": None,
            }
        )
        data = q.one(
            session,
            q.EVENTS_SQL,
            event_filters.sql_params(event_scope=tournament_id),
        )
        if data is None:
            raise _missing("tournament", tournament_id)
        return {**context(session, event_filters, event_scope=tournament_id), "data": data}

    @app.get("/api/v1/cards", response_model=s.Page[s.CardSummary])
    def cards(
        session: Db,
        filters: Params,
        pagination: Pages,
        name: Annotated[str | None, Query(max_length=160)] = None,
        set_code: Annotated[str | None, Query(max_length=64)] = None,
        category: q.Category | None = None,
        unpriced: bool = False,
    ) -> dict:
        return paginated(
            session,
            filters,
            pagination,
            q.CARDS_SQL,
            "decks_with_card DESC, lower(display_name), id",
            name=name,
            set_code=set_code,
            category=category,
            unpriced=unpriced,
        )

    @app.get("/api/v1/cards/{card_id}", response_model=s.Result[s.CardProfile])
    def card(card_id: int, session: Db, filters: Params) -> dict:
        data = _available(session, card_id)
        data["printings"] = q.rows(
            session,
            """
            SELECT p.*, s.provider_set_id, s.name AS set_name FROM card_printings p
            JOIN card_sets s ON s.id = p.set_id WHERE p.identity_id = :id ORDER BY p.id
        """,
            {"id": card_id},
        )
        data["mapping"] = q.rows(
            session,
            q.COHORT
            + """
            SELECT r.status, COUNT(DISTINCT r.id) AS distinct_refs, SUM(i.quantity) AS copies
            FROM scoped_items i JOIN source_card_refs r ON r.id = i.source_ref_id
            WHERE i.identity_id = :identity GROUP BY r.status ORDER BY r.status
        """,
            {**filters.sql_params(), "identity": card_id},
        )
        stats = q.one(session, q.CARD_STATS_SQL, {**filters.sql_params(), "identity": card_id})
        data.update(stats=stats, price=stats["price"], price_status=stats["price_status"])
        return {**context(session, filters), "data": data}

    @app.get("/api/v1/cards/{card_id}/stats", response_model=s.Result[s.CardStats])
    def card_stats(card_id: int, session: Db, filters: Params) -> dict:
        data = q.one(session, q.CARD_STATS_SQL, {**filters.sql_params(), "identity": card_id})
        if data is None:
            raise _missing("card", card_id)
        return {**context(session, filters), "data": data}

    @app.get("/api/v1/cards/{card_id}/prices", response_model=s.History)
    def card_prices(
        card_id: int,
        session: Db,
        filters: Params,
        pagination: Pages,
        printing: Annotated[int | None, Query(gt=0)] = None,
        variant: Annotated[str | None, Query(max_length=24)] = None,
    ) -> dict:
        _available(session, card_id)
        return {
            **paginated(
                session,
                filters,
                pagination,
                q.HISTORY_SQL,
                "observed_at DESC, id DESC",
                identity=card_id,
                printing=printing,
                variant=variant,
            ),
            "policy": "Observed points per printing, condition, variant and origin. Missing dates have no observation.",
        }

    CardName = Annotated[str | None, Query(min_length=1, max_length=160)]

    @app.get("/api/v1/rankings/usage", response_model=s.Page[s.CardMetrics])
    def usage(
        session: Db,
        filters: Params,
        pagination: Pages,
        sort: q.UsageSort = "usage",
        name: CardName = None,
    ) -> dict:
        """Rank mapped cards by deck inclusion or results, regardless of price availability."""
        data, paging, cohort = q.usage_page(
            session, filters, sort, name, pagination.limit, pagination.offset
        )
        return {**context(session, filters, cohort=cohort), "data": data, "pagination": paging}

    @app.get("/api/v1/rankings/usage.csv", response_class=Response)
    def usage_export(
        session: Db,
        filters: Params,
        pagination: Pages,
        sort: q.UsageSort = "usage",
        name: CardName = None,
    ) -> Response:
        report = usage(session, filters, pagination, sort, name)
        return Response(
            usage_csv(report, sort, name),
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="tcg-usage.csv"',
                "X-Total-Count": str(report["pagination"]["total"]),
            },
        )

    @app.get("/api/v1/rankings/value", response_model=s.Rankings)
    def rankings(
        session: Db, filters: Params, pagination: Pages, sort: q.RankSort = "value"
    ) -> dict:
        return {
            **paginated(session, filters, pagination, q.RANKING_SQL, q.RANK_ORDER[sort]),
            "formula": q.VALUE_FORMULA,
            "ranking_coverage": q.ranking_coverage(session, filters),
        }

    @app.get("/api/v1/rankings/value.csv", response_class=Response)
    def csv_export(
        session: Db, filters: Params, pagination: Pages, sort: q.RankSort = "value"
    ) -> Response:
        report = paginated(session, filters, pagination, q.RANKING_SQL, q.RANK_ORDER[sort])
        return Response(
            rankings_csv(
                report["data"], config.data_mode, filters, report["cohort"]["valid_decks"]
            ),
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="tcg-value-rankings.csv"',
                "X-Total-Count": str(report["pagination"]["total"]),
            },
        )

    @app.get("/api/v1/decks", response_model=s.Page[s.DeckSummary])
    def decks(session: Db, filters: Params, pagination: Pages) -> dict:
        return paginated(
            session,
            filters,
            pagination,
            q.DECKS_SQL,
            "complete_estimate ASC NULLS LAST, priced_copies DESC, id",
        )

    @app.get("/api/v1/decks/{deck_id}", response_model=s.Result[s.DeckDetail])
    def deck(deck_id: int, session: Db, filters: Params) -> dict:
        data = q.one(
            session,
            """
            SELECT d.id, d.total_quantity, d.validation_status, e.tournament_id, e.finish_position AS "placing",
                   e.archetype, t.name AS tournament_name, t.starts_at, t.format,
                   t.reported_players
            FROM decks d JOIN entries e ON e.id = d.entry_id
            JOIN tournaments t ON t.id = e.tournament_id WHERE d.id = :id
        """,
            {"id": deck_id},
        )
        if data is None:
            raise _missing("deck", deck_id)
        start = data["starts_at"].date()
        deck_filters = filters.model_copy(
            update={
                "start": start,
                "end": start + timedelta(days=1),
                "format": data["format"],
                "min_event_players": max(
                    1, min(filters.min_event_players, data["reported_players"])
                ),
                "archetype": None,
                "family": None,
            }
        )
        params = deck_filters.sql_params(deck_id, event_scope=data["tournament_id"])
        costs = q.one(session, q.DECKS_SQL, params) or {
            "mapped_copies": 0,
            "known_subtotal": 0,
            "priced_copies": 0,
            "price_coverage": 0,
            "complete_estimate": None,
        }
        mapped_cards = q.rows(
            session,
            q.COHORT_PRICING
            + q.ESTIMATES
            + """
            SELECT r.raw_name, r.raw_set, r.raw_number, r.category, di.quantity,
                   CASE WHEN rp.id IS NULL THEN est.amount END AS estimated_unit_price,
                   r.status, r.reason, r.identity_id, r.printing_id,
        """
            + q.PRICE_JSON
            + """
            FROM deck_items di JOIN source_card_refs r ON r.id = di.source_ref_id
            LEFT JOIN estimates est ON est.printing_id=r.printing_id
            LEFT JOIN reference_prices rp ON rp.identity_id = r.identity_id
            LEFT JOIN card_printings pp ON pp.id = rp.printing_id
            WHERE di.deck_id = :deck_scope
            ORDER BY r.category, lower(r.raw_name), r.id
        """,
            params,
        )
        return {
            **context(session, deck_filters, deck_id, event_scope=data["tournament_id"]),
            "data": {**data, **costs, "cards": mapped_cards},
        }

    @app.get("/api/v1/archetypes", response_model=s.Page[s.Archetype])
    def archetypes(
        session: Db,
        filters: Params,
        pagination: Pages,
        group_by: Literal["variant", "family"] = "variant",
    ) -> dict:
        return paginated(
            session,
            filters,
            pagination,
            q.group_summary(group_by == "family"),
            "decks DESC, archetype NULLS LAST",
        )

    @app.get("/api/v1/collection/history", response_model=s.CollectionHistory)
    def collection_history(session: Db, pagination: Pages, format: Format = "STANDARD") -> dict:
        """UTC run history across the retained format. Missing snapshots stay null."""
        data, paging = q.page(
            session,
            q.COLLECTION_HISTORY,
            {"format": format, "mode": config.data_mode},
            "id DESC",
            pagination.limit,
            pagination.offset,
        )
        return {"data_mode": config.data_mode, "format": format, "pagination": paging, "data": data}

    @app.get("/api/v1/quality", response_model=s.Result[s.Quality])
    def quality(session: Db, filters: Params) -> dict:
        return {**context(session, filters), "data": q.quality(session, filters)}

    return app


app = create_app()
