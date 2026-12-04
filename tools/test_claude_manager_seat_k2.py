#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Failure, project-boundary, race and ownership cases of tools/claude-manager-seat.py (R7 V3 round 2,
findings 1 to 4) in a disposable MariaDB installed through the runner (run as root, in a container).

  python3 -B tools/test_claude_manager_seat_k2.py /usr

Every case starts from the same state (no seat login, no nomination, no binding, the agent's original
scope and trust) and is reported as PASS or FAIL; the run fails when any case fails, so a run against
an older script lists every case that script does not meet. Synthetic data only, no provider call.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
sys.path.insert(0, str(ROOT / "tools"))
SCRIPT = ROOT / "tools/claude-manager-seat.py"
SEAT, SPARE, RIVAL = "seatfixture", "seatspare", "seatrival"
TERMINAL = ("mcp_terminal_offer", "mcp_terminal_confirm_offer", "mcp_terminal_confirm",
            "mcp_terminal_launch_scope", "mcp_terminal_resume_scope")


def seat(*args, fault=None):
    env = dict(os.environ)
    env.pop("CLAUDE_MANAGER_SEAT_FAULT", None)
    if fault:
        env["CLAUDE_MANAGER_SEAT_FAULT"] = fault
    out = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *args], capture_output=True, text=True, env=env)
    lines = out.stdout.strip().splitlines()
    return out.returncode, (json.loads(lines[-1]) if lines else {"refused": "no output: " + out.stderr[-300:]})


