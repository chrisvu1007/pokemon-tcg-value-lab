# Tournament explorer and portfolio guide

This is a Python and FastAPI analytics project backed by local PostgreSQL. It answers three questions. Which cards occur most often in competitive decklists? How do results and inclusion vary across deck types? When prices are available, how much usage does each dollar buy?

The interactive demo uses synthetic data. Private collection uses a separate database. The current implementation includes neither a Supabase deployment nor a chatbot.

## A 90-second walkthrough

1. Open the fixture dashboard. Point out the **DEMO / SYNTHETIC** badge, three events, 12 eligible decks and 24 standings. Only valid lists contribute to usage.
2. Read the coverage bars. The fixture maps 17 of 19 references and 718 of 720 slots. Only 10 of 12 decks are completely mapped. Two unmapped copies can affect two separate decks.
3. Search for **Signal** in Card usage. Two rows match. The denominator stays at 12. Open Signal Beacon and inspect its play across three archetypes, followed by the price history. Use Escape to return.
4. Clear search, select Granite Guard, and show the denominator falling to four decks. Clear the archetype. Try sorting by match win rate and point to the records behind the percentages. A high rate with small support is weak evidence.
5. Open Value rankings. Explain the price floor, show why Signal Beacon ranks first, and download a page of CSV. In Deck budgets, compare a known subtotal with a complete estimate. An incomplete subtotal cannot establish affordability.
6. Open the local Swagger UI at /docs. Run GET /api/v1/rankings/usage with price_provider=none. The same usage results remain available. End on the [benchmark comparison](benchmarks.md#usage-endpoint-at-two-scales).

For a screen share without Docker, open the generated exports/tcg-demo.html in a browser. This smaller interactive snapshot supports archetype, minimum support, sorting, and text search. It contains no API server, credentials, decklists, or private data. The network is unnecessary. Generate it from a running standard fixture stack with the project's Python dependencies installed.

~~~sh
python scripts/export_demo.py --port 8000
~~~

The exporter restricts requests to the loopback address, checks mode and provider on every response, verifies the demo shape and page completeness, and refuses to overwrite an existing file. Supply a new --output path ending in .html for another copy. Keep exports out of version control. Use the synthetic preview below for a portfolio image.

![Synthetic dashboard with archetype mix, coverage and usage ranks](usage-demo.png)

## Implementation report

| Component | What changed | Why it matters |
| --- | --- | --- |
| Ingestion | [Phase 1 recovery](phase1-report.md) persists event windows, work items, retry state and pricing attempts | Capped runs resume, outstanding items remain visible, and one repeatedly missing quote cannot starve the queue |
| Analytics | app/analytics.py aggregates deck items by deck and gameplay identity before computing support and match outcomes | Multiple copies or approved reprints in a deck contribute one deck to support |
| API | app/main.py and app/schemas.py add two usage routes, mapping totals, unresolved reasons and a card profile with breakdowns | Clients can explore the cohort with pricing disabled. Existing value, detail and history paths remain usable |
| Export | app/exports.py includes filter scope, denominator, coverage, sort, pagination, raw counts and ratios | A reviewer can reproduce a page. Spreadsheet formula prefixes are escaped |
| Dashboard | app/static displays inclusion bars, clickable archetypes, quality diagnostics, filter URLs, and price-aware deck views | Reviewers can inspect why a percentage changed. The URL preserves the current filters on reload within the same deployment |
| Performance | The usage query shares the selected deck population between counts and results. Card details reuse their statistics, and pricing-off mode skips history | Fewer database statements for usage and fewer HTTP calls on a card click |
| Delivery | Smoke checks, renderer tests, browser scripts, portable report and CI steps | Repeatable demonstrations and regression checks without a cloud account |

### API contract

- GET /api/v1/rankings/usage and /api/v1/rankings/usage.csv share filters. Sort by usage, copies, win_rate, top_k or name. The optional name filter is a literal case-insensitive substring. Basic Energy is excluded by default. A card must appear in at least min_support eligible decks.
- The CSV contains the selected page. X-Total-Count exposes the complete row count. The API uses a limit of 1 to 100 and an offset. A stable ID breaks ties. Export multiple pages against a stable dataset. Separate requests can observe different committed imports.
- GET /api/v1/cards/{id} now includes stats and the eight largest archetype groups by deck count. Each group includes decks without that card. Zero hits and missing match data have different meanings. The standalone stats endpoint remains available.
- GET /api/v1/quality distinguishes distinct source references, mapped copies and fully mapped decks. Unresolved reasons report affected references and copies separately. Full mapping makes no promise about price availability.
- The dashboard requests quality, archetypes and the current table independently. Each uses a read-only repeatable-read transaction. A refresh can commit between requests. A single snapshot endpoint would be a possible follow-up if this becomes a problem.

### Defending the design

**Why PostgreSQL?** Foreign keys and uniqueness constraints protect joins and idempotency. Transactions bind progress markers to their writes. SQL aggregates preserve the denominator without pulling one deck at a time into Python. Moving to hosted PostgreSQL would require a separate review of access roles, network restrictions, secrets, migration compatibility, backups and cost.

**Why two ranking paths?** A price join drops cards with missing observations. The usage calculation keeps all eligible decks, even ones with unresolved slots. Fresh prices are required only for value. Match records are observational and can reflect pilot skill, opponent mix and deck choice. No causal or investment claim follows.

**Why can coverage look contradictory?** A commonly played printing can cover thousands of copies, while many rarely seen printings remain unidentified. Coverage by copy measures known slots. Distinct-reference coverage reveals the long tail. Full-deck coverage shows when every slot is accounted for.

**Why one shared query?** The page and cohort summary use the same eligible deck and item sets. An outer join keeps totals for empty pages. PostgreSQL can reuse intermediate sets. Materialization consumes memory, and the larger measured query wrote temporary blocks. A cache would need invalidation for imports, filters and price cutoffs. No cache was added.

**What scales?** Let N be scoped deck-item rows, G distinct deck and identity pairs, K identities, and L the page size. Hash aggregation is typically O(N) expected work and O(G) intermediate space. Sorting for distinct counts or grouped plans can cost O(N log N). A full ranking sort costs O(K log K). The bounded page and CSV serialization cost O(L) rows. Database join plans, price history, memory limits and disk spill also affect latency. The usage endpoint has a constant SQL statement count as decks increase. It still processes the underlying rows. See [queue complexity](architecture.md#phase-1-recovery-and-capacity) for the ingestion path.

## Verification and remaining work

The original portfolio pass verified 67 standard tests. The daily rehearsal follow-up passed 73 standard tests locally with zero skips, including alias collision safety, snapshot history, a simulated collection week and UTC midnight boundaries. Two additional opt-in scale cases passed. Ruff checks and formatting passed for 49 files. All eleven smoke URLs returned HTTP 200 on each local stack. Chromium verified the fixture flow at five viewport widths, the private mobile view, and the offline demo with no network traffic. The standard suite covers fixtures, PostgreSQL, ingestion, API contracts and the exporter. Run python -m pytest with TEST_DATABASE_URL pointing at a dedicated disposable test database to include PostgreSQL checks. The [benchmark](benchmarks.md#usage-endpoint-at-two-scales) is opt-in. For the live stack, inspect local status and reports privately. Do not share a private URL, export, screenshot, backup, or environment file.

With a local fixture API, run these checks. The two browser checks use a locally available Playwright installation and Chromium. Set PLAYWRIGHT_PACKAGE to the package directory if it is installed separately. No browser dependency is required by the app.

~~~sh
python scripts/smoke_test.py
node scripts/check_dashboard.mjs
node scripts/check_browser.mjs http://127.0.0.1:8000
node scripts/check_demo.mjs exports/tcg-demo.html
~~~

CI runs the synthetic API smoke checks, renderer assertions, offline export generation and JavaScript syntax checks. The Chromium tests were run locally. The application runs locally. Daily private collection is available through the [opt-in Windows task](local-refresh.md#daily-collection-on-windows). A scheduled trigger alone does not demonstrate a completed refresh.

### What to build next

1. **Collection and coverage.** Resume outstanding work only within approved provider budgets. Review unresolved mappings against source evidence. Preserve missing prices and gaps. Verify a restart, two UTC collection days and missed-day detection before claiming operational scheduling.
2. **Performance and analysis.** Increase card and event diversity in the benchmark. Measure the whole dashboard and investigate temporary writes. With enough independent events, quantify uncertainty by resampling tournaments and test score sensitivity to the price floor.
3. **Optional hosting and AI.** Hosting, public data rights and recurring collection need explicit decisions. A future read-only assistant could query these typed endpoints, cite its inputs and abstain on missing data. Forecasting requires chronological validation and enough real history.

### Resume wording

Built a Python and FastAPI tournament analytics dashboard backed by PostgreSQL. Implemented resumable ingestion, data-quality reporting, and price-independent rankings. Verified query equivalence and benchmarked 10,000 synthetic decks at four concurrent clients, reducing measured p95 from 604 to 509 ms in a local run.
