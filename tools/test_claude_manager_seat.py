#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""tools/claude-manager-seat.py in a disposable MariaDB installed through the runner (run as root).

  python3 -B tools/test_claude_manager_seat.py /usr

The owner's steps use owner procedures (roster, Claude terminal connection, manager thread, project
membership); only the administrator step is the script. The official launcher functions of
claude_manager_scope.py run as the seat's own Unix account. Synthetic data only, no provider call.
"""
import json
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
sys.path.insert(0, str(ROOT / "tools"))
SCRIPT = ROOT / "tools/claude-manager-seat.py"
SEAT, SPARE = "seatfixture", "seatspare"
TERMINAL = ("mcp_terminal_offer", "mcp_terminal_confirm_offer", "mcp_terminal_confirm",
            "mcp_terminal_launch_scope", "mcp_terminal_resume_scope")
MARKER = "SYNTHSEAT" + uuid.uuid4().hex


def subject():
    # The account report of the official application as the launcher reads it (synthetic, first party).
    return dict(orgId="82fa2059-c3e0-4889-a75a-9b07db4c864a", loggedIn=True, authMethod="claude.ai",
                apiProvider="firstParty", subscriptionType="max", email="user1@example.org")


def launcher(socket, env, pin, local):
    """The launcher's own functions, as the seat holder: offer, accept with the observed pin, scope."""
    # Python sessions take the fixture clock from init_connect; move it to the fixture's current time.
    local("root", "SET GLOBAL init_connect=CONCAT('SET SESSION timestamp=',UNIX_TIMESTAMP(NOW(6)))")
    code = ("import json,sys;sys.path.insert(0,sys.argv[1]);import claude_manager_scope as s;s.SOCKET=sys.argv[2];"
            "o=s.nominated_project();a=s.accept_nomination(o,sys.argv[3]) if o else False;r=s.read_scope(sys.argv[3]);"
            "print(json.dumps({'offer':list(o) if o else None,'accepted':a,'scope':list(r) if r else None}))")
    out = subprocess.run(["runuser", "-u", SEAT, "--", sys.executable, "-I", "-B", "-c", code,
                          str(ROOT / "foundation"), str(socket), pin], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-800:]
    return json.loads(out.stdout)


def seat(action, *args):
    out = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), action, *args], capture_output=True, text=True)
    return out.returncode, json.loads(out.stdout.strip().splitlines()[-1]), out.stdout + out.stderr


