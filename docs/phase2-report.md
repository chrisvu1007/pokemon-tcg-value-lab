# Phase 2 engineering report

[Live application](https://chrisvu1007.github.io/tcg/) · [Source and setup](../README.md) · [Operations guide](lightsail.md)

The public application now reads from PostgreSQL on AWS. A visitor can inspect tournament performance, open a card's price history and estimate the cost of completing a deck without triggering a market API request. The collector runs independently of the developer's computer.

## Production data

The following figures come from the Ohio database on December 28, 2026 UTC. These are point-in-time counts across all stored records. Explorer filters narrow the population to eligible decks in the selected format and date range.

| Measure | At migration | After cloud collection |
| --- | ---: | ---: |
| Tournaments | 42 | 48 |
| Deck records | 2,055 | 2,838 |
| Price observations | 2,704 | 2,812 |

The database holds **70,443 deck-item rows representing 164,580 card copies**. The price table covers 839 distinct printings, with 781 observed on two UTC dates. Different variants can produce multiple observations for the same printing. The chart leaves gaps when a comparable quote is unavailable. Exact 7-, 30- and 60-day changes require observations on the corresponding dates.

## Engineering decisions and evidence

### Recover incomplete work

Phase 1 saved discovery windows, event IDs and pricing attempts in PostgreSQL. In a [regression test](phase1-report.md), a 20-event limit originally closed a 25-event window too early. The corrected collector resumed the remaining five events after restart, processing all 25 once.

On AWS, a bounded batch initially appeared as a failed systemd service even though it stored 188 decks and 40 price observations. The host now inspects the terminal JSON. It accepts a partial result only for expected queued work with recorded attempts and no reported errors or deferred failures. PostgreSQL retains the partial status. The [host tests](../tests/test_lightsail_release.py) cover malformed output, stalled work and provider failures.

A follow-up run added 595 decks and 68 observations. It also exposed a second issue. The collector used the same error for exhausting its own catalog request allowance and a provider stop. The revised collector records a local limit as pending catalog work and leaves provider stops as errors. The scheduler requires recorded catalog progress before accepting that partial result.

### Keep the public API separate from collection

The [Compose deployment](../compose.lightsail.yaml) gives FastAPI a read-only PostgreSQL role. A separate Python collector holds write permissions. Caddy terminates HTTPS and routes public requests. The recommendation endpoint computes the cost of missing copies without saving the submitted collection. Owned quantities stay in browser storage.

The host schedules one tournament refresh and seven additional price batches per day. Each batch permits up to 100 direct price requests, including retries. Catalog reuse can supply quotes without another request. The cap can leave gaps as the catalog grows. The [public health check](../scripts/check_production.py) flags stale market and tournament data after 36 and 72 hours respectively. It measures overall freshness, so individual cards may still be stale.

### Release and recover

[CI on the deployed application revision](https://github.com/chrisvu1007/pokemon-tcg-value-lab/actions/runs/52249264606) passed 79 general Python tests and 67 PostgreSQL integration tests. The host checks main every 30 minutes and verifies a successful push workflow for the exact commit. Changes to build inputs, migrations or deployment configuration require operator review. The release process verifies a backup, switches the API image and checks readiness, database permissions, collector configuration and a usage query. Rollback and interrupted deployment recovery were tested with simulated failures.

The backup service reads the private object back and checks its SHA-256 digest. An isolated [recovery rehearsal](../deploy/lightsail/rehearse.py) restored a cloud archive with 2,055 decks, checked permissions and the API, and completed a second backup and restore. The host retains local archives for at least 14 days and verified remote archives for at least 30 days, with minimum counts of three and seven respectively.

### Measure query performance

Sharing the selected deck population across the usage summary and result page reduced SQL statements from five to four per request. In a [local synthetic benchmark](benchmarks.md#usage-endpoint-at-two-scales) with 10,000 decks and 129,164 item rows, p95 fell from 603.95 to 508.60 ms (15.8%). At 1,000 decks p95 increased 7.0%. The responses matched at both sizes. See [production measurements](phase2-performance.md) for separate network and browser timings.

## Operating limits

- The API and database share one Lightsail instance. Host failure requires recovery and can interrupt access.
- [Terraform definitions and validation](../infra/aws/README.md) are available. Existing resources still require state import before Terraform can manage them.
- The $20 monthly AWS budget tracks spending before credits. Email alerts require a recipient. The budget does not stop charges.
- The initial collection window remains in progress. The daily backup and full refresh services were started manually for acceptance testing. The first unattended runs of those two timers remain to be verified.
