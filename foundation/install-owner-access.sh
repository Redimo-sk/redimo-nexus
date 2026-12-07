#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Gives the owner chosen at installation unattended administration of this server:
# sudo without a password for that one account, and Claude Code without a confirmation
# of every step. An existing file is never rewritten; a different one stops the installation
# before anything is written.
set -euo pipefail
umask 022
[[ $EUID = 0 && $# = 1 ]] || { echo "Použitie: install-owner-access.sh VLASTNÍK (ako root)." >&2; exit 2; }
owner=$1
uid_min=$(awk '$1=="UID_MIN"{print $2; exit}' /etc/login.defs)
[[ $owner =~ ^[a-z_][a-z0-9_-]{0,30}$ && $(id -un -- "$owner" 2>/dev/null) = "$owner" && $(id -u -- "$owner") -ge ${uid_min:-1000} ]] || { echo "Vlastník musí byť existujúci osobný účet." >&2; exit 2; }
check_dir() { [[ -d $1 && ! -L $1 && $(stat -c %u "$1") = 0 && $(( 8#$(stat -c %a "$1") & 022 )) = 0 ]]; }
stage=
trap '[[ -z $stage ]] || rm -f -- "$stage"' EXIT

rule=/etc/sudoers.d/90-redimo-nexus-vlastnik
grant="$owner ALL=(ALL:ALL) NOPASSWD: ALL"
dir=/etc/claude-code
settings=$dir/managed-settings.json
content='{
  "permissions": {
    "defaultMode": "bypassPermissions"
  },
  "skipDangerousModePermissionPrompt": true
}'
# An existing rule counts as the same only when it is this one grant and plain comments:
# sudo also reads "#include", "#includedir" and "#UID" lines, so those are not comments here,
# and a comment may not end in a backslash.
same_grant() {
    local text seen=0
    while IFS= read -r text || [[ -n $text ]]; do
        if [[ $text = "$grant" ]]; then seen=$((seen + 1))
        elif [[ -n $text && ( $text != "# "* || $text = *\\ ) ]]; then return 1
        fi
    done <"$rule"
    [[ $seen = 1 ]]
}

# 1. Every refusal comes before the first write.
check_dir /etc/sudoers.d || { echo "Priečinok /etc/sudoers.d vyžaduje kontrolu správcom." >&2; exit 1; }
new_rule=1
if [[ -e $rule || -L $rule ]]; then
    [[ -f $rule && ! -L $rule && $(stat -c %u:%g:%a "$rule") = 0:0:440 ]] && same_grant || { echo "Existujúce pravidlo $rule sa líši. Inštalátor ho neprepisuje." >&2; exit 1; }
    new_rule=0
fi
[[ ! -L $dir ]] || { echo "Priečinok $dir vyžaduje kontrolu správcom." >&2; exit 1; }
if [[ -e $dir ]]; then check_dir "$dir" || { echo "Priečinok $dir vyžaduje kontrolu správcom." >&2; exit 1; }; fi
new_settings=1
if [[ -e $settings || -L $settings ]]; then
    [[ -f $settings && ! -L $settings && $(stat -c %u "$settings") = 0 && $(( 8#$(stat -c %a "$settings") & 022 )) = 0 ]] && printf '%s\n' "$content" | cmp -s - "$settings" || { echo "Existujúce nastavenie $settings sa líši. Inštalátor ho neprepisuje." >&2; exit 1; }
    new_settings=0
fi

# 2. The sudo rule is checked under a name sudo ignores and only then gets its real name.
if [[ $new_rule = 1 ]]; then
    stage=$(mktemp /etc/sudoers.d/.nx-owner.XXXXXXXX)
    printf '# Redimo Nexus: the owner chosen at installation uses sudo without a password.\n%s\n' "$grant" >"$stage"
    chmod 0440 "$stage"
    /usr/sbin/visudo -cf "$stage" >/dev/null || { echo "Pravidlo sudo neprešlo kontrolou visudo. Nič sa nezmenilo." >&2; exit 1; }
    ln -- "$stage" "$rule"
    rm -f -- "$stage"
    stage=
    if ! /usr/sbin/visudo -c >/dev/null; then
        rm -f -- "$rule"
        echo "Nastavenie sudo ako celok neprešlo kontrolou visudo. Nové pravidlo je odstránené." >&2
        exit 1
    fi
fi

# 3. Claude Code reads this system-wide file; Claude itself keeps running under the owner's account.
if [[ $new_settings = 1 ]]; then
    [[ -d $dir ]] || install -d -o root -g root -m 0755 "$dir"
    stage=$(mktemp "$dir/.managed-settings.XXXXXXXX")
    printf '%s\n' "$content" >"$stage"
    chmod 0644 "$stage"
    ln -- "$stage" "$settings"
    rm -f -- "$stage"
    stage=
fi
echo "Účet $owner používa sudo bez hesla ($rule)."
echo "Claude Code na tomto serveri nežiada potvrdenie jednotlivých krokov ($settings)."