"""Collect only reviewed public tournament IDs. Cache anonymous results locally."""

import argparse
import html
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

BASE = "https://limitlesstcg.com"
LABS = "https://labs.limitlesstcg.com"
CACHE = Path(".local/championships")
# Exact main-site IDs, reviewed against the Championship series and Masters pages.
REVIEWED = {
    "587": "regional",
    "586": "regional",
    "574": "international",
    "585": "special",
    "584": "regional",
    "583": "regional",
    "582": "regional",
    "581": "regional",
    "580": "regional",
    "578": "regional",
    "579": "regional",
    "577": "regional",
    "515": "worlds",
}
TITLES = {
    "regional": "Regional Championship",
    "special": "Special Event",
    "international": "International Championship",
    "worlds": "World Championship",
}


def attrs(tag):
    return {k: html.unescape(v) for k, v in re.findall(r'data-([\w-]+)="([^"]*)"', tag)}


def fetch(client, url):
    time.sleep(1.1)
    response = client.get(url)
    response.raise_for_status()
    return response.text


def parse_cards(page):
    cards = {}
    for tag, count in re.findall(
        r'<div class="decklist-card"([^>]+)>\s*<a [^>]*>\s*<span class="card-count">(\d+)<', page
    ):
        a = attrs(tag)
        if a["lang"] != "en" or a["type"] not in ("trainer", "pokemon", "energy"):
            raise ValueError("unsupported deck language or category")
        cards.setdefault(a["type"], []).append(
            dict(count=int(count), name=a["name"], set=a["set"], number=a["number"])
        )
    if sum(c["count"] for group in cards.values() for c in group) != 60:
        raise ValueError("not 60 cards")
    return cards


def event(client, key, row, top):
    attr = attrs(row.split(">")[0])
    if attr["country"] == "JP" or attr["format"] != "standard" or int(attr["players"]) < 256:
        raise ValueError("out of scope")
    url = BASE + "/tournaments/" + key
    page = fetch(client, url)
    match = re.search(r"https://labs\.limitlesstcg\.com/(\d+)/standings", page)
    if not match:
        raise ValueError("no Masters standings link")
    labs = match[0]
    standings = fetch(client, labs)
    heading = standings[:10000]
    if not (
        re.search(rf'href="/{match[1]}/standings" class="[^"]*active">Masters<', heading)
        and TITLES[REVIEWED[key]] in heading
        and f"{attr['players']} players" in heading
        and f"/flags/{attr['country']}.png" in heading
    ):
        raise ValueError("Masters, attendance, country or tier mismatch")
    # Only attach a record if the name and finishing position agree on both pages.
    records = {}
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", standings, re.S):
        player = re.search(r"^<td>(\d+)</td><td><a [^>]*>([^<]+)</a>", tr)
        record = re.search(r">(\d+) - (\d+) - (\d+)\s*<", tr)
        if player and record:
            records[int(player[1]), html.unescape(player[2])] = list(map(int, record.groups()))
    lists = []
    for tr in re.findall(r"<tr data-rank=.*?</tr>", page, re.S):
        a = attrs(tr.split(">")[0])
        rank = int(a["rank"])
        link = re.search(r'href="/decks/list/(\d+)"', tr)
        if not 1 <= rank <= top or not link:
            continue
        lists.append(
            dict(
                rank=rank,
                archetype=a["deck"],
                list_id=link[1],
                record=records.get((rank, a["name"])),
            )
        )
    if not lists or len({x["rank"] for x in lists}) != len(lists):
        raise ValueError("no unique standings")
    return dict(
        id=key,
        tier=REVIEWED[key],
        date=attr["date"],
        name=attr["name"],
        country=attr["country"],
        players=int(attr["players"]),
        masters=labs,
        source=url,
        lists=lists,
        top=top,
    )


def collect(top):
    CACHE.mkdir(parents=True, exist_ok=True)
    with httpx.Client(
        timeout=25, headers={"User-Agent": "TCGValueLab/1.0 private research"}
    ) as client:
        index = fetch(client, BASE + "/tournaments")
        rows = re.findall(r"<tr data-date=.*?</tr>", index, re.S)
        # A separate index for Japanese events. Do not interpret these as Masters results.
        japan = []
        for tr in rows:
            a = attrs(tr.split(">")[0])
            if a["country"] == "JP":
                japan.append(
                    {k: a[k] for k in ("date", "country", "name", "format", "players")}
                    | {"source": BASE + re.search(r"/tournaments/\d+", tr)[0]}
                )
        if japan:
            (CACHE / "japan.json").write_text(json.dumps(japan), encoding="utf8")
        for key in REVIEWED:
            dest = CACHE / f"{key}.json"
            data = json.loads(dest.read_text()) if dest.exists() else None
            if data and data["top"] >= top and len(data["lists"]) == top:
                continue
            row = next((tr for tr in rows if f'href="/tournaments/{key}"' in tr), None)
            if not row:
                continue
            try:
                meta = event(client, key, row, top)
            except ValueError as exc:
                print(key, exc, flush=True)
                continue
            cached = {x["list_id"]: x["cards"] for x in data["lists"]} if data else {}
            complete = []
            for x in meta.pop("lists"):
                try:
                    x["cards"] = cached.get(x["list_id"]) or parse_cards(
                        fetch(client, BASE + "/decks/list/" + x["list_id"])
                    )
                except ValueError as exc:
                    print(key, x["rank"], exc, flush=True)
                    continue
                complete.append(x)
                tmp = dest.with_suffix(".tmp")
                tmp.write_text(
                    json.dumps(dict(meta, lists=complete, fetched_at=datetime.now(UTC).isoformat()))
                )
                tmp.replace(dest)
            print(key, meta["players"], len(complete), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", type=int, choices=[16], default=16)
    collect(parser.parse_args().top)
