#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Explicit optional phase, after the base installation. No public Cockpit listener.
set -euo pipefail
[[ $EUID = 0 && $# = 0 ]]
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(dpkg --print-architecture) = amd64 ]]
getent passwd nexus-console >/dev/null
test -s /var/lib/redimo-nexus-setup/owner
src=$(cd -- "$(dirname -- "$0")" && pwd -P)
units=/etc/systemd/system
mask=$units/cockpit.socket
# Keep existing operator-owned installations intact. This phase owns only a pristine socket
# or an already masked one. Mask BEFORE apt's post-install scripts can activate port 9090.
if [[ $(readlink "$mask" || true) != /dev/null ]]; then
    if [[ -e "$mask" || -L "$mask" || -d "$mask.d" ]] ||
       systemctl --quiet is-active cockpit.socket || systemctl --quiet is-active cockpit.service ||
       dpkg-query -W -f='${db:Status-Status}' cockpit-ws 2>/dev/null | grep -qx installed; then
        echo 'Existing Cockpit installation needs separate administrator review.' >&2; exit 1
    fi
    ln -s /dev/null "$mask"
fi
systemctl daemon-reload
[[ $(systemctl is-enabled cockpit.socket || :) = masked ]]
if systemctl --quiet is-active cockpit.socket || systemctl --quiet is-active cockpit.service; then
    echo "An existing Cockpit listener needs separate administrator review." >&2; exit 1
fi
for f in redimo-nexus-cockpit.socket redimo-nexus-cockpit.service redimo-nexus-cockpit-prepare.service; do
    dest=$units/$f
    [[ ! -L "$dest" && ! -d "$dest.d" ]]
    [[ ! -e "$dest" ]] || cmp -s "$src/$f" "$dest"
