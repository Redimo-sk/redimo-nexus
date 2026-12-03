# SPDX-License-Identifier: AGPL-3.0-only
# Sourced only by the disposable, namespace-isolated manager bootstrap fixture.
digest=$(printf 'revert-fixture-only' | sha256sum | cut -d' ' -f1)
owner_sql() { runuser -u nobody -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" -Ns nexus "$@"; }
owner_sql -e "START TRANSACTION; CALL owner_import_project_row('revert-atomic','Atomic fixture',NULL,'$digest'); CALL owner_accept_project_import_run('$digest'); COMMIT"
run=$(owner_sql -e "SELECT run_id FROM owner_console_project_import_runs WHERE sha256='$digest' AND state='accepted'")
[[ $run =~ ^[0-9]+$ ]]
db nexus -e "INSERT INTO project_member(project_id,person_id,member_role,source,created_by)
 SELECT p.id,o.id,'observer','fixture','fixture' FROM project p JOIN person o ON o.person_key='foundation-owner'
 WHERE p.project_key='import-revert-atomic'"
state_sql="SELECT CONCAT((SELECT COUNT(*) FROM project WHERE project_key='import-revert-atomic'),':',
 (SELECT COUNT(*) FROM owner_thread WHERE thread_key='import-revert-atomic'),':',
 (SELECT COUNT(*) FROM owner_imported_project WHERE accepted_digest='$digest'),':',
 (SELECT COUNT(*) FROM project_member m JOIN project p ON p.id=m.project_id WHERE p.project_key='import-revert-atomic'))"
old=$(db -Ns nexus -e "$state_sql"); [[ $old = 1:1:1:1 ]]
# Force continuation on CALL error and explicitly COMMIT in the same connection.
owner_sql --force >"$D/late-fk-out" 2>"$D/late-fk-err" <<SQL
START TRANSACTION;
CALL owner_import_project_row('revert-preserved','Preserved caller work',NULL,REPEAT('a',64));
CALL owner_revert_project_import($run,'$digest');
SELECT @@in_transaction;
COMMIT;
SQL
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_thread WHERE thread_key='import-revert-preserved'") = 1 ]]
grep -q request_conflict "$D/late-fk-err"
grep -qx 1 "$D/late-fk-out"
new=$(db -Ns nexus -e "$state_sql")
[[ $old = "$new" ]] || { echo "FAIL late FK and caller COMMIT: $old -> $new" >&2; exit 1; }
# A changed project key makes the run incomplete: SIGNAL inside the body, savepoint rollback, RESIGNAL keeps the text.
db nexus -e "UPDATE project SET project_key='import-revert-moved' WHERE project_key='import-revert-atomic'"
owner_sql --force >"$D/moved-out" 2>"$D/moved-err" <<SQL
START TRANSACTION;
CALL owner_revert_project_import($run,'$digest');
SELECT @@in_transaction;
COMMIT;
SQL
grep -q request_conflict "$D/moved-err"
grep -qx 1 "$D/moved-out"
[[ $(owner_sql -e "SELECT state FROM owner_console_project_import_runs WHERE run_id=$run") = accepted ]]
db nexus -e "UPDATE project SET project_key='import-revert-atomic' WHERE project_key='import-revert-moved'"
[[ $(db -Ns nexus -e "$state_sql") = "$old" ]] || { echo "FAIL changed key revert" >&2; exit 1; }
db nexus -e "DELETE m FROM project_member m JOIN project p ON p.id=m.project_id WHERE p.project_key='import-revert-atomic'"
owner_sql -e "START TRANSACTION; CALL owner_revert_project_import($run,'$digest'); SELECT SLEEP(0.2); COMMIT" >"$D/concurrent-a" &
first=$!
owner_sql -e "START TRANSACTION; CALL owner_revert_project_import($run,'$digest'); COMMIT" >"$D/concurrent-b" &
second=$!
wait "$first"; wait "$second"
[[ $(db -Ns nexus -e "$state_sql") = 0:0:0:0 ]]
[[ $(owner_sql -e "SELECT state FROM owner_console_project_import_runs WHERE run_id=$run") = reverted ]]
echo 'PASS late FK rollback survives caller COMMIT and two independent connection reverts.'
