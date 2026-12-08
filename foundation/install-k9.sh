#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# K9 (API-key accounts in the Nexus vault): service accounts, units, adapters and the MariaDB login. Idempotent.
# New installations and ordinary updates use only the local encrypted systemd credential.
# A historical marker or other credential configuration is preserved and requires a separate maintenance
# action (k9-product.py migrate --expect-cluster-id ID). --units prepares units only. --remove is explicit.
# Check the effective systemd credential before enabling units and record the mode as soon as systemd holds it.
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
# without --units completes the installation using the local product credential.
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")"
usage='usage: install-k9.sh <mariadb socket> [--product|--units|--remove]'
socket=${1:?$usage}
[[ $EUID = 0 ]] || { echo 'K9: root required.' >&2; exit 2; }
config=/etc/redimo-nexus
adapters=$config/k9-adapters
marker=$config/k9-credential-mode
units=/etc/systemd/system
dropin=$units/redimo-nexus-k9.service.d
[[ ! -L $config && ! -L $adapters && ! -L $marker ]] || { echo 'K9: configuration path is a link.' >&2; exit 1; }
[[ $# -le 2 ]] || { echo "$usage" >&2; exit 2; }
exec 8<"$units"
flock -xn 8 || { echo "K9: another configuration change is running." >&2; exit 1; }
case ${2:-} in
    --ecosystem) echo 'K9: external broker credentials are not supported; no change.' >&2; exit 1 ;;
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
        echo 'K9: existing external mode preserved. Migrate with k9-product.py in a controlled maintenance window.' >&2
        exit 1
    elif printf 'product\n' | cmp -s - "$marker"; then
        recorded=product
    else
        echo "K9: $marker is not \"ecosystem\" or \"product\" and a newline; nothing was changed." >&2
        exit 1
    fi
fi
[[ ! -L $dropin && ! -L $dropin/credential.conf ]] || { echo 'K9: the credential drop-in is a link.' >&2; exit 1; }
# A drop-in without a marker can only be adopted with explicit --product and an exact match.
if [[ $mode != remove && -z $recorded && ( -e $dropin/credential.conf || -L $dropin/credential.conf ) ]]; then
    case $mode in
        product)
            if [[ -L $dropin || -L $dropin/credential.conf || ! -f redimo-nexus-k9-credential-$mode.conf ]] \
               || ! cmp -s -- "redimo-nexus-k9-credential-$mode.conf" "$dropin/credential.conf"; then
                echo "K9: the credential drop-in exists without $marker and is not the $mode drop-in of this release; nothing was changed." >&2
                exit 1
            fi ;;
        *)
            echo "K9: drop-in without a marker. Verify its origin; only an exact product drop-in can be adopted with --product." >&2
            exit 1 ;;
    esac
fi
if [[ -z $mode ]]; then
    mode=${recorded:-product}
fi
# The directives of a drop-in are its lines without blank lines and comments (R7 of b8b6d80, finding N1). Under the
# product marker the product drop-in of an earlier release (the same directives, other comments) is replaced by
# the one of this release (not by --units); any other drop-in stays and stops the run.
directives() { sed -e '/^[[:space:]]*$/d' -e '/^[[:space:]]*[#;]/d' -- "$1"; }
if [[ $mode != remove && -e $dropin/credential.conf ]] && ! cmp -s -- redimo-nexus-k9-credential-product.conf "$dropin/credential.conf"; then
    if [[ $recorded = product && -f $dropin/credential.conf \
          && $(directives "$dropin/credential.conf") = "$(directives redimo-nexus-k9-credential-product.conf)" ]]; then
        [[ $mode = units ]] || echo 'K9: the product credential drop-in of an earlier release is replaced by the one of this release.'
    else
        echo 'K9: unexpected credential drop-in preserved. Inspect the migration state before proceeding.' >&2
        exit 1
    fi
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

# Nothing changes before every unit is verified against the release. Each installed copy is checked against the same
# line again (R7 of 1ff6e37, finding N3: a file of the release tree may change between the check and the copy).
[[ -f SHA256SUMS && ! -L SHA256SUMS ]] || { echo 'K9: the release has no SHA256SUMS.' >&2; exit 1; }
declare -A release_sum
for file in "${release_units[@]}"; do
    want=$(awk -v name="$file" '$2 == name {print $1}' SHA256SUMS)
    [[ $want =~ ^[0-9a-f]{64}$ ]] || { echo "K9: $file has no single line in SHA256SUMS." >&2; exit 1; }
    [[ -f $file && ! -L $file && $(sha256sum < "$file" | cut -d' ' -f1) = "$want" ]] \
        || { echo "K9: $file differs from SHA256SUMS." >&2; exit 1; }
    release_sum[$file]=$want
    target=$units/$(installed_as "$file")
    [[ ! -L $target && ( ! -e $target || -f $target ) ]] || { echo "K9: $target is not a regular file." >&2; exit 1; }
