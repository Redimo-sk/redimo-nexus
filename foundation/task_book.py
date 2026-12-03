# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Thin clients for the task book procedures in task-book.sql.

Every call is one stored procedure; the database is the only writer of task state.
An executor is a callable ``executor(procedure, args) -> list[dict]`` that runs
``CALL procedure(args)`` as the caller's own SQL identity and raises TaskBookError
with the procedure's error code. PyMySQLExecutor adapts an autocommit connection.
"""
import re
import uuid

AGENT_PROCEDURES = ("agent_task_inbox", "agent_task_read", "agent_task_claim", "agent_task_heartbeat",
                    "agent_task_submit", "agent_task_release", "agent_task_ask_human", "agent_task_review",
                    "agent_task_create", "agent_task_cancel")
RELEASE_REASONS = ("limit", "failed", "handoff")
OWNER_ACTIONS = ("approve", "return", "resume", "reopen", "cancel", "reconcile_ready",
                 "reconcile_submitted", "reconcile_failed", "reconcile_waiting_human")
LOGIN = re.compile(r"[a-zA-Z0-9_-]{1,80}")
# SQLSTATE 45000 from SIGNAL arrives as MariaDB error 1644 with the code as its message.
SIGNAL_ERRNO = 1644


class TaskBookError(Exception):
    """A rejected task book request; ``code`` is the procedure's error code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def grant_statements(login):
    """Explicit per-identity grants for an administrator. No role carries agent rights.

    The login also needs a task_agent_binding row and task_agent_scope rows; a grant alone
    opens nothing.
    """
    if not isinstance(login, str) or not LOGIN.fullmatch(login):
        raise ValueError("invalid_login")
    return [f"GRANT EXECUTE ON PROCEDURE nexus.{name} TO '{login}'@'localhost'" for name in AGENT_PROCEDURES]


def new_key(operation):
    return f"{operation}:{uuid.uuid4()}"


class PyMySQLExecutor:
    """Run procedures over an autocommit PyMySQL connection (the procedures commit)."""

    def __init__(self, connection):
        import pymysql
        self.connection = connection
        self.driver = pymysql

    def __call__(self, procedure, args):
        if not re.fullmatch(r"[a-z_]{3,64}", procedure):
            raise ValueError("invalid_procedure")
        statement = "CALL %s(%s)" % (procedure, ",".join(["%s"] * len(args)))
        try:
            with self.connection.cursor(self.driver.cursors.DictCursor) as cur:
                cur.execute(statement, tuple(args))
                rows = list(cur.fetchall() or ())
                while cur.nextset():
                    pass
        except self.driver.MySQLError as err:
            if err.args and err.args[0] == SIGNAL_ERRNO:
                raise TaskBookError(str(err.args[1])) from None
            raise
        return rows


def _one(rows):
    if len(rows) != 1:
        raise TaskBookError("unexpected_result")
    return rows[0]


