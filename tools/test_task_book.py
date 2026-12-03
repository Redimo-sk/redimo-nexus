#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only inside tools/test-manager-bootstrap.sh task-book|task-book-upgrade, against its private socket.

Synthetic data only. Agents are local OS accounts authenticated by unix_socket; a fake wake
adapter replaces every application. No provider is called.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
from task_book import AGENT_PROCEDURES, AgentTasks, CoreTasks, OwnerTasks, TaskBookError, grant_statements  # noqa: E402
from task_dispatcher import Dispatcher, Receipt, WakeAdapter, WakeTimeout  # noqa: E402

prefix, socket, mode = sys.argv[1:4]
SCHEMA = (ROOT / "foundation/task-book.sql").read_text()
K1_PROTECTION = (ROOT / "foundation/task-k1-message-protection.sql").read_text()
PROJECTION_SQL = (ROOT / "foundation/task-k1-message-protection.sql").read_text()
checks = []


def note(text):
    checks.append(text)
    print("ok", text, flush=True)


def mariadb(user, statement):
    cmd = [prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket,
           "--user=" + user, "--batch", "nexus"]
    if user != "root":
        cmd = ["runuser", "-u", user, "--", "env", "LD_LIBRARY_PATH=" + os.environ.get("LD_LIBRARY_PATH", ""), *cmd]
    return subprocess.run(cmd, input=statement, text=True, capture_output=True, timeout=60)


def db(statement, user="root", error=None):
    result = mariadb(user, statement)
    if error:
        assert result.returncode and error in result.stderr, (error, result.stderr)
        return None
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    return "\n".join(lines[1:]).strip() if lines else ""


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def executor(user):
    def call(procedure, args):
        assert re.fullmatch(r"[a-z_]+", procedure)
        result = mariadb(user, f"CALL {procedure}({','.join(literal(a) for a in args)});")
        if result.returncode:
            found = re.search(r"ERROR (\d+) \([0-9A-Z]+\)(?: at line \d+)?: (.*)", result.stderr)
            if found and found.group(1) == "1644":
                raise TaskBookError(found.group(2).strip())
            raise RuntimeError(result.stderr.strip())
        lines = result.stdout.splitlines()
        if not lines:
            return []
        header = lines[0].split("\t")
        rows = []
        for line in lines[1:]:
            values = [None if v == "NULL" else v for v in line.split("\t")]
            rows.append({k: (int(v) if v is not None and re.fullmatch(r"-?\d+", v) else v)
                         for k, v in zip(header, values)})
        return rows
    return call


def expect(code, fn, *args, **kwargs):
    before = counts()
    try:
        fn(*args, **kwargs)
    except TaskBookError as err:
        assert err.code == code, (code, err.code)
    else:
        raise AssertionError("expected " + code)
    # f) a rejected change leaves no task, event, request, assignment or outbox row
    assert counts() == before, (code, before, counts())


def counts():
    return db("SELECT CONCAT_WS(':',(SELECT COUNT(*) FROM task),(SELECT COUNT(*) FROM task_event),"
              "(SELECT COUNT(*) FROM task_request),(SELECT COUNT(*) FROM task_assignment),"
              "(SELECT COUNT(*) FROM task_outbox),(SELECT COUNT(*) FROM task_delivery),"
              "(SELECT COALESCE(SUM(row_version),0) FROM task))")


def row(tid):
    out = db(f"SELECT state,row_version,lease_epoch,COALESCE(assigned_agent_id,0),attempt_no FROM task WHERE id={tid}")
    state, version, epoch, agent, attempt = out.split("\t")
    return {"state": state, "row_version": int(version), "lease_epoch": int(epoch),
            "agent": int(agent), "attempt_no": int(attempt)}


def chain_ok():
    """Every event links to its predecessor's hash and its own digest recomputes."""
    return db("""SELECT COUNT(*) FROM task_event e LEFT JOIN task_event p ON p.task_id=e.task_id AND p.seq=e.seq-1
WHERE NOT(e.prev_hash<=>p.hash) OR (e.seq>1 AND p.task_id IS NULL) OR (e.seq=1 AND e.prev_hash IS NOT NULL)
 OR BINARY e.hash<>BINARY task_event_digest(e.task_id,e.seq,e.event_type,e.from_state,e.to_state,e.actor_type,
 e.actor_ref,e.agent_id,e.idempotency_key,e.payload_json,e.row_version,e.lease_epoch,e.occurred_at,e.prev_hash)""") == "0"


def expire(tid):
    db(f"UPDATE task SET lease_expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE id={tid}")


def uid():
    return str(uuid.uuid4())


def message_rid(mid):
    return db(f"SELECT request_id FROM owner_message WHERE id={mid}")


thread = int(db("SELECT id FROM owner_thread WHERE thread_key='first'"))
owner = OwnerTasks(executor("nobody"))

# ------------------------------------------------------------------ upgrade mode (criterion j)
if mode == "task-book-upgrade":
    assert db("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='nexus' AND table_name='task'") == "0"
    for key, val in (("managers", 1), ("nodes", 1), ("path", "'migration'")):
        db(f"CALL owner_change_setup(UUID(),(SELECT revision FROM owner_console_setup),'{key}',{val})")
    msg = int(db("SELECT MIN(id) FROM owner_message"))
    shadow_task = int(db(f"CALL owner_shadow_task_create('{uid()}',{thread},{msg})", "nobody"))
    # A message for two named providers whose shadow task a thread-only worker reported.
    db(f"CALL owner_post_files({thread},'{(apost := uid())}','Synthetic addressed shadow note',JSON_ARRAY())", "nobody")
    amsg = int(db(f"SELECT id FROM owner_message WHERE request_id='{apost}'"))
    db(f"INSERT INTO owner_message_recipient SELECT {amsg},id FROM provider WHERE provider_key IN ('codex','claude')")
    addressed_shadow = int(db(f"CALL owner_shadow_task_create('{uid()}',{thread},{amsg})", "nobody"))
    # Administrator fixture: the lease and report of a worker that had thread access only.
    db(f"UPDATE m3_task SET state='leased',lease_epoch=1,revision=revision+1 WHERE id={addressed_shadow}")
    db(f"UPDATE m3_task SET state='reported',evidence_sha256=REPEAT('b',64),revision=revision+1 WHERE id={addressed_shadow}")
    answered, sending = uid(), uid()
    for rid, provider, status, reply in ((answered, "codex", "answered", "'old synthetic reply'"),
                                         (sending, "claude", "sending", "NULL")):
        db(f"""INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,reply,handbook_revision,runtime_app)
SELECT '{rid}',{thread},id,1,UUID(),'{status}',{reply},1,'synthetic' FROM provider WHERE provider_key='{provider}'""")
    legacy = ("m3_task", "m3_task_event", "m3_outbox", "owner_migration_attempt", "owner_message")

    def snapshot():
        return db("CHECKSUM TABLE " + ",".join(legacy) + " EXTENDED")
    before, m3_counts = snapshot(), db("SELECT CONCAT((SELECT COUNT(*) FROM m3_task),':',(SELECT COUNT(*) FROM m3_task_event))")
    assert m3_counts.startswith("4:"), m3_counts
    # Upgrade to this release through the manifest runner, as an administrator would.
    import nexus_migrate  # noqa: E402
    foundation = Path(socket).parent / "registered-task-book-release"
    release = nexus_migrate.sha256((foundation / "SHA256SUMS").read_bytes())
    runner = [sys.executable, "-I", "-B", str(foundation / "nexus_migrate.py"), "apply", "--socket", socket,
              "--release", release, "--client", prefix + "/bin/mariadb"]
    units = nexus_migrate.load_manifest(foundation)[0]["units"]
    files = [u["file"] for u in units]
    contract = units[files.index("m3-task-recipient-scope.sql")]
    book = units[files.index("task-book.sql")]
    registry = nexus_migrate.Database(socket, prefix + "/bin/mariadb")
    assert not {u["id"] for u in units[contract["seq"] - 1:]} & set(nexus_migrate.register(registry))
    refused = subprocess.run(runner, capture_output=True, text=True)
    assert refused.returncode == 1 and "requires a separately approved fenced upgrade" in refused.stderr, refused.stderr
    assert snapshot() == before
    # Stand-in for the separately approved fenced transition of the recipient contract (writers
    # stopped): it applies and records that unit only. The runner then applies the task book.
    started = time.time()
    for unit in units[contract["seq"] - 1:book["seq"] - 1]:
        registry.apply_file(foundation / unit["file"])
        nexus_migrate.record(registry, unit, "applied", release, started, time.time())
    upgraded = subprocess.run(runner, capture_output=True, text=True)
    assert upgraded.returncode == 0, upgraded.stderr
    assert upgraded.stdout.startswith("applied ") and book["id"] in upgraded.stdout.split(), upgraded.stdout
    assert db(f"SELECT state FROM schema_migration WHERE unit_id='{book['id']}'") == "applied"
    assert db("SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='nexus' "
              "AND TRIGGER_NAME IN ('m3_shadow_recipient_scope','task_book_plan_insert','task_book_plan_update')") == "3"
    assert snapshot() == before and db("SELECT COUNT(*) FROM task") == "5"
    imported = db(f"SELECT state FROM task WHERE legacy_source='m3_task' AND legacy_id='{shadow_task}' AND message_id={msg}")
    assert imported == "waiting_human", imported
    assert db(f"""SELECT state,evidence_ref=CONCAT('sha256:',SHA2('old synthetic reply',256)) FROM task
WHERE idempotency_key='plan:{answered}'""") == "done\t1"
    assert db(f"SELECT state FROM task WHERE idempotency_key='plan:{sending}'") == "unknown_result"
    # The addressed report is not proven delivery: one task per named provider, the owner decides.
    got = db(f"""SELECT GROUP_CONCAT(CONCAT_WS(',',p.provider_key,t.state,t.evidence_ref,t.idempotency_key=CONCAT('import:m3:',
{addressed_shadow},':',p.id)) ORDER BY p.provider_key SEPARATOR ';') AS r FROM task t JOIN provider p ON p.id=t.recipient_provider_id
WHERE t.legacy_source='m3_task' AND t.legacy_id='{addressed_shadow}' AND t.message_id={amsg}""")
    assert got == ";".join(f"{k},waiting_human,sha256:{'b' * 64},1" for k in ("claude", "codex")), got
    assert db(f"SELECT recipient_provider_id IS NULL FROM task WHERE legacy_id='{shadow_task}' AND legacy_source='m3_task'") == "1"
    first_counts = counts()
    again = subprocess.run(runner, capture_output=True, text=True)
    assert again.returncode == 0 and again.stdout.strip() == "applied 0 units", (again.stdout, again.stderr)
    db(SCHEMA)
    assert counts() == first_counts and snapshot() == before
    assert chain_ok()
    note("j) historical data before unit %s, runner refuses the unfenced contract, then upgrades to unit %s"
         % (contract["id"], book["id"]))
    note("j) m3 rows and checksums unchanged, 1 shadow task + 2 plans imported once, reapply adds nothing")
    note("j) addressed reported shadow task -> waiting_human per named provider (codex, claude) with its evidence")

