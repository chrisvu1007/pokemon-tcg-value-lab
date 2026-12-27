from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )

    type_annotation_map = {datetime: DateTime(timezone=True)}


class Dataset(Base):
    __tablename__ = "dataset"
    __table_args__ = (
        CheckConstraint("id = 1", name="singleton"),
        CheckConstraint("mode IN ('fixture','live')", name="mode"),
    )
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    mode: Mapped[str] = mapped_column(String(8))


class Tournament(Base):
    __tablename__ = "tournaments"
    __table_args__ = (
        UniqueConstraint("source", "source_id"),
        CheckConstraint("reported_players >= 0", name="players"),
        CheckConstraint("format IN ('STANDARD','EXPANDED')", name="format"),
        CheckConstraint("game = 'PTCG'", name="game"),
        CheckConstraint("completion_status IN ('finished','inferred_finished')", name="completion"),
        Index("ix_tournaments_cohort", "game", "format", "starts_at", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(24))
    source_id: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(Text)
    game: Mapped[str] = mapped_column(String(12))
    format: Mapped[str] = mapped_column(String(12))
    starts_at: Mapped[datetime]
    platform: Mapped[str | None] = mapped_column(String(40))
    completion_status: Mapped[str] = mapped_column(String(24))
    reported_players: Mapped[int]
    quarantined_entries: Mapped[int] = mapped_column(Integer, server_default="0")
    source_url: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime]


class Championship(Base):
    __tablename__ = "championships"
    tournament_id: Mapped[int] = mapped_column(
        ForeignKey("tournaments.id", ondelete="CASCADE"), primary_key=True
    )
    country: Mapped[str] = mapped_column(String(2))
    tier: Mapped[str] = mapped_column(String(24))
    division: Mapped[str] = mapped_column(String(16))
    official: Mapped[bool]
    in_person: Mapped[bool]
    standings_url: Mapped[str] = mapped_column(Text)
    top_n: Mapped[int]


class JapanTournament(Base):
    """A separate event index for the Japanese release and format calendar."""

    __tablename__ = "japan_tournaments"
    source_url: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    starts_on: Mapped[date]
    format: Mapped[str] = mapped_column(String(24))
    reported_players: Mapped[int]


class DeckFamily(Base):
    __tablename__ = "deck_families"
    name: Mapped[str] = mapped_column(String(160), primary_key=True)


class DeckVariant(Base):
    __tablename__ = "deck_variants"
    source: Mapped[str] = mapped_column(String(24), primary_key=True)
    format: Mapped[str] = mapped_column(String(12), primary_key=True)
    label: Mapped[str] = mapped_column(String(160), primary_key=True)
    family: Mapped[str] = mapped_column(ForeignKey("deck_families.name"))


class Entry(Base):
    __tablename__ = "entries"
    __table_args__ = (
        UniqueConstraint("tournament_id", "source_key"),
        CheckConstraint("finish_position > 0", name="finish_position"),
        CheckConstraint("wins >= 0 AND losses >= 0 AND ties >= 0", name="record"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tournament_id: Mapped[int] = mapped_column(ForeignKey("tournaments.id", ondelete="CASCADE"))
    source_key: Mapped[str] = mapped_column(String(64))
    finish_position: Mapped[int | None]
    wins: Mapped[int | None]
    losses: Mapped[int | None]
    ties: Mapped[int | None]
    archetype: Mapped[str | None] = mapped_column(Text)
    dropped: Mapped[bool | None]
    eligible: Mapped[bool] = mapped_column(Boolean)


class Deck(Base):
    __tablename__ = "decks"
    __table_args__ = (
        CheckConstraint("total_quantity >= 0", name="quantity"),
        CheckConstraint("validation_status <> 'valid' OR total_quantity = 60", name="size"),
        CheckConstraint(
            "validation_status IN ('valid','missing','wrong_size','malformed','multi_deck')",
            name="status",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), unique=True)
    total_quantity: Mapped[int]
    validation_status: Mapped[str] = mapped_column(String(16))
    source_hash: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime]


class DeckItem(Base):
    __tablename__ = "deck_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity"),)
    deck_id: Mapped[int] = mapped_column(
        ForeignKey("decks.id", ondelete="CASCADE"), primary_key=True
    )
    source_ref_id: Mapped[int] = mapped_column(
        ForeignKey("source_card_refs.id"), primary_key=True, index=True
    )
    quantity: Mapped[int]


