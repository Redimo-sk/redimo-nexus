#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only inside tools/test-manager-bootstrap.sh l0-decisions, against its private Unix socket.

Managers are the local OS accounts daemon, www-data and backup; list holds the manager role
without a binding, irc has no grant and nobody is the owner console. All data is synthetic.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import l0_decisions as l0  # noqa: E402

prefix, socket = sys.argv[1:3]
API = len(sys.argv) > 3 and sys.argv[3] == "--api"
checks = []


def ok(name):
    checks.append(name)


def db(statement, user="root", error=None):
    cmd = [prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket,
           "--user=" + user, "--batch", "--skip-column-names", "--default-character-set=utf8mb4", "nexus"]
    if user != "root":
        cmd = ["runuser", "-u", user, "--", "env", "LD_LIBRARY_PATH=" + os.environ.get("LD_LIBRARY_PATH", ""), *cmd]
    result = subprocess.run(cmd, input=statement, text=True, capture_output=True, timeout=30)
    if error:
        assert result.returncode and error in result.stderr, (statement[:120], error, result.stderr)
    else:
        assert result.returncode == 0, (statement[:200], result.stderr)
    return result.stdout.strip()


def hexs(text):
    return "CONVERT(X'" + text.encode("utf-8").hex() + "' USING utf8mb4)"


def key():
    return "req-" + uuid.uuid4().hex


def body(note="synthetic"):
    return {"plan": note, "steps": ["prepare", "apply"]}


def content(kind, production=False, summary="Synthetic proposal", note="synthetic"):
    return l0.canonical_content(kind, production, summary, body(note))


def propose(user, kind, production=False, note="synthetic", deadline=3600, request=None, error=None):
    text = content(kind, production, note=note)
    out = db(f"CALL l0_propose('{request or key()}',{hexs(text)},{deadline})", user, error)
    if error:
        return None
    pid, ver, fp = out.split("\t")
    assert fp == l0.fingerprint(text), (fp, l0.fingerprint(text))
    return int(pid), int(ver), fp


def revise(user, pid, note, deadline=3600, error=None):
    row = db(f"SELECT row_version,kind,production FROM l0_proposal WHERE id={pid}").split("\t")
    text = content(row[1], row[2] == "1", note=note)
    out = db(f"CALL l0_revise({pid},{row[0]},{hexs(text)},{deadline})", user, error)
    if error:
        return None
    _, ver, fp = out.split("\t")
    assert fp == l0.fingerprint(text)
    return int(ver), fp


def vote(user, pid, ver, fp, choice="approve", reason="synthetic reason", error=None):
    return db(f"CALL l0_vote({pid},{ver},'{fp}','{choice}','{reason}')", user, error)


def owner(pid, ver, fp, decision="approve", error=None):
    return db(f"CALL owner_l0_decide({pid},{ver},'{fp}','{decision}','synthetic owner reason')", "nobody", error)


def state(pid):
    return db(f"SELECT CONCAT(state,':',COALESCE(escalation_reason,'-')) FROM l0_proposal WHERE id={pid}")


def tally(pid):
    return db(f"SELECT CONCAT(approvals,':',rejections,':',abstentions) FROM l0_proposal_tally WHERE proposal_id={pid}")


def expire(pid):
    # Simulate the passage of time with an administrator change that is itself chained.
    db(f"UPDATE l0_proposal SET deadline_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND,row_version=row_version+1,"
       f"last_action='test_clock',last_detail=NULL WHERE id={pid}")


MANAGERS = ("daemon", "www-data", "backup")


def roster(*providers, bind=None):
    listing = "[" + ",".join(f'"{p}"' for p in providers) + "]"
    db(f"CALL owner_change_setup_roster(UUID(),(SELECT revision FROM owner_console_setup),'managers','{len(providers)}','{listing}')")
    db("CALL readiness_bind_selected_managers()")
    db("DELETE FROM l0_decision_voter")
    for login, provider in zip(bind or MANAGERS, providers):
        db(f"""INSERT INTO l0_decision_voter SELECT '{login}',i.agent_id FROM owner_manager_identity i
               JOIN provider p ON p.id=i.provider_id WHERE p.provider_key='{provider}'""")
    assert db("SELECT COUNT(*) FROM l0_roster") == str(len(providers))


