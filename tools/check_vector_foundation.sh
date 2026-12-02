#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run as root under unshare --mount --net --fork. Takes Qdrant, Python and model dir.
set -euo pipefail
[[ $# = 3 && $EUID = 0 ]]
[[ $(readlink /proc/self/ns/net) != "$(readlink /proc/1/ns/net)" ]]
[[ $(readlink /proc/self/ns/mnt) != "$(readlink /proc/1/ns/mnt)" ]]
mount --make-rprivate /
ip link set lo up
dir=$(mktemp -d)
cleanup() {
    if [[ -n ${dbpid:-} ]]; then kill "$dbpid" 2>/dev/null || true; wait "$dbpid" || true; fi
    umount /run /etc/group /etc/passwd
    rm -rf -- "$dir"
}
trap cleanup EXIT
mkdir "$dir/run"
mount --bind "$dir/run" /run
chmod 0711 "$dir"
cat > "$dir/passwd" <<'EOT'
root:x:0:0::/:/bin/false
nexus-console:x:53101:53101::/:/bin/false
reader:x:53102:53102::/:/bin/false
stranger:x:53103:53103::/:/bin/false
EOT
cat > "$dir/group" <<'EOT'
root:x:0:
nexus-console:x:53101:
reader:x:53102:
stranger:x:53103:
nxv-w-11:x:53201:writer
nxv-r-11:x:53202:reader
nxv-w-22:x:53203:stranger
EOT
mount --bind "$dir/passwd" /etc/passwd
mount --bind "$dir/group" /etc/group
base=${MARIADB_BASE:-/usr}
export PATH="$base/bin:$base/sbin:$PATH"
export LD_LIBRARY_PATH="$base/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONPATH="$base/lib/python3/dist-packages"
mariadb-install-db --no-defaults --basedir="$base" --auth-root-authentication-method=normal --user=root --datadir="$dir/db" --skip-test-db >"$dir/init.log" 2>&1 || { cat "$dir/init.log"; exit 1; }
mariadbd --no-defaults --basedir="$base" --lc-messages-dir="$base/share/mysql" --user=root --datadir="$dir/db" --socket="$dir/db.sock" --pid-file="$dir/db.pid" --skip-networking >"$dir/db.log" 2>&1 &
dbpid=$!
for retry in {1..100}; do mariadb-admin --no-defaults --socket="$dir/db.sock" ping --silent >/dev/null 2>&1 && break; sleep .1; done
sh "$(dirname "$0")/../foundation/init-owner-db.sh" "$dir/db.sock" nexus-console
"$2" -B "$(dirname "$0")/check_vector_foundation.py" "$1" "$3" "$dir/db.sock"
