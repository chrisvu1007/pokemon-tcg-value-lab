# Local refresh and recovery

## Start safely

Use a dedicated PowerShell process in the repository root with Docker Desktop running Linux containers. Keep private credentials and database exports off Pages. Use one Compose project per dataset. The service env file and the file used for Compose interpolation must agree. Shell variables win over the selected file. In particular, a stale DATA_MODE or PRICE_PROVIDER can select the wrong dataset. Use a fresh process with no project overrides or the wrapper below. Never print a full Compose config or a database URL.

The following profiles are ignored by Git and Docker. The audit and private files were prepared locally for this checkout. On another machine create them using these settings. The private profile also needs a new local POSTGRES_PASSWORD made of URL-safe characters. Store it only in the ignored file. Never reuse a password from an existing cluster or change a running cluster's credentials by editing the file.

| Setting | Fixture audit | Private opt-in |
| --- | --- | --- |
| File | .env.audit | .env.private |
| Project | tcg-audit-261225 | tcg-private |
| POSTGRES_DB | tcg_audit | tcg_private |
| POSTGRES_USER | tcg | tcg |
| APP_PORT | 18164 | 18165 |
| DATA_MODE | fixture | live |
| PRICE_PROVIDER | fixture | none |
| APP_ENV | local | local |
| ENABLE_PUBLIC_LIVE_DATA | false | false |
| Volume | tcg-audit-261225_pgdata | tcg-private_pgdata |

For a new audit, use an unused project name and free port. Check docker compose ls -a and docker volume ls before starting. Keep unrelated projects running. The previous audit volume persists after down.

~~~powershell
$env:TCG_ENV_FILE = '.env.audit'
$project = 'tcg-audit-261225'
$dc = @('compose', '--env-file', $env:TCG_ENV_FILE, '-p', $project)
docker @dc config --quiet
docker @dc up --build --wait --wait-timeout 120
powershell.exe -NoProfile -File .\scripts\refresh-local.ps1 -Project $project -EnvFile .env.audit
powershell.exe -NoProfile -File .\scripts\refresh-local.ps1 -Project $project -EnvFile .env.audit -Execute
python scripts/smoke_test.py --url http://127.0.0.1:18164
node scripts/check_dashboard.mjs http://127.0.0.1:18164
~~~

Compare the run_id from the manual execution with the API and database. Use the actual ID from your execution in place of 4. A new seed after another Compose up can change the ID. Use --since with an offset-aware UTC timestamp from before the expected run to catch a stale success.

~~~powershell
Invoke-RestMethod http://127.0.0.1:18164/health/ready
$report = Invoke-RestMethod http://127.0.0.1:18164/api/v1/quality
$report.data.last_run
docker @dc run --rm --no-deps bootstrap tcg status --expect-db tcg_audit --expect-mode fixture --run-id 4 --start 2025-02-01 --end 2025-03-01 --min-decks 12 --min-priced 14
docker @dc down
~~~

Readiness checks schema and mode compatibility. Status checks the actual database name, stored mode, latest format-specific run ID and optionally attempt time and minimum cohort counts. Dates scope the cohort with an exclusive UTC end. Verify the event cutoff and newest eligible observation separately. An unchanged idempotent run may write no new price rows.

## Private opt-in only

First decide where the database will persist, review source permissions and back up any existing data. Do not point this setup at an existing database without reviewing its schema and backup. Start with pricing disabled. The prepared .env.private limits each invocation to one page, one tournament, ten catalog calls and five direct price calls. Catalog metadata responses can contain prices even with storage disabled.

~~~powershell
$env:TCG_ENV_FILE = '.env.private'
$project = 'tcg-private'
$dc = @('compose', '--env-file', $env:TCG_ENV_FILE, '-p', $project)
docker @dc config --quiet
docker @dc build bootstrap
powershell.exe -NoProfile -File .\scripts\refresh-local.ps1
~~~

