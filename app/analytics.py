from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Format, PriceProvider, Settings
from app.domain import PRICE_MARKETS

VALUE_FORMULA = "(100 × usage_rate) / max(reference_price_usd, price_floor_usd)"
UsageSort = Literal["usage", "copies", "win_rate", "top_k", "name"]
RankSort = Literal["value", "usage", "price", "win_rate", "copies", "name"]
Category = Literal["pokemon", "trainer", "energy"]


class Filters(BaseModel):
    start: date
    end: date
    format: Format = "STANDARD"
    min_event_players: int = Field(ge=1, le=10000)
    important_only: bool = False
    archetype: str | None = Field(default=None, min_length=1, max_length=160)
    family: str | None = Field(default=None, min_length=1, max_length=160)
    min_support: int = Field(ge=1, le=100000)
    top_k: int = Field(ge=1, le=1000)
    price_as_of: AwareDatetime
    price_provider: PriceProvider
    currency: Literal["USD"] = "USD"
    include_basic_energy: bool = False
    price_floor_usd: Decimal
    price_max_age_days: int

    @model_validator(mode="after")
    def date_order(self) -> "Filters":
        if self.end <= self.start:
            raise ValueError("end must be after start (exclusive UTC date)")
        return self

    @classmethod
    def from_settings(cls, config: Settings, **values: object) -> "Filters":
        start, end = config.date_window()
        options = {
            "start": start,
            "end": end,
            "min_event_players": config.min_event_players,
            "min_support": config.support,
            "top_k": config.top_cut,
            "price_as_of": config.analytics_now(),
            "price_provider": config.provider,
            "price_floor_usd": config.price_floor,
            "price_max_age_days": config.price_max_age_days,
            **{key: value for key, value in values.items() if value is not None},
        }
        filters = cls.model_validate(options)
        if (filters.price_provider == "fixture" and config.data_mode != "fixture") or (
            config.data_mode == "fixture" and filters.price_provider not in {"fixture", "none"}
        ):
            raise ValueError("price_provider conflicts with the active dataset")
        if config.app_env == "production" and filters.price_provider not in {
            config.provider,
            "none",
        }:
            raise ValueError("price_provider is unavailable in this deployment")
        return filters

    def sql_params(self, deck_scope: int | None = None, *, event_scope: int | None = None) -> dict:
        return {
            **self.model_dump(),
            "market": PRICE_MARKETS.get(self.price_provider, "disabled"),
            "start_at": datetime(self.start.year, self.start.month, self.start.day, tzinfo=UTC),
            "end_at": datetime(self.end.year, self.end.month, self.end.day, tzinfo=UTC),
            "deck_scope": deck_scope,
            "event_scope": event_scope,
        }


COHORT = """
WITH events AS (
    SELECT t.* FROM tournaments t LEFT JOIN championships ch ON ch.tournament_id=t.id
    WHERE game = 'PTCG' AND format = :format AND reported_players >= :min_event_players
      AND ch.country IS DISTINCT FROM 'JP'
      AND (NOT :important_only OR (
          ch.official AND ch.in_person AND ch.division='masters'
          AND ch.tier IN ('worlds','international','regional','special')
          AND ch.country ~ '^[A-Z]{2}$' AND ch.standings_url <> ''
          AND t.format='STANDARD' AND t.reported_players >= 256
          AND coalesce(t.platform,'') NOT IN ('PTCGL','PTCGO')
      ))
      AND starts_at >= :start_at AND starts_at < :end_at
      AND (CAST(:event_scope AS integer) IS NULL OR id = :event_scope)
),
entries_in_scope AS (
    SELECT e.*, coalesce(v.family,e.archetype) AS family, v.label IS NOT NULL AS reviewed,
           t.reported_players, d.id AS deck_id, d.validation_status, d.total_quantity
    FROM events t JOIN entries e ON e.tournament_id = t.id
    LEFT JOIN deck_variants v
      ON v.source=CASE WHEN t.source='championship' THEN 'limitless' ELSE t.source END
      AND v.format=t.format AND v.label=e.archetype
    LEFT JOIN decks d ON d.entry_id = e.id
    WHERE (CAST(:archetype AS text) IS NULL OR e.archetype = :archetype)
      AND (CAST(:family AS text) IS NULL OR coalesce(v.family,e.archetype) = :family)
      AND (CAST(:deck_scope AS integer) IS NULL OR d.id = :deck_scope)
),
eligible AS (
    SELECT *, (wins IS NOT NULL AND losses IS NOT NULL AND ties IS NOT NULL) AS has_record,
           (reported_players >= 2 * :top_k AND finish_position IS NOT NULL) AS top_eligible
    FROM entries_in_scope
    WHERE eligible AND validation_status = 'valid' AND total_quantity = 60
),
scoped_items AS (
    SELECT d.deck_id, di.source_ref_id, di.quantity, r.identity_id, r.printing_id
    FROM eligible d JOIN deck_items di ON di.deck_id = d.deck_id
    JOIN source_card_refs r ON r.id = di.source_ref_id
),
resolved AS (
    SELECT deck_id, identity_id, SUM(quantity) AS quantity FROM scoped_items
    WHERE identity_id IS NOT NULL GROUP BY deck_id, identity_id
),
used_printings AS (
    SELECT identity_id, COUNT(DISTINCT printing_id) AS printing_count, MIN(printing_id) AS sole_printing
    FROM scoped_items WHERE identity_id IS NOT NULL GROUP BY identity_id
)
"""

