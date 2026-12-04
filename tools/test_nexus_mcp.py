#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only inside tools/test-manager-bootstrap.sh nexus-mcp, against its private socket.

The MCP server foundation/nexus_mcp.py runs as local OS accounts over stdio; the database login
is that account (unix_socket). www-data is the Claude manager: it launches a scoped session with
mcp_claude_launch_scope and runs the server with the three expectations. backup is the Codex
manager and man a bound worker of another model family; both act through their own task book
procedures. irc is an account without grants. The live Claude seat, generation, manager thread,
project and membership come from the real owner procedures; other agents' seats are
administrator fixtures. Synthetic data only; no provider is called.

Optional: NEXUS_SCOPE_CLIENT names a copy of the launcher client claude_manager_scope.py; the
test then drives that client against this server as the manager.
"""
import base64
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import l0_decisions  # noqa: E402
import nexus_mcp  # noqa: E402
from task_book import grant_statements  # noqa: E402

prefix, socket = sys.argv[1:3]
SERVER = str(ROOT / "foundation/nexus_mcp.py")
CONFIG = str(ROOT / "foundation/manager_mcp_config.py")
METHOD = "claude_manager_terminal"
# The account pin the official launcher observes for the signed-in Claude account (synthetic).
PIN = hashlib.sha256(b"synthetic terminal account").hexdigest()
OTHER_PIN = hashlib.sha256(b"synthetic other account").hexdigest()
checks = []


def note(text):
    checks.append(text)
    print("ok", text, flush=True)


def _client(user, statement):
    cmd = [prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket, "--user=" + user,
           "--batch", "--skip-column-names", "--default-character-set=utf8mb4", "nexus"]
    if user != "root":
        cmd = ["runuser", "-u", user, "--", "env", "LD_LIBRARY_PATH=" + os.environ.get("LD_LIBRARY_PATH", ""), *cmd]
    return subprocess.run(cmd, input=statement, text=True, capture_output=True, timeout=60)


def db(statement, user="root"):
    result = _client(user, statement)
    assert result.returncode == 0, (statement[:300], result.stderr)
    return result.stdout.strip()


def db_error(statement, user):
    """The statement fails for the login; returns the error text."""
    result = _client(user, statement)
    assert result.returncode != 0, (statement[:300], result.stdout)
    return result.stderr


def db_denied(statement, user):
    """The statement fails for the login with ER_PROCACCESS_DENIED_ERROR (1370)."""
    result = _client(user, statement)
    return result.returncode != 0 and "ERROR 1370" in result.stderr


def q(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def call(user, procedure, *args):
    return db("CALL %s(%s)" % (procedure, ",".join(q(a) for a in args)), user)


class Client:
    """One server process as an OS account, driven line by line over its stdio."""

    def __init__(self, user, scope=None, expect=None, lease=None, extra=()):
        self.lease = lease if lease is not None else (scope["lease"] if scope else str(uuid.uuid4()))
        expect = expect if expect is not None else (
            [str(scope["thread"]), scope["generation"], str(scope["epoch"])] if scope else None)
        args = (["--expect-thread", expect[0], "--expect-generation", expect[1], "--expect-epoch", expect[2]]
                if expect else [])
        cmd = ["runuser", "-u", user, "--", "env", "-i", "PATH=/usr/bin:/bin", "NEXUS_LEASE_SESSION=" + self.lease,
               sys.executable, "-I", "-B", SERVER, "--socket", socket, *args, *extra]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.inbox, self.next_id, self.log = queue.Queue(), 1, []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.log.append(line)
            self.inbox.put(json.loads(line))

    def raw(self, text):
        self.proc.stdin.write(text.encode() + b"\n")
        self.proc.stdin.flush()

    def send(self, message):
        self.raw(json.dumps(message))

    def recv(self, timeout=20):
        return self.inbox.get(timeout=timeout)

    def request(self, method, params=None, timeout=20):
        rid = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, **({"params": params} if params is not None else {})})
        reply = self.recv(timeout)
        assert reply.get("id") == rid, reply
        return reply

    def init(self, version="2025-11-25"):
        reply = self.request("initialize", {"protocolVersion": version, "capabilities": {},
                                            "clientInfo": {"name": "test", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reply

    def tool(self, name, timeout=20, **arguments):
        reply = self.request("tools/call", {"name": name, "arguments": arguments}, timeout)
        result = reply["result"]
        body = json.loads(result["content"][0]["text"])
        if result.get("isError"):
            return {"_error": body["error"], "_retry": body["retry"]}
        if "structuredContent" in result:
            assert result["structuredContent"] == body
        return body

    def ended(self, timeout=5):
        """The process has ended by itself; returns its exit code."""
        return self.proc.wait(timeout)

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.close()
            self.proc.wait(5)


def error(body, code):
    assert body.get("_error") == code, (code, body)


def rk():
    """A fresh request_key, as a model chooses one for each new action."""
    return "k-" + uuid.uuid4().hex[:20]


# ------------------------------------------------------------------ fixture (owner procedures and administrator)
first = int(db("SELECT id FROM owner_thread WHERE thread_key='first'"))
db("CALL owner_change_setup_roster(UUID(),(SELECT revision FROM owner_console_setup),'managers','2','[\"claude\",\"codex\"]')")
db("CALL readiness_bind_selected_managers()")
MANAGERS = {"www-data": "claude", "backup": "codex"}
agent_key, agent_id = {}, {}
for login, provider in MANAGERS.items():
    aid = db(f"SELECT i.agent_id FROM owner_manager_identity i JOIN provider p ON p.id=i.provider_id WHERE p.provider_key='{provider}'")
    agent_id[login], agent_key[login] = int(aid), db(f"SELECT agent_key FROM agent WHERE id={aid}")
    # Setup-guide contract: trust D2, login, grants, binding without a wake channel, L0 voter.
    db(f"UPDATE agent SET trust_level_code='D2' WHERE id={aid}")
    db(f"CREATE USER IF NOT EXISTS '{login}'@'localhost' IDENTIFIED VIA unix_socket;"
       + ";".join(nexus_mcp.manager_grant_statements(login)))
    db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES('{login}',{aid},NULL,UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE)")
    db(f"INSERT INTO l0_decision_voter VALUES('{login}',{aid})")
    # Unit 0050: the launch takes a confirmed terminal account; the administrator grants the two routines.
    db(f"GRANT EXECUTE ON PROCEDURE nexus.mcp_terminal_launch_scope TO '{login}'@'localhost';"
       f"GRANT EXECUTE ON PROCEDURE nexus.mcp_terminal_confirm TO '{login}'@'localhost'")
# The Codex manager works through its own path in this test: the task book and L0 procedures.
db(";".join(grant_statements("backup")) + ";GRANT nexus_l0_manager TO 'backup'@'localhost';"
   "SET DEFAULT ROLE nexus_l0_manager FOR 'backup'@'localhost'")
for key, family in (("agent-worker", "openai"), ("agent-claude-worker", "anthropic"), ("agent-outsider", "openai")):
    db("INSERT INTO agent(agent_key,display_name,agent_kind,model_family,trust_level_code,status,source,created_by) "
       f"VALUES('{key}','Synthetic {key}','worker','{family}','D2','active','test','test')")
    agent_id[key], agent_key[key] = int(db(f"SELECT id FROM agent WHERE agent_key='{key}'")), key
db("CREATE USER IF NOT EXISTS 'man'@'localhost' IDENTIFIED VIA unix_socket;" + ";".join(grant_statements("man"))
   + f";GRANT EXECUTE ON PROCEDURE nexus.mcp_claude_launch_scope TO 'man'@'localhost'"
   + f";GRANT EXECUTE ON PROCEDURE nexus.mcp_terminal_launch_scope TO 'man'@'localhost'")
db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES('man',{agent_id['agent-worker']},NULL,"
   "UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE)")
agent_key["man"], agent_id["man"] = "agent-worker", agent_id["agent-worker"]
db("CREATE USER IF NOT EXISTS 'irc'@'localhost' IDENTIFIED VIA unix_socket")
# A login that does not authenticate through unix_socket, with the same grants and a binding to the
# Claude manager agent: never a launch scope.
db("CREATE USER IF NOT EXISTS 'list'@'localhost';" + ";".join(nexus_mcp.manager_grant_statements("list"))
   + ";GRANT EXECUTE ON PROCEDURE nexus.mcp_terminal_launch_scope TO 'list'@'localhost'")

# Project and its thread (owner procedure).
db("CALL owner_create_project(UUID(),'Synthetic project')", "nobody")
project = int(db("SELECT id FROM project WHERE display_name='Synthetic project'"))
thread = int(db(f"SELECT id FROM owner_thread WHERE project_id={project}"))
db("CALL owner_create_project(UUID(),'Synthetic other project')", "nobody")
other_project = int(db("SELECT id FROM project WHERE display_name='Synthetic other project'"))
other_thread = int(db(f"SELECT id FROM owner_thread WHERE project_id={other_project}"))

live = {}


def report(cid):
    db(f"SET @t=UTC_TIMESTAMP(3); START TRANSACTION; CALL readiness_local_report('claude','subscription','{METHOD}','{cid}',"
       "@t,1,'ready','official_app',NULL,NULL); COMMIT", "nobody")


def membership(add, cid=None):
    cid = cid or live["cid"]
    rev = db(f"SELECT revision FROM owner_project_manager_choices WHERE project_id={project} AND connection_id='{cid}'", "nobody")
    db(f"CALL owner_edit_project_manager({project},'{cid}',{rev},{int(add)})", "nobody")


def claude_generation():
    """A new sign-in of the Claude seat: a new generation, its manager thread and the project membership."""
    cid = str(uuid.uuid4())
    assert db(f"START TRANSACTION; CALL readiness_personal_transition('claude','subscription','{METHOD}','{cid}'); COMMIT",
              "nobody") == "1"
    report(cid)
    live["thread"] = int(db(f"START TRANSACTION; CALL owner_manager_thread('claude','subscription','{METHOD}','{cid}',NULL,NULL);"
                            " COMMIT", "nobody"))
    live["cid"] = cid
    membership(True, cid)
    db(f"INSERT INTO mcp_terminal_account VALUES('{cid}','www-data',NULL,task_now()+INTERVAL 1 DAY)")
    assert call("www-data", "mcp_terminal_confirm", cid, PIN) == "1"


def reset_epoch():
    """The owner's thread reset: a new thread and epoch for the same generation."""
    report(live["cid"])
    live["thread"] = int(db(f"START TRANSACTION; CALL owner_manager_thread('claude','subscription','{METHOD}','{live['cid']}',"
                            f"{live['thread']},'{uuid.uuid4()}'); COMMIT", "nobody"))