# ------------------------------------------------------------------ identities (administrative)
db("""INSERT INTO agent(agent_key,display_name,agent_kind,model_family,trust_level_code,status,source,created_by) VALUES
('agent-openai','Synthetic worker','lead','openai','D2','active','test','test'),
('agent-anthropic','Synthetic reviewer','reviewer','anthropic','D2','active','test','test'),
('agent-openai-2','Synthetic same family','worker','openai','D2','active','test','test'),
('agent-cloud','Synthetic cloud','worker','xai','D3','active','test','test'),
('agent-manual','Synthetic manual','worker','mistral','D4','active','test','test')""")
AGENTS = {"www-data": "agent-openai", "backup": "agent-anthropic", "man": "agent-openai-2",
          "list": "agent-cloud", "games": "agent-manual"}
for login in (*AGENTS, "irc"):
    db(f"CREATE USER '{login}'@'localhost' IDENTIFIED VIA unix_socket;" + ";".join(grant_statements(login)))
for login, key in AGENTS.items():
    channel = "'fake'" if login in ("www-data", "backup") else "NULL"
    db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) SELECT '{login}',id,{channel},"
       f"UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE FROM agent WHERE agent_key='{key}'")
    db(f"INSERT INTO task_agent_scope SELECT id,{thread} FROM agent WHERE agent_key='{key}'")
db("CREATE USER 'proxy'@'localhost' IDENTIFIED VIA unix_socket; GRANT nexus_task_core TO 'proxy'@'localhost';"
   "SET DEFAULT ROLE nexus_task_core FOR 'proxy'@'localhost'")
A = AgentTasks(executor("www-data"))
B = AgentTasks(executor("backup"))
SAME = AgentTasks(executor("man"))
CLOUD = AgentTasks(executor("list"))
MANUAL = AgentTasks(executor("games"))
UNBOUND = AgentTasks(executor("irc"))
core = CoreTasks(executor("proxy"))
# Simulate one legacy automatic title and one independently named task before the addendum.
legacy_key, note_key, named_key = uid(), uid(), uid()
db(f"CALL owner_post_files({thread},'{note_key}','Synthetic note line\nSynthetic continuation',JSON_ARRAY())","nobody")
legacy_msg = int(db(f"SELECT id FROM owner_message WHERE request_id='{note_key}'"))
legacy_tid = owner.create(legacy_key, thread, legacy_msg)["task_id"]
named_tid = owner.create(named_key, thread, legacy_msg, "Separate manual label")["task_id"]
def owner_heading(task_id):
    return db(f"SELECT title FROM owner_console_task_book WHERE task_id={task_id}", "nobody")
assert owner_heading(legacy_tid) == "Synthetic note line"
db(f"CALL owner_post_files({thread},'{(long_note_key := uid())}',CONCAT(REPEAT('L',199),' continuation'),JSON_ARRAY())","nobody")
long_msg = int(db(f"SELECT id FROM owner_message WHERE request_id='{long_note_key}'"))
long_tid = owner.create((long_key := uid()), thread, long_msg)["task_id"]
assert owner_heading(long_tid) == "L"*199
old_history = counts()
db(K1_PROTECTION)
assert counts() == old_history
assert owner_heading(long_tid) == f"Task for message {long_msg}"
assert owner.create(long_key, thread, long_msg)["task_id"] == long_tid
assert owner_heading(legacy_tid) == f"Task for message {legacy_msg}"
assert owner_heading(named_tid) == "Separate manual label"
assert db(f"SELECT title FROM task WHERE id={legacy_tid}") == "Synthetic note line"
assert db(f"SELECT SHA2(body,256)=SHA2(CONCAT('Synthetic note line',CHAR(10),'Synthetic continuation'),256) FROM owner_message WHERE id={legacy_msg}") == "1"
assert owner.create(legacy_key, thread, legacy_msg)["task_id"] == legacy_tid
expect("request_conflict", owner.create, legacy_key, thread, legacy_msg, "Different request")
assert old_history == counts()
db(f"CALL owner_post_files({thread},'{(new_note := uid())}','Synthetic unaddressed note',JSON_ARRAY())","nobody")
new_msg = int(db(f"SELECT id FROM owner_message WHERE request_id='{new_note}'"))
assert db(f"SELECT COUNT(*) FROM task WHERE message_id={new_msg}") == "0"
shadow_id = int(db(f"CALL owner_shadow_task_create('{uid()}',{thread},{new_msg})", "nobody"))
db("CALL task_book_import_m3()")
assert db(f"SELECT CONCAT_WS(':',title,title_source) FROM task WHERE legacy_source='m3_task' AND legacy_id='{shadow_id}'") == f"Task for message {new_msg}:automatic"
after_import = counts()
db("CALL task_book_import_m3()")
assert counts() == after_import
note("legacy title replay, explicit owner label, untouched message, independent note and idempotent neutral M3 import")
# Exercise the append-only candidate after installation and grants.
db(PROJECTION_SQL)


class FakeWake(WakeAdapter):
    """Scripted outcomes per task; everything else is delivered."""

    def __init__(self):
        self.script, self.seen = {}, []

    def wake(self, wake):
        self.seen.append(wake)
        outcome = self.script.get(wake.task_id, ["delivered"])
        result = outcome.pop(0) if len(outcome) > 1 else outcome[0]
        if result == "timeout":
            raise WakeTimeout()
        if result == "crash":
            raise RuntimeError("SYNTHETIC_PRIVATE_DETAIL")
        return Receipt(result, receipt_ref="receipt:" + str(wake.outbox_id) if result == "delivered" else None)


fake = FakeWake()
dispatcher = Dispatcher(core, {"fake": fake})
n = 0


def title():
    global n
    n += 1
    return f"Synthetic task {n}"


# ------------------------------------------------------------------ upgrade mode (criterion j), continued
if mode == "task-book-upgrade":
    # The held shadow task becomes regular work only by the owner's decision.
    sid = int(db(f"SELECT id FROM task WHERE legacy_source='m3_task' AND legacy_id='{shadow_task}'"))
    owner.decide(sid, row(sid)["row_version"], uid(), "resume")
    owner.assign(sid, row(sid)["row_version"], uid(), "agent-openai")
    got = A.claim(sid, row(sid)["row_version"])
    got = A.heartbeat(sid, got["row_version"], got["lease_epoch"])
    assert A.submit(sid, got["row_version"], got["lease_epoch"], "test:upgrade-shadow")["state"] == "done"
    # The unknown first plan is reconciled by the owner, then a retry runs as the same task.
    pid = int(db(f"SELECT id FROM task WHERE idempotency_key='plan:{sending}'"))
    retry = uid()
    db(f"UPDATE owner_migration_attempt SET status='uncertain' WHERE request_id='{sending}'")
    db(f"""INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,handbook_revision,runtime_app)
SELECT '{retry}',{thread},id,2,UUID(),'sending',1,'synthetic' FROM provider WHERE provider_key='claude'""")
    assert row(pid)["state"] == "unknown_result"                       # deferred: the processor has not run
    assert core.reconcile_plans() == 1 and row(pid)["state"] == "in_progress"
    db(f"UPDATE owner_migration_attempt SET status='answered',reply='new synthetic reply' WHERE request_id='{retry}'")
    assert core.reconcile_plans() == 1
    assert row(pid)["state"] == "done" and snapshot() != before
    assert db(f"SELECT COUNT(*) FROM m3_task WHERE id<>{shadow_id}") == "5" and chain_ok()
    note("j) after upgrade: imported shadow task resumed to done, unknown plan retried to done, chains valid")
    print("PASS task book upgrade:", len(checks), "checks")
    sys.exit(0)

# ------------------------------------------------------------------ helpers to reach a state


def created(assignee=None, review=False, effects=False, creator=None, after=None):
    if creator is None:
        if after is not None:
            return core.create(thread, title(), after_task=after, review=review, side_effects=effects)
        return owner.create(uid(), thread, None, title(), assignee, review, effects)
    return creator.create(thread, title(), assignee=assignee, review=review, side_effects=effects, after_task=after)


def reach(state, creator=None, review=False, effects=False):
    """Drive a fresh task to the state through public procedures only."""
    if state == "new":
        blocker = created(creator=creator)["task_id"]
        return created(creator=creator, after=blocker)["task_id"]
    if state in ("ready", "waiting_human", "waiting_limit", "cancelled"):
        tid = created(creator=creator)["task_id"]
        if state in ("waiting_human", "waiting_limit"):
            core.step(tid, row(tid)["row_version"], state)
        if state == "cancelled":
            owner.decide(tid, row(tid)["row_version"], uid(), "cancel")
        return tid
    tid = created("agent-openai", review, effects, creator)["task_id"]
    if state == "assigned":
        return tid
    if state == "notified":
        fake.script[tid] = ["delivered"]
        dispatcher.run_once()
        assert row(tid)["state"] == "notified"
        return tid
    got = A.claim(tid, row(tid)["row_version"])
    if state == "claimed":
        return tid
    got = A.heartbeat(tid, got["row_version"], got["lease_epoch"])
    if state == "in_progress":
        return tid
    if state == "submitted":
        # Fixture only: submitted is never at rest, the same request finishes it.
        db(f"UPDATE task SET state='submitted' WHERE id={tid}")
        return tid
    if state in ("in_review", "done"):
        A.submit(tid, got["row_version"], got["lease_epoch"], "test:evidence-" + str(tid))
        return tid
    if state == "unknown_result":
        assert effects
        expire(tid)
        core.sweep()
        return tid
    if state == "failed":
        for attempt in range(3):
            A.release(tid, got["row_version"], got["lease_epoch"], "failed")
            if attempt < 2:
                owner.assign(tid, row(tid)["row_version"], uid(), "agent-openai")
                got = A.claim(tid, row(tid)["row_version"])
                got = A.heartbeat(tid, got["row_version"], got["lease_epoch"])
        return tid
    raise AssertionError(state)