class CardSet(Base):
    __tablename__ = "card_sets"
    __table_args__ = (UniqueConstraint("provider", "provider_set_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(18))
    provider_set_id: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(Text)
    release_date: Mapped[date | None]


class CardIdentity(Base):
    __tablename__ = "card_identities"
    id: Mapped[int] = mapped_column(primary_key=True)
    stable_key: Mapped[str] = mapped_column(String(190), unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(16))
    basic_energy: Mapped[bool]
    equivalence_method: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[str | None] = mapped_column(Text)
    identity_version: Mapped[int] = mapped_column(Integer, server_default="1")


class CardPrinting(Base):
    __tablename__ = "card_printings"
    __table_args__ = (
        UniqueConstraint("provider", "provider_card_id", "language"),
        Index("ix_card_printings_set_number", "set_id", "local_number"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(18))
    provider_card_id: Mapped[str] = mapped_column(String(100))
    language: Mapped[str] = mapped_column(String(8))
    set_id: Mapped[int] = mapped_column(ForeignKey("card_sets.id"))
    local_number: Mapped[str] = mapped_column(String(32))
    identity_id: Mapped[int] = mapped_column(ForeignKey("card_identities.id"), index=True)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(16))
    rarity: Mapped[str | None] = mapped_column(Text)
    variants: Mapped[dict] = mapped_column(JSON)
    image_url: Mapped[str | None] = mapped_column(Text)
    legal_standard: Mapped[bool | None]
    legal_expanded: Mapped[bool | None]
    regulation_mark: Mapped[str | None] = mapped_column(String(12))
    tcgplayer_id: Mapped[str | None] = mapped_column(String(40))
    provider_updated_at: Mapped[datetime | None]
    fetched_at: Mapped[datetime]


class SourceCardRef(Base):
    __tablename__ = "source_card_refs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('exact','approved_alias','approved_equivalence','ambiguous','unmatched')",
            name="status",
        ),
        CheckConstraint(
            "(status IN ('exact','approved_alias','approved_equivalence')) = (identity_id IS NOT NULL)",
            name="status_identity",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    ref_key: Mapped[str] = mapped_column(String(64), unique=True)
    source: Mapped[str] = mapped_column(String(18))
    raw_name: Mapped[str] = mapped_column(Text)
    raw_set: Mapped[str | None] = mapped_column(String(64))
    raw_number: Mapped[str | None] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(16))
    language: Mapped[str] = mapped_column(String(8))
    source_card_id: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(24))
    printing_id: Mapped[int | None] = mapped_column(ForeignKey("card_printings.id"))
    identity_id: Mapped[int | None] = mapped_column(ForeignKey("card_identities.id"), index=True)
    method: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    resolver_version: Mapped[int]


class PriceObservation(Base):
    __tablename__ = "price_observations"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "printing_id",
            "market",
            "currency",
            "variant",
            "condition",
            "price_type",
            "observed_at",
            name="uq_price_observation_point",
        ),
        UniqueConstraint(
            "provider",
            "printing_id",
            "market",
            "currency",
            "variant",
            "condition",
            "price_type",
            "snapshot_day",
            name="uq_price_snapshot_day",
        ),
        CheckConstraint("amount > 0", name="positive"),
        CheckConstraint("currency = 'USD'", name="currency"),
        CheckConstraint(
            "(origin = 'snapshot' AND snapshot_day IS NOT NULL) OR "
            "(origin = 'provider_history' AND snapshot_day IS NULL)",
            name="origin",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(18))
    printing_id: Mapped[int] = mapped_column(ForeignKey("card_printings.id"))
    market: Mapped[str] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(3))
    variant: Mapped[str] = mapped_column(String(24))
    condition: Mapped[str] = mapped_column(String(24))
    price_type: Mapped[str] = mapped_column(String(24))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    observed_at: Mapped[datetime]
    provider_as_of: Mapped[datetime | None]
    fetched_at: Mapped[datetime]
    origin: Mapped[str] = mapped_column(String(24))
    snapshot_day: Mapped[date | None] = mapped_column(Date)
    provider_price_id: Mapped[str | None] = mapped_column(String(130))


Index(
    "ix_price_printing_source_at",
    PriceObservation.printing_id,
    PriceObservation.provider,
    PriceObservation.currency,
    PriceObservation.observed_at.desc(),
)


class IngestRun(Base):
    __tablename__ = "ingest_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    mode: Mapped[str] = mapped_column(String(8))
    operation: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    cutoff: Mapped[datetime]
    stage: Mapped[str | None] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(14))
    checkpoint: Mapped[dict] = mapped_column(JSON)
    counters: Mapped[dict] = mapped_column(JSON)
    errors: Mapped[list] = mapped_column(JSON)


class IngestJob(Base):
    __tablename__ = "ingest_jobs"
    source: Mapped[str] = mapped_column(String(18), primary_key=True)
    stage: Mapped[str] = mapped_column(String(24), primary_key=True)
    object_key: Mapped[str] = mapped_column(String(150), primary_key=True)
    status: Mapped[str] = mapped_column(String(14))
    attempts: Mapped[int]
    next_retry_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    checkpoint: Mapped[dict] = mapped_column(JSON)
    last_error: Mapped[str | None] = mapped_column(Text)


class QuotaUsage(Base):
    __tablename__ = "quota_usage"
    __table_args__ = (CheckConstraint("calls > 0", name="positive"),)
    provider: Mapped[str] = mapped_column(String(18), primary_key=True)
    period_type: Mapped[str] = mapped_column(String(8), primary_key=True)
    period_start: Mapped[datetime] = mapped_column(primary_key=True)
    calls: Mapped[int]


class EventWindow(Base):
    __tablename__ = "event_windows"
    id: Mapped[int] = mapped_column(primary_key=True)
    format: Mapped[str] = mapped_column(String(12), index=True)
    start_at: Mapped[datetime]
    cutoff: Mapped[datetime]
    min_players: Mapped[int]
    next_page: Mapped[int] = mapped_column(default=1)
    anchor: Mapped[list] = mapped_column(JSON, default=list)
    exhausted: Mapped[bool] = mapped_column(default=False)
    completed_at: Mapped[datetime | None]
    completed_run_id: Mapped[int | None] = mapped_column(ForeignKey("ingest_runs.id"))


class EventWork(Base):
    __tablename__ = "event_work"
    window_id: Mapped[int] = mapped_column(ForeignKey("event_windows.id"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    starts_at: Mapped[datetime]
    players: Mapped[int]
    done: Mapped[bool] = mapped_column(default=False)


class PriceAttempt(Base):
    __tablename__ = "price_attempts"
    provider: Mapped[str] = mapped_column(String(18), primary_key=True)
    printing_id: Mapped[int] = mapped_column(ForeignKey("card_printings.id"), primary_key=True)
    attempted_at: Mapped[datetime]
    retry_at: Mapped[datetime | None]
    outcome: Mapped[str] = mapped_column(String(12))
    misses: Mapped[int] = mapped_column(default=0)
