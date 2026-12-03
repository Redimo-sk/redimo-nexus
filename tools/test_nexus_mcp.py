#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only inside tools/test-manager-bootstrap.sh nexus-mcp, against its private socket.

The MCP server foundation/nexus_mcp.py runs as local OS accounts over stdio; the database login
is that account (unix_socket). www-data is the manager of provider claude, backup the manager of
provider codex, man a bound agent that is not a manager, irc an account without grants. The
manager binding is an administrator fixture (the contract for the setup guide). Synthetic data
only; no provider is called.
"""
import json
import os
import queue
import re
import signal
import subprocess
import sys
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
checks = []


def note(text):
    checks.append(text)
    print("ok", text, flush=True)


def db(statement, user="root"):
    cmd = [prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket, "--user=" + user,
           "--batch", "--skip-column-names", "--default-character-set=utf8mb4", "nexus"]
    if user != "root":
        cmd = ["runuser", "-u", user, "--", "env", "LD_LIBRARY_PATH=" + os.environ.get("LD_LIBRARY_PATH", ""), *cmd]
    result = subprocess.run(cmd, input=statement, text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, (statement[:200], result.stderr)
    return result.stdout.strip()


class Client:
    """One server process as an OS account, driven line by line over its stdio."""

    def __init__(self, user, session=None, env=None):
        self.session = session or str(uuid.uuid4())
        cmd = ["runuser", "-u", user, "--", "env", "-i", "PATH=/usr/bin:/bin", "NEXUS_LEASE_SESSION=" + self.session,
               *(env or []), sys.executable, "-I", "-B", SERVER, "--socket", socket]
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

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.close()
            self.proc.wait(5)


def error(body, code):
    assert body.get("_error") == code, (code, body)


def rk():
    """A fresh request_key, as a model chooses one for each new action."""
    return "k-" + uuid.uuid4().hex[:20]


def db_denied(statement, user):
    """The statement fails for the login with ER_PROCACCESS_DENIED_ERROR (1370)."""
    cmd = [prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket, "--user=" + user,
           "--batch", "--skip-column-names", "nexus"]
    cmd = ["runuser", "-u", user, "--", "env", "LD_LIBRARY_PATH=" + os.environ.get("LD_LIBRARY_PATH", ""), *cmd]
    result = subprocess.run(cmd, input=statement, text=True, capture_output=True, timeout=60)
    return result.returncode != 0 and "ERROR 1370" in result.stderr


# ------------------------------------------------------------------ fixture (administrator)
thread = int(db("SELECT id FROM owner_thread WHERE thread_key='first'"))
db("CALL owner_change_setup_roster(UUID(),(SELECT revision FROM owner_console_setup),'managers','2','[\"claude\",\"codex\"]')")
db("CALL readiness_bind_selected_managers()")
MANAGERS = {"www-data": "claude", "backup": "codex"}
agent_key = {}
for login, provider in MANAGERS.items():
    aid = db(f"SELECT i.agent_id FROM owner_manager_identity i JOIN provider p ON p.id=i.provider_id WHERE p.provider_key='{provider}'")
    agent_key[login] = db(f"SELECT agent_key FROM agent WHERE id={aid}")
    # Setup-guide contract: trust D2, login, grants, binding without a wake channel, scope, L0 voter.
    db(f"UPDATE agent SET trust_level_code='D2' WHERE id={aid}")
    db(f"CREATE USER IF NOT EXISTS '{login}'@'localhost' IDENTIFIED VIA unix_socket;"
       + ";".join(nexus_mcp.manager_grant_statements(login)))
    db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES('{login}',{aid},NULL,UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE)")
    db(f"INSERT INTO task_agent_scope VALUES({aid},{thread})")
    db(f"INSERT INTO l0_decision_voter VALUES('{login}',{aid})")
db("INSERT INTO agent(agent_key,display_name,agent_kind,model_family,trust_level_code,status,source,created_by) "
   "VALUES('agent-worker','Synthetic worker','worker','openai','D2','active','test','test')")
agent_key["man"] = "agent-worker"
db("CREATE USER IF NOT EXISTS 'man'@'localhost' IDENTIFIED VIA unix_socket;" + ";".join(nexus_mcp.manager_grant_statements("man")))
db("INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) SELECT 'man',id,NULL,"
   "UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE FROM agent WHERE agent_key='agent-worker'")
db(f"INSERT INTO task_agent_scope SELECT id,{thread} FROM agent WHERE agent_key='agent-worker'")
db("CREATE USER IF NOT EXISTS 'irc'@'localhost' IDENTIFIED VIA unix_socket")
# A second thread outside every manager's scope.
db("INSERT INTO owner_thread(thread_key,owner_id,title) SELECT 'synthetic-other',owner_id,'Synthetic other' FROM owner_thread WHERE id=%d" % thread)
other_thread = int(db("SELECT id FROM owner_thread WHERE thread_key='synthetic-other'"))
assert db("SELECT COUNT(*) FROM l0_roster") == "2"
n = 0

# Least privilege (M5): no manager login holds EXECUTE on agent_task_cancel, agent_task_inbox or
# agent_task_read, neither directly nor through its default role.
HIDDEN = {"agent_task_cancel": "1,1,'synthetic-key-01'", "agent_task_inbox": "", "agent_task_read": "1"}
assert not any(name in " ".join(nexus_mcp.manager_grant_statements("www-data")) for name in HIDDEN)
assert db("SELECT COUNT(*) FROM mysql.procs_priv WHERE User IN ('www-data','backup','man') AND Routine_name IN "
          "('agent_task_cancel','agent_task_inbox','agent_task_read')") == "0"
for login in ("www-data", "backup", "man"):
    for name, call_args in HIDDEN.items():
        assert db_denied(f"CALL {name}({call_args})", login), (login, name)
note("grants: manager logins have no EXECUTE on agent_task_cancel, agent_task_inbox or agent_task_read "
     "(mysql.procs_priv = 0; CALL as each login -> 1370)")


def core_task(assignee=None, title=None, scope=None, review=False):
    global n
    n += 1
    out = db(f"CALL task_core_create('fixture-{uuid.uuid4().hex}',{scope or thread},'{title or 'Synthetic task %d' % n}',"
             f"NULL,{repr(assignee) if assignee else 'NULL'},{int(review)},0)")
    return int(out.split("\t")[0])


def chain_ok():
    return db("""SELECT COUNT(*) FROM task_event e LEFT JOIN task_event p ON p.task_id=e.task_id AND p.seq=e.seq-1
