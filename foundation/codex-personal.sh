#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -eu
umask 077
package=$(cd -- "$(dirname -- "$0")" && pwd -P)
exec /usr/bin/python3 -IB -c 'import runpy,sys
sys.path.insert(0,sys.argv.pop(1));runpy.run_module("codex_personal",run_name="__main__")' "$package" "$@"
