#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
cd "$(dirname "$0")/.."
exec unshare --net bash -eu -c '
    ip link set lo up
    ip addr add 192.168.241.8/24 dev lo  # check-public: allow private-ip (isolated network namespace fixture)
    ip addr add 192.168.241.9/32 dev lo  # check-public: allow private-ip (second LAN client fixture)
    ip addr add 100.64.0.7/32 dev lo  # check-public: allow private-ip (VPN peer fixture, RFC 6598)
    ip addr add 100.64.0.8/32 dev lo  # check-public: allow private-ip (second VPN peer fixture, RFC 6598)
    ip addr add 100.64.0.9/32 dev lo  # check-public: allow private-ip (other VPN address fixture, RFC 6598)
    exec python3 -B tools/test_terminal_port.py
'
