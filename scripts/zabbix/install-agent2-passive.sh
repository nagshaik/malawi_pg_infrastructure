#!/bin/sh
# Install Zabbix agent 2 in PASSIVE-only mode with PSK encryption.
# For hosts polled directly by the on-prem Zabbix server over the internet
# (us-east-2 website EC2s). The server connects in on TCP 10050 from its
# public egress IP; the agent never connects out (no ServerActive).
#
# Usage: install-agent2-passive.sh <hostname> <server-ip> <psk-identity> <psk-hex> [zabbix-version]
# Supports Ubuntu/Debian and Amazon Linux 2 / RHEL-like (x86_64 and arm64).
set -eu

HOSTNAME_ZBX="$1"; SERVER="$2"; PSK_ID="$3"; PSK="$4"; ZV="${5:-6.4}"

. /etc/os-release
echo "OS: $ID $VERSION_ID ($(uname -m))"

# Never take over a host that already runs another Zabbix agent / repo version.
# (Set FORCE=1 only after the owner agreed to replace it.)
if [ "${FORCE:-0}" != "1" ]; then
  if pgrep -x zabbix_agentd >/dev/null 2>&1; then
    echo "ABORT: a classic zabbix_agentd is already running here:" >&2
    zabbix_agentd -V 2>/dev/null | head -1 >&2
    grep -E '^(Server|ServerActive|Hostname)=' /etc/zabbix/zabbix_agentd.conf >&2 || true
    exit 2
  fi
  if command -v dpkg-query >/dev/null 2>&1; then
    CUR=$(dpkg-query -W -f='${Version}' zabbix-release 2>/dev/null || true)
    case "$CUR" in
      ""|*:"${ZV}"-*) ;;
      *) echo "ABORT: zabbix-release $CUR already installed (wanted $ZV)" >&2; exit 2 ;;
    esac
  fi
fi

case "$ID" in
  ubuntu|debian)
    export DEBIAN_FRONTEND=noninteractive
    # Zabbix publishes arm64 packages in a separate "<os>-arm64" repository
    if [ "$(dpkg --print-architecture)" = "arm64" ]; then REPO_OS="${ID}-arm64"; else REPO_OS="${ID}"; fi
    LIST=/etc/apt/sources.list.d/zabbix.list
    if ! dpkg -s zabbix-release >/dev/null 2>&1 || ! grep -q "/${ZV}/${REPO_OS} " "$LIST" 2>/dev/null; then
      case "$ID" in
        ubuntu) DEB="zabbix-release_${ZV}-1+ubuntu${VERSION_ID}_all.deb" ;;
        debian) DEB="zabbix-release_${ZV}-1+debian${VERSION_ID%%.*}_all.deb" ;;
      esac
      wget -q -O /tmp/zabbix-release.deb "https://repo.zabbix.com/zabbix/${ZV}/${REPO_OS}/pool/main/z/zabbix-release/${DEB}"
      dpkg -i --force-confnew /tmp/zabbix-release.deb
    fi
    # Refresh ONLY the Zabbix repo: leave the host's other (possibly broken) repos alone
    apt-get update -q -o Dir::Etc::sourcelist="$LIST" -o Dir::Etc::sourceparts="-" -o APT::Get::List-Cleanup="0"
    apt-get install -y -q zabbix-agent2
    ;;
  amzn|rhel|centos|rocky|almalinux)
    MAJOR="${VERSION_ID%%.*}"
    if [ "$ID" = "amzn" ]; then
      [ "$MAJOR" = "2" ] || { echo "Amazon Linux $VERSION_ID: no Zabbix $ZV repo, aborting" >&2; exit 1; }
      REPO="https://repo.zabbix.com/zabbix/${ZV}/rhel/7/$(uname -m)/zabbix-release-${ZV}-1.el7.noarch.rpm"
    else
      REPO="https://repo.zabbix.com/zabbix/${ZV}/rhel/${MAJOR}/$(uname -m)/zabbix-release-${ZV}-1.el${MAJOR}.noarch.rpm"
    fi
    rpm -q zabbix-release >/dev/null 2>&1 || rpm -Uvh "$REPO"
    yum install -y -q zabbix-agent2
    ;;
  *)
    echo "Unsupported OS: $ID" >&2; exit 1 ;;
esac

umask 077
printf '%s\n' "$PSK" > /etc/zabbix/zabbix_agent2.psk
chown zabbix:zabbix /etc/zabbix/zabbix_agent2.psk
chmod 0400 /etc/zabbix/zabbix_agent2.psk

CONF=/etc/zabbix/zabbix_agent2.conf
sed -i -E '/^(Server|ServerActive|Hostname|HostMetadata|TLSConnect|TLSAccept|TLSPSKIdentity|TLSPSKFile)=/d' "$CONF"
cat >> "$CONF" <<EOF
# --- managed by install-agent2-passive.sh ---
Server=${SERVER}
ServerActive=
Hostname=${HOSTNAME_ZBX}
TLSAccept=psk
TLSConnect=psk
TLSPSKIdentity=${PSK_ID}
TLSPSKFile=/etc/zabbix/zabbix_agent2.psk
EOF

# Host firewall (only if ufw is active)
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow from "${SERVER}" to any port 10050 proto tcp comment "Zabbix server"
fi

systemctl enable zabbix-agent2
systemctl restart zabbix-agent2
sleep 2
systemctl is-active zabbix-agent2
zabbix_agent2 -V | head -1
