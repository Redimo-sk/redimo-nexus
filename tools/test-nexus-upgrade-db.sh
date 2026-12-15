#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Classes 2 and 3 of foundation/nexus_upgrade.py with MariaDB on a simulated node (root, no systemd, no network,
# synthetic values only). systemctl, the Nexus service and mariadb.service are stand-ins (tools/nexus_upgrade_fixture.py);
# the service answers /state like the schema gate: 403 only while the runner of its release reports state ok.
# Checks: an expand unit that fails is restored from the backup; an expand release goes through; a release that fails
# its health check after the runner is restored; rollback of class 2 restores only on request and keeps the replaced
# data aside; an interrupted class 2 upgrade is recovered; class 3 needs --fenced, refuses while a service session
# is open and goes through with stopped writers; an installation from before the runner is adopted on the fenced path;
# incident 4.1 (VM 119, 8. 12. 2026): the vault keeps running and the K9 broker stops and starts after it, a sealed
# vault refuses, and a backup is put back once: a recover after a failed return keeps what was written since.
#   bash tools/test-nexus-upgrade-db.sh OLD_FOUNDATION NEW_FOUNDATION   (OLD: a release before the runner, 90de4117;
#                                                                         run inside a container started with --init)
set -u
OLD=$(realpath "$1"); NEW=$(realpath "$2"); TOOLS=$(dirname "$(realpath "$0")")
fail=0; ok() { echo "OK   $1"; }; bad() { echo "FAIL $1"; fail=1; }
W=$(mktemp -d /tmp/k3u.XXXX); chmod 755 "$W"
cleanup() { for c in "$W"/n*/ctl; do [ -x "$c" ] && for u in redimo-nexus.service mariadb.service; do "$c" stop $u; done; done
            pkill -f nexus_upgrade_fixture.py; rm -rf -- "$W"; }; trap cleanup EXIT
getent passwd nexus-console >/dev/null || useradd -r -M -s /usr/sbin/nologin nexus-console
[ -s /etc/machine-id ] || printf '%032x\n' 41 > /etc/machine-id  # the node identity of a legacy attestation
echo "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) server=$(mariadbd --version | cut -d' ' -f4)"
resum() { (cd "$1" && sha256sum $(ls | grep -v '^SHA256SUMS$' | LC_ALL=C sort) > SHA256SUMS); }
rev() { sha256sum "$1/SHA256SUMS" | cut -c1-64; }
addunit() {  # in a release directory: $1 file, $2 kind, $3 SQL; appended to schema-migrations.json
    printf '%s\n' "$3" > "$1"
    python3 - "$1" "$2" <<'PY'
import hashlib, json, sys
f, kind = sys.argv[1], sys.argv[2]
m = json.load(open("schema-migrations.json")); n = max(int(u["id"]) for u in m["units"]) + 1
u = {"id": "%04d" % n, "file": f, "kind": kind, "sha256": hashlib.sha256(open(f, "rb").read()).hexdigest(),
     "rollback": "synthetic test unit; the backup taken before the upgrade restores the previous schema"}
if kind == "contract":
    u["requires_fenced_upgrade"] = True
m["units"].append(u)
open("schema-migrations.json", "w").write(json.dumps(m, indent=1) + "\n")
PY
}
mkrel() {  # $1 name, $2 source release directory, rest: edit run inside the copy; resummed and zipped
    local name=$1 d="$W/src/$1" src=$2; shift 2; mkdir -p "$d"; cp -a "$src/." "$d/"; rm -f "$d/SHA256SUMS"
    (cd "$d" && eval "$*"); resum "$d"
    python3 -c 'import sys, zipfile, pathlib
d = pathlib.Path(sys.argv[1])
with zipfile.ZipFile(sys.argv[2], "w", zipfile.ZIP_DEFLATED) as z:
    [z.write(p, p.name) for p in sorted(d.iterdir())]' "$d" "$W/$name.zip"
}
mkrel B "$NEW" 'true'
mkrel D "$W/src/B" 'addunit probe-expand.sql expand "USE nexus;
CREATE TABLE IF NOT EXISTS upgrade_probe (id INT PRIMARY KEY) ENGINE=InnoDB;"'
mkrel F "$W/src/B" 'addunit probe-broken.sql expand "USE nexus;
CREATE TABLE IF NOT EXISTS upgrade_probe_partial (id INT PRIMARY KEY) ENGINE=InnoDB;
INSERT INTO no_such_table VALUES (1);"'
mkrel H "$W/src/B" 'addunit probe-late.sql expand "USE nexus;
CREATE TABLE IF NOT EXISTS upgrade_probe_late (id INT PRIMARY KEY) ENGINE=InnoDB;"; echo probe > health-probe-fail'
mkrel G "$W/src/D" 'addunit probe-contract.sql contract "USE nexus;
DROP TABLE IF EXISTS upgrade_probe;"'
mkrel A0 "$OLD" 'true'
SYS='*.service *.timer *.socket *.slice redimo-nexus-connect nexus-pripojit nexus-browser-login.sh lan-tls.conf'
mkrel A1 "$OLD" 'rm -f -- $SYS; for f in $(cd "$NEW" && ls -d $SYS 2>/dev/null); do cp "$NEW/$f" .; done'
RB=$(rev "$W/src/B"); RD=$(rev "$W/src/D"); RF=$(rev "$W/src/F"); RH=$(rev "$W/src/H"); RG=$(rev "$W/src/G")
RA0=$(rev "$W/src/A0"); RA1=$(rev "$W/src/A1")

