# Pokémon TCG Value Lab

Explore which Pokémon TCG cards appear in tournament decks, how those decks performed, and which cards have high observed usage per dollar. The project combines Limitless Play community tournaments, the English TCGdex catalog, and optional USD market observations in PostgreSQL. FastAPI serves the queries, CSV exports, and a browser dashboard.

**[Open the public main menu](https://chrisvu1007.github.io/tcg/)** · [Portfolio](https://chrisvu1007.github.io/#value-lab)

[Tournament Explorer](https://chrisvu1007.github.io/tcg/explorer.html) reads live results from PostgreSQL. Select a card for artwork, usage and observed USD prices. [My Collection](https://chrisvu1007.github.io/tcg/collection.html) saves quantities in this browser and shows how many copies have exact-printing quotes. [Deck Finder](https://chrisvu1007.github.io/tcg/recommend.html) compares the cost of missing copies across eligible tournament lists.

![Tournament spotlight on the public site](docs/spotlight.png)

## Phase 2 · Live on AWS

[Engineering report](docs/phase2-report.md) | [CI results](https://github.com/chrisvu1007/pokemon-tcg-value-lab/actions/workflows/ci.yml) | [SQL benchmarks](docs/benchmarks.md)

**Production snapshot, December 28, 2026 UTC**

| Tournaments | Deck records | Deck-item rows | Price observations | Printings with prices |
| ---: | ---: | ---: | ---: | ---: |
| 48 | 2,838 | 70,443 | 2,812 | 839 |

Python jobs collect tournaments and prices independently of page visits. FastAPI reads stored results from PostgreSQL. GitHub Actions tests each push, and the Ohio host checks for approved builds every 30 minutes.

### Production architecture

```mermaid
flowchart LR
  L[Limitless tournaments] --> E[Scheduled Python collector]
  T[TCGdex catalog and prices] --> E
  E --> D[(PostgreSQL 16)]
  D --> A[Read-only FastAPI]
  A --> C[Caddy HTTPS]
  C --> P[GitHub Pages]
  D --> B[Private versioned backups]
```

The API and database share one AWS Lightsail server in Ohio. The server runs a daily tournament refresh, eight bounded pricing batches including the daily refresh, and a daily backup with checksum verification. One host keeps the base price low but means maintenance can interrupt the site.

The counts above include all stored deck records. The explorer applies format, date and deck validity filters. Observed price changes require comparable quotes exactly 7, 30 or 60 days apart. The graph preserves gaps. The collector can request up to 800 direct prices daily including retries, so individual series can have missing dates.

[Performance and mobile checks](docs/phase2-performance.md) · [Deployment and recovery](docs/lightsail.md) · [Terraform configuration and adoption](infra/aws/README.md) · [API readiness](https://3-13-41-40.sslip.io/health/ready)

[Daily service check](https://github.com/chrisvu1007/pokemon-tcg-value-lab/actions/workflows/live-check.yml) · [Portfolio walkthrough](docs/portfolio.md)

### Publish the live client

Run `python scripts/build_pages.py --api-origin https://3-13-41-40.sslip.io --out exports/aws-tcg` with a new output directory. Deploy its contents under `tcg/` in the portfolio repository. The default build without an API origin is reserved for fixture tests. The dated snapshot exporter remains available for offline analysis. Do not run other refresh schedulers against production.

## Find a tournament deck

From the main menu, open **My Collection** at `/collection` to search by card name or set and number, such as TWM 200. Add quantities, edit the counts, or remove an entry. The collection and its on/off switch are saved in local browser storage, separately for demo and private data. Reset clears search filters only. Recommendations send quantities to the current app as a JSON request body and do not store them in the market database.

Each candidate uses the collection independently. An owned copy covers one slot, with priority given to missing quotes and then to the most expensive interchangeable copies. Budget checks and value rankings use the remaining cost. The savings figure includes only known quotes. Placement mode retains its performance ordering. Hover prices, recorded history and downloaded lists still describe the original cards.

The collection recognizes reviewed equivalents and a local index of matching English printings. For an unlisted alternate artwork, select its listed equivalent after comparing the gameplay text. Pokémon with the same name can have different attacks or abilities. See [collection matching](docs/sources.md#collection-matching) for data sources and limitations.

Open `/recommend` in the running app. Value mode requires fresh USD prices for every copy you still need, including Energy. Reviewed legal equivalents can supply quotes. The submitted list stays intact for download. Pokémon selection checks inclusion by exact card name. No playstyle or strategic role is inferred.

The finder shows one matching 60-card list per deck family by default. Compare variants to see a representative for each build. Value mode selects the cheapest completely priced list per group, then highlights efficient cost and family placement combinations. Placement mode selects the list with the best average finish even without prices. A budget always requires complete prices. Reuse is measured separately against sibling variants and other families and does not change ranking.

Use `GET /api/v1/recommendations?family=Dragapult&mode=performance&split_variants=true&limit=20` to explore without quotes. The legacy `archetype` filter selects an exact source variant. Use `min_support` to adjust the minimum family size (10 live, 2 synthetic). Results show family, variant and composition placement averages separately. Family evidence drives ranking even when a variant has just one entry. Placement is (players minus placing) divided by (players minus one). A composition merges quantities by reviewed gameplay identity within a variant. The best observed finish supplies the example list.

**Rotation.** The optional Standard scenario (`rotation=true`) models losing H-mark cards. Basic Energy and cards with reviewed legal I, J or K equivalents are retained. Unknown marks are reported separately. Reprint coverage is incomplete. Prefer fewer exposed family core identities, then fewer additional variant core identities, then fewer weighted copies at each level. A likely core card appears in at least 80% of a group’s fully mapped placed entries, with at least two entries. Each exposed copy number contributes the fraction running at least that many copies. This proxy can include generic staples and miss strategically necessary cards.

**Private on-demand quotes.** Only for a local live installation with permission to collect private TCGdex quotes, set `ALLOW_DECK_QUOTES=true` in the private service environment and recreate the API. Leave `PRICE_PROVIDER=none` for the daily profile. In placement mode select **Refresh missing prices** on a list. Each click starts a bounded price run under the existing writer lock. It reuses stored quotes across lists, honors cooldowns and consumes at most `MAX_PRICE_CALLS` requests including retries. A partial result may require another click. Unavailable quotes stay unknown and use the existing retry schedule. The finder and explorer read cached TCGdex prices when opted in. Page reads never call providers. The write route is absent in fixture and production deployments and requires same-origin loopback browser requests. Keep this service private, with no external proxy or tunnel.

Preview the next private batch with `docker compose --env-file .env.private -p tcg-private run --rm --no-deps -T bootstrap python -m app.quote_shortlist --limit 10`. Add `--execute` to collect. This favors uncovered archetypes and lists with fewer missing identities. It shares one configured request cap among all selected lists. The batch is manual and independent of tournament collection.

[90-second demo and engineering walkthrough](docs/portfolio.md) | [1,000 and 10,000-deck benchmark](docs/benchmarks.md#usage-endpoint-at-two-scales) | [Recovery tests](docs/phase1-report.md)

## Run local test fixtures

Requires Docker with Compose v2.24 or later. Start from the project directory with the default environment or copy .env.example to .env for local overrides.

~~~sh
docker compose up --build --wait
~~~

Open the [main menu](http://127.0.0.1:8000), [tournament explorer](http://127.0.0.1:8000/explorer) or [API docs](http://127.0.0.1:8000/docs). Compose starts PostgreSQL 16, runs Alembic, and seeds the fixture database. The fixture mode uses 3 invented tournaments, 12 valid 60-card decks, and synthetic prices. Provider credentials are optional for the live adapters and unnecessary for the demo.

~~~sh
curl http://127.0.0.1:8000/health/ready
curl http://127.0.0.1:8000/api/v1/quality
curl "http://127.0.0.1:8000/api/v1/rankings/usage?price_provider=none&limit=5"
curl "http://127.0.0.1:8000/api/v1/rankings/value?limit=5"
docker compose run --rm --no-deps bootstrap tcg refresh
docker compose down
~~~

On Windows, use the same Docker commands in PowerShell and use curl.exe for curl. The named database volume persists across down and restart. The Make targets wrap these commands on systems with Make.

## Collection history

Use the Collection history tab to compare measured coverage at the end of each run. The opt-in [daily Windows profile](docs/local-refresh.md#daily-collection-on-windows) collects due TCGdex quotes. Collection timestamps and tournament dates answer different questions.

Hover, focus or tap a card name in a submitted list or a dashboard deck detail to preview artwork, usage, match results and USD prices. Escape dismisses the preview. The 60-day graph shows the last observation per UTC day for a single printing and variant. Gaps remain blank. Synthetic cards have no real artwork.

## Verify refreshes locally

The [Windows runbook](docs/local-refresh.md) covers isolated fixture and private profiles, offline dry runs, the opt-in PowerShell wrapper, status verification, missed runs, backups and restore. The [Phase 1 report](docs/phase1-report.md) records the regression evidence. See [recovery and capacity](docs/architecture.md#phase-1-recovery-and-capacity) for queue ordering, costs and continuation semantics.

Start with fixture data. Use a separate project, environment file, port, database and volume for private collection. Set TCG_ENV_FILE to the same path used for Compose --env-file. Clear stale shell overrides. Blank PRICE_PROVIDER selects fixture for synthetic mode and none for live mode. The preflight command reaches providers and may inspect market data. Only use it after reviewing access permissions.

A capped run with work outstanding returns 2. A later invocation resumes the fixed window. Exit 0 means completed scope and exit 1 indicates failure. Compare the database and run ID with tcg status. Add --check-days 7 to identify completed UTC days without a successful refresh. The quality endpoint reports the latest attempt, last completed tournament window, pending work, latest pricing run and last successful refresh separately.

## Architecture

~~~mermaid
flowchart LR
    LT[Limitless Play] --> I[Bounded Python ingestion]
    CD[TCGdex English catalog] --> I
    JP[Optional JustTCG] --> I
    I --> R[ID resolution and validation]
    R --> P[(PostgreSQL)]
    P --> Q[SQL cohort and price queries]
    Q --> A[FastAPI]
    A --> D[Dashboard and CSV]
    S[Scheduled host refresh] --> I
~~~

The denominator includes every valid list in the selected cohort. Unresolved cards keep their original references and quantities. The value score divides observed usage percentage points by the larger of the reference price and the configured floor, which defaults to $0.10. Match win rate uses the included entries' aggregate wins and losses, with ties reported separately. Price history contains timestamped observations. A deck receives a complete replacement-cost estimate when all 60 copies are priced. [Methodology](docs/methodology.md) · [Data dictionary](docs/data_dictionary.md)

Limitless Play primarily represents online and community tournaments. Historical usage depends on the selected events and the availability of submitted lists. GitHub Pages shows a dated subset of the local results. [Source contracts and terms](docs/sources.md)

## API and exports

| Read endpoint | Result |
| --- | --- |
| /api/v1/tournaments and /tournaments/{id} | Events, standing counts, and decklist coverage |
| /api/v1/cards and /cards/{id} | Identity search, printings, and mapping provenance |
| /api/v1/cards/{id}/stats and /prices | Usage, match records, top-K placements, and observed price points |
| /api/v1/collection/history | Paginated UTC run history and stored coverage snapshots by format |
| /api/v1/rankings/usage and /rankings/usage.csv | Inclusion, support, copies, outcomes and CSV with or without prices |
| /api/v1/rankings/value and /rankings/value.csv | Scoped value rankings and paginated CSV |
| /api/v1/decks and /decks/{id} | Known subtotal, pricing coverage, and complete estimates |
| /api/v1/archetypes | Usage, entry performance, and median complete cost |
| /api/v1/quality | Denominators, unresolved examples, and refresh status |

Paths in the second half of a row share the /api/v1 prefix. List endpoints accept limit 1–100 and offset. Cohort dates use an inclusive start and exclusive end in UTC. Try /api/v1/cards?unpriced=true or /api/v1/rankings/value?format=STANDARD&min_support=2 for the fixture cohort.

With the project environment installed, the same CLI is available as python -m app.cli or tcg after an editable install.

~~~sh
tcg quality --format STANDARD
tcg resolve cards
tcg resolve export-unmatched --output exports/unmatched.csv
tcg export rankings --output exports/rankings.csv
tcg export unpriced --output exports/unpriced.csv
tcg refresh --dry-run
~~~

## Local development

Create a Python 3.12 virtual environment and activate it. On Windows, use py -3.12 -m venv .venv and .venv\Scripts\Activate.ps1. Configure DATABASE_URL for a local PostgreSQL database before running Alembic or the API directly. Configure TEST_DATABASE_URL for PostgreSQL tests. The test harness creates and removes its own temporary schema.

~~~sh
python -m pip install -r requirements-dev.lock
python -m pip install --no-build-isolation --no-deps -e .
python -m alembic upgrade head
tcg seed --mode fixture
python -m uvicorn app.main:app --host 127.0.0.1
python -m ruff check .
python -m ruff format --check .
python -m pytest
~~~

For PostgreSQL integration tests without a host database, start a disposable container. These PowerShell commands use a password scoped to the loopback test container. Run the readiness command until it reports accepting connections.

~~~powershell
docker run --rm -d --name tcg-test-db -p 127.0.0.1:55434:5432 -e POSTGRES_USER=tcg -e POSTGRES_PASSWORD=local_test_only -e POSTGRES_DB=tcg_test postgres:16-bookworm
docker exec tcg-test-db pg_isready -h 127.0.0.1 -U tcg -d tcg_test
$env:TEST_DATABASE_URL = 'postgresql+psycopg://tcg:local_test_only@127.0.0.1:55434/tcg_test'
python -m pytest
docker stop tcg-test-db
Remove-Item Env:TEST_DATABASE_URL
~~~

Default tests work offline. Docker pulls its pinned Python base and dependencies during the initial build. The dashboard and bundled Swagger UI run without a CDN. The app uses an advisory lock to prevent overlapping writers and PostgreSQL read-only transactions for HTTP queries. [Architecture and operations](docs/architecture.md) · [Local measurements](docs/benchmarks.md) · [EC2 deployment runbook](docs/deployment.md) · [Verification report](IMPLEMENTATION_REPORT.md)

The MIT license applies to project code. Swagger UI is bundled under Apache 2.0. Pokémon and the providers' materials retain their respective rights. [Project license](LICENSE) · [Swagger UI license](app/static/vendor/swagger-ui/LICENSE)