WHERE NOT(e.prev_hash<=>p.hash) OR (e.seq>1 AND p.task_id IS NULL) OR (e.seq=1 AND e.prev_hash IS NOT NULL)
 OR BINARY e.hash<>BINARY task_event_digest(e.task_id,e.seq,e.event_type,e.from_state,e.to_state,e.actor_type,
 e.actor_ref,e.agent_id,e.idempotency_key,e.payload_json,e.row_version,e.lease_epoch,e.occurred_at,e.prev_hash)""") == "0"


# ------------------------------------------------------------------ protocol
root = subprocess.run([sys.executable, "-I", "-B", SERVER, "--socket", socket], input=b"", capture_output=True, timeout=10)
assert root.returncode == 2 and root.stderr == b"refused_root\n" and root.stdout == b"", root
note("protocol: refuses to run as UID 0 (exit 2, fixed code, no output)")

c = Client("www-data")
early = c.request("tools/list")
assert early["error"]["code"] == -32600, early
assert c.request("ping")["result"] == {}
reply = c.init("2025-06-18")
assert reply["result"]["protocolVersion"] == "2025-06-18" and reply["result"]["serverInfo"]["name"] == "nexus", reply
assert reply["result"]["capabilities"] == {"tools": {"listChanged": False}}
assert c.request("ping")["result"] == {}      # the initialized notification got no response
tools = c.request("tools/list")["result"]["tools"]
names = [t["name"] for t in tools]
assert names == ["next_event", "inbox", "read", "claim", "heartbeat", "submit", "release", "ask_human", "review",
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
    other = Client("www-data")
    got = other.request("initialize", {"protocolVersion": asked, "capabilities": {}})["result"]["protocolVersion"]
    assert got == "2025-11-25", (asked, got)
    other.close()
old = Client("www-data")
old.init("2024-11-05")
reply = old.request("tools/call", {"name": "inbox", "arguments": {}})["result"]
assert "structuredContent" not in reply and not reply.get("isError"), reply
old.close()
note("protocol: initialize negotiates 2025-06-18 and 2024-11-05, unknown/newer/missing -> 2025-11-25; "
     "notifications get no response; tools/list = 15 tools; ping; -32700, -32600 (version, batch, id type, before "
     "initialize), -32601, -32602 (tool, missing, type, extra, pattern, cursor); request_key is required "
     "by the schema of claim, heartbeat, submit, release, ask_human, review, assign, create and propose and a "
     "call without it -> -32602 (vote keeps its natural key)")

# ------------------------------------------------------------------ next_event: empty wait, hand-over, no repeat
mgr = Client("www-data")
mgr.init()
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


def waiter():
    result["reply"] = mgr.tool("next_event", timeout=60, timeout_seconds=30)
    result["at"] = time.monotonic()


thread_wait = threading.Thread(target=waiter)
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
assert db(f"SELECT COUNT(*) FROM task_assignment WHERE task_id={t1} AND lease_epoch IS NOT NULL") == "1"
assert chain_ok()
note("tools: inbox, read, claim, heartbeat (+progress), submit as www-data over unix_socket; path " + path)
note("idempotency: the same request_key repeats claim/heartbeat/submit with the identical result; stale version -> version_conflict")

# Concurrent claims of one task from two sessions of the same manager: one lease.
t2 = core_task(agent_key["www-data"])
s1, s2 = Client("www-data"), Client("www-data")
s1.init()
s2.init()
for s in (s1, s2):
    s.tool("read", task_id=t2)
with ThreadPoolExecutor(2) as pool:
    outcomes = list(pool.map(lambda s: s.tool("claim", task_id=t2, request_key=rk()), (s1, s2)))
codes = sorted(o.get("_error", o.get("state")) for o in outcomes)
assert codes in (["claimed", "lease_lost"], ["claimed", "version_conflict"]), outcomes
assert db(f"SELECT CONCAT(COUNT(*),':',MAX(lease_epoch)) FROM task_assignment WHERE task_id={t2} AND lease_epoch IS NOT NULL") == "1:1"
holder = s1 if "state" in outcomes[0] else s2
loser = s2 if holder is s1 else s1
error(loser.tool("heartbeat", task_id=t2, version=int(db(f"SELECT row_version FROM task WHERE id={t2}")), epoch=1,
                request_key=rk()), "lease_lost")
rel = holder.tool("release", task_id=t2, reason="handoff", request_key=rk())
assert rel["state"] == "ready", rel
s1.close()
s2.close()
note("idempotency: two concurrent claims from two sessions -> one lease (%s); the other session's heartbeat -> lease_lost; release handoff -> ready" % ",".join(codes))

# ------------------------------------------------------------------ rights
worker = Client("man")
worker.init()
error(worker.tool("assign", task_id=t2, assignee=agent_key["man"], version=1, request_key=rk()), "not_a_manager")
nogrant = Client("irc")
nogrant.init()
error(nogrant.tool("assign", task_id=t2, assignee=agent_key["man"], version=1, request_key=rk()), "not_permitted")
error(nogrant.tool("next_event", timeout_seconds=5), "not_permitted")
nogrant.close()
foreign = core_task(agent_key["man"], "Synthetic foreign task")
outside = core_task(None, "Synthetic outside task", scope=other_thread)
error(mgr.tool("read", task_id=foreign), "scope_unavailable")
error(mgr.tool("read", task_id=outside), "scope_unavailable")
error(mgr.tool("claim", task_id=foreign, version=1, request_key=rk()), "scope_unavailable")
assert foreign not in [t["task_id"] for t in mgr.tool("inbox")["tasks"]]
assert mgr.tool("next_event", timeout_seconds=1)["event"] is None
assert worker.tool("next_event", timeout_seconds=2)["event"]["task"]["task_id"] == foreign
note("rights: a bound non-manager gets not_a_manager for assign; an account without grants gets not_permitted; "
     "a manager neither reads, claims, lists nor receives another agent's task or a task outside its threads")

# ------------------------------------------------------------------ manager: agents_available, create, assign
agents = mgr.tool("agents_available", thread_id=thread)["agents"]
keys = {a["agent_key"]: a for a in agents}
assert set(keys) == {agent_key["www-data"], agent_key["backup"], "agent-worker"}, keys
assert keys[agent_key["www-data"]]["self"] and keys["agent-worker"]["model_family"] == "openai"
assert keys[agent_key["www-data"]]["model_family"] == "anthropic"
assert keys["agent-worker"]["availability"] == "unknown" and keys["agent-worker"]["active_tasks"] == 0
assert keys["agent-worker"]["free"] is False, keys["agent-worker"]
error(mgr.tool("agents_available", thread_id=other_thread), "scope_unavailable")
# Readiness of the codex manager (administrator fixture): fresh/stale/unauthenticated/busy reports and an active task.
codex_aid = db(f"SELECT id FROM agent WHERE agent_key='{agent_key['backup']}'")
conn_id = str(uuid.uuid4())
db(f"""SET foreign_key_checks=0;
INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows)
VALUES('{conn_id}',{codex_aid},1,1,'synthetic','subscription','synthetic','five_hour');
INSERT INTO readiness_selected VALUES({codex_aid},'{conn_id}');
INSERT INTO readiness_report VALUES('{conn_id}',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL);
SET foreign_key_checks=1""")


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
    db(f"UPDATE readiness_report SET {change} WHERE connection_id='{conn_id}'")
    entry = codex_entry(thread_id=thread)
    assert entry["availability"] == label and entry["free"] is False, (label, entry)
db(f"UPDATE readiness_report SET measured_at=UTC_TIMESTAMP(3),availability='ready' WHERE connection_id='{conn_id}'")
assert codex_entry(thread_id=thread)["free"] is True
busy_task = core_task(agent_key["backup"], "Synthetic codex task")
bk = Client("backup")
bk.init()
bk.tool("read", task_id=busy_task)
assert bk.tool("claim", task_id=busy_task, request_key=rk())["state"] == "claimed"
active = codex_entry(thread_id=thread)
assert active["availability"] == "ready" and active["active_tasks"] == 1 and active["free"] is False, active
assert bk.tool("release", task_id=busy_task, reason="handoff", request_key=rk())["state"] == "ready"
assert codex_entry(thread_id=thread)["free"] is True
db(f"UPDATE readiness_report SET measured_at=UTC_TIMESTAMP(3)-INTERVAL 1 HOUR WHERE connection_id='{conn_id}'")
bk.close()
note("agents_available: free only for a fresh authenticated 'ready' report and no active task; unknown (no report), "
     "stale, unauthenticated, busy, offline and ready with a claimed task are never free")
sub = mgr.tool("create", thread_id=thread, title="Synthetic subtask", request_key="create-key-001", description="Synthetic text")
assert sub["state"] == "ready" and mgr.tool("create", thread_id=thread, title="Synthetic subtask", request_key="create-key-001") == sub
error(mgr.tool("create", thread_id=thread, title="Other title", request_key="create-key-001"), "request_conflict")
assert db(f"SELECT CONCAT(origin,':',idempotency_key) FROM task WHERE id={sub['task_id']}") == "manager:agent:mcp:create-key-001"
asg = mgr.tool("assign", task_id=sub["task_id"], assignee="agent-worker", version=sub["row_version"], request_key="assign-key-001")
assert asg["state"] == "assigned", asg
assert mgr.tool("assign", task_id=sub["task_id"], assignee="agent-worker", version=sub["row_version"], request_key="assign-key-001") == asg
error(mgr.tool("assign", task_id=sub["task_id"], assignee="agent-worker", version=sub["row_version"], request_key=rk()),
      "version_conflict")
assert db(f"SELECT actor_ref FROM task_event WHERE task_id={sub['task_id']} AND event_type='assigned'") == "www-data@localhost"
ev = worker.tool("next_event", timeout_seconds=5)["event"]
assert ev["kind"] == "task" and ev["task"]["task_id"] == sub["task_id"] and ev["task"]["description"] == "Synthetic text", ev
note("manager: agents_available lists bound agents with family and availability; create (idempotent, request_conflict) "
     "and assign (manager:mcp key, idempotent, version_conflict); the assignee receives it through next_event")

# Review by another model family, and ask_human.
rt = core_task("agent-worker", "Synthetic reviewed task", review=True)
for step in (lambda: worker.tool("next_event", timeout_seconds=2), lambda: worker.tool("claim", task_id=rt, request_key=rk()),
             lambda: worker.tool("heartbeat", task_id=rt, request_key=rk())):
    step()
sub_r = worker.tool("submit", task_id=rt, evidence_ref="test:review-evidence", request_key=rk())
assert sub_r["state"] == "in_review", sub_r
rev_event = mgr.tool("next_event", timeout_seconds=5)["event"]
assert rev_event["kind"] == "review" and rev_event["task"]["task_id"] == rt, rev_event
approved = mgr.tool("review", task_id=rt, verdict="approve", request_key=rk())
assert approved["state"] == "done", approved
ask = core_task(agent_key["www-data"])
mgr.tool("next_event", timeout_seconds=2)
mgr.tool("claim", task_id=ask, request_key=rk())
mgr.tool("heartbeat", task_id=ask, request_key=rk())
asked = mgr.tool("ask_human", task_id=ask, request_key=rk())
assert asked["state"] == "waiting_human", asked
note("tools: review by another family (next_event kind review, approve -> done) and ask_human -> waiting_human")

# ------------------------------------------------------------------ content rule: chat task with a marker
marker = "SYNTHMARK" + uuid.uuid4().hex
first_line = "Synthetic first line " + marker
body = first_line + "\nSynthetic second line " + marker
rid = str(uuid.uuid4())
db(f"CALL owner_post_files({thread},'{rid}','{body}',JSON_ARRAY())", "nobody")
msg = int(db(f"SELECT id FROM owner_message WHERE request_id='{rid}'"))
db(f"INSERT INTO owner_message_recipient SELECT {msg},id FROM provider WHERE provider_key='claude'")
created = db(f"CALL owner_task_create('{rid}',{thread},{msg},NULL,'{agent_key['www-data']}',0,1)", "nobody")
chat_task = int(created.split("\t")[0])
assert db(f"SELECT INSTR(title,'{marker}')>0 FROM task WHERE id={chat_task}") == "1"
# A valid reviewed export for the same message exists (administrator fixture); it must not be used.
db(f"""SET foreign_key_checks=0;
INSERT INTO manager_export_review(message_id,project_id,connection_id,db_login,policy_revision,source_sha256,export_text,export_sha256,valid_until)
VALUES({msg},1,'{uuid.uuid4()}','www-data','synthetic',SHA2((SELECT body FROM owner_message WHERE id={msg}),256),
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
# Another owner message in the thread, without a task: no event at all.
rid2 = str(uuid.uuid4())
db(f"CALL owner_post_files({thread},'{rid2}','Synthetic plain message {marker}',JSON_ARRAY())", "nobody")
assert mgr.tool("next_event", timeout_seconds=1)["event"] is None
# Every one of the 15 tools once on or around the chat task, successes and errors alike.
used = ["next_event"]


def through(name, **arguments):
    used.append(name)
    got = mgr.tool(name, **arguments)
    outputs.append(json.dumps(got))
    return got


through("inbox")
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
assert "_error" in through("assign", task_id=chat_task, assignee="agent-worker", version=1, request_key=rk())
through("create", thread_id=thread, title="Synthetic follow-up", request_key=rk())
through("agents_available", thread_id=thread)
chat_prop = through("propose", request_key=rk(), kind="routine", production=False, summary="Synthetic chat proposal",
                    body={"plan": "synthetic"}, deadline_seconds=3600)
through("proposal_read", proposal_id=chat_prop["proposal_id"])
assert "_error" in through("vote", proposal_id=chat_prop["proposal_id"], version_no=1, fingerprint="0" * 64,
                           choice="approve", reason="synthetic")
# A valid vote, so that the proposal is no longer an open event for this manager.
assert "_error" not in through("vote", proposal_id=chat_prop["proposal_id"], version_no=1,
                               fingerprint=chat_prop["fingerprint"], choice="abstain", reason="synthetic")
assert sorted(set(used)) == sorted(names), sorted(set(names) - set(used))
raw = "".join(outputs) + "".join(line.decode() for line in mgr.log)
assert marker not in raw and "Synthetic first line" not in raw and "Synthetic second line" not in raw
note("content: chat task with a marker in the body and the derived title, and a valid export -> next_event (task "
     "only, no message event), all 15 tools and their errors (%d calls) return no marker or title; a plain owner "
     "message gives no event" % len(used))

routines = db("SELECT ROUTINE_NAME,REPLACE(TO_BASE64(ROUTINE_DEFINITION),CHAR(10),'') FROM information_schema.ROUTINES "
              "WHERE ROUTINE_SCHEMA='nexus' AND (ROUTINE_NAME LIKE 'mcp\\_%' OR ROUTINE_NAME='task_core_agent_presence')"
              ).splitlines()
import base64  # noqa: E402
bodies = {line.split("\t")[0]: base64.b64decode(line.split("\t")[1]).decode() for line in routines}
bodies["mcp_event_head"] = db("SELECT REPLACE(VIEW_DEFINITION,CHAR(10),' ') FROM information_schema.VIEWS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='mcp_event_head'")
assert set(bodies) >= {"mcp_identity", "mcp_task_inbox", "mcp_task_read", "mcp_next_event", "mcp_presence_beat",
                       "mcp_manager_assign", "mcp_agents_available", "mcp_event_head", "task_core_agent_presence"}, sorted(bodies)
for name, text in bodies.items():
    low = text.lower()
    for word in ("owner_message", "body", "agent_task_read", "agent_task_inbox", "manager_export_review", "export_text",
                 "owner_manager_export_candidate", "task_message_"):
        assert word not in low, (name, word)
    stripped = re.sub(r"if\(`?t`?\.`?message_id`? is null,`?t`?\.`?(title|description)`?,null\)", "", low)
    assert not re.search(r"\b(title|description)\b", re.sub(r"as `?(title|description)`?", "", stripped)), name
note("content: the text of %d routines (mcp_*, task_core_agent_presence) and the head view names no owner_message, "
     "body, agent_task_read/inbox, export; title/description only inside IF(t.message_id IS NULL, ..., NULL)" % len(bodies))

# ------------------------------------------------------------------ next_event: cancel, EOF, signals, revoked binding
cn = Client("www-data")
cn.init()
cn.send({"jsonrpc": "2.0", "id": 77, "method": "tools/call", "params": {"name": "next_event", "arguments": {"timeout_seconds": 30}}})
time.sleep(1.0)
cn.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 77, "reason": "test"}})
t0 = time.monotonic()
reply = cn.request("ping", timeout=5)
assert reply["result"] == {} and time.monotonic() - t0 < 1.0, reply
try:
    late = cn.recv(timeout=3)
    raise AssertionError(("response to a cancelled request", late))
