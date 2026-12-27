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

Live runs record request, retry, skip, error and successful write counts. Completed jobs store prior success and failed jobs store a retry time. A later eligible run resumes pending events in the saved window. Pricing uses its own per-printing attempt state. A normal crash leaves completed event transactions intact. The next run marks older active runs interrupted and can retry their unfinished jobs.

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

## Phase 1 recovery and capacity

The live discovery stage stores a window per format with UTC bounds, minimum players, next page, prior listing IDs and an exhaustion flag. An unfinished window wins over a new invocation. The first post-upgrade window uses the configured lookback because old successful runs may have stopped at their cap. Later windows overlap the latest completed cutoff, normally by seven days. A longer outage extends the lookback to cover the gap. Caps still bound each invocation.

Each page commits its cursor and work rows together. The composite primary key (window, source ID) absorbs duplicate listings, including a page shifted by a new arrival. When the page budget exceeds one, resume rereads the previous page and restarts the scan if its IDs no longer overlap. A single-page budget continues forward. A short page or a page entirely older than the lower bound confirms exhaustion under newest-first ordering. Repeated full pages and full pages at the limit stay incomplete. The remaining count includes discovered pending items only. With incomplete discovery there can be more. Arbitrary provider deletions or reordering cannot be ruled out with offset pagination. Subsequent overlap and an explicit full reconciliation mitigate that risk.

An event and its done flag commit in the same transaction. A crash can replay network work before the transaction commits. Committed events survive. Once discovery is exhausted and pending count reaches zero, completion is durable independently of subsequent catalog, mapping and price stages. API readers see one repeatable-read snapshot. Work state grows with the number of distinct IDs per window and is retained for audit. A production retention policy remains future work.

### Detail scopes and failed revisions

An event or deck detail query binds the tournament ID in the initial events CTE before calculating totals. Other tournaments on the same UTC day cannot inflate the player, quarantine or deck denominators. General listing queries pass a null event ID to retain the date-range cohort.

If every standing in a replacement is quarantined, the importer checks for previously accepted entries with an indexed existence query. An existing event keeps its last consistent metadata and standings. The rejection leaves its work item pending. A first import with no prior entries can still record the quarantine total.

### Pricing

Demand includes all mapped printings observed in eligible decks for the selected format across stored events. It can differ from identity counts or the dashboard date range. The direct queue derives the latest ordinary quote per variant from stored observations. The earlier of the source and observation timestamps controls freshness. Fresh printings wait until the last day before expiry. Never-attempted printings are ordered by earliest tournament use. Once an attempted printing has waited a full freshness interval it competes with new arrivals by age, even at a one-call budget. Otherwise stale or missing work precedes soon-expiring work. Popularity and stable printing ID break ties.

An unpriced response schedules another attempt after one, two, then four days, capped at four. A failed printing waits five minutes, subject to any longer provider cooldown. The provider client counts each HTTP attempt, including retries. A catalog quote or confirmed miss is saved with the catalog transaction during a TCGdex refresh. Same-day retries can reuse that work even after interruption. Missing values never become prices. Ordinary quotes with stale or unknown source time may still be stored for history. The ranking query separately enforces legality, rarity, support and eligibility.

The following counters are scoped to one price stage.

| Counter | Meaning |
| --- | --- |
| price_printings, price_callable, price_missing_crosswalk | Total observed printings, provider-addressable printings, and missing reviewed IDs |
| price_due, price_attempted, price_catalog_reused | Selected printing workload including catalog results, attempted printings and reused subset |
| price_newly_priced, price_missing, price_failed | Printing outcomes with a usable ordinary quote, without one, or with a failed lookup |
| price_remaining | Due work left unattempted plus failed attempts |
| price_deferred, price_failed_deferred | Retry timers outside current due work and the subset due to failures |
| price_requests, price_retries | Direct HTTP attempts and the retry subset. The overall requests counter also includes catalog and listing calls |
| inserted_prices | Newly inserted observation rows across variants and history |
| price_min_daily_calls, price_capacity_shortfall | Ideal daily calls rounded up and excess printings over one freshness interval |

For P callable printings, batch size B and freshness D days, the optimistic minimum for one run per day is ceil(P / (B times D)). At 20 direct calls per day, seven days cover at most 140 one-call printings. If 167 printings require refresh, that is a deficit of 27 and an ideal minimum of 24 per day. The old report counted 167 identities. It does not establish present printing demand. Capacity excludes retries, missed days, early renewals, provider quotas beyond the daily cap and catalog reuse. Inspect actual counters before considering any budget change. No caps were raised.

### Complexity and tradeoffs

For N listed items, processing each page is linear in its size plus indexed database writes, typically O(N log W) for W distinct queued IDs. Pending work can require O(W log W) sorting and O(W) application memory per resume. Event writes additionally scale with the number of entries and changed deck lines. The queue sorts P printings in O(P log P) time and O(P) memory. SQL aggregates deck items and may sort H historical observations in O(H log H) time to select the latest per series. PostgreSQL can choose different plans depending on data and indexes. These are algorithmic estimates. The audit used small synthetic datasets and did not measure production throughput.
