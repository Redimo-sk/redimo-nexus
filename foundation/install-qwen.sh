#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 077
version=0.29.2
archive_hash=8b5b8892427b3391f6008f62052a1f5bcb9b4d025326ff9e96eaefbb2033908c
url="https://github.com/QwenLM/qwen-code/releases/download/v$version/qwen-code-linux-x64.tar.gz"
base=/opt/redimo-nexus-qwen
adapter="$(cd -- "$(dirname -- "$0")" && pwd)/qwen_native.py"
verify_only=0
artifact=
if [[ ${1:-} = --verify-only ]]; then verify_only=1; shift; fi
if [[ ${1:-} = --artifact && $# = 2 ]]; then artifact=$(realpath -e -- "$2"); shift 2; fi
[[ $# = 0 && $(uname -sm) = 'Linux x86_64' ]]
tmp=$(mktemp -d)
stage=
cleanup(){ rm -rf -- "$tmp"; if [[ -n $stage ]]; then rm -rf -- "$stage"; fi; }
trap cleanup EXIT
check_tree(){
    /usr/bin/python3 -I -B "$adapter" --verify-tree "$1"
}
check_installed(){
    [[ ! -L "$base/$version" && -d "$base/$version" ]]
    [[ -z $(find "$base/$version" \( ! -user root -o -perm /022 -o -type l \) -print -quit) ]]
    check_tree "$base/$version" && [[ -x "$base/$version/node/bin/node" ]]
}
if (( !verify_only )); then
    [[ $EUID = 0 && ! -L /opt && $(stat -c '%u:%a' /opt) = 0:755 && ! -L $base ]]
    if [[ -d $base ]]; then [[ $(stat -c '%u:%a' "$base") = 0:755 ]];
    else install -d -o root -g root -m 0755 "$base"; fi
    if [[ -e "$base/$version" || -L "$base/$version" ]]; then check_installed; exit; fi
    stage=$(mktemp -d "$base/.install-XXXXXXXX")
else
    stage=$(mktemp -d "$tmp/stage-XXXXXXXX")
fi
if [[ -n $artifact ]]; then
    [[ -f $artifact && $(stat -c %s -- "$artifact") = 94714030 ]]
    cp -- "$artifact" "$tmp/upstream.tgz"
else
    curl -q --proto '=https' --proto-redir '=https' -fLsS --retry 2 --connect-timeout 20 \
        --max-time 480 --max-filesize 94714030 "$url" -o "$tmp/upstream.tgz"
fi
printf '%s  %s\n' "$archive_hash" "$tmp/upstream.tgz" | sha256sum --strict -c -
tar xzf "$tmp/upstream.tgz" -C "$stage" --strip-components=1 --no-same-owner \
    qwen-code/lib qwen-code/package.json qwen-code/LICENSE qwen-code/node/LICENSE qwen-code/node/bin/node
check_tree "$stage"
find "$stage" -type d -exec chmod 0755 {} +
find "$stage" -type f -exec chmod 0644 {} +
chmod 0755 "$stage/node/bin/node"
mkdir "$tmp/home"
actual=$(env -i HOME="$tmp/home" PATH=/usr/bin:/bin "$stage/node/bin/node" "$stage/lib/cli-entry.js" --version)
[[ $actual = "$version" ]]
if (( !verify_only )); then
    mv -Tn -- "$stage" "$base/$version"
    check_installed
fi
printf 'Verified Qwen Code %s for Linux x86-64.\n' "$version"
