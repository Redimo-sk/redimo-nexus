#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Units 0068 and 0069 on a private, throwaway MariaDB: clean install of the whole manifest, then
# tools/test_bridge_turn_state.py. No mounts, no system accounts, no network; it runs as an ordinary user
# (that user gets a socket-only administrator login inside the throwaway instance) and as root in the
# QA workshop. Usage: tools/test-bridge-turn-state.sh [PREFIX]   (PREFIX of the MariaDB build, default /usr)
set -euo pipefail
B=${1:-/usr}
cd "$(dirname "$0")/.."
D=$(mktemp -d)
chmod 700 "$D"
pid=
cleanup() {
    if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    rm -rf "$D"
}
trap cleanup EXIT
me=$(id -un)
"$B/bin/mariadb-install-db" --no-defaults --basedir="$B" --datadir="$D/data" --user="$me" \
    --auth-root-authentication-method=normal >"$D/install.log" 2>&1 || { tail -20 "$D/install.log"; exit 1; }
"$B/sbin/mariadbd" --no-defaults --user="$me" --basedir="$B" --datadir="$D/data" --socket="$D/db.sock" \
    --pid-file="$D/db.pid" --skip-networking --log-error="$D/log" --lc-messages-dir="$B/share/mysql" &
pid=$!
root_db() { "$B/bin/mariadb" --no-defaults -uroot --socket="$D/db.sock" "$@"; }
for _ in $(seq 1 100); do root_db -N -e 'SELECT 1' >/dev/null 2>&1 && break; sleep .2; done
root_db -N -e 'SELECT 1' >/dev/null
if [[ $me != root ]]; then
    # init-owner-db.sh and nexus_migrate.py use the OS login over the socket, as root does on a real host.
    root_db -e "CREATE USER '$me'@'localhost' IDENTIFIED VIA unix_socket;
                GRANT ALL PRIVILEGES ON *.* TO '$me'@'localhost' WITH GRANT OPTION;
                GRANT PROXY ON ''@'%' TO '$me'@'localhost' WITH GRANT OPTION;"
fi
mkdir -m 755 "$D/pkg"
cp foundation/*.sql foundation/init-owner-db.sh foundation/nexus_migrate.py foundation/schema-migrations.json "$D/pkg/"
(cd "$D/pkg"; sha256sum -- *.sql *.sh *.py *.json > SHA256SUMS)
python3 -B foundation/nexus_migrate.py check
sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody
python3 -B "$D/pkg/nexus_migrate.py" apply --socket "$D/db.sock"
python3 -B "$D/pkg/nexus_migrate.py" classes --socket "$D/db.sock"
[[ $(root_db -Ns nexus -e "SELECT GROUP_CONCAT(state ORDER BY unit_id) FROM schema_migration WHERE unit_id IN ('0068','0069')") = applied,applied ]]
root_db nexus < tools/test_manager_bootstrap.sql
NEXUS_QA_PRIVATE_DB="$D/db.sock" python3 -B tools/test_bridge_turn_state.py "$B" "$D/db.sock"
