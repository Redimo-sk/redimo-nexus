#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Schema runner test on real MariaDB. Run as root in a throwaway Ubuntu 24.04 with mariadb-server,
# python3-pymysql and no network (tools/test-schema-migrations-docker.sh prepares one).
# The server uses the character set of Ubuntu 24.04 (utf8mb4, utf8mb4_general_ci) and a ROW binary log.
# Usage: test-schema-migrations.sh OLD_FOUNDATION_DIR NEW_FOUNDATION_DIR
#   OLD = the installer tree of the previous release (before the runner), NEW = the candidate.
# Checks: (1) only the new clean installation has the scoped recipient guard; (2) a second
# apply changes nothing; (3) a changed unit file and a changed register row stop the runner;
# (4) the unannounced contract refuses legacy adoption before any schema change; (5) an appended expand unit is applied
# once and the previous release still reads and writes over the new schema; (6) a failed unit blocks
# further runs until the backup is restored.
set -uo pipefail
[[ $EUID = 0 && $# = 2 && -f $1/init-owner-db.sh && -f $2/nexus_migrate.py ]] || { echo "usage: $0 OLD NEW (as root)"; exit 2; }
OLD=$(realpath "$1"); NEW=$(realpath "$2")
W=$(mktemp -d /tmp/nexus-migrate-test.XXXXXX); chmod 0755 "$W"
fail=0; pids=()
ok()  { echo "OK   $*"; }
bad() { echo "FAIL $*"; fail=1; }
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null; wait "$p" 2>/dev/null; done; rm -rf -- "$W"; }
trap cleanup EXIT
getent passwd nexus-console >/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin nexus-console
start_db() {  # $1 name -> socket path in $SOCK (not in a subshell: the server must outlive this call)
    local d=$W/$1; mkdir -m 0755 "$d"; chown mysql: "$d"
    mariadb-install-db --no-defaults --user=mysql --datadir="$d/data" >"$d/install.log" 2>&1 || { tail -5 "$d/install.log" >&2; return 1; }
    mariadbd --no-defaults --user=mysql --datadir="$d/data" --socket="$d/db.sock" --pid-file="$d/db.pid" \
        --skip-networking --character-set-server=utf8mb4 --collation-server=utf8mb4_general_ci \
        --log-bin="$d/binlog" --binlog-format=ROW --server-id=1 --log-error="$d/error.log" &
    pids+=($!)
    for _ in $(seq 1 100); do mariadb --no-defaults --socket="$d/db.sock" -N -e 'SELECT 1' >/dev/null 2>&1 && break; sleep .2; done
    [[ -S $d/db.sock ]] || { tail -5 "$d/error.log" >&2; return 1; }
    chmod 0777 "$d/db.sock"
    SOCK=$d/db.sock
}
mig() { python3 -I -B "$NEW/nexus_migrate.py" "$@"; }
pkg() {  # copy an installer tree so that its SHA256SUMS stays valid after edits
    rm -rf "$2"; cp -a "$1" "$2"
}
resum() { (cd "$1" && sha256sum $(ls | grep -v '^SHA256SUMS$' | LC_ALL=C sort) > SHA256SUMS); }
APP_PYTHON=${APP_PYTHON:-python3}  # the application needs the Python of Ubuntu 24.04 (3.12) or 3.11
owner_state() {  # $1 foundation dir, $2 socket: the application of that release reads the owner state
    runuser -u nexus-console -- env PYTHONPATH=/usr/lib/python3/dist-packages "$APP_PYTHON" -B -c 'import sys;sys.path.insert(0,sys.argv[1]);from maria_owner import OwnerStore;s=OwnerStore(sys.argv[2]).state();assert isinstance(s,dict) and s, s' "$1" "$2"
}
app_schema() {  # $1 foundation dir, $2 socket: the service's own verdict on the schema
    runuser -u nexus-console -- env PYTHONPATH=/usr/lib/python3/dist-packages "$APP_PYTHON" -B -c 'import sys;sys.path.insert(0,sys.argv[1]);from maria_owner import OwnerStore;print(OwnerStore(sys.argv[2]).schema_state()["state"])' "$1" "$2"
}
app_gate() {  # $1 foundation dir, $2 socket: "<state> open|closed" as the service decides before any read or write
    runuser -u nexus-console -- env PYTHONPATH=/usr/lib/python3/dist-packages "$APP_PYTHON" -B -c '
import sys; sys.path.insert(0, sys.argv[1])
from maria_owner import OwnerStore, SchemaNotVerified
s = OwnerStore(sys.argv[2]); state = s.schema_status()["state"]
try:
    with s.cursor() as cur:
        cur.execute("SELECT 1")
    print(state, "open")
except SchemaNotVerified:
    print(state, "closed")' "$1" "$2"
}
fp_equal() {  # $1 $2 fingerprint JSON
    python3 -c 'import json,sys;a,b=json.loads(sys.argv[1]),json.loads(sys.argv[2]);d=[k for k in sorted(set(a["parts"])|set(b["parts"])) if a["parts"].get(k)!=b["parts"].get(k)];print(" ".join(d) or "same");sys.exit(1 if d else 0)' "$1" "$2"
}
echo "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) server=$(mariadbd --version | cut -d' ' -f4)"
mig check >/dev/null && ok "offline check of the candidate manifest" || bad "offline check: $(mig check | grep FAIL | head -3)"

start_db old || exit 1; SA=$SOCK
start_db new || exit 1; SB=$SOCK
(cd "$OLD" && sh ./init-owner-db.sh "$SA" nexus-console >/dev/null) && ok "clean installation, previous release" || bad "previous release install"
(cd "$NEW" && sh ./init-owner-db.sh "$SB" nexus-console >/dev/null) && ok "clean installation through the runner" || bad "runner install"
FA=$(mig fingerprint --socket "$SA"); FB=$(mig fingerprint --socket "$SB")
guard="SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='nexus' AND TRIGGER_NAME='m3_shadow_recipient_scope'"
[[ $(mariadb --no-defaults --socket="$SA" -N -e "$guard") = 0 && $(mariadb --no-defaults --socket="$SB" -N -e "$guard") = 1 ]] && ok "only the new clean installation has the recipient contract" || bad "unexpected trigger state"
n=$(mariadb --no-defaults --socket="$SB" -N -e "SELECT CONCAT(COUNT(*),' ',SUM(state='applied'),' ',COUNT(DISTINCT release_rev)) FROM nexus.schema_migration")
units=$(python3 -c 'import json,sys;print(len(json.load(open(sys.argv[1]))["units"]))' "$NEW/schema-migrations.json")
[[ $n = "$units $units 1" ]] && ok "register: $units units applied under one release" || bad "register rows: $n (manifest $units)"

out=$(mig apply --socket "$SB" 2>&1) && [[ $out = "applied 0 units" ]] && ok "second apply changes nothing" || bad "second apply: $out"
[[ $(mig status --socket "$SB") = '{"reasons": [], "state": "ok"}' ]] && ok "status ok" || bad "status: $(mig status --socket "$SB")"
[[ $(app_schema "$NEW" "$SB") = ok ]] && ok "the service reads the register: ok" || bad "service verdict: $(app_schema "$NEW" "$SB" 2>&1 | tail -1)"
[[ $(fp_equal "$FB" "$(mig fingerprint --socket "$SB")") = same ]] && ok "fingerprint unchanged after the second apply" || bad "second apply changed the schema"

T=$W/tampered; pkg "$NEW" "$T"; printf '\n-- edited\n' >> "$T/owner-chat.sql"
out=$(python3 -I -B "$T/nexus_migrate.py" apply --socket "$SB" 2>&1); [[ $? = 1 && $out = *"SHA-256 differs"* ]] && ok "a changed unit file stops the runner" || bad "changed file: $out"
mariadb --no-defaults --socket="$SB" -e "UPDATE nexus.schema_migration SET sha256=REPEAT('0',64) WHERE unit_id='0002'"
out=$(mig apply --socket "$SB" 2>&1); [[ $? = 1 && $out = *"differs from the recorded one"* ]] && ok "a register row that differs from the manifest stops the runner" || bad "register drift: $out"
[[ $(mig status --socket "$SB") = *incompatible* ]] && ok "status reports incompatible" || bad "status after drift"
[[ $(app_schema "$NEW" "$SB") = incompatible ]] && ok "the service sees the incompatible schema and stops before writing" || bad "service verdict after drift: $(app_schema "$NEW" "$SB" 2>&1 | tail -1)"
mariadb --no-defaults --socket="$SB" -e "UPDATE nexus.schema_migration SET sha256='$(sha256sum "$NEW/owner-chat.sql" | cut -c1-64)' WHERE unit_id='0002'"

out=$(mig adopt --socket "$SA" --installed "$OLD" 2>&1)
[[ $? = 1 && $out = *'0026 requires a separately approved fenced upgrade'* ]] && ok "adoption is refused before contract execution" || bad "unexpected adoption result: $out"
diff=$(fp_equal "$FA" "$(mig fingerprint --socket "$SA")") && ok "refusal leaves the schema unchanged" || bad "adoption changed: $diff"
[[ $(mariadb --no-defaults --socket="$SA" -N -e "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='schema_migration'") = 0 ]] && ok "refusal did not create a migration register" || bad "unexpected migration register"

N2=$W/next; pkg "$NEW" "$N2"
cat > "$N2/probe-expand.sql" <<'SQL'
USE nexus;
CREATE TABLE IF NOT EXISTS migrate_probe (id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY, note VARCHAR(40) NULL) ENGINE=InnoDB;
ALTER TABLE owner_thread ADD COLUMN IF NOT EXISTS migrate_probe_flag TINYINT(1) NOT NULL DEFAULT 0;
SQL
python3 - "$N2" <<'PY'
import hashlib, json, sys
from pathlib import Path
d = Path(sys.argv[1]); m = json.loads((d / "schema-migrations.json").read_text())
m["units"].append({"id": "%04d" % (max(int(u["id"]) for u in m["units"]) + 1), "file": "probe-expand.sql", "kind": "expand",
                   "sha256": hashlib.sha256((d / "probe-expand.sql").read_bytes()).hexdigest(),
                   "rollback": "the previous release does not use the new table or column"})
(d / "schema-migrations.json").write_text(json.dumps(m, indent=1) + "\n")
PY
resum "$N2"
out=$(python3 -I -B "$N2/nexus_migrate.py" check --previous "$NEW/schema-migrations.json" 2>&1) && ok "next release is compatible with the candidate" || bad "compatibility: $out"
[[ $(app_schema "$N2" "$SB") = upgrade_pending ]] && ok "a newer service on an older registered schema waits for the upgrade" || bad "newer service on older schema: $(app_schema "$N2" "$SB" 2>&1 | tail -1)"
out=$(python3 -I -B "$N2/nexus_migrate.py" apply --socket "$SB" --release "$(sha256sum "$N2/SHA256SUMS" | cut -c1-64)" 2>&1) && [[ $out = "applied 1 units: "* ]] && ok "upgrade applies only the new expand unit" || bad "upgrade: $out"
[[ $(mig status --socket "$SB") = '{"reasons": [], "state": "ok"}' ]] && ok "previous release sees a compatible newer schema" || bad "older status: $(mig status --socket "$SB")"
[[ $(app_schema "$NEW" "$SB") = ok ]] && ok "the previous service accepts the newer expand-only schema" || bad "previous service verdict: $(app_schema "$NEW" "$SB" 2>&1 | tail -1)"
# MariaDB answers 1142, not 1146, for a table the account has no grant on, also when it does not exist: the service
# cannot tell a missing register from a hidden one, so both are 'unverifiable' and neither opens the store.
[[ $(app_schema "$N2" "$SA") = unverifiable ]] && ok "a newer service on an installation without the register cannot verify it" || bad "newer service on the unregistered installation: $(app_schema "$N2" "$SA" 2>&1 | tail -1)"
# The service opens reads and writes only when the register proves a schema of this release (review of 866118972).
[[ $(app_gate "$NEW" "$SB") = "ok open" ]] && ok "service gate: a registered schema of this release opens the store" || bad "gate on the registered schema: $(app_gate "$NEW" "$SB" 2>&1 | tail -1)"
[[ $(app_gate "$NEW" "$SA") = "unverifiable closed" ]] && ok "service gate: the installation of the release before the runner (32 units, no register) stays closed" || bad "gate on the old schema: $(app_gate "$NEW" "$SA" 2>&1 | tail -1)"
mariadb --no-defaults --socket="$SB" -e "REVOKE SELECT ON nexus.schema_migration FROM nexus_owner_console"
[[ $(app_gate "$NEW" "$SB") = "unverifiable closed" ]] && ok "service gate: a register the service may not read keeps it closed (not taken for an old schema)" || bad "gate without SELECT: $(app_gate "$NEW" "$SB" 2>&1 | tail -1)"
mariadb --no-defaults --socket="$SB" -e "GRANT SELECT ON nexus.schema_migration TO nexus_owner_console"
late=$(mktemp -u /tmp/gate-late-XXXXXX.sock)
out=$(runuser -u nexus-console -- env PYTHONPATH=/usr/lib/python3/dist-packages "$APP_PYTHON" -B -c '
import os, sys; sys.path.insert(0, sys.argv[1])
import maria_owner
maria_owner.SCHEMA_RETRY = 0
s = maria_owner.OwnerStore(sys.argv[3]); first = s.schema_status()["state"]
try:
    with s.cursor() as cur:
        cur.execute("SELECT 1")
    first += " open"
except maria_owner.SchemaNotVerified:
    first += " closed"
os.symlink(sys.argv[2], sys.argv[3])  # the database becomes reachable after the start
with s.cursor() as cur:
    cur.execute("SELECT 1")
print(first, "->", s.schema_status()["state"], "open")' "$NEW" "$SB" "$late" 2>&1); rm -f "$late"
[[ $out = "unavailable closed -> ok open" ]] && ok "service gate: unreachable at the start keeps it closed, the later check opens it" || bad "gate across a late database: $out"
# R7 V3 (zmiešané-1 finding 1, oprava-ostatné finding 1): in one OwnerStore process (coprocess GATE), after a
# successful check and with no full re-check due, a changed or missing register and another database behind the same
# socket close the next operation at once. gate_op runs in this shell (not in $(...), where the coprocess descriptors
# are not guaranteed): it writes a numbered request and accepts only the answer with that number from the process
# that announced itself, so every step provably went through OwnerStore. The server cuts GROUP_CONCAT at 1024 B
# meanwhile (zmiešané-1 finding 1): a change of the last unit of a register longer than that must still close.
gate_op() {
    local n=$((++gate_ops)) a_n a_pid a_state a_rows
    if echo "op $n" >&"${GATE[1]}" && read -r -t 30 a_n a_pid a_state a_rows <&"${GATE[0]}" \
            && [[ $a_n = "$n" && $a_pid = "$gate_pid" && ( $a_state = closed || $a_rows -gt 0 ) ]]; then
        gate_done=$((gate_done+1)); seq_bound+="${seq_bound:+ }$a_state"
    else
        seq_bound+="${seq_bound:+ }none"
    fi
}
gate_run() {  # $1 foundation dir -> $seq_bound, $gate_ops, $gate_done, $gate_proc ("nexus-console <pid>" when verified)
    local link; link=$(mktemp -u /tmp/gate-bound-XXXXXX.sock); ln -s "$SB" "$link"
    seq_bound="" gate_ops=0 gate_done=0 gate_pid="" gate_proc=""
    coproc GATE { runuser -u nexus-console -- env PYTHONPATH=/usr/lib/python3/dist-packages "$APP_PYTHON" -B -u -c '
import os, sys; sys.path.insert(0, sys.argv[1])
import maria_owner
maria_owner.SCHEMA_REFRESH = 3600
s = maria_owner.OwnerStore(sys.argv[2])
print("ready", os.getpid(), flush=True)
for line in sys.stdin:
    n = line.split()[1]
    try:
        with s.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM schema_migration")
            rows = cur.fetchone()["n"]
        print(n, os.getpid(), "open", rows, flush=True)
    except maria_owner.SchemaNotVerified:
        print(n, os.getpid(), "closed", 0, flush=True)
    except maria_owner.DatabaseUnavailable:
        print(n, os.getpid(), "error", 0, flush=True)' "$1" "$link" 2>&1; }
    local tag pid; read -r -t 30 tag pid <&"${GATE[0]}"
    # the announced process is the service's Python, run by the service account, below this coprocess
    if [[ $tag = ready && -d /proc/$pid ]] && [[ $(stat -c %U "/proc/$pid") = nexus-console ]]; then
        local p=$pid i; for i in 1 2 3 4; do p=$(awk '/^PPid:/{print $2}' "/proc/$p/status"); [[ $p = "$GATE_PID" ]] && { gate_pid=$pid; break; }; done
    fi
    mariadb --no-defaults --socket="$SB" -e "SET GLOBAL group_concat_max_len=1024"
    gate_op
    mariadb --no-defaults --socket="$SB" nexus -e "CREATE TABLE gate_register_copy AS SELECT * FROM schema_migration;
      UPDATE schema_migration SET sha256=REPEAT('0',64) WHERE seq=(SELECT MIN(seq) FROM gate_register_copy)"
    gate_op
    mariadb --no-defaults --socket="$SB" nexus -e "UPDATE schema_migration m JOIN gate_register_copy c ON c.unit_id=m.unit_id SET m.sha256=c.sha256"
    gate_op
    mariadb --no-defaults --socket="$SB" nexus -e "UPDATE schema_migration SET sha256=REPEAT('0',64) WHERE seq=(SELECT MAX(seq) FROM gate_register_copy)"
    gate_op
    mariadb --no-defaults --socket="$SB" nexus -e "UPDATE schema_migration m JOIN gate_register_copy c ON c.unit_id=m.unit_id SET m.sha256=c.sha256"
    gate_op
    # R7 V3 cielená kontrola, blokujúci 1: sessions return at most as many rows as the approved register holds,
    # then the register gains a unit; the read must not stop at the old length.
    local units; units=$(mariadb --no-defaults --socket="$SB" -N nexus -e "SELECT COUNT(*) FROM schema_migration")
    mariadb --no-defaults --socket="$SB" -e "SET GLOBAL sql_select_limit=$units"
    gate_op
    mariadb --no-defaults --socket="$SB" nexus -e "INSERT INTO schema_migration (unit_id,seq,file_name,sha256,kind,state,release_rev,started_at,finished_at,applied_by)
      SELECT '9999',seq+1,file_name,sha256,kind,state,release_rev,started_at,finished_at,applied_by FROM gate_register_copy WHERE seq=(SELECT MAX(seq) FROM gate_register_copy)"
    gate_op
    mariadb --no-defaults --socket="$SB" nexus -e "DELETE FROM schema_migration WHERE unit_id='9999'"
    gate_op
    mariadb --no-defaults --socket="$SB" -e "SET GLOBAL sql_select_limit=DEFAULT"
    gate_select_limit=$units
    mariadb --no-defaults --socket="$SB" nexus -e "RENAME TABLE schema_migration TO schema_migration_gone"
    gate_op
    mariadb --no-defaults --socket="$SB" nexus -e "RENAME TABLE schema_migration_gone TO schema_migration; DROP TABLE gate_register_copy"
    gate_op
    ln -sfn "$SA" "$link"   # another database behind the same socket path
    gate_op
    ln -sfn "$SB" "$link"
    gate_op
    mariadb --no-defaults --socket="$SB" -e "SET GLOBAL group_concat_max_len=DEFAULT"
    [[ -n $gate_pid ]] && gate_proc="nexus-console $gate_pid"
    exec {GATE[1]}>&-; wait "$GATE_PID" 2>/dev/null; rm -f "$link"
}
glen=$(mariadb --no-defaults --socket="$SB" -N nexus -e "SELECT SUM(LENGTH(CONCAT_WS(':',unit_id,seq,file_name,sha256,kind,state))+1) FROM schema_migration")
(( glen > 1024 )) && ok "the register serialises to $glen B, over a GROUP_CONCAT limit of 1024 B" || bad "register too short for the cut check: $glen"
gate_expect="open closed open closed open open closed open closed open closed open"
gate_run "$NEW"
[[ $seq_bound = "$gate_expect" ]] && ok "service gate: changed first or last unit (GROUP_CONCAT cut at 1024 B), a unit beyond sql_select_limit=$gate_select_limit, missing register and another database close the next operation at once (no window); the matching database reopens" || bad "gate bound to the database: $seq_bound"
[[ -n $gate_proc && $gate_done = 12 && $gate_ops = 12 ]] && ok "service gate: all 12 operations went to and came back from one OwnerStore process ($gate_proc)" || bad "gate steps through OwnerStore: done=$gate_done/$gate_ops proc='$gate_proc'"
# Mutation: a store that does not close once open must fail the same sequence (the check is not vacuous).
pkg "$NEW" "$W/gate-mutant"
sed -i 's/            if current is None or current != verified:/            if current is None:/' "$W/gate-mutant/maria_owner.py"
if grep -q '            if current is None:$' "$W/gate-mutant/maria_owner.py"; then
    gate_run "$W/gate-mutant"
    # all 12 answers from one process, as in the main run, and the mutant differs exactly where a change must close
    read -ra want <<< "$gate_expect"; read -ra got <<< "$seq_bound"; diverge=""
    for i in "${!want[@]}"; do [[ ${got[$i]:-none} != "${want[$i]}" ]] && diverge+="${diverge:+ }$((i+1))"; done
    [[ -n $gate_proc && $gate_done = 12 && $gate_ops = 12 && $seq_bound = "open open open open open open open open closed open closed open" && $diverge = "2 4 7" ]] \
        && ok "service gate mutation: a store that stays open after a change fails the sequence at steps $diverge (first unit, last unit, unit beyond the limit), 12 answers from $gate_proc" \
        || bad "gate mutation: done=$gate_done/$gate_ops proc='$gate_proc' sequence '$seq_bound' differs at '$diverge'"
else
    bad "gate mutation could not be applied"
fi
# R7 V3 (zmiešané-1 finding 2): the register changes between the rows compare() approves and the digest of the
# check, in a session with READ COMMITTED. The check must not store the digest of the other register as verified.
coproc RC { runuser -u nexus-console -- env PYTHONPATH=/usr/lib/python3/dist-packages "$APP_PYTHON" -B -u -c '
import os, sys; sys.path.insert(0, sys.argv[1])
import pymysql, maria_owner
maria_owner.SCHEMA_REFRESH = 3600
connect, isolation = pymysql.connect, []
def read_committed(*a, **k):
    c = connect(*a, **k)
    with c.cursor() as cur:
        cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cur.execute("SELECT @@session.tx_isolation AS i")
        isolation[:] = [cur.fetchone()["i"]]
    return c
pymysql.connect = read_committed
execute, paused = pymysql.cursors.Cursor.execute, []
def between(self, query, args=None):
    done = execute(self, query, args)
    if not paused and "schema_migration" in query:  # first read of the register: the full check, rows fetched
        paused.append(1)
        print("pause", isolation[0], flush=True)
        sys.stdin.readline()
    return done
pymysql.cursors.Cursor.execute = between
s = maria_owner.OwnerStore(sys.argv[2])
for line in iter(sys.stdin.readline, ""):
    try:
        with s.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM schema_migration")
        print("open", flush=True)
    except maria_owner.SchemaNotVerified:
        print("closed", flush=True)' "$NEW" "$SB" 2>&1; }
echo op >&"${RC[1]}"; read -r -t 30 p_tag p_iso <&"${RC[0]}"
mariadb --no-defaults --socket="$SB" nexus -e "CREATE TABLE gate_register_copy AS SELECT * FROM schema_migration;
  UPDATE schema_migration SET sha256=REPEAT('0',64) WHERE seq=(SELECT MAX(seq) FROM gate_register_copy)"
echo go >&"${RC[1]}"; read -r -t 30 rc_first <&"${RC[0]}"
mariadb --no-defaults --socket="$SB" nexus -e "UPDATE schema_migration m JOIN gate_register_copy c ON c.unit_id=m.unit_id SET m.sha256=c.sha256; DROP TABLE gate_register_copy"
echo op >&"${RC[1]}"; read -r -t 30 rc_second <&"${RC[0]}"
exec {RC[1]}>&-; wait "$RC_PID" 2>/dev/null
[[ "$p_tag $p_iso" = "pause READ-COMMITTED" && "$rc_first $rc_second" = "closed open" ]] && ok "service gate: a register changed between the approved read and the digest (READ COMMITTED) is not stored as verified; the unchanged register opens again" || bad "gate across a register change during the check: '$p_tag $p_iso' -> ${rc_first:-none} ${rc_second:-none}"
# R7 V3 cielená kontrola, blokujúci 2: the check on the operation's own connection, under READ COMMITTED. Before
# it the register differs from the verified one; right after its first read of the identity the server identity
# changes and the register is restored. Identity and register must come from one moment: the operation closes.
coproc ID { runuser -u nexus-console -- env PYTHONPATH=/usr/lib/python3/dist-packages "$APP_PYTHON" -B -u -c '
import sys; sys.path.insert(0, sys.argv[1])
import pymysql, maria_owner
maria_owner.SCHEMA_REFRESH = 3600
connect, isolation = pymysql.connect, []
def read_committed(*a, **k):
    c = connect(*a, **k)
    with c.cursor() as cur:
        cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cur.execute("SELECT @@session.tx_isolation AS i")
        isolation[:] = [cur.fetchone()["i"]]
    return c
pymysql.connect = read_committed
execute, armed = pymysql.cursors.Cursor.execute, []
def between(self, query, args=None):
    done = execute(self, query, args)
    if armed and "instance_identity" in query:  # the first read of the identity in an armed operation
        armed.clear()
        print("pause", isolation[0], flush=True)
        sys.stdin.readline()
    return done
pymysql.cursors.Cursor.execute = between
s = maria_owner.OwnerStore(sys.argv[2])
for line in iter(sys.stdin.readline, ""):
    if line.strip() == "armed":
        armed.append(1)
    try:
        with s.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM schema_migration")
        print("open", flush=True)
    except maria_owner.SchemaNotVerified:
        print("closed", flush=True)' "$NEW" "$SB" 2>&1; }
server_id=$(mariadb --no-defaults --socket="$SB" -N -e "SELECT @@server_id")
echo op >&"${ID[1]}"; read -r -t 30 id_first <&"${ID[0]}"
mariadb --no-defaults --socket="$SB" nexus -e "CREATE TABLE gate_register_copy AS SELECT * FROM schema_migration;
  UPDATE schema_migration SET sha256=REPEAT('0',64) WHERE seq=(SELECT MAX(seq) FROM gate_register_copy)"
echo armed >&"${ID[1]}"; read -r -t 30 i_tag i_iso <&"${ID[0]}"
mariadb --no-defaults --socket="$SB" nexus -e "SET GLOBAL server_id=$((server_id + 77));
  UPDATE schema_migration m JOIN gate_register_copy c ON c.unit_id=m.unit_id SET m.sha256=c.sha256; DROP TABLE gate_register_copy"
echo go >&"${ID[1]}"; read -r -t 30 id_second <&"${ID[0]}"
mariadb --no-defaults --socket="$SB" -e "SET GLOBAL server_id=$server_id"
echo op >&"${ID[1]}"; read -r -t 30 id_third <&"${ID[0]}"
exec {ID[1]}>&-; wait "$ID_PID" 2>/dev/null
[[ "$i_tag $i_iso" = "pause READ-COMMITTED" && "$id_first $id_second $id_third" = "open closed open" ]] && ok "service gate: identity and register of the operation's check come from one moment (READ COMMITTED, change between the reads closes); the matching database reopens" || bad "gate across a change between identity and register: '$i_tag $i_iso' -> ${id_first:-none} ${id_second:-none} ${id_third:-none}"
owner_state "$NEW" "$SB" && ok "previous release reads the owner state over the newer schema" || bad "previous release over newer schema"
owner_state "$OLD" "$SB" && ok "release before the runner reads the owner state over the newer schema" || bad "oldest release over newer schema"

F=$W/broken; pkg "$N2" "$F"
printf 'USE nexus;\nCREATE TABLE IF NOT EXISTS migrate_probe_two (id INT PRIMARY KEY) ENGINE=InnoDB;\nTHIS IS NOT SQL;\n' > "$F/probe-broken.sql"
python3 - "$F" <<'PY'
import hashlib, json, sys
from pathlib import Path
d = Path(sys.argv[1]); m = json.loads((d / "schema-migrations.json").read_text())
m["units"].append({"id": "%04d" % (max(int(u["id"]) for u in m["units"]) + 1), "file": "probe-broken.sql", "kind": "expand",
                   "sha256": hashlib.sha256((d / "probe-broken.sql").read_bytes()).hexdigest(), "rollback": "restore"})
(d / "schema-migrations.json").write_text(json.dumps(m, indent=1) + "\n")
PY
resum "$F"
out=$(python3 -I -B "$F/nexus_migrate.py" apply --socket "$SB" 2>&1); [[ $? = 1 ]] && ok "a failing unit stops the upgrade" || bad "broken unit applied: $out"
st=$(mariadb --no-defaults --socket="$SB" -N -e "SELECT state FROM nexus.schema_migration WHERE file_name='probe-broken.sql'")
[[ $st = failed ]] && ok "the failed unit is recorded as failed" || bad "failed unit state: $st"
out=$(python3 -I -B "$N2/nexus_migrate.py" apply --socket "$SB" 2>&1); [[ $? = 1 && $out = *"restore the backup"* ]] && ok "a failed unit blocks further runs until restore" || bad "after failure: $out"
# Part 2: audit chain, audit triggers, roles, instance identity (findings B-13, B-20). Synthetic values only.
start_db audit || exit 1; SD=$SOCK
(cd "$NEW" && sh ./init-owner-db.sh "$SD" nexus-console >/dev/null) || bad "install for the audit checks"
TOOLS=${TOOLS:-$(dirname "$(realpath "$0")")}
out=$(python3 -I "$TOOLS/gen_audit_triggers.py" "$SD" --check --file "$NEW/audit-triggers.sql") && ok "audit-triggers.sql matches the installed schema" || bad "generator: $out"
q()  { mariadb --no-defaults --socket="$SD" -N --batch nexus -e "$1"; }
cq() { runuser -u nexus-console -- mariadb --no-defaults --socket="$SD" -N --batch nexus -e "$1"; }
q "SET @nexus_actor='fixture-owner', @nexus_origin='console', @nexus_request_id='req-k3'; UPDATE owner_thread SET title=CONCAT(COALESCE(title,''),' x') WHERE thread_key='first'"
[[ $(q "SELECT COUNT(*) FROM audit_pending WHERE audit_id IS NULL AND action='owner_thread.update' AND request_id='req-k3'") = 1 ]] && ok "an owner write leaves a pending audit row in its own transaction" || bad "pending audit row missing"
[[ $(cq "SELECT state FROM audit_health") = ok ]] && ok "audit health ok while the pending row is fresh" || bad "health before sealing: $(q 'SELECT * FROM audit_health')"
cq "CALL audit_seal()" >/dev/null && ok "the console role seals pending rows into the chain" || bad "console audit_seal"
row=$(q "SELECT CONCAT_WS('|', origin, actor_ref, action, object_type, request_id, result, detail_json) FROM audit_log ORDER BY id DESC LIMIT 1")
[[ $row = 'console|fixture-owner|owner_thread.update|owner_thread|req-k3|ok|{"op":"update","changed":["title"]}' ]] && ok "the sealed audit row has the column names and no values" || bad "audit row: $row"
q "SET @nexus_request_id='req-rollback'; START TRANSACTION; UPDATE owner_thread SET title='rolled back' WHERE thread_key='first'; ROLLBACK"
[[ $(q "SELECT COUNT(*) FROM audit_pending WHERE request_id='req-rollback'") = 0 ]] && ok "a rolled-back write leaves no audit row" || bad "rolled-back write left an audit row"
# Case c of the trigger rule: a failed audit row never refuses the write; it is recorded and raises the alarm.
q "CREATE TRIGGER probe_audit_fail BEFORE INSERT ON audit_pending FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='probe audit failure'"
q "SET @nexus_request_id='req-gap'; UPDATE owner_thread SET title='kept although the audit failed' WHERE thread_key='first'" && [[ $(q "SELECT title FROM owner_thread WHERE thread_key='first'") = 'kept although the audit failed' ]] && ok "a write whose audit row fails still commits" || bad "write with a failed audit row"
gap=$(q "SELECT CONCAT_WS(' ', table_name, op, request_id, error_code) FROM audit_gap ORDER BY id DESC LIMIT 1")
[[ $gap = 'owner_thread update req-gap 1644' ]] && ok "the failed audit row is recorded in audit_gap" || bad "gap row: $gap"
[[ $(cq "SELECT state FROM audit_health") = alarm && $(cq "SELECT open_gaps FROM audit_health") = 1 ]] && ok "the open gap raises the audit health alarm the console reads" || bad "health with a gap: $(q 'SELECT * FROM audit_health')"
q "DROP TRIGGER probe_audit_fail"
for code in 1213:40001 1205:HY000; do
    q "CREATE TRIGGER probe_audit_conflict BEFORE INSERT ON audit_pending FOR EACH ROW SIGNAL SQLSTATE '${code#*:}' SET MYSQL_ERRNO=${code%:*}, MESSAGE_TEXT='probe conflict'"
    out=$(q "SET @nexus_request_id='req-c${code%:*}'; UPDATE owner_thread SET title='never' WHERE thread_key='first'" 2>&1); rc=$?
    [[ $rc != 0 && $out = *"${code%:*}"* && $(q "SELECT title FROM owner_thread WHERE thread_key='first'") = 'kept although the audit failed' && $(q "SELECT COUNT(*) FROM audit_gap WHERE request_id='req-c${code%:*}'") = 0 ]] && ok "error ${code%:*} in the audit is re-raised: the write ends visibly and is not hidden as a gap" || bad "error ${code%:*}: rc=$rc $out"
    q "DROP TRIGGER probe_audit_conflict"
done
gid=$(q "SELECT MAX(id) FROM audit_gap")
cq "CALL audit_gap_acknowledge($gid, 'fixture-owner')" && [[ $(cq "SELECT state FROM audit_health") = ok && $(q "SELECT action FROM audit_log ORDER BY id DESC LIMIT 1") = audit.gap.acknowledge ]] && ok "the owner acknowledges the gap: the alarm ends and the acknowledgement is a chain row" || bad "acknowledge: $(q 'SELECT * FROM audit_health')"
q "SET timestamp = UNIX_TIMESTAMP() - 600; UPDATE owner_thread SET title=CONCAT(title, '.') WHERE thread_key='first'; SET timestamp = DEFAULT"
[[ $(cq "SELECT state FROM audit_health") = alarm ]] && ok "a pending row older than 5 minutes raises the alarm (sealing stopped)" || bad "stale pending: $(q 'SELECT * FROM audit_health')"
cq "CALL audit_seal()" >/dev/null; [[ $(cq "SELECT state FROM audit_health") = ok ]] && ok "sealing ends the alarm" || bad "after sealing: $(q 'SELECT * FROM audit_health')"
cq "INSERT INTO audit_log(occurred_at,origin,action,result,prev_hash,hash) VALUES(UTC_TIMESTAMP(3),'console','forged','ok',REPEAT('0',64),REPEAT('1',64))" 2>/dev/null && bad "the console role inserts into audit_log directly" || ok "the console role cannot insert into audit_log directly"
cq "UPDATE audit_log SET action='changed'" 2>/dev/null && bad "the console role changes audit rows" || ok "the console role cannot change or delete audit rows"
cq "CALL audit_append('console','fixture-owner',NULL,'access.denied','fixture','1',NULL,'denied',NULL,'192.0.2.7')" && ok "the console role records a denial through audit_append" || bad "console audit_append"
v=$(q "CALL audit_verify()")
[[ $(cut -f2 <<<"$v") = 1 && $(cut -f5 <<<"$v") = 1 ]] && ok "audit_verify: chain and head intact ($(cut -f1 <<<"$v") rows)" || bad "audit_verify: $v"
i1=$(q "CALL audit_verify_incremental()"); i2=$(q "CALL audit_verify_incremental()")
[[ $(cut -f3 <<<"$i1") = 1 && $(cut -f5 <<<"$i1") = $(q "SELECT MAX(id) FROM audit_log") && $(cut -f2 <<<"$i2") = 0 ]] && ok "incremental verification records a checkpoint and then checks only new rows" || bad "incremental: $i1 / $i2"
cq "CALL audit_verify_incremental()" >/dev/null && ok "the console health check may run the incremental verification" || bad "console incremental verify"
q "SET timestamp = UNIX_TIMESTAMP() - 20*86400; CALL audit_append('gateway_lan','fixture-owner',NULL,'probe.old','fixture','2',NULL,'ok',NULL,'192.0.2.9'); SET timestamp = DEFAULT"
cq "CALL audit_clear_client_ip()" 2>/dev/null && bad "the console role empties client_ip" || ok "the console role cannot run the client_ip retention"
[[ $(q "SELECT COUNT(*) FROM audit_log WHERE client_ip IS NOT NULL") = 0 && $(q "SELECT COUNT(*) FROM audit_log_ip") = 2 ]] && ok "client_ip is stored outside audit_log (audit_log_ip)" || bad "client_ip placement"
[[ $(q "CALL audit_clear_client_ip()") = 1 && $(q "SELECT COUNT(*) FROM audit_log_ip WHERE client_ip='192.0.2.9'") = 0 && $(q "SELECT COUNT(*) FROM audit_log_ip WHERE client_ip='192.0.2.7'") = 1 ]] && ok "client_ip older than 14 days is removed, newer kept" || bad "client_ip retention"
[[ $(q "SELECT detail_json FROM audit_log WHERE action='audit.client_ip.expire' ORDER BY id DESC LIMIT 1") = '{"removed":1,"removed_in_audit_log":0}' ]] && ok "the removal is recorded in the chain" || bad "removal record"
v=$(q "CALL audit_verify()"); [[ $(cut -f2 <<<"$v") = 1 ]] && ok "the chain stays valid after the retention (client_ip is outside the hash)" || bad "chain after retention: $v"
# Addresses a writer before audit-chain.sql left in audit_log.client_ip (outside the hash since 0003): one from 2020,
# one from 5 days ago. Synthetic documentation addresses only.
for probe in "2020-03-01 10:00:00|192.0.2.20|probe.legacy.old" "$(date -u -d '5 days ago' '+%F %T')|192.0.2.21|probe.legacy.new"; do
    IFS='|' read -r at ip action <<<"$probe"
    q "SET timestamp = UNIX_TIMESTAMP('$at'); CALL audit_append('gateway_lan','fixture-legacy',NULL,'$action','fixture','3',NULL,'ok',NULL,NULL); SET timestamp = DEFAULT"
    q "UPDATE audit_log SET client_ip='$ip' WHERE action='$action'"
done
v=$(q "CALL audit_verify()"); [[ $(cut -f2 <<<"$v") = 1 ]] && ok "legacy addresses in audit_log leave the chain valid" || bad "chain with legacy addresses: $v"
[[ $(q "CALL audit_clear_client_ip()") = 1 && $(q "SELECT COUNT(*) FROM audit_log WHERE client_ip IS NOT NULL") = 1 && $(q "SELECT client_ip FROM audit_log WHERE action='probe.legacy.new'") = 192.0.2.21 && $(q "SELECT client_ip IS NULL FROM audit_log WHERE action='probe.legacy.old'") = 1 ]] && ok "a legacy audit_log.client_ip older than 14 days is emptied, a newer one kept" || bad "legacy client_ip: $(q "SELECT action, client_ip FROM audit_log WHERE client_ip IS NOT NULL")"
[[ $(q "SELECT detail_json FROM audit_log WHERE action='audit.client_ip.expire' ORDER BY id DESC LIMIT 1") = '{"removed":0,"removed_in_audit_log":1}' ]] && ok "emptying the legacy column is recorded in the chain" || bad "legacy removal record"
v=$(q "CALL audit_verify()"); [[ $(cut -f2 <<<"$v") = 1 ]] && ok "the chain stays valid after emptying the legacy column" || bad "chain after the legacy retention: $v"
[[ $(q "SELECT COUNT(*) FROM audit_log WHERE client_ip IS NOT NULL AND occurred_at < UTC_TIMESTAMP(3) - INTERVAL 14 DAY") = 0 && $(q "CALL audit_clear_client_ip()") = 0 ]] && ok "nothing expired remains; a second run removes nothing" || bad "second retention run"
out=$(python3 -I "$TOOLS/audit_chain_cross.py" "$SD" | tail -1)
[[ $out = "RESULT AUDIT CHAIN PASS" ]] && ok "the SQL chain equals the reference algorithm of migration 0003 (13 synthetic rows, tampering found)" || bad "cross-check: $out"
[[ $(q "SELECT CONCAT(COUNT(*), MAX(source)) FROM instance_identity") = 1installed ]] && ok "the instance identity is created with the schema" || bad "instance identity: $(q 'SELECT COUNT(*) FROM instance_identity')"
out=$(python3 -I "$TOOLS/check_data_class_units.py" "$SD" "$NEW") && ok "data-class.sql and team-data-class.sql match the installed schema" || bad "data class units: $out"
out=$(mig classes --socket "$SD") && ok "every column of every table has a data class" || bad "classes: $(echo "$out" | head -3)"
q "CREATE TABLE probe_unclassified (id INT PRIMARY KEY, note TEXT) ENGINE=InnoDB"
out=$(mig classes --socket "$SD"); [[ $? = 1 && $out = *"UNCLASSIFIED probe_unclassified.id"* ]] && ok "a table without a data class is reported and refused" || bad "unclassified table: $out"
q "DROP TABLE probe_unclassified"
# A unit after team-data-class.sql classifies its own new table in the cumulative register.
q "CREATE TABLE probe_later (id INT PRIMARY KEY) ENGINE=InnoDB"
out=$(python3 -I "$TOOLS/check_data_class_units.py" "$SD" "$NEW"); [[ $? = 1 && $out = *"table probe_later has no data class"* ]] && ok "a later table without its own classification is refused" || bad "later table without class: $out"
q "INSERT INTO data_class (table_name, column_name, class, retention_profile, purpose, unit_id) VALUES ('probe_later', '', 'T1', 'installation', 'probe', '9999')"
out=$(python3 -I "$TOOLS/check_data_class_units.py" "$SD" "$NEW") && [[ $out = *"1 classified by later units"* ]] && ok "a later unit may classify its own new table" || bad "later table with its own class: $out"
q "DELETE FROM data_class WHERE table_name = 'probe_later'"
q "DROP TABLE probe_later"
[[ $(q "SELECT CONCAT(class, ' ', retention_profile) FROM data_class WHERE table_name='audit_log_ip' AND column_name='client_ip'") = "T3 ip_14d" ]] && ok "client_ip is personal data with the 14-day profile" || bad "client_ip class"
[[ $(q "SELECT class FROM data_class WHERE table_name='identity' AND column_name='secret_ref'") = T4 ]] && ok "secret_ref is class T4 (vault reference only)" || bad "secret_ref class"
# R7 round 1, findings 5, 6 and 8 on a fresh installation (the cross-check above tampers a chain row on purpose)
start_db audit_r7 || exit 1; SD=$SOCK
(cd "$NEW" && sh ./init-owner-db.sh "$SD" nexus-console >/dev/null) || bad "install for the R7 audit checks"
q "CALL audit_append('core','fixture-r7',NULL,'probe.r7.first','fixture','0',NULL,'ok',NULL,NULL)"
# R7 round 1, finding 8: the actor who acknowledges a gap is personal data (T3), not the T1 of its table.
[[ $(q "SELECT class FROM data_class WHERE table_name='audit_gap' AND column_name='acknowledged_by'") = T3 ]] && ok "audit_gap.acknowledged_by is class T3" || bad "acknowledged_by class: $(q "SELECT class FROM data_class WHERE table_name='audit_gap' AND column_name='acknowledged_by'")"
# R7 round 1, finding 5: a caller's REPEATABLE READ transaction whose snapshot predates other appends and sealing.
out=$(python3 -I - "$SD" <<'PY' 2>&1
import sys
sys.path.insert(0, "/usr/lib/python3/dist-packages")
import pymysql
sock = sys.argv[1]
a = pymysql.connect(unix_socket=sock, user="root", database="nexus", autocommit=False)
b = pymysql.connect(unix_socket=sock, user="root", database="nexus", autocommit=True)
ca, cb = a.cursor(), b.cursor()
ca.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
ca.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
ca.execute("SELECT COUNT(*) FROM audit_log"); ca.fetchall()
ca.execute("SELECT COUNT(*) FROM audit_pending WHERE audit_id IS NULL"); ca.fetchall()
# another session: an audited owner write (pending row), sealed, and a direct append, all committed
cb.execute("SET @nexus_actor='fixture-rr', @nexus_origin='console', @nexus_request_id='req-rr'")
cb.execute("UPDATE owner_thread SET title='rr probe' WHERE thread_key='first'")
cb.execute("CALL audit_seal()"); cb.fetchall()
cb.execute("CALL audit_append('core','fixture-rr',NULL,'probe.rr.other','fixture','1',NULL,'ok',NULL,NULL)")
# the old snapshot appends: tail and pending rows must come from the current state
ca.execute("CALL audit_append('core','fixture-rr',NULL,'probe.rr.snapshot','fixture','2',NULL,'ok',NULL,NULL)")
a.commit()
cb.execute("SELECT COUNT(*) FROM audit_log WHERE request_id='req-rr'"); sealed = cb.fetchone()[0]
cb.execute("CALL audit_verify()"); v = cb.fetchone()
print("sealed_once=%s chain_ok=%s head_ok=%s" % (sealed == 1, v[1] == 1, v[4] == 1))
if v[1] != 1:   # diagnostics only: the rows around the first bad one (no values, only ids and codes)
    cb.nextset()
    cb.execute("SELECT id, action, origin, request_id, prev_hash = LAG(hash) OVER (ORDER BY id), hash = audit_row_hash("
               "prev_hash, occurred_at, origin, actor_ref, identity_id, action, object_type, object_id, request_id, "
               "result, detail_json) FROM audit_log ORDER BY id")
    for row in cb.fetchall():
        print("row", *row)
PY
)
[[ $out = "sealed_once=True chain_ok=True head_ok=True" ]] && ok "an append from an older REPEATABLE READ snapshot uses the current tail and seals nothing twice" || bad "append from an old snapshot: $out"
# R7 round 1, finding 6: rows removed from the end of the chain leave a verifiable prefix; audit_head names the end.
i3=$(q "CALL audit_verify_incremental()")
[[ $(cut -f3 <<<"$i3") = 1 ]] || bad "incremental before the tail removal: $i3"
cut_from=$(q "SELECT MAX(id) FROM audit_log")
q "CALL audit_append('core','fixture-tail',NULL,'probe.tail.1','fixture','3',NULL,'ok',NULL,NULL); CALL audit_append('core','fixture-tail',NULL,'probe.tail.2','fixture','4',NULL,'ok',NULL,NULL)"
q "DELETE FROM audit_log WHERE id > $cut_from"
i4=$(q "CALL audit_verify_incremental()")
[[ $(cut -f3 <<<"$i4") = 0 && $(cut -f4 <<<"$i4") = $((cut_from + 1)) ]] && ok "incremental verification refuses a chain whose end was removed (verified end short of audit_head)" || bad "incremental after removing the tail: $i4"
# R7 round 1, finding 7: CREATE TABLE IF NOT EXISTS over a table of an earlier unit does not make it new.
out=$(python3 -I -B - "$NEW" <<'PY' 2>&1
import sys
sys.path.insert(0, sys.argv[1])
import nexus_migrate as nm
first = "CREATE TABLE IF NOT EXISTS probe_t (id INT PRIMARY KEY) ENGINE=InnoDB;"
trig = ("CREATE OR REPLACE TRIGGER probe_t_guard BEFORE UPDATE ON probe_t FOR EACH ROW "
        "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='probe_refused';")
again = "DELIMITER //\n" + first.replace(";", "//") + "\n" + trig.replace(";", "//") + "\nDELIMITER ;\n"
unit = {"id": "0099", "file": "probe.sql", "kind": "expand", "sha256": "0" * 64, "rollback": "probe"}
earlier = nm.created_tables(first)
later = nm.lint_unit(unit, again, frozenset(earlier))        # the table exists: a blocking trigger needs a contract
fresh = nm.lint_unit(unit, again, frozenset())               # the unit creates it first: additive
contract = nm.lint_unit(dict(unit, kind="contract", requires_fenced_upgrade=True), again, frozenset(earlier))
print("existing=%s new=%s contract=%s" % ("blocking trigger" in later, "blocking trigger" in fresh, "blocking trigger" in contract))
PY
)
[[ $out = "existing=True new=False contract=False" ]] && ok "a blocking trigger on a table an earlier unit created needs a fenced contract, also with IF NOT EXISTS" || bad "linter and IF NOT EXISTS: $out"
# R7 round 1, finding 4: a failed lock unlocks what was locked; the record is durable and bound to the instance.
out=$(python3 -I -B - "$NEW" <<'PY' 2>&1
import json, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
import nexus_migrate as nm
nm.FENCE_DIR = tempfile.mkdtemp()
class DB:
    def __init__(self, datadir, fail_on=None):
        self.datadir, self.fail_on, self.locked, self.calls = datadir, fail_on, set(), []
    def rows(self, sql):
        if sql.startswith("SELECT @@datadir"):
            return [[self.datadir, "1", "0"]]
        if "global_priv" in sql:
            return [[u, "localhost", "true" if u in self.locked else "false"] for u in ("svc-a", "svc-b", "svc-c")]
        return []
    def value(self, sql):
        return "OFF"
    def run(self, sql):
        self.calls.append(sql)
        user = sql.split("'")[1]
        if sql.endswith("ACCOUNT LOCK"):
            if user == self.fail_on:
                raise nm.Refused("ALTER USER failed")
            self.locked.add(user)
        else:
            self.locked.discard(user)
db = DB("/var/lib/mysql-a", fail_on="svc-b")
try:
    nm.fence(db); raise SystemExit("fence did not fail")
except nm.Refused:
    pass
rolled_back = not db.locked and not os.listdir(nm.FENCE_DIR)
a, b = DB("/var/lib/mysql-a"), DB("/var/lib/mysql-b")
nm.fence(a)
path_a, _ = nm.fence_path(a)
durable = path_a.is_file() and not str(path_a).startswith("/run/") and json.load(open(path_a))["instance"]["datadir"] == "/var/lib/mysql-a"
per_instance = nm.unfence(b) == [] and a.locked == {"svc-a", "svc-b", "svc-c"}
again = DB("/var/lib/mysql-a"); again.locked = set(a.locked)          # a new process after a crash or reboot
unlocked = len(nm.unfence(again)) == 3 and not again.locked and not path_a.exists()
print("rolled_back=%s durable=%s per_instance=%s unlocked=%s" % (rolled_back, durable, per_instance, unlocked))
PY
)
[[ $out = "rolled_back=True durable=True per_instance=True unlocked=True" ]] && ok "fence: a failed ALTER USER unlocks the accounts already locked; the record is durable, per instance, and unfence works after a restart" || bad "fence record: $out"
[ "$fail" = 0 ] && echo "RESULT SCHEMA MIGRATIONS PASS" || echo "RESULT SCHEMA MIGRATIONS FAIL"
exit "$fail"