def at(state, **kw):
    tid = reach(state, **kw)
    assert row(tid)["state"] == state, (state, row(tid))
    return tid


def ver(tid):
    return row(tid)["row_version"]


def lease(tid):
    r = row(tid)
    return r["row_version"], r["lease_epoch"]


def three_worker_scenario():
    # Three scoped local workers coordinate one public exercise. Only the test owns these
    # example values; no external provider or grant publisher participates.
    def public_ref(value):
        return "sha256:" + hashlib.sha256(str(value).encode("ascii")).hexdigest()

    def work_and_submit(worker, task_id, reference):
        acquired = worker.claim(task_id, ver(task_id))
        progressing = worker.heartbeat(task_id, acquired["row_version"], acquired["lease_epoch"])
        version, epoch, key = progressing["row_version"], progressing["lease_epoch"], "submit:" + uid()
        result = worker.submit(task_id, version, epoch, reference, key=key)
        assert worker.submit(task_id, version, epoch, reference, key=key) == result
        assert db(f"SELECT COUNT(*) FROM task_event WHERE task_id={task_id} AND event_type='submitted'") == "1"
        return result["state"]

    objective = "Public QA: count 2 red samples and 3 blue samples"
    first = owner.create(uid(), thread, None, objective, "agent-openai", True, False)["task_id"]
    double_instruction = "Public QA: double the verified count for 2 red and 3 blue samples"
    second = core.create(thread, double_instruction, after_task=first, review=True)["task_id"]
    third = core.create(thread, "Public QA: verify the doubled count against the original sample", after_task=second)["task_id"]
    assert len({first, second, third}) == 3
    assert row(second)["state"] == row(third)["state"] == "new"
    expect("dependency_pending", core.step, second, ver(second), "ready")
    expect("scope_unavailable", B.claim, first, ver(first))
    first_input = A.read(first)["title"]
    assert first_input == objective
    count = sum(map(int, re.findall(r"\d+", first_input)))
    assert work_and_submit(A, first, public_ref(count)) == "in_review"
    handoff = B.read(first)
    checked = sum(map(int, re.findall(r"\d+", handoff["title"])))
    assert handoff["evidence_ref"] == public_ref(checked)
    assert B.review(first, ver(first), "approve")["state"] == "done"
    assert row(second)["state"] == "ready" and row(third)["state"] == "new"
    core.assign(second, ver(second), "agent-anthropic")
    assert B.read(second)["title"] == double_instruction
    assert work_and_submit(B, second, public_ref(2 * checked)) == "in_review"
    handoff = CLOUD.read(second)
    verified = 2 * sum(map(int, re.findall(r"\d+", handoff["title"])))
    assert handoff["evidence_ref"] == public_ref(verified)
    assert CLOUD.review(second, ver(second), "approve")["state"] == "done"
    assert row(third)["state"] == "ready"
    core.assign(third, ver(third), "agent-cloud")
    assert CLOUD.read(third)["title"] == "Public QA: verify the doubled count against the original sample"
    assert work_and_submit(CLOUD, third, public_ref(verified)) == "done"
    ids = ",".join(map(str, (first, second, third)))
    assert db(f"SELECT COUNT(DISTINCT assigned_agent_id) FROM task WHERE id IN ({ids}) AND state='done'") == "3"
    assert db(f"SELECT COUNT(*) FROM task_dependency WHERE (task_id,depends_on_task_id) IN (({second},{first}),({third},{second})) AND kind='hard'") == "2"
    assert db(f"SELECT evidence_ref FROM owner_console_task_book WHERE task_id={third}", "nobody") == public_ref(10)
    assert chain_ok()
    note("one public objective, three local worker identities, two hard handoffs and peer reviews, three replay-safe submissions, final checksum verified")


if os.environ.get("NEXUS_QA_TASK_CASE") == "three-workers":
    three_worker_scenario()
    sys.exit(0)


# ------------------------------------------------------------------ a) every permitted transition
t = at("new")
blocker = int(db(f"SELECT depends_on_task_id FROM task_dependency WHERE task_id={t}"))
expect("dependency_pending", core.step, t, ver(t), "ready")
owner.decide(blocker, ver(blocker), uid(), "cancel")
expect("dependency_pending", core.step, t, ver(t), "ready")
t2 = at("new")
b2 = int(db(f"SELECT depends_on_task_id FROM task_dependency WHERE task_id={t2}"))
owner.assign(b2, ver(b2), uid(), "agent-openai")
g = A.claim(b2, ver(b2)); g = A.heartbeat(b2, g["row_version"], g["lease_epoch"])
A.submit(b2, g["row_version"], g["lease_epoch"], "test:blocker")
assert row(t2)["state"] == "ready"                                    # new -> ready after the hard dependency
t3 = at("new"); core.step(t3, ver(t3), "waiting_human")               # new -> waiting_human
t4 = at("ready"); core.step(t4, ver(t4), "waiting_human")             # ready -> waiting_human
core.step(t4, ver(t4), "ready")                                       # waiting_human -> ready (core)
core.step(t4, ver(t4), "waiting_limit")                               # ready -> waiting_limit
core.step(t4, ver(t4), "ready")                                       # waiting_limit -> ready (core)
core.assign(t4, ver(t4), "agent-openai")                              # ready -> assigned
core.step(t4, ver(t4), "ready")                                       # assigned -> ready
t5 = at("notified"); core.step(t5, ver(t5), "ready")                  # assigned -> notified, notified -> ready
t6 = at("notified"); A.claim(t6, ver(t6))                             # notified -> claimed
expire(t6); assert core.sweep() >= 1 and row(t6)["state"] == "ready"  # claimed -> ready (lease expired)
t7 = at("in_progress")                                                # assigned -> claimed -> in_progress
v, e = lease(t7); A.ask_human(t7, v, e)                               # in_progress -> waiting_human
owner.decide(t7, ver(t7), uid(), "resume")                            # waiting_human -> ready (owner)
t8 = at("in_progress"); v, e = lease(t8)
A.release(t8, v, e, "limit", datetime.now(timezone.utc) + timedelta(hours=1))  # in_progress -> waiting_limit
owner.decide(t8, ver(t8), uid(), "resume")                            # waiting_limit -> ready (owner)
t9 = at("unknown_result", effects=True)                               # in_progress -> unknown_result
owner.decide(t9, ver(t9), uid(), "reconcile_ready")                   # unknown_result -> ready
for action in ("reconcile_failed", "reconcile_waiting_human"):
    tu = at("unknown_result", effects=True)
    owner.decide(tu, ver(tu), uid(), action)                          # unknown_result -> failed / waiting_human
tu = at("unknown_result", effects=True)
expect("evidence_required", owner.decide, tu, ver(tu), uid(), "reconcile_submitted")
owner.decide(tu, ver(tu), uid(), "reconcile_submitted", "test:reconciled")  # unknown_result -> submitted -> done
assert row(tu)["state"] == "done"
t10 = at("in_progress"); expire(t10); core.sweep()                    # in_progress -> ready (no side effects)
assert row(t10)["state"] == "ready"
tf = at("failed")                                                     # in_progress -> ready / failed by attempts
owner.decide(tf, ver(tf), uid(), "reopen")                            # failed -> ready
t11 = at("done")                                                      # in_progress -> submitted -> done
t12 = at("in_review", review=True)                                    # submitted -> in_review
B.review(t12, ver(t12), "return")                                     # in_review -> assigned (reviewer)
assert row(t12)["state"] == "assigned" and row(t12)["agent"] == int(db("SELECT id FROM agent WHERE agent_key='agent-openai'"))
g = A.claim(t12, ver(t12)); g = A.heartbeat(t12, g["row_version"], g["lease_epoch"])
A.submit(t12, g["row_version"], g["lease_epoch"], "test:fixed")
B.review(t12, ver(t12), "approve")                                    # in_review -> done (reviewer)
t13 = at("in_review", review=True); owner.decide(t13, ver(t13), uid(), "approve")  # in_review -> done (owner)
CANCELLABLE = ("new", "ready", "waiting_human", "waiting_limit", "assigned", "notified", "claimed", "in_progress",
               "submitted", "in_review", "failed", "unknown_result")
for state in CANCELLABLE:
    for creator in (None, A):
        tc = at(state, creator=creator, review=state == "in_review", effects=state == "unknown_result")
        if creator is None:
            owner.decide(tc, ver(tc), uid(), "cancel")
        else:
            A.cancel(tc, ver(tc))
        assert row(tc)["state"] == "cancelled"
missing = db("""SELECT CONCAT_WS('>',r.from_state,r.to_state,r.actor_type) FROM task_state_transition r
WHERE NOT EXISTS (SELECT 1 FROM task_event e WHERE e.from_state=r.from_state AND e.to_state=r.to_state AND e.actor_type=r.actor_type)""")
assert missing == "", missing
note("a) all %s rows of the A.4.2 transition table were exercised" % db("SELECT COUNT(*) FROM task_state_transition"))

# a) at least one forbidden transition per state, each rejected without a trace
REJECT = {
    "new": lambda t: owner.decide(t, ver(t), uid(), "reopen"),
    "ready": lambda t: owner.decide(t, ver(t), uid(), "approve"),
    "waiting_human": lambda t: owner.decide(t, ver(t), uid(), "approve"),
    "waiting_limit": lambda t: owner.decide(t, ver(t), uid(), "approve"),
    "assigned": lambda t: core.step(t, ver(t), "waiting_limit"),
    "notified": lambda t: owner.decide(t, ver(t), uid(), "resume"),
    "claimed": lambda t: owner.decide(t, ver(t), uid(), "reconcile_failed"),
    "in_progress": lambda t: owner.decide(t, ver(t), uid(), "approve"),
    "submitted": lambda t: owner.decide(t, ver(t), uid(), "reopen"),
    "in_review": lambda t: core.step(t, ver(t), "ready"),
    "done": lambda t: owner.decide(t, ver(t), uid(), "cancel"),
    "failed": lambda t: owner.decide(t, ver(t), uid(), "approve"),
    "unknown_result": lambda t: owner.decide(t, ver(t), uid(), "resume"),
    "cancelled": lambda t: owner.decide(t, ver(t), uid(), "cancel"),
}
for state, attempt in REJECT.items():
    tr = at(state, review=state == "in_review", effects=state == "unknown_result")
    expect("invalid_transition", attempt, tr)
    assert row(tr)["state"] == state
