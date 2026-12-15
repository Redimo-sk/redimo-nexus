# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md
"""2001373 part 2: manager_message._k9_chat_history reads owner_k9_chat_history (contract 2001341 v3, point 5.5).

Without the view nothing is listed; only known states and addressed providers; a reply only with answered;
a code only with denied, failed and unknown and only in the safe form; a view without the code column works.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.environ.get("NEXUS_FOUNDATION", str(Path(__file__).resolve().parents[1] / "foundation")))
import manager_message  # noqa: E402

COLS = ["thread", "message", "provider", "connection_id", "task_id", "digest", "state", "reply", "code"]


class Cursor:
    def __init__(self, columns, rows):
        self.columns, self.rows, self.result, self.queries = columns, rows, [], []

    def execute(self, query, args=None):
        self.queries.append((query, args))
        if "information_schema.COLUMNS" in query:
            self.result = [{"COLUMN_NAME": c} for c in self.columns]
        elif "FROM owner_k9_chat_history" in query:
            assert args == (17, 29)
            with_code = "NULL AS code" not in query
            self.result = [dict(r, code=r.get("code") if with_code else None) for r in self.rows]
        else:
            raise AssertionError(query)

    def fetchall(self):
        return self.result


def row(provider="deepseek", cid="c1", state="answered", reply=None, code=None):
    return {"provider": provider, "connection_id": cid, "state": state, "reply": reply, "code": code}


class K9History(unittest.TestCase):
    def read(self, rows, columns=COLS, addressed=("deepseek",)):
        cur = Cursor(columns, rows)
        return manager_message._k9_chat_history(cur, 17, 29, set(addressed)), cur

    def test_absent_view(self):
        out, cur = self.read([row()], columns=[])
        self.assertEqual(out, [])
        self.assertEqual(len(cur.queries), 1)

    def test_states_reply_code(self):
        out, _ = self.read([
            row(state="answered", reply="Hotovo."),
            row(cid="c2", state="calling", reply="leak"),
            row(cid="c3", state="failed", code="selection_expired", reply="leak"),
            row(cid="c4", state="reserved", code="api_not_allowed"),
            row(cid="c5", state="unknown", code="Provider Failed!"),
            row(cid="c6", state="bridge_queued"),
            row(provider="qwen", cid="c7", state="answered", reply="cudzí"),
            row(cid="c8", state="answered", reply="   "),
        ])
        self.assertEqual(out, [
            {"provider": "deepseek", "connection_id": "c1", "state": "answered", "transport": "k9_api", "reply": "Hotovo."},
            {"provider": "deepseek", "connection_id": "c2", "state": "calling", "transport": "k9_api"},
            {"provider": "deepseek", "connection_id": "c3", "state": "failed", "transport": "k9_api", "code": "selection_expired"},
            {"provider": "deepseek", "connection_id": "c4", "state": "reserved", "transport": "k9_api"},
            {"provider": "deepseek", "connection_id": "c5", "state": "unknown", "transport": "k9_api"},
            {"provider": "deepseek", "connection_id": "c8", "state": "answered", "transport": "k9_api"},
        ])

    def test_view_without_code(self):
        out, cur = self.read([row(state="denied", code="consent_missing")], columns=COLS[:-1])
        self.assertEqual(out, [{"provider": "deepseek", "connection_id": "c1", "state": "denied", "transport": "k9_api"}])
        self.assertIn("NULL AS code", cur.queries[-1][0])


if __name__ == "__main__":
    unittest.main()
