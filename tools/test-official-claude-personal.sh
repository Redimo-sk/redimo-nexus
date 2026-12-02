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
install -d -m 700 -o nobody -g nogroup /run/user/65534
setpriv --reuid=nobody --regid=nogroup --clear-groups --bounding-set=-all \
    /usr/bin/python3 -IB "$repo/tools/test_claude_personal_terminal.py"
