#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run as root on a disposable Ubuntu instance, from the repository root.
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
python3 -B - "$test_dir/pkg/schema-migrations.json" <<'PY'
import json
from pathlib import Path
import sys
path = Path(sys.argv[1])
manifest = json.loads(path.read_text())
manifest["units"] = [unit for unit in manifest["units"] if unit["id"] != "0075"]
path.write_text(json.dumps(manifest) + "\n")
PY
cp "$test_dir/pkg/schema-migrations.json" "$test_dir/pre-0075.json"
(cd "$test_dir/pkg" && sha256sum *.sql *.py *.json > SHA256SUMS)
migrate() { python3 -I -B "$test_dir/pkg/nexus_migrate.py" "$@"; }
migrate apply --clean --socket "$test_dir/db.sock"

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
db nexus -e 'SELECT * FROM bridge_claude_launch ORDER BY sid,thread_id,project_id' >"$test_dir/claude.before"
[[ $(wc -l <"$test_dir/claude.before") = 1 ]]
legacy_privs() {
    db -e "SELECT Host,Db,User,Routine_name,Routine_type,Proc_priv FROM mysql.procs_priv
           WHERE BINARY User NOT IN ('root','nexus-grok-bridge-registrar') ORDER BY Host,Db,User,Routine_name,Routine_type;
           SELECT Host,Db,User,Table_name,Table_priv,Column_priv FROM mysql.tables_priv
           WHERE BINARY User<>'root' ORDER BY Host,Db,User,Table_name"
}
legacy_privs >"$test_dir/privs.before"

cp foundation/schema-migrations.json "$test_dir/pkg/"
(cd "$test_dir/pkg" && sha256sum *.sql *.py *.json > SHA256SUMS)
migrate check --previous "$test_dir/pre-0075.json"
migrate apply --socket "$test_dir/db.sock"
migrate apply --socket "$test_dir/db.sock"
migrate classes --socket "$test_dir/db.sock"
[[ $(db nexus -e "SELECT state FROM schema_migration WHERE unit_id='0075'") = applied ]]
db nexus -e 'SELECT * FROM bridge_claude_launch ORDER BY sid,thread_id,project_id' >"$test_dir/claude.after"
cmp "$test_dir/claude.before" "$test_dir/claude.after"
db nexus -e "SELECT sid,login_name,agent_id,connection_id,generation,project_id,owner_id,thread_id,
             canonical_generation,canonical_scope_epoch,end_by,issuer_lock FROM bridge_launch_source
             WHERE issuer_user='nexus-bridge-registrar' ORDER BY sid,thread_id,project_id" >"$test_dir/claude.source"
cmp "$test_dir/claude.before" "$test_dir/claude.source"

db nexus <<'SQL'
CREATE USER 'nexus-grok-bridge-registrar'@localhost IDENTIFIED VIA unix_socket;
GRANT EXECUTE ON PROCEDURE nexus.bridge_grok_context TO 'nexus-grok-bridge-registrar'@localhost;
GRANT EXECUTE ON PROCEDURE nexus.bridge_register_grok TO 'nexus-grok-bridge-registrar'@localhost;
SQL
legacy_privs >"$test_dir/privs.after"
cmp "$test_dir/privs.before" "$test_dir/privs.after"
[[ $(db nexus -e "SELECT bridge_minimal_principal('nexus-bridge-registrar'),bridge_minimal_principal('nexus-grok-bridge-registrar')") = $'1\t1' ]]
[[ $(db -e "SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User='nexus-bridge-registrar'") = 1 ]]
[[ $(db -e "SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User='nexus-grok-bridge-registrar'") = 2 ]]
db -e "GRANT EXECUTE ON PROCEDURE nexus.bridge_register_local TO 'nexus-grok-bridge-registrar'@localhost"
[[ $(db nexus -e "SELECT bridge_minimal_principal('nexus-grok-bridge-registrar')") = 0 ]]
db -e "REVOKE EXECUTE ON PROCEDURE nexus.bridge_register_local FROM 'nexus-grok-bridge-registrar'@localhost"
[[ $(db nexus -e "SELECT bridge_minimal_principal('nexus-grok-bridge-registrar')") = 1 ]]