def live_seat(login_or_key, member=True, scope=(None,)):
    """Administrator fixture: an active seat and selected connection for another agent, an external
    project membership and thread scope."""
    aid = agent_id[login_or_key]
    cid = str(uuid.uuid4())
    db(f"""SET foreign_key_checks=0;
INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,source,created_by)
VALUES(UUID(),1,(SELECT id FROM provider WHERE provider_key='codex'),'synthetic','active','test','test');
UPDATE agent SET seat_id=LAST_INSERT_ID() WHERE id={aid};
INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows)
SELECT '{cid}',{aid},seat_id,1,'synthetic','subscription','synthetic','five_hour' FROM agent WHERE id={aid};
INSERT INTO readiness_selected VALUES({aid},'{cid}') ON DUPLICATE KEY UPDATE connection_id=VALUES(connection_id);
SET foreign_key_checks=1""")
    if member:
        db(f"INSERT INTO project_member(project_id,agent_id,member_role,source,created_by) VALUES({project},{aid},'developer','test','test')")
    for thr in scope:
        db(f"INSERT IGNORE INTO task_agent_scope VALUES({aid},{thr or thread})")
    return cid


claude_generation()
db(f"INSERT INTO task_agent_scope VALUES({agent_id['www-data']},{thread}),({agent_id['www-data']},{first})")
codex_cid = live_seat("backup")
live_seat("agent-worker")
live_seat("agent-claude-worker")
db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES('synthetic-cw',"
   f"{agent_id['agent-claude-worker']},NULL,UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE)")
live_seat("agent-outsider", member=False)          # scoped and seated, not a project member
db(f"INSERT INTO task_agent_scope VALUES({agent_id['agent-outsider']},{other_thread})")
assert db("SELECT COUNT(*) FROM l0_roster") == "2"
assert db(f"SELECT COUNT(*) FROM owner_manager_thread_live WHERE connection_id='{live['cid']}'") == "1"
n = 0


def launch(login="www-data", pin=PIN):
    lease = str(uuid.uuid4())
    out = call(login, "mcp_terminal_launch_scope", lease, pin)
    if not out:
        return None
    protocol, thr, generation, epoch = out.split("\t")
    return {"lease": lease, "protocol": int(protocol), "thread": int(thr), "generation": generation, "epoch": int(epoch)}


def session(version="2025-11-25"):
    """A new scoped session of the Claude manager; any older one is superseded."""
    scope = launch()
    assert scope, "no launch scope"
    client = Client("www-data", scope)
    client.init(version)
    return client


def lease_state(lease):
    return db(f"SELECT state FROM mcp_launch_lease WHERE lease_uuid='{lease}'")


def core_task(assignee=None, title=None, scope=None, review=False):
    global n
    n += 1
    out = db(f"CALL task_core_create('fixture-{uuid.uuid4().hex}',{scope or thread},'{title or 'Synthetic task %d' % n}',"
             f"NULL,{repr(assignee) if assignee else 'NULL'},{int(review)},0)")
    return int(out.split("\t")[0])


def version(tid):
    return int(db(f"SELECT row_version FROM task WHERE id={tid}"))


def chain_ok():
    return db("""SELECT COUNT(*) FROM task_event e LEFT JOIN task_event p ON p.task_id=e.task_id AND p.seq=e.seq-1
WHERE NOT(e.prev_hash<=>p.hash) OR (e.seq>1 AND p.task_id IS NULL) OR (e.seq=1 AND e.prev_hash IS NOT NULL)
 OR BINARY e.hash<>BINARY task_event_digest(e.task_id,e.seq,e.event_type,e.from_state,e.to_state,e.actor_type,
 e.actor_ref,e.agent_id,e.idempotency_key,e.payload_json,e.row_version,e.lease_epoch,e.occurred_at,e.prev_hash)""") == "0"


# Least privilege: manager logins hold EXECUTE only on the launch procedure and the mcp_* routines.
grants = " ".join(nexus_mcp.manager_grant_statements("www-data"))
assert "agent_task_" not in grants and "nexus_l0_manager" not in grants and "SELECT" not in grants, grants
assert db("SELECT COUNT(*) FROM mysql.procs_priv WHERE User='www-data' AND Routine_name NOT LIKE 'mcp\\_%'") == "0"
assert db("SELECT COUNT(*) FROM mysql.tables_priv WHERE User='www-data'") == "0"
assert db("SELECT COUNT(*) FROM mysql.roles_mapping WHERE User='www-data'") == "0"
HIDDEN = {"agent_task_cancel": "1,1,'synthetic-key-01'", "agent_task_inbox": "", "agent_task_read": "1",
          "agent_task_claim": f"1,1,'{uuid.uuid4()}','synthetic-key-02'", "mcp_lease_check": f"'{uuid.uuid4()}',@a,@b",
          "mcp_identity": "@a,@b", "mcp_task_scope": "1,1"}
for name, call_args in HIDDEN.items():
    assert db_denied(f"CALL {name}({call_args})", "www-data"), name
assert "ERROR 1142" in db_error("SELECT * FROM mcp_launch_lease", "www-data")
assert "ERROR 1142" in db_error("SELECT * FROM mcp_event_head", "www-data")
assert "ERROR 1142" in db_error("SELECT * FROM l0_manager_proposals", "www-data")
note("grants: the manager login has EXECUTE on mcp_claude_launch_scope and %d mcp_* routines only; no agent_task_*, "
     "internal mcp_* check, table, view or role (CALL -> 1370, SELECT -> 1142)" % len(nexus_mcp.MANAGER_PROCEDURES))

# ------------------------------------------------------------------ launch procedure (contract points 2 and 3)
scope = launch()
assert scope and scope["protocol"] == 1 and scope["thread"] == live["thread"] and scope["generation"] == live["cid"], scope
assert scope["epoch"] == int(db(f"SELECT epoch FROM manager_thread_epoch WHERE thread_id={live['thread']}")) == 1, scope
row = db(f"SELECT CONCAT_WS(':',login_name,agent_id,connection_id,thread_id,epoch,state,generation>0,seat_id>0,"
         f"TIMESTAMPDIFF(SECOND,issued_at,attach_by)) FROM mcp_launch_lease WHERE lease_uuid='{scope['lease']}'")
assert row == f"www-data:{agent_id['www-data']}:{live['cid']}:{live['thread']}:1:issued:1:1:120", row
types = subprocess.run(["runuser", "-u", "www-data", "--", sys.executable, "-I", "-B", "-c",
                        "import pymysql,sys,uuid\n"
                        "c=pymysql.connect(unix_socket=sys.argv[1],user='www-data',database='nexus',autocommit=True)\n"
                        "cur=c.cursor();cur.execute('CALL mcp_terminal_launch_scope(%s,%s)',(str(uuid.uuid4()),sys.argv[2]))\n"
                        "print([type(v).__name__ for v in cur.fetchall()[0]])", socket, PIN],
                       capture_output=True, text=True)
assert types.stdout.strip() == "['int', 'int', 'str', 'int']", types
note("launch: the bound Claude manager over unix_socket gets one row (protocol 1, thread %d, generation UUID, epoch 1) "
     "with integer/integer/string/integer types; the lease row binds login, agent, seat, generation, thread and epoch, "
     "state issued, attach window 120 s" % live["thread"])
for bad in ("not-a-uuid", "", str(uuid.uuid4()).upper(), scope["lease"]):
    assert call("www-data", "mcp_terminal_launch_scope", bad, PIN) == "", bad
for pin in (OTHER_PIN, PIN.upper(), "", "0" * 63):
    assert call("www-data", "mcp_terminal_launch_scope", str(uuid.uuid4()), pin) == "", pin   # not the confirmed account
# Unit 0050 keeps the old ABI without the account pin, and it issues no lease.
assert call("www-data", "mcp_claude_launch_scope", str(uuid.uuid4())) == ""
assert call("man", "mcp_terminal_launch_scope", str(uuid.uuid4()), PIN) == ""   # bound worker of another provider
assert "ERROR 1044" in db_error(f"CALL mcp_terminal_launch_scope('{uuid.uuid4()}','{PIN}')", "irc")   # no right on the database
assert call("backup", "mcp_terminal_launch_scope", str(uuid.uuid4()), PIN) == ""   # the Codex manager: not a Claude seat
db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES('list',{agent_id['www-data']},NULL,"
   "UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE)")
