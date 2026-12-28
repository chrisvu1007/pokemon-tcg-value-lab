#!/usr/bin/env bash
set -euo pipefail
umask 077
cd /opt/tcg
exec 9>/run/tcg-lightsail.lock
flock -n 9 || { echo "Another host operation is active" >&2; exit 1; }
exec /usr/bin/python3 -I deploy/lightsail/host.py "$@"
