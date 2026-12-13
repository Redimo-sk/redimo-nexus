#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# K9 model change measurement (contract K3 v4 point 10, row 2000930): bash tools/test-k9-model-change.sh /usr/local/bin/bao
#
# Run it only as root in a disposable container without network (mariadb-server, mariadb-client, python3-pymysql,
# acl, iproute2, procps installed; MariaDB not running). It enters private mount, PID and network namespaces,
# mounts tmpfs on /run, /var/lib/redimo-nexus-vault and /etc/redimo-nexus, adds the K9 service accounts only inside
# them (bind mounts over /etc/passwd, group, shadow and gshadow) and runs tools/k9-model-change-qa.py. Nothing
# outside the namespaces changes (nexus-console gets the primary group nexus-owners, as setup-ubuntu.sh makes it); when the run ends, every process of it ends with the PID namespace.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

if [ "${1:-}" != "--inside" ]; then
    bao=${1:?usage: test-k9-model-change.sh <OpenBao 2.7.3 binary>}
    if [ "$(id -u)" != 0 ]; then echo 'K9 model change: root in a disposable container required' >&2; exit 2; fi
    if [ ! -x "$bao" ]; then echo "K9 model change: not executable: $bao" >&2; exit 2; fi
    version=$("$bao" version)
    case "$version" in
        *'OpenBao v2.7.3'*) ;;
        *) echo "K9 model change: OpenBao v2.7.3 required, found: $version" >&2; exit 2 ;;
    esac
    exec unshare --mount --pid --net --fork --mount-proc --propagation private bash "$here/test-k9-model-change.sh" --inside "$bao"
fi

bao=$2
ip link set lo up
ulimit -c 0
mount -t tmpfs -o mode=0755 tmpfs /run
install -d -m 1777 /run/lock
mkdir -p /var/lib/redimo-nexus-vault /etc/redimo-nexus
mount -t tmpfs -o mode=0700 tmpfs /var/lib/redimo-nexus-vault
mount -t tmpfs -o mode=0755 tmpfs /etc/redimo-nexus

for id in 61101 61102 61103 61104 61105; do
    if getent passwd "$id" >/dev/null || getent group "$id" >/dev/null; then
        echo "K9 model change: id $id is taken" >&2; exit 2
    fi
done
for name in nexus-k9 nexus-console nexus-owners nxv-deepseek nxv-groq nexus-k9-workers; do
    if getent passwd "$name" >/dev/null || getent group "$name" >/dev/null; then
        echo "K9 model change: name $name is taken" >&2; exit 2
    fi
done
accounts=$(mktemp -d)
for file in passwd group shadow gshadow; do cp -p "/etc/$file" "$accounts/$file"; done
add() { echo "$2" >> "$accounts/$1"; }
add group 'nexus-k9:x:61101:'
add group 'nexus-owners:x:61102:'
add group 'nxv-deepseek:x:61103:'
add group 'nxv-groq:x:61104:'
add group 'nexus-k9-workers:x:61105:nexus-k9,nxv-deepseek,nxv-groq'
for name in nexus-k9 nexus-owners nxv-deepseek nxv-groq; do add gshadow "$name:!::"; done
add gshadow 'nexus-k9-workers:!::nexus-k9,nxv-deepseek,nxv-groq'
add passwd 'nexus-k9:x:61101:61101:K9 broker:/nonexistent:/usr/sbin/nologin'
add passwd 'nexus-console:x:61102:61102:Nexus console:/nonexistent:/usr/sbin/nologin'
add passwd 'nxv-deepseek:x:61103:61103:K9 worker deepseek:/nonexistent:/usr/sbin/nologin'
add passwd 'nxv-groq:x:61104:61104:K9 worker groq:/nonexistent:/usr/sbin/nologin'
for name in nexus-k9 nexus-console nxv-deepseek nxv-groq; do add shadow "$name:!:20000:0:99999:7:::"; done
for file in passwd group shadow gshadow; do
    chmod --reference="/etc/$file" "$accounts/$file"
    chown --reference="/etc/$file" "$accounts/$file"
    mount --bind "$accounts/$file" "/etc/$file"
done

set +e
env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 HOME=/root NEXUS_K9_QA=1 NEXUS_QA_SWITCH_SHARED=1 python3 -IB "$here/k9-model-change-qa.py" "$bao"
rc=$?
set -e
echo "K9 model change: exit $rc"
exit "$rc"
