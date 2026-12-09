#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
[[ $EUID = 0 && ( ${1:-} = prepare || ${1:-} = check || ${1:-} = install-monitor ) ]] || exit 2
target=$(cd -- "$(dirname -- "$0")" && pwd -P)
[[ $(readlink -e /opt/redimo-nexus/current) = "$target" ]] || exit 2
config=/etc/redimo-nexus
[[ -d $config && ! -L $config && $(stat -c %u "$config") = 0 && $(( 8#$(stat -c %a "$config") & 022 )) = 0 ]]
exec 8<"$config"
flock -x 8
if [[ $1 = install-monitor ]]; then
    [[ $# = 1 ]] || exit 2
    for kind in service timer; do
        src="$target/redimo-nexus-provider-check.$kind"
        dst="/etc/systemd/system/redimo-nexus-provider-check.$kind"
        if [[ -e $dst || -L $dst ]]; then
            [[ -f $dst && ! -L $dst && $(stat -c %u "$dst") = 0 && $(( 8#$(stat -c %a "$dst") & 022 )) = 0 ]]
            if ! cmp -s -- "$src" "$dst"; then
                # Only the published predecessor without SuccessExitStatus=4 is replaceable.
                prior=$(sha256sum -- "$dst"); prior=${prior%% *}
                [[ $kind = service && $prior = 2953d4421ee1e0ad24ccc297bfd9a90b9e9ca6db96e880f49a1558e50965e690 ]] || {
                    echo "Existujúca jednotka sa líši. Použi postup aktualizácie." >&2; exit 1;
                }
            fi
        fi
    done
    for kind in service timer; do
        dst="/etc/systemd/system/redimo-nexus-provider-check.$kind"
        src="$target/redimo-nexus-provider-check.$kind"
        if ! cmp -s -- "$src" "$dst"; then
            staged=$(mktemp -- "${dst}.XXXXXXXX")
            trap 'rm -f -- "$staged"' EXIT
            install -o root -g root -m 0644 "$src" "$staged"
            mv -T -- "$staged" "$dst"
            trap - EXIT
        fi
    done
    systemctl daemon-reload
    systemctl enable --now redimo-nexus-provider-check.timer
    exit 0
fi
# The existing prepare path is shared by clean setup and supported post-upgrade preparation.
# A check, including the timer, must never install software or start a service.
if [[ $1 = prepare ]]; then
    grokbot_skip=0
    prev=''
    for arg in "${@:2}"; do
        case "$prev:$arg" in --skip:grokbot-local-*|*:--skip=grokbot-local-*) grokbot_skip=1 ;; esac
        prev=$arg
    done
    if [[ $grokbot_skip = 0 ]]; then
        /usr/bin/python3 -IB "$target/install_grokbot.py" || {
            state_tmp=$(mktemp -- "$config/.grokbot-preparation.XXXXXXXX")
            printf 'failed\n' >"$state_tmp"
            chmod 0644 "$state_tmp"
            mv -T -- "$state_tmp" "$config/grokbot-preparation"
            echo "GrokBot: miestna brána potrebuje kontrolu správcu." >&2
        }
    fi
fi
report_tmp=$(mktemp -- "$config/.provider-preparation.XXXXXXXX")
trap 'rm -f -- "$report_tmp"' EXIT
rc=0
runuser -u nexus-console -- /usr/bin/python3 -IB "$target/provider_bootstrap.py" "$@" >"$report_tmp" || rc=$?
[[ $rc = 0 || $rc = 3 || $rc = 4 ]] || exit "$rc"
chmod 0644 "$report_tmp"
mv -T -- "$report_tmp" "$config/provider-preparation.json"
exit "$rc"
