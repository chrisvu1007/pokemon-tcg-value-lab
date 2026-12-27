import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain import CatalogCard, name_key, text_key
from app.models import CardIdentity, CardPrinting, CardSet, SourceCardRef

BASIC_ENERGY_NAMES = {
    f"{kind} energy"
    for kind in ("grass", "fire", "water", "lightning", "psychic", "fighting", "darkness", "metal")
}


@dataclass(frozen=True)
class Alias:
    set_id: str
    decimal_padding: bool
    evidence: str


@dataclass(frozen=True)
class Equivalence:
    key: str
    evidence: str


@dataclass
class Rules:
    aliases: dict[tuple[str, str, str], Alias]
    equivalences: dict[tuple[str, str, str], Equivalence]
    version: int = 1

    @classmethod
    def load(cls, directory: Path) -> "Rules":
        aliases = {}
        equivalences = {}
        with (directory / "set_aliases.csv").open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source):
                key = row["source"], text_key(row["source_set"]), row["language"]
                if (
                    key in aliases
                    or not row["evidence"]
                    or row["decimal_padding"] not in {"yes", "no"}
                ):
                    raise ValueError("Invalid or duplicate set alias")
                aliases[key] = Alias(
                    row["provider_set"], row["decimal_padding"] == "yes", row["evidence"]
                )
        with (directory / "card_equivalences.csv").open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source):
                key = row["provider"], row["provider_card_id"], row["language"]
                if key in equivalences or not row["evidence"] or not row["group"]:
                    raise ValueError("Invalid or duplicate card equivalence")
                equivalences[key] = Equivalence(row["group"], row["evidence"])
        return cls(aliases, equivalences)

    def alias(self, source: str, code: str | None, language: str) -> Alias | None:
        return self.aliases.get((source, text_key(code), language)) if code else None


def collector_key(number: str, decimal_padding: bool) -> str:
    key = text_key(number)
    if decimal_padding and key.isascii() and key.isdecimal():
        return key.lstrip("0") or "0"
    return key


def basic_energy_name(name: str) -> bool:
    return name_key(name).removeprefix("basic ") in BASIC_ENERGY_NAMES


def same_card_name(source: str, raw: str, catalog: str, basic_energy: bool) -> bool:
    left, right = name_key(raw), name_key(catalog)
    if left == right:
        return True
    return (
        source == "limitless"
        and basic_energy
        and left in BASIC_ENERGY_NAMES
        and right == f"basic {left}"
    )


def _identity(
    session: Session,
    rules: Rules,
    provider: str,
    provider_card_id: str,
    language: str,
    name: str,
    category: str,
    basic_energy: bool,
) -> int:
    equivalence = rules.equivalences.get((provider, provider_card_id, language))
    # EnergyType=Normal also occurs on Special Energy. Repair cached metadata
    # during regrouping, and only normalize names inside reviewed groups.
    if provider == "tcgdex" and category == "energy" and language == "en":
        basic_energy = basic_energy_name(name)
        if basic_energy and equivalence:
            name = name.removeprefix("Basic ")
    key = (
        f"{provider}:{language}:group:{equivalence.key}"
        if equivalence
        else f"{provider}:{language}:printing:{provider_card_id}"
    )
    values = dict(
        stable_key=key,
        display_name=name,
        category=category,
        basic_energy=basic_energy,
        equivalence_method="reviewed_reprints" if equivalence else "single_printing",
        evidence=equivalence.evidence if equivalence else None,
        identity_version=rules.version,
    )
    statement = insert(CardIdentity).values(**values)
    if not equivalence:
        return session.scalar(
            statement.on_conflict_do_update(
                index_elements=["stable_key"],
                set_={k: v for k, v in values.items() if k != "stable_key"},
            ).returning(CardIdentity.id)
        )
    session.execute(statement.on_conflict_do_nothing())
    identity = session.scalar(select(CardIdentity).where(CardIdentity.stable_key == key))
    if (
        name_key(identity.display_name) != name_key(name)
        or identity.category != category
        or identity.basic_energy != basic_energy
    ):
        raise ValueError("Reviewed equivalence conflicts with catalog name or category")
    identity.evidence = equivalence.evidence
    identity.identity_version = rules.version
    return identity.id


