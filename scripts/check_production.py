"""Check the public client, stored tournament results and quote freshness without a write."""

import json
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen

PAGES = "https://chrisvu1007.github.io"
API = "https://3-13-41-40.sslip.io"


def get(path):
    with urlopen(Request(API + path, headers={"Origin": PAGES}), timeout=30) as response:
        if response.headers.get("Access-Control-Allow-Origin") != PAGES:
            raise RuntimeError("Pages origin is missing from the API response")
        return json.load(response)


def check():
    with urlopen(PAGES + "/tcg/menu.js", timeout=30) as response:
        if API not in response.read().decode():
            raise RuntimeError("Published client does not reference the live service")
    if get("/health/ready") != {"status": "ready", "data_mode": "live"}:
        raise RuntimeError("Live dataset is not ready")
    report = get("/api/v1/rankings/value?min_support=1&limit=1")
    cohort = report["cohort"]
    if not report["data"] or not cohort["valid_decks"]:
        raise RuntimeError("No priced cards or valid decks")
    now = datetime.now(UTC)
    for field, hours in [("latest_price_observed_at", 36), ("latest_tournament_fetch", 72)]:
        value = cohort[field]
        if not value or now - datetime.fromisoformat(value.replace("Z", "+00:00")) > timedelta(
            hours=hours
        ):
            raise RuntimeError(f"Stale data in {field}: {value}")
    card = report["data"][0]
    history = get(f"/api/v1/cards/{card['id']}/prices?limit=100")
    if not history["data"]:
        raise RuntimeError("No price history for the top ranked card")
    print(
        "Live service healthy",
        cohort["valid_decks"],
        "valid decks",
        cohort["latest_price_observed_at"],
    )


if __name__ == "__main__":
    check()
