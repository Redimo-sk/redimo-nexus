#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Local MCP server "nexus": the task book and L0+ voting for a manager's own application session.

Transport: stdio, JSON-RPC 2.0, one message per line. Standard library plus the system PyMySQL.
The official application starts this process under the manager's OS account; the database login
is that account over the local Unix socket (unix_socket authentication). The configuration holds
no secret and no reference to one; the environment carries only the non-secret launch lease UUID
NEXUS_LEASE_SESSION. stdout carries the protocol only; stderr carries fixed codes only.

Launch scope (claude_manager_scope.py of the launcher): the process serves tools only when it was
started with --expect-thread, --expect-generation and --expect-epoch and a lease UUID, and only
after mcp_lease_attach confirmed exactly that lease for this login. Otherwise it exits with a
non-zero code before it reads any request. Every routine a tool calls checks the lease again in
the database, also after each wake-up of a waiting next_event; a revoked or superseded lease
returns a tool error and ends the process.

A tool error is a tool result with isError and a JSON body {"error","retry","hint"}; the text of a
MariaDB error is never returned. Tasks are read through the mcp_* procedures of task-book-mcp.sql,
which never return the content of a task created from an owner chat message (CONTENT_PATH).
"""
import argparse
import datetime
import decimal
import hashlib
import json
import os
import pwd
import re
import signal
import sys
import threading
import time

VERSION = "0.1.0"
HERE = os.path.dirname(os.path.abspath(__file__))
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
# The one switch for task content. "withheld": a task with task.message_id never returns its title,
# description or message body. A later approved export path of the foundation replaces this value
# and the branch in task_view(); until then no export is used, even a valid one.
CONTENT_PATH = "withheld"
DEFAULT_WAIT, MAX_WAIT = 55, 100        # below the application's 2 min automatic backgrounding
POLL_STEPS = (0.2, 0.4, 0.8, 1.5)       # empty wait: growing interval, capped for a 2 s reaction
BEAT_SECONDS = 30                       # liveness of a session (task_agent_presence), at most every 30 s
PAGE = 50                               # keeps results far below the application's 50 000 characters
SIGNAL_ERRNO = 1644
CODE = re.compile(r"[a-z_]{1,64}")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._-]{7,63}")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
LOGIN = re.compile(r"[a-zA-Z0-9_-]{1,80}")
MAX_ID = 4294967295
# The lease is gone or no longer current: the tool call fails and the server ends.
TERMINAL = {"scope_revoked", "session_superseded", "scope_mismatch", "not_bound"}
WITHHELD_HINT = ("The content of this task awaits an approved export. Work with its identifier only, "
                 "or ask the owner in the conversation.")

LAUNCH_PROCEDURE = "mcp_claude_launch_scope"
MANAGER_PROCEDURES = ("mcp_lease_attach", "mcp_wait_head", "mcp_task_inbox", "mcp_task_read", "mcp_next_event",
                      "mcp_presence_beat", "mcp_task_claim", "mcp_task_heartbeat", "mcp_task_submit",
                      "mcp_task_release", "mcp_task_ask_human", "mcp_task_review", "mcp_task_create",
                      "mcp_manager_assign", "mcp_agents_available", "mcp_l0_propose", "mcp_l0_vote",
                      "mcp_proposal_read")


def manager_grant_statements(login):
    """Explicit grants for one manager login (installer, as administrator): EXECUTE on the launch
    procedure and on the mcp_* routines only. Every one of them checks the launch lease. No
    agent_task_* procedure, no table or view and no role: the launcher reads no owner table, and
    a binding row is still needed. L0 rights come from l0_decision_voter, not from these grants."""
    if not isinstance(login, str) or not LOGIN.fullmatch(login):
        raise ValueError("invalid_login")
    who = f"'{login}'@'localhost'"
    return [f"GRANT EXECUTE ON PROCEDURE nexus.{name} TO {who}" for name in (LAUNCH_PROCEDURE, *MANAGER_PROCEDURES)]


# ---------------------------------------------------------------------------- errors
RETRY = {"version_conflict", "version_unknown", "stale_version", "fingerprint_mismatch", "nexus_unavailable"}
HINTS = {
    "not_bound": "Your manager binding is missing or has ended. Stop using the task book and tell the owner.",
    "scope_revoked": "This session's launch scope has ended (new generation, thread reset or membership change). "
                     "Stop using the task book; the owner starts a new session.",
    "session_superseded": "A newer session of this manager replaced this one. Stop using the task book here.",
    "scope_mismatch": "The session does not match its launch scope. Stop using the task book.",
    "owner_approval_required": "Text for an agent of another model family is sent only by the owner through the "
                               "approved path. Keep it as a local draft and tell the owner.",
    "scope_unavailable": "The task is not yours or not in your threads.",
    "lease_lost": "Another holder has the lease or it expired. Stop working on this task.",
    "version_conflict": "Call read and repeat with the current version.",
    "version_unknown": "Call read first, or pass version (and epoch).",
    "invalid_transition": "The task state does not allow this (for example submit before the first heartbeat).",
    "invalid_request": "Invalid input.",
    "evidence_required": "submit needs evidence_ref.",
    "permission_denied": "Your trust level does not allow this.",
    "not_permitted": "This identity has no right to this tool.",
    "review_same_family": "Only another model family may review this task.",
    "idempotency_conflict": "The request_key was used for another request. Choose a new request_key.",
    "request_conflict": "The request_key was used with other content. Choose a new request_key.",
    "not_a_manager": "Only a manager may use this tool.",
    "stale_version": "Call proposal_read and vote on the current version and fingerprint.",
    "fingerprint_mismatch": "Call proposal_read and vote on the current version and fingerprint.",
    "proposal_unavailable": "No such proposal, or you are not an elector.",
    "nexus_unavailable": "Nexus is unavailable. Try again later.",
}


class ToolError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code if CODE.fullmatch(code or "") else "nexus_unavailable"


class Cancelled(Exception):
    pass


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def error_body(code):
    return {"error": code, "retry": code in RETRY, "hint": HINTS.get(code, "")}


# ---------------------------------------------------------------------------- database
def _plain(value):
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if isinstance(value, decimal.Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", "replace")
    return value


class Database:
    """One short-lived autocommit connection per tool call, as the process's own login."""

    def __init__(self, socket, user):
        import pymysql
        self.driver, self.socket, self.user = pymysql, socket, user

    def connect(self):
        try:
            return self.driver.connect(unix_socket=self.socket, user=self.user, database="nexus", charset="utf8mb4",
                                       autocommit=True, connect_timeout=3, read_timeout=15, write_timeout=8,
                                       cursorclass=self.driver.cursors.DictCursor)
        except self.driver.MySQLError as err:
            # No login, no right on the database, or a socket account mismatch.
            if err.args and err.args[0] in (1044, 1045, 1698):
                raise ToolError("not_permitted") from None
            raise ToolError("nexus_unavailable") from None

    def _run(self, conn, statement, args):
        try:
            with conn.cursor() as cur:
                cur.execute(statement, args)
                rows = list(cur.fetchall() or ())
                while cur.nextset():
                    pass
        except self.driver.MySQLError as err:
            num = err.args[0] if err.args else None
            if num == SIGNAL_ERRNO and len(err.args) > 1:
                raise ToolError(str(err.args[1])) from None
            if num in (1142, 1143, 1370):          # no grant on a table, column or procedure
                raise ToolError("not_permitted") from None
            sys.stderr.write("db_error:%s\n" % (num if isinstance(num, int) else "other"))
            raise ToolError("nexus_unavailable") from None
        return [{k: _plain(v) for k, v in row.items()} for row in rows]

    def call(self, conn, procedure, args):
        if not re.fullmatch(r"[a-z0-9_]{3,64}", procedure):
            raise ValueError("invalid_procedure")
        return self._run(conn, "CALL %s(%s)" % (procedure, ",".join(["%s"] * len(args))), tuple(args))

    def query(self, conn, statement, args=()):
        return self._run(conn, statement, tuple(args))


