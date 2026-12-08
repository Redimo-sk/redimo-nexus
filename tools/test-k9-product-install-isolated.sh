#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run the existing installer test with fresh account files and no service manager or DB.
set -euo pipefail
[[ $EUID = 0 ]] || exit 2
if [[ ${1:-} != --inside ]]; then
    export QA_HOST_MNT=$(readlink /proc/self/ns/mnt) QA_HOST_NET=$(readlink /proc/self/ns/net) QA_HOST_PID=$(readlink /proc/self/ns/pid)
    exec unshare --mount --pid --net --fork --mount-proc --propagation private bash "$0" --inside
fi
[[ -n ${QA_HOST_MNT-} && -n ${QA_HOST_NET-} && -n ${QA_HOST_PID-} ]] &&
    [[ $(readlink /proc/self/ns/mnt) != "$QA_HOST_MNT" && $(readlink /proc/self/ns/net) != "$QA_HOST_NET" && $(readlink /proc/self/ns/pid) != "$QA_HOST_PID" ]] || exit 2
root=$(cd "$(dirname "$0")/.." && pwd)
mount -t tmpfs -o size=256m,mode=1700 tmpfs /tmp
R=/tmp/fresh-k9-root
mkdir -p "$R"
mount -t tmpfs -o size=256m,mode=0755 tmpfs "$R"
mkdir -p "$R"/{usr,proc,dev,etc/systemd/system,etc/default,sys,run,var/tmp,var/log,qa/tools,root,tmp}
mount --bind /usr "$R/usr"
mount -o remount,bind,ro "$R/usr"
mount --bind /proc "$R/proc"
for f in null zero urandom; do touch "$R/dev/$f"; mount --bind "/dev/$f" "$R/dev/$f"; done
ln -s /proc/self/fd "$R/dev/fd"
for l in bin sbin lib lib64; do [[ -e /$l ]] && ln -s "usr/$l" "$R/$l"; done
printf 'root:x:0:0:root:/root:/bin/bash\n' > "$R/etc/passwd"
printf 'root:x:0:\nshadow:x:42:\n' > "$R/etc/group"
printf 'root:!:19000:0:99999:7:::\n' > "$R/etc/shadow"
printf 'root:!::\nshadow:!::\n' > "$R/etc/gshadow"
chmod 0600 "$R/etc/shadow" "$R/etc/gshadow"
printf 'passwd: files\ngroup: files\nshadow: files\n' > "$R/etc/nsswitch.conf"
mkdir -p "$R/etc/alternatives"
ln -s "$(readlink -f /usr/bin/awk)" "$R/etc/alternatives/awk"
cp /etc/login.defs "$R/etc/"
if [[ -f /etc/default/useradd ]]; then cp /etc/default/useradd "$R/etc/default/"; fi
cp -R "$root/foundation" "$R/qa/"
cp "$root/tools/test-k9-install-mode.sh" "$R/qa/tools/"
install -m 0400 /dev/null "$R/run/k9-disposable-chroot"
chmod 1777 "$R/tmp" "$R/var/tmp"
exec chroot "$R" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C HOME=/root bash /qa/tools/test-k9-install-mode.sh
