#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Local, non-VM test; root required solely to isolate mounts/network/PIDs and test real POSIX UIDs.
set -euo pipefail
src=$(cd -- "$(dirname "$0")/../foundation" && pwd)
bao=$(realpath "${1:?pass the verified official bao binary}")
acl=$(realpath "${2:-/usr/bin/setfacl}")
extra=${3-}
[[ $extra = "" || $extra = --k9-product ]] || exit 2
if [[ ${4-} != --isolated ]]; then
    export QA_HOST_MNT=$(readlink /proc/self/ns/mnt) QA_HOST_NET=$(readlink /proc/self/ns/net) QA_HOST_PID=$(readlink /proc/self/ns/pid)
    if [[ $extra = --k9-product ]]; then
        # --with-key=auto requires a persistent filesystem on a system without TPM. This new private
        # directory gets only the disposable fixture's generated host key and is removed on exit.
        K9_QA_HOST_KEY_DIR=$(mktemp -d /var/tmp/qa-k9-test-host.XXXXXXXX)
        export K9_QA_HOST_KEY_DIR
        trap 'rm -f -- "$K9_QA_HOST_KEY_DIR/credential.secret"; rmdir -- "$K9_QA_HOST_KEY_DIR"' EXIT
        unshare --mount --net --pid --fork --mount-proc --kill-child bash "$0" "$bao" "$acl" "$extra" --isolated
        exit
    fi
    exec unshare --mount --net --pid --fork --mount-proc --kill-child bash "$0" "$bao" "$acl" "$extra" --isolated
fi
[[ -n ${QA_HOST_MNT-} && -n ${QA_HOST_NET-} && -n ${QA_HOST_PID-} ]] &&
    [[ $(readlink /proc/self/ns/mnt) != "$QA_HOST_MNT" && $(readlink /proc/self/ns/net) != "$QA_HOST_NET" && $(readlink /proc/self/ns/pid) != "$QA_HOST_PID" ]] || exit 2
mount --make-rprivate /
ip link set lo up
mount -t tmpfs -o mode=1777 tmpfs /tmp
mount -t tmpfs -o mode=0755 tmpfs /run
mkdir -m 0755 /tmp/src
cp "$src"/{redimo-nexus-vault.hcl,vault-admin.py,vault-owner.py,local_vault.py,vault_health.py,vault_tls.py,lan_tls.py,lan_vpn_peer.py} /tmp/src/
cp "$(dirname "$0")"/test_local_vault.py /tmp/test.py
install -m 0755 "$bao" /tmp/bao
install -m 0755 "$acl" /tmp/setfacl
printf '%s  /tmp/bao\n' 3bc86bbae4adaa1c79bb84670a09d4add3a4a4533d8f7eae95e23127a64a6ff8 | sha256sum --strict -c -
printf '%s\n' 'nexus-console:x:987:65534::/nonexistent:/usr/sbin/nologin' 'root:x:0:0:root:/tmp:/bin/bash' 'nxv-alfa:x:60971:65534::/nonexistent:/usr/sbin/nologin' 'nxv-beta:x:60972:65534::/nonexistent:/usr/sbin/nologin' > /tmp/passwd
if [[ $extra = --k9-product ]]; then
    cp "$src"/{k9-product.py,k9-admin.py,k9_protocol.py,k9_vault.py,k9-methods.json,provider-access.json} /tmp/src/
    cp "$(dirname "$0")"/k9_product_vault_qa.py /tmp/src/
    printf '%s\n' 'nexus-k9:x:60973:65534::/nonexistent:/usr/sbin/nologin' >> /tmp/passwd
    [[ ${K9_QA_HOST_KEY_DIR-} = /var/tmp/qa-k9-test-host.* && $(stat -c %u:%a "$K9_QA_HOST_KEY_DIR") = 0:700 && ! -e $K9_QA_HOST_KEY_DIR/credential.secret ]] || exit 2
    mount --bind "$K9_QA_HOST_KEY_DIR" /var/lib/systemd
    echo isolated > /run/k9-product-disposable
fi
mount --bind /tmp/passwd /etc/passwd
for path in /mnt /root /home; do mount -t tmpfs -o mode=0700 tmpfs "$path"; done
cd /tmp
ulimit -c 0
exec env -i PATH=/usr/bin:/bin LANG=C.UTF-8 HOME=/tmp /usr/bin/python3 -IB /tmp/test.py /tmp/src /tmp/bao /tmp/setfacl