# A collection snapshot describes all retained events of this format, independent
# of a rolling dashboard window or future changes in the provider's catalog.
COLLECTION_TOTALS = (
    COHORT
    + """
SELECT
    (SELECT COUNT(*) FROM events) AS tournaments,
    (SELECT COUNT(*) FROM eligible) AS valid_decks,
    (SELECT COUNT(*) FROM (
        SELECT deck_id FROM scoped_items GROUP BY deck_id
        HAVING SUM(quantity) FILTER (WHERE identity_id IS NOT NULL) = 60
    ) mapped) AS fully_mapped_decks,
    COUNT(DISTINCT source_ref_id) AS distinct_refs,
    COUNT(DISTINCT source_ref_id) FILTER (WHERE identity_id IS NOT NULL) AS matched_refs,
    COALESCE(SUM(quantity),0) AS copies_total,
    COALESCE(SUM(quantity) FILTER (WHERE identity_id IS NOT NULL),0) AS mapped_copies
FROM scoped_items
"""
)

COLLECTION_HISTORY = """
SELECT id, operation, status, started_at, finished_at, checkpoint->'coverage' AS coverage,
       (counters->>'events_remaining')::int AS events_remaining,
       (counters->>'discovery_complete')::int AS discovery_complete
FROM ingest_runs WHERE mode=:mode AND checkpoint->>'format'=:format
"""


def collection_totals(session: Session, fmt: Format) -> dict:
    return one(
        session,
        COLLECTION_TOTALS,
        {
            "format": fmt,
            "min_event_players": 0,
            "important_only": False,
            "top_k": 1,
            "archetype": None,
            "family": None,
            "event_scope": None,
            "deck_scope": None,
            "start_at": datetime.min.replace(tzinfo=UTC),
            "end_at": datetime.max.replace(tzinfo=UTC),
        },
    )


