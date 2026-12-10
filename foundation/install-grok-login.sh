#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Root only. Installation step of R6a.2 on an existing installation; setup-ubuntu.sh does the same on a clean one.
# Creates the system group nexus-grok-login (idempotent) and installs the Grok launcher unit exactly as SHA256SUMS
# lists it. Run it from the unpacked, verified release before nexus_upgrade.py apply --system-installed.
# redimo-nexus.service is a Git panel unit: nexus_upgrade.py installs it itself (install-project-repository.sh
# --prepare, with --project-repository-proof) and puts the prior one back on a rollback, so this step leaves it to
# the controller. The first version of this step installed it as well; when the installed copy is this release's
# and differs from the current release's, the current release's copy (checked against that release's SHA256SUMS)
# is put back, so the controller finds the units of the prior release. Any other copy is left as it is (the
# controller refuses it). It reloads systemd and restarts nothing; the controller starts the services.
set -euo pipefail
[[ $EUID = 0 ]] || { echo "Run as root." >&2; exit 2; }
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
here=$PWD
units=/etc/systemd/system
launcher=redimo-nexus-grok-bridge-launcher.service
main=redimo-nexus.service
verify() {  # verify DIR NAME: the file is listed in DIR/SHA256SUMS and matches it
    local want got
    want=$(awk -v n="$2" '$2 == n {print $1}' "$1/SHA256SUMS")
    [[ $want =~ ^[0-9a-f]{64}$ ]] || { echo "$2 is not listed in $1/SHA256SUMS." >&2; exit 3; }
    got=$(sha256sum < "$1/$2"); [[ ${got%% *} = "$want" ]] || { echo "$1/$2 differs from its SHA256SUMS." >&2; exit 3; }
}
verify "$here" "$launcher"
verify "$here" "$main"
restore=
if [[ -f $units/$main && ! -L $units/$main ]] && cmp -s -- "$main" "$units/$main"; then
    current=$(readlink -f -- /opt/redimo-nexus/current || true)
    if [[ -n $current && -d $current && $current != "$here" ]]; then
        verify "$current" "$main"
        cmp -s -- "$current/$main" "$units/$main" || restore=$current/$main
    fi
fi
getent group nexus-grok-login >/dev/null || groupadd --system nexus-grok-login
install -m 0644 -o root -g root -- "$launcher" "$units/$launcher"
if [[ -n $restore ]]; then
    install -m 0644 -o root -g root -- "$restore" "$units/$main"
    echo "$main: the current release's copy is back in place for the controller."
fi
systemctl daemon-reload
echo "nexus-grok-login gid $(getent group nexus-grok-login | cut -d: -f3); unit installed: $launcher"