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
# nexus_upgrade.py); every other unit keeps its name. Nothing is derived from the input: each unit and the credential
# drop-in must match its line in the release's SHA256SUMS, each target must be a regular file or absent, a release
# name of the template must not be installed under its own name, each file is copied under a temporary name and the
# copy is checked again (content, owner root:root and mode) before the checked copies are renamed onto the live names,
# and systemd-analyze verify checks the installed units before daemon-reload (on a failure, or when a signal stops the
# run, the previous units are put back the same way, as checked copies renamed into place, and nothing is reloaded;
# when one cannot be put back, the previous copies are kept and the run names their directory). The renames are one
# per file, not one transaction: a crash of the host between two of them leaves each live unit a complete file of the
# previous or of this release. Running install-k9.sh of the intended release again makes the set whole (the previous
# release for a return, --remove for a first installation), and it removes the temporary copies such a crash left.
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
# Temporary copies that a crash of the host left behind (a run that stopped between its copies and its renames;
# systemd ignores hidden names). The lock on $units keeps every other run out, so none belongs to a running one.
drop_leftovers() {
    find "$units" -maxdepth 1 -type f -name '.k9-unit.*' -delete
    [[ ! -d $dropin ]] || find "$dropin" -maxdepth 1 -type f -name '.k9-dropin.*' -delete
    [[ ! -d $adapters ]] || find "$adapters" -maxdepth 1 -type f -name '.k9-adapter.*' -delete
}

