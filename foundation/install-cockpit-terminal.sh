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
packages=(cockpit-ws cockpit-system cockpit-bridge python3-wsproto)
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
    DEBIAN_FRONTEND=noninteractive apt-get "${opts[@]}" -y --no-install-recommends install "${packages[@]}"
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