def api_mode():
    """Exercise the Python module through pymysql as the calling OS account."""
    import pwd
    import pymysql
    user = pwd.getpwuid(os.getuid()).pw_name
    conn = pymysql.connect(unix_socket=socket, user=user, database="nexus", charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)
    with conn.cursor() as cur:
        if user == "nobody":
            cur.execute("SET ROLE nexus_owner_console")
            pending = l0.owner_pending(cur)
            assert pending and all(row["state"] in ("escalated", "open") for row in pending), pending
            print("API owner_pending", len(pending))
            return
        row = l0.propose(cur, key(), "routine", False, "API synthetic proposal", {"plan": "Prehľad ✓"}, 3600)
        status = l0.status(cur, row["proposal_id"])
        assert status["state"] == "escalated" and status["escalation_reason"] == "single_manager", status
        try:
            l0.vote(cur, row["proposal_id"], 1, "0" * 64, "approve", "x")
            raise AssertionError("wrong fingerprint accepted")
        except l0.DecisionError as err:
            assert err.code in ("fingerprint_mismatch", "voting_closed"), err.code
        print("API propose/status/vote-refusal", row["proposal_id"])


if API:
    api_mode()
    sys.exit(0)

# --- Canonical content and fingerprint agree with the database --------------------------------
tricky = l0.canonical_content("routine", True, "Súhrn \"úlohy\" bez údajov",
                              {"b": "x/y \\ \"q\"\nriadok\tstĺpec", "a": [True, False, None, "€😀"], "á": {"z": "1", "B": ""}})
db_fp = db(f"SELECT IF(l0_content_valid({hexs(tricky)}),SHA2({hexs(tricky)},256),'invalid')")
assert db_fp == l0.fingerprint(tricky), (db_fp, tricky)
for bad in ('{"body":{},"kind":"routine","production":false,"summary":"x y z"} ',
            '{"kind":"routine","body":{},"production":false,"summary":"x y z"}',
            '{"body":{"n":1},"kind":"routine","production":false,"summary":"x y z"}',
            '{"body":{"a":"\\u00e1"},"kind":"routine","production":false,"summary":"x y z"}',
            '{"body":{"a":"\\/"},"kind":"routine","production":false,"summary":"x y z"}'):
    assert db(f"SELECT l0_content_valid({hexs(bad)})") == "0", bad
for value in (1, 1.5, "\r"):
    try:
        l0.canonical_content("routine", False, "x y z", {"v": value})
        raise AssertionError(value)
    except ValueError:
        pass
ok("canonical content and SHA-256 fingerprint match the database; non-canonical content refused")

for login in (*MANAGERS, "list"):
    db(f"CREATE USER '{login}'@'localhost' IDENTIFIED VIA unix_socket; GRANT nexus_l0_manager TO '{login}'@'localhost';"
       f"SET DEFAULT ROLE nexus_l0_manager FOR '{login}'@'localhost'")
db("CREATE USER 'irc'@'localhost' IDENTIFIED VIA unix_socket")

# --- Routine ------------------------------------------------------------------------------------
roster("codex", "claude", "grok")
pid, ver, fp = propose("daemon", "routine")
assert state(pid) == "open:-"
vote("daemon", pid, ver, fp)
assert state(pid) == "open:-"
vote("www-data", pid, ver, fp)
assert state(pid) == "approved:-"
vote("backup", pid, ver, fp, error="voting_closed")
ok("routine: 2 of 3 approve")

pid, ver, fp = propose("daemon", "routine")
vote("daemon", pid, ver, fp)
vote("www-data", pid, ver, fp, "reject")
assert state(pid) == "escalated:disagreement"
owner(pid, ver, fp, "reject")
assert state(pid) == "rejected:disagreement"
ok("routine: 1 approve + 1 reject escalates to the owner")

pid, ver, fp = propose("daemon", "routine")
vote("daemon", pid, ver, fp, "abstain")
vote("www-data", pid, ver, fp, "abstain")
vote("backup", pid, ver, fp)
assert state(pid) == "escalated:no_quorum"
ok("routine: everyone voted without two approvals escalates")

