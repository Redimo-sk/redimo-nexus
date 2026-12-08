#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Units 0068 (state per recipient) and 0069 (working mark) on the private MariaDB of
tools/test-bridge-turn-state.sh. Fixtures follow tools/test_addressed_message_bridge.py; the registrar
login and an impostor get test passwords only inside the throwaway instance. Codes only, no text."""
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
import unittest
import uuid

import pymysql
from pymysql.constants import CLIENT

prefix, SOCK = sys.argv[1:3]
if os.environ.get("NEXUS_QA_PRIVATE_DB") != SOCK:
    sys.exit("run only through tools/test-bridge-turn-state.sh (throwaway instance)")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import bridge_turn_activity as bta  # noqa: E402

PW = secrets.token_hex(16)
IMPOSTOR = "qa-turn-impostor"


def connect(user="root", password="", database="nexus"):
    return pymysql.connect(unix_socket=SOCK, user=user, password=password, database=database, autocommit=True,
                           client_flag=CLIENT.MULTI_STATEMENTS)


R = connect()


def q(sql, args=None, conn=None):
    with (conn or R).cursor() as c:
        c.execute(sql, args)
        rows = c.fetchall()
        while c.nextset():
            rows = c.fetchall() or rows
    return rows


def registrar():
    return connect(bta.REGISTRAR, PW, None)  # like the module: no database, no grant needed


for login in (bta.REGISTRAR, IMPOSTOR):
    q("CREATE USER IF NOT EXISTS %s@'localhost' IDENTIFIED BY %s", (login, PW))
    q("ALTER USER %s@'localhost' IDENTIFIED BY %s", (login, PW))
counter = 0


def route():
    """One worker session (grok seat, project thread) with a live worker peer on its own connection."""
    global counter
    counter += 1
    user, sid, cid = "qa-turn-%d" % counter, str(uuid.uuid4()), str(uuid.uuid4())
    q(f"""
    SET @p=(SELECT id FROM provider WHERE provider_key='grok'), @o=(SELECT id FROM person WHERE person_key='foundation-owner');
    INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,created_by)
      VALUES('{user}',@p,'fixture','fixture','usage','fixture','fixture','fixture');
    SET @sub=LAST_INSERT_ID();
    INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,created_by)
      VALUES(@p,'{user}','api_worker','allowed','https://example.invalid',UTC_TIMESTAMP(),'fixture','fixture');
    INSERT INTO seat(seat_key,subscription_id,provider_id,product,allowed_rule_id,status,source,owner_person_id,created_by)
      VALUES('{user}',@sub,@p,'fixture',LAST_INSERT_ID(),'active','fixture',@o,'fixture');
    SET @s=LAST_INSERT_ID();
    INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,status,trust_level_code,source,owner_person_id,created_by)
      VALUES('{user}','fixture','worker','xai',@s,'active','D2','fixture',@o,'fixture');
    SET @a=LAST_INSERT_ID();
    INSERT INTO app_client(device_id,product,agent_id,signed_in_seat_id,auth_state,source,owner_person_id,created_by)
      SELECT id,'fixture',@a,@s,'signed_in','fixture',@o,'fixture' FROM device WHERE device_key='synthetic-test-device';
    INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows)
      VALUES('{cid}',@a,@s,LAST_INSERT_ID(),'{user}','subscription','fixture','weekly');
    INSERT INTO readiness_selected VALUES(@a,'{cid}');
    INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by)
      VALUES('{user}','fixture','active','fixture',@o,'fixture');
    SET @project=LAST_INSERT_ID();
    INSERT INTO project_member(project_id,agent_id,member_role,source,created_by) VALUES(@project,@a,'developer','fixture','fixture');
    INSERT INTO owner_thread(thread_key,owner_id,project_id,title) VALUES('{user}',@o,@project,'test');
    SET @th=LAST_INSERT_ID();
    INSERT INTO task_agent_scope VALUES(@a,@th);
    INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('{user}',@a,task_now());
    INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until)
      SELECT '{sid}','{user}',@a,c.connection_id,c.generation,@project,@th,task_now()+INTERVAL 1 HOUR
      FROM readiness_connection c WHERE c.connection_id='{cid}';
    """)
    return {"user": user, "sid": sid, "cid": cid, "peer": live_peer(sid)}


def live_peer(sid):
    w, inc = connect(), str(uuid.uuid4())
    assert q("SELECT GET_LOCK(%s,0)", ("nexus.bridge." + inc,), w)[0][0] == 1
    q("INSERT INTO bridge_live_peer VALUES(%s,%s,%s)", (sid, w.thread_id(), inc))
    return w


def message(r):
    rows = q(f"""
    SET @t=(SELECT id FROM owner_thread WHERE thread_key='{r['user']}');
    INSERT INTO owner_message(thread_id,request_id,body) VALUES(@t,UUID(),'fixture');
    SET @m=LAST_INSERT_ID(),@prov=(SELECT id FROM provider WHERE provider_key='grok');
    INSERT INTO owner_message_recipient VALUES(@m,@prov);
    INSERT INTO task(idempotency_key,title,thread_id,message_id,project_id,origin,created_by_ref,state,
      assigned_agent_id,recipient_provider_id,lease_login,lease_session,lease_epoch,attempt_no,lease_expires_at,created_at,updated_at)
    SELECT UUID(),'fixture',@t,@m,project_id,'owner','fixture','claimed',agent_id,@prov,'{r['user']}@localhost','{r['sid']}',1,1,
      task_now()+INTERVAL 1 HOUR,task_now(),task_now() FROM bridge_work_session WHERE session_id='{r['sid']}';
    SELECT @m;""")
    return int(rows[0][0])


def deliver(r, mid, sid=None, valid="INTERVAL 1 HOUR"):
    q(f"""INSERT INTO bridge_manual_delivery(session_id,message_id,task_id,attempt_no,lease_epoch,source_sha,export_text,export_sha,approval_ref,valid_until)
      SELECT '{sid or r['sid']}',m.id,t.id,t.attempt_no,t.lease_epoch,SHA2(m.body,256),CONCAT('approved: ',m.body),
      SHA2(CONCAT('approved: ',m.body),256),UUID(),task_now()+{valid}
      FROM owner_message m JOIN task t ON t.message_id=m.id WHERE m.id={int(mid)}""")


def mark(mid, column, sid):
    q(f"UPDATE bridge_manual_delivery SET {column}=task_now() WHERE message_id=%s AND session_id=%s", (mid, sid))


def state(mid):
    rows = q("SELECT state,reason,working,connection_id FROM owner_bridge_state WHERE message=%s", (mid,))
    assert len(rows) == 1, rows
    return rows[0][0], rows[0][1], rows[0][2]


def wait(pred, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(.05)
    return pred()


def away_from_bucket_edge():
    if float(q("SELECT UNIX_TIMESTAMP(SYSDATE(6)) MOD 30")[0][0]) > 26:
        time.sleep(4.5)


def turn_name(r, mid, age, conn=R):
    return q("SELECT CONCAT('nexus.turn.',LEFT(SHA2(CONCAT_WS('/','turn-v1',%s,%s,%s,"
             "FLOOR(UNIX_TIMESTAMP(SYSDATE(6))/30)-%s),256),48))", (r["sid"], r["cid"], mid, age), conn)[0][0]


class Alive:
    def __init__(self):
        self.on = True

    def __call__(self):
        return self.on


def received(r):
    mid = message(r)
    deliver(r, mid)
    mark(mid, "offered_at", r["sid"])
    mark(mid, "acknowledged_at", r["sid"])
    return mid


class States(unittest.TestCase):
    def test_lifecycle_per_recipient(self):
        r = route()
        mid = message(r)
        self.assertEqual(state(mid), ("stored", None, 0))
        deliver(r, mid)
        self.assertEqual(state(mid), ("stored", None, 0))
        mark(mid, "offered_at", r["sid"])
        self.assertEqual(state(mid), ("delivered", None, 0))
        mark(mid, "acknowledged_at", r["sid"])
        self.assertEqual(state(mid), ("received", None, 0))  # ACK alone never shows the mark
        q("UPDATE bridge_manual_delivery SET answer='fixture reply',answered_at=task_now() WHERE message_id=%s", (mid,))
        self.assertEqual(state(mid), ("answered", None, 0))
        q("UPDATE bridge_work_session SET ended_at=task_now() WHERE session_id=%s", (r["sid"],))
        self.assertEqual(state(mid), ("answered", None, 0))  # a normal end after the answer is no failure

    def test_failures(self):
        r = route()
        revoked = received(r)
        mark(revoked, "revoked_at", r["sid"])
        self.assertEqual(state(revoked), ("failed", "revoked", 0))
        expiring = message(r)
        deliver(r, expiring, valid="INTERVAL 2 SECOND")
        self.assertTrue(wait(lambda: state(expiring) == ("failed", "expired", 0)))
        open_ = received(r)
        q("UPDATE bridge_work_session SET ended_at=task_now() WHERE session_id=%s", (r["sid"],))
        self.assertEqual(state(open_), ("failed", "session_ended", 0))

    def test_newest_session_and_answered_win(self):
        r = route()
        mid = received(r)
        mark(mid, "revoked_at", r["sid"])
        q("UPDATE bridge_work_session SET ended_at=task_now() WHERE session_id=%s", (r["sid"],))
        second = str(uuid.uuid4())
        q("""INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until)
             SELECT %s,login_name,agent_id,connection_id,generation,project_id,thread_id,task_now()+INTERVAL 2 HOUR
             FROM bridge_work_session WHERE session_id=%s""", (second, r["sid"]))
        deliver(r, mid, sid=second)
        self.assertEqual(state(mid), ("stored", None, 0))
        mark(mid, "offered_at", second)
        self.assertEqual(state(mid), ("delivered", None, 0))
        other = route()
        m2 = received(other)
        q("UPDATE bridge_manual_delivery SET answer='a',answered_at=task_now() WHERE message_id=%s", (m2,))
        q("UPDATE bridge_work_session SET ended_at=task_now() WHERE session_id=%s", (other["sid"],))
        newer = str(uuid.uuid4())
        q("""INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until)
             SELECT %s,login_name,agent_id,connection_id,generation,project_id,thread_id,task_now()+INTERVAL 2 HOUR
             FROM bridge_work_session WHERE session_id=%s""", (newer, other["sid"]))
        deliver(other, m2, sid=newer)
        self.assertEqual(state(m2), ("answered", None, 0))

    def test_draft_and_foreign_thread_hidden(self):
        r = route()
        mid = message(r)
        q("UPDATE owner_message SET draft_provider_id=(SELECT id FROM provider WHERE provider_key='grok') WHERE id=%s", (mid,))
        self.assertEqual(q("SELECT COUNT(*) FROM owner_bridge_state WHERE message=%s", (mid,))[0][0], 0)


class WorkingMark(unittest.TestCase):
    def test_mark_only_while_the_provider_works(self):
        r = route()
        mid = message(r)
        deliver(r, mid)
        alive = Alive()
        mark(mid, "offered_at", r["sid"])
        with bta.working(r["sid"], r["cid"], str(mid), alive, connect=registrar, renew=.2) as m:
            self.assertTrue(wait(lambda: m.held is not None))
            self.assertEqual(state(mid), ("delivered", None, 0))  # lock without ACK: no mark
            mark(mid, "acknowledged_at", r["sid"])
            self.assertEqual(state(mid), ("received", None, 1))
            self.assertEqual(q("SELECT COUNT(*) FROM bridge_turn_activity WHERE message_id=%s", (mid,))[0][0], 1)
            alive.on = False                                      # provider or worker gone
            self.assertTrue(wait(lambda: state(mid) == ("received", None, 0)))
            self.assertIsNone(m.held)
        alive.on = True
        with bta.working(r["sid"], r["cid"], str(mid), alive, connect=registrar, renew=.2) as m:
            self.assertTrue(wait(lambda: state(mid)[2] == 1))
        self.assertEqual(state(mid), ("received", None, 0))       # leaving the provider run clears it
        self.assertEqual(m.errors, 0)

    def test_mark_clears_on_revoke_answer_end_and_peer_loss(self):
        for event in ("revoked", "answered", "ended", "peer", "selection"):
            r = route()
            mid = received(r)
            with bta.working(r["sid"], r["cid"], str(mid), Alive(), connect=registrar, renew=.2):
                self.assertTrue(wait(lambda: state(mid)[2] == 1), event)
                if event == "revoked":
                    mark(mid, "revoked_at", r["sid"])
                elif event == "answered":
                    q("UPDATE bridge_manual_delivery SET answer='a',answered_at=task_now() WHERE message_id=%s", (mid,))
                elif event == "ended":
                    q("UPDATE bridge_work_session SET ended_at=task_now() WHERE session_id=%s", (r["sid"],))
                elif event == "peer":
                    r["peer"].close()
                else:
                    q("DELETE FROM readiness_selected WHERE connection_id=%s", (r["cid"],))
                self.assertTrue(wait(lambda: state(mid)[2] == 0), event)
                self.assertEqual(q("SELECT COUNT(*) FROM bridge_turn_activity WHERE message_id=%s", (mid,))[0][0], 0)

    def test_mark_clears_on_delivery_expiry(self):
        r = route()
        mid = message(r)
        deliver(r, mid, valid="INTERVAL 3 SECOND")
        mark(mid, "offered_at", r["sid"])
        mark(mid, "acknowledged_at", r["sid"])
        with bta.working(r["sid"], r["cid"], str(mid), Alive(), connect=registrar, renew=.2):
            self.assertTrue(wait(lambda: state(mid)[2] == 1))
            self.assertTrue(wait(lambda: state(mid) == ("failed", "expired", 0)))

    def test_only_the_registrar_and_three_buckets(self):
        r = route()
        mid = received(r)
        away_from_bucket_edge()
        imp = connect(IMPOSTOR, PW, None)
        self.assertEqual(q("SELECT GET_LOCK(%s,0)", (turn_name(r, mid, 0),), imp)[0][0], 1)
        self.assertEqual(state(mid)[2], 0)                       # any other login is ignored
        with bta.working(r["sid"], r["cid"], str(mid), Alive(), connect=registrar, renew=.2) as m:
            time.sleep(.6)
            self.assertIsNone(m.held)                            # taken by someone else: no mark
            self.assertEqual(state(mid)[2], 0)
        imp.close()
        reg = registrar()
        for age, shown in ((3, 0), (2, 1), (0, 1)):
            away_from_bucket_edge()
            name = turn_name(r, mid, age, reg)
            self.assertEqual(q("SELECT GET_LOCK(%s,0)", (name,), reg)[0][0], 1)
            self.assertEqual(state(mid)[2], shown, age)           # older than 90 s is not shown
            q("SELECT RELEASE_LOCK(%s)", (name,), reg)
        self.assertEqual(q("SELECT GET_LOCK(%s,0)", (turn_name(r, mid, 0, reg),), reg)[0][0], 1)
        self.assertEqual(state(mid)[2], 1)
        reg.close()                                              # the launcher's connection or process ends
        self.assertTrue(wait(lambda: state(mid)[2] == 0))

    def test_mark_bound_to_message_session_and_connection(self):
        a, b = route(), route()
        ma, mb = received(a), received(b)
        with bta.working(a["sid"], a["cid"], str(mb), Alive(), connect=registrar, renew=.2) as m:
            self.assertTrue(wait(lambda: m.held is not None))
            self.assertEqual((state(ma)[2], state(mb)[2]), (0, 0))  # wrong session for b, wrong message for a
        with bta.working(a["sid"], b["cid"], str(ma), Alive(), connect=registrar, renew=.2) as m:
            self.assertTrue(wait(lambda: m.held is not None))
            self.assertEqual(state(ma)[2], 0)
        with bta.working(a["sid"], a["cid"], str(ma), Alive(), connect=registrar, renew=.2):
            self.assertTrue(wait(lambda: state(ma)[2] == 1))
            self.assertEqual(state(mb)[2], 0)

    def test_failures_never_break_the_work(self):
        def broken():
            raise pymysql.err.OperationalError(1045, "denied")
        ran = []
        with bta.working(str(uuid.uuid4()), str(uuid.uuid4()), "7", Alive(), connect=broken, renew=.05) as m:
            time.sleep(.3)
            ran.append(1)
        self.assertEqual(ran, [1])
        self.assertGreater(m.errors, 0)
        for bad in (("x", str(uuid.uuid4()), "1"), (str(uuid.uuid4()), str(uuid.uuid4()), "0"),
                    (str(uuid.uuid4()), str(uuid.uuid4()), "1; DROP"), (str(uuid.uuid4()).upper(), str(uuid.uuid4()), "1")):
            with bta.working(*bad, Alive(), connect=broken) as m:
                self.assertIsNone(m)

    def test_no_new_writer_table_or_grant(self):
        self.assertEqual(q("SELECT TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' "
                           "AND TABLE_NAME IN ('bridge_turn_activity','owner_bridge_state') ORDER BY TABLE_NAME"),
                         (("VIEW",), ("VIEW",)))
        grants = q("SELECT GRANTEE,TABLE_NAME,PRIVILEGE_TYPE FROM information_schema.TABLE_PRIVILEGES "
                   "WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME IN ('bridge_turn_activity','owner_bridge_state')")
        self.assertEqual(grants, (("'nexus_owner_console'@''", "owner_bridge_state", "SELECT"),))
        self.assertEqual(q("SELECT COUNT(*) FROM mysql.procs_priv WHERE User=%s", (bta.REGISTRAR,))[0][0], 0)
        for unit in ("bridge-recipient-state.sql", "bridge-turn-activity.sql"):
            text = (ROOT / "foundation" / unit).read_text()
            code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
            self.assertNotRegex(code, r"(?i)\b(INSERT|UPDATE|DELETE|CREATE\s+(TABLE|USER|ROLE|TRIGGER|PROCEDURE|FUNCTION|EVENT)|REVOKE)\b")
            self.assertLessEqual(len(re.findall(r"(?i)\bGRANT\b", code)), 1)
        for client in ("addressed_message_bridge.py", "local_bridge_registrar.py"):
            self.assertNotIn("nexus.turn", (ROOT / "foundation" / client).read_text())


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v"])
