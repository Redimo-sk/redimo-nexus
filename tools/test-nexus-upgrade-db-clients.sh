#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Clients of the database outside the release services (2001087, 2000907) around foundation/nexus_upgrade.py, on a
# simulated node with MariaDB (root, no systemd, no network, synthetic values only; tools/nexus_upgrade_fixture.py).
# Checks: (1) a class 1 switch leaves the bridge, the gateway and the K9 sockets running (same PID); (2) class 2 stops
# them before the database step and starts them after it; (3) a client that did not run before stays stopped;
# (4) while they are stopped nothing starts them (Restart=, a socket: DIR/poke), the masks are gone afterwards;
# (5) a client that is not active within the wait fails the check: apply returns to the previous release, and a return
# that cannot start it ends as failed and names it. A mutant without masks must be caught by (4).
# R7 round 1 (15. 12. 2026): the audit-seal timer and its service are clients too (R7-05); (6) a listing systemd does
# not complete fails before anything stops and recover finishes later (R7-02); (7) an interruption after the masks
# were journaled whose masks are gone (/run lost) and (8) one during the removal of the masks: recover masks again,
# nothing starts a client meanwhile, the masks are gone afterwards (R7-01); (9) a client up once and down again while
# another one starts fails the check (R7-04).
#   bash tools/test-nexus-upgrade-db-clients.sh NEW_FOUNDATION   (run inside a container started with --init)
set -u
NEW=$(realpath "$1"); TOOLS=$(dirname "$(realpath "$0")")
fail=0; ok() { echo "OK   $1"; }; bad() { echo "FAIL $1"; fail=1; }
W=$(mktemp -d /tmp/k3c.XXXX); chmod 755 "${W:?}"
cleanup() { for c in "${W:?}"/n*/ctl; do [ -x "$c" ] || continue; for u in redimo-nexus.service mariadb.service; do "$c" stop $u; done; done
            pkill -f nexus_upgrade_fixture.py; rm -rf -- "${W:?}"; }; trap cleanup EXIT
