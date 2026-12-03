# SPDX-License-Identifier: AGPL-3.0-only
# Sourced only by the disposable, namespace-isolated manager bootstrap fixture.
digest=$(printf 'k5-fixture-only' | sha256sum | cut -d' ' -f1)
owner_sql() { runuser -u nobody -- "$B/bin/mariadb" --no-defaults --socket="$D/db.sock" -Ns nexus "$@"; }
owner_sql -e "START TRANSACTION; CALL owner_import_project_row('k5-atomic','Atomic fixture',NULL,'$digest'); COMMIT"
db nexus -e "INSERT INTO project_member(project_id,person_id,member_role,source,created_by)
 SELECT p.id,o.id,'observer','fixture','fixture' FROM project p JOIN person o ON o.person_key='foundation-owner'
 WHERE p.project_key='import-k5-atomic'"
state_sql="SELECT CONCAT((SELECT COUNT(*) FROM project WHERE project_key='import-k5-atomic'),':',
 (SELECT COUNT(*) FROM owner_thread WHERE thread_key='import-k5-atomic'),':',
 (SELECT COUNT(*) FROM owner_imported_project WHERE accepted_digest='$digest'),':',
 (SELECT COUNT(*) FROM project_member m JOIN project p ON p.id=m.project_id WHERE p.project_key='import-k5-atomic'))"
old=$(db -Ns nexus -e "$state_sql"); [[ $old = 1:1:1:1 ]]
# Force continuation on CALL error and explicitly COMMIT in the same connection.
owner_sql --force >"$D/late-fk-out" 2>"$D/late-fk-err" <<SQL
START TRANSACTION;
CALL owner_import_project_row('k5-preserved','Preserved caller work',NULL,REPEAT('a',64));
CALL owner_revert_project_import('$digest');
SELECT @@in_transaction;
COMMIT;
SQL
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM owner_thread WHERE thread_key='import-k5-preserved'") = 1 ]]
grep -q request_conflict "$D/late-fk-err"
grep -qx 1 "$D/late-fk-out"
new=$(db -Ns nexus -e "$state_sql")
[[ $old = "$new" ]] || { echo "FAIL late FK and caller COMMIT: $old -> $new" >&2; exit 1; }
db nexus -e "DELETE m FROM project_member m JOIN project p ON p.id=m.project_id WHERE p.project_key='import-k5-atomic'"
owner_sql -e "START TRANSACTION; CALL owner_revert_project_import('$digest'); SELECT SLEEP(0.2); COMMIT" >"$D/concurrent-a" &
first=$!
owner_sql -e "START TRANSACTION; CALL owner_revert_project_import('$digest'); COMMIT" >"$D/concurrent-b" &
second=$!
wait "$first"; wait "$second"
[[ $(db -Ns nexus -e "$state_sql") = 0:0:0:0 ]]
echo 'PASS late FK rollback survives caller COMMIT and two independent connection reverts.'
