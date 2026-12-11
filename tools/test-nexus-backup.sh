#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# foundation/nexus_backup.py and the fenced path of foundation/nexus_migrate.py against MariaDB (root, no network,
# synthetic values only): backup, verified restore into a temporary server, a damaged copy refused, a restore that
# brings back the state of the copy and keeps the replaced directory, retention, a fenced run that refuses open
# sessions and unlocks the accounts, adoption of a release before the runner on the fenced path.
#   bash tools/test-nexus-backup.sh OLD_FOUNDATION NEW_FOUNDATION     (OLD: a release before the runner, 90de4117)
set -u
OLD=$(realpath "$1"); NEW=$(realpath "$2")
fail=0; ok() { echo "OK   $1"; }; bad() { echo "FAIL $1"; fail=1; }
W=$(mktemp -d /tmp/k3b.XXXX); chmod 755 "$W"; declare -A pids
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null; wait "$p" 2>/dev/null; done; rm -rf -- "$W"; }; trap cleanup EXIT
getent passwd nexus-console >/dev/null || useradd -r -M -s /usr/sbin/nologin nexus-console
start_db() {  # $1 name [init]: data in $W/$1/data, socket $W/$1/db.sock
    local d=$W/$1; mkdir -p "$d"; chown mysql: "$d"
    [ "${2:-}" = init ] && mariadb-install-db --no-defaults --user=mysql --datadir="$d/data" >/dev/null 2>&1
    mariadbd --no-defaults --user=mysql --datadir="$d/data" --socket="$d/db.sock" --pid-file="$d/db.pid" \
        --skip-networking --log-bin="$d/bin" --binlog-format=ROW --server-id=1 --log-error="$d/err" &
    pids[$1]=$!
    for _ in $(seq 1 150); do mariadb --no-defaults --socket="$d/db.sock" -N -e 'SELECT 1' >/dev/null 2>&1 && return 0; sleep .2; done
    tail -5 "$d/err"; return 1
}
stop_db() { kill "${pids[$1]}"; wait "${pids[$1]}" 2>/dev/null; unset "pids[$1]"; }
q()  { mariadb --no-defaults --socket="$S" -N --batch nexus -e "$1"; }
bk() { python3 -I -B "$NEW/nexus_backup.py" "$@" --root "$W/backups" --socket "$S"; }
j()  { python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print(eval(sys.argv[2],{},d))' "$out" "$1" 2>/dev/null; }
mig() { python3 -I -B "$NEW/nexus_migrate.py" "$@"; }
echo "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) server=$(mariadbd --version | cut -d' ' -f4)"

start_db main init || exit 1; S=$W/main/db.sock
(cd "$NEW" && sh ./init-owner-db.sh "$S" nexus-console >/dev/null) && ok "clean installation" || bad "install"
q "SET @nexus_actor='fixture-owner', @nexus_origin='console'; UPDATE owner_thread SET title='before the backup' WHERE thread_key='first'; CALL audit_seal()" >/dev/null
# The registrar's volatile map (ENGINE=MEMORY) holds live rows while the bridge runs; a physical copy never carries them.
q "INSERT INTO bridge_live_peer(session_id, peer_connection_id, peer_incarnation) VALUES (UUID(), 4242, UUID())"
[[ $(q "SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='bridge_live_peer'") = MEMORY && $(q "SELECT COUNT(*) FROM bridge_live_peer") = 1 ]] && ok "a live row in the MEMORY table bridge_live_peer" || bad "memory row"
out=$(bk backup --release "$(printf 'a%.0s' $(seq 64))"); id=$(j 'id')
[[ $? = 0 && -n $id && $(j 'quiescent') = True && $(j 'runner_state') = ok ]] && ok "backup $id of a quiet database, runner state ok" || bad "backup: $out"
[[ $(stat -c %a "$W/backups") = 700 && -f "$W/backups/$id/files.sha256" && ! -e "$W/backups/.partial-$id" ]] && ok "the copy is complete, root only, with a file manifest" || bad "backup layout"
out=$(bk verify --id "$id")
[[ $(j 'result') = ok && $(j 'checks["schema"]["ok"]') = True && $(j 'checks["rows"]["mode"]') = exact && $(j 'checks["audit"]["state"]') = ok && $(j 'checks["runner_state"]["value"]') = ok ]] && ok "verify: the copy starts on a private socket; runner ok, schema, row counts exact, audit chain ok" || bad "verify: $out"
[[ $(j 'checks["volatile"]["ok"]') = True && $(j 'checks["volatile"]["skipped"]') = "['bridge_live_peer']" ]] && ok "verify names the skipped volatile table bridge_live_peer, which exists in the copy" || bad "volatile: $out"
python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));sys.exit(0 if "bridge_live_peer" not in d["counts_before"] and "owner_thread" in d["counts_before"] and d["volatile"]==["bridge_live_peer"] else 1)' "$W/backups/$id/backup.json" && ok "row counts of the backup leave out the declared MEMORY table, keep the stored tables" || bad "counts with the MEMORY table"
cp -a "$W/backups/$id" "$W/backups/$id-8"; python3 -c 'import json,sys;p=sys.argv[1];d=json.load(open(p));d["counts_before"]["owner_thread"]+=1;d["counts_after"]["owner_thread"]+=1;json.dump(d,open(p,"w"))' "$W/backups/$id-8/backup.json"
out=$(bk verify --id "$id-8"); [[ $(j 'result') = failed && $(j 'checks["rows"]["differ"]') = "['owner_thread']" ]] && ok "a row difference in a stored table still fails the check" || bad "stored table difference: $out"
mv "$W/backups/$id-8" "$W/changed"  # keep it out of the retention test
q "CREATE TABLE probe_volatile (id INT PRIMARY KEY) ENGINE=MEMORY"
out=$(bk check --id "$id"); [[ $(j 'result') != ok && $(j 'checks["volatile"]["ok"]') = False && $(j 'checks["volatile"]["undeclared_memory"]') = "['probe_volatile']" ]] && ok "a MEMORY table nobody declared fails the check" || bad "undeclared check: $out"
out=$(python3 -I -B "$NEW/nexus_backup.py" backup --root "$W/backups-volatile" --socket "$S"); [[ $(j 'result') = refused && $(j 'error') = *"not declared volatile: probe_volatile"* ]] && ok "a MEMORY table nobody declared refuses the backup" || bad "undeclared backup: $out"
q "DROP TABLE probe_volatile"
# R7 F4: the declared volatile table stored as another engine no longer matches what the copy skipped.
q "ALTER TABLE bridge_live_peer ENGINE=InnoDB"
out=$(bk check --id "$id"); [[ $(j 'checks["volatile"]["ok"]') = False && $(j 'checks["volatile"]["not_memory"]') = "['bridge_live_peer']" ]] && ok "a declared volatile table that is no longer MEMORY fails the check" || bad "engine check: $out"
q "ALTER TABLE bridge_live_peer ENGINE=MEMORY"
out=$(bk check --id "$id"); [[ $(j 'checks["volatile"]["ok"]') = True ]] && ok "the MEMORY engine restored, the volatile check passes again" || bad "volatile after engine restore: $out"
cp -a "$W/backups/$id" "$W/backups/$id-9"; f=$(find "$W/backups/$id-9/data/nexus" -name '*.ibd' | head -1); printf 'x' >> "$f"
out=$(bk verify --id "$id-9"); [[ $(j 'result') = refused && $(j 'error') = *"files differ"* ]] && ok "a damaged copy is refused before it starts" || bad "damaged copy: $out"
mv "$W/backups/$id-9" "$W/damaged"  # keep it out of the retention test
q "SET @nexus_actor='fixture-owner'; UPDATE owner_thread SET title='after the backup' WHERE thread_key='first'; CREATE TABLE probe_after (id INT PRIMARY KEY) ENGINE=InnoDB"
# R7 round 1, part claude-2 finding 9: the write and the new table must exist before the restore, so the check after
# it cannot pass on a write that never happened
[[ $(q "SELECT title FROM owner_thread WHERE thread_key='first'") = 'after the backup' && $(q "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='probe_after'") = 1 ]] \
    && ok "the write and the table after the backup exist before the restore" || bad "write after the backup did not happen: $(q "SELECT title FROM owner_thread WHERE thread_key='first'")"
