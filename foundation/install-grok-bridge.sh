#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Root only. R2-P132 release step for an existing installation, run AFTER nexus_upgrade.py apply (it needs unit 0086).
# Records the one Unix holder of the Grok bridge in bridge_grok_holder (only root writes that table), creates the Grok
# registrar and the workers nxbridge-<id> of the Grok manager agent and, when the roster has one, of the Codex
# manager agent (R6a-CX, same holder bridge; bridge-accounts.sh, idempotent). It does not touch
# bridge-launcher.json and restarts nothing: switching a pinned holder to the assigned shape is prechod-grok-dynamicky.sh.
# Every check comes before the first change; a repeated run changes nothing.
#   install-grok-bridge.sh [--holder LOGIN] [--socket PATH]
# Without --holder the holder is the name of the only Grok object in /etc/redimo-nexus/bridge-launcher.json.
set -euo pipefail
[[ $EUID = 0 ]] || { echo "Run as root." >&2; exit 2; }
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
holder= socket=/run/mysqld/mysqld.sock
while [[ $# -gt 0 ]]; do
    case $1 in
        --holder) holder=${2:-}; shift 2 ;;
        --socket) socket=${2:-}; shift 2 ;;
        *) echo "Usage: install-grok-bridge.sh [--holder LOGIN] [--socket PATH]" >&2; exit 2 ;;
    esac
done
for file in bridge-accounts.sh grok-bridge-assign.sql; do
    want=$(awk -v n="$file" '$2 == n {print $1}' SHA256SUMS)
    got=$(sha256sum < "$file"); [[ $want =~ ^[0-9a-f]{64}$ && ${got%% *} = "$want" ]] || { echo "$file differs from SHA256SUMS." >&2; exit 3; }
done
config=/etc/redimo-nexus/bridge-launcher.json
if [[ -z $holder ]]; then
    [[ -f $config && ! -L $config && $(stat -c %u "$config") = 0 ]] || { echo "No root-owned $config; give --holder." >&2; exit 4; }
    holder=$(python3 -I -c 'import json,sys
items=[i for i in json.load(open(sys.argv[1]))["holders"] if isinstance(i,dict) and i.get("provider")=="grok"]
print(items[0]["name"] if len(items)==1 else "")' "$config")
fi
[[ $holder =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || { echo "No single Grok holder; give --holder." >&2; exit 4; }
uid=$(id -u "$holder" 2>/dev/null) || { echo "Unknown Unix account $holder." >&2; exit 4; }
(( uid >= 1000 && uid < 61000 )) || { echo "$holder is not an owner account (uid $uid)." >&2; exit 4; }
[[ -S $socket ]] || { echo "Missing database socket." >&2; exit 4; }
db() { mariadb --no-defaults --protocol=socket --socket="$socket" -BN nexus "$@"; }
key="$holder-grok"
[[ $(db -e "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='bridge_grok_holder'") = 1 ]] \
    || { echo "Unit 0086 is not applied: run nexus_upgrade.py apply first." >&2; exit 4; }
current=$(db -e "SELECT login_name FROM bridge_grok_holder WHERE singleton=1")
[[ -z $current || $current = "$key" ]] || { echo "bridge_grok_holder already names another holder: nothing changed." >&2; exit 5; }
agent=$(db -e "SELECT i.agent_id FROM owner_manager_identity i JOIN provider p ON p.id=i.provider_id AND p.provider_key='grok'")
[[ $agent =~ ^[1-9][0-9]{0,2}$ ]] || { echo "No single Grok manager agent (1..999): nothing changed." >&2; exit 5; }
codex_agent=$(db -e "SELECT i.agent_id FROM owner_manager_identity i JOIN provider p ON p.id=i.provider_id AND p.provider_key='codex'")
[[ -z $codex_agent || $codex_agent =~ ^[1-9][0-9]{0,2}$ ]] || { echo "Unexpected Codex manager agent: nothing changed." >&2; exit 5; }
for id in $agent $codex_agent; do
    if getent passwd "nxbridge-$id" >/dev/null; then
        [[ $(id -u "nxbridge-$id") = $((61000 + id)) ]] || { echo "nxbridge-$id has an unexpected uid: nothing changed." >&2; exit 5; }
    fi
done
# Changes (each idempotent).
bash ./bridge-accounts.sh grok-registrar
for id in $agent $codex_agent; do bash ./bridge-accounts.sh worker "$id"; done
[[ -n $current ]] || db -e "INSERT INTO bridge_grok_holder(singleton,login_name) VALUES(1,'$key')"
[[ $(db -e "SELECT login_name FROM bridge_grok_holder WHERE singleton=1") = "$key" ]] || { echo "Holder row not recorded." >&2; exit 6; }
echo "grok_bridge_holder $key workers nxbridge-$agent${codex_agent:+ nxbridge-$codex_agent} registrar ok"
