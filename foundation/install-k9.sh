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
# nexus_upgrade.py); every other unit keeps its name. Nothing is derived from the input: each unit, the credential
# drop-in and each adapter must match its line in the release's SHA256SUMS, and a release name of the template must
# not be installed under its own name. Local state is not overwritten (R371 and R373 of Codex): each target must be
# absent or a regular root:root file with the mode it is installed with (0644, adapters 0755), and each directory of
# K9 absent or root's and writable by root only; otherwise the run stops before any change. A directory that exists
# is used as it is. Each file is copied under a temporary name and the copy is checked again (content, owner root:root
# and mode) before the checked copies are renamed onto the live names, and systemd-analyze verify checks the installed
# units before daemon-reload. Until systemd holds the credential of the mode after the reload, a failure or a signal
# puts back every file the run replaced (units, drop-in, adapters) the same way, as checked copies renamed into place,
# with the bytes, owner, group and mode each file had; bytes and metadata are compared, also where the bytes did not
# change. A file that was absent goes again only while it is the copy the run published, a directory the run made goes
# when it is empty, and systemd is reloaded once more when it had read the new units (R371 of Codex, findings a and
# c). When one cannot be put back, the previous copies are kept and the run names their directory. The renames are one
# per file, not one transaction: a crash of the host between two of them leaves each live unit a complete file of the
# previous or of this release. Running install-k9.sh of the intended release again makes the set whole (the previous
# release for a return, --remove for a first installation). Temporary files carry the identifier of their run, which
# the run records in /var/lib/redimo-nexus-k9-runs; a later run removes only the files of recorded runs (such a crash
# left them), and a file with a K9 prefix that no run recorded stays (R371 of Codex, finding b: No-Delete).
# An upgrade to a release with K9 runs it twice. First --units, before nexus_upgrade.py apply --system-installed,
# whose plan compares the installed units with the release: the role nexus_k9 exists only after apply has run
# unit 0066, so this step creates the accounts, installs and verifies the units, reloads systemd and enables
# nothing; it leaves the mode file, the credential drop-in, the adapters and MariaDB alone. Then, after apply, a run
# without --units completes the installation using the local product credential.
# The Kimi worker reads the nonsecret installation UUID of Kimi (step of Kimi 5cc260eb) from its binding
# /etc/redimo-nexus/k9-kimi-device-id, a copy of /opt/redimo-nexus-kimi/device_id as root:nxv-kimi 0440, so the
# worker never joins nexus-owners. A run without --units binds it when the release carries the Kimi adapter and Kimi
# is installed (install-kimi.sh); a release without the Kimi adapter binds nothing. The binding is checked with
# everything else before any change and published only once the installation stands, where it is absent, and it is
# never replaced: one that exists must equal its source. --remove keeps it.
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
runs=/var/lib/redimo-nexus-k9-runs
kimi=/opt/redimo-nexus-kimi
kimi_binding=$config/k9-kimi-device-id
[[ ! -L $config && ! -L $adapters && ! -L $marker && ! -L $runs ]] || { echo 'K9: configuration path is a link.' >&2; exit 1; }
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
# Only replace a managed file whose existing metadata is also supported by restore() (R373 of Codex): absent, or a
# regular root:root file with the mode it is installed with. A directory of K9 is used as it is, created when absent
# and never changed: it must be root's and writable by root only (R371 of Codex). Either stops the run before any change.
has_meta() { [[ -f $1 && ! -L $1 && $(stat -c '%u:%g:%a' -- "$1") = "$2" ]]; }
owned() { has_meta "$1" "0:0:$2"; }
replaceable() {
    [[ ! -e $1 && ! -L $1 ]] || owned "$1" "${2:-644}" ||
        { printf 'K9: %s must be absent or a regular root:root file with mode 0%s; nothing was changed.\n' "$1" "${2:-644}" >&2; return 1; }
}
usable_dir() {
    [[ ! -e $1 && ! -L $1 ]] && return 0
    [[ -d $1 && ! -L $1 && $(stat -c %u -- "$1") = 0 ]] && (( (8#$(stat -c %a -- "$1") & 8#022) == 0 )) ||
        { printf 'K9: %s must be absent or a directory of root that only root can write; nothing was changed.\n' "$1" >&2; return 1; }
}
usable_dir "$runs"
# --units leaves the credential drop-in, the adapters and the configuration directory untouched; --remove is explicit.
if [[ $mode != units && $mode != remove ]]; then
    replaceable "$dropin/credential.conf"
    for dir in "$config" "$adapters" "$dropin"; do usable_dir "$dir"; done
fi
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
# Temporary files carry the identifier of their run: .k9-unit.<run>.<six>, .k9-dropin.<run>.<six>,
# .k9-adapter.<run>.<six>, .k9-mode.<run>.<six> and .k9-device.<run>.<six> (systemd ignores hidden names). A run records its identifier in
# $runs before its first temporary file and takes the record away when none of its files is left, so a record outlives
# its run only after a crash of the host or SIGKILL. A later run removes the files of recorded runs; the lock on $units
# keeps every other run out, so none belongs to a running one. A file with one of these prefixes that no run recorded
# is not this installer's and stays; the run says how many there are (R371 of Codex, finding b: No-Delete).
run_id=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
[[ $run_id =~ ^[0-9a-f]{16}$ ]] || { echo 'K9: no identifier for this run; nothing was changed.' >&2; exit 1; }
temp_dirs=("$units" "$dropin" "$adapters" "$config")
drop_leftovers() {
    local record id dir others
    for record in "$runs"/*; do
        id=${record##*/}
        [[ -f $record && ! -L $record && $id =~ ^[0-9a-f]{16}$ && $id != "$run_id" ]] || continue
        for dir in "${temp_dirs[@]}"; do
            [[ -d $dir ]] || continue
            find "$dir" -maxdepth 1 -type f -user 0 -regextype posix-extended \
                -regex ".*/\.k9-(unit|dropin|adapter|mode|device)\.$id\.[A-Za-z0-9]{6}" -delete
            sync -- "$dir"
        done
        rm -f -- "$record"
    done
    others=$(for dir in "${temp_dirs[@]}"; do
                 [[ ! -d $dir ]] || find "$dir" -maxdepth 1 \( -name '.k9-unit.*' -o -name '.k9-dropin.*' \
                     -o -name '.k9-adapter.*' -o -name '.k9-mode.*' -o -name '.k9-device.*' \) -print
             done | wc -l)
    ((others == 0)) || echo "K9: $others files with a K9 prefix that no recorded run made stay in place." >&2
}
own_files() {
    local dir
    for dir in "${temp_dirs[@]}"; do [[ ! -d $dir ]] || find "$dir" -maxdepth 1 -name ".k9-*.$run_id.*" -print; done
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
    replaceable "$target"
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
    if [[ $mode != units ]]; then name=${adapter#k9-adapter-}; replaceable "$adapters/${name%.py}" 755; fi
done

providers=$(/usr/bin/python3 -IB -c 'import sys
sys.path.insert(0, ".")
import k9_protocol as wire
print(" ".join(sorted({spec["provider"] for spec in wire.methods().values()})))')

# The Kimi binding (see the top) is checked here with the rest, before any change: the directory of Kimi and its
# binary as install-kimi.sh leaves them, the source a regular root:nexus-owners file with mode 0640 holding exactly
# one installation UUID (36 bytes), and a binding that exists equal to it as root:nxv-kimi 0440. Only a run without
# --units of a release with the Kimi adapter and the Kimi worker binds; Kimi that is not installed gets no binding,
# and the run says so.
uuid_re='[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}'
kimi_bound() {
    [[ -f $kimi_binding && ! -L $kimi_binding && $(stat -c '%u:%G:%a:%s' -- "$kimi_binding") = 0:nxv-kimi:440:36 ]] &&
        cmp -s -- "$kimi/device_id" "$kimi_binding"
}
bind_kimi=no
if [[ $mode != units && -n ${adapter_sum[k9-adapter-kimi_vault_api.py]:-} && " $providers " = *" kimi "* ]]; then
    if [[ ! -e $kimi/kimi && ! -L $kimi/kimi ]]; then
        echo "K9: Kimi is not installed ($kimi/kimi), so the Kimi worker gets no binding; run install-k9.sh again after install-kimi.sh."
    else
        [[ -d $kimi && ! -L $kimi && $(stat -c '%u:%a' -- "$kimi") = 0:755 && -f $kimi/kimi && ! -L $kimi/kimi ]] || {
            echo "K9: Kimi worker not bound: $kimi must be a directory of root with mode 0755 and $kimi/kimi a regular file, neither a link. Reinstall Kimi with install-kimi.sh, then run install-k9.sh again; nothing was changed." >&2
            exit 1
        }
        [[ -f $kimi/device_id && ! -L $kimi/device_id && $(stat -c '%u:%G:%a:%s' -- "$kimi/device_id") = 0:nexus-owners:640:36 ]] &&
            LC_ALL=C grep -Exq "$uuid_re" "$kimi/device_id" || {
            echo "K9: Kimi worker not bound: $kimi/device_id must be a regular root:nexus-owners file with mode 0640 holding exactly one installation UUID (36 bytes, as install-kimi.sh writes it). Fix it, then run install-k9.sh again; nothing was changed." >&2
            exit 1
        }
        if [[ -e $kimi_binding || -L $kimi_binding ]]; then
            kimi_bound || {
                echo "K9: $kimi_binding must equal $kimi/device_id and be a regular root:nxv-kimi file with mode 0440; it stays as it is and nothing was changed. Remove it only if it is not the binding of this installation, then run install-k9.sh again." >&2
                exit 1
            }
        else
            bind_kimi=yes
        fi
    fi
fi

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

# Install the units and (not with --units) the drop-in and the adapters; keep the previous copies until systemd holds
# the credential of the mode after the reload. Temporary copies that are not in place when the run ends are removed,
# and so are the previous copies, unless putting them back failed (R7 of 845edb7, finding N3; R371 of Codex).
# Temporary copies a crash left behind go first, then this run records its identifier.
drop_leftovers
[[ -d $runs ]] || install -d -o root -g root -m 0700 "$runs"
: > "$runs/$run_id"
sync -- "$runs/$run_id" "$runs"
# A copy reaches its live name only as a regular file of root:root with the mode it was installed with (R365 of
# Codex on finding N3: content, owner and mode are checked before the copy is published).
previous=$(mktemp -d /run/redimo-nexus-k9-install.XXXXXX)
staged=
mark=
unit_copies=()
made_dirs=()
targets=()
declare -A target_mode target_sum target_prefix previous_meta
keep_previous=no
publishing=no
reloaded=no
committed=no
back=
cleanup() {
    local copy index
    # A failure or a signal between the first rename and the moment systemd holds the credential of the mode puts back
    # every file the run replaced (R365 of Codex on finding N3, R371 of Codex on finding c).
    if [[ $publishing = yes ]]; then
        roll_back
        echo "K9: the run was stopped while the units were replaced; $back." >&2
    fi
    for copy in "${unit_copies[@]}" "$staged" "$mark"; do [[ -z $copy ]] || rm -f -- "$copy"; done
    if [[ $committed = no ]]; then
        for ((index = ${#made_dirs[@]} - 1; index >= 0; index--)); do rmdir -- "${made_dirs[index]}" 2> /dev/null || true; done
    fi
    [[ $keep_previous = yes ]] || rm -rf -- "$previous"
    [[ -n $(own_files) ]] || rm -f -- "$runs/$run_id"
}
trap cleanup EXIT
dropin_changed=no
[[ $mode = units ]] || cmp -s -- "redimo-nexus-k9-credential-$mode.conf" "$dropin/credential.conf" || dropin_changed=yes
# Every file this run may replace, with the mode it is installed with, its line in SHA256SUMS and the prefix of its
# temporary copies. Each existing one keeps a previous copy with its bytes, owner, group and mode.
add_target() { targets+=("$1"); target_mode[$1]=$2; target_sum[$1]=$3; target_prefix[$1]=$4; }
for file in "${release_units[@]}"; do add_target "$units/$(installed_as "$file")" 644 "${release_sum[$file]}" .k9-unit; done
if [[ $mode != units ]]; then
    add_target "$dropin/credential.conf" 644 "$dropin_sum" .k9-dropin
    for adapter in "${!adapter_sum[@]}"; do
        name=${adapter#k9-adapter-}
        add_target "$adapters/${name%.py}" 755 "${adapter_sum[$adapter]}" .k9-adapter
    done
fi
for target in "${targets[@]}"; do
    [[ -e $target || -L $target ]] || continue
    saved=$previous/${target##*/}
    previous_meta[$target]=$(stat -c '%u:%g:%a' -- "$target")
    cp -p -- "$target" "$saved"
    cmp -s -- "$target" "$saved" && has_meta "$saved" "${previous_meta[$target]}" \
        || { echo "K9: the previous copy of $target could not be kept; no unit was replaced, nothing was reloaded." >&2; exit 1; }
done
# The previous files back (or none where there was none). Each goes back as the new ones came, a checked copy beside
# its live name renamed into place, with the owner, group and mode the file had before the run, so a crash during the
# return leaves complete files as well. Bytes and metadata are compared, also where the bytes did not change (R371 of
# Codex, finding a); a live file that already is its previous copy stays. A file that was absent goes again only while
# it is the copy this run published (finding b). When one cannot be put back, the previous copies stay in $previous
# and the run names the directory (R7 of 845edb7 and R365 of Codex, finding N3).
restore() {
    local target saved meta uid gid perm copy failed=no
    publishing=no
    for target in "${targets[@]}"; do
        saved=$previous/${target##*/}
        meta=${previous_meta[$target]:-}
        if [[ -z $meta ]]; then
            [[ -e $target || -L $target ]] || continue
            if owned "$target" "${target_mode[$target]}" \
               && [[ $(sha256sum < "$target" | cut -d' ' -f1) = "${target_sum[$target]}" ]]; then
                rm -f -- "$target" || failed=yes
            else
                echo "K9: $target was absent before the run and is not the copy the run published; it stays." >&2
                failed=yes
            fi
            continue
        fi
        if cmp -s -- "$saved" "$target" && has_meta "$target" "$meta"; then continue; fi
        IFS=: read -r uid gid perm <<< "$meta"
        if copy=$(mktemp "${target%/*}/${target_prefix[$target]}.$run_id.XXXXXX"); then
            install -o "$uid" -g "$gid" -m "0$perm" "$saved" "$copy" && cmp -s -- "$saved" "$copy" \
                && has_meta "$copy" "$meta" && sync -- "$copy" && mv -f -T -- "$copy" "$target" \
                || { rm -f -- "$copy"; failed=yes; }
        else
            failed=yes
        fi
    done
    if [[ $failed = yes ]]; then
        keep_previous=yes
        echo "K9: not every previous unit could be put back; the previous copies are kept in $previous." >&2
    fi
}
restored() { if [[ $keep_previous = yes ]]; then echo 'not every previous unit is back'; else echo 'the previous units are back'; fi; }
# The return: the previous files back, and once more a reload when systemd had read the new units (finding c).
roll_back() {
    restore
    back=$(restored)
    if [[ $reloaded = no ]]; then
        back+=', nothing was reloaded'
    elif [[ $keep_previous = no ]] && systemctl daemon-reload; then
        back+=', systemd reloaded them'
    else
        back+=', systemd keeps the units of this run until the next daemon-reload'
    fi
}
# Each unit and (not with --units) the drop-in is copied under a temporary name beside its live name, and the copy is
# checked against its line in SHA256SUMS. Only when every copy matches are the copies renamed onto the live names, so
# a release file that changes after its check never reaches a live name (R7 of 845edb7, finding N3). A rename that
# fails puts the previous units back.
live_names=()
for file in "${release_units[@]}"; do
    copy=$(mktemp "$units/.k9-unit.$run_id.XXXXXX")
    unit_copies+=("$copy")
    live_names+=("$units/$(installed_as "$file")")
    install -o root -g root -m 0644 "$file" "$copy"
    [[ $(sha256sum < "$copy" | cut -d' ' -f1) = "${release_sum[$file]}" ]] \
        || { echo "K9: $file changed after its check; no unit was replaced, nothing was reloaded." >&2; exit 1; }
    owned "$copy" 644 \
        || { echo "K9: the copy of $file is not a root:root file with the mode 0644; no unit was replaced, nothing was reloaded." >&2; exit 1; }
done
if [[ $mode != units ]]; then
    [[ -d $dropin ]] || { install -d -o root -g root -m 0755 "$dropin"; made_dirs+=("$dropin"); }
    copy=$(mktemp "$dropin/.k9-dropin.$run_id.XXXXXX")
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
        roll_back
        echo "K9: ${live_names[$index]} could not be put into place; $back." >&2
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
    roll_back
    echo "K9: systemd-analyze verify refused the units; $back." >&2
    exit 1
fi
# The previous files stay ready until systemd holds the credential of the mode after the reload (with --units: until
# the reload is done). A failure or a signal on the way puts them back and reloads systemd again (R371 of Codex,
# finding c: line 321 of 45dc78f ended the return here).
if [[ $mode = units ]]; then
    reloaded=yes
    if ! systemctl daemon-reload; then
        roll_back
        echo "K9: systemctl daemon-reload failed; $back." >&2
        exit 1
    fi
    publishing=no
    committed=yes
    echo 'K9: units installed and verified, nothing enabled; after nexus_upgrade.py apply run install-k9.sh once more.'
    exit 0
fi

for dir in "$config" "$adapters"; do
    [[ -d $dir ]] || { install -d -o root -g root -m 0755 "$dir"; made_dirs+=("$dir"); }
done

# Adapters (K9 runtime contract W2-W5) run only from this root-owned directory, installed without the .py suffix.
# Each adapter checked above is copied into the directory under a temporary name, the copy is checked against its
# line in SHA256SUMS, and only that copy is renamed into place (R7 of 1ff6e37, finding N3).
for adapter in "${!adapter_sum[@]}"; do
    method=${adapter#k9-adapter-}
    staged=$(mktemp "$adapters/.k9-adapter.$run_id.XXXXXX")
    install -o root -g root -m 0755 "$adapter" "$staged"
    [[ $(sha256sum < "$staged" | cut -d' ' -f1) = "${adapter_sum[$adapter]}" ]] \
        || { roll_back; echo "K9: $adapter changed after its check; it was not installed, $back." >&2; exit 1; }
    owned "$staged" 755 \
        || { roll_back; echo "K9: the copy of $adapter is not a root:root file with the mode 0755; it was not installed, $back." >&2; exit 1; }
    sync -- "$staged"
    mv -f -T -- "$staged" "$adapters/${method%.py}" \
        || { roll_back; echo "K9: $adapters/${method%.py} could not be put into place; $back." >&2; exit 1; }
    staged=
done

if ! mariadb --no-defaults --socket="$socket" --user=root <<'SQL'
CREATE USER IF NOT EXISTS 'nexus-k9'@'localhost' IDENTIFIED VIA unix_socket;
GRANT nexus_k9 TO 'nexus-k9'@'localhost';
SET DEFAULT ROLE nexus_k9 FOR 'nexus-k9'@'localhost';
SQL
then
    roll_back
    echo "K9: the MariaDB login nexus-k9 could not be set; $back." >&2
    exit 1
fi

reloaded=yes
if ! systemctl daemon-reload; then
    roll_back
    echo "K9: systemctl daemon-reload failed; $back." >&2
    exit 1
fi
# The mode as systemd holds it (Codex R7 24e4ac10, finding 4): after the reload the manager's own configuration of
# the broker must name the credential of this mode and no other. systemctl show prints these properties as
# [unprintable], so they are read over D-Bus.
case $mode in
    product) credential=/etc/redimo-nexus/credentials/k9-broker-token.cred
             want=$'a(ss) 0\na(ss) 1 "k9-broker-token" "'$credential'"' ;;
esac
unit=$(busctl call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager LoadUnit s \
       redimo-nexus-k9.service | awk '$1 == "o" {print $2}' | tr -d '"') || unit=
held=
[[ -z $unit ]] || held=$(busctl get-property org.freedesktop.systemd1 "$unit" org.freedesktop.systemd1.Service \
                         LoadCredential LoadCredentialEncrypted) || held=
if [[ $held != "$want" ]]; then
    roll_back
    echo "K9: after the reload systemd does not hold the $mode credential of the broker; $back." >&2
    exit 1
fi
# From here the installation stands: systemd holds the new units and the credential of the mode.
publishing=no
committed=yes
echo "K9: systemd holds the $mode credential of the broker."
# The mode is recorded as soon as systemd holds its credential (R7 of b8b6d80, finding N4): a socket or broker step
# that fails below leaves the recorded mode, so a plain rerun after the cause is fixed completes the installation.
# The new mode file is written under a name of this run, never over a file of another (finding b).
mark=$(mktemp "$config/.k9-mode.$run_id.XXXXXX")
echo "$mode" > "$mark"
chmod 0644 "$mark"
mv -f -T -- "$mark" "$marker"
mark=
# The Kimi binding (checked above) is published as soon as the installation stands, like the mode, and only where it
# is absent: a copy under a name of this run is checked against the source again (content, root:nxv-kimi 0440, one
# installation UUID) and becomes the binding by a hard link, which never replaces a file. A binding that appeared
# since the check stays as it is and must equal the source, or the run stops and says so. A failure here leaves the
# recorded mode, so a plain rerun after the cause is fixed binds the worker.
if [[ $bind_kimi = yes ]]; then
    staged=$(mktemp "$config/.k9-device.$run_id.XXXXXX")
    install -o root -g nxv-kimi -m 0440 -- "$kimi/device_id" "$staged"
    if ! { cmp -s -- "$kimi/device_id" "$staged" && [[ $(stat -c '%u:%G:%a:%s' -- "$staged") = 0:nxv-kimi:440:36 ]] &&
           LC_ALL=C grep -Exq "$uuid_re" "$staged"; }; then
        echo "K9: $kimi/device_id changed after its check; the Kimi worker was not bound. The $mode mode is recorded, run install-k9.sh again once the cause is fixed." >&2
        exit 1
    fi
    sync -- "$staged"
    ln -T -- "$staged" "$kimi_binding" 2> /dev/null || kimi_bound || {
        echo "K9: $kimi_binding appeared during the installation and does not equal $kimi/device_id; it stays as it is. The $mode mode is recorded; compare the two files, then run install-k9.sh again." >&2
        exit 1
    }
    rm -f -- "$staged"
    staged=
    sync -- "$config"
    echo "K9: the Kimi worker is bound to the installation UUID of Kimi ($kimi_binding)."
fi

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
    # The restart is intended: the broker loads its credential again, so its main process changes (or starts).
    if [[ -n $before && $before != 0 ]]; then
        echo "K9: the broker was restarted with its credential (main process $before -> $(main_pid)) and keeps running; every K9 socket is active."
    else
        echo "K9: the broker was started with its credential (main process $(main_pid)) and keeps running; every K9 socket is active."
    fi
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
