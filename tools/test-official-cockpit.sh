#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Run only on a test Ubuntu host with debootstrap, systemd-container and official archive access.
set -euo pipefail
[[ $EUID = 0 && $# = 0 ]]
repo=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
guest=$tmp/root
packages=systemd-sysv,dbus,dbus-user-session,libpam-systemd,cockpit-ws,cockpit-bridge,cockpit-system,python3-websocket,python3-wsproto,tmux
debootstrap --variant=minbase --components=main,universe --include="$packages" noble "$guest" https://archive.ubuntu.com/ubuntu
# The new image has never booted. Do not start the distro TCP socket on its first boot.
ln -s /dev/null "$guest/etc/systemd/system/cockpit.socket"
install -d "$guest/opt/installer"
install -m 644 "$repo"/foundation/*cockpit* "$repo"/foundation/redimo-nexus-pty* "$repo"/foundation/attach-personal-terminal.py "$guest/opt/installer/"
install -d "$guest/opt/redimo-nexus/current"
install -m 644 "$repo/foundation/cockpit_owner_sso.py" "$guest/opt/redimo-nexus/current/"
install -m 644 "$repo/tools/test_cockpit_terminal.py" "$guest/opt/test_cockpit_terminal.py"
chroot "$guest" useradd --create-home qa-cockpit
chroot "$guest" useradd --create-home qa-other
chroot "$guest" groupadd --system nexus-owners
chroot "$guest" useradd --system --no-create-home --gid nexus-owners --shell /usr/sbin/nologin nexus-console
chroot "$guest" usermod -aG nexus-owners qa-cockpit
install -m 0700 -d "$guest/var/lib/redimo-nexus-setup"
echo qa-cockpit > "$guest/var/lib/redimo-nexus-setup/owner"
echo synthetic-only > "$guest/etc/nexus-disposable-cockpit-test"
echo nexus-fixture > "$guest/etc/hostname"
# Run the real Nexus process in its local SQLite test profile. The production MariaDB
# service is not required for this process-lifecycle test.
install -d "$guest/opt/qa-core"
find "$repo/foundation" -maxdepth 1 -type f -exec cp -t "$guest/opt/qa-core" {} +
cat > "$guest/etc/systemd/system/redimo-nexus.service" <<'CORE'
[Service]
User=nexus-console
RuntimeDirectory=nexus-qa-core
ExecStart=/usr/bin/python3 -B /opt/qa-core/nexus.py --no-browser --port 0 --data /run/nexus-qa-core/data
Restart=on-failure
RestartSec=3
StandardOutput=null
CORE
cat > "$guest/opt/accept.sh" <<'SH'
set -eu
bash /opt/installer/install-cockpit-terminal.sh
bash /opt/installer/install-cockpit-terminal.sh
test "$(systemctl is-enabled cockpit.socket || :)" = masked
python3 -IB /opt/installer/cockpit_owner_sso.py --verify-socket
grep -qx IdleTimeout=0 /run/redimo-nexus-cockpit/config
for mode in logout stop crash; do
    systemctl start redimo-nexus.service
    if [[ $mode == logout ]]; then python3 -IB /opt/test_cockpit_terminal.py
    else python3 -IB /opt/test_cockpit_terminal.py "--core-$mode"; fi
done
echo PASS_COMPLETE
SH
cat > "$guest/etc/systemd/system/nexus-qa.service" <<'UNIT'
[Unit]
After=multi-user.target
OnFailure=poweroff.target
[Service]
Type=oneshot
ExecStart=/bin/bash /opt/accept.sh
StandardOutput=append:/opt/qa.log
StandardError=append:/opt/qa.log
ExecStartPost=/usr/bin/systemctl --no-block poweroff
UNIT
timeout --kill-after=10 150 systemd-nspawn --quiet --register=no --private-network --resolv-conf=off \
    --machine="nx-cockpit-test-$$" --directory="$guest" --boot systemd.wants=nexus-qa.service
cat "$guest/opt/qa.log"
grep -qx PASS_COMPLETE "$guest/opt/qa.log"