except queue.Empty:
    pass
assert cn.tool("inbox")["tasks"] is not None
cn.close()
note("next_event: notifications/cancelled during a wait -> no response for that id; ping answers at once and the server keeps serving")

for how in ("eof", signal.SIGTERM, signal.SIGHUP):
    p = Client("www-data")
    p.init()
    p.send({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "next_event", "arguments": {"timeout_seconds": 60}}})
    time.sleep(1.0)
    t0 = time.monotonic()
    if how == "eof":
        p.proc.stdin.close()
    else:
        # Signal the server process itself (the child of runuser).
        child = int(Path(f"/proc/{p.proc.pid}/task/{p.proc.pid}/children").read_text().split()[0])
        os.kill(child, how)
    p.proc.wait(5)
    took = time.monotonic() - t0
    assert took < 2.0, (how, took)
    note("next_event: %s during a wait ends the process in %.2f s (< 2 s)" % ("EOF on stdin" if how == "eof" else how.name, took))

rv = Client("www-data")
rv.init()
db("UPDATE task_agent_binding SET valid_to=UTC_TIMESTAMP(6) WHERE login_name='www-data'")
t0 = time.monotonic()
error(rv.tool("next_event", timeout_seconds=60), "not_bound")
took = time.monotonic() - t0
assert took < 1.0, took
db("UPDATE task_agent_binding SET valid_to=NULL WHERE login_name='www-data'")
rv.close()
note("next_event: an ended binding (valid_to) -> not_bound in %.2f s, without waiting" % took)

