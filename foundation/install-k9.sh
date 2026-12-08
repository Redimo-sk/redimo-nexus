#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# K9 (API-key accounts in the Nexus vault): service accounts, units, adapters and the MariaDB login. Idempotent.
# setup-ubuntu.sh runs it after the owner database (unit 0066 creates the role nexus_k9):
#   install-k9.sh <mariadb socket> [--ecosystem|--product]
#   install-k9.sh <mariadb socket> --units     (an upgrade, before nexus_upgrade.py apply: the units only)
#   install-k9.sh <mariadb socket> --remove    (the return to a release without K9)
# The broker starts once its credential exists. A product installation creates it in the vault owner step
# (k9-admin.py provision --store-credential /etc/redimo-nexus/credentials/k9-broker-token.cred); the ecosystem
# installation (VM 119) receives it from the .230 vault into /run/redimo-nexus-k9-cred after every restart.
# The mode is kept in /etc/redimo-nexus/k9-credential-mode: a run without a flag (setup-ubuntu.sh on every
# installation step) keeps the mode the installation has, product when it has none.
#
# Units: this script is the one step that installs the K9 units and the one that removes them (--remove). Release
# file names carry no "@", so the worker template is released as redimo-nexus-k9-worker.service and .socket and
# installed under the fixed names redimo-nexus-k9-worker@.service and .socket (the same mapping as INSTALLED_AS in
# nexus_upgrade.py); every other unit keeps its name. Nothing is derived from the input: each unit must match its
# line in the release's SHA256SUMS, each target must be a regular file or absent, a release name of the template
# must not be installed under its own name, and systemd-analyze verify checks the installed units before
# daemon-reload (on a failure the previous units are put back and nothing is reloaded).
# An upgrade to a release with K9 runs it twice. First --units, before nexus_upgrade.py apply --system-installed,
# whose plan compares the installed units with the release: the role nexus_k9 exists only after apply has run
# unit 0066, so this step creates the accounts, installs and verifies the units, reloads systemd and enables
# nothing; it leaves the mode file, the credential drop-in, the adapters and MariaDB alone. Then, after apply, a run
# without --units completes the installation (--ecosystem for the first K9 release on VM 119, later without a flag).
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")"
usage='usage: install-k9.sh <mariadb socket> [--ecosystem|--product|--units|--remove]'
socket=${1:?$usage}
[[ $EUID = 0 ]] || { echo 'K9: root required.' >&2; exit 2; }
config=/etc/redimo-nexus
adapters=$config/k9-adapters
marker=$config/k9-credential-mode
units=/etc/systemd/system
dropin=$units/redimo-nexus-k9.service.d
[[ ! -L $config && ! -L $adapters && ! -L $marker ]] || { echo 'K9: configuration path is a link.' >&2; exit 1; }
case ${2:-} in
    --ecosystem) mode=ecosystem ;;
    --product) mode=product ;;
    --units) mode=units ;;
    --remove) mode=remove ;;
    '') mode=product; if [[ -f $marker && $(< "$marker") = ecosystem ]]; then mode=ecosystem; fi ;;
    *) echo "$usage" >&2; exit 2 ;;
esac

# Release file -> installed unit, fixed.
release_units=(redimo-nexus-k9.service redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket
               redimo-nexus-k9-lease-files.socket redimo-nexus-k9-lease-files.service
               redimo-nexus-k9-worker.socket redimo-nexus-k9-worker.service)
installed_as() {
    case $1 in
        redimo-nexus-k9-worker.socket) echo redimo-nexus-k9-worker@.socket ;;
        redimo-nexus-k9-worker.service) echo redimo-nexus-k9-worker@.service ;;
        *) echo "$1" ;;
    esac
}
k9_units() { systemctl list-units --all --plain --no-legend --full 'redimo-nexus-k9*' | awk '{print $1}'; }

