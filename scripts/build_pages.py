"""Export the isolated synthetic fixture as a static Pages application."""

import argparse
import json
import re
from pathlib import Path

import httpx
from export_demo import render, snapshot

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app/static"
REPO = "https://github.com/chrisvu1007/pokemon-tcg-value-lab"


def dataset(client):
    def get(path, **params):
        data = client.get("/api/v1/" + path, params=params).raise_for_status().json()
        if data.get("data_mode", data.get("mode")) != "fixture":
            raise ValueError("Public demo requires fixtures")
        return data

    collection = get("collection/cards")
    if len(collection["cards"]) != 16:
        raise ValueError("Unexpected demo catalog")
    picks = []
    for pokemon in ("Circuit Owl", "Ember Fox"):
        report = get("recommendations", mode="performance", pokemon=pokemon)
        picks.extend(report["data"]["picks"])
    if len(picks) != 6 or any(sum(c["quantity"] for c in d["items"]) != 60 for d in picks):
        raise ValueError("Expected six synthetic lists")
    report["data"]["picks"] = picks
    profiles = {}
    for card in collection["cards"]:
        path = f"cards/{card['id']}"
        profiles[path] = get(path)
        profiles[path + "/prices"] = get(path + "/prices", limit=100)
    return {
        "collection/cards": collection,
        "recommendations": report,
        "rankings/usage": get("rankings/usage", limit=100, min_support=1),
        **profiles,
    }


def build(port, out):
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=20) as client:
        explorer = render(snapshot(client))
        data = dataset(client)
    publish(out, data, explorer)


def publish(out, data, explorer=None):
    public = explorer is None
    out.mkdir(parents=True, exist_ok=False)

    def write(name, value):
        clean = "\n".join(line.rstrip() for line in value.splitlines()).rstrip() + "\n"
        (out / name).write_text(clean, encoding="utf8")

    filename = "snapshot.js" if public else "fixture.js"
    write(filename, "export default " + json.dumps(data, ensure_ascii=True) + ";\n")
    write(
        "offline.js",
        (ROOT / "scripts/pages_offline.js")
        .read_text(encoding="utf8")
        .replace("fixture.js", filename),
    )
    for name in (
        "site.css",
        "styles.css",
        "recommend.css",
        "collection.js",
        "my-collection.js",
        "menu.js",
        "site.js",
        "recommend.js",
        "preview.js",
    ):
        src = (STATIC / name).read_text(encoding="utf8")
        if "fetch(" in src:
            src = 'import {demoFetch as fetch} from "./offline.js";\n' + src
        if name == "site.js":
            src = src.replace(
                "location.pathname;",
                '("/" + location.pathname.split("/").pop().replace(".html","").replace(/^index$/, ""));',
            )
            src = src.replace(
                "link.href = href;", 'link.href = (href.slice(1) || "index") + ".html";'
            )
            src = src.replace('href="/"', 'href="index.html"').replace(
                'href="/methodology"', 'href="methodology.html"'
            )
            src = src.replace('href="/docs">API docs', f'href="{REPO}">Source code')
        if public:
            src = src.replace("Private data", "Public snapshot").replace(
                "Synthetic demo", "Snapshot"
            )
            src = src.replace(
                '?.startsWith("https://assets.tcgdex.net/")',
                r"?.match(/^https:\/\/(assets\.tcgdex\.net\/|limitlesstcg\.nyc3\.cdn\.digitaloceanspaces\.com\/tpci\/MEP\/)/)",
            )
            if name == "collection.js":
                src = src.replace(
                    "const url = /",
                    'const url = card.image_url.endsWith(".png") ? card.image_url : /',
                )
                src = (
                    'import {cardName} from "./preview.js";\nimport snapshot from "./snapshot.js";\n'
                    + src
                )
                src = src.replace(
                    "if (art) match.append(art);",
                    """if (art) match.append(art);
  match.append(cardName("Card history", {identity_id:card.id,quantity:1},
    snapshot.recommendations.filters));""",
                )
        write(name, src)
    for name in ("menu", "collection", "recommend", "methodology"):
        page = (STATIC / (name + ".html")).read_text(encoding="utf8")
        page = page.replace("/static/", "./")
        page = re.sub(r'href="/(\w+)', r'href="\1.html', page)
        if public:
            stamp = data["recommendations"]["filters"]["price_as_of"][:10]
            page = page.replace("Championship spotlight", "Tournament spotlight").replace(
                "Pokémon Trading Card Game", f"Pokémon TCG · Snapshot {stamp}"
            )
            page = page.replace("Compare tournament decks", "Compare selected tournament lists")
        else:
            page = page.replace("Championship spotlight", "Synthetic demo")
            page = page.replace("Pokémon Trading Card Game", "Pokémon TCG · Synthetic demo")
            page = page.replace("Personal inventory", "Synthetic demo · Browser storage")
            page = page.replace("Dragapult ex or TWM 200", "Prism Courier or ALT 7")
            page = page.replace(
                "Compare tournament decks by placement and the cost of cards you still need.",
                "Try the six sample lists. Placement mode also shows decks with missing quotes.",
            )
        for label in ("Variant", "Show", "Prioritize rotation safety?"):
            page = page.replace("<label>" + label + "<select", "<label hidden>" + label + "<select")
        page = page.replace('<label class="major">', '<label class="major" hidden>')
        if not public:
            page = page.replace('max="251" step="1" value="251"', 'max="101" step="1" value="101"')
            page = page.replace("Standard · Loading", "Synthetic demo")
            page = page.replace(
                "<h1>Methodology</h1>",
                "<h1>Methodology</h1><p>This public demo uses three fictional events and 12 valid decks. The following describes the full application.</p>",
            )
        write("index.html" if name == "menu" else name + ".html", page)
    if public:
        for ext in ("html", "js"):
            write(
                "explorer." + ext, (ROOT / "scripts" / ("public_explorer." + ext)).read_text("utf8")
            )
        return
    explorer = explorer.replace("style-src 'unsafe-inline'", "style-src 'self' 'unsafe-inline'")
    explorer = explorer.replace("script-src 'unsafe-inline'", "script-src 'self' 'unsafe-inline'")
    explorer = explorer.replace(
        "</head>",
        '<link rel="stylesheet" href="site.css"><script type="module" src="site.js"></script></head>',
    )
    explorer = re.sub(r'<div class="brand">.*?</div>', "", explorer)
    write("explorer.html", explorer.replace("OFFLINE / SYNTHETIC", "SYNTHETIC DEMO"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--out", type=Path, default=ROOT / "exports/tcg")
    args = parser.parse_args()
    build(args.port, args.out)
