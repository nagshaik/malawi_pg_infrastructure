#!/bin/bash
# Upgrade the malawi-pg-aws-proxy EC2 instance (Ubuntu 22.04) in place from
# Zabbix 6.4 to 7.4, to match the on-prem server (7.4.16).
#
# Run as root on the proxy (SSM Session Manager: `sudo bash upgrade-proxy-7.4.sh`).
# - keeps /etc/zabbix/zabbix_proxy.conf and zabbix_agent2.conf (backed up first)
# - moves the SQLite proxy DB aside; 7.4 creates a fresh one (the proxy DB only
#   holds a config cache and the not-yet-sent buffer)
# - upgrades zabbix-proxy-sqlite3 and the local zabbix-agent2
#
# Rollback: stop zabbix-proxy, reinstall zabbix-release 6.4 + the 6.4 packages,
# restore the *.pre74-* files.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
. /etc/os-release
ZV=7.4
TS=$(date +%Y%m%d%H%M)

cp -p /etc/zabbix/zabbix_proxy.conf "/etc/zabbix/zabbix_proxy.conf.pre74-$TS"
cp -p /etc/zabbix/zabbix_agent2.conf "/etc/zabbix/zabbix_agent2.conf.pre74-$TS"

wget -q -O /tmp/zabbix-release-$ZV.deb \
  "https://repo.zabbix.com/zabbix/$ZV/release/ubuntu/pool/main/z/zabbix-release/zabbix-release_latest_${ZV}+ubuntu${VERSION_ID}_all.deb"
dpkg -i /tmp/zabbix-release-$ZV.deb
apt-get update -q

systemctl stop zabbix-proxy
if [ -f /var/lib/zabbix/zabbix_proxy.db ]; then
  mv /var/lib/zabbix/zabbix_proxy.db "/var/lib/zabbix/zabbix_proxy.db.pre74-$TS"
fi

apt-get install -y -q \
  -o Dpkg::Options::=--force-confold -o Dpkg::Options::=--force-confdef \
  zabbix-proxy-sqlite3 zabbix-agent2

systemctl daemon-reload
systemctl restart zabbix-proxy zabbix-agent2
sleep 30

zabbix_proxy -V | head -1
zabbix_agent2 -V | head -1
systemctl is-active zabbix-proxy zabbix-agent2
grep -E '^(Server|Hostname|TLSConnect|TLSPSKIdentity)=' /etc/zabbix/zabbix_proxy.conf
echo "--- proxy log (agent 'not found' lines hidden)"
grep -vE 'not found|started \[' /var/log/zabbix/zabbix_proxy.log | tail -n 10 || true