tc = at("claimed")
v, e = lease(tc)
expect("invalid_transition", A.submit, tc, v, e, "test:too-early")    # claimed -> submitted is not a row
note("a) one forbidden transition per state (14 states) rejected with invalid_transition, no trace")

# ------------------------------------------------------------------ b) idempotency
rid = uid()
first = owner.create(rid, thread, None, "Synthetic idempotent", "agent-openai", False, False)
snapshot = counts()
assert owner.create(rid, thread, None, "Synthetic idempotent", "agent-openai", False, False) == first
assert counts() == snapshot
expect("request_conflict", owner.create, rid, thread, None, "Synthetic other title", None, False, False)
tid = first["task_id"]
key = "claim:" + uid()
claimed = A.claim(tid, ver(tid), key)
snapshot = counts()
assert A.claim(tid, 1, key) == claimed and counts() == snapshot        # replay ignores the now stale version
hb_key = "hb:" + uid()
hb = A.heartbeat(tid, claimed["row_version"], claimed["lease_epoch"], hb_key)
snapshot = counts()
assert A.heartbeat(tid, claimed["row_version"], claimed["lease_epoch"], hb_key) == hb and counts() == snapshot
expect("idempotency_conflict", A.heartbeat, tid, hb["row_version"], hb["lease_epoch"], key)  # key of another operation
rid2 = uid()
with ThreadPoolExecutor(max_workers=2) as pool:
    same = list(pool.map(lambda _: owner.create(rid2, thread, None, "Synthetic parallel", None, False, False), range(2)))
assert same[0] == same[1] and db(f"SELECT COUNT(*) FROM task WHERE idempotency_key='owner:{rid2}'") == "1"
note("b) repeated keys (create, claim, heartbeat, parallel create) return the same result with one event")

# ------------------------------------------------------------------ c) concurrent claims
tid = at("assigned")
second = AgentTasks(executor("www-data"))
version = ver(tid)


def try_claim(agent):
    try:
        return agent.claim(tid, version)
    except TaskBookError as err:
        return err.code


with ThreadPoolExecutor(max_workers=2) as pool:
    outcomes = list(pool.map(try_claim, [A, second]))
winners = [o for o in outcomes if isinstance(o, dict)]
assert len(winners) == 1 and "lease_lost" in outcomes, outcomes
assert db(f"SELECT COUNT(*) FROM task_assignment WHERE task_id={tid} AND lease_epoch IS NOT NULL") == "1"
assert db(f"SELECT COUNT(*) FROM task_event WHERE task_id={tid} AND to_state='claimed'") == "1"
expect("scope_unavailable", B.claim, tid, ver(tid))                    # not the assigned agent
note("c) two simultaneous claims: exactly one lease, the other lease_lost")

# ------------------------------------------------------------------ d) leases
winner = A if isinstance(outcomes[0], dict) else second
loser = second if winner is A else A
v, e = lease(tid)
expect("lease_lost", loser.heartbeat, tid, v, e)                       # same epoch, other session
got = winner.heartbeat(tid, v, e)
assert row(tid)["state"] == "in_progress"
expire(tid)
expect("lease_lost", winner.heartbeat, tid, got["row_version"], got["lease_epoch"])
core.sweep()
assert row(tid)["state"] == "ready" and db(f"SELECT release_reason FROM task_assignment WHERE task_id={tid} ORDER BY id DESC LIMIT 1") == "lease_expired"
owner.assign(tid, ver(tid), uid(), "agent-openai")
new = A.claim(tid, ver(tid))
assert new["lease_epoch"] == got["lease_epoch"] + 1
expect("lease_lost", A.submit, tid, new["row_version"], got["lease_epoch"], "test:stale")  # stale epoch
te = at("in_progress", effects=True)
expire(te); core.sweep()
assert row(te)["state"] == "unknown_result"
assert db(f"SELECT COUNT(*) FROM task_event WHERE task_id={te} AND from_state='unknown_result'") == "0"  # nothing re-run
note("d) stale lease_epoch -> lease_lost; expiry -> ready, with side effects -> unknown_result")

# ------------------------------------------------------------------ e) evidence and review by another family
tid = at("in_progress", review=True)
v, e = lease(tid)
expect("evidence_required", A.submit, tid, v, e, None)
expect("evidence_required", A.submit, tid, v, e, "  ")
A.submit(tid, v, e, "test:reviewed")
assert row(tid)["state"] == "in_review"
assert db(f"SELECT author_model_family FROM task WHERE id={tid}") == "openai"
expect("review_same_family", SAME.review, tid, ver(tid), "approve")
expect("scope_unavailable", A.review, tid, ver(tid), "approve")        # the author cannot review itself
expect("scope_unavailable", MANUAL.review, tid, ver(tid), "approve")   # D4 has no task access
B.review(tid, ver(tid), "approve")
assert row(tid)["state"] == "done"
assert '"approver_model_family":"anthropic"' in db(f"SELECT payload_json FROM task_event WHERE task_id={tid} AND to_state='done'")
note("e) submit without evidence -> evidence_required; same family -> review_same_family; other family approves")

# ------------------------------------------------------------------ f) a failure inside the transaction rolls everything back
snapshot = counts()
db("CREATE TRIGGER test_interrupt BEFORE INSERT ON task_outbox FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='interrupted'")
try:
    owner.create(uid(), thread, None, title(), "agent-openai", False, False)
except TaskBookError as err:
    assert err.code == "interrupted"
else:
    raise AssertionError("interrupt expected")
db("DROP TRIGGER test_interrupt")
assert counts() == snapshot
expect("scope_unavailable", owner.create, uid(), thread, None, title(), "agent-manual", False, False)
note("f) a failure after the task row and event were written leaves no task, event or outbox row")

# ------------------------------------------------------------------ g) dispatcher: backoff, five attempts, unknown, notified
dispatcher.run_once()                                                  # drain earlier wakes
tid = at("assigned")
oid = int(db(f"SELECT id FROM task_outbox WHERE task_id={tid}"))
assert db(f"SELECT CONCAT(idempotency_key,' ',payload_json) FROM task_outbox WHERE id={oid}") == \
    f"ev:{db(f'SELECT event_id FROM task_outbox WHERE id={oid}')}:agent:{row(tid)['agent']} " + '{"task_id":%d,"attempt_no":1}' % tid
fake.script[tid] = ["error", "timeout", "crash", "error", "error"]
for attempt in range(1, 6):
    dispatcher.run_once()
    state, made, wait = db(f"SELECT state,attempts,TIMESTAMPDIFF(SECOND,UTC_TIMESTAMP(6),next_attempt_at) FROM task_outbox WHERE id={oid}").split("\t")
    assert int(made) == attempt, (attempt, made)
    if attempt < 5:
        assert state == "pending" and abs(int(wait) - min(60 * 2 ** attempt, 3600)) <= 5, (attempt, wait)
        db(f"UPDATE task_outbox SET next_attempt_at=UTC_TIMESTAMP(6) WHERE id={oid}")
    else:
        assert state == "undeliverable"
dispatcher.run_once()
assert db(f"SELECT COUNT(*) FROM task_delivery WHERE outbox_id={oid}") == "5"
assert db(f"SELECT GROUP_CONCAT(result ORDER BY attempt_no) FROM task_delivery WHERE outbox_id={oid}") == "error,timeout,error,error,error"
assert db(f"SELECT COUNT(*) FROM task_delivery WHERE error_code LIKE '%SYNTHETIC%'") == "0"
assert row(tid)["state"] == "ready"
tid = at("assigned")
oid = int(db(f"SELECT id FROM task_outbox WHERE task_id={tid}"))
fake.script[tid] = ["unknown", "unknown"]
fake.seen.clear()
dispatcher.run_once()
assert db(f"SELECT CONCAT(state,':',unknown_repeats) FROM task_outbox WHERE id={oid}") == "pending:1"
dispatcher.run_once()
dispatcher.run_once()
assert db(f"SELECT state FROM task_outbox WHERE id={oid}") == "unknown_result"
keys = [w.idempotency_key for w in fake.seen if w.task_id == tid]
assert len(keys) == 2 and keys[0] == keys[1]
assert row(tid)["state"] == "assigned"                                  # the agent can still claim from its inbox
tid = at("assigned")
oid = int(db(f"SELECT id FROM task_outbox WHERE task_id={tid}"))
fake.script[tid] = ["rejected"]
dispatcher.run_once()
assert db(f"SELECT state FROM task_outbox WHERE id={oid}") == "failed" and row(tid)["state"] == "ready"
tid = at("assigned")
oid = int(db(f"SELECT id FROM task_outbox WHERE task_id={tid}"))
leased = core.outbox_claim(20, 30)
assert [r["outbox_id"] for r in leased] == [oid]
expect("delivery_stale", core.outbox_report, oid, 7, "delivered")
db(f"UPDATE task_outbox SET locked_until=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE id={oid}")
fake.script[tid] = ["delivered"]
dispatcher.run_once()                                                  # expired lock -> unknown, then one repeat
assert db(f"SELECT GROUP_CONCAT(result ORDER BY attempt_no) FROM task_delivery WHERE outbox_id={oid}") == "unknown,delivered"
assert row(tid)["state"] == "notified"
db("INSERT INTO task_outbox(event_id,task_id,task_attempt_no,kind,target_type,target_ref,channel,idempotency_key,payload_json,"
   "next_attempt_at,created_at,updated_at) SELECT MIN(id),1,1,'wake','agent',1,'fake','test:content','{\"title\":\"x\"}',"
   "UTC_TIMESTAMP(6),UTC_TIMESTAMP(6),UTC_TIMESTAMP(6) FROM task_event", error="CONSTRAINT")
