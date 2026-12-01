#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( $# != 2 )) || [[ ! -r $1 || ! $2 =~ ^tcg_restored_[a-z0-9_]{1,42}$ ]]; then
    echo "Usage: bash scripts/restore.sh DUMP tcg_restored_NAME" >&2
    exit 64
fi
dump=$1
database=$2
bash scripts/compose.sh exec -T db sh -ec 'createdb -U "$POSTGRES_USER" "$1"' sh "$database"
bash scripts/compose.sh exec -T db sh -ec \
    'exec pg_restore -U "$POSTGRES_USER" -d "$1" --no-owner --no-acl --single-transaction --exit-on-error' \
    sh "$database" <"$dump"
bash scripts/compose.sh exec -T db sh -ec \
    'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1" -c "SELECT version_num FROM alembic_version;"' \
    sh "$database"