list_out = subprocess.run([prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket, "--user=list",
                           "-N", "-e", f"CALL nexus.mcp_terminal_launch_scope('{uuid.uuid4()}','{PIN}')"], capture_output=True, text=True)
assert list_out.returncode == 0 and list_out.stdout.strip() == "", list_out
db("DELETE FROM task_agent_binding WHERE login_name='list'")
db("UPDATE task_agent_binding SET valid_to=UTC_TIMESTAMP(6) WHERE login_name='www-data'")
assert call("www-data", "mcp_terminal_launch_scope", str(uuid.uuid4()), PIN) == ""
db("UPDATE task_agent_binding SET valid_to=NULL WHERE login_name='www-data'")
note("launch: no row for an invalid or reused lease value, for a pin that is not the confirmed account, for the old "
     "pin-less ABI, for a bound worker, for the Codex manager, for a login "
     "bound to the Claude manager that does not authenticate through unix_socket, or without a binding; an account "
     "without grants cannot even open the database (1044)")
db("REVOKE EXECUTE ON PROCEDURE nexus.mcp_terminal_launch_scope FROM 'www-data'@'localhost'")
assert db_denied(f"CALL mcp_terminal_launch_scope('{uuid.uuid4()}','{PIN}')", "www-data")
db("GRANT EXECUTE ON PROCEDURE nexus.mcp_terminal_launch_scope TO 'www-data'@'localhost'")
assert launch() is not None
note("launch: a revoked EXECUTE grant -> 1370 and nothing; granted again -> one row")
# Ambiguity: a second live manager thread of the same generation (administrator fixture).
db(f"""SET foreign_key_checks=0;
INSERT INTO owner_thread(thread_key,owner_id,title) SELECT 'synthetic-twin',owner_id,'Synthetic twin' FROM owner_thread WHERE id={first};
INSERT INTO manager_thread_epoch(thread_id,connection_id,epoch) VALUES(LAST_INSERT_ID(),'{live['cid']}',99);
SET foreign_key_checks=1""")
assert db(f"SELECT COUNT(*) FROM owner_manager_thread_live WHERE connection_id='{live['cid']}'") == "2"
assert launch() is None
db("DELETE e FROM manager_thread_epoch e JOIN owner_thread t ON t.id=e.thread_id WHERE t.thread_key='synthetic-twin'")
db("DELETE FROM owner_thread WHERE thread_key='synthetic-twin'")
membership(False)
assert launch() is None                     # no live project membership
membership(True)
db("UPDATE app_client a JOIN readiness_personal_slot s ON s.app_id=a.id SET a.auth_state='signed_out' "
   f"WHERE s.agent_id={agent_id['www-data']}")
assert launch() is None                     # the seat is not signed in
report(live["cid"])
assert launch() is not None
note("launch: two live threads for the selected seat (ambiguous), no live membership, or a signed-out seat -> no row")
# Another login never gets or uses a foreign lease.
foreign_lease = launch()
assert "scope_revoked" in db_error(f"CALL mcp_lease_attach('{foreign_lease['lease']}',{foreign_lease['thread']},"
                                   f"'{foreign_lease['generation']}',{foreign_lease['epoch']})", "backup")
assert "scope_revoked" in db_error(f"CALL mcp_task_inbox('{foreign_lease['lease']}')", "backup")
assert lease_state(foreign_lease["lease"]) == "issued"
note("launch: the Codex manager cannot attach or use the Claude manager's lease (scope_revoked); the lease is unchanged")
# Orphaned leases expire: one never attached past its window, swept by the next launch and refused at attach.
orphan, orphan2 = launch(), None
db(f"UPDATE mcp_launch_lease SET attach_by=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE lease_uuid='{orphan['lease']}'")
late = subprocess.run(["runuser", "-u", "www-data", "--", "env", "-i", "PATH=/usr/bin:/bin",
                       "NEXUS_LEASE_SESSION=" + orphan["lease"], sys.executable, "-I", "-B", SERVER, "--socket", socket,
                       "--expect-thread", str(orphan["thread"]), "--expect-generation", orphan["generation"],
                       "--expect-epoch", str(orphan["epoch"])], input=b"", capture_output=True, timeout=20)
assert late.returncode == 3 and late.stdout == b"" and late.stderr == b"scope_refused:scope_revoked\n", late
assert lease_state(orphan["lease"]) == "expired"
orphan2 = launch()
db(f"UPDATE mcp_launch_lease SET attach_by=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE lease_uuid='{orphan2['lease']}'")
assert launch() is not None and lease_state(orphan2["lease"]) == "expired"
assert db("SELECT end_reason FROM mcp_launch_lease WHERE lease_uuid='%s'" % orphan2["lease"]) == "not_attached"
note("launch: an orphaned lease (not attached within its window) expires: refused at attach and swept by the next launch")