note("g) backoff 120/240/480/960 s, undeliverable after 5 attempts -> ready; unknown repeated once with the same key; delivered -> notified")

# ------------------------------------------------------------------ h) chat message -> task -> wake -> claim -> heartbeat -> submit -> done
db(f"CALL owner_post_files({thread},'{(post := uid())}','Synthetic owner request: prepare the inventory',JSON_ARRAY())", "nobody")
msg = int(db(f"SELECT id FROM owner_message WHERE request_id='{post}'"))
created_task = owner.create(post, thread, msg, None, "agent-openai", False, True)
tid = created_task["task_id"]
assert created_task["state"] == "assigned"
assert db(f"SELECT title FROM owner_console_task_book WHERE task_id={tid}", "nobody") == f"Task for message {msg}"
assert db(f"SELECT title_source FROM task WHERE id={tid}") == "automatic"
assert owner.create(post, thread, msg, None, "agent-openai", False, True) == created_task
manual = owner.create(uid(), thread, msg, "Synthetic owner request: prepare the inventory")["task_id"]
assert db(f"SELECT title FROM owner_console_task_book WHERE task_id={manual}", "nobody") == "Synthetic owner request: prepare the inventory"
assert db(f"SELECT title_source FROM task WHERE id={manual}") == "explicit"
expect("request_conflict", owner.create, post, thread, msg, f"Task for message {msg}")
# A blank title is an automatic task: a new request id would found a second set for the message.
expect("request_conflict", owner.create, uid(), thread, msg, "  ")
# Without a message a title of only blanks names nothing: a request error, not a NOT NULL failure.
expect("invalid_request", owner.create, uid(), thread, None, "   ")
fake.seen.clear(); fake.script[tid] = ["delivered"]
due = time.monotonic() + 5
while not any(w.task_id == tid for w in fake.seen) and time.monotonic() < due:
    dispatcher.run_once()
    time.sleep(.02)
wake = [w for w in fake.seen if w.task_id == tid][0]
assert set(vars(wake)) == {"outbox_id", "task_id", "target_ref", "channel", "idempotency_key", "attempt_no"}
assert row(tid)["state"] == "notified"
box = [r for r in A.inbox() if r["task_id"] == tid]
assert box and box[0]["state"] == "notified" and box[0]["role"] == "worker"
assert box[0]["title"] is None
db(f"UPDATE task SET description='Synthetic linked description' WHERE id={tid}")
def assert_message_metadata(agent, task_id):
    projected = agent.read(task_id)
    assert projected["task_id"] == task_id
    assert all(projected[k] is None for k in ("title", "description", "message_body", "evidence_ref"))

assert_message_metadata(A, tid)
got = A.claim(tid, box[0]["row_version"])
got = A.heartbeat(tid, got["row_version"], got["lease_epoch"])
got = A.progress(tid, got["row_version"], got["lease_epoch"], 50)
done = A.submit(tid, got["row_version"], got["lease_epoch"], "test:inventory-report")
assert done["state"] == "done" and db(f"SELECT evidence_ref FROM owner_console_task_book WHERE task_id={tid}", "nobody") == "test:inventory-report"
assert_message_metadata(A, tid)  # stored evidence is visible only to the owner
assert [r for r in A.inbox() if r["task_id"] == tid] == []
path = db(f"SELECT GROUP_CONCAT(to_state ORDER BY seq) FROM task_event WHERE task_id={tid}")
assert path == "new,ready,assigned,notified,claimed,in_progress,in_progress,submitted,done", path
# Rights: other threads, other tasks and unbound identities are refused.
db(f"CALL owner_create_project('{(proj := uid())}','Synthetic project')", "nobody")
project_thread = int(db(f"SELECT id FROM owner_thread WHERE thread_key='{proj}'"))
db(f"INSERT INTO task_agent_scope SELECT id,{project_thread} FROM agent WHERE agent_key='agent-openai'")
foreign = owner.create(uid(), project_thread, None, "Synthetic project task", "agent-openai", False, False)["task_id"]
expect("scope_unavailable", CLOUD.read, foreign)
expect("scope_unavailable", CLOUD.claim, foreign, ver(foreign))
expect("scope_unavailable", CLOUD.create, project_thread, "Synthetic intrusion")
expect("permission_denied", CLOUD.create, thread, "Synthetic D2 request", trust="D2")
expect("permission_denied", CLOUD.create, thread, "Synthetic for others", trust="D3", assignee="agent-openai")
own = CLOUD.create(thread, "Synthetic cloud self task", trust="D3", assignee="agent-cloud")
assert own["state"] == "assigned"
expect("scope_unavailable", B.claim, foreign, ver(foreign))
expect("scope_unavailable", UNBOUND.inbox)
expect("scope_unavailable", MANUAL.inbox)
db("INSERT INTO person(person_key,display_name,kind,source,created_by) VALUES ('private-fixture','Private','external','synthetic','test')")
db("INSERT INTO owner_thread(thread_key,owner_id,title) SELECT 'private-fixture',id,'Private' FROM person WHERE person_key='private-fixture'")
private = int(db("SELECT id FROM owner_thread WHERE thread_key='private-fixture'"))
db(f"INSERT INTO owner_message(thread_id,request_id,body) VALUES({private},UUID(),'SYNTHETIC_PRIVATE_MESSAGE_2')")
private_msg = int(db("SELECT MAX(id) FROM owner_message"))
expect("scope_unavailable", owner.create, uid(), private, None, "Independent note", None, False, False)
expect("scope_unavailable", owner.create, uid(), private, private_msg, None, None, False, False)
expect("scope_unavailable", owner.create, uid(), thread, private_msg, None, None, False, False)
for relation in ("task", "task_event", "task_outbox", "owner_message"):
    db("SELECT * FROM " + relation, "www-data", "denied")
db("SELECT * FROM task", "nobody", "denied")
db("CALL task_move(1,'done','x','core','x',NULL,'testing-key',NULL,@e)", "www-data", "denied")
db("CALL task_outbox_claim(1,30)", "www-data", "denied")
db("CALL agent_task_inbox()", "proxy", "denied")
note("h) chat message -> task -> wake -> notified -> claim -> heartbeat -> submit -> done; foreign thread, task and identities refused")

# ------------------------------------------------------------------ named recipients of a message
db("""INSERT INTO agent(agent_key,display_name,agent_kind,model_family,trust_level_code,status,source,created_by) VALUES
('agent-codex','Synthetic codex manager','lead','openai','D2','active','test','test'),
('agent-claude','Synthetic claude manager','lead','anthropic','D2','active','test','test')""")
PID = {k: int(db(f"SELECT id FROM provider WHERE provider_key='{k}'")) for k in ("codex", "claude")}
for login, key, provider in (("lp", "agent-codex", "codex"), ("mail", "agent-claude", "claude")):
    db(f"INSERT INTO owner_manager_identity SELECT {PID[provider]},id FROM agent WHERE agent_key='{key}'")
    db(f"CREATE USER '{login}'@'localhost' IDENTIFIED VIA unix_socket;" + ";".join(grant_statements(login)))
    db(f"INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) SELECT '{login}',id,'fake',"
       f"UTC_TIMESTAMP(6)-INTERVAL 1 MINUTE FROM agent WHERE agent_key='{key}'")
    db(f"INSERT INTO task_agent_scope SELECT id,{thread} FROM agent WHERE agent_key='{key}'")
CODEX = AgentTasks(executor("lp"))
CLAUDE = AgentTasks(executor("mail"))


def addressed(kind, providers):
    post = uid()
    db(f"CALL owner_post_files({thread},'{post}','Synthetic addressed note {post[:8]}',JSON_ARRAY())", "nobody")
    mid = int(db(f"SELECT id FROM owner_message WHERE request_id='{post}'"))
    if kind == "legacy_draft":
        db(f"UPDATE owner_message SET draft_provider_id={PID[providers[0]]} WHERE id={mid}")
    else:
        for provider in providers:
            db(f"INSERT INTO owner_message_recipient VALUES({mid},{PID[provider]})")
    return mid, post


def finish(agent, tid):
    got = agent.claim(tid, ver(tid))
    got = agent.heartbeat(tid, got["row_version"], got["lease_epoch"])
    return agent.submit(tid, got["row_version"], got["lease_epoch"], f"test:addressed-{tid}")


for kind in ("named_recipient", "legacy_draft"):
    mid, rid = addressed(kind, ["codex"])
    # Not a recipient: the owner cannot create it for, or assign it to, a thread-only worker.
    expect("scope_unavailable", owner.create, rid, thread, mid, None, "agent-openai", False, False)
    expect("scope_unavailable", owner.create, rid, thread, mid, None, "agent-claude", False, False)
    made = owner.create(rid, thread, mid, None, None, False, False)
    tid = made["task_id"]
    assert made["state"] == "ready" and db(f"SELECT recipient_provider_id FROM task WHERE id={tid}") == str(PID["codex"])
    expect("scope_unavailable", owner.assign, tid, ver(tid), uid(), "agent-openai")
    expect("scope_unavailable", owner.assign, tid, ver(tid), uid(), "agent-claude")
    expect("scope_unavailable", core.assign, tid, ver(tid), "agent-openai")
    expect("scope_unavailable", core.assign, tid, ver(tid), "agent-claude")
    expect("scope_unavailable", A.read, tid)
    expect("scope_unavailable", CLAUDE.read, tid)
    # The recipient works it; a release puts it back and a thread-only worker still cannot take it.
    if kind == "named_recipient":
        owner.assign(tid, ver(tid), uid(), "agent-codex")
    else:
        core.assign(tid, ver(tid), "agent-codex")
    assert_message_metadata(CODEX, tid)
    assert [r["title"] for r in CODEX.inbox() if r["task_id"] == tid] == [None]
    assert [r["task_id"] for r in CODEX.inbox() if r["task_id"] == tid] == [tid]
    assert [r for r in A.inbox() if r["task_id"] == tid] == []
    got = CODEX.claim(tid, ver(tid))
    CODEX.release(tid, got["row_version"], got["lease_epoch"], "handoff")
    assert row(tid)["state"] == "ready"
    expect("scope_unavailable", core.assign, tid, ver(tid), "agent-openai")
    core.assign(tid, ver(tid), "agent-codex")
    assert finish(CODEX, tid)["state"] == "done"
    note(f"recipients ({kind}): non-recipients refused by owner and core, the recipient's agent reaches done")

