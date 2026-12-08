#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
[[ $# == 0 ]]
exec /usr/bin/python3 -IB "$(dirname -- "$0")/antigravity_native.py" --install
