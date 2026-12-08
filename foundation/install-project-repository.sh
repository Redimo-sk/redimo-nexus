#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Installation from a reviewed release. No portal restart, publication or credentials.
set -euo pipefail
umask 022
die() { printf '%s\n' "Project repository: $*" >&2; exit 1; }
usage() { echo 'usage: install-project-repository.sh [--prepare | --activate] [VERIFIED_PROVENANCE.json]' >&2; exit 2; }
mode=auto
case ${1:-} in --prepare|--activate) mode=${1#--}; shift ;; esac
[[ $# -le 1 && ${1:-} != -* ]] || usage
if [[ $# = 1 ]]; then [[ -n $1 && -f $1 && ! -L $1 ]] || die 'invalid provenance file'; fi
proof=${1:-}
[[ $EUID = 0 ]] || die 'root required'
base=/opt/redimo-nexus; units=/etc/systemd/system; conf=/etc/redimo-nexus
socket=redimo-nexus-github.socket
names=(redimo-nexus.service "$socket" redimo-nexus-github-worker.service)
dest=(redimo-nexus.service "$socket" redimo-nexus-github@.service)
dirs=("$conf/github-projects" "$conf/release-sources")
present() { [[ -e $1 || -L $1 ]]; }
safe_root_dir() { [[ -d $1 && ! -L $1 && $(stat -c %u "$1") = 0 && $((8#$(stat -c %a "$1") & 022)) = 0 ]]; }
safe_root_file() { [[ -f $1 && ! -L $1 && $(stat -c %u:%h "$1") = 0:1 && $((8#$(stat -c %a "$1") & 022)) = 0 ]]; }
for p in "$base" "$base/releases" "$units" "$conf"; do safe_root_dir "$p" || die "unsafe directory $p"; done
exec 9<"$units"
flock -xn 9 || die 'another configuration change is running'
src=$(cd -- "$(dirname -- "$0")" && pwd -P)
safe_root_dir "$src" && safe_root_file "$src/SHA256SUMS" || die 'unsafe release'
digest=$(sha256sum "$src/SHA256SUMS"); digest=${digest%% *}
[[ $src = "$base/releases/$digest" ]] || die 'unexpected release location'
[[ -z $(find "$src" -mindepth 1 -maxdepth 1 \( ! -type f -o ! -user root -o -perm /022 \) -print -quit) ]] || die 'unsafe release contents'
(cd "$src" && sha256sum --strict --quiet -c SHA256SUMS)
[[ -L $base/current && $(stat -c %u "$base/current") = 0 ]] || die 'missing managed current link'
current=$(readlink -e -- "$base/current") || die 'invalid current target'
[[ $current = "$base/releases/"* && ${current##*/} =~ ^[0-9a-f]{64}$ && ${current%/*} = "$base/releases" ]] || die 'unmanaged current release'
safe_root_dir "$current" || die 'unsafe current release'
python3 -IB - "$src" "$current" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from nexus_upgrade import check_release
for release in set(map(Path,sys.argv[1:])):
    check_release(release,release.name)
PY
if [[ $mode = auto ]]; then if [[ $current = "$src" ]]; then mode=install; else mode=prepare; fi; fi
if [[ $mode = activate && $current != "$src" ]]; then die 'switch current to the verified release before activation'; fi
if [[ $mode = prepare && -z $proof ]]; then die 'preparation requires verified Git provenance'; fi
command -v git >/dev/null || die 'install Git first'
getent passwd nexus-console >/dev/null || die 'missing nexus-console account'
systemctl show --property=Version --value >/dev/null || die 'systemd manager unavailable'

# Preflight every unit, directory, account and proof before creating any of them.
if getent passwd nxv-github >/dev/null; then
    [[ $(id -u nxv-github) != 0 && $(id -g nxv-github) != 0 && $(id -gn nxv-github) = nxv-github &&
       $(getent passwd nxv-github | cut -d: -f6-7) = /nonexistent:/usr/sbin/nologin ]] || die 'conflicting worker account'
    need_user=0
else
    if getent group nxv-github >/dev/null || [[ $mode = activate ]]; then die 'missing or conflicting worker account'; fi
    need_user=1
fi
for p in "${dirs[@]}"; do
    if present "$p"; then safe_root_dir "$p" || die "unsafe directory $p"
    elif [[ $mode = activate ]]; then die 'run preparation before activation'; fi
done
for i in "${!names[@]}"; do
    p=$units/${dest[i]}; s=$src/${names[i]}
    safe_root_file "$s" || die 'unsafe release unit'
    if present "$p"; then
        safe_root_file "$p" || die "unsafe unit $p"
        if [[ $mode = activate && $(stat -c %a "$p") != 644 ]]; then die "unexpected prepared unit permissions $p"; fi
        if ! cmp -s -- "$s" "$p"; then
            [[ $mode != activate ]] && cmp -s -- "$current/${names[i]}" "$p" || die "conflicting unit $p"
        fi
    elif [[ $mode = activate ]]; then die "missing prepared unit $p"; fi
done
want=$units/sockets.target.wants
if present "$want"; then safe_root_dir "$want" || die 'unsafe socket enablement directory'; fi
if present "$want/$socket"; then
    [[ -L $want/$socket && $(realpath -m -- "$want/$socket") = "$units/$socket" ]] || die 'conflicting socket enablement'
fi
runtime=/run/redimo-nexus-github.sock
if present "$runtime"; then
    [[ -S $runtime && ! -L $runtime && $(stat -c %U:%a "$runtime") = nexus-console:600 ]] &&
        systemctl is-active --quiet "$socket" || die 'conflicting runtime socket'
fi
record=$conf/release-sources/$digest.json
if present "$record" && [[ -z $proof ]]; then proof=$record; fi
if [[ $mode = activate && -z $proof ]]; then die 'missing prepared provenance'; fi
if [[ $mode = prepare && $current != "$src" && ! -f $current/github_worker.py ]] &&
   { systemctl is-active --quiet "$socket" || systemctl is-enabled --quiet "$socket"; }; then
    die 'old release has no worker but its socket is already enabled or active; inspect its state'
fi

# Scratch under the unit directory allows atomic renames on this filesystem.
tmp=$(mktemp -d -- "$units/.nx-project-repository-XXXXXXXX")
changed=(); made=(); new_user=0; new_proof=0; reloaded=0; activation=0
active=0; enabled=0
systemctl is-active --quiet "$socket" && active=1
systemctl is-enabled --quiet "$socket" && enabled=1
finish() {
    rc=$?
    trap - EXIT
    set +e
    if (( rc != 0 )); then
        if (( activation )); then
            if (( ! active )); then systemctl stop "$socket"; fi
            if (( ! enabled )); then systemctl disable "$socket"; fi
        fi
        for i in "${changed[@]}"; do
            p=$units/${dest[i]}
            if [[ -f $tmp/old-$i ]]; then mv -fT -- "$tmp/old-$i" "$p"; else rm -f -- "$p"; fi
        done
        if (( reloaded )); then systemctl daemon-reload; fi
        if (( new_proof )); then rm -f -- "$conf/release-sources/$digest.json"; fi
        for p in "${made[@]}"; do rmdir -- "$p"; done
        if (( new_user )); then
            userdel nxv-github
            if getent group nxv-github >/dev/null; then groupdel nxv-github; fi
        fi
    fi
    rm -rf -- "$tmp"
    exit "$rc"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
if [[ -n $proof ]]; then
    python3 -IB "$src/release_source.py" --check "$src" "$proof" >"$tmp/proof.json"
    if [[ $mode = activate && ! -f $conf/release-sources/$digest.json ]]; then die 'missing prepared provenance'; fi
fi
for i in "${!names[@]}"; do
    install -o root -g root -m 0644 "$src/${names[i]}" "$tmp/${dest[i]}"
done
systemd-analyze verify --man=no -- "$tmp/${dest[0]}" "$tmp/${dest[1]}" "$tmp/${dest[2]}"
if [[ $mode != activate ]]; then
    if (( need_user )); then
        useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin nxv-github
        new_user=1
    fi
    for p in "${dirs[@]}"; do
        if ! present "$p"; then install -d -o root -g root -m 0755 "$p"; made+=("$p"); fi
    done
    if [[ -n $proof && ! -f $conf/release-sources/$digest.json ]]; then
        python3 -IB "$src/release_source.py" "$src" "$tmp/proof.json"
        new_proof=1
    fi
    for i in "${!names[@]}"; do
        p=$units/${dest[i]}
        if cmp -s -- "$tmp/${dest[i]}" "$p" && [[ $(stat -c %a "$p") = 644 ]]; then continue; fi
        if present "$p"; then cp -p -- "$p" "$tmp/old-$i"; fi
        mv -fT -- "$tmp/${dest[i]}" "$p"
        changed+=("$i")
    done
fi
reloaded=1
systemctl daemon-reload
if [[ $mode = prepare ]]; then echo 'Units prepared. Activate the socket after the verified release switch.'; exit 0; fi
[[ $(readlink -e -- "$base/current") = "$src" ]] || die 'active release changed; activation refused'
activation=1
systemctl enable --now "$socket"
systemctl is-active --quiet "$socket" && systemctl is-enabled --quiet "$socket" || die 'socket enablement or activation failed'
