#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
# Run from the repository root as root in a disposable Ubuntu test instance with MariaDB.
# Runs the installer's own first-project step against a freshly initialised owner database.
if [[ ${1:-} != --inside ]]; then
    exec unshare --mount --net --fork bash "$0" --inside
fi
[[ $EUID = 0 && $(stat -Lc %i /proc/self/ns/mnt) != $(stat -Lc %i /proc/1/ns/mnt) ]]
mount --make-rprivate /
D=$(mktemp -d)
pid=
cleanup() {
    if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" || true; fi
    rm -rf -- "$D"
}
trap cleanup EXIT
trap 'echo "FAIL at line $LINENO"' ERR
chmod 0711 "$D"
step=$(sed -n '/^if \[\[ ! -f \$state\/first-project-ready \]\]; then$/,/^fi$/p' foundation/setup-ubuntu.sh)
if [[ -z $step || $(grep -c 'runuser -u nexus-console -- ' <<<"$step") != 1 ]]; then
    echo "FAIL setup-ubuntu.sh has no first-project step"
    exit 1
fi
step=${step//runuser -u nexus-console -- /runuser -u nobody -- }  # the service account of this fixture
mariadb-install-db --no-defaults --basedir=/usr --datadir="$D/data" --user=root --auth-root-authentication-method=normal >"$D/install.log" 2>&1 || { tail -20 "$D/install.log"; exit 1; }
db() { mariadb --no-defaults -uroot --socket="$D/db.sock" "$@"; }
/usr/sbin/mariadbd --no-defaults --user=root --basedir=/usr --datadir="$D/data" --socket="$D/db.sock" --pid-file="$D/db.pid" --skip-networking --log-error="$D/log" --lc-messages-dir=/usr/share/mysql &
pid=$!
for i in {1..70}; do
    if db -N -e 'SELECT 1' >/dev/null 2>&1; then break; fi
    sleep .2
done
db -N -e 'SELECT 1' >/dev/null
mkdir -m 755 "$D/pkg"
mkdir -m 700 "$D/state"
cp foundation/*.sql foundation/*.py foundation/*.json foundation/init-owner-db.sh "$D/pkg/"
(cd "$D/pkg"; sha256sum *.sql *.sh *.py *.json > SHA256SUMS)
sh "$D/pkg/init-owner-db.sh" "$D/db.sock" nobody >/dev/null
state=$D/state target=$D/pkg socket=$D/db.sock
projects() { db -N -e 'SELECT COUNT(*) FROM nexus.project'; }
named() { db -N -e "SELECT COUNT(*) FROM nexus.project p JOIN nexus.owner_thread t ON t.project_id=p.id WHERE p.display_name='REDIMO Nexus' AND p.status='active'"; }
[[ $(projects) = 0 ]]
eval "$step"
[[ $(projects) = 1 && $(named) = 1 && -f $state/first-project-ready ]]
key=$(db -N -e "SELECT project_key FROM nexus.project")
[[ $key = "owner-$(cat "$state/first-project")" ]]
echo "PASS the installer's step creates the active project REDIMO Nexus with its conversation"
eval "$step"
[[ $(projects) = 1 && $(named) = 1 ]]
rm "$state/first-project-ready"
eval "$step"
[[ $(projects) = 1 && $(named) = 1 && -f $state/first-project-ready ]]
echo "PASS a repeated run, also one interrupted before its marker, keeps exactly one project"
db -e "UPDATE nexus.project SET display_name='Renamed by the owner' WHERE project_key='$key'"
eval "$step"
[[ $(projects) = 1 && $(db -N -e 'SELECT display_name FROM nexus.project') = 'Renamed by the owner' ]]
echo "PASS a finished installation leaves the owner's later rename alone"
echo "RESULT PASS"