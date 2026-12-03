#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
# Run from the repository root in an isolated Ubuntu test instance.
# The optional prefix supports an unpacked, distribution-provided MariaDB.
: "${B:=/usr}"
export B
if [[ ${1:-} != --inside ]]; then
    exec unshare --mount --fork bash "$0" --inside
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
  rm -rf -- "$D"
}
trap cleanup EXIT
grep -v -E '^nexus-update:|^[^:]*:[^:]*:51832:' /etc/passwd > "$D/passwd"
echo 'nexus-update:x:51832:65534:fixture:/nonexistent:/usr/sbin/nologin' >> "$D/passwd"
mount --bind "$D/passwd" /etc/passwd
chmod 0711 "$D"
getent passwd nexus-update >/dev/null
$B/bin/mariadb-install-db --no-defaults --basedir="$B" --datadir="$D/data" --user=root --auth-root-authentication-method=normal >"$D/install.log" 2>&1 || { tail -20 "$D/install.log"; exit 1; }
$B/sbin/mariadbd --no-defaults --user=root --basedir="$B" --datadir="$D/data" --socket="$D/db.sock" --pid-file="$D/db.pid" --skip-networking --log-error="$D/log" --lc-messages-dir="$B/share/mysql" &
pid=$!
db() { "$B/bin/mariadb" --no-defaults -uroot --socket="$D/db.sock" "$@"; }
for i in {1..70}; do if db -N -e 'SELECT 1' >/dev/null 2>&1; then break; fi; sleep .2; done
mkdir -m 755 "$D/pkg"
cp "$PWD"/foundation/*.sql "$PWD"/foundation/init-owner-db.sh "$PWD"/foundation/nexus_migrate.py "$PWD"/foundation/schema-migrations.json "$D/pkg/"
(cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
db nexus -e "CALL owner_change_setup_roster(UUID(),0,'managers','3','[\"codex\",\"claude\",\"qwen\"]');"
chmod 0777 "$D/db.sock"
runuser -u nobody -- env PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 "$PWD/tools/test_thread_recipients.py" "$D/db.sock"

db nexus <<'SQL'
SET @pr=(SELECT id FROM project WHERE display_name='Fixture'),@p=(SELECT id FROM provider WHERE provider_key='codex'),@o=(SELECT id FROM person WHERE person_key='foundation-owner');
INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,created_by) VALUES ('fx',@p,'fixture','fixture','free','fixture','fixture','fixture');
INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,source,created_by) VALUES ('fx',LAST_INSERT_ID(),@p,'fixture','active','fixture','fixture');
SET @s=LAST_INSERT_ID();
INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,status,source,owner_person_id,created_by) VALUES ('fx-manager','Manager','lead','openai',@s,'active','fixture',@o,'fixture'),('fx-worker','Worker','worker','openai',@s,'active','fixture',@o,'fixture');
INSERT INTO project_member(project_id,agent_id,member_role,source,created_by) SELECT @pr,id,'developer','fixture','fixture' FROM agent WHERE agent_key='fx-worker';
CALL owner_link_manager_identity('codex','fx-manager');
CALL owner_link_manager_identity('codex','fx-manager');
SQL
project_count(){ db nexus -sNe "SELECT COUNT(*) FROM owner_console_thread_members m JOIN owner_thread t ON t.id=m.thread_id WHERE t.project_id IS NOT NULL"; }
[[ $(project_count) == 0 ]]
db nexus -e "INSERT INTO project_member(project_id,agent_id,member_role,source,created_by) SELECT p.id,a.id,'lead','fixture','fixture' FROM project p JOIN agent a WHERE p.display_name='Fixture' AND a.agent_key='fx-manager'"
[[ $(project_count) == 1 ]]
runuser -u nobody -- env PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 "$PWD/tools/test_thread_recipients.py" "$D/db.sock" project
db nexus -e "UPDATE project_member pm JOIN agent a ON a.id=pm.agent_id SET pm.is_active=0 WHERE a.agent_key='fx-manager'"
[[ $(project_count) == 0 ]]
echo 'PASS explicit manager link versus same-provider worker, real project addressing, reconciliation repeated, removal'