node() {  # $1 node name, $2 installed release, $3 port: base, state, ctl, database; the release installs the schema
    local n=$W/$1; mkdir -p "$n/opt/releases/$2" "$n/state" "$n/lock" "$n/ctl.d" "$n/db"; chown mysql: "$n/db"
    cp -a "$W/src/$4/." "$n/opt/releases/$2/"; chown -R 0:0 "$n/opt/releases/$2"; chmod 755 "$n/opt/releases/$2"
    chmod 644 "$n/opt/releases/$2"/*; ln -s "$n/opt/releases/$2" "$n/opt/current"; echo "$2" > "$n/state/revision"
    printf '{"datadir": "%s/db/data", "socket": "%s/db/db.sock", "binlog": "%s/db/bin", "log": "%s/db/err"}' \
        "$n" "$n" "$n" "$n" > "$n/ctl.d/db.json"
    printf '#!/bin/sh\nexec python3 -I -B %s ctl %s %s %s "$@"\n' "$TOOLS/nexus_upgrade_fixture.py" "$n/ctl.d" "$n/opt" "$3" > "$n/ctl"
    chmod 755 "$n/ctl"
    mariadb-install-db --no-defaults --user=mysql --datadir="$n/db/data" >/dev/null 2>&1
    "$n/ctl" start mariadb.service || return 1
    (cd "$n/opt/current" && sh ./init-owner-db.sh "$n/db/db.sock" nexus-console >/dev/null) || return 1
    "$n/ctl" start redimo-nexus.service
}
use() { N=$W/$1; S=$N/db/db.sock; PORT=$2; }
up() {  # rest: arguments of nexus_upgrade.py, run from the unpacked new release; JSON in $out, status in $RC_UP
    out=$(python3 -I -B "$NEW/nexus_upgrade.py" "$@" --base "$N/opt" --state "$N/state" --lock "$N/lock/setup.lock" \
          --systemctl "$N/ctl" --port "$PORT" --health-seconds 15 --socket "$S" --backups "$N/backups" \
          --vault-socket "$N/ctl.d/bao.sock" 2>&1); RC_UP=$?
}
j() { python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print(eval(sys.argv[2],{},d))' "$out" "$1" 2>/dev/null; }
steps() { j '" ".join(s["step"] for s in steps)'; }
cur() { basename "$(readlink "$N/opt/current")"; }
served() { python3 -c 'import hashlib,io,sys,urllib.request,zipfile;z=zipfile.ZipFile(io.BytesIO(urllib.request.urlopen("http://127.0.0.1:%s/source"%sys.argv[1]).read()));print(hashlib.sha256(z.read("SHA256SUMS")).hexdigest())' "$PORT" 2>/dev/null; }
gate() { python3 -c 'import sys,urllib.request,urllib.error
try: urllib.request.urlopen("http://127.0.0.1:%s/state"%sys.argv[1]); print(200)
except urllib.error.HTTPError as e: print(e.code)' "$PORT" 2>/dev/null; }
fp() { python3 -I -B "$NEW/nexus_migrate.py" fingerprint --socket "$S" | python3 -c 'import json,sys;print(json.load(sys.stdin)["sha256"])'; }
has() { mariadb --no-defaults --socket="$S" -N -e "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='$1'"; }
status() { python3 -I -B "$N/opt/current/nexus_migrate.py" status --socket "$S" | python3 -c 'import json,sys;print(json.load(sys.stdin)["state"])'; }
locked() { mariadb --no-defaults --socket="$S" -N -e "SELECT IF(COALESCE(JSON_VALUE(Priv,'\$.account_locked'),'false') IN ('true','1'),'true','false') FROM mysql.global_priv WHERE User='nexus-console'"; }
settle() { for _ in $(seq 50); do [[ $(served) = "$1" && $(gate) = 403 ]] && return 0; sleep .2; done; return 1; }

# ---- node 1: release B with its database
use n1 18747; node n1 "$RB" 18747 B || { echo "FAIL node setup"; exit 1; }
settle "$RB" && [[ $(status) = ok ]] && ok "node runs B, database ok, schema gate open (403)" || bad "node 1: $(served) $(gate) $(status)"
up plan --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 0 && $(j 'locals()["class"]') = 2 ]] && ok "plan B->D: class 2" || bad "plan D: $out"
F0=$(fp)
up apply --archive "$W/F.zip" --approve-manifest "$RF"
[[ $RC_UP = 2 && $(j 'result') = failed_rolled_back && $(steps) = "classify stage stop database fence backup failed restore unfence switch start health" && -n $(j 'backup_id') ]] \
    && ok "B->F: the failing expand unit stops the runner; the verified backup is restored and B runs again" || bad "apply F: $(steps) / $out"
[[ $(cur) = "$RB" && $(fp) = "$F0" && $(has upgrade_probe_partial) = 0 && $(status) = ok && ! -e "$N/state/upgrade-pending.json" ]] && settle "$RB" \
    && ok "after F: schema fingerprint and row counts as before, the partial table is gone, register ok, gate open" || bad "state after F: $(cur) $(has upgrade_probe_partial) $(status)"
aside=$(j '[s["detail"]["kept_aside"] for s in steps if s["step"] == "restore"][0]')
[[ -d $aside ]] && ok "the replaced data directory is kept aside (No-Delete)" || bad "kept aside: $aside"
up apply --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 0 && $(j 'result') = ok && $(steps) = "classify stage stop database fence backup migrate unfence switch start health" && $(cur) = "$RD" ]] && settle "$RD" \
    && ok "B->D: stop, verified backup, runner, switch, start, health; the new release serves with an open gate" || bad "apply D: $(steps) / $out"
[[ $(has upgrade_probe) = 1 && $(status) = ok && $(cat "$N/state/revision") = "$RD" && $(tail -1 "$N/state/releases.jsonl" | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["class"],d["result"],bool(d["backup_id"]))') = "2 ok True" ]] \
    && ok "the unit is applied and registered; the record carries class 2 and the backup id" || bad "after D: $(tail -1 "$N/state/releases.jsonl")"
up apply --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 0 && $(j 'result') = unchanged ]] && ok "D again: unchanged" || bad "repeat D: $out"
mariadb --no-defaults --socket="$S" -e "INSERT INTO nexus.upgrade_probe VALUES (7)"
up rollback --approve-manifest "$RB"
[[ $RC_UP = 1 && $(steps) = *refused* && $(j 'steps[-1]["detail"]') = *"--restore-backup"* && $(cur) = "$RD" ]] && ok "rollback of class 2 without --restore-backup is refused (it would drop later writes)" || bad "rollback unconfirmed: $out"
up rollback --approve-manifest "$RB" --restore-backup
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RB" && $(has upgrade_probe) = 0 && $(status) = ok ]] && settle "$RB" \
    && ok "rollback D->B with --restore-backup: the backup before D is restored, B serves with an open gate" || bad "rollback: $(steps) / $out"
aside=$(j '[s["detail"]["kept_aside"] for s in steps if s["step"] == "restore"][0]')
[[ -d $aside/nexus && -n $(ls "$aside/nexus" | grep -i upgrade_probe) ]] && ok "the data written after D stays in the directory kept aside" || bad "aside after rollback: $aside"
F1=$(fp)
up apply --archive "$W/H.zip" --approve-manifest "$RH"
[[ $RC_UP = 2 && $(steps) = "classify stage stop database fence backup migrate unfence switch start failed restore unfence switch start health" && $(cur) = "$RB" && $(fp) = "$F1" && $(has upgrade_probe_late) = 0 ]] && settle "$RB" \
    && ok "B->H: the runner succeeded, the health check failed; the backup is restored and B runs again" || bad "apply H: $(steps) / $out"

# ---- an upgrade B->D interrupted after the switch: the journal says the database changed (the steps of apply_db
# by hand, with the tools of D as the upgrade uses them)
BK=$N/opt/releases/$RD/nexus_backup.py
python3 -I -B "$BK" backup --root "$N/backups" --socket "$S" >/dev/null && bid=$(python3 -I -B "$BK" list --root "$N/backups" | python3 -c 'import json,sys;print(json.load(sys.stdin)["copies"][-1]["id"])')
python3 -I -B "$BK" verify --root "$N/backups" --socket "$S" --id "$bid" >/dev/null
"$N/ctl" stop redimo-nexus.service; python3 -I -B "$N/opt/releases/$RD/nexus_migrate.py" apply --socket "$S" --release "$RD" >/dev/null
ln -sfn "$N/opt/releases/$RD" "$N/opt/current.tmp" && mv -T "$N/opt/current.tmp" "$N/opt/current"; "$N/ctl" start redimo-nexus.service
printf '{"prev": "%s", "new": "%s", "class": 2, "services": ["redimo-nexus.service"], "phase": "switching", "backup_id": "%s", "fenced": false, "journal_version": 2}' "$RB" "$RD" "$bid" > "$N/state/upgrade-pending.json"
up apply --archive "$W/G.zip" --approve-manifest "$RG" --fenced
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"recover first"* ]] && ok "apply refuses while an interrupted class 2 upgrade is pending" || bad "apply over pending: $out"
up recover --approve-manifest "$RB"
[[ $RC_UP = 0 && $(steps) = "journal restore switch start health" && $(cur) = "$RB" && $(has upgrade_probe) = 0 && ! -e "$N/state/upgrade-pending.json" ]] && settle "$RB" \
    && ok "recover: the backup is restored, B runs and is verified" || bad "recover: $(steps) / $out"

# ---- incident 4.1 (VM 119, 8. 12. 2026): vault and K9 broker; a backup is put back once per journal
touch "$N/ctl.d/vault.unit"; "$N/ctl" start redimo-nexus-vault.service; rm -f "$N/ctl.d/vault.sealed"
"$N/ctl" start redimo-nexus-k9.service
vpid=$(cat "$N/ctl.d/redimo-nexus-vault.service.pid"); kpid=$(cat "$N/ctl.d/redimo-nexus-k9.service.pid")
touch "$N/ctl.d/vault.sealed"; n0=$(ls "$N/backups" | wc -l)
up apply --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 1 && $(j 'vault') = sealed && $(cur) = "$RB" && $(ls "$N/backups" | wc -l) = "$n0" ]] && ok "class 2 with a sealed vault is refused before any change (no backup taken)" || bad "sealed D: $out"
rm -f "$N/ctl.d/vault.sealed"
up apply --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RD" && $(cat "$N/ctl.d/redimo-nexus-vault.service.pid") = "$vpid" && ! -e "$N/ctl.d/vault.sealed" \
   && $(cat "$N/ctl.d/redimo-nexus-k9.service.pid") != "$kpid" && $("$N/ctl" is-active --quiet redimo-nexus-k9.service; echo $?) = 0 \
   && $(j '[s["detail"] for s in steps if s["step"] == "start"][0]') = *redimo-nexus-k9.service* && $(j '[s["detail"] for s in steps if s["step"] == "start"][0]') != *vault* ]] && settle "$RD" \
    && ok "class 2 B->D: the vault keeps running unsealed, the K9 broker stops and starts after it, D serves" || bad "D with vault: $(steps) / $out"
up rollback --approve-manifest "$RB" --restore-backup
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RB" && $(cat "$N/ctl.d/redimo-nexus-vault.service.pid") = "$vpid" && $("$N/ctl" is-active --quiet redimo-nexus-k9.service; echo $?) = 0 ]] && settle "$RB" \
    && ok "rollback D->B with the vault and the K9 broker running" || bad "rollback with vault: $(steps) / $out"
touch "$N/ctl.d/k9.fail"  # the broker does not start: the upgrade fails, the return restores and fails again
up apply --archive "$W/D.zip" --approve-manifest "$RD"
bid=$(j 'backup_id')
[[ $RC_UP = 3 && $(j 'result') = failed && $(steps) = *"failed restore unfence switch rollback_failed"* && -n $bid && $(cur) = "$RB" \
   && $(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["phase"])' "$N/state/upgrade-pending.json") = restored ]] \
    && ok "B->D with a broker that does not start: restored once, the return fails, the journal reads restored" || bad "k9 fail: $(steps) / $out"
rm -f "$N/ctl.d/k9.fail"; "$N/ctl" start redimo-nexus-k9.service redimo-nexus.service
mariadb --no-defaults --socket="$S" -e "CREATE TABLE nexus.upgrade_live_probe (id INT PRIMARY KEY) ENGINE=InnoDB; INSERT INTO nexus.upgrade_live_probe VALUES (41)"
up recover --approve-manifest "$RB"
[[ $RC_UP = 0 && $(j 'result') = ok && $(steps) = "journal restore unfence switch start health" && $(j '[s["detail"] for s in steps if s["step"] == "restore"][0]["already"]') = True \
   && $(cur) = "$RB" && $(has upgrade_live_probe) = 1 && $(locked) = false && ! -e "$N/state/upgrade-pending.json" \
   && $(cat "$N/ctl.d/redimo-nexus-vault.service.pid") = "$vpid" ]] && settle "$RB" \
    && ok "recover after the failed return: no second restore, the write made since stays, B runs, accounts unlocked" || bad "recover once: $(steps) / $out"

# ---- a journal of the earlier version after a restore (VM 119, R4.1): never restored again, attested, completed
rows() { mariadb --no-defaults --socket="$S" -N -e "SELECT COUNT(*) FROM nexus.upgrade_live_probe"; }
touch "$N/ctl.d/k9.fail"
up apply --archive "$W/D.zip" --approve-manifest "$RD"
bid=$(j 'backup_id')
[[ $RC_UP = 3 && $(cur) = "$RB" && $(rows) = 1 ]] || bad "second k9 fail: $(steps) / $out"
rm -f "$N/ctl.d/k9.fail"; "$N/ctl" start redimo-nexus-k9.service redimo-nexus.service; settle "$RB"
mariadb --no-defaults --socket="$S" -e "INSERT INTO nexus.upgrade_live_probe VALUES (42)"  # written after the restore
python3 -c 'import json,sys;p=sys.argv[1];d=json.load(open(p));d.pop("journal_version");d["phase"]="switching";open(p,"w").write(json.dumps(d))' "$N/state/upgrade-pending.json"
cp "$N/state/upgrade-pending.json" "$W/legacy-journal.json"; jsha=$(sha256sum "$W/legacy-journal.json" | cut -c1-64)
up recover --approve-manifest "$RB"
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"never restores it again"* && $(rows) = 2 && $(cur) = "$RB" ]] && cmp -s "$W/legacy-journal.json" "$N/state/upgrade-pending.json" \
    && ok "legacy journal after a restore: a plain recover is refused, nothing changes (the write made since stays)" || bad "legacy plain: $out"
nrec=$(wc -l < "$N/state/releases.jsonl")
attest() {
    up recover --approve-manifest "$RB" --attest-legacy
    python3 -c 'import json,sys;d=json.loads(sys.argv[1]);open(sys.argv[2],"wb").write(json.dumps(d["attestation"],sort_keys=True,separators=(",",":"),ensure_ascii=True).encode())' "$out" "$W/att.json" 2>/dev/null
    asha=$(j 'attestation_sha256')
}
attest
[[ $RC_UP = 0 && $(j 'result') = attested && $(sha256sum "$W/att.json" | cut -c1-64) = "$asha" && $(wc -l < "$N/state/releases.jsonl") = "$nrec" \
   && $(j 'attestation["pending_sha256"]') = "$jsha" && $(j 'attestation["backup_id"]') = "$bid" && $(j 'attestation["manifest"]') = "$RB" ]] && cmp -s "$W/legacy-journal.json" "$N/state/upgrade-pending.json" \
    && ok "--attest-legacy reads only: the attestation names the journal, the backup and B, no receipt is written" || bad "attest: $out"
up recover --approve-manifest "$RB" --attestation "$W/att.json" --attestation-sha256 "$(printf '%064d' 0)"
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"independently relayed digest"* && -e "$N/state/upgrade-pending.json" ]] && ok "a foreign digest of the attestation is refused" || bad "foreign digest: $out"
"$N/ctl" restart redimo-nexus-k9.service
up recover --approve-manifest "$RB" --attestation "$W/att.json" --attestation-sha256 "$asha"
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"started again"* && -e "$N/state/upgrade-pending.json" ]] && ok "a service restarted since the attestation is refused" || bad "restarted since: $out"
attest
kpid=$(cat "$N/ctl.d/redimo-nexus-k9.service.pid"); mpid=$(cat "$N/ctl.d/redimo-nexus.service.pid")
up recover --approve-manifest "$RB" --attestation "$W/att.json" --attestation-sha256 "$asha"
[[ $RC_UP = 0 && $(j 'result') = ok && $(steps) = complete && $(j 'legacy_completion["restore_receipt_sha256"]') = "$asha" && $(rows) = 2 && $(cur) = "$RB" \
   && ! -e "$N/state/upgrade-pending.json" && $(cat "$N/ctl.d/redimo-nexus-k9.service.pid") = "$kpid" && $(cat "$N/ctl.d/redimo-nexus.service.pid") = "$mpid" \
   && $(cat "$N/ctl.d/redimo-nexus-vault.service.pid") = "$vpid" ]] && cmp -s "$W/legacy-journal.json" "$N/state/journals/upgrade-pending-$jsha.json" \
    && ok "complete: recorded without a restore or a restart, both writes stay, the journal is kept byte for byte" || bad "complete: $(steps) / $out"
up recover --approve-manifest "$RB" --attestation "$W/att.json" --attestation-sha256 "$asha"
[[ $RC_UP = 0 && $(j 'result') = unchanged && $(rows) = 2 ]] && ok "the same completion again changes nothing" || bad "repeat: $out"
mariadb --no-defaults --socket="$S" -e "DROP TABLE nexus.upgrade_live_probe"
"$N/ctl" stop redimo-nexus-k9.service redimo-nexus-vault.service; rm -f "$N/ctl.d/vault.unit"

# ---- class 3: a contract unit
up apply --archive "$W/D.zip" --approve-manifest "$RD" >/dev/null
up plan --archive "$W/G.zip" --approve-manifest "$RG"
[[ $(j 'locals()["class"]') = 3 && $(j 'reasons[0]') = *"requires a fenced upgrade"* ]] && ok "plan D->G: a contract unit is class 3" || bad "plan G: $out"
n0=$(ls "$N/backups" | wc -l)
up apply --archive "$W/G.zip" --approve-manifest "$RG"
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"--fenced"* && $(cur) = "$RD" && $(ls "$N/backups" | wc -l) = "$n0" && $(gate) = 403 ]] && ok "class 3 without --fenced is refused before any change" || bad "G unfenced: $out"
# a writer outside the Nexus services (the tool stops only those); the restore restarts the database and ends it
runuser -u nexus-console -- mariadb --no-defaults --socket="$S" -N -e "SELECT SLEEP(600)" >/dev/null 2>&1 & sess=$!
sleep 1
up apply --archive "$W/G.zip" --approve-manifest "$RG" --fenced
# R7 round 1, finding 1: the writers are fenced before the backup; a refusal for an open session takes no backup
# and restores nothing (a restore would drop writes committed after the backup)
[[ $RC_UP = 2 && $(steps) = "classify stage stop database failed unfence switch start health" && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"still open"* && $(cur) = "$RD" && $(has upgrade_probe) = 1 && $(locked) = false && $(ls "$N/backups" | wc -l) = "$n0" ]] \
    && ok "class 3 with a service session still open: the fence refuses before any backup, nothing is restored, D runs, accounts unlocked" || bad "G with a session: $(steps) / $out"
wait $sess
up apply --archive "$W/G.zip" --approve-manifest "$RG" --fenced
[[ $RC_UP = 0 && $(j 'result') = ok && $(steps) = "classify stage stop database fence backup migrate unfence switch start health" && $(cur) = "$RG" && $(has upgrade_probe) = 0 && $(status) = ok && $(locked) = false && ! -e /run/lock/redimo-nexus-migrate.fence && -z $(ls /var/lib/redimo-nexus-migrate/fence-*.json 2>/dev/null) ]] && settle "$RG" \
    && ok "class 3 with stopped writers: fenced before the backup, the runner applies the contract under the held fence, G serves, accounts unlocked, no fence record left" || bad "G fenced: $(steps) / $out"
# R7 round 1, finding 3: interrupted after the durable receipt and before the journal was removed (the journal the
# completed apply wrote last, rebuilt from its receipt): recover completes the upgrade and restores nothing
receipt=$(tail -1 "$N/state/releases.jsonl")
python3 - "$receipt" "$N/state/upgrade-pending.json" <<'PY'
import json, sys
r = json.loads(sys.argv[1])
assert r["mode"] == "apply" and r["result"] == "ok", r
json.dump({"prev": r["prev"], "new": r["new"], "class": r["class"], "services": ["redimo-nexus.service"],
           "phase": "switching", "backup_id": r["backup_id"], "fenced": True, "fence": True,
           "fence_accounts": r.get("fence_accounts", [])}, open(sys.argv[2], "w"))
PY
up rollback --approve-manifest "$RD" --restore-backup
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"recover first"* ]] || bad "rollback over the pending journal: $out"
up recover --approve-manifest "$RD"
[[ $RC_UP = 0 && $(steps) = "journal" && $(j 'steps[0]["detail"]') = *"completed upgrade"* && $(cur) = "$RG" && $(has upgrade_probe) = 0 && ! -e "$N/state/upgrade-pending.json" ]] && settle "$RG" \
    && ok "recover after the durable receipt: the completed upgrade is kept (G runs), nothing restored, journal removed" || bad "recover after the receipt: $(steps) / $out"
# the backup was taken under the fence: rollback restores it and unlocks the accounts it locked
up rollback --approve-manifest "$RD" --restore-backup
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RD" && $(has upgrade_probe) = 1 && $(locked) = false && $(status) = ok ]] && settle "$RD" \
    && ok "rollback G->D restores the backup taken under the fence and unlocks the accounts" || bad "rollback G->D: $(steps) / $out / locked=$(locked)"
"$N/ctl" stop redimo-nexus.service; "$N/ctl" stop mariadb.service; rm -rf -- "$N"  # room on tmpfs for the next node

# ---- node 2: the release before the runner (90de4117) as it is: its system units differ from B's
use n2 18748; node n2 "$RA0" 18748 A0 || { echo "FAIL node 2 setup"; exit 1; }
settle "$RA0" && ok "node 2 runs the release before the runner" || bad "node 2: $(served) $(gate)"
up plan --archive "$W/B.zip" --approve-manifest "$RB"
[[ $(j 'locals()["class"]') = 3 && $(j 'reasons[0]') = *"no unit manifest"* ]] && ok "plan 90de4117->B: class 3 (adoption)" || bad "plan adoption: $out"
up apply --archive "$W/B.zip" --approve-manifest "$RB" --fenced
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"installation step"* && $(cur) = "$RA0" && ! -d "$N/backups" ]] \
    && ok "90de4117->B is refused even with --fenced: its system units changed and need setup-ubuntu.sh (nothing changed)" || bad "90de4117 system files: $out"
"$N/ctl" stop redimo-nexus.service; "$N/ctl" stop mariadb.service; rm -rf -- "$N"

# ---- node 3: code and schema of 90de4117 with the system units of B (the installation step already ran)
use n3 18749; node n3 "$RA1" 18749 A1 || { echo "FAIL node 3 setup"; exit 1; }
settle "$RA1" && ok "node 3 runs 90de4117 with current system units" || bad "node 3: $(served) $(gate)"
up apply --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"--fenced"* && $(cur) = "$RA1" ]] && ok "adoption without --fenced is refused" || bad "adoption unfenced: $out"
up apply --archive "$W/B.zip" --approve-manifest "$RB" --fenced
[[ $RC_UP = 0 && $(j 'result') = ok && $(j '[s["detail"] for s in steps if s["step"] == "database"][0]') = unregistered && $(cur) = "$RB" && $(status) = ok && $(locked) = false ]] && settle "$RB" \
    && ok "->B --fenced: verified backup, adoption by the runner of B, register ok, B serves with an open gate, accounts unlocked" || bad "adoption: $(steps) / $out"
python3 -I -B "$NEW/nexus_migrate.py" classes --socket "$S" >/dev/null && ok "the adopted installation classifies every column" || bad "classes after adoption"
[ "$fail" = 0 ] && echo "RESULT NEXUS UPGRADE DB PASS" || echo "RESULT NEXUS UPGRADE DB FAIL"
exit "$fail"
