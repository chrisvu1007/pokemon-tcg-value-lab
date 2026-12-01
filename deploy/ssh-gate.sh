#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
case "${1:-}" in
    refresh)
        [[ ${SSH_ORIGINAL_COMMAND:-} == refresh ]] || exit 64
        TCG_STACK=production exec bash scripts/refresh.sh
        ;;
    release)
        wanted='^release (ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+@sha256:[a-f0-9]{64})$'
        [[ ${SSH_ORIGINAL_COMMAND:-} =~ $wanted ]] || exit 64
        exec bash scripts/release.sh "${BASH_REMATCH[1]}"
        ;;
    *)
        exit 64
        ;;
esac

