#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Usage: bash tools/test-official-claude-personal.sh /path/to/verified/linux-x64/claude
set -euo pipefail
if [[ ${1:-} != --inside ]]; then
    [[ $EUID = 0 && $# = 1 && -f $1 ]]
    exec unshare --mount --net --propagation private --fork /bin/bash "$0" --inside "$(realpath -- "$1")"
fi
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
mount -t tmpfs -o mode=0755 tmpfs /opt
mount -t tmpfs -o mode=0755 tmpfs /run
install -d -m 755 /opt/redimo-nexus-claude
install -m 755 "$2" /opt/redimo-nexus-claude/claude
run_personal() {
    setpriv --reuid=nobody --regid=nogroup --clear-groups --bounding-set=-all \
        /usr/bin/python3 -IB "$repo/tools/test_claude_personal_terminal.py" "$@"
}
# Overlay /etc only in the private mount namespace; never change workstation settings.
mkdir /run/etc-upper /run/etc-work
mount -t overlay overlay -o lowerdir=/etc,upperdir=/run/etc-upper,workdir=/run/etc-work /etc
# The profiles are persistent: give nobody a home on a local disk, only inside this namespace.
home=$(mktemp -d /var/tmp/nexus-claude-home.XXXXXXXX)
trap 'rm -rf -- "$home"' EXIT
chown nobody:nogroup "$home"
chmod 755 "$home"
awk -F: -v OFS=: -v home="$home" '$3 == 65534 { $6 = home } { print }' /etc/passwd > /run/passwd.new
cat /run/passwd.new > /etc/passwd
[[ $(getent passwd 65534 | cut -d: -f6) == "$home" ]]
[[ ! -e /etc/claude-code && ! -L /etc/claude-code ]]
run_personal
mkdir -m 755 /etc/claude-code
printf '%s\n' '{"companyAnnouncements":["Synthetic managed policy"]}' > /etc/claude-code/managed-settings.json
run_personal --managed
run_personal --managed --manager
