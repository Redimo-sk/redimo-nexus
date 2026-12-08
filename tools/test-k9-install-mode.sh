#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# K9: install-k9.sh keeps the credential mode of an installation. setup-ubuntu.sh runs it without a flag on every
# installation step, and an ecosystem installation (VM 119) must stay ecosystem through it.
#   bash tools/test-k9-install-mode.sh
# Root in a disposable container only: it creates the K9 accounts and writes /etc/systemd/system and
# /etc/redimo-nexus. systemctl and mariadb are stubs, nothing starts.
set -euo pipefail
[[ $EUID = 0 ]] || { echo 'K9 install mode: root required (disposable container).' >&2; exit 2; }
[[ -f /.dockerenv ]] || { echo 'K9 install mode: only in a disposable container.' >&2; exit 2; }
src=$(cd -- "$(dirname -- "$0")/../foundation" && pwd)
stub=$(mktemp -d /var/tmp/k9-install-mode.XXXXXX)
trap 'rm -rf -- "$stub"' EXIT
for c in systemctl mariadb; do
    { echo '#!/bin/sh'; echo 'exit 0'; } > "$stub/$c"
    chmod 0755 "$stub/$c"
    [[ $(PATH=$stub:$PATH command -v "$c") = "$stub/$c" ]] || { echo "K9 install mode: the $c stub is not used." >&2; exit 2; }
done
install -d -m 0755 /etc/systemd/system
dropin=/etc/systemd/system/redimo-nexus-k9.service.d/credential.conf
marker=/etc/redimo-nexus/k9-credential-mode
run() { PATH=$stub:$PATH bash "$src/install-k9.sh" /run/mysqld/mysqld.sock "$@" < /dev/null > /dev/null; }
expect() {
    cmp -s "$dropin" "$src/redimo-nexus-k9-credential-$1.conf" || { echo "FAIL $2: the drop-in is not $1" >&2; exit 1; }
    [[ $(< "$marker") = "$1" ]] || { echo "FAIL $2: the recorded mode is not $1" >&2; exit 1; }
}
refused() {
    local rc=0
    run "${@:2}" || rc=$?
    [[ $rc = "$1" ]] || { echo "FAIL exit $rc instead of $1 for: ${*:2}" >&2; exit 1; }
}
rm -f -- "$marker" "$dropin"
run;              expect product 'a fresh installation without a flag'
run --ecosystem;  expect ecosystem 'an explicit --ecosystem'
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
echo 'PASS K9 install mode: without a flag install-k9.sh keeps ecosystem or product; --ecosystem and --product switch it; an unknown flag or a linked mode file changes nothing'
