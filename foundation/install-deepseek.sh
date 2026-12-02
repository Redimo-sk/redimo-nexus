#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 022
base=/opt/redimo-nexus/providers
dest="$base/deepseek-harness-0.2.2-rc.5"
source_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
node_release=node-v24.23.0-linux-x64
node_hash=2fc22187ff0f84142061112bb34fa8e1f5161172f0735b8aa98ba45917fa2369
lock_hash=e5dd48068a8d3b79a0d295b277c39573030638a35719a52cccffcb5759c04cc0
[[ $# == 0 && $EUID == 0 && $(uname -sm) == 'Linux x86_64' ]]
for dir in /opt /opt/redimo-nexus "$base"; do
    mkdir -p -- "$dir"
    [[ -d $dir && ! -L $dir && $(stat -c %u "$dir") == 0 ]]
    (( (8#$(stat -c %a "$dir") & 8#022) == 0 ))
done
exec 9<"$base"
flock -x 9
verify() { /usr/bin/python3 -I -B "$source_dir/deepseek_native.py" --verify-tree "$1"; }
if [[ -e $dest || -L $dest ]]; then
    [[ -d $dest && ! -L $dest && $(stat -c '%u:%a' "$dest") == 0:755 ]]
    verify "$dest"
    exit
fi
stage=$(mktemp -d "$base/.deepseek-install.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cd "$stage"
mkdir upstream package home
curl -q --proto '=https' -fsS --connect-timeout 20 --max-time 300 --max-filesize 32290768 \
    "https://nodejs.org/dist/v24.23.0/$node_release.tar.xz" -o node.tar.xz
printf '%s  node.tar.xz\n' "$node_hash" | sha256sum --strict -c -
tar -xJf node.tar.xz --strip-components=1 --no-same-owner -C upstream
cp -- "$source_dir/deepseek-package-lock.json" package/package-lock.json
printf '%s  package/package-lock.json\n' "$lock_hash" | sha256sum --strict -c -
cd package
printf '%s\n' '{"name":"nexus-deepseek-cli","version":"0.0.0","private":true,"dependencies":{"@deepseek-ai/dsh":"0.2.2-rc.5"}}' > package.json
env -i HOME="$stage/home" PATH="$stage/upstream/bin:/usr/bin:/bin" LANG=C.UTF-8 \
    /usr/bin/timeout 900 "$stage/upstream/bin/node" "$stage/upstream/lib/node_modules/npm/bin/npm-cli.js" ci \
    --no-audit --no-fund --ignore-scripts --no-bin-links --no-progress --registry=https://registry.npmjs.org/
cd "$stage"
mkdir -p root/node/bin root/app
cp -- upstream/bin/node root/node/bin/node
cp -- upstream/LICENSE root/node/LICENSE
rm -f -- package/node_modules/.package-lock.json
mv -- package/node_modules root/app/
find root -type d -exec chmod 0755 {} +
find root -type f -exec chmod go-w {} +
verify "$stage/root"
actual=$(env -i HOME="$stage/home" PATH="$stage/root/node/bin:/usr/bin:/bin" \
    "$stage/root/node/bin/node" "$stage/root/app/node_modules/@deepseek-ai/dsh/lib/bin.js" --version)
[[ $actual == 0.2.2-rc.5 ]]
mv -T -- "$stage/root" "$dest"
