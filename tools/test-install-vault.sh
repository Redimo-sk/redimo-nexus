#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Mount a clean temporary installer target, exercise the real pinned artifacts and sealed daemon.
set -euo pipefail
foundation=$(cd -- "$(dirname "$0")/../foundation" && pwd)
cache=$(realpath "${1:?pass artifact directory in installer format}")
if [[ ${2-} != --isolated ]]; then
    exec unshare --mount --net --pid --fork --mount-proc --kill-child bash "$0" "$cache" --isolated
fi
mount --make-rprivate /
ip link set lo up
mount -t tmpfs -o mode=1777 tmpfs /tmp
mkdir /tmp/{src,cache,commands}
cp "$foundation"/{install-vault.sh,redimo-nexus-vault.hcl,redimo-nexus-vault.service,redimo-nexus-vault-health.socket,redimo-nexus-vault-health.service} /tmp/src/
cp "$cache"/{openbao_2.7.3_linux_amd64.tar.gz,openbao_2.7.3_linux_amd64.tar.gz.gpgsig,openbao-gpg-pub-20240618.asc} /tmp/cache/
for dir in /opt /var/lib /etc/systemd/system /etc/sudoers.d /run /root /home /mnt; do mount -t tmpfs -o mode=0755 tmpfs "$dir"; done
mkdir -p /run/lock /var/lib/redimo-nexus-setup
printf '%s\n' nobody >/var/lib/redimo-nexus-setup/owner
# The Ubuntu ACL package is checked by the setup. It is not used by an unopened vault.
ln -s /bin/false /tmp/commands/setfacl
cat > /tmp/commands/systemctl <<'SH'
#!/bin/sh
set -eu
case "$1" in
 daemon-reload) test -f /etc/systemd/system/redimo-nexus-vault.service ;;
 enable) test "$2" = --now
   if [ "$3" = redimo-nexus-vault-health.socket ]; then test -f /etc/systemd/system/redimo-nexus-vault-health.socket; exit; fi
   test "$3" = redimo-nexus-vault.service
   if [ ! -S /run/redimo-nexus-vault/bao.sock ]; then
    mkdir -p /run/redimo-nexus-vault /var/lib/redimo-nexus-vault
    /opt/redimo-nexus-vault/2.7.3/bao server -config=/opt/redimo-nexus-vault/2.7.3/vault.hcl > /tmp/bao-output 2>&1 8>&- &
   fi ;;
 is-active) test -S /run/redimo-nexus-vault/bao.sock ;;
 *) exit 2 ;;
esac
SH
chmod 0755 /tmp/commands/systemctl
cd /tmp/src
export PATH=/tmp/commands:/usr/sbin:/usr/bin:/sbin:/bin HOME=/tmp LANG=C.UTF-8
mkdir /var/lib/redimo-nexus-vault
if bash install-vault.sh --artifacts /tmp/cache >/dev/null 2>&1; then exit 1; fi
rmdir /var/lib/redimo-nexus-vault
bash install-vault.sh --artifacts /tmp/cache
bash install-vault.sh --artifacts /tmp/cache
python3 - <<'PY'
import http.client,json,socket
conn=http.client.HTTPConnection('localhost')
conn.sock=socket.socket(socket.AF_UNIX)
conn.sock.connect('/run/redimo-nexus-vault/bao.sock')
conn.request('GET','/v1/sys/seal-status')
state=json.load(conn.getresponse())
assert state['sealed'] and not state['initialized']
PY
/usr/sbin/visudo -c -f /etc/sudoers.d/redimo-nexus-vault-owner >/dev/null
mode=$(stat -c %a /run/redimo-nexus-vault/bao.sock)
(( (8#$mode & 077) == 0 ))
printf tampered >>/opt/redimo-nexus-vault/2.7.3/vault.hcl
if bash install-vault.sh --artifacts /tmp/cache >/dev/null 2>&1; then exit 1; fi
echo 'PASS: signed offline install, sealed empty service, safe owner sudo grammar, idempotent rerun, rejection of modified installation. Test service manager wrapper.'
