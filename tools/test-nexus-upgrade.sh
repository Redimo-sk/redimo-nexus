#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# foundation/nexus_upgrade.py on a simulated node (root, no systemd, no network): systemctl and the service are
# stand-ins (tools/nexus_upgrade_fixture.py), the releases are real copies of foundation/ with small edits.
# Checks: class 1 there and back, a failing class 1 switches back, class 2 without a database fails before any
# database change, changed system files stay refused (classes 2 and 3 with MariaDB: tools/test-nexus-upgrade-db.sh),
# an interrupted upgrade is recovered, the same release twice changes nothing, the tool deploys from the unpacked
# archive onto a release that does not have it yet, a held lock refuses; the vault is never restarted, a sealed or
# stopped vault refuses before any change and the K9 broker restarts after it (incident 4.1 on VM 119, 8. 12. 2026).
#   bash tools/test-nexus-upgrade.sh [FOUNDATION_DIR]      (run inside a container started with --init)
set -u
F=$(realpath "${1:-$(dirname "$0")/../foundation}"); TOOLS=$(dirname "$(realpath "$0")")
fail=0; ok() { echo "OK   $1"; }; bad() { echo "FAIL $1"; fail=1; }
W=$(mktemp -d)
# Stop only the stand-ins of this run: the processes in its own pid files whose command line names its own
# working directory. Fixtures of another run, even of the same script, are left alone.
own() { [[ $1 =~ ^[0-9]+$ && -r /proc/$1/cmdline ]] && tr '\0' ' ' < "/proc/$1/cmdline" | grep -qF -- "$W/"; }
cleanup() {
    local f p
    for f in "$W"/ctl.d/*.pid; do
        [[ -f $f ]] || continue; p=$(cat -- "$f")
        if own "$p"; then kill "$p" 2>/dev/null; for _ in $(seq 1 50); do own "$p" || break; sleep .1; done; own "$p" && kill -9 "$p"; fi
    done
    rm -rf -- "$W"
}
trap cleanup EXIT
PORT=18745; chmod 755 "$W"
resum() { (cd "$1" && sha256sum $(ls | grep -v '^SHA256SUMS$' | LC_ALL=C sort) > SHA256SUMS); }
rev() { sha256sum "$1/SHA256SUMS" | cut -c1-64; }
mkrel() {  # $1 name: copy of foundation/, then the edit given as the remaining command, resummed and zipped
    local d="$W/src/$1"; shift; mkdir -p "$d"; cp -a "$F/." "$d/"; rm -f "$d/SHA256SUMS"
    (cd "$d" && eval "$*"); resum "$d"
    python3 - "$d" "$W/$(basename "$d").zip" <<'PY'
import sys, zipfile
from pathlib import Path
d = Path(sys.argv[1])
with zipfile.ZipFile(sys.argv[2], "w", zipfile.ZIP_DEFLATED) as z:
    for p in sorted(d.iterdir()):
        z.write(p, p.name)
PY
}
mkrel A 'rm nexus_upgrade.py'                       # an installed release that does not have the tool yet
mkrel B 'printf "\n" >> README.md'                  # code and documents only
mkrel C 'printf "\n" >> README.md; echo probe > health-probe-fail'
mkrel D 'printf "\n" >> README.md; printf "USE nexus;\nCREATE TABLE IF NOT EXISTS upgrade_probe (id INT PRIMARY KEY) ENGINE=InnoDB;\n" > probe-expand.sql; python3 -c "
import hashlib, json; m = json.load(open(\"schema-migrations.json\")); n = max(int(u[\"id\"]) for u in m[\"units\"]) + 1
m[\"units\"].append({\"id\": \"%04d\" % n, \"file\": \"probe-expand.sql\", \"kind\": \"expand\", \"rerunnable\": True,
  \"sha256\": hashlib.sha256(open(\"probe-expand.sql\", \"rb\").read()).hexdigest(), \"rollback\": \"unused table\"})
open(\"schema-migrations.json\", \"w\").write(json.dumps(m, indent=1) + \"\n\")"'
mkrel E 'printf "# probe\n" >> redimo-nexus.service'
RA=$(rev "$W/src/A"); RB=$(rev "$W/src/B"); RC=$(rev "$W/src/C"); RD=$(rev "$W/src/D"); RE=$(rev "$W/src/E")

# the node: release A installed and running
mkdir -p "$W/opt/releases/$RA" "$W/state" "$W/lock" "$W/ctl.d"; cp -a "$W/src/A/." "$W/opt/releases/$RA/"
chown -R 0:0 "$W/opt/releases/$RA"; chmod 755 "$W/opt/releases/$RA"; chmod 644 "$W/opt/releases/$RA"/*; ln -s "$W/opt/releases/$RA" "$W/opt/current"; echo "$RA" > "$W/state/revision"
printf '#!/bin/sh\nexec python3 -I -B %s ctl %s %s %s "$@"\n' "$TOOLS/nexus_upgrade_fixture.py" "$W/ctl.d" "$W/opt" "$PORT" > "$W/ctl"
chmod 755 "$W/ctl"; "$W/ctl" restart redimo-nexus.service
mkdir "$W/unpacked"; (cd "$W/unpacked" && python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall()" "$W/B.zip")
up() {  # $1 tool dir, rest: arguments; prints the JSON report, exit status of the tool in $RC_UP
    local dir=$1; shift
    out=$(python3 -I -B "$dir/nexus_upgrade.py" "$@" --base "$W/opt" --state "$W/state" --lock "$W/lock/setup.lock" \
          --systemctl "$W/ctl" --port "$PORT" --health-seconds 8 --vault-socket "$W/ctl.d/bao.sock" 2>&1); RC_UP=$?
}
j() { python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print(eval(sys.argv[2],{},d))' "$out" "$1" 2>/dev/null; }
cur() { basename "$(readlink "$W/opt/current")"; }
served() { python3 -c 'import hashlib,io,sys,urllib.request,zipfile;z=zipfile.ZipFile(io.BytesIO(urllib.request.urlopen("http://127.0.0.1:%s/source"%sys.argv[1]).read()));print(hashlib.sha256(z.read("SHA256SUMS")).hexdigest())' "$PORT" 2>/dev/null; }
for _ in $(seq 40); do [[ $(served) = "$RA" ]] && break; sleep .2; done
[[ $(served) = "$RA" ]] && ok "simulated node runs release A" || bad "fixture service did not start"
[[ ! -e "$W/opt/releases/$RA/nexus_upgrade.py" ]] && ok "release A does not have the tool" || bad "release A has the tool"

up "$W/unpacked" plan --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 0 && $(j 'result') = planned && $(j 'locals()["class"]') = 1 && $(cur) = "$RA" && ! -e "$W/state/releases.jsonl" ]] && ok "plan A->B: class 1, nothing changed, no record" || bad "plan: $out"
up "$W/unpacked" apply --archive "$W/B.zip" --approve-manifest "$RA"
[[ $RC_UP = 1 && $(j 'result') = refused && $(cur) = "$RA" ]] && ok "an archive that is not the approved release is refused" || bad "approval: $out"
up "$W/unpacked" apply --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RB" && $(served) = "$RB" && $(j 'health["served"]') = "$RB" && $(cat "$W/state/revision") = "$RB" ]] && ok "apply A->B from the unpacked archive onto a release without the tool: switched, restarted, the running process serves B" || bad "apply A->B: $out"
[[ $(wc -l < "$W/state/releases.jsonl") = 2 && $(tail -1 "$W/state/releases.jsonl" | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["prev"][:8],d["new"][:8],d["class"],d["result"],len(d["steps"]))') = "${RA:0:8} ${RB:0:8} 1 ok 5" ]] && ok "the record has prev, new, class, steps and result" || bad "record: $(tail -1 "$W/state/releases.jsonl")"
pid=$(cat "$W/ctl.d/redimo-nexus.service.pid")
up "$W/opt/current" apply --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 0 && $(j 'result') = unchanged && $(cat "$W/ctl.d/redimo-nexus.service.pid") = "$pid" ]] && ok "the same release again changes nothing and restarts nothing" || bad "repeat: $out"
up "$W/opt/current" rollback --approve-manifest "$RA"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RA" && $(served) = "$RA" ]] && ok "rollback B->A: the previous release runs and is verified" || bad "rollback: $out"
up "$W/unpacked" apply --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 0 && $(cur) = "$RB" ]] && ok "apply A->B again after the rollback" || bad "re-apply: $out"
up "$W/opt/current" apply --archive "$W/C.zip" --approve-manifest "$RC"
[[ $RC_UP = 2 && $(j 'result') = failed_rolled_back && $(j 'rolled_back') = True && $(cur) = "$RB" && $(served) = "$RB" && ! -e "$W/state/upgrade-pending.json" ]] && ok "a release that fails its health check (closed owner boundary) is switched back to B and B is verified" || bad "failing class 1: $out"
up "$W/opt/current" plan --archive "$W/D.zip" --approve-manifest "$RD"
[[ $(j 'locals()["class"]') = 2 && $(j 'reasons[0]') = *"new expand unit"* ]] && ok "plan B->D: a new expand unit is class 2" || bad "plan class 2: $out"
up "$W/opt/current" apply --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 2 && $(j 'result') = failed_rolled_back && $(j '[s["step"] for s in steps if s["step"] == "restore"]') = '[]' && $(cur) = "$RB" && $(served) = "$RB" && ! -e "$W/state/upgrade-pending.json" ]] && ok "class 2 without a database fails before any database change, restores nothing and B runs again (database path: test-nexus-upgrade-db.sh)" || bad "class 2 apply: $out"
up "$W/opt/current" apply --archive "$W/E.zip" --approve-manifest "$RE" --fenced
[[ $RC_UP = 1 && $(j 'locals()["class"]') = 3 && $(j 'reasons[0]') = *redimo-nexus.service* && $(j 'steps[-1]["detail"]') = *"installation step"* && $(cur) = "$RB" ]] && ok "a changed service unit is class 3 and refused even with --fenced" || bad "class 3: $out"
# an upgrade B->C interrupted after the switch: the journal is written, current points to C, C runs
printf '{"prev": "%s", "new": "%s", "class": 1, "services": ["redimo-nexus.service"]}' "$RB" "$RC" > "$W/state/upgrade-pending.json"
ln -sfn "$W/opt/releases/$RC" "$W/opt/current.tmp" && mv -T "$W/opt/current.tmp" "$W/opt/current"; "$W/ctl" restart redimo-nexus.service
up "$W/opt/current" apply --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"recover first"* ]] && ok "apply refuses while an interrupted upgrade is pending" || bad "apply over a pending upgrade: $out"
up "$W/unpacked" recover --approve-manifest "$RB"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RB" && $(served) = "$RB" && ! -e "$W/state/upgrade-pending.json" ]] && ok "recover returns to B and verifies it" || bad "recover: $out"
# ---- incident 4.1 (VM 119, 8. 12. 2026): the vault is never restarted; the K9 broker needs it running unsealed
touch "$W/ctl.d/vault.unit"; "$W/ctl" start redimo-nexus-vault.service; rm -f "$W/ctl.d/vault.sealed"
"$W/ctl" start redimo-nexus-k9.service
vpid=$(cat "$W/ctl.d/redimo-nexus-vault.service.pid"); kpid=$(cat "$W/ctl.d/redimo-nexus-k9.service.pid")
touch "$W/ctl.d/vault.sealed"
up "$W/unpacked" plan --archive "$W/A.zip" --approve-manifest "$RA"
[[ $RC_UP = 0 && $(j 'vault') = sealed && $(j 'str(refused)') = *"unseals it first"* ]] && ok "plan shows the sealed vault as a refusal" || bad "plan sealed: $out"
up "$W/unpacked" apply --archive "$W/A.zip" --approve-manifest "$RA"
[[ $RC_UP = 1 && $(j 'vault') = sealed && $(j 'steps[-1]["detail"]') = *"unseals it first"* && $(cur) = "$RB" && $(cat "$W/ctl.d/redimo-nexus-k9.service.pid") = "$kpid" ]] \
    && ok "a sealed vault refuses the switch before any change" || bad "apply sealed: $out"
rm -f "$W/ctl.d/vault.sealed"
up "$W/unpacked" apply --archive "$W/A.zip" --approve-manifest "$RA"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RA" && $(served) = "$RA" && $(j 'vault') = ready \
   && $(cat "$W/ctl.d/redimo-nexus-vault.service.pid") = "$vpid" && ! -e "$W/ctl.d/vault.sealed" \
   && $(cat "$W/ctl.d/redimo-nexus-k9.service.pid") != "$kpid" && $("$W/ctl" is-active --quiet redimo-nexus-k9.service; echo $?) = 0 \
   && $(j '[s["detail"] for s in steps if s["step"] == "restart"][0]') != *vault* ]] \
    && ok "class 1 B->A: the vault keeps running unsealed, the K9 broker restarts, A serves" || bad "apply with vault: $out"
# OpenBao after an unseal: a standby (sealed=false, sys/health 429, storage read only) is waited for, never taken as ready
touch "$W/ctl.d/vault.standby"
up "$W/unpacked" plan --archive "$W/B.zip" --approve-manifest "$RB" --vault-wait 2
[[ $RC_UP = 0 && $(j 'vault') = standby && $(j 'str(refused)') = *"unseals it first"* ]] && ok "plan: a standby that stays one is a refusal" || bad "plan standby: $out"
kpid=$(cat "$W/ctl.d/redimo-nexus-k9.service.pid")
up "$W/unpacked" apply --archive "$W/B.zip" --approve-manifest "$RB" --vault-wait 2
[[ $RC_UP = 1 && $(j 'vault') = standby && $(cur) = "$RA" && $(cat "$W/ctl.d/redimo-nexus-k9.service.pid") = "$kpid" ]] && ok "apply: a standby that stays one refuses before any change" || bad "apply standby: $out"
(sleep 3; rm -f "$W/ctl.d/vault.standby") & t0=$SECONDS
up "$W/unpacked" plan --archive "$W/B.zip" --approve-manifest "$RB" --vault-wait 20
wait
[[ $RC_UP = 0 && $(j 'vault') = ready && $(j 'str(refused)') != *vault* && $((SECONDS - t0)) -ge 2 ]] && ok "plan waits for the standby to become active, then the vault is ready" || bad "plan standby wait: $out"
"$W/ctl" stop redimo-nexus-vault.service
up "$W/unpacked" apply --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 1 && $(j 'vault') = inactive && $(cur) = "$RA" ]] && ok "a stopped vault refuses before any change" || bad "apply vault stopped: $out"
"$W/ctl" start redimo-nexus-vault.service; rm -f "$W/ctl.d/vault.sealed"
up "$W/unpacked" rollback --approve-manifest "$RB"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RB" && $(served) = "$RB" && $(j 'vault') = ready ]] && ok "rollback A->B with the vault running unsealed" || bad "rollback with vault: $out"
"$W/ctl" stop redimo-nexus-k9.service redimo-nexus-vault.service; rm -f "$W/ctl.d/vault.unit"
exec 9>"$W/lock/setup.lock"; flock 9
up "$W/opt/current" plan --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 1 && $(j 'steps[-1]["detail"]') = *"another installation"* ]] && ok "a held setup lock refuses" || bad "lock: $out"
exec 9>&-
out=$(python3 -I "$TOOLS/test_nexus_upgrade.py" 2>&1 | tail -1); [[ $out = OK ]] && ok "release_class unit tests" || bad "release_class: $out"
[ "$fail" = 0 ] && echo "RESULT NEXUS UPGRADE PASS" || echo "RESULT NEXUS UPGRADE FAIL"
exit "$fail"
