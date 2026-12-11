#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# B1 "Grok v Nexuse" (grok-nexus) on a private MariaDB in a private mount and network namespace (unshare --net:
# only loopback, no private Redimo network, no Redimo system). Run from the repository root as root, only in the disposable QA
# workshop (skusky-01). Never on a customer machine.
#
# Real product: the whole schema manifest (0089 included), the console (nexus.py), the bridge (most.py, nexus mode),
# the gateway (brana_boti.py without a public address, B1 socket), the B1 launcher under its own account with
# CAP_SETUID/SETGID/SETPCAP and seccomp, the bot process under the Grok holder's uid (setpriv, bridge_child_guard).
# Replaced only at the model boundary: grok_nexus_model.odpovedz answers "Odpoveď <bot>" (no Grok CLI, no account).
#
#   sudo bash tools/test-b1-grok-nexus.sh [K7_PYTHON]
# K7_PYTHON: a Python with the gateway's pinned wheels (mcp, httpx, starlette, uvicorn, pymysql), e.g. the venv that
# tools/test-grokbot-install-k7a.sh builds; default python3.
set -euo pipefail
: "${B:=/usr}"
export B
if [[ ${1:-} != --inside ]]; then
    exec unshare --mount --net --fork bash "$0" --inside "${1:-python3}"
fi
PY=$2
[[ $EUID = 0 && $(stat -Lc %i /proc/self/ns/mnt) != $(stat -Lc %i /proc/1/ns/mnt) ]]
command -v setfacl >/dev/null
command -v setpriv >/dev/null
mount --make-rprivate /
# Doplnok 2: the isolation check binds a synthetic /run/mysqld/mysqld.sock; a private tmpfs keeps the host's one untouched.
mkdir -p /run/mysqld
mount -t tmpfs -o mode=0755 tmpfs /run/mysqld
export LD_LIBRARY_PATH=$B/lib/x86_64-linux-gnu
export PATH="$B/bin:$PATH"
D=$(mktemp -d)
pid=
cleanup() {
  if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" || true; fi
  umount /etc/passwd 2>/dev/null || true
  rm -rf -- "$D"
}
trap cleanup EXIT
# Fixture accounts (only in this mount namespace): the update account the installer expects, the gateway, the B1
# launcher and the Grok holder (home with a synthetic Grok profile that nothing may change).
grep -v -E '^(nexus-update|redimo-nexus-brana|nexus-grok-nexus|nx-b1-holder):|^[^:]*:[^:]*:(51832|48129|48140|48141):' /etc/passwd > "$D/passwd"
mkdir -m 0711 "$D/holder"
printf '%s\n' 'nexus-update:x:51832:65534:fixture:/nonexistent:/usr/sbin/nologin' \
    'redimo-nexus-brana:x:48129:65534:fixture:/nonexistent:/usr/sbin/nologin' \
    'nexus-grok-nexus:x:48140:65534:fixture:/nonexistent:/usr/sbin/nologin' \
    "nx-b1-holder:x:48141:65534:fixture:$D/holder:/usr/sbin/nologin" >> "$D/passwd"
mount --bind "$D/passwd" /etc/passwd
chmod 0711 "$D"
mkdir -p -m 0700 "$D/holder/state/providers/grok/1/subscription/.grok"
printf '%s\n' '{"synthetic":"grok-login-fixture"}' > "$D/holder/state/providers/grok/1/subscription/.grok/auth.json"
chown -R 48141:65534 "$D/holder"
"$B/bin/mariadb-install-db" --no-defaults --basedir="$B" --datadir="$D/data" --user=root --auth-root-authentication-method=normal >"$D/install.log" 2>&1 || { tail -20 "$D/install.log"; exit 1; }
db() { "$B/bin/mariadb" --no-defaults -uroot --socket="$D/db.sock" "$@"; }
"$B/sbin/mariadbd" --no-defaults --user=root --basedir="$B" --datadir="$D/data" --socket="$D/db.sock" --pid-file="$D/db.pid" \
    --skip-networking --log-error="$D/log" --lc-messages-dir="$B/share/mysql" &
