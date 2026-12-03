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
# K5a v5: a project changed after the import blocks the whole revert; nothing is deleted and the run stays accepted.
# The procedure names the projects in @owner_project_import_revert_conflict. Root edits stand in for later owner edits.
d2=$(printf 'revert-v5-edit' | sha256sum | cut -d' ' -f1)
owner_sql -e "START TRANSACTION; CALL owner_import_project_row('v5-root','V5 root',NULL,'$d2');
 CALL owner_import_project_row('v5-child','V5 child','v5-root','$d2'); CALL owner_accept_project_import_run('$d2'); COMMIT"
run2=$(owner_sql -e "SELECT run_id FROM owner_console_project_import_runs WHERE sha256='$d2' AND state='accepted'")
[[ $run2 =~ ^[0-9]+$ ]]
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_project_import_item WHERE run_id=$run2") = 2 ]]
v5_state="SELECT CONCAT((SELECT COUNT(*) FROM project WHERE project_key IN ('import-v5-root','import-v5-child')),':',
 (SELECT state FROM owner_project_import_run WHERE id=$run2))"
root_id=$(db -Ns nexus -e "SELECT id FROM project WHERE project_key='import-v5-root'")
refused() {
  owner_sql --force >"$D/v5-out" 2>"$D/v5-err" <<SQL
START TRANSACTION;
CALL owner_revert_project_import($run2,'$d2');
SELECT @owner_project_import_revert_conflict;
COMMIT;
SQL
  grep -q request_conflict "$D/v5-err" || { echo "FAIL v5 not refused: $1" >&2; exit 1; }
  grep -qF "$1" "$D/v5-out" || { echo "FAIL v5 reason: expected $1, got $(cat "$D/v5-out")" >&2; exit 1; }
  [[ $(db -Ns nexus -e "$v5_state") = 2:accepted ]] || { echo "FAIL v5 state after $1" >&2; exit 1; }
}
one() { printf '"changed": 1, "projects": [{"id": "%s", "name": "%s", "reasons": "%s"}]' "$@"; }
db nexus -e "UPDATE project SET display_name='V5 child renamed' WHERE project_key='import-v5-child'"
refused "$(one v5-child 'V5 child renamed' renamed)"
db nexus -e "UPDATE project SET display_name='V5 child' WHERE project_key='import-v5-child'"
db nexus -e "UPDATE owner_thread SET title='V5 thread renamed' WHERE thread_key='import-v5-child'"
refused "$(one v5-child 'V5 child' renamed)"
db nexus -e "UPDATE owner_thread SET title='V5 child' WHERE thread_key='import-v5-child'"
db nexus -e "UPDATE owner_imported_project SET parent_project_id=NULL WHERE source_id='v5-child'"
refused "$(one v5-child 'V5 child' moved)"
db nexus -e "UPDATE owner_imported_project SET parent_project_id=$root_id WHERE source_id='v5-child'"
db nexus -e "UPDATE project SET status='paused' WHERE project_key='import-v5-child'"
refused "$(one v5-child 'V5 child' changed)"
db nexus -e "UPDATE project SET status='active' WHERE project_key='import-v5-child'"
# A subproject of another import and a message in the thread: reasons named before the foreign key would fire.
db nexus -e "UPDATE owner_imported_project SET parent_project_id=$root_id WHERE source_id='revert-preserved'"
refused "$(one v5-root 'V5 root' new_subprojects)"
db nexus -e "UPDATE owner_imported_project SET parent_project_id=NULL WHERE source_id='revert-preserved'"
db nexus -e "INSERT INTO owner_message(thread_id,request_id,body) SELECT id,UUID(),'Fictional v5 note' FROM owner_thread
 WHERE thread_key='import-v5-child'"
refused "$(one v5-child 'V5 child' new_messages)"
db nexus -e "DELETE FROM owner_message WHERE body='Fictional v5 note'"
# Two changed projects are both listed.
db nexus -e "UPDATE project SET display_name=CONCAT(display_name,' x') WHERE project_key IN ('import-v5-root','import-v5-child')"
refused '"changed": 2, "projects": [{"id": "v5-root", "name": "V5 root x", "reasons": "renamed"}, {"id": "v5-child", "name": "V5 child x", "reasons": "renamed"}]'
db nexus -e "UPDATE project SET display_name=TRIM(TRAILING ' x' FROM display_name) WHERE project_key IN ('import-v5-root','import-v5-child')"
# A legacy run (backfill without recorded import state) is refused with its own reason.
d3=$(printf 'revert-v5-legacy' | sha256sum | cut -d' ' -f1)
owner_sql -e "START TRANSACTION; CALL owner_import_project_row('v5-legacy','V5 legacy',NULL,'$d3'); COMMIT"
db nexus -e "INSERT INTO owner_project_import_run(input_sha256,accepted_by) VALUES('$d3','legacy-import')"
run3=$(owner_sql -e "SELECT run_id FROM owner_console_project_import_runs WHERE sha256='$d3' AND state='accepted'")
owner_sql --force >"$D/v5-out" 2>"$D/v5-err" <<SQL
START TRANSACTION;
CALL owner_revert_project_import($run3,'$d3');
SELECT @owner_project_import_revert_conflict;
COMMIT;
SQL
grep -q request_conflict "$D/v5-err"; grep -qF '{"reason": "no_import_state", "changed": 0, "projects": []}' "$D/v5-out"
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM project WHERE project_key='import-v5-legacy'") = 1 ]]
# Concurrent rename first: the revert waits for its row lock and then sees the new name.
db nexus -e "START TRANSACTION; UPDATE project SET display_name='V5 child late' WHERE project_key='import-v5-child';
 SELECT SLEEP(1); COMMIT" >/dev/null &
editor=$!
sleep 0.3
refused "$(one v5-child 'V5 child late' renamed)"
wait "$editor"
db nexus -e "UPDATE project SET display_name='V5 child' WHERE project_key='import-v5-child'"
# Revert first: the concurrent rename waits and then finds no row; nothing edited disappears.
[[ $(db -Ns nexus -e "$v5_state") = 2:accepted ]]
owner_sql -e "START TRANSACTION; CALL owner_revert_project_import($run2,'$d2'); SELECT SLEEP(1); COMMIT" >/dev/null &
reverter=$!
sleep 0.3
late=$(db -Ns nexus -e "UPDATE project SET display_name='V5 child late' WHERE project_key='import-v5-child'; SELECT ROW_COUNT()")
wait "$reverter"
[[ $late = 0 ]] || { echo "FAIL v5 rename after revert changed $late rows" >&2; exit 1; }
[[ $(db -Ns nexus -e "$v5_state") = 0:reverted ]]
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_project_import_item WHERE run_id=$run2") = 0 ]]
owner_sql -e "START TRANSACTION; CALL owner_revert_project_import($run2,'$d2'); COMMIT"
[[ $(db -Ns nexus -e "$v5_state") = 0:reverted ]]
echo 'PASS v5: renamed, retitled, moved, changed, subproject, message, two projects, legacy, rename before and after a revert.'
echo 'PASS late FK rollback survives caller COMMIT and two independent connection reverts.'