PRICES = """
, latest_by_variant AS (
    SELECT po.*, p.identity_id, p.legal_standard, p.legal_expanded,
           ci.equivalence_method, u.printing_count, u.sole_printing,
           ROW_NUMBER() OVER (
               PARTITION BY p.id, po.variant, po.condition, po.price_type
               ORDER BY po.observed_at DESC, po.id DESC
           ) AS most_recent
    FROM price_observations po
    JOIN card_printings p ON p.id = po.printing_id AND p.language = 'en'
    JOIN card_identities ci ON ci.id = p.identity_id
    LEFT JOIN used_printings u ON u.identity_id = p.identity_id
    WHERE po.provider = :price_provider AND po.currency = :currency AND po.market = :market
      AND po.observed_at <= :price_as_of
      AND po.variant IN ('normal', 'holo')
      AND po.price_type IN ('market', 'market_estimate')
      AND lower(COALESCE(p.rarity, '')) !~ '(illustration|secret|rainbow|hyper|shiny|alternate art|ultra rare)'
),
eligible_prices AS (
    SELECT *,
        CASE WHEN equivalence_method = 'reviewed_reprints'
                  AND (CASE WHEN :format = 'STANDARD' THEN legal_standard ELSE legal_expanded END)
             THEN 'reviewed_legal_printing' ELSE 'exact_printing' END AS basis
    FROM latest_by_variant
    WHERE most_recent = 1
      AND (
        equivalence_method = 'single_printing'
        OR (CASE WHEN :format = 'STANDARD' THEN legal_standard ELSE legal_expanded END)
        OR (printing_count = 1 AND sole_printing = printing_id)
      )
),
fresh_prices AS (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY printing_id ORDER BY CASE variant WHEN 'normal' THEN 0 ELSE 1 END,
        amount, observed_at DESC, id
    ) AS variant_rank
    FROM eligible_prices
    WHERE provider_as_of <= :price_as_of
      AND provider_as_of >= :price_as_of - make_interval(days => :price_max_age_days)
      AND observed_at >= :price_as_of - make_interval(days => :price_max_age_days)
),
ranked_prices AS (
    SELECT *, ROW_NUMBER() OVER (
        PARTITION BY identity_id
        ORDER BY amount, printing_id, id
    ) AS reference_rank FROM fresh_prices WHERE variant_rank = 1
),
reference_prices AS (
    SELECT * FROM ranked_prices WHERE reference_rank = 1
),
price_availability AS (
    SELECT identity_id, bool_or(provider_as_of IS NOT NULL) AS known_source_time
    FROM eligible_prices GROUP BY identity_id
)
"""

RECORD_METRICS = """
    COUNT(*) FILTER (WHERE e.has_record) AS decks_with_record,
    COALESCE(SUM(e.wins) FILTER (WHERE e.has_record), 0) AS wins,
    COALESCE(SUM(e.losses) FILTER (WHERE e.has_record), 0) AS losses,
    COALESCE(SUM(e.ties) FILTER (WHERE e.has_record), 0) AS ties,
    COALESCE(SUM(e.wins::bigint + e.losses) FILTER (WHERE e.has_record), 0) AS match_denominator,
    (SUM(e.wins) FILTER (WHERE e.has_record))::numeric /
        NULLIF(SUM(e.wins::bigint + e.losses) FILTER (WHERE e.has_record), 0) AS match_win_rate,
    COUNT(*) FILTER (WHERE e.top_eligible) AS top_denominator,
    COUNT(*) FILTER (WHERE e.top_eligible AND e.finish_position <= :top_k) AS top_placements,
    (COUNT(*) FILTER (WHERE e.top_eligible AND e.finish_position <= :top_k))::numeric /
        NULLIF(COUNT(*) FILTER (WHERE e.top_eligible), 0) AS top_k_rate
"""

STATS = (
    """
, stats AS (
    SELECT r.identity_id, COUNT(*) AS decks_with_card, SUM(r.quantity)::bigint AS copies_total,
           AVG(r.quantity) AS avg_copies_when_included,
           COUNT(DISTINCT e.tournament_id) AS event_count_with_card,
"""
    + RECORD_METRICS
    + """
    FROM resolved r JOIN eligible e ON e.deck_id = r.deck_id GROUP BY r.identity_id
)
"""
)

PRICE_JSON = """
    CASE WHEN rp.id IS NULL THEN NULL ELSE jsonb_build_object(
        'provider', rp.provider, 'market', rp.market, 'currency', rp.currency,
        'variant', rp.variant, 'condition', rp.condition, 'price_type', rp.price_type,
        'amount', rp.amount::text, 'printing_id', rp.printing_id,
        'provider_card_id', pp.provider_card_id,
        'observed_at', rp.observed_at, 'provider_as_of', rp.provider_as_of,
        'origin', rp.origin, 'basis', rp.basis
    ) END AS price
"""

PRICE_STATUS = """
    CASE WHEN :price_provider = 'none' THEN 'pricing_disabled'
         WHEN rp.id IS NOT NULL THEN 'priced'
         WHEN pa.identity_id IS NULL THEN 'no_eligible_observation'
         WHEN NOT pa.known_source_time THEN 'unknown_source_time'
         ELSE 'stale_or_future_source_time' END AS price_status
"""