grok=aaaaaaaa-bbbb-4ccc-8ddd-000000000002
aid=$(db nexus -e "SELECT agent_id FROM readiness_connection WHERE connection_id='$grok'")
thread=$(db nexus -e "SELECT t.id FROM owner_thread t JOIN project p ON p.id=t.project_id
                     WHERE p.project_key='owner-aaaaaaaa-bbbb-4ccc-8ddd-000000000004'")
seat=$(db nexus -e "SELECT seat_id FROM readiness_connection WHERE connection_id='$grok'")
route_count() { db nexus -e "SELECT COUNT(*) FROM bridge_grok_launch WHERE connection_id='$grok' AND issuer_lock LIKE 'nbg.%'"; }
guard() {
    local absent=$1 restore=$2
    db nexus -e "$absent"
    [[ $(route_count) = 0 ]]
    db nexus -e "$restore"
    [[ $(route_count) = 1 ]]
}
[[ $(route_count) = 1 ]]
guard "UPDATE seat SET is_active=0 WHERE id=$seat" "UPDATE seat SET is_active=1 WHERE id=$seat"
guard "UPDATE project_member SET source_ref=UUID() WHERE agent_id=$aid" "UPDATE project_member SET source_ref='$grok' WHERE agent_id=$aid"
guard "UPDATE project_member SET is_active=0 WHERE agent_id=$aid" "UPDATE project_member SET is_active=1 WHERE agent_id=$aid"
guard "DELETE FROM task_agent_scope WHERE agent_id=$aid" "INSERT INTO task_agent_scope VALUES($aid,$thread)"
guard "UPDATE task_agent_binding SET valid_to=task_now() WHERE agent_id=$aid" "UPDATE task_agent_binding SET valid_to=NULL WHERE agent_id=$aid"
decision="INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) SELECT instance_id,owner_id,SHA2('fixture terms',256)"
guard "$decision,0 FROM risk_owner_install" "$decision,1 FROM risk_owner_install"
guard "DELETE FROM readiness_selected WHERE agent_id=$aid" "INSERT INTO readiness_selected VALUES($aid,'$grok');
       UPDATE project_member SET is_active=1,valid_to=NULL WHERE agent_id=$aid"
echo 'PASS Grok scope guards, exact grants, and byte-identical Claude launch rows.'

# The normal owner procedure triggers the queue insert. The elevated test client
# exercises the private Grok read/ACK routines for a synthetic registered session.
db nexus >/dev/null <<'SQL'
SET @cid='aaaaaaaa-bbbb-4ccc-8ddd-000000000002', @s1='aaaaaaaa-bbbb-4ccc-8ddd-000000000005',
    @s2='aaaaaaaa-bbbb-4ccc-8ddd-000000000006', @rid='aaaaaaaa-bbbb-4ccc-8ddd-000000000007',
    @skip='aaaaaaaa-bbbb-4ccc-8ddd-000000000008',
    @nexus_origin='console', @nexus_actor='unix:1000:fixture';
SET @th=(SELECT thread_id FROM bridge_grok_launch WHERE connection_id=@cid);
CALL owner_post_addressed(@th,@skip,'Unmarked fixture text','[]','["grok"]','["grok"]');
SET @nexus_grok_request=@rid;
CALL owner_post_addressed(@th,@rid,'Addressed fixture text','[]','["grok"]','["grok"]');
CALL owner_post_addressed(@th,@rid,'Addressed fixture text','[]','["grok"]','["grok"]');
INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until,grok_issuer_lock)
 SELECT @s1,login_name,agent_id,connection_id,generation,project_id,thread_id,task_now()+INTERVAL 5 MINUTE,issuer_lock
 FROM bridge_grok_launch WHERE connection_id=@cid;
SQL
mid=$(db nexus -e "SELECT id FROM owner_message WHERE request_id='aaaaaaaa-bbbb-4ccc-8ddd-000000000007'")
[[ $(db nexus -e 'SELECT message_id FROM bridge_grok_delivery') = "$mid" ]]
s1=aaaaaaaa-bbbb-4ccc-8ddd-000000000005
s2=aaaaaaaa-bbbb-4ccc-8ddd-000000000006
[[ $(db nexus -e "CALL bridge_grok_read('$s1','$grok',0)" | cut -f1,2) = "$mid"$'\t1' ]]
[[ $(db nexus -e "CALL bridge_grok_record_response('$s1','$grok',$mid,0,NULL)" | cut -f2) = received ]]
[[ $(db nexus -e "CALL bridge_grok_record_response('$s1','$grok',$mid,0,NULL)" | cut -f2) = already_received ]]
[[ $(db nexus -e "CALL bridge_grok_record_response('$s1','$grok',$mid,1,'Fixture reply')" | cut -f2) = answered ]]
[[ $(db nexus -e "SELECT provider,state,reply FROM owner_bridge_history WHERE message=$mid") = $'grok\tanswered\tFixture reply' ]]
db nexus -e "UPDATE bridge_work_session SET ended_at=task_now() WHERE session_id='$s1';
    INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until,grok_issuer_lock)
    SELECT '$s2',login_name,agent_id,connection_id,generation,project_id,thread_id,task_now()+INTERVAL 5 MINUTE,issuer_lock
    FROM bridge_grok_launch WHERE connection_id='$grok'"
[[ -z $(db nexus -e "CALL bridge_grok_read('$s2','$grok',0)") ]]
echo 'PASS one console enqueue, durable ACK across new sessions, and a recorded reply.'

api=aaaaaaaa-bbbb-4ccc-8ddd-000000000009
db nexus -e "CALL readiness_personal_transition('grok','api','xai_api','$api');
    INSERT INTO project_member(project_id,agent_id,member_role,source,source_ref,owner_person_id,created_by)
    SELECT t.project_id,$aid,'reviewer','owner-manager-assignment','$api',t.owner_id,'owner-console'
    FROM owner_thread t WHERE t.id=$thread" >/dev/null
[[ $(route_count) = 0 ]]
[[ $(db nexus -e "SELECT c.access_mode,c.access_method FROM readiness_connection c
    JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
    WHERE c.connection_id='$api'") = $'api\txai_api' ]]
[[ $(db nexus -e "SELECT COUNT(*) FROM bridge_grok_launch WHERE connection_id='$api'") = 0 ]]
[[ $(db nexus -e "SELECT COUNT(*) FROM bridge_launch_source WHERE connection_id='$api'") = 0 ]]
echo 'PASS the selected API connection has no Grok launch row.'