# ------------------------------------------------------------------ server start: R29 and the expectations
root = subprocess.run([sys.executable, "-I", "-B", SERVER, "--socket", socket], input=b"", capture_output=True, timeout=10)
assert root.returncode == 2 and root.stderr == b"refused_root\n" and root.stdout == b"", root
note("server: refuses to run as UID 0 (exit 2, fixed code, no output)")
INIT = (json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n").encode()


def start(env_lease, expect, user="www-data"):
    cmd = ["runuser", "-u", user, "--", "env", "-i", "PATH=/usr/bin:/bin"]
    if env_lease is not None:
        cmd.append("NEXUS_LEASE_SESSION=" + env_lease)
    cmd += [sys.executable, "-I", "-B", SERVER, "--socket", socket]
    for flag, value in zip(("--expect-thread", "--expect-generation", "--expect-epoch"), expect):
        if value is not None:
            cmd += [flag, str(value)]
    return subprocess.run(cmd, input=INIT, capture_output=True, timeout=20)


good = launch()
expect = (good["thread"], good["generation"], good["epoch"])
for env_lease, exp in ((None, expect), ("", expect), ("not-a-uuid", expect), (good["lease"], (None, None, None)),
                       (good["lease"], (expect[0], expect[1], None)), (good["lease"], (None, expect[1], expect[2])),
                       (good["lease"], (expect[0], None, expect[2])), (good["lease"], (0, expect[1], expect[2])),
                       (good["lease"], (expect[0], expect[1].upper(), expect[2]))):
    got = start(env_lease, exp)
    assert got.returncode == 2 and got.stdout == b"" and got.stderr == b"scope_required\n", (env_lease, exp, got)
assert lease_state(good["lease"]) == "issued"
for exp in ((expect[0] + 1, expect[1], expect[2]), (expect[0], str(uuid.uuid4()), expect[2]),
            (expect[0], expect[1], expect[2] + 1)):
    got = start(good["lease"], exp)
    assert got.returncode == 3 and got.stdout == b"" and got.stderr == b"scope_refused:scope_mismatch\n", (exp, got)
assert lease_state(good["lease"]) == "issued"
got = start(str(uuid.uuid4()), expect)
assert got.returncode == 3 and got.stdout == b"" and got.stderr == b"scope_refused:scope_revoked\n", got
got = start(good["lease"], expect, "irc")
assert got.returncode == 3 and got.stdout == b"" and got.stderr == b"scope_refused:not_permitted\n", got
got = start(good["lease"], expect, "backup")
assert got.returncode == 3 and got.stdout == b"" and got.stderr == b"scope_refused:scope_revoked\n", got
note("server: without NEXUS_LEASE_SESSION or any of the three expectations (or malformed) -> exit 2 scope_required; "
     "a mismatching thread, generation or epoch -> exit 3 scope_mismatch; an unknown lease, another login or no grant "
     "-> exit 3; always before initialize and tools/list (no output) and the lease stays issued")

# ------------------------------------------------------------------ protocol
c = Client("www-data", good)
early = c.request("tools/list")
assert early["error"]["code"] == -32600, early
assert lease_state(good["lease"]) == "active"
assert c.request("ping")["result"] == {}
reply = c.init("2025-06-18")
assert reply["result"]["protocolVersion"] == "2025-06-18" and reply["result"]["serverInfo"]["name"] == "nexus", reply
assert reply["result"]["capabilities"] == {"tools": {"listChanged": False}}
assert c.request("ping")["result"] == {}      # the initialized notification got no response
tools = c.request("tools/list")["result"]["tools"]
names = [t["name"] for t in tools]
assert names == ["next_event", "inbox", "pickup_public", "pickup_ceo", "reply_public", "read", "claim", "heartbeat", "submit", "release", "ask_human", "review",
                 "create", "assign", "agents_available", "propose", "vote", "proposal_read"], names
assert all(t["inputSchema"]["type"] == "object" and t["inputSchema"]["additionalProperties"] is False for t in tools)
c.raw("{not json")
assert c.recv() == {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
c.raw('{"jsonrpc":"1.0","id":9001,"method":"ping"}')
assert c.recv()["error"]["code"] == -32600
c.raw("[]")
assert c.recv()["error"]["code"] == -32600
c.raw('{"jsonrpc":"2.0","id":{"x":1},"method":"ping"}')
assert c.recv()["error"]["code"] == -32600
assert c.request("no/such/method")["error"]["code"] == -32601
assert c.request("tools/call", {"name": "no_such_tool", "arguments": {}})["error"]["code"] == -32602
assert c.request("tools/call", {"name": "read", "arguments": {}})["error"]["code"] == -32602
assert c.request("tools/call", {"name": "read", "arguments": {"task_id": "1"}})["error"]["code"] == -32602
assert c.request("tools/call", {"name": "read", "arguments": {"task_id": 1, "x": 1}})["error"]["code"] == -32602
assert c.request("tools/call", {"name": "claim", "arguments": {"task_id": 1, "request_key": "bad key!"}})["error"]["code"] == -32602
schemas = {t["name"]: t["inputSchema"] for t in tools}
CHANGING = {"claim": {"task_id": 1}, "heartbeat": {"task_id": 1}, "submit": {"task_id": 1, "evidence_ref": "test:ref"},
            "release": {"task_id": 1, "reason": "failed"}, "ask_human": {"task_id": 1},
            "review": {"task_id": 1, "verdict": "approve"}, "assign": {"task_id": 1, "assignee": "agent-worker"},
            "create": {"thread_id": 1, "title": "Synthetic"},
            "propose": {"kind": "routine", "production": False, "summary": "Synthetic", "body": {}, "deadline_seconds": 3600}}
for name, arguments in CHANGING.items():
    assert "request_key" in schemas[name]["required"], name
    missing = c.request("tools/call", {"name": name, "arguments": arguments})
    assert missing["error"]["code"] == -32602 and "request_key" in missing["error"]["message"], (name, missing)
assert "request_key" not in schemas["vote"]["properties"]
assert c.request("tools/call", {"name": "next_event", "arguments": {"cursor": "garbage"}})["error"]["code"] == -32602
c.send({"jsonrpc": "2.0", "method": "notifications/unknown"})
assert c.request("ping")["result"] == {}
c.close()
for asked in ("2099-01-01", "2026-07-28", None):
    other = Client("www-data", good)
    got = other.request("initialize", {"protocolVersion": asked, "capabilities": {}})["result"]["protocolVersion"]
    assert got == "2025-11-25", (asked, got)
    other.close()
old = Client("www-data", good)
old.init("2024-11-05")
reply = old.request("tools/call", {"name": "inbox", "arguments": {}})["result"]
assert "structuredContent" not in reply and not reply.get("isError"), reply
old.close()
note("protocol: initialize negotiates 2025-06-18 and 2024-11-05, unknown/newer/missing -> 2025-11-25; "
     "notifications get no response; tools/list matches the expected registry; ping; -32700, -32600 (version, batch, id type, before "
     "initialize), -32601, -32602 (tool, missing, type, extra, pattern, cursor); request_key is required "
     "by the schema of claim, heartbeat, submit, release, ask_human, review, assign, create and propose (vote keeps "
     "its natural key); the attached lease is active and the same session may attach again")

# ------------------------------------------------------------------ next_event: empty wait, hand-over, no repeat
mgr = session()
started = time.monotonic()
empty = mgr.tool("next_event", timeout_seconds=2)
elapsed = time.monotonic() - started
assert empty["event"] is None and 1.9 <= elapsed < 4, (empty, elapsed)
cursor0 = empty["cursor"]
assert re.fullmatch(r"v2\.\d+\.\d+\.\d+\.\d+", cursor0), cursor0
error(mgr.tool("next_event", cursor="v1.0.0.0.0.0", timeout_seconds=0), "invalid_request")
assert mgr.tool("next_event", cursor=cursor0, timeout_seconds=0)["cursor"] == cursor0
note("next_event: empty wait returns event null after the timeout (%.2f s for 2 s); cursor v2.<task>.<l0 us>.<l0 "
     "proposal>.<l0 version> without a message part; a v1 cursor -> invalid_request" % elapsed)

result = {}


def waiter(client, seconds=30):
    result["reply"] = client.tool("next_event", timeout=60, timeout_seconds=seconds)
    result["at"] = time.monotonic()


thread_wait = threading.Thread(target=waiter, args=(mgr,))
thread_wait.start()
time.sleep(1.5)
assigned_at = time.monotonic()
t1 = core_task(agent_key["www-data"], "Synthetic handed task")
thread_wait.join(40)
latency = result["at"] - assigned_at
event = result["reply"]["event"]
assert event["kind"] == "task" and event["task"]["task_id"] == t1 and event["task"]["content_state"] == "available", event
assert event["task"]["title"] == "Synthetic handed task" and latency < 2.0, (event, latency)
again = mgr.tool("next_event", timeout_seconds=1)
assert again["event"] is None, again
note("next_event: assignment during a wait returns the task in %.2f s (< 2 s); the same event is not returned again" % latency)

# ------------------------------------------------------------------ claim, heartbeat, submit, idempotency
inbox = mgr.tool("inbox")
assert [t["task_id"] for t in inbox["tasks"]] == [t1], inbox
read = mgr.tool("read", task_id=t1)
assert read["state"] == "assigned" and read["title"] == "Synthetic handed task", read
claim = mgr.tool("claim", task_id=t1, request_key="claim-key-0001")
assert claim["state"] == "claimed" and claim["lease_epoch"] == 1, claim
assert mgr.tool("claim", task_id=t1, request_key="claim-key-0001") == claim
beat = mgr.tool("heartbeat", task_id=t1, request_key="beat-key-00001")
assert beat["state"] == "in_progress", beat
assert mgr.tool("heartbeat", task_id=t1, request_key="beat-key-00001") == beat
prog = mgr.tool("heartbeat", task_id=t1, progress=60, request_key=rk())
assert prog["state"] == "in_progress" and prog["row_version"] == beat["row_version"] + 1, prog
error(mgr.tool("submit", task_id=t1, evidence_ref="sha256:" + "a" * 64, version=1, request_key=rk()), "version_conflict")
done = mgr.tool("submit", task_id=t1, evidence_ref="test:" + str(uuid.uuid4()), request_key="submit-key-001")
assert done["state"] == "done", done
assert mgr.tool("submit", task_id=t1, evidence_ref="other:ref", request_key="submit-key-001") == done
path = db(f"SELECT GROUP_CONCAT(to_state ORDER BY seq) FROM task_event WHERE task_id={t1}")
assert path == "new,ready,assigned,claimed,in_progress,in_progress,submitted,done", path
assert db(f"SELECT CONCAT(COUNT(*),':',MAX(session_id)) FROM task_assignment WHERE task_id={t1} AND lease_epoch IS NOT NULL") == "1:" + mgr.lease
assert db(f"SELECT COUNT(*) FROM task_event WHERE task_id={t1} AND idempotency_key LIKE 'mcp:%'") == "5"
assert chain_ok()
note("tools: inbox, read, claim, heartbeat (+progress), submit as www-data over unix_socket; path " + path
     + "; the task lease session is the launch lease")
note("idempotency: the same request_key repeats claim/heartbeat/submit with the identical result; stale version -> version_conflict")

# Two processes of one session claim concurrently: one lease.
t2 = core_task(agent_key["www-data"])
s1 = Client("www-data", {"lease": mgr.lease, "thread": live["thread"], "generation": live["cid"],
                         "epoch": int(db(f"SELECT epoch FROM mcp_launch_lease WHERE lease_uuid='{mgr.lease}'"))})
s1.init()
s1.tool("read", task_id=t2)
mgr.tool("read", task_id=t2)
with ThreadPoolExecutor(2) as pool:
    outcomes = list(pool.map(lambda s: s.tool("claim", task_id=t2, request_key=rk()), (s1, mgr)))
codes = sorted(o.get("_error", o.get("state")) for o in outcomes)
assert codes in (["claimed", "lease_lost"], ["claimed", "version_conflict"]), outcomes
assert db(f"SELECT CONCAT(COUNT(*),':',MAX(lease_epoch)) FROM task_assignment WHERE task_id={t2} AND lease_epoch IS NOT NULL") == "1:1"
rel = (s1 if "state" in outcomes[0] else mgr).tool("release", task_id=t2, reason="handoff", request_key=rk())
assert rel["state"] == "ready", rel
s1.close()
note("idempotency: two concurrent claims from two processes of one session -> one lease (%s); release handoff -> ready" % ",".join(codes))

# G2: a new launch supersedes the older session; its task lease stays with the old session.
t3 = core_task(agent_key["www-data"])
mgr.tool("read", task_id=t3)
assert mgr.tool("claim", task_id=t3, request_key=rk())["state"] == "claimed"
old_lease = mgr.lease
newer = session()
assert lease_state(old_lease) == "superseded"
assert db(f"SELECT superseded_by FROM mcp_launch_lease WHERE lease_uuid='{old_lease}'") == newer.lease
error(mgr.tool("inbox"), "session_superseded")
assert mgr.ended() == 3 and b"scope_ended:session_superseded" in mgr.proc.stderr.read()
error(newer.tool("heartbeat", task_id=t3, version=version(t3), epoch=1, request_key=rk()), "lease_lost")
mgr = newer
note("G2: one session per agent and seat - a new launch supersedes the older lease; the old session's next call "
     "-> session_superseded and its server ends (exit 3); the new session cannot use the old session's task lease (lease_lost)")

# ------------------------------------------------------------------ rights and M7 scope
foreign = core_task("agent-worker", "Synthetic foreign task")
outside = core_task(None, "Synthetic outside task", scope=other_thread)
chat_less = core_task(agent_key["www-data"], "Synthetic task in a thread without a project", scope=first)
error(mgr.tool("read", task_id=foreign), "scope_unavailable")
error(mgr.tool("read", task_id=outside), "scope_unavailable")
error(mgr.tool("read", task_id=chat_less), "scope_unavailable")
error(mgr.tool("claim", task_id=foreign, version=1, request_key=rk()), "scope_unavailable")
error(mgr.tool("claim", task_id=chat_less, version=version(chat_less), request_key=rk()), "scope_unavailable")
listed = [t["task_id"] for t in mgr.tool("inbox")["tasks"]]
assert foreign not in listed and chat_less not in listed, listed
assert mgr.tool("next_event", timeout_seconds=1)["event"] is None
assert str(foreign) in db("CALL agent_task_inbox()", "man")
note("rights (M7): the manager neither reads, claims, lists nor receives another agent's task, a task of another "
     "project's thread, or a task of a scoped thread without a project; the worker sees its own task")

agents = mgr.tool("agents_available", thread_id=thread)["agents"]
keys = {a["agent_key"]: a for a in agents}
assert set(keys) == {agent_key["www-data"], agent_key["backup"], "agent-worker", "agent-claude-worker"}, keys
assert keys[agent_key["www-data"]]["self"] and keys["agent-worker"]["model_family"] == "openai"
assert keys[agent_key["www-data"]]["model_family"] == "anthropic"
assert keys["agent-worker"]["availability"] == "unknown" and keys["agent-worker"]["active_tasks"] == 0
assert keys["agent-worker"]["free"] is False, keys["agent-worker"]
error(mgr.tool("agents_available", thread_id=other_thread), "scope_unavailable")
error(mgr.tool("agents_available", thread_id=first), "scope_unavailable")
note("M7: agents_available lists only live project members with an active selected seat (not the scoped non-member, "
     "not the unscoped project); another project's thread or a thread without a project -> scope_unavailable")
# Readiness of the codex manager: fresh/stale/unauthenticated/busy reports and an active task.
db(f"INSERT INTO readiness_report VALUES('{codex_cid}',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)")


def codex_entry(**arguments):
    return {a["agent_key"]: a for a in mgr.tool("agents_available", **arguments)["agents"]}.get(agent_key["backup"])


fresh = codex_entry(thread_id=thread)
assert fresh["availability"] == "ready" and fresh["active_tasks"] == 0 and fresh["free"] is True, fresh
assert agent_key["backup"] in {a["agent_key"] for a in mgr.tool("agents_available", include_busy=False)["agents"]}
assert "agent-worker" not in {a["agent_key"] for a in mgr.tool("agents_available", include_busy=False)["agents"]}
for label, change in (("stale", "measured_at=UTC_TIMESTAMP(3)-INTERVAL 121 SECOND"),
                      ("unauthenticated", "measured_at=UTC_TIMESTAMP(3),authenticated=0"),
                      ("busy", "measured_at=UTC_TIMESTAMP(3),authenticated=1,availability='busy'"),
                      ("offline", "availability='offline'")):
    db(f"UPDATE readiness_report SET {change} WHERE connection_id='{codex_cid}'")
    entry = codex_entry(thread_id=thread)
    assert entry["availability"] == label and entry["free"] is False, (label, entry)
db(f"UPDATE readiness_report SET measured_at=UTC_TIMESTAMP(3),availability='ready' WHERE connection_id='{codex_cid}'")
assert codex_entry(thread_id=thread)["free"] is True
busy_task = core_task(agent_key["backup"], "Synthetic codex task")
codex_sid = str(uuid.uuid4())
call("backup", "agent_task_claim", busy_task, version(busy_task), codex_sid, rk())
active = codex_entry(thread_id=thread)
assert active["availability"] == "ready" and active["active_tasks"] == 1 and active["free"] is False, active
call("backup", "agent_task_release", busy_task, version(busy_task), 1, codex_sid, rk(), "handoff", None)
assert codex_entry(thread_id=thread)["free"] is True
db(f"UPDATE readiness_report SET measured_at=UTC_TIMESTAMP(3)-INTERVAL 1 HOUR WHERE connection_id='{codex_cid}'")
note("agents_available: free only for a fresh authenticated 'ready' report and no active task; unknown (no report), "
     "stale, unauthenticated, busy, offline and ready with a claimed task are never free")

# ------------------------------------------------------------------ manager: create, assign (M7, M8)
sub = mgr.tool("create", thread_id=thread, title="Synthetic subtask", request_key="create-key-001", description="Synthetic text")
assert sub["state"] == "ready" and mgr.tool("create", thread_id=thread, title="Synthetic subtask", request_key="create-key-001") == sub
error(mgr.tool("create", thread_id=thread, title="Other title", request_key="create-key-001"), "request_conflict")
assert db(f"SELECT CONCAT(origin,':',idempotency_key) FROM task WHERE id={sub['task_id']}") == "manager:agent:mcp:create-key-001"
error(mgr.tool("create", thread_id=first, title="Synthetic", request_key=rk()), "scope_unavailable")
error(mgr.tool("create", thread_id=other_thread, title="Synthetic", request_key=rk()), "scope_unavailable")
error(mgr.tool("assign", task_id=sub["task_id"], assignee="agent-outsider", version=sub["row_version"], request_key=rk()),
      "scope_unavailable")
db(f"DELETE FROM readiness_selected WHERE agent_id={agent_id['agent-claude-worker']}")
error(mgr.tool("assign", task_id=sub["task_id"], assignee="agent-claude-worker", version=sub["row_version"], request_key=rk()),
      "scope_unavailable")
db(f"INSERT INTO readiness_selected SELECT agent_id,connection_id FROM readiness_connection WHERE agent_id={agent_id['agent-claude-worker']}")
db(f"UPDATE project_member SET is_active=0,valid_to=CURRENT_TIMESTAMP(3) WHERE agent_id={agent_id['agent-claude-worker']}")
error(mgr.tool("assign", task_id=sub["task_id"], assignee="agent-claude-worker", version=sub["row_version"], request_key=rk()),
      "scope_unavailable")
db(f"UPDATE project_member SET is_active=1,valid_to=NULL WHERE agent_id={agent_id['agent-claude-worker']}")
note("M7: create only in a live project thread; assign only to an agent that is a live member of the task's project "
     "with an active selected seat (a scoped non-member, an agent without a selected seat and an ended membership "
     "-> scope_unavailable)")
before = db("SELECT COUNT(*) FROM task")
error(mgr.tool("create", thread_id=thread, title="Synthetic text for another family", description="Synthetic draft",
               assignee="agent-worker", request_key=rk()), "owner_approval_required")
error(mgr.tool("create", thread_id=thread, title="Synthetic text for another family", assignee=agent_key["backup"],
               request_key=rk()), "owner_approval_required")
assert db("SELECT COUNT(*) FROM task") == before
error(mgr.tool("assign", task_id=sub["task_id"], assignee="agent-worker", version=sub["row_version"], request_key=rk()),
      "owner_approval_required")
assert db(f"SELECT state FROM task WHERE id={sub['task_id']}") == "ready"
asg = mgr.tool("assign", task_id=sub["task_id"], assignee="agent-claude-worker", version=sub["row_version"], request_key="assign-key-001")
assert asg["state"] == "assigned", asg
assert mgr.tool("assign", task_id=sub["task_id"], assignee="agent-claude-worker", version=sub["row_version"], request_key="assign-key-001") == asg
error(mgr.tool("assign", task_id=sub["task_id"], assignee="agent-claude-worker", version=sub["row_version"], request_key=rk()),
      "version_conflict")
assert db(f"SELECT actor_ref FROM task_event WHERE task_id={sub['task_id']} AND event_type='assigned'") == "www-data@localhost"
same = mgr.tool("create", thread_id=thread, title="Synthetic same family", description="Synthetic text 2",
                assignee="agent-claude-worker", request_key=rk())
assert same["state"] == "assigned", same
core_made = core_task(None, "Synthetic core task")
assert mgr.tool("assign", task_id=core_made, assignee="agent-worker", version=version(core_made), request_key=rk())["state"] == "assigned"
# Text written by an agent of another family reaches the Claude manager without its text.
codex_made = call("backup", "agent_task_create", "codex-key-" + uuid.uuid4().hex[:12], thread, "Synthetic codex title",
                  "Synthetic codex text", "D2", agent_key["www-data"], 0, 1, None)
codex_task = int(codex_made.split("\t")[0])
seen = mgr.tool("read", task_id=codex_task)
assert seen["content_state"] == "awaiting_approved_export" and "title" not in seen and "description" not in seen, seen
assert "Synthetic codex" not in json.dumps(mgr.tool("inbox"))
note("M8: create with text for an agent of another family (worker or the Codex manager) -> owner_approval_required "
     "and no task; assign of agent-written text to another family -> owner_approval_required; the same family and a "
     "core task are assigned; text written by the Codex manager reaches the Claude manager as identifiers only")

# Review by another model family, and ask_human.
rt = core_task("agent-worker", "Synthetic reviewed task", review=True)
w_sid = str(uuid.uuid4())
call("man", "agent_task_claim", rt, version(rt), w_sid, rk())
call("man", "agent_task_heartbeat", rt, version(rt), 1, w_sid, rk(), None)
call("man", "agent_task_submit", rt, version(rt), 1, w_sid, rk(), "test:review-evidence")
assert db(f"SELECT state FROM task WHERE id={rt}") == "in_review"
rev_event = None
for _ in range(10):
    rev_event = mgr.tool("next_event", timeout_seconds=5)["event"]
    if rev_event is None or rev_event["kind"] == "review":
        break
assert rev_event and rev_event["kind"] == "review" and rev_event["task"]["task_id"] == rt, rev_event
approved = mgr.tool("review", task_id=rt, verdict="approve", request_key=rk())
assert approved["state"] == "done", approved
ask = core_task(agent_key["www-data"])
mgr.tool("read", task_id=ask)
mgr.tool("claim", task_id=ask, request_key=rk())
mgr.tool("heartbeat", task_id=ask, request_key=rk())
asked = mgr.tool("ask_human", task_id=ask, request_key=rk())
assert asked["state"] == "waiting_human", asked
note("tools: review of another family's work (next_event kind review, approve -> done) and ask_human -> waiting_human")

# ------------------------------------------------------------------ M6: chat task with a marker
while mgr.tool("next_event", timeout_seconds=0)["event"] is not None:
    pass
marker = "SYNTHMARK" + uuid.uuid4().hex
first_line = "Synthetic first line " + marker
body = first_line + "\nSynthetic second line " + marker
rid = str(uuid.uuid4())
db(f"CALL owner_post_files({thread},'{rid}','{body}',JSON_ARRAY())", "nobody")
msg = int(db(f"SELECT id FROM owner_message WHERE request_id='{rid}'"))
db(f"INSERT INTO owner_message_recipient SELECT {msg},id FROM provider WHERE provider_key='claude'")
# Unit 0033 no longer copies the message into an automatic title; an explicit owner title carries the
# marker, so the checks below still prove that no MCP path returns it.
created = db(f"CALL owner_task_create('{rid}',{thread},{msg},'Synthetic owner title {marker}','{agent_key['www-data']}',0,1)", "nobody")
chat_task = int(created.split("\t")[0])
assert db(f"SELECT INSTR(title,'{marker}')>0 FROM task WHERE id={chat_task}") == "1"
# A valid reviewed export for the same message exists (administrator fixture); it must not be used.
db(f"""SET foreign_key_checks=0;
INSERT INTO manager_export_review(message_id,project_id,connection_id,db_login,policy_revision,source_sha256,export_text,export_sha256,valid_until)
VALUES({msg},{project},'{live['cid']}','www-data','synthetic',SHA2((SELECT body FROM owner_message WHERE id={msg}),256),
'Export {marker}',SHA2('Export {marker}',256),UTC_TIMESTAMP(6)+INTERVAL 1 DAY);
SET foreign_key_checks=1""")
outputs = []
while True:
    got = mgr.tool("next_event", timeout_seconds=2)
    outputs.append(json.dumps(got))
    if got["event"] is None:
        break
kinds = [json.loads(o)["event"]["kind"] for o in outputs[:-1]]
assert kinds == ["task"], kinds          # the owner message itself is never an event (M1)
chat_event = json.loads(outputs[0])["event"]["task"]
assert chat_event["task_id"] == chat_task and chat_event["content_state"] == "awaiting_approved_export"
assert set(chat_event) <= {"task_id", "thread_id", "state", "row_version", "lease_epoch", "lease_expires_at",
                           "priority", "role", "content_state", "hint"}, chat_event
rid2 = str(uuid.uuid4())
db(f"CALL owner_post_files({thread},'{rid2}','Synthetic plain message {marker}',JSON_ARRAY())", "nobody")
assert mgr.tool("next_event", timeout_seconds=1)["event"] is None
used = ["next_event"]


def through(name, **arguments):
    used.append(name)
    got = mgr.tool(name, **arguments)
    outputs.append(json.dumps(got))
    return got


through("inbox")
assert "_error" in through("pickup_public", task_id=chat_task)
assert "_error" in through("pickup_ceo", task_id=chat_task)
assert "_error" in through("reply_public", task_id=chat_task, reply="Synthetic scope probe")
through("read", task_id=chat_task)
through("claim", task_id=chat_task, request_key=rk())
through("read", task_id=chat_task)
assert '"awaiting_approved_export"' in outputs[-1]
through("heartbeat", task_id=chat_task, request_key=rk())
error(through("heartbeat", task_id=chat_task, version=1, epoch=1, request_key=rk()), "version_conflict")
through("ask_human", task_id=chat_task, request_key=rk())
assert "_error" in through("submit", task_id=chat_task, evidence_ref="test:chat", request_key=rk())
through("release", task_id=chat_task, reason="failed", request_key=rk())
assert "_error" in through("review", task_id=chat_task, verdict="approve", request_key=rk())
assert "_error" in through("assign", task_id=chat_task, assignee="agent-claude-worker", version=1, request_key=rk())
through("create", thread_id=thread, title="Synthetic follow-up", request_key=rk())
through("agents_available", thread_id=thread)
chat_prop = through("propose", request_key=rk(), kind="routine", production=False, summary="Synthetic chat proposal",
                    body={"plan": "synthetic"}, deadline_seconds=3600)
through("proposal_read", proposal_id=chat_prop["proposal_id"])
assert "_error" in through("vote", proposal_id=chat_prop["proposal_id"], version_no=1, fingerprint="0" * 64,
                           choice="approve", reason="synthetic")
assert "_error" not in through("vote", proposal_id=chat_prop["proposal_id"], version_no=1,
                               fingerprint=chat_prop["fingerprint"], choice="abstain", reason="synthetic")
assert sorted(set(used)) == sorted(names), sorted(set(names) - set(used))
raw = "".join(outputs) + "".join(line.decode() for line in mgr.log)
assert marker not in raw and "Synthetic first line" not in raw and "Synthetic second line" not in raw
note("M6 content: chat task with a marker in the body and the derived title, and a valid export -> next_event (task "
     "only, no message event), all exposed tools and their errors (%d calls) return no marker or title, only identifiers, "
     "state and awaiting_approved_export; the optional public pickup is denied; a plain owner message gives no event" % len(used))

routines = db("SELECT ROUTINE_NAME,REPLACE(TO_BASE64(ROUTINE_DEFINITION),CHAR(10),'') FROM information_schema.ROUTINES "
              "WHERE ROUTINE_SCHEMA='nexus' AND (ROUTINE_NAME LIKE 'mcp\\_%' OR ROUTINE_NAME='task_core_agent_presence')"
              ).splitlines()
bodies = {line.split("\t")[0]: base64.b64decode(line.split("\t")[1]).decode() for line in routines}
bodies["mcp_event_head"] = db("SELECT REPLACE(VIEW_DEFINITION,CHAR(10),' ') FROM information_schema.VIEWS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='mcp_event_head'")
assert set(bodies) >= {"mcp_identity", "mcp_task_inbox", "mcp_task_read", "mcp_next_event", "mcp_presence_beat",
                       "mcp_manager_assign", "mcp_agents_available", "mcp_event_head", "task_core_agent_presence",
                       "mcp_claude_launch_scope", "mcp_terminal_launch_scope", "mcp_issue_launch_scope",
                       "mcp_lease_check", "mcp_lease_attach", "mcp_text_visible",
                       "mcp_task_create", "mcp_wait_head"}, sorted(bodies)
for name, text in bodies.items():
    low = text.lower()
    for word in ("owner_message", "body", "agent_task_read", "agent_task_inbox", "manager_export_review", "export_text",
                 "owner_manager_export_candidate", "task_message_"):
        assert word not in low, (name, word)
    stripped = re.sub(r"if\(`?mcp_text_visible`?\(`?t`?\.`?id`?,`?me`?\),`?t`?\.`?(title|description)`?,null\)", "", low)
    assert not re.search(r"\b(title|description)\b", re.sub(r"as `?(title|description)`?", "", stripped)), name
for name in nexus_mcp.MANAGER_PROCEDURES:
    assert "mcp_lease_check" in bodies[name].lower() or name == "mcp_lease_attach", name
assert "mcp_lease_check" in bodies["mcp_lease_attach"].lower()
note("content: the text of %d routines (mcp_*, task_core_agent_presence) and the head view names no owner_message, "
     "body, agent_task_read/inbox, export; title/description only inside IF(mcp_text_visible(t.id,me), ..., NULL); "
     "every granted mcp_* routine calls mcp_lease_check" % len(bodies))

# ------------------------------------------------------------------ G3: presence beat on any tool call
db(f"UPDATE task_agent_presence SET seen_at=UTC_TIMESTAMP(6)-INTERVAL 1 HOUR WHERE agent_id={agent_id['www-data']}")
g3 = session()
before_beat = db(f"SELECT seen_at FROM task_agent_presence WHERE agent_id={agent_id['www-data']}")
g3.tool("agents_available")
first_beat = db(f"SELECT CONCAT(seen_at,'|',session_id,'|',COALESCE(waiting_until,'-')) FROM task_agent_presence WHERE agent_id={agent_id['www-data']}")
assert first_beat.split("|")[0] > before_beat and first_beat.endswith("|" + g3.lease + "|-"), (before_beat, first_beat)
assert db(f"SELECT seen_at IS NOT NULL FROM mcp_launch_lease WHERE lease_uuid='{g3.lease}'") == "1"
g3.tool("inbox")
assert db(f"SELECT CONCAT(seen_at,'|',session_id,'|',COALESCE(waiting_until,'-')) FROM task_agent_presence WHERE agent_id={agent_id['www-data']}") == first_beat
note("G3: the first tool call of a session writes the presence beat (session = launch lease, no wait) without "
     "next_event; a second call within 30 s writes nothing")
mgr.close()
mgr = g3

# ------------------------------------------------------------------ next_event: cancel, EOF, signals, ended binding
cn = session()
while cn.tool("next_event", timeout_seconds=0)["event"] is not None:
    pass                                              # a new session starts with an empty cursor
cn.send({"jsonrpc": "2.0", "id": 77, "method": "tools/call", "params": {"name": "next_event", "arguments": {"timeout_seconds": 30}}})
time.sleep(1.0)
cn.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 77, "reason": "test"}})
t0 = time.monotonic()
reply = cn.request("ping", timeout=5)
assert reply["result"] == {} and time.monotonic() - t0 < 1.0, reply
try:
    late_reply = cn.recv(timeout=3)
    raise AssertionError(("response to a cancelled request", late_reply))
