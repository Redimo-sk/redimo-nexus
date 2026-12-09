#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
# Run from the repository root in an isolated Ubuntu test instance.
# The optional prefix supports an unpacked, distribution-provided MariaDB.
: "${B:=/usr}"
export B
if [[ ${1:-} != --inside ]]; then
    exec unshare --mount --net --fork bash "$0" --inside "${1:-fresh}"
fi
[[ $EUID = 0 && $(stat -Lc %i /proc/self/ns/mnt) != $(stat -Lc %i /proc/1/ns/mnt) ]]
mount --make-rprivate /
export LD_LIBRARY_PATH=$B/lib/x86_64-linux-gnu
export PATH="$B/bin:$PATH"
export PYTHONPATH=$PWD:$B/lib/python3/dist-packages
D=$(mktemp -d)
pid=
cleanup() {
  if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" || true; fi
  umount /etc/passwd
  if mountpoint -q /usr/bin; then umount -l /usr/bin; fi
  rm -rf -- "$D"
}
trap cleanup EXIT
grep -v -E '^nexus-update:|^[^:]*:[^:]*:51832:' /etc/passwd > "$D/passwd"
echo 'nexus-update:x:51832:65534:fixture:/nonexistent:/usr/sbin/nologin' >> "$D/passwd"
if [[ $2 = bridge-registrar-lifetime ]]; then
    printf '%s\n' 'nx-test-other:x:48126:65534:fixture:/nonexistent:/usr/sbin/nologin' 'nx-test-holder:x:48127:65534:fixture:/nonexistent:/usr/sbin/nologin' 'nexus-bridge-registrar:x:48128:65534:fixture:/nonexistent:/usr/sbin/nologin' >> "$D/passwd"
fi
if [[ $2 = k7-two-bots || $2 = k7-bot-connect ]]; then
    printf '%s\n' 'redimo-nexus-brana:x:48129:65534:fixture:/nonexistent:/usr/sbin/nologin' >> "$D/passwd"
fi
mount --bind "$D/passwd" /etc/passwd
chmod 0711 "$D"
getent passwd nexus-update >/dev/null
# The packaged runner pins Ubuntu's real executable path. Expose the distribution
# client there only in this test's private mount namespace when testing a prefix.
if [[ ! -x /usr/bin/mariadb && "$B" != /usr ]]; then
    mkdir "$D/bin-upper" "$D/bin-work"
    mount -t overlay overlay -o "lowerdir=/usr/bin,upperdir=$D/bin-upper,workdir=$D/bin-work" /usr/bin
    ln -s "$B/bin/mariadb" /usr/bin/mariadb