done
for file in redimo-nexus-k9-worker.service redimo-nexus-k9-worker.socket; do
    [[ ! -e $units/$file && ! -L $units/$file ]] \
        || { echo "K9: $units/$file must not exist (the worker template is installed with @)." >&2; exit 1; }
done
# Adapters are released as k9-adapter-<method>.py, which the standalone gate of the release reads as Python, and
# installed as /etc/redimo-nexus/k9-adapters/<method>. Any other k9-adapter-* member, and an adapter without its one
# matching line in SHA256SUMS, stops the run here (a refused name is printed escaped). Only the adapters checked here
# are installed below, each from a copy checked against the same line (R7 of 1ff6e37, finding N3).
declare -A adapter_sum
for adapter in k9-adapter-*; do
    [[ -e $adapter || -L $adapter ]] || continue
    if [[ ! $adapter =~ ^k9-adapter-[a-z0-9_]+\.py$ || ! -f $adapter || -L $adapter ]]; then
        printf 'K9: %q is not a regular file named k9-adapter-<method>.py; nothing was changed.\n' "$adapter" >&2
        exit 1
    fi
    want=$(awk -v name="$adapter" '$2 == name {print $1}' SHA256SUMS)
    [[ $want =~ ^[0-9a-f]{64}$ && $(sha256sum < "$adapter" | cut -d' ' -f1) = "$want" ]] \
        || { echo "K9: $adapter has no single matching line in SHA256SUMS; nothing was changed." >&2; exit 1; }
    adapter_sum[$adapter]=$want
done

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
staged=
trap 'rm -rf -- "$previous"; [[ -z $staged ]] || rm -f -- "$staged"' EXIT
dropin_changed=no
[[ $mode = units ]] || cmp -s -- "redimo-nexus-k9-credential-$mode.conf" "$dropin/credential.conf" || dropin_changed=yes
targets=()
for file in "${release_units[@]}"; do targets+=("$units/$(installed_as "$file")"); done
[[ $mode = units ]] || targets+=("$dropin/credential.conf")
for target in "${targets[@]}"; do
    [[ ! -f $target ]] || cp -p -- "$target" "$previous/$(basename -- "$target")"
done
# The previous copies back (or none where there was none), without a reload.
restore() {
    local target
    for target in "${targets[@]}"; do
        if [[ -f $previous/$(basename -- "$target") ]]; then
            install -o root -g root -m 0644 "$previous/$(basename -- "$target")" "$target"
        else
            rm -f -- "$target"
        fi
    done
}
for file in "${release_units[@]}"; do
    target=$units/$(installed_as "$file")
    install -o root -g root -m 0644 "$file" "$target"
    if [[ $(sha256sum < "$target" | cut -d' ' -f1) != "${release_sum[$file]}" ]]; then
        restore
        echo "K9: $target differs from SHA256SUMS after the copy; the previous units are back, nothing was reloaded." >&2
        exit 1
    fi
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
    restore
    echo 'K9: systemd-analyze verify refused the units; the previous units are back, nothing was reloaded.' >&2
    exit 1
fi
if [[ $mode = units ]]; then
    systemctl daemon-reload
    echo 'K9: units installed and verified, nothing enabled; after nexus_upgrade.py apply run install-k9.sh once more.'
    exit 0
fi

install -d -o root -g root -m 0755 "$config" "$adapters"

# The Kimi worker needs only the validated nonsecret installation UUID (step of Kimi 5cc260eb, carried onto this
# installer; the adapter was checked above). Preserve the original root:nexus-owners permissions of the source and
# never grant the worker owner-group membership.
if [[ -f k9-adapter-kimi_vault_api.py && -f /opt/redimo-nexus-kimi/kimi ]]; then
    source_id=/opt/redimo-nexus-kimi/device_id
    target_id=$config/k9-kimi-device-id
    [[ ! -L $source_id && $(stat -c '%u:%G:%a:%s' "$source_id") = 0:nexus-owners:640:36 ]]
    LC_ALL=C grep -Exq '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}' "$source_id"
    [[ ! -L $target_id && ( ! -e $target_id || -f $target_id ) ]]
    install -o root -g nxv-kimi -m 0440 "$source_id" "$target_id"
fi

