#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Isolated Debian/Ubuntu QA, as root with the dependencies of test-k9-integration.sh.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [[ ${1:-} != --inside ]]; then
    [[ $# == 1 && $EUID == 0 ]]
    bao=$(realpath "$1")
    [[ $(sha256sum "$bao" | cut -d' ' -f1) == 3bc86bbae4adaa1c79bb84670a09d4add3a4a4533d8f7eae95e23127a64a6ff8 ]]
    exec unshare --mount --pid --fork --mount-proc --net --propagation private bash "$0" --inside "$bao" "$(readlink /proc/self/ns/mnt)" "$(readlink /proc/self/ns/net)"
fi
[[ $$ == 1 && $(readlink /proc/self/ns/mnt) != "$3" && $(readlink /proc/self/ns/net) != "$4" ]]
[[ $(ip -o link show | cut -d: -f2 | xargs) == lo && -z $(ip route show) ]]
ip link set lo up
ulimit -c 0
mount -t tmpfs -o mode=0755 tmpfs /run
mkdir -m 1777 /run/lock
# Stage the binary and source before hiding /tmp (the caller may keep its checkout there).
mkdir /run/source
cp -a "$here/../foundation" "$here/../tools" "$here/../db" /run/source/
cp "$2" /run/bao
mount -t tmpfs -o mode=1777 tmpfs /tmp
for base in /etc /var/lib; do
    d=/run/overlay${base//\//-}
    mkdir -p "$d"/{upper,work}
    mount -t overlay overlay -o "lowerdir=$base,upperdir=$d/upper,workdir=$d/work" "$base"
done
install -d -m 0755 /etc/redimo-nexus
install -d -m 0700 /var/lib/redimo-nexus-vault
mount -t tmpfs -o mode=0755 tmpfs /etc/redimo-nexus
mount -t tmpfs -o mode=0700 tmpfs /var/lib/redimo-nexus-vault
for name in nexus-k9 nexus-console nxv-deepseek nexus-k9-workers nexus-owners; do
    ! getent passwd "$name" >/dev/null || exit 2
    ! getent group "$name" >/dev/null || exit 2
done
for id in 61101 61102 61105 61106; do
    ! getent passwd "$id" >/dev/null || exit 2
    ! getent group "$id" >/dev/null || exit 2
done
printf '%s\n' 'nexus-k9:x:61101:' 'nexus-owners:x:61102:' 'nxv-deepseek:x:61106:' 'nexus-k9-workers:x:61105:nexus-k9,nxv-deepseek' >>/etc/group
printf '%s\n' 'nexus-k9:x:61101:61101::/nonexistent:/usr/sbin/nologin' 'nexus-console:x:61102:61102::/nonexistent:/usr/sbin/nologin' 'nxv-deepseek:x:61106:61106::/nonexistent:/usr/sbin/nologin' >>/etc/passwd
umask 077
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=api.deepseek.com' -addext 'subjectAltName=DNS:api.deepseek.com' -keyout /run/mock.key -out /run/mock.pem >/dev/null 2>&1
printf '127.0.0.1 localhost api.deepseek.com\n' >/run/qa-hosts
mount --bind /run/qa-hosts /etc/hosts
mount --bind /run/mock.pem /etc/ssl/certs/ca-certificates.crt
chmod 644 /run/mock.pem /run/qa-hosts
umask 022
exec env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 HOME=/root NEXUS_K9_QA=1 NEXUS_QA_SWITCH_SHARED=1 python3 -IB /run/source/tools/test_deepseek_k9.py /run/bao