except queue.Empty:
    pass
assert cn.tool("inbox")["tasks"] is not None
note("next_event: notifications/cancelled during a wait -> no response for that id; ping answers at once and the server keeps serving")

for how in ("eof", signal.SIGTERM, signal.SIGHUP):
    p = Client("www-data", {"lease": cn.lease, "thread": live["thread"], "generation": live["cid"],
                            "epoch": int(db(f"SELECT epoch FROM mcp_launch_lease WHERE lease_uuid='{cn.lease}'"))})
    p.init()
    p.send({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "next_event", "arguments": {"timeout_seconds": 60}}})
    time.sleep(1.0)
    t0 = time.monotonic()
    if how == "eof":
        p.proc.stdin.close()
    else:
        child = int(Path(f"/proc/{p.proc.pid}/task/{p.proc.pid}/children").read_text().split()[0])
        os.kill(child, how)
    p.proc.wait(5)
    took = time.monotonic() - t0
    assert took < 2.0, (how, took)
    note("next_event: %s during a wait ends the process in %.2f s (< 2 s)" % ("EOF on stdin" if how == "eof" else how.name, took))
cn.close()

rv = session()
while rv.tool("next_event", timeout_seconds=0)["event"] is not None:
    pass
result.clear()
wait_thread = threading.Thread(target=waiter, args=(rv, 60))
wait_thread.start()
time.sleep(1.0)
db("UPDATE task_agent_binding SET valid_to=UTC_TIMESTAMP(6) WHERE login_name='www-data'")
t0 = time.monotonic()
wait_thread.join(10)
took = time.monotonic() - t0
error(result["reply"], "not_bound")
assert took < 2.5 and rv.ended() == 3, took
db("UPDATE task_agent_binding SET valid_to=NULL WHERE login_name='www-data'")
note("next_event: an ended binding during a wait -> not_bound in %.2f s and the server ends (exit 3)" % took)