# --- Votes, identities and permissions ----------------------------------------------------------
pid, ver, fp = propose("daemon", "routine")
vote("www-data", pid, ver, "f" * 64, error="fingerprint_mismatch")
vote("www-data", pid, ver + 1, fp, error="fingerprint_mismatch")
vote("www-data", pid, ver, fp)
assert vote("www-data", pid, ver, fp) == f"{pid}\topen"
vote("www-data", pid, ver, fp, "reject", error="vote_conflict")
assert db(f"SELECT COUNT(*) FROM l0_vote WHERE proposal_id={pid}") == "1"
vote("list", pid, ver, fp, error="not_a_manager")
vote("irc", pid, ver, fp, error="denied")
vote("nobody", pid, ver, fp, error="denied")
db(f"INSERT INTO l0_vote VALUES({pid},{ver},'{fp}',1,1,'x','openai','approve','x',NOW())", "daemon", "denied")
db(f"UPDATE l0_proposal SET state='approved' WHERE id={pid}", "daemon", "denied")
db("INSERT INTO l0_decision_voter VALUES('list',1)", "list", "denied")
db("SELECT * FROM l0_vote", "daemon", "denied")
db(f"CALL owner_l0_decide({pid},{ver},'{fp}','approve','x')", "daemon", "denied")
# The owner approves only what the rules handed over, but may stop an open proposal.
owner(pid, ver, fp, "approve", error="owner_decision_not_required")
propose("daemon", "routine", request="req-duplicate-1")
again = propose("daemon", "routine", request="req-duplicate-1")
assert again[0] == int(db("SELECT id FROM l0_proposal WHERE idempotency_key='req-duplicate-1'"))
propose("daemon", "routine", note="other", request="req-duplicate-1", error="request_conflict")
propose("www-data", "routine", request="req-duplicate-1", error="request_conflict")
bad_summary = l0.canonical_content("routine", False, "Kontakt jan@example.test", {})
db(f"CALL l0_propose('{key()}',{hexs(bad_summary)},3600)", "daemon", "summary_not_allowed")
phone_summary = l0.canonical_content("routine", False, "Volaj 0905 123 456", {})
db(f"CALL l0_propose('{key()}',{hexs(phone_summary)},3600)", "daemon", "summary_not_allowed")
dated = l0.canonical_content("routine", False, "Okno zálohy od 3. 12. 2026", {})
db(f"CALL l0_propose('{key()}',{hexs(dated)},3600)", "daemon")
db(f"CALL l0_propose('{key()}',{hexs(content('routine'))},10)", "daemon", "invalid_deadline")
ok("votes: wrong fingerprint refused, identical replay idempotent, changed vote refused")
ok("rights: unbound, ungranted and owner logins cannot vote; no table access; no vote on behalf of another")

# --- Deadline -----------------------------------------------------------------------------------
pid, ver, fp = propose("daemon", "routine")
vote("daemon", pid, ver, fp)
expire(pid)
assert db(f"SELECT CONCAT(awaiting_owner,':',escalation_reason) FROM owner_console_l0_decisions WHERE proposal_id={pid}", "nobody") == "1:deadline"
vote("www-data", pid, ver, fp, error="deadline_passed")
assert state(pid) == "escalated:deadline"
assert db(f"SELECT COUNT(*) FROM l0_vote WHERE proposal_id={pid}") == "1"
pid2, ver2, fp2 = propose("daemon", "serious")
expire(pid2)
db("CALL l0_refresh()", "nobody")
assert state(pid2) == "escalated:deadline"
owner(pid2, ver2, fp2)
assert state(pid2) == "owner_decided:deadline"
ok("deadline: an expired proposal escalates on the next vote or refresh; owner decides")

# --- Serious and versions -----------------------------------------------------------------------
pid, ver, fp = propose("daemon", "serious")
for login in MANAGERS[:2]:
    vote(login, pid, ver, fp)
assert state(pid) == "open:-"
vote("backup", pid, ver, fp)
assert state(pid) == "approved:-"
ok("serious: 3 of 3 on the identical version approve")

