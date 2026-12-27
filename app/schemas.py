from datetime import datetime
from decimal import Decimal
from typing import Generic, TypeVar

from pydantic import BaseModel

from app.analytics import Category, Filters
from app.config import Format, Mode

T = TypeVar("T")


class Cohort(BaseModel):
    tournaments: int
    tournaments_with_valid_decks: int
    reported_players: int
    quarantined_entries: int
    entries: int
    valid_decks: int
    excluded_decks: int
    dropped_entries: int
    decks_with_record: int
    deck_items: int
    copies_total: int
    mapped_copies: int
    distinct_refs: int
    matched_refs: int
    fully_mapped_decks: int
    full_mapping_coverage: Decimal | None
    mapped_identities: int
    priced_identities: int
    latest_tournament_fetch: datetime | None
    latest_price_observed_at: datetime | None
    deck_coverage: Decimal | None
    mapping_coverage: Decimal | None
    copy_mapping_coverage: Decimal | None
    price_coverage: Decimal | None


class Source(BaseModel):
    name: str
    url: str | None = None


class Context(BaseModel):
    data_mode: Mode
    filters: Filters
    cohort: Cohort
    as_of: datetime
    sources: list[Source]
    warnings: list[str]


class Result(Context, Generic[T]):
    data: T


class RepresentativeCard(BaseModel):
    provider_card_id: str
    display_name: str
    copies: int
    total_copies: int
    image_url: str


class SuggestedCard(BaseModel):
    owned: int
    needed: int
    estimated_unit_price: Decimal | None = None
    retry_at: datetime | None = None
    identity_id: int
    printing_id: int
    variant_core_exposed: bool
    variant_inclusion: float
    exposure: str
    core_exposed: bool
    regulation_mark: str | None
    inclusion: float
    name: str
    category: Category
    set_code: str | None
    number: str | None
    quantity: int
    unit_price: Decimal | None
    priced_printing: str | None


class SuggestedDeck(BaseModel):
    owned_copies: int = 0
    savings: Decimal = Decimal(0)
    representatives: list[RepresentativeCard]
    family: str
    reviewed: bool
    variant_submissions: int
    variant_events: int
    variant_strength: Decimal
    variant_core_exposed: int
    variant_weighted_loss: float
    sibling_copies: float | None
    core_exposed: int
    exposed_copies: int
    weighted_loss: float
    unknown_copies: int
    deck_id: int
    archetype: str
    tournament_id: int
    tournament: str
    starts_at: datetime
    source_url: str | None
    finish_position: int
    reported_players: int
    submissions: int
    events: int
    strength: Decimal
    list_submissions: int
    list_strength: Decimal
    shared_copies: float | None
    cost: Decimal | None
    known_subtotal: Decimal
    approximate_cost: Decimal | None = None
    priced_copies: int
    efficient: bool | None = None
    items: list[SuggestedCard]


class Shortlist(BaseModel):
    families: dict[str, list[str]]
    split_variants: bool
    rotation: bool
    quote_limit: int
    mode: str
    matching_lists: int
    priced_lists: int
    eligible_archetypes: int
    archetypes: list[str]
    pokemon: list[str]
    picks: list[SuggestedDeck]


class Pagination(BaseModel):
    limit: int
    offset: int
    total: int


class Page(Context, Generic[T]):
    data: list[T]
    pagination: Pagination


class Tournament(BaseModel):
    id: int
    source: str
    source_id: str
    source_url: str | None
    name: str
    game: str
    format: Format
    platform: str | None
    starts_at: datetime
    completion_status: str
    fetched_at: datetime
    reported_players: int
    quarantined_entries: int
    standings: int
    valid_decks: int
    dropped_entries: int
    deck_coverage: Decimal | None


class Card(BaseModel):
    id: int
    display_name: str
    category: Category
    basic_energy: bool


class Printing(BaseModel):
    id: int
    provider: str
    provider_card_id: str
    language: str
    provider_set_id: str
    set_name: str
    local_number: str
    name: str
    rarity: str | None
    variants: dict[str, bool]
    image_url: str | None
    legal_standard: bool | None
    legal_expanded: bool | None
    regulation_mark: str | None
    provider_updated_at: datetime | None
    fetched_at: datetime


class PriceReference(BaseModel):
    provider: str
    market: str
    currency: str
    condition: str
    variant: str
    price_type: str
    amount: Decimal
    printing_id: int
    provider_card_id: str
    observed_at: datetime
    provider_as_of: datetime | None
    origin: str
    basis: str


class PricePoint(BaseModel):
    id: int
    printing_id: int
    provider_card_id: str
    provider: str
    market: str
    currency: str
    condition: str
    variant: str
    price_type: str
    amount: Decimal
    observed_at: datetime
    provider_as_of: datetime | None
    fetched_at: datetime
    origin: str
    provider_price_id: str | None


