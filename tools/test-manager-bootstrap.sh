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
cp "$PWD"/foundation/*.sql "$PWD"/foundation/init-owner-db.sh "$D/pkg/"
(cd "$D/pkg"; sha256sum *.sql *.sh > SHA256SUMS)
if [[ $2 = historical ]]; then
    # The topic catalogue references the handbook, which did not yet exist.
    sed -i -e '/^db < manager-bootstrap[.]sql$/d' -e '/^db < start-knowledge[.]sql$/d' "$D/pkg/init-owner-db.sh"
fi
(cd "$D/pkg"; sha256sum *.sql *.sh > SHA256SUMS)
sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
chmod 0777 "$D/db.sock"
ip link set lo up
db < tools/test_manager_bootstrap.sql
owner(){ runuser -u nobody -- env PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B "$@"; }
if [[ $2 = fresh || $2 = browser || $2 = device ]]; then
    # Reproduce setup-ubuntu's owner binding in this private mount namespace.
    # Overlay the parent before creating the setup dir, even on a clean host.
    mount -t tmpfs -o mode=0755 tmpfs /var/lib
    install -d -m 0700 /var/lib/redimo-nexus-setup
    printf '%s\n' nobody > /var/lib/redimo-nexus-setup/owner
    sh foundation/bind-risk-owner.sh "$D/db.sock"
    if [[ $2 = device ]]; then
        PYTHONPATH="$PWD/foundation:$B/lib/python3/dist-packages" python3 -B tools/test_first_device.py "$D/db.sock"
    elif [[ $2 = browser ]]; then
        owner tools/test_browser_owner.py "$D/db.sock"
    else
        owner foundation/test-first-task.py "$D/db.sock"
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
owner tools/test_manager_bootstrap.py "$D/db.sock" "$rid"
if db nexus -e "INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,runtime_app) SELECT UUID(),thread_id,provider_id,2,UUID(),'sending','OpenAI Codex' FROM owner_migration_attempt WHERE request_id='$rid'" >/dev/null 2>&1; then
    echo "Old writer unexpectedly accepted" >&2; exit 1
fi
[[ $(db nexus -sNe "SELECT COUNT(*) FROM owner_migration_attempt") = 1 ]]
echo "PASS old writer blocked after additive upgrade"
