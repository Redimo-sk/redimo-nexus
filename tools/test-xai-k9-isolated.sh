#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Usage: bash tools/test-xai-k9-isolated.sh /path/to/bao-2.7.3
set -euo pipefail
[[ $EUID = 0 && $# = 1 ]] || { echo 'Requires disposable Linux QA root and an OpenBao 2.7.3 binary.' >&2; exit 2; }
binary=$(realpath "$1")
here=$(cd "$(dirname "$0")" && pwd)
# The mount commands are reachable only as the child of this successful unshare.
exec unshare --mount --pid --net --fork --mount-proc --propagation private \
    bash -se -- "$here" "$binary" <<'ISOLATED'
set -euo pipefail
here=$1; binary=$2
[[ $(ip -o link show | wc -l) = 1 ]] && ip link show lo >/dev/null || exit 2
ip link set lo up
mount -t tmpfs -o size=320m,mode=1777 tmpfs /tmp
mount -t tmpfs -o size=64m,mode=0755 tmpfs /run
mount -t tmpfs -o size=128m,mode=0755 tmpfs /var/lib
printf 'xai-k9-qa\n' > /run/.xai-k9-disposable
# Use only our fixture's worker identity; never reuse an existing principal.
for id in nxv-grok 61106; do
    if getent passwd "$id" >/dev/null || getent group "$id" >/dev/null; then
        echo 'Use a fresh QA image without the xAI fixture identity.' >&2; exit 2
    fi
done
cp /etc/passwd /run/xai-qa-passwd
printf 'nxv-grok:x:61106:61106:xAI QA worker:/nonexistent:/usr/sbin/nologin\n' >> /run/xai-qa-passwd
mount --bind /run/xai-qa-passwd /etc/passwd
[[ -x $binary ]]
exec bash "$here/test-xai-account-lifecycle.sh" --real-k9 "$binary"
ISOLATED
