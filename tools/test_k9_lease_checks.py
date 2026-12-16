#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 lease of a key (Broker.reader) in the composition of 2001471 (unit 0097, chat gate of contract 2001341 point
5a) with 2001386 5b (wallet grant at the balance lease, cf86c96, 2001318). Both checks stay at the redemption of a
ticket, the wallet grant first, then the chat gate; each refuses only its own ticket, so revoking one of them never
refuses the other (selective revocation). A refused lease issues no vault token and writes no lease file. Synthetic
values only: no database, vault, provider or network."""
import contextlib
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest import mock
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
import k9_broker  # noqa: E402

ACCOUNT, CONNECTION, SELECTION = (str(uuid.UUID(int=n)) for n in (1, 2, 3))
UID = 61001


class LeaseChecks(unittest.TestCase):
    def setUp(self):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.guard = threading.Lock()
        broker.tickets, broker.leases, broker.redeemed, broker.gate_refused = {}, {}, set(), set()
        broker.workers = {UID: 'deepseek-worker'}
        broker.run_dir = Path('/nonexistent-k9-lease-test')
        self.row = {'account_id': ACCOUNT, 'generation': 4, 'kv_version': 2, 'secret_ref': 'ref-9',
                    'access_method': 'deepseek_vault_api', 'provider': 'deepseek', 'worker': 'deepseek-worker',
                    'grant_id': 9}
        self.calls, self.grant, self.chat, self.rule = [], True, True, True

        class Database:
            @staticmethod
            @contextlib.contextmanager
            def transaction():
                yield object()
        broker.db = Database()
        broker.vault = mock.Mock()
        broker.vault.versions.return_value = (2, {'2': {}})
        broker.vault.issue.return_value = 'synthetic-token'
        broker.acquire = lambda *args: self.calls.append('acquire')
        broker.release = lambda ticket=None, **kw: self.calls.append('release') or True
        broker.account = lambda cur, account, **kw: dict(self.row)
        broker.admit = lambda cur, connection, generation: self.calls.append('admit') or dict(self.row)

        def api_rule(cur, connection):
            self.calls.append('rule')
            k9_broker.wire.require(self.rule, 'api_not_allowed')
        broker.api_rule = api_rule
        broker.same_grant = lambda cur, admitted, connection, generation, grant: (
            self.calls.append('grant') or self.grant)
        broker.chat_gate = lambda cur, selection, connection, generation, revision, admit: (
            self.calls.append('chat') or self.chat)
        broker.chat_refused = lambda selection, code: self.calls.append('chat_refused:' + code)
        self.broker = broker

    def lease(self, purpose, chat=False):
        """The answer of the lease (or its refusal code) and the number of lease files written."""
        ticket = str(uuid.uuid4())
        entry = {'row': dict(self.row), 'purpose': purpose, 'connection': CONNECTION, 'generation': 7,
                 'expires': time.monotonic() + 60}
        if chat:
            entry['chat'] = (SELECTION, 5)
        self.broker.tickets[ticket] = entry
        self.ticket = ticket
        with mock.patch.object(k9_broker.wire, 'rpc', return_value={'written': True}) as rpc:
            try:
                answer = self.broker.reader(UID, {'action': 'lease', 'ticket': ticket})
            except k9_broker.wire.Refused as exc:
                answer = exc.code
            return answer, rpc.call_count

    def refused(self):
        """Nothing of a refused lease reached the vault or the lease files, and the lease was given back."""
        self.broker.vault.issue.assert_not_called()
        self.assertIn('release', self.calls)

    def test_a_balance_lease_checks_the_grant_and_never_the_chat(self):
        self.chat = False       # the owner revoked the chat consent: the wallet read does not depend on it
        self.assertEqual(self.lease('balance'), ({'ref': self.row['secret_ref']}, 1))
        self.assertIn('grant', self.calls)
        self.assertNotIn('chat', self.calls)

    def test_a_revoked_grant_refuses_the_balance_lease(self):
        self.grant = False
        self.assertEqual(self.lease('balance'), ('consent_required', 0))
        self.assertNotIn('chat', self.calls)
        self.refused()

    def test_a_chat_lease_checks_the_chat_and_never_the_grant(self):
        self.grant = False      # the owner revoked the wallet grant: the chat call does not depend on it
        self.assertEqual(self.lease('work', chat=True), ({'ref': self.row['secret_ref']}, 1))
        self.assertEqual([c for c in self.calls if c in ('rule', 'grant', 'chat')], ['rule', 'chat'])

    def test_a_revoked_chat_consent_refuses_the_chat_lease(self):
        self.chat = False
        self.assertEqual(self.lease('work', chat=True), ('api_not_allowed', 0))
        self.assertNotIn('grant', self.calls)
        self.assertIn('chat_refused:api_not_allowed', self.calls)
        self.assertIn(self.ticket, self.broker.gate_refused)
        self.refused()

    def test_the_grant_is_checked_before_the_chat(self):
        # A ticket that names both (never issued: a balance ticket carries no chat) shows the order of the checks.
        self.grant = self.chat = False
        self.assertEqual(self.lease('balance', chat=True), ('consent_required', 0))
        self.assertNotIn('chat', self.calls)
        self.refused()
        self.calls.clear()
        self.grant = True
        self.assertEqual(self.lease('balance', chat=True), ('api_not_allowed', 0))
        self.assertLess(self.calls.index('grant'), self.calls.index('chat'))
        self.refused()

    def test_a_withdrawn_rule_leases_nothing_before_either_check(self):
        self.rule = False
        self.assertEqual(self.lease('work', chat=True), ('api_not_allowed', 0))
        self.assertNotIn('grant', self.calls)
        self.assertNotIn('chat', self.calls)
        self.refused()


if __name__ == '__main__':
    unittest.main(verbosity=2)