def store_card(session: Session, rules: Rules, card: CatalogCard) -> int:
    set_row = insert(CardSet).values(
        provider=card.provider,
        provider_set_id=card.set_code,
        language=card.language,
        name=card.set_name,
    )
    set_id = session.scalar(
        set_row.on_conflict_do_update(
            index_elements=["provider", "provider_set_id", "language"],
            set_={"name": set_row.excluded.name},
        ).returning(CardSet.id)
    )
    identity = _identity(
        session,
        rules,
        card.provider,
        card.provider_id,
        card.language,
        card.name,
        card.category,
        card.basic_energy,
    )
    values = dict(
        provider=card.provider,
        provider_card_id=card.provider_id,
        language=card.language,
        set_id=set_id,
        local_number=card.local_id,
        identity_id=identity,
        name=card.name,
        category=card.category,
        rarity=card.rarity,
        variants=card.variants,
        image_url=card.image_url,
        legal_standard=card.standard,
        legal_expanded=card.expanded,
        regulation_mark=card.regulation_mark,
        tcgplayer_id=card.tcgplayer_id,
        provider_updated_at=card.updated_at,
        fetched_at=card.fetched_at,
    )
    keys = ["provider", "provider_card_id", "language"]
    row = insert(CardPrinting).values(**values)
    return session.scalar(
        row.on_conflict_do_update(
            index_elements=keys, set_={k: v for k, v in values.items() if k not in keys}
        ).returning(CardPrinting.id)
    )


def regroup_cached(session: Session, rules: Rules) -> None:
    rows = session.execute(
        select(CardPrinting, CardIdentity.basic_energy)
        .join(CardIdentity, CardIdentity.id == CardPrinting.identity_id)
        .order_by(CardPrinting.id)
    )
    for printing, basic_energy in rows:
        printing.identity_id = _identity(
            session,
            rules,
            printing.provider,
            printing.provider_card_id,
            printing.language,
            printing.name,
            printing.category,
            basic_energy,
        )


def resolve_refs(session: Session, rules: Rules) -> dict[str, int]:
    by_id: dict[tuple[str, str, str], CardPrinting] = {}
    by_set: dict[tuple[str, str, str], list[CardPrinting]] = defaultdict(list)
    by_name: dict[tuple[str, str, str, str], set[int]] = defaultdict(set)
    grouped: set[int] = set()
    basic_energies: set[int] = set()
    rows = session.execute(
        select(
            CardPrinting,
            CardSet.provider_set_id,
            CardIdentity.equivalence_method,
            CardIdentity.basic_energy,
        )
        .join(CardSet, CardSet.id == CardPrinting.set_id)
        .join(CardIdentity, CardIdentity.id == CardPrinting.identity_id)
    )
    for printing, set_code, method, basic_energy in rows:
        provider, lang = printing.provider, printing.language
        by_id[(provider, printing.provider_card_id, lang)] = printing
        by_set[(provider, set_code, lang)].append(printing)
        by_name[(provider, lang, printing.category, name_key(printing.name))].add(
            printing.identity_id
        )
        if method == "reviewed_reprints":
            grouped.add(printing.identity_id)
        if basic_energy:
            basic_energies.add(printing.id)

    counts: Counter[str] = Counter()
    for ref in session.scalars(select(SourceCardRef).order_by(SourceCardRef.id)):
        provider = "fixture" if ref.source == "fixture" else "tcgdex"
        alias = rules.alias(ref.source, ref.raw_set, ref.language)
        chosen = None
        status, method = "unmatched", None
        reason = "missing_set_or_collector_number"
        if ref.source_card_id:
            chosen = by_id.get((provider, ref.source_card_id, ref.language))
            status, method, reason = "exact", "provider_id", "provider_id_not_found"
        elif ref.raw_set and ref.raw_number:
            reason = "unapproved_set_alias"
            if alias:
                candidates = by_set[(provider, alias.set_id, ref.language)]
                number = collector_key(ref.raw_number, alias.decimal_padding)
                matching = [
                    printing
                    for printing in candidates
                    if collector_key(printing.local_number, alias.decimal_padding) == number
                ]
                if len(matching) == 1:
                    chosen = matching[0]
                status = "ambiguous" if len(matching) > 1 else "approved_alias"
                method = "set_and_collector"
                reason = "collector_number_collision" if len(matching) > 1 else "printing_not_found"
        else:
            identities = by_name[(provider, ref.language, ref.category, name_key(ref.raw_name))]
            if len(identities) > 1:
                status, reason = "ambiguous", "multiple_same_name_identities"
        if chosen and (
            not same_card_name(ref.source, ref.raw_name, chosen.name, chosen.id in basic_energies)
            or chosen.category != ref.category
        ):
            chosen = None
            reason = "catalog_name_or_category_mismatch"
        if chosen and name_key(chosen.name) != name_key(ref.raw_name):
            method = "set_collector_basic_name"
        if chosen and chosen.identity_id in grouped and status != "exact":
            status = "approved_equivalence"
        ref.status = status if chosen or status == "ambiguous" else "unmatched"
        ref.printing_id = chosen.id if chosen else None
        ref.identity_id = chosen.identity_id if chosen else None
        ref.reason = None if chosen else reason
        ref.method = method
        ref.resolver_version = rules.version
        counts[ref.status] += 1
    return dict(counts)