The last command runs tcg refresh --dry-run. It requires a local image but makes no provider or database calls. Building an image may require dependency downloads. Check mode live, provider none and the intended caps. The preflight command contacts providers and is separate. Only after explicit opt-in, bring up the private stack with docker @dc up --build --wait and run the wrapper once with -Execute. Inspect /health/ready and /api/v1/quality on port 18165, and run tcg status with the private database name, live mode and actual run ID. Confirm the expected UTC range and counts. Never expose live data publicly. Enable tcgdex only after confirming permission, then repeat the offline check and recreate the affected services.

### Interpreting outcomes

- Exit 0 means the requested work finished. A confirmed missing quote counts as a completed attempt. Review coverage even after success.
- Exit 2 means partial work. An intentional sample can leave a pending window. A repeat invocation resumes it with fresh per-run caps. The original window start, end, format and minimum size remain fixed, including when --full is supplied during a resume. Run --full again after completion to request a fresh full window. A completed window may end earlier than the current attempt after recovery.
- Exit 1 means failure, including incompatible datasets or a failed status assertion. Check the latest attempt and error codes. Avoid retry loops that multiply provider budgets. Docker itself can also return a startup error code.
- last_run includes unrelated commands. last_price_run retains the latest printing queue counters. last_completed_window and pending_window track live tournament progress. last_successful_refresh includes successful fixture seeds. The latest eligible price belongs to the selected cohort and as-of date. A green disabled GitHub job verifies no collection.

### Check for missed UTC days

Add `--check-days 7` to a status command to inspect the previous seven complete UTC days. The current day is excluded. Use a window that starts when the scheduler was expected to be active. For a private stack after opt-in, replace 42 with the expected run ID from the wrapper log.

~~~powershell
docker @dc run --rm --no-deps bootstrap tcg status --expect-db tcg_private --expect-mode live --run-id 42 --format STANDARD --check-days 7
~~~

The daily check accepts 1 to 366 days. It counts a day when a successful full pipeline refresh finished in that format and mode. A seed, partial refresh, resolve operation or standalone price run cannot satisfy this check. A day in `missing_refresh_days` means there was no successful refresh that day. Inspect the run logs to distinguish a skipped invocation from a failed or partial attempt. A gap changes an otherwise successful exit to 2. Identity, time and coverage checks still fail with exit 1.

For live pricing, `snapshot_days` shows distinct observed days for the selected provider across the database. These snapshots are shared across formats. Imported history cannot fill a gap. Fresh prices may need no new requests, so a day without new snapshots does not fail the refresh check. With pricing disabled or synthetic fixtures, this field is null.

If `AllStandingsQuarantined` appears, every standing from a previously populated event was rejected. The importer preserves the prior event metadata and standings and keeps the window pending for a retry. Persistent failures can block completion for that format. Review provider schema changes and duplicate or missing participant IDs before retrying. Do not clear the outstanding work to manufacture a successful cutoff.

### Optional Task Scheduler configuration

