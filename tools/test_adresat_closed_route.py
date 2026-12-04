# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Every path from the owner's message field to an AI manager, on a clean installation, with the text route closed.

Run as root in a disposable Ubuntu 24.04 container (mariadb-server, python3-pymysql, no network):

    python3 -B tools/test_adresat_closed_route.py OUT.json

A private MariaDB gets a clean installation through the schema runner. The installation's console account sets up
three managers and one Claude subscription terminal, as the owner would; the worker login of the Claude manager is
bound and its terminal account confirmed, and an MCP lease is attached. The owner then sends synthetic messages from
the first conversation to Claude, Codex, Grok and all three (one with an attachment) and creates tasks from them with
automatic titles. Every path a manager can read is called as the login that reads it and must run successfully; a
positive control (a task without a message) must show its title on the same paths. No response may contain the text,
its first line, any 10-character substring of it or of the attachment. The message text holds a synthetic client code
of the form KLIENT-SYNT-NNNN and a secret generated at run time (never from a vault or configuration). Only SHA-256
fingerprints are printed. OUT.json (synthetic, without the secret) feeds tools/test_adresat_closed_route_ui.cjs and
tools/test_adresat_switch_ui.cjs.

Before that, the administrator's switch is checked on an isolated copy in the test's own directory (the console
code under test reads it through maria_owner.AI_MANAGER_MESSAGES; /etc/redimo-nexus stays untouched and is compared
before and after): absent, owned by the
console account, unreadable for it, writable by others, with another or longer value, as a symbolic link, as a named
pipe and set to off, every message to an AI manager, agent draft and /manager-message action must be refused, and no
row of any table, the MariaDB log or the console's output may change or hold any part of the text. The console account
must not be able to create the switch. The remaining checks run with the switch on, as the administrator sets it.
"""
import base64
import hashlib
import json
import re
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
SELECTIONS = (["claude"], ["codex"], ["grok"], ["codex", "grok"], ["claude", "codex", "grok"])
CONSOLE, WORKER, OTHER = "nexus-console", "daemon", "bin"
CLIENT_CODE = "KLIENT-SYNT-0001"
PASSES = []


def ok(cond, label):
    assert cond, label
    PASSES.append(label)


def database(work):
    data, sock = work / "data", work / "db.sock"
    subprocess.run(["mariadb-install-db", "--no-defaults", "--user=mysql", f"--datadir={data}"], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = subprocess.Popen(["mariadbd", "--no-defaults", "--user=mysql", f"--datadir={data}", f"--socket={sock}",
                             "--skip-networking", f"--log-error={work / 'err.log'}"])
    for _ in range(100):
        if subprocess.run(["mariadb", "--no-defaults", f"--socket={sock}", "-e", "SELECT 1"],
                          capture_output=True).returncode == 0:
            break
        time.sleep(.2)
    os.chmod(sock, 0o777)
    return proc, sock


def sql(sock, statement, user="root", check=True):
    args = ["mariadb", "--no-defaults", f"--socket={sock}", "-N", "nexus", "-e", statement]
    if user != "root":
        args = ["runuser", "-u", user, "--", "mariadb", "--no-defaults", f"--socket={sock}", f"--user={user}", "-N",
                "nexus", "-e", statement]
    result = subprocess.run(args, capture_output=True, text=True)
    if check:
        assert result.returncode == 0, (statement[:70], result.stderr.strip().splitlines()[-1:])
    return result


def val(sock, statement, user="root"):
    return sql(sock, statement, user).stdout.strip()


class Leak:
    """Text, first line, every 10-character window of the text and of the attachment."""

    def __init__(self, texts):
        self.parts = set()
        for text in texts:
            raw = text if isinstance(text, bytes) else text.encode("utf-8")
            self.parts.add(raw)
            self.parts.add(raw.split(b"\n", 1)[0])
            self.parts.update(raw[i:i + 10] for i in range(0, max(1, len(raw) - 9)))

    def found(self, data):
        data = data if isinstance(data, bytes) else data.encode("utf-8", "replace")
        return any(p in data for p in self.parts if p.strip())


def error_code(stderr):
    """The SIGNAL text of a refused call (a fixed code) or the MariaDB error number; never other output."""
    last = (stderr.strip().splitlines() or [""])[-1]
    m = re.search(r"ERROR (\d+) \(\w+\)(?: at line \d+)?: ([a-z_]{3,40})$", last)
    if m:
        return m.group(2)
    m = re.search(r"ERROR (\d+)", last)
    return "mariadb_error_" + m.group(1) if m else fp(last)


# The only values a diagnostic line prints as they are; every other value is printed as a fingerprint.
CODES = frozenset({
    "ai_messages_disabled", "scope_unavailable", "ready", "assigned", "claimed", "scope_revoked", "scope_mismatch", "pickup_unavailable",
    "recipient_unavailable", "invalid_request", "nexus_unavailable", "manager_pair_export_unavailable",
    "public_pickup_unavailable", "RecipientUnavailable", "SchemaNotVerified", "SetupConflict", "ValueError",
    "mariadb_error_1044", "mariadb_error_1142", "mariadb_error_1370",
})


def fp(value):
    """A diagnostic note: a code from CODES as it is, anything else (also None) only as a fingerprint."""
    if isinstance(value, str) and value in CODES:
        return value
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()[:16]


def mcp_code(result):
    """The error code of a refused MCP call (nexus_mcp.py writes {"error": code, ...} as the text), or None."""
    try:
        body = json.loads((result.get("content") or [{}])[0].get("text") or "")
    except (ValueError, TypeError):
        return None
    return body.get("error") if isinstance(body, dict) else None


def evidence(path, login, data, ran, leaked, note=None):
    data = data if isinstance(data, bytes) else data.encode("utf-8", "replace")
    print("EVIDENCE " + json.dumps({"path": path, "login": login, "ran": ran, "contains_text_part": leaked,
                                    "output_sha256": hashlib.sha256(data).hexdigest(), "output_len": len(data),
                                    "note": note}, sort_keys=True), flush=True)


def capture(sock, out, specs):
    """Runs as the console account: the console's own store, task book and manager-message handler."""
    sys.path.insert(0, str(ROOT / "foundation"))
    from maria_owner import OwnerStore
    import maria_owner
    maria_owner.AI_MANAGER_MESSAGES = os.environ["NEXUS_QA_SWITCH"]  # the test's own switch, never the one in /etc
    from onboarding import Onboarding
    import manager_message
    # Replace only the local check that an official manager app is installed (none is installed in the container),
    # as the existing pickup test replaces the account measurement; every database rule still applies.
    Onboarding.ready = staticmethod(lambda provider, mode, method: True)
    import l0_catalog
    installed = l0_catalog.application
    l0_catalog.application = lambda key, method=None: (installed(key, method)[0], True, installed(key, method)[2])
    store = OwnerStore(str(sock))
    assert store.schema_status()["state"] == "ok", store.schema_status()
    app = Onboarding(store)
    first = store.state(participants=True)["first"]
    cases = []
    for spec in json.loads(Path(specs).read_text()):
        thread = spec.get("thread", first)
        data = {"action": "message", "thread": thread, "request_id": spec["request_id"], "body": spec["body"],
                "recipients": spec["recipients"]}
        if spec.get("attachment"):
            data["attachments"] = [{"name": "synthetic.txt", "data": spec["attachment"]}]
        case = {"recipients": spec["recipients"]}
        if thread != first:
            case["project"] = True
        elif spec["recipients"] == ["claude"]:
            # Claude in the first conversation is addressed as the primary recipient (unit 0054), as the console does.
            view = store.thread_primary(first)
            choice = next(c for c in view["choices"] if c["provider"] == "claude")
            if view.get("preferred") != choice:
                view = store.thread_primary(first, {"thread": first, "expected_revision": view["revision"], "confirm": True,
                                                    "preferred": choice, "request_id": str(uuid.uuid4())})
            data["primary_preference"] = {"revision": view["revision"], **choice}
            case["primary"] = True
        try:
            case["receipt"] = store.post_addressed(data)
        except Exception as err:  # the console maps these to HTTP codes (foundation/nexus.py)
            case["error"] = type(err).__name__
            cases.append(case)
            continue
        mid = case["receipt"]["message_id"]
        if thread != first:
            cases.append(case)
            continue
        state = store.state(participants=True)
        case["message"] = next((m for m in state.get("message", []) if m.get("id") == mid), None)
        case["item"] = next((i for i in state.get("item", []) if i.get("id") == first), None)
        case["l0_providers"] = state.get("l0_providers")
        for action in ("team_targets", "preview"):
            try:
                case[action] = manager_message.handle(app, {"thread": first, "message": mid, "action": action})
            except Exception as err:
                case[action + "_refused"] = type(err).__name__
        cases.append(case)
    Path(out).write_text(json.dumps({"first": first, "cases": cases,
                                     "ai_manager_messages": store.state(participants=True).get("ai_manager_messages")},
                                    ensure_ascii=False, indent=1, default=str))