out=$(bk restore --id "$id" --server stopped --datadir "$W/main/data"); [[ $(j 'result') = refused && $(j 'error') = *"still answers"* ]] && ok "restore refuses while the database runs" || bad "restore on a running server: $out"
stop_db main
out=$(bk restore --id "$id" --server stopped --datadir "$W/main/data"); aside=$(j 'kept_aside')
[[ -n $aside && -d $aside && -d "$W/main/data/nexus" ]] && ok "restore replaced the data directory and kept the previous one aside" || bad "restore: $out"
start_db main || bad "restart after restore"
out=$(bk check --id "$id"); [[ $(j 'result') = ok ]] && ok "the restored database matches the backup (runner, schema, rows, audit)" || bad "check: $out"
[[ $(q "SELECT title FROM owner_thread WHERE thread_key='first'") = 'before the backup' && $(q "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='probe_after'") = 0 ]] && ok "the write and the table after the backup are gone" || bad "restored content"
# R7 round 1, finding 2: a restore that fails after the original directory was set aside puts the original back
q "SET @nexus_actor='fixture-owner'; UPDATE owner_thread SET title='kept by a failed restore' WHERE thread_key='first'"
stop_db main
printf '#!/bin/sh\n[ "$1" = stop ] && exit 0\nexit 1\n' > "$W/ctl-start-fails"; chmod 755 "$W/ctl-start-fails"
out=$(bk restore --id "$id" --server systemd --systemctl "$W/ctl-start-fails" --unit probe.service --datadir "$W/main/data")
failed=$(ls -d "$W/main/data.failed-restore-"* 2>/dev/null | head -1)
start_db main || bad "restart after the failed restore"
[[ $(j 'result') = refused && -n $failed && -d $failed/nexus && $(q "SELECT title FROM owner_thread WHERE thread_key='first'") = 'kept by a failed restore' ]] \
    && ok "a restore whose database does not start returns the original data directory; the partial copy is kept aside" || bad "failed restore: $out / $(q "SELECT title FROM owner_thread WHERE thread_key='first'")"