presence = db("SELECT CONCAT(login_name,':',session_id) FROM task_agent_presence p JOIN agent a ON a.id=p.agent_id "
              f"WHERE a.agent_key='{agent_key['www-data']}'")
assert presence.startswith("www-data:"), presence
db("CREATE USER IF NOT EXISTS 'list'@'localhost' IDENTIFIED VIA unix_socket; GRANT nexus_task_core TO 'list'@'localhost';"
   "SET DEFAULT ROLE nexus_task_core FOR 'list'@'localhost'")
core_view = db("CALL task_core_agent_presence()", "list")
assert agent_key["www-data"] in core_view, core_view
note("heartbeat: a waiting session writes task_agent_presence; the core role reads it (task_core_agent_presence)")

# ------------------------------------------------------------------ L0: propose, next_event, read, vote
proposer = Client("www-data")
proposer.init()
voter = Client("backup")
voter.init()
while voter.tool("next_event", timeout_seconds=0)["event"] is not None:
    pass                                              # move the cursor past earlier proposals
pkey = "prop-" + uuid.uuid4().hex[:12]
made = proposer.tool("propose", request_key=pkey, kind="routine", production=False, summary="Synthetic proposal",
                     body={"plan": "synthetic", "steps": ["prepare", "apply"]}, deadline_seconds=3600)
