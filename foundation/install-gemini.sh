#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 077
base=/opt/redimo-nexus/providers
target="$base/gemini-cli"
adapter="$(cd -- "$(dirname -- "$0")" && pwd)/gemini_native.py"
pin=$(/usr/bin/python3 -IB "$adapter" --pin)
read -r version bundle_hash tree_hash <<< "$pin"
node_version=v24.23.0
node_release=node-${node_version}-linux-x64
node_hash=2fc22187ff0f84142061112bb34fa8e1f5161172f0735b8aa98ba45917fa2369
[[ $# = 0 && $EUID = 0 && $(uname -sm) = 'Linux x86_64' ]]
for parent in /opt /opt/redimo-nexus "$base"; do
    [[ ! -L $parent ]]
    if [[ ! -e $parent ]]; then mkdir -m 0755 -- "$parent"; fi
    [[ -d $parent && $(stat -c %u "$parent") = 0 && -z $(find "$parent" -maxdepth 0 -perm /022 -print) ]]
done
exec 9<"$base"
flock -x 9
# Only the managed Gemini CLI defaults privacy.usageStatisticsEnabled to false.
# User settings take precedence. No personal profile or host-wide settings are changed.
prepare_defaults() { /usr/bin/python3 -IB "$adapter" --ensure-defaults; }
if [[ -e $target || -L $target ]]; then
    prepare_defaults
    exit
fi

stage=$(mktemp -d "$base/.gemini-install.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cd "$stage"
fetch() {
    curl -q --proto '=https' --proto-redir '=https' -fLsS --retry 2 \
        --connect-timeout 20 --max-time 300 --max-filesize 75000000 "$1" -o "$2"
}
fetch "https://github.com/google-gemini/gemini-cli/releases/download/v$version/gemini-cli-bundle.zip" bundle.zip
fetch "https://nodejs.org/dist/${node_version}/$node_release.tar.xz" node.tar.xz
printf '%s  bundle.zip\n%s  node.tar.xz\n' "$bundle_hash" "$node_hash" | sha256sum --strict -c -
tar -xJf node.tar.xz --no-same-owner "$node_release/bin/node" "$node_release/LICENSE"

mkdir app home
# Unpack only regular files with relative paths inside app/cli; refuse links, absolute paths,
# parent references and duplicate names before writing anything.
/usr/bin/python3 -IB - bundle.zip app/cli <<'PY'
import stat, sys, zipfile
from pathlib import Path, PurePosixPath
source, target = sys.argv[1], Path(sys.argv[2])
with zipfile.ZipFile(source) as bundle:
    infos, seen = bundle.infolist(), set()
    for info in infos:
        name = PurePosixPath(info.filename)
        mode = info.external_attr >> 16
        if (name.is_absolute() or ".." in name.parts or not name.parts or "\\" in info.filename
                or stat.S_ISLNK(mode) or info.filename in seen or len(infos) > 5000):
            sys.exit("gemini_bundle_rejected")
        seen.add(info.filename)
    target.mkdir(mode=0o755)
    for info in infos:
        path = target.joinpath(*PurePosixPath(info.filename).parts)
        if info.is_dir():
            path.mkdir(mode=0o755, parents=True, exist_ok=True)
            continue
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        with bundle.open(info) as data, open(path, "xb") as out:
            while chunk := data.read(1 << 20):
                out.write(chunk)
PY
find app/cli -type d -exec chmod 0755 {} +
find app/cli -type f -exec chmod 0644 {} +
install -m 0755 "$node_release/bin/node" app/node
install -m 0644 "$node_release/LICENSE" app/LICENSE.node
[[ $(/usr/bin/python3 -IB "$adapter" --tree-digest app/cli) = "$tree_hash" ]]
actual=$(env -i HOME="$stage/home" PATH=/usr/bin:/bin LANG=C.UTF-8 CI=true app/node app/cli/gemini.js --version)
[[ $actual = "$version" ]]
chmod 0755 app
mv -Tn -- app "$target"
prepare_defaults
printf 'Verified Gemini CLI %s for Linux x86-64.\n' "$version"
