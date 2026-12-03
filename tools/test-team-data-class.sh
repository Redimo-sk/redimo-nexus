# SPDX-License-Identifier: AGPL-3.0-only
# Sourced only inside the private network/mount namespaces of test-manager-bootstrap.sh.
# Verify the registered delta, then replay it without modifying prior classifications.
: "${CLASS_GENERATOR:?supply the K3 generator}"
[[ "$registry_units" = 55 ]]
[[ $(sha256sum "$D/pkg/first-terminal-address.sql" | cut -d " " -f 1) == 31f329fda3152846c53c115dca5d80554b7388fc8f9e1c6c1b94c6695abddab4 ]]
src=tools/pending-migrations/team-data-class.sql.in
python3 -IB tools/gen_team_data_class.py "$CLASS_GENERATOR" "$D/db.sock" "$D/generated.sql.in"
cmp "$src" "$D/generated.sql.in"
sed 's/@UNIT_ID@/0055/g' "$src" > "$D/test-class.sql"
cmp "$D/test-class.sql" "$D/pkg/team-data-class.sql"
db -NBe "SELECT table_name,column_name,class,retention_profile,purpose,unit_id FROM nexus.data_class ORDER BY 1,2" > "$D/original"
db < "$D/test-class.sql"
run classes | grep -Fx OK
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='manager_pickup_reply' AND column_name='reply'") == T3 ]]
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='manager_pickup_reader' AND column_name='lease_uuid'") == T4 ]]
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='owner_thread_primary_change' AND column_name='connection_id'") == T3 ]]
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='owner_message_primary_receipt' AND column_name=''") == T2 ]]
db < "$D/test-class.sql"
db -NBe "SELECT table_name,column_name,class,retention_profile,purpose,unit_id FROM nexus.data_class ORDER BY 1,2" > "$D/again"
cmp "$D/original" "$D/again"
[[ $(db -NBe "SELECT COUNT(*),COUNT(DISTINCT table_name),SUM(column_name=''),SUM(class='T4') FROM nexus.data_class WHERE unit_id='0055'") == $'44\t15\t15\t5' ]]
echo '44 catalogue rows, 15 table defaults, 29 sensitive-column overrides including 5 restricted handles/verifiers.'
db -NBe "UPDATE nexus.data_class SET class='T4' WHERE table_name='manager_pair_review' AND column_name='export_text'"
if db < "$D/test-class.sql" >"$D/conflict" 2>&1; then exit 1; fi
grep -F 'conflicting pre-existing classification' "$D/conflict"
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='manager_pair_review' AND column_name='export_text'") == T4 ]]
# Retry on the same connection after a classification conflict. The error handler
# and preamble also tolerate an interrupted caller leaving a temporary table.
{
    cat "$D/test-class.sql"
    echo "UPDATE nexus.data_class SET class='T3' WHERE table_name='manager_pair_review' AND column_name='export_text';"
    echo "CREATE TEMPORARY TABLE k3_team_class_delta (sentinel INT);"
    cat "$D/test-class.sql"
    echo "SELECT 'verified_same_connection',COUNT(*) FROM nexus.data_class WHERE unit_id='0055';"
} > "$D/same-session.sql"
db --force -NB nexus < "$D/same-session.sql" > "$D/same-session.out" 2> "$D/same-session.err"
[[ $(grep -c '^ERROR ' "$D/same-session.err") = 1 ]]
grep -F 'conflicting pre-existing classification' "$D/same-session.err"
grep -Fx $'verified_same_connection\t44' "$D/same-session.out"
if db < "$src" >"$D/unassigned" 2>&1; then exit 1; fi
grep -F 'unassigned classification unit' "$D/unassigned"