# an earlier restore interrupted after setting the original aside and before the replacement existed
stop_db main
sleep 1; interrupted="$W/main/data.before-restore-$(date -u +%Y%m%dT%H%M%SZ)"   # newer than every earlier one
mv "$W/main/data" "$interrupted"
out=$(bk restore --id "$id" --server stopped --datadir "$W/main/data")
start_db main || bad "restart after the resumed restore"
[[ $(j 'kept_aside') = "$interrupted" && $(q "SELECT title FROM owner_thread WHERE thread_key='first'") = 'before the backup' ]] \
    && ok "a restore over a missing data directory resumes: the directory set aside is the original, the copy is restored" || bad "resumed restore: $out"
out=$(bk prune); [[ $(j 'removed') = '[]' && $(j 'kept') = "['$id']" ]] && ok "retention keeps the only verified copy" || bad "prune one: $out"
python3 - "$NEW" <<'PY' && ok "retention: 13 daily, 5 weekly, 13 monthly, 10 yearly; unverified newest stops it" || bad "retention rules"
import datetime, json, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1]); import nexus_backup as b
root = Path(tempfile.mkdtemp()); day = datetime.date(2026, 12, 3)
for i in range(800):  # one verified copy a day for 800 days
    c = root / (day - datetime.timedelta(days=i)).strftime("%Y%m%dT020000Z"); c.mkdir()
    (c / "verified.json").write_text(json.dumps({"result": "ok"}))