def scenario(raw_local, socket, env, private, codex):
    import claude_manager_scope
    import test_manager_message
    test_manager_message.seeded(raw_local, socket, env, private, codex)
    outputs = []

    def local(user, sql, check=True):
        result = raw_local(user, sql, False)
        outputs.append(result.stdout + result.stderr)
        if check and result.returncode:
            raise AssertionError(result.stderr.splitlines()[-1:])
        return result

    def scalar(sql):
        return local("root", sql).stdout.strip()

    for name, uid in ((SEAT, 1501), (SPARE, 1502)):
        subprocess.run(["useradd", "-M", "-u", str(uid), "-s", "/usr/sbin/nologin", name], check=True)
    # Owner: three managers including Claude, a Claude terminal connection, its manager thread, membership.
    local("nobody", """CALL owner_change_setup_roster(UUID(),2,'managers','3','["codex","claude","grok"]')""")
    local("nobody", "CALL readiness_bind_selected_managers()")
    cid = str(uuid.uuid4())
    m = "'claude','subscription','claude_manager_terminal'"
    assert local("nobody", f"CALL readiness_personal_transition({m},'{cid}')").stdout.strip() == "1"
    local("nobody", f"CALL readiness_local_report({m},'{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)")
    local("nobody", f"CALL owner_manager_thread({m},'{cid}',NULL,NULL)")
    project = int(scalar("SELECT project_id FROM manager_export_policy"))
    thread = int(scalar(f"SELECT MIN(id) FROM owner_thread WHERE project_id={project}"))
    rev = local("nobody", f"SELECT revision FROM owner_project_manager_choices WHERE project_id={project} "
                          f"AND connection_id='{cid}'").stdout.strip()
    local("nobody", f"CALL owner_edit_project_manager({project},'{cid}',{rev},1)")
    local("nobody", f"CALL owner_post_files({thread},UUID(),'Owner text {MARKER}',JSON_ARRAY())")
    pin = claude_manager_scope.account_pin(subject())
    assert pin and len(pin) == 64
    until = scalar("SELECT DATE_FORMAT(task_now()+INTERVAL 1 DAY,'%Y-%m-%d %H:%i:%s')")
    base = ["--login", SEAT, "--connection", cid]
    # 1. A login without any grant cannot open the database (1044). With only the older manager grants of
    #    nexus_mcp.manager_grant_statements (gap (a)), every terminal routine is refused (1370).
    local("root", f"CREATE USER '{SEAT}'@'localhost' IDENTIFIED VIA unix_socket")
    assert "ERROR 1044" in local(SEAT, "CALL mcp_terminal_offer()", False).stderr
    local("root", ";".join(__import__("nexus_mcp").manager_grant_statements(SEAT)))
    calls = {"mcp_terminal_offer": "", "mcp_terminal_confirm_offer": f"'{cid}',1,1,{project},'{pin}'",
             "mcp_terminal_confirm": f"'{cid}','{pin}'", "mcp_terminal_launch_scope": f"'{uuid.uuid4()}','{pin}'",
             "mcp_terminal_resume_scope": f"'{uuid.uuid4()}','{pin}'"}
    for name, args in calls.items():
        refused = local(SEAT, f"CALL {name}({args})", False).stderr
        assert "ERROR 1370" in refused, (name, refused[-300:])
    print("PASS no grant: 1044; only the older manager grants: every terminal routine is refused (1370)")
    # 2. The script refuses wrong input before it changes anything.
    for args, reason in ((["--login", "daemon", "--connection", cid], "system_account_refused"),
                         (["--login", "nobodyhere", "--connection", cid], "unix_account_missing"),
                         (["--login", SEAT, "--connection", codex], "connection_not_selected_claude_terminal"),
                         (["--login", SEAT, "--connection", "not-a-uuid"], "invalid_connection")):
        rc, doc, _ = seat("grant", *args, "--project", str(project), "--valid-until", until, "--socket", str(socket))
        assert rc == 1 and doc["refused"] == reason, doc
    assert scalar(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id='{cid}'") == "0"
    print("PASS a system account, a missing account, a non-terminal connection and a malformed one are refused")
    # 3. A failure right after the grants, and a failure inside the row transaction, leave nothing behind:
    #    no login, grant, binding, trust change, scope or nomination.
    aid = scalar(f"SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}'")
    trust = scalar(f"SELECT trust_level_code FROM agent WHERE id={aid}")
    assert trust != "D2", trust
    scope_before = scalar(f"SELECT COUNT(*) FROM task_agent_scope WHERE agent_id={aid}")

    def nothing_left(where):
        for sql, want in ((f"SELECT COUNT(*) FROM mysql.user WHERE User='{SPARE}'", "0"),
                          (f"SELECT COUNT(*) FROM mysql.procs_priv WHERE User='{SPARE}'", "0"),
                          (f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name='{SPARE}'", "0"),
                          (f"SELECT trust_level_code FROM agent WHERE id={aid}", trust),
                          (f"SELECT COUNT(*) FROM task_agent_scope WHERE agent_id={aid}", scope_before),
                          (f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id='{cid}'", "0")):
            assert scalar(sql) == want, (where, sql, want)
    spare = ["grant", "--login", SPARE, "--connection", cid, "--project", str(project), "--valid-until", until,
             "--socket", str(socket)]
    out = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *spare], capture_output=True, text=True,
                         env=dict(__import__("os").environ, CLAUDE_MANAGER_SEAT_FAULT="after_grants"))
    doc = json.loads(out.stdout.strip().splitlines()[-1])
    assert out.returncode == 1 and doc["refused"].startswith("rows_failed_grants_undone"), doc
    nothing_left("after the grants")
    local("root", "CREATE TRIGGER seat_fixture_fail BEFORE INSERT ON mcp_terminal_account FOR EACH ROW "
                  "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='synthetic_failure'")
    rc, doc, _ = seat(*spare)
    local("root", "DROP TRIGGER seat_fixture_fail")
    assert rc == 1 and doc["refused"].startswith("rows_failed_grants_undone"), doc
    nothing_left("inside the row transaction")
    print("PASS a failure after the grants or inside the row transaction leaves no login, grant, binding, "
          "trust change, scope or nomination")
    # 4. Grant (twice: idempotent) and the official launcher connects.
    for attempt in (1, 2):
        rc, doc, text = seat("grant", *base, "--project", str(project), "--valid-until", until, "--socket", str(socket))
        assert rc == 0 and doc["created_login"] is False and doc["valid_until"] == until, doc
        assert pin not in text and MARKER not in text
    routines = set(doc["routines"])
    assert set(TERMINAL) <= routines and not routines & {"agent_public_pickup", "agent_reply_public"}, routines
    assert routines == set(n.split("PROCEDURE nexus.")[1].split(" TO ")[0] for n in
                           __import__("nexus_mcp").manager_grant_statements(SEAT)) | set(TERMINAL), routines
    assert scalar(f"SELECT CONCAT(COUNT(*),':',MAX(account_pin IS NULL)) FROM mcp_terminal_account WHERE connection_id='{cid}'") == "1:1"
    assert scalar(f"SELECT trust_level_code FROM agent WHERE id={aid}") == "D2"
    assert scalar(f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name='{SEAT}' AND agent_id={aid} AND valid_to IS NULL") == "1"
    assert scalar(f"SELECT COUNT(*) FROM task_agent_scope s JOIN owner_thread t ON t.id=s.thread_id WHERE s.agent_id={aid} "
                  f"AND t.project_id<>{project}") == "0"
    seen = launcher(socket, env, pin, local)
    assert seen["offer"] and seen["offer"][0] == cid and seen["offer"][3] == project and seen["accepted"] is True, seen
    assert seen["scope"] and seen["scope"][1] == cid, seen
    thr, gen, epoch, lease = seen["scope"]
    # R7 round 1, finding 9: the privileges the server holds for the login, not only the list the script printed:
    # EXECUTE on exactly these routines of schema nexus, no schema, table, column or global privilege
    held = set(scalar(f"SELECT COALESCE(GROUP_CONCAT(CONCAT(Db,'.',Routine_name,':',Proc_priv) ORDER BY Routine_name "
                      f"SEPARATOR ' '),'') FROM mysql.procs_priv WHERE User='{SEAT}' AND Host='localhost'").split())
    assert held == {"nexus.%s:Execute" % r for r in routines}, sorted(held ^ {"nexus.%s:Execute" % r for r in routines})
    for table in ("db", "tables_priv", "columns_priv"):
        assert scalar(f"SELECT COUNT(*) FROM mysql.{table} WHERE User='{SEAT}'") == "0", table
    assert scalar(f"SELECT COUNT(*) FROM mysql.roles_mapping WHERE User='{SEAT}'") == "0"
    grants = local("root", f"SHOW GRANTS FOR '{SEAT}'@'localhost'").stdout
    assert all(line.startswith(("GRANT USAGE ON *.* TO", "GRANT EXECUTE ON PROCEDURE `nexus`."))
               for line in grants.splitlines() if line.strip()), grants
    attached = local(SEAT, f"CALL mcp_lease_attach('{lease}',{thr},'{gen}',{epoch})")
    assert attached.returncode == 0 and attached.stdout.strip().splitlines()[-1].split() == ["1", str(thr), gen, str(epoch)], attached.stdout
    assert scalar(f"SELECT CONCAT(state,':',attached_at IS NOT NULL,':',login_name) FROM mcp_launch_lease "
                  f"WHERE lease_uuid='{lease}'") == "active:1:" + SEAT
    outputs.append(json.dumps(seen))
    print("PASS grant twice (same state, no pin in the output); the launcher offers, accepts, launches and attaches")
    # 5. Every terminal routine refuses a wrong lease and a wrong pin.
    other = "0" * 64
    assert local(SEAT, "CALL mcp_terminal_offer()").stdout.strip() == ""            # nothing left to offer
    assert local(SEAT, f"CALL mcp_terminal_confirm_offer('{cid}',{thr},{epoch},{project},'{other}')").stdout.strip() == "0"
    assert local(SEAT, f"CALL mcp_terminal_confirm_offer('{cid}',{thr},{epoch},{project},'bad')").stdout.strip() == "0"
    assert local(SEAT, f"CALL mcp_terminal_confirm('{cid}','{other}')").stdout.strip() == "0"
    assert local(SEAT, f"CALL mcp_terminal_confirm('{cid}','bad')", False).returncode
    for routine in ("mcp_terminal_launch_scope", "mcp_terminal_resume_scope"):
        for bad_lease in ("not-a-uuid", lease):
            assert local(SEAT, f"CALL {routine}('{bad_lease}','{pin}')").stdout.strip() == "", (routine, bad_lease)
        for bad_pin in (other, pin.upper(), ""):
            assert local(SEAT, f"CALL {routine}('{uuid.uuid4()}','{bad_pin}')").stdout.strip() == "", (routine, bad_pin)
    assert local("bin", "CALL mcp_terminal_offer()", False).returncode           # another login has no grant
    print("PASS all five terminal routines refuse a wrong lease and a wrong pin; another login has no grant")
    # 6. Revoke: the launcher and every routine are refused.
    rc, doc, text = seat("revoke", *base, "--socket", str(socket))
    assert rc == 0 and doc["dropped_login"] is True and pin not in text, doc
    assert scalar(f"SELECT COUNT(*) FROM mcp_terminal_account WHERE connection_id='{cid}' AND valid_until>task_now()") == "0"
    assert scalar(f"SELECT COUNT(*) FROM task_agent_binding WHERE login_name='{SEAT}' AND valid_to IS NULL") == "0"
    for name, args in calls.items():
        assert local(SEAT, f"CALL {name}({args})", False).returncode, name
    after = launcher(socket, env, pin, local)
    assert after == {"offer": None, "accepted": False, "scope": None}, after
    outputs.append(json.dumps(after))
    rc, doc, _ = seat("revoke", *base, "--socket", str(socket))
    assert rc == 0 and doc["dropped_login"] is False, doc
    print("PASS revoke ends the nomination and binding and drops the login; the launcher and all routines are refused")
    assert not any(MARKER in o for o in outputs), "owner text returned"
    print("PASS no path returned the owner's text")


if __name__ == "__main__":
    import os
    import test_agent_readiness
    os.environ["NEXUS_QA_REGISTERED"] = "1"   # installed through the runner: the schema gate must be open
    test_agent_readiness.run(Path(sys.argv[1]), personal_thread_check=scenario, registered=True)
    print("PASS claude-manager-seat: administrator step, launcher connection, refusals and revocation")
