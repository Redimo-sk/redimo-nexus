#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run as root on a disposable Ubuntu instance, from the repository root.
# R7 2001247 kolo 1, nález 2: kvota_detail of a pinned Grok holder bound only in its project thread reads the exact
# live binding through the real registrar principal (bridge_grok_context with connection and thread). There is no
# canonical assignment (bridge_grok_holder is empty), so the canonical read alone refuses the window. Holder "fixture"
# binds as fixture-grok (local_bridge_registrar.binding_key).
set -euo pipefail
[[ $EUID = 0 ]]
: "${B:=/usr}"
test_dir=$(mktemp -d)
pid=
cleanup() {
    if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" || true; fi
    rm -rf -- "$test_dir"
}
trap cleanup EXIT
export NEXUS_FENCE_DIR="$test_dir/fence"
"$B/bin/mariadb-install-db" --no-defaults --basedir="$B" --datadir="$test_dir/data" --user=root \
    --auth-root-authentication-method=normal >"$test_dir/init.log" 2>&1 || { tail -20 "$test_dir/init.log"; exit 1; }
"$B/sbin/mariadbd" --no-defaults --basedir="$B" --datadir="$test_dir/data" --user=root \
    --socket="$test_dir/db.sock" --pid-file="$test_dir/db.pid" --skip-networking --log-error="$test_dir/db.log" &
pid=$!
db() { "$B/bin/mariadb" --no-defaults -uroot --socket="$test_dir/db.sock" -BN "$@"; }
for _ in {1..70}; do
    if db -e 'SELECT 1' >/dev/null 2>&1; then break; fi
    if ! kill -0 "$pid" 2>/dev/null; then break; fi
    sleep .2
done
if ! db -e 'SELECT 1' >/dev/null 2>&1; then
    tail -20 "$test_dir/db.log"
    exit 1
fi