r = b.prune(root, b.KEEP)
kept = sorted(r["kept"])
days = {k[:8] for k in kept}
assert len(kept) < 13 + 5 + 13 + 10 and kept[-1].startswith("20261203"), kept
assert sum(k[:8] >= "20261121" for k in kept) == 13, kept            # the last 13 days
assert any(k.startswith("2024") for k in kept), kept                   # yearly copies reach back
assert not r["applied"] and len(r["removed"]) == 800 - len(kept)
(root / "20261204T020000Z").mkdir()                                     # newest copy not verified
try:
    b.prune(root, b.KEEP); raise SystemExit(1)
except b.Refused:
    pass
(root / "20261204T020000Z" / "verified.json").write_text(json.dumps({"result": "ok"}))
r2 =b.prune(root, dict(b.KEEP, monthly=12, yearly=0))
assert not [k for k in r2["kept"] if k < "20251201"], r2["kept"]      # personal-data hosts: at most 12 months
PY

# fenced runs (decision of the review: only with stopped writers)
locked() { mariadb --no-defaults --socket="$S" -N -e "SELECT IF(COALESCE(JSON_VALUE(Priv,'\$.account_locked'),'false') IN ('true','1'),'true','false') FROM mysql.global_priv WHERE User='nexus-console'"; }
runuser -u nexus-console -- mariadb --no-defaults --socket="$S" -N -e "SELECT SLEEP(5)" >/dev/null 2>&1 & sess=$!
sleep 1
out=$(mig apply --socket "$S" --fenced 2>&1); [[ $? = 1 && $out = *"sessions of application accounts are still open"* && $(locked) = false && ! -e /run/lock/redimo-nexus-migrate.fence ]] && ok "a fenced run refuses while a service session is open and unlocks the accounts" || bad "fenced with a session: $out / $(locked)"
wait $sess; sleep .5  # the service session ends (a killed client would leave its query running on the server)
out=$(mig apply --socket "$S" --fenced 2>&1); [[ $? = 0 && $out = "applied 0 units" && $(locked) = false && ! -e /run/lock/redimo-nexus-migrate.fence ]] && ok "a fenced run with stopped writers locks, applies and unlocks" || bad "fenced run: $out / $(locked)"

# adoption of an installation before the runner (90de4117) on the fenced path
start_db old init || exit 1; S=$W/old/db.sock
(cd "$OLD" && sh ./init-owner-db.sh "$S" nexus-console >/dev/null) && ok "installation of the release before the runner" || bad "old install"
out=$(mig adopt --socket "$S" --installed "$OLD" 2>&1); [[ $? = 1 && $out = *"fenced upgrade"* ]] && ok "adoption without --fenced is refused" || bad "unfenced adoption: $out"
out=$(bk backup); id2=$(j 'id'); out=$(bk verify --id "$id2"); [[ $(j 'result') = ok && $(j 'checks["runner_state"]["value"]') = unregistered ]] && ok "the old installation is backed up and verified first (runner: unregistered)" || bad "backup of the old installation: $out"
out=$(mig adopt --socket "$S" --installed "$OLD" --fenced 2>&1); rc=$?
[[ $rc = 0 && $(mig status --socket "$S") = '{"reasons": [], "state": "ok"}' && $(locked) = false ]] && ok "fenced adoption from 90de4117: register complete, status ok, accounts unlocked" || bad "fenced adoption: rc=$rc $out"
out=$(mig classes --socket "$S") && ok "the adopted installation classifies every column" || bad "classes after adoption: $(echo "$out" | tail -2)"
[ "$fail" = 0 ] && echo "RESULT NEXUS BACKUP PASS" || echo "RESULT NEXUS BACKUP FAIL"
exit "$fail"