getent passwd nexus-console >/dev/null || useradd -r -M -s /usr/sbin/nologin nexus-console
echo "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) server=$(mariadbd --version | cut -d' ' -f4)"
resum() { (cd "$1" && sha256sum $(ls | grep -v '^SHA256SUMS$' | LC_ALL=C sort) > SHA256SUMS); }
rev() { sha256sum "$1/SHA256SUMS" | cut -c1-64; }
addunit() {
    printf '%s\n' "$3" > "$1"
    python3 - "$1" "$2" <<'PY'
import hashlib, json, sys
f, kind = sys.argv[1], sys.argv[2]
m = json.load(open("schema-migrations.json")); n = max(int(u["id"]) for u in m["units"]) + 1
m["units"].append({"id": "%04d" % n, "file": f, "kind": kind, "sha256": hashlib.sha256(open(f, "rb").read()).hexdigest(),
                   "rollback": "synthetic test unit; the backup taken before the upgrade restores the previous schema"})
open("schema-migrations.json", "w").write(json.dumps(m, indent=1) + "\n")
PY
}
mkrel() {
    local name=$1 d="${W:?}/src/$1" src=$2; shift 2; mkdir -p "$d"; cp -a "$src/." "$d/"; rm -f -- "${d:?}/SHA256SUMS"
    (cd "$d" && eval "$*"); resum "$d"
    python3 -c 'import sys, zipfile, pathlib
d = pathlib.Path(sys.argv[1])
with zipfile.ZipFile(sys.argv[2], "w", zipfile.ZIP_DEFLATED) as z:
    [z.write(p, p.name) for p in sorted(d.iterdir())]' "$d" "$W/$name.zip"
}
mkrel B "$NEW" 'true'
mkrel C "$W/src/B" 'echo "// class 1 probe" >> agent-wizard.js'
mkrel D "$W/src/B" 'addunit probe-clients.sql expand "USE nexus;
CREATE TABLE IF NOT EXISTS upgrade_probe_clients (id INT PRIMARY KEY) ENGINE=InnoDB;"'
mkrel E "$W/src/D" 'addunit probe-clients2.sql expand "USE nexus;
CREATE TABLE IF NOT EXISTS upgrade_probe_clients2 (id INT PRIMARY KEY) ENGINE=InnoDB;"'
RB=$(rev "$W/src/B"); RC=$(rev "$W/src/C"); RD=$(rev "$W/src/D"); RE=$(rev "$W/src/E")
GW=redimo-nexus-brana-boti.service; BR=redimo-nexus-most.service; LS=redimo-nexus-k9-lease-files.socket
CS=redimo-nexus-k9-console.socket; WK=redimo-nexus-k9-worker@kimi.socket
TS=redimo-nexus-audit-seal.timer; AS=redimo-nexus-audit-seal.service; UT=redimo-nexus-update.timer
node() {  # $1 node, $2 installed release, $3 port, $4 source: the release, its database and the clients
    local n=$W/$1; mkdir -p "$n/opt/releases/$2" "$n/state" "$n/lock" "$n/ctl.d/units" "$n/db"; chown mysql: "$n/db"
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
    for u in $GW $BR $LS $CS $WK $TS $AS; do touch "$n/ctl.d/units/$u" "$n/ctl.d/$u.enabled"; done
    for u in $BR $GW $LS $CS $TS; do "$n/ctl" start $u; done   # the kimi worker socket and audit-seal.service: loaded, not running
}
use() { N=$W/$1; S=$N/db/db.sock; PORT=$2; D=$N/ctl.d; }
up() {
    out=$(python3 -I -B "${UPG:-$NEW/nexus_upgrade.py}" "$@" --base "$N/opt" --state "$N/state" --lock "$N/lock/setup.lock" \
          --systemctl "$N/ctl" --port "$PORT" --health-seconds 15 --socket "$S" --backups "$N/backups" \
          --vault-socket "$D/bao.sock" --unit-masks "$D/masks" --k9-adapters "$D/k9-adapters" --client-wait 4 2>&1); RC_UP=$?
}
j() { python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print(eval(sys.argv[2],{},d))' "$out" "$1" 2>/dev/null; }
steps() { j '" ".join(s["step"] for s in steps)'; }
cur() { basename "$(readlink "$N/opt/current")"; }
pid() { cat "$D/$1.pid" 2>/dev/null; }
up_() { kill -0 "$(pid "$1")" 2>/dev/null; }
pids() { for u in $GW $BR $LS $CS $TS; do printf '%s ' "$(pid $u)"; done; }
allup() { up_ $GW && up_ $BR && up_ $LS && up_ $CS && up_ $TS; }
served() { python3 -c 'import hashlib,io,sys,urllib.request,zipfile;z=zipfile.ZipFile(io.BytesIO(urllib.request.urlopen("http://127.0.0.1:%s/source"%sys.argv[1]).read()));print(hashlib.sha256(z.read("SHA256SUMS")).hexdigest())' "$PORT" 2>/dev/null; }
settle() { for _ in $(seq 50); do [[ $(served) = "$1" ]] && return 0; sleep .2; done; return 1; }
window() {  # outside starts of the clients themselves (not of the release services their sockets activate: the release
            # stop step stops those) between the tool's first stop of a client and the
            # removal of its masks (daemon-reload) or its first start of one
    python3 - "$D/ctl.log" "$@" <<'PY'
import sys
lines = open(sys.argv[1]).read().splitlines(); clients = set(sys.argv[2:])
first_stop = next(i for i, l in enumerate(lines) if l.startswith("ctl stop ") and l.split()[2] in clients)
resume = next((i for i, l in enumerate(lines) if i > first_stop and (l.startswith("ctl daemon-reload") or
               (l.startswith("ctl start ") and l.split()[2] in clients))), len(lines))
if resume < len(lines) and lines[resume].startswith("ctl daemon-reload"):
  while lines[resume - 1].startswith("poke "):
    resume -= 1  # a call logs its pokes before itself: these ran inside the daemon-reload after the masks were removed
inside = lines[first_stop:resume]
started = [l for l in inside if l.startswith("poke ") and l.split()[1] in clients and l.endswith(" started")]
refused = [l for l in inside if l.startswith("poke ") and l.split()[1] in clients and l.endswith(" masked")]
print("started=%d masked=%d" % (len(started), len(refused)))
for l in started: sys.stderr.write("  outside start: %s (after: %s)\n" % (l, lines[lines.index(l) - 1] if lines.index(l) else "-"))
PY
}

use n1 18761; node n1 "$RB" 18761 B || { echo "FAIL node setup"; exit 1; }
settle "$RB" && up_ $GW && up_ $BR && up_ $LS && up_ $CS && ! up_ $WK && ok "node runs B, the bridge, the gateway and two K9 sockets run, the kimi worker socket does not" || bad "setup"
# ---- (1) class 1
up plan --archive "$W/C.zip" --approve-manifest "$RC"
[[ $(j 'locals()["class"]') = 1 ]] && ok "plan B->C: class 1" || bad "plan C: $out"
P0=$(pids); up apply --archive "$W/C.zip" --approve-manifest "$RC"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RC" && $(pids) = "$P0" && $(steps) != *db_clients* ]] \
    && ok "(1) class 1 B->C: the clients keep their PIDs, no client step" || bad "(1) class 1: $P0 / $(pids) / $out"
# ---- (2)-(4) class 2 with something that would start the clients
printf '%s %s %s\n' $GW $BR $TS > "$D/poke"; : > "$D/ctl.log"
P1=$(pids); up apply --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RD" && $(steps) = "classify stage db_clients_stop stop database fence backup migrate unfence switch start db_clients_start health" ]] \
    && ok "(2) class 2 C->D: clients stopped before the database step and started after it" || bad "(2) steps: $(steps) / $out"
STOPPED=$(j '[c["unit"] for c in [s for s in steps if s["step"] == "db_clients_stop"][0]["detail"]["stopped"]]')
STARTED=$(j '[c["unit"] for c in [s for s in steps if s["step"] == "db_clients_start"][0]["detail"]["started"]]')
echo "  stopped: $STOPPED"; echo "  started: $STARTED"
[[ $STOPPED = "['$TS', '$CS', '$LS', '$WK', '$AS', '$GW', '$BR']" && $STARTED = "['$BR', '$GW', '$LS', '$CS', '$TS']" ]] \
    && ok "(2) the report names each stopped and started unit: the timer first, then sockets, services, the gateway before the bridge, start in reverse" || bad "(2) report order"
P2=$(pids); allup && [[ $P2 != "$P1" ]] && ok "(2) all five run again with new PIDs" || bad "(2) after: $P1 / $P2"
! up_ $WK && ! up_ $AS && ! grep -q "^ctl start $WK\|^ctl start $AS" "$D/ctl.log" && ok "(3) the kimi worker socket and audit-seal.service that did not run before stay stopped and are never started" || bad "(3) worker socket / audit-seal"
w=$(window $GW $BR $LS $CS $TS $AS)
[[ $w = "started=0 masked="* && ${w#*masked=} -gt 0 ]] && ok "(4) while stopped, every outside start is refused by the mask ($w)" || bad "(4) window: $w"
[[ -z $(ls -A "$D/masks" 2>/dev/null) && ! -e "$N/state/upgrade-pending.json" ]] && ok "(4) the masks are gone after the run, no journal left" || bad "(4) masks left: $(ls "$D/masks")"
rm -f -- "${D:?}/poke"
# ---- (5) a client that is not active within the wait
echo 1 > "$D/$GW.nostart"
up apply --archive "$W/E.zip" --approve-manifest "$RE"
[[ $RC_UP = 2 && $(j 'result') = failed_rolled_back && $(cur) = "$RD" && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"$GW"* ]] && settle "$RD" && up_ $GW \
    && ok "(5) apply D->E: the gateway is not active within the wait, the check fails and D runs again with the gateway" || bad "(5a) $(steps) / $out"
echo 2 > "$D/$GW.nostart"
up apply --archive "$W/E.zip" --approve-manifest "$RE"
[[ $(j 'result') = failed && $(j 'steps[-1]["step"]') = rollback_failed && $(j 'steps[-1]["detail"]') = *"$GW"* && -z $(ls -A "$D/masks" 2>/dev/null) ]] \
    && ok "(5) when the return cannot start it either: failed, naming $GW, no mask left" || bad "(5b) result=$(j result) masks=$(ls -A "$D/masks" 2>/dev/null | tr '\n' ' ') last=$(j 'str(steps[-1])')"
rm -f -- "${D:?}/${GW:?}.nostart"
# (5b) left the journal: recover brings D back with its clients
up recover --approve-manifest "$RD"; settle "$RD"; allup || bad "(5b) recover: $(steps) / $out"
# ---- (6) systemd does not list the clients (R7-02)
P6=$(pids); touch "$D/fail-list-units"
up apply --archive "$W/E.zip" --approve-manifest "$RE"
[[ $(j 'result') = failed && $(cur) = "$RD" && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"did not list"* && $(pids) = "$P6" && -e $N/state/upgrade-pending.json ]] \
    && ok "(6) a listing systemd does not complete is a failure before anything stops (same PIDs, D current, journal kept)" || bad "(6a) $(steps) / $out"
rm -f -- "${D:?}/fail-list-units"; up recover --approve-manifest "$RD"
[[ $RC_UP = 0 && $(cur) = "$RD" && ! -e $N/state/upgrade-pending.json ]] && settle "$RD" && allup && ok "(6) once systemd answers, recover finishes: D runs with its clients" || bad "(6b) $(steps) / $out"
interrupted() {  # $1 the reload that kills the tool, $2 wipe or keep, $3 late: a timer loaded and started before recover
    printf '%s %s %s\n' $GW $BR $TS > "$D/poke"; rm -f -- "${D:?}/reload-count"; echo "$1 $2" > "$D/kill-on-reload"
    up apply --archive "$W/E.zip" --approve-manifest "$RE"; local rc=$RC_UP
    grep -q "^killed reload=$1" "$D/ctl.log" && [[ -e $N/state/upgrade-pending.json && $rc = 137 ]] || { echo "  not interrupted: rc=$rc"; return 1; }
    left=$(ls -A "$D/masks" 2>/dev/null | wc -l)
    if [ "${3:-}" = late ]; then touch "$D/units/$UT" "$D/$UT.enabled"; "$N/ctl" start $UT; fi
    : > "$D/ctl.log"
    up recover --approve-manifest "$RD"
    w=$(window $GW $BR $LS $CS $TS $AS); echo "  masks before recover: $left, window: $w, steps: $(steps)"
    [[ $RC_UP = 0 && $(cur) = "$RD" && ! -e $N/state/upgrade-pending.json && $w = "started=0 masked="* && ${w#*masked=} -gt 0 && -z $(ls -A "$D/masks" 2>/dev/null) ]] && settle "$RD" && allup
}
# ---- (7) killed at the first reload (masks journaled, made, never loaded), /run emptied
interrupted 1 wipe late && ok "(7) interrupted after the masks were journaled, /run emptied: recover masks again, nothing starts a client, the masks are gone after it" || bad "(7) $out"
ST7=$(j '[c["unit"] for c in [s for s in steps if s["step"] == "db_clients_stop"][0]["detail"]["stopped"]]')
[[ $ST7 = "['$TS', '$UT', '$CS', '$LS', '$WK', '$AS', '$GW', '$BR']" ]] && up_ $UT \
    && ok "(7) the update timer loaded after the journal joins it in the stop order (timers first) and runs again" || bad "(7) order: $ST7"
# ---- (8) killed at the reload that follows the removal of the masks (journal still lists them, clients stopped)
interrupted 2 keep && ok "(8) interrupted during the removal of the masks: recover masks again and starts the clients that ran" || bad "(8) $out"
rm -f -- "${D:?}/poke"
# ---- (9) a client up once and down again while another starts (R7-04)
echo 1.5 > "$D/$BR.flap"; echo 2.5 > "$D/$GW.late"
up apply --archive "$W/E.zip" --approve-manifest "$RE"
[[ $RC_UP = 2 && $(j 'result') = failed_rolled_back && $(cur) = "$RD" && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"$BR"* ]] && settle "$RD" && allup \
    && ok "(9) the bridge was active, ended while the gateway started: the check fails naming it, D runs again with all clients" || bad "(9) $(steps) / $out"
rm -f -- "${D:?}/${BR:?}.flap" "${D:?}/${GW:?}.late"
# ---- (10) a state that is neither inactive nor failed after the stop is not a stopped client (R7 round 2)
echo unknown > "$D/$LS.state"
up apply --archive "$W/E.zip" --approve-manifest "$RE"
[[ $(j 'result') != ok && $(cur) = "$RD" && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"$LS (unknown)"* ]] \
    && ok "(10) a client reporting an unknown state after the stop fails the database step ($(j 'result'))" || bad "(10) $(steps) / $out"
rm -f -- "${D:?}/${LS:?}.state"; up recover --approve-manifest "$RD"; [[ $RC_UP = 0 && $(cur) = "$RD" ]] && settle "$RD" && allup || bad "(10) recover: $(steps) / $out"
"$N/ctl" stop redimo-nexus.service; for u in $GW $BR $LS $CS $TS $UT; do "$N/ctl" stop $u; done; "$N/ctl" stop mariadb.service
# ---- mutant: no masks
use n2 18762; node n2 "$RB" 18762 B || { echo "FAIL node 2 setup"; exit 1; }
settle "$RB"; M=$W/mutant; mkdir -p "$M"; cp -a "$NEW/." "$M/"
python3 - "$M/nexus_upgrade.py" <<'PY'
import sys; p = sys.argv[1]; s = open(p).read()
for old in ('(self.unit_masks / n).symlink_to("/dev/null")', 'require(not unmasked, '):
    assert s.count(old) == 1, (old, s.count(old))
s = s.replace('(self.unit_masks / n).symlink_to("/dev/null")', 'pass').replace('require(not unmasked, ', 'require(True or not unmasked, ')
open(p, "w").write(s)
PY
printf '%s %s %s\n' $GW $BR $TS > "$D/poke"; : > "$D/ctl.log"
UPG=$M/nexus_upgrade.py up apply --archive "$W/D.zip" --approve-manifest "$RD"
w=$(window $GW $BR $LS $CS $TS $AS)
[[ $w != "started=0 "* ]] && ok "mutant without masks: outside starts happen while the database changes ($w), the check catches it" || bad "mutant not caught: $w"
rm -f -- "${D:?}/poke"
[ "$fail" = 0 ] && echo "RESULT NEXUS UPGRADE DB CLIENTS PASS" || echo "RESULT NEXUS UPGRADE DB CLIENTS FAIL"
exit "$fail"
