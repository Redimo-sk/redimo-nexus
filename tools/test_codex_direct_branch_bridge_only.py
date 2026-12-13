#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001373 (architect 12. 12., R6b): a Codex chatgpt_device holder is reached only through its work session.

Without the bridge, preview and send of manager_message.handle() refuse with codex_work_session_required: with an
addressee, without one (target None) and with assignment_id; at send before any effect row, and again after the
re-read under the lock. With a connected work session (approve_bridge, transport manual_work_session) the message
passes on as before; Codex API and Codex chatgpt (the console's own login) pass as before.
Synthetic store and review rows, no MariaDB, no network, no CLI: codex_adapter.plan, execute_public_pilot and
subprocess fail the test if touched. A pass is shown by reaching dispatch.require, the next step (a sentinel).
Mutant (--mutant): the guard returns at once in a copy of manager_message.py; the test must then fail."""
import contextlib
import importlib.util
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

FOUNDATION = Path(__file__).resolve().parent.parent / "foundation"
MUTANT = "--mutant" in sys.argv
if MUTANT:
    sys.argv.remove("--mutant")
sys.path.insert(0, str(FOUNDATION))
import codex_adapter  # noqa: E402
from owner_setup import SetupConflict  # noqa: E402


def load():
    if not MUTANT:
        import manager_message
        return manager_message
    source = (FOUNDATION / "manager_message.py").read_text(encoding="utf-8")
    mutated, count = re.subn(r"def _require_work_session\(result, bridge, cur=None, thread=None\):\n",
                              "def _require_work_session(result, bridge, cur=None, thread=None):\n    return\n", source)
    assert count == 1
    tmp = Path(tempfile.mkdtemp()) / "manager_message.py"
    tmp.write_text(mutated, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("manager_message", tmp)
    module = importlib.util.module_from_spec(spec)
    sys.modules["manager_message"] = module
    spec.loader.exec_module(module)
    return module


mm = load()
CID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
DIGEST = "d" * 64


class Reached(Exception):
    """dispatch.require was reached: the guard let the message pass."""


class Cursor:
    def __init__(self, store):
        self.store, self.rowcount, self._next = store, 0, None

    def execute(self, sql, args=()):
        text = " ".join(sql.split())
        self.store.sql.append(text)
        self._next = {"id": 1} if text.startswith("SELECT id FROM owner_console_threads") else None
        self._rows = ([{"thread_id": t} for t in self.store.coordination]
                      if text.startswith("SELECT thread_id FROM owner_console_coordination_threads") else [])

    def fetchone(self):
        return self._next

    def fetchall(self):
        return getattr(self, "_rows", [])


class Store:
    def __init__(self):
        self.sql = []
        self.coordination = []  # ids of owner_console_coordination_threads (canonical manager thread)
        self.broken_after = None  # cursor() raises once this many cursors were opened
        self.opened = 0

    @contextmanager
    def cursor(self):
        self.opened += 1
        if self.broken_after is not None and self.opened > self.broken_after:
            raise OSError("store unavailable")
        yield Cursor(self)

    @contextlib.contextmanager
    def provider_lock(self, name, optional=False):
        yield


def forbidden(*_a, **_k):
    raise AssertionError("must not be reached")


def review(mode, method, **extra):
    return dict(state="needs_approval", thread=7, message=9, provider="codex", mode=mode, method=method,
                connection_id=CID, digest=DIGEST, billable=False, preview="Text správy.", **extra)


class Base(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.reads = []
        self.ob = SimpleNamespace(store=self.store, pair_export_enabled=True, public_team_brief_only=False,
                                  ready=lambda *a: True, dispatch=mock.Mock())
        self.ob.dispatch.require.side_effect = Reached()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for name, value in (("ai_manager_messages_enabled", lambda: True), ("require_active_owner", lambda cur: None),
                            ("_codex_receipts", lambda *a: False), ("_grok_receipts", lambda *a: False),
                            ("_read", self.read), ("_bridge_read", self.bridge_read)):
            stack.enter_context(mock.patch.object(mm, name, value))
        stack.enter_context(mock.patch.object(codex_adapter, "plan", forbidden))
        stack.enter_context(mock.patch.object(codex_adapter, "execute_public_pilot", forbidden))
        stack.enter_context(mock.patch.object(subprocess, "Popen", forbidden))

    rows = [review("subscription", "chatgpt_device")]

    def read(self, cur, thread, message, target=None, **_):
        self.reads.append(target)
        return dict(self.rows[min(len(self.reads), len(self.rows)) - 1])

    def bridge_read(self, cur, thread, message, target, result):
        return dict(result, digest="b" * 64, base_decision=result["digest"], route_digest="r" * 64, task_id=5,
                    transport="manual_work_session")

    def payload(self, action, target=True, **extra):
        data = dict(thread=7, message=9, action=action, **extra)
        if target:
            data["target_connection_id"] = CID
        if action in ("send", "approve_bridge"):
            data.update(confirm=True, digest="b" * 64 if action == "approve_bridge" else DIGEST,
                        connection_id=CID, accept_charges=False)
        return data

    def effects(self):
        return [sql for sql in self.store.sql if "manager_pair_effect" in sql or "manager_message_effect" in sql
                or "owner_bridge_commit" in sql]

    def refused(self, payload, code="codex_work_session_required"):
        with self.assertRaises(SetupConflict) as caught:
            mm.handle(self.ob, payload)
        self.assertEqual(str(caught.exception), code)
        self.assertEqual(self.effects(), [])
        self.ob.dispatch.require.assert_not_called()

    def passes(self, payload):
        with self.assertRaises(Reached):
            mm.handle(self.ob, payload)


class WithoutWorkSession(Base):
    def test_preview_refused(self):
        self.refused(self.payload("preview"))

    def test_send_refused_before_effects(self):
        self.refused(self.payload("send"))

    def test_without_addressee_refused(self):
        self.refused(self.payload("preview", target=False))
        self.refused(self.payload("send", target=False))

    def test_with_assignment_refused(self):
        self.rows = [review("subscription", "chatgpt_device", assignment_id=11)]
        self.refused(self.payload("send", assignment_id=11))


class WhichConversation(Base):
    # Konzola 13. 12.: the reason names the conversation by the canonical thread's id (thread 7 here).
    def test_canonical_thread_keeps_general_reason(self):
        self.store.coordination = [7]
        self.refused(self.payload("preview"))
        self.refused(self.payload("send"))

    def test_other_conversation(self):
        self.store.coordination = [3]
        self.refused(self.payload("preview"), "codex_work_session_other_thread")
        self.refused(self.payload("send"), "codex_work_session_other_thread")
        self.refused(self.payload("preview", target=False), "codex_work_session_other_thread")

    def test_no_canonical_thread_keeps_general_reason(self):
        self.store.coordination = []
        self.refused(self.payload("preview"))

    def test_store_failure_keeps_the_refusal(self):
        # R7 kolo 1: the cursor for the wording fails to open; the refusal stays, never an OSError.
        self.store.coordination = [3]
        self.refused(self.payload("preview"), "codex_work_session_other_thread")
        wording = self.store.opened          # the last cursor of that run is the one for the wording
        self.store.opened, self.store.broken_after = 0, wording - 1
        self.refused(self.payload("preview"))
        self.assertEqual(self.store.opened, wording)

    def test_other_conversation_after_reread(self):
        self.store.coordination = [3]
        self.rows = [review("api", "fixture_api"), review("subscription", "chatgpt_device")]
        self.ob.dispatch.require.side_effect = None
        with self.assertRaises(SetupConflict) as caught:
            mm.handle(self.ob, self.payload("send"))
        self.assertEqual(str(caught.exception), "codex_work_session_other_thread")
        self.assertEqual(self.effects(), [])


class ReReadUnderLock(Base):
    # The first read is Codex API; under the lock the selection is chatgpt_device: refused before effects.
    rows = [review("api", "fixture_api"), review("subscription", "chatgpt_device")]

    def test_send_refused_after_reread(self):
        self.ob.dispatch.require.side_effect = None
        with self.assertRaises(SetupConflict) as caught:
            mm.handle(self.ob, self.payload("send"))
        self.assertEqual(str(caught.exception), "codex_work_session_required")
        self.assertEqual(self.effects(), [])
        self.assertEqual(len(self.reads), 2)


class Unchanged(Base):
    def test_work_session_preview_and_approve_pass(self):
        result = mm.handle(self.ob, self.payload("preview_bridge"))
        self.assertEqual(result["transport"], "manual_work_session")
        self.passes(self.payload("approve_bridge"))

    def test_codex_api_passes(self):
        self.rows = [review("api", "fixture_api")]
        self.assertEqual(mm.handle(self.ob, self.payload("preview"))["mode"], "api")
        self.passes(self.payload("send"))
        self.passes(self.payload("send", target=False))

    def test_codex_console_login_passes(self):
        self.rows = [review("subscription", "chatgpt")]
        self.passes(self.payload("send"))

    def test_stored_result_still_readable(self):
        self.rows = [dict(state="uncertain", thread=7, message=9, provider="codex")]
        self.assertEqual(mm.handle(self.ob, self.payload("preview"))["state"], "uncertain")


if __name__ == "__main__":
    ok = unittest.main(exit=False, verbosity=1).result.wasSuccessful()
    if MUTANT:
        print("MUTANT CAUGHT" if not ok else "MUTANT SURVIVED")
        sys.exit(0 if not ok else 1)
    sys.exit(0 if ok else 1)
