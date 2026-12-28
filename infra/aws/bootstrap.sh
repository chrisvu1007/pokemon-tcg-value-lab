#!/bin/sh
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=4 update
apt-get -o Acquire::Retries=4 install -y --no-install-recommends \
  ca-certificates curl git docker.io docker-compose-v2 python3-boto3
systemctl enable --now docker
version=$(docker compose version --short)
dpkg --compare-versions "${version#v}" ge 2.24.0
install -d -o root -g root -m 0755 /opt/tcg
install -d -o root -g root -m 0700 /etc/tcg
touch /etc/tcg/bootstrap-ready
