#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# tools/test-nexus-upgrade.sh stops only the stand-ins of its own run (R7 V3 round 2, finding 10).
# A decoy process whose command line looks like a fixture of another run must survive the whole test,
# and no stand-in of the run itself may remain. Run inside a disposable container started with --init:
#   bash tools/test-nexus-upgrade-cleanup.sh [FOUNDATION_DIR]
set -u
TOOLS=$(dirname "$(realpath "$0")")
[[ -e /.dockerenv || -e /run/.containerenv ]] || { echo "Run inside a disposable container." >&2; exit 2; }
fail=0; ok() { echo "OK   $1"; }; bad() { echo "FAIL $1"; fail=1; }
D=$(mktemp -d /tmp/other-run.XXXXXX)
# The decoy: another run's stand-in (same script name, another working directory).
bash -c "exec -a 'python3 -I -B $TOOLS/nexus_upgrade_fixture.py service $D/opt 18999 $D/ctl.d' sleep 900" &
decoy=$!
sleep .5
kill -0 "$decoy" && grep -qF nexus_upgrade_fixture.py "/proc/$decoy/cmdline" && ok "decoy of another run is running" || bad "decoy did not start"
out=$(bash "$TOOLS/test-nexus-upgrade.sh" "$@" 2>&1); rc=$?
echo "$out" | tail -3 | sed 's/^/  | /'
[[ $rc = 0 ]] && ok "test-nexus-upgrade.sh passes" || bad "test-nexus-upgrade.sh rc=$rc"
kill -0 "$decoy" 2>/dev/null && ok "the decoy of another run survived the cleanup" || bad "the cleanup killed another run's process"
left=$(pgrep -f nexus_upgrade_fixture.py | grep -vx "$decoy" | wc -l)
[[ $left = 0 ]] && ok "no stand-in of the run itself remains" || bad "$left stand-ins of the run remain"
kill "$decoy" 2>/dev/null; wait "$decoy" 2>/dev/null; rm -rf -- "$D"
[[ $fail = 0 ]] && echo "PASS nexus-upgrade-cleanup" || echo "FAIL nexus-upgrade-cleanup"
exit $fail
