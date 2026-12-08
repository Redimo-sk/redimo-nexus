#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ ${1:-} != --inside ]]; then
    [[ $# = 1 && -f $1 && $EUID = 0 ]]
    exec unshare --mount --net --propagation private /bin/bash "$0" --inside "$(realpath -- "$1")"
fi
[[ $# = 2 && $EUID = 0 ]]
mount -t tmpfs -o mode=0755 tmpfs /opt
ip link set lo up
[[ $(ip -o link show | awk -F': ' '{print $2}') = lo ]]
sysctl -qw net.ipv4.ip_unprivileged_port_start=0
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
printf '127.0.0.1 localhost auth.kimi.ai api.kimi.ai api.moonshot.ai\n' >"$tmp/hosts"
chmod 0644 "$tmp/hosts"
mount --bind "$tmp/hosts" /etc/hosts
if ! getent group nexus-owners >/dev/null; then
    cp /etc/group "$tmp/group"; printf '\nnexus-owners:x:61199:\n' >>"$tmp/group"
    chmod 0644 "$tmp/group";mount --bind "$tmp/group" /etc/group
fi
bash "$here/../foundation/install-kimi.sh" --artifact "$2"
before=$(sha256sum /opt/redimo-nexus-kimi/device_id)
bash "$here/../foundation/install-kimi.sh" --artifact "$2"
[[ $(sha256sum /opt/redimo-nexus-kimi/device_id) = "$before" ]]
setpriv --reuid=nobody --regid=nexus-owners --clear-groups --bounding-set=-all \
    python3 -I -B "$here/test_kimi_native.py"
setpriv --reuid=nobody --regid=nexus-owners --clear-groups --bounding-set=-all \
    python3 -I -B "$here/test_kimi_acp.py"
printf x >>/opt/redimo-nexus-kimi/kimi
if bash "$here/../foundation/install-kimi.sh" --artifact "$2"; then exit 1;fi
echo 'Verified native Kimi Code installation, stable device ID and corruption rejection.'