def capture_off(sock, out, specs):
    """Runs as the console account while the administrator's switch is off: every attempt must be refused."""
    sys.path.insert(0, str(ROOT / "foundation"))
    from maria_owner import OwnerStore
    import maria_owner
    maria_owner.AI_MANAGER_MESSAGES = os.environ["NEXUS_QA_SWITCH"]  # the test's own switch, never the one in /etc
    from onboarding import Onboarding
    Onboarding.ready = staticmethod(lambda provider, mode, method: True)
    store = OwnerStore(str(sock))
    first = store.state(participants=True)["first"]
    results = {"state_flag": store.state(participants=True).get("ai_manager_messages")}
    for spec in json.loads(Path(specs).read_text()):
        if spec.get("thread"):
            continue  # the project-thread message has no AI recipient; the switch does not concern it
        data = {"action": "message", "thread": first, "request_id": spec["request_id"], "body": spec["body"],
                "recipients": spec["recipients"]}
        try:
            store.post_addressed(data)
            results["+".join(spec["recipients"])] = "stored"
        except Exception as err:
            results["+".join(spec["recipients"])] = str(err)
    try:
        store.save_agent_draft({"request_id": str(uuid.uuid4()), "thread": first, "provider": "claude",
                                "body": json.loads(Path(specs).read_text())[0]["body"]})
        results["draft"] = "stored"
    except Exception as err:
        results["draft"] = str(err)
    import manager_message
    for action in ("preview", "send", "preview_pickup", "approve_pickup", "preview_ceo_pickup"):
        try:
            manager_message.handle(Onboarding(store), {"thread": first, "message": 1, "action": action})
            results["manager-message " + action] = "handled"
        except Exception as err:
            results["manager-message " + action] = str(err)
    Path(out).write_text(json.dumps(results))


def mcp(sock, lease, thread, cid, epoch, calls):
    import select
    args = ["runuser", "-u", WORKER, "--", sys.executable, "-B", str(TOOLS / "test_manager_public_pickup.py"),
            "--mcp-test-status", str(ROOT / "foundation" / "nexus_mcp.py"), "--terminal-account", "--socket", str(sock),
            "--expect-thread", str(thread), "--expect-generation", cid, "--expect-epoch", str(epoch)]
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=dict(os.environ, NEXUS_LEASE_SESSION=lease, PYTHONPATH=str(ROOT / "foundation")))
    out = {}
    def exchange(i, method, params):
        obj = dict(jsonrpc="2.0", method=method, params=params)
        if i is not None:
            obj["id"] = i
        proc.stdin.write((json.dumps(obj) + "\n").encode())
        proc.stdin.flush()
        if i is not None:
            assert select.select([proc.stdout], [], [], 20)[0], "MCP did not respond"
            line = proc.stdout.readline()
            return json.loads(line), line
    try:
        exchange(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "fixture", "version": "1"}})
        exchange(None, "notifications/initialized", {})
        names = [t["name"] for t in exchange(2, "tools/list", {})[0]["result"]["tools"]]
        for n, (name, arguments) in enumerate(calls, 3):
            out[(name, json.dumps(arguments, sort_keys=True))] = exchange(n, "tools/call", {"name": name, "arguments": arguments})
    finally:
        proc.stdin.close()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    return names, out, proc.stderr.read()


def pwd_uid(name):
    import pwd
    return pwd.getpwnam(name).pw_uid