# Two named recipients: one task each, nobody skipped, a repeat creates nothing more.
mid, rid = addressed("named_recipient", ["codex", "claude"])
expect("scope_unavailable", owner.create_tasks, rid, thread, mid, None, "agent-openai", True, False)
made = owner.create_tasks(rid, thread, mid, None, "agent-claude", True, False)
assert len(made) == 2, made
pairs = db(f"SELECT GROUP_CONCAT(CONCAT(recipient_provider_id,'=',id)) FROM task WHERE message_id={mid}")
per = {int(k): int(v) for k, v in (x.split("=") for x in pairs.split(","))}
assert set(per) == {PID["codex"], PID["claude"]}
assert row(per[PID["claude"]])["state"] == "assigned" and row(per[PID["codex"]])["state"] == "ready"
snapshot = counts()
assert owner.create_tasks(rid, thread, mid, None, "agent-claude", True, False) == made and counts() == snapshot
expect("unexpected_result", owner.create, rid, thread, mid, None, "agent-claude", True, False)
expect("request_conflict", owner.create_tasks, rid, thread, mid, "Synthetic other title", None, True, False)
expect("request_conflict", owner.create_tasks, rid, thread, None, "Synthetic other title", None, True, False)
expect("idempotency_conflict", owner.assign, per[PID["codex"]], ver(per[PID["codex"]]), rid, "agent-codex")
parallel_mid, prid = addressed("named_recipient", ["codex", "claude"])
with ThreadPoolExecutor(max_workers=2) as pool:
    same = list(pool.map(lambda _: owner.create_tasks(prid, thread, parallel_mid, None, None, False, False), range(2)))
assert same[0] == same[1] and len(same[0]) == 2
assert db(f"SELECT COUNT(*) FROM task WHERE idempotency_key LIKE 'owner:{prid}:%'") == "2"
# Review stays among the named recipients: another family that is not a recipient cannot see it.
core.assign(per[PID["codex"]], ver(per[PID["codex"]]), "agent-codex")
ctid = per[PID["codex"]]
assert finish(CODEX, ctid)["state"] == "in_review"
assert [r for r in B.inbox() if r["task_id"] == ctid] == []
expect("scope_unavailable", B.read, ctid)
expect("scope_unavailable", B.review, ctid, ver(ctid), "approve")
assert [r["role"] for r in CLAUDE.inbox() if r["task_id"] == ctid] == ["reviewer"]
assert_message_metadata(CLAUDE, ctid)
CLAUDE.review(ctid, ver(ctid), "approve")
assert row(ctid)["state"] == "done"
assert finish(CLAUDE, per[PID["claude"]])["state"] == "in_review"
note("recipients: a message for 2 providers gives 2 tasks, repeats (also parallel) add nothing, review stays among recipients")

# ------------------------------------------------------------------ the request id of the message
def note_message(body):
    post = uid()
    db(f"CALL owner_post_files({thread},'{post}',{literal(body)},JSON_ARRAY())", "nobody")
    return int(db(f"SELECT id FROM owner_message WHERE request_id='{post}'")), post


def message_tasks(mid):
    return db(f"SELECT COUNT(*) FROM task WHERE message_id={mid}")


x_msg, x_rid = note_message("Synthetic request id note X")
y_msg, y_rid = note_message("Synthetic request id note Y")
# A1: an automatic task for a message takes that message's request id; a new id creates nothing.
expect("request_conflict", owner.create, uid(), thread, x_msg)
x_task = owner.create(x_rid, thread, x_msg)["task_id"]
expect("request_conflict", owner.create, uid(), thread, x_msg)
expect("request_conflict", owner.create, uid(), thread, x_msg, None, "agent-openai", True, True)
expect("request_conflict", owner.create, uid(), thread, x_msg, "")
assert owner.create(x_rid, thread, x_msg)["task_id"] == x_task and message_tasks(x_msg) == "1"
# A2: a task with the owner's own title for the same message may use a new request id.
x_named = owner.create(uid(), thread, x_msg, "Synthetic owner label for X")["task_id"]
assert x_named != x_task and db(f"SELECT title_source FROM task WHERE id={x_named}") == "explicit"
# B1: the request id of message X is never accepted for message Y, automatic or titled.
expect("request_conflict", owner.create, x_rid, thread, y_msg)
expect("request_conflict", owner.create, x_rid, thread, y_msg, "Synthetic title for Y")
expect("request_conflict", owner.create, y_rid, thread, x_msg)
expect("request_conflict", owner.create, y_rid, thread, x_msg, "Synthetic title for X")
# B2: nor for a task without a message, whether or not that message has tasks.
expect("request_conflict", owner.create, x_rid, thread, None, "Synthetic standalone")
expect("request_conflict", owner.create, y_rid, thread, None, "Synthetic standalone")
assert message_tasks(y_msg) == "0"
assert owner.create(y_rid, thread, y_msg)["task_id"] != x_task and message_tasks(y_msg) == "1"
# Requests made with a random id before the addendum repeat to the same task.
assert owner.create(legacy_key, thread, legacy_msg)["task_id"] == legacy_tid
assert owner.create(long_key, thread, long_msg)["task_id"] == long_tid
assert owner.create(named_key, thread, legacy_msg, "Separate manual label")["task_id"] == named_tid
note("request id: automatic task only under its message's id (A1), owner-titled task free (A2), "
     "another message's id refused (B1, B2), earlier random-id requests replay")

# A1 and B1 for a message addressed to two providers (task_create_addressed).
am, bm = addressed("named_recipient", ["codex", "claude"])[0], addressed("named_recipient", ["codex", "claude"])[0]
expect("request_conflict", owner.create_tasks, uid(), thread, am, None, None, False, False)
assert len(owner.create_tasks(message_rid(am), thread, am, None, None, False, False)) == 2
expect("request_conflict", owner.create_tasks, uid(), thread, am, None, None, False, False)
expect("request_conflict", owner.create_tasks, uid(), thread, am, " ", "agent-codex", True, False)
expect("request_conflict", owner.create_tasks, message_rid(am), thread, bm, None, None, False, False)
expect("request_conflict", owner.create_tasks, message_rid(am), thread, bm, "Synthetic title for B", None, False, False)
expect("request_conflict", owner.create_tasks, message_rid(bm), thread, am, None, None, False, False)
assert message_tasks(am) == "2" and message_tasks(bm) == "0"
note("request id (addressed, 2 recipients): new id refused, another message's id refused, one set of 2 tasks")

# Concurrency: the message's id and a new id race for one message; one set, the other refused.
for _ in range(3):
    c_msg, c_rid = note_message("Synthetic concurrent note")

    def race(request_id, mid=c_msg):
        try:
            return owner.create(request_id, thread, mid)["task_id"]
        except TaskBookError as err:
            return err.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        raced = list(pool.map(race, [c_rid, uid()]))
    assert isinstance(raced[0], int) and raced[1] == "request_conflict", raced
    assert message_tasks(c_msg) == "1"
note("request id: parallel automatic calls with the message's id and a new id give exactly one set")

# A request id differing from the message's only in letter case creates nothing.
raw_owner = executor("nobody")
u_msg, u_rid = note_message("Synthetic case note")
expect("invalid_request", raw_owner, "owner_task_create", [u_rid.upper(), thread, u_msg, None, None, 0, 0])
expect("invalid_request", raw_owner, "owner_task_create", [u_rid.upper(), thread, u_msg, "Synthetic title", None, 0, 0])
upper = str(uuid.uuid4()).upper()
db(f"INSERT INTO owner_message(thread_id,request_id,body) VALUES({thread},'{upper}','Synthetic upper-case note')")
v_msg = int(db(f"SELECT id FROM owner_message WHERE request_id='{upper}'"))
expect("request_conflict", owner.create, upper.lower(), thread, v_msg)
expect("request_conflict", owner.create, upper.lower(), thread, None, "Synthetic standalone")
expect("request_conflict", owner.create, upper.lower(), thread, u_msg, "Synthetic title")
assert message_tasks(u_msg) == "0" and message_tasks(v_msg) == "0"
note("request id: a letter-case variant of a message's id creates no task (invalid_request or request_conflict)")

# Marker: neither the message body nor the owner's title of a message-linked task reaches any agent output.
marker = f"SYNTHETIC_MARKER_{uuid.uuid4()}"
m_msg, m_rid = note_message(f"Synthetic marked note {marker}")
outputs = []


def recording(user):
    inner = executor(user)

    def call(procedure, args):
        rows = inner(procedure, args)
        outputs.append((procedure, rows))
        return rows
    return call


RA, RB = AgentTasks(recording("www-data")), AgentTasks(recording("backup"))
auto = owner.create(m_rid, thread, m_msg, None, "agent-openai", True, False)["task_id"]
labelled = owner.create(uid(), thread, m_msg, f"Synthetic label {marker}", "agent-openai", True, False)["task_id"]
spare = owner.create(uid(), thread, m_msg, f"Synthetic spare {marker}", "agent-openai")["task_id"]
asked = owner.create(uid(), thread, m_msg, f"Synthetic ask {marker}", "agent-openai")["task_id"]
RA.inbox(); RB.inbox()                                                  # after creation
for t in (auto, labelled):
    RA.read(t)
    got = RA.claim(t, ver(t))
    RA.read(t); RA.inbox()                                              # after claim
    got = RA.heartbeat(t, got["row_version"], got["lease_epoch"])
    assert RA.submit(t, got["row_version"], got["lease_epoch"], f"test:marker-{t}")["state"] == "in_review"
    RA.read(t); RA.inbox(); RB.inbox(); RB.read(t)                      # after submit
    assert RB.review(t, ver(t), "approve")["state"] == "done"
    RA.read(t); RA.inbox(); RB.inbox()                                  # after review
for t, act in ((spare, "release"), (asked, "ask")):
    got = RA.claim(t, ver(t))
    got = RA.heartbeat(t, got["row_version"], got["lease_epoch"])
    if act == "release":
        RA.release(t, got["row_version"], got["lease_epoch"], "handoff")
    else:
        RA.ask_human(t, got["row_version"], got["lease_epoch"])
    RA.read(t); RA.inbox()
