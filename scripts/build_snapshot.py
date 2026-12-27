"""Publish a read-only snapshot from a local live API, without database access."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import httpx
from build_pages import publish


def snapshot(client):
    def get(path, **params):
        result = client.get(path, params=params).raise_for_status().json()
        if result.get("data_mode", result.get("mode")) != "live":
            raise ValueError("Expected a live API")
        return result

    collection = get("collection/cards")
    report = get("recommendations", mode="performance", limit=20)
    value = get("recommendations", mode="value", limit=20)
    rec = report["data"]
    picks = {p["deck_id"]: p for r in (report, value) for p in r["data"]["picks"]}
    rec.update(
        picks=list(picks.values()),
        quote_limit=0,
        rotation=False,
        families={p["family"]: [] for p in picks.values()},
        pokemon=sorted(
            {c["name"] for p in picks.values() for c in p["items"] if c["category"] == "pokemon"}
        ),
    )
    cards = collection["cards"]
    ids = {c["id"] for c in cards}
    ids.update(c["identity_id"] for p in picks.values() for c in p["items"] if c["identity_id"])
    start = date.fromisoformat(report["filters"]["price_as_of"][:10]) - timedelta(days=59)
    data = {"collection/cards": collection, "recommendations": report}

    def profile(i):
        path = f"cards/{i}"
        card = get(path)["data"]
        detail = {k: card[k] for k in ("stats", "printings", "price")}
        history = get(path + "/prices", start=str(start), limit=100)
        rows = history["data"]
        while len(rows) < history["pagination"]["total"]:
            more = get(path + "/prices", start=str(start), limit=100, offset=len(rows))["data"]
            if not more:
                raise ValueError("Incomplete history")
            rows.extend(more)
        return {
            path: {"data_mode": "live", "data": detail},
            path + "/prices": {"pagination": history["pagination"], "data": rows},
        }

    with ThreadPoolExecutor(4) as pool:
        for pair in pool.map(profile, sorted(ids)):
            data.update(pair)
    # These promo scans are absent from the TCGdex catalog.
    for card in cards:
        if card["code"] in {"mep-046", "mep-052", "mep-086"} and not card["image_url"]:
            number = card["code"].split("-")[1]
            url = f"https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/tpci/MEP/MEP_{number}_R_EN.png"
            card["image_url"] = url
            for printing in data[f"cards/{card['id']}"]["data"]["printings"]:
                if printing["provider_card_id"] == card["code"]:
                    printing["image_url"] = url
    usage = get("rankings/usage", limit=100, min_support=1)
    usage["data"] = [row for row in usage["data"] if row["id"] in ids]
    data["rankings/usage"] = usage
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with httpx.Client(
        base_url=f"http://127.0.0.1:{args.port}/api/v1/", trust_env=False, timeout=90
    ) as client:
        publish(args.out, snapshot(client))