if [[ $mode = remove ]]; then
    # Stop every K9 unit, remove its enablement, the installed units and the credential drop-in, reload. Accounts,
    # adapters, the mode file and the MariaDB login stay (the data of a later return to K9).
    mapfile -t loaded < <(k9_units)
    ((${#loaded[@]} == 0)) || systemctl stop -- "${loaded[@]}"
    find "$units" -mindepth 2 -maxdepth 2 -path "$units/*.wants/redimo-nexus-k9*" -type l -delete
    for file in "${release_units[@]}"; do rm -f -- "$units/$(installed_as "$file")"; done
    rm -f -- "$dropin/credential.conf"
    [[ ! -d $dropin ]] || rmdir --ignore-fail-on-non-empty -- "$dropin"
    systemctl daemon-reload
    systemctl reset-failed 'redimo-nexus-k9*' || true
    left=$(k9_units)
    [[ -z $left ]] || { echo "K9: units still loaded after the removal: $(echo $left)" >&2; exit 1; }
    echo 'K9: units removed (accounts, adapters, the mode file and the MariaDB login kept).'
    exit 0
fi

# Nothing changes before every unit is verified against the release.
[[ -f SHA256SUMS && ! -L SHA256SUMS ]] || { echo 'K9: the release has no SHA256SUMS.' >&2; exit 1; }
for file in "${release_units[@]}"; do
    want=$(awk -v name="$file" '$2 == name {print $1}' SHA256SUMS)
    [[ $want =~ ^[0-9a-f]{64}$ ]] || { echo "K9: $file has no single line in SHA256SUMS." >&2; exit 1; }
    [[ -f $file && ! -L $file && $(sha256sum < "$file" | cut -d' ' -f1) = "$want" ]] \
        || { echo "K9: $file differs from SHA256SUMS." >&2; exit 1; }
    target=$units/$(installed_as "$file")
    [[ ! -L $target && ( ! -e $target || -f $target ) ]] || { echo "K9: $target is not a regular file." >&2; exit 1; }
done
for file in redimo-nexus-k9-worker.service redimo-nexus-k9-worker.socket; do
    [[ ! -e $units/$file && ! -L $units/$file ]] \
        || { echo "K9: $units/$file must not exist (the worker template is installed with @)." >&2; exit 1; }
done
[[ ! -L $dropin && ! -L $dropin/credential.conf ]] || { echo 'K9: the credential drop-in is a link.' >&2; exit 1; }
providers=$(/usr/bin/python3 -IB -c 'import sys
sys.path.insert(0, ".")
import k9_protocol as wire
print(" ".join(sorted({spec["provider"] for spec in wire.methods().values()})))')

getent group nexus-k9 >/dev/null || groupadd --system nexus-k9
getent passwd nexus-k9 >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid nexus-k9 nexus-k9
getent group nexus-k9-workers >/dev/null || groupadd --system nexus-k9-workers
usermod -aG nexus-k9-workers nexus-k9
for provider in $providers; do
    name=nxv-$provider
    getent group "$name" >/dev/null || groupadd --system "$name"
    getent passwd "$name" >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$name" "$name"
    [[ $(getent passwd "$name" | cut -d: -f7) = /usr/sbin/nologin ]] || { echo "K9: $name must use /usr/sbin/nologin." >&2; exit 1; }
    usermod -aG nexus-k9-workers "$name"
done

if [[ $mode != units ]]; then
    install -d -o root -g root -m 0755 "$config" "$adapters"
    rm -f -- "$marker.new"
    echo "$mode" > "$marker.new"
    chmod 0644 "$marker.new"
    mv -f -T -- "$marker.new" "$marker"
fi

# Install the units and (not with --units) the drop-in; keep the previous copies until systemd-analyze verify
# accepted the new ones.
previous=$(mktemp -d /run/redimo-nexus-k9-install.XXXXXX)
trap 'rm -rf -- "$previous"' EXIT
targets=()
for file in "${release_units[@]}"; do targets+=("$units/$(installed_as "$file")"); done
[[ $mode = units ]] || targets+=("$dropin/credential.conf")
for target in "${targets[@]}"; do
    [[ ! -f $target ]] || cp -p -- "$target" "$previous/$(basename -- "$target")"
done
for file in "${release_units[@]}"; do
    target=$units/$(installed_as "$file")
    install -o root -g root -m 0644 "$file" "$target"
    cmp -s -- "$file" "$target" || { echo "K9: $target differs from the release." >&2; exit 1; }
done
if [[ $mode != units ]]; then
    install -d -o root -g root -m 0755 "$dropin"
    install -o root -g root -m 0644 "redimo-nexus-k9-credential-$mode.conf" "$dropin/credential.conf"
fi
verify=()
for file in "${release_units[@]}"; do
    case $file in redimo-nexus-k9-worker.*) ;; *) verify+=("$units/$file") ;; esac
done
for provider in ${providers:-k9}; do
    verify+=("redimo-nexus-k9-worker@$provider.socket" "redimo-nexus-k9-worker@$provider.service")
done
if ! systemd-analyze verify --man=no -- "${verify[@]}"; then
    for target in "${targets[@]}"; do
        if [[ -f $previous/$(basename -- "$target") ]]; then
            install -o root -g root -m 0644 "$previous/$(basename -- "$target")" "$target"
        else
            rm -f -- "$target"
        fi
    done
    echo 'K9: systemd-analyze verify refused the units; the previous units are back, nothing was reloaded.' >&2
    exit 1
fi
if [[ $mode = units ]]; then
    systemctl daemon-reload
    echo 'K9: units installed and verified, nothing enabled; after nexus_upgrade.py apply run install-k9.sh once more.'
    exit 0
fi

# The Kimi worker needs only the validated nonsecret installation UUID. Preserve
# the original root:nexus-owners permissions and never grant the worker owner-group membership.
if [[ -f k9-adapter-kimi_vault_api && -f /opt/redimo-nexus-kimi/kimi ]]; then
    source_id=/opt/redimo-nexus-kimi/device_id
    target_id=$config/k9-kimi-device-id
    [[ ! -L $source_id && $(stat -c '%u:%G:%a:%s' "$source_id") = 0:nexus-owners:640:36 ]]
    LC_ALL=C grep -Exq '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}' "$source_id"
    [[ ! -L $target_id && ( ! -e $target_id || -f $target_id ) ]]
    install -o root -g nxv-kimi -m 0440 "$source_id" "$target_id"
fi

# Adapters (K9 runtime contract W2-W5) run only from this root-owned directory.
for adapter in k9-adapter-*; do
    [[ -f $adapter ]] || continue
    install -o root -g root -m 0755 "$adapter" "$adapters/${adapter#k9-adapter-}"
done

mariadb --no-defaults --socket="$socket" --user=root <<'SQL'
CREATE USER IF NOT EXISTS 'nexus-k9'@'localhost' IDENTIFIED VIA unix_socket;
GRANT nexus_k9 TO 'nexus-k9'@'localhost';
SET DEFAULT ROLE nexus_k9 FOR 'nexus-k9'@'localhost';
SQL

systemctl daemon-reload
systemctl enable --now redimo-nexus-k9-lease-files.socket redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket
for provider in $providers; do systemctl enable --now "redimo-nexus-k9-worker@$provider.socket"; done
systemctl enable redimo-nexus-k9.service
if [[ $mode = product && -f /etc/redimo-nexus/credentials/k9-broker-token.cred ]] || [[ $mode = ecosystem && -f /run/redimo-nexus-k9-cred/k9-broker-token ]]; then
    systemctl restart redimo-nexus-k9.service
    systemctl is-active --quiet redimo-nexus-k9.service
fi
echo "K9: installed (providers: ${providers:-none}; broker credential: $mode)."
