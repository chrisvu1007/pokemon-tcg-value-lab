#!/usr/bin/env bash
set -euo pipefail
: "${REMOTE_SSH_HOST:?Configure the host in the selected GitHub environment}"
: "${REMOTE_SSH_USER:?Configure the restricted SSH user}"
: "${REMOTE_SSH_KEY:?Configure a restricted SSH private key}"
: "${REMOTE_SSH_KNOWN_HOSTS:?Configure the verified SSH known_hosts entry}"
[[ $REMOTE_SSH_HOST =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ && $REMOTE_SSH_USER =~ ^[A-Za-z_][A-Za-z0-9_-]*$ ]]
case "${1:-}" in
    refresh) [[ $# == 1 ]] ;;
    release) [[ $# == 2 && $2 =~ ^ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+@sha256:[a-f0-9]{64}$ ]] ;;
    *) exit 64 ;;
esac
umask 077
temporary=$(mktemp -d "$RUNNER_TEMP/tcg-ssh.XXXXXX")
trap 'rm -f -- "$temporary/key" "$temporary/known_hosts"; rmdir -- "$temporary"' EXIT
printf '%s\n' "$REMOTE_SSH_KEY" >"$temporary/key"
printf '%s\n' "$REMOTE_SSH_KNOWN_HOSTS" >"$temporary/known_hosts"
ssh -T -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
    -o "UserKnownHostsFile=$temporary/known_hosts" -i "$temporary/key" \
    "$REMOTE_SSH_USER@$REMOTE_SSH_HOST" "$@"

