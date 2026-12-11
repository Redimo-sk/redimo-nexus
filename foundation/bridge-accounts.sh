#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Root only. Provision the minimal principals of the local bridge:
#   registrar            -> Unix nexus-bridge-registrar + DB unix_socket login, EXECUTE bridge_register_local only
#   grok-registrar       -> Unix nexus-grok-bridge-registrar + DB unix_socket login, Grok context and registration only
#   worker <agent id>    -> Unix nxbridge-<id> (uid/gid 61000+id) + DB login, EXECUTE bridge_read/ack/reply only
# Idempotent. Any other privilege of these logins makes bridge_minimal_principal() refuse them.
set -euo pipefail
[[ $EUID = 0 ]] || { echo "Run as root." >&2; exit 2; }
db() { /usr/bin/mariadb --no-defaults --protocol=socket -N -B "$@"; }
case "${1:-}" in
  registrar)
    # R7 N3 (R6c, round 1): every check before the first change; unit 0064 brings the procedure and the check.
    # R7 N3 round 2: exactly the procedure and the function of that name in the nexus schema, by type.
    n=$(db -e "SELECT CONCAT(COALESCE(SUM(ROUTINE_NAME = 'bridge_register_local' AND ROUTINE_TYPE = 'PROCEDURE'), 0), ',',
                      COALESCE(SUM(ROUTINE_NAME = 'bridge_minimal_principal' AND ROUTINE_TYPE = 'FUNCTION'), 0))
               FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = 'nexus'
               AND ROUTINE_NAME IN ('bridge_register_local', 'bridge_minimal_principal')") ||
      { echo "MariaDB is not reachable over its socket: start it first. Nothing changed." >&2; exit 5; }
    [[ $n = 1,1 ]] || { echo "The database lacks the local bridge procedures (unit 0064). Nothing changed." >&2; exit 5; }
    getent passwd nexus-bridge-registrar >/dev/null || useradd --system --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin --user-group nexus-bridge-registrar
    db -e "CREATE USER IF NOT EXISTS 'nexus-bridge-registrar'@localhost IDENTIFIED VIA unix_socket;
           GRANT EXECUTE ON PROCEDURE nexus.bridge_register_local TO 'nexus-bridge-registrar'@localhost;"
    # R7 N3 (R6c): the same check as grok-registrar; an existing login with other rights stops the install here.
    [[ $(db -e "SELECT nexus.bridge_minimal_principal('nexus-bridge-registrar')") = 1 ]] || { echo "Invalid bridge registrar grants." >&2; exit 3; } ;;
  grok-registrar)
    name=nexus-grok-bridge-registrar
    getent passwd "$name" >/dev/null || useradd --system --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin --user-group "$name"
    db -e "CREATE USER IF NOT EXISTS '$name'@localhost IDENTIFIED VIA unix_socket;
           GRANT EXECUTE ON PROCEDURE nexus.bridge_grok_context TO '$name'@localhost;
           GRANT EXECUTE ON PROCEDURE nexus.bridge_register_grok TO '$name'@localhost;"
    [[ $(db -e "SELECT nexus.bridge_minimal_principal('$name')") = 1 ]] || { echo "Invalid Grok registrar grants." >&2; exit 3; } ;;
  worker)
    id=${2:-}; [[ $id =~ ^[1-9][0-9]{0,2}$ ]] || { echo "agent id 1..999" >&2; exit 2; }
    name="nxbridge-$id"; uid=$((61000 + id))
    if ! getent passwd "$name" >/dev/null; then
      getent group "$name" >/dev/null || groupadd --system --gid "$uid" "$name"
      useradd --system --uid "$uid" --gid "$uid" --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$name"
    fi
    [[ $(id -u "$name") = "$uid" && $(id -g "$name") = "$uid" ]] || { echo "$name has an unexpected uid/gid" >&2; exit 3; }
    db -e "CREATE USER IF NOT EXISTS '$name'@localhost IDENTIFIED VIA unix_socket;
           GRANT EXECUTE ON PROCEDURE nexus.bridge_read TO '$name'@localhost;
           GRANT EXECUTE ON PROCEDURE nexus.bridge_ack TO '$name'@localhost;
           GRANT EXECUTE ON PROCEDURE nexus.bridge_reply TO '$name'@localhost;" ;;
  *) echo "Usage: bridge-accounts.sh registrar | grok-registrar | worker <agent id>" >&2; exit 2 ;;
esac
