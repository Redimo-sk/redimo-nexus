#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# The task core unit and its installer (R7 V3 round 2, findings 6 and 7). Run as root:
#   bash tools/test-task-core-unit.sh
# Always: systemd-analyze verify and the dependency directives of foundation/redimo-nexus-task-core.service.
# With systemd as PID 1 (a disposable container booted with systemd, never an installed node): the real
# install-task-core.sh on a second socket path, a synthetic core that only sleeps in place of the release
# file, then MariaDB stopped and started again through systemd. Synthetic data only.
set -uo pipefail
ROOT=$(cd -- "$(dirname -- "$0")/.." && pwd)
UNIT=$ROOT/foundation/redimo-nexus-task-core.service
NAME=redimo-nexus-task-core.service
fail=0
ok()  { echo "OK   $*"; }
bad() { echo "FAIL $*"; fail=1; }
W=$(mktemp -d); trap 'rm -rf -- "$W"' EXIT
cp "$UNIT" "$W/$NAME"
if command -v systemd-analyze >/dev/null; then
    out=$(systemd-analyze verify --man=no "$W/$NAME" 2>&1); rc=$?
    problems=$(grep -v 'mariadb.service' <<<"$out" | grep -c .)
    echo "systemd-analyze verify rc=$rc"; [[ -n $out ]] && sed 's/^/  | /' <<<"$out"
    [[ $problems = 0 ]] && ok "systemd-analyze verify: no finding for the unit itself" || bad "systemd-analyze verify: $out"
else
    bad "systemd-analyze is missing"
fi
directive() { sed -n "s/^$1=//p" "$UNIT"; }
[[ $(directive Requires) = mariadb.service && $(directive After) = mariadb.service ]] &&
    ok "Requires= and After= mariadb.service (stopped with MariaDB, started after it)" || bad "Requires/After"
[[ " $(directive WantedBy) " = *" mariadb.service "* && " $(directive WantedBy) " = *" multi-user.target "* ]] &&
    ok "WantedBy= mariadb.service and multi-user.target (started again with every start of MariaDB)" ||
    bad "WantedBy: $(directive WantedBy)"
[[ $(directive Restart) = on-failure ]] && ok "Restart=on-failure for a crash of the core itself" || bad "Restart"

state=$(systemctl is-system-running 2>/dev/null)
if [[ $$ = 1 || ! -d /run/systemd/system || ! ( $state = running || $state = degraded ) ]]; then
    echo "SKIP live systemd part: systemd is not PID 1 here (state ${state:-none})"
    [[ $fail = 0 ]] && echo "PASS task-core-unit (static only)" || echo "FAIL task-core-unit"
    exit $fail
fi
[[ -e /.dockerenv || -e /run/.containerenv ]] || { bad "the live part runs only in a disposable container"; exit 1; }
[[ ! -e /opt/redimo-nexus ]] || { bad "/opt/redimo-nexus exists: not a disposable container"; exit 1; }
systemctl start mariadb.service || { bad "mariadb.service does not start"; exit 1; }
mariadb --no-defaults -e "CREATE ROLE IF NOT EXISTS nexus_task_core" || bad "fixture role"
# A synthetic core in place of the release file: it only sleeps.
mkdir -p /opt/redimo-nexus/current
printf 'import time\nwhile True:\n    time.sleep(3600)\n' > /opt/redimo-nexus/current/task_core_service.py
chmod 0644 /opt/redimo-nexus/current/task_core_service.py
mkdir -p /run/kc2-second; ln -sf /run/mysqld/mysqld.sock /run/kc2-second/db.sock
second=/run/kc2-second/db.sock
cp -a "$ROOT/foundation" "$W/release"
out=$(bash "$W/release/install-task-core.sh" "$second" 2>&1); rc=$?
echo "$out" | sed 's/^/  | /'
[[ $rc = 0 ]] && ok "install-task-core.sh on a second socket path" || bad "installer rc=$rc"
active() { for _ in $(seq 1 ${2:-30}); do [[ $(systemctl is-active "$NAME") = "$1" ]] && return 0; sleep .5; done; return 1; }
active active && ok "the core is active after the installer" || bad "core not active after the installer"
[[ $(grep -c -- "--socket $second\$" /etc/systemd/system/$NAME) = 1 ]] &&
    ok "the installed unit names the socket the installer checked" || bad "installed unit: $(grep ExecStart= /etc/systemd/system/$NAME)"
pid=$(systemctl show -p MainPID --value "$NAME")
[[ $pid -gt 0 && $(tr '\0' ' ' < /proc/$pid/cmdline) = *"--socket $second "* ]] &&
    ok "the running core got the checked socket" || bad "running core: $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null)"
[[ -L /etc/systemd/system/mariadb.service.wants/$NAME ]] && ok "enable made the mariadb.service.wants link" || bad "no mariadb.service.wants link"
systemctl stop mariadb.service
active inactive && ok "stopping MariaDB through systemd stops the core (Requires=)" || bad "core after the MariaDB stop: $(systemctl is-active "$NAME")"
systemctl start mariadb.service
active active 40 && ok "starting MariaDB again starts the core again" || bad "core after the MariaDB start: $(systemctl is-active "$NAME")"
systemctl restart mariadb.service
active active 40 && ok "restarting MariaDB keeps the core running" || bad "core after the MariaDB restart: $(systemctl is-active "$NAME")"
[[ $fail = 0 ]] && echo "PASS task-core-unit (static and live systemd)" || echo "FAIL task-core-unit"
exit $fail