def _one(rows):
    if len(rows) != 1:
        raise ToolError("nexus_unavailable")
    return rows[0]


# ---------------------------------------------------------------------------- tool schemas
def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TASK_ID = {"type": "integer", "minimum": 1}
VERSION_P = {"type": "integer", "minimum": 1, "description": "row_version from read/inbox; optional"}
EPOCH = {"type": "integer", "minimum": 0, "description": "lease_epoch from claim; optional"}
RKEY = {"type": "string", "pattern": "^" + KEY.pattern + "$",
        "description": "Required. Your own idempotency key, new for each new action; repeat the same key on retry"}

TOOLS = [
    ("next_event", "Wait for your next event: a task or review handed to you, or an L0 proposal to vote on. "
     "Returns event null after timeout_seconds. Keep the returned cursor.",
     _obj({"cursor": {"type": "string", "maxLength": 200, "pattern": r"^v[0-9](\.[0-9]{1,20}){3,5}$"},
           "timeout_seconds": {"type": "integer", "minimum": 0, "maximum": MAX_WAIT}})),
    ("inbox", "Your tasks: assigned work and reviews.", _obj({"limit": {"type": "integer", "minimum": 1, "maximum": PAGE}})),
    ("pickup_public", "Collect your personally approved public pilot brief once. A lost result cannot be replayed.",
     _obj({"task_id": TASK_ID}, ["task_id"])),
    ("pickup_ceo", "Collect only the owner-approved DLP output of this assigned task, once.",
     _obj({"task_id": TASK_ID}, ["task_id"])),
    ("ack_ceo", "Acknowledge the exact owner-approved export you received. Use the receipt from pickup_ceo locally.",
     _obj({"task_id": TASK_ID, "receipt": {"type": "string", "pattern": "^[0-9A-F]{64}$"}}, ["task_id", "receipt"])),
    ("reply_ceo", "Reply locally to the owner of the exact personally approved CEO assignment you collected with this session. Repeat only identical text.",
     _obj({"task_id": TASK_ID, "receipt": {"type": "string", "pattern": "^[0-9A-F]{64}$"}, "reply": {"type": "string", "minLength": 1, "maxLength": 4000}}, ["task_id", "receipt", "reply"])),
    ("reply_public", "Reply locally to the owner of the exact public assignment you collected with this session. Repeat only identical text.",
     _obj({"task_id": TASK_ID, "reply": {"type": "string", "minLength": 1, "maxLength": 4000}}, ["task_id", "reply"])),
    ("read", "Read one task. A task from the owner chat shows identifiers only until an approved export exists.",
     _obj({"task_id": TASK_ID}, ["task_id"])),
    ("claim", "Claim a task (exclusive 15 min lease, extend it with heartbeat).",
     _obj({"task_id": TASK_ID, "version": VERSION_P, "request_key": RKEY}, ["task_id", "request_key"])),
    ("heartbeat", "Heartbeat with optional progress 0-100. The first heartbeat starts the work.",
     _obj({"task_id": TASK_ID, "progress": {"type": "integer", "minimum": 0, "maximum": 100}, "version": VERSION_P,
           "epoch": EPOCH, "request_key": RKEY}, ["task_id", "request_key"])),
    ("submit", "Submit the result with a reference to evidence (commit, record, log).",
     _obj({"task_id": TASK_ID, "evidence_ref": {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9:/._#@+=-]{2,254}$"},
           "version": VERSION_P, "epoch": EPOCH, "request_key": RKEY}, ["task_id", "evidence_ref", "request_key"])),
    ("release", "Release a task: limit (with reset_at), failed or handoff.",
     _obj({"task_id": TASK_ID, "reason": {"type": "string", "enum": ["limit", "failed", "handoff"]},
           "reset_at": {"type": "string", "maxLength": 40, "description": "ISO-8601 UTC, only for limit"},
           "version": VERSION_P, "epoch": EPOCH, "request_key": RKEY}, ["task_id", "reason", "request_key"])),
    ("ask_human", "Ask the owner; the task waits. Write the question in the conversation.",
     _obj({"task_id": TASK_ID, "version": VERSION_P, "epoch": EPOCH, "request_key": RKEY}, ["task_id", "request_key"])),
    ("review", "Review a task of another model family: approve or return.",
     _obj({"task_id": TASK_ID, "verdict": {"type": "string", "enum": ["approve", "return"]}, "version": VERSION_P,
           "request_key": RKEY}, ["task_id", "verdict", "request_key"])),
    ("create", "Manager: create a subtask in a thread, optionally for an agent at once.",
     _obj({"thread_id": {"type": "integer", "minimum": 1}, "title": {"type": "string", "minLength": 1, "maxLength": 200},
           "request_key": RKEY, "description": {"type": "string", "maxLength": 12000},
           "trust": {"type": "string", "enum": ["D1", "D2", "D3"]}, "assignee": {"type": "string", "maxLength": 120},
           "review": {"type": "boolean"}, "side_effects": {"type": "boolean"}, "after_task": TASK_ID},
          ["thread_id", "title", "request_key"])),
    ("assign", "Manager: assign a ready task to an agent of the ecosystem (agent_key from agents_available).",
     _obj({"task_id": TASK_ID, "assignee": {"type": "string", "minLength": 1, "maxLength": 120}, "version": VERSION_P,
           "request_key": RKEY}, ["task_id", "assignee", "request_key"])),
    ("agents_available", "Agents of the ecosystem you may hand work to. Use them before your own subagents.",
     _obj({"thread_id": {"type": "integer", "minimum": 1}, "include_busy": {"type": "boolean"}})),
    ("propose", "L0+: create a proposal for a vote.",
     _obj({"request_key": {"type": "string", "pattern": r"^[A-Za-z0-9._:-]{8,64}$"},
           "kind": {"type": "string", "enum": ["routine", "serious", "outage_fix", "data_loss_restore", "owner_personal"]},
           "production": {"type": "boolean"}, "summary": {"type": "string", "minLength": 3, "maxLength": 500},
           "body": {"type": "object"}, "deadline_seconds": {"type": "integer", "minimum": 60, "maximum": 2592000}},
          ["request_key", "kind", "production", "summary", "body", "deadline_seconds"])),
    ("vote", "L0+: vote on an exact proposal version and fingerprint.",
     _obj({"proposal_id": {"type": "integer", "minimum": 1}, "version_no": {"type": "integer", "minimum": 1},
           "fingerprint": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
           "choice": {"type": "string", "enum": ["approve", "reject", "abstain"]},
           "reason": {"type": "string", "minLength": 1, "maxLength": 500}},
          ["proposal_id", "version_no", "fingerprint", "choice", "reason"])),
    ("proposal_read", "L0+: a proposal with its current version, fingerprint, tally and content.",
     _obj({"proposal_id": {"type": "integer", "minimum": 1}}, ["proposal_id"])),
]
TOOL_INDEX = {name: schema for name, _, schema in TOOLS}


def validate(schema, value, path="arguments"):
    """The subset of JSON Schema used above. Raises RpcError(-32602)."""
    kind = schema.get("type")
    bad = RpcError(-32602, "Invalid params: " + path)
    if kind == "object":
        if not isinstance(value, dict):
            raise bad
        props = schema.get("properties", {})
        for name in schema.get("required", ()):
            if name not in value:
                raise RpcError(-32602, "Invalid params: missing " + name)
        for name, item in value.items():
            if name not in props:
                if schema.get("additionalProperties", True) is False:
                    raise RpcError(-32602, "Invalid params: unknown " + name)
                continue
            validate(props[name], item, name)
    elif kind == "integer":
        if type(value) is not int:
            raise bad
    elif kind == "string":
        if not isinstance(value, str):
            raise bad
    elif kind == "boolean":
        if type(value) is not bool:
            raise bad
    if "enum" in schema and value not in schema["enum"]:
        raise bad
    if kind == "integer" and (value < schema.get("minimum", value) or value > schema.get("maximum", value)):
        raise bad
    if kind == "string":
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
            raise bad
        if "pattern" in schema and not re.fullmatch(schema["pattern"].strip("^$"), value):
            raise bad


# ---------------------------------------------------------------------------- tools
def task_view(row):
    """What a manager may see of a task. The single place where the content path is applied."""
    if CONTENT_PATH == "withheld" and row.get("content_state") != "available":
        keep = ("task_id", "thread_id", "state", "row_version", "lease_epoch", "lease_expires_at", "priority", "role")
        view = {k: row[k] for k in keep if k in row}
        view.update(content_state="awaiting_approved_export", hint=WITHHELD_HINT)
        return view
    return dict(row)


class Cursor:
    """v2.<task_event>.<l0 us>.<l0 proposal>.<l0 version>. Any other cursor, also a v1 cursor with
    an owner message part, is refused with invalid_request (the schema already refuses other shapes
    with -32602); the server keeps the cursor itself, so next_event without one continues."""
    FORMAT = re.compile(r"v2\.(\d{1,20})\.(\d{1,20})\.(\d{1,20})\.(\d{1,10})")

    def __init__(self, task=0, l0_us=0, l0_pid=0, l0_ver=0):
        self.task, self.l0_us, self.l0_pid, self.l0_ver = task, l0_us, l0_pid, l0_ver

    @classmethod
    def parse(cls, text):
        found = cls.FORMAT.fullmatch(text or "")
        if not found:
            raise ToolError("invalid_request")
        return cls(*[int(v) for v in found.groups()])

    def __str__(self):
        return "v2.%d.%d.%d.%d" % (self.task, self.l0_us, self.l0_pid, self.l0_ver)


class Tools:
    def __init__(self, db, session, shutdown):
        self.db, self.session, self.shutdown = db, session, shutdown
        self.lock = threading.Lock()
        self.last_beat = None   # monotonic time of the last presence beat of this process
        self.account_check = None
        self.cursor = Cursor()
        self.seen = {}      # task_id -> (row_version, lease_epoch) last seen in this process

    # -- helpers
    def remember(self, row):
        if isinstance(row, dict) and row.get("task_id") is not None and row.get("row_version") is not None:
            with self.lock:
                self.seen[int(row["task_id"])] = (int(row["row_version"]), int(row.get("lease_epoch") or 0))
        return row

    def version(self, args, need_epoch=False):
        tid = args["task_id"]
        with self.lock:
            known = self.seen.get(tid)
        version = args.get("version", known[0] if known else None)
        epoch = args.get("epoch", known[1] if known else None)
        if version is None or (need_epoch and epoch is None):
            raise ToolError("version_unknown")
        return version, epoch

    @staticmethod
    def key(args):
        # Required by the schema of every changing tool; there is no generated fallback, so a retry
        # by the model with the same key is idempotent.
        return "mcp:" + args["request_key"]

    def run(self, procedure, args):
        """Every routine takes the launch lease first and checks it in the database."""
        conn = self.db.connect()
        try:
            return self.db.call(conn, procedure, [self.session, *args])
        finally:
            conn.close()

    def touch(self, name):
        """Check the account and refresh presence; next_event maintains its own heartbeat."""
        if self.account_check is not None and not self.account_check():
            raise ToolError('scope_revoked')
        if name == "next_event":
            return
        with self.lock:
            due = self.last_beat is None or time.monotonic() - self.last_beat >= BEAT_SECONDS
            if due:
                self.last_beat = time.monotonic()
        if due:
            self.run("mcp_presence_beat", [0])

    def write(self, procedure, args):
        return self.remember(_one(self.run(procedure, args)))

    # -- tools
    def inbox(self, args, cancel):
        rows = [self.remember(task_view(r)) for r in self.run("mcp_task_inbox", [])]
        return {"tasks": rows[:args.get("limit", PAGE)], "more": len(rows) > args.get("limit", PAGE)}

    def optional_public_call(self, procedure, args):
        try:
            return _one(self.run(procedure, args))
        except ToolError as err:
            if err.code == "not_permitted":
                # Missing optional grant: retain the normal revocation response.
                self.run("mcp_wait_head", [])
            raise

    def pickup_public(self, args, cancel):
        if HERE not in sys.path:
            sys.path.append(HERE)
        from manager_bootstrap import is_public_brief, DIGEST
        row = self.optional_public_call("agent_public_pickup", [args["task_id"]])
        if (row.get("task_id") != args["task_id"] or row.get("export_sha256") != DIGEST
                or not is_public_brief(row.get("export_text"))):
            raise ToolError("pickup_unavailable")
        return {"task_id": args["task_id"], "export_text": row["export_text"], "export_sha256": DIGEST}

    def pickup_ceo(self, args, cancel):
        row = self.optional_public_call("agent_pickup_ceo_text", [args["task_id"]])
        safe = row.get("safe_text")
        if (row.get("task_id") != args["task_id"] or not isinstance(safe,str) or not 1 <= len(safe) <= 12000
                or not isinstance(row.get("receipt"),str) or not re.fullmatch(r"[0-9A-F]{64}",row["receipt"])
                or hashlib.sha256(safe.encode("utf-8")).hexdigest() != row.get("safe_sha256")):
            raise ToolError("ceo_pickup_unavailable")
        return {"task_id":args["task_id"],"safe_text":safe,"safe_sha256":row["safe_sha256"],"receipt":row["receipt"]}

    def ack_ceo(self, args, cancel):
        row = self.optional_public_call("agent_reply_ceo", [args["task_id"], args["receipt"], None])
        if row.get("task_id") != args["task_id"] or row.get("state") != "received":
            raise ToolError("receipt_unavailable")
        return {"task_id": args["task_id"], "state": "received"}

    def reply_ceo(self, args, cancel):
        row = self.optional_public_call("agent_reply_ceo", [args["task_id"], args["receipt"], args["reply"]])
        if row.get("task_id") != args["task_id"] or row.get("state") != "answered":
            raise ToolError("reply_unavailable")
        return {"task_id": args["task_id"], "state": "answered"}

    def reply_public(self, args, cancel):
        row = self.optional_public_call("agent_reply_public", [args["task_id"], args["reply"]])
        if row.get("task_id") != args["task_id"] or row.get("state") != "answered":
            raise ToolError("reply_unavailable")
        return {"task_id": args["task_id"], "state": "answered"}

    def read(self, args, cancel):
        return self.remember(task_view(_one(self.run("mcp_task_read", [args["task_id"]]))))

    def claim(self, args, cancel):
        version, _ = self.version(args)
        return self.write("mcp_task_claim", [args["task_id"], version, self.key(args)])

    def heartbeat(self, args, cancel):
        version, epoch = self.version(args, True)
        return self.write("mcp_task_heartbeat", [args["task_id"], version, epoch, self.key(args), args.get("progress")])

    def submit(self, args, cancel):
        version, epoch = self.version(args, True)
        return self.write("mcp_task_submit", [args["task_id"], version, epoch, self.key(args), args["evidence_ref"]])

    def release(self, args, cancel):
        version, epoch = self.version(args, True)
        stamp = None
        if args.get("reset_at") is not None:
            if args["reason"] != "limit":
                raise ToolError("invalid_request")
            try:
                when = datetime.datetime.fromisoformat(args["reset_at"].replace("Z", "+00:00"))
            except ValueError:
                raise ToolError("invalid_request") from None
            if when.tzinfo is not None:
                when = when.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            stamp = when.strftime("%Y-%m-%d %H:%M:%S.%f")
        return self.write("mcp_task_release", [args["task_id"], version, epoch, self.key(args), args["reason"], stamp])

    def ask_human(self, args, cancel):
        version, epoch = self.version(args, True)
        return self.write("mcp_task_ask_human", [args["task_id"], version, epoch, self.key(args)])

    def review(self, args, cancel):
        version, _ = self.version(args)
        return self.write("mcp_task_review", [args["task_id"], version, self.key(args), args["verdict"]])

    def create(self, args, cancel):
        return self.write("mcp_task_create", [
            "mcp:" + args["request_key"], args["thread_id"], args["title"], args.get("description"),
            args.get("trust", "D2"), args.get("assignee"), int(args.get("review", False)),
            int(args.get("side_effects", True)), args.get("after_task")])

    def assign(self, args, cancel):
        version, _ = self.version(args)
        return self.write("mcp_manager_assign", [args["task_id"], version, self.key(args), args["assignee"]])

    def agents_available(self, args, cancel):
        rows = self.run("mcp_agents_available", [args.get("thread_id")])
        for row in rows:
            row["free"], row["self"] = bool(row["free"]), bool(row["self"])
        if args.get("include_busy", True) is False:
            rows = [r for r in rows if r["free"]]
        return {"agents": rows[:PAGE]}

    def propose(self, args, cancel):
        # Run with -I: the script directory is not on sys.path. Load the sibling module of the release.
        if HERE not in sys.path:
            sys.path.append(HERE)
        import l0_decisions
        try:
            content = l0_decisions.canonical_content(args["kind"], args["production"], args["summary"], args["body"])
        except ValueError:
            raise ToolError("invalid_content") from None
        row = _one(self.run("mcp_l0_propose", [args["request_key"], content, args["deadline_seconds"]]))
        if row.get("fingerprint") != l0_decisions.fingerprint(content):
            raise ToolError("fingerprint_mismatch")
        return row

    def vote(self, args, cancel):
        return _one(self.run("mcp_l0_vote", [args["proposal_id"], args["version_no"], args["fingerprint"],
                                             args["choice"], args["reason"]]))

    def proposal_read(self, args, cancel):
        rows = self.run("mcp_proposal_read", [args["proposal_id"]])
        if not rows:
            raise ToolError("proposal_unavailable")
        row = rows[0]
        row["production"] = bool(row.get("production"))
        return row

    # -- next_event
    def beat(self, conn, wait):
        self.db.call(conn, "mcp_presence_beat", [self.session, int(wait)])
        with self.lock:
            self.last_beat = time.monotonic()

    def head(self, conn):
        # The lease is checked on every wake-up of a wait, not only at its start.
        return tuple(_one(self.db.call(conn, "mcp_wait_head", [self.session])).values())

    def next_event(self, args, cancel):
        wait = args.get("timeout_seconds", DEFAULT_WAIT)
        deadline = time.monotonic() + wait
        given = Cursor.parse(args["cursor"]) if args.get("cursor") else None
        conn = self.db.connect()
        try:
            with self.lock:
                cursor = given or self.cursor
            # Identity first: a missing or ended binding fails here at once, without waiting.
            self.beat(conn, wait)
            last = self.head(conn)
            event = self.poll(conn, cursor)
            step, last_beat = 0, time.monotonic()
            while event is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if cancel.wait(min(POLL_STEPS[min(step, len(POLL_STEPS) - 1)], remaining)) or self.shutdown.is_set():
                    raise Cancelled()
                step += 1
                if time.monotonic() - last_beat >= BEAT_SECONDS:
                    self.beat(conn, max(1, int(deadline - time.monotonic())))
                    last_beat = time.monotonic()
                now = self.head(conn)
                if now != last:
                    last = now
                    event = self.poll(conn, cursor)
            if event is None:
                with self.lock:
                    self.cursor = cursor
                return {"event": None, "cursor": str(cursor),
                        "hint": "Nothing new. Call next_event again; inbox lists everything that is yours."}
            event, cursor = event
            with self.lock:
                self.cursor = cursor
            return {"event": event, "cursor": str(cursor)}
        finally:
            conn.close()

    def poll(self, conn, cursor):
        row = _one(self.db.call(conn, "mcp_next_event", [self.session, cursor.task, cursor.l0_us, cursor.l0_pid,
                                                          cursor.l0_ver]))
        if row["kind"] == "none":
            return None
        new = Cursor(int(row["c_task"]), int(row["c_l0_us"]), int(row["c_l0_pid"]), int(row["c_l0_ver"]))
        kind, ref = row["kind"], int(row["ref_id"])
        if kind in ("task", "review"):
            try:
                event = {"kind": kind, "task": self.remember(task_view(_one(self.db.call(conn, "mcp_task_read",
                                                                                        [self.session, ref]))))}
            except ToolError as err:
                if err.code in TERMINAL:
                    raise
                event = {"kind": kind, "task": {"task_id": ref, "thread_id": row["thread_id"]}}
        elif kind == "proposal":
            event = {"kind": kind, "proposal_id": ref, "version_no": int(row["version_no"]),
                     "fingerprint": row["fingerprint"], "hint": "Call proposal_read, then vote."}
        else:
            raise ToolError("nexus_unavailable")
        return event, new


# ---------------------------------------------------------------------------- protocol
class OwnerChatTools:
    """Only these operations exist on the projectless personal terminal channel."""
    catalogue = (
        ("next", "Find one eligible addressed task. Returns identifiers only.", _obj({})),
        ("pickup_ceo", "Collect the approved text once.", TOOL_INDEX["pickup_ceo"]),
        ("ack_ceo", "Acknowledge receipt of that exact text.", TOOL_INDEX["ack_ceo"]),
        ("reply_ceo", "Answer only the message you collected.", TOOL_INDEX["reply_ceo"]),
    )

    def __init__(self,db,lease,shutdown,identity):
        self.db,self.session,self.shutdown,self.identity=db,lease,shutdown,identity

    def close(self):
        if self.session:
            try:
                conn=self.db.connect()
                try:
                    self.db.call(conn,"mcp_owner_chat_close",[self.session])
                finally:
                    conn.close()
            except ToolError:
                pass  # The database also bounds every lease independently.

    def touch(self,name):
        pass  # Each database operation validates a freshly observed official account.

    def rows(self,proc,args):
        pin=self.identity()
        if not pin:
            raise ToolError("scope_revoked")
        conn=self.db.connect()
        try:
            return self.db.call(conn,proc,[self.session,pin,*args])
        finally:
            conn.close()

    def next(self,args,cancel):
        rows=self.rows("mcp_owner_chat_next",[])
        return {"assignment":_one(rows) if rows else None}

    def pickup_ceo(self,args,cancel):
        row=_one(self.rows("mcp_owner_chat_pickup",[args["task_id"]]))
        text=row.get("safe_text")
        if (row.get("task_id")!=args["task_id"] or not isinstance(text,str) or not 1<=len(text)<=12000
                or hashlib.sha256(text.encode()).hexdigest()!=row.get("safe_sha256")
                or not isinstance(row.get("receipt"),str) or not re.fullmatch("[0-9A-F]{64}",row["receipt"])):
            raise ToolError("pickup_unavailable")
        return row

    def confirm(self,args,answer):
        row=_one(self.rows("mcp_owner_chat_reply",[args["task_id"],args["receipt"],answer]))
        if row!={"task_id":args["task_id"],"state":"answered" if answer is not None else "received"}:
            raise ToolError("reply_unavailable")
        return row

    def ack_ceo(self,args,cancel):
        return self.confirm(args,None)

    def reply_ceo(self,args,cancel):
        return self.confirm(args,args["reply"])


class WaitingOwnerChat(OwnerChatTools):
    """Stay dormant during interactive sign-in. Only an existing confirmed assignment may attach."""
    def __init__(self,db,shutdown,identity,confirmed,generation):
        super().__init__(db,None,shutdown,identity)
        self.confirmed=confirmed
        self.generation=generation
        self.lock=threading.Lock()

    def rows(self,proc,args):
        import uuid
        pin=self.identity()
        if not pin or not self.confirmed(pin):
            raise ToolError("scope_revoked" if self.session else "owner_sign_in_required")
        with self.lock:
            if self.session is None:
                db=self.db.connect()
                try:
                    candidate=str(uuid.uuid4())
                    receipt=_one(self.db.call(db,"mcp_owner_chat_open",[candidate,pin,self.generation]))
                    if (receipt.get("protocol")!=2 or receipt.get("generation")!=self.generation
                            or type(receipt.get("thread_id")) is not int or type(receipt.get("epoch")) is not int):
                        raise ToolError("scope_revoked")
                    expected=[receipt["thread_id"],self.generation,receipt["epoch"]]
                    attached=_one(self.db.call(db,"mcp_owner_chat_attach",[candidate,*expected,pin]))
                    if [attached.get(k) for k in ("thread_id","generation","epoch")]!=expected:
                        raise ToolError("scope_revoked")
                    self.session=candidate
                finally:
                    db.close()
        return super().rows(proc,args)


class Server:
    def __init__(self, tools, out=None):
        self.tools = tools
        self.catalogue=getattr(tools,"catalogue",TOOLS)
        self.tool_index={name:schema for name,_,schema in self.catalogue}
        self.out = out or sys.stdout.buffer
        self.out_lock = threading.Lock()
        self.inflight = {}          # request id (JSON text) -> cancel Event
        self.inflight_lock = threading.Lock()
        self.protocol = None
        self.workers = []

    def send(self, message):
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        with self.out_lock:
            try:
                self.out.write(data)
                self.out.flush()
            except (BrokenPipeError, ValueError, OSError):
                self.tools.shutdown.set()

    def reply(self, rid, result):
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    def fail(self, rid, code, message):
        self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def handle_line(self, line):
        try:
            message = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            self.fail(None, -32700, "Parse error")
            return
        if isinstance(message, list):           # batches were removed from the protocol
            self.fail(None, -32600, "Invalid Request")
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self.fail(message.get("id") if isinstance(message, dict) and _valid_id(message.get("id")) else None,
                      -32600, "Invalid Request")
            return
        method = message.get("method")
        has_id = "id" in message
        rid = message.get("id")
        if method is None and ("result" in message or "error" in message):
            return                              # a response to a server request; none are sent
        if not isinstance(method, str) or (has_id and not _valid_id(rid)):
            if has_id:
                self.fail(rid if _valid_id(rid) else None, -32600, "Invalid Request")
            return
        params = message.get("params", {})
        if not has_id:
            self.notification(method, params)
            return
        if params is not None and not isinstance(params, dict):
            self.fail(rid, -32602, "Invalid params")
            return
        params = params or {}
        try:
            if method == "initialize":
                self.reply(rid, self.initialize(params))
            elif method == "ping":
                self.reply(rid, {})
            elif self.protocol is None:
                self.fail(rid, -32600, "Invalid Request: initialize first")
            elif method == "tools/list":
                self.reply(rid, {"tools": [_tool_entry(name, text, schema) for name, text, schema in self.catalogue]})
            elif method == "tools/call":
                self.call(rid, params)
            else:
                self.fail(rid, -32601, "Method not found")
        except RpcError as err:
            self.fail(rid, err.code, err.message)

    def initialize(self, params):
        asked = params.get("protocolVersion")
        self.protocol = asked if asked in PROTOCOLS else PROTOCOLS[0]
        if isinstance(self.tools,OwnerChatTools):
            return {"protocolVersion":self.protocol,"capabilities":{"tools":{"listChanged":False}},
                    "serverInfo":{"name":"nexus","version":VERSION},
                    "instructions":"Only the owner's addressed first-chat assignments are available. Use next, pickup_ceo, ack_ceo and reply_ceo. Keep receipts local."}
        return {"protocolVersion": self.protocol, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "nexus", "version": VERSION},
                "instructions": ("Nexus task book. Wait with next_event, then read, claim, heartbeat and submit "
                                 "with evidence. Before starting your own subagents, use agents_available and "
                                 "create/assign to hand work to agents of the ecosystem.")}

    def notification(self, method, params):
        if method == "notifications/cancelled" and isinstance(params, dict):
            key = json.dumps(params.get("requestId"))
            with self.inflight_lock:
                cancel = self.inflight.get(key)
            if cancel is not None:
                cancel.set()

    def call(self, rid, params):
        name, arguments = params.get("name"), params.get("arguments", {})
        if name not in self.tool_index:
            raise RpcError(-32602, "Unknown tool")
        if arguments is None:
            arguments = {}
        validate(self.tool_index[name], arguments)
        cancel = threading.Event()
        key = json.dumps(rid)
        with self.inflight_lock:
            self.inflight[key] = cancel
        worker = threading.Thread(target=self.work, args=(rid, key, name, arguments, cancel), daemon=True)
        self.workers.append(worker)
        worker.start()

    def work(self, rid, key, name, arguments, cancel):
        failed = False
        try:
            self.tools.touch(name)
            body, failed = getattr(self.tools, name)(arguments, cancel), False
        except Cancelled:
            body = None
        except ToolError as err:
            body, failed = error_body(err.code), True
        except Exception as err:                             # never a stack trace or driver text
            sys.stderr.write("tool_failed:%s\n" % type(err).__name__)
            body, failed = error_body("nexus_unavailable"), True
        finally:
            with self.inflight_lock:
                self.inflight.pop(key, None)
        terminal = failed and body.get("error") in TERMINAL
        if not (body is None or cancel.is_set() or self.tools.shutdown.is_set()):
            result = {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False, separators=(",", ":"))}]}
            if failed:
                result["isError"] = True
            elif self.protocol != "2024-11-05" and self.protocol != "2025-03-26":
                result["structuredContent"] = body
            self.reply(rid, result)                          # a cancelled request gets no response
        if terminal:
            self.end(body["error"])

    def end(self, code):
        """The launch scope is gone: no further tool call is served. The reply is already flushed."""
        self.tools.shutdown.set()
        with self.inflight_lock:
            for cancel in self.inflight.values():
                cancel.set()
        sys.stderr.write("scope_ended:%s\n" % code)
        try:
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
        os._exit(3)

    def stop(self):
        self.tools.shutdown.set()
        with self.inflight_lock:
            for cancel in self.inflight.values():
                cancel.set()
        end = time.monotonic() + 1.0
        for worker in list(self.workers):
            worker.join(max(0.0, end - time.monotonic()))


