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
# The mode is kept in /etc/redimo-nexus/k9-credential-mode, exactly "ecosystem" or "product" and a newline: a run
# without a flag (setup-ubuntu.sh on every installation step) keeps the mode the installation has; product only for a
# new installation (no mode file and no credential drop-in). Any other content of the mode file stops every run
# except --remove before any change. The mode file is written only after systemd-analyze verify accepted the units,
# so a refused run leaves it byte for byte as it was (or absent). The calls by the state found:
#   call          mode file valid          no mode file, no drop-in   drop-in without a mode file
#   (no flag)     keeps the recorded mode  product                    stops, nothing changed
#   --ecosystem   ecosystem                ecosystem                  ecosystem only if the drop-in is byte for byte
#   --product     product                  product                    the release drop-in of that mode, else stops
#   --units       units only, mode kept    units only, no mode file   stops, nothing changed
#   --remove      removes the units; the mode file and its content are not read
# A stop names the explicit --ecosystem or --product run. After the reload the broker's credential is read back
# from systemd itself (D-Bus), not from a file: the run fails unless systemd holds the credential of the mode.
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
    '') mode= ;;
    *) echo "$usage" >&2; exit 2 ;;
esac
# The recorded mode (Codex R7 24e4ac10, finding 3): a damaged or incomplete mode file never turns an ecosystem
# installation into a product one or the reverse; the run stops before any change and says so.
recorded=
if [[ $mode != remove && -e $marker ]]; then
    if printf 'ecosystem\n' | cmp -s - "$marker"; then
        recorded=ecosystem
    elif printf 'product\n' | cmp -s - "$marker"; then
        recorded=product
    else
        echo "K9: $marker is not \"ecosystem\" or \"product\" and a newline; nothing was changed." >&2
        exit 1
    fi
fi
# A drop-in without a mode file (Codex R7 07c0c52, F3), the same for every call except --remove: only an explicit
# --ecosystem or --product whose release drop-in is byte for byte the installed one records the missing mode; a run
# without a flag, --units or the other mode stops before any change.
if [[ $mode != remove && -z $recorded && ( -e $dropin/credential.conf || -L $dropin/credential.conf ) ]]; then
    case $mode in
        ecosystem|product)
            if [[ -L $dropin || -L $dropin/credential.conf || ! -f redimo-nexus-k9-credential-$mode.conf ]] \
               || ! cmp -s -- "redimo-nexus-k9-credential-$mode.conf" "$dropin/credential.conf"; then
                echo "K9: the credential drop-in exists without $marker and is not the $mode drop-in of this release; nothing was changed." >&2
                exit 1
            fi ;;
        *)
            echo "K9: the credential drop-in exists without $marker; nothing was changed (run install-k9.sh <socket> --ecosystem or --product, the mode whose drop-in is installed)." >&2
            exit 1 ;;
    esac
fi
if [[ -z $mode ]]; then
    mode=${recorded:-product}
fi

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

# Service accounts nexus-k9 and nxv-<provider>: system accounts with the home /nonexistent (none is created), the
# shell /usr/sbin/nologin and their own primary group, in no other group. nexus-k9-workers (the group of readers.sock)
# comes only from SupplementaryGroups= of the broker and worker units: an earlier release made the accounts static
# members of it, and this run takes that membership away. An existing account that differs in anything else stops
# the run before any change; a repeated run changes no account file.
names=(nexus-k9)
for provider in $providers; do names+=("nxv-$provider"); done
for name in "${names[@]}"; do
    entry=$(getent passwd "$name") || continue
    IFS=: read -r _ _ _ gid _ home shell <<< "$entry"
    own=$(getent group "$name" | cut -d: -f3) || own=
    [[ $home = /nonexistent && $shell = /usr/sbin/nologin && -n $own && $gid = "$own" ]] \
        || { echo "K9: the account $name needs the home /nonexistent, the shell /usr/sbin/nologin and the group $name; nothing was changed." >&2; exit 1; }
    for group in $(id -Gn -- "$name"); do
        [[ $group = "$name" || $group = nexus-k9-workers ]] \
            || { echo "K9: the account $name is a member of $group; nothing was changed." >&2; exit 1; }
    done