own_task = RA.create(thread, "Synthetic agent task", assignee="agent-openai")["task_id"]
RA.cancel(own_task, ver(own_task))
RA.inbox()
assert {procedure for procedure, _ in outputs} == set(AGENT_PROCEDURES), {p for p, _ in outputs}
assert all(rows for procedure, rows in outputs if procedure != "agent_task_inbox")
assert any(r["task_id"] == labelled for p, rows in outputs if p == "agent_task_inbox" for r in rows)
assert marker not in repr(outputs)
note(f"marker: no output row of the {len(AGENT_PROCEDURES)} agent procedures ({len(outputs)} calls) carries the message body or owner title")

# ------------------------------------------------------------------ first plan from onboarding is a regular task
for key, val in (("managers", 1), ("nodes", 1), ("path", "'migration'")):
    db(f"CALL owner_change_setup(UUID(),(SELECT revision FROM owner_console_setup),'{key}',{val})")


def attempt(rid, provider, no=1):
    return (f"INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,handbook_revision,"
            f"runtime_app) SELECT '{rid}',{thread},id,{no},UUID(),'sending',1,'synthetic' FROM provider WHERE provider_key='{provider}'")


def queued(rid):
    return int(db(f"SELECT COUNT(*) FROM task_mirror_event WHERE request_id='{rid}'"))


def failures(*rids):
    inside = ",".join(f"'{r}'" for r in rids)
    return db(f"SELECT COALESCE(GROUP_CONCAT(CONCAT(attempt_status,':',error_code) ORDER BY id),'') AS f "
              f"FROM task_mirror_failure WHERE request_id IN ({inside})")