done
helper=/usr/local/libexec/redimo-nexus-cockpit-policy.py
[[ ! -L "$helper" && ( ! -e "$helper" || -f "$helper" ) ]]
[[ ! -e "$helper" ]] || cmp -s "$src/redimo-nexus-cockpit-policy.py" "$helper"
owner=$(cat /var/lib/redimo-nexus-setup/owner)
[[ $owner =~ ^[a-z_][a-z0-9_-]{0,31}$ && $(id -un -- "$owner") = "$owner" ]]
owner_uid=$(id -u -- "$owner")
[[ $owner_uid -ge $(awk '$1=="UID_MIN"{print $2; exit}' /etc/login.defs) && $owner_uid != "$(id -u nexus-console)" ]]
pty_helper=/usr/lib/redimo-nexus/attach-personal-terminal.py
assert_managed_file() {
    local source=$1 dest=$2
    [[ ! -L "$dest" ]]
    [[ ! -e "$dest" || ( -f "$dest" && $(stat -c %u "$dest") = 0 && $(( 8#$(stat -c %a "$dest") & 022 )) = 0 ) ]]
    [[ ! -e "$dest" ]] || cmp -s "$source" "$dest"
}
for part in /usr/lib /usr/lib/redimo-nexus; do
    [[ ! -L "$part" ]]
    [[ ! -e "$part" || ( -d "$part" && $(stat -c %u "$part") = 0 && $(( 8#$(stat -c %a "$part") & 022 )) = 0 ) ]]
done
assert_managed_file "$src/attach-personal-terminal.py" "$pty_helper"
pty_units=(redimo-nexus-pty.service redimo-nexus-pty-control.socket redimo-nexus-pty-control.service)
for source in "${pty_units[@]}"; do
    name=${source%.*}; suffix=${source##*.}
    dest=$units/$name@.$suffix
    [[ ! -d "$dest.d" && ! -e "$units/$name@$owner_uid.$suffix" && ! -d "$units/$name@$owner_uid.$suffix.d" ]]
    assert_managed_file "$src/$source" "$dest"
done
for directory in /run/redimo-nexus-pty /run/redimo-nexus-pty-control; do
    [[ ! -L "$directory" && ( ! -e "$directory" || ( -d "$directory" && $(stat -c %u "$directory") = 0 && $(( 8#$(stat -c %a "$directory") & 022 )) = 0 ) ) ]]
done
if [[ -e "/run/redimo-nexus-pty/$owner_uid" || -L "/run/redimo-nexus-pty/$owner_uid" ]]; then
    systemctl is-active --quiet "redimo-nexus-pty@$owner_uid.service"
    [[ $(systemctl show "redimo-nexus-pty@$owner_uid.service" -p FragmentPath --value) = "$units/redimo-nexus-pty@.service" ]]
fi
if [[ -e "/run/redimo-nexus-pty-control/$owner_uid.sock" || -L "/run/redimo-nexus-pty-control/$owner_uid.sock" ]]; then
    systemctl is-active --quiet "redimo-nexus-pty-control@$owner_uid.socket"
    [[ $(systemctl show "redimo-nexus-pty-control@$owner_uid.socket" -p FragmentPath --value) = "$units/redimo-nexus-pty-control@.socket" ]]
fi
packages=(cockpit-ws cockpit-system cockpit-bridge python3-wsproto tmux)
missing=()
for pkg in "${packages[@]}"; do
    if [[ $(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null || :) != installed ]]; then
        missing+=("$pkg")
    fi
done
# A retry uses the already installed OS packages. Their security updates stay with apt.
if (( ${#missing[@]} )); then
    tmp=$(mktemp -d)
    trap 'rm -rf -- "$tmp"' EXIT
    chmod 0755 "$tmp"
    mkdir -p "$tmp/lists/partial"
    printf '%s\n' 'deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu noble main universe' \
     'deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu noble-updates main universe' \
     'deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://security.ubuntu.com/ubuntu noble-security main universe' > "$tmp/ubuntu.list"
    opts=(-o "Dir::Etc::sourcelist=$tmp/ubuntu.list" -o Dir::Etc::sourceparts=- -o "Dir::State::Lists=$tmp/lists")
    apt-get "${opts[@]}" update
    DEBIAN_FRONTEND=noninteractive apt-get "${opts[@]}" -y --no-install-recommends install "${missing[@]}"
fi
[[ $(readlink "$mask") = /dev/null ]]
install -D -o root -g root -m 0644 "$src/redimo-nexus-cockpit-policy.py" "$helper"
for f in redimo-nexus-cockpit.socket redimo-nexus-cockpit.service redimo-nexus-cockpit-prepare.service; do
    install -o root -g root -m 0644 "$src/$f" "$units/$f"
done
systemctl daemon-reload
systemctl start redimo-nexus-cockpit-prepare.service
systemctl enable --now redimo-nexus-cockpit.socket
[[ -S /run/redimo-nexus-cockpit.sock && $(stat -c '%U:%a' /run/redimo-nexus-cockpit.sock) = nexus-console:600 ]]

install -D -o root -g root -m 0644 "$src/attach-personal-terminal.py" "$pty_helper"
for source in "${pty_units[@]}"; do
    install -o root -g root -m 0644 "$src/$source" "$units/${source%.*}@.${source##*.}"
done
systemctl daemon-reload
systemctl enable --now "redimo-nexus-pty-control@$owner_uid.socket"
[[ -S "/run/redimo-nexus-pty-control/$owner_uid.sock" && $(stat -c '%U:%G:%a' "/run/redimo-nexus-pty-control/$owner_uid.sock") = nexus-console:nexus-owners:660 ]]
# Verify the real console identity and activation without returning any window metadata.
runuser -u nexus-console -- /usr/bin/python3 -IB - "$owner_uid" <<'PY'
import json
import socket
import struct
import sys
with socket.socket(socket.AF_UNIX) as control:
    control.settimeout(8)
    control.connect("/run/redimo-nexus-pty-control/"+sys.argv[1]+".sock")
    if struct.unpack("3i", control.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1] != 0:
        raise SystemExit("Unexpected terminal control listener.")
    control.sendall(b'{"op":"enumerate"}\n')
    received = json.loads(control.makefile("rb").readline(4096))
    if received.get("ok") is not True or not isinstance(received.get("windows"), list):
        raise SystemExit("The personal terminal control did not respond.")
PY
