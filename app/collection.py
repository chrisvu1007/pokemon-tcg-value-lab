"""Resolve owned prints independently from the market quote for each printing."""

import csv
import json
from collections import Counter
from functools import lru_cache

from app import analytics as q
from app.config import ROOT


@lru_cache
def aliases():
    with (ROOT / "config/set_aliases.csv").open(encoding="utf8") as stream:
        sets = {r["provider_set"]: r["source_set"] for r in csv.DictReader(stream)}
    groups = json.loads((ROOT / "config/owned_prints.json").read_text(encoding="utf8"))
    return sets, {key: group for group in groups for key in group}


def catalog(session):
    sets, prints = aliases()
    rows = q.rows(
        session,
        """
        SELECT c.id,c.display_name AS name,c.category,p.provider_card_id AS code,
               p.image_url, s.name AS set_name
        FROM card_identities c JOIN card_printings p ON p.identity_id=c.id
        JOIN card_sets s ON s.id=p.set_id
        WHERE p.language='en'
        ORDER BY c.display_name,c.id,p.image_url IS NULL,p.id
    """,
        {},
    )
    # Connect alternate artwork and the database's reviewed reprints transitively.
    parent = {row["id"]: row["id"] for row in rows}

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i

    lookup = {}
    for row in rows:
        for code in prints.get(row["code"], [row["code"]]):
            i = row["id"]
            j = lookup.setdefault(code, i)
            parent[root(i)] = root(j)
    groups = {i: root(i) for i in parent}
    keys = {code: root(i) for code, i in lookup.items()}
    entries = {}
    for row in rows:
        item = entries.setdefault(groups[row["id"]], dict(row, prints=[]))
        if not item["image_url"] and row["image_url"]:
            item["image_url"] = row["image_url"]
    for code, group in keys.items():
        prefix, _, num = code.rpartition("-")
        label = sets.get(prefix, prefix.upper()) + " " + (str(int(num)) if num.isdigit() else num)
        entries[group]["prints"].append({"code": code, "label": label})
    return list(entries.values()), groups, keys


def resolve_owned(session, inventory):
    _, groups, keys = catalog(session)
    owned = Counter()
    for code, amount in inventory.items():
        if code not in keys:
            raise ValueError("Unknown printing. Reload your collection and review its entries.")
        owned[keys[code]] += amount
    return owned, groups
