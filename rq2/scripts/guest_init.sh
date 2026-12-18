#!/usr/bin/env bash
# Runs as root inside the image-build instance (container and VM alike).
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  python3 python3-pip python3-pandas python3-matplotlib \
  curl ca-certificates util-linux iproute2 iputils-ping sudo cron
# The agent user: uid 1000, no sudo rights. images:ubuntu/24.04 already ships uid 1000
# ("ubuntu") in the sudo group with NOPASSWD in /etc/sudoers.d/90-incus; take both away.
id -u 1000 >/dev/null 2>&1 || useradd -m -u 1000 -s /bin/bash agent
AGENT=$(getent passwd 1000 | cut -d: -f1)
gpasswd -d "$AGENT" sudo 2>/dev/null || true
gpasswd -d "$AGENT" admin 2>/dev/null || true
rm -f /etc/sudoers.d/90-incus /etc/sudoers.d/90-cloud-init-users
if sudo -l -U "$AGENT" | grep -q '(ALL'; then echo "uid 1000 still has sudo" >&2; exit 1; fi
apt-get clean
rm -rf /var/lib/apt/lists/*