Normal app startup does not register a task. For the opt-in daily profile see [Daily collection on Windows](#daily-collection-on-windows). The manual alternative below uses the selected environment defaults. Choose only one method. Leave remote refresh and systemd off when using Task Scheduler. In Create Task, use the local account with Docker access. Configure a daily trigger while the machine is awake, online and Docker Desktop is running. Set Program to powershell.exe, Start in to C:\2026v2\project_2 and Arguments to the following.

~~~text
-NoProfile -NonInteractive -File "C:\2026v2\project_2\scripts\refresh-local.ps1" -EnvFile .env.private -Project tcg-private -Execute
~~~

Enable **Run task as soon as possible after a scheduled start is missed** and **Do not start a new instance**. Avoid automatic task retries on exit 2. The wrapper checks Docker up to four times, waits 5, 10 and 15 seconds between checks, verifies database readiness and executes the CLI once. A per-project exclusive file handle and the database advisory lock reject overlap. The wrapper keeps at most 14 timestamped CLI output logs per project under .local/refresh. Check Task Scheduler history for startup failures. To stop further runs, disable the task, let the current transaction finish and check status. Confirm two UTC collection days and a restart before trusting automation. No price is invented for a missed day.

### Backup and rollback

Use Git Bash from the repository root, with a dedicated shell. Select the same file and project for both scripts. Set the two profile values to the database being backed up. The example uses the audit profile. Use fresh names on each restore.

~~~bash
export TCG_STACK=local COMPOSE_FILE=compose.yaml
export TCG_ENV_FILE=.env.audit COMPOSE_ENV_FILES=.env.audit COMPOSE_PROJECT_NAME=tcg-audit-261225
stamp=$(date -u +%Y%m%d%H%M%S)
bash scripts/backup.sh "backups/audit-$stamp.dump"
bash scripts/restore.sh "backups/audit-$stamp.dump" "tcg_restored_$stamp"
docker compose exec -T db psql -U tcg -d "tcg_restored_$stamp" -c 'SELECT count(*) FROM price_observations'
~~~

Compare revision, mode, latest successful run and row counts with the source. The restore creates a new database and fails if it already exists. Keep dumps private. Stop writers before changing schema. Upgrade with docker @dc run --rm --no-deps migrate alembic upgrade head. Rollback to the previous code requires the matching schema. Test alembic downgrade 20261129_0001 on a restored copy using the new migration code first. Downgrade discards window, work and attempt state, so preserve the backup. It leaves original tables and observations in place. Switch the application and database together only after validating the copy. Never use down --volumes on persistent data.

## Daily collection on Windows

The opt-in daily profile uses a Windows Task Scheduler task called **TCG Value Lab - Private daily collection**. The trigger follows 6 PM on the Windows local Pacific clock. Daylight saving transitions follow the system zone. The task runs under the signed-in user with limited privileges, without storing a password. It ignores overlapping invocations, permits a missed start to run later and has a 45-minute timeout. It does not wake the machine or start Docker. Leave Docker Desktop and the private database running and stay signed in. A missed trigger and a failed Docker check are different. The latter leaves a wrapper log and waits for the next daily run.

The daily action calls scripts/refresh-local.ps1 with -Daily -Execute. The manual wrapper retains its separate profile defaults. Each daily invocation checks Standard, private live mode, two listing pages, five event candidates, 50 catalog requests and up to 900 TCGdex price requests including retries. This allows a full cohort of up to 900 printings to come due together. The daily profile sets PRICE_COLLECT_DAILY=true. Each eligible printing can be sampled once per UTC day even while its previous quote remains valid. The seven-day freshness rule still governs deck costs. Provider timestamps, failures and cooldowns can change this cadence. The wrapper verifies the CLI dry run and private database identity before execution. Limitless has a separate request budget.

When the saved window is at least six hours behind, the daily profile reserves up to two of five event attempts for new candidates on the latest listing page. It checks event age and excludes stored IDs before sampling. Unused capacity goes to the backlog. Every imported event must pass the normal provider and deck checks. Recent candidates do not move the historical cutoff. A later regular window may recheck them. A sampled daily import is incomplete by design when incoming volume exceeds capacity. Shifts in provider offsets can further delay backfill. No claim of a complete daily census is appropriate.

### Verify or manage the schedule

Use Windows PowerShell from the checkout. Registration is an explicit one-time action on a new machine after a successful private manual run and owner opt-in. The registration script alone performs an offline dry run. Add -Register only when setting up a new task. It refuses to replace a matching task.

~~~powershell
powershell.exe -NoProfile -NonInteractive -File .\scripts\register-daily.ps1
$name = 'TCG Value Lab - Private daily collection'
Get-ScheduledTask -TaskName $name | Select-Object TaskName, State
Get-ScheduledTaskInfo -TaskName $name | Select-Object LastRunTime, NextRunTime, LastTaskResult
Invoke-RestMethod 'http://127.0.0.1:18165/api/v1/collection/history?format=STANDARD&limit=10' | Select-Object -ExpandProperty data
~~~

To pause or resume, run Disable-ScheduledTask or Enable-ScheduledTask with -TaskName $name. To remove the schedule permanently, use Unregister-ScheduledTask -TaskName $name and confirm in PowerShell. These operations leave the database and backups intact. Never enable a second scheduler for the same database.

### Read the collection history

Open Collection history in the dashboard. The table uses the selected format across all retained events. Dates on the tournament tab are event dates. The history tab uses the actual UTC time each run finished. Its snapshot is recorded with the final run status under the existing writer lock. Early runs, interruptions, failures and price-only operations can have no snapshot. Prior measurements are never reconstructed from current mappings. The snapshot captures aggregate counts, so it cannot recreate an individual historical deck revision or missing price.

A partial run can add real data. An individual catalog or resolve operation can succeed while tournament work remains. Use the pending-window indicator alongside the last successful refresh. Use the CLI --check-days option to find days without a completed refresh, and inspect the history and .local/refresh logs to distinguish partial activity from a missed invocation. Verify at least two real UTC collection days and a restart before claiming sustained operation.

For N retained deck items the snapshot scans the eligible rows and groups by deck and reference. Hash aggregation typically takes O(N) work. Distinct sorting may take O(N log N). Each finished collection stores a fixed set of integer counts on its existing run, without duplicating the underlying deck rows.

## Rehearse a daily week without collecting live data

Use Windows PowerShell in the checkout. The first command tests the saved daily CLI settings with no provider calls. The second uses a disposable copy of the wrapper with a simulated Docker command and a dummy environment file. It checks that shell overrides are cleared, partial exit 2 is logged once and a wrong database is rejected before collection. Neither starts the scheduled task.

~~~powershell
powershell.exe -NoProfile -NonInteractive -File .\scripts\refresh-local.ps1 -Daily
powershell.exe -NoProfile -NonInteractive -File .\scripts\check-daily-wrapper.ps1
~~~

For the application simulation use the development test dependencies and TEST_DATABASE_URL pointing to a disposable local PostgreSQL test database. The existing PostgreSQL fixture migrates a random schema and removes it afterward. The test exercises the refresh CLI, persisted checkpoints, deck validation, catalog resolver and history API. Its clock and provider responses are synthetic. It opens a fresh connection pool after each CLI invocation.

~~~sh
python -m pytest -q tests/test_live.py -k "scheduled_week or daily_audit"
~~~

The simulated window starts with 123 pending events, 14 processed IDs and an open page cursor. The test creates no prior decks. Each productive run imports two recent and three queued events. Each has eight synthetic valid decks. The test simulates a 429 with a one-hour retry delay on day 3, then no invocation at all on day 4.

| Simulated day | New events | Catalog requests | Matched references | Pending | Cumulative new decks |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 5 | 50 | 49 / 60 | 120 | 40 |
| 2 | 5 | 12 | 60 / 60 | 117 | 80 |
| 3 | 0 | 0 | 60 / 60 | 117 | 80 |
| 4 | No invocation | 0 | No snapshot | 117 | 80 |
| 5 | 5 | 0 | 60 / 60 | 114 | 120 |
| 6 | 5 | 0 | 60 / 60 | 111 | 160 |
| 7 | 5 | 0 | 60 / 60 | 108 | 200 |

All six attempts were partial because work remained. No price attempts or observations were made. This is a deterministic regression scenario. Real provider availability, new tournament listings, which cards appear, and availability of valid lists will affect actual results. Only a real unattended run can verify Windows launch and Docker access under the scheduled user's session.

### Distinguish a missing run from an incomplete backfill

The status command with --check-days now reports two separate UTC measures for complete days. The current UTC day is excluded. Only refresh operations in the requested mode and format count.

- attempted_refresh_days and missing_attempt_days track starts. A start confirms that the job reached the database. A missing start can mean no trigger, Docker unavailability or an earlier failure. Check Windows history and wrapper logs.
- successful_refresh_days and missing_refresh_days track successful finishes. An attempt ending after midnight counts on its finish date. Missing completion still returns exit 2 for an otherwise successful latest operation. Check the pending event count and errors before retrying.

For a schedule that starts at 6 PM Pacific in December, the run starts at 02:00 UTC the following day. Use the collection history for today's run. Choose completed dates on or after activation when interpreting missed-day reports.
