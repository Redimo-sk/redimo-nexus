#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# R7 N3 (R6c): bridge-accounts.sh registrar against a real MariaDB in a disposable container (root, no network).
# Every refusal of the precondition must leave no Unix account and no database login behind.
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd); script=${1:-$here/foundation/bridge-accounts.sh}
[[ $EUID = 0 ]] || { echo "Run as root in a disposable container." >&2; exit 2; }
sql() { /usr/bin/mariadb --no-defaults --protocol=socket -N -B -e "$1"; }
fail=0
reset() {
  sql "DROP DATABASE IF EXISTS nexus; DROP DATABASE IF EXISTS other; CREATE DATABASE nexus; CREATE DATABASE other;
       DROP USER IF EXISTS 'nexus-bridge-registrar'@localhost;"
  userdel nexus-bridge-registrar >/dev/null 2>&1; groupdel nexus-bridge-registrar >/dev/null 2>&1; true
}
proc() { sql "CREATE PROCEDURE $1.$2() BEGIN END"; }
func() { sql "CREATE FUNCTION $1.$2(w VARCHAR(80)) RETURNS BOOL DETERMINISTIC RETURN $3"; }
check() {  # name, expected rc, expected account (yes/no), optional "down": the database socket is away during the run
  [[ ${4:-} = down ]] && mv /run/mysqld/mysqld.sock /run/mysqld/mysqld.sock.off
  bash "$script" registrar >/tmp/registrar.out 2>&1; rc=$?
  [[ ${4:-} = down ]] && mv /run/mysqld/mysqld.sock.off /run/mysqld/mysqld.sock  # back before the account is counted
  if getent passwd nexus-bridge-registrar >/dev/null || [[ $(sql "SELECT COUNT(*) FROM mysql.global_priv WHERE User='nexus-bridge-registrar'") != 0 ]]
  then acct=yes; else acct=no; fi
  if [[ $rc = "$2" && $acct = "$3" ]]; then echo "PASS $1: rc=$rc account=$acct"
  else echo "FAIL $1: rc=$rc account=$acct (expected rc=$2 account=$3): $(tr '\n' ' ' </tmp/registrar.out)"; fail=1; fi
}
reset; proc nexus bridge_register_local; func nexus bridge_minimal_principal 1; check "procedure and function, minimal" 0 yes
reset; proc nexus bridge_register_local; func nexus bridge_minimal_principal 0; check "procedure and function, other rights" 3 yes
reset; proc nexus bridge_register_local; check "function missing" 5 no
reset; func nexus bridge_minimal_principal 1; check "procedure missing" 5 no
reset; func nexus bridge_register_local 1; func nexus bridge_minimal_principal 1; check "both names as functions" 5 no
reset; proc nexus bridge_register_local; proc nexus bridge_minimal_principal; check "both names as procedures" 5 no
reset; func nexus bridge_register_local 1; proc nexus bridge_minimal_principal; check "both names with the wrong type" 5 no
reset; proc other bridge_register_local; func other bridge_minimal_principal 1; check "right routines in another schema" 5 no
reset; proc nexus bridge_register_local; func nexus bridge_minimal_principal 1; check "database not reachable" 5 no down
[[ $fail = 0 ]] && echo "PASS bridge-accounts.sh registrar precondition" || echo "FAIL bridge-accounts.sh registrar precondition"
exit $fail