class MappingCount(BaseModel):
    status: str
    distinct_refs: int
    copies: int


class CardSummary(Card):
    equivalence_method: str
    evidence: str | None
    identity_version: int
    printing_count: int
    sets: list[str]
    decks_with_card: int
    usage_rate: Decimal | None
    price_status: str


class CardDetail(Card):
    equivalence_method: str
    evidence: str | None
    identity_version: int
    printings: list[Printing]
    mapping: list[MappingCount]
    price: PriceReference | None
    price_status: str


class RecordMetrics(BaseModel):
    decks_with_record: int
    wins: int
    losses: int
    ties: int
    match_denominator: int
    match_win_rate: Decimal | None
    top_denominator: int
    top_placements: int
    top_k_rate: Decimal | None


class CardMetrics(Card, RecordMetrics):
    decks_with_card: int
    copies_total: int
    avg_copies_when_included: Decimal | None
    event_count_with_card: int
    usage_rate: Decimal | None
    record_coverage: Decimal | None


class ArchetypeUsage(BaseModel):
    archetype: str | None
    decks: int
    decks_with_card: int


class CardStats(CardMetrics):
    archetype_usage: list[ArchetypeUsage]
    price: PriceReference | None
    price_status: str


class CardProfile(CardDetail):
    stats: CardStats


class Ranking(CardMetrics):
    usage_rate: Decimal
    value_score: Decimal
    price_usd: Decimal
    price: PriceReference


class RankCoverage(BaseModel):
    supported_identities: int
    skipped_unpriced: int
    skipped_stale_or_unknown: int


class Rankings(Page[Ranking]):
    formula: str
    ranking_coverage: RankCoverage


class History(Page[PricePoint]):
    policy: str


class DeckSummary(BaseModel):
    approximate_cost: Decimal | None = None
    id: int
    tournament_id: int
    tournament_name: str
    archetype: str | None
    placing: int | None
    total_quantity: int
    validation_status: str
    mapped_copies: int
    known_subtotal: Decimal
    priced_copies: int
    price_coverage: Decimal
    complete_estimate: Decimal | None


class DeckLine(BaseModel):
    estimated_unit_price: Decimal | None = None
    raw_name: str
    raw_set: str | None
    raw_number: str | None
    category: Category
    quantity: int
    status: str
    reason: str | None
    identity_id: int | None
    printing_id: int | None
    price: PriceReference | None


class DeckDetail(DeckSummary):
    cards: list[DeckLine]


class Archetype(RecordMetrics):
    archetype: str | None
    decks: int
    usage_rate: Decimal
    complete_decks: int
    median_complete_cost: Decimal | None
    price_coverage: Decimal


class Unresolved(BaseModel):
    raw_name: str
    raw_set: str | None
    raw_number: str | None
    category: Category
    status: str
    reason: str | None
    copies: int


class Exclusion(BaseModel):
    reason: str
    count: int


class PriceCounts(BaseModel):
    price_points: int
    snapshots: int
    imported_points: int


class RunError(BaseModel):
    stage: str
    code: str


class Window(BaseModel):
    id: int
    start_at: datetime
    cutoff: datetime
    min_players: int


class CompleteWindow(Window):
    completed_at: datetime
    run_id: int


class PendingWindow(Window):
    discovery_complete: bool
    discovered: int
    remaining: int


class RunSummary(BaseModel):
    cutoff: datetime
    id: int
    operation: str
    stage: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    counters: dict[str, int]
    errors: list[RunError]


class UnresolvedReason(BaseModel):
    reason: str
    distinct_refs: int
    copies: int


class Quality(BaseModel):
    unresolved_reasons: list[UnresolvedReason]
    mapping_statuses: list[MappingCount]
    excluded_decks: list[Exclusion]
    unresolved_examples: list[Unresolved]
    ranking: RankCoverage
    price_counts: PriceCounts
    last_completed_window: CompleteWindow | None
    pending_window: PendingWindow | None
    last_run: RunSummary | None
    last_price_run: RunSummary | None
    last_successful_refresh: RunSummary | None


class CollectionTotals(BaseModel):
    tournaments: int
    valid_decks: int
    fully_mapped_decks: int
    distinct_refs: int
    matched_refs: int
    copies_total: int
    mapped_copies: int


class CollectionRun(BaseModel):
    id: int
    operation: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    coverage: CollectionTotals | None
    events_remaining: int | None
    discovery_complete: bool | None


class CollectionHistory(BaseModel):
    data_mode: Mode
    format: Format
    pagination: Pagination
    data: list[CollectionRun]


class Health(BaseModel):
    status: str
    data_mode: Mode
