#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# K9 (API-key accounts in the Nexus vault): service accounts, units, adapters and the MariaDB login. Idempotent.
# setup-ubuntu.sh runs it after the owner database (unit 0066 creates the role nexus_k9):
#   install-k9.sh <mariadb socket> [--ecosystem]
# The broker starts once its credential exists. A product installation creates it in the vault owner step
# (k9-admin.py provision --store-credential /etc/redimo-nexus/credentials/k9-broker-token.cred); the ecosystem
# installation (VM 119) receives it from the .230 vault into /run/redimo-nexus-k9-cred after every restart.
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")"
socket=${1:?usage: install-k9.sh <mariadb socket> [--ecosystem]}
mode=product
if [[ ${2:-} = --ecosystem ]]; then mode=ecosystem; fi
[[ $EUID = 0 ]] || { echo 'K9: root required.' >&2; exit 2; }
providers=$(/usr/bin/python3 -IB -c 'import sys
sys.path.insert(0, ".")
import k9_protocol as wire
print(" ".join(sorted({spec["provider"] for spec in wire.methods().values()})))')

getent group nexus-k9 >/dev/null || groupadd --system nexus-k9
getent passwd nexus-k9 >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid nexus-k9 nexus-k9
getent group nexus-k9-workers >/dev/null || groupadd --system nexus-k9-workers
usermod -aG nexus-k9-workers nexus-k9
for provider in $providers; do
    name=nxv-$provider
    getent group "$name" >/dev/null || groupadd --system "$name"
    getent passwd "$name" >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$name" "$name"
    [[ $(getent passwd "$name" | cut -d: -f7) = /usr/sbin/nologin ]] || { echo "K9: $name must use /usr/sbin/nologin." >&2; exit 1; }
    usermod -aG nexus-k9-workers "$name"
done

for unit in redimo-nexus-k9.service redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket redimo-nexus-k9-lease-files.socket redimo-nexus-k9-lease-files.service redimo-nexus-k9-worker@.socket redimo-nexus-k9-worker@.service; do
    install -o root -g root -m 0644 "$unit" "/etc/systemd/system/$unit"
done
install -d -o root -g root -m 0755 /etc/systemd/system/redimo-nexus-k9.service.d
install -o root -g root -m 0644 "redimo-nexus-k9-credential-$mode.conf" /etc/systemd/system/redimo-nexus-k9.service.d/credential.conf

# Adapters (K9 runtime contract W2-W5) run only from this root-owned directory.
config=/etc/redimo-nexus
adapters=$config/k9-adapters
[[ ! -L $config && ! -L $adapters ]] || { echo 'K9: configuration path is a link.' >&2; exit 1; }
install -d -o root -g root -m 0755 "$config" "$adapters"
for adapter in k9-adapter-*; do
    [[ -f $adapter ]] || continue
    install -o root -g root -m 0755 "$adapter" "$adapters/${adapter#k9-adapter-}"
done

mariadb --no-defaults --socket="$socket" --user=root <<'SQL'
CREATE USER IF NOT EXISTS 'nexus-k9'@'localhost' IDENTIFIED VIA unix_socket;
GRANT nexus_k9 TO 'nexus-k9'@'localhost';
SET DEFAULT ROLE nexus_k9 FOR 'nexus-k9'@'localhost';
SQL

systemctl daemon-reload
systemctl enable --now redimo-nexus-k9-lease-files.socket redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket
for provider in $providers; do systemctl enable --now "redimo-nexus-k9-worker@$provider.socket"; done
systemctl enable redimo-nexus-k9.service
if [[ $mode = product && -f /etc/redimo-nexus/credentials/k9-broker-token.cred ]] || [[ $mode = ecosystem && -f /run/redimo-nexus-k9-cred/k9-broker-token ]]; then
    systemctl restart redimo-nexus-k9.service
    systemctl is-active --quiet redimo-nexus-k9.service
fi
echo "K9: installed (providers: ${providers:-none}; broker credential: $mode)."
