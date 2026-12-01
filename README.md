# Pokémon TCG Value Lab

Explore which Pokémon TCG cards appear in tournament decks, how those decks performed, and which cards have high observed usage per dollar. The project combines Limitless Play community tournaments, the English TCGdex catalog, and optional USD market observations in PostgreSQL. FastAPI serves the queries, CSV exports, and a browser dashboard.

Explore the [interactive card value demo](https://chrisvu1007.github.io/#value-lab) in Christopher Vu's project portfolio. It uses the same synthetic tournament cohort as the local dashboard.

![Fixture dashboard showing card usage, reference prices, ranking scores, and cohort coverage](docs/demo.png)

## Start the synthetic demo

Requires Docker with Compose v2.24 or later. Start from the project directory with the default environment or copy .env.example to .env for local overrides.

~~~sh
docker compose up --build --wait
~~~

Open [the dashboard](http://127.0.0.1:8000) or [the API docs](http://127.0.0.1:8000/docs). Compose starts PostgreSQL 16, runs Alembic, and seeds the fixture database. The fixture mode uses 3 invented tournaments, 12 valid 60-card decks, and synthetic prices. Provider credentials are optional for the live adapters and unnecessary for the demo.

~~~sh
curl http://127.0.0.1:8000/health/ready
curl http://127.0.0.1:8000/api/v1/quality
curl "http://127.0.0.1:8000/api/v1/rankings/value?limit=5"
docker compose run --rm --no-deps bootstrap tcg refresh
docker compose down
~~~

On Windows, use the same Docker commands in PowerShell and use curl.exe for curl. The named database volume persists across down and restart. The Make targets wrap these commands on systems with Make.

## Start a private live dataset

Use its own Compose project and database. These PowerShell commands start live mode on port 8010 with price collection disabled. Set PRICE_PROVIDER to tcgdex for private TCGdex/TCGplayer observations where your use is permitted. Both keyless sources work without credentials. LIMITLESS_API_KEY is optional. JUSTTCG_API_KEY and reviewed identifiers are required for the optional JustTCG adapter.

~~~powershell
$env:DATA_MODE = 'live'
$env:PRICE_PROVIDER = 'none'
$env:POSTGRES_DB = 'tcg_live'
$env:APP_PORT = '8010'
docker compose -p tcg-live up --build --wait
docker compose -p tcg-live run --rm --no-deps bootstrap tcg preflight --mode live
docker compose -p tcg-live run --rm --no-deps bootstrap tcg refresh --full --days 30 --max-tournaments 1 --max-pages 1
~~~

In Bash, use export DATA_MODE=live PRICE_PROVIDER=none POSTGRES_DB=tcg_live APP_PORT=8010 before the same Docker commands. Open [the private live dashboard](http://127.0.0.1:8010). Raising the event and page caps is optional. A partial refresh returns status 2 and preserves completed stages. Use the quality endpoint and unresolved export to audit coverage. For separate dotenv files, set TCG_ENV_FILE to the same path passed to docker compose --env-file.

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

Limitless Play primarily represents online and community tournaments. Historical usage depends on the selected events and the availability of submitted lists. Public demos use the synthetic dataset by default. [Source contracts and terms](docs/sources.md)

## API and exports

| Read endpoint | Result |
| --- | --- |
| /api/v1/tournaments and /tournaments/{id} | Events, standing counts, and decklist coverage |
| /api/v1/cards and /cards/{id} | Identity search, printings, and mapping provenance |
| /api/v1/cards/{id}/stats and /prices | Usage, match records, top-K placements, and observed price points |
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

