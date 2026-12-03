#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
cd "$(dirname "$0")/.."
exec unshare --net bash -eu -c '
    ip link set lo up
    ip addr add 192.168.241.8/24 dev lo  # check-public: allow private-ip (isolated network namespace fixture)
    exec python3 -B tools/test_terminal_port.py
'