COHORT_SELECT = """
SELECT
    (SELECT COUNT(*) FROM events) AS tournaments,
    (SELECT COUNT(DISTINCT tournament_id) FROM eligible) AS tournaments_with_valid_decks,
    (SELECT COALESCE(SUM(reported_players), 0) FROM events) AS reported_players,
    (SELECT COALESCE(SUM(quarantined_entries), 0) FROM events) AS quarantined_entries,
    (SELECT COUNT(*) FROM entries_in_scope) AS entries,
    (SELECT COUNT(*) FROM eligible) AS valid_decks,
    (SELECT COUNT(*) FROM entries_in_scope WHERE validation_status IS DISTINCT FROM 'valid') AS excluded_decks,
    (SELECT COUNT(*) FROM entries_in_scope WHERE dropped IS TRUE) AS dropped_entries,
    (SELECT COUNT(*) FROM eligible WHERE has_record) AS decks_with_record,
    (SELECT COUNT(*) FROM scoped_items) AS deck_items,
    (SELECT COALESCE(SUM(quantity), 0) FROM scoped_items) AS copies_total,
    (SELECT COALESCE(SUM(quantity), 0) FROM scoped_items WHERE identity_id IS NOT NULL) AS mapped_copies,
    (SELECT COUNT(DISTINCT source_ref_id) FROM scoped_items) AS distinct_refs,
    (SELECT COUNT(DISTINCT source_ref_id) FROM scoped_items WHERE identity_id IS NOT NULL) AS matched_refs,
    (SELECT COUNT(*) FROM (
        SELECT deck_id FROM scoped_items GROUP BY deck_id
        HAVING SUM(quantity) FILTER (WHERE identity_id IS NOT NULL) = 60
    ) mapped) AS fully_mapped_decks,
    (SELECT COUNT(*) FROM used_printings) AS mapped_identities,
    (SELECT COUNT(*) FROM used_printings u JOIN reference_prices p USING (identity_id)) AS priced_identities,
    (SELECT MAX(fetched_at) FROM events) AS latest_tournament_fetch,
    (SELECT MAX(rp.observed_at) FROM used_printings u JOIN reference_prices rp USING (identity_id)) AS latest_price_observed_at
"""

COHORT_PRICING = COHORT + PRICES

RANKING_SQL = (
    COHORT_PRICING
    + STATS
    + """
SELECT ci.id, ci.display_name, ci.category, ci.basic_energy, s.*,
       s.decks_with_card::numeric / NULLIF((SELECT COUNT(*) FROM eligible), 0) AS usage_rate,
       s.decks_with_record::numeric / NULLIF(s.decks_with_card, 0) AS record_coverage,
       (100 * s.decks_with_card::numeric / NULLIF((SELECT COUNT(*) FROM eligible), 0))
           / GREATEST(rp.amount, :price_floor_usd) AS value_score,
       rp.amount AS price_usd,
"""
    + PRICE_JSON
    + """
FROM stats s JOIN card_identities ci ON ci.id = s.identity_id
JOIN reference_prices rp ON rp.identity_id = ci.id JOIN card_printings pp ON pp.id = rp.printing_id
WHERE s.decks_with_card >= :min_support AND (:include_basic_energy OR NOT ci.basic_energy)
"""
)

RANK_ORDER = {
    "value": "value_score DESC, decks_with_card DESC, id",
    "usage": "decks_with_card DESC, value_score DESC, id",
    "price": "price_usd, decks_with_card DESC, id",
    "win_rate": "match_win_rate DESC NULLS LAST, decks_with_card DESC, id",
    "copies": "copies_total DESC, decks_with_card DESC, id",
    "name": "lower(display_name), id",
}

USAGE_SELECT = """
SELECT ci.id, ci.display_name, ci.category, ci.basic_energy, s.*,
       s.decks_with_card::numeric / NULLIF((SELECT COUNT(*) FROM eligible), 0) AS usage_rate,
       s.decks_with_record::numeric / NULLIF(s.decks_with_card, 0) AS record_coverage
FROM stats s JOIN card_identities ci ON ci.id = s.identity_id
WHERE s.decks_with_card >= :min_support AND (:include_basic_energy OR NOT ci.basic_energy)
  AND (CAST(:name AS text) IS NULL OR position(lower(:name) in lower(ci.display_name)) > 0)
"""
USAGE_ORDER = {
    "usage": "decks_with_card DESC, copies_total DESC, id",
    "top_k": "top_k_rate DESC NULLS LAST, decks_with_card DESC, id",
    **{key: RANK_ORDER[key] for key in ("copies", "win_rate", "name")},
}

