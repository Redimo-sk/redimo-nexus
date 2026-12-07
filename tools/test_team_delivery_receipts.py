# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the delivery projection independently of the three sending mechanisms."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from manager_message import _delivery_receipts


class DeliveryReceiptTests(unittest.TestCase):
    def test_two_messages_three_addressed_accounts(self):
        addressed = {"claude", "codex", "grok"}
        for message in (2, 1):
            rows = []
            for assignment, provider in enumerate(sorted(addressed), start=10 * message):
                connection = f"original-{provider}-{message}"
                outcome = "answered" if provider == "claude" else "sent"
                rows.append(dict(provider=provider, assignment_id=assignment, connection_id=connection,
                                 state=outcome, reply=f"Reply {assignment}"))
                rows.append(dict(provider=provider, assignment_id=assignment+100,
                                 connection_id=f"replacement-{provider}", state="review"))
            for _ in range(2):
                result = _delivery_receipts(addressed, rows)
                for assignment, provider in enumerate(sorted(addressed), start=10 * message):
                    self.assertEqual(result[provider], [dict(assignment_id=assignment,
                                     connection_id=f"original-{provider}-{message}", state="answered",
                                     reply=f"Reply {assignment}")])

    def test_issued_collected_ack_and_unknown_are_distinct(self):
        for state, expected in (("ceo_issued", "issued"), ("picked_up", "collected"),
                                ("ceo_picked_up", "received"), ("uncertain", "uncertain")):
            item = dict(provider="claude", task_id=7, state=state, connection_id="old")
            self.assertEqual(_delivery_receipts({"claude", "grok"}, [item]),
                             {"claude": [dict(task_id=7, state=expected, connection_id="old")], "grok": []})

    def test_answered_needs_a_named_addressee_and_a_reply(self):
        # A sent effect is answered only with a documented, non-empty reply bound to its connection.
        for reply in (None, "", "   " + chr(10) + chr(9)):
            item = dict(provider="codex", connection_id="c1", assignment_id=5, state="sent", reply=reply)
            receipt = _delivery_receipts({"codex"}, [item])["codex"][0]
            self.assertEqual(receipt["state"], "uncertain", reply)
        item = dict(provider="codex", connection_id="c1", assignment_id=5, state="sent", reply="Done.")
        self.assertEqual(_delivery_receipts({"codex"}, [item])["codex"][0]["state"], "answered")
        # An older record of a single addressee (no connection) follows the same rule.
        for reply, expected in ((None, "uncertain"), (" ", "uncertain"), ("Done.", "answered")):
            item = dict(provider="codex", state="sent", reply=reply)
            self.assertEqual(_delivery_receipts({"codex"}, [item])["codex"][0]["state"], expected)
        for reply in (None, " "):
            item = dict(provider="claude", connection_id="c2", task_id=8, state="answered", reply=reply)
            self.assertEqual(_delivery_receipts({"claude"}, [item])["claude"][0]["state"], "received")


if __name__ == "__main__":
    unittest.main()