plan = uid()
db(attempt(plan, "codex"))
# The trigger only queues: the first plan is in the book after the processor has run.
assert db(f"SELECT COUNT(*) FROM task WHERE idempotency_key='plan:{plan}'") == "0" and queued(plan) == 1
assert core.reconcile_plans() == 1
ptid = int(db(f"SELECT id FROM task WHERE idempotency_key='plan:{plan}'"))
assert row(ptid)["state"] == "in_progress" and db(f"SELECT origin FROM task WHERE id={ptid}") == "owner"
db(f"UPDATE owner_migration_attempt SET status='uncertain' WHERE request_id='{plan}'")
assert core.reconcile_plans() == 1 and row(ptid)["state"] == "unknown_result"
retry = uid()
db(attempt(retry, "codex", 2))
db(f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic plan' WHERE request_id='{plan}'")
assert core.reconcile_plans() == 1
assert row(ptid)["state"] == "in_progress"                              # a stale attempt cannot finish the retry
db(f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic plan' WHERE request_id='{retry}'")
assert core.reconcile_plans() == 1
assert row(ptid)["state"] == "done" and row(ptid)["attempt_no"] == 2
assert db(f"SELECT evidence_ref FROM owner_console_task_book WHERE task_id={ptid}", "nobody") == \
    "sha256:" + db("SELECT SHA2('synthetic plan',256)")
assert core.reconcile_plans() == 0
assert db("SELECT COUNT(*) FROM task_mirror_event e LEFT JOIN task_mirror_applied p ON p.event_id=e.id WHERE p.event_id IS NULL") == "0"
db("UPDATE task_mirror_event SET attempt_status='x'", error="append_only")
db("DELETE FROM task_mirror_event", error="append_only")
note("onboarding: the first plan is task %d after the processor, with attempts, unknown_result on uncertainty, done with evidence" % ptid)

# The mirror fails in the processor: onboarding is untouched, the failure is recorded, and
# reconciliation repairs it once the cause is gone.
db("CREATE TRIGGER test_mirror_fail BEFORE INSERT ON task_event FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced_mirror_failure'")
broken = uid()
before = counts()
db(attempt(broken, "claude"))
db(f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic late plan' WHERE request_id='{broken}'")
assert db(f"SELECT status FROM owner_migration_attempt WHERE request_id='{broken}'") == "answered"
assert queued(broken) == 2 and failures(broken) == ""
assert core.reconcile_plans() == 0
assert counts() == before                                               # the processor left nothing half-written
# The queued new attempt fails; the queued answer finds no task to advance; reconciliation fails too.
assert failures(broken) == "sending:forced_mirror_failure,answered:forced_mirror_failure", failures(broken)
db("DROP TRIGGER test_mirror_fail")
assert core.reconcile_plans() == 1
btid = int(db(f"SELECT id FROM task WHERE idempotency_key='plan:{broken}'"))
assert row(btid)["state"] == "done" and db(f"SELECT origin FROM task WHERE id={btid}") == "owner"
assert db(f"SELECT evidence_ref FROM task WHERE id={btid}") == "sha256:" + db("SELECT SHA2('synthetic late plan',256)")
settled = counts()
assert core.reconcile_plans() == 0 and counts() == settled
db("CALL task_book_import_m3()")
assert counts() == settled
db("UPDATE task_mirror_failure SET error_code='x'", error="append_only")
db("DELETE FROM task_mirror_failure", error="append_only")
note("onboarding: a forced mirror failure in the processor keeps the onboarding write, is recorded, and reconciliation repairs it once")

# Another error than a rolled-back transaction in the queue write: onboarding proceeds in the
# caller's own transaction, the failure is recorded and reconciliation restores the events.
db("CREATE TRIGGER test_queue_fail BEFORE INSERT ON task_mirror_event FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced_queue_failure'")
lost, sibling = uid(), uid()
before = counts()
db(f"""START TRANSACTION;
{attempt(lost, "grok")};
UPDATE owner_migration_attempt SET status='answered',reply='synthetic unqueued plan' WHERE request_id='{lost}';
{attempt(sibling, "qwen")};
COMMIT""")
got = db(f"SELECT GROUP_CONCAT(CAST(status AS CHAR) ORDER BY CAST(status AS CHAR)) AS s FROM owner_migration_attempt WHERE request_id IN ('{lost}','{sibling}')")
assert got == "answered,sending", got
assert queued(lost) == 0 and queued(sibling) == 0 and counts() == before
assert failures(lost, sibling) == "sending:forced_queue_failure,answered:forced_queue_failure,sending:forced_queue_failure", \
    failures(lost, sibling)
db("DROP TRIGGER test_queue_fail")
assert core.reconcile_plans() == 2
assert db(f"SELECT CONCAT(state,':',origin,':',evidence_ref=CONCAT('sha256:',SHA2('synthetic unqueued plan',256))) "
          f"FROM task WHERE idempotency_key='plan:{lost}'") == "done:owner:1"
assert db(f"SELECT state FROM task WHERE idempotency_key='plan:{sibling}'") == "in_progress"
settled = counts()
assert core.reconcile_plans() == 0 and counts() == settled
note("mirror queue: another queue write error keeps the onboarding write and its transaction, is recorded, reconciliation restores it")

# Not even a failure row may fail onboarding: both writes fail, onboarding still commits.
db("CREATE TRIGGER test_queue_fail BEFORE INSERT ON task_mirror_event FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced_queue_failure'")
db("CREATE TRIGGER test_failure_row_fail BEFORE INSERT ON task_mirror_failure FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced_failure_row'")
unrecorded = uid()
before, failure_rows = counts(), db("SELECT COUNT(*) FROM task_mirror_failure")
db(f"""START TRANSACTION;
{attempt(unrecorded, "mistral")};
UPDATE owner_migration_attempt SET status='answered',reply='synthetic unrecorded plan' WHERE request_id='{unrecorded}';
COMMIT""")
assert db(f"SELECT status FROM owner_migration_attempt WHERE request_id='{unrecorded}'") == "answered"
assert counts() == before and db("SELECT COUNT(*) FROM task_mirror_failure") == failure_rows and queued(unrecorded) == 0
db("DROP TRIGGER test_failure_row_fail")
db("DROP TRIGGER test_queue_fail")
assert core.reconcile_plans() == 1
assert db(f"SELECT state FROM task WHERE idempotency_key='plan:{unrecorded}'") == "done"
note("mirror queue: a failing failure row still keeps the onboarding write and its transaction; reconciliation repairs it")

# Condition 1: a deadlock (1213, SQLSTATE 40001) is never consumed. The onboarding statement
# fails visibly with 1213 and leaves nothing; without the fixture the same write proceeds.
db("CREATE TRIGGER test_queue_deadlock BEFORE INSERT ON task_mirror_event FOR EACH ROW "
   "SIGNAL SQLSTATE '40001' SET MYSQL_ERRNO=1213, MESSAGE_TEXT='forced deadlock'")
dead = uid()
before, failure_rows, events = counts(), db("SELECT COUNT(*) FROM task_mirror_failure"), db("SELECT COUNT(*) FROM task_mirror_event")
refused_insert = mariadb("root", attempt(dead, "deepseek"))
refused_update = mariadb("root", f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic' WHERE request_id='{sibling}'")
refused_txn = mariadb("root", f"START TRANSACTION; {attempt(dead, 'deepseek')}; COMMIT")
for refused in (refused_insert, refused_update, refused_txn):
    assert refused.returncode and re.search(r"ERROR 1213 \(40001\)", refused.stderr), refused.stderr
print("deadlock in the queue write:", refused_insert.stderr.strip(), "|", refused_update.stderr.strip(), flush=True)
assert db(f"SELECT COUNT(*) FROM owner_migration_attempt WHERE request_id='{dead}'") == "0"
assert db(f"SELECT status FROM owner_migration_attempt WHERE request_id='{sibling}'") == "sending"
assert counts() == before and db("SELECT COUNT(*) FROM task_mirror_failure") == failure_rows
assert db("SELECT COUNT(*) FROM task_mirror_event") == events
db("DROP TRIGGER test_queue_deadlock")
db(attempt(dead, "deepseek"))
assert queued(dead) == 1 and core.reconcile_plans() == 1
assert db(f"SELECT state FROM task WHERE idempotency_key='plan:{dead}'") == "in_progress"
note("mirror queue: a deadlock (1213) in the queue write fails the onboarding statement visibly and is never consumed")

# Condition 2: another connection holds the lock of the plan's task row. Onboarding writes do
# not wait (default innodb_lock_wait_timeout), the mirror is deferred in the queue, and after
# the lock is released the processor brings the task to the right state.
held = int(db(f"SELECT id FROM task WHERE idempotency_key='plan:{sibling}'"))
held_attempts = row(held)["attempt_no"]
default_wait = db("SELECT @@innodb_lock_wait_timeout")
holder = subprocess.Popen([prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket, "--user=root",
                           "nexus", "-e", f"START TRANSACTION; SELECT id FROM task WHERE id={held} FOR UPDATE; DO SLEEP(10); ROLLBACK"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
time.sleep(2)
probe = mariadb("root", f"SET SESSION innodb_lock_wait_timeout=1; SELECT id FROM task WHERE id={held} FOR UPDATE")
assert probe.returncode and "1205" in probe.stderr, probe.stderr          # the lock is really held
second = uid()
events = int(db("SELECT COUNT(*) FROM task_mirror_event"))
timings = {}
for label, statement in (
        ("update to uncertain", f"UPDATE owner_migration_attempt SET status='uncertain' WHERE request_id='{sibling}'"),
        ("insert of attempt 2", attempt(second, "qwen", 2)),
        ("update to answered", f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic contended plan' "
                               f"WHERE request_id='{second}'")):
    started = time.monotonic()
    done_write = mariadb("root", statement)
    timings[label] = time.monotonic() - started
    assert done_write.returncode == 0, done_write.stderr
assert holder.poll() is None                                              # still holding while onboarding wrote
print("onboarding writes under a held task book lock (innodb_lock_wait_timeout=%s):" % default_wait,
      ", ".join(f"{k} {v:.3f} s" for k, v in timings.items()), flush=True)
assert all(v < 2 for v in timings.values()), timings
assert int(db("SELECT COUNT(*) FROM task_mirror_event")) == events + 3 and queued(second) == 2  # the mirror is deferred
assert db(f"SELECT state FROM task WHERE id={held}") == "in_progress"
holder.wait(timeout=30)
assert core.reconcile_plans() >= 1
assert row(held)["state"] == "done" and row(held)["attempt_no"] == held_attempts + 1
assert db(f"SELECT evidence_ref FROM task WHERE id={held}") == "sha256:" + db("SELECT SHA2('synthetic contended plan',256)")
note("mirror queue: a held task book lock does not delay onboarding (%s s max), the mirror is deferred and completes"
     % f"{max(timings.values()):.3f}")

# No duplicates: the same events are in the queue and carried by reconciliation from
# owner_migration_attempt. Processor and reconciliation in both orders, each twice.
PROC = {"queue": "task_mirror_drain_run", "reconcile": "task_plan_reconcile_attempts"}
for provider, order in (("kimi", ("queue", "reconcile")), ("cerebras", ("reconcile", "queue"))):
    first, last = uid(), uid()
    db(attempt(first, provider))
    db(f"UPDATE owner_migration_attempt SET status='uncertain' WHERE request_id='{first}'")
    db(attempt(last, provider, 2))
    db(f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic final plan {provider}' WHERE request_id='{last}'")
    assert queued(first) == 2 and queued(last) == 2
    plan_ref = db(f"SELECT CONCAT(thread_id,':',provider_id) FROM owner_migration_attempt WHERE request_id='{last}'")
    seen = []
    for _ in range(2):
        for step in order:
            db(f"CALL {PROC[step]}(@n)")
        seen.append((counts(), db(f"SELECT CONCAT(COUNT(*),':',GROUP_CONCAT(state),':',GROUP_CONCAT(origin),':',"
                                 f"GROUP_CONCAT(evidence_ref=CONCAT('sha256:',SHA2('synthetic final plan {provider}',256)))) "
                                 f"FROM task WHERE legacy_source='owner_migration_plan' AND legacy_id='{plan_ref}'")))
    assert seen[0] == seen[1], seen                                          # the second round changes nothing
    assert seen[0][1] == "1:done:owner:1", seen
    assert db(f"SELECT COUNT(*) FROM task_mirror_event e LEFT JOIN task_mirror_applied p ON p.event_id=e.id "
              f"WHERE e.request_id IN ('{first}','{last}') AND p.event_id IS NULL") == "0"
    print("no duplicates,", " then ".join(order), "twice:", seen[0][1],
          "attempt_no", db(f"SELECT attempt_no FROM task WHERE legacy_id='{plan_ref}' AND legacy_source='owner_migration_plan'"),
          flush=True)
note("mirror queue: queue and reconciliation in both orders, twice, give one plan per (thread, provider) in the latest attempt's state")

# ------------------------------------------------------------------ dependencies: cycle check on write
x = at("new")
y = int(db(f"SELECT depends_on_task_id FROM task_dependency WHERE task_id={x}"))
z = at("new")
core.add_dependency(z, x)
expect("dependency_cycle", core.add_dependency, y, z)
expect("dependency_cycle", core.add_dependency, z, z)
expect("invalid_transition", core.add_dependency, y, at("ready"))
note("dependencies: hard edge accepted, a cycle and a self edge rejected")

# ------------------------------------------------------------------ i) hash chain
assert chain_ok()
db("UPDATE task_event SET actor_ref='forged' WHERE id=1", error="append_only")
db("DELETE FROM task_event WHERE id=1", error="append_only")
forged = int(db("SELECT MAX(task_id) FROM task_event"))
db(f"CREATE TABLE test_event_copy AS SELECT * FROM task_event WHERE task_id={forged}")
db(f"UPDATE test_event_copy SET actor_ref='forged' WHERE seq=1")
assert db("""SELECT COUNT(*) FROM test_event_copy e WHERE BINARY e.hash<>BINARY task_event_digest(e.task_id,e.seq,e.event_type,
 e.from_state,e.to_state,e.actor_type,e.actor_ref,e.agent_id,e.idempotency_key,e.payload_json,e.row_version,e.lease_epoch,
 e.occurred_at,e.prev_hash)""") == "1"
db("DROP TABLE test_event_copy")
note("i) %s events verified: prev_hash links and SHA-256 digests; update and delete refused" % db("SELECT COUNT(*) FROM task_event"))

# ------------------------------------------------------------------ the production executor (PyMySQL), when installed
try:
    import pymysql
except ImportError:
    note("PyMySQLExecutor skipped: PyMySQL is not installed in this image")
else:
    from task_book import PyMySQLExecutor
    connection = pymysql.connect(unix_socket=socket, user="root", database="nexus", autocommit=True)
    real = CoreTasks(PyMySQLExecutor(connection))
    made = real.create(thread, "Synthetic executor task", assignee="agent-openai")
    assert made["state"] == "assigned" and made["task_id"] == int(db(f"SELECT MAX(id) FROM task"))
    try:
        real.step(made["task_id"], made["row_version"], "waiting_limit")
    except TaskBookError as err:
        assert err.code == "invalid_transition"
    else:
        raise AssertionError("invalid_transition expected")
    assert real.sweep() == 0
    connection.close()
    note("PyMySQLExecutor: result rows, signalled error codes and an empty sweep")

# reapply on a database with data keeps everything
before = counts()
db(SCHEMA)
assert counts() == before and chain_ok()
note("reapplying task-book.sql on live data changes nothing")
db(K1_PROTECTION)
db(K1_PROTECTION)
assert counts() == before and chain_ok()
# Replay order: every rerunnable unit again in manifest order (0031 before 0033) keeps the
# marker out of agent output. A unit after 0033 must not redefine the agent projections.
import json  # noqa: E402
manifest_units = json.loads((ROOT / "foundation/schema-migrations.json").read_text())["units"]
protection = [u["file"] for u in manifest_units].index("task-k1-message-protection.sql")
for unit in manifest_units[protection + 1:]:
    text = (ROOT / "foundation" / unit["file"]).read_text()
    assert not re.search(r"(?i)procedure\s+(?:nexus\.)?`?(agent_task_inbox|agent_task_read|owner_task_create)\b", text), unit["file"]
probe = owner.create(uid(), thread, m_msg, f"Synthetic probe {marker}", "agent-openai")["task_id"]
before = counts()
outputs.clear()
db(SCHEMA)                                       # unit 0031 alone, after 0033: an order property, recorded
RA.inbox(); RA.read(probe)
note(f"order: unit 0031 alone after 0033 {'returns' if marker in repr(outputs) else 'keeps out'} the owner title in agent output")
replayed = [u["id"] for u in manifest_units if u.get("rerunnable")]
for unit in manifest_units:
    if unit.get("rerunnable"):
        db((ROOT / "foundation" / unit["file"]).read_text())
assert counts() == before and chain_ok()
outputs.clear()
assert [r["title"] for r in RA.inbox() if r["task_id"] == probe] == [None]
for t in (probe, auto, labelled):
    RA.read(t)
assert marker not in repr(outputs)
assert_message_metadata(A, probe)
note(f"replaying the rerunnable units {' '.join(replayed)} in manifest order keeps the marker hidden; "
     f"no unit after {manifest_units[protection]['id']} redefines the agent projections")
db(PROJECTION_SQL)
db(PROJECTION_SQL)
assert counts() == before and chain_ok()
cloud_task = owner.create(uid(), thread, msg, "Synthetic custom heading", "agent-cloud")["task_id"]
assert_message_metadata(CLOUD, cloud_task)
assert [r["title"] for r in CLOUD.inbox() if r["task_id"] == cloud_task] == [None]
expect("scope_unavailable", UNBOUND.read, cloud_task)
local_only = owner.create(uid(), thread, None, "Owner-selected local task", "agent-openai")["task_id"]
assert A.read(local_only)["title"] == "Owner-selected local task"
assert owner_heading(local_only) == "Owner-selected local task"
assert [r["title"] for r in A.inbox() if r["task_id"] == local_only] == ["Owner-selected local task"]
standalone = A.create(thread, "Standalone title", "Standalone description", assignee="agent-openai")["task_id"]
projection = A.read(standalone)
assert (projection["title"], projection["description"], projection["message_body"]) == ("Standalone title", "Standalone description", None)
finish(A, standalone)
assert A.read(standalone)["evidence_ref"] == f"test:addressed-{standalone}"
note("message-linked tasks disclose workflow metadata only to scoped workers/reviewers, standalone fields preserved")
three_worker_scenario()
print("PASS task book:", len(checks), "checks")
