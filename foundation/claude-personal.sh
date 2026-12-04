#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Launch the vendor UI for the local user. Never broker its login or stdout.
set -eu
umask 077
if [[ $# != 0 || ! -t 0 || ! -t 1 || $EUID = 0 ]]; then
    echo 'Open this command in your personal, non-root Ubuntu terminal.' >&2
    exit 2
fi
package=$(cd -- "$(dirname -- "$0")" && pwd -P)
/usr/bin/python3 -IB -c 'import sys
sys.path.insert(0,sys.argv[1])
import claude_native
sys.exit(0 if claude_native.installed() else "The verified Claude Code installation is unavailable.")' "$package"
refuse() {
    echo "$1" >&2
    exit 1
}
# The home directory comes from the account database, never from environment variables.
home=$(getent passwd "$EUID" | cut -d: -f6)
[[ $home == /* ]] || refuse 'The home directory of this Ubuntu account is unavailable.'
durable() {
    case $(stat -f -c %T -- "$1") in
        ext2/ext3|xfs|btrfs|zfs) return 0 ;;
        *) return 1 ;;
    esac
}
# A real directory of this account (never a link) without the given permission bits.
owned() {
    local info
    [[ -d $1 && ! -L $1 ]] || return 1
    info=$(stat -c '%u:%a' -- "$1") || return 1
    [[ ${info%%:*} == "$EUID" ]] && (( (8#${info#*:} & $2) == 0 ))
}
durable "$home" || refuse 'The home directory of this Ubuntu account must be on a persistent local disk.'
personal=$home/.local/state/redimo-nexus/claude-personal
for part in "$home:022" "$home/.local:022" "$home/.local/state:022" "$home/.local/state/redimo-nexus:077" \
        "$personal:077" "$personal/config:077" "$personal/work:077" "$personal/tmp:077"; do
    folder=${part%:*}
    [[ $folder == "$home" || -e $folder || -L $folder ]] || mkdir -m 700 -- "$folder"
    owned "$folder" "8#${part##*:}" || refuse 'The personal Claude profile has an unexpected owner, type or mode.'
done
# Every level, also the directory passed as CLAUDE_CONFIG_DIR, must be on a persistent local disk.
for folder in "$home/.local" "$home/.local/state" "$home/.local/state/redimo-nexus" "$personal" \
        "$personal/config" "$personal/work" "$personal/tmp"; do
    durable "$folder" || refuse 'The home directory of this Ubuntu account must be on a persistent local disk.'
done
# The application keeps its own sign-in in config/. It stays for the next start; this script never
# reads, copies or removes it. Each start has its own temporary directory, removed at the end, so a
# concurrent session keeps its temporary files.
run=$(mktemp -d -- "$personal/tmp/run.XXXXXXXX")
trap 'find "$run" -delete' EXIT
cd "$personal/work"
# The unmodified app owns its interactive terminal, sign-in choices and credentials.
# A fresh process environment prevents accidental use of the caller's API/cloud billing.
env -i HOME="$personal" CLAUDE_CONFIG_DIR="$personal/config" TMPDIR="$run" \
    PATH=/usr/bin:/bin LANG=C.UTF-8 TERM="${TERM:-xterm}" \
    /opt/redimo-nexus-claude/claude
