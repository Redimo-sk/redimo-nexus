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
[[ $# = 0 || ( $# = 1 && ( $mode = --verify-only || $mode = --defer-temporary-download ) ) ]]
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
fetch(){
    local code rc
    if code=$(curl -q --proto '=https' --proto-redir '=https' -fsSL --connect-timeout 15 --max-time 300 \
            --retry 2 --retry-max-time 300 --write-out '%{http_code}' --output "$2" "$1"); then
        return 0
    else
        rc=$?
    fi
    if [[ $mode = --defer-temporary-download ]]; then
        case "$rc:$code" in
            6:*|7:*|18:*|28:*|56:*|22:408|22:429|22:5[0-9][0-9])
                echo 'Claude Code sa zatiaľ nepodarilo stiahnuť. Inštalácia jadra pokračuje. V sprievodcovi pripojením pri Claude môžeš prípravu aplikácie zopakovať.' >&2
                exit 0 ;;
        esac
    fi
    echo 'Stiahnutie overeného balíka Claude Code zlyhalo.' >&2
    exit "$rc"
}
fetch "$base/keys/claude-code.asc" key.asc
gpg --batch --import key.asc >/dev/null 2>&1
fetch "$base/claude-code-releases/$version/manifest.json" manifest
fetch "$base/claude-code-releases/$version/manifest.json.sig" signature
gpg --batch --status-fd=1 --verify signature manifest >status
awk -v fp="$fingerprint" '$2=="VALIDSIG" && $NF==fp { valid=1 } END { exit !valid }' status
python3 -I - "$version" "$expected" <<'PY'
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
# Installation verifies the executable without submitting a prompt or initiating login.
if [[ $mode != --verify-only ]]; then
 next=$(mktemp "$dest/.claude.XXXXXXXX")
 trap 'rm -rf -- "$tmp"; rm -f -- "$next"' EXIT
 install -o root -g root -m 0755 claude "$next"
 ln -T -- "$next" "$dest/claude"
fi
echo "Verified Anthropic Claude Code $version (linux-x64)."
