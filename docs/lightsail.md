# Single-host AWS deployment

The [Lightsail stack](../compose.lightsail.yaml) runs PostgreSQL 16, FastAPI and Caddy on one Ubuntu 24.04 instance in Ohio. The Pages client reads the HTTPS API. User collections stay in browser storage. The recommendation POST computes results from submitted quantities without writing them to PostgreSQL. The server and disk are a single point of failure. Keep a recoverable copy of the database outside the host.

## Rehearse locally

Use a trusted live archive from [the private database export procedure](cloud.md#copy-an-existing-local-database). Install Docker Compose 2.24 or newer and Python 3.12. Run this on a development machine with port 8000 free or a fixture service already on that port. The rehearsal chooses another available loopback port.

~~~sh
mkdir -p .local
python deploy/lightsail/rehearse.py backups/your-archive.dump
~~~

This builds the application image, imports into an isolated Compose project, verifies refusal of a second restore into the same database, applies migrations, checks grants, tests the API, runs an offline collector check and verifies a second backup by restoring and comparing counts. It removes only the temporary Compose project and its volumes. No public proxy or real provider collection is started. Run it away from the production host because the image tag is shared.

## First deployment

1. Use the [Ohio infrastructure](../infra/aws/) and wait for bootstrap to finish. Verify the SSH host identity before transferring the database. Restrict SSH to the operator IP, allow public TCP 80 and 443, and keep ports 5432 and 8000 private. Create a public DNS record for the attached static IP. Caddy needs a lowercase DNS hostname and reachable ports for certificate issuance.
2. Install a reviewed release under /opt/tcg. Keep it root-owned because systemd runs its scripts as root. Prefer a clean archive of a reviewed Git revision. Keep private files out of the build context. Transfer a fresh trusted pg_dump archive over SSH to a private path outside /opt/tcg and compare its SHA-256 digest with the source. Pause other collectors before making the final export.
3. Run these commands on the instance. Substitute the real hostname and absolute archive path. Initialization runs only once and refuses an existing configuration.

~~~sh
sudo cloud-init status --wait
sudo test -f /etc/tcg/bootstrap-ready
docker compose version
cd /opt/tcg
sudo bash deploy/lightsail/host.sh init api.example.com
sudo bash deploy/lightsail/host.sh restore /root/migration.dump tcg_live
sudoedit /etc/tcg/lightsail.env
~~~

Compare the reported schema revision, deck count, tournament count, price count and latest observation with the source. The host helper imports into a fresh database and never replaces an existing target. If a restore fails, inspect it and choose a different database name for the next attempt.

The root-only configuration uses plain unquoted KEY=VALUE lines. Keep the three generated passwords intact across releases. Never commit this file, an archive, or the expanded Compose configuration. After confirming [data permissions](sources.md), set ENABLE_PUBLIC_LIVE_DATA=true. Choose PRICE_PROVIDER=tcgdex for stored USD price reads and future scheduled sampling, or keep none to disable pricing. Only the collector receives the optional LIMITLESS_API_KEY. BACKUP_BUCKET may stay empty during initial validation.

~~~sh
sudo bash deploy/lightsail/host.sh deploy
sudo bash deploy/lightsail/host.sh check
curl -fsS https://api.example.com/health/ready
curl -fsS https://api.example.com/api/v1/quality
curl -fsS -H 'Origin: https://chrisvu1007.github.io' -D - -o /dev/null https://api.example.com/api/v1/collection/cards
~~~

Deploy backs up the selected database before migrating. It grants SELECT to the reader and table writes to the collector. The API receives the reader URL only. The proxy exposes health checks, read endpoints and the recommendation POST. Confirm the ready response reports live mode and the CORS response allows the expected Pages origin. If the proxy configuration changes, recreate the edge service so that Caddy loads the new file.

## Protect the database

Each backup produces a custom-format PostgreSQL archive in /var/backups/tcg. The helper verifies the archive directory with pg_restore, then retains local copies for at least 14 days and keeps the newest three nonempty local archives. Local copies do not survive instance loss.

For off-host backups attach the private, versioned Lightsail bucket to this instance and set BACKUP_BUCKET in the host environment. The system Python boto3 client uses the attached instance's access, with no static keys. Each upload to backups/ uses AES256 server-side encryption. The service reads back the object and verifies its SHA-256 digest. A failed upload or checksum check leaves the local archive intact and fails the operation. After successful checksum verification, the helper records the exact object version in a local receipt under /var/backups/tcg/.verified/BUCKET/. It retains at least 30 days and the seven newest verified remote archives. Only a single current version matching this host's receipt and filename under backups/ is eligible. Pre-existing objects without receipts, other prefixes, multiple versions and keys with delete markers are preserved.

The attached host needs permission to list object versions and delete an exact version. If the complete inventory exceeds one response, listing fails, the latest upload lacks a matching version ID or the new backup cannot be confirmed, remote pruning stops. These conditions generate a warning without failing the verified backup. Monitor the backup service journal and bucket usage. Lost receipts require manual review of older versions. Periodically rehearse a full restore.

~~~sh
sudo bash deploy/lightsail/host.sh backup
sudo bash deploy/lightsail/host.sh restore /var/backups/tcg/your-archive.dump tcg_rehearsal
~~~

The restore command leaves the selected production database unchanged. To recover, pause timers and wait for active jobs to finish. Restore to an unused tcg_ name. Compare counts, save the old TCG_DB setting, change it to the new name and deploy its matching application revision. Check readiness, history and recommendations. Keep the old database until the new one is verified. To revert, restore the prior configuration and code revision and redeploy.

## Schedule and monitor collection

Enable exactly one scheduler for the live dataset. Disable competing Windows, SSH and GitHub Actions refresh jobs first. Review the dry-run output from check before enabling timers. Persistent timers may run after a missed start.

~~~sh
cd /opt/tcg
sudo bash deploy/lightsail/host.sh schedule
sudo systemctl list-timers 'tcg-lightsail-*'
sudo journalctl -u 'tcg-lightsail-*' --since yesterday --no-pager
~~~

| Time in UTC | Job | Limits |
|---|---|---|
| 09:15 | Backup | One archive and a private object storage copy |
| 10:17 | Standard refresh | Five tournament candidates, two listing pages, 50 catalog calls and up to 100 direct price calls |
| 01:17, 04:17, 07:17, 13:17, 16:17, 19:17, 22:17 | Additional prices | Up to 100 direct price calls per run with tcgdex enabled |

Each start allows up to 90 seconds of jitter. Price-only runs skip collection when pricing is disabled. The eight batches allow up to 800 direct price requests daily, including retries. A catalog larger than this can have gaps. Check recorded UTC dates and run counts instead of assuming daily observations for every printing. Manual refresh or prices commands consume additional requests. The collector returns exit code 2 for partial runs. The host treats a live batch that made progress with remaining tournament, catalog or price work and no reported errors as successful. The database still records partial coverage. Failures, deferred retries and incomplete batches without attempts still signal an error. Inspect the final JSON in the journal. There is no automatic replay. A host lock rejects overlapping operations, including missed timers that start together. The next scheduled run resumes the queue.

Pause all enabled timers before maintenance and verify that no service is still active.

~~~sh
sudo systemctl disable --now tcg-lightsail-{refresh,prices,backup,release}.timer
sudo systemctl list-units 'tcg-lightsail-*.service'
~~~

## Application releases and rollback

The optional release timer checks GitHub main at minutes 06 and 36 UTC. Enable only when everyone who can push to main is trusted to deploy code with the collector's database permissions. Keep the pinned repository ID, CI workflow ID and baseline commit in release.py under operator control. Install the reviewed host scripts and systemd units separately as root. Verify the running baseline before the first release. The timer requires git, Docker Compose, outbound GitHub access and at least 4 GiB free under /var/lib/docker. It does not need inbound webhooks or GitHub secrets.

~~~sh
cd /opt/tcg
sudo install -m 644 deploy/lightsail/systemd/tcg-lightsail-release.* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start tcg-lightsail-release.service
sudo journalctl -u tcg-lightsail-release.service -n 20
sudo systemctl enable --now tcg-lightsail-release.timer
~~~

Only a successful push CI run for the exact main revision qualifies. A build from the restricted application archive leaves /opt/tcg unchanged. Changes to the pinned build files, attributes, migrations, Compose file or CI workflow require a manual review and baseline update. The release saves a verified backup and a previous image, then restarts the API with the candidate. Expect a brief interruption. Database grants, live readiness, a dry collector run and a usage query must pass. Automatic recovery restores the previous image after a failed check or on the next poll after an interrupted switch. A failed or manually reverted revision stays blocked until a new push or explicit retry.

~~~sh
sudo cat /var/lib/tcg-release/current
sudo bash deploy/lightsail/release.sh rollback
~~~

Use the rollback command only when reverting the latest application release. After addressing the failure, use a new commit or run `sudo bash deploy/lightsail/release.sh retry` to retry the same revision. This does not reverse data changes. For manual maintenance, disable the timer first. Install the intended source revision before using host.sh deploy, since the host source tree may predate the running image. Keep the release baseline and state aligned with the manually deployed revision before resuming. Pages publishing is separate.

## Public checks

Run `python scripts/check_production.py` or inspect the **Check public TCG service** workflow. It checks the Pages API reference, browser origin, dataset mode, eligible cards and history. It fails if the most recent market observation is older than 36 hours or the tournament fetch is older than 72 hours. This checks overall freshness. Review individual gaps and systemd job logs separately.

The current DNS name uses sslip.io and the attached IPv4 address. Keep the address attached while the client points there. Before releasing the IP, repoint the production client, portfolio and health check to a replacement origin or take them offline.

## Switch the Pages client

After the public HTTPS checks pass, build into a fresh folder from a development checkout.

~~~sh
python scripts/build_pages.py --api-origin https://api.example.com --out exports/aws-tcg
~~~

Publish the generated client under /tcg/ in the portfolio repository. Preserve any separate snapshot consumed by the portfolio landing page. Set TCG_API_ORIGIN to the same HTTPS origin and run the browser check with Node and Playwright.

~~~sh
TCG_API_ORIGIN=https://api.example.com node scripts/check_pages.mjs --live
~~~

Verify main-menu artwork, a known card's recorded prices, collection quantities and deck comparisons. Keep the previously working Pages revision available for rollback if the live API becomes unavailable.
