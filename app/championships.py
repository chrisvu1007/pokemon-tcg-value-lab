"""Import reviewed top finishes into a private database, without storing player names."""

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import engine_for, refresh_lock, verify_dataset
from app.domain import Event, Standing, fingerprint, parse_deck
from app.models import Championship, JapanTournament, Tournament
from app.resolver import Rules, resolve_refs
from app.storage import store_event

# Main event ID -> Masters standings ID, host country and reviewed event tier.
EVENTS = {
    "587": ("0083", "US", "regional"),
    "586": ("0082", "DE", "regional"),
    "574": ("0081", "BR", "international"),
    "585": ("0080", "AR", "special"),
    "584": ("0079", "PL", "regional"),
    "583": ("0078", "MX", "regional"),
    "582": ("0077", "FR", "regional"),
    "581": ("0076", "US", "regional"),
    "580": ("0075", "BR", "regional"),
    "578": ("0073", "AU", "regional"),
    "579": ("0074", "DE", "regional"),
    "577": ("0072", "US", "regional"),
    "515": ("0071", "US", "worlds"),
}


def import_event(session, data):
    key = data["id"]
    labs, country, tier = EVENTS[key]
    if (
        data["country"] != country
        or data["tier"] != tier
        or data["players"] < 256
        or data["masters"] != f"https://labs.limitlesstcg.com/{labs}/standings"
        or data["source"] != f"https://limitlesstcg.com/tournaments/{key}"
        or data["top"] != 16
        or sorted(x["rank"] for x in data["lists"]) != list(range(1, 17))
        or not all(x["list_id"].isdigit() for x in data["lists"])
    ):
        raise ValueError(f"Incomplete or unverified championship {key}")
    event = Event(
        "championship",
        key,
        data["name"],
        "STANDARD",
        datetime.fromisoformat(data["date"]).replace(tzinfo=UTC),
        data["players"],
        "finished",
        "in_person",
        data["source"],
    )
    standings = []
    # Different finishers can submit the same list. Preserve every verified rank.
    compositions = {}
    for item in data["lists"]:
        deck = parse_deck("limitless", item["cards"])
        if deck.status != "valid" or compositions.setdefault(item["list_id"], deck.key) != deck.key:
            raise ValueError("Invalid list")
        standings.append(
            Standing(
                fingerprint(event.source, key, item["rank"]),
                item["rank"],
                *(item["record"] or [None, None, None]),
                item["archetype"],
                None,
                deck,
            )
        )
    store_event(session, event, standings, datetime.fromisoformat(data["fetched_at"]))
    tid = session.scalar(
        select(Tournament.id).where(Tournament.source == event.source, Tournament.source_id == key)
    )
    session.merge(
        Championship(
            tournament_id=tid,
            country=country,
            tier=tier,
            division="masters",
            official=True,
            in_person=True,
            standings_url=data["masters"],
            top_n=16,
        )
    )


def main():
    config = Settings()
    if config.data_mode != "live" or config.app_env != "local":
        raise ValueError("Private live database required")
    folder = Path("/input")
    engine = engine_for(config)
    with refresh_lock(engine), Session(engine) as session, session.begin():
        verify_dataset(session, "live")
        for row in json.loads((folder / "japan.json").read_text()):
            if row["country"] != "JP" or not re.fullmatch(
                r"https://limitlesstcg\.com/tournaments/\d+", row["source"]
            ):
                raise ValueError("Japan event index mismatch")
            session.merge(
                JapanTournament(
                    source_url=row["source"],
                    name=row["name"],
                    starts_on=date.fromisoformat(row["date"]),
                    format=row["format"],
                    reported_players=int(row["players"]),
                )
            )
        for path in sorted(folder.glob("[0-9]*.json")):
            data = json.loads(path.read_text())
            if len(data["lists"]) != 16:
                print("Skipping incomplete sample", path.stem)
                continue
            import_event(session, data)
            print("Validated", path.stem)
        session.flush()
        print(resolve_refs(session, Rules.load(config.config_dir)))


if __name__ == "__main__":
    main()
