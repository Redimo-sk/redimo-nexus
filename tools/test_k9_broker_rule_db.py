# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001358, contract 2001341 (freshness of the decision): the broker admits and leases a work call only by the
owner's rule for the API worker as committed (k9_broker.API_RULE, a locking read of the 0096 view).

- A rule withdrawn by another transaction after this transaction's first consistent read (REPEATABLE READ) refuses
  the call with api_not_allowed, at the admission and at the lease, before any key is read.
- A withdrawal attempted between the check and the commit waits for the commit: the call goes on by the rule in force
  when it was admitted and leased, and the next call sees the withdrawal.

Both withdrawals of the race Codex showed (2bd5f576): provider_rule.is_active = 0 and seat.allowed_rule_id = NULL.
Runs like test_k9_broker_slot_db, on its fixture and database: only as root in a disposable container without
network, with NEXUS_K9_SLOT_QA=1."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_slot_db as slot  # noqa: E402

base, scalar = slot.base, slot.scalar
TESTS = ('test_the_admission_reads_the_rule_committed_after_its_first_read',
         'test_the_lease_reads_the_rule_committed_after_the_admission',
         'test_a_withdrawal_waits_for_the_admission_and_the_lease_that_read_the_rule')


def setUpModule():
    slot.setUpModule()


def tearDownModule():
    slot.tearDownModule()


def load_tests(loader, tests, pattern):
    """Only the tests of this file, not the ones BrokerRule inherits from BrokerSlot."""
    return unittest.TestSuite(BrokerRule(name) for name in TESTS)


def write(change, value, key, wait=None):
    """Another transaction writes the change and commits; wait bounds its lock wait in seconds."""
    with base.tx('root') as c:
        if wait:
            c.execute('SET SESSION innodb_lock_wait_timeout=%s', (wait,))
        c.execute(change, (value, key))


class BrokerRule(slot.BrokerSlot):
    def place(self):
        """A verified DeepSeek account on its K9 place with the owner's rule for the API worker: work is admitted.
        Returns the work call and both withdrawals (name, statement, withdrawn value, restored value, row id)."""
        account = self.store()
        cid = self.binding(account)[0]['connection_id']
        self.assertEqual(self.verified(account)['state'], 'ready')
        generation = scalar('SELECT generation FROM readiness_connection WHERE connection_id=%s', (cid,))
        with base.tx('root') as c:
            c.execute("""SELECT s.id,s.provider_id,s.product FROM seat s JOIN readiness_connection rc
                         ON rc.seat_id=s.id WHERE rc.connection_id=%s""", (cid,))
            seat = c.fetchone()
            c.execute("""INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,
                         source_checked_at,source,created_by) VALUES (%s,%s,'api_worker','allowed',
                         'https://example.invalid',UTC_TIMESTAMP(),'qa','qa')""", (seat['provider_id'], seat['product']))
            rule = c.lastrowid
            c.execute('UPDATE seat SET allowed_rule_id=%s WHERE id=%s', (rule, seat['id']))
        work = dict(action='work', connection_id=cid, generation=generation, model='', prompt='QA')
        self.assertEqual(self.work(work), {'text': 'QA'})
        return work, (('provider_rule', 'UPDATE provider_rule SET is_active=%s WHERE id=%s', 0, 1, rule),
                      ('seat', 'UPDATE seat SET allowed_rule_id=%s WHERE id=%s', None, rule, seat['id']))

    def test_the_admission_reads_the_rule_committed_after_its_first_read(self):
        work, withdrawals = self.place()
        admit = self.b.admit
        for name, change, off, on, key in withdrawals:
            calls = len(self.trace)

            def late(cur, connection, generation):
                row = admit(cur, connection, generation)  # the admission's first consistent reads are done
                write(change, off, key)
                return row
            with patch.object(self.b, 'admit', late):
                self.refused(self.work, dict(work), 'api_not_allowed')
            self.assertEqual(len(self.trace), calls, name)  # no ticket, no lease, no worker call
            write(change, on, key)
            self.assertEqual(self.work(work), {'text': 'QA'}, name)

    def test_the_lease_reads_the_rule_committed_after_the_admission(self):
        work, withdrawals = self.place()
        admit = self.b.admit
        for name, change, off, on, key in withdrawals:
            calls, seen = len(self.trace), []

            def late(cur, connection, generation):
                row = admit(cur, connection, generation)
                seen.append(connection)
                if len(seen) == 2:  # the lease: its transaction has read the account and the scope
                    write(change, off, key)
                return row
            with patch.object(self.b, 'admit', late):
                self.assertEqual(self.work(work), {'error': 'api_not_allowed'}, name)
            self.assertEqual(len(seen), 2, name)
            # the worker got no key and called no provider: the refused lease is its only trace
            self.assertEqual([entry[0] for entry in self.trace[calls:]], ['refused'], name)
            self.assertEqual(self.trace[-1][2], 'api_not_allowed', name)
            write(change, on, key)
            self.assertEqual(self.work(work), {'text': 'QA'}, name)

    def test_a_withdrawal_waits_for_the_admission_and_the_lease_that_read_the_rule(self):
        work, withdrawals = self.place()
        work_model, api_rule = self.b.work_model, getattr(self.b, 'api_rule', None)
        for name, change, off, on, key in withdrawals:
            waits = []

            def attempt():
                try:
                    write(change, off, key, wait=1)
                except base.pymysql.MySQLError as exc:
                    waits.append(exc.args[0])
                else:
                    waits.append('written')
                    write(change, on, key)

            def admitted(row, requested):  # in the admission's transaction, after its rule check
                attempt()
                return work_model(row, requested)

            def leased(cur, connection):  # in the lease's transaction, right after its rule check
                api_rule(cur, connection)
                if len(waits) == 1:
                    attempt()
            with patch.object(self.b, 'work_model', admitted), patch.object(self.b, 'api_rule', leased, create=True):
                self.assertEqual(self.work(work), {'text': 'QA'}, name)
            self.assertEqual(waits, [1205, 1205], name)
            write(change, off, key, wait=1)  # after the commit at once; the next call sees it
            self.refused(self.work, dict(work), 'api_not_allowed')
            write(change, on, key)
            self.assertEqual(self.work(work), {'text': 'QA'}, name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
