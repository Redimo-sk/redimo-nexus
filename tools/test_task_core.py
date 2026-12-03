#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only inside tools/test-manager-bootstrap.sh task-core (root, private MariaDB, no systemd).

The task core service runs exactly as its unit's ExecStart, under its own account via runuser,
in the background. Nothing here calls the first-plan processor or the dispatcher: every task
reaches the book and every wake happens through the running service. A fake wake adapter is
registered only by tools/task_core_fake_wake.py. Synthetic data only; no provider is called.
"""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
from task_book import grant_statements  # noqa: E402

prefix, work = sys.argv[1:3]
work = Path(work)
SOCKET = "/run/mysqld/mysqld.sock"
RELEASE = "/opt/redimo-nexus/current"
ACCOUNT = "nexus-task-core"
AGENT_LOGIN = "nexus-k1g-agent"
CONSOLE = "nobody"
UNIT = ROOT / "foundation/redimo-nexus-task-core.service"
LOG_LINE = re.compile(r"task_core [a-z_]+( [a-z_]+=[a-z0-9_]+)*")
checks = []
services = []


def note(text):
    checks.append(text)
    print("ok", text, flush=True)


def mariadb(user, statement):
    cmd = [prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + SOCKET,
           "--user=" + user, "--batch", "nexus"]
    if user != "root":
        cmd = ["runuser", "-u", user, "--", "env", "LD_LIBRARY_PATH=" + os.environ.get("LD_LIBRARY_PATH", ""), *cmd]
    return subprocess.run(cmd, input=statement, text=True, capture_output=True, timeout=60)


def rows(statement, user="root"):
    result = mariadb(user, statement)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    if not lines:
        return []
    header = lines[0].split("\t")
    return [dict(zip(header, [None if v == "NULL" else v for v in line.split("\t")])) for line in lines[1:]]


def db(statement, user="root"):
    result = mariadb(user, statement)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    return "\n".join(lines[1:]).strip() if lines else ""


def denied(statement, user):
    result = mariadb(user, statement)
    assert result.returncode and "denied" in result.stderr, (user, statement, result.returncode, result.stderr)


def counts():
    return db("SELECT CONCAT_WS(':',(SELECT COUNT(*) FROM task),(SELECT COUNT(*) FROM task_event),"
              "(SELECT COUNT(*) FROM task_outbox),(SELECT COUNT(*) FROM task_delivery),(SELECT COUNT(*) FROM task_request))")


def wait_for(predicate, seconds, step=0.2):
    end = time.monotonic() + seconds
    while True:
        value = predicate()
        if value or time.monotonic() >= end:
            return value
        time.sleep(step)


def uid():
    return str(uuid.uuid4())


class Service:
    """One background run of the service (or of the test wrapper) under the task core account."""

    def __init__(self, name, command):
        self.log = work / f"service-{len(services) + 1}-{name}.log"
        self.out = open(self.log, "w")
        self.runner = subprocess.Popen(["runuser", "-u", ACCOUNT, "--", *command], stdout=self.out,
                                       stderr=subprocess.STDOUT, start_new_session=True)
        self.name = name
        services.append(self)
        # systemd signals the main process itself, not a wrapper: find the child of runuser.
        assert wait_for(lambda: self.child() or self.runner.poll() is not None, 10), "service process did not start"
        self.pid = self.child()

    def child(self):
        try:
            found = Path(f"/proc/{self.runner.pid}/task/{self.runner.pid}/children").read_text().split()
        except FileNotFoundError:
            return None
        return int(found[0]) if found else None

    def text(self):
        self.out.flush()
        return self.log.read_text()

    def lines(self, code):
        return [line for line in self.text().splitlines() if line.split(" ")[1:2] == [code]]

    def stop(self, limit=75):
        started = time.monotonic()
        assert isinstance(self.pid, int) and self.pid > 1
        os.kill(self.pid, signal.SIGTERM)
        code = self.runner.wait(limit)
        return code, time.monotonic() - started


def exec_start():
    line = [x for x in UNIT.read_text().splitlines() if x.startswith("ExecStart=")]
    assert len(line) == 1
    return shlex.split(line[0][len("ExecStart="):])


def fake_wrapper(record):
    return ["/usr/bin/python3", "-I", "-B", str(ROOT / "tools/task_core_fake_wake.py"), RELEASE, str(record),
            "--socket", SOCKET]


def wakes(record):
    if not record.exists():
        return []
    return [json.loads(line) for line in record.read_text().splitlines()]


def console_task(thread, provider, agent_key, text, rid=None):
    """The owner's message and its task, as the console login: owner_post_addressed, then owner_task_create."""
    rid = rid or uid()
    targets = json.dumps([provider])
    mid = rows(f"CALL owner_post_addressed({thread},'{rid}','{text}','[]','{targets}','{targets}')", CONSOLE)[0]["message_id"]
    made = rows(f"CALL owner_task_create('{rid}',{thread},{mid},NULL,'{agent_key}',0,1)", CONSOLE)
    assert len(made) == 1 and made[0]["state"] == "assigned", made
    return rid, int(mid), int(made[0]["task_id"])


