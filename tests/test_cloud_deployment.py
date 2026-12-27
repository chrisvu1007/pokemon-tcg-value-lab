"""Cloud API contract. All requests stay inside the test process."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics import Filters
from app.config import Settings
from app.db import engine_for
from app.domain import CatalogCard
from app.main import create_app
from app.models import CardPrinting, Dataset, PriceObservation
from app.resolver import Rules, store_card


def cloud_settings(**overrides):
    values = {
        "app_env": "production",
        "data_mode": "live",
        "enable_public_live_data": True,
        "price_provider": "tcgdex",
        "allow_deck_quotes": False,
        "read_database_url": (
            "postgresql+psycopg://tcg_reader@host.invalid/tcg"
            "?sslmode=verify-full&sslrootcert=system"
        ),
    }
    return Settings(_env_file=None, **{**values, **overrides})


def test_cloud_uses_reader_and_never_offers_private_quote_requests():
    config = cloud_settings()
    db = engine_for(config, read_only=True)
    try:
        assert db.url.username == "tcg_reader"
        assert db.url.query["sslmode"] == "verify-full"
        routes = create_app(config, engine=db).openapi()["paths"]
        assert "/health/ready" in routes
        assert "/api/v1/cards/{card_id}/prices" in routes
        assert not any(path.endswith("/quote") for path in routes)
    finally:
        db.dispose()
    with pytest.raises(ValueError, match="ENABLE_PUBLIC_LIVE_DATA"):
        cloud_settings(enable_public_live_data=False)
    with pytest.raises(ValueError, match="unavailable"):
        Filters.from_settings(cloud_settings(price_provider="none"), price_provider="tcgdex")


@pytest.mark.postgres
def test_cloud_reads_stored_market_history(empty_pg):
    db, _ = empty_pg
    config = cloud_settings()
    observed = datetime(2026, 12, 26, 8, tzinfo=UTC)
    with Session(db) as session, session.begin():
        session.add(Dataset(id=1, mode="live"))
        printing = store_card(
            session,
            Rules.load(config.config_dir),
            CatalogCard(
                "tcgdex",
                "me01-056",
                "me01",
                "Mega Evolution",
                "056",
                "Alakazam",
                "pokemon",
                observed,
            ),
        )
        identity = session.scalar(
            select(CardPrinting.identity_id).where(CardPrinting.id == printing)
        )
        session.add(
            PriceObservation(
                provider="tcgdex",
                printing_id=printing,
                market="tcgplayer",
                currency="USD",
                variant="holo",
                condition="unspecified",
                price_type="market",
                amount=Decimal("2.75"),
                observed_at=observed,
                provider_as_of=observed,
                fetched_at=observed,
                snapshot_day=observed.date(),
                origin="snapshot",
            )
        )
    path = f"/api/v1/cards/{identity}/prices"
    with TestClient(create_app(config, engine=db)) as api:
        assert api.get("/health/ready").json() == {"status": "ready", "data_mode": "live"}
        result = api.get("/api/v1/collection/cards", params={"price_as_of": "2026-12-27T00:00:00Z"})
        assert Decimal(result.json()["quotes"]["me01-056"]) == Decimal("2.75")
        stale = api.get("/api/v1/collection/cards", params={"price_as_of": "2027-01-10T00:00:00Z"})
        assert stale.json()["quotes"] == {}
        response = api.get(
            path,
            params={
                "start": "2026-11-01",
                "end": "2026-12-27",
                "price_as_of": "2026-12-27T00:00:00Z",
            },
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert len(data) == 1
        assert Decimal(data[0]["amount"]) == Decimal("2.75")
        assert api.get(path, params={"price_provider": "justtcg"}).status_code == 422