def http_change_off(work, sock, switch, payloads):
    """Start foundation/nexus.py as the console account with its owner socket (switch path isolated as in capture()),
    pair the owner (same account, risk consent recorded as in tools/test_manager_message.py) and POST each payload
    to /change. Keys and tickets are never printed. Returns the HTTP status codes."""
    import socket as sockets
    import pwd
    sys.path.insert(0, str(ROOT / "foundation"))
    from risk_consent import terms
    _, digest = terms(ROOT / "foundation" / "START.md")
    account = pwd.getpwnam(CONSOLE)
    actor = f"unix:{account.pw_uid}:{CONSOLE}"
    if val(sock, "SELECT COUNT(*) FROM risk_owner_install") == "0":
        sql(sock, f"""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner');
            INSERT INTO risk_owner_install VALUES (1,UUID(),@o,'{actor}');
            INSERT IGNORE INTO risk_owner_terms VALUES ('{digest}','fixture');
            INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
            SELECT instance_id,owner_id,'{digest}',1 FROM risk_owner_install""")
    with sockets.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    directory = work / "http"
    directory.mkdir(mode=0o700)
    os.chown(directory, account.pw_uid, account.pw_gid)
    owner = directory / "owner.sock"
    launcher = (f"import sys,runpy; sys.path.insert(0,{str(ROOT / 'foundation')!r}); import maria_owner; "
                f"maria_owner.AI_MANAGER_MESSAGES={str(switch)!r}; "
                f"sys.argv=['nexus.py','--no-browser','--owner-socket',{str(owner)!r},'--mariadb-socket',{str(sock)!r},'--port','{port}']; "
                f"runpy.run_path({str(ROOT / 'foundation' / 'nexus.py')!r}, run_name='__main__')")
    web = subprocess.Popen(["runuser", "-u", CONSOLE, "--", sys.executable, "-B", "-c", launcher], cwd=str(work),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        until = time.monotonic() + 20
        while not owner.is_socket() and web.poll() is None and time.monotonic() < until:
            time.sleep(.05)
        assert owner.is_socket() and web.poll() is None, "console did not start"
        spec = work / "http-payloads.json"
        spec.write_text(json.dumps(payloads))
        shutil.chown(spec, CONSOLE)
        r = subprocess.run(["runuser", "-u", CONSOLE, "--", sys.executable, "-B", __file__, "--http-client", str(owner),
                            str(port), str(spec)], capture_output=True, text=True)
        assert r.returncode == 0, ("http client", fp(r.stderr[-300:]))
        return json.loads(r.stdout.strip().splitlines()[-1])
    finally:
        web.terminate()
        web.wait(10)


def http_client(owner, port, spec):
    """Runs as the console account: pair through the owner socket, then POST each payload to /change."""
    import http.client
    import socket as sockets
    with sockets.socket(sockets.AF_UNIX) as channel:
        channel.connect(owner)
        channel.sendall(b"SESSION\n")
        ticket = channel.makefile("rb").readline().decode().strip()
    def post(path, key, data):
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=10)
        try:
            conn.request("POST", path, json.dumps(data), {"Content-Type": "application/json", "X-Nexus-Key": key,
                                                          "Origin": f"http://127.0.0.1:{port}"})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()
    code, body = post("/pair", ticket, {})
    assert code == 200, ("pair", code)
    session = json.loads(body)["session"]
    codes = []
    for payload in json.loads(Path(spec).read_text()):
        codes.append(post("/change", session, payload)[0])
    print(json.dumps(codes))


def etc_state():
    """The installation's switch and its directory, as found: must be the same after the test."""
    out = []
    for p in (Path("/etc/redimo-nexus"), Path("/etc/redimo-nexus/ai-manager-messages")):
        try:
            st = os.lstat(p)
            data = p.read_bytes() if stat.S_ISREG(st.st_mode) else b""
            out.append((str(p), st.st_mode, st.st_uid, st.st_gid, hashlib.sha256(data).hexdigest()))
        except FileNotFoundError:
            out.append((str(p), None))
    return out


def main(out):
    before = etc_state()
    try:
        main_run(out)
    finally:
        after = etc_state()
        assert after == before, ("the installation's /etc/redimo-nexus changed", before, after)
        print("ETC_UNCHANGED " + json.dumps([e[0] + ":" + ("absent" if e[1] is None else "present") for e in before]))


