# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Sourced by the private MariaDB fixture in test-manager-bootstrap.sh.
# V3_RUNNER optionally selects the reviewed runner supplied alongside the ordered SQL.
if [[ -n ${V3_RUNNER:-} ]]; then
    cp "$V3_RUNNER" "$D/pkg/nexus_migrate.py"
    (cd "$D/pkg" && sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
fi
run(){ python3 -IB "$D/pkg/nexus_migrate.py" "$@" --socket "$D/db.sock"; }
run check
case "$2" in
    v3-registry-clean|v3-registry-class-delta)
        sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody ;;
    v3-registry-upgrade)
        : "${V3_PREVIOUS:?foundation directory from the exact previous package}"
        sh "$V3_PREVIOUS/init-owner-db.sh" "$D/db.sock" nobody
        db < tools/test_manager_bootstrap.sql
        proof="SELECT t.id,m.id,u.id,SHA2(m.body,256),SHA2(u.content,256) FROM owner_thread t JOIN owner_message m ON m.thread_id=t.id JOIN owner_message_upload u ON u.message_id=m.id WHERE m.body='SYNTHETIC_PRIVATE_MESSAGE'"
        before=$(db -Ns nexus -e "$proof")
        [[ -n "$before" ]]
        if run apply > "$D/unfenced" 2>&1; then exit 1; fi
        grep -q 'unit 0033 requires a separately approved fenced upgrade' "$D/unfenced"
        [[ $(db -Ns nexus -e "SELECT COUNT(*) FROM schema_migration") = 32 ]]
        run apply --fenced
        [[ $(db -Ns nexus -e "$proof") = "$before" ]]
        echo 'Historical message, attachment and their identifiers preserved.' ;;
    *) exit 2 ;;
esac
registry_units=$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["units"]))' "$D/pkg/schema-migrations.json")
run status | grep -F '"state": "ok"'
run apply | grep -F 'applied 0 units'
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM schema_migration WHERE state='applied'") = "$registry_units" ]]
[[ $(db -Ns nexus -e "SELECT COUNT(*) FROM team_pilot_setting WHERE enabled") = 0 ]]
pilot_type=$(db -Ns nexus -e "SELECT CONCAT(COLUMN_TYPE, ':', CHARACTER_SET_NAME) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='team_pilot_setting' AND COLUMN_NAME='mode'")
[[ $pilot_type = "enum('codex','claude','grok'):utf8mb4" ]]
echo "Pilot mode: $pilot_type"

[[ $(db -Ns nexus -e "SELECT (SELECT COUNT(*) FROM manager_pair_effect)+(SELECT COUNT(*) FROM manager_public_pickup)") = 0 ]]
echo "Verified $registry_units applied migrations, no new pilot activation, dispatch or pickup."
if [[ -n ${K1_PREVIOUS_CODEX_SQL:-} ]]; then
    chmod 0777 "$D/db.sock"
    if [[ $2 = v3-registry-clean ]]; then db < tools/test_manager_bootstrap.sql; fi
    python3 -B tools/test_codex_k1_pilot.py "$B" "$D/db.sock" "${K1_WORKER_SOURCE:?expected worker source}" codex "$K1_PREVIOUS_CODEX_SQL"
fi
if [[ $2 = v3-registry-class-delta ]]; then
    source tools/test-team-data-class.sh
    exit
fi
rc=0
run classes > "$D/classes" || rc=1
if [[ $rc != 0 ]]; then
    awk '/^UNCLASSIFIED / {split($2, a, "."); n[a[1]]++} END {for (table in n) print table, n[table]}' "$D/classes" | sort
    tail -1 "$D/classes"
fi
# Inspect the actual installed views. Reading a missing view must fail the check.
for view in owner_manager_pair_candidate owner_codex_k1_pilot owner_public_pickup_candidate; do
    definition=$(db -Ns nexus -e "SHOW CREATE VIEW $view")
    case "$view" in
        owner_public_pickup_candidate) method=claude_manager_terminal ;;
        *) method=chatgpt_device ;;
    esac
    grep -Fq "'subscription'" <<< "$definition"
    grep -Fq "'$method'" <<< "$definition"
    # These pilot views feed the official subscription launchers (terminal pickup, pair export,
    # K1 pilot). They never take an API key. The owner's own API choice is offered by the
    # onboarding catalogue instead and checked by the provider-catalog and api-key-secrecy runs.
    if grep -Eq "'(api|openai_api|anthropic_api)'" <<< "$definition"; then
        echo "Release check failed: $view, a subscription launcher view, admits an API method."
        rc=1
    fi
done
exit "$rc"
