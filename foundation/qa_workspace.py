# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""One explicitly enrolled test identity, served by the main portal."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import pwd
import re
import uuid

import owner_password
import maria_owner
from owner_password import qa_binding as binding
from bootstrap_access import read_fields
from browser_owner import BrowserSessions, digest
from risk_consent import terms

CANARY = re.compile(r"NEXUS-QA-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
TERMS = Path(__file__).with_name("START.md")


class Inactive(Exception):
    pass


class RecipientUnavailable(Exception):
    pass


class Conflict(Exception):
    pass


class Workspace:
    def __init__(self, socket):
        self.socket = os.fspath(socket)
        self.sessions = BrowserSessions(lambda uid: False, self.is_bound)

    def is_bound(self, uid, enrollment):
        current = binding()
        return current is not None and current.uid == uid and current.enrollment == enrollment

    def available(self):
        return binding() is not None and Path(owner_password.SOCKET).is_socket()

    def login(self, handler, data, current):
        status, uid = owner_password.verify_qa(data["username"], data.pop("password"))
        if status != "authenticated":
            return handler.respond({"rate_limited":429, "unavailable":503}.get(status,403), b"{}")
        if uid != current.uid or binding() != current:
            return handler.respond(403, b"{}")
        try:
            with self.transaction(current):
                pass
        except (Inactive, OSError):
            return handler.respond(503, b"{}")
        token = self.sessions.device_session(uid, current.enrollment)
        if token is None:
            return handler.respond(429, b"{}")
        return handler.respond(200, json.dumps({"session":token}).encode())

    @contextmanager
    def transaction(self, current):
        import pymysql
        try:
            con = pymysql.connect(unix_socket=self.socket, user=pwd.getpwuid(os.getuid()).pw_name,
                                  charset="utf8mb4", connect_timeout=3,
                                  read_timeout=5, write_timeout=5, cursorclass=pymysql.cursors.DictCursor)
            try:
                with con.cursor() as cur:
                    cur.execute("SET ROLE nexus_qa_console")
                    cur.execute("USE nexus_qa")
                    cur.execute("SELECT id FROM enrollment WHERE id=%s AND unix_uid=%s AND username=%s "
                                "AND enabled=1 LOCK IN SHARE MODE", (current.enrollment,current.uid,current.username))
                    if cur.fetchone() is None:
                        raise Inactive()
                    yield cur
                con.commit()
            finally:
                con.close()
        except pymysql.MySQLError as exc:
            raise OSError("QA database unavailable") from exc

    def http(self, handler, method):
        if not handler.https():
            return False
        key = handler.headers.get("X-Nexus-Key", "")
        uid = self.sessions.uid(key)
        if uid is None:
            return False
        if method=="POST" and handler.headers.get_all("Origin") != ["https://" + handler.headers["Host"]]:
            handler.respond(403,b"{}")
            return True
        if method=="POST" and handler.path=="/browser/logout":
            self.sessions.uid(key, revoke=True)
            handler.respond(200,b"{}")
            return True
        current = binding()
        with self.sessions.lock:
            enrollment = self.sessions.device_bindings.get(digest(key))
        if not current or uid != current.uid or current.enrollment != enrollment:
            handler.respond(403,b"{}")
            return True
        try:
            with self.transaction(current) as cur:
                result = self.route(cur, current, handler, method)
            handler.respond(200,json.dumps(result).encode())
        except Inactive:
            handler.respond(403,b"{}")
        except RecipientUnavailable:
            handler.respond(409,b'{"error":"recipient_unavailable"}')
        except Conflict:
            handler.respond(409,b'{"error":"qa_conflict"}')
        except (ValueError,TypeError,KeyError,RecursionError):
            handler.respond(400,b'{"error":"invalid_qa_request"}')
        except OSError:
            handler.respond(503,b'{"error":"qa_unavailable"}')
        return True

    def route(self, cur, current, handler, method):
        text, digest = terms(TERMS)
        scope = current.enrollment
        locked = method == "POST" and handler.path == "/consent"
        cur.execute("SELECT terms_hash, consent_seq, accepted FROM qa_consent WHERE enrollment_id=%s" +
                    (" FOR UPDATE" if locked else ""), (scope,))
        consent = cur.fetchone()
        if not consent:
            raise Inactive()
        if handler.path == "/consent" and method in ("GET","POST"):
            if locked:
                data = read_fields(handler, {"decision","sequence","version"},1024)
                if data["decision"] not in ("accept","decline") or data["version"] != digest or type(data["sequence"]) is not int:
                    raise ValueError()
                value = data["decision"] == "accept"
                if consent["terms_hash"] != digest or bool(consent["accepted"]) != value:
                    if data["sequence"] != consent["consent_seq"]:
                        raise Conflict()
                    cur.execute("UPDATE qa_consent SET terms_hash=%s,accepted=%s,consent_seq=consent_seq+1 WHERE enrollment_id=%s",
                                (digest,value,scope))
                    consent = dict(terms_hash=digest,accepted=value,consent_seq=consent["consent_seq"]+1)
            return dict(text=text,version=digest,sequence=consent["consent_seq"],
                        accepted=consent["terms_hash"]==digest and bool(consent["accepted"]))
        if consent["terms_hash"] != digest or not consent["accepted"]:
            raise Inactive()
        if handler.path == "/state" and method == "GET":
            return self.state(cur,scope)
        if handler.path == "/change" and method == "POST":
            data = read_fields(handler, {"action","thread","request_id","body","recipients"},2048)
            return self.post(cur,scope,data)
        raise Inactive()

    @staticmethod
    def state(cur, scope):
        cur.execute("SELECT id,title AS name FROM qa_thread WHERE enrollment_id=%s ORDER BY id", (scope,))
        items = cur.fetchall()
        if len(items) < 2:
            raise Inactive()
        enabled = maria_owner.ai_manager_messages_enabled()
        recipients = []
        if enabled:
            cur.execute("SELECT id AS recipient_id,provider AS provider_key,display_name FROM ready_recipient "
                        "WHERE enrollment_id=%s ORDER BY provider", (scope,))
            recipients = list(cur.fetchall())
        for item in items:
            item.update(kind="chat",is_system_coordination=False,detail="",archived=False,recipients=recipients)
        cur.execute("SELECT id,thread_id AS thread,request_id,body,provider,recipient_id,receipt_id,"
                    "DATE_FORMAT(submitted_at,'%%Y-%%m-%%d %%H:%%i:%%s') AS at FROM qa_message "
                    "WHERE enrollment_id=%s ORDER BY id", (scope,))
        messages = []
        for message in cur.fetchall():
            provider = message.pop("provider")
            receipt = message.pop("receipt_id")
            message.update(recipients=[provider],attachments=[],qa_delivery=dict(
                state="received" if receipt else "saved", recipient_id=message.pop("recipient_id"), receipt_id=receipt))
            messages.append(message)
        return dict(mode="qa",principal={"role":"qa","enrollment":scope},kind=[{"code":"chat","label":"Rozhovory"}],
                    first=items[0]["id"],item=items,message=messages,link=[],subscription=[],l0_providers=recipients,
                    ai_manager_messages=enabled)

    @staticmethod
    def post(cur, scope, data):
        if not maria_owner.ai_manager_messages_enabled():
            raise Inactive()
        if (data["action"] != "message" or type(data["thread"]) is not int or data["thread"]<1 or
                not isinstance(data["body"],str) or not CANARY.fullmatch(data["body"]) or
                not isinstance(data["request_id"],str) or str(uuid.UUID(data["request_id"],version=4))!=data["request_id"] or
                type(data["recipients"]) is not list or len(data["recipients"])!=1 or
                not isinstance(data["recipients"][0],str) or str(uuid.UUID(data["recipients"][0],version=4)) != data["recipients"][0]):
            raise ValueError()
        recipient_id, rid, thread, body = data["recipients"][0], data["request_id"], data["thread"], data["body"]
        cur.execute("SELECT id FROM qa_thread WHERE id=%s AND enrollment_id=%s FOR UPDATE", (thread,scope))
        if not cur.fetchone():
            raise Inactive()
        cur.execute("SELECT id,thread_id,body,provider,recipient_id FROM qa_message WHERE enrollment_id=%s AND request_id=%s FOR UPDATE",(scope,rid))
        prior = cur.fetchone()
        if prior:
            if (prior["thread_id"],prior["body"],prior["recipient_id"]) != (thread,body,recipient_id):
                raise Conflict()
            message, provider = prior["id"], prior["provider"]
        else:
            cur.execute("SELECT provider FROM ready_recipient WHERE enrollment_id=%s AND id=%s LOCK IN SHARE MODE",(scope,recipient_id))
            recipient = cur.fetchone()
            if not recipient:
                raise RecipientUnavailable()
            provider = recipient["provider"]
            cur.execute("INSERT INTO qa_message(enrollment_id,thread_id,request_id,body,provider,recipient_id) VALUES (%s,%s,%s,%s,%s,%s)",
                        (scope,thread,rid,body,provider,recipient_id))
            message = cur.lastrowid
        return dict(id=thread,message_id=message,request_id=rid,recipients=[provider],recipient_id=recipient_id,delivery_state="local_receipt",agent_received=False)