CARD_STATS_SQL = (
    COHORT_PRICING
    + STATS
    + """
SELECT ci.id, ci.display_name, ci.category, ci.basic_energy,
       COALESCE(s.decks_with_card, 0) AS decks_with_card,
       COALESCE(s.copies_total, 0) AS copies_total, s.avg_copies_when_included,
       COALESCE(s.event_count_with_card, 0) AS event_count_with_card,
       COALESCE(s.decks_with_card, 0)::numeric / NULLIF((SELECT COUNT(*) FROM eligible), 0) AS usage_rate,
       s.decks_with_record::numeric / NULLIF(s.decks_with_card, 0) AS record_coverage,
       COALESCE(s.decks_with_record, 0) AS decks_with_record,
       COALESCE(s.wins, 0) AS wins, COALESCE(s.losses, 0) AS losses, COALESCE(s.ties, 0) AS ties,
       COALESCE(s.match_denominator, 0) AS match_denominator, s.match_win_rate,
       COALESCE(s.top_denominator, 0) AS top_denominator, s.top_k_rate,
       COALESCE(s.top_placements, 0) AS top_placements,
       ARRAY(
           SELECT json_build_object('archetype', e.family, 'decks', COUNT(*),
                                    'decks_with_card', COUNT(r.deck_id))
           FROM eligible e LEFT JOIN resolved r ON r.deck_id=e.deck_id AND r.identity_id=:identity
           GROUP BY e.family ORDER BY COUNT(*) DESC, e.family NULLS LAST LIMIT 8
       ) AS archetype_usage,
"""
    + PRICE_JSON
    + ","
    + PRICE_STATUS
    + """
FROM card_identities ci LEFT JOIN stats s ON s.identity_id = ci.id
LEFT JOIN reference_prices rp ON rp.identity_id = ci.id
LEFT JOIN price_availability pa ON pa.identity_id = ci.id
LEFT JOIN card_printings pp ON pp.id = rp.printing_id
WHERE ci.id = :identity AND EXISTS (SELECT 1 FROM card_printings p WHERE p.identity_id = ci.id)
"""
)

# Estimates are display-only. Never add them to reference_prices or observed history.
ESTIMATES = """
, peers AS (
    SELECT p.category, p.rarity, c.basic_energy,
           round((percentile_cont(0.5) WITHIN GROUP (ORDER BY rp.amount))::numeric, 2) AS median
    FROM reference_prices rp JOIN card_printings p ON p.id=rp.printing_id
    JOIN card_identities c ON c.id=rp.identity_id
    WHERE rp.amount > 0 AND nullif(trim(p.rarity),'') IS NOT NULL
    GROUP BY p.category,p.rarity,c.basic_energy HAVING count(*) >= 3
), estimates AS (
    SELECT p.id AS printing_id, peers.median AS amount
    FROM card_printings p JOIN card_identities c ON c.id=p.identity_id
    JOIN peers ON peers.category=p.category AND peers.rarity=p.rarity
        AND peers.basic_energy=c.basic_energy
    WHERE peers.median > 0
)
"""

COSTS = (
    ESTIMATES
    + """
, deck_costs AS (
    SELECT d.deck_id,
           CASE WHEN sum(si.quantity) FILTER (WHERE rp.id IS NOT NULL OR est.amount IS NOT NULL) = 60
                  AND count(rp.id) < count(*)
                THEN sum(si.quantity * coalesce(rp.amount,est.amount)) END AS approximate_cost,
           COALESCE(SUM(si.quantity * rp.amount), 0) AS known_subtotal,
           COALESCE(SUM(si.quantity) FILTER (WHERE si.identity_id IS NOT NULL), 0) AS mapped_copies,
           COALESCE(SUM(si.quantity) FILTER (WHERE rp.id IS NOT NULL), 0) AS priced_copies,
           SUM(si.quantity * rp.amount) FILTER (WHERE rp.id IS NOT NULL) AS sum_price
    FROM eligible d LEFT JOIN scoped_items si ON si.deck_id = d.deck_id
    LEFT JOIN reference_prices rp ON rp.identity_id = si.identity_id
    LEFT JOIN estimates est ON est.printing_id=si.printing_id
    GROUP BY d.deck_id
)
"""
)

