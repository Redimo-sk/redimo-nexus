#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Optional personal TUI only. Installing the application does not connect a Nexus manager.
set -euo pipefail
umask 077
version=1.0.2
node_version=22.23.5
release_commit=f754c095ae64cca77ff183be97febec61e211d45
target=/opt/redimo-nexus-groq
adapter="$(cd -- "$(dirname -- "$0")" && pwd)/groq_native.py"
verify=0
if [[ ${1:-} = --verify-only ]]; then verify=1;shift;fi
[[ $# = 0 && $(uname -sm) = 'Linux x86_64' ]]
tmp=$(mktemp -d)
stage=
cleanup(){ rm -rf -- "$tmp";if [[ -n $stage ]];then rm -rf -- "$stage";fi; }
trap cleanup EXIT
check_tree(){ /usr/bin/python3 -I -B "$adapter" --verify-tree "$1"; }
if (( !verify )); then
    [[ $EUID = 0 && ! -L /opt && $(stat -c '%u:%a' /opt) = 0:755 && ! -L $target ]]
    if [[ -d $target ]]; then [[ $(stat -c '%u:%a' "$target") = 0:755 ]];
    else install -d -o root -g root -m 0755 "$target"; fi
    if [[ -e "$target/$version" || -L "$target/$version" ]]; then
        [[ ! -L "$target/$version" && -d "$target/$version" ]]
        [[ -z $(find "$target/$version" \( ! -user root -o -perm /022 -o -type l \) -print -quit) ]]
        check_tree "$target/$version";exit
    fi
    stage=$(mktemp -d "$target/.stage-XXXXXXXX")
else
    stage=$(mktemp -d "$tmp/stage-XXXXXXXX")
fi
cd "$tmp"
fetch(){ curl -q --proto '=https' --proto-redir '=https' -fLsS --retry 2 --connect-timeout 15 --max-time 300 --max-filesize 75000000 "$1" -o "$2"; }
fetch "https://nodejs.org/dist/v$node_version/node-v$node_version-linux-x64.tar.xz" node.tar.xz
fetch "https://registry.npmjs.org/groq-code-cli/-/groq-code-cli-$version.tgz" groq.tgz
fetch "https://raw.githubusercontent.com/build-with-groq/groq-code-cli/$release_commit/package-lock.json" lock.json
printf '%s\n' \
    'cdeb8670a0c81f51b4dc4ac61919f9b1ad917b304bf8221eb939570663d240f8  node.tar.xz' \
    '1b2a64fdf5dd7fe841a374255498309f4bd6df3612544baf958f278967b62d00  groq.tgz' \
    '7aa47c8b0b44c63ddb3f2682aa9f0c4f21a28cf46681187e889d8ec232871200  lock.json' | sha256sum --strict -c -
mkdir node home "$stage/app"
tar xf node.tar.xz --strip-components=1 -C node
tar xzf groq.tgz --strip-components=1 -C "$stage/app"
cp lock.json "$stage/app/package-lock.json"
/usr/bin/python3 -I - <<'PY'
import json
from urllib.parse import urlsplit
lock=json.load(open('lock.json'))
assert lock['lockfileVersion']==3
for key,pkg in lock['packages'].items():
    if not key: continue
    url=urlsplit(pkg['resolved'])
    if (url.scheme,url.netloc)!=('https','registry.npmjs.org') or not pkg['integrity'].startswith('sha512-'):
        raise SystemExit('Unpinned package in published dependency lock.')
PY
env -i HOME="$tmp/home" PATH="$tmp/node/bin:/usr/bin:/bin" TMPDIR="$tmp" npm_config_update_notifier=false \
    node/bin/node node/lib/node_modules/npm/bin/npm-cli.js ci --prefix="$stage/app" \
    --ignore-scripts --omit=dev --omit=optional --no-audit --fund=false --bin-links=false --registry=https://registry.npmjs.org
rm -f -- "$stage/app/node_modules/.package-lock.json"
install -m 0755 node/bin/node "$stage/node"
install -m 0644 node/LICENSE "$stage/LICENSE.node"
cat >"$stage/groq" <<'SH'
#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec "$here/node" "$here/app/dist/core/cli.js" "$@"
SH
chmod 0755 "$stage/groq"
check_tree "$stage"
find "$stage" -type d -exec chmod 0755 {} +
find "$stage" -type f -exec chmod 0644 {} +
chmod 0755 "$stage/groq" "$stage/node"
clean(){ env -i HOME="$tmp/home" PATH=/usr/bin:/bin "$stage/groq" "$@"; }
# The vendor's published 1.0.2 tarball retained the 1.0.1 CLI version literal.
[[ $(clean --version) = '1.0.1' ]]
/usr/bin/python3 -I -c 'import json,sys; assert json.load(open(sys.argv[1]))["version"]=="1.0.2"' "$stage/app/package.json"
clean --help >help
grep -q -- '--temperature' help
if clean --print >unknown 2>&1; then exit 1;fi
grep -q -- 'unknown option' unknown
if (( !verify )); then
    mv -Tn -- "$stage" "$target/$version"
    check_tree "$target/$version"
fi
echo "Verified Groq Code CLI $version (personal interactive terminal)."