pid=$!
for i in {1..70}; do db -N -e 'SELECT 1' >/dev/null 2>&1 && break; sleep .2; done
db -N -e 'SELECT 1' >/dev/null
mkdir -m 755 "$D/pkg"
cp "$PWD"/foundation/*.sql "$PWD"/foundation/init-owner-db.sh "$PWD"/foundation/nexus_migrate.py "$PWD"/foundation/schema-migrations.json "$D/pkg/"
(cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
# The whole manifest (0076 K7 scope, 0082 console bots, 0089 B1), the console owner nobody (UID 65534).
sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
chmod 0777 "$D/db.sock"
ip link set lo up
db nexus < tools/fixtures/b1-grok-nexus.sql
db nexus <<'SQL'
CALL owner_change_setup_roster(UUID(),0,'managers','3','["codex","claude","grok"]');
INSERT INTO k7_bot_principal(uid) VALUES (0);
INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
SELECT 1,i.instance_uuid,p.id,'unix:65534:nobody' FROM instance_identity i CROSS JOIN person p
WHERE i.singleton=1 AND p.person_key='foundation-owner';
SQL
python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock" | grep "^applied 0 units"
python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM b1_limit_setting WHERE valid_to IS NULL AND share_pct=40 AND split_mode='equal'") = 1 ]]
# Grants: the launcher account runs only its four procedures; the console account reads no B1 table.
if runuser -u nexus-grok-nexus -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" -unexus-grok-nexus nexus \
        -e 'SELECT * FROM b1_bot_profile' >"$D/launcher-grant" 2>&1; then
    echo 'B1 launcher account can read a B1 table' >&2; exit 1
fi
if runuser -u nexus-grok-nexus -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" -unexus-grok-nexus nexus \
        -e "CALL owner_b1_set_limit(65534,80,'equal')" >"$D/launcher-owner" 2>&1; then
    echo 'B1 launcher account can change the owner limit' >&2; exit 1
fi
if runuser -u nobody -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" nexus \
        -e 'SELECT * FROM b1_bot_usage' >"$D/console-grant" 2>&1; then
    echo 'Console account can read the B1 usage table' >&2; exit 1
fi
# R-053 (qms 7134): VM 119 has the K7 trial identities iris and eunomia. tools/vm119/k7-r053-vm119.sh retires both by
# id and renames iris; then the card must create a new bot "iris". The same script text, with this database ids.
db nexus < tools/fixtures/k7-disposable-bots.sql
k7_iris=$(db -Ns nexus -e "SELECT id FROM k7_bot_identity WHERE agent_key='iris'")
k7_eunomia=$(db -Ns nexus -e "SELECT id FROM k7_bot_identity WHERE agent_key='eunomia'")
sed -e "s/idt_c2a923cd1c874fb1/$k7_iris/;s/idt_96e75108a1214cba/$k7_eunomia/" tools/vm119/k7-r053-vm119.sh > "$D/r053.sh"
[[ $(grep -c -e "$k7_iris" -e "$k7_eunomia" "$D/r053.sh") = 2 ]]
r053() { K7_R053_SOCKET="$D/db.sock" K7_R053_MARIADB="$B/bin/mariadb" bash "$D/r053.sh" "$1"; }
r053 suchy > "$D/r053-suchy.log" || { cat "$D/r053-suchy.log"; exit 1; }
grep -q "VYSLEDOK PASS (suchy, ROLLBACK)" "$D/r053-suchy.log"
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_identity i JOIN bot b ON b.id=i.bot_id WHERE i.agent_key IN ('iris','eunomia') AND b.is_active=1") = 2 ]]
r053 ostro > "$D/r053-ostro.log" || { cat "$D/r053-ostro.log"; exit 1; }
grep -q "VYSLEDOK PASS (ostro, COMMIT)" "$D/r053-ostro.log"
[[ $(db -Ns nexus -e "SELECT agent_key FROM k7_bot_identity WHERE id='$k7_iris'") = k7-skuska-iris ]]
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM bot b JOIN k7_bot_identity i ON i.bot_id=b.id WHERE i.id IN ('$k7_iris','$k7_eunomia') AND b.is_active=0 AND b.status='retired'") = 2 ]]
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_active_scope") = 1 ]]
if r053 ostro > "$D/r053-znova.log" 2>&1; then echo "R-053 repeated run must refuse" >&2; exit 1; fi
grep -q r053_identity_nesedia "$D/r053-znova.log"
if db < tools/vm119/k7-vyradenie-po-skuske.sql > "$D/stary.log" 2>&1; then echo "old K7 retirement must refuse" >&2; exit 1; fi
grep -q nahradene_k7_r053 "$D/stary.log"
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM project WHERE project_key='k7-skuska' AND is_active=1") = 1 ]]
echo "PASS r053 suchy beh bez zmeny, ostry beh: 2 vyradene, iris -> k7-skuska-iris, rozsah aktivny, opakovanie odmietnute, stary k7-vyradenie odmietnuty"
holder_before=$(sha256sum "$D/holder/state/providers/grok/1/subscription/.grok/auth.json")
"$PY" -B brana-botov/testy/skuska_b1_grok_nexus.py "$D/db.sock" "$B/bin/mariadb" "$D/holder/state"
[[ $(sha256sum "$D/holder/state/providers/grok/1/subscription/.grok/auth.json") = "$holder_before" ]]
# No-Delete: the revoked and refreshed bot keeps its identity, its profile versions and its usage rows.
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_console_identity WHERE bot_type='grok-nexus'") = 2 ]]
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM b1_bot_profile WHERE valid_to IS NOT NULL") -ge 1 ]]
# Variant A: B1 bots have no task_agent_binding row (and never the manager's <holder>-grok login).
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM task_agent_binding WHERE login_name LIKE '%grok%'") = 0 ]]
# the new card bot "iris" is another identity than the renamed K7 trial identity (No-Delete: that one stays)
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_identity WHERE agent_key='iris' AND id<>'$k7_iris'") = 1 ]]
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_identity WHERE id='$k7_iris' AND agent_key='k7-skuska-iris'") = 1 ]]
echo "PASS r053 novy iris z karty ma ine id nez premenovana skusobna identita K7"
echo "PASS b1-grok-nexus (synthetic Grok holder unchanged, no task_agent_binding row, No-Delete rows kept)"