if [[ $mode = remove ]]; then
    # Stop every K9 unit, remove its enablement, the installed units and the credential drop-in, reload. Accounts,
    # adapters, the mode file and the MariaDB login stay (the data of a later return to K9).
    mapfile -t loaded < <(k9_units)
    ((${#loaded[@]} == 0)) || systemctl stop -- "${loaded[@]}"
    find "$units" -mindepth 2 -maxdepth 2 -path "$units/*.wants/redimo-nexus-k9*" -type l -delete
    for file in "${release_units[@]}"; do rm -f -- "$units/$(installed_as "$file")"; done
    rm -f -- "$dropin/credential.conf"
    drop_leftovers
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
# The credential drop-in of the mode is checked the same way (not with --units, which installs none).
if [[ $mode != units ]]; then
    dropin_file=redimo-nexus-k9-credential-$mode.conf
    dropin_sum=$(awk -v name="$dropin_file" '$2 == name {print $1}' SHA256SUMS)
    [[ $dropin_sum =~ ^[0-9a-f]{64}$ && -f $dropin_file && ! -L $dropin_file \
       && $(sha256sum < "$dropin_file" | cut -d' ' -f1) = "$dropin_sum" ]] \
        || { echo "K9: $dropin_file has no single matching line in SHA256SUMS; nothing was changed." >&2; exit 1; }
fi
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
# accepted the new ones. Temporary copies that are not in place when the run ends are removed, and so are the previous
# copies, unless putting them back failed (R7 of 845edb7, finding N3).
# Temporary copies a crash left behind go first.
drop_leftovers
# A copy reaches its live name only as a regular file of root:root with the mode it was installed with (R365 of
# Codex on finding N3: content, owner and mode are checked before the copy is published).
owned() { [[ -f $1 && ! -L $1 && $(stat -c '%u:%g:%a' -- "$1") = "0:0:$2" ]]; }
previous=$(mktemp -d /run/redimo-nexus-k9-install.XXXXXX)
staged=
unit_copies=()
keep_previous=no
publishing=no
cleanup() {
    local copy
    # A signal that stops the run between the first rename and the end of the verification puts the previous units
    # back, as a refused verification does (R365 of Codex on finding N3).
    if [[ $publishing = yes ]]; then
        restore
        echo "K9: the run was stopped while the units were replaced; $(restored), nothing was reloaded." >&2
    fi
    for copy in "${unit_copies[@]}" "$staged"; do [[ -z $copy ]] || rm -f -- "$copy"; done
    [[ $keep_previous = yes ]] || rm -rf -- "$previous"
}
trap cleanup EXIT
dropin_changed=no
[[ $mode = units ]] || cmp -s -- "redimo-nexus-k9-credential-$mode.conf" "$dropin/credential.conf" || dropin_changed=yes
targets=()
for file in "${release_units[@]}"; do targets+=("$units/$(installed_as "$file")"); done
[[ $mode = units ]] || targets+=("$dropin/credential.conf")
for target in "${targets[@]}"; do
    [[ ! -f $target ]] || cp -p -- "$target" "$previous/$(basename -- "$target")"
done
# The previous copies back (or none where there was none), without a reload. Each goes back as the new ones came, a
# checked copy beside its live name renamed into place, so a crash during the return leaves complete files as well; a
# live file that already is its previous copy stays. When one cannot be put back, the previous copies stay in
# $previous and the run names the directory (R7 of 845edb7 and R365 of Codex, finding N3).
restore() {
    local target name prefix copy failed=no
    publishing=no
    for target in "${targets[@]}"; do
        name=$(basename -- "$target")
        if [[ ! -f $previous/$name ]]; then
            rm -f -- "$target" || failed=yes
        elif ! cmp -s -- "$previous/$name" "$target"; then
            case $target in "$dropin"/*) prefix=.k9-dropin ;; *) prefix=.k9-unit ;; esac
            if copy=$(mktemp "${target%/*}/$prefix.XXXXXX"); then
                install -o root -g root -m 0644 "$previous/$name" "$copy" && cmp -s -- "$previous/$name" "$copy" \
                    && owned "$copy" 644 && sync -- "$copy" && mv -f -T -- "$copy" "$target" \
                    || { rm -f -- "$copy"; failed=yes; }
            else
                failed=yes
            fi
        fi
    done
    if [[ $failed = yes ]]; then
        keep_previous=yes
        echo "K9: not every previous unit could be put back; the previous copies are kept in $previous." >&2
    fi
}
restored() { if [[ $keep_previous = yes ]]; then echo 'not every previous unit is back'; else echo 'the previous units are back'; fi; }
# Each unit and (not with --units) the drop-in is copied under a temporary name beside its live name, and the copy is
# checked against its line in SHA256SUMS. Only when every copy matches are the copies renamed onto the live names, so
# a release file that changes after its check never reaches a live name (R7 of 845edb7, finding N3). A rename that
# fails puts the previous units back.
live_names=()
for file in "${release_units[@]}"; do
    copy=$(mktemp "$units/.k9-unit.XXXXXX")
    unit_copies+=("$copy")
    live_names+=("$units/$(installed_as "$file")")
    install -o root -g root -m 0644 "$file" "$copy"
    [[ $(sha256sum < "$copy" | cut -d' ' -f1) = "${release_sum[$file]}" ]] \
        || { echo "K9: $file changed after its check; no unit was replaced, nothing was reloaded." >&2; exit 1; }
    owned "$copy" 644 \
        || { echo "K9: the copy of $file is not a root:root file with the mode 0644; no unit was replaced, nothing was reloaded." >&2; exit 1; }
done
if [[ $mode != units ]]; then
    install -d -o root -g root -m 0755 "$dropin"
    copy=$(mktemp "$dropin/.k9-dropin.XXXXXX")
    unit_copies+=("$copy")
    live_names+=("$dropin/credential.conf")
    install -o root -g root -m 0644 "$dropin_file" "$copy"
    [[ $(sha256sum < "$copy" | cut -d' ' -f1) = "$dropin_sum" ]] \
        || { echo "K9: $dropin_file changed after its check; no unit was replaced, nothing was reloaded." >&2; exit 1; }
    owned "$copy" 644 \
        || { echo "K9: the copy of $dropin_file is not a root:root file with the mode 0644; no unit was replaced, nothing was reloaded." >&2; exit 1; }
fi
# The checked copies are on the disk before the first of them is renamed, so a crash after a rename leaves the new
# file whole (R365 of Codex on finding N3).
sync -- "${unit_copies[@]}"
publishing=yes
for index in "${!unit_copies[@]}"; do
    if ! mv -f -T -- "${unit_copies[$index]}" "${live_names[$index]}"; then
        restore
        echo "K9: ${live_names[$index]} could not be put into place; $(restored), nothing was reloaded." >&2
        exit 1
    fi
    unit_copies[$index]=
done
verify=()
for file in "${release_units[@]}"; do
    case $file in redimo-nexus-k9-worker.*) ;; *) verify+=("$units/$file") ;; esac
done
for provider in ${providers:-k9}; do
    verify+=("redimo-nexus-k9-worker@$provider.socket" "redimo-nexus-k9-worker@$provider.service")
done
if ! systemd-analyze verify --man=no -- "${verify[@]}"; then
    restore
    echo "K9: systemd-analyze verify refused the units; $(restored), nothing was reloaded." >&2
    exit 1
fi
publishing=no
if [[ $mode = units ]]; then
    systemctl daemon-reload
    echo 'K9: units installed and verified, nothing enabled; after nexus_upgrade.py apply run install-k9.sh once more.'
    exit 0
fi

install -d -o root -g root -m 0755 "$config" "$adapters"

# Adapters (K9 runtime contract W2-W5) run only from this root-owned directory, installed without the .py suffix.
# Each adapter checked above is copied into the directory under a temporary name, the copy is checked against its
# line in SHA256SUMS, and only that copy is renamed into place (R7 of 1ff6e37, finding N3).
for adapter in "${!adapter_sum[@]}"; do
    method=${adapter#k9-adapter-}
    staged=$(mktemp "$adapters/.k9-adapter.XXXXXX")
    install -o root -g root -m 0755 "$adapter" "$staged"
    [[ $(sha256sum < "$staged" | cut -d' ' -f1) = "${adapter_sum[$adapter]}" ]] \
        || { echo "K9: $adapter changed after its check; it was not installed." >&2; exit 1; }
    owned "$staged" 755 \
        || { echo "K9: the copy of $adapter is not a root:root file with the mode 0755; it was not installed." >&2; exit 1; }
    sync -- "$staged"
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
#    longer than RestartSec=. systemctl returns 0 also for a start that the condition skipped, so the state is read
#    as well as the exit status: a restart that systemd refuses or fails, and a broker that still has the main
#    process it had before the restart, stop the run (R7 of 845edb7, finding N2). Then every socket is checked again.
# 4. Without its credential the run says whether the broker waits or whether a broker started earlier still runs
#    with the credential it loaded then and will not start again until the credential is back (finding N5).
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
main_pid() { broker_state | sed -n 's/^MainPID=//p'; }
broker_diagnosis() {
    systemctl show -p ActiveState -p SubState -p Result -p ConditionResult -p ExecMainStatus "$broker" | LC_ALL=C sort | tr '\n' ' '
}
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
    before=$(main_pid)
    if ! systemctl restart "$broker"; then
        echo "K9: systemd did not restart the broker ($(broker_diagnosis)); see journalctl -u $broker. The $mode mode is recorded, run install-k9.sh again once the cause is fixed." >&2
        exit 1
    fi
    if ! broker_running; then
        echo "K9: the broker does not keep running ($(broker_diagnosis)); see journalctl -u $broker. The $mode mode is recorded, run install-k9.sh again once the cause is fixed." >&2
        exit 1
    fi
    if [[ -n $before && $before != 0 && $(main_pid) = "$before" ]]; then
        echo "K9: the broker still runs the main process $before it had before the restart, so it did not load its credential again; see journalctl -u $broker. The $mode mode is recorded, run install-k9.sh again once the cause is fixed." >&2
        exit 1
    fi
    sockets_active || exit 1
    echo 'K9: the broker keeps running and every K9 socket is active.'
elif [[ $dropin_changed = yes ]] && systemctl is-active --quiet "$broker"; then
    # A broker still running with the credential of the previous mode stops; it starts once its credential exists.
    systemctl stop "$broker"
    echo "K9: the broker was stopped: the credential drop-in changed to $mode and its credential is not there yet."
elif systemctl is-active --quiet "$broker"; then
    echo 'K9: the broker credential is missing or empty, but the broker that started earlier still runs with the credential it loaded then; it will not start again until the credential is back. Check the credential storage first; provision with --expect-cluster-id only when the credential is confirmed lost. Then run install-k9.sh again.'
else
    echo 'K9: the broker credential is missing or empty, so the broker waits. On a first installation run k9-admin.py provision --first; where a credential existed, check its storage first and provision with --expect-cluster-id only when it is confirmed lost. Then run install-k9.sh again.'
fi
echo "K9: installed (providers: ${providers:-none}; broker credential: $mode)."
