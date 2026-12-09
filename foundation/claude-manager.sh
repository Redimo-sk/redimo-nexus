#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Open the manager's own Claude Code profile for the local user. Never broker its login or stdout.
set -eu
umask 077
offset=0
[[ ${1:-} != --connection ]] || offset=2
args=("$@")
action=${args[$offset]:-open}
if [[ $# -gt $((2+offset)) || $EUID = 0 || ( $action != status && $action != quota-statusline && ( ! -t 0 || ! -t 1 ) ) ]]; then
    echo 'Open this command in your personal, non-root Ubuntu terminal.' >&2
    exit 2
fi
package=$(cd -- "$(dirname -- "$0")" && pwd -P)
# The application replaces this process in a fresh environment and a profile that only this account can read.
exec /usr/bin/python3 -IB -c 'import sys
sys.path.insert(0,sys.argv[1])
import claude_manager
sys.exit(claude_manager.main(sys.argv[2:]))' "$package" "$@"
