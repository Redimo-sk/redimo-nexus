#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ ${1:-} != --inside ]]; then
    [[ $# = 1 && -f $1 && $EUID = 0 ]]
    exec unshare --mount --net --propagation private /bin/bash "$0" --inside "$(realpath -- "$1")"
fi
[[ $# = 2 && $EUID = 0 ]]
mount -t tmpfs -o mode=0755 tmpfs /opt
ip link set lo up
[[ $(ip -o link show | awk -F': ' '{print $2}') = lo ]]
bash "$test_dir/../foundation/install-qwen.sh" --artifact "$2"
setpriv --reuid=nobody --regid=nogroup --clear-groups --bounding-set=-all \
    python3 -I -B "$test_dir/test_qwen_native.py"
# Redirect the pinned vendor hostnames only inside this private mount + network namespace.
hosts=$(mktemp /dev/shm/qwen-test-hosts-XXXXXXXX)
trap 'rm -f -- "$hosts"' EXIT
printf '127.0.0.1 localhost auth.qwen.ai api.qwen.ai\n' >"$hosts"
chmod 0644 "$hosts"
mount --bind "$hosts" /etc/hosts
sysctl -qw net.ipv4.ip_unprivileged_port_start=0
setpriv --reuid=nobody --regid=nogroup --clear-groups --bounding-set=-all \
    python3 -I -B "$test_dir/test_qwen_subscription.py"
# Root-owned file corruption and unexpected entries must invalidate availability.
root=/opt/redimo-nexus-qwen/0.29.2
printf 'modified\n' >> "$root/LICENSE"
! bash "$test_dir/../foundation/install-qwen.sh" --artifact "$2"
python3 -I -B - "$test_dir/../foundation" <<'PY'
import sys
sys.path.insert(0,sys.argv[1])
import qwen_native
assert not qwen_native.available()
PY
echo 'Verified release integrity, tamper rejection and offline Qwen Code scenarios.'