db("CREATE USER IF NOT EXISTS 'proxy'@'localhost' IDENTIFIED VIA unix_socket; GRANT nexus_task_core TO 'proxy'@'localhost';"
   "SET DEFAULT ROLE nexus_task_core FOR 'proxy'@'localhost'")
core_view = db("CALL task_core_agent_presence()", "proxy")
assert agent_key["www-data"] in core_view, core_view
note("presence: the core role reads task_agent_presence (task_core_agent_presence)")

# ------------------------------------------------------------------ L0: propose, next_event, read, vote
mgr = session()
while mgr.tool("next_event", timeout_seconds=0)["event"] is not None:
    pass
pkey = "prop-" + uuid.uuid4().hex[:12]
content = l0_decisions.canonical_content("routine", False, "Synthetic proposal", {"plan": "synthetic", "steps": ["prepare", "apply"]})
made_row = call("backup", "l0_propose", pkey, content, 3600)
expected_fp = l0_decisions.fingerprint(content)
assert expected_fp in made_row, made_row
pe = mgr.tool("next_event", timeout_seconds=5)["event"]
assert pe["kind"] == "proposal" and pe["fingerprint"] == expected_fp, pe
pr = mgr.tool("proposal_read", proposal_id=pe["proposal_id"])
assert pr["current_fingerprint"] == expected_fp and pr["state"] == "open", pr
bad = mgr.tool("vote", proposal_id=pe["proposal_id"], version_no=1, fingerprint="0" * 64, choice="approve", reason="synthetic")
assert bad == {"_error": "fingerprint_mismatch", "_retry": True}, bad
vote = mgr.tool("vote", proposal_id=pe["proposal_id"], version_no=1, fingerprint=expected_fp, choice="approve", reason="synthetic")
assert mgr.tool("vote", proposal_id=pe["proposal_id"], version_no=1, fingerprint=expected_fp, choice="approve", reason="synthetic") == vote
error(mgr.tool("vote", proposal_id=pe["proposal_id"], version_no=1, fingerprint=expected_fp, choice="reject", reason="synthetic"), "vote_conflict")
assert mgr.tool("next_event", timeout_seconds=1)["event"] is None
error(mgr.tool("proposal_read", proposal_id=999999), "proposal_unavailable")
mkey = "prop-" + uuid.uuid4().hex[:12]
made = mgr.tool("propose", request_key=mkey, kind="routine", production=False, summary="Synthetic proposal 2",
                body={"plan": "synthetic"}, deadline_seconds=3600)