DECKS_SQL = (
    COHORT_PRICING
    + COSTS
    + """
SELECT e.deck_id AS id, e.tournament_id, e.archetype, e.finish_position AS "placing", t.name AS tournament_name,
       e.total_quantity, e.validation_status, dc.mapped_copies, dc.known_subtotal, dc.approximate_cost,
       dc.priced_copies, dc.priced_copies::numeric / 60 AS price_coverage,
       CASE WHEN dc.priced_copies = 60 THEN dc.sum_price END AS complete_estimate
FROM eligible e JOIN deck_costs dc USING (deck_id) JOIN events t ON t.id = e.tournament_id
"""
)


def group_summary(by_family: bool = False) -> str:
    key = "e.family" if by_family else "e.archetype"
    return (
        COHORT_PRICING
        + COSTS
        + f"""
SELECT {key} AS archetype, COUNT(*) AS decks,
       COUNT(*)::numeric / NULLIF((SELECT COUNT(*) FROM eligible), 0) AS usage_rate,
       COUNT(*) FILTER (WHERE dc.priced_copies = 60) AS complete_decks,
       (percentile_cont(0.5) WITHIN GROUP (ORDER BY dc.sum_price)
           FILTER (WHERE dc.priced_copies = 60))::numeric(14,4) AS median_complete_cost,
       SUM(dc.priced_copies)::numeric / NULLIF(60 * COUNT(*), 0) AS price_coverage,
"""
        + RECORD_METRICS
        + f"""
FROM eligible e JOIN deck_costs dc USING (deck_id) GROUP BY {key}
"""
    )


ARCHETYPES_SQL = group_summary()

EVENTS_SQL = (
    COHORT
    + """
SELECT t.id, t.source, t.source_id, t.name, t.format, t.game, t.starts_at, t.platform,
       t.completion_status, t.reported_players, t.quarantined_entries, t.source_url,
       t.fetched_at, COUNT(e.id) AS standings, COUNT(d.deck_id) AS valid_decks,
       COUNT(d.deck_id)::numeric / NULLIF(COUNT(e.id), 0) AS deck_coverage,
       COUNT(*) FILTER (WHERE e.dropped IS TRUE) AS dropped_entries
FROM events t LEFT JOIN entries_in_scope e ON e.tournament_id=t.id
LEFT JOIN eligible d ON d.deck_id=e.deck_id
GROUP BY t.id, t.source, t.source_id, t.name, t.format, t.game, t.starts_at, t.platform,
         t.completion_status, t.reported_players, t.quarantined_entries, t.source_url, t.fetched_at
"""
)

CARDS_SQL = (
    COHORT_PRICING
    + STATS
    + """
SELECT ci.id, ci.display_name, ci.category, ci.basic_energy, ci.equivalence_method, ci.evidence,
       ci.identity_version, COUNT(p.id) AS printing_count, ARRAY_AGG(DISTINCT cs.provider_set_id ORDER BY cs.provider_set_id) AS sets,
       COALESCE(s.decks_with_card, 0) AS decks_with_card,
       COALESCE(s.decks_with_card, 0)::numeric / NULLIF((SELECT COUNT(*) FROM eligible), 0) AS usage_rate,
"""
    + PRICE_STATUS
    + """
FROM card_identities ci JOIN card_printings p ON p.identity_id = ci.id
JOIN card_sets cs ON cs.id = p.set_id LEFT JOIN stats s ON s.identity_id = ci.id
LEFT JOIN reference_prices rp ON rp.identity_id = ci.id
LEFT JOIN price_availability pa ON pa.identity_id = ci.id
WHERE (CAST(:name AS text) IS NULL OR position(lower(:name) in lower(ci.display_name)) > 0)
  AND (CAST(:set_code AS text) IS NULL OR lower(cs.provider_set_id) = lower(:set_code))
  AND (CAST(:category AS text) IS NULL OR ci.category = :category)
  AND (NOT :unpriced OR rp.id IS NULL)
GROUP BY ci.id, s.decks_with_card, rp.id, pa.identity_id, pa.known_source_time
"""
)

