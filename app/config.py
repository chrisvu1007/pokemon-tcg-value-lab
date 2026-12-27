from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

Mode = Literal["fixture", "live"]
Format = Literal["STANDARD", "EXPANDED"]
PriceProvider = Literal["fixture", "tcgdex", "justtcg", "none"]
FIXTURE_START = date(2025, 2, 1)
FIXTURE_END = date(2025, 3, 1)
FIXTURE_NOW = datetime(2025, 3, 1, 12, tzinfo=UTC)
ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: str = Field(
        default="postgresql+psycopg://tcg:local_demo_only@127.0.0.1:5432/tcg", repr=False
    )
    read_database_url: str | None = Field(default=None, repr=False)
    app_env: Literal["local", "production"] = "local"
    data_mode: Mode = "fixture"
    limitless_api_key: SecretStr | None = None
    justtcg_api_key: SecretStr | None = None
    price_provider: PriceProvider | None = None
    allow_deck_quotes: bool = False
    price_currency: Literal["USD"] = "USD"
    price_collect_daily: bool = False
    price_max_age_days: int = Field(default=7, ge=1, le=365)
    price_floor: Decimal = Field(default=Decimal("0.10"), gt=0, le=100)
    request_timeout: float = Field(default=12, gt=0, le=60)
    request_attempts: int = Field(default=4, ge=1, le=4)
    request_max_wait: float = Field(default=30, gt=0, le=60)
    max_pages: int = Field(default=5, ge=1, le=50)
    max_tournaments: int = Field(default=20, ge=1, le=100)
    recent_tournaments: int = Field(default=0, ge=0, le=99)
    ingest_days: int = Field(default=30, ge=1, le=365)
    overlap_days: int = Field(default=7, ge=1, le=30)
    min_event_players: int = Field(default=8, ge=1, le=10000)
    min_support: int | None = Field(default=None, ge=1, le=100000)
    top_k: int | None = Field(default=None, ge=1, le=1000)
    catalog_max_calls: int = Field(default=180, ge=1, le=500)
    catalog_cache_days: int = Field(default=30, ge=1, le=365)
    max_price_calls: int = Field(default=20, ge=1, le=900)
    justtcg_minute_cap: int = Field(default=5, ge=1, le=10)
    justtcg_daily_cap: int = Field(default=50, ge=1, le=100)
    justtcg_monthly_cap: int = Field(default=500, ge=1, le=1000)
    justtcg_batch_size: int = Field(default=20, ge=1, le=20)
    justtcg_import_history: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    pages_origin: Literal["https://chrisvu1007.github.io"] | None = None
    enable_public_live_data: bool = False
    config_dir: Path = ROOT / "config"

    @model_validator(mode="after")
    def validate_database_and_mode(self) -> "Settings":
        if self.max_price_calls > 100 and not (
            self.app_env == "local" and self.data_mode == "live" and self.provider == "tcgdex"
        ):
            raise ValueError("Only local TCGdex collection supports more than 100 price calls")
        if self.recent_tournaments and (
            self.recent_tournaments >= self.max_tournaments or self.max_pages < 2
        ):
            raise ValueError("Reserve at least one backfill slot and one page for each stream")
        for url in (self.database_url, self.read_database_url):
            if url is None:
                continue
            try:
                driver = make_url(url).drivername
            except Exception:
                raise ValueError("Database URLs must be PostgreSQL psycopg URLs") from None
            if driver != "postgresql+psycopg":
                raise ValueError("Database URLs must use postgresql+psycopg")
        if self.data_mode == "live" and self.price_provider == "fixture":
            raise ValueError("Fixture prices cannot be configured in live mode")
        if self.data_mode == "fixture" and self.price_provider not in (None, "fixture", "none"):
            raise ValueError("Live price providers cannot be configured in fixture mode")
        if self.app_env == "production" and self.data_mode == "live":
            if not self.enable_public_live_data:
                raise ValueError("Public live data requires ENABLE_PUBLIC_LIVE_DATA=true")
        return self

    @property
    def provider(self) -> PriceProvider:
        return self.price_provider or ("fixture" if self.data_mode == "fixture" else "none")

    @property
    def support(self) -> int:
        return self.min_support or (2 if self.data_mode == "fixture" else 10)

    @property
    def top_cut(self) -> int:
        return self.top_k or (2 if self.data_mode == "fixture" else 8)

    def analytics_now(self) -> datetime:
        return FIXTURE_NOW if self.data_mode == "fixture" else datetime.now(UTC)

    def date_window(self) -> tuple[date, date]:
        if self.data_mode == "fixture":
            return FIXTURE_START, FIXTURE_END
        today = self.analytics_now().date()
        return today - timedelta(days=self.ingest_days), today + timedelta(days=1)


@lru_cache
def settings() -> Settings:
    return Settings()
