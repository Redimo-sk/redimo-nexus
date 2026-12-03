# SPDX-License-Identifier: AGPL-3.0-only
# Sourced only inside the private network/mount namespaces of test-manager-bootstrap.sh.
# A historical 51-unit registry still needs the personal terminal unit supplied by its reviewer.
: "${CLASS_GENERATOR:?supply the K3 generator}"
case "$registry_units" in
    51)
        : "${TEAM_TERMINAL_SQL:?supply the reviewed 0052 SQL}"
        [[ $(sha256sum "$TEAM_TERMINAL_SQL" | cut -d " " -f 1) == 67da1d06c617c3015872a5a7c50c47dced914496e01b7ac7c252a2ce7381662f ]]
        if run classes > "$D/before51"; then exit 1; fi
        grep -Fx 'REFUSED 62' "$D/before51"
        db < "$TEAM_TERMINAL_SQL" ;;
    52) ;;
    *) echo "This fixture requires the reviewed 51- or 52-unit registry." >&2; exit 1 ;;
esac
if run classes > "$D/before52"; then exit 1; fi
grep -Fx 'REFUSED 66' "$D/before52"
: "${CLAUDE_REPLY_SQL:?supply claude-public-reply.sql}" "${THREAD_PRIMARY_SQL:?supply thread-primary.sql}"
[[ $(sha256sum "$CLAUDE_REPLY_SQL" | cut -d " " -f 1) == fd9614a6011bbd71b9ef81642aa6859bd543455eae8bce154145ae9f6e2b3049 ]]
[[ $(sha256sum "$THREAD_PRIMARY_SQL" | cut -d " " -f 1) == b097a98aae5ac995f2d6178a58578797f83ffa08ae158e48dee646b73eab4249 ]]
db < "$CLAUDE_REPLY_SQL"
db < "$THREAD_PRIMARY_SQL"
if run classes > "$D/before_team"; then exit 1; fi
grep -Fx 'REFUSED 79' "$D/before_team"
src=tools/pending-migrations/team-data-class.sql.in
python3 -IB tools/gen_team_data_class.py "$CLASS_GENERATOR" "$D/db.sock" "$D/generated.sql.in"
cmp "$src" "$D/generated.sql.in"
sed 's/@UNIT_ID@/9999/g' "$src" > "$D/test-class.sql"
db -NBe "SELECT table_name,column_name,class,retention_profile,purpose,unit_id FROM nexus.data_class ORDER BY 1,2" > "$D/original"
db < "$D/test-class.sql"
run classes | grep -Fx OK
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='manager_pickup_reply' AND column_name='reply'") == T3 ]]
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='manager_pickup_reader' AND column_name='lease_uuid'") == T4 ]]
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='owner_thread_primary_change' AND column_name='connection_id'") == T3 ]]
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='owner_message_primary_receipt' AND column_name=''") == T2 ]]
db < "$D/test-class.sql"
db -NBe "SELECT table_name,column_name,class,retention_profile,purpose,unit_id FROM nexus.data_class WHERE unit_id<>'9999' ORDER BY 1,2" > "$D/again"
cmp "$D/original" "$D/again"
[[ $(db -NBe "SELECT COUNT(*),COUNT(DISTINCT table_name),SUM(column_name=''),SUM(class='T4') FROM nexus.data_class WHERE unit_id='9999'") == $'44\t15\t15\t5' ]]
echo '44 catalogue rows, 15 table defaults, 29 sensitive-column overrides including 5 restricted handles/verifiers.'
db -NBe "UPDATE nexus.data_class SET class='T4' WHERE table_name='manager_pair_review' AND column_name='export_text'"
if db < "$D/test-class.sql" >"$D/conflict" 2>&1; then exit 1; fi
grep -F 'conflicting pre-existing classification' "$D/conflict"
[[ $(db -NBe "SELECT class FROM nexus.data_class WHERE table_name='manager_pair_review' AND column_name='export_text'") == T4 ]]
if db < "$src" >"$D/unassigned" 2>&1; then exit 1; fi
grep -F 'unassigned classification unit' "$D/unassigned"