HISTORY_SQL = """
SELECT po.id, po.printing_id, p.provider_card_id, po.provider, po.market, po.currency, po.variant,
       po.condition, po.price_type, po.amount, po.observed_at, po.provider_as_of,
       po.fetched_at, po.origin, po.provider_price_id
FROM price_observations po JOIN card_printings p ON po.printing_id = p.id
WHERE p.identity_id = :identity AND po.provider = :price_provider AND po.currency = :currency
  AND po.market = :market AND po.observed_at >= :start_at AND po.observed_at < :end_at
  AND po.observed_at <= :price_as_of
  AND (CAST(:printing AS integer) IS NULL OR p.id = :printing)
  AND (CAST(:variant AS text) IS NULL OR po.variant = :variant)
"""


def rows(session: Session, query: str, params: dict) -> list[dict]:
    return [dict(row) for row in session.execute(text(query), params).mappings()]


def one(session: Session, query: str, params: dict) -> dict | None:
    result = session.execute(text(query), params).mappings().one_or_none()
    return dict(result) if result is not None else None


def page(
    session: Session,
    query: str,
    params: dict,
    order: str,
    limit: int,
    offset: int,
) -> tuple[list[dict], dict]:
    records = rows(
        session,
        f"SELECT *, COUNT(*) OVER () AS page_total FROM ({query}) results "
        f"ORDER BY {order} LIMIT :page_limit OFFSET :page_offset",
        {**params, "page_limit": limit, "page_offset": offset},
    )
    total = records[0]["page_total"] if records else 0
    for record in records:
        del record["page_total"]
    if not records and offset:
        total = session.scalar(text(f"SELECT COUNT(*) FROM ({query}) results"), params)
    return records, {"limit": limit, "offset": offset, "total": total}


def cohort_summary(
    session: Session,
    filters: Filters,
    deck_scope: int | None = None,
    *,
    event_scope: int | None = None,
) -> dict:
    summary = one(
        session,
        COHORT_PRICING + COHORT_SELECT,
        filters.sql_params(deck_scope, event_scope=event_scope),
    )
    return with_coverage(summary)


def with_coverage(summary: dict) -> dict:
    for field, numerator, denominator in (
        ("deck_coverage", "valid_decks", "entries"),
        ("mapping_coverage", "matched_refs", "distinct_refs"),
        ("copy_mapping_coverage", "mapped_copies", "copies_total"),
        ("full_mapping_coverage", "fully_mapped_decks", "valid_decks"),
        ("price_coverage", "priced_identities", "mapped_identities"),
    ):
        summary[field] = (
            Decimal(summary[numerator]) / Decimal(summary[denominator])
            if summary[denominator]
            else None
        )
    return summary


def usage_query(sort: UsageSort) -> str:
    # Keep PostgreSQL decimals intact for the metrics. Only the summary (counts and
    # timestamps) is nested to avoid colliding with card-level decks_with_record.
    order = USAGE_ORDER[sort]
    return (
        COHORT_PRICING
        + STATS
        + f"""
    , matches AS ({USAGE_SELECT}),
      summary AS ({COHORT_SELECT})
    SELECT row_to_json(summary) AS cohort_counts, (SELECT COUNT(*) FROM matches) AS page_total,
           page.*
    FROM summary LEFT JOIN (
        SELECT * FROM matches ORDER BY {order} LIMIT :page_limit OFFSET :page_offset
    ) page ON TRUE
    ORDER BY {order}
    """
    )


def usage_page(
    session: Session, filters: Filters, sort: UsageSort, name: str | None, limit: int, offset: int
) -> tuple[list[dict], dict, dict]:
    records = rows(
        session,
        usage_query(sort),
        {
            **filters.sql_params(),
            "name": name,
            "page_limit": limit,
            "page_offset": offset,
        },
    )
    # LEFT JOIN preserves the denominator and total even for an empty/past-end page.
    summary = with_coverage(records[0]["cohort_counts"])
    paging = {"limit": limit, "offset": offset, "total": records[0]["page_total"]}
    for record in records:
        del record["cohort_counts"], record["page_total"]
    return records if records[0]["id"] is not None else [], paging, summary