def scenario(raw_local, socket, env, private, codex):
    import nexus_mcp
    import test_manager_message
    test_manager_message.seeded(raw_local, socket, env, private, codex)
    results = []

    def local(user, sql, check=True):
        result = raw_local(user, sql, False)
        if check and result.returncode:
            raise AssertionError(result.stderr.splitlines()[-1:])
        return result

    def scalar(sql):
        return local("root", sql).stdout.strip()

    for name, uid in ((SEAT, 1501), (SPARE, 1502), (RIVAL, 1503)):
        subprocess.run(["useradd", "-M", "-u", str(uid), "-s", "/usr/sbin/nologin", name], check=True)
    # Owner steps as in tools/test_claude_manager_seat.py: roster, Claude terminal connection, manager
    # thread, project membership. A second project of the owner without this manager.
    local("nobody", """CALL owner_change_setup_roster(UUID(),2,'managers','3','["codex","claude","grok"]')""")
    local("nobody", "CALL readiness_bind_selected_managers()")
    cid = str(uuid.uuid4())
    m = "'claude','subscription','claude_manager_terminal'"
    assert local("nobody", f"CALL readiness_personal_transition({m},'{cid}')").stdout.strip() == "1"
    local("nobody", f"CALL readiness_local_report({m},'{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)")
    local("nobody", f"CALL owner_manager_thread({m},'{cid}',NULL,NULL)")
    project = int(scalar("SELECT project_id FROM manager_export_policy"))
    rev = local("nobody", f"SELECT revision FROM owner_project_manager_choices WHERE project_id={project} "
                          f"AND connection_id='{cid}'").stdout.strip()
    local("nobody", f"CALL owner_edit_project_manager({project},'{cid}',{rev},1)")
    local("nobody", "CALL owner_create_project(UUID(),'Synthetic second project')")
    other = int(scalar(f"SELECT MAX(id) FROM project WHERE id<>{project}"))
    other_thread = int(scalar(f"SELECT MIN(id) FROM owner_thread WHERE project_id={other}"))
    aid = scalar(f"SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}'")
    trust = scalar(f"SELECT trust_level_code FROM agent WHERE id={aid}")
    scope0 = [r.split("\t") for r in scalar(f"SELECT agent_id,thread_id FROM task_agent_scope WHERE agent_id={aid}").splitlines()]
    until = scalar("SELECT DATE_FORMAT(task_now()+INTERVAL 1 DAY,'%Y-%m-%d %H:%i:%s')")
    names = [s.split("PROCEDURE nexus.")[1].split(" TO ")[0] for s in nexus_mcp.manager_grant_statements(SEAT)] + list(TERMINAL)
    sock = ["--socket", str(socket)]

    def grant(login, proj=project, fault=None):
        return seat("grant", "--login", login, "--connection", cid, "--project", str(proj), "--valid-until", until,
                    *sock, fault=fault)

    def reset():
        local("root", "DROP TRIGGER IF EXISTS seat_k2_rival; DROP TRIGGER IF EXISTS seat_k2_fail;"
                      f"DELETE FROM mcp_terminal_account WHERE connection_id='{cid}';"
                      f"DELETE FROM task_agent_binding WHERE login_name IN ('{SEAT}','{SPARE}','{RIVAL}');"
                      f"DELETE FROM task_agent_scope WHERE agent_id={aid};"
                      + "".join(f"INSERT INTO task_agent_scope VALUES({a},{t});" for a, t in scope0)
                      + f"UPDATE agent SET trust_level_code='{trust}' WHERE id={aid};"
                      f"DROP USER IF EXISTS '{SEAT}'@'localhost','{SPARE}'@'localhost','{RIVAL}'@'localhost'")

    def nothing_left(login):
        state = {"login": scalar(f"SELECT COUNT(*) FROM mysql.user WHERE User='{login}'"),
                 "routine_grants": scalar(f"SELECT COUNT(*) FROM mysql.procs_priv WHERE User='{login}'"),
                 "binding": scalar(f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name='{login}'"),
                 "nomination": scalar(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id='{cid}'"),
                 "trust": scalar(f"SELECT trust_level_code FROM agent WHERE id={aid}"),
                 "scope": scalar(f"SELECT COUNT(*) FROM task_agent_scope WHERE agent_id={aid}")}
        want = {"login": "0", "routine_grants": "0", "binding": "0", "nomination": "0", "trust": trust,
                "scope": str(len(scope0))}
        assert state == want, state

    def case(label, body):
        reset()
        try:
            body()
            results.append(("PASS", label))
            print("PASS", label, flush=True)
        except AssertionError as exc:
            results.append(("FAIL", label))
            print("FAIL", label, "--", str(exc)[:600], flush=True)

    # ---- finding 1: any failing step leaves nothing; the cleanup is checked
    def failure_at(fault):
        def body():
            rc, doc = grant(SPARE, fault=fault)
            assert rc == 1 and doc.get("refused", "").startswith("rows_failed_grants_undone"), doc
            nothing_left(SPARE)
        return body
    middle = len(names) // 2
    case("1a a failure right after CREATE USER leaves no login", failure_at("login"))
    for i in (1, middle, len(names)):
        case(f"1b a failure before GRANT {i} of {len(names)} leaves no login and no grant", failure_at(f"grant:{i}"))
    case("1c a failing grant check (before the rows) leaves nothing", failure_at("check"))

    def rows_trigger():
        local("root", "CREATE TRIGGER seat_k2_fail BEFORE INSERT ON mcp_terminal_account FOR EACH ROW "
                      "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='synthetic_failure'")
        failure_at(None)()
    case("1d a failure inside the row transaction leaves nothing", rows_trigger)

    def kept_login_mid_grants():
        local("root", f"CREATE USER '{SPARE}'@'localhost' IDENTIFIED VIA unix_socket;"
                      f"GRANT EXECUTE ON PROCEDURE nexus.{names[0]} TO '{SPARE}'@'localhost';"
                      f"GRANT EXECUTE ON PROCEDURE nexus.{names[-1]} TO '{SPARE}'@'localhost'")
        rc, doc = grant(SPARE, fault=f"grant:{middle}")
        assert rc == 1 and doc.get("refused", "").startswith("rows_failed_grants_undone"), doc
        left = scalar(f"SELECT GROUP_CONCAT(Routine_name ORDER BY Routine_name) FROM mysql.procs_priv WHERE User='{SPARE}'")
        assert left == ",".join(sorted((names[0], names[-1]))), left
        assert scalar(f"SELECT COUNT(*) FROM mysql.user WHERE User='{SPARE}'") == "1"
    case("1e a failure in the middle keeps an existing seat login with exactly its earlier grants", kept_login_mid_grants)

    def cleanup_checked():
        rc, doc = grant(SPARE, fault=f"grant:{middle},no_cleanup")
        assert rc == 1 and doc.get("refused", "").startswith("cleanup_incomplete"), doc
        assert "login=1" in doc["refused"], doc
    case("1f a cleanup that leaves something is reported as cleanup_incomplete", cleanup_checked)

    def success_after_check():
        rc, doc = grant(SEAT)
        assert rc == 0 and set(doc["routines"]) == set(names), doc
        assert scalar(f"SELECT COUNT(*) FROM mysql.procs_priv WHERE User='{SEAT}'") == str(len(names))
    case("1g success only with exactly the expected grants", success_after_check)

    # ---- finding 2: the project boundary
    def not_member():
        rc, doc = grant(SEAT, proj=other)
        assert rc == 1 and doc.get("refused") == "agent_not_project_member", doc
        nothing_left(SEAT)
    case("2a a project to which the owner did not add the agent is refused, nothing changes", not_member)

    def old_scope_replaced():
        local("root", f"INSERT IGNORE INTO task_agent_scope VALUES({aid},{other_thread})")
        rc, doc = grant(SEAT)
        assert rc == 0, doc
        outside = scalar(f"SELECT COUNT(*) FROM task_agent_scope s LEFT JOIN owner_thread t ON t.id=s.thread_id "
                         f"WHERE s.agent_id={aid} AND (t.project_id IS NULL OR t.project_id<>{project})")
        inside = scalar(f"SELECT COUNT(*) FROM task_agent_scope s JOIN owner_thread t ON t.id=s.thread_id "
                        f"WHERE s.agent_id={aid} AND t.project_id={project}")
        assert outside == "0" and inside == scalar(f"SELECT COUNT(*) FROM owner_thread WHERE project_id={project}"), (outside, inside)
    case("2b an older scope row on another project's thread is gone after grant", old_scope_replaced)

    # ---- finding 3: holder check and binding in one transaction with a locking read
    def rival_in_window():
        # A rival nomination committed between the script's first read and its transaction.
        local("root", f"CREATE TRIGGER seat_k2_rival BEFORE INSERT ON task_agent_binding FOR EACH ROW "
                      f"INSERT IGNORE INTO mcp_terminal_account VALUES('{cid}','{RIVAL}',NULL,'{until}')")
        rc, doc = grant(SPARE)
        assert rc == 1, doc
        nothing_left(SPARE)
    case("3a a rival nomination inside the window: refused, no login, grant or binding", rival_in_window)

    def concurrent():
        for attempt in range(3):
            reset()
            procs = [subprocess.Popen([sys.executable, "-I", "-B", str(SCRIPT), "grant", "--login", login, "--connection",
                                       cid, "--project", str(project), "--valid-until", until, *sock],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                      env={k: v for k, v in os.environ.items() if k != "CLAUDE_MANAGER_SEAT_FAULT"})
                     for login in (SEAT, SPARE)]
            outs = [(p.wait(), p.communicate()[0]) for p in procs]
            codes = sorted(rc for rc, _ in outs)
            assert codes == [0, 1], (attempt, outs)
            winner, loser = (SEAT, SPARE) if outs[0][0] == 0 else (SPARE, SEAT)
            holder = scalar(f"SELECT login_name FROM mcp_terminal_account WHERE connection_id='{cid}'")
            assert holder == winner, (holder, winner)
            for sql in (f"SELECT COUNT(*) FROM mysql.user WHERE User='{loser}'",
                        f"SELECT COUNT(*) FROM mysql.procs_priv WHERE User='{loser}'",
                        f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name='{loser}'"):
                assert scalar(sql) == "0", (attempt, sql)
    case("3b two concurrent grants for one connection: one wins, the other leaves nothing (3 runs)", concurrent)

    # ---- finding 4: no takeover of a foreign login; a wrong --connection changes nothing
    def foreign_login(extra):
        def body():
            local("root", f"CREATE USER '{SEAT}'@'localhost' IDENTIFIED VIA unix_socket;" + extra)
            grants = local("root", f"SHOW GRANTS FOR '{SEAT}'@'localhost'").stdout
            rc, doc = grant(SEAT)
            assert rc == 1 and doc.get("refused") == "login_not_owned_by_seat", doc
            assert local("root", f"SHOW GRANTS FOR '{SEAT}'@'localhost'").stdout == grants
            assert scalar(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id='{cid}'") == "0"
            assert scalar(f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name='{SEAT}'") == "0"
        return body
    case("4a an existing login with a table privilege is not taken over",
         foreign_login(f"GRANT SELECT ON nexus.agent TO '{SEAT}'@'localhost'"))
    case("4b an existing login with a role is not taken over",
         foreign_login(f"GRANT nexus_owner_console TO '{SEAT}'@'localhost'"))

    def foreign_auth():
        local("root", f"CREATE USER '{SEAT}'@'localhost' IDENTIFIED VIA unix_socket OR mysql_native_password "
                      "USING '*" + "0" * 40 + "'")   # a hash no password matches
        rc, doc = grant(SEAT)
        assert rc == 1 and doc.get("refused") == "login_not_owned_by_seat", doc
        assert scalar(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id='{cid}'") == "0"
    case("4c an existing login with another authentication is not taken over", foreign_auth)

    def wrong_connection():
        rc, doc = grant(SEAT)
        assert rc == 0, doc
        state = lambda: (local("root", f"SHOW GRANTS FOR '{SEAT}'@'localhost'").stdout,
                         scalar(f"SELECT CONCAT(login_name,valid_until) FROM mcp_terminal_account WHERE connection_id='{cid}'"),
                         scalar(f"SELECT CONCAT(agent_id,'|',COALESCE(valid_to,'-')) FROM task_agent_binding WHERE login_name='{SEAT}'"))
        before = state()
        for wrong in (codex, str(uuid.uuid4())):
            rc, doc = seat("revoke", "--login", SEAT, "--connection", wrong, *sock)
            assert rc == 1 and doc.get("refused") == "nomination_not_found", doc
            assert state() == before, wrong
    case("4d revoke with a wrong --connection changes nothing", wrong_connection)

    def keep_foreign_account():
        rc, doc = grant(SEAT)
        assert rc == 0, doc
        local("root", f"GRANT SELECT ON nexus.agent TO '{SEAT}'@'localhost'")
        rc, doc = seat("revoke", "--login", SEAT, "--connection", cid, *sock)
        assert rc == 0 and doc.get("dropped_login") is False and doc.get("kept_login") == "privileges_outside_seat", doc
        assert scalar(f"SELECT COUNT(*) FROM mysql.user WHERE User='{SEAT}'") == "1"
        assert scalar(f"SELECT COUNT(*) FROM mysql.procs_priv WHERE User='{SEAT}'") == "0"
        assert "SELECT ON `nexus`.`agent`" in local("root", f"SHOW GRANTS FOR '{SEAT}'@'localhost'").stdout
        assert scalar(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id='{cid}' AND valid_until>task_now()") == "0"
        assert scalar(f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name='{SEAT}' AND valid_to IS NULL") == "0"
    case("4e revoke never drops an account with privileges outside the seat", keep_foreign_account)

    reset()
    failed = [label for status, label in results if status == "FAIL"]
    print(f"SUMMARY seat-k2 pass={len(results) - len(failed)} fail={len(failed)}")
    assert not failed, failed


if __name__ == "__main__":
    import test_agent_readiness
    os.environ["NEXUS_QA_REGISTERED"] = "1"   # installed through the runner: the schema gate must be open
    test_agent_readiness.run(Path(sys.argv[1]), personal_thread_check=scenario, registered=True)
    print("PASS claude-manager-seat-k2: failures, project boundary, race and ownership")