mkdir "$test_dir/pkg"
cp foundation/*.sql foundation/nexus_migrate.py foundation/schema-migrations.json "$test_dir/pkg/"
(cd "$test_dir/pkg" && sha256sum *.sql *.py *.json > SHA256SUMS)
python3 -I -B "$test_dir/pkg/nexus_migrate.py" apply --clean --socket "$test_dir/db.sock" >"$test_dir/migrate.log" 2>&1 \
    || { tail -5 "$test_dir/migrate.log"; exit 1; }

# Seed one real attached Claude lease and one selected Grok connection without a lease.
db nexus >/dev/null <<'SQL'
SET @claude='aaaaaaaa-bbbb-4ccc-8ddd-000000000001', @grok='aaaaaaaa-bbbb-4ccc-8ddd-000000000002',
    @claude_lease='aaaaaaaa-bbbb-4ccc-8ddd-000000000003', @terms=SHA2('fixture terms',256);
INSERT INTO risk_owner_install SELECT 1,UUID(),owner_id,'unix:1000:fixture' FROM owner_thread WHERE thread_key='first';
INSERT INTO risk_owner_terms VALUES(@terms,'fixture terms');
INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
 SELECT instance_id,owner_id,@terms,1 FROM risk_owner_install;
CALL owner_change_setup_roster(UUID(),0,'managers','2','["claude","grok"]');
CALL readiness_bind_selected_managers();
CALL readiness_personal_transition('claude','subscription','claude_manager_terminal',@claude);
CALL readiness_personal_transition('grok','subscription','grok_device',@grok);
START TRANSACTION;
CALL readiness_local_report('claude','subscription','claude_manager_terminal',@claude,UTC_TIMESTAMP(3),
                            1,'ready','official_app',NULL,NULL);
CALL owner_manager_thread('claude','subscription','claude_manager_terminal',@claude,NULL,NULL);
COMMIT;
CALL owner_create_project('aaaaaaaa-bbbb-4ccc-8ddd-000000000004','Bridge fixture');
SET @proj=(SELECT id FROM project WHERE project_key='owner-aaaaaaaa-bbbb-4ccc-8ddd-000000000004');
SET @thread=(SELECT id FROM owner_thread WHERE project_id=@proj);
INSERT INTO project_member(project_id,agent_id,member_role,source,source_ref,owner_person_id,created_by)
 SELECT @proj,c.agent_id,'reviewer','owner-manager-assignment',c.connection_id,p.owner_person_id,'owner-console'
 FROM readiness_connection c JOIN project p ON p.id=@proj WHERE c.connection_id IN (@claude,@grok);
INSERT INTO task_agent_scope SELECT c.agent_id,@thread FROM readiness_connection c WHERE c.connection_id IN (@claude,@grok);
INSERT INTO task_agent_binding
 SELECT 'fixture-claude',agent_id,NULL,task_now(),NULL FROM readiness_connection WHERE connection_id=@claude
 UNION ALL
 SELECT 'fixture-grok',agent_id,NULL,task_now(),NULL FROM readiness_connection WHERE connection_id=@grok;
INSERT INTO mcp_terminal_account VALUES(@claude,'fixture-claude',REPEAT('a',64),task_now()+INTERVAL 1 HOUR);
INSERT INTO mcp_terminal_confirmed_project
 SELECT @claude,thread_id,epoch,@proj FROM owner_manager_thread_live WHERE connection_id=@claude;
INSERT INTO mcp_launch_lease(lease_uuid,login_name,agent_id,seat_id,connection_id,generation,thread_id,epoch,state,
                             issued_at,attach_by,attached_at,seen_at)
 SELECT @claude_lease,'fixture-claude',c.agent_id,c.seat_id,c.connection_id,c.generation,x.manager_thread,x.epoch,'active',
        task_now(),task_now()+INTERVAL 1 MINUTE,task_now(),task_now()
 FROM readiness_connection c JOIN mcp_terminal_confirmed_project x ON x.connection_id=c.connection_id
 WHERE c.connection_id=@claude;
CREATE USER 'nexus-bridge-registrar'@localhost IDENTIFIED VIA unix_socket;
GRANT EXECUTE ON PROCEDURE nexus.bridge_register_local TO 'nexus-bridge-registrar'@localhost;
SQL
db nexus <<'SQL'
CREATE USER 'nexus-grok-bridge-registrar'@localhost IDENTIFIED VIA unix_socket;
GRANT EXECUTE ON PROCEDURE nexus.bridge_grok_context TO 'nexus-grok-bridge-registrar'@localhost;
GRANT EXECUTE ON PROCEDURE nexus.bridge_register_grok TO 'nexus-grok-bridge-registrar'@localhost;
SQL
[[ $(db nexus -e "SELECT bridge_minimal_principal('nexus-grok-bridge-registrar')") = 1 ]]
[[ $(db nexus -e "SELECT COUNT(*) FROM bridge_grok_holder") = 0 ]]
grok=aaaaaaaa-bbbb-4ccc-8ddd-000000000002
aid=$(db nexus -e "SELECT agent_id FROM readiness_connection WHERE connection_id='$grok'")
thread=$(db nexus -e "SELECT t.id FROM owner_thread t JOIN project p ON p.id=t.project_id
                     WHERE p.project_key='owner-aaaaaaaa-bbbb-4ccc-8ddd-000000000004'")
[[ $(db nexus -e "SELECT COUNT(*) FROM bridge_grok_launch WHERE connection_id='$grok'") = 1 ]]

id -u nexus-grok-bridge-registrar >/dev/null 2>&1 || useradd -M -r -s /usr/sbin/nologin nexus-grok-bridge-registrar
chmod 755 "$test_dir"
cat >"$test_dir/detail.py" <<'PY'
import json, sys
sys.path.insert(0, "foundation")
import nexus_bridge_launcher as L
L.reg.DB_SOCKET = sys.argv[1]
cid, thread = sys.argv[2], (int(sys.argv[3]) if sys.argv[3] != "-" else None)
try:
    print(json.dumps(L.HolderLogin.detail_binding("fixture", "grok", cid, thread), sort_keys=True))
except L.LoginRefused as refused:
    print(json.dumps({"error": str(refused)}))
PY
chmod 644 "$test_dir/detail.py"
detail() { runuser -u nexus-grok-bridge-registrar -- python3 -I -B "$test_dir/detail.py" "$test_dir/db.sock" "$grok" "$1"; }
expected=$(db nexus -e "SELECT JSON_OBJECT('agent',agent_id,'connection',connection_id,'generation',generation,
                        'mode',access_mode,'owner',owner_id,'project',project_id,'thread',thread_id,
                        'holder',SHA2(CONCAT('nexus-holder/',login_name),256))
                        FROM bridge_grok_launch WHERE connection_id='$grok' AND thread_id=$thread")
same() { python3 -I -B -c 'import json,sys; a,b=(json.loads(x) for x in sys.argv[1:]); assert a==b and a["mode"]=="subscription", (a,b)' "$1" "$2"; }
same "$(detail "$thread")" "$expected"
echo 'PASS pinned holder: exact live binding of its project thread through the real registrar.'
[[ $(detail -) = '{"error": "neplatne_spojenie"}' ]]
echo 'PASS dynamic read alone (no bridge_grok_holder) refuses: neplatne_spojenie.'
[[ $(detail $((thread + 1000))) = '{"error": "neplatne_spojenie"}' ]]
db nexus -e "DELETE FROM task_agent_scope WHERE agent_id=$aid"
[[ $(detail "$thread") = '{"error": "neplatne_spojenie"}' ]]
db nexus -e "INSERT INTO task_agent_scope VALUES($aid,$thread)"
same "$(detail "$thread")" "$expected"
db nexus -e "UPDATE task_agent_binding SET valid_to=task_now() WHERE agent_id=$aid"
[[ $(detail "$thread") = '{"error": "neplatne_spojenie"}' ]]
echo 'PASS another thread, a lost scope and an ended binding refuse; a restored scope binds again.'
