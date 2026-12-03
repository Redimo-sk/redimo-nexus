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
runtime=/run/user/$EUID
if [[ ! -d $runtime || -L $runtime || $(stat -c '%u:%a' -- "$runtime") != "$EUID:700" ||
      $(stat -f -c %T -- "$runtime") != tmpfs ]]; then
    echo 'A private, memory-backed user runtime directory is required. Sign in to Ubuntu with your own account.' >&2
    exit 1
fi
personal=$(mktemp -d -- "$runtime/nexus-claude.XXXXXXXX")
trap 'rm -rf -- "$personal"' EXIT
mkdir "$personal/work" "$personal/config" "$personal/tmp"
cd "$personal/work"
# The unmodified app owns its interactive terminal, sign-in choices and credentials.
# A fresh process environment prevents accidental use of the caller's API/cloud billing.
env -i HOME="$personal" CLAUDE_CONFIG_DIR="$personal/config" TMPDIR="$personal/tmp" \
    PATH=/usr/bin:/bin LANG=C.UTF-8 TERM="${TERM:-xterm}" \
    /opt/redimo-nexus-claude/claude