def main_run(out):
    work = Path(tempfile.mkdtemp(prefix="nexus-adresat-"))
    os.chmod(work, 0o755)
    shutil.chown(work, "mysql", "mysql")
    if subprocess.run(["getent", "passwd", CONSOLE], capture_output=True).returncode:
        subprocess.run(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", CONSOLE], check=True)
    proc, sock = database(work)
    try:
        run(work, sock, out)
    finally:
        proc.terminate()
        proc.wait(20)
        shutil.rmtree(work, ignore_errors=True)


def run(work, sock, out):
    sys.path.insert(0, str(TOOLS))
    sys.path.insert(0, str(ROOT / "foundation"))
    pkg = work / "pkg"
    shutil.copytree(ROOT / "foundation", pkg)
    subprocess.run(["sh", "./init-owner-db.sh", str(sock), CONSOLE], cwd=pkg, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok(val(sock, "SELECT COUNT(*) FROM schema_migration WHERE state='applied'") != "0", "clean installation registered")
    # Path 13 (architect's decision): the clean installation gives nobody the export reporter's rights.
    role = "nexus_manager_export_reporter"
    exists = val(sock, f"SELECT COUNT(*) FROM mysql.user WHERE User='{role}' AND CONVERT(is_role USING utf8mb4)='Y'")
    print("REPORTER_ROLE " + json.dumps({"role_object_exists": exists == "1"}), flush=True)
    holders = val(sock, f"SELECT GROUP_CONCAT(CONCAT(User,'@',Host,':',Admin_option)) FROM mysql.roles_mapping WHERE Role='{role}'")
    print("REPORTER_ROLE_HOLDERS " + json.dumps(holders), flush=True)
    ok(all(h.split("@")[0] in ("root", "") and h.endswith(":Y") for h in holders.split(",") if h and h != "NULL"),
       ("13: reporter role granted to nobody except the creating administrator (admin option)", holders))
    ok(val(sock, "SELECT COUNT(*) FROM mysql.procs_priv WHERE Routine_name IN ('manager_review_text_export','manager_review_pair_export') "
                 f"AND User<>'{role}'") == "0", "13: nobody else may execute the export review routines")
    ok(val(sock, "SELECT COUNT(*) FROM manager_export_reporter_scope") == "0", "13: no reporter scope")
    # --- the owner's setup through the console account ------------------------------------------------
    revision = val(sock, "SELECT COALESCE(MAX(revision),0) FROM owner_setup_decision")
    sql(sock, f"""CALL owner_change_setup_roster(UUID(),{revision},'managers','3','["codex","claude","grok"]')""", CONSOLE)
    sql(sock, "CALL readiness_bind_selected_managers()", CONSOLE)
    cid = str(uuid.uuid4())
    sql(sock, f"CALL readiness_personal_transition('claude','subscription','claude_manager_terminal','{cid}')", CONSOLE)
    sql(sock, f"CALL readiness_local_report('claude','subscription','claude_manager_terminal','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)", CONSOLE)
    sql(sock, f"START TRANSACTION;CALL owner_manager_thread('claude','subscription','claude_manager_terminal','{cid}',NULL,NULL);COMMIT", CONSOLE)
    sql(sock, f"CALL owner_create_project(UUID(),'Synthetic project')", CONSOLE)
    first = int(val(sock, "SELECT id FROM owner_thread WHERE thread_key='first'"))
    project = int(val(sock, "SELECT MAX(id) FROM project"))
    pthread = int(val(sock, f"SELECT MIN(id) FROM owner_thread WHERE project_id={project}"))
    aid = int(val(sock, f"SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}'"))
    agent = val(sock, f"SELECT agent_key FROM agent WHERE id={aid}")
    # --- worker login of the Claude manager (what an installation provisions for the terminal) --------------
    grants = ["mcp_claude_launch_scope", "mcp_lease_attach", "mcp_presence_beat", "mcp_terminal_offer",
              "mcp_terminal_confirm_offer", "mcp_terminal_resume_scope", "mcp_terminal_launch_scope", "mcp_terminal_confirm",
              "mcp_terminal_binding_matches", "mcp_task_inbox", "mcp_task_read", "mcp_next_event", "mcp_wait_head",
              "mcp_task_claim", "mcp_task_release", "mcp_agents_available", "agent_public_pickup", "agent_reply_public",
              "agent_task_inbox", "agent_task_read", "agent_first_team_next"]
    present = set(val(sock, "SELECT GROUP_CONCAT(ROUTINE_NAME) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA='nexus'").split(","))
    for login in (WORKER, OTHER):
        sql(sock, f"CREATE USER IF NOT EXISTS {login}@localhost IDENTIFIED VIA unix_socket")
        sql(sock, f"GRANT nexus_readiness_reporter TO {login}@localhost")
    sql(sock, ";".join(f"GRANT EXECUTE ON PROCEDURE nexus.{p} TO {WORKER}@localhost" for p in grants if p in present))
    sql(sock, f"""INSERT INTO project_member(project_id,agent_id,member_role,source,source_ref,created_by,owner_person_id)
          SELECT {project},{aid},'lead','owner-manager-assignment','{cid}','owner-console',owner_person_id FROM project WHERE id={project};
        INSERT INTO task_agent_scope VALUES({aid},{first}),({aid},{pthread});
        UPDATE agent SET trust_level_code='D2' WHERE id={aid};
        INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('{WORKER}',{aid},task_now()-INTERVAL 1 MINUTE);
        INSERT INTO mcp_terminal_account VALUES('{cid}','{WORKER}',NULL,task_now()+INTERVAL 1 HOUR);
        INSERT INTO manager_export_policy VALUES({project},'fixture-policy-1',UTC_TIMESTAMP()+INTERVAL 2 HOUR);
        INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until)
          VALUES({first},{project},'fixture-policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR)""")
    # The administrator's export policy and conversation scope (needed to address Claude in the first conversation);
    # no reporter or publisher login is provisioned, so no reviewed export can exist.
    import claude_manager_scope
    import test_manager_public_pickup as pickup
    pin = claude_manager_scope.account_pin(pickup.synthetic_subject())
    shown = val(sock, "CALL mcp_terminal_offer()", WORKER).split("\t", 4)
    ok(len(shown) == 5 and shown[0] == cid, "terminal offer for the worker login")
    ok(val(sock, f"CALL mcp_terminal_confirm_offer('{cid}',{shown[1]},{shown[2]},{shown[3]},'{pin}')", WORKER) == "1", "project confirmed")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "foundation"))
    subprocess.run(["runuser", "-u", WORKER, "--", sys.executable, "-B", str(TOOLS / "test_manager_public_pickup.py"),
                    "--holder", str(sock), cid], check=True, env=env)
    lease = str(uuid.uuid4())
    scope = val(sock, f"CALL mcp_terminal_launch_scope('{lease}','{pin}')", WORKER).split()
    ok(len(scope) == 4 and scope[2] == cid, "launch scope for the confirmed account")
    _, main_thread, _, epoch = scope
    sql(sock, f"CALL mcp_lease_attach('{lease}',{main_thread},'{cid}',{epoch})", WORKER)
    sql(sock, "CALL team_pilot_set('claude',1)")
    # --- the owner sends from the message field -----------------------------------------------------------
    secret = secrets.token_urlsafe(24)  # generated at run time; never from a vault or configuration
    marker = secrets.token_hex(6)
    specs, texts = [], []
    for i, targets in enumerate(SELECTIONS):
        body = (f"Adresat {marker}{i} pre {CLIENT_CODE}: cennik a zmluva {marker}x{i}\n"
                f"Druhy riadok {marker}y{i}\npassword = {secret}")
        spec = {"recipients": targets, "body": body, "request_id": str(uuid.uuid4())}
        texts.append(body)
        if targets in (["codex", "grok"], ["claude", "codex", "grok"]):
            # The accepted pair and the refused three each carry their own attachment.
            att = f"Priloha {marker}z{i} {CLIENT_CODE}\n".encode()
            spec["attachment"] = base64.b64encode(att).decode()
            texts.append(att)
        specs.append(spec)
    # The same field in the project conversation, the only thread the MCP lease can reach (mcp_thread_live).
    project_thread = int(val(sock, f"""SELECT s.thread_id FROM task_agent_scope s JOIN owner_thread t ON t.id=s.thread_id
                                       WHERE s.agent_id={aid} AND t.project_id IS NOT NULL ORDER BY s.thread_id LIMIT 1"""))
    pbody = (f"Projekt {marker}p pre {CLIENT_CODE}: cennik {marker}q\nDruhy riadok {marker}r\npassword = {secret}")
    texts.append(pbody)
    # Claude is addressable only as the primary recipient of the first conversation, so this message has no AI
    # recipient; the owner then makes a task from it for Claude (owner_task_create with the message).
    specs.append({"recipients": [], "body": pbody, "request_id": str(uuid.uuid4()), "thread": project_thread})
    leak = Leak(texts)
    # A fresh readiness report of the terminal, as the running terminal sends it.
    sql(sock, f"CALL readiness_local_report('claude','subscription','claude_manager_terminal','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)", CONSOLE)
    # --- the administrator's switch (default off): nothing for an AI manager is stored ------------------------
    # An isolated switch for this test only: the installation's /etc/redimo-nexus is neither read nor changed. The
    # console code in the subprocesses reads this path (maria_owner.AI_MANAGER_MESSAGES set by capture()).
    switch = work / "switch-etc" / "ai-manager-messages"
    switch.parent.mkdir()
    shutil.chown(switch.parent, "root", "root")
    os.environ["NEXUS_QA_SWITCH"] = str(switch)
    ok('AI_MANAGER_MESSAGES = "/etc/redimo-nexus/ai-manager-messages"' in (ROOT / "foundation" / "maria_owner.py").read_text(),
       "the installation reads the switch from /etc/redimo-nexus/ai-manager-messages")
    def dump():
        # Every row of every table of the installation, in a stable order.
        r = subprocess.run(["mariadb-dump", "--no-defaults", f"--socket={sock}", "--no-create-info", "--skip-comments",
                            "--skip-dump-date", "--order-by-primary", "--skip-extended-insert", "--hex-blob", "nexus"],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-200:]
        return r.stdout
    def changed(a, b):
        pick = lambda d: {line for line in d.splitlines() if line.startswith("INSERT INTO")}
        return sorted({line.split("`")[1] for line in pick(a) ^ pick(b)})
    off_states = {}
    def attempt(label):
        off_specs, off_out = work / "off-specs.json", work / "off.json"
        off_specs.write_text(json.dumps([dict(sp, request_id=str(uuid.uuid4())) for sp in specs]))
        for f in (off_specs, off_out):
            f.touch()
            shutil.chown(f, CONSOLE)
        before = dump()
        log_before = (work / "err.log").read_bytes()
        r = subprocess.run(["runuser", "-u", CONSOLE, "--", sys.executable, "-B", __file__, "--capture-off", str(sock),
                            str(off_out), str(off_specs)], cwd=str(ROOT), capture_output=True)
        ok(r.returncode == 0, (label, r.stderr[-300:]))
        res = json.loads(off_out.read_text())
        off_states[label] = res.pop("state_flag")
        ok(off_states[label] is False, f"{label}: /state reports messages to AI managers off")
        ok(set(res.values()) == {"ai_messages_disabled"}, (f"{label}: every attempt refused", {k: fp(v) for k, v in res.items()}))
        after = dump()
        ok(after == before, (f"{label}: no row added or changed in any table", changed(before, after)))
        ok(not leak.found(after), f"{label}: no part of the text in any table")
        ok(not leak.found((work / "err.log").read_bytes()[len(log_before):]), f"{label}: no part of the text in the MariaDB log")
        ok(not leak.found(r.stdout + r.stderr), f"{label}: no part of the text in the output of the console code")
        print("SWITCH " + json.dumps({"case": label, "refused": sorted(res)}), flush=True)
    if switch.exists():
        switch.unlink()
    switch.parent.chmod(0o755)  # as foundation/setup-ubuntu.sh installs it: root, 0755
    r = subprocess.run(["runuser", "-u", CONSOLE, "--", "sh", "-c", f"printf 'on\\n' > {switch}"], capture_output=True)
    ok(r.returncode != 0 and not switch.exists(), "the console account cannot switch messages to AI managers on")
    attempt("switch absent")
    switch.write_text("on\n"); os.chown(switch, pwd_uid(CONSOLE), 0); switch.chmod(0o644)
    attempt("switch owned by the console account")
    os.chown(switch, 0, 0); switch.chmod(0o600)
    attempt("switch unreadable for the console account")
    switch.chmod(0o666)
    attempt("switch writable by others")
    switch.chmod(0o644); switch.write_text("enabled\n")
    attempt("switch with an unknown value")
    switch.write_text("on" + " " * 20 + "x\n")
    attempt("switch longer than 16 characters")
    switch.unlink(); target = switch.parent / "ai-manager-messages.target"
    target.write_text("on\n"); target.chmod(0o644); switch.symlink_to(target)
    attempt("switch as a symbolic link")
    switch.unlink(); target.unlink(); os.mkfifo(switch, 0o644)
    attempt("switch as a named pipe")
    switch.unlink(); switch.write_text("on\n")
    switch.chmod(0o644); switch.write_text("off\n")
    attempt("switch off")
    switch.write_text("on\n"); os.chown(switch, 0, 0); switch.chmod(0o644)
    print("SWITCH " + json.dumps({"case": "switch on (administrator)"}), flush=True)
    # The running terminal reports its readiness regularly; the switch checks above take time on a loaded host,
    # so the report is renewed before the capture, as the terminal does (fresh_seconds, first-terminal-address.sql).
    sql(sock, f"CALL readiness_local_report('claude','subscription','claude_manager_terminal','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)", CONSOLE)
    spec_file, cap = work / "specs.json", work / "capture.json"
    spec_file.write_text(json.dumps(specs))
    for f in (spec_file, cap):
        f.touch()
        shutil.chown(f, CONSOLE)
    subprocess.run(["runuser", "-u", CONSOLE, "--", sys.executable, "-B", __file__, "--capture", str(sock), str(cap),
                    str(spec_file)], check=True, cwd=str(ROOT))
    captured = json.loads(cap.read_text())
    ok(captured["ai_manager_messages"] is True, "switch on: /state reports messages to AI managers on")
    captured["switch_off_states"] = off_states
    captured["switch_refusal"] = "ai_messages_disabled"
    key = lambda c: ("project:" if c.get("project") else "") + "+".join(c["recipients"])
    errors = {key(c): c.get("error") for c in captured["cases"]}
    shown_errors = {k: (None if v is None else fp(v)) for k, v in errors.items()}  # diagnostics get only these
    print("SELECTIONS " + json.dumps(shown_errors, sort_keys=True), flush=True)
    ok(all(errors[k] is None for k in ("claude", "codex", "grok", "codex+grok", "project:")),
       ("single selections, the pair and the project message stored", shown_errors))
    ok(errors["claude+codex+grok"] == "RecipientUnavailable", ("all three refused", shown_errors))
    # Both results on the real store.
    by_rid = {sp["request_id"]: sp for sp in specs}
    stored = {}
    for c, sp in zip(captured["cases"], specs):
        row = val(sock, f"SELECT id FROM owner_message WHERE request_id='{sp['request_id']}'")
        stored[key(c)] = row
    ok(stored["claude+codex+grok"] == "", "all three: no message row on the store")
    triple_att = specs[SELECTIONS.index(["claude", "codex", "grok"])]["attachment"]
    ok(val(sock, f"SELECT COUNT(*) FROM owner_message_upload WHERE content=FROM_BASE64('{triple_att}')") == "0",
       "all three: the attachment it sent is not in the upload table")
    pair_mid = stored["codex+grok"]
    ok(pair_mid != "", "pair: message row on the store")
    ok(val(sock, f"SELECT GROUP_CONCAT(p.provider_key ORDER BY p.provider_key) FROM owner_message_recipient r JOIN provider p ON p.id=r.provider_id WHERE r.message_id={pair_mid}") == "codex,grok",
       "pair: both recipients on the store")
    pair_spec = specs[SELECTIONS.index(["codex", "grok"])]
    ok(val(sock, f"SELECT COUNT(*) FROM owner_message_upload WHERE message_id={pair_mid} AND content=FROM_BASE64('{pair_spec['attachment']}')") == "1",
       "pair: the attachment is stored with the message")
    mids = [c["receipt"]["message_id"] for c in captured["cases"] if "receipt" in c and not c.get("project")]
    project_mid = next(c["receipt"]["message_id"] for c in captured["cases"] if c.get("project"))
    ok(int(val(sock, f"SELECT thread_id FROM owner_message WHERE id={project_mid}")) == project_thread, "project message in the project thread")
    for c in (c for c in captured["cases"] if "receipt" in c and not c.get("project")):
        ok(c["receipt"]["delivery_state"] == "local_receipt" and c["receipt"]["agent_received"] is False,
           "server receipt: stored locally, not received by an agent")
        ok(not (c.get("message") or {}).get("manager_delivery"), "no manager delivery recorded")
        print("DIAG preview", key(c), None if c.get("preview_refused") is None else fp(c.get("preview_refused")),
              fp(c.get("preview")), file=sys.stderr)
        ok(not leak.found(json.dumps(c.get("preview"), default=str)) and not leak.found(json.dumps(c.get("team_targets"), default=str)),
           "path 13: preview and team targets carry no part of the text")
        ok("preview_refused" in c or not (c.get("preview") or {}).get("preview"), "path 13: no reviewed export to send (no reporter)")
    # Tasks from the messages, automatic titles (first line of the text); a positive control without a message.
    tids = []
    for mid in mids:
        rid = val(sock, f"SELECT request_id FROM owner_message WHERE id={mid}")
        sql(sock, f"CALL owner_task_create('{rid}',{first},{mid},NULL,NULL,0,0)", CONSOLE)  # one task per named recipient
        tids += [int(x) for x in val(sock, f"SELECT GROUP_CONCAT(id) FROM task WHERE message_id={mid}").split(",")]
    # The task from the project message, assigned to the Claude worker as the owner does (the MCP's own case).
    prid = val(sock, f"SELECT request_id FROM owner_message WHERE id={project_mid}")
    sql(sock, f"CALL owner_task_create('{prid}',{project_thread},{project_mid},NULL,'{agent}',0,0)", CONSOLE)
    project_task = int(val(sock, f"SELECT id FROM task WHERE message_id={project_mid}"))
    if val(sock, f"SELECT assigned_agent_id FROM task WHERE id={project_task}") in ("", "NULL"):
        version = val(sock, f"SELECT row_version FROM task WHERE id={project_task}")
        sql(sock, f"CALL owner_task_assign({project_task},{version},UUID(),'{agent}')", CONSOLE)
    ok(val(sock, f"SELECT assigned_agent_id FROM task WHERE id={project_task}") == str(aid), "project message task assigned to Claude")
    ok(not leak.found(val(sock, f"SELECT title FROM task WHERE id={project_task}")), "path 17: project task title carries no text")
    # Every manager works in the first conversation (scope set by the installation for its worker).
    sql(sock, f"INSERT IGNORE INTO task_agent_scope SELECT agent_id,{first} FROM owner_manager_identity")
    # The owner assigns each message task to the manager it is addressed to.
    for tid in tids:
        row = val(sock, f"""SELECT CONCAT_WS(' ',t.row_version,a.agent_key) FROM task t
                            JOIN owner_manager_identity i ON i.provider_id=t.recipient_provider_id JOIN agent a ON a.id=i.agent_id
                            WHERE t.id={tid} LIMIT 1""")
        if row:
            version, key = row.split()
            r = sql(sock, f"CALL owner_task_assign({tid},{version},UUID(),'{key}')", CONSOLE, check=False)
            evidence("assignment of a message task", CONSOLE, r.stdout + r.stderr, r.returncode == 0, leak.found(r.stdout + r.stderr),
                     None if r.returncode == 0 else fp(error_code(r.stderr)))
    control_title = "Kontrola bez spravy " + secrets.token_hex(6)  # independent of the message text
    sql(sock, f"CALL owner_task_create(UUID(),{first},NULL,'{control_title}','{agent}',0,0)", CONSOLE)
    control = int(val(sock, f"SELECT id FROM task WHERE title='{control_title}'"))
    # The MCP lease works in the manager's own thread; its positive control lives there.
    mcp_title = "Kontrola MCP " + secrets.token_hex(6)
    mcp_control = None
    for thread_id in (main_thread, pthread):
        r = sql(sock, f"CALL owner_task_create(UUID(),{thread_id},NULL,'{mcp_title}','{agent}',0,0)", CONSOLE, check=False)
        if r.returncode == 0:
            mcp_control = int(val(sock, f"SELECT id FROM task WHERE title='{mcp_title}'"))
            break
    ok(mcp_control is not None, "MCP positive control task created")
    auto = val(sock, f"""SELECT COUNT(*) FROM task t JOIN owner_message m ON m.id=t.message_id WHERE t.id IN ({','.join(map(str, tids))})
                         AND BINARY t.title=BINARY CONCAT('Task for message ',m.id)""")
    ok(int(auto) == len(tids), ("path 17: automatic title is the message number, not text", auto, len(tids)))
    titles = sql(sock, f"SELECT title FROM task WHERE id IN ({','.join(map(str, tids))})").stdout
    ok(not leak.found(titles), "path 17: automatic titles carry no part of the text")
    # --- SQL task API as the worker login (paths 9, 10, 11) ------------------------------------------------
    def sql_path(path, statement, login=WORKER, must_run=True, positive=None):
        r = sql(sock, statement, login, check=False)
        data = r.stdout + r.stderr
        leaked = leak.found(data)
        evidence(path, login, data, r.returncode == 0, leaked, fp(error_code(r.stderr)) if r.returncode else None)
        if must_run:
            ok(r.returncode == 0, f"{path}: runs")
        ok(not leaked, f"{path}: no part of the text")
        if positive:
            ok(positive in r.stdout, f"{path}: positive control visible")
        return r
    rows = sql(sock, f"SELECT t.id,IFNULL(a.agent_key,''),t.state FROM task t LEFT JOIN agent a ON a.id=t.assigned_agent_id "
                     f"WHERE t.id IN ({','.join(map(str, tids + [control]))}) ORDER BY t.id").stdout.split("\n")
    print("DIAG tasks", ",".join(f"{r.split(chr(9))[0]}:{fp(r.split(chr(9))[1]) if r.split(chr(9))[1] else ''}:{fp(r.split(chr(9))[2])}"
                                 for r in rows if r), file=sys.stderr)
    ok(int(val(sock, f"SELECT COUNT(*) FROM task WHERE id IN ({','.join(map(str, tids))}) AND assigned_agent_id={aid}")) >= 1, "a message task assigned to the Claude worker")
    # The Codex manager's worker login reads the same task API.
    codex_agent = val(sock, "SELECT a.id FROM task t JOIN agent a ON a.id=t.assigned_agent_id JOIN provider p ON p.id=t.recipient_provider_id "
                            f"WHERE p.provider_key='codex' AND t.id IN ({','.join(map(str, tids))}) LIMIT 1")
    if codex_agent:
        sql(sock, f"""INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('{OTHER}',{codex_agent},task_now()-INTERVAL 1 MINUTE);
            INSERT IGNORE INTO task_agent_scope VALUES({codex_agent},{first});
            GRANT EXECUTE ON PROCEDURE nexus.agent_task_inbox TO {OTHER}@localhost;
            GRANT EXECUTE ON PROCEDURE nexus.agent_task_read TO {OTHER}@localhost""")
    sql_path("9 agent_task_inbox", "CALL agent_task_inbox()", positive=control_title)
    claude_tids = [int(x) for x in val(sock, f"SELECT GROUP_CONCAT(id) FROM task WHERE id IN ({','.join(map(str, tids))}) AND assigned_agent_id={aid}").split(",")]
    for tid in tids:
        sql_path("10 agent_task_read", f"CALL agent_task_read({tid})", must_run=tid in claude_tids)
    sql_path("10 agent_task_read (control)", f"CALL agent_task_read({control})", positive=control_title)
    if codex_agent:
        sql_path("9 agent_task_inbox (codex worker)", "CALL agent_task_inbox()", login=OTHER)
        for tid in tids:
            sql_path("10 agent_task_read (codex worker)", f"CALL agent_task_read({tid})", login=OTHER, must_run=False)
    print("CODEX_WORKER " + ("bound" if codex_agent else "no task assigned to Codex (scope_unavailable without a Codex connection)"))
    if "agent_first_team_next" in val(sock, f"SHOW GRANTS FOR '{WORKER}'@'localhost'"):
        r = sql_path("11 agent_first_team_next", "CALL agent_first_team_next()")
        ok(not any(str(t) in r.stdout.split() for t in tids), "11 agent_first_team_next: no message task offered")
    else:
        ok(False, "11 agent_first_team_next: the worker login holds the routine")
    # --- MCP as the Claude terminal's worker (paths 1-8) ------------------------------------------------------
    calls = [("inbox", {}), ("next_event", {"timeout_seconds": 1})] + [("read", {"task_id": t}) for t in tids] + \
            [("read", {"task_id": mcp_control}), ("read", {"task_id": project_task}), ("agents_available", {})] + \
            [("pickup_public", {"task_id": t}) for t in tids] + [("reply_public", {"task_id": tids[0], "reply": "x"})]
    names, results, mcp_err = mcp(sock, lease, main_thread, cid, epoch, calls)
    ok({"inbox", "read", "next_event", "pickup_public", "reply_public"} <= set(names), "MCP tools listed")
    for (name, args), (answer, raw) in results.items():
        res = answer.get("result") or {}
        refused = bool(res.get("isError")) or "error" in answer
        leaked = leak.found(raw)
        tag = {"inbox": "1", "read": "2", "next_event": "3", "agents_available": "5", "pickup_public": "7", "reply_public": "8"}[name]
        evidence(f"{tag} mcp {name}", WORKER, raw, not refused, leaked,
                 fp(mcp_code(res) or (answer.get("error") or {}).get("message")) if refused else None)
        ok(not leaked, f"MCP {name}: no part of the text")
        if name in ("inbox", "next_event", "agents_available") or (name == "read" and json.loads(args)["task_id"] in (mcp_control, project_task)):
            ok(not refused, f"MCP {name}: runs")
        if name in ("pickup_public", "reply_public"):
            ok(refused, f"MCP {name}: refused for a message task")
    inbox = results[("inbox", "{}")][0]["result"]["structuredContent"]["tasks"]
    ok(any(t.get("task_id") == mcp_control and t.get("title") == mcp_title for t in inbox), "1 mcp inbox: positive control title")
    ok(all(t.get("title") is None for t in inbox if t.get("task_id") in tids), "1 mcp inbox: message tasks without title")
    # Positive control on a task from a message: the inbox lists it, and read reaches the text protection itself.
    row = next((t for t in inbox if t.get("task_id") == project_task), None)
    ok(row is not None, "1 mcp inbox: the task from the project message is listed")
    # task_view (nexus_mcp.py) withholds the content: no title key, content_state and the withheld hint.
    ok(row.get("title") is None and row.get("content_state") == "awaiting_approved_export" and "hint" in row,
       "1 mcp inbox: message task listed without title, content awaiting an approved export")
    r = results[("read", json.dumps({"task_id": project_task}, sort_keys=True))][0]["result"]
    sc = r.get("structuredContent") or {}
    ok(not r.get("isError") and sc.get("task_id") == project_task, "2 mcp read: the message task is read (scope passed)")
    ok(sc.get("content_state") == "awaiting_approved_export" and sc.get("title") is None and sc.get("description") is None
       and "hint" in sc,
       "2 mcp read: stopped by the text protection (title and description withheld)")
    # First-conversation message tasks: refused exactly at the thread scope (no project), never by another error.
    for t in claude_tids:
        r = results[("read", json.dumps({"task_id": t}, sort_keys=True))][0].get("result", {})
        ok(r.get("isError") and mcp_code(r) == "scope_unavailable",
           "2 mcp read: first-conversation message task refused exactly with scope_unavailable")
    r = results[("read", json.dumps({"task_id": mcp_control}, sort_keys=True))][0]["result"]
    ok(not r.get("isError") and r["structuredContent"].get("title") == mcp_title, "2 mcp read: positive control title")
    ok(not leak.found(mcp_err), "MCP stderr: no part of the text")
    # --- claim and release (path 4) --------------------------------------------------------------------------
    def mcp_step(path, name, args):
        _n, res, err = mcp(sock, lease, main_thread, cid, epoch, [(name, args)])
        answer, raw = res[(name, json.dumps(args, sort_keys=True))]
        result = answer.get("result") or {}
        evidence(path, WORKER, raw, not result.get("isError") and "error" not in answer, leak.found(raw))
        ok(not leak.found(raw) and not leak.found(err), f"{path}: no part of the text")
        ok(not result.get("isError") and "error" not in answer, f"{path}: runs")
        return result.get("structuredContent") or {}
    version = int(row["row_version"])
    ok(version == int(val(sock, f"SELECT row_version FROM task WHERE id={project_task}")), "4 claim: the real version from the inbox")
    mcp_step("4 mcp claim", "claim", {"task_id": project_task, "version": version, "request_key": str(uuid.uuid4())})
    ok(val(sock, f"SELECT state FROM task WHERE id={project_task}") == "claimed", "4 mcp claim: task claimed on the store")
    version, lease_epoch = val(sock, f"SELECT CONCAT_WS(' ',row_version,lease_epoch) FROM task WHERE id={project_task}").split()
    mcp_step("4 mcp release", "release", {"task_id": project_task, "reason": "handoff", "version": int(version),
                                          "epoch": int(lease_epoch), "request_key": str(uuid.uuid4())})
    after = val(sock, f"SELECT CONCAT_WS(' ',state,row_version) FROM task WHERE id={project_task}").split()
    ok(after[0] != "claimed" and int(after[1]) > int(version), ("4 mcp release: claim released on the store", after[0]))
    # --- other paths ------------------------------------------------------------------------------------------
    outbox = sql(sock, "SELECT * FROM task_outbox").stdout
    evidence("12 task_outbox (dispatcher wakes)", "root", outbox, True, leak.found(outbox))
    ok(not leak.found(outbox), "12 dispatcher wake rows carry no text")
    ok(val(sock, "SELECT COUNT(*) FROM owner_manager_export_candidate") == "0", "13: Codex export without a reporter returns nothing")
    pair = val(sock, "SELECT COUNT(*) FROM owner_manager_pair_candidate")
    ok(pair == "0", "14/15 no pair export candidate")
    evidence("14/15 owner_manager_pair_candidate", "root", pair, True, False)
    sql_path("18 owner notifications (worker)", "SELECT * FROM owner_console_notifications", must_run=False)
    sql_path("20 vector documents (worker)", "SELECT * FROM owner_vector_documents", must_run=False)
    sql_path("direct message body (worker)", "SELECT body FROM owner_message", must_run=False)
    sql_path("direct task title (worker)", "SELECT title FROM task", must_run=False)
    for name in ("18 owner notifications (worker)", "20 vector documents (worker)"):
        pass
    launcher = subprocess.run(["runuser", "-u", WORKER, "--", sys.executable, "-B", str(TOOLS / "test_manager_public_pickup.py"),
                               "--launcher", str(sock)], capture_output=True, env=env)
    evidence("19 claude terminal launcher arguments", WORKER, launcher.stdout + launcher.stderr, launcher.returncode == 0,
             leak.found(launcher.stdout + launcher.stderr))
    ok(launcher.returncode == 0 and not leak.found(launcher.stdout + launcher.stderr), "19 terminal launcher: runs, no text")
    # --- the console's HTTP route while off (last: the console's own start runs its maintenance) ----------------
    switch.write_text("off\n")
    # The console's HTTP route (foundation/nexus.py) while off: POST /change with a message ends in 404, no write.
    log_before = (work / "err.log").read_bytes()
    message_tables = ("owner_message", "owner_message_recipient", "owner_message_upload", "task")
    def message_rows():
        return {t: sql(sock, f"SELECT * FROM {t} ORDER BY 1").stdout for t in message_tables}
    before, dump_before = message_rows(), dump()
    first_id = int(val(sock, "SELECT id FROM owner_thread WHERE thread_key='first'"))
    statuses = http_change_off(work, sock, switch, [dict(action="message", thread=first_id, request_id=str(uuid.uuid4()),
                                                     body=sp["body"], recipients=sp["recipients"]) for sp in specs])
    ok(statuses and all(code == 404 for code in statuses), ("switch off: POST /change message is 404", statuses))
    # The console's own start writes its client, readiness and risk-consent rows; the message route must write none.
    after = message_rows()
    ok(after == before, ("switch off: no row in owner_message, its recipients, uploads or tasks",
                         sorted(t for t in message_tables if after[t] != before[t])))
    added = "\n".join(sorted(set(dump().splitlines()) - set(dump_before.splitlines())))
    ok(not leak.found(added) and not leak.found((work / "err.log").read_bytes()[len(log_before):]),
       "switch off: no part of the text (marker) in any row written during the HTTP calls or in the MariaDB log")
    print("SWITCH_HTTP " + json.dumps({"statuses": statuses}), flush=True)
    # --- capture for the UI test (without the secret) -----------------------------------------------------------
    for c, spec in zip(captured["cases"], specs):
        if c.get("message"):
            c["message"]["body"] = c["message"]["body"].replace(secret, "<generated>")
    Path(out).write_text(json.dumps(captured, ensure_ascii=False, indent=1))
    print(f"PASS closed route on a clean installation: {len(PASSES)} checks, {len(mids)} selections, {len(tids)} message tasks")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--capture":
        capture(sys.argv[2], sys.argv[3], sys.argv[4])
    elif len(sys.argv) == 5 and sys.argv[1] == "--http-client":
        http_client(sys.argv[2], sys.argv[3], sys.argv[4])
    elif len(sys.argv) == 5 and sys.argv[1] == "--capture-off":
        capture_off(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        main(Path(sys.argv[1]).resolve())
