#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Install the task book core service: OS account, local database login, systemd unit.
# Idempotent; run as root after the schema is in place. Usage:
#   install-task-core.sh SOCKET [--no-systemd]
# --no-systemd stops after the account and the login (isolated tests without systemd).
set -euo pipefail
cd -- "$(dirname -- "$0")"
[[ $EUID = 0 && $# -ge 1 && $# -le 2 ]] || { echo "Usage: install-task-core.sh SOCKET [--no-systemd]" >&2; exit 2; }
socket=$1
with_systemd=1
if [[ $# = 2 ]]; then
    [[ $2 = --no-systemd ]] || exit 2
    with_systemd=0
fi
[[ -S $socket ]] || { echo "Missing local database socket" >&2; exit 2; }
account=nexus-task-core
getent group "$account" >/dev/null || groupadd --system "$account"
getent passwd "$account" >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$account" "$account"
# Its own account and group only: no console, owner or update group.
[[ $(id -u "$account") -gt 0 && $(id -gn "$account") = "$account" && $(id -Gn "$account") = "$account" ]] || {
    echo "The task core account must be a separate unprivileged account in its own group only." >&2; exit 1; }
db() { mariadb --no-defaults --protocol=socket --socket="$socket" --batch --skip-column-names "$@"; }
[[ $(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='nexus_task_core' AND is_role='Y'") = 1 ]] || {
    echo "Install the task book schema first." >&2; exit 1; }
count=$(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='$account'")
if [[ $count = 0 ]]; then
    db -e "CREATE USER '$account'@'localhost' IDENTIFIED VIA unix_socket"
else
    local_socket=$(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='$account' AND Host='localhost' AND plugin='unix_socket'")
    [[ $count:$local_socket = 1:1 ]] || { echo "Task core login collision." >&2; exit 1; }
    # An existing login may hold only this role. Anything else needs an administrator.
    while IFS= read -r line; do
        case "$line" in
            'GRANT USAGE ON *.* TO `nexus-task-core`@`localhost` IDENTIFIED VIA unix_socket') ;;
            'GRANT `nexus_task_core` TO `nexus-task-core`@`localhost`') ;;
            'SET DEFAULT ROLE `nexus_task_core` FOR `nexus-task-core`@`localhost`') ;;
            *) echo "Unexpected existing task core grant or authentication method." >&2; exit 1 ;;
        esac
    done < <(db -e "SHOW GRANTS FOR '$account'@'localhost'")
fi
db -e "GRANT nexus_task_core TO '$account'@'localhost';
SET DEFAULT ROLE nexus_task_core FOR '$account'@'localhost';"
if [[ $with_systemd = 0 ]]; then
    echo "Task core login ready."
    exit 0
fi
[[ -f /opt/redimo-nexus/current/task_core_service.py ]] || { echo "Install the release files first." >&2; exit 1; }
install -o root -g root -m 0644 redimo-nexus-task-core.service /etc/systemd/system/redimo-nexus-task-core.service
systemctl daemon-reload
systemctl enable --now redimo-nexus-task-core.service
systemctl is-active --quiet redimo-nexus-task-core.service
echo "Task core service running."
