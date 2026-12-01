#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if [[ ${TCG_STACK:-local} == production ]]; then
    exec 9>.operation.lock
    flock -n 9 || { echo "A deployment or refresh is already running" >&2; exit 2; }
fi
exec bash scripts/compose.sh run --rm --no-deps bootstrap tcg refresh "$@"

