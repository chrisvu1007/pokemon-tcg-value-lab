"""Rank submitted lists using observed placements, replacement cost and copy overlap."""

import re
from collections import Counter, defaultdict
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import analytics as q

# Compute evidence before applying buyer constraints. A reviewed reprint group
# contributes one identity with summed quantities, even across mixed printings.
LISTS = (
    q.COHORT_PRICING
    + """
, compositions AS MATERIALIZED (
    SELECT deck_id, array_agg(ARRAY[r.identity_id, quantity] ORDER BY r.identity_id) AS cards,
           array_agg(rp.amount ORDER BY r.identity_id) AS unit_prices,
           coalesce(sum(quantity) FILTER (WHERE rp.id IS NOT NULL),0) AS priced_copies,
           CASE WHEN bool_and(rp.id IS NOT NULL) THEN sum(quantity * rp.amount) END AS cost,
           count(*) FILTER (WHERE rp.id IS NULL) AS missing_ids
    FROM resolved r
    LEFT JOIN reference_prices rp ON rp.identity_id=r.identity_id
    GROUP BY deck_id HAVING sum(quantity) = 60
), placed AS (
    SELECT e.*, (reported_players - finish_position)::numeric /
                  (reported_players - 1) AS performance
    FROM eligible e WHERE reported_players > 1 AND finish_position BETWEEN 1 AND reported_players
      AND nullif(trim(archetype),'') IS NOT NULL AND lower(trim(archetype)) <> 'other'
), evidence AS (
    SELECT family, count(*) AS submissions, count(DISTINCT tournament_id) AS events,
           avg(performance) AS strength FROM placed GROUP BY family
), variants AS (
    SELECT archetype, count(*) AS variant_submissions, count(DISTINCT tournament_id) AS variant_events,
           avg(performance) AS variant_strength FROM placed GROUP BY archetype
)
SELECT p.deck_id, p.family, p.archetype, p.reviewed, p.tournament_id, p.finish_position, p.reported_players,
       v.variant_submissions,v.variant_events,v.variant_strength,
       t.name AS tournament, t.starts_at, t.source_url, a.submissions, a.events, a.strength,
       c.cards, c.unit_prices, c.missing_ids, c.priced_copies, c.cost,
       count(*) OVER same_list AS list_submissions, avg(p.performance) OVER same_list AS list_strength
FROM placed p JOIN evidence a USING(family) JOIN variants v USING(archetype)
JOIN compositions c USING(deck_id)
JOIN events t ON t.id = p.tournament_id
WINDOW same_list AS (PARTITION BY p.archetype, c.cards)
ORDER BY p.performance DESC, t.starts_at DESC, p.deck_id
"""
)

DETAIL = (
    q.COHORT_PRICING
    + q.ESTIMATES
    + """
SELECT si.deck_id, r.raw_name AS name, r.category, r.raw_set AS set_code, r.raw_number AS number,
       CASE WHEN rp.id IS NULL THEN est.amount END AS estimated_unit_price,
       CASE WHEN rp.id IS NULL AND pa.retry_at > now() THEN pa.retry_at END AS retry_at,
       si.quantity, si.identity_id, si.printing_id, original.regulation_mark,
       original.provider_card_id, original.image_url,
       rp.amount AS unit_price, cp.provider_card_id AS priced_printing
FROM scoped_items si JOIN source_card_refs r ON r.id=si.source_ref_id
JOIN card_printings original ON original.id=si.printing_id
LEFT JOIN estimates est ON est.printing_id=si.printing_id
LEFT JOIN price_attempts pa ON pa.printing_id=si.printing_id AND pa.provider=:price_provider
LEFT JOIN reference_prices rp ON rp.identity_id=si.identity_id
LEFT JOIN card_printings cp ON cp.id=rp.printing_id
WHERE si.deck_id = ANY(:ids)
ORDER BY si.deck_id, r.category DESC, r.raw_name, r.raw_set, r.raw_number
"""
)


