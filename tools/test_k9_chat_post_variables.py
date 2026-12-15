# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md
"""2001373 part 2: maria_owner.post_addressed and the K9 chat trigger (contract 2001341 v5, points 5.1 and 5.1a).

@nexus_k9_request is set to the request before the CALL, @nexus_k9_model is NULL, and both are cleared after the CALL,
also after an error, without replacing the original error. A provider whose chat route through an API key is on and
whose K9 place is active is added to the online slots only when it is addressed; before unit 0097 nothing is added.
"""
import json
import os
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, os.environ.get("NEXUS_FOUNDATION", str(Path(__file__).resolve().parents[1] / "foundation")))
import maria_owner  # noqa: E402

RID = "00000000-0000-4000-8000-0000000000a1"


class DbError(Exception):
    pass


class Cursor:
    def __init__(self, views=2, ready=(), call_error=None, clear_error=None):
        self.views, self.ready, self.call_error, self.clear_error = views, ready, call_error, clear_error
        self.executed, self.result = [], None

    def execute(self, sql, args=None):
        self.executed.append((sql, args))
        if sql == maria_owner.K9_CLEAR and self.clear_error:
            raise self.clear_error
        if "information_schema.VIEWS" in sql:
            self.result = [{"n": self.views}]
        elif sql.startswith("SELECT DISTINCT s.provider_key"):
            self.result = [{"provider_key": key} for key in self.ready]
        elif sql.startswith("CALL "):
            if self.call_error:
                raise self.call_error
            self.result = [{"message_id": 5}]
        else:
            self.result = []

    def fetchone(self):
        return self.result[0]

    def fetchall(self):
        return list(self.result)

    def sql(self):
        return [sql for sql, _ in self.executed]

    def call(self):
        return next(args for sql, args in self.executed if sql.startswith("CALL "))


def store(cur):
    owner = object.__new__(maria_owner.OwnerStore)
    owner.driver = types.SimpleNamespace(MySQLError=DbError)

    @contextmanager
    def cursor():
        yield cur
    owner.cursor = cursor
    owner.grok_bridge_threads = lambda c, *a: set()
    return owner


class PostVariables(unittest.TestCase):
    def setUp(self):
        self.saved = {name: getattr(maria_owner, name) for name in
                      ("require_active_owner", "catalogue", "connected_recipients", "ai_manager_messages_enabled")}
        maria_owner.require_active_owner = lambda cur: None
        maria_owner.catalogue = lambda cur: [{"provider_key": key} for key in ("claude", "codex", "grok")]
        maria_owner.connected_recipients = lambda slots: {"codex"} & {slot["provider_key"] for slot in slots}
        maria_owner.ai_manager_messages_enabled = lambda path=None: True

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(maria_owner, name, value)

    def post(self, cur, recipients, **extra):
        data = {"action": "message", "request_id": RID, "thread": 7, "body": "Synthetic body.", "recipients": recipients}
        data.update(extra)
        return store(cur).post_addressed(data)

    def test_set_before_the_call_and_cleared_after(self):
        cur = Cursor()
        self.assertEqual(self.post(cur, ["codex"])["message_id"], 5)
        sql = cur.sql()
        first = sql.index("SET @nexus_k9_request=%s, @nexus_k9_model=NULL")
        self.assertEqual(cur.executed[first][1], (RID,))
        self.assertLess(first, sql.index(next(s for s in sql if s.startswith("CALL owner_post_addressed"))))
        self.assertEqual(sql[-1], maria_owner.K9_CLEAR)

    def test_cleared_after_a_failed_call_and_the_original_error_kept(self):
        for clear_error in (None, DbError(2013, "lost")):
            cur = Cursor(call_error=DbError(1644, "recipient_unavailable"), clear_error=clear_error)
            with self.assertRaises(DbError) as caught:
                self.post(cur, ["codex"])
            self.assertEqual(caught.exception.args, (1644, "recipient_unavailable"))
            self.assertEqual(cur.sql()[-1], maria_owner.K9_CLEAR)

    def test_cleared_after_an_invalid_preference(self):
        cur = Cursor()
        with self.assertRaises(ValueError):
            self.post(cur, ["codex"], primary_preference={"revision": 1})
        self.assertEqual(cur.sql()[-1], maria_owner.K9_CLEAR)
        self.assertFalse(any(s.startswith("CALL ") for s in cur.sql()))

    def test_a_ready_addressed_provider_is_online(self):
        cur = Cursor(ready=("grok", "claude"))
        self.post(cur, ["codex", "grok"])
        self.assertEqual(json.loads(cur.call()[5]), ["codex", "grok"])

    def test_nothing_added_before_unit_0097(self):
        cur = Cursor(views=1, ready=("grok",))
        self.post(cur, ["codex", "grok"])
        self.assertEqual(json.loads(cur.call()[5]), ["codex"])
        self.assertFalse(any(s.startswith("SELECT DISTINCT") for s in cur.sql()))


if __name__ == "__main__":
    unittest.main()
