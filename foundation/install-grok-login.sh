#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Root only. Installation step of R6a.2 on an existing installation; setup-ubuntu.sh does the same on a clean one.
# Creates the system group nexus-grok-login (idempotent) before the units that name it in SupplementaryGroups= are
# installed, then installs the console unit and the Grok launcher unit of this release exactly as SHA256SUMS lists
# them. Run it from the unpacked, verified release before nexus_upgrade.py apply --system-installed. It reloads
# systemd and restarts nothing: the release switch restarts the console. Without the group the units fail to start.
set -euo pipefail
[[ $EUID = 0 ]] || { echo "Run as root." >&2; exit 2; }
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
units=(redimo-nexus.service redimo-nexus-grok-bridge-launcher.service)
for unit in "${units[@]}"; do
    want=$(awk -v n="$unit" '$2 == n {print $1}' SHA256SUMS)
    [[ $want =~ ^[0-9a-f]{64}$ ]] || { echo "$unit is not listed in SHA256SUMS." >&2; exit 3; }
    got=$(sha256sum -- "$unit"); [[ ${got%% *} = "$want" ]] || { echo "$unit differs from SHA256SUMS." >&2; exit 3; }
done
getent group nexus-grok-login >/dev/null || groupadd --system nexus-grok-login
for unit in "${units[@]}"; do install -m 0644 -- "$unit" "/etc/systemd/system/$unit"; done
systemctl daemon-reload
echo "nexus-grok-login gid $(getent group nexus-grok-login | cut -d: -f3); units installed: ${units[*]}"