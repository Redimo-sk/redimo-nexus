#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Root only. R2-P132: switch an installation whose Grok holder is pinned in /etc/redimo-nexus/bridge-launcher.json
# (connection, thread, work written by hand) to the assigned shape the product uses: the holder stays in /etc, the
# connection and the system thread come from the database (owner_grok_bridge_bind, bridge_grok_context).
# Off by default:
#   prechod-grok-dynamicky.sh plan                 read only: checks and prints what would change (default)
#   prechod-grok-dynamicky.sh zapnut               binds the pinned connection, rewrites the Grok object, restarts the launcher
#   prechod-grok-dynamicky.sh navrat ZALOHA        puts the given backup of bridge-launcher.json back, restarts the launcher
# No new sign-in: account and owner_state (the holder's persistent profile) stay the same. Nothing is deleted.
# Needs install-grok-bridge.sh (holder row) and the console DB user nexus-console (the bind runs as the console).
set -euo pipefail
[[ $EUID = 0 ]] || { echo "Run as root." >&2; exit 2; }
mode=${1:-plan}; socket=/run/mysqld/mysqld.sock
config=/etc/redimo-nexus/bridge-launcher.json; unit=redimo-nexus-grok-bridge-launcher.service
db() { mariadb --no-defaults --protocol=socket --socket="$socket" -BN nexus "$@"; }
restart_and_watch() {
    local since; since=$(date -u '+%Y-%m-%d %H:%M:%S')
    systemctl restart "$unit"
    for _ in $(seq 90); do
        if journalctl -u "$unit" --since "$since UTC" -o cat --no-pager | grep -Eq '"event":"(cycle_registered|holder_waiting|holder_mismatch|cycle_unavailable)"'; then break; fi
        sleep 1
    done
    journalctl -u "$unit" --since "$since UTC" -o cat --no-pager | grep -Eo '"event":"[a-z_]+"' | sort | uniq -c
}
if [[ $mode = navrat ]]; then
    backup=${2:?"navrat needs the backup file"}
    [[ -f $backup && ! -L $backup && $(stat -c %u "$backup") = 0 && $backup = "$config".pred-* ]] || { echo "Not a backup of $config." >&2; exit 4; }
    install -m 0644 -o root -g root -- "$backup" "$config.new" && mv -- "$config.new" "$config"
    echo "navrat: $backup restored"; restart_and_watch; exit 0
fi
[[ $mode = plan || $mode = zapnut ]] || { echo "Usage: prechod-grok-dynamicky.sh plan|zapnut|navrat ZALOHA" >&2; exit 2; }
[[ -f $config && ! -L $config && $(stat -c %u "$config") = 0 && $(( 8#$(stat -c %a "$config") & 022 )) = 0 ]] || { echo "Unsafe or missing $config." >&2; exit 4; }
read -r holder cid thread < <(python3 -I -c 'import json,sys
items=[i for i in json.load(open(sys.argv[1]))["holders"] if isinstance(i,dict) and i.get("provider")=="grok"]
i=items[0] if len(items)==1 else {}
print(i.get("name","-"),i.get("connection","-"),i.get("thread","-"))' "$config")
[[ $holder != - ]] || { echo "No single Grok holder object." >&2; exit 4; }
if [[ $cid = - && $thread = - ]]; then echo "already_assigned $holder: nothing to do"; exit 0; fi
[[ $cid =~ ^[0-9a-f-]{36}$ && $thread =~ ^[1-9][0-9]*$ ]] || { echo "Pinned object is incomplete." >&2; exit 4; }
key="$holder-grok"
[[ $(db -e "SELECT login_name FROM bridge_grok_holder WHERE singleton=1" 2>/dev/null) = "$key" ]] || { echo "Run install-grok-bridge.sh first (holder row $key)." >&2; exit 5; }
selected=$(db -e "SELECT c.connection_id FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id AND c.agent_id=s.agent_id
 WHERE c.access_mode='subscription' AND BINARY c.access_method='grok_device'")
[[ $selected = "$cid" ]] || { echo "The selected Grok connection is not the pinned one: nothing changed." >&2; exit 5; }
canonical=$(db -e "SELECT thread_id FROM owner_canonical_project_thread")
[[ $canonical = "$thread" ]] || { echo "The pinned thread is not the system thread ($canonical): nothing changed." >&2; exit 5; }
reporter=$(db -e "SELECT reporter FROM readiness_connection WHERE connection_id='$cid'")
[[ $reporter = nexus-console ]] || { echo "The selection was not made by the console (reporter $reporter): nothing changed." >&2; exit 5; }
echo "plan: holder=$holder connection=$cid thread=$thread launch=$(db -e "SELECT COUNT(*) FROM bridge_grok_launch WHERE login_name='$key' AND connection_id='$cid' AND thread_id=$thread")"
echo "plan: the Grok object loses connection, thread and work; account and owner_state stay; $unit restarts"
[[ $mode = zapnut ]] || exit 0
result=$(runuser -u nexus-console -- mariadb --no-defaults --protocol=socket --socket="$socket" -BN nexus -e "CALL owner_grok_bridge_bind('$cid')" | tail -1)
[[ $result = bound ]] || { echo "bind: $result: nothing changed in $config." >&2; exit 6; }
backup="$config.pred-$(date -u +%Y%m%dT%H%M%SZ)"
install -m 0644 -o root -g root -- "$config" "$backup"
python3 -I -c 'import json,sys
doc=json.load(open(sys.argv[1]))
for i in doc["holders"]:
    if isinstance(i,dict) and i.get("provider")=="grok":
        for k in ("connection","thread","work"): i.pop(k,None)
open(sys.argv[2],"w").write(json.dumps(doc,separators=(",",":"))+"\n")' "$config" "$config.new"
chown root:root "$config.new"; chmod 0644 "$config.new"; mv -- "$config.new" "$config"
echo "zapnut: bound; backup $backup"
restart_and_watch
