#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 077
version=2.1.331
expected=4c00839cf46beb2b38ec310105f2d538f7f9321fe46c636299b74bcab94626b1
fingerprint=31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE
base=https://downloads.claude.ai
[[ $(uname -sm) = 'Linux x86_64' ]]
mode=${1:-}
[[ $# = 0 || ( $# = 1 && $mode = --verify-only ) ]]
if [[ $mode != --verify-only ]]; then
    [[ $EUID = 0 ]]
    dest=/opt/redimo-nexus-claude
    [[ ! -L $dest ]]
    if [[ -d $dest ]]; then [[ $(stat -c '%u:%a' "$dest") = 0:755 ]]; else install -d -o root -g root -m 0755 "$dest"; fi
    if [[ -e $dest/claude || -L $dest/claude ]]; then
        [[ ! -L $dest/claude && -f $dest/claude && $(stat -c '%u:%a' "$dest/claude") = 0:755 ]]
        printf '%s  %s\n' "$expected" "$dest/claude" | sha256sum --strict -c -
        exit
    fi
fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
export GNUPGHOME="$tmp/keyring"
mkdir -m 700 "$GNUPGHOME" "$tmp/home"
fetch(){ curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 --output "$2" "$1"; }
fetch "$base/keys/claude-code.asc" key.asc
gpg --batch --import key.asc >/dev/null 2>&1
fetch "$base/claude-code-releases/$version/manifest.json" manifest
fetch "$base/claude-code-releases/$version/manifest.json.sig" signature
gpg --batch --status-fd=1 --verify signature manifest >status
awk -v fp="$fingerprint" '$2=="VALIDSIG" && $NF==fp { valid=1 } END { exit !valid }' status
python3 - "$version" "$expected" <<'PY'
import json,sys
with open('manifest') as stream: manifest=json.load(stream)
item=manifest['platforms']['linux-x64']
assert manifest['version']==sys.argv[1] and item['checksum']==sys.argv[2] and item['binary']=='claude'
PY
fetch "$base/claude-code-releases/$version/linux-x64/claude" claude
printf '%s  claude\n' "$expected" | sha256sum --strict -c -
chmod 0755 claude
clean(){ env -i HOME="$tmp/home" PATH=/usr/bin:/bin DISABLE_UPDATES=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 ./claude "$@"; }
[[ $(clean --version) = "$version (Claude Code)" ]]
clean --help >help
for flag in --bare --tools --strict-mcp-config --no-session-persistence --max-budget-usd --disable-slash-commands; do grep -q -- "$flag" help; done
# A missing-account response proves the complete invocation passed argument parsing.
set +e
printf 'OK\n' | clean -p --bare --model claude-sonnet-4-6 --tools '' --disable-slash-commands \
    --permission-mode dontAsk --strict-mcp-config --mcp-config '{"mcpServers":{}}' \
    --setting-sources '' --no-session-persistence --max-turns 1 --max-budget-usd 0.10 \
    --output-format json >unauthenticated.json 2>/dev/null
code=$?
set -e
[[ $code != 0 ]]
python3 - <<'PY'
import json
with open('unauthenticated.json') as stream: result=json.load(stream)
assert result['type']=='result' and result['is_error'] is True
assert any(text in str(result.get('result','')).lower() for text in ('log in','login','authentication','api key','logged in','credentials'))
PY
if [[ $mode != --verify-only ]]; then
 next=$(mktemp "$dest/.claude.XXXXXXXX")
 trap 'rm -rf -- "$tmp"; rm -f -- "$next"' EXIT
 install -o root -g root -m 0755 claude "$next"
 ln -T -- "$next" "$dest/claude"
fi
echo "Verified Anthropic Claude Code $version (linux-x64)."