fi
$B/bin/mariadb-install-db --no-defaults --basedir="$B" --datadir="$D/data" --user=root --auth-root-authentication-method=normal >"$D/install.log" 2>&1 || { tail -20 "$D/install.log"; exit 1; }
db() { "$B/bin/mariadb" --no-defaults -uroot --socket="$D/db.sock" "$@"; }
start_private_db() {
    "$B/sbin/mariadbd" --no-defaults --user=root --basedir="$B" --datadir="$1" --socket="$D/db.sock" --pid-file="$D/db.pid" --skip-networking --log-error="$D/log" --lc-messages-dir="$B/share/mysql" &
    pid=$!
    for i in {1..70}; do
        if db -N -e 'SELECT 1' >/dev/null 2>&1; then return; fi
        sleep .2
    done
    echo "Private database did not start" >&2
    return 1
}
start_private_db "$D/data"
mkdir -m 755 "$D/pkg"
cp "$PWD"/foundation/*.sql "$PWD"/foundation/init-owner-db.sh "$PWD"/foundation/nexus_migrate.py "$PWD"/foundation/schema-migrations.json "$D/pkg/"
if [[ $2 = task-book || $2 = task-book-upgrade || $2 = k1-schema-transition || $2 = history-runner ]]; then
    # Install the predecessor's 32 immutable units to exercise real historical data.
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));m["units"]=m["units"][:32];json.dump(m,open(p,"w"),indent=1,ensure_ascii=False);open(p,"a").write("\n")' "$D/pkg/schema-migrations.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
    cp -a "$D/pkg" "$D/registered-task-book-release"
fi
if [[ $2 = task-book-upgrade ]]; then
    # A registered installation of the release before the recipient contract and the task book;
    # tools/test_task_book.py adds historical data, then upgrades it to this manifest.
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));f=[u["file"] for u in m["units"]];m["units"]=m["units"][:f.index("m3-task-recipient-scope.sql")];json.dump(m,open(p,"w"))' "$D/pkg/schema-migrations.json"
fi
(cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
if [[ $2 = owner-checklists-upgrade ]]; then
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));assert m["units"].pop()["file"]=="owner-checklists.sql";json.dump(m,open(p,"w"))' "$D/pkg/schema-migrations.json"
fi
if [[ $2 = historical ]]; then
    # Unsupported history: an installation registered before the handbook existed, which then got the handbook
    # units by hand outside the runner. Later units build on the handbook, so the register ends before it.
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));f=[u["file"] for u in m["units"]];m["units"]=m["units"][:f.index("manager-bootstrap.sql")];json.dump(m,open(p,"w"))' "$D/pkg/schema-migrations.json"
fi
(cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
if [[ $2 = reviewed-pair-upgrade ]]; then
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));i=[u["id"] for u in m["units"]].index("0059");m["units"]=m["units"][:i];m["announced_contracts"]=["0059"];json.dump(m,open(p,"w"),indent=1,ensure_ascii=False);open(p,"a").write("\n")' "$D/pkg/schema-migrations.json"
    cp "$D/pkg/schema-migrations.json" "$D/announced.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
fi
if [[ $2 = bridge-registrar-lifetime ]]; then
    # Install the preceding immutable units first, then upgrade through the real migration runner.
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));idx=[u["id"] for u in m["units"]].index("0070");m["units"]=m["units"][:idx];open(p,"w").write(json.dumps(m,indent=1,ensure_ascii=False)+"\n")' "$D/pkg/schema-migrations.json"
    cp "$D/pkg/schema-migrations.json" "$D/pre-0070.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
fi
if [[ $2 = bridge-0064-upgrade ]]; then
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));i=[u["id"] for u in m["units"]].index("0062");m["units"]=m["units"][:i];assert m["units"][-1]["id"]=="0061";open(p,"w").write(json.dumps(m,indent=1,ensure_ascii=False)+"\n")' "$D/pkg/schema-migrations.json"
    cp "$D/pkg/schema-migrations.json" "$D/base-0061.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
fi
if [[ $2 = bridge-capture-history ]]; then
    cp "$D/pkg/schema-migrations.json" "$D/capture-full.json"
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));idx=[u["id"] for u in m["units"]].index("0071");m["units"]=m["units"][:idx];open(p,"w").write(json.dumps(m,indent=1,ensure_ascii=False)+"\n")' "$D/pkg/schema-migrations.json"
    cp "$D/pkg/schema-migrations.json" "$D/capture-before.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
fi
if [[ $2 = k3-legacy-hold ]]; then
    # Export an immutable 90de4117:foundation tree to this directory before running.
    : "${K3_LEGACY_DIR:?expected 90de4117 foundation export}"
    sh "$K3_LEGACY_DIR/init-owner-db.sh" "$D/db.sock" nobody
    db < tools/test_manager_bootstrap.sql
    proof="SELECT CONCAT_WS(':',t.id,m.id,u.id,SHA2(m.body,256),SHA2(u.content,256)) FROM owner_thread t JOIN owner_message m ON m.thread_id=t.id JOIN owner_message_upload u ON u.message_id=m.id WHERE m.body='SYNTHETIC_PRIVATE_MESSAGE'"
    before=$(db -Ns nexus -e "$proof")
    [[ -n $before ]]
    if python3 -B "$D/pkg/nexus_migrate.py" adopt --socket "$D/db.sock" --installed "$K3_LEGACY_DIR" >"$D/adoption" 2>&1; then
        echo 'Unexpected acceptance of an unfenced pre-register installation' >&2
        exit 1
    fi
    grep -q 'unit 0026 requires a separately approved fenced upgrade' "$D/adoption"
    [[ $(db -Ns nexus -e "$proof") = "$before" ]]
    [[ $(db -Ns -e "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='schema_migration'") = 0 ]]
    [[ $(db -Ns -e "SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='seat_limit_window' AND COLUMN_NAME='native_at'") = 0 ]]
    echo 'PASS: original owner message/attachment preserved; no register, change of schema or implicit contract approval.'
    exit
fi
if [[ $2 = v3-registry-* ]]; then
    source tools/test-v3-registry.sh
    exit
fi
if [[ $2 = k4-profile-upgrade ]]; then
    # Use a verified foundation export of the direct 0061 predecessor.
    : "${K4_PREVIOUS_DIR:?expected 0061 foundation export}"
    sh "$K4_PREVIOUS_DIR/init-owner-db.sh" "$D/db.sock" nobody
    chmod 0777 "$D/db.sock"
    ip link set lo up
    python3 -B "$D/pkg/nexus_migrate.py" check --previous "$K4_PREVIOUS_DIR/schema-migrations.json"
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM schema_migration") = 61 ]]
    python3 -B tools/test_canonical_project_thread.py "$D/db.sock" "$B/bin/mariadb"
    db < tools/test_manager_bootstrap.sql
    snapshot() {
        db -Ns nexus -e "SELECT * FROM owner_canonical_project_thread ORDER BY thread_id;
            SELECT * FROM owner_canonical_project_thread_generation ORDER BY generation;
            SELECT * FROM manager_pair_scope ORDER BY thread_id,project_id;
            SELECT id,thread_id,body FROM owner_message ORDER BY id;
            SELECT id,message_id,SHA2(content,256) FROM owner_message_upload ORDER BY id" | sha256sum
    }
    prior=$(snapshot)
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_canonical_project_thread") = 1 ]]
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM schema_migration") = 62 && $(snapshot) = "$prior" ]]
    echo "PASS 0061->0062 registered apply and replay with canonical binding, generation history, scoped exports and historical message/upload preserved."
    python3 -B tools/test_codex_personal_enrollment.py "$B" "$D/db.sock"
    exit 0
fi
if [[ $2 = owner-limits-scope ]]; then
    # Install the predecessor so the privilege snapshot predates 0081.
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));i=[u["id"] for u in m["units"]].index("0081");m["units"]=m["units"][:i];json.dump(m,open(p,"w"))' "$D/pkg/schema-migrations.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
    sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
    chmod 0777 "$D/db.sock"
    python3 -B tools/test_owner_limits_scope.py "$B" "$D/db.sock"
    exit 0
fi
if [[ $2 = k7-two-bots ]]; then
    cp "$D/pkg/schema-migrations.json" "$D/full.json"
    # Install the units before 0076, then upgrade through the real runner (0076 and every later unit).
    python3 -c 'import json,sys;p=sys.argv[1];m=json.load(open(p));i=[u["id"] for u in m["units"]].index("0076");m["units"]=m["units"][:i];open(p,"w").write(json.dumps(m))' "$D/pkg/schema-migrations.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
    sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
    chmod 0777 "$D/db.sock"
    ip link set lo up
    db nexus <<'SQL'
CALL owner_change_setup_roster(UUID(),0,'managers','3','["codex","claude","grok"]');
SET @first=(SELECT id FROM owner_console_threads WHERE thread_key='first');
CALL owner_post_addressed(@first,'8dfc6347-6b59-455b-a49f-80b38949aff2','Synthetic provider routing','[]','["claude","codex","grok"]','["claude","codex","grok"]');
SQL
    snapshot() {
        db -Ns nexus -e "SELECT m.id,m.thread_id,m.request_id,HEX(m.body),r.provider_id,p.provider_key
            FROM owner_message m JOIN owner_message_recipient r ON r.message_id=m.id
            JOIN provider p ON p.id=r.provider_id
            WHERE m.request_id='8dfc6347-6b59-455b-a49f-80b38949aff2' ORDER BY r.provider_id"
    }
    snapshot > "$D/before"
    [[ $(wc -l < "$D/before") = 3 ]]
    cp "$D/full.json" "$D/pkg/schema-migrations.json"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    [[ $(db -Ns nexus -e "SELECT (SELECT COUNT(*) FROM k7_bot_identity)+(SELECT COUNT(*) FROM k7_bot_scope)+(SELECT COUNT(*) FROM k7_bot_role)+(SELECT COUNT(*) FROM k7_bot_principal)") = 0 ]]
    db nexus < tools/fixtures/k7-disposable-bots.sql
    ids_before=$(db -Ns nexus -e "SELECT id FROM k7_bot_identity ORDER BY agent_key")
    [[ $(printf '%s\n' "$ids_before" | sort -u | wc -l) = 2 ]]
    db nexus < tools/fixtures/k7-disposable-bots.sql
    [[ $(db -Ns nexus -e "SELECT id FROM k7_bot_identity ORDER BY agent_key") = "$ids_before" ]]
    db nexus <<'SQL'
SET @first=(SELECT id FROM owner_console_threads WHERE thread_key='first');
CALL owner_post_addressed(@first,'8dfc6347-6b59-455b-a49f-80b38949aff2','Synthetic provider routing','[]','["claude","codex","grok"]','["claude","codex","grok"]');
CALL owner_post_addressed(@first,'0cf5afd3-d137-44d5-aa48-15d29262fc51','Synthetic provider routing after 0076','[]','["claude","codex","grok"]','["claude","codex","grok"]');
INSERT INTO k7_bot_principal(uid) VALUES (0);
INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
SELECT 1,i.instance_uuid,p.id,'unix:65534:nobody' FROM instance_identity i CROSS JOIN person p
WHERE i.singleton=1 AND p.person_key='foundation-owner';
SQL
    snapshot > "$D/after"
    cmp "$D/before" "$D/after"
    cut -f5,6 "$D/before" > "$D/provider-rows"
    db -Ns nexus -e "SELECT r.provider_id,p.provider_key FROM owner_message_recipient r
        JOIN owner_message m ON m.id=r.message_id JOIN provider p ON p.id=r.provider_id
        WHERE m.request_id='0cf5afd3-d137-44d5-aa48-15d29262fc51' ORDER BY r.provider_id" > "$D/new-provider-rows"
    cmp "$D/provider-rows" "$D/new-provider-rows"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock" | grep "^applied 0 units"
    python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
    if runuser -u redimo-nexus-brana -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" \
            -uredimo-nexus-brana nexus -e 'SELECT id FROM person' >"$D/wide-grant" 2>&1; then
        echo 'K7 bridge account can read a core table' >&2
        exit 1
    fi
    grep -q "ERROR 1142" "$D/wide-grant"
    "${K7_PYTHON:-python3}" -B brana-botov/testy/skuska_k7_nexus.py "$D/db.sock"
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_write_audit WHERE event='sprava' AND replayed=0") = 3 ]]
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_write_audit WHERE event='sprava' AND replayed=1") = 2 ]]
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_write_audit WHERE event='potvrdenie'") = 2 ]]
    exit
fi
if [[ $2 = k7-bot-connect ]]; then
    # /bot-connect: the whole manifest (0076 K7 scope, then 0082 console bots), the synthetic K7 fixture and the
    # owner bound to the console (nobody, UID 65534). The test runs the console, the bridge and the whole gateway.
    sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
    chmod 0777 "$D/db.sock"
    ip link set lo up
    db nexus < tools/fixtures/k7-disposable-bots.sql
    db nexus <<'SQL'
CALL owner_change_setup_roster(UUID(),0,'managers','3','["codex","claude","grok"]');
INSERT INTO k7_bot_principal(uid) VALUES (0);
INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
SELECT 1,i.instance_uuid,p.id,'unix:65534:nobody' FROM instance_identity i CROSS JOIN person p
WHERE i.singleton=1 AND p.person_key='foundation-owner';
SQL
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock" | grep "^applied 0 units"
    python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
    # The console account reads only the two console views; the bridge account still reads no core table.
    if runuser -u nobody -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" nexus \
            -e 'SELECT * FROM k7_bot_console_identity' >"$D/console-grant" 2>&1; then
        echo 'Console account can read the console bot table' >&2
        exit 1
    fi
    if runuser -u redimo-nexus-brana -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" \
            -uredimo-nexus-brana nexus -e 'SELECT id FROM person' >"$D/wide-grant" 2>&1; then
        echo 'K7 bridge account can read a core table' >&2
        exit 1
    fi
    "${K7_PYTHON:-python3}" -B brana-botov/testy/skuska_bot_connect.py "$D/db.sock" "$B/bin/mariadb-dump"
    # Audit and core rows: ids and times only. The bot created from the console has role bot-zakladny.
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM k7_bot_console_identity") = 2 ]]
    [[ $(db -Ns nexus -e "SELECT GROUP_CONCAT(DISTINCT i.role_key) FROM k7_bot_identity i JOIN k7_bot_console_identity c ON c.identity_id=i.id") = bot-zakladny ]]
    echo "PASS k7-bot-connect"
    exit
fi
sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
chmod 0777 "$D/db.sock"
if [[ $2 = codex-dispatch-regression ]]; then
    db < foundation/codex-personal-readiness.sql
    db nexus -e "INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal) SELECT 1,UUID(),owner_id,'unix:65534:nobody' FROM owner_thread WHERE thread_key='first'"
    ip link set lo up
    runuser -u nobody -- env PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B tools/test_agent_dispatch.py --client "$D/db.sock"
    exit 0
fi
if [[ $2 = codex-personal-restart ]]; then
    db < foundation/codex-personal-readiness.sql
    # This directory and its root-owned ancestors are visible only in the private mount namespace.
    mount -t tmpfs -o mode=0755,size=4m tmpfs /run
    mkdir -m 0711 /run/codex-r352
    python3 -B tools/test_codex_personal_restart.py "$D/db.sock" /run/codex-r352
    exit 0
fi
ip link set lo up
db < tools/test_manager_bootstrap.sql
owner(){ runuser -u nobody -- env PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B "$@"; }
if [[ $2 = bridge-0064-upgrade ]]; then
    before=$(db -Ns nexus -e "SELECT id,SHA2(body,256) FROM owner_message ORDER BY id")
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM schema_migration") = 61 ]]
    cp foundation/schema-migrations.json "$D/pkg/"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
    python3 -B "$D/pkg/nexus_migrate.py" check --previous "$D/base-0061.json"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0064'") = applied ]]
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0062'") = applied ]]
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM schema_migration WHERE unit_id='0063'") = 0 ]]
    [[ $(db -Ns nexus -e "SELECT id,SHA2(body,256) FROM owner_message ORDER BY id") = "$before" ]]
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM bridge_work_session") = 0 ]]
    echo "PASS: actual 0061 to 0064 test upgrade, unchanged repeat, classified tables, original message preserved, no registration."
    exit
fi
if [[ $2 = bridge-registrar-lifetime ]]; then
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0064'") = applied ]]
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0067'") = applied ]]
    cp foundation/schema-migrations.json "$D/pkg/"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
    python3 -B "$D/pkg/nexus_migrate.py" check --previous "$D/pre-0070.json"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0070'") = applied ]]
    export FIXTURE_SOCKET="$D/db.sock"
    python3 -B tools/test_local_bridge_registrar.py setup
    exit 0
fi
if [[ $2 = bridge-capture-history ]]; then
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0064'") = applied ]]
    before=$(db -Ns nexus -e "SELECT id,thread_id,request_id,SHA2(body,256) FROM owner_message ORDER BY id" | sha256sum)
    cp "$D/capture-full.json" "$D/pkg/schema-migrations.json"
    (cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
    python3 -B "$D/pkg/nexus_migrate.py" check --previous "$D/capture-before.json"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0071'") = applied ]]
    [[ $(db -Ns nexus -e "SELECT class FROM data_class WHERE table_name='reviewed_codex_pair_setting' AND column_name=''") = T1 ]]
    [[ $(db -Ns nexus -e "SELECT id,thread_id,request_id,SHA2(body,256) FROM owner_message ORDER BY id" | sha256sum) = "$before" ]]
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM bridge_owner_input") = 0 ]]
    echo "PASS previous schema to 0071; repeated apply, existing T1 classification, original message preserved, no backfill"
    mkdir "$D/etc-upper" "$D/etc-work"
    mount -t overlay overlay -o "lowerdir=/etc,upperdir=$D/etc-upper,workdir=$D/etc-work" /etc
    mkdir -p /etc/redimo-nexus
    mount -t tmpfs -o mode=0755,size=1M tmpfs /etc/redimo-nexus
    echo on > /etc/redimo-nexus/ai-manager-messages
    python3 -B tools/test_bridge_capture_history.py "$B" "$D/db.sock"
    umount /etc/redimo-nexus
    umount /etc
    exit
fi
if [[ $2 = addressed-message-bridge || $2 = manual-bridge-owner || $2 = provider-bridge-live ]]; then
    [[ $(db -Ns nexus -e "SELECT state FROM schema_migration WHERE unit_id='0064'") = applied ]]
    # Simulate the independently owned registrar only in this isolated DB. The packaged default must be closed.
    [[ $(db -Ns nexus -e "SELECT bridge_local_grant_live(UUID(),UUID(),1,1)") = 0 ]]
    db nexus -e "CREATE OR REPLACE FUNCTION bridge_local_grant_live(sid UUID,cid CHAR(36),th INT UNSIGNED,proj BIGINT UNSIGNED)
       RETURNS BOOL READS SQL DATA RETURN EXISTS(SELECT 1 FROM bridge_work_session g WHERE g.session_id=sid
       AND g.connection_id=BINARY cid AND g.thread_id=th AND g.project_id=proj AND g.ended_at IS NULL)"
    [[ $(db -Ns nexus -e "SELECT bridge_local_holder(UUID(),UUID(),1,1) IS NULL") = 1 ]]
    db nexus -e "CREATE OR REPLACE FUNCTION bridge_local_holder(sid UUID,cid CHAR(36),th INT UNSIGNED,proj BIGINT UNSIGNED)
       RETURNS VARCHAR(80) CHARACTER SET ascii READS SQL DATA RETURN (SELECT g.login_name FROM bridge_work_session g WHERE g.session_id=sid
       AND g.connection_id=BINARY cid AND g.thread_id=th AND g.project_id=proj AND g.login_name=BINARY mcp_socket_login() AND g.ended_at IS NULL)"
    if [[ $2 = manual-bridge-owner ]]; then
        mkdir "$D/etc-upper" "$D/etc-work"
        mount -t overlay overlay -o "lowerdir=/etc,upperdir=$D/etc-upper,workdir=$D/etc-work" /etc
        mkdir -p /etc/redimo-nexus
        mount -t tmpfs -o mode=0755,size=1M tmpfs /etc/redimo-nexus
        echo on > /etc/redimo-nexus/ai-manager-messages
        python3 -B tools/test_manual_bridge_owner.py "$B" "$D/db.sock"
        umount /etc/redimo-nexus
        umount /etc
        exit
    fi
    if [[ $2 = provider-bridge-live ]]; then
        python3 -B tools/test_provider_bridge_live.py "$B" "$D/db.sock"
        exit
    fi
    python3 -B tools/test_addressed_message_bridge.py "$B" "$D/db.sock"
    exit
fi
if [[ $2 = reviewed-pair-upgrade ]]; then
    cp foundation/schema-migrations.json "$D/pkg/"
    python3 -B "$D/pkg/nexus_migrate.py" check --previous "$D/announced.json"
    if python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"; then
        echo "Unfenced 0059 unexpectedly accepted" >&2; exit 1
    fi
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM schema_migration") = 58 ]]
    python3 -B "$D/pkg/nexus_migrate.py" apply --fenced --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
fi
if [[ $2 = owner-checklists-upgrade ]]; then
    prior=$(db -Ns nexus -e "SELECT SHA2(GROUP_CONCAT(id,thread_id,body ORDER BY id),256) FROM owner_message")
    [[ -n $prior && $prior != NULL ]]
    cp foundation/schema-migrations.json "$D/pkg/"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_coordination_thread") = 0 ]]
    [[ $(db -Ns nexus -e "SELECT SHA2(GROUP_CONCAT(id,thread_id,body ORDER BY id),256) FROM owner_message") = "$prior" ]]
    echo "PASS 55 to 56 and replay: original messages preserved, no implicit coordination binding"
    exit 0
fi
if [[ $2 = k1-schema-transition ]]; then
    python3 -B tools/test_k1_fenced_transition.py "$B" "$D/db.sock" apply
    db -e 'SHUTDOWN'
    wait "$pid"; pid=
    start_private_db "$D/data"
    python3 -B tools/test_k1_fenced_transition.py "$B" "$D/db.sock" verify
    python3 -B tools/test_first_team_plan.py "$B" "$D/db.sock"
    exit 0
fi
if [[ $2 = history-runner ]]; then
    # Supported migration path for historical data: an answered attempt on the predecessor's register (32 units,
    # handbook revision 1 as the console records it), upgraded through nexus_migrate.py as in k1-schema-transition.
    # The runner does not upgrade a register from before the handbook (unit 0014 is a baseline unit), so that
    # history stays the unsupported path of mode historical.
    rid=$(db nexus -sNe "SELECT UUID()")
    db nexus <<SQL
CALL owner_change_setup_roster(UUID(),0,'managers','1','["codex"]');
CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);
CALL owner_change_setup_roster(UUID(),2,'path','migration',NULL);
INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,reply,runtime_app,handbook_revision)
SELECT '$rid',t.id,p.id,1,UUID(),'answered','ORIGINAL_REPLY','OpenAI Codex',1 FROM owner_thread t JOIN provider p
WHERE t.thread_key='first' AND p.provider_key='codex';
SQL
    brief=$(db nexus -sNe "SELECT SHA2(CONCAT(guide,'\n\n',migration_task),256) FROM owner_public_handbook WHERE revision=1")
    [[ $brief =~ ^[0-9a-f]{64}$ ]]
    python3 -B tools/test_k1_fenced_transition.py "$B" "$D/db.sock" apply
    db -e 'SHUTDOWN'
    wait "$pid"; pid=
    start_private_db "$D/data"
    python3 -B tools/test_k1_fenced_transition.py "$B" "$D/db.sock" verify
    [[ $(db nexus -sNe "SELECT reply FROM owner_migration_attempt WHERE request_id='$rid'") = ORIGINAL_REPLY ]]
    owner tools/test_manager_bootstrap.py "$D/db.sock" "$rid" preserved "$brief"
    exit 0
fi
if [[ $2 = manager-pair-export-sent || $2 = manager-pair-export-uncertain ]]; then
    python3 -B tools/test_manager_pair_export.py --registered "$B" "$D/db.sock" "${2#manager-pair-export-}"
    exit
fi
if [[ $2 = first-team-plan ]]; then
    # Exercise the historical plan before adding addressed tasks, using registered SQL.
    db < foundation/first-team-plan.sql
    python3 -B tools/test_first_team_plan.py "$B" "$D/db.sock"
    exit
fi
if [[ $2 = grok-acp-quota ]]; then
    bash tools/test-official-grok.sh "${K1_GROK_BINARY:?expected pinned Grok executable}" billing "$D/db.sock"
    exit 0
fi
if [[ $2 = grok-k1-pilot ]]; then
    bash tools/test-official-grok.sh "${K1_GROK_BINARY:?expected pinned Grok executable}" "$B" "$D/db.sock" "${K1_WORKER_SOURCE:?expected worker review checkout}"
    exit 0
fi
if [[ $2 = codex-k1-retired ]]; then
    python3 -B tools/test_codex_k1_pilot.py "$B" "$D/db.sock" "${K1_WORKER_SOURCE:?expected worker source}" codex "${K1_PREVIOUS_CODEX_SQL:?exact 6ae9bbd codex-k1-pilot.sql}"
    exit
fi
if [[ $2 = codex-k1-pilot || $2 = reviewed-pair || $2 = reviewed-pair-upgrade ]]; then
    : "${K1_CODEX_BINARY:?expected pinned official Linux Codex executable}"
    printf '%s  %s\n' fd23df981d9e8453e0ce40dd40017ea0d171bc46d78e47dde3ce793ee31d9d63 "$K1_CODEX_BINARY" | sha256sum --strict -c -
    mkdir -m 0755 "$D/provider-opt"
    mount --bind "$D/provider-opt" /opt
    install -D -m 0755 "$K1_CODEX_BINARY" /opt/redimo-nexus/providers/codex-0.173.0
    if [[ $2 = reviewed-pair || $2 = reviewed-pair-upgrade ]]; then
        mkdir "$D/etc-upper" "$D/etc-work"
        mount -t overlay overlay -o "lowerdir=/etc,upperdir=$D/etc-upper,workdir=$D/etc-work" /etc
        mkdir -p /etc/redimo-nexus
        mount -t tmpfs -o mode=0755,size=1M tmpfs /etc/redimo-nexus
        echo on > /etc/redimo-nexus/ai-manager-messages
        python3 -B tools/test_reviewed_pair.py "$D/db.sock"
        umount /etc/redimo-nexus
        umount /etc
        exit 0
    fi
    python3 -B tools/test_codex_k1_pilot.py "$B" "$D/db.sock" "${K1_WORKER_SOURCE:?expected verified worker review checkout}"
    exit 0
fi
if [[ $2 = m3 ]]; then
    python3 -B tools/test_m3_shadow.py "$B" "$D/db.sock"
    exit 0
fi
if [[ $2 = task-core ]]; then
    # No systemd: the release is laid out as setup-ubuntu.sh does and tools/test_task_core.py runs
    # the unit's ExecStart under its own account. Accounts, owner binding and paths are private.
    for f in passwd group; do
        grep -v -E '^(nexus-task-core|nexus-k1g-agent):' "/etc/$f" > "$D/$f-core"
    done
    printf '%s\n' nexus-task-core:x:51833:51833:fixture:/nonexistent:/usr/sbin/nologin \
        nexus-k1g-agent:x:51834:51834:fixture:/nonexistent:/usr/sbin/nologin >> "$D/passwd-core"
    printf '%s\n' nexus-task-core:x:51833: nexus-k1g-agent:x:51834: >> "$D/group-core"
    grep -v -E '^(nexus-task-core|nexus-k1g-agent):' /etc/shadow > "$D/shadow-core"
    printf '%s\n' 'nexus-task-core:!:20000::::::' 'nexus-k1g-agent:!:20000::::::' >> "$D/shadow-core"
    chown --reference=/etc/shadow "$D/shadow-core"
    chmod --reference=/etc/shadow "$D/shadow-core"
    mount --bind "$D/passwd-core" /etc/passwd
    mount --bind "$D/group-core" /etc/group
    mount --bind "$D/shadow-core" /etc/shadow
    mount -t tmpfs -o mode=0755 tmpfs /var/lib
    install -d -m 0700 /var/lib/redimo-nexus-setup
    printf '%s\n' nobody > /var/lib/redimo-nexus-setup/owner
    sh foundation/bind-risk-owner.sh "$D/db.sock"
    mount -t tmpfs -o mode=0755 tmpfs /opt
    release=/opt/redimo-nexus/releases/test
    install -d -m 0755 "$release"
    while read -r hash file; do install -m 0644 "foundation/$file" "$release/$file"; done < foundation/SHA256SUMS
    install -m 0644 foundation/SHA256SUMS "$release/SHA256SUMS"
    (cd "$release" && sha256sum --strict -c SHA256SUMS >/dev/null)
    ln -s "$release" /opt/redimo-nexus/current
    install -d -m 0755 /run/mysqld
    mount -t tmpfs -o mode=0755 tmpfs /run/mysqld
    ln -s "$D/db.sock" /run/mysqld/mysqld.sock
    install -d -m 0700 -o nexus-task-core -g nexus-task-core "$D/wake"
    python3 -B tools/test_task_core.py "$B" "$D"
    exit
fi
if [[ $2 = task-book || $2 = task-book-upgrade ]]; then
    python3 -B tools/test_task_book.py "$B" "$D/db.sock" "$2"
    exit 0
fi
if [[ $2 = l0-decisions ]]; then
    python3 -B tools/test_l0_decisions.py "$B" "$D/db.sock"
    exit 0
fi
if [[ $2 = nexus-mcp ]]; then
    python3 -B tools/test_nexus_mcp.py "$B" "$D/db.sock"
    exit 0
fi
if [[ $2 = cold-recovery ]]; then
    # The fixture has one MariaDB datadir and no external tablespaces or log files.
    # Record node targets using the real owner procedure; none constitute proof of membership.
    setup_choice() {
        db nexus -e "CALL owner_change_setup(UUID(),(SELECT revision FROM owner_console_setup),'$1','$2')"
    }
    setup_choice managers 1
    for target in 1 2 3; do
        setup_choice nodes "$target"
        [[ $(db -Ns nexus -e 'SELECT CONCAT(nodes_target,":",COALESCE(verified_nodes,0)) FROM owner_console_setup') = "$target:0" ]]
        [[ $(db -Ns nexus -e "SELECT status FROM owner_notification WHERE notification_type='single-node'") = active ]]
    done
    [[ $(db -Ns nexus -e 'SELECT COUNT(*) FROM notification_topology_evidence') = 0 ]]
    proof_sql="SELECT CONCAT_WS(':',t.id,m.id,u.id,SHA2(m.body,256),SHA2(u.content,256))
        FROM owner_thread t JOIN owner_message m ON m.thread_id=t.id JOIN owner_message_upload u ON u.message_id=m.id
        WHERE t.thread_key='first' AND m.body='SYNTHETIC_PRIVATE_MESSAGE' AND u.content='SYNTHETIC_PRIVATE_BYTES'"
    expected=$(db -Ns nexus -e "$proof_sql")
    [[ -n $expected ]]
    # Capture only after a normal, confirmed shutdown. Store the fixture archive privately.
    db -e 'SHUTDOWN'
    wait "$pid"; pid=
    (umask 077; tar -C "$D/data" -cf "$D/cold.tar" .)
    (cd "$D"; sha256sum cold.tar > cold.sha256)
    start_private_db "$D/data"
    db nexus -e "CALL owner_post_files((SELECT id FROM owner_thread WHERE thread_key='first'),UUID(),'AFTER_SNAPSHOT',JSON_ARRAY())"
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_message WHERE body='AFTER_SNAPSHOT'") = 1 ]]
    # Simulate the failure of this one disposable database process and confirm the outage.
    kill -KILL "$pid"
    wait "$pid" 2>/dev/null || true
    pid=
    if db -e 'SELECT 1' >/dev/null 2>&1; then echo 'Source remained reachable' >&2; exit 1; fi
    mkdir -m 700 "$D/restored"
    (cd "$D"; sha256sum --strict -c cold.sha256)
    tar -C "$D/restored" -xf "$D/cold.tar"
    start_private_db "$D/restored"
    [[ $(db -Ns -e "SELECT @@datadir") = "$D/restored/" ]]
    [[ $(db -Ns nexus -e "$proof_sql") = "$expected" ]]
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_message WHERE body='AFTER_SNAPSHOT'") = 0 ]]
    chmod 0777 "$D/db.sock"
    user_db=(runuser -u nobody -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" -Ns nexus)
    [[ $("${user_db[@]}" -e 'SELECT nodes_target FROM owner_console_setup') = 3 ]]
    if "${user_db[@]}" -e 'SELECT 1 FROM mysql.user LIMIT 0' >/dev/null 2>&1; then
        echo 'Restored application role unexpectedly has access to DB administration' >&2
        exit 1
    fi
    "${user_db[@]}" -e "CALL owner_post_files((SELECT id FROM owner_console_threads LIMIT 1),UUID(),'RESTORED_WRITE',JSON_ARRAY())"
    [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_message WHERE body='RESTORED_WRITE'") = 1 ]]
    echo "PASS: plans 1/2/3 with zero topology evidence; DB down after source loss; cold backup restored to empty datadir, original chat/attachment/IDs and socket-role read/write; later write absent."
    exit
fi
if [[ $2 = owner-checklists || $2 = first-team-http || $2 = organization-browser || $2 = organization || $2 = fresh || $2 = browser || $2 = device || $2 = tab || $2 = design-catalog || $2 = project-import || $2 = dictation || $2 = provider-catalog || $2 = calendar || $2 = calendar-browser || $2 = overview ]]; then
    # Reproduce setup-ubuntu's owner binding in this private mount namespace.
    # Overlay the parent before creating the setup dir, even on a clean host.
    mount -t tmpfs -o mode=0755 tmpfs /var/lib
    install -d -m 0700 /var/lib/redimo-nexus-setup
    printf '%s\n' nobody > /var/lib/redimo-nexus-setup/owner
    sh foundation/bind-risk-owner.sh "$D/db.sock"
    if [[ $2 = first-team-http ]]; then
        # V3 is installed with messages to AI managers on; this fixture does not use test_agent_readiness.run.
        mkdir -p /etc/redimo-nexus; mount -t tmpfs -o mode=0755 tmpfs /etc/redimo-nexus
        printf 'on\n' > /etc/redimo-nexus/ai-manager-messages; chmod 0644 /etc/redimo-nexus/ai-manager-messages
        runuser -u nobody -- mariadb --no-defaults --socket="$D/db.sock" nexus -e "CALL owner_first_terminal_scope(1)"
        export NEXUS_TEST_TERMINAL_SIGNALS="$D/terminal-fixture"
        install -d -m 0700 -o nobody "$NEXUS_TEST_TERMINAL_SIGNALS"
        python3 -B tools/test_first_terminal_address.py "$D/db.sock" "$NEXUS_TEST_TERMINAL_SIGNALS" &
        nomination=$!
        if ! owner foundation/test-first-task.py "$D/db.sock" first-team; then
            kill "$nomination" 2>/dev/null || true
            wait "$nomination" || true
            exit 1
        fi
        wait "$nomination"
        actual_titles=$(db --default-character-set=utf8mb4 -Nse "SELECT title FROM nexus.task WHERE id IN (SELECT task_id FROM nexus.task_event WHERE event_type='team_goal_prepared') OR parent_task_id IN (SELECT task_id FROM nexus.task_event WHERE event_type='team_goal_prepared') ORDER BY id")
        expected_titles=$(printf '%s\n' 'PripraviÄ‚â€žĂ„â€¦Ä‚â€žĂ˘â‚¬Ĺľ spoloĂ„â€šĂ˘â‚¬ĹľĂ„Ä…Ă‚Â¤nÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąÄąÄ„ plÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡n migrÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡cie' 'Krok 1 Ă„â€šĂ˘â‚¬ĹˇÄ‚â€šĂ‚Â· codex' 'Krok 2 Ă„â€šĂ˘â‚¬ĹˇÄ‚â€šĂ‚Â· claude' 'Krok 3 Ă„â€šĂ˘â‚¬ĹˇÄ‚â€šĂ‚Â· grok' 'SpoloĂ„â€šĂ˘â‚¬ĹľĂ„Ä…Ă‚Â¤nÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąÄąÄ„ vÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąÄąÄ„sledok plÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡nu migrÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡cie')
        [[ "$actual_titles" = "$expected_titles" ]]
        printf '%s\n' "$actual_titles"
    elif [[ $2 = calendar || $2 = calendar-browser ]]; then
        db < tools/test_calendar_fixture.sql
        if [[ $2 = calendar-browser ]]; then
            PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B tools/test_tab_browser_service.py "$D/db.sock"
        else
            owner tools/test_subscription_calendar.py "$D/db.sock"
            [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM payment_event WHERE source='owner-calendar' AND event_kind='plan_change' AND verified_at IS NULL") = 2 ]]
            [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM subscription WHERE subscription_key='fixture-plan' AND payment_status='paid' AND evidence_level='bank' AND status_checked_at='2025-01-02'") = 1 ]]
            [[ $(db -Ns nexus -e "SELECT CONCAT(COUNT(*),CHAR(58),MAX(used_pct),CHAR(58),MAX(source)) FROM seat_limit_window") = 1:37.0:device_app ]]
        fi
    elif [[ $2 = owner-checklists ]]; then
        db < tools/test_organization_fixture.sql
        python3 -B tools/test_owner_checklists.py --prepare "$D/db.sock"
        python3 -B tools/test_owner_checklists.py --live "$D/db.sock"
        if runuser -u nobody -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" nexus -e "SELECT title FROM owner_checklist LIMIT 1" >/dev/null 2>&1; then
            echo "Unexpected access to private checklist data" >&2; exit 1
        fi
        db nexus -e "UPDATE person SET is_active=0 WHERE person_key='foundation-owner'"
        owner -c 'import owner_checklists,sys;from maria_owner import OwnerStore;assert owner_checklists.response(OwnerStore(sys.argv[1]),"thread=1")[0]==403' "$D/db.sock"
    elif [[ $2 = organization || $2 = organization-browser ]]; then
        db < tools/test_organization_fixture.sql
        if [[ $2 = organization-browser ]]; then
            PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B tools/test_tab_browser_service.py "$D/db.sock"
        else
            owner tools/test_organization.py "$D/db.sock"
            if runuser -u nobody -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" nexus \
                -e 'SELECT owner_id FROM owner_org_projects LIMIT 0' >/dev/null 2>&1; then
                echo 'Unexpected access to the private helper view' >&2; exit 1
            fi
        fi
    elif [[ $2 = overview ]]; then
        owner tools/test_owner_overview.py "$D/db.sock"
    elif [[ $2 = dictation ]]; then
        source tools/test-dictation-prepare.sh
    elif [[ $2 = project-import ]]; then
        db nexus <<'SQL'
DELIMITER //
CREATE TRIGGER reject_test_leaf BEFORE INSERT ON owner_thread FOR EACH ROW
BEGIN
 IF NEW.title='Fixture rejection' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='synthetic failure'; END IF;
END//
DELIMITER ;
SQL
        owner tools/test_project_import.py --mariadb-socket "$D/db.sock"
    elif [[ $2 = design-catalog ]]; then
        owner tools/test_design_catalog.py --mariadb-socket "$D/db.sock"
    elif [[ $2 = provider-catalog ]]; then
        owner tools/test_provider_catalog.py "$D/db.sock"
        [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM readiness_connection WHERE access_method IN ('openai_api','anthropic_api')") = 3 ]]
        [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM readiness_selected s JOIN readiness_connection c USING(connection_id) WHERE c.access_method='chatgpt_device'") = 1 ]]
        echo "PASS: three historical API generations retained; only the new subscription stays selected."
    elif [[ $2 = tab ]]; then
        PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B tools/test_tab_browser_service.py "$D/db.sock"
    elif [[ $2 = device ]]; then
        PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B tools/test_first_device.py "$D/db.sock"
    elif [[ $2 = browser ]]; then
        owner tools/test_browser_owner.py "$D/db.sock"
    else
        owner foundation/test-first-task.py "$D/db.sock"
        # The first plan reaches the task book only through the processor (task_plan_reconcile).
        plans() { db nexus -sNe "SELECT COALESCE(GROUP_CONCAT(CONCAT_WS(',',state,attempt_no,LEFT(evidence_ref,7))),'none') FROM task WHERE legacy_source='owner_migration_plan'"; }
        [[ $(plans) = none ]]
        db nexus -sNe "CALL task_plan_reconcile()" >/dev/null
        [[ $(plans) = done,2,sha256: ]]
        echo "first plan in the task book after the processor: $(plans)"
    fi
    exit
fi
[[ $2 = historical ]]
rid=$(db nexus -sNe "SELECT UUID()")
db nexus <<SQL
CALL owner_change_setup_roster(UUID(),0,'managers','1','["codex"]');
CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);
CALL owner_change_setup_roster(UUID(),2,'path','migration',NULL);
INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,reply,runtime_app)
SELECT '$rid',t.id,p.id,1,UUID(),'answered','ORIGINAL_REPLY','OpenAI Codex' FROM owner_thread t JOIN provider p
WHERE t.thread_key='first' AND p.provider_key='codex';
SQL
db < foundation/manager-bootstrap.sql
db < foundation/manager-bootstrap.sql
db < foundation/start-knowledge.sql
# The service must not trust this database: the schema gate closes reads and writes.
owner tools/test_manager_bootstrap.py "$D/db.sock" "$rid"
# The runner of this release does not count the hand-added units: both stay missing in its register.
python3 -B foundation/nexus_migrate.py status --socket "$D/db.sock" | python3 -c 'import json,sys;s=json.load(sys.stdin);m=json.load(open("foundation/schema-migrations.json"))["units"];a={"missing unit "+u["id"] for u in m if u["file"] in ("manager-bootstrap.sql","start-knowledge.sql")};assert s["state"]=="upgrade_pending" and len(a)==2 and a<=set(s["reasons"]),s'
[[ $(db nexus -sNe "SELECT reply FROM owner_migration_attempt WHERE request_id='$rid'") = ORIGINAL_REPLY ]]
if db nexus -e "INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,runtime_app) SELECT UUID(),thread_id,provider_id,2,UUID(),'sending','OpenAI Codex' FROM owner_migration_attempt WHERE request_id='$rid'" >/dev/null 2>&1; then
    echo "Old writer unexpectedly accepted" >&2; exit 1
fi
[[ $(db nexus -sNe "SELECT COUNT(*) FROM owner_migration_attempt") = 1 ]]
echo "PASS old writer blocked after additive upgrade"
