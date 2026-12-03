#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
[[ $EUID = 0 ]]
driver=${1:-/usr/lib/python3/dist-packages}
[[ -d $driver/pymysql ]]
src=$(realpath "$(dirname "$0")/../foundation")
stage=$(mktemp -d /var/tmp/nexus-report-test.XXXXXXXX)
unit=$(basename "$stage" | tr . -)
trap 'systemctl stop "$unit.service" >/dev/null 2>&1 || true; systemctl reset-failed "$unit.service" >/dev/null 2>&1 || true; rm -rf -- "$stage"' EXIT
chmod 0755 "$stage"
cp -r "$src" "$stage/app"
chmod -R a+rX "$stage/app"
rt=/run/$unit
target=/run/redimo-nexus
# The isolated unit maps its own systemd runtime into its private /run at the product path.
systemd-run --quiet --setenv=PYTHONPATH="$driver" --unit="$unit" -p User=nobody -p Group=nogroup -p UMask=0077 \
    -p RuntimeDirectory="$unit" -p RuntimeDirectoryMode=0750 -p RuntimeDirectoryPreserve=restart \
    -p PrivateNetwork=yes -p TemporaryFileSystem=/run -p BindPaths="$rt:$target" \
    /usr/bin/python3 -B "$stage/app/nexus.py" --mariadb-socket /run/missing-fixture.sock \
    --owner-socket "$target/owner.sock" --port 18745
health() {
  local pid
  for i in {1..100}; do
    pid=$(systemctl show "$unit" -p MainPID --value)
    if [[ $pid != 0 && -S $rt/owner.sock ]] && nsenter -t "$pid" -n curl -fsS http://127.0.0.1:18745/ >/dev/null 2>&1; then return; fi
    sleep .1
  done
  systemctl status "$unit" --no-pager || :
  return 1
}
health
[[ $(stat -c '%U:%G:%a' "$rt/manager-status") == nobody:nogroup:1730 ]]
inode=$(stat -c %i "$rt/manager-status")
systemctl restart "$unit"
health
[[ $(stat -c %i "$rt/manager-status") == "$inode" ]]
cd "$stage/app"
# Real abrupt exit in the helper directly after its authorized mkdir, before child open/chmod.
rmdir "$rt/manager-status"
rc=0
setpriv --reuid=nobody --regid=nogroup --clear-groups python3 -B - "$rt" <<'PY' || rc=$?
import os,sys
from pathlib import Path
import nexus
mkdir = os.mkdir
def exit_after_mkdir(*args, **kw):
    mkdir(*args, **kw)
    os._exit(79)
os.mkdir = exit_after_mkdir
nexus.prepare_manager_reports(Path(sys.argv[1]))
PY
[[ $rc = 79 && $(stat -c '%U:%G:%a' "$rt/manager-status") == nobody:nogroup:700 ]]
before=$(stat -c %i "$rt/manager-status")
systemctl restart "$unit"
health
[[ $(stat -c '%i:%a' "$rt/manager-status") == "$before:1730" ]]
# A nonempty 0700 directory and an empty directory belonging to someone else stay untouched.
chmod 0700 "$rt/manager-status"
touch "$rt/manager-status/marker"
refuse() {
  setpriv --reuid=nobody --regid=nogroup --clear-groups python3 -B - "$rt" <<'PY'
import os,sys
from pathlib import Path
import nexus
try:
    nexus.prepare_manager_reports(Path(sys.argv[1]))
except PermissionError:
    pass
else:
    raise AssertionError('unsafe runtime accepted')
PY
}
refuse
[[ -f $rt/manager-status/marker && $(stat -c %a "$rt/manager-status") == 700 ]]
rm -- "$rt/manager-status/marker"
chown daemon:nogroup "$rt/manager-status"
refuse
[[ $(stat -c '%U:%a' "$rt/manager-status") == daemon:700 ]]
chown nobody:nogroup "$rt/manager-status"

systemctl restart "$unit"
health
# Use another OS identity in the shared group; no provider credentials or real owner.
setpriv --reuid=daemon --regid=nogroup --clear-groups python3 -B - "$rt" <<'PY'
import os, sys
from pathlib import Path
import claude_manager as cm
cm.REPORTS=Path(sys.argv[1])/'manager-status'
assert cm.reporting() and cm.write_report(cm.Profile(), False)
PY
setpriv --reuid=nobody --regid=nogroup --clear-groups python3 -B - "$rt" <<'PY'
import pwd,sys
from pathlib import Path
import claude_manager as cm
cm.REPORTS=Path(sys.argv[1])/'manager-status'
s=cm.read_report(pwd.getpwnam('daemon').pw_uid)
assert s['fresh'] and not s['application'] and not s['session_running'] and not s['automatic_calls']
PY
# Park a foreign object in the private QA directory and require startup to refuse it intact.
mv "$rt/manager-status" "$rt/saved"
touch "$rt/manager-status"
chmod 0600 "$rt/manager-status"
systemctl restart "$unit" || :
for i in {1..100}; do systemctl is-failed --quiet "$unit" && break; sleep .1; done
systemctl is-failed --quiet "$unit"
echo 'PASS real systemd unprivileged application boot without an owner/DB, recovered interrupted mkdir on same inode, unsafe directory states denied, real second-UID final status, wrong file denied.'
