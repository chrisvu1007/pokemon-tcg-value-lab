# Phase 1 implementation report

## Follow-up verification on December 25, 2026 Pacific

Two new PostgreSQL cases reproduced a blocked daily queue. With a two-event cap and two failed events at the front, a restart during cooldown reached zero healthy events. A restart the following day retried both failures first. The collector now skips cooldowns before counting attempts and prioritizes untried work within each queue, then retries in order of eligibility. Both cases imported the two healthy events before retrying the failures and completing the window. A third regression covers the reserved recent-event slot.

The daily wrapper had selected TCGdex pricing despite the documented tournament and catalog profile. It now forces pricing off and rejects a dry run that reports an enabled price provider. The isolated PowerShell simulation verified this guard, database rejection and single execution on partial status. The rebuilt private collector passed an offline daily dry run with two pages, five event attempts, up to two recent attempts and 50 catalog requests.

The full suite passed 76 tests with zero skips against isolated PostgreSQL 18 and mocked providers. Ruff lint and formatting passed. No live refresh was triggered. Verify unattended operation through the [collection history and scheduler checks](local-refresh.md) across two UTC collection days and a restart.

## Original verification

Verified locally on December 25, 2026 against the checkout based on 2ed1c2f. Changes are uncommitted. All tournament, catalog and market responses used for testing were synthetic. No live preflight, provider collection, remote job, hosting, account registration, publication or paid service was used.

This report records the initial Phase 1 verification. Subsequent private runs are documented separately in ignored local reports. For newer browser checks, benchmarks and the current test count, see the [portfolio implementation report](portfolio.md).

## Reproduction and results

The baseline suite passed 37 tests against a separate PostgreSQL cluster. Added the two handoff regressions plus an exact-limit control before changing application behavior. The first run failed two and passed one.

| Scenario | Original behavior | Verified behavior |
| --- | --- | --- |
| 25 stable printings, 20 calls per day | Only 20 distinct printings in the first 25 calls over two days | First day partial with 5 remaining. Second day attempted those 5 and completed. Same-day rerun made no calls. 25 unique observations persisted |
| 25 eligible events, cap 20 | Returned success after 20 | First window partial, 5 pending, no completed cutoff. After restart all 25 original IDs processed once. Newer event handled in the next window |
| Exactly 20 events on a short page | Succeeded | Still succeeded. A full page without evidence of exhaustion remains partial |
| Conflicting shell and file pricing | Compose resolved live mode with fixture pricing | Offline dry run resolved live and tcgdex together. The wrapper cleared conflicting shell overrides and selected fixture and fixture |
| Missing quote and provider faults | No sustained rotation test | Bounded retries, call accounting, cooldown across restarts for 429 and 503, and same-day catalog reuse verified |
| Interruption | No durable window or catalog price handoff | Committed event skipped on restart, catalog price survived interruption before pricing, completed cutoff survived a later error |
| Status | Dashboard could label an unrelated attempt as the refresh | Separate attempt, window, pricing and successful refresh records. CLI and API agreed on pending work. Stale run ID, date and minimum count assertions rejected |

## Design and changed files

- **Event recovery** uses app/discovery.py, app/providers/limitless.py, app/live.py and app/ingest.py. Page progress and discovered IDs share a transaction. Event rows and their completion marker share another. Discovery exhaustion and zero pending IDs are both necessary to advance the cutoff. Separate window state survives a later stage failure.
- **Price recovery** uses app/pricing.py, app/live.py, app/providers/http.py and app/ingest.py. Stored observations supply quote freshness. Per-printing attempts supply retry eligibility independent of popularity. Catalog outcomes commit with metadata. HTTP retry and provider cooldown handling apply across stages. Existing storage uniqueness constraints still deduplicate snapshots.
- **Database** changes are in app/models.py, app/db.py and migrations/versions/20261225_0002_recovery.py. Three new tables preserve event windows, work and price attempts. Downgrade drops those tables only. Legacy completed runs remain visible as historical attempts. The first new window distrusts old cutoffs that may have been truncated.
- **Status** changes are in app/analytics.py, app/schemas.py, app/cli.py, app/static/app.js and app/static/index.html. The existing FastAPI quality route uses the extended schema and query. Existing endpoints, fixture clock, score, deck validation, identity resolution and price history remain intact.
- **Operations** changes are in compose.yaml, .github/workflows/refresh.yml and scripts/refresh-local.ps1. The Compose image name follows the project to avoid replacing the default project's local image during tests. Automation remains opt-in. GitHub's disabled path writes an explicit no-data-movement summary.
- **Verification and guidance** are in tests/test_live.py, scripts/check_dashboard.mjs, README.md, docs/architecture.md, docs/local-refresh.md and this report. The historical implementation report and supplied handoff were left intact.

