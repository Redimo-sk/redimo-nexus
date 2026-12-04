#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Administrator step for one Claude manager seat (docs/claude-manager-admin.md), run as root on the node.

  claude-manager-seat.py grant  --login L --connection CID --project P --valid-until 'YYYY-MM-DD HH:MM:SS'
  claude-manager-seat.py revoke --login L --connection CID

grant: the database login of the Unix account L (unix_socket, no password), the manager grants of
nexus_mcp.manager_grant_statements and EXECUTE on the five terminal routines, trust D2 of the agent of
the selected Claude connection CID, one task_agent_binding row for L, task_agent_scope rows for the
threads of project P only, and the nomination mcp_terminal_account (CID, L, no account pin, bounded
validity). The holder confirms the nomination in the official launcher; this script never sees an
account pin, password, token or key. No grant on agent_public_pickup or agent_reply_public.

CREATE USER and GRANT commit implicitly in MariaDB. The rows are written in one transaction after the
grants; when that transaction fails, the script removes the grants it added and drops a login it
created. Every step is idempotent.

revoke: ends the nomination and the binding, revokes the grants and drops the database login.
The owner removes the project membership in the console. Prints one JSON object; exit 0 on success.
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
                       "mcp_terminal_launch_scope", "mcp_terminal_resume_scope")
LOGIN = re.compile(r"[a-z_][a-z0-9_-]{0,31}")


class Refused(Exception):
    pass


class Db:
    def __init__(self, socket, client):
        self.base = [client, "--no-defaults", "--protocol=socket", "--socket=" + socket, "--batch",
                     "--skip-column-names", "nexus"]

    def run(self, sql, check=True):
        done = subprocess.run(self.base, input=sql, text=True, capture_output=True)
        if check and done.returncode:
            raise Refused("database: " + (done.stderr.strip().splitlines() or ["error"])[-1])
        return done

    def rows(self, sql):
        return [line.split("\t") for line in self.run(sql).stdout.splitlines() if line]

    def value(self, sql):
        rows = self.rows(sql)
        return rows[0][0] if rows else None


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


def grant(db, login, cid, project, valid_until):
    check_login(login)
    check_connection(cid)
    if type(project) is not int or project < 1:
        raise Refused("invalid_project")
    try:
        until = datetime.strptime(valid_until, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        raise Refused("invalid_valid_until") from None
    row = db.rows(f"""SELECT c.agent_id FROM readiness_connection c
        JOIN readiness_selected s ON s.connection_id=c.connection_id AND s.agent_id=c.agent_id
        WHERE c.connection_id={q(cid)} AND c.access_mode='subscription'
        AND BINARY c.access_method='claude_manager_terminal'""")
    if len(row) != 1:
        raise Refused("connection_not_selected_claude_terminal")
    agent = int(row[0][0])
    if db.value(f"SELECT task_now()<{q(until.strftime('%Y-%m-%d %H:%M:%S'))}") != "1":
        raise Refused("valid_until_not_in_future")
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
    existed = db.value(f"SELECT COUNT(*) FROM mysql.user WHERE User={q(login)} AND Host='localhost'") == "1"
    before = granted(db, login) if existed else set()
    who = f"{q(login)}@'localhost'"
    names = grant_names()
    db.run(f"CREATE USER IF NOT EXISTS {who} IDENTIFIED VIA unix_socket;"
           + "".join(f"GRANT EXECUTE ON PROCEDURE nexus.{n} TO {who};" for n in names))
    scopes = ",".join(f"({agent},{t})" for t in threads)
    # Test hook only (tools/test_claude_manager_seat.py): fail right after the grants, before the rows.
    fault = os.environ.get("CLAUDE_MANAGER_SEAT_FAULT") == "after_grants"
    data = subprocess.CompletedProcess([], 1, "", "synthetic fault after the grants") if fault else db.run(f"""START TRANSACTION;
UPDATE agent SET trust_level_code='D2' WHERE id={agent};
INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES({q(login)},{agent},NULL,task_now())
 ON DUPLICATE KEY UPDATE valid_from=IF(valid_to IS NULL OR valid_to>task_now(),valid_from,task_now()),valid_to=NULL;
INSERT IGNORE INTO task_agent_scope VALUES {scopes};
INSERT INTO mcp_terminal_account VALUES({q(cid)},{q(login)},NULL,{q(until.strftime('%Y-%m-%d %H:%M:%S'))})
 ON DUPLICATE KEY UPDATE valid_until=VALUES(valid_until);
COMMIT;""", check=False)
    if data.returncode:
        # The rows were rolled back with the session. Undo the grants this run added.
        added = [n for n in names if n not in before]
        undo = "".join(f"REVOKE EXECUTE ON PROCEDURE nexus.{n} FROM {who};" for n in added)
        if not existed:
            undo = f"DROP USER IF EXISTS {who};"
        if undo:
            db.run(undo, check=False)
        raise Refused("rows_failed_grants_undone: " + (data.stderr.strip().splitlines() or ["error"])[-1])
    return {"action": "grant", "login": login, "connection": cid, "agent": agent, "project": project,
            "threads": len(threads), "valid_until": until.strftime("%Y-%m-%d %H:%M:%S"),
            "created_login": not existed, "routines": sorted(granted(db, login))}


def revoke(db, login, cid):
    if not LOGIN.fullmatch(login or ""):
        raise Refused("invalid_login")
    check_connection(cid)
    db.run(f"""START TRANSACTION;
UPDATE mcp_terminal_account SET valid_until=LEAST(valid_until,task_now())
 WHERE connection_id={q(cid)} AND BINARY login_name=BINARY {q(login)};
UPDATE task_agent_binding SET valid_to=task_now() WHERE login_name={q(login)} AND (valid_to IS NULL OR valid_to>task_now());
COMMIT;""")
    who = f"{q(login)}@'localhost'"
    existed = db.value(f"SELECT COUNT(*) FROM mysql.user WHERE User={q(login)} AND Host='localhost'") == "1"
    if existed:
        names = sorted(granted(db, login))
        db.run("".join(f"REVOKE EXECUTE ON PROCEDURE nexus.{n} FROM {who};" for n in names) + f"DROP USER {who};")
    return {"action": "revoke", "login": login, "connection": cid, "dropped_login": existed}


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
    try:
        if os.geteuid() != 0:
            raise Refused("run_as_root")
        db = Db(args.socket, args.client)
        if args.action == "grant":
            result = grant(db, args.login, args.connection, args.project, args.valid_until)
        else:
            result = revoke(db, args.login, args.connection)
    except Refused as exc:
        print(json.dumps({"action": args.action, "refused": str(exc)}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
