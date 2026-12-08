#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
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
mount -t tmpfs -o size=2M,mode=755 tmpfs /var/log
mount -t tmpfs -o size=4M,mode=755 tmpfs /run
mkdir -p /run/lock
mount -t tmpfs -o size=4M,mode=1777 tmpfs /tmp
mount -t tmpfs -o size=1M tmpfs /home
grep -q '^nexus-console:' /etc/passwd && exit 2
printf 'nexus-console:x:63117:63117::/nonexistent:/usr/sbin/nologin\n' >>/etc/passwd
printf 'nexus-console:x:63117:\n' >>/etc/group
mkdir -p /etc/redimo-nexus /opt/redimo-nexus/releases
rev=$(sha256sum "$root/foundation/SHA256SUMS"); rev=${rev%% *}
target=/opt/redimo-nexus/releases/$rev
mkdir "$target"
# Only public distribution sources are copied; tmpfs is private to this process.
cp "$root/foundation/"{provider_bootstrap.py,grokbot_bridge_probe.py,provider-bootstrap.json,provider_prepare.py,provider-preparation.sh,redimo-nexus-provider-check.service,redimo-nexus-provider-check.timer} "$target/"
chmod 0644 "$target"/*
ln -s "$target" /opt/redimo-nexus/current
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> /opt/systemctl-calls\n' >/opt/test-systemctl
chmod 0755 /opt/test-systemctl
mount --bind /opt/test-systemctl /usr/bin/systemctl
rc=0
bash "$target/provider-preparation.sh" check || rc=$?
[[ $rc = 4 ]]
report=/etc/redimo-nexus/provider-preparation.json
[[ $(stat -c '%u:%a' "$report") = 0:644 ]]
rc=0
/usr/bin/python3 -IB "$target/provider_bootstrap.py" gate >/opt/gate.json || rc=$?
[[ $rc = 4 ]]
python3 -c 'import json;c=json.load(open("/opt/gate.json"))["coverage"];assert c["outcome"]=="incomplete" and c["total"]==13 and c["verified"]==0'
/usr/bin/python3 -IB "$target/provider_bootstrap.py" status | python3 -c 'import json,sys;r=json.load(sys.stdin);assert len(r["providers"])==13 and r["observed_at"] and "generations" not in r and all(p["state"]!="verified" for p in r["providers"].values())'
rc=0
bash "$target/provider-preparation.sh" check --require qwen || rc=$?
[[ $rc = 3 && -s $report ]]
bash "$target/provider-preparation.sh" install-monitor
unit=/etc/systemd/system/redimo-nexus-provider-check.service
sed '/^SuccessExitStatus=4$/d' "$target/redimo-nexus-provider-check.service" >"$unit"
sha256sum --check --status <<<"2953d4421ee1e0ad24ccc297bfd9a90b9e9ca6db96e880f49a1558e50965e690  $unit"
bash "$target/provider-preparation.sh" install-monitor
for k in service timer; do
    f=/etc/systemd/system/redimo-nexus-provider-check.$k
    cmp -s "$f" "$target/redimo-nexus-provider-check.$k"
    [[ $(stat -c '%u:%a' "$f") = 0:644 ]]
done
systemd-analyze verify /etc/systemd/system/redimo-nexus-provider-check.{service,timer}
printf 'foreign fixture\n' >/etc/systemd/system/redimo-nexus-provider-check.timer
if bash "$target/provider-preparation.sh" install-monitor; then exit 1; fi
grep -qx 'foreign fixture' /etc/systemd/system/redimo-nexus-provider-check.timer
echo "PASS root report publication, existing service UID, strict partial exit, second publication, idempotent monitor installation, systemd unit validation, foreign unit preserved. systemctl calls isolated."
