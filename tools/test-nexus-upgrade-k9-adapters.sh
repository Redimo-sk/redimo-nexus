#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# K9 adapters with the upgrade controller (2001539): foundation/nexus_upgrade.py keeps the adapter directory equal to
# the adapters of the release it switches to, through foundation/nexus_k9_adapters.py, on a simulated node with
# MariaDB (root, no systemd, no network, synthetic adapter bytes only). The node starts as VM 119 did on 15. 12. 2026:
# an old deepseek adapter and no kimi adapter. Checks:
# (1) class 1 apply whose health fails: the new set is installed before the switch and the WHOLE previous set is put
#     back by the automatic return (old deepseek again; the kimi file of the new set stays as an extra file);
# (2) class 1 apply: deepseek replaced, kimi installed (Kimi is active), 8/8 verified after the health check, the
#     suspended methods (anthropic, openai, xai) reported, root:root 0755;
# (3) explicit rollback of class 1 puts back the previous set;
# (4) class 2 apply changes an adapter, a failing class 2 apply returns (return_to) to the previous set, an explicit
#     class 2 rollback (--restore-backup) puts back the set of the release before;
# (5) an unsafe entry (symlink) stops the apply before the switch and nothing is replaced;
# (6) K9 installed (systemd knows the broker) and the adapter directory missing: a failure before the switch, never a
# skip; (7) the directory disappears after the reconcile and before the check after health: no success (R7-03);
# a mutant without the reconcile in switch_and_verify must fail (1).
#   bash tools/test-nexus-upgrade-k9-adapters.sh NEW_FOUNDATION   (run inside a container started with --init)
set -u
NEW=$(realpath "$1"); TOOLS=$(dirname "$(realpath "$0")")
fail=0; ok() { echo "OK   $1"; }; bad() { echo "FAIL $1"; fail=1; }
# the module trusts only paths without group or world write on every component: not under /tmp
W=$(mktemp -d /srv/k9a.XXXX); chmod 755 "${W:?}"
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
DS=k9-adapter-deepseek_vault_api.py; KI=k9-adapter-kimi_vault_api.py
# P: the release VM 119 ran (old deepseek, no kimi adapter); B: the current adapters; C: B whose health fails
mkrel P "$NEW" 'printf "#!/usr/bin/env python3\n# synthetic old deepseek adapter\n" > '$DS'; rm -f -- '$KI
mkrel B "$NEW" 'printf "\n" >> README.md'
mkrel C "$W/src/B" 'echo probe > health-probe-fail'
mkrel D "$W/src/B" 'printf "#!/usr/bin/env python3\n# synthetic deepseek adapter v3\n" > '$DS'; addunit probe-k9a.sql expand "USE nexus;
CREATE TABLE IF NOT EXISTS upgrade_probe_k9a (id INT PRIMARY KEY) ENGINE=InnoDB;"'
mkrel F "$W/src/B" 'printf "\n" >> README.md'
mkrel E "$W/src/D" 'printf "#!/usr/bin/env python3\n# synthetic deepseek adapter v4\n" > '$DS'; echo probe > health-probe-fail; addunit probe-k9a2.sql expand "USE nexus;
CREATE TABLE IF NOT EXISTS upgrade_probe_k9a2 (id INT PRIMARY KEY) ENGINE=InnoDB;"'
RP=$(rev "$W/src/P"); RB=$(rev "$W/src/B"); RC=$(rev "$W/src/C"); RD=$(rev "$W/src/D"); RE=$(rev "$W/src/E"); RF=$(rev "$W/src/F")
node() {  # $1 node, $2 installed release, $3 port, $4 source
    local n=$W/$1; mkdir -p "$n/opt/releases/$2" "$n/state" "$n/lock" "$n/ctl.d" "$n/db" "$n/etc"; chown mysql: "$n/db"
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
    # the adapter directory as install-k9.sh left it on VM 119: the adapters of the installed release
    install -d -m 755 -o root -g root "$n/etc/k9-adapters"
    for f in "$n/opt/releases/$2"/k9-adapter-*.py; do m=$(basename "$f" .py); install -m 755 -o root -g root "$f" "$n/etc/k9-adapters/${m#k9-adapter-}"; done
}
use() { N=$W/$1; S=$N/db/db.sock; PORT=$2; T=$N/etc/k9-adapters; }
up() {
    out=$(python3 -I -B "${UPG:-$NEW/nexus_upgrade.py}" "$@" --base "$N/opt" --state "$N/state" --lock "$N/lock/setup.lock" \
          --systemctl "$N/ctl" --port "$PORT" --health-seconds 8 --socket "$S" --backups "$N/backups" \
          --vault-socket "$N/ctl.d/bao.sock" --k9-adapters "$T" --unit-masks "$N/ctl.d/masks" 2>&1); RC_UP=$?
}
j() { python3 -c 'import json,sys;d=json.loads(sys.argv[1]);print(eval(sys.argv[2],{},d))' "$out" "$1" 2>/dev/null; }
steps() { j '" ".join(s["step"] for s in steps)'; }
cur() { basename "$(readlink "$N/opt/current")"; }
h() { sha256sum "$1" 2>/dev/null | cut -c1-64; }
same_set() {  # $1 release source: every adapter of it is installed byte for byte, root:root 0755
    local f m bad_=0
    for f in "$W/src/$1"/k9-adapter-*.py; do m=$(basename "$f" .py); m=${m#k9-adapter-}
        [[ $(h "$f") = $(h "$T/$m") && $(stat -c '%u:%g %a' "$T/$m") = "0:0 755" ]] || { echo "  differs: $m"; bad_=1; }
    done; return $bad_; }
served() { python3 -c 'import hashlib,io,sys,urllib.request,zipfile;z=zipfile.ZipFile(io.BytesIO(urllib.request.urlopen("http://127.0.0.1:%s/source"%sys.argv[1]).read()));print(hashlib.sha256(z.read("SHA256SUMS")).hexdigest())' "$PORT" 2>/dev/null; }
settle() { for _ in $(seq 50); do [[ $(served) = "$1" ]] && return 0; sleep .2; done; return 1; }
scenario1() {
    up apply --archive "$W/C.zip" --approve-manifest "$RC"
    [[ $RC_UP = 2 && $(j 'result') = failed_rolled_back && $(cur) = "$RP" ]] && settle "$RP" \
       && [[ $(steps) = "classify stage k9_adapters switch restart failed k9_adapters switch restart health k9_adapters_verify" ]] \
       && same_set P && [[ $(h "$T/kimi_vault_api") = $(h "$W/src/C/$KI") && $(j 'k9_adapters["warnings"]') = *"extra:kimi_vault_api"* ]]
}

use n1 18771; node n1 "$RP" 18771 P || { echo "FAIL node setup"; exit 1; }
settle "$RP" && same_set P && [[ ! -e $T/kimi_vault_api ]] && ok "node runs P with its adapters: the old deepseek, no kimi (VM 119 on 15. 12.)" || bad "setup"
# ---- (1)
scenario1 && ok "(1) class 1 P->C, health fails: C's set was installed before the switch, the return put back P's whole set (old deepseek), kimi stays as an extra file" \
    || bad "(1) $(steps) / $(j 'k9_adapters')"
rm -f -- "${T:?}/kimi_vault_api"   # back to the VM 119 state for (2)
# ---- (2)
up apply --archive "$W/B.zip" --approve-manifest "$RB"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RB" && $(steps) = "classify stage k9_adapters switch restart health k9_adapters_verify" ]] && same_set B \
    && ok "(2) class 1 P->B: adapters reconciled before the switch and verified after the health check, 8/8 root:root 0755" || bad "(2) $(steps) / $out"
first=$(j '[s["detail"] for s in steps if s["step"] == "k9_adapters"][0]')
[[ $(j '[s["detail"]["changed"] for s in steps if s["step"] == "k9_adapters"][0]') = "['deepseek_vault_api', 'kimi_vault_api']" \
   && $(j '[len(s["detail"]["verified"]) for s in steps if s["step"] == "k9_adapters_verify"][0]') = 8 \
   && $(j '[s["detail"]["changed"] for s in steps if s["step"] == "k9_adapters_verify"][0]') = "[]" \
   && $(j 'k9_adapters["warnings"]') = "['suspended:anthropic_vault_api', 'suspended:openai_vault_api', 'suspended:xai_vault_api']" ]] \
    && ok "(2) only deepseek replaced and kimi installed (active); the receipt names the three suspended methods" || bad "(2) receipt: $first"
# ---- (3)
up rollback --approve-manifest "$RP"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RP" ]] && settle "$RP" && same_set P \
    && ok "(3) explicit rollback B->P (class 1): P's set again (old deepseek)" || bad "(3) $(steps) / $out"
up apply --archive "$W/B.zip" --approve-manifest "$RB"; settle "$RB"
# ---- (4)
up apply --archive "$W/D.zip" --approve-manifest "$RD"
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RD" && $(steps) = "classify stage stop k9_adapters database fence backup migrate unfence switch start health k9_adapters_verify" ]] \
    && settle "$RD" && same_set D && ok "(4) class 2 B->D: the adapter of D installed while the services are stopped, verified after health" || bad "(4a) $(steps) / $out"
up apply --archive "$W/E.zip" --approve-manifest "$RE"
[[ $RC_UP = 2 && $(j 'result') = failed_rolled_back && $(cur) = "$RD" && $(steps) = "classify stage stop k9_adapters database fence backup migrate unfence switch start failed restore unfence k9_adapters switch start health k9_adapters_verify" ]] \
    && settle "$RD" && same_set D && ok "(4) class 2 D->E, health fails: return_to puts back D's set with the backup" || bad "(4b) $(steps) / $out"
up rollback --approve-manifest "$RB" --restore-backup
[[ $RC_UP = 0 && $(j 'result') = ok && $(cur) = "$RB" ]] && settle "$RB" && same_set B \
    && ok "(4) explicit class 2 rollback D->B with --restore-backup: B's set again" || bad "(4c) $(steps) / $out"
# ---- (5)
mv -- "$T/meta_vault_api" "$N/etc/meta.saved"; ln -s "$N/etc/meta.saved" "$T/meta_vault_api"
before=$(h "$T/deepseek_vault_api")
up apply --archive "$W/F.zip" --approve-manifest "$RF"
[[ $(j 'result') = failed && $(cur) = "$RB" && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"unsafe_file"* \
   && $(h "$T/deepseek_vault_api") = "$before" && -L $T/meta_vault_api ]] && settle "$RB" \
    && ok "(5) class 1 B->F with an unsafe entry (symlink): refused before the switch and before any replacement, the return refuses too (failed), B keeps serving" || bad "(5) $(steps) / $out"
rm -f -- "${T:?}/meta_vault_api"; mv -- "$N/etc/meta.saved" "$T/meta_vault_api"; same_set B || bad "(5) restore"
up recover --approve-manifest "$RB"; [[ $RC_UP = 0 && $(cur) = "$RB" ]] && settle "$RB" || bad "(5) recover: $(steps) / $out"
# ---- (6)
mkdir -p "$N/ctl.d/units"; touch "$N/ctl.d/units/redimo-nexus-k9.service"; mv -- "$T" "$T.away"
up apply --archive "$W/F.zip" --approve-manifest "$RF"
[[ $(j 'result') != ok && $(cur) = "$RB" && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"is missing while K9 is installed"* \
   && $(j 'locals().get("k9_adapters_skipped")') = None && ! -e $T ]] && settle "$RB" \
    && ok "(6) K9 installed, adapter directory missing: a failure before the switch, no skip ($(j 'result'))" || bad "(6) $(steps) / $out"
mv -- "$T.away" "$T"; rm -f -- "$N/ctl.d/units/redimo-nexus-k9.service"
up recover --approve-manifest "$RB"; [[ $RC_UP = 0 && $(cur) = "$RB" ]] && settle "$RB" && same_set B || bad "(6) recover: $(steps) / $out"
# ---- (7)
echo "$T" > "$N/ctl.d/vanish"
up apply --archive "$W/F.zip" --approve-manifest "$RF"
[[ $(j 'result') != ok && $(j '[s["detail"] for s in steps if s["step"] == "failed"][0]') = *"is missing while K9 is installed"* \
   && $(steps) = *"health failed"* && $(j 'locals().get("k9_adapters_skipped")') = None ]] \
    && ok "(7) the directory vanished after the reconcile: the check after health fails, no success ($(j 'result'))" || bad "(7) $(steps) / $out"
[[ -d $T.gone ]] && mv -- "$T.gone" "$T"
"$N/ctl" stop redimo-nexus.service; "$N/ctl" stop mariadb.service
# ---- mutant: switch_and_verify without the reconcile
use n2 18772; node n2 "$RP" 18772 P || { echo "FAIL node 2 setup"; exit 1; }
settle "$RP"; M=$W/mutant; mkdir -p "$M"; cp -a "$NEW/." "$M/"
python3 - "$M/nexus_upgrade.py" <<'PY'
import sys; p = sys.argv[1]; s = open(p).read()
old = '    node.k9_adapters(report, target)  # before its services restart; a return reconciles the previous set\n'
assert s.count(old) == 1, s.count(old); open(p, "w").write(s.replace(old, ''))
PY
UPG=$M/nexus_upgrade.py scenario1 && bad "mutant without the reconcile in switch_and_verify passed (1)" || ok "mutant without the reconcile in switch_and_verify: (1) catches it"
[ "$fail" = 0 ] && echo "RESULT NEXUS UPGRADE K9 ADAPTERS PASS" || echo "RESULT NEXUS UPGRADE K9 ADAPTERS FAIL"
exit "$fail"
