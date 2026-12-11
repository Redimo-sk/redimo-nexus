#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a.1: a console restart suspends a Grok connection the manager bridge serves and revokes any other one.

Synthetic cursor; the SQL procedure itself is checked against MariaDB in the S3 run (owner_grok_bridge_readiness)."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import agent_dispatch

CID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000002"


class DbError(Exception):
    pass


class Cursor:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def execute(self, sql, args=()):
        self.calls.append((sql, args))
        if isinstance(self.answer, Exception):
            raise self.answer

    def fetchone(self):
        return self.answer


class Store:
    def __init__(self, cursor):
        self.cur = cursor

    @contextmanager
    def cursor(self):
        yield self.cur

    @contextmanager
    def provider_lock(self, provider):
        yield


def restart(answer, row=None):
    row = row or {"access_mode": "subscription", "access_method": "grok_device", "connection_id": CID}
    cur = Cursor(answer)
    revoked = []
    with patch.object(agent_dispatch, "require_active_owner", lambda cur: None), \
            patch.object(agent_dispatch, "selected_local_connections", lambda cur: {"grok": row}), \
            patch.object(agent_dispatch.agent_readiness, "transition",
                         lambda cur, *args: revoked.append(args)):
        agent_dispatch.AgentDispatch(Store(cur)).restart()
    return cur.calls, revoked


class GrokBridgeRestartTest(unittest.TestCase):
    def test_suspended_by_the_procedure_is_kept(self):
        # changed=1: since 0088 also before the first bridge launch (no bridge_grok_launch row needed).
        calls, revoked = restart({"changed": 1})
        self.assertEqual(calls, [("CALL owner_grok_bridge_readiness(%s)", (CID,))])
        self.assertEqual(revoked, [])

    def test_procedure_changed_nothing_is_revoked(self):
        # changed=0: the procedure changed nothing (no owner manager identity, a foreign reporter or not
        # grok_device; before 0088 also no bridge launch row), so the selection goes as before.
        calls, revoked = restart({"changed": 0})
        self.assertEqual(len(calls), 1)
        self.assertEqual(revoked, [("grok", "subscription", "grok_device", None)])

    def test_older_schema_or_no_grant_is_revoked(self):
        for code in (1305, 1370):
            with self.subTest(code=code):
                _, revoked = restart(DbError(code, "x"))
                self.assertEqual(revoked, [("grok", "subscription", "grok_device", None)])

    def test_other_database_error_is_not_hidden(self):
        with self.assertRaises(DbError):
            restart(DbError(1213, "deadlock"))

    def test_other_grok_method_is_revoked_without_the_procedure(self):
        calls, revoked = restart({"changed": 1}, {"access_mode": "api", "access_method": "xai_api", "connection_id": CID})
        self.assertEqual(calls, [])
        self.assertEqual(revoked, [("grok", "api", "xai_api", None)])


if __name__ == "__main__":
    unittest.main()