def ranking_coverage(session: Session, filters: Filters) -> dict:
    return one(
        session,
        COHORT_PRICING
        + STATS
        + """
        SELECT COUNT(*) AS supported_identities,
               COUNT(*) FILTER (WHERE rp.id IS NULL) AS skipped_unpriced,
               COUNT(*) FILTER (WHERE rp.id IS NULL AND pa.identity_id IS NOT NULL) AS skipped_stale_or_unknown
        FROM stats s JOIN card_identities ci ON ci.id = s.identity_id
        LEFT JOIN reference_prices rp ON rp.identity_id = ci.id
        LEFT JOIN price_availability pa ON pa.identity_id = ci.id
        WHERE s.decks_with_card >= :min_support AND (:include_basic_energy OR NOT ci.basic_energy)
    """,
        filters.sql_params(),
    )


def quality(session: Session, filters: Filters, *, include_examples: bool = True) -> dict:
    params = filters.sql_params()
    statuses = rows(
        session,
        COHORT
        + """
        SELECT r.status, COUNT(DISTINCT r.id) AS distinct_refs, SUM(i.quantity) AS copies
        FROM scoped_items i JOIN source_card_refs r ON r.id = i.source_ref_id
        GROUP BY r.status ORDER BY r.status
    """,
        params,
    )
    exclusions = rows(
        session,
        COHORT
        + """
        SELECT COALESCE(validation_status, 'missing') AS reason, COUNT(*) AS count
        FROM entries_in_scope WHERE validation_status IS DISTINCT FROM 'valid'
        GROUP BY COALESCE(validation_status, 'missing') ORDER BY reason
    """,
        params,
    )
    examples = (
        rows(
            session,
            COHORT
            + """
        SELECT r.raw_name, r.raw_set, r.raw_number, r.category, r.status, r.reason,
               SUM(i.quantity) AS copies
        FROM scoped_items i JOIN source_card_refs r ON r.id = i.source_ref_id
        WHERE r.identity_id IS NULL GROUP BY r.id ORDER BY copies DESC, r.id LIMIT 12
    """,
            params,
        )
        if include_examples
        else []
    )
    runs = """
        SELECT id, operation, stage, status, started_at, finished_at, cutoff, counters, errors
        FROM ingest_runs WHERE checkpoint->>'format' = :format
    """
    price_counts = one(
        session,
        """
        SELECT COUNT(*) AS price_points, COUNT(*) FILTER (WHERE origin = 'snapshot') AS snapshots,
               COUNT(*) FILTER (WHERE origin = 'provider_history') AS imported_points
        FROM price_observations WHERE provider = :price_provider AND market = :market
          AND currency = :currency AND observed_at <= :price_as_of
    """,
        params,
    )
    return {
        "mapping_statuses": statuses,
        "unresolved_reasons": rows(
            session,
            COHORT
            + """
            SELECT COALESCE(r.reason, r.status) AS reason, COUNT(DISTINCT r.id) AS distinct_refs,
                   SUM(i.quantity) AS copies
            FROM scoped_items i JOIN source_card_refs r ON r.id = i.source_ref_id
            WHERE r.identity_id IS NULL GROUP BY 1 ORDER BY copies DESC, reason
        """,
            params,
        ),
        "excluded_decks": exclusions,
        "unresolved_examples": examples,
        "ranking": ranking_coverage(session, filters),
        "price_counts": price_counts,
        "last_completed_window": one(
            session,
            """
            SELECT id, start_at, cutoff, completed_at, completed_run_id AS run_id, min_players
            FROM event_windows WHERE format = :format AND completed_at IS NOT NULL
            ORDER BY cutoff DESC, id DESC LIMIT 1
        """,
            params,
        ),
        "pending_window": one(
            session,
            """
            SELECT w.id, w.start_at, w.cutoff, w.min_players, w.exhausted AS discovery_complete,
                   COUNT(e.source_id) AS discovered,
                   COUNT(e.source_id) FILTER (WHERE NOT e.done) AS remaining
            FROM event_windows w LEFT JOIN event_work e ON w.id=e.window_id
            WHERE w.format = :format AND w.completed_at IS NULL GROUP BY w.id
        """,
            params,
        ),
        "last_run": one(session, runs + " ORDER BY id DESC LIMIT 1", params),
        "last_price_run": one(
            session,
            runs + " AND counters->>'price_due' IS NOT NULL ORDER BY id DESC LIMIT 1",
            params,
        ),
        "last_successful_refresh": one(
            session,
            runs
            + """
            AND status = 'succeeded' AND operation IN ('refresh', 'seed')
            ORDER BY id DESC LIMIT 1
        """,
            params,
        ),
    }
