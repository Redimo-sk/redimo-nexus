#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 077
version=2.8.1
digest=88a9a7788fa4a6d6959b253de118446ec55ce9f106093a318a61bd369d242ad4
size=194186432
base=/opt/redimo-nexus-kimi
url="https://code.kimi.com/kimi-code/binaries/$version/kimi-code-linux-x64"
device_only=0
if [[ $# = 1 && $1 = --k9-device ]]; then device_only=1; shift; fi
verify=0; artifact=
if [[ ${1:-} = --verify-only ]]; then verify=1; shift; fi
if [[ ${1:-} = --artifact && $# = 2 ]]; then artifact=$(realpath -e -- "$2"); shift 2; fi
[[ $# = 0 && $(uname -sm) = 'Linux x86_64' ]]
tmp=$(mktemp -d)
next=
cleanup(){ rm -rf -- "$tmp"; if [[ -n $next ]]; then rm -f -- "$next"; fi; }
trap cleanup EXIT
check_binary(){
    [[ ! -L "$1" && -f "$1" && $(stat -c %s -- "$1") = "$size" ]] &&
    [[ $(sha256sum -- "$1" | cut -d' ' -f1) = "$digest" ]]
}
check_device(){
    [[ ! -L "$base/device_id" && -f "$base/device_id" &&
       $(stat -c '%u:%G:%a:%s' "$base/device_id") = 0:nexus-owners:640:36 ]] &&
    LC_ALL=C grep -Exq '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}' "$base/device_id"
}
# Explicit post-install step. Reads this installation's metadata only, never its credentials.
if (( device_only )); then
    [[ $EUID = 0 && ! -L /opt && ! -L $base && -d $base &&
       $(stat -c '%u:%a' "$base") = 0:755 && ! -L "$base/kimi" &&
       $(stat -c '%u:%a' "$base/kimi") = 0:755 ]]
    check_binary "$base/kimi"
    check_device
    config=/etc/redimo-nexus
    adapters=$config/k9-adapters
    method=kimi_vault_api
    release=$(dirname -- "$(realpath -e -- "$0")")
    for d in "$config" "$adapters"; do
        [[ ! -L $d && -d $d && $(stat -c '%u:%g:%a' "$d") = 0:0:755 ]]
    done
    marker=$config/k9-credential-mode
    [[ ! -L $marker && -f $marker && $(stat -c '%u:%g:%a' "$marker") = 0:0:644 ]]
    printf 'product\n' | cmp -s - "$marker"
    [[ $(id -Gn -- nxv-kimi) = nxv-kimi ]]
    src=$release/k9-adapter-kimi_vault_api.py
    installed=$adapters/$method
    [[ ! -L $src && -f $src && ! -L $installed && -f $installed &&
       $(stat -c '%u:%g:%a' "$installed") = 0:0:755 ]]
    cmp -s -- "$src" "$installed"
    target=$config/k9-kimi-device-id
    verify_copy(){
        [[ ! -L $target && -f $target &&
           $(stat -c '%u:%G:%a:%s' "$target") = 0:nxv-kimi:440:36 ]] &&
        cmp -s -- "$base/device_id" "$target"
    }
    # Keep an existing binding intact, including on mismatch. A concurrent creator must agree.
    if [[ ! -e $target && ! -L $target ]]; then
        next=$(mktemp "$config/.k9-kimi-device.XXXXXXXX")
        install -o root -g nxv-kimi -m 0440 -- "$base/device_id" "$next"
        ln -T -- "$next" "$target" 2>/dev/null || verify_copy
    fi
    verify_copy
    exit 0
fi


if (( !verify )); then
    [[ $EUID = 0 && ! -L /opt && $(stat -c '%u:%a' /opt) = 0:755 && ! -L $base ]]
    getent group nexus-owners >/dev/null
    if [[ -d $base ]]; then [[ $(stat -c '%u:%a' "$base") = 0:755 ]];
    else install -d -o root -g root -m 0755 "$base"; fi
    if [[ -e "$base/device_id" || -L "$base/device_id" ]]; then check_device; fi
    if [[ -e "$base/kimi" || -L "$base/kimi" ]]; then
        check_binary "$base/kimi" && [[ $(stat -c '%u:%a' "$base/kimi") = 0:755 ]] && check_device
        exit
    fi
fi
if [[ -n $artifact ]]; then
    [[ -f $artifact && $(stat -c %s -- "$artifact") = "$size" ]]
    cp -- "$artifact" "$tmp/kimi"
else
    curl -q --proto '=https' --proto-redir '=https' -fLsS --retry 2 --connect-timeout 20 \
        --max-time 600 --max-filesize "$size" "$url" -o "$tmp/kimi"
fi
check_binary "$tmp/kimi"
chmod 0755 "$tmp/kimi"
mkdir -m 0700 "$tmp/home" "$tmp/work"
printf 'telemetry = false\n' >"$tmp/home/config.toml"
run_local(){ (cd "$tmp/work" && env -i HOME="$tmp/home" KIMI_CODE_HOME="$tmp/home" TMPDIR="$tmp/home" \
    PATH=/nonexistent LANG=C.UTF-8 TZ=UTC "$tmp/kimi" "$@"); }
[[ $(run_local --version) = "$version" ]]
run_local provider list --json >/dev/null
if (( !verify )); then
    if [[ ! -e "$base/device_id" ]]; then
        next=$(mktemp "$base/.id-XXXXXXXX")
        install -o root -g nexus-owners -m 0640 "$tmp/home/device_id" "$next"
        mv -Tn -- "$next" "$base/device_id";rm -f -- "$next";next=
    fi
    check_device
    next=$(mktemp "$base/.kimi-XXXXXXXX")
    install -o root -g root -m 0755 "$tmp/kimi" "$next"
    mv -Tn -- "$next" "$base/kimi"
    check_binary "$base/kimi" && [[ $(stat -c '%u:%a' "$base/kimi") = 0:755 ]]
fi
printf 'Verified Kimi Code %s for Linux x86-64.\n' "$version"
