#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2000367 (Codex QA 12. 12.): the first individual plan of a Codex chatgpt_device selection has no route bound to
the selected holder; codex_adapter.plan() would run in the shared console profile. Until the bound route exists:
- assign() refuses it before anything is recorded: no attempt row, no dispatch.require, no worker, no plan();
- deliver() of an attempt recorded earlier ends it as not sent before the cluster permit (plan_claimed) and plan().
Synthetic store, no MariaDB, no network, no CLI: codex_adapter.plan and subprocess fail the test if touched.
Control: another selection (Mistral API) still passes the guard to the cluster check.
Mutant (--mutant): the guard is removed from a copy of onboarding.py; the test must then fail."""
import contextlib
import importlib.util
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

FOUNDATION = Path(__file__).resolve().parent.parent / "foundation"
MUTANT = "--mutant" in sys.argv
if MUTANT:
    sys.argv.remove("--mutant")
sys.path.insert(0, str(FOUNDATION))
import agent_dispatch  # noqa: E402
import codex_adapter  # noqa: E402
from owner_setup import SetupConflict  # noqa: E402


def load_onboarding():
    if not MUTANT:
        import onboarding
        return onboarding
    source = (FOUNDATION / "onboarding.py").read_text(encoding="utf-8")
    mutated, count = re.subn(r"if \(name, mode, method\) in FIRST_PLAN_UNROUTED:", "if False:", source)
    assert count == 2, count
    tmp = Path(tempfile.mkdtemp()) / "onboarding.py"
    tmp.write_text(mutated, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("onboarding", tmp)
    module = importlib.util.module_from_spec(spec)
    sys.modules["onboarding"] = module
    spec.loader.exec_module(module)
    return module


onboarding = load_onboarding()
RID = str(uuid.UUID("aaaaaaaa-bbbb-4ccc-8ddd-000000000367"))
CID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"


class Cursor:
    def __init__(self, store):
        self.store = store
        self.rowcount = 0
        self._next = None

    def execute(self, sql, args=()):
        text = " ".join(sql.split())
        self.store.sql.append((text, args))
        if text.startswith("SELECT id FROM owner_console_threads"):
            self._next = {"id": 7}
        elif text.startswith("UPDATE owner_migration_attempt SET status"):
            self.rowcount = 1
            self._next = None
        else:
            self._next = None

    def fetchone(self):
        return self._next


class Store:
    def __init__(self):
        self.sql = []

    @contextmanager
    def cursor(self):
        yield Cursor(self)

    @contextlib.contextmanager
    def provider_lock(self, name, optional=False):
        yield


def forbidden(*_a, **_k):
    raise AssertionError("must not be reached")


class Base(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.ob = object.__new__(onboarding.Onboarding)
        self.ob.store = self.store
        self.ob.run_id = "run"
        self.ob.active = {}
        self.ob.assignment_reviews = {}
        self.ob.lock = threading.Lock()
        self.ob.activity_lock = threading.Lock()
        self.ob.dispatch = mock.Mock()
        self.ob.dispatch.require.side_effect = forbidden
        self.cluster_calls = []
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(codex_adapter, "plan", forbidden))
        stack.enter_context(mock.patch.object(subprocess, "Popen", forbidden))
        stack.enter_context(mock.patch.object(onboarding.threading, "Thread", forbidden))
        stack.enter_context(mock.patch.object(onboarding, "require_active_owner", lambda cur: None))
        stack.enter_context(mock.patch.object(agent_dispatch, "first_plan_cluster",
                                              lambda cur, *key: self.cluster_calls.append(key) or None))

    def written(self, verb):
        return [sql for sql, _ in self.store.sql if sql.startswith(verb)]


class Guarded(Base):
    def test_assign_refuses_before_anything_is_recorded(self):
        with self.assertRaises(SetupConflict) as refused:
            self.ob.assign("codex", "subscription", "chatgpt_device", {"request_id": RID, "brief_digest": "d"})
        self.assertEqual(str(refused.exception), "agent_readiness_required")
        self.assertEqual(self.written("INSERT"), [])
        self.assertEqual(self.written("UPDATE"), [])
        self.assertEqual(self.cluster_calls, [])
        self.ob.dispatch.require.assert_not_called()
        self.assertEqual(self.ob.active, {})

    def test_assign_of_a_saved_request_stays_idempotent(self):
        # A request saved before the guard is answered by its id; nothing new is recorded or started.
        with mock.patch.object(self.ob, "saved_assignment", lambda *a: True):
            self.assertEqual(self.ob.assign("codex", "subscription", "chatgpt_device",
                                            {"request_id": RID, "brief_digest": "d"}), {"request_id": RID})
        self.assertEqual(self.written("INSERT"), [])

    def test_deliver_of_an_earlier_attempt_ends_not_sent_before_the_permit(self):
        self.ob.active["codex"] = RID
        self.ob.deliver("codex", "subscription", "chatgpt_device", RID, "brief", 7, CID)
        self.assertEqual(self.cluster_calls, [])
        self.ob.dispatch.require.assert_not_called()
        self.assertEqual([sql for sql in self.written("UPDATE") if "plan_claimed=TRUE" in sql], [])
        final = [(sql, args) for sql, args in self.store.sql if sql.startswith("UPDATE owner_migration_attempt SET status")]
        self.assertEqual(len(final), 1)
        self.assertEqual(final[0][1][:2], ("not_sent", None))
        self.assertEqual(final[0][1][2:], (RID, "run", CID, False))
        self.assertEqual(self.ob.active, {})


class Control(Base):
    def test_other_selection_passes_the_guard(self):
        # Mistral API reaches the cluster check (and stops there in this synthetic store: no provider row).
        with self.assertRaises(Exception):
            self.ob.assign("mistral", "api", "mistral_agents_api", {"request_id": RID, "brief_digest": "d"})
        self.assertEqual(self.cluster_calls, [("mistral", "api", "mistral_agents_api")])


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    ok = result.wasSuccessful()
    if MUTANT:
        print("MUTANT CAUGHT" if not ok else "MUTANT SURVIVED")
        sys.exit(0 if not ok else 1)
    sys.exit(0 if ok else 1)
