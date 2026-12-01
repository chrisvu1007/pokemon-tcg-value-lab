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

