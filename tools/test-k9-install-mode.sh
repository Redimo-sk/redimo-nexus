#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# K9: install-k9.sh keeps the credential mode of an installation and installs the units only as released.
# setup-ubuntu.sh runs it without a flag on every installation step, and an ecosystem installation (VM 119) must stay
# ecosystem through it. The worker template is released without "@" (release file names allow none) and installed
# with it; --remove takes every K9 unit away again for a return to a release without K9. --units, the upgrade step
# before nexus_upgrade.py apply (the role nexus_k9 exists only after unit 0066), installs and verifies the units only.
#   bash tools/test-k9-install-mode.sh
# Root in a disposable container only: it creates the K9 accounts and writes /etc/systemd/system and
# /etc/redimo-nexus. systemctl, systemd-analyze and mariadb are stubs that record their calls, nothing starts.
# install-k9.sh runs from a copy of foundation/ with its own SHA256SUMS, as in a release directory.
set -euo pipefail
[[ $EUID = 0 ]] || { echo 'K9 install mode: root required (disposable container).' >&2; exit 2; }
[[ -f /.dockerenv ]] || { echo 'K9 install mode: only in a disposable container.' >&2; exit 2; }
foundation=$(cd -- "$(dirname -- "$0")/../foundation" && pwd)
work=$(mktemp -d /var/tmp/k9-install-mode.XXXXXX)
trap 'rm -rf -- "$work"' EXIT
stub=$work/stub
src=$work/release
export K9_TEST_CALLS=$work/calls K9_TEST_VERIFY_RC=$work/verify-rc
mkdir -p "$stub" "$src"
find "$foundation" -maxdepth 1 -type f -exec cp -p -t "$src" -- {} +
sums() { (cd "$src" && find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%P\n' | LC_ALL=C sort \
          | xargs -d '\n' sha256sum -- > SHA256SUMS); }
sums
{ echo '#!/bin/sh'; echo 'echo "systemctl $*" >> "$K9_TEST_CALLS"'; echo 'exit 0'; } > "$stub/systemctl"
{ echo '#!/bin/sh'; echo 'echo "systemd-analyze $*" >> "$K9_TEST_CALLS"'
  echo 'exit "$(cat "$K9_TEST_VERIFY_RC" 2>/dev/null || echo 0)"'; } > "$stub/systemd-analyze"
{ echo '#!/bin/sh'; echo 'echo "mariadb $*" >> "$K9_TEST_CALLS"'; echo 'exit 0'; } > "$stub/mariadb"
for c in systemctl systemd-analyze mariadb; do
    chmod 0755 "$stub/$c"
    [[ $(PATH=$stub:$PATH command -v "$c") = "$stub/$c" ]] || { echo "K9 install mode: the $c stub is not used." >&2; exit 2; }
done
fail() { echo "FAIL $*" >&2; exit 1; }
units=/etc/systemd/system
install -d -m 0755 "$units"
dropin=$units/redimo-nexus-k9.service.d/credential.conf
marker=/etc/redimo-nexus/k9-credential-mode
plain=(redimo-nexus-k9.service redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket
       redimo-nexus-k9-lease-files.socket redimo-nexus-k9-lease-files.service)
run() { PATH=$stub:$PATH bash "$src/install-k9.sh" /run/mysqld/mysqld.sock "$@" < /dev/null > /dev/null; }
expect() {
    cmp -s "$dropin" "$src/redimo-nexus-k9-credential-$1.conf" || fail "$2: the drop-in is not $1"
    [[ $(< "$marker") = "$1" ]] || fail "$2: the recorded mode is not $1"
}
refused() {
    local rc=0
    run "${@:2}" || rc=$?
    [[ $rc = "$1" ]] || fail "exit $rc instead of $1 for: ${*:2}"
}
installed() {
    local name
    for name in "${plain[@]}"; do cmp -s "$src/$name" "$units/$name" || fail "$1: $name is not installed as released"; done
    cmp -s "$src/redimo-nexus-k9-worker.service" "$units/redimo-nexus-k9-worker@.service" \
        || fail "$1: the worker service template is not installed as redimo-nexus-k9-worker@.service"
    cmp -s "$src/redimo-nexus-k9-worker.socket" "$units/redimo-nexus-k9-worker@.socket" \
        || fail "$1: the worker socket template is not installed as redimo-nexus-k9-worker@.socket"
    [[ ! -e $units/redimo-nexus-k9-worker.service && ! -e $units/redimo-nexus-k9-worker.socket ]] \
        || fail "$1: a template is installed under its release name"
}

# Release names: what build_foundation.py, nexus_upgrade.py and the other release parsers accept.
for file in "$foundation"/install-k9.sh "$foundation"/k9* "$foundation"/redimo-nexus-k9*; do
    [[ $(basename -- "$file") =~ ^[a-zA-Z0-9_-][a-zA-Z0-9._-]*$ ]] || fail "release name $(basename -- "$file")"
done

rm -f -- "$marker" "$dropin"
run;              expect product 'a fresh installation without a flag'
installed 'a fresh installation'
: > "$K9_TEST_CALLS"
run --ecosystem;  expect ecosystem 'an explicit --ecosystem'
grep -qxF "systemd-analyze verify --man=no -- ${plain[*]/#/$units/} redimo-nexus-k9-worker@k9.socket redimo-nexus-k9-worker@k9.service" "$K9_TEST_CALLS" \
    || grep -q '^systemd-analyze verify --man=no -- .*redimo-nexus-k9-worker@[a-z0-9_-]*\.socket' "$K9_TEST_CALLS" \
    || fail 'systemd-analyze verify did not check the installed units and a worker instance'
[[ $(grep -n -m1 '^systemd-analyze verify' "$K9_TEST_CALLS" | cut -d: -f1) -lt $(grep -n -m1 '^systemctl daemon-reload' "$K9_TEST_CALLS" | cut -d: -f1) ]] \
    || fail 'daemon-reload ran before systemd-analyze verify'
run;              expect ecosystem 'a setup run after --ecosystem'
run;              expect ecosystem 'a second setup run'
run --product;    expect product 'an explicit --product'
run;              expect product 'a setup run after --product'
refused 2 --bogus
expect product 'an unknown flag'
run --ecosystem;  expect ecosystem 'back to ecosystem'
mv -f -T -- "$marker" "$marker.real"
ln -s -- "$marker.real" "$marker"
refused 1
refused 1 --product
rm -f -- "$marker"
mv -f -T -- "$marker.real" "$marker"
expect ecosystem 'a linked mode file'
installed 'the mode runs'

# Nothing unverified is installed, nothing is written through a link or beside the fixed names.
cp -p -- "$src/redimo-nexus-k9-worker.service" "$work/worker.keep"
echo '# not released' >> "$src/redimo-nexus-k9-worker.service"
refused 1
cmp -s "$work/worker.keep" "$units/redimo-nexus-k9-worker@.service" || fail 'a unit that differs from SHA256SUMS was installed'
cp -p -- "$work/worker.keep" "$src/redimo-nexus-k9-worker.service"
cp -p -- "$src/SHA256SUMS" "$work/sums.keep"
grep -v '  redimo-nexus-k9-readers.socket$' "$work/sums.keep" > "$src/SHA256SUMS"
refused 1
cp -p -- "$work/sums.keep" "$src/SHA256SUMS"
: > "$units/redimo-nexus-k9-worker.socket"
refused 1
rm -f -- "$units/redimo-nexus-k9-worker.socket"
mv -f -T -- "$units/redimo-nexus-k9-worker@.socket" "$work/socket.keep"
ln -s -- "$work/socket.keep" "$units/redimo-nexus-k9-worker@.socket"
refused 1
rm -f -- "$units/redimo-nexus-k9-worker@.socket"
mv -f -T -- "$work/socket.keep" "$units/redimo-nexus-k9-worker@.socket"
installed 'the refused runs'

# A unit systemd-analyze verify refuses: the previous units come back and nothing is reloaded.
echo '# a later release' >> "$src/redimo-nexus-k9-worker.service"
sums
echo 1 > "$K9_TEST_VERIFY_RC"
: > "$K9_TEST_CALLS"
refused 1
cmp -s "$work/worker.keep" "$units/redimo-nexus-k9-worker@.service" || fail 'a refused unit stayed installed'
! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail 'daemon-reload after a refused verify'
echo 0 > "$K9_TEST_VERIFY_RC"
run;              expect ecosystem 'the later release'
installed 'the later release'

# The return: --remove takes the units and the drop-in away, keeps the accounts and the mode.
: > "$K9_TEST_CALLS"
run --remove
for name in "${plain[@]}" redimo-nexus-k9-worker@.service redimo-nexus-k9-worker@.socket; do
    [[ ! -e $units/$name ]] || fail "--remove left $name"
done
[[ ! -e $dropin && ! -e ${dropin%/*} ]] || fail '--remove left the credential drop-in'
[[ $(< "$marker") = ecosystem ]] && getent passwd nexus-k9 > /dev/null || fail '--remove changed the mode or the accounts'
grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail '--remove did not reload'
run;              expect ecosystem 'an installation after the return'
installed 'an installation after the return'

# --units, the upgrade step before nexus_upgrade.py apply (the role nexus_k9 exists only after unit 0066): the units
# as released, verified, then reloaded; no mode file, no drop-in, no adapters, no MariaDB call, nothing enabled.
run --remove
rm -rf -- "$marker" "${marker%/*}/k9-adapters"
: > "$K9_TEST_CALLS"
run --units
installed '--units'
[[ ! -e $marker ]] || fail '--units wrote the mode file'
[[ ! -e $dropin && ! -e ${dropin%/*} ]] || fail '--units installed the credential drop-in'
[[ ! -e ${marker%/*}/k9-adapters ]] || fail '--units installed the adapters'
! grep -q '^mariadb' "$K9_TEST_CALLS" || fail '--units called mariadb'
! grep -qE '^systemctl (enable|start|restart|reload-or-restart)' "$K9_TEST_CALLS" || fail '--units enabled or started a unit'
grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail '--units did not reload'
[[ $(grep -n -m1 '^systemd-analyze verify' "$K9_TEST_CALLS" | cut -d: -f1) -lt $(grep -n -m1 '^systemctl daemon-reload' "$K9_TEST_CALLS" | cut -d: -f1) ]] \
    || fail '--units reloaded before systemd-analyze verify'
cp -p -- "$units/redimo-nexus-k9-worker@.service" "$work/units.keep"
cp -p -- "$src/redimo-nexus-k9-worker.service" "$work/release.keep"
echo '# a release verify refuses' >> "$src/redimo-nexus-k9-worker.service"
sums
echo 1 > "$K9_TEST_VERIFY_RC"
: > "$K9_TEST_CALLS"
refused 1 --units
cmp -s "$work/units.keep" "$units/redimo-nexus-k9-worker@.service" || fail '--units left a refused unit installed'
! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail '--units reloaded after a refused verify'
echo 0 > "$K9_TEST_VERIFY_RC"
cp -p -- "$work/release.keep" "$src/redimo-nexus-k9-worker.service"
sums
installed 'a refused --units'
# After apply: a run without --units completes the installation (mode, drop-in, adapters, MariaDB login, enable).
: > "$K9_TEST_CALLS"
run --ecosystem;  expect ecosystem 'the run after apply'
installed 'the run after apply'
[[ -d ${marker%/*}/k9-adapters ]] || fail 'the run after apply did not create the adapter directory'
grep -q '^mariadb ' "$K9_TEST_CALLS" || fail 'the run after apply did not create the MariaDB login'
grep -q '^systemctl enable --now redimo-nexus-k9-lease-files.socket' "$K9_TEST_CALLS" || fail 'the run after apply enabled nothing'
# The next upgrade: --units keeps the mode and the drop-in of a complete installation.
: > "$K9_TEST_CALLS"
run --units;      expect ecosystem '--units on a complete installation'
! grep -qE '^(mariadb|systemctl (enable|start|restart))' "$K9_TEST_CALLS" || fail '--units on a complete installation enabled, started or called mariadb'
echo 'PASS K9 install mode: without a flag install-k9.sh keeps ecosystem or product; --ecosystem and --product switch it; an unknown flag or a linked mode file changes nothing; the worker template is released without @ and installed as redimo-nexus-k9-worker@.service and .socket only when every unit matches SHA256SUMS, no target is a link and no release name is installed; a unit systemd-analyze verify refuses brings the previous units back without a reload; --remove takes every K9 unit away and keeps the accounts and the mode; --units (the upgrade step before nexus_upgrade.py apply) installs and verifies the units, reloads after the verification, writes no mode file, drop-in or adapter, calls no mariadb and enables nothing, brings the previous units back when the verification refuses, keeps the mode and the drop-in of a complete installation, and a later run completes the installation'