def _valid_id(value):
    return (isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))) and value is not None


def _tool_entry(name, text, schema):
    read_only = name in ("next_event", "inbox", "read", "agents_available", "proposal_read")
    return {"name": name, "description": text, "inputSchema": schema,
            "annotations": {"readOnlyHint": read_only, "openWorldHint": False}}


def lease_session():
    """The launch lease from the launcher, or None. There is no generated fallback (R29)."""
    value = os.environ.get("NEXUS_LEASE_SESSION", "")
    return value if UUID_RE.fullmatch(value) else None


def expectations(args):
    """The three fixed expectations of the launcher, or None when one is missing or malformed."""
    thread, generation, epoch = args.expect_thread, args.expect_generation, args.expect_epoch
    if (thread is None or epoch is None or generation is None or not 1 <= thread <= MAX_ID
            or not 1 <= epoch <= MAX_ID or not UUID_RE.fullmatch(generation)):
        return None
    return thread, generation, epoch


def attach(db, lease, expected):
    """mcp_lease_attach must return exactly the expected scope; returns a fixed error code or None."""
    try:
        conn = db.connect()
        try:
            row = _one(db.call(conn, "mcp_lease_attach", [lease, *expected]))
        finally:
            conn.close()
    except ToolError as err:
        return err.code
    got = (row.get("protocol"), row.get("thread_id"), row.get("generation"), row.get("epoch"))
    return None if got == (1, *expected) else "scope_mismatch"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local MCP server nexus (stdio).")
    parser.add_argument("--socket", default="/run/mysqld/mysqld.sock")
    parser.add_argument("--terminal-account", action="store_true")
    parser.add_argument("--owner-chat", action="store_true")
    parser.add_argument("--await-chat-generation")
    parser.add_argument("--expect-thread", type=int)
    parser.add_argument("--expect-generation")
    parser.add_argument("--expect-epoch", type=int)
    args = parser.parse_args(argv)
    if os.getuid() == 0:
        sys.stderr.write("refused_root\n")
        return 2
    user = pwd.getpwuid(os.getuid()).pw_name
    if not LOGIN.fullmatch(user):
        sys.stderr.write("invalid_login\n")
        return 2
    lease, expected = lease_session(), expectations(args)
    waiting = args.await_chat_generation
    if waiting and (not args.terminal_account or args.owner_chat or args.expect_thread is not None
                    or args.expect_epoch is not None or args.expect_generation is not None
                    or re.fullmatch(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}',waiting) is None):
        return 2
    if not waiting and (lease is None or expected is None):
        # R29: without the launcher's lease and its three expectations no tool is served.
        sys.stderr.write("scope_required\n")
        return 2
    database = Database(args.socket, user)
    check = None
    if args.terminal_account:
        # -I excludes the sibling package; load only from this installed program's directory.
        sys.path.insert(0,HERE)
        import claude_manager
        def identity():
            if not claude_manager.claude_native.installed():
                return False
            pin, _ = claude_manager._sign_in(claude_manager.Profile(), binding=True)
            if not isinstance(pin,str) or not re.fullmatch('[0-9a-f]{64}',pin):
                return False
            return pin
        def check():
            pin=identity()
            if not pin:
                return False
            try:
                conn = database.connect()
                try:
                    row = _one(database.call(conn,"mcp_terminal_binding_matches",(expected[1],pin)))
                    return row.get("matches_account") == 1
                finally:
                    conn.close()
            except ToolError:
                return False
        if not waiting and not check():
            sys.stderr.write("account_not_bound\n")
            return 3
    shutdown = threading.Event()
    if waiting:
        def confirmed(pin):
            return claude_manager.binding(claude_manager.Profile(),pin,waiting) == 'verified'
        tools=WaitingOwnerChat(database,shutdown,identity,confirmed,waiting)
    elif args.owner_chat:
        if not args.terminal_account:
            return 3
        try:
            conn=database.connect()
            try:
                att=_one(database.call(conn,"mcp_owner_chat_attach",[lease,*expected,identity()]))
                if (att.get("thread_id"),att.get("generation"),att.get("epoch"))!=expected:
                    return 3
            finally:
                conn.close()
        except ToolError:
            return 3
        tools=OwnerChatTools(database,lease,shutdown,identity)
    else:
        problem = attach(database, lease, expected)
        if problem is not None:
            sys.stderr.write("scope_refused:%s\n" % problem)
            return 3
        tools = Tools(database, lease, shutdown)
        tools.account_check = check
    server = Server(tools)

    def on_signal(signum, frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGHUP, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        for line in sys.stdin.buffer:
            if shutdown.is_set():
                break
            if line.strip():
                server.handle_line(line)
    except SystemExit:
        pass
    server.stop()
    if isinstance(tools,OwnerChatTools):
        tools.close()
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
