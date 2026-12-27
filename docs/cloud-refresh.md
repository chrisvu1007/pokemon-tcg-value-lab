# Scheduled cloud refresh

The [refresh workflow](../.github/workflows/refresh.yml) writes to the persistent PostgreSQL database that the [cloud API](cloud.md) reads. GitHub-hosted runners retain no local database. The static Pages snapshot stays unchanged until published separately.

## Enable one writer

1. Finish the migration and verify a backup. Disable other schedulers targeting this database. Leave the repository variable `ENABLE_REMOTE_REFRESH` unset or false. Enabling both SSH and cloud refresh blocks both writers.
2. Create the GitHub Actions environment `cloud-refresh` and restrict it to the protected `main` branch. Add its secret `DATABASE_URL` using the direct writer endpoint with `postgresql+psycopg://` and query parameters `sslmode=verify-full&sslrootcert=system`. Use a role with table read/write and sequence access. Session-level advisory locks need a direct connection. An optional `LIMITLESS_API_KEY` belongs in this environment too.
3. After confirming [source permissions](sources.md), set repository Actions variables `ENABLE_PUBLIC_LIVE_DATA=true` and `ENABLE_CLOUD_REFRESH=true`. These are separate from the web service settings. The first run can leave prices disabled. Run **Refresh persistent database** on main and check the job summary. Manual dispatch performs a real bounded refresh.
4. To collect TCGdex USD observations, set `ENABLE_CLOUD_PRICES=true` once authorized. Optionally set `ENABLE_CLOUD_PRICE_BATCHES=true` for three more price-only runs per day. Both switches default to off. Confirm the API reads the same price provider.

| Scheduled time in UTC | Work | Per-run limits |
|---|---|---|
| 10:17 | Standard tournaments, catalog, mappings and optional pricing | Two listing pages, five event candidates, 50 catalog requests and up to 100 direct price requests |
| 04:17, 16:17, 22:17 | Optional price batches only | Up to 100 direct price requests each |

Start times can drift. Retries consume the same request allowance. Catalog responses can supply prices during the full refresh. The price queue uses `PRICE_COLLECT_DAILY=true` when enabled. At most 400 direct requests are scheduled daily with all batches enabled. A pool of 778 printings would need at least two days at that rate if each required one direct call. With just the full refresh it would need eight days, longer than the default seven-day quote freshness. Coverage depends on eligibility, provider cooldowns and successful responses. Manual runs add to these totals.

## Monitor and stop

Check Actions summaries and the API's `/api/v1/quality` endpoint. Each summary includes the stored run ID and remaining price count. A bounded run can report partial progress with a warning. Provider errors fail the job. Compare successful observation dates over multiple UTC days before relying on coverage. Never fill a missing day with the previous price.

To pause collection, set `ENABLE_CLOUD_REFRESH=false` and allow any active job to finish. Existing rows remain readable. Keep the SSH workflow disabled unless deliberately switching schedulers.
