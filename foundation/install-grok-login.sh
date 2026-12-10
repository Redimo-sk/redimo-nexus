#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Root only. Installation step of R6a.2 on an existing installation; setup-ubuntu.sh does the same on a clean one.
# Creates the system group nexus-grok-login and the launcher's registrar account nexus-grok-bridge-registrar
# (bridge-accounts.sh grok-registrar; both idempotent) and installs the Grok launcher unit exactly as SHA256SUMS
# lists it. MariaDB must run and carry the Grok bridge procedures (unit 0075); otherwise nothing changes. Run it from the unpacked, verified release before nexus_upgrade.py apply --system-installed.
# redimo-nexus.service is a Git panel unit: nexus_upgrade.py installs it itself (install-project-repository.sh
# --prepare, with --project-repository-proof) and puts the prior one back on a rollback, so this step leaves it to
# the controller. The first version of this step installed it as well; when the installed copy is this release's
# and differs from the current release's, the current release's copy (checked against that release's SHA256SUMS)
# is put back, so the controller finds the units of the prior release. Any other copy is refused before anything
# changes. It reloads systemd and restarts nothing; the controller starts the services.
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
verify "$here" bridge-accounts.sh
db() { /usr/bin/mariadb --no-defaults --protocol=socket -N -B "$@"; }
procs=$(db -e "SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = 'nexus' AND ROUTINE_NAME IN
               ('bridge_grok_context', 'bridge_register_grok', 'bridge_minimal_principal')" 2>/dev/null) ||
    { echo "MariaDB is not reachable over its socket: start it first. Nothing changed." >&2; exit 5; }
[[ $procs = 3 ]] || { echo "The database lacks the Grok bridge procedures (unit 0075). Nothing changed." >&2; exit 5; }
# Every check comes before the first change: a refusal changes nothing.
[[ -f $units/$main && ! -L $units/$main ]] || { echo "$units/$main is missing or not a regular file." >&2; exit 4; }
current=$(readlink -f -- /opt/redimo-nexus/current || true)
[[ -n $current && -d $current && -f $current/SHA256SUMS ]] || { echo "No current release under /opt/redimo-nexus." >&2; exit 4; }
verify "$current" "$main"
restore=
if cmp -s -- "$current/$main" "$units/$main"; then
    :   # the current release's unit: the state the controller expects
elif cmp -s -- "$main" "$units/$main"; then
    restore=$current/$main   # this release's unit, installed by the first version of this step
else
    echo "$units/$main is neither this release's nor the current release's copy: nothing changed." >&2; exit 4
fi
getent group nexus-grok-login >/dev/null || groupadd --system nexus-grok-login
bash "$here/bridge-accounts.sh" grok-registrar
install -m 0644 -o root -g root -- "$launcher" "$units/$launcher"
if [[ -n $restore ]]; then
    install -m 0644 -o root -g root -- "$restore" "$units/$main"
    echo "$main: the current release's copy is back in place for the controller."
fi
systemctl daemon-reload
echo "nexus-grok-login gid $(getent group nexus-grok-login | cut -d: -f3); account nexus-grok-bridge-registrar uid $(id -u nexus-grok-bridge-registrar); unit installed: $launcher"
