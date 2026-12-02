#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
version=1.0.98
sha=60e9ae9afbe0f06ed154877593a31a26460b6bc61374ebab1ec1009261c5b0aa
dir=/opt/redimo-nexus/providers
target="$dir/grok-$version"
[[ $EUID = 0 && $(uname -sm) = 'Linux x86_64' ]]
[[ $# = 0 || ( $# = 2 && $1 = --artifact && -f $2 && ! -L $2 ) ]]
for parent in /opt /opt/redimo-nexus "$dir"; do
    [[ ! -L $parent ]]
    if [[ ! -e $parent ]]; then mkdir -m 0755 -- "$parent"; fi
    [[ -d $parent && $(stat -c %u "$parent") = 0 && -z $(find "$parent" -maxdepth 0 -perm /022 -print) ]]
done
verify() { [[ -f $1 && ! -L $1 && $(stat -c %s "$1") = 210447232 ]] && [[ $(sha256sum "$1" | cut -d' ' -f1) = "$sha" ]]; }
if [[ -e $target || -L $target ]]; then
    verify "$target"
    exit
fi
temp=$(mktemp "$dir/.grok-XXXXXX")
trap 'rm -f -- "$temp"' EXIT
if [[ $# = 2 ]]; then
    cp -- "$2" "$temp"
else
    curl -q --proto '=https' --tlsv1.2 --fail --silent --show-error --connect-timeout 20 --max-time 600 --max-filesize 210447232 \
        "https://x.ai/cli/grok-$version-linux-x86_64" -o "$temp"
fi
verify "$temp"
chmod 0755 "$temp"
ln -- "$temp" "$target" || verify "$target"
