#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Administrator step for one Claude manager seat (docs/claude-manager-admin.md), run as root on the node.

  claude-manager-seat.py grant  --login L --connection CID --project P --valid-until 'YYYY-MM-DD HH:MM:SS'
  claude-manager-seat.py revoke --login L --connection CID

grant: the database login of the Unix account L (unix_socket, no password), the manager grants of
nexus_mcp.manager_grant_statements and EXECUTE on the five terminal routines, trust D2 of the agent of
the selected Claude connection CID, one task_agent_binding row for L, task_agent_scope rows for the
threads of project P only (the agent's scope becomes exactly these threads), and the nomination
mcp_terminal_account (CID, L, no account pin, bounded validity). P must be a project to which the owner
added this connection in the console (project_member, source owner-manager-assignment). The holder
confirms the nomination in the official launcher; this script never sees an account pin, password,
token or key. No grant on agent_public_pickup or agent_reply_public.

Safety:
- Every run holds the named lock nexus.claude_manager_seat for its whole duration, so two runs never
  overlap. The rows are written in one transaction that re-reads the nomination holder, the project
  membership and the login binding with locking reads and refuses on any mismatch.
- An existing login is used only when it belongs to this seat: localhost, unix_socket and no privilege
  except EXECUTE on the seat routines. Anything else is refused before any change.
- CREATE USER and GRANT commit implicitly in MariaDB. When any step fails (login, any GRANT, the grant
  check or the rows), the script removes the grants this run added and a login this run created, reads
  the result back and reports cleanup_incomplete when anything is left. The grants are read back and
  compared with the expected set before the rows are written; success is printed only after that.

revoke: only when the nomination (CID, L) exists; otherwise nothing changes. Ends the nomination and
the binding of L for the agent of CID, revokes the seat routines and drops the database login only when
it holds no privilege outside this seat (otherwise the login is kept and reported). The owner removes
the project membership in the console. Prints one JSON object; exit 0 on success.
"""
import argparse
import json
import os
import pwd
import re
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import nexus_mcp  # noqa: E402

TERMINAL_PROCEDURES = ("mcp_terminal_offer", "mcp_terminal_confirm_offer", "mcp_terminal_confirm",
                       "mcp_terminal_launch_scope", "mcp_terminal_resume_scope", "bridge_launch_context")
LOGIN = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
LOCK = "nexus.claude_manager_seat"
# Test hook only (tools/test_claude_manager_seat.py, tools/test_claude_manager_seat_k2.py): a synthetic
# failure at one step. Values: login, grant:N (before the N-th GRANT, 1-based), after_grants, check, and
# the suffix ",no_cleanup" to skip the cleanup so that its check can be observed. Every failure keeps
# the refusal prefix rows_failed_grants_undone of the first version.
FAULT = os.environ.get("CLAUDE_MANAGER_SEAT_FAULT", "")


class Refused(Exception):
    pass


class Db:
    def __init__(self, socket, client):
        self.base = [client, "--no-defaults", "--protocol=socket", "--socket=" + socket, "--batch",
                     "--skip-column-names", "nexus"]

    def run(self, sql, check=True):
        done = subprocess.run(self.base, input=sql, text=True, capture_output=True)
        if check and done.returncode:
            raise Refused("database: " + last_line(done.stderr))
        return done

    def rows(self, sql):
        return [line.split("\t") for line in self.run(sql).stdout.splitlines() if line]

    def value(self, sql):
        rows = self.rows(sql)
        return rows[0][0] if rows else None


class SeatLock:
    """One client session that holds GET_LOCK(LOCK) until close()."""

    def __init__(self, db):
        self.proc = subprocess.Popen(db.base + ["--unbuffered"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True)
        self.proc.stdin.write(f"SELECT GET_LOCK('{LOCK}',60);\n")
        self.proc.stdin.flush()
        if self.proc.stdout.readline().strip() != "1":
            self.close()
            raise Refused("seat_lock_unavailable")

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def last_line(text):
    return (text.strip().splitlines() or ["error"])[-1]


def q(value):
    """Quote a value already validated against a strict pattern."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def check_login(login):
    if not LOGIN.fullmatch(login or ""):
        raise Refused("invalid_login")
    try:
        entry = pwd.getpwnam(login)
    except KeyError:
        raise Refused("unix_account_missing") from None
    if entry.pw_uid < 1000:
        raise Refused("system_account_refused")
    return login


def check_connection(cid):
    try:
        if str(uuid.UUID(cid)) != cid:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise Refused("invalid_connection") from None
    return cid


def granted(db, login):
    return {r[0] for r in db.rows(f"SELECT Routine_name FROM mysql.procs_priv WHERE User={q(login)} "
                                  "AND Host='localhost' AND Db='nexus' AND FIND_IN_SET('Execute',Proc_priv)")}


def grant_names():
    return [s.split("PROCEDURE nexus.", 1)[1].split(" TO ", 1)[0]
            for s in nexus_mcp.manager_grant_statements("x")] + list(TERMINAL_PROCEDURES)


def login_state(db, login):
    """None when the login does not exist; else (owned, routines). owned: localhost only, unix_socket,
    and SHOW GRANTS lists nothing but USAGE and EXECUTE on a seat routine."""
    hosts = [r[0] for r in db.rows(f"SELECT Host FROM mysql.user WHERE User={q(login)}")]
    if not hosts:
        return None
    if hosts != ["localhost"]:
        return False, set()
    allowed = {f"GRANT USAGE ON *.* TO `{login}`@`localhost` IDENTIFIED VIA unix_socket"}
    allowed |= {f"GRANT EXECUTE ON PROCEDURE `nexus`.`{n}` TO `{login}`@`localhost`" for n in grant_names()}
    lines = [r[0] for r in db.rows(f"SHOW GRANTS FOR {q(login)}@'localhost'")]
    if not lines:
        raise Refused("grants_unreadable")
    return all(line in allowed for line in lines), granted(db, login)


def fault(step):
    if FAULT.split(",")[0] == step:
        raise Refused("synthetic fault at " + step)


def grant(db, login, cid, project, valid_until):
    check_login(login)
    check_connection(cid)
    if type(project) is not int or project < 1:
        raise Refused("invalid_project")
    try:
        until = datetime.strptime(valid_until, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        raise Refused("invalid_valid_until") from None
    row = db.rows(f"""SELECT c.agent_id FROM readiness_connection c
        JOIN readiness_selected s ON s.connection_id=c.connection_id AND s.agent_id=c.agent_id
        WHERE c.connection_id={q(cid)} AND c.access_mode='subscription'
        AND BINARY c.access_method='claude_manager_terminal'""")
    if len(row) != 1:
        raise Refused("connection_not_selected_claude_terminal")
    agent = int(row[0][0])
    if db.value(f"SELECT task_now()<{q(until)}") != "1":
        raise Refused("valid_until_not_in_future")
    # The project role the owner gave this connection in the console (owner_edit_project_manager).
    member = f"""EXISTS(SELECT 1 FROM project p JOIN project_member m ON m.project_id=p.id
        WHERE p.id={project} AND p.status='active' AND m.agent_id={agent} AND m.source='owner-manager-assignment'
        AND BINARY m.source_ref=BINARY {q(cid)} AND m.owner_person_id=p.owner_person_id AND m.created_by='owner-console'
        AND m.is_active AND m.valid_from<=CURRENT_TIMESTAMP(3) AND (m.valid_to IS NULL OR m.valid_to>CURRENT_TIMESTAMP(3)))"""
    if db.value("SELECT " + member) != "1":
        raise Refused("agent_not_project_member")
    threads = [int(r[0]) for r in db.rows(f"SELECT id FROM owner_thread WHERE project_id={project} ORDER BY id")]
    if not threads:
        raise Refused("project_without_threads")
    other = db.value(f"SELECT agent_id FROM task_agent_binding WHERE login_name={q(login)} "
                     "AND (valid_to IS NULL OR valid_to>task_now())")
    if other is not None and int(other) != agent:
        raise Refused("login_bound_to_another_agent")
    holder = db.value(f"SELECT login_name FROM mcp_terminal_account WHERE connection_id={q(cid)}")
    if holder is not None and holder != login:
        raise Refused("connection_nominated_for_another_login")
    state = login_state(db, login)
    if state is not None and not state[0]:
        raise Refused("login_not_owned_by_seat")
    existed = state is not None
    before = state[1] if existed else set()
    who = f"{q(login)}@'localhost'"
    names = grant_names()
    try:
        if not existed:
            db.run(f"CREATE USER {who} IDENTIFIED VIA unix_socket")
        fault("login")
        for i, name in enumerate(names, 1):
            fault(f"grant:{i}")
            db.run(f"GRANT EXECUTE ON PROCEDURE nexus.{name} TO {who}")
        fault("after_grants")
        now = login_state(db, login)
        if FAULT.split(",")[0] == "check" or now is None or not now[0] or now[1] != set(names):
            raise Refused("grant_check_failed")
        db.run(rows_sql(login, cid, agent, project, until, member))
    except Refused as exc:
        left = undo(db, login, existed, before)
        if left:
            raise Refused(f"cleanup_incomplete ({left}) after: {exc}") from None
        raise Refused(f"rows_failed_grants_undone: {exc}") from None
    return {"action": "grant", "login": login, "connection": cid, "agent": agent, "project": project,
            "threads": len(threads), "valid_until": until, "created_login": not existed,
            "routines": sorted(now[1])}


def rows_sql(login, cid, agent, project, until, member):
    """One transaction; every check is a locking read inside it."""
    def refuse(reason):
        return f"SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='{reason}';"
    return f"""DELIMITER //
BEGIN NOT ATOMIC
 DECLARE holder VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT login_name INTO holder FROM mcp_terminal_account WHERE connection_id={q(cid)} FOR UPDATE;
 IF holder IS NOT NULL AND BINARY holder<>BINARY {q(login)} THEN {refuse('connection_nominated_for_another_login')} END IF;
 IF NOT {member} THEN {refuse('agent_not_project_member')} END IF;
 IF EXISTS(SELECT 1 FROM task_agent_binding WHERE login_name={q(login)} AND agent_id<>{agent}
           AND (valid_to IS NULL OR valid_to>task_now())) THEN {refuse('login_bound_to_another_agent')} END IF;
 UPDATE agent SET trust_level_code='D2' WHERE id={agent};
 INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES({q(login)},{agent},NULL,task_now())
  ON DUPLICATE KEY UPDATE valid_from=IF(valid_to IS NULL OR valid_to>task_now(),valid_from,task_now()),valid_to=NULL;
 DELETE FROM task_agent_scope WHERE agent_id={agent}
  AND thread_id NOT IN (SELECT id FROM owner_thread WHERE project_id={project});
 INSERT IGNORE INTO task_agent_scope(agent_id,thread_id) SELECT {agent},id FROM owner_thread WHERE project_id={project};
 INSERT INTO mcp_terminal_account VALUES({q(cid)},{q(login)},NULL,{q(until)})
  ON DUPLICATE KEY UPDATE valid_until=IF(BINARY login_name=BINARY VALUES(login_name),VALUES(valid_until),valid_until);
 SET holder=NULL;
 SELECT login_name INTO holder FROM mcp_terminal_account WHERE connection_id={q(cid)} FOR UPDATE;
 IF holder IS NULL OR BINARY holder<>BINARY {q(login)} THEN {refuse('connection_nominated_for_another_login')} END IF;
 IF EXISTS(SELECT 1 FROM task_agent_scope s LEFT JOIN owner_thread t ON t.id=s.thread_id
           WHERE s.agent_id={agent} AND (t.project_id IS NULL OR t.project_id<>{project})) THEN {refuse('scope_outside_project')} END IF;
 IF (SELECT COUNT(*) FROM task_agent_binding WHERE login_name={q(login)} AND agent_id={agent} AND valid_to IS NULL)<>1
 THEN {refuse('binding_missing')} END IF;
 COMMIT;
END//
DELIMITER ;
"""


def undo(db, login, existed, before):
    """Remove what this run added; return a description of anything left, or ''."""
    who = f"{q(login)}@'localhost'"
    if "no_cleanup" not in FAULT.split(","):
        if not existed:
            db.run(f"DROP USER IF EXISTS {who}", check=False)
        else:
            for name in sorted(granted_or_empty(db, login) - before):
                db.run(f"REVOKE EXECUTE ON PROCEDURE nexus.{name} FROM {who}", check=False)
    try:
        if not existed:
            count = db.value(f"SELECT COUNT(*) FROM mysql.user WHERE User={q(login)}")
            grants = db.value(f"SELECT COUNT(*) FROM mysql.procs_priv WHERE User={q(login)}")
            return "" if (count, grants) == ("0", "0") else f"login={count} routine_grants={grants}"
        extra = granted(db, login) - before
        return "" if not extra else "routine_grants_added=" + ",".join(sorted(extra))
    except Refused as exc:
        return "unreadable: " + str(exc)


def granted_or_empty(db, login):
    try:
        return granted(db, login)
    except Refused:
        return set()


def revoke(db, login, cid):
    if not LOGIN.fullmatch(login or ""):
        raise Refused("invalid_login")
    check_connection(cid)
    agent = db.value(f"SELECT agent_id FROM readiness_connection WHERE connection_id={q(cid)}")
    nominated = db.value(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id={q(cid)} "
                         f"AND BINARY login_name=BINARY {q(login)}")
    if agent is None or nominated != "1":
        raise Refused("nomination_not_found")   # a wrong --connection changes nothing
    state = login_state(db, login)
    db.run(f"""START TRANSACTION;
UPDATE mcp_terminal_account SET valid_until=LEAST(valid_until,task_now())
 WHERE connection_id={q(cid)} AND BINARY login_name=BINARY {q(login)};
UPDATE task_agent_binding SET valid_to=task_now() WHERE login_name={q(login)} AND agent_id={int(agent)}
 AND (valid_to IS NULL OR valid_to>task_now());
COMMIT;""")
    who = f"{q(login)}@'localhost'"
    dropped, kept = False, None
    if state is not None:
        names = sorted(state[1] & set(grant_names()))
        statements = "".join(f"REVOKE EXECUTE ON PROCEDURE nexus.{n} FROM {who};" for n in names)
        if state[0]:
            statements += f"DROP USER {who};"
            dropped = True
        else:
            kept = "privileges_outside_seat"
        if statements:
            db.run(statements)
    left = []
    if db.value(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id={q(cid)} AND valid_until>task_now()") != "0":
        left.append("nomination")
    if db.value(f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name={q(login)} AND agent_id={int(agent)} "
                "AND (valid_to IS NULL OR valid_to>task_now())") != "0":
        left.append("binding")
    if dropped and db.value(f"SELECT COUNT(*) FROM mysql.user WHERE User={q(login)} AND Host='localhost'") != "0":
        left.append("login")
    if state is not None and granted_or_empty(db, login) & set(grant_names()):
        left.append("routine_grants")
    if left:
        raise Refused("revoke_incomplete: " + ",".join(left))
    result = {"action": "revoke", "login": login, "connection": cid, "dropped_login": dropped}
    if kept:
        result["kept_login"] = kept
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("grant", "revoke"))
    parser.add_argument("--login", required=True)
    parser.add_argument("--connection", required=True)
    parser.add_argument("--project", type=int)
    parser.add_argument("--valid-until")
    parser.add_argument("--socket", default="/run/mysqld/mysqld.sock")
    parser.add_argument("--client", default="/usr/bin/mariadb")
    args = parser.parse_args(argv)
    lock = None
    try:
        if os.geteuid() != 0:
            raise Refused("run_as_root")
        db = Db(args.socket, args.client)
        lock = SeatLock(db)
        if args.action == "grant":
            result = grant(db, args.login, args.connection, args.project, args.valid_until)
        else:
            result = revoke(db, args.login, args.connection)
    except Refused as exc:
        print(json.dumps({"action": args.action, "refused": str(exc)}))
        return 1
    finally:
        if lock:
            lock.close()
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
