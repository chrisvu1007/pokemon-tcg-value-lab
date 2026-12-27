import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text

from app.config import ROOT, Settings
from app.db import engine_for
from app.ingest import run_ingest
from app.models import Base


@pytest.fixture(scope="session")
def postgres() -> Iterator[tuple[Engine, Settings]]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is needed for PostgreSQL integration")
    settings = Settings(
        _env_file=None,
        database_url=url,
        data_mode="fixture",
        price_provider="fixture",
        app_env="local",
    )
    owner = engine_for(settings)
    schema = "tcg_test_" + uuid4().hex
    with owner.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(
        url,
        hide_parameters=True,
        connect_args={"options": f"-c timezone=UTC -c search_path={schema}"},
    )
    try:
        migration = Config(str(ROOT / "alembic.ini"))
        with engine.begin() as connection:
            migration.attributes["connection"] = connection
            command.upgrade(migration, "head")
        yield engine, settings
    finally:
        engine.dispose()
        with owner.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        owner.dispose()


@pytest.fixture
def empty_pg(postgres) -> tuple[Engine, Settings]:
    engine, settings = postgres
    with engine.begin() as connection:
        names = ", ".join(
            t for t in Base.metadata.tables if t not in {"deck_families", "deck_variants"}
        )
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    return engine, settings


@pytest.fixture
def demo_pg(empty_pg) -> tuple[Engine, Settings]:
    engine, settings = empty_pg
    assert run_ingest(engine, settings, "seed")["status"] == "succeeded"
    return engine, settings