pid, ver1, fp1 = propose("daemon", "serious", note="v1")
vote("daemon", pid, ver1, fp1)
ver2, fp2 = revise("daemon", pid, "v2")
assert tally(pid) == "0:0:0"
vote("www-data", pid, ver1, fp1, error="stale_version")
vote("www-data", pid, ver2, fp1, error="fingerprint_mismatch")
vote("www-data", pid, ver2, fp2)
ver3, fp3 = revise("daemon", pid, "v3")
vote("backup", pid, ver3, fp3)
assert state(pid) == "open:-" and tally(pid) == "1:0:0"
assert db(f"SELECT COUNT(*) FROM l0_vote WHERE proposal_id={pid}") == "3"
revise("www-data", pid, "v4", error="not_author")
ok("serious: three approvals on different versions do not approve; a new version voids older votes")
for login in MANAGERS[:2]:
    vote(login, pid, ver3, fp3)
assert state(pid) == "approved:-"

# --- Execution and verification -----------------------------------------------------------------
db(f"CALL l0_execute_begin({pid},{ver2},'{fp2}','{key()}')", "daemon", "version_not_approved")
db(f"CALL l0_execute_begin({pid},{ver3},'{fp2}','{key()}')", "daemon", "fingerprint_mismatch")
open_pid, open_ver, open_fp = propose("daemon", "routine")
db(f"CALL l0_execute_begin({open_pid},{open_ver},'{open_fp}','{key()}')", "daemon", "not_approved")
rejected = propose("daemon", "routine")
vote("www-data", *rejected, "reject")
owner(*rejected, "reject")
db(f"CALL l0_execute_begin({rejected[0]},{rejected[1]},'{rejected[2]}','{key()}')", "daemon", "not_approved")
run = key()
first = db(f"CALL l0_execute_begin({pid},{ver3},'{fp3}','{run}')", "daemon")
assert db(f"CALL l0_execute_begin({pid},{ver3},'{fp3}','{run}')", "daemon") == first
db(f"CALL l0_execute_begin({pid},{ver3},'{fp3}','{key()}')", "www-data", "already_executing")
assert state(pid) == "executing:-"
db(f"CALL l0_verify({pid},'ok',REPEAT('c',64))", "www-data", "not_executed")
db(f"CALL l0_execute_finish({pid},'{run}','succeeded','evidence:synthetic-run')", "www-data", "execution_unavailable")
db(f"CALL l0_execute_finish({pid},'{run}','succeeded','evidence:synthetic-run')", "daemon")
db(f"CALL l0_execute_finish({pid},'{run}','succeeded','evidence:synthetic-run')", "daemon")
db(f"CALL l0_execute_finish({pid},'{run}','failed','evidence:other')", "daemon", "execution_finished")
assert state(pid) == "executed:-"
db(f"CALL l0_verify({pid},'ok',REPEAT('c',64))", "daemon", "verifier_must_differ")
db(f"CALL l0_verify({pid},'ok',REPEAT('c',64))", "www-data")
assert state(pid) == "verified:-"
assert db(f"""SELECT CONCAT(v.result,':',v.verifier_login,':',e.executor_login,':',e.outcome,':',e.version_no)
              FROM l0_verification v JOIN l0_execution e ON e.id=v.execution_id WHERE v.proposal_id={pid}""") == \
    f"ok:www-data@localhost:daemon@localhost:succeeded:{ver3}"
ok("execution: refused before the final decision and for another version; idempotent start and finish")
ok("verification: separate record by a different login")

# --- Outage fix ---------------------------------------------------------------------------------
pid, ver, fp = propose("daemon", "outage_fix")
vote("daemon", pid, ver, fp)
vote("www-data", pid, ver, fp)
assert state(pid) == "escalated:outage_unproven"
db("CALL l0_outage_record('node-c','grok',UTC_TIMESTAMP(6)-INTERVAL 5 MINUTE,REPEAT('d',64),'synthetic-probe')", "irc", "denied")
outage = db("CALL l0_outage_record('node-c','grok',UTC_TIMESTAMP(6)-INTERVAL 5 MINUTE,REPEAT('d',64),'synthetic-probe')", "daemon")
db("CALL l0_outage_record('node-c',NULL,UTC_TIMESTAMP(6),REPEAT('d',64),'synthetic-probe')", "www-data", "outage_already_recorded")
pid, ver, fp = propose("daemon", "outage_fix")
vote("daemon", pid, ver, fp)
assert state(pid) == "open:-"
vote("www-data", pid, ver, fp)
assert state(pid) == "approved:-"
db(f"CALL l0_outage_clear({outage})", "www-data")
pid, ver, fp = propose("daemon", "outage_fix")
vote("daemon", pid, ver, fp)
vote("www-data", pid, ver, fp)
assert state(pid) == "escalated:outage_unproven"
ok("outage_fix: 2 of 2 with active outage evidence approve; without evidence escalate")

