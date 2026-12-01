# Implementation report

Verified November 29, 2026 Pacific time. The local fixture dashboard is running at http://127.0.0.1:8000. The application includes a PostgreSQL-backed live pipeline, a deterministic synthetic dataset, typed JSON and CSV endpoints, and a browser dashboard with offline Swagger UI.

## Measured cohorts

| Metric | Synthetic fixture | Bounded live Standard |
| --- | ---: | ---: |
| Tournaments | 3 | 1 |
| Standings | 24 | 71 |
| Valid 60-card decks | 12 | 71 |
| Eligible deck-item rows | 155 | 1,756 |
| Total eligible card copies | 720 | 4,260 |
| Distinct references matched | 17 / 19 (89.5%) | 167 / 324 (51.5%) |
| Mapped copies | 718 / 720 (99.7%) | 3,906 / 4,260 (91.7%) |
| Mapped gameplay identities | 16 | 167 |
| Identities with an eligible price | 14 / 16 (87.5%) | 35 / 167 (21.0%) |
| Price snapshot points | 20 synthetic | 63 observed, one UTC day |
| Default value ranking rows | 13 | 27 |

The final Docker fixture seed inserted 20 price points and took 1.110 seconds. The first live refresh took 101.701 seconds and used 203 requests with an explicit one-event cap. Two subsequent attempts reused the normalized cache and took 19.071 and 31.395 seconds. Both kept all 71 decklists unchanged. The final live verification retrieved 27 ranked cards from the persisted database and confirmed the no-price query still returned the 71-deck cohort. The live snapshots represent a single collection day, November 30 UTC. [Query measurements](docs/benchmarks.md)

## Provider preflight

