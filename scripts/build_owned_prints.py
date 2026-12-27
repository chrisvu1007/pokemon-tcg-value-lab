"""Build offline collection aliases from PokémonTCG/pokemon-tcg-data cards/en
and the public TCGdex English /cards index. Never change market price identity.
"""

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETS = {f"sv{i}": f"sv{i:02}" for i in range(1, 11)}
SETS.update({f"me{i}": f"me{i:02}" for i in range(1, 7)})
SETS.update({f"sv{i}pt5": f"sv{i:02}.5" for i in (3, 4, 6, 8)})
SETS.update(me2pt5="me02.5", zsv10pt5="sv10.5b", rsv10pt5="sv10.5w", svp="svp", sve="sve")
FIELDS = (
    "name",
    "supertype",
    "subtypes",
    "hp",
    "types",
    "evolvesFrom",
    "rules",
    "abilities",
    "attacks",
    "weaknesses",
    "resistances",
    "retreatCost",
    "convertedRetreatCost",
    "ancientTrait",
)


def main():
    index = json.loads((ROOT / ".local/collection-index.json").read_bytes())
    by_number = {}
    for card in index:
        number = card["localId"].lstrip("0")
        by_number[card["id"].rsplit("-", 1)[0], number, card["name"]] = card["id"]
    groups = defaultdict(set)
    for source, code in SETS.items():
        for card in json.loads((ROOT / f".local/print-sets/{source}.json").read_bytes()):
            key = by_number.get((code, card["number"].lstrip("0"), card["name"]))
            if not key or not (card.get("rules") or card.get("attacks") or card.get("abilities")):
                continue
            if card.get("rules"):
                card["rules"] = sorted({r.removeprefix("Tera: ") for r in card["rules"]})
            signature = json.dumps(
                [card.get(field) for field in FIELDS], sort_keys=True, ensure_ascii=False
            ).replace("’", "'")
            groups[signature].add(key)
    matches = sorted(sorted(v) for v in groups.values() if len(v) > 1)
    assert len(set().union(*groups.values())) == sum(map(len, groups.values()))
    (ROOT / "config/owned_prints.json").write_text(
        "[\n" + ",\n".join("  " + json.dumps(g) for g in matches) + "\n]\n", encoding="utf8"
    )
    print(len(matches), "matching groups")


if __name__ == "__main__":
    main()
