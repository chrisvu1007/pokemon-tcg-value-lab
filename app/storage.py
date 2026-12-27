from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain import PRICE_MARKETS, Event, Price, RawRef, Standing
from app.models import (
    CardPrinting,
    Deck,
    DeckItem,
    Entry,
    PriceObservation,
    SourceCardRef,
    Tournament,
)


class AllStandingsQuarantined(ValueError):
    """A replacement cannot be reconciled with any existing participant."""


def _upsert_id(session: Session, model: type, keys: tuple[str, ...], values: dict) -> int:
    statement = insert(model).values(**values)
    return session.scalar(
        statement.on_conflict_do_update(
            index_elements=keys, set_={k: v for k, v in values.items() if k not in keys}
        ).returning(model.id)
    )


def _store_ref(session: Session, ref: RawRef) -> int:
    row = insert(SourceCardRef).values(
        ref_key=ref.key,
        source=ref.source,
        raw_name=ref.name,
        raw_set=ref.set_code,
        raw_number=ref.number,
        category=ref.category,
        language=ref.language,
        source_card_id=ref.provider_id,
        status="unmatched",
        reason="not_resolved",
        resolver_version=0,
    )
    inserted = session.scalar(
        row.on_conflict_do_nothing(index_elements=["ref_key"]).returning(SourceCardRef.id)
    )
    return inserted or session.scalar(
        select(SourceCardRef.id).where(SourceCardRef.ref_key == ref.key)
    )


def store_event(
    session: Session,
    event: Event,
    standings: list[Standing],
    fetched_at: datetime,
    quarantined: int = 0,
) -> dict[str, int]:
    # Reject the entire revision before changing metadata or the fetch time.
    # A first import can still record the absence of any usable standings.
    if (
        not standings
        and quarantined > 0
        and session.scalar(
            select(Entry.id)
            .join(Tournament)
            .where(Tournament.source == event.source, Tournament.source_id == event.source_id)
            .limit(1)
        )
        is not None
    ):
        raise AllStandingsQuarantined
    tournament = _upsert_id(
        session,
        Tournament,
        ("source", "source_id"),
        dict(
            source=event.source,
            source_id=event.source_id,
            name=event.name,
            game="PTCG",
            format=event.format,
            starts_at=event.starts_at,
            platform=event.platform,
            completion_status=event.completion,
            reported_players=event.reported_players,
            quarantined_entries=quarantined,
            source_url=event.source_url,
            fetched_at=fetched_at,
        ),
    )
    counts = {
        "events": 1,
        "entries": len(standings),
        "updated_decks": 0,
        "inserted_decks": 0,
        "unchanged_decks": 0,
        "skipped": quarantined,
    }
    retained = []
    for standing in standings:
        deck = standing.deck
        entry = _upsert_id(
            session,
            Entry,
            ("tournament_id", "source_key"),
            dict(
                tournament_id=tournament,
                source_key=standing.key,
                finish_position=standing.placing,
                wins=standing.wins,
                losses=standing.losses,
                ties=standing.ties,
                archetype=standing.archetype,
                dropped=standing.dropped,
                eligible=deck.status == "valid",
            ),
        )
        retained.append(entry)
        old = session.execute(
            select(Deck.id, Deck.source_hash).where(Deck.entry_id == entry)
        ).one_or_none()
        if old and old.source_hash == deck.key:
            counts["unchanged_decks"] += 1
            continue
        deck_id = _upsert_id(
            session,
            Deck,
            ("entry_id",),
            dict(
                entry_id=entry,
                total_quantity=deck.total,
                validation_status=deck.status,
                source_hash=deck.key,
                fetched_at=fetched_at,
            ),
        )
        if old:
            counts["updated_decks"] += 1
            session.execute(delete(DeckItem).where(DeckItem.deck_id == deck_id))
        else:
            counts["inserted_decks"] += 1
        for ref, quantity in deck.lines:
            ref_id = _store_ref(session, ref)
            session.execute(
                insert(DeckItem).values(deck_id=deck_id, source_ref_id=ref_id, quantity=quantity)
            )
    if len(standings) + quarantined == event.reported_players and retained:
        session.execute(
            delete(Entry).where(Entry.tournament_id == tournament, Entry.id.not_in(retained))
        )
    return counts


def store_prices(session: Session, rows: Iterable[tuple[int, Price]]) -> int:
    values = [
        dict(
            provider=price.provider,
            printing_id=printing_id,
            market=PRICE_MARKETS[price.provider],
            currency="USD",
            variant=price.variant,
            condition=price.condition,
            price_type=price.price_type,
            amount=price.amount,
            observed_at=price.observed_at,
            provider_as_of=price.provider_as_of,
            fetched_at=price.fetched_at,
            origin=price.origin,
            provider_price_id=price.provider_id,
            snapshot_day=price.observed_at.date() if price.origin == "snapshot" else None,
        )
        for printing_id, price in rows
    ]
    if not values:
        return 0
    inserted = 0
    for start in range(0, len(values), 1000):
        statement = (
            insert(PriceObservation)
            .values(values[start : start + 1000])
            .on_conflict_do_nothing()
            .returning(PriceObservation.id)
        )
        inserted += len(session.scalars(statement).all())
    return inserted


def fixture_printing_ids(session: Session) -> dict[str, int]:
    return dict(
        session.execute(
            select(CardPrinting.provider_card_id, CardPrinting.id).where(
                CardPrinting.provider == "fixture"
            )
        )
        .tuples()
        .all()
    )