# Adapters (K9 runtime contract W2-W5) run only from this root-owned directory, installed without the .py suffix.
# Each adapter checked above is copied into the directory under a temporary name, the copy is checked against its
# line in SHA256SUMS, and only that copy is renamed into place (R7 of 1ff6e37, finding N3).
for adapter in "${!adapter_sum[@]}"; do
    method=${adapter#k9-adapter-}
    staged=$(mktemp "$adapters/.k9-adapter.XXXXXX")
    install -o root -g root -m 0755 "$adapter" "$staged"
    [[ $(sha256sum < "$staged" | cut -d' ' -f1) = "${adapter_sum[$adapter]}" ]] \
        || { echo "K9: $adapter changed after its check; it was not installed." >&2; exit 1; }
    mv -f -T -- "$staged" "$adapters/${method%.py}"
    staged=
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
    product) credential=/etc/redimo-nexus/credentials/k9-broker-token.cred
             want=$'a(ss) 0\na(ss) 1 "k9-broker-token" "'$credential'"' ;;
esac
unit=$(busctl call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager LoadUnit s \
       redimo-nexus-k9.service | awk '$1 == "o" {print $2}' | tr -d '"')
held=$(busctl get-property org.freedesktop.systemd1 "$unit" org.freedesktop.systemd1.Service LoadCredential \
       LoadCredentialEncrypted)
[[ $held = "$want" ]] || { echo "K9: after the reload systemd does not hold the $mode credential of the broker." >&2; exit 1; }
echo "K9: systemd holds the $mode credential of the broker."
# The mode is recorded as soon as systemd holds its credential (R7 of b8b6d80, finding N4): a socket or broker step
# that fails below leaves the recorded mode, so a plain rerun after the cause is fixed completes the installation.
rm -f -- "$marker.new"
echo "$mode" > "$marker.new"
chmod 0644 "$marker.new"
mv -f -T -- "$marker.new" "$marker"

# Sockets and broker. The mode is already recorded, so a plain rerun after a fixed cause completes the installation.
# 1. The start limits of the broker and of every socket are reset first (R7 of 1ff6e37, finding N2): a socket that
#    stopped by its trigger limit, or failed with the start limit of the broker, would fail again as soon as a
#    waiting client activates a broker that still holds a failed start limit.
# 2. systemctl enable --now returns 0 even when a socket fails to start (systemd 255, K9 QA 8. 12. 2026, finding N1),
#    so every socket is enabled, started and then checked: a socket that is not active stops the run (for example a
#    missing SocketUser account).
# 3. With its credential (a non-empty regular file, as ConditionFileNotEmpty= of the unit reads it) the broker is
#    restarted and must keep running: active and running with the same main PID and restart count for six seconds,
#    longer than RestartSec=. systemctl returns 0 also for a start that the condition skipped, so the state is read,
#    not the exit status. Then every socket is checked again.
sockets=(redimo-nexus-k9-lease-files.socket redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket)
for provider in $providers; do sockets+=("redimo-nexus-k9-worker@$provider.socket"); done
broker=redimo-nexus-k9.service
sockets_active() {
    local name
    for name in "${sockets[@]}"; do
        systemctl is-active --quiet "$name" \
            || { echo "K9: $name is not active (see journalctl -u $name); the $mode mode is recorded, run install-k9.sh again once the cause is fixed." >&2; return 1; }
    done
}
broker_state() { systemctl show -p ActiveState -p SubState -p MainPID -p NRestarts "$broker" | LC_ALL=C sort; }
broker_running() {
    local first
    first=$(broker_state)
    grep -qx 'ActiveState=active' <<< "$first" && grep -qx 'SubState=running' <<< "$first" \
        && ! grep -qx 'MainPID=0' <<< "$first" || return 1
    for _ in 1 2 3 4 5 6; do
        sleep 1
        [[ $(broker_state) = "$first" ]] || return 1
    done
}
for name in "$broker" "${sockets[@]}"; do systemctl reset-failed "$name" 2>/dev/null || true; done
systemctl enable "${sockets[@]}"
systemctl start "${sockets[@]}" || true
sockets_active || exit 1
systemctl enable "$broker"
if [[ -f $credential && -s $credential ]]; then
    systemctl restart "$broker" || true
    if ! broker_running; then
        echo "K9: the broker does not keep running ($(systemctl show -p ActiveState -p SubState -p Result -p ConditionResult -p ExecMainStatus "$broker" | LC_ALL=C sort | tr '\n' ' ')); see journalctl -u $broker. The $mode mode is recorded, run install-k9.sh again once the cause is fixed." >&2
        exit 1
    fi
    sockets_active || exit 1
    echo 'K9: the broker keeps running and every K9 socket is active.'
elif [[ $dropin_changed = yes ]] && systemctl is-active --quiet "$broker"; then
    # A broker still running with the credential of the previous mode stops; it starts once its credential exists.
    systemctl stop "$broker"
    echo "K9: the broker was stopped: the credential drop-in changed to $mode and its credential is not there yet."
else
    echo 'K9: the broker credential is missing or empty, so the broker waits; after k9-admin.py provision run install-k9.sh again.'
fi
echo "K9: installed (providers: ${providers:-none}; broker credential: $mode)."
