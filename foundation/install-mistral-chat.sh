#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 022
base=/opt/redimo-nexus/providers
dest=$base/mistral-agents-1.1.3
src=$(cd -- "$(dirname -- "$0")" && pwd)
[[ $EUID = 0 && $(uname -sm) = 'Linux x86_64' && $(/usr/bin/python3 -I -c 'import sys; print(sys.version_info[:2])') = '(3, 12)' ]]
(cd -- "$src"; printf '%s  %s\n' 4a1b8aa6769e8b27ddcf0ae1e086c9d16454c942eec638d75df2cddecd28e4d4 mistral-chat-requirements.lock | sha256sum --status -c -)
cache=
if (( $# )); then [[ $# = 2 && $1 = --wheelhouse && -d $2 ]]; cache=$(realpath -- "$2"); fi
for dir in /opt /opt/redimo-nexus "$base"; do
    mkdir -p -- "$dir"
    [[ -d $dir && ! -L $dir && $(stat -c %u "$dir") = 0 ]]
    (( (8#$(stat -c %a "$dir") & 8#022) == 0 ))
done
exec 9<"$base"
flock -x 9
if [[ -e $dest || -L $dest ]]; then
    [[ -d $dest && ! -L $dest && $(stat -c '%u:%a' "$dest") = '0:755' ]]
    exec /usr/bin/python3 -IB "$src/mistral_chat.py" --verify "$dest"
fi
stage=$(mktemp -d "$base/.mistral-agent.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir "$stage/app" "$stage/home"
if [[ -z $cache ]]; then
    cache="$stage/wheels"
    mkdir "$cache"
    /usr/bin/python3 -Im venv "$stage/fetch"
    env -i HOME="$stage/home" PATH=/usr/bin:/bin LANG=C.UTF-8 PIP_CONFIG_FILE=/dev/null \
        "$stage/fetch/bin/python" -Im pip --isolated download --disable-pip-version-check \
        --quiet --only-binary=:all: --no-deps --require-hashes --dest "$cache" \
        --index-url https://pypi.org/simple -r "$src/mistral-chat-requirements.lock"
fi
/usr/bin/python3 -IB "$src/mistral_chat.py" --extract "$cache" "$stage/app"
/usr/bin/python3 -IB "$src/mistral_chat.py" --verify "$stage/app"
chmod 0755 "$stage/app"
mv -T -- "$stage/app" "$dest"
