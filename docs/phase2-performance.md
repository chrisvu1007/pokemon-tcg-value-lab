# Phase 2 public performance check

Measured December 28, 2026 at 05:28 UTC from a single Windows client. [Public Pages site](https://chrisvu1007.github.io/tcg/) and [AWS usage API](https://3-13-41-40.sslip.io/api/v1/rankings/usage?limit=15).

## API response time

| GET request | n | p50 | p95 | Individual observations in ms |
| --- | ---: | ---: | ---: | --- |
| Usage, limit 15 | 5 | 370 ms | 751 ms | 751, 395, 330, 324, 370 |
| Placement recommendations, limit 5 | 5 | 2,095 ms | 2,602 ms | 2,095, 2,020, 2,602, 2,250, 1,951 |

Ten successful HTTP responses contained live data and nonempty results. The script alternated two endpoints sequentially with one second between requests. Timing covers the client request through receipt of the body, including initial TLS setup for the first request and excluding JSON parsing. HTTP connections could be reused. With five observations per endpoint, nearest-rank p95 equals the largest measurement. These samples cannot establish capacity, stable tail latency or server execution time. Profile the recommendation query before tuning infrastructure.

## Touch navigation

Chromium 145 emulated a 375 by 812 CSS pixel touch screen. In the first pass, all three menu images loaded in 4,284 ms. Opening the Fezandipiti ex preview to artwork and chart took 1,082 ms. Placement results appeared in 3,437 ms and the first explorer row in 1,547 ms. These are individual browser observations, including automation and network delays. No physical phone or throttled connection was tested.

Menu, collection search, expanded deck list, explorer and card details each measured 375 pixels across the document, with no page-level horizontal overflow. The 355-pixel card preview fit the viewport. The header hides Methodology at mobile widths. The footer link worked in the final walkthrough. All six views fit the viewport, and the browser reported no errors across 11 API routes. An earlier walkthrough timed out waiting for the explorer detail control. The cause remains unknown.

## Reproduce

Use the project Python environment with Playwright and Chromium available. Run `python scripts/check_phase2_perf.py`. Set `CHROMIUM_PATH` if using an existing executable. The script performs ten sequential GETs and one isolated browser walkthrough. Browser traffic is restricted to the public site, API and expected artwork hosts. It never submits a collection or refreshes provider prices.
