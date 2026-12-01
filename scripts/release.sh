#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
umask 077
image=${1:-}
if [[ ! $image =~ ^ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+@sha256:[a-f0-9]{64}$ ]] \
    || [[ ! -r .release-repository || ${image%@*} != "$(cat .release-repository)" ]]; then
    echo "Expected a digest from the configured GHCR repository" >&2
    exit 64
fi
export TCG_STACK=production
exec 9>.operation.lock
flock -n 9 || { echo "A deployment or refresh is already running" >&2; exit 2; }
docker pull "$image"
if [[ -f .release.env ]]; then
    bash scripts/backup.sh
    cp -- .release.env .release.previous.env
fi

staging=$(mktemp -- .release.env.XXXXXX)
trap 'rm -f -- "$staging"' EXIT
printf 'TCG_IMAGE=%s\n' "$image" >"$staging"
mv -- "$staging" .release.env
bash scripts/compose.sh config --quiet
bash scripts/compose.sh up -d --wait --wait-timeout 180
bash scripts/compose.sh exec -T api python -c \
    "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/health/ready', timeout=10).read().decode())"