assert proposer.tool("propose", request_key=pkey, kind="routine", production=False, summary="Synthetic proposal",
                     body={"plan": "synthetic", "steps": ["prepare", "apply"]}, deadline_seconds=3600) == made
expected_fp = l0_decisions.fingerprint(l0_decisions.canonical_content("routine", False, "Synthetic proposal",
                                                                     {"plan": "synthetic", "steps": ["prepare", "apply"]}))
if made.get("fingerprint") != expected_fp:
    proposer.proc.stdin.close()
    raise AssertionError((made, proposer.proc.stderr.read()))
assert made["version_no"] == 1, made
error(proposer.tool("propose", request_key=pkey, kind="routine", production=False, summary="Other proposal",
                    body={}, deadline_seconds=3600), "request_conflict")
pe = voter.tool("next_event", timeout_seconds=5)["event"]
assert pe["kind"] == "proposal" and pe["proposal_id"] == made["proposal_id"] and pe["fingerprint"] == expected_fp, pe
pr = voter.tool("proposal_read", proposal_id=made["proposal_id"])
assert pr["current_fingerprint"] == expected_fp and pr["state"] == "open", pr
bad = voter.tool("vote", proposal_id=made["proposal_id"], version_no=1, fingerprint="0" * 64, choice="approve", reason="synthetic")
assert bad == {"_error": "fingerprint_mismatch", "_retry": True}, bad
vote = voter.tool("vote", proposal_id=made["proposal_id"], version_no=1, fingerprint=expected_fp, choice="approve", reason="synthetic")
assert voter.tool("vote", proposal_id=made["proposal_id"], version_no=1, fingerprint=expected_fp, choice="approve", reason="synthetic") == vote
error(voter.tool("vote", proposal_id=made["proposal_id"], version_no=1, fingerprint=expected_fp, choice="reject", reason="synthetic"), "vote_conflict")
assert voter.tool("next_event", timeout_seconds=1)["event"] is None
error(worker.tool("propose", request_key="prop-" + uuid.uuid4().hex[:12], kind="routine", production=False,
                  summary="Synthetic proposal", body={}, deadline_seconds=3600), "not_a_manager")
error(voter.tool("proposal_read", proposal_id=999999), "proposal_unavailable")
assert db(f"SELECT COUNT(*) FROM l0_vote WHERE proposal_id={made['proposal_id']}") == "1"
note("L0: propose (idempotent key, request_conflict, fingerprint = l0_decisions), the other manager receives kind "
     "proposal through next_event, proposal_read, vote (fingerprint_mismatch retry, identical repeat, vote_conflict), "
     "non-voter propose -> not_a_manager; state after one vote: " + vote["state"])
proposer.close()
voter.close()
worker.close()
mgr.close()
assert marker not in mgr.proc.stderr.read().decode("utf-8", "replace")

# ------------------------------------------------------------------ cost of an empty wait (60 s)
idle = Client("www-data")
idle.init()
idle.tool("next_event", timeout_seconds=0)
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
note("next_event: an empty 60 s wait made %d queries (MariaDB Questions, all sessions; <= 60)" % queries)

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

print("PASS nexus-mcp: %d checks" % len(checks), flush=True)
