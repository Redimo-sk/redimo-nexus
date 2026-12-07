#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
set -euo pipefail

src=/opt/redimo-nexus/current
[[ $EUID == 0 && -f $src/k9-methods.json ]]
command -v setfacl >/dev/null
cd "$src"

mapfile -t providers < <(/usr/bin/python3 -B -c '
import k9_protocol as k9
print(*sorted({spec["provider"] for spec in k9.methods().values()}), sep="\n")
' </dev/null)
[[ ${#providers[@]} -gt 0 ]]

accounts=(nexus-k9)
for provider in "${providers[@]}"; do
    accounts+=("nxv-$provider")
done
for account in "${accounts[@]}"; do
    if ! getent passwd "$account" >/dev/null; then
        useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$account"
    fi
    getent passwd "$account" | awk -F: '$3>0 && $7=="/usr/sbin/nologin" {ok=1} END{exit !ok}'
done

install -d -m 0755 /etc/redimo-nexus/k9-adapters
for unit in "$src"/redimo-nexus-k9*.{service,socket}; do
    install -m 0644 "$unit" "/etc/systemd/system/${unit##*/}"
done
install -d -m 0755 /etc/systemd/system/redimo-nexus-vault.service.d /etc/systemd/system/redimo-nexus.service.d
cat >/etc/systemd/system/redimo-nexus-vault.service.d/k9.conf <<'UNIT'
[Service]
ExecStartPost=+/usr/bin/python3 -B /opt/redimo-nexus/current/vault-admin.py k9-socket-acl
UNIT
cat >/etc/systemd/system/redimo-nexus.service.d/k9.conf <<'UNIT'
[Service]
MemorySwapMax=0
UNIT

mariadb --protocol=socket <<'SQL'
CREATE USER IF NOT EXISTS 'nexus-k9'@localhost IDENTIFIED VIA unix_socket;
GRANT nexus_k9 TO 'nexus-k9'@localhost;
SET DEFAULT ROLE nexus_k9 FOR 'nexus-k9'@localhost;
SQL

systemctl daemon-reload
/usr/bin/python3 -B "$src/vault-admin.py" k9-socket-acl </dev/null
systemctl enable --now redimo-nexus-k9-{console,readers,lease-files}.socket
for provider in "${providers[@]}"; do
    systemctl enable --now "redimo-nexus-k9-worker@$provider.socket"
done
systemctl enable redimo-nexus-k9.service
if [[ -f /etc/credstore.encrypted/redimo-nexus-k9.token ]]; then
    systemctl start redimo-nexus-k9.service
fi