Executed python -m app.cli preflight --mode live. Limitless returned HTTP 200 for page 1, public event details, and standings. The page contained 50 records and advertised 50 calls per 300 seconds. The event was played on PTCGL. Its 71 reported entrants had 71 structurally valid decklists and 34 recorded drops. Public visibility, elapsed age, and complete positive final placings supported the completion inference. The API omitted an explicit completion flag. [Tournament contract](https://docs.limitlesstcg.com/developer/tournaments)

The spot check mapped 12 of 12 distinct Pokémon references from the submitted list in the sample. All 12 carried ordinary USD price observations with source times inside the seven-day freshness window. Six observations were normal and six holo. TCGdex returned HTTP 200 on the sampled records, including TWM 106 → sv06-106. This hand-inspectable spot check had a narrower scope than the full tournament cohort. [TCGdex market contract](https://tcgdex.dev/markets-prices)

The full live batch missed the 90% distinct-reference and 70% pricing-coverage targets. Catalog and price caps constrained the first pass. Later TCGdex 503 responses triggered stage backoff and partial completion. A verified Basic Energy spelling rule recovered eight distinct references and 695 copies. The remaining unresolved rows include Mew ex 30C 66, whose set alias was unapproved, and printings such as Snover MEG 35 whose metadata was unavailable in the completed batch. The private exports recorded 157 unmatched references and 132 mapped identities without an eligible price. [Source terms and mapping details](docs/sources.md)

No API keys were required for the tested live sources. JustTCG's v1 batch, quota, variant, and history logic was tested with synthetic responses. Live credentials, actual entitlement, and history permission remain unverified. The tournament and TCGplayer-derived observations used a private local database. Public redistribution rights remain unconfirmed.

## Commands and acceptance

| Check | Result and evidence |
| --- | --- |
| docker compose up --build --wait | Passed with Python 3.12.14, Docker Desktop Engine 29.3.1, and PostgreSQL 16.16. Separate migration and bootstrap jobs completed. The API ran as UID 10001 with loopback port binding. |
| python scripts/smoke_test.py | Eight HTTP 200 responses across liveness, readiness, docs, OpenAPI, dashboard, quality, value ranking, and CSV. Readiness returned 503 against the pre-migration database during development. |
| Fixture integrity | 12 valid lists of exactly 60 copies. Twelve excluded decklists remain represented in the standings. Two unresolved references remain visible. |
| Two Docker refreshes and docker compose restart db | Passed. Events, entries, decks, stored items, identities, printings, and prices stayed at 3, 24, 24, 194, 16, 17, and 20. Refreshes took 0.306 and 0.282 seconds. |
| bash scripts/backup.sh and bash scripts/restore.sh | Passed against the local demonstration stack. The fresh restore reported migration 20261129_0001 and matched all seven table counts. |
| python -m pytest -q with PostgreSQL 16 | 37 passed. The elevated Windows shell emitted a cache-directory permission warning after the tests. A native PostgreSQL 18.4 run with the cache plugin disabled also passed all 37 tests. Provider contract tests used mocked HTTP responses. |
| python -m ruff check . and python -m ruff format --check . | Passed. pip check also passed. |
| python -m alembic check | Passed with no pending metadata differences against the live verification database. |
| SQL arithmetic | Signal Beacon scored 1,000 and its decisive win rate was 27/40. Reviewed Prism Courier scored approximately 133.333 using the $0.50 printing. Checks covered ties, unknown freshness, stale observations, as-of prices, 60-copy costing, and query cardinality. |
| Browser | Passed in Edge 158.0.4370.45 at desktop and mobile sizes. Verified sorting, filters, coverage, chart and missing-history states, deck budgets, CSV download, and Swagger Try it out. Dashboard and Swagger were exercised with external browser requests blocked. |
| Live ingest and pricing | Verified one Limitless event with real TCGdex joins. Recovery ran within explicit caps and finished partial after provider 503s. Same-day snapshots are queryable by printing and variant. |
| Workflows and host scripts | All three GitHub workflows passed actionlint 1.7.11. The shell scripts passed Bash syntax checks. Production Compose passed config validation with a local fixture profile. |
| Cloud and remote scheduler | Runbook, Compose profile, systemd timer, reverse proxy, and restricted SSH commands are present. No GitHub-hosted run, registry publication, remote schedule, or AWS deployment was performed. |

The optional pairing model, extra tournament providers, and Pareto analysis were outside this delivery. In live mode, only reviewed set aliases are eligible for automatic joins, and the project ships with no live gameplay equivalence groups. [EC2 deployment and rollback](docs/deployment.md)

## Reproduce the live audit

Use a separate live database and a private environment. PRICE_PROVIDER=none runs tournament analytics with price collection disabled. Set PRICE_PROVIDER=tcgdex when private collection is permitted. Run the commands from a container or the local project virtual environment after migrations.

~~~sh
tcg preflight --mode live
tcg refresh --full --days 30 --max-tournaments 1 --max-pages 1 --max-price-calls 20
tcg quality --format STANDARD
tcg resolve export-unmatched --output exports/unmatched.csv
tcg export unpriced --output exports/unpriced.csv
~~~

Use tcg ingest catalog and tcg ingest prices to retry missed stages without fetching the tournament again. The samples and price coverage change with source availability and request budgets.

## Résumé claim audit

| Capability | Status | Evidence |
| --- | --- | --- |
| External tournament, decklist, metadata, and price REST integration | Verified | Live Limitless listing, details, standings and TCGdex English catalog and USD price responses populated a private local database. [Provider adapters](app/providers) |
| Paginated, rate-limited, resumable ingestion with PostgreSQL deduplication and joins | Verified | Live API requests, persistent job recovery, normalized migrations, corrected deck replacement, quota rollback, two idempotent refreshes, and persistence after restart. [Pipeline](app/ingest.py) · [Integration tests](tests/test_postgres.py) |
| Typed FastAPI analytics for usage, performance, price observations, and value | Verified | Typed API, guarded cohort and cost calculations, fixture arithmetic, live snapshot retrieval, CSV, and browser checks. [Routes](app/main.py) · [Analytics](app/analytics.py) |
| Docker, pytest, CI, scheduled refresh, and AWS path | Partially verified | Docker and local tests passed. Workflow syntax and host scripts validated. GitHub execution and AWS deployment require configured infrastructure. [Workflows](.github/workflows) · [Deployment](docs/deployment.md) |

Suggested résumé bullets supported by the checks above.

- Integrated Limitless Play and TCGdex REST APIs to ingest tournament standings, decklists, card metadata, and timestamped USD price observations.
- Built a resumable Python ETL pipeline with PostgreSQL constraint-backed deduplication, transactional deck corrections, and data-quality reports.
- Implemented typed FastAPI endpoints and a browser dashboard for cohort-based card usage, match-record associations, value rankings, and observed price snapshots.
- Containerized the application with Docker Compose and verified the pipeline and API using pytest and PostgreSQL. Authored GitHub Actions workflows and an EC2 operations runbook.
