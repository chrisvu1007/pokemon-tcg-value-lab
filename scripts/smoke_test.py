import argparse
import json
from urllib.request import urlopen


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--mode", choices=("fixture", "live"), default="fixture")
    options = parser.parse_args()
    base = options.url.rstrip("/")
    for path in (
        "/health/live",
        "/health/ready",
        "/docs",
        "/openapi.json",
        "/",
        "/collection",
        "/recommend",
        "/explorer",
        "/methodology",
        "/api/v1/quality",
        "/api/v1/collection/history",
        "/api/v1/rankings/usage?price_provider=none",
        "/api/v1/rankings/usage.csv",
        "/api/v1/rankings/value",
        "/api/v1/rankings/value.csv",
    ):
        with urlopen(base + path, timeout=10) as response:
            assert response.status == 200, (path, response.status)
            value = response.read()
            if path == "/":
                assert b"TCG Value Lab" in value
            if path == "/api/v1/quality":
                summary = json.loads(value)
                assert summary["data_mode"] == options.mode
                if options.mode == "fixture":
                    assert summary["cohort"]["valid_decks"] == 12
            if path == "/api/v1/rankings/usage?price_provider=none":
                report = json.loads(value)
                if options.mode == "fixture":
                    assert report["data"] and report["cohort"]["valid_decks"] == 12
            if path == "/api/v1/rankings/usage.csv":
                assert value.startswith(b"data_mode,") and b"decks_with_card" in value
            if path == "/api/v1/rankings/value" and options.mode == "fixture":
                report = json.loads(value)
                if report["filters"]["price_provider"] == "fixture":
                    assert report["data"][0]["display_name"] == "Signal Beacon"
            print(response.status, path)


if __name__ == "__main__":
    main()
