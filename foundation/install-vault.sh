#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 077
src=$(cd -- "$(dirname -- "$0")" && pwd)
[[ $EUID = 0 && $(uname -m) = x86_64 ]]
. /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 ]]
cache=
if (( $# )); then [[ $# = 2 && $1 = --artifacts ]]; cache=$(realpath -e -- "$2"); fi
base=/opt/redimo-nexus-vault
version=2.7.3
url=https://github.com/openbao/openbao/releases/download/v$version
asset=openbao_${version}_linux_amd64.tar.gz
artifact=131df9a21cf3dd2dff47107110b369c9974cbdaa482bcbc723b81b3403c68ecd
binary=3bc86bbae4adaa1c79bb84670a09d4add3a4a4533d8f7eae95e23127a64a6ff8
signer=66D15FDD87287219C8E15478D200CD702853E6D0
unit=/etc/systemd/system/redimo-nexus-vault.service
exec 8>/run/lock/redimo-nexus-vault.lock
flock -x 8
check_dir() { [[ -d $1 && ! -L $1 && $(stat -c %u "$1") = 0 && $((8#$(stat -c %a "$1") & 022)) = 0 ]]; }
check_dir /opt
setup=/var/lib/redimo-nexus-setup
check_dir "$setup"
owner_file=$setup/owner
[[ -f $owner_file && ! -L $owner_file && $(stat -c %u "$owner_file") = 0 && $((8#$(stat -c %a "$owner_file") & 022)) = 0 ]]
owner=$(cat "$owner_file")
[[ $owner =~ ^[a-z_][a-z0-9_-]{0,30}$ && $(id -u "$owner") -gt 0 ]]
marker=$setup/vault-bootstrap-owner
rule=/etc/sudoers.d/redimo-nexus-vault-owner
tls_rule=/etc/sudoers.d/redimo-nexus-vault-tls-owner
if [[ -e $marker || -L $marker ]]; then
 [[ -f $marker && ! -L $marker && $(stat -c %u "$marker") = 0 && $(stat -c %a "$marker") = 600 ]]
 [[ $(cat "$marker") = "$owner $(id -u "$owner")" ]]
else
 for path in "$base" "$unit" "$unit.d" /etc/systemd/system/redimo-nexus-vault-health.{service,socket} /etc/systemd/system/redimo-nexus-vault-health.{service,socket}.d /run/redimo-nexus-vault-health.sock "$rule" /var/lib/{private/,}redimo-nexus-vault /var/lib/redimo-nexus-vault-enrollment /run/redimo-nexus-vault /run/redimo-nexus-vault-leases; do
   [[ ! -e $path && ! -L $path ]] || { echo "Existing vault path requires an owner-reviewed recovery."; exit 1; }
 done
 pending=$(mktemp "$setup/.vault-owner.XXXXXXXX")
 printf '%s %s\n' "$owner" "$(id -u "$owner")" > "$pending"
 mv -T "$pending" "$marker"
fi
if [[ ! -e $base && ! -L $base ]]; then install -d -m 0755 "$base"; fi
check_dir "$base"
if [[ ! -e $base/$version && ! -L $base/$version ]]; then
 stage=$(mktemp -d "$base/.stage.XXXXXXXX")
 trap 'rm -rf -- "$stage"' EXIT
 mkdir -m 0700 "$stage/gnupg"
 for file in "$asset" "$asset.gpgsig" openbao-gpg-pub-20240618.asc; do
   if [[ -n $cache ]]; then cp -- "$cache/$file" "$stage/$file"
   else
     if [[ $file = *.asc ]]; then origin="https://openbao.org/assets/$file"; else origin="$url/$file"; fi
     curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --max-time 300 "$origin" -o "$stage/$file"
   fi
 done
 (cd "$stage"; printf '%s  %s\n' "$artifact" "$asset" | sha256sum --strict -c - >/dev/null)
 gpg --no-options --homedir "$stage/gnupg" --batch --import "$stage/"*.asc >/dev/null 2>&1
 gpg --no-options --homedir "$stage/gnupg" --batch --status-fd 1 --verify "$stage/$asset.gpgsig" "$stage/$asset" 2>/dev/null |
   awk -v key="$signer" '$2=="VALIDSIG" && $NF==key {found=1} END{exit !found}'
 mkdir -m 0755 "$stage/release"
 tar -xzOf "$stage/$asset" bao >"$stage/release/bao"
 tar -xzOf "$stage/$asset" LICENSE >"$stage/release/LICENSE"
 chmod 0755 "$stage/release/bao"
 install -m 0644 "$src/redimo-nexus-vault.hcl" "$stage/release/vault.hcl"
 (cd "$stage/release"; printf '%s  bao\n' "$binary" | sha256sum --strict -c - >/dev/null)
 mv -T "$stage/release" "$base/$version"
fi
check_dir "$base/$version"
for file in bao vault.hcl; do
 target=$base/$version/$file
 [[ -f $target && ! -L $target && $(stat -c %u "$target") = 0 && $((8#$(stat -c %a "$target") & 022)) = 0 ]]
done
printf '%s  %s\n' "$binary" "$base/$version/bao" | sha256sum --strict -c - >/dev/null
cmp -s "$src/redimo-nexus-vault.hcl" "$base/$version/vault.hcl"
if [[ -e $unit || -L $unit ]]; then
 [[ -f $unit && ! -L $unit ]] && cmp -s "$src/redimo-nexus-vault.service" "$unit" || exit 1
else
 install -m 0644 "$src/redimo-nexus-vault.service" "$unit"
fi
# Give the installation owner only the four enrollment operations over pinned SSH.
# No shell, wildcard arguments, provider credential lookup or root token is granted here.
command -v setfacl >/dev/null
check_dir /etc/sudoers.d
sudo_stage=$(mktemp /etc/sudoers.d/.nx-vault.XXXXXXXX)
trap 'rm -f -- "$sudo_stage"; if [[ -n ${stage:-} ]]; then rm -rf -- "$stage"; fi' EXIT
for operation in status enroll unseal provision; do
 printf '%s ALL=(root) NOPASSWD: NOLOG_INPUT: NOLOG_OUTPUT: /usr/bin/python3 -IB /opt/redimo-nexus/current/vault-admin.py %s\n' "$owner" "$operation"
done > "$sudo_stage"
/usr/sbin/visudo -cf "$sudo_stage" >/dev/null
if [[ -e $rule || -L $rule ]]; then
 [[ -f $rule && ! -L $rule && $(stat -c %u "$rule") = 0 && $(stat -c %a "$rule") = 440 ]] && cmp -s "$sudo_stage" "$rule" || exit 1
else
 install -m 0440 "$sudo_stage" "$rule"
fi
# An independent rule keeps the original four-operation owner policy byte-identical.
for operation in tls-request tls-grant tls-revoke; do
 printf '%s ALL=(root) NOPASSWD: NOLOG_INPUT: NOLOG_OUTPUT: /usr/bin/python3 -IB /opt/redimo-nexus/current/vault-admin.py %s\n' "$owner" "$operation"
done > "$sudo_stage"
/usr/sbin/visudo -cf "$sudo_stage" >/dev/null
if [[ -e $tls_rule || -L $tls_rule ]]; then
 [[ -f $tls_rule && ! -L $tls_rule && $(stat -c %u "$tls_rule") = 0 && $(stat -c %a "$tls_rule") = 440 ]] && cmp -s "$sudo_stage" "$tls_rule" || exit 1
else
 install -m 0440 "$sudo_stage" "$tls_rule"
fi
for suffix in service socket; do
 health=/etc/systemd/system/redimo-nexus-vault-health.$suffix
 if [[ -e $health || -L $health ]]; then
   [[ -f $health && ! -L $health && $(stat -c %u "$health") = 0 && $((8#$(stat -c %a "$health") & 022)) = 0 ]] && cmp -s "$src/redimo-nexus-vault-health.$suffix" "$health" || exit 1
 else
   install -m 0644 "$src/redimo-nexus-vault-health.$suffix" "$health"
 fi
done
systemctl daemon-reload
systemctl enable --now redimo-nexus-vault.service
for unused in {1..30}; do [[ -S /run/redimo-nexus-vault/bao.sock ]] && break; sleep .3; done
[[ -S /run/redimo-nexus-vault/bao.sock ]]
systemctl is-active --quiet redimo-nexus-vault.service
systemctl enable --now redimo-nexus-vault-health.socket
systemctl is-active --quiet redimo-nexus-vault-health.socket
# Creating recovery material and granting access require separate owner actions.
