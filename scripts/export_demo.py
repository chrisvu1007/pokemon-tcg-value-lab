"""Build a portable interactive report from the local synthetic demo only."""

import argparse
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def snapshot(client: httpx.Client) -> list[dict]:
    def fetch(path, **params):
        response = client.get("/api/v1/" + path, params={"limit": 100, "min_support": 1, **params})
        report = response.raise_for_status().json()
        if report["data_mode"] != "fixture" or report["filters"]["price_provider"] != "fixture":
            raise ValueError("Only synthetic fixtures with fixture pricing may be exported")
        if report["pagination"]["total"] != len(report["data"]):
            raise ValueError("Refusing to export a truncated demo")
        return report

    groups = fetch("archetypes")
    if groups["cohort"]["valid_decks"] != 12 or len(groups["data"]) != 3:
        raise ValueError("Expected the 12-deck demo")
    result = []
    for name in [None, *(item["archetype"] for item in groups["data"])]:
        params = {"archetype": name} if name else {}
        usage = fetch("rankings/usage", **params)
        value = fetch("rankings/value", **params)
        if usage["cohort"] != value["cohort"]:
            raise ValueError("Inconsistent cohorts")
        prices = {row["id"]: row for row in value["data"]}
        cards = []
        for row in usage["data"]:
            price = prices.get(row["id"], {})
            cards.append(
                {
                    "name": row["display_name"],
                    "category": row["category"],
                    "support": row["decks_with_card"],
                    "copies": row["copies_total"],
                    "wins": row["wins"],
                    "losses": row["losses"],
                    "ties": row["ties"],
                    "rate": row["match_win_rate"],
                    "price": price.get("price_usd"),
                    "score": price.get("value_score"),
                }
            )
        result.append(
            {
                "name": name or "All archetypes",
                "decks": usage["cohort"]["valid_decks"],
                "floor": value["filters"]["price_floor_usd"],
                "cards": cards,
            }
        )
    return result


def render(data):
    template = (ROOT / "scripts/demo.html").read_text(encoding="utf8")
    css = (ROOT / "app/static/styles.css").read_text(encoding="utf8")
    payload = json.dumps(data, ensure_ascii=True).replace("<", "\\u003c")
    return template.replace("/* theme */", css).replace("/* data */", payload)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--output", type=Path, default=ROOT / "exports/tcg-demo.html")
    options = parser.parse_args()
    if not 1 <= options.port <= 65535 or options.output.suffix.lower() != ".html":
        parser.error("Use a local TCP port and a new .html file")
    with httpx.Client(
        base_url=f"http://127.0.0.1:{options.port}", trust_env=False, timeout=15
    ) as client:
        html = render(snapshot(client))
    options.output.parent.mkdir(parents=True, exist_ok=True)
    with options.output.open("x", encoding="utf8", newline="\n") as output:
        output.write(html)
    print(options.output)


if __name__ == "__main__":
    main()