assert mgr.tool("propose", request_key=mkey, kind="routine", production=False, summary="Synthetic proposal 2",
                body={"plan": "synthetic"}, deadline_seconds=3600) == made
error(mgr.tool("propose", request_key=mkey, kind="routine", production=False, summary="Other proposal", body={},
               deadline_seconds=3600), "request_conflict")
assert db(f"SELECT COUNT(*) FROM l0_vote WHERE proposal_id={pe['proposal_id']}") == "1"
db("DELETE FROM l0_decision_voter WHERE login_name='www-data'")
error(mgr.tool("propose", request_key="prop-" + uuid.uuid4().hex[:12], kind="routine", production=False,
               summary="Synthetic proposal", body={}, deadline_seconds=3600), "not_a_manager")
error(mgr.tool("proposal_read", proposal_id=pe["proposal_id"]), "proposal_unavailable")
db(f"INSERT INTO l0_decision_voter VALUES('www-data',{agent_id['www-data']})")
note("L0: the Codex manager's proposal reaches the Claude session as kind proposal; proposal_read, vote "
     "(fingerprint_mismatch retry, identical repeat, vote_conflict), propose (idempotent, request_conflict); without "
     "an L0 voter row the launch scope gives no right (not_a_manager, proposal_unavailable); state after one vote: "
     + vote["state"])

# ------------------------------------------------------------------ revocation: every tool and a waiting next_event
probe_task = core_task(agent_key["www-data"], "Synthetic probe task")
probe_prop = pe["proposal_id"]
TOOL_ARGS = {
    "pickup_ceo": lambda: {"task_id": probe_task},
    "pickup_public": lambda: {"task_id": probe_task},
    "reply_public": lambda: {"task_id": probe_task, "reply": "Synthetic probe"},
    "next_event": lambda: {"timeout_seconds": 0},
    "inbox": lambda: {},
    "read": lambda: {"task_id": probe_task},
    "claim": lambda: {"task_id": probe_task, "version": 1, "request_key": rk()},
    "heartbeat": lambda: {"task_id": probe_task, "version": 1, "epoch": 1, "request_key": rk()},
    "submit": lambda: {"task_id": probe_task, "version": 1, "epoch": 1, "evidence_ref": "test:probe", "request_key": rk()},
    "release": lambda: {"task_id": probe_task, "version": 1, "epoch": 1, "reason": "failed", "request_key": rk()},
    "ask_human": lambda: {"task_id": probe_task, "version": 1, "epoch": 1, "request_key": rk()},
    "review": lambda: {"task_id": probe_task, "version": 1, "verdict": "approve", "request_key": rk()},
    "create": lambda: {"thread_id": thread, "title": "Synthetic probe", "request_key": rk()},
    "assign": lambda: {"task_id": probe_task, "assignee": "agent-claude-worker", "version": 1, "request_key": rk()},
    "agents_available": lambda: {},
    "propose": lambda: {"request_key": rk(), "kind": "routine", "production": False, "summary": "Synthetic probe",
                        "body": {}, "deadline_seconds": 3600},
    "vote": lambda: {"proposal_id": probe_prop, "version_no": 1, "fingerprint": "0" * 64, "choice": "abstain",
                     "reason": "synthetic"},
    "proposal_read": lambda: {"proposal_id": probe_prop},
}
assert sorted(TOOL_ARGS) == sorted(names)


def sql_args(name, lease):
    """Placeholder arguments for a direct CALL of each granted routine as the manager login."""
    rest = {"mcp_lease_attach": f"{live['thread']},'{live['cid']}',1", "mcp_wait_head": "", "mcp_task_inbox": "",
            "mcp_task_read": f"{probe_task}", "mcp_next_event": "0,0,0,0", "mcp_presence_beat": "0",
            "mcp_task_claim": f"{probe_task},1,'{rk()}'", "mcp_task_heartbeat": f"{probe_task},1,1,'{rk()}',NULL",
            "mcp_task_submit": f"{probe_task},1,1,'{rk()}','test:probe'",
            "mcp_task_release": f"{probe_task},1,1,'{rk()}','failed',NULL", "mcp_task_ask_human": f"{probe_task},1,1,'{rk()}'",
            "mcp_task_review": f"{probe_task},1,'{rk()}','approve'",
            "mcp_task_create": f"'{rk()}',{thread},'Synthetic probe',NULL,'D2',NULL,0,1,NULL",
            "mcp_manager_assign": f"{probe_task},1,'{rk()}','agent-claude-worker'", "mcp_agents_available": "NULL",
            "mcp_l0_propose": f"'{rk()}','{{}}',3600", "mcp_l0_vote": f"{probe_prop},1,'{'0' * 64}','abstain','synthetic'",
            "mcp_proposal_read": f"{probe_prop}"}[name]
    return f"'{lease}'" + ("," + rest if rest else "")


