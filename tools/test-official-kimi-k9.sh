#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Run only on a disposable Ubuntu 24.04 QA machine. Both public binaries are supplied offline.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [[ ${1:-} != --inside ]]; then
    [[ $# = 2 && $EUID = 0 ]]
    exec unshare --mount --pid --fork --mount-proc --net --propagation private /bin/bash "$0" --inside "$(realpath "$1")" "$(realpath "$2")"
fi
[[ $# = 3 && $EUID = 0 ]]
[[ $(sha256sum <"$3" | cut -d' ' -f1) = 3bc86bbae4adaa1c79bb84670a09d4add3a4a4533d8f7eae95e23127a64a6ff8 ]]
mount -t tmpfs -o mode=0755 tmpfs /run
mkdir -p /run/test-kimi/{etc,work,state}
mount -t overlay overlay -o lowerdir=/etc,upperdir=/run/test-kimi/etc,workdir=/run/test-kimi/work /etc
# Copy the test inputs before masking /tmp and /opt. No account data is an input.
mkdir /run/test-kimi/tree
cp -a "$here/../foundation" "$here" /run/test-kimi/tree/
cp "$2" /run/test-kimi/kimi
install -m 0700 "$3" /run/test-kimi/bao
mount -t tmpfs -o mode=1777 tmpfs /tmp
mount -t tmpfs -o mode=0755 tmpfs /opt
mount -t tmpfs -o mode=0755 tmpfs /var/lib
mkdir -p /var/lib/redimo-nexus-vault /etc/redimo-nexus
ip link set lo up
[[ $(ls /sys/class/net) = lo ]] || [[ $(ip -o link | wc -l) = 1 ]]
printf '127.0.0.1 localhost auth.kimi.ai api.kimi.ai api.moonshot.ai\n' >/etc/hosts.new
mount --bind /etc/hosts.new /etc/hosts
for item in nexus-k9:61101 nexus-owners:61102 nxv-kimi:61106 nexus-k9-workers:61105; do
    n=${item%:*}; i=${item##*:}; ! getent group "$n" >/dev/null && ! getent group "$i" >/dev/null || exit 2
    printf '%s:x:%s:%s\n' "$n" "$i" '' >>/etc/group
done
for item in nexus-k9:61101 nexus-console:61102 nxv-kimi:61106; do
    n=${item%:*}; i=${item##*:}; ! getent passwd "$n" >/dev/null && ! getent passwd "$i" >/dev/null || exit 2
    printf '%s:x:%s:%s:QA:/nonexistent:/usr/sbin/nologin\n' "$n" "$i" "$i" >>/etc/passwd
done
bash /run/test-kimi/tree/foundation/install-kimi.sh --artifact /run/test-kimi/kimi
# Use the exact metadata operation from the product installer.
sed -n '/^if \[\[ -f k9-adapter-kimi_vault_api/,/^fi$/p' /run/test-kimi/tree/foundation/install-k9.sh > /run/test-kimi/device-step
(cd /run/test-kimi/tree/foundation && config=/etc/redimo-nexus bash -eu /run/test-kimi/device-step)
ulimit -c 0
env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 HOME=/root NEXUS_K9_QA=1 NEXUS_QA_SWITCH_SHARED=1 \
    /usr/bin/python3 -IB /run/test-kimi/tree/tools/test_kimi_acp.py /run/test-kimi/bao