def cover_cards(pick, support, total):
    """Choose at most two named Pokémon from this exact submitted list."""

    def words(label):
        return re.findall(r"\w+", label.casefold())

    family, variant = words(pick["family"]), words(pick["archetype"])
    matches, available = [], []
    for card in pick["items"]:
        if card["category"] != "pokemon" or not card["image_url"]:
            continue
        name = words(card["name"])
        if name and name[-1] in {"ex", "v", "vmax", "vstar", "gx"}:
            name.pop()
        if not name:
            continue
        url = card["image_url"]
        image = dict(
            provider_card_id=card["provider_card_id"],
            display_name=card["name"],
            image_url=url if url.endswith((".webp", ".png")) else url + "/high.webp",
            copies=support[card["identity_id"], 0],
            total_copies=total,
        )
        available.append(image)
        # Some variant labels omit Mega or a trainer's possessive prefix.
        aliases = [name]
        if name[0] == "mega":
            aliases.append(name[1:])
        if "s" in name:
            aliases.append(name[name.index("s") + 1 :])
        for group, label in enumerate((family, variant)):
            for alias in aliases:
                for i in range(len(label)) if alias else ():
                    if label[i : i + len(alias)] == alias:
                        rank = (group, i, -len(alias), -image["copies"], -card["quantity"])
                        matches.append((rank, tuple(alias), image))

    chosen, used = [], set()
    for _, alias, image in sorted(matches, key=lambda m: m[0]):
        if alias in used or image in chosen:
            continue
        chosen.append(image)
        used.add(alias)
        if len(chosen) == 2:
            break
    return chosen or sorted(available, key=lambda c: -c["copies"])[:1]


ROTATION = """
SELECT p.identity_id,
       CASE WHEN c.basic_energy OR bool_or(p.legal_standard AND p.regulation_mark IN ('I','J','K'))
            THEN 'retained'
            WHEN bool_or(p.regulation_mark = 'H') THEN 'exposed'
            ELSE 'unknown' END AS exposure
FROM card_printings p JOIN card_identities c ON c.id=p.identity_id
WHERE p.language='en' GROUP BY p.identity_id,c.basic_energy
"""


def rotation_risk(slots, occurrences, entries, marks):
    """One highly prevalent lost identity outweighs any number of occasional techs."""
    exposed = {i for i, _ in slots if marks.get(i) == "exposed"}
    core = {i for i in exposed if entries >= 2 and occurrences[i, 0] / entries >= 0.8}
    unknown = sum(marks.get(i, "unknown") == "unknown" for i, _ in slots)
    # Weight each successive copy by how often lists play at least that many.
    loss = sum(occurrences[slot] for slot in slots if slot[0] in exposed) / entries
    return (len(core), loss), core, unknown


def purchase_cost(cards, prices, owned, groups):
    """Each candidate can use the collection once. Cover unknown prices first."""
    available = owned.copy()
    allocation = {}
    total = savings = Decimal(0)
    priced = missing = 0
    for (identity, quantity), price in sorted(
        zip(cards, prices, strict=True), key=lambda pair: (pair[1] is None, pair[1]), reverse=True
    ):
        key = groups.get(identity, identity)
        used = min(quantity, available.get(key, 0))
        allocation[identity] = used
        available[key] = available.get(key, 0) - used
        if price is None:
            missing += quantity - used
        else:
            total += price * (quantity - used)
            savings += price * used
            priced += quantity - used
    return dict(
        allocation=allocation,
        owned_copies=sum(allocation.values()),
        savings=savings,
        priced_copies=priced,
        cost=None if missing else total,
    )