def revoke(kind):
    if kind == "generation":
        claude_generation()
    elif kind == "epoch":
        reset_epoch()
    elif kind == "membership":
        membership(False)
    elif kind == "superseded":
        return launch()["lease"]
    return None


def restore(kind):
    if kind == "membership":
        membership(True)


mgr.close()
for kind in ("generation", "epoch", "membership", "superseded"):
    scope = launch()
    clients = {name: Client("www-data", scope) for name in names}
    for name, client in clients.items():
        client.init()
        assert "_error" not in client.tool("inbox"), (kind, name)     # attached and serving; presence beat done
    waiting = Client("www-data", scope)
    waiting.init()
    while waiting.tool("next_event", timeout_seconds=0)["event"] is not None:
        pass
    result.clear()
    wait_thread = threading.Thread(target=waiter, args=(waiting, 60))
    wait_thread.start()
    time.sleep(1.0)
    revoke(kind)
    code = "session_superseded" if kind == "superseded" else "scope_revoked"
    t0 = time.monotonic()
    wait_thread.join(10)
    wait_took = time.monotonic() - t0
    error(result["reply"], code)
    assert waiting.ended() == 3 and wait_took < 2.5, (kind, wait_took)
    for name, client in clients.items():
        error(client.tool(name, **TOOL_ARGS[name]()), code)
        assert client.ended() == 3, (kind, name)
        assert b"scope_ended:" + code.encode() in client.proc.stderr.read(), (kind, name)
    for name in nexus_mcp.MANAGER_PROCEDURES:
        text = db_error(f"CALL {name}({sql_args(name, scope['lease'])})", "www-data")
        assert code in text, (kind, name, text)
    expected_state = "superseded" if kind == "superseded" else "revoked"
    assert lease_state(scope["lease"]) == expected_state, (kind, lease_state(scope["lease"]))
    restore(kind)
    assert launch() is not None
    note("revocation by %s: a waiting next_event -> %s after its next wake-up (%.2f s) and every one of the exposed tools "
         "-> %s, each server ends (exit 3); a direct CALL of each of the %d granted routines with the old lease -> %s; "
         "lease state %s" % (kind, code, wait_took, code, len(nexus_mcp.MANAGER_PROCEDURES), code, expected_state))

# Idle expiry of an attached lease (no tool call for 8 hours).
idle_scope = launch()
idle_client = Client("www-data", idle_scope)
idle_client.init()
db(f"UPDATE mcp_launch_lease SET seen_at=UTC_TIMESTAMP(6)-INTERVAL 9 HOUR WHERE lease_uuid='{idle_scope['lease']}'")
error(idle_client.tool("inbox"), "scope_revoked")
assert idle_client.ended() == 3 and lease_state(idle_scope["lease"]) == "expired"
note("an attached lease without a tool call for 8 hours expires: the next call -> scope_revoked and the server ends")

# ------------------------------------------------------------------ cost of an empty wait (60 s)
idle = session()
while idle.tool("next_event", timeout_seconds=0)["event"] is not None:
    pass
before = int(db("SHOW GLOBAL STATUS LIKE 'Questions'").split("\t")[1])
started = time.monotonic()
idle_reply = idle.tool("next_event", timeout=90, timeout_seconds=60)
waited = time.monotonic() - started
after = int(db("SHOW GLOBAL STATUS LIKE 'Questions'").split("\t")[1])
assert idle_reply["event"] is None
queries = after - before - 1          # the first SHOW STATUS counts itself only after it ran
print("idle_queries_60s=%d waited=%.1f" % (queries, waited), flush=True)
assert queries <= 60, queries
idle.close()
note("next_event: an empty 60 s wait made %d client statements (MariaDB Questions, all sessions; <= 60), each "
     "poll checks the lease" % queries)

# ------------------------------------------------------------------ manager_mcp_config
cfg_dir = "/tmp/nexus-mcp-profile-%s" % uuid.uuid4().hex
subprocess.run(["install", "-d", "-o", "www-data", "-m", "0700", cfg_dir], check=True)
runs = [subprocess.run(["runuser", "-u", "www-data", "--", sys.executable, "-I", "-B", CONFIG, "--profile", cfg_dir,
                        "--server", SERVER, "--socket", socket], capture_output=True, text=True) for _ in range(2)]
assert [r.stderr for r in runs] == ["written\n", "unchanged\n"] and runs[0].stdout == runs[1].stdout, runs
written = runs[0].stdout.strip()
mode = oct(os.stat(written).st_mode & 0o777)
data = json.loads(Path(written).read_text())
server_cfg = data["mcpServers"]["nexus"]
assert mode == "0o600" and server_cfg["env"] == {"NEXUS_LEASE_SESSION": "${NEXUS_LEASE_SESSION}"} and server_cfg["timeout"] == 150000
assert not re.search(r"(?i)pass|secret|token|key|vault", json.dumps(data)), data
as_root = subprocess.run([sys.executable, "-I", "-B", CONFIG, "--profile", cfg_dir + "-root"], capture_output=True, text=True)
assert as_root.returncode == 2 and as_root.stderr == "refused_root\n", as_root
subprocess.run(["rm", "-rf", "--", cfg_dir], check=True)
note("manager_mcp_config: writes <profile>/nexus/mcp.json 0600 as the manager, unchanged on repeat, no secret, refuses root")

# ------------------------------------------------------------------ the launcher client (optional copy)
client_file = os.environ.get("NEXUS_SCOPE_CLIENT")
if client_file:
    work = Path(tempfile.mkdtemp(prefix="nexus-scope-"))
    for source in (client_file, ROOT / "foundation/nexus_mcp.py", ROOT / "foundation/manager_mcp_config.py",
                   ROOT / "foundation/l0_decisions.py"):
        shutil.copyfile(source, work / Path(source).name)
    work.chmod(0o755)
    for item in work.iterdir():
        item.chmod(0o644)
    probe = ("import json,sys\nsys.path[:0]=[sys.argv[1]]\nimport claude_manager_scope as b\nb.SOCKET=sys.argv[2]\n"
             "s=b.read_scope()\nprint(json.dumps(None if s is None else [list(s),b.arguments(s)]))\n")

    def read_scope(user="www-data"):
        out = subprocess.run(["runuser", "-u", user, "--", "/usr/bin/python3", "-I", "-B", "-c", probe, str(work), socket],
                             capture_output=True, text=True, timeout=30)
        assert out.returncode == 0, out
        return json.loads(out.stdout)

    got = read_scope()
    assert got is not None, "client found no scope"
    (thr, generation, epoch, lease), argv = got
    assert (thr, generation, epoch) == (live["thread"], live["cid"],
                                        int(db(f"SELECT epoch FROM manager_thread_epoch WHERE thread_id={live['thread']}")))
    assert argv[:2] == ["--strict-mcp-config", "--mcp-config"] and argv[3:] == ["--permission-mode", "default"], argv
    server_cfg = json.loads(argv[2])["mcpServers"]["nexus"]
    assert server_cfg["env"]["NEXUS_LEASE_SESSION"] == lease and lease_state(lease) == "issued"
    assert server_cfg["args"][-6:] == ["--expect-thread", str(thr), "--expect-generation", generation, "--expect-epoch", str(epoch)]
    launched = subprocess.Popen(["runuser", "-u", "www-data", "--", "env", "-i", "PATH=/usr/bin:/bin",
                                 "NEXUS_LEASE_SESSION=" + lease, server_cfg["command"], *server_cfg["args"]],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}),
             json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
             json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
             json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "inbox", "arguments": {}}})]
    launched.stdin.write(("\n".join(lines) + "\n").encode())
    launched.stdin.flush()
    replies = [json.loads(launched.stdout.readline()) for _ in range(3)]
    launched.stdin.close()
    launched.wait(10)
    assert sorted(r["id"] for r in replies) == [1, 2, 3], replies
    replies.sort(key=lambda r: r["id"])
    assert [tool["name"] for tool in replies[1]["result"]["tools"]] == names, replies
    assert not replies[2]["result"].get("isError") and lease_state(lease) == "active", replies[2]
    wrong = list(server_cfg["args"])
    wrong[-1] = str(epoch + 1)
    got2 = read_scope()
    refused = subprocess.run(["runuser", "-u", "www-data", "--", "env", "-i", "PATH=/usr/bin:/bin",
                              "NEXUS_LEASE_SESSION=" + got2[0][3], server_cfg["command"], *wrong],
                             input=("\n".join(lines) + "\n").encode(), capture_output=True, timeout=30)
    assert refused.returncode == 3 and refused.stdout == b"" and refused.stderr == b"scope_refused:scope_mismatch\n", refused
    assert lease_state(lease) == "superseded" and lease_state(got2[0][3]) == "issued"
    assert read_scope("backup") is None and read_scope("man") is None and read_scope("irc") is None
    shutil.rmtree(work)
    note("launcher client claude_manager_scope.py: as the manager it gets (thread, generation, epoch, lease) from "
         "mcp_claude_launch_scope and its fixed strict arguments (--permission-mode default); the server it starts "
         "attaches and serves the expected tool registry; a changed --expect-epoch is refused before tools (exit 3, no output); "
         "the Codex manager, a worker and an account without grants get no scope")
else:
    print("skip launcher client: NEXUS_SCOPE_CLIENT not set", flush=True)

print("PASS nexus-mcp: %d checks" % len(checks), flush=True)
