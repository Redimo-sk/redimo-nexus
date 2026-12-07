#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Explicit optional phase, after the base installation. No public Cockpit listener.
set -euo pipefail
[[ $EUID = 0 ]]
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(dpkg --print-architecture) = amd64 ]]
getent passwd nexus-console >/dev/null
test -s /var/lib/redimo-nexus-setup/owner
src=$(cd -- "$(dirname -- "$0")" && pwd -P)
helper_dir=/usr/local/libexec
helper_name=redimo-nexus-cockpit-policy.py
helper=$helper_dir/$helper_name
old_policy=38c0fb5cd492c5d84c4a5ea11842c67b0e138c0d84e75cca0bcb2a887b9ff689
new_policy=861484e5a7d775d72a417c6cb481ae136dc5a07005be6eb50fa83e010129fa59

refuse_policy() { echo 'Unexpected Cockpit policy helper or path. The file was not replaced.' >&2; exit 1; }
trusted_directory() {
    local mode
    [[ -d $1 && ! -L $1 && $(stat -c %u -- "$1") == 0 ]] || refuse_policy
    mode=$(stat -c %a -- "$1")
    (( (8#$mode & 022) == 0 )) || refuse_policy
}
digest() { local result; result=$(sha256sum < "$1") || return 1; echo "${result%% *}"; }
check_existing_policy() {
    if [[ -e $helper || -L $helper ]]; then
        [[ ! -L $helper && -f $helper && $(stat -c '%u:%g:%a:%h' -- "$helper") == 0:0:644:1 ]] || refuse_policy
        installed_policy=$(digest "$helper")
        [[ $installed_policy == "$old_policy" || $installed_policy == "$new_policy" ]] || refuse_policy
    else
        installed_policy=absent
    fi
}
# The two explicit operations only stage a root-owned file for the next private service start.
# The operator retains the previous verified release as rollback input. No PAM or unit is edited.
stage_policy() (
    local source=$1 expected=$2 allow_create=$3 tmp mode installed_policy
    [[ -f $source && ! -L $source ]] || refuse_policy
    for dir in / /usr /usr/local; do trusted_directory "$dir"; done
    if [[ ! -e $helper_dir && ! -L $helper_dir && $allow_create == yes ]]; then
        install -d -o root -g root -m 0755 "$helper_dir"
    fi
    trusted_directory "$helper_dir"
    exec 9< "$helper_dir"
    flock -x -w 5 9
    check_existing_policy
    [[ $allow_create == yes || $installed_policy != absent ]] || refuse_policy
    tmp=$(mktemp "$helper_dir/.nexus-cockpit-policy.XXXXXXXX")
    trap 'rm -f -- "$tmp"' EXIT
    cat -- "$source" > "$tmp"
    [[ $(digest "$tmp") == "$expected" ]] || refuse_policy
    [[ $installed_policy != "$expected" ]] || exit 0
    chown root:root "$tmp"
    chmod 0644 "$tmp"
    sync -f "$tmp"
    mv -T -- "$tmp" "$helper"
    sync -f "$helper_dir"
    check_existing_policy
    [[ $installed_policy == "$expected" ]]
)
# Staging never reloads systemd or restarts a user's terminal. Activate the exact unit
# with the matching application slot in a controlled maintenance window.
stage_socket_unit() (
    local helper_dir=/etc/systemd/system helper_name=redimo-nexus-cockpit.socket
    local helper=$helper_dir/$helper_name
    local old_policy=b75a1d21f7b61ea3251b6221a35a2e965d1191e7df2692c29636efc4c860f06b
    local new_policy=62a559bb90d9f573b033742a1f4d5220f6b1d1849caa8da18850f03983bea08e
    for dir in /etc /etc/systemd "$helper_dir"; do trusted_directory "$dir"; done
    [[ ! -e $helper.d && ! -L $helper.d ]] || refuse_policy
    if [[ $1 == restore ]]; then
        stage_policy "$2/$helper_name" "$old_policy" no
    else
        stage_policy "$src/$helper_name" "$new_policy" "$2"
    fi
)
case "$#" in
0) ;;
1) if [[ $1 == --stage-socket-unit ]]; then stage_socket_unit stage no; exit 0; fi
   [[ $1 == --stage-policy ]]; stage_policy "$src/$helper_name" "$new_policy" no; exit 0 ;;
2) if [[ $1 == --restore-socket-unit ]]; then stage_socket_unit restore "$2"; exit 0; fi
   [[ $1 == --restore-policy ]]; stage_policy "$2/$helper_name" "$old_policy" no; exit 0 ;;
*) exit 2 ;;
esac
for dir in / /usr /usr/local; do trusted_directory "$dir"; done
[[ ! -e $helper_dir && ! -L $helper_dir ]] || trusted_directory "$helper_dir"
check_existing_policy
[[ ! -L $src/$helper_name && -f $src/$helper_name && $(digest "$src/$helper_name") == "$new_policy" ]] || refuse_policy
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
stage_policy "$src/$helper_name" "$new_policy" yes
for f in redimo-nexus-cockpit.socket redimo-nexus-cockpit.service redimo-nexus-cockpit-prepare.service; do
    if [[ $f == redimo-nexus-cockpit.socket ]]; then stage_socket_unit stage yes
    else install -o root -g root -m 0644 "$src/$f" "$units/$f"; fi
done
systemctl daemon-reload
systemctl start redimo-nexus-cockpit-prepare.service
systemctl enable --now redimo-nexus-cockpit.socket
/usr/bin/python3 -IB "$src/cockpit_owner_sso.py" --verify-socket
