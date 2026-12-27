# Cloud database and read-only web service

One PostgreSQL database holds the tournament results, card catalog and price observations. The scheduled collector is the only application writer. FastAPI reads stored data with a dedicated login. A visitor never causes a provider request or a database write. An unavailable day stays blank in the price series.

The [Render Blueprint](../render.yaml) creates only a web service. It uses the existing Docker image definition, port 8000 and the database-backed readiness probe. It does not create a database or run migrations. [Render's free service](https://render.com/docs/free) can sleep when idle. Expect a slower first request. Check database storage and compute usage before enabling unattended runs. Frequent health checks while the service is awake can keep compute active.

## Copy an existing local database

Use a dedicated, empty Neon PostgreSQL database and a direct endpoint. The refresh lock depends on a persistent database session. Keep the owner login for migration and recovery. See [Neon connection security](https://neon.com/docs/connect/connect-securely) and [Neon import instructions](https://neon.com/docs/import/migrate-from-postgres).

Pause local refreshes. Check the private Compose project name and make a private backup from PowerShell. Writing the archive inside PostgreSQL first avoids binary corruption from PowerShell redirection.

~~~powershell
$archive = "tcg-" + [guid]::NewGuid().ToString("N") + ".dump"
New-Item -ItemType Directory -Force backups | Out-Null
docker compose --env-file .env.private -p tcg-private exec -T db sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner --no-acl -f "/tmp/$1"' sh $archive
if ($LASTEXITCODE) { throw "Backup failed" }
docker compose --env-file .env.private -p tcg-private cp "db:/tmp/$archive" "backups/$archive"
if ($LASTEXITCODE) { throw "Backup copy failed" }
docker compose --env-file .env.private -p tcg-private exec -T db rm -- "/tmp/$archive"
~~~

Keep archives outside source control and encrypt stored copies. Use PostgreSQL 17+ client tools for system trust roots. Supply the target host, database and owner via PGHOST, PGDATABASE and PGUSER. Use an interactive password prompt or a private libpq password file. Confirm that the destination is the new empty database before restoring.

~~~powershell
$env:PGSSLMODE = "verify-full"
$env:PGSSLROOTCERT = "system"
psql -X -v ON_ERROR_STOP=1 -c "SELECT current_database(), current_user, to_regclass('public.dataset')"
pg_restore --list "backups/$archive" | Select-Object -First 15
~~~

If the target already has application tables, stop and use a fresh database. Restore a trusted archive as owner. Supply the target owner URL to Alembic through DATABASE_URL in a private shell environment. The SQLAlchemy URL form is shown below. For a new installation without a local dataset, skip pg_restore and migrate the empty database before the first import.

~~~powershell
pg_restore --exit-on-error --single-transaction --no-acl --no-owner --dbname=$env:PGDATABASE "backups/$archive"
if ($LASTEXITCODE) { throw "Restore failed" }
.venv/Scripts/alembic.exe upgrade head
~~~

Compare the following results in both databases after migration. For an imported dataset expect live mode and matching counts and timestamps. For a fresh installation check again after the initial collection. Readiness verifies schema compatibility but does not guarantee that data has arrived.

~~~sql
SELECT version_num FROM alembic_version;
SELECT mode FROM dataset;
SELECT count(*) FROM tournaments;
SELECT count(*) FROM decks;
SELECT count(*) AS observations, min(observed_at), max(observed_at) FROM price_observations;
~~~

## Separate database roles

Run the following once in psql as the owning role after the initial migration. Generate different passwords in a password manager and enter them at the prompts. Keep the database dedicated to this project. [Neon role management](https://neon.com/docs/manage/roles) describes the elevated privileges of default console roles.

~~~sql
CREATE ROLE tcg_reader LOGIN;
CREATE ROLE tcg_collector LOGIN;
\password tcg_reader
\password tcg_collector
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO tcg_reader, tcg_collector;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tcg_reader, tcg_collector;
ALTER ROLE tcg_reader SET default_transaction_read_only = on;
GRANT INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO tcg_collector;
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM tcg_collector;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO tcg_collector;
~~~

Repeat the grants for new tables or sequences after each schema change. Verify as the reader that SELECT on price_observations is allowed and INSERT is denied.

~~~sql
SELECT current_user, has_table_privilege('price_observations','SELECT') AS can_read,
       has_table_privilege('price_observations','INSERT') AS can_write;
~~~

Use this URL format in secret stores. URL-encode special characters in the user and password. Keep all URLs out of Git, Pages, logs and public configuration.

~~~text
postgresql+psycopg://USER:PASSWORD@DIRECT_HOST/DATABASE?sslmode=verify-full&sslrootcert=system
~~~

## Publish and validate

1. In Render, create a [Blueprint](https://render.com/docs/blueprint-spec) from this repository. Enter the reader URL for READ_DATABASE_URL. Leave all owner, collector and provider credentials off the web service.
2. Enter true for ENABLE_PUBLIC_LIVE_DATA only when the intended data can be published. Choose tcgdex for PRICE_PROVIDER when cached market observations may be shown, or none to disable prices. The web service never submits refresh jobs. The allowed Pages origin is https://chrisvu1007.github.io without a trailing slash or project path.
3. Open /health/ready, /api/v1/quality and /api/v1/collection/cards on the deployed service. Use a returned identity in /api/v1/cards/ID/prices. Check dates against the database. The quote write endpoint should return 404. Test artwork and history in the browser before switching public traffic.
4. Store the collector URL as DATABASE_URL in the cloud-refresh GitHub environment. Run one controlled refresh and verify its counts and latest observation. Enable only one scheduler. Keep the old local database and previous public snapshot until the cutover is verified.

## Switch GitHub Pages to the hosted API

After the readiness checks, run `python scripts/build_pages.py --api-origin https://YOUR-SERVICE.onrender.com --out exports/cloud-tcg` using the actual lowercase origin. Serve this build at /tcg/ on the portfolio site. Keep the portfolio ranking snapshot.js file until the portfolio itself switches to API data. The full client reads tournament data and price history from the same database, including after a page reload. Set TCG_API_ORIGIN to the same Render origin and verify with `node scripts/check_pages.mjs --live` and restore the previous Pages commit if the checks fail. See [scheduled refresh](cloud-refresh.md) for the collector settings.

## Backups and recovery

Before each release and at regular intervals, use the same secure libpq settings to back up the cloud database as owner. Choose a fresh filename with pg_dump -Fc --no-owner --no-acl -f FILE. Store the archive privately, away from the database account. Verify recovery by restoring into a separate empty database, checking counts and inspecting a known card's history. For rollback, pause collection and point the reader and collector secrets at the verified restore with their respective roles. Retain the failed database for investigation. Test the prior release against its matching schema before resuming jobs.