# --- Data loss restore and owner personal --------------------------------------------------------
pid, ver, fp = propose("daemon", "data_loss_restore")
assert state(pid) == "escalated:owner_only"
for login in MANAGERS:
    vote(login, pid, ver, fp)
assert state(pid) == "escalated:owner_only" and tally(pid) == "3:0:0"
db(f"CALL l0_execute_begin({pid},{ver},'{fp}','{key()}')", "daemon", "not_approved")
owner(pid, ver, "e" * 64, error="fingerprint_mismatch")
owner(pid, ver, fp)
assert state(pid).startswith("owner_decided:")
owner(pid, ver, fp)
owner(pid, ver, fp, "reject", error="already_decided")
ok("data_loss_restore: 3 of 3 advisory votes never suffice; the owner decision does")

pid, ver, fp = propose("daemon", "owner_personal")
assert state(pid) == "escalated:owner_only"
vote("www-data", pid, ver, fp, error="owner_only")
vote("daemon", pid, ver, fp, error="owner_only")
owner(pid, ver, fp)
assert state(pid).startswith("owner_decided:")
ok("owner_personal: no voting, owner only")

# --- Concurrency --------------------------------------------------------------------------------
def attempt(args):
    login, choice, pid, ver, fp = args
    try:
        vote(login, pid, ver, fp, choice)
        return "ok"
    except AssertionError as error:
        assert "voting_closed" in str(error), str(error)
        return "closed"

for round_no in range(4):
    pid, ver, fp = propose("daemon", "routine")
    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = list(pool.map(attempt, [(login, "approve", pid, ver, fp) for login in MANAGERS]))
    assert sorted(outcomes) == ["closed", "ok", "ok"] and state(pid) == "approved:-" and tally(pid) == "2:0:0", outcomes
    pid, ver, fp = propose("daemon", "routine")
    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = list(pool.map(attempt, [("daemon", "approve", pid, ver, fp), ("www-data", "approve", pid, ver, fp),
                                           ("backup", "reject", pid, ver, fp)]))
    final = state(pid)
    if final == "approved:-":
        assert outcomes[2] == "closed" and tally(pid) == "2:0:0", (outcomes, tally(pid))
    else:
        assert final == "escalated:disagreement" and outcomes[2] == "ok", (final, outcomes)
        assert db(f"SELECT COUNT(*) FROM l0_vote WHERE proposal_id={pid} AND choice='reject'") == "1"
ok("concurrency: simultaneous votes serialise to one consistent outcome")

# --- Two and one managers -----------------------------------------------------------------------
roster("codex", "claude")
pid, ver, fp = propose("daemon", "routine")
vote("daemon", pid, ver, fp)
assert state(pid) == "open:-"
vote("www-data", pid, ver, fp)
assert state(pid) == "approved:-"
vote("backup", pid, ver, fp, error="not_a_manager")
pid, ver, fp = propose("daemon", "outage_fix")
assert state(pid) == "escalated:outage_rule"
ok("routine: with 2 managers both must approve")

