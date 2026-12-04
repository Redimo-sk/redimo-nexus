#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# The audit triggers of foundation/audit-triggers.sql (unit 0038) against a disposable MariaDB, as root:
#   - a pass-through error (1205, 1213) while recording the gap row is re-raised: the original write does not pass;
#   - a warning before the error does not change the decision (handlers by code and SQLSTATE);
#   - the unit stops before any change when the account that runs it has no TRIGGER privilege, and at its end
#     when a DEFINER of an audit trigger does not exist.
# Usage: test-audit-triggers.sh OLD NEW   (OLD is unused; same interface as the other release tests). Synthetic data only.
set -uo pipefail
[[ $EUID = 0 && $# = 2 && -f $2/init-owner-db.sh && -f $2/audit-triggers.sql ]] || { echo "usage: $0 OLD NEW (as root)"; exit 2; }
NEW=$(realpath "$2")
W=$(mktemp -d /tmp/nexus-audit-test.XXXXXX); chmod 0755 "$W"
fail=0; pid=
ok()  { echo "OK   $*"; }
bad() { echo "FAIL $*"; fail=1; }
cleanup() { [[ -n $pid ]] && { kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; }; userdel probeddl 2>/dev/null; rm -rf -- "$W"; }
trap cleanup EXIT
getent passwd nexus-console >/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin nexus-console
d=$W/db; mkdir -m 0755 "$d"; chown mysql: "$d"
mariadb-install-db --no-defaults --user=mysql --datadir="$d/data" >"$d/install.log" 2>&1 || { tail -5 "$d/install.log"; exit 1; }
mariadbd --no-defaults --user=mysql --datadir="$d/data" --socket="$d/db.sock" --skip-networking \
    --character-set-server=utf8mb4 --collation-server=utf8mb4_general_ci --log-error="$d/error.log" & pid=$!
for _ in $(seq 1 100); do mariadb --no-defaults --socket="$d/db.sock" -N -e 'SELECT 1' >/dev/null 2>&1 && break; sleep .2; done
chmod 0777 "$d/db.sock"; S=$d/db.sock
(cd "$NEW" && sh ./init-owner-db.sh "$S" nexus-console >/dev/null) || { bad "install"; exit 1; }
q()  { mariadb --no-defaults --socket="$S" -N --batch nexus -e "$1"; }
qd() { printf 'DELIMITER //\n%s//\nDELIMITER ;\n' "$1" | mariadb --no-defaults --socket="$S" -N --batch nexus; }
title() { q "SELECT title FROM owner_thread WHERE thread_key='first'"; }
triggers() { q "SELECT CONCAT(COUNT(*), ' ', GROUP_CONCAT(DISTINCT DEFINER)) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='nexus' AND TRIGGER_NAME LIKE 'audit\_%'"; }
[[ $(triggers) = "120 root@localhost" ]] && ok "the runner installed 120 audit triggers with DEFINER root@localhost" || bad "installed triggers: $(triggers)"
q "SET @nexus_request_id='req-base'; UPDATE owner_thread SET title='base' WHERE thread_key='first'"

# Finding 1: an ordinary failure of the pending row followed by 1205 or 1213 on the gap row ends the write.
q "CREATE TRIGGER probe_audit_fail BEFORE INSERT ON audit_pending FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='probe audit failure'"
for code in 1205:HY000 1213:40001; do
    q "CREATE TRIGGER probe_gap_conflict BEFORE INSERT ON audit_gap FOR EACH ROW SIGNAL SQLSTATE '${code#*:}' SET MYSQL_ERRNO=${code%:*}, MESSAGE_TEXT='probe gap conflict'"
    out=$(q "SET @nexus_request_id='req-g${code%:*}'; UPDATE owner_thread SET title='never after gap' WHERE thread_key='first'" 2>&1); rc=$?
    [[ $rc != 0 && $out = *"${code%:*}"* && $(title) = base && $(q "SELECT COUNT(*) FROM audit_gap WHERE request_id='req-g${code%:*}'") = 0 ]] \
        && ok "error ${code%:*} while recording the gap is re-raised: the original write does not pass" || bad "gap error ${code%:*}: rc=$rc $out"
    q "DROP TRIGGER probe_gap_conflict"
done
q "SET @nexus_request_id='req-gap'; UPDATE owner_thread SET title='kept with a gap' WHERE thread_key='first'"
[[ $(title) = 'kept with a gap' && $(q "SELECT COUNT(*) FROM audit_gap WHERE request_id='req-gap'") = 1 ]] \
    && ok "an ordinary failure of the pending row is still recorded as a gap and the write commits" || bad "ordinary gap"
q "DROP TRIGGER probe_audit_fail"

# Finding 2: a warning before the error does not change the decision.
qd "CREATE TRIGGER probe_audit_warn BEFORE INSERT ON audit_pending FOR EACH ROW BEGIN
   SIGNAL SQLSTATE '01000' SET MYSQL_ERRNO=1265, MESSAGE_TEXT='probe warning';
   SIGNAL SQLSTATE 'HY000' SET MYSQL_ERRNO=1205, MESSAGE_TEXT='probe conflict after a warning'; END"
out=$(q "SET @nexus_request_id='req-w1205'; UPDATE owner_thread SET title='never after warning' WHERE thread_key='first'" 2>&1); rc=$?
[[ $rc != 0 && $out = *1205* && $(title) = 'kept with a gap' && $(q "SELECT COUNT(*) FROM audit_gap WHERE request_id='req-w1205'") = 0 ]] \
    && ok "a warning before 1205 does not change the decision: the error is re-raised" || bad "warning then 1205: rc=$rc $out"
q "DROP TRIGGER probe_audit_warn"
qd "CREATE TRIGGER probe_audit_warn BEFORE INSERT ON audit_pending FOR EACH ROW BEGIN
   SIGNAL SQLSTATE '01000' SET MYSQL_ERRNO=1213, MESSAGE_TEXT='probe warning with a pass-through number';
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='probe ordinary failure'; END"
q "SET @nexus_request_id='req-w45000'; UPDATE owner_thread SET title='kept after a warning' WHERE thread_key='first'"
[[ $(title) = 'kept after a warning' && $(q "SELECT COUNT(*) FROM audit_gap WHERE request_id='req-w45000'") = 1 ]] \
    && ok "a warning carrying 1213 before an ordinary error does not re-raise: the write commits with a gap" || bad "warning then ordinary error"
q "DROP TRIGGER probe_audit_warn"

# Finding 3: the DEFINER checks of the unit itself.
useradd --no-create-home --shell /usr/sbin/nologin probeddl
mariadb --no-defaults --socket="$S" -e "CREATE USER 'probeddl'@'localhost' IDENTIFIED VIA unix_socket;
  GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, CREATE ROUTINE, ALTER ROUTINE, EXECUTE ON nexus.* TO 'probeddl'@'localhost';
  GRANT SELECT ON mysql.user TO 'probeddl'@'localhost'; GRANT SELECT ON mysql.db TO 'probeddl'@'localhost';
  GRANT SELECT ON mysql.tables_priv TO 'probeddl'@'localhost'"
out=$(runuser -u probeddl -- mariadb --no-defaults --socket="$S" nexus < "$NEW/audit-triggers.sql" 2>&1); rc=$?
[[ $rc != 0 && $out = *audit_definer_without_trigger_privilege* && $(triggers) = "120 root@localhost" ]] \
    && ok "an account without TRIGGER is refused before any change (triggers and DEFINER unchanged)" || bad "no TRIGGER: rc=$rc $out / $(triggers)"
mariadb --no-defaults --socket="$S" -e "GRANT TRIGGER ON nexus.person TO 'probeddl'@'localhost'"
out=$(runuser -u probeddl -- mariadb --no-defaults --socket="$S" nexus < "$NEW/audit-triggers.sql" 2>&1); rc=$?
[[ $rc != 0 && $out = *audit_definer_without_trigger_privilege* && $(triggers) = "120 root@localhost" ]] \
    && ok "TRIGGER on one table out of 40 is not enough" || bad "one table: rc=$rc $out"
sed "s/^CREATE OR REPLACE TRIGGER \`audit_person_i\`/CREATE OR REPLACE DEFINER='probeghost'@'localhost' TRIGGER \`audit_person_i\`/" \
    "$NEW/audit-triggers.sql" > "$W/ghost.sql"
[[ $(grep -c probeghost "$W/ghost.sql") = 1 ]] || bad "ghost fixture"
out=$(mariadb --no-defaults --socket="$S" nexus < "$W/ghost.sql" 2>&1); rc=$?
[[ $rc != 0 && $out = *audit_definer_missing* ]] && ok "a DEFINER account that does not exist stops the unit at its end check" || bad "missing definer: rc=$rc $out"
mariadb --no-defaults --socket="$S" nexus < "$NEW/audit-triggers.sql" && [[ $(triggers) = "120 root@localhost" ]] \
    && ok "rerunning the unit as root restores DEFINER root@localhost on all 120 triggers" || bad "restore: $(triggers)"
mariadb --no-defaults --socket="$S" -e "DROP USER 'probeddl'@'localhost'"
python3 -I "$(dirname "$(realpath "$0")")/gen_audit_triggers.py" "$S" --check --file "$NEW/audit-triggers.sql" >/dev/null \
    && ok "audit-triggers.sql matches the generator on this schema" || bad "generator check"
[[ $fail = 0 ]] && echo "RESULT AUDIT TRIGGERS PASS" || echo "RESULT AUDIT TRIGGERS FAIL"
exit $fail
