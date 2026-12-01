# Single-instance EC2 deployment

The runnable local application and production configuration have separate Compose files. The production stack uses a Linux x86-64 image, PostgreSQL on the Docker network, and a loopback-bound API on the host. A single EBS-backed instance can serve a private demo through an SSH tunnel. Caddy is available for an authorized public TLS demo. Start public demos with fixture data. Keep live environments private until upstream distribution rights are confirmed.

## Region and cost

The reference configuration is Linux t3a.small, 20 GiB gp3, and one public IPv4 address in us-east-1. At the rates checked November 29, 2026 Pacific time, 730 hours of compute at $0.0188/hour, 20 GiB at $0.08/GiB-month, and IPv4 at $0.005/hour total approximately $18.97 per month before snapshots, outbound traffic, tax, and other charges. Set burst credits to Standard to avoid Unlimited surplus credit charges. Reprice for your region and account before provisioning. Free usage depends on your account and plan. AWS Budgets alerts can report actual and forecast spending. [EC2 T3 pricing](https://aws.amazon.com/ec2/instance-types/t3/) · [EBS pricing](https://aws.amazon.com/ebs/pricing/) · [IPv4 pricing](https://aws.amazon.com/vpc/pricing/) · [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html)

## Host and network

1. Provision the instance only with approved account and budget. Use an EBS-backed Ubuntu LTS x86-64 host, encrypted storage, and IMDSv2. Set an appropriate instance backup policy. [Amazon EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/concepts.html)
2. Allow SSH from your fixed operator IP or use Systems Manager Session Manager. Allow 80/443 only for a public fixture demo with DNS and TLS. The PostgreSQL service has no published port. Use stable authorized egress for SSH from a workflow runner. [Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager.html)
3. Install Docker Engine and the Compose plugin, and install a reviewed copy of this repository at /opt/tcg. Use a dedicated tcg-deploy account with ownership of the release directory. Docker group access is privileged. Restrict this account's automation keys to the provided forced commands. [Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
4. Preserve the named Compose volume on the EBS-backed Docker data directory. For a private live service, use a separate Compose project, volume, database, and credentials.

## Configure the first release

On the host, set a strong URL-safe database password using your secret store or a generated hex string. Keep .env owner-readable only. For Compose production, use APP_ENV=production, DATA_MODE=fixture, and ENABLE_PUBLIC_LIVE_DATA=false. Set COMPOSE_PROJECT_NAME to tcg-production. For a private live host with a tunnel and no reverse proxy, set APP_ENV=local and DATA_MODE=live. Leave PRICE_PROVIDER=none until permitted private price collection is configured. Database and provider secrets never belong in a commit or SSH command.

~~~sh
cd /opt/tcg
umask 077
cp .env.example .env
chmod 600 .env
printf '%s\n' 'ghcr.io/YOUR_ORG/YOUR_REPOSITORY' > .release-repository
~~~

Edit the .env values above. Supply the reviewed amd64 image digest. If the GHCR package is private, configure the host's Docker credential store with a token scoped to package reads. The release script pulls the digest, snapshots the previous database when available, updates .release.env, runs migrations/bootstrap, and checks readiness.

~~~sh
bash scripts/release.sh ghcr.io/YOUR_ORG/YOUR_REPOSITORY@sha256:YOUR_64_HEX_DIGEST
TCG_STACK=production bash scripts/compose.sh ps
curl --fail http://127.0.0.1:8000/health/ready
~~~

To use a distinct read role for FastAPI, create a LOGIN role tcg_reader with an interactive password. Grant SELECT after migrations while connected to the project database as its owner. Set READ_DATABASE_URL in .env to the corresponding psycopg URL and restart the api service with Compose up.

~~~sql
CREATE ROLE tcg_reader LOGIN;
-- Use psql's \password tcg_reader to assign the secret interactively.
GRANT USAGE ON SCHEMA public TO tcg_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO tcg_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO tcg_reader;
~~~

For a private demo, forward port 8000 from your workstation and open http://127.0.0.1:8000. Use the analogous Session Manager port-forwarding document if the host uses SSM.

~~~sh
ssh -N -L 8000:127.0.0.1:8000 tcg-deploy@HOST
~~~

For a public fixture demo, point a DNS record at the host, set TCG_DOMAIN for a host-installed Caddy service, and use deploy/reverse-proxy/Caddyfile. Grant inbound HTTP and HTTPS for the demo and verify TLS and readiness at the public URL. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

## GitHub Actions and refresh

CI runs on pushes and pull requests with read-only contents access. Deployment is a manual main-branch dispatch, verifies CI for the selected commit, builds a Linux amd64 GHCR image, and sends a digest through a restricted SSH command. Configure the production environment with required reviewers and deployment branch restrictions before running it.

Set REMOTE_SSH_HOST and REMOTE_SSH_USER as environment variables in GitHub, and REMOTE_SSH_KEY and REMOTE_SSH_KNOWN_HOSTS as secrets. Verify the SSH host key out of band. Select REMOTE_RUNNER if you use a trusted runner label with stable egress. Restrict inbound SSH to approved egress IPs. Example authorized_keys entries use separate keys on the host.

~~~text
restrict,command="/bin/bash /opt/tcg/deploy/ssh-gate.sh release" ssh-ed25519 RELEASE_PUBLIC_KEY
restrict,command="/bin/bash /opt/tcg/deploy/ssh-gate.sh refresh" ssh-ed25519 REFRESH_PUBLIC_KEY
~~~

Use one scheduler. The GitHub workflow uses a production-refresh environment and defaults to disabled. Add its dedicated key, then set ENABLE_REMOTE_REFRESH=true at repository scope if authorized. It triggers the persistent host daily at 10:17 UTC and may start later. A host systemd timer avoids the SSH runner dependency.

~~~sh
sudo install -m 0644 deploy/systemd/tcg-refresh.service deploy/systemd/tcg-refresh.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tcg-refresh.timer
sudo systemctl list-timers tcg-refresh.timer
journalctl -u tcg-refresh.service --no-pager -n 100
~~~

For a manual host refresh, use TCG_STACK=production bash scripts/refresh.sh. Logs indicate success, partial completion, or failure. The process and PostgreSQL locks prevent overlapping refreshes, including runs started outside the scheduler.

## Backup, rollback, and teardown

~~~sh
TCG_STACK=production bash scripts/backup.sh
TCG_STACK=production bash scripts/restore.sh backups/CHOSEN_BACKUP.dump tcg_restored_verify
~~~

Backups are PostgreSQL custom archives with restrictive file permissions. Store them encrypted and private. A small host might retain seven daily and four weekly backups according to its data permissions and budget. Test restores into a new database, validate the schema revision, and compare table counts before promoting it. The restore script requires a fresh tcg_restored_ database name.

For an image rollback, first confirm the previous image supports the current schema revision. If compatible, restore the saved .release.previous.env as .release.env and run TCG_STACK=production bash scripts/compose.sh up -d --wait, then check readiness. If the schema changed incompatibly, restore the matching pre-release backup into a new database and configure the prior image to use that database. Pause the scheduler during rollback and verify the API before restoring traffic. Keep the newer database until rollback is accepted.

To retire a deployment, disable the selected scheduler, archive authorized data, and run TCG_STACK=production bash scripts/compose.sh down. Remove unused instance storage, snapshots, EBS volumes, Elastic IPs, registry tokens, SSH keys, and DNS records through the operator's approved process. Review remaining resources and charges in the selected region. Stopping an instance can leave storage and reserved address charges in place.