[Queue ordering, capacity formulas and complexity](architecture.md#phase-1-recovery-and-capacity) and [operator instructions](local-refresh.md) contain the details for review.

## Test evidence

| Check | Result |
| --- | --- |
| Fresh Python 3.12.14 environment and development lockfile | Installed. pip check passed |
| Ruff check and format check | Passed, 45 files checked in the final tree |
| pytest -m "not postgres" | 19 passed, 36 deselected |
| pytest -m postgres | 36 passed, 19 deselected. Real PostgreSQL 18 on loopback using a new temporary cluster and disposable schema |
| Total | 55 passed, zero skipped. 18 new PostgreSQL cases including parameterized examples |
| Alembic | Two downgrade and upgrade cycles with data present. Compose alembic check found no model drift |
| Docker Engine 29.3.1 and Compose v5.1.1 | Config, build, migrations, fixture seed and readiness passed. PostgreSQL 16 project tcg-audit-261225 used port 18164 |
| Smoke and dashboard | All 8 HTTP checks returned 200. Node checked actual summary rendering against the fixture API and simulated partial, failed and unrelated attempts. Visual browser inspection was blocked by browser sandbox startup |
| PowerShell | Dry run and manual refresh exited 0. Held file lock rejected another invocation with exit 1. Existing database advisory-lock regression passed |
| Backup and restore | Restored a new fixture dump into tcg_restored_phase1_261225 with schema 20261225_0002, 24 decks and 20 observations |
| Cleanup | Stopped the temporary PostgreSQL clusters. Only the audit Compose project was brought down. Its volume and ignored backup remain. Docker Desktop remains running with the pre-existing local project |

The following abbreviated status was verified for manual fixture run 4 against the API and PostgreSQL. Subsequent rebuilding produced seed run 5, also verified. Synthetic observation time differs from the actual ingestion time.

~~~json
{
  "database": "tcg_audit",
  "data_mode": "fixture",
  "start": "2025-02-01",
  "end": "2025-03-01",
  "last_run": {"id": 4, "operation": "refresh", "status": "succeeded",
               "finished_at": "2026-12-25T21:56:10.635500Z"},
  "last_completed_window": null,
  "pending_window": null,
  "cohort": {
    "valid_decks": 12,
    "matched_refs": 17, "distinct_refs": 19,
    "mapped_copies": 718, "copies_total": 720,
    "priced_identities": 14, "mapped_identities": 16,
    "latest_price_observed_at": "2025-02-28T12:00:00Z"
  }
}
~~~

## Limitations and decisions

The old one-event live report remains historical. No improvement in live coverage, sustained scheduling, production latency or deployment is claimed. At one daily run with 20 one-printing requests, the optimistic seven-day maximum is 140 printings. A hypothetical 167-printing scope requires at least 24 daily calls. The previous report counted identities. Review actual printing counts, catalog reuse, quotas and missing quotes before changing caps.

Limitless pagination is offset based. The importer assumes newest-first order and relies on overlap, stable IDs and durable work. Arbitrary deletions and reorderings can still require full reconciliation. History and work rows grow over time. A restored backup is required to recover queue state lost during a schema downgrade. The browser layout, hosted workflow and unattended Windows catch-up remain unverified.

## Follow-up verification

All 60 tests passed with zero skips in the follow-up run against disposable PostgreSQL. This includes the original 55 cases and five additional checks. Ruff and Git whitespace checks also passed. The earlier Compose smoke test results cover the Phase 1 build. The follow-up used native Python and PostgreSQL.

The two additional findings from the initial review have now been addressed locally.

- The tournament and deck detail endpoints previously counted two tournaments when another event shared the requested UTC day. Both endpoints now restrict their event and denominator queries by tournament ID. The full list remains unchanged.
- A re-import containing only quarantined participants previously reported success while mixing new event metadata with old entries. The importer now preserves the entire last good version, reports AllStandingsQuarantined, and leaves the event pending. The recovery test reads the saved retry deadline, verifies early deferral and accepts the corrected revision after that deadline. Persistent upstream problems can therefore delay completion for that format.
- The optional tcg status --check-days flag now checks 1 to 366 completed UTC days. A synthetic restart test recorded successful refreshes on December 1 and 3 and detected December 2 as missing. A separate test confirms that provider snapshots on two distinct days cannot make standalone price jobs count as successful pipeline refreshes. Neither check establishes that a real scheduled task ran.

The follow-up changed app/analytics.py, app/main.py, app/storage.py, app/cli.py, tests/test_api.py, tests/test_live.py and the operator documentation. No schema change was needed. The daily check performs two bounded date queries at most. For D days, comparing the requested dates with the set of observed refresh days takes O(D) expected time and space in Python. PostgreSQL work depends on the number of stored runs and observations and their query plans.

For private collection, review provider permissions, select a persistent host and back up existing data before migration. The ignored .env.private profile is ready for offline configuration checks with pricing disabled. Do not run a live refresh until approved. Select one scheduler only after a manual check. Verify two distinct UTC collection days and a restart before relying on it.
