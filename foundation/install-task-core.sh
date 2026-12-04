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
# The unit runs the core on this same socket (ExecStart is written with it below); a path that the
# unit line cannot carry unquoted is refused.
[[ $socket =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "The socket path may contain only letters, digits, . _ / and -." >&2; exit 2; }
account=nexus-task-core
getent group "$account" >/dev/null || groupadd --system "$account"
getent passwd "$account" >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid "$account" "$account"
refuse() { echo "$1" >&2; exit 1; }
# An account that already existed is checked in full before any role is granted to it; on any
# mismatch nothing is changed. Its own account and group only: no console, owner, update or
# administrator group, no login shell, a locked password and no home it could write to.
entry=$(getent passwd "$account") || refuse "The task core account cannot be read."
IFS=: read -r _ _ uid _ _ home shell <<< "$entry"
[[ $uid =~ ^[0-9]+$ && $uid -gt 0 && $(id -gn "$account") = "$account" && $(id -Gn "$account") = "$account" ]] ||
    refuse "The task core account must be a separate unprivileged account in its own group only."
for group in sudo adm wheel; do
    [[ " $(id -Gn "$account") " != *" $group "* ]] || refuse "The task core account must not be in the $group group."
done
[[ $shell = /usr/sbin/nologin || $shell = /bin/false ]] ||
    refuse "The task core account must not have a login shell."
status=$(passwd -S "$account") || refuse "The password state of the task core account cannot be read."
read -r _ state _ <<< "$status"
[[ $state = L ]] || refuse "The task core account must have a locked password."
if [[ -e $home || -L $home ]]; then
    [[ $home = /* && -d $home && ! -L $home && $(stat -c '%u' -- "$home") = 0 ]] &&
        (( ($(stat -c '0%a' -- "$home") & 8#022) == 0 )) ||
        refuse "The home directory of the task core account must not exist or be a root directory it cannot write to."
else
    [[ $home = /* ]] || refuse "The home directory of the task core account must be an absolute path."
fi
db() { mariadb --no-defaults --protocol=socket --socket="$socket" --batch --skip-column-names "$@"; }
[[ $(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='nexus_task_core' AND CONVERT(is_role USING utf8mb4)='Y'") = 1 ]] || {
    echo "Install the task book schema first." >&2; exit 1; }
count=$(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='$account'")
if [[ $count = 0 ]]; then
    db -e "CREATE USER '$account'@'localhost' IDENTIFIED VIA unix_socket"
else
    local_socket=$(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='$account' AND Host='localhost' AND plugin='unix_socket'")
    [[ $count:$local_socket = 1:1 ]] || { echo "Task core login collision." >&2; exit 1; }
    # An existing login may hold only this role. Anything else needs an administrator. The grants
    # are read completely before any GRANT; a failed or empty read stops here.
    grants=$(db -e "SHOW GRANTS FOR '$account'@'localhost'") ||
        refuse "The grants of the existing task core login cannot be read."
    [[ -n $grants ]] || refuse "The grants of the existing task core login cannot be read."
    while IFS= read -r line; do
        case "$line" in
            'GRANT USAGE ON *.* TO `nexus-task-core`@`localhost` IDENTIFIED VIA unix_socket') ;;
            'GRANT `nexus_task_core` TO `nexus-task-core`@`localhost`') ;;
            'SET DEFAULT ROLE `nexus_task_core` FOR `nexus-task-core`@`localhost`') ;;
            *) echo "Unexpected existing task core grant or authentication method." >&2; exit 1 ;;
        esac
    done <<< "$grants"
fi
db -e "GRANT nexus_task_core TO '$account'@'localhost';
SET DEFAULT ROLE nexus_task_core FOR '$account'@'localhost';"
if [[ $with_systemd = 0 ]]; then
    echo "Task core login ready."
    exit 0
fi
[[ -f /opt/redimo-nexus/current/task_core_service.py ]] || { echo "Install the release files first." >&2; exit 1; }
unit=/etc/systemd/system/redimo-nexus-task-core.service
default='ExecStart=/usr/bin/python3 -I -B /opt/redimo-nexus/current/task_core_service.py --socket /run/mysqld/mysqld.sock'
wanted="ExecStart=/usr/bin/python3 -I -B /opt/redimo-nexus/current/task_core_service.py --socket $socket"
[[ $(grep -c '^ExecStart=' redimo-nexus-task-core.service) = 1 && $(grep -cxF -- "$default" redimo-nexus-task-core.service) = 1 ]] ||
    refuse "The task core unit of this release has an unexpected ExecStart line."
tmp=$(mktemp /etc/systemd/system/.redimo-nexus-task-core.XXXXXX)
awk -v line="$wanted" '/^ExecStart=/ { print line; next } { print }' redimo-nexus-task-core.service > "$tmp"
[[ $(grep -c '^ExecStart=' "$tmp") = 1 && $(grep -cxF -- "$wanted" "$tmp") = 1 ]] || { rm -f -- "$tmp"; refuse "The task core unit could not be written for this socket."; }
chown root:root "$tmp"; chmod 0644 "$tmp"; mv -f -- "$tmp" "$unit"
systemctl daemon-reload
systemctl reenable redimo-nexus-task-core.service
systemctl restart redimo-nexus-task-core.service
systemctl is-active --quiet redimo-nexus-task-core.service
[[ $(systemctl show -p ExecStart --value redimo-nexus-task-core.service) = *"--socket $socket "* ]] ||
    refuse "The running task core unit does not use the socket that was checked."
echo "Task core service running."
