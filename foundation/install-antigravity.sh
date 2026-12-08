#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
# The common provider preparation worker owns the binary. Setup provisions the local host only.
here=$(cd -- "$(dirname -- "$0")" && pwd)
case "$#:${1:-}" in
    0:) exec /usr/bin/python3 -IB "$here/antigravity_native.py" --install ;;
    1:--configure-host) ;;
    *) exit 2 ;;
esac
[[ $EUID = 0 ]]
for path in /usr/bin/{bwrap,gdbus,gnome-keyring-daemon,dbus-daemon,setfacl}; do [[ -x $path ]]; done
getent group nexus-agy >/dev/null || groupadd --system nexus-agy
getent passwd nexus-agy >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid nexus-agy nexus-agy
[[ $(id -u nexus-agy) -gt 0 && $(id -u nexus-agy) -lt 1000 && $(id -gn nexus-agy) = nexus-agy ]]
[[ $(getent passwd nexus-agy | cut -d: -f6-7) = /nonexistent:/usr/sbin/nologin && $(id -nG nexus-agy) = nexus-agy ]]
for suffix in service socket; do
    name=redimo-nexus-agy.$suffix
    want=$(awk -v f="$name" '$2==f { print $1 }' "$here/SHA256SUMS")
    [[ $want =~ ^[0-9a-f]{64}$ && $(sha256sum < "$here/$name" | cut -d" " -f1) = "$want" ]]
    dest=/etc/systemd/system/$name
    [[ ! -L $dest && ! -e $dest.d && ! -L $dest.d ]]
    if [[ -e $dest ]]; then
        [[ -f $dest && $(stat -c '%u:%g:%a:%h' "$dest") = 0:0:644:1 ]] && cmp -s "$here/$name" "$dest" || exit 1
    else
        install -o root -g root -m 0644 "$here/$name" "$dest"
    fi
done
systemd-analyze verify /etc/systemd/system/redimo-nexus-agy.{service,socket}
systemctl daemon-reload
systemctl enable redimo-nexus-agy.service
systemctl enable --now redimo-nexus-agy.socket
