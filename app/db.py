from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.config import Settings

SCHEMA_REVISION = "20261129_0001"
REFRESH_LOCK = 602611290001


class DatasetError(RuntimeError):
    """The schema or dataset is incompatible with the requested mode."""


class RefreshLocked(RuntimeError):
    """A writer already holds the database refresh lock."""


def engine_for(config: Settings, *, read_only: bool = False) -> Engine:
    return create_engine(
        (config.read_database_url or config.database_url) if read_only else config.database_url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 5, "options": "-c timezone=UTC"},
    )


def verify_dataset(session: Session, mode: str) -> None:
    versions = session.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    if versions != [SCHEMA_REVISION]:
        raise DatasetError("Database schema needs the application migration")
    stored = session.execute(text("SELECT mode FROM dataset WHERE id = 1")).scalar_one_or_none()
    if stored is not None and stored != mode:
        raise DatasetError("Database dataset mode differs from DATA_MODE")


@contextmanager
def refresh_lock(engine: Engine) -> Iterator[None]:
    with engine.connect() as connection:
        locked = connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": REFRESH_LOCK}
        ).scalar_one()
        connection.commit()
        if not locked:
            raise RefreshLocked("A refresh is already running")
        try:
            yield
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": REFRESH_LOCK})
            connection.commit()
