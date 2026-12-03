#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Initialise a dedicated, empty, local MariaDB installation.
set -eu
[ "$#" = 2 ] || { echo "Usage: init-owner-db.sh SOCKET SERVICE_OS_USER | --grant-updates SOCKET" >&2; exit 2; }
cd -- "$(dirname -- "$0")"
sha256sum --strict -c SHA256SUMS >/dev/null
db() { mariadb --no-defaults --protocol=socket --socket="$socket" --batch --skip-column-names "$@"; }
grant_updates() {
    routines=$(db -e "SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema='nexus' AND routine_type='PROCEDURE'
        AND routine_name IN ('notification_release_verified','notification_release_check_status')")
    [ "$routines" = 2 ] || { echo "Install the release observation procedures first." >&2; return 1; }
    count=$(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='nexus-update'")
    binding=$(db -e "SELECT COUNT(*) FROM nexus.notification_publisher WHERE module_key='nexus-release'
        AND BINARY login_identity=BINARY 'nexus-update@localhost'")
    if [ "$count" = 0 ]; then
        if [ "$binding" = 0 ]; then
            db -e "INSERT INTO nexus.notification_publisher(module_key,login_identity) VALUES('nexus-release','nexus-update@localhost')"
        fi
        db -e "CREATE USER 'nexus-update'@'localhost' IDENTIFIED VIA unix_socket"
    else
        [ "$binding" = 1 ] || { echo "Existing update checker account has no Nexus binding." >&2; return 1; }
        local_socket=$(db -e "SELECT COUNT(*) FROM mysql.user WHERE User='nexus-update' AND Host='localhost' AND plugin='unix_socket'")
        [ "$count:$local_socket" = 1:1 ] || { echo "Update checker account collision." >&2; return 1; }
        # The existing account must already be a local, exclusive checker. A
        # broad grant, role or alternate authentication method needs an admin.
        grants=$(db -e "SHOW GRANTS FOR 'nexus-update'@'localhost'")
        printf '%s\n' "$grants" | while IFS= read -r line; do
            case "$line" in
                'GRANT USAGE ON *.* TO `nexus-update`@`localhost` IDENTIFIED VIA unix_socket') ;;
                'GRANT EXECUTE ON PROCEDURE `nexus`.`notification_release_verified` TO `nexus-update`@`localhost`') ;;
                'GRANT EXECUTE ON PROCEDURE `nexus`.`notification_release_check_status` TO `nexus-update`@`localhost`') ;;
                *) echo "Unexpected existing checker grant or authentication method." >&2; exit 1 ;;
            esac
        done || return 1
    fi
    db -e "GRANT EXECUTE ON PROCEDURE nexus.notification_release_verified TO 'nexus-update'@'localhost';
           GRANT EXECUTE ON PROCEDURE nexus.notification_release_check_status TO 'nexus-update'@'localhost';"
}
if [ "$1" = --grant-updates ]; then
    socket=$2
    [ -S "$socket" ] || exit 2
    grant_updates
    exit
fi
socket=$1
service_user=$2
case "$service_user" in ''|nexus-update|*[!a-z_0-9-]*) echo "Invalid service account" >&2; exit 2;; esac
[ "${#service_user}" -le 32 ] && [ "$(id -u "$service_user")" -gt 0 ] || exit 2
[ -S "$socket" ] || { echo "Missing local database socket" >&2; exit 2; }
existing=$(db -e "SELECT (SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='nexus')+(SELECT COUNT(*) FROM mysql.user WHERE User IN ('$service_user','nexus_owner_console','nexus-update','nexus_notification_publisher'))")
[ "$existing" = 0 ] || { echo "Existing schema, role or account: initialise a clean instance or use the existing installation." >&2; exit 1; }
db < foundation-mariadb.sql
db < owner-chat.sql
db < message-uploads.sql
db < attachment-readers.sql
db < migration-task.sql
db < provider-catalog.sql
db < provider-mode.sql
db < chat-goal.sql
db < notifications.sql
db < owner-setup.sql
db < thread-recipients.sql
db < agent-readiness.sql
db < subscription-calendar.sql
db < manager-bootstrap.sql
db < start-knowledge.sql
db < vector-documents.sql
db < risk-consent.sql
db < browser-first.sql
db < bootstrap-access.sql
# Only a newly created database offers the Ubuntu password bootstrap.
db -e "INSERT INTO nexus.browser_password_setup(singleton) VALUES(1)"
# Only this clean-schema path creates the short initial enrollment window.
db -e "INSERT INTO nexus.browser_first_install(singleton) VALUES(1)"
db < design-catalog.sql
db < project-import.sql
db < organization-register.sql
db < m3-task-ledger.sql
db < m3-task-recipient-scope.sql
db -e "CREATE USER '$service_user'@'localhost' IDENTIFIED VIA unix_socket;
GRANT nexus_owner_console TO '$service_user'@'localhost';
SET DEFAULT ROLE nexus_owner_console FOR '$service_user'@'localhost';"
grant_updates
echo "Owner database ready."
