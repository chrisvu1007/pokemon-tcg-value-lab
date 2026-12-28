"""Bounded GET-only API sample and one touch-browser smoke test. No load generation."""

import math
import os
from datetime import UTC, datetime
from time import perf_counter, sleep
from urllib.parse import urlsplit

import httpx

SITE = "https://chrisvu1007.github.io/tcg/"
API = "https://3-13-41-40.sslip.io/api/v1/"
ART = {"assets.tcgdex.net", "limitlesstcg.nyc3.cdn.digitaloceanspaces.com"}


def elapsed(start):
    return round((perf_counter() - start) * 1000)


def sample():
    # Keep requests sequential, allow connection reuse and include initial TLS setup.
    paths = ["rankings/usage?limit=15", "recommendations?mode=performance&limit=5"]
    samples = {path: [] for path in paths}
    with httpx.Client(base_url=API, timeout=15) as client:
        for _ in range(5):
            for path in paths:
                start = perf_counter()
                response = client.get(path)
                duration = elapsed(start)
                result = response.raise_for_status().json()
                assert result["data_mode"] == "live"
                assert result["data"] if path.startswith("rankings") else result["data"]["picks"]
                samples[path].append(duration)
                sleep(1)
    for path, values in samples.items():
        ranks = [sorted(values)[math.ceil(q * len(values)) - 1] for q in (0.50, 0.95)]
        print(path, "milliseconds", values, "p50/p95", ranks)


def mobile():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        print("Chromium", browser.version)
        page = browser.new_page(
            viewport={"width": 375, "height": 812},
            is_mobile=True,
            has_touch=True,
            service_workers="block",
        )
        page.set_default_timeout(20000)
        issues = []
        calls = set()

        def route_request(route):
            r = route.request
            uri = urlsplit(r.url)
            art = uri.hostname in ART and uri.scheme == "https" and r.resource_type == "image"
            if r.method != "GET" or not (r.url.startswith((SITE, API)) or art):
                issues.append(("blocked", r.method, uri.path))
                return route.abort()
            if r.url.startswith(API):
                calls.add(uri.path)
            route.continue_()

        def check(name):
            width = page.evaluate("() => [innerWidth,document.documentElement.scrollWidth]")
            print(name, "viewport/document", width)
            if width[1] > 375 or width[0] > 375:
                issues.append(("overflow", name, width))

        page.route("**/*", route_request)
        page.on("pageerror", lambda error: issues.append(str(error)))
        page.on(
            "response",
            lambda r: issues.append((urlsplit(r.url).path, r.status)) if r.status >= 400 else None,
        )
        start = perf_counter()
        page.goto(SITE)
        page.wait_for_function(
            "() => [...document.querySelectorAll('#fan img')].filter(i=>i.naturalWidth).length===3"
        )
        print("menu art ready ms", elapsed(start))
        check("menu")
        page.locator('.destinations a[href="collection.html"]').tap()
        page.locator("#card-query").fill("Fezandipiti ex")
        page.wait_for_function("() => document.querySelector('#card-match img')?.naturalWidth>0")
        check("collection")
        start = perf_counter()
        page.locator("#card-match .preview-name").first.tap()
        page.wait_for_function("() => document.querySelector('.preview-art img')?.naturalWidth>0")
        page.locator(".preview-chart canvas").wait_for()
        print("art and chart ms", elapsed(start))
        box = page.locator("#card-preview").bounding_box()
        print("preview", box)
        assert box and box["x"] >= 0 and box["y"] >= 0
        assert box["x"] + box["width"] <= 375 and box["y"] + box["height"] <= 812
        page.locator("#card-query").tap()
        page.locator(".intro a").tap()
        page.locator("#summary").get_by_text("Choose your filters", exact=False).wait_for()
        page.select_option('#search select[name="mode"]', "performance")
        start = perf_counter()
        page.locator("#search button[type=submit]").tap()
        page.locator("#picks summary").first.wait_for()
        print("deck results ms", elapsed(start))
        page.locator("#picks summary").first.tap()
        page.locator("#picks .preview-name").first.wait_for()
        check("deck list")
        start = perf_counter()
        page.locator('.site nav a[href="explorer.html"]').tap()
        page.locator("#table tbody tr").first.wait_for()
        print("explorer first row ms", elapsed(start))
        check("explorer")
        page.locator("#table tbody tr:first-child button").first.tap()
        page.locator("dialog .preview-name").first.wait_for()
        check("explorer details")
        page.locator("dialog [aria-label='Close details']").tap()
        page.locator(".site-footer a[href='methodology.html']").tap()
        page.locator(".methodology").wait_for()
        check("methodology")
        print("API routes", len(calls), "issues", issues)
        assert any(path.endswith("/recommendations") for path in calls)
        assert not issues
        browser.close()


if __name__ == "__main__":
    print(datetime.now(UTC).isoformat())
    sample()
    mobile()
