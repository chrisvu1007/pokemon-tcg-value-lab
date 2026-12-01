#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if [[ ${TCG_STACK:-local} == production ]]; then
    exec docker compose --env-file .env --env-file .release.env -f compose.prod.yaml "$@"
fi
exec docker compose "$@"