def outbox_of(tid):
    return db(f"SELECT id FROM task_outbox WHERE task_id={tid} ORDER BY id")


def server_command():
    pid = int(Path(work / "db.pid").read_text().strip())
    return pid, Path(f"/proc/{pid}/cmdline").read_bytes().rstrip(b"\0").split(b"\0")


def restart_database():
    pid, command = server_command()
    db("SHUTDOWN")
    assert wait_for(lambda: not Path(f"/proc/{pid}").exists() or
                    Path(f"/proc/{pid}/status").read_text().find("State:\tZ") >= 0, 60)
    down = mariadb("root", "SELECT 1")
    assert down.returncode != 0
    time.sleep(12)  # longer than one cycle: the service sees the outage and backs off 1, 2, 4 s
    server = subprocess.Popen([c.decode() for c in command], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=True)
    assert wait_for(lambda: mariadb("root", "SELECT 1").returncode == 0, 30)
    os.chmod(work / "db.sock", 0o777)
    return server


server = None
try:
    # ------------------------------------------------------------------ 9) unit directives (checked first)
    unit = UNIT.read_text()
    directives = {}
    for line in unit.splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            directives.setdefault(key, []).append(value)
    required = {"User": "nexus-task-core", "Group": "nexus-task-core", "ProtectSystem": "strict",
                "PrivateTmp": "yes", "NoNewPrivileges": "yes", "RestrictAddressFamilies": "AF_UNIX",
                "CapabilityBoundingSet": "", "TimeoutStopSec": "75", "After": "mariadb.service",
                "Requires": "mariadb.service", "KillSignal": "SIGTERM"}
    for key, value in required.items():
        assert directives.get(key) == [value], (key, directives.get(key))
    for forbidden in ("EnvironmentFile", "Environment", "SupplementaryGroups", "AmbientCapabilities", "DynamicUser"):
        assert forbidden not in directives, forbidden
    console_unit = (ROOT / "foundation/redimo-nexus.service").read_text()
    console_exec = [x for x in console_unit.splitlines() if x.startswith("ExecStart=")][0].split()
    command = exec_start()
    assert command[0] == console_exec[0][len("ExecStart="):] == "/usr/bin/python3"
    assert os.path.dirname(command[3]) == os.path.dirname(console_exec[2]) == RELEASE, (command, console_exec)
    assert command == ["/usr/bin/python3", "-I", "-B", RELEASE + "/task_core_service.py", "--socket", SOCKET]
    assert "User=nexus-console" in console_unit and "Group=nexus-owners" in console_unit
    analyze = shutil.which("systemd-analyze")
    if analyze:
        unit_dir = work / "unit"
        unit_dir.mkdir()
        shutil.copy(UNIT, unit_dir / UNIT.name)
        verified = subprocess.run([analyze, "verify", "--man=no", str(unit_dir / UNIT.name)], capture_output=True, text=True)
        print("systemd-analyze verify rc=%d" % verified.returncode)
        print(verified.stdout + verified.stderr, end="")
        problems = [line for line in (verified.stdout + verified.stderr).splitlines()
                    if line.strip() and "mariadb.service" not in line]
        assert not problems, problems
        note("9) systemd-analyze verify: no finding for the unit itself; required directives present, no EnvironmentFile")
    else:
        note("9) systemd-analyze not in this image; required directives present, no EnvironmentFile, own account and group")

    # ------------------------------------------------------------------ 10) refusals before any GRANT
    install = ["bash", RELEASE + "/install-task-core.sh", SOCKET, "--no-systemd"]
    accounts = {path: path.read_text() for path in (Path("/etc/passwd"), Path("/etc/shadow"), Path("/etc/group"))}

    def swap(path, old, new):
        text = accounts[Path(path)]
        assert old in text, (path, old)
        Path(path).write_text(text.replace(old, new, 1))

    def restore():
        for path, text in accounts.items():
            path.write_text(text)

    def login_state():
        return db(f"SELECT CONCAT_WS(':',(SELECT COUNT(*) FROM mysql.user WHERE User='{ACCOUNT}'),"
                  f"(SELECT COUNT(*) FROM mysql.roles_mapping WHERE User='{ACCOUNT}'))")

    def refused(expected, env=None):
        before = login_state()
        result = subprocess.run(install, capture_output=True, text=True, env=env)
        assert result.returncode == 1 and expected in result.stderr, (result.returncode, result.stdout, result.stderr)
        assert "ready" not in result.stdout, result.stdout
        assert login_state() == before, (before, login_state())
        assert int(before.split(":")[1]) == 0
        return result

    entry = f"{ACCOUNT}:x:51833:51833:fixture:/nonexistent:/usr/sbin/nologin"
    sudo_line = next(line for line in accounts[Path("/etc/group")].splitlines() if line.startswith("sudo:"))
    mismatches = [
        ("/etc/passwd", entry, entry[:-len("/usr/sbin/nologin")] + "/bin/bash", "must not have a login shell"),
        ("/etc/shadow", f"{ACCOUNT}:!:", f"{ACCOUNT}:$6$synthetic$synthetic:", "must have a locked password"),
        ("/etc/group", sudo_line, sudo_line + ("," if not sudo_line.endswith(":") else "") + ACCOUNT,
         "in its own group only"),
        ("/etc/passwd", entry, entry.replace(":/nonexistent:", ":/tmp:"), "must not exist or be a root directory"),
    ]
    try:
        assert login_state() == "0:0"
        for path, old, new, expected in mismatches:
            swap(path, old, new)
            refused(expected)
            restore()
        # The same /bin/bash account with an existing bare login: still no GRANT and no other change.
        db(f"CREATE USER '{ACCOUNT}'@'localhost' IDENTIFIED VIA unix_socket")
        swap("/etc/passwd", entry, entry[:-len("/usr/sbin/nologin")] + "/bin/bash")
        refused("must not have a login shell")
        restore()
        assert login_state() == "1:0"
        note("10) existing account with /bin/bash, an unlocked password, the sudo group or a writable home: "
             "refused before CREATE USER or GRANT; login and role grants unchanged")

        # SHOW GRANTS of the existing login fails or returns nothing: the step ends before any GRANT.
        real = shutil.which("mariadb") or prefix + "/bin/mariadb"
        shim = work / "shim"
        shim.mkdir()
        wrapper = shim / "mariadb"
        for behaviour in ("echo 'synthetic failure' >&2; exit 1", "exit 0"):
            wrapper.write_text("#!/bin/bash\nfor a in \"$@\"; do case $a in *'SHOW GRANTS'*) %s ;; esac; done\n"
                               "exec %s \"$@\"\n" % (behaviour, shlex.quote(real)))
            wrapper.chmod(0o755)
            env = dict(os.environ, PATH=f"{shim}:{os.environ.get('PATH', '/usr/bin:/bin')}")
            refused("grants of the existing task core login cannot be read", env)
        shutil.rmtree(shim)
        assert login_state() == "1:0"
        note("11) SHOW GRANTS of an existing login fails or is empty: refused, no GRANT, role grants unchanged")
    finally:
        restore()
        db(f"DROP USER IF EXISTS '{ACCOUNT}'@'localhost'")
    assert login_state() == "0:0"

    # ------------------------------------------------------------------ 1) clean installation of the core login
    install = ["bash", RELEASE + "/install-task-core.sh", SOCKET, "--no-systemd"]
    first_run = subprocess.run(install, capture_output=True, text=True)
    assert first_run.returncode == 0, first_run.stderr
    expected_grants = sorted(["GRANT USAGE ON *.* TO `nexus-task-core`@`localhost` IDENTIFIED VIA unix_socket",
                              "GRANT `nexus_task_core` TO `nexus-task-core`@`localhost`",
                              "SET DEFAULT ROLE `nexus_task_core` FOR `nexus-task-core`@`localhost`"])
    # The first output line is the column header of SHOW GRANTS.
    full = mariadb("root", f"SHOW GRANTS FOR '{ACCOUNT}'@'localhost'").stdout.splitlines()[1:]
    assert sorted(full) == expected_grants, full
    again = subprocess.run(install, capture_output=True, text=True)
    assert again.returncode == 0, again.stderr
    assert sorted(mariadb("root", f"SHOW GRANTS FOR '{ACCOUNT}'@'localhost'").stdout.splitlines()[1:]) == expected_grants
    assert db(f"SELECT COUNT(*) FROM mysql.user WHERE User='{ACCOUNT}'") == "1"
    assert subprocess.run(["id", "-Gn", ACCOUNT], capture_output=True, text=True).stdout.split() == [ACCOUNT]
    root_run = subprocess.run(["/usr/bin/python3", "-I", "-B", RELEASE + "/task_core_service.py", "--socket", SOCKET],
                              capture_output=True, text=True, timeout=30)
    assert root_run.returncode == 2 and root_run.stderr.strip() == "task_core refused_root", root_run.stderr
    note("1) install-task-core.sh twice: one unix_socket login with exactly the nexus_task_core role; UID 0 refused")

    # ------------------------------------------------------------------ 2) first plan without a manual step
    db("SET GLOBAL log_output='TABLE'; SET GLOBAL general_log=1;")
    service = Service("execstart", command)
    assert wait_for(lambda: service.lines("started"), 15), service.text()
    console_env = ["env", f"PYTHONPATH={ROOT}/foundation:{prefix}/lib/python3/dist-packages", "python3", "-B"]
    probe = subprocess.run(["runuser", "-u", CONSOLE, "--", *console_env, "-c",
                            "import pymysql, cryptography, nexus"], capture_output=True, text=True)
    thread = int(db("SELECT id FROM owner_thread WHERE thread_key='first'"))
    if probe.returncode == 0:
        path = "fresh onboarding flow (foundation/test-first-task.py)"
        flow = subprocess.run(["runuser", "-u", CONSOLE, "--", *console_env, str(ROOT / "foundation/test-first-task.py"),
                               SOCKET], capture_output=True, text=True, timeout=900)
        print(flow.stdout + flow.stderr, end="")
        assert flow.returncode == 0
    else:
        path = "onboarding attempt fixture (as tools/test_task_book.py)"
        db("""CALL owner_change_setup_roster(UUID(),0,'managers','1','["codex"]');
CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);
CALL owner_change_setup_roster(UUID(),2,'path','migration',NULL);""")
        plan_rid = uid()
        db(f"INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,handbook_revision,"
           f"runtime_app) SELECT '{plan_rid}',{thread},id,1,UUID(),'sending',1,'synthetic' FROM provider WHERE provider_key='codex'")
        db(f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic plan' WHERE request_id='{plan_rid}'")
    stored = time.monotonic()

    def plan_done():
        return db("SELECT COUNT(*) FROM task t JOIN owner_migration_attempt a ON BINARY t.idempotency_key=BINARY CONCAT('plan:',a.request_id) "
                  "WHERE t.legacy_source='owner_migration_plan' AND t.state='done' AND t.evidence_ref LIKE 'sha256:%' "
                  "AND BINARY t.evidence_ref=BINARY CONCAT('sha256:',(SELECT SHA2(reply,256) FROM owner_migration_attempt "
                  "WHERE thread_id=a.thread_id AND provider_id=a.provider_id ORDER BY attempt_no DESC LIMIT 1))") == "1"
    assert wait_for(plan_done, 15), db("SELECT state,attempt_no,idempotency_key FROM task WHERE legacy_source='owner_migration_plan'")
    plan_seconds = time.monotonic() - stored
    callers = db("SELECT COALESCE(GROUP_CONCAT(DISTINCT SUBSTRING_INDEX(user_host,'[',1)),'none') FROM mysql.general_log "
                 "WHERE command_type='Query' AND CONVERT(argument USING utf8mb4) LIKE 'CALL task_plan_reconcile%'")
    assert callers == ACCOUNT, callers
    plan_key = db("SELECT idempotency_key FROM task WHERE legacy_source='owner_migration_plan'")
    note(f"2) first plan via {path}: {plan_key.split(':')[0]}:<request_id> done with sha256 evidence "
         f"{plan_seconds:.1f} s after it was stored; task_plan_reconcile called only by {callers}")

    # ------------------------------------------------------------------ 3) task from the conversation
    provider = db(f"SELECT provider_key FROM owner_console_thread_members WHERE thread_id={thread} ORDER BY provider_key LIMIT 1",
                  CONSOLE)
    assert provider, "the first thread has no member provider"
    pid = int(db(f"SELECT id FROM provider WHERE provider_key='{provider}'"))
    existing = db(f"SELECT agent_id FROM owner_manager_identity WHERE provider_id={pid}")
    if existing:
        agent_id = int(existing)
        # Administrative fixture, as the proposed task_manager_enroll: the manager becomes D2 and active.
        db(f"UPDATE agent SET trust_level_code='D2',status='active',is_active=1 WHERE id={agent_id}")
    else:
        db("INSERT INTO agent(agent_key,display_name,agent_kind,model_family,trust_level_code,status,source,created_by) "
           "VALUES ('agent-k1g-fake','Synthetic manager','lead','openai','D2','active','test','test')")
        agent_id = int(db("SELECT id FROM agent WHERE agent_key='agent-k1g-fake'"))
        db(f"INSERT INTO owner_manager_identity VALUES({pid},{agent_id})")
    agent_key = db(f"SELECT agent_key FROM agent WHERE id={agent_id}")
    db(f"CREATE USER '{AGENT_LOGIN}'@'localhost' IDENTIFIED VIA unix_socket;" + ";".join(grant_statements(AGENT_LOGIN)))
    db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES "
       f"('{AGENT_LOGIN}',{agent_id},'fake',UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE)")
    db(f"INSERT IGNORE INTO task_agent_scope VALUES({agent_id},{thread})")
    code, took = service.stop()
    assert code == 0 and service.lines("stopped"), (code, service.text())
    record = work / "wake" / "wakes.jsonl"
    service = Service("fake-wake", fake_wrapper(record))
    assert wait_for(lambda: service.lines("started"), 15), service.text()
    rid, mid, tid = console_task(thread, provider, agent_key, "Synthetic owner request: prepare the list")
    made = time.monotonic()

    def delivered():
        return (db(f"SELECT state FROM task WHERE id={tid}") == "notified" and
                db(f"SELECT COUNT(*) FROM task_delivery d JOIN task_outbox o ON o.id=d.outbox_id WHERE o.task_id={tid}") == "1")
    assert wait_for(delivered, 15), (db(f"SELECT state FROM task WHERE id={tid}"), service.text())
    took = time.monotonic() - made
    seen = [w for w in wakes(record) if w["task_id"] == tid]
    assert len(seen) == 1, seen
    assert set(seen[0]) == {"outbox_id", "task_id", "target_ref", "channel", "idempotency_key", "attempt_no"}, seen
    assert all(type(seen[0][k]) is int for k in ("outbox_id", "task_id", "target_ref", "attempt_no"))
    assert seen[0]["channel"] == "fake" and re.fullmatch(r"ev:\d+:agent:\d+", seen[0]["idempotency_key"]), seen
    assert seen[0]["target_ref"] == agent_id
    box = rows("CALL agent_task_inbox()", AGENT_LOGIN)
    assert [r["state"] for r in box if int(r["task_id"]) == tid] == ["notified"], box
    note(f"3) owner_post_addressed + owner_task_create (console login) -> one wake with 6 fields, notified, "
         f"1 task_delivery row after {took:.1f} s; the agent sees it in its inbox")

    # ------------------------------------------------------------------ 4) idempotency of the console request
    before = counts()
    again = rows(f"CALL owner_post_addressed({thread},'{rid}','Synthetic owner request: prepare the list','[]',"
                 f"'{json.dumps([provider])}','{json.dumps([provider])}')", CONSOLE)
    assert int(again[0]["message_id"]) == mid
    repeat = rows(f"CALL owner_task_create('{rid}',{thread},{mid},NULL,'{agent_key}',0,1)", CONSOLE)
    assert [int(r["task_id"]) for r in repeat] == [tid], repeat
    time.sleep(6)  # one more cycle of the running service
    assert counts() == before, (before, counts())
    assert len([w for w in wakes(record) if w["task_id"] == tid]) == 1
    callers = db("SELECT COALESCE(GROUP_CONCAT(DISTINCT SUBSTRING_INDEX(user_host,'[',1)),'none') FROM mysql.general_log "
                 "WHERE command_type='Query' AND (CONVERT(argument USING utf8mb4) LIKE 'CALL task_outbox_claim%' "
                 "OR CONVERT(argument USING utf8mb4) LIKE 'CALL task_outbox_report%' OR CONVERT(argument USING utf8mb4) LIKE 'CALL task_core_sweep%')")
    assert callers == ACCOUNT, callers
    note(f"4) repeated owner_post_addressed and owner_task_create with the same request_id: counts {before} unchanged, "
         f"still one wake; outbox and sweep calls only by {callers}")

    # ------------------------------------------------------------------ 5) a second instance
    second = Service("second", command)
    code = second.runner.wait(30)
    assert code == 0 and second.text().strip() == "task_core already_running", (code, second.text())
    assert service.runner.poll() is None
    note("5) a second instance (unit ExecStart) exits 0 at once with 'already_running'; the first keeps running")

    # ------------------------------------------------------------------ 6) SIGTERM in the middle of a batch
    code, took = service.stop()
    assert code == 0, code
    batch = [console_task(thread, provider, agent_key, f"Synthetic batch request {n}")[2] for n in range(3)]
    Path(str(record) + ".slow").write_text("4")
    service = Service("sigterm", fake_wrapper(record))
    assert wait_for(lambda: any(w["task_id"] in batch for w in wakes(record)), 20), service.text()
    in_flight = db("SELECT COUNT(*) FROM task_outbox WHERE state='in_flight'")
    code, took = service.stop()
    Path(str(record) + ".slow").unlink()
    assert code == 0 and took < 75, (code, took)
    woken = [w for w in wakes(record) if w["task_id"] in batch]
    assert len(woken) == 1, woken
    outbox = rows("SELECT o.task_id,o.state,o.attempts,d.result,d.error_code FROM task_outbox o JOIN task_delivery d "
                  f"ON d.outbox_id=o.id WHERE o.task_id IN ({','.join(map(str, batch))}) ORDER BY o.id")
    assert len(outbox) == 3, outbox
    assert [(r["state"], r["result"]) for r in outbox if int(r["task_id"]) == woken[0]["task_id"]] == [("delivered", "delivered")]
    others = [r for r in outbox if int(r["task_id"]) != woken[0]["task_id"]]
    assert [(r["state"], r["result"], r["error_code"]) for r in others] == [("pending", "error", "shutdown_not_sent")] * 2
    assert db("SELECT COUNT(*) FROM task_outbox WHERE state='in_flight'") == "0"
    assert db("SELECT COUNT(*)-COUNT(DISTINCT outbox_id,attempt_no) FROM task_delivery") == "0"
    assert db("SELECT COUNT(*) FROM (SELECT outbox_id FROM task_delivery WHERE result='delivered' "
              "GROUP BY outbox_id HAVING COUNT(*)>1) x") == "0"
    note(f"6) SIGTERM during a wake of a 3-row batch ({in_flight} in flight): exit 0 after {took:.1f} s, the wake "
         "in progress reported delivered, 2 unsent rows reported error/shutdown_not_sent, none in_flight, no duplicate delivery")

    # ------------------------------------------------------------------ 7) database restart while running
    service = Service("restart", fake_wrapper(record))
    assert wait_for(lambda: service.lines("started"), 15), service.text()
    server = restart_database()
    assert wait_for(lambda: service.lines("reconnected"), 90), service.text()
    retries = [line.split("retry_in=")[1] for line in service.lines("db_unavailable")]
    assert retries[:3] == ["1", "2", "4"], retries
    _, _, after = console_task(thread, provider, agent_key, "Synthetic request after the restart")
    made = time.monotonic()
    assert wait_for(lambda: db(f"SELECT state FROM task WHERE id={after}") == "notified", 15), service.text()
    assert len([w for w in wakes(record) if w["task_id"] == after]) == 1
    note(f"7) MariaDB restarted under the running service: retries after {','.join(retries)} s, reconnected, "
         f"the next task notified after {time.monotonic() - made:.1f} s")

    # ------------------------------------------------------------------ 8) rights
    denied("CALL owner_task_create(UUID(),1,NULL,'Synthetic',NULL,0,0)", ACCOUNT)
    denied("SELECT * FROM owner_message LIMIT 1", ACCOUNT)
    denied("CALL owner_post_addressed(1,UUID(),'x','[]','[]','[]')", ACCOUNT)
    denied("CALL agent_task_inbox()", ACCOUNT)
    denied("CALL task_outbox_claim(1,30)", CONSOLE)
    denied("CALL task_outbox_report(1,1,'delivered',NULL,NULL)", CONSOLE)
    note("8) the core login cannot call owner_* or read owner_message; the console login cannot claim or report the outbox")

    code, took = service.stop()
    assert code == 0, code
    for run in services:
        for line in run.text().splitlines():
            assert LOG_LINE.fullmatch(line), (run.name, line)
        assert "Synthetic" not in run.text()
    note("log: every line of %d service runs is a fixed code with numbers or codes only" % len(services))
    print("--- service logs")
    for run in services:
        print(f"[{run.log.name}]")
        print(run.text(), end="")
    print("PASS task-core: %d checks" % len(checks))
finally:
    for run in services:
        if run.runner.poll() is None:
            os.killpg(run.runner.pid, signal.SIGKILL)
            run.runner.wait()
    if server is not None:
        mariadb("root", "SHUTDOWN")
        server.wait(60)
