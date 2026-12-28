#!/bin/bash
set -euo pipefail
umask 077
cd /opt/tcg
exec 9>/run/tcg-lightsail.lock
flock -n 9 || { echo "Host busy. Retry on next poll." >&2; [[ ${1:-} == poll ]] && exit 0; exit 1; }
exec /usr/bin/python3 -I deploy/lightsail/release.py "$@"
