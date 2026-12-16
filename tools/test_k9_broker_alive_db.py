#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001386 part 2: the broker's alive loop (interface 2001367 V2 point 4 and P4 of point 3.6) on the database of
units 0095 and 0096, with a simulated worker.

- OK of the worker's alive action reports the place (unit 0096); a round starts only places that are due, not within
  ALIVE_EVERY after a verify or a work that succeeded.
- A vault that is not ready checks nothing, reports nothing and changes no state.
- Two rejected keys in a row fail the account (failed, provider_rejected_key) without a report; any other answer
  between them breaks the row; a successful verify makes the account ready again.
- Without the owner's rule (api_allowed=0) the worker is never called; a rule withdrawn after the admission leases
  no key.
- A no-credit answer of work quiets alive for ALIVE_QUIET until a work or a verify succeeds (the code is proposed
  and not yet in the protocol: the simulated worker gives it directly).
- A key that changed between the worker's answer and the report reports nothing.
- A rule withdrawn or expired between the worker's answer and the report reports nothing (Codex k9/12, patch
  196aa10b): the report reads the rule again in its own transaction with a locking read, so a withdrawal that is not
  yet committed holds the report until it commits, and the report then sees the rule withdrawn.

Runs like test_k9_broker_slot_db, on its fixture and database: only as root in a disposable container without
network, with NEXUS_K9_SLOT_QA=1."""
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_slot_db as slot  # noqa: E402

base, scalar = slot.base, slot.scalar
TESTS = ('test_an_ok_reports_the_place_and_a_round_starts_only_due_places',
         'test_a_vault_not_ready_checks_reports_and_changes_nothing',
         'test_two_rejected_keys_in_a_row_fail_the_account_without_a_report',
         'test_no_worker_call_without_the_owners_rule_and_no_key_after_it_is_withdrawn',
         'test_no_alive_after_a_work_and_quiet_after_no_credit_until_a_work_or_verify',
         'test_a_key_changed_after_the_answer_reports_nothing',
         'test_a_rule_ended_after_the_answer_reports_nothing',
         'test_a_withdrawal_racing_the_report_holds_it_until_it_commits')


def setUpModule():
    slot.setUpModule()


def tearDownModule():
    slot.tearDownModule()


def load_tests(loader, tests, pattern):
    """Only the tests of this file, not the ones BrokerAlive inherits from BrokerSlot."""
    return unittest.TestSuite(BrokerAlive(name) for name in TESTS)


class BrokerAlive(slot.BrokerSlot):
    def setUp(self):
        super().setUp()
        inner = self.wire.rpc
        # The simulated worker's answer by action after its lease (a callable gets the request); alive answers OK.
        self.answers = {'alive': {'text': 'OK'}}

        def rpc(path, data, **options):
            answer = inner(path, data, **options)
            # A refused lease ends the call with its code, as in k9_runtime: no key, no provider, no given answer.
            if path.name == 'lease-files.sock' or data.get('action') not in self.answers or 'error' in answer:
                return answer
            given = self.answers[data['action']]
            return given(data) if callable(given) else given
        patcher = patch.object(self.wire, 'rpc', rpc)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Places of earlier tests in the shared database are never due for this broker.
        with base.tx('root') as c:
            c.execute('SELECT account_id FROM k9_account')
            for row in c.fetchall():
                self.b.alive[row['account_id']] = {'due': float('inf'), 'rejected': 0}

    def place(self, rule=True):
        """A verified DeepSeek account on its K9 place, with the owner's rule for the API worker when rule is true.
        Returns the account, the connection, its readiness generation and the seat."""
        account = self.store()
        cid = self.binding(account)[0]['connection_id']
        self.assertEqual(self.verified(account)['state'], 'ready')
        generation = scalar('SELECT generation FROM readiness_connection WHERE connection_id=%s', (cid,))
        end = time.monotonic() + 10     # the probe reports right after ready; let it finish first
        while time.monotonic() < end and not self.reported(cid):
            time.sleep(0.025)
        with base.tx('root') as c:
            c.execute("""SELECT s.id,s.provider_id,s.product FROM seat s
                         JOIN readiness_connection rc ON rc.seat_id=s.id WHERE rc.connection_id=%s""", (cid,))
            seat = c.fetchone()
        if rule:
            self.allow(seat)
        return account, cid, generation, seat

    @staticmethod
    def allow(seat):
        with base.tx('root') as c:
            c.execute("""INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,
                         source_checked_at,source,created_by) VALUES (%s,%s,'api_worker','allowed',
                         'https://example.invalid',UTC_TIMESTAMP(),'qa','qa')""",
                      (seat['provider_id'], seat['product']))
            c.execute('UPDATE seat SET allowed_rule_id=%s WHERE id=%s', (c.lastrowid, seat['id']))

    @staticmethod
    def reported(cid):
        return scalar('SELECT last_reply_at FROM readiness_report WHERE connection_id=%s', (cid,))

    @staticmethod
    def state(account):
        with base.tx('root') as c:
            c.execute('SELECT state,reason FROM k9_account WHERE account_id=%s', (account,))
            row = c.fetchone()
        return row['state'], row['reason']

    def due(self, account):
        with self.b.guard:
            self.b.alive[account]['due'] = 0.0

    def left(self, account):
        """Seconds to the account's next alive check."""
        with self.b.guard:
            return self.b.alive[account]['due'] - time.monotonic()

    def until(self, condition, what):
        """Wait for a step of the probe thread that follows the ready state (its report, its alive_next)."""
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if condition():
                return
            time.sleep(0.025)
        self.fail(what)

    def settle(self):
        end = time.monotonic() + 30
        while time.monotonic() < end:
            with self.b.guard:
                if not self.b.alive_running:
                    return
            time.sleep(0.025)
        self.fail('the alive checks did not end')

    def test_an_ok_reports_the_place_and_a_round_starts_only_due_places(self):
        account, cid, generation, _ = self.place()
        self.assertNotIn(cid, self.b.alive_round())     # verified just now: the next check in ALIVE_EVERY
        self.assertAlmostEqual(self.left(account), base.broker.ALIVE_EVERY, delta=10)
        before = self.reported(cid)
        time.sleep(0.01)
        self.due(account)
        self.assertIn(cid, self.b.alive_round())
        self.settle()
        self.assertIn(('alive', account, cid), self.trace)
        self.assertGreater(self.reported(cid), before)
        self.assertNotIn(cid, self.b.alive_round())     # started: the next one in ALIVE_EVERY
        self.assertAlmostEqual(self.left(account), base.broker.ALIVE_EVERY, delta=10)
        before = self.reported(cid)
        time.sleep(0.01)
        self.assertEqual(self.b.alive_one(cid, generation), 'reported')
        self.assertGreater(self.reported(cid), before)
        self.assertEqual(self.models[-1], '')           # alive never names a model and sends no prompt

    def test_a_vault_not_ready_checks_reports_and_changes_nothing(self):
        account, cid, generation, _ = self.place()
        self.due(account)
        before, calls = self.reported(cid), len(self.trace)
        for word in ('vault_locked', 'vault_unavailable'):
            with self.subTest(vault=word), patch.object(self.b.vault, 'state', lambda: word):
                self.assertEqual(self.b.alive_round(), [])
        self.assertEqual((len(self.trace), self.reported(cid), self.state(account)), (calls, before, ('ready', None)))
        # A lease the vault refuses: the answer is the vault's, nothing is reported and the state stays.
        for code in ('vault_locked', 'vault_unavailable'):
            with self.subTest(answer=code):
                self.answers['alive'] = {'error': code}
                self.assertEqual(self.b.alive_one(cid, generation), code)
                self.assertEqual((self.reported(cid), self.state(account)), (before, ('ready', None)))

    def test_two_rejected_keys_in_a_row_fail_the_account_without_a_report(self):
        account, cid, generation, _ = self.place()
        rejected, ok = {'error': 'provider_rejected_key'}, {'text': 'OK'}
        for between in (ok, {'error': 'provider_unreachable'}, {'error': 'provider_timeout'}):
            with self.subTest(between=between):
                self.answers['alive'] = rejected
                self.assertEqual(self.b.alive_one(cid, generation), 'provider_rejected_key')
                self.answers['alive'] = between
                self.b.alive_one(cid, generation)
                self.assertEqual(self.state(account), ('ready', None))
        before = self.reported(cid)
        self.answers['alive'] = rejected
        self.assertEqual(self.b.alive_one(cid, generation), 'provider_rejected_key')
        self.assertEqual(self.state(account), ('ready', None))
        self.assertEqual(self.b.alive_one(cid, generation), 'failed')
        self.assertEqual(self.state(account), ('failed', 'provider_rejected_key'))
        self.assertEqual(self.reported(cid), before)
        work = dict(action='work', connection_id=cid, generation=generation, model='', prompt='QA')
        self.refused(self.work, work, 'conflict')
        self.due(account)
        self.assertNotIn(cid, self.b.alive_round())     # a failed account is no place to check
        # The owner's verify that succeeds makes the account ready again and starts a new row.
        self.answers['alive'] = ok
        self.assertEqual(self.verified(account)['state'], 'ready')
        self.until(lambda: self.b.alive[account]['rejected'] == 0, 'the verify did not start a new row')
        self.assertEqual(self.b.alive_one(cid, generation), 'reported')

    def test_no_worker_call_without_the_owners_rule_and_no_key_after_it_is_withdrawn(self):
        account, cid, generation, seat = self.place(rule=False)
        calls, before = len(self.trace), self.reported(cid)
        self.assertEqual(self.b.alive_one(cid, generation), 'api_not_allowed')
        self.allow(seat)
        ticket = self.b.ticket

        def withdrawn(row, purpose, *args):
            if purpose == 'alive':      # after the admission, before the worker leases the key
                with base.tx('root') as c:
                    c.execute('UPDATE seat SET allowed_rule_id=NULL WHERE id=%s', (seat['id'],))
            return ticket(row, purpose, *args)
        with patch.object(self.b, 'ticket', withdrawn):
            self.assertEqual(self.b.alive_one(cid, generation), 'api_not_allowed')
        # The worker's lease is refused, as in k9_runtime: no key and no provider call.
        self.assertEqual(self.trace[calls:], [('refused', account, 'api_not_allowed')])
        self.assertEqual(self.reported(cid), before)
        self.assertEqual(self.state(account), ('ready', None))

    def test_no_alive_after_a_work_and_quiet_after_no_credit_until_a_work_or_verify(self):
        account, cid, generation, _ = self.place()
        work = dict(action='work', connection_id=cid, generation=generation, model='', prompt='QA')
        self.due(account)
        self.assertEqual(self.work(dict(work)), {'text': 'QA'})
        self.assertNotIn(cid, self.b.alive_round())     # the work reported: the next check in ALIVE_EVERY
        self.assertAlmostEqual(self.left(account), base.broker.ALIVE_EVERY, delta=10)
        for end, ending in (('work', lambda: self.work(dict(work))), ('verify', lambda: self.verified(account))):
            with self.subTest(ended_by=end):
                self.answers['work'] = {'error': 'provider_no_credit'}
                self.assertEqual(self.work(dict(work)), {'error': 'unavailable'})
                self.assertAlmostEqual(self.left(account), base.broker.ALIVE_QUIET, delta=10)
                self.assertNotIn(cid, self.b.alive_round())
                del self.answers['work']
                ending()
                self.until(lambda: abs(self.left(account) - base.broker.ALIVE_EVERY) < 10, 'the pause did not end')
        # Another error of work leaves the next check where it was.
        self.due(account)
        self.answers['work'] = {'error': 'provider_unreachable'}
        self.assertEqual(self.work(dict(work)), {'error': 'provider_unreachable'})
        self.assertLess(self.left(account), 0)

    def test_a_key_changed_after_the_answer_reports_nothing(self):
        account, cid, generation, _ = self.place()
        before = self.reported(cid)

        def superseded(data):
            with base.tx('root') as c:
                c.execute("""UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3)
                             WHERE connection_id=%s""", (data['connection_id'],))
            return {'text': 'OK'}
        self.answers['alive'] = superseded
        self.assertIn(self.b.alive_one(cid, generation), ('not_found', 'conflict'))
        self.assertIn(('alive', account, cid), self.trace)
        self.assertEqual(self.reported(cid), before)
        self.assertEqual(self.state(account), ('ready', None))

    def test_a_rule_ended_after_the_answer_reports_nothing(self):
        account, cid, generation, seat = self.place()
        for how in ('expired', 'withdrawn'):
            with self.subTest(how=how):
                before = self.reported(cid)

                def ended(data, how=how):
                    with base.tx('root') as c:
                        if how == 'expired':
                            c.execute("""UPDATE provider_rule pr JOIN seat s ON s.allowed_rule_id=pr.id
                                         SET pr.valid_to=pr.valid_from + INTERVAL 0.001 SECOND WHERE s.id=%s""",
                                      (seat['id'],))
                        else:
                            c.execute('UPDATE seat SET allowed_rule_id=NULL WHERE id=%s', (seat['id'],))
                    return {'text': 'OK'}
                self.answers['alive'] = ended
                self.assertEqual(self.b.alive_one(cid, generation), 'not_reported')
                self.assertIn(('alive', account, cid), self.trace)
                self.assertEqual(self.reported(cid), before)
                self.assertEqual(self.state(account), ('ready', None))
                self.answers['alive'] = {'text': 'OK'}
                self.allow(seat)        # a new rule of the owner: the place reports again
                self.assertEqual(self.b.alive_one(cid, generation), 'reported')

    def test_a_withdrawal_racing_the_report_holds_it_until_it_commits(self):
        account, cid, generation, seat = self.place()
        before, held, hold = self.reported(cid), threading.Event(), 1.5

        def withdraw():
            with base.tx('root') as c:
                c.execute('UPDATE seat SET allowed_rule_id=NULL WHERE id=%s', (seat['id'],))
                held.set()
                time.sleep(hold)        # not yet committed while the broker reports

        def racing(data):
            thread = threading.Thread(target=withdraw)
            thread.start()
            self.addCleanup(thread.join, 30)
            self.assertTrue(held.wait(10))
            return {'text': 'OK'}
        self.answers['alive'] = racing
        start = time.monotonic()
        self.assertEqual(self.b.alive_one(cid, generation), 'not_reported')
        # The report waited for the uncommitted withdrawal (its locking read of the rule) and then saw it.
        self.assertGreaterEqual(time.monotonic() - start, hold - 0.3)
        self.assertEqual(self.reported(cid), before)
        self.assertEqual(self.state(account), ('ready', None))


if __name__ == '__main__':
    unittest.main(verbosity=2)
