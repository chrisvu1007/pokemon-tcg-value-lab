#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
umask 077

output=${1:-backups/tcg-$(date -u +%Y%m%dT%H%M%SZ)-$$.dump}
mkdir -p -- "$(dirname -- "$output")"
staging=$(mktemp -- "$(dirname -- "$output")/.tcg-dump.XXXXXX")
trap 'rm -f -- "$staging"' EXIT
bash scripts/compose.sh exec -T db sh -ec \
    'exec pg_dump --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" --format=custom --no-owner --no-acl' \
    >"$staging"
test -s "$staging"
ln -- "$staging" "$output"
printf 'Created %s\n' "$output"