done
getent group nexus-k9-workers >/dev/null || groupadd --system nexus-k9-workers
for name in "${names[@]}"; do
    getent group "$name" >/dev/null || groupadd --system "$name"
    getent passwd "$name" >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$name" "$name"
    members=$(getent group nexus-k9-workers | cut -d: -f4)
    [[ ,$members, != *,"$name",* ]] || gpasswd -d "$name" nexus-k9-workers > /dev/null
    [[ $(id -Gn -- "$name") = "$name" ]] || { echo "K9: the account $name is in another group than $name." >&2; exit 1; }
done

# Install the units and (not with --units) the drop-in; keep the previous copies until systemd-analyze verify
# accepted the new ones.
previous=$(mktemp -d /run/redimo-nexus-k9-install.XXXXXX)
trap 'rm -rf -- "$previous"' EXIT
dropin_changed=no
[[ $mode = units ]] || cmp -s -- "redimo-nexus-k9-credential-$mode.conf" "$dropin/credential.conf" || dropin_changed=yes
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
# The mode file only after the verification (Codex R7 07c0c52, F4): a refused run leaves it as it was, or absent.
if [[ $mode != units ]]; then
    install -d -o root -g root -m 0755 "$config" "$adapters"
    rm -f -- "$marker.new"
    echo "$mode" > "$marker.new"
    chmod 0644 "$marker.new"
    mv -f -T -- "$marker.new" "$marker"
fi
if [[ $mode = units ]]; then
    systemctl daemon-reload
    echo 'K9: units installed and verified, nothing enabled; after nexus_upgrade.py apply run install-k9.sh once more.'
    exit 0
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
# The mode as systemd holds it (Codex R7 24e4ac10, finding 4): after the reload the manager's own configuration of
# the broker must name the credential of this mode and no other. systemctl show prints these properties as
# [unprintable], so they are read over D-Bus.
case $mode in
    ecosystem) credential=/run/redimo-nexus-k9-cred/k9-broker-token
               want=$'a(ss) 1 "k9-broker-token" "'$credential$'"\na(ss) 0' ;;
    product) credential=/etc/redimo-nexus/credentials/k9-broker-token.cred
             want=$'a(ss) 0\na(ss) 1 "k9-broker-token" "'$credential'"' ;;
esac
unit=$(busctl call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager LoadUnit s \
       redimo-nexus-k9.service | awk '$1 == "o" {print $2}' | tr -d '"')
held=$(busctl get-property org.freedesktop.systemd1 "$unit" org.freedesktop.systemd1.Service LoadCredential \
       LoadCredentialEncrypted)
[[ $held = "$want" ]] || { echo "K9: after the reload systemd does not hold the $mode credential of the broker." >&2; exit 1; }
echo "K9: systemd holds the $mode credential of the broker."

systemctl enable --now redimo-nexus-k9-lease-files.socket redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket
for provider in $providers; do systemctl enable --now "redimo-nexus-k9-worker@$provider.socket"; done
systemctl enable redimo-nexus-k9.service
if [[ -f $credential ]]; then
    systemctl reset-failed redimo-nexus-k9.service 2>/dev/null || true
    systemctl restart redimo-nexus-k9.service
    systemctl is-active --quiet redimo-nexus-k9.service
elif [[ $dropin_changed = yes ]] && systemctl is-active --quiet redimo-nexus-k9.service; then
    # A broker still running with the credential of the previous mode stops; it starts once its credential exists.
    systemctl stop redimo-nexus-k9.service
    echo "K9: the broker was stopped: the credential drop-in changed to $mode and its credential is not there yet."
fi
echo "K9: installed (providers: ${providers:-none}; broker credential: $mode)."