def recommend(
    session: Session,
    filters: q.Filters,
    budget: Decimal | None,
    pokemon: str | None,
    mode: str,
    limit: int,
    rotation: bool = False,
    split_variants: bool = False,
    owned: dict[int, int] | None = None,
    groups: dict[int, int] | None = None,
) -> dict:
    params = {**filters.sql_params(), "archetype": None, "family": None}
    rows = q.rows(session, LISTS, params)
    marks = dict(session.execute(text(ROTATION)).all()) if filters.format == "STANDARD" else {}
    rotation = rotation and "exposed" in marks.values()
    names = dict(
        session.execute(
            text("SELECT id, display_name FROM card_identities WHERE category='pokemon'")
        ).all()
    )
    # Each (identity, copy number) is a separate slot. Intersecting two decks
    # this way credits min(q1, q2) copies without comparing every pair of decks.
    totals = Counter()
    by_type = defaultdict(Counter)
    counts = Counter()
    family_counts = Counter()
    by_family = defaultdict(Counter)
    variants = defaultdict(set)
    options = set()
    candidates = []
    seen = set()
    for row in rows:
        kind = row["archetype"]
        family = row["family"]
        variants[family].add(kind)
        cards = row.pop("cards")
        prices = row.pop("unit_prices")
        if owned:
            row.update(purchase_cost(cards, prices, owned, groups or {}))
        slots = [(i, n) for i, qty in cards for n in range(qty)]
        totals.update(slots)
        by_type[kind].update(slots)
        counts[kind] += 1
        by_family[family].update(slots)
        family_counts[family] += 1
        creatures = {names[i] for i, _ in cards if i in names}
        options.update(creatures)
        key = kind, tuple(map(tuple, cards))
        if key in seen:
            continue
        seen.add(key)
        if filters.family and family != filters.family:
            continue
        if filters.archetype and kind.casefold() != filters.archetype.strip().casefold():
            continue
        if pokemon and not any(pokemon.strip().casefold() == x.casefold() for x in creatures):
            continue
        if row["submissions"] >= filters.min_support:
            candidates.append((row, slots))

    priced = sum(row["cost"] is not None for row, _ in candidates)
    value = mode == "value" or budget is not None
    best = {}
    for row, slots in candidates if limit else ():
        cost = row["cost"]
        if value and (cost is None or (budget is not None and cost > budget)):
            continue
        kind = row["archetype"]
        family = row["family"]
        family_risk, core, unknown = rotation_risk(
            slots, by_family[family], family_counts[family], marks
        )
        variant_risk, variant_core, _ = rotation_risk(slots, by_type[kind], counts[kind], marks)
        variant_core -= core
        risk = (len(core), len(variant_core), family_risk[1], variant_risk[1])
        row.update(
            core_ids=core,
            variant_ids=variant_core,
            variant_core_exposed=len(variant_core),
            variant_weighted_loss=variant_risk[1],
            core_exposed=len(core),
            unknown_copies=unknown,
            exposed_copies=sum(marks.get(i) == "exposed" for i, _ in slots),
            weighted_loss=family_risk[1],
            risk=risk if rotation else (),
        )
        others = len(rows) - family_counts[family]
        row["shared_copies"] = (
            sum(totals[k] - by_family[family][k] for k in slots) / others if others else None
        )
        siblings = family_counts[family] - counts[kind]
        row["sibling_copies"] = (
            sum(by_family[family][k] - by_type[kind][k] for k in slots) / siblings
            if siblings
            else None
        )
        key = (
            row["risk"],
            cost if value else 0,
            -row["list_strength"],
            -row["list_submissions"],
            row["deck_id"],
        )
        group = kind if split_variants else family
        if group not in best or key < best[group][0]:
            best[group] = (key, row)

    picks = [row for _, row in best.values()]
    if value:
        # Compare only shortlisted archetype representatives, never all pairs of submissions.
        picks.sort(
            key=lambda r: (r["risk"], r["cost"], -r["strength"], -r["submissions"], r["archetype"])
        )
        for row in picks:
            row["efficient"] = not any(
                other["cost"] <= row["cost"]
                and other["strength"] >= row["strength"]
                and other["risk"] <= row["risk"]
                and (other["cost"], other["strength"], other["risk"])
                != (row["cost"], row["strength"], row["risk"])
                for other in picks
            )
        picks.sort(key=lambda r: not r["efficient"])
    else:
        picks.sort(key=lambda r: (r["risk"], -r["strength"], -r["submissions"], r["archetype"]))
    selected = {r["deck_id"]: r for r in picks[:limit]}
    if selected:
        for card in q.rows(session, DETAIL, {**params, "ids": list(selected)}):
            pick = selected[card.pop("deck_id")]
            identity = card["identity_id"]
            card["exposure"] = marks.get(identity, "unknown")
            card["core_exposed"] = identity in pick["core_ids"]
            card["variant_core_exposed"] = identity in pick["variant_ids"]
            card["variant_inclusion"] = (
                by_type[pick["archetype"]][identity, 0] / counts[pick["archetype"]]
            )
            card["inclusion"] = (
                by_family[pick["family"]][identity, 0] / family_counts[pick["family"]]
            )
            pick.setdefault("items", []).append(card)
        for pick in selected.values():
            items = pick["items"]
            remaining = pick.pop("allocation", {})
            for card in items:
                key = card["identity_id"]
                used = min(remaining.get(key, 0), card["quantity"])
                remaining[key] = remaining.get(key, 0) - used
                card.update(owned=used, needed=card["quantity"] - used)
            pick["known_subtotal"] = sum(
                c["unit_price"] * c["needed"] for c in items if c["unit_price"] is not None
            )
            missing = [c for c in items if c["unit_price"] is None and c["needed"]]
            if missing and all(c["estimated_unit_price"] is not None for c in missing):
                pick["approximate_cost"] = pick["known_subtotal"] + sum(
                    c["estimated_unit_price"] * c["needed"] for c in missing
                )
            family = pick["family"]
            pick["representatives"] = cover_cards(pick, by_family[family], family_counts[family])
    return dict(
        mode="value" if value else "performance",
        rotation=rotation,
        split_variants=split_variants,
        families={family: sorted(labels) for family, labels in sorted(variants.items())},
        matching_lists=len(candidates),
        priced_lists=priced,
        eligible_archetypes=len(picks),
        archetypes=sorted(counts),
        pokemon=sorted(options),
        picks=list(selected.values()),
    )