roster("codex")
pid, ver, fp = propose("daemon", "routine")
assert state(pid) == "escalated:single_manager"
vote("daemon", pid, ver, fp, error="voting_closed")
owner(pid, ver, fp)
assert state(pid).startswith("owner_decided:")
pid, ver, fp = propose("daemon", "serious")
assert state(pid) == "escalated:single_manager"
ok("routine and serious: with 1 manager the owner decides")
if subprocess.run([sys.executable, "-c", "import pymysql"], capture_output=True).returncode == 0:
    for login in ("daemon", "nobody"):
        result = subprocess.run(["runuser", "-u", login, "--", "env", "LD_LIBRARY_PATH=" + os.environ.get("LD_LIBRARY_PATH", ""),
                                 "PYTHONPATH=" + os.environ.get("PYTHONPATH", ""), sys.executable, "-B", __file__,
                                 prefix, socket, "--api"], capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr
        print(result.stdout.strip())
    ok("Python API: propose, status, refusal and owner_pending through pymysql")
else:
    print("SKIP Python API through pymysql: driver not installed in this image")

# --- Production: another family than the author --------------------------------------------------
roster("groq", "cerebras", "codex", bind=("www-data", "backup", "daemon"))
db("""UPDATE agent a JOIN owner_manager_identity i ON i.agent_id=a.id JOIN provider p ON p.id=i.provider_id
      SET a.model_family='meta' WHERE p.provider_key IN ('groq','cerebras')""")
assert db("SELECT GROUP_CONCAT(provider_key,'=',model_family ORDER BY provider_key) FROM l0_roster") == \
    "cerebras=meta,codex=openai,groq=meta"
pid, ver, fp = propose("www-data", "routine", production=True)
vote("www-data", pid, ver, fp)
vote("backup", pid, ver, fp)
assert state(pid) == "open:-" and tally(pid) == "2:0:0"
vote("daemon", pid, ver, fp)
assert state(pid) == "approved:-"
pid, ver, fp = propose("www-data", "routine", production=True)
vote("daemon", pid, ver, fp)
assert state(pid) == "open:-"
vote("www-data", pid, ver, fp)
assert state(pid) == "approved:-"
pid, ver, fp = propose("www-data", "routine", production=True)
vote("www-data", pid, ver, fp)
vote("backup", pid, ver, fp)
expire(pid)
db("CALL l0_refresh()", "daemon")
assert state(pid) == "escalated:deadline"
owner(pid, ver, fp)
assert state(pid).startswith("owner_decided:")
roster("groq", "cerebras", bind=("www-data", "backup"))
pid, ver, fp = propose("www-data", "serious", production=True)
vote("www-data", pid, ver, fp)
vote("backup", pid, ver, fp)
assert state(pid) == "escalated:production_family"
owner(pid, ver, fp)
assert state(pid).startswith("owner_decided:")
ok("production: two approvals from the author's family do not suffice; another family or the owner does")

# --- Event chain, immutability and reapply ------------------------------------------------------
chain = """SELECT COUNT(*) FROM l0_decision_event e LEFT JOIN l0_decision_event p ON p.proposal_id=e.proposal_id AND p.seq=e.seq-1
WHERE NOT(e.previous_hash<=>p.event_hash) OR (e.seq>1 AND p.seq IS NULL) OR BINARY e.event_hash<>BINARY l0_event_digest(e.proposal_id,e.seq,
e.action,e.old_state,e.new_state,e.version_no,e.fingerprint,e.detail_sha256,e.actor_ref,e.occurred_at,e.previous_hash)"""
assert db(chain) == "0"
assert db("SELECT COUNT(*) FROM l0_proposal p WHERE p.row_version<>(SELECT MAX(seq) FROM l0_decision_event e WHERE e.proposal_id=p.id)") == "0"
events = int(db("SELECT COUNT(*) FROM l0_decision_event"))
assert events > 100, events
db("UPDATE l0_decision_event SET actor_ref='forged' LIMIT 1", error="immutable_record")
db("DELETE FROM l0_vote LIMIT 1", error="immutable_record")
db("UPDATE l0_proposal_version SET content='{}' LIMIT 1", error="immutable_record")
db("UPDATE l0_proposal SET state='approved' WHERE state='open' LIMIT 1", error="row_version_required")
ok(f"event chain: {events} SHA-256 chained events verified; records are immutable")

counts = "SELECT CONCAT((SELECT COUNT(*) FROM l0_proposal),':',(SELECT COUNT(*) FROM l0_vote),':',(SELECT COUNT(*) FROM l0_decision_event),':',(SELECT COUNT(*) FROM l0_provider_family))"
before = db(counts)
schema = (ROOT / "foundation/l0-decisions.sql").read_text()
db(schema)
db(schema)
assert db(counts) == before and db(chain) == "0"
ok("schema reapply is idempotent")
for name in checks:
    print("PASS", name)
print(f"PASS l0-decisions: {len(checks)} checks")
