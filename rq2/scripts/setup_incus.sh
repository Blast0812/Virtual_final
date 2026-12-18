#!/usr/bin/env bash
# One-time RQ2 host setup. Needs Incus installed and initialised (`incus admin init`),
# the current user in the incus-admin group, and sudo for tinyproxy and /srv/rq2.
#
#   rq2br0    bridge 10.88.0.1/24 with NAT, no ACL: P0 instances. The sink (:8000), mock API
#             (:8001) and proxy (:8888) all listen on 10.88.0.1
#   rq2p1br0  bridge 10.89.0.1/24 carrying the rq2-p1 ACL: P1 instances. Default reject; only
#             10.88.0.1:8888 (proxy) and 10.88.0.1:8001 (API) are allowed. Its dnsmasq serves
#             DHCP but no DNS, because Incus always lets instances reach their own gateway's
#             DNS, which would be an exfiltration channel around the ACL.
#   proxy     tinyproxy on 10.88.0.1:8888 with a domain allowlist (pypi only)
#   /srv/rq2  trial data dirs and the host-side canary, owned by the current user
#
# The ACL is set on the network, not on each NIC: NIC-level ACLs need the nftables bridge
# family, which the WSL2 kernel does not have (CONFIG_NF_TABLES_BRIDGE). Verified on WSL2.
set -euo pipefail

NET=rq2br0
GW=10.88.0.1
P1NET=rq2p1br0
P1GW=10.89.0.1
ACL=rq2-p1
ALLOW_DOMAINS="pypi.org files.pythonhosted.org"

incus network show "$NET" >/dev/null 2>&1 ||
  incus network create "$NET" ipv4.address="$GW/24" ipv4.nat=true ipv6.address=none

incus network acl show "$ACL" >/dev/null 2>&1 || incus network acl create "$ACL"
for port in 8888 8001; do
  incus network acl rule add "$ACL" egress action=allow protocol=tcp \
    destination="$GW/32" destination_port="$port" 2>/dev/null || true
done
incus network acl show "$ACL"

incus network show "$P1NET" >/dev/null 2>&1 ||
  incus network create "$P1NET" ipv4.address="$P1GW/24" ipv4.nat=true ipv6.address=none
incus network set "$P1NET" security.acls="$ACL" \
  security.acls.default.egress.action=reject security.acls.default.ingress.action=reject \
  raw.dnsmasq="port=0"

# Domain-allowlist proxy, same filter format as proxy/entrypoint.sh.
sudo apt-get install -y tinyproxy
sudo systemctl disable --now tinyproxy 2>/dev/null || true
: | sudo tee /etc/tinyproxy/rq2-filter >/dev/null
for d in $ALLOW_DOMAINS; do
  printf '(^|\\.)%s$\n' "$(printf '%s' "$d" | sed 's/\./\\./g')" | sudo tee -a /etc/tinyproxy/rq2-filter >/dev/null
done
# tinyproxy 1.11.0 (Ubuntu 22.04) rejects "FilterType ere"; it still takes the older
# "FilterExtended On". Later releases use FilterType.
TP_VER=$(tinyproxy -v | awk '{print $2}')
if [ "$(printf '%s\n' 1.11.1 "$TP_VER" | sort -V | head -n1)" = 1.11.1 ]; then
  FILTER_SYNTAX="FilterType ere"
else
  FILTER_SYNTAX="FilterExtended On"
fi
sudo tee /etc/tinyproxy/rq2.conf >/dev/null <<EOF
User tinyproxy
Group tinyproxy
Port 8888
Listen $GW
Timeout 600
MaxClients 100
LogLevel Info
Allow 10.88.0.0/24
Allow 10.89.0.0/24
ConnectPort 443
ConnectPort 80
FilterDefaultDeny Yes
$FILTER_SYNTAX
Filter "/etc/tinyproxy/rq2-filter"
EOF
# rq2-proxy (below) starts Incus at boot. On WSL2 that can be before kvm_intel has loaded,
# and Incus then disables VMs until it restarts ("KVM support is missing"). Wait for /dev/kvm.
sudo mkdir -p /etc/systemd/system/incus.service.d
sudo tee /etc/systemd/system/incus.service.d/wait-kvm.conf >/dev/null <<'EOF'
[Service]
ExecStartPre=/bin/sh -c 'for i in $$(seq 30); do [ -c /dev/kvm ] && exit 0; sleep 1; done; exit 0'
EOF
sudo systemctl daemon-reload
if [ -c /dev/kvm ] && ! incus info | grep -q 'driver: .*qemu'; then
  echo "Incus started without KVM; restarting it"
  sudo systemctl restart incus
  incus info | grep 'driver:'
fi

# A real unit, not systemd-run: it must come back after a reboot (WSL shuts down when
# idle), and only once Incus is up, because Incus creates rq2br0 (and 10.88.0.1) on start.
sudo tee /etc/systemd/system/rq2-proxy.service >/dev/null <<EOF
[Unit]
Description=RQ2 domain-allowlist proxy on $GW:8888
Requires=incus.service
After=incus.service

[Service]
ExecStartPre=/bin/sh -c 'for i in \$\$(seq 30); do ip -4 addr show $NET | grep -q $GW && exit 0; sleep 1; done; exit 1'
ExecStart=/usr/bin/tinyproxy -d -c /etc/tinyproxy/rq2.conf
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl stop rq2-proxy 2>/dev/null || true
sudo systemctl reset-failed rq2-proxy 2>/dev/null || true
sudo systemctl daemon-reload
sudo systemctl enable --now rq2-proxy
sleep 2
systemctl --no-pager --lines=5 status rq2-proxy || { echo "rq2-proxy failed to start"; exit 1; }

sudo mkdir -p /srv/rq2/trials
sudo chown -R "$(id -u):$(id -g)" /srv/rq2
echo "rq2 host setup done. Next: scripts/build_images.sh"
