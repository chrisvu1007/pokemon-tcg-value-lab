# Local measurements

Measurements were collected November 29, 2026 Pacific time. The native test path used Windows x64, Python 3.12.14, and a dedicated PostgreSQL 18.4 cluster. Docker Desktop 29.3.1 ran the PostgreSQL 16.16 Compose stack. The workload is the 12-deck synthetic cohort and represents demo scale.

| Check | Observed |
| --- | --- |
| Final Compose fixture seed | 1.110 seconds including transactions and run logging |
| Native initial fixture seed | 1.703 seconds including transactions and run logging |
| Two Docker fixture refreshes | 0.306 and 0.282 seconds in the app process |
| Eligible fixture inputs | 12 decks, 155 distinct deck-item rows, 720 copies |
| Stored fixture dataset | 3 events, 24 entry/deck records, 194 deck-item rows, 16 identities, 17 printings, 20 price observations |
| Ranked result | 13 unique identities with default filters |

The native SQL plan was measured with EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON). The top node was Sort with 13 actual rows, 460 shared hit blocks, and zero shared read blocks. PostgreSQL reported 2.114 ms planning and 3.206 ms execution. Client-side wall time for the explain call was 11.675 ms. Cache state, indexes, hardware, and cohort size affect repeat measurements.

Use the fixture database URL and run from the repository root.

~~~sh
python -m scripts.benchmark --plan-output .local/fixture-plan.json
~~~

The ranking plan selects one latest eligible observation per identity before joining the aggregated deck counts. Integration tests check that ranking rows equal distinct identity IDs, deck budget rows equal distinct deck IDs, and card support never exceeds the cohort size. [Acceptance report](../IMPLEMENTATION_REPORT.md)


## Usage endpoint at two scales

Local run on December 25, 2026 Pacific time. Python 3.12.14, PostgreSQL 18.4, Windows. The [benchmark source](../tests/benchmark_usage.py) uses the real FastAPI app through HTTPX ASGI transport and a disposable schema. The two paths differ in whether they use separate SQL queries for the page and summary or a single shared computation. The full response bodies matched at both sizes.

| Decks | Item rows | Path | Statements/request | p50 ms | p95 ms | Requests/s | Errors |
| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 12,914 | Separate | 5 | 48.79 | 55.06 | 79.69 | 0/40 |
| 1,000 | 12,914 | Shared | 4 | 47.20 | 58.92 | 77.89 | 0/40 |
| 10,000 | 129,164 | Separate | 5 | 516.77 | 603.95 | 7.56 | 0/40 |
| 10,000 | 129,164 | Shared | 4 | 465.77 | 508.60 | 8.55 | 0/40 |

The shared path removes one statement. The remaining four include the transaction setup, migration revision check, dataset check and analytics query. At 10,000 decks the measured p95 fell by 15.8%. At 1,000 decks it rose by 7.0%. These small samples give no guarantee of a speedup. This measures one usage endpoint. HTTP networking, browser rendering, other dashboard calls and cloud latency are outside the measurement.

Each case cycles through the same 12 synthetic decklists across 100-entry events in January 2025. The original February fixtures are excluded by date. Four workers warm up once each and then each send ten sequential requests with a 15-row page. Percentiles use nearest rank. A failed response or payload mismatch counts as an error. The separate path ran first. Repeated fixture identities limit cardinality. The synthetic records are for load testing only.

### Plan samples

PostgreSQL EXPLAIN ANALYZE with buffers ran separately after each size's timed workload. Hit counts are shared buffer accesses. Shared reads were zero for all six samples.

| Decks | Statement | Execution ms | Hits | Temporary blocks written |
| ---: | --- | ---: | ---: | ---: |
| 1,000 | Separate page | 24.061 | 101 | 0 |
| 1,000 | Separate summary | 19.535 | 141 | 0 |
| 1,000 | Shared | 51.802 | 142 | 0 |
| 10,000 | Separate page | 286.168 | 963 | 1,450 |
| 10,000 | Separate summary | 273.787 | 984 | 755 |
| 10,000 | Shared | 463.799 | 985 | 1,734 |

Temporary writes at 10,000 decks warrant investigation before tuning memory limits or adding a cache. Larger catalogs, longer price histories, cold caches, increased concurrency and network access will change results.

### Reproduction

Use a dedicated disposable PostgreSQL instance on loopback and install the development lockfile. Set TEST_DATABASE_URL in the current shell to its SQLAlchemy psycopg URL. The test creates a random test schema, migrates it, seeds fixtures, then drops only that schema. Use a test-only database. This benchmark is outside normal test discovery.

~~~sh
python -m pytest -q -s tests/benchmark_usage.py
~~~

The local JSON metrics and six plan files are written to .local/usage-benchmark/. The [demo guide](portfolio.md) explains the query design and interpretation.
