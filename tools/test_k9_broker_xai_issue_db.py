# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9: the xAI switch of the broker (--xai-issue) is off unless the unit gives it. Until the fix of conditions N2 and
N3 of the R7 of unit 0095 v2 is in the release, no xAI place may be issued. Off, a store or rotate of an xAI key with
the owner's identity confirmation records no approval and keeps the key saved without a binding, and connect answers
unsupported_method (as for a suspended method) and writes nothing, before it asks for the identity confirmation: the
broker calls neither k9_xai_slot_approve nor k9_xai_slot_issue. The same account binds as soon as the switch is on
(control). The broker unit never gives the switch.

Runs like test_k9_broker_slot_db, on its fixture and database: only as root in a disposable container without
network, with NEXUS_K9_SLOT_QA=1."""
import inspect
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_slot_db as slot  # noqa: E402

base, scalar = slot.base, slot.scalar
ROOT = Path(__file__).resolve().parent.parent
TESTS = ('test_off_store_and_rotate_record_no_approval_and_issue_no_place',
         'test_off_connect_is_unsupported_and_writes_nothing', 'test_the_switch_is_the_only_difference',
         'test_the_unit_never_gives_the_switch')


def setUpModule():
    slot.setUpModule()


def tearDownModule():
    slot.tearDownModule()


def load_tests(loader, tests, pattern):
    """Only the tests of this file, not the ones BrokerXaiOff inherits from BrokerSlot."""
    return unittest.TestSuite([BrokerXaiOff(name) for name in TESTS])


class BrokerXaiOff(slot.BrokerSlot):
    XAI_ISSUE = False

    def setUp(self):
        super().setUp()
        self.calls = []
        real = base.broker.Broker.call

        def counted(cur, sql, args):
            # Every 0095 procedure the broker calls goes through Broker.call; the name is recorded before the call.
            self.calls.append(sql.split('(', 1)[0].split()[-1])
            return real(cur, sql, args)
        patcher = patch.object(base.broker.Broker, 'call', staticmethod(counted))
        patcher.start()
        self.addCleanup(patcher.stop)

    def xai_calls(self):
        return [name for name in self.calls if name.startswith('k9_xai_slot_')]

    @staticmethod
    def approvals(account):
        return scalar('SELECT COUNT(*) FROM k9_identity_approval WHERE account_id=%s', (account,))

    def test_off_store_and_rotate_record_no_approval_and_issue_no_place(self):
        self.assertIs(self.b.xai_issue, False)
        account = self.store('grok', 'xai_vault_api', identity_confirm=self.confirm)
        self.assertEqual((self.binding(account), self.approvals(account)), ([], 0))
        rotated = self.b.rotate(dict(action='rotate', account_id=account, expected_generation=1,
                                     request_id=base.uid(), credential='qa-only-' + uuid.uuid4().hex,
                                     identity_confirm=self.confirm, **self.consent))
        self.assertEqual((rotated['generation'], rotated['state']), (2, 'key_saved'))
        self.assertEqual((self.binding(account), self.approvals(account), self.xai_calls()), ([], 0, []))
        # The switch skips the approval, not the check of the confirmation: a stale one is still refused.
        self.refused(lambda d: self.b.store(d), dict(action='store', provider='grok', access_method='xai_vault_api',
                     label='QA', credential='qa-only-x', request_id=base.uid(), **self.consent,
                     identity_confirm=dict(self.confirm, sha256='0' * 64)), 'identity_confirm_stale')
        self.assertEqual(self.xai_calls(), [])

    def test_off_connect_is_unsupported_and_writes_nothing(self):
        account = self.store('grok', 'xai_vault_api')
        rid = base.uid()
        self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=account, expected_generation=1,
                     request_id=rid, actor=base.ACTOR, identity_confirm=self.confirm), 'unsupported_method')
        self.assertEqual(scalar('SELECT COUNT(*) FROM k9_request WHERE request_id=%s', (rid,)), 0)
        self.assertEqual((self.binding(account), self.approvals(account), self.xai_calls()), ([], 0, []))
        # Without the identity confirmation too: the owner is not asked to confirm what cannot be bound.
        self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=account, expected_generation=1,
                     request_id=base.uid(), actor=base.ACTOR), 'unsupported_method')
        # A key of another provider binds as before.
        other = self.store()
        self.assertEqual(len(self.binding(other)), 1)
        self.assertEqual(self.xai_calls(), [])

    def test_the_switch_is_the_only_difference(self):
        account = self.store('grok', 'xai_vault_api', identity_confirm=self.confirm)
        self.assertEqual((self.binding(account), self.xai_calls()), ([], []))
        self.b.xai_issue = True
        self.assertTrue(self.connect(account, identity_confirm=self.confirm)['bound'])
        self.assertEqual(self.xai_calls(), ['k9_xai_slot_approve', 'k9_xai_slot_issue'])
        self.assertEqual((len(self.binding(account)), self.approvals(account)), (1, 1))

    def test_the_unit_never_gives_the_switch(self):
        self.assertIs(inspect.signature(base.broker.Broker.__init__).parameters['xai_issue'].default, False)
        self.assertIs(base.broker.Broker.xai_issue, False)
        source = Path(base.broker.__file__).read_text(encoding='utf-8')
        self.assertEqual(source.count("'CALL k9_xai_slot_issue("), 1)
        unit = (ROOT / 'foundation' / 'redimo-nexus-k9.service').read_text(encoding='utf-8')
        starts = [line for line in unit.splitlines() if line.startswith('ExecStart=')]
        self.assertEqual(len(starts), 1)
        self.assertIn('k9_broker.py', starts[0])
        self.assertNotIn('--xai-issue', unit)


if __name__ == '__main__':
    unittest.main()