class AgentTasks:
    """Agent interface (annex B.4): inbox, claim, heartbeat/progress, submit, release, ask_human."""

    def __init__(self, executor, session=None):
        self.call = executor
        self.session = str(uuid.UUID(session)) if session else str(uuid.uuid4())

    def inbox(self):
        return self.call("agent_task_inbox", [])

    def read(self, task_id):
        return _one(self.call("agent_task_read", [task_id]))

    def claim(self, task_id, version, key=None):
        return _one(self.call("agent_task_claim", [task_id, version, self.session, key or new_key("claim")]))

    def heartbeat(self, task_id, version, epoch, key=None):
        return _one(self.call("agent_task_heartbeat",
                              [task_id, version, epoch, self.session, key or new_key("heartbeat"), None]))

    def progress(self, task_id, version, epoch, percent, key=None):
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError("invalid_progress")
        return _one(self.call("agent_task_heartbeat",
                              [task_id, version, epoch, self.session, key or new_key("progress"), percent]))

    def submit(self, task_id, version, epoch, evidence_ref, key=None):
        return _one(self.call("agent_task_submit",
                              [task_id, version, epoch, self.session, key or new_key("submit"), evidence_ref]))

    def release(self, task_id, version, epoch, reason, reset_at=None, key=None):
        if reason not in RELEASE_REASONS:
            raise ValueError("invalid_reason")
        stamp = reset_at.strftime("%Y-%m-%d %H:%M:%S.%f") if reset_at else None
        return _one(self.call("agent_task_release",
                              [task_id, version, epoch, self.session, key or new_key("release"), reason, stamp]))

    def ask_human(self, task_id, version, epoch, key=None):
        return _one(self.call("agent_task_ask_human",
                              [task_id, version, epoch, self.session, key or new_key("ask")]))

    def review(self, task_id, version, verdict, key=None):
        return _one(self.call("agent_task_review", [task_id, version, key or new_key("review"), verdict]))

    def create(self, thread_id, title, description=None, trust="D2", assignee=None,
               review=False, side_effects=False, after_task=None, key=None):
        return _one(self.call("agent_task_create", [key or new_key("create"), thread_id, title, description, trust,
                                                    assignee, int(bool(review)), int(bool(side_effects)), after_task]))

    def cancel(self, task_id, version, key=None):
        return _one(self.call("agent_task_cancel", [task_id, version, key or new_key("cancel")]))


class OwnerTasks:
    """Owner console: a chat message becomes a task; decisions on review, waits and unknown results."""

    def __init__(self, executor):
        self.call = executor

    def create(self, request_id, thread_id, message_id=None, title=None, assignee=None,
               review=False, side_effects=False):
        """One task; a message with several named recipients needs create_tasks."""
        return _one(self.create_tasks(request_id, thread_id, message_id, title, assignee, review, side_effects))

    def create_tasks(self, request_id, thread_id, message_id=None, title=None, assignee=None,
                     review=False, side_effects=False):
        """All tasks of one request: one per named recipient of the message, else one."""
        return self.call("owner_task_create", [str(uuid.UUID(request_id)), thread_id, message_id, title,
                                               assignee, int(bool(review)), int(bool(side_effects))])

    def assign(self, task_id, version, request_id, agent_key):
        return _one(self.call("owner_task_assign", [task_id, version, str(uuid.UUID(request_id)), agent_key]))

    def decide(self, task_id, version, request_id, action, evidence_ref=None):
        if action not in OWNER_ACTIONS:
            raise ValueError("invalid_action")
        return _one(self.call("owner_task_decide",
                              [task_id, version, str(uuid.UUID(request_id)), action, evidence_ref]))


class CoreTasks:
    """Core identity (role nexus_task_core): dispatcher, lease sweep and generic core steps."""

    def __init__(self, executor):
        self.call = executor

    def create(self, thread_id, title, after_task=None, assignee=None, review=False, side_effects=False, key=None):
        return _one(self.call("task_core_create", [key or new_key("schedule"), thread_id, title, after_task,
                                                   assignee, int(bool(review)), int(bool(side_effects))]))

    def step(self, task_id, version, state, key=None):
        return _one(self.call("task_core_step", [task_id, version, key or new_key("step"), state]))

    def assign(self, task_id, version, agent_key, key=None):
        return _one(self.call("task_core_assign", [task_id, version, key or new_key("assign"), agent_key]))

    def add_dependency(self, task_id, depends_on, kind="hard"):
        return self.call("task_core_add_dependency", [task_id, depends_on, kind])

    def sweep(self):
        return int(_one(self.call("task_core_sweep", []))["moved"])

    def reconcile_plans(self):
        """Run the first-plan processor: mirror the queued onboarding events into the book, then
        repair plans that failed or lag behind their latest attempt. Returns the plans changed."""
        return int(_one(self.call("task_plan_reconcile", []))["repaired"])

    def outbox_claim(self, batch=20, lock_seconds=60):
        return self.call("task_outbox_claim", [batch, lock_seconds])

    def outbox_report(self, outbox_id, attempt_no, result, receipt_ref=None, error_code=None):
        return _one(self.call("task_outbox_report", [outbox_id, attempt_no, result, receipt_ref, error_code]))
