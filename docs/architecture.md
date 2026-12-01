# Architecture

FastAPI reads PostgreSQL through synchronous SQLAlchemy. The dashboard uses same-origin JSON and displays upstream strings as text. Requests use read-only repeatable-read transactions so their result and denominator share a database snapshot. Parameterized SQL builds the cohort, aggregates identity quantities, selects one reference price per identity, and then joins the results.

## Ingestion lifecycle

1. The tournament stage fixes a UTC cutoff and checks bounded result pages for PTCG and the selected format. It verifies public visibility and completion, converts standings to participant-free records, and writes each event in its own transaction. Hashes scope source entry IDs to one event. An entry without a stable ID, or with an ambiguous duplicate ID, contributes to the event quarantine count.
2. The catalog stage prioritizes references by observed copy count. The reviewed set map determines which English set indexes may be loaded. Matching checks the full set's collector numbers before requesting corresponding card records. The normalized catalog and successful job checkpoints provide a 30-day cache by default.
3. The resolver applies exact IDs, reviewed set aliases, category and name checks, and curated reprint equivalence. A re-run reads the mapping files and cached catalog. A normalization collision remains unresolved. Name-only references stay unresolved with the available catalog. The project uses a separately verified Basic Energy spelling rule for exact printings.
4. The price stage revisits the most relevant mapped printings within its request cap. A TCGdex refresh can reuse normalized price fields from card details already fetched in the same run. A snapshot preserves its actual first retrieval timestamp per UTC series and day. Imported JustTCG history preserves provider timestamps where authorized. Both paths write without replacing prior observations.
5. The quality response reads the latest refresh status, current cohort, mapping coverage, price eligibility, and unresolved records. CLI exports use pandas, with core aggregation kept in SQL.

## Consistency and failure handling

Each database is marked fixture or live on its first ingest. Startup and reads verify the Alembic revision and dataset marker. Per-database advisory locks serialize import stages across processes. Each event updates its entries by deterministic key. Changed lists replace their old items in the same transaction. Unchanged deck hashes avoid rewrites. A complete standings refresh can remove an entry deleted upstream.

Live runs record request, retry, skip, error and successful write counts. Completed jobs store prior success and failed jobs store a retry time. A later eligible run resumes by object key, with a seven-day overlap after the last successful tournament refresh. A normal crash leaves completed event transactions intact. The next run marks older active runs interrupted and can retry their unfinished jobs.

The synchronous client spaces requests, honors rate headers and Retry-After within the configured wait limit, and applies bounded jittered backoff on transient failures. Authentication failures, rate cooldowns, and repeated transient failures stop a client for that run. JustTCG reserves each actual request attempt across its UTC minute, day, and month in one PostgreSQL transaction.

The app persists parsed card, event, and price fields. Participant names, country, usernames, and raw provider payloads are omitted. In-memory provider responses are released with each run. Structured operator logs include sanitized error codes and stage elapsed time. Migrations run as a separate Compose job and the app image runs as an unprivileged user.

## Project layout

| Path | Responsibility |
| --- | --- |
| app/providers, app/live.py | Provider contracts, rate handling, and bounded live stages |
| app/fixtures.py | Invented source data and deterministic clock |
| app/ingest.py, app/storage.py | Run lifecycle, checkpoints, upserts, and transactions |
| app/resolver.py, config | Reviewed crosswalks and match decisions |
| app/models.py, migrations | Storage schema and revision history |
| app/analytics.py, app/schemas.py | Parameterized SQL and typed contracts |
| app/main.py, app/static | HTTP routes and browser dashboard |
| scripts, deploy, .github/workflows | Verification, backup, refresh, and release operations |

