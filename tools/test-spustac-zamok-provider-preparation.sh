#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
# 2001400: while the B1 launcher holds its host-wide instance lock, provider-preparation.sh check and prepare finish
# (they lock /etc/redimo-nexus) and a second launcher gets no lock. The old lock on /etc/redimo-nexus is shown to block.
# No VM, real systemd writes, real accounts, network, or vendor downloads.
set -euo pipefail
if [[ ${1:-} != --inside ]]; then
    exec unshare --mount --net --pid --fork -- "$BASH" "$0" --inside
fi
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $EUID = 0 && $$ = 1 ]]
mount --make-rprivate /
mount -t tmpfs -o size=24M,mode=755 tmpfs /opt
mkdir -p /opt/upper /opt/work
mount -t overlay -o lowerdir=/etc,upperdir=/opt/upper,workdir=/opt/work overlay /etc
mount -t tmpfs -o size=4M,mode=755 tmpfs /run
mount -t tmpfs -o size=4M,mode=1777 tmpfs /tmp
grep -q '^nexus-console:' /etc/passwd || {
    printf 'nexus-console:x:63117:63117::/nonexistent:/usr/sbin/nologin\n' >>/etc/passwd
    printf 'nexus-console:x:63117:\n' >>/etc/group
}
mkdir -p /etc/redimo-nexus /opt/redimo-nexus/releases
chmod 0755 /etc/redimo-nexus /opt/redimo-nexus
rev=$(sha256sum "$root/foundation/SHA256SUMS"); rev=${rev%% *}
target=/opt/redimo-nexus/releases/$rev
mkdir "$target"
cp "$root/foundation/"{provider_bootstrap.py,grokbot_bridge_probe.py,provider-bootstrap.json,provider_prepare.py,provider-preparation.sh,redimo-nexus-provider-check.service,redimo-nexus-provider-check.timer} "$target/"
chmod 0644 "$target"/*
ln -s "$target" /opt/redimo-nexus/current
printf '#!/bin/sh\nexit 0\n' >/opt/test-systemctl
chmod 0755 /opt/test-systemctl
mount --bind /opt/test-systemctl /usr/bin/systemctl

holder() {   # $1 = lock directory; the real single_instance of the launcher, held until killed
    python3 -I -B -c '
import sys, time
sys.path.insert(0, sys.argv[1])
import grok_nexus_spustac as s
fd = s.single_instance() if sys.argv[2] == "-" else None
if sys.argv[2] != "-":
    import fcntl, os
    fd = os.open(sys.argv[2], os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
assert fd is not None, "no lock"
print("drzi", flush=True)
time.sleep(600)' "$root/foundation" "$1" >/opt/holder.out 2>&1 &
    held=$!
    for _ in $(seq 50); do grep -q drzi /opt/holder.out 2>/dev/null && return 0; sleep .1; done
    cat /opt/holder.out; return 1
}

holder -
[[ $(python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import grok_nexus_spustac as s; print(s.INSTANCE_LOCK, s.single_instance())' "$root/foundation") = "/opt/redimo-nexus None" ]]
echo 'PASS a second launcher gets no instance lock while the first holds it.'
rc=0; timeout 30 bash "$target/provider-preparation.sh" check || rc=$?
[[ $rc = 4 ]]
prc=0; timeout 30 bash "$target/provider-preparation.sh" prepare || prc=$?
[[ $prc != 124 ]]
rc=0; timeout 30 bash "$target/provider-preparation.sh" install-monitor || rc=$?
[[ $rc = 0 ]]
echo "PASS check (rc 4), prepare (rc $prc, no timeout) and install-monitor (rc 0) finish while the launcher runs."
kill "$held"; wait "$held" || true

# R7 2001400 (3): the holder in its own mount namespace sees /opt/redimo-nexus read-only (as ProtectSystem=strict
# does); the lock still excludes a second launcher here, and after SIGKILL of the holder the lock is free again
unshare --mount -- "$BASH" -c '
mount --make-rprivate /
mount --bind /opt/redimo-nexus /opt/redimo-nexus
mount -o remount,bind,ro /opt/redimo-nexus
if touch /opt/redimo-nexus/zapis 2>/dev/null; then echo "not read-only"; exit 1; fi
exec python3 -I -B -c "
import sys, time
sys.path.insert(0, sys.argv[1])
import grok_nexus_spustac as s
assert s.single_instance() is not None, \"no lock\"
print(\"drzi\", flush=True)
time.sleep(600)" "$1"' _ "$root/foundation" >/opt/holder.out 2>&1 &
held=$!
for _ in $(seq 50); do grep -q drzi /opt/holder.out 2>/dev/null && break; sleep .1; done
grep -q drzi /opt/holder.out || { cat /opt/holder.out; exit 1; }
[[ $(python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import grok_nexus_spustac as s; print(s.single_instance())' "$root/foundation") = None ]]
echo 'PASS a holder in its own mount namespace with a read-only bind mount excludes a second launcher.'
{ kill -KILL "$held"; wait "$held"; } 2>/dev/null || true
[[ $(python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import grok_nexus_spustac as s; print(s.single_instance() is not None)' "$root/foundation") = True ]]
echo 'PASS after SIGKILL of the holder the instance lock is taken again.'

# the old lock on the configuration directory: check would wait for the whole life of the launcher
holder /etc/redimo-nexus
rc=0; timeout 3 bash "$target/provider-preparation.sh" check || rc=$?
[[ $rc = 124 ]]
kill "$held"; wait "$held" || true
echo 'PASS control: a lock on /etc/redimo-nexus blocks provider-preparation.sh (the 2001400 failure).'
