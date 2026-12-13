# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001471, the place predicates in the freshness of the decision (contract 2001341 point 5a): the owner's latest
risk decision (risk_console_latest, accepted), the exclusions of the place views of unit 0095 (manager identity,
personal slot, personal seat) and the agent's state decide the K9 place of an account and k9_work_scope.is_active.
Every reader either reads them as committed or is serialized against their change:

- The broker's admission, lease and return of the text are separate transactions, and each starts with consistent
  reads (admit; the lease first reads the account), so its read view starts there. A change committed before the
  step is seen by it: conflict, no ticket at the admission, no key at the lease, no text at the return. A change
  committed after the step's first read and before its commit is serialized after the step: the step writes nothing
  that a writer of these predicates reads (at most the admission mark of the chat selection), and the next step, a
  new transaction, sees the change. The wallet read: a change committed before either of its two transactions is
  seen by it (conflict).
- The model change (contract K3) reads after the account row lock (transaction B): a change committed before B is
  stale_target; one committed after B's reads is serialized after the change of the model, and the next work call
  sees it.
- k9_readiness_report (unit 0096) decides in an IF condition. InnoDB reads every table of a statement that is not a
  plain SELECT with shared locks, the subqueries of the views included: a change committed after an earlier
  consistent read of the same transaction is seen (k9_readiness_denied); a change attempted before the report's
  commit waits for it.
- k9_chat_consent_write (unit 0097) confirms the place by a SET over the same view (tools/test_k9_chat_consent_db.py).

Runs like test_k9_broker_slot_db, on its fixture and database: only as root in a disposable container without
network, with NEXUS_K9_SLOT_QA=1."""
from pathlib import Path
import sys
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_chat_fresh_db as fresh  # noqa: E402

slot, base, scalar = fresh.slot, fresh.base, fresh.scalar
TESTS = ('test_a_step_sees_a_change_of_the_place_committed_before_it',
         'test_a_change_after_the_first_read_of_a_step_is_serialized_after_it',
         'test_the_wallet_read_reads_the_place_in_both_of_its_transactions',
         'test_the_model_change_reads_the_place_after_the_account_lock',
         'test_the_readiness_report_reads_the_place_as_committed_and_holds_it')
DECISION = """INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
              SELECT instance_id,owner_id,SHA2('fixture terms',256),%s FROM risk_owner_install"""


def setUpModule():
    fresh.setUpModule()


def tearDownModule():
    fresh.tearDownModule()


def load_tests(loader, tests, pattern):
    """Only the tests of this file, not the ones it inherits."""
    return unittest.TestSuite(BrokerPlaceFresh(name) for name in TESTS)


def commit(statements, wait=None):
    """Another transaction runs the statements and commits: 'committed', or 'locked' when one of them waited for a
    lock longer than wait seconds (then nothing is committed)."""
    try:
        with base.tx('root') as c:
            if wait:
                c.execute('SET SESSION innodb_lock_wait_timeout=%s', (wait,))
            for statement, args in statements:
                c.execute(statement, args)
    except base.pymysql.err.OperationalError as exc:
        if exc.args[0] == 1205:
            return 'locked'
        raise
    return 'committed'


class BrokerPlaceFresh(fresh.BrokerChatFresh):
    def place_changes(self, account):
        """(name, change, undo) of the predicates of the account's K9 place; a change and an undo are statement lists
        of one transaction."""
        with base.tx('root') as c:
            c.execute("""SELECT s.agent_id,s.app_id,s.seat_id,st.provider_id,k.access_method FROM k9_api_slot s
                         JOIN seat st ON st.id=s.seat_id JOIN k9_account k ON k.account_id=s.account_id
                         WHERE s.account_id=%s""", (account,))
            p = c.fetchone()
        # The agent and app of another K9 account name the provider's personal slot, so that only its seat excludes
        # this place.
        other = self.store()
        with base.tx('root') as c:
            c.execute('SELECT agent_id,app_id FROM k9_api_slot WHERE account_id=%s', (other,))
            o = c.fetchone()
        other_agent, other_app = o['agent_id'], o['app_id']
        provider, agent, app, seat = p['provider_id'], p['agent_id'], p['app_id'], p['seat_id']
        no_slot = [('DELETE FROM readiness_personal_seat WHERE provider_id=%s', (provider,)),
                   ('DELETE FROM readiness_personal_slot WHERE provider_id=%s', (provider,))]
        return (
            ('the owner rejects the risk terms', [(DECISION, (0,))], [(DECISION, (1,))]),
            ('the agent becomes a manager identity',
             [('INSERT INTO owner_manager_identity(provider_id,agent_id) VALUES(%s,%s)', (provider, agent))],
             [('DELETE FROM owner_manager_identity WHERE agent_id=%s', (agent,))]),
            ('a personal slot names the agent',
             [('INSERT INTO readiness_personal_slot(provider_id,agent_id,app_id) VALUES(%s,%s,%s)',
               (provider, agent, app))], no_slot),
            ('a personal seat names the seat',
             [('INSERT INTO readiness_personal_slot(provider_id,agent_id,app_id) VALUES(%s,%s,%s)',
               (provider, other_agent, other_app)),
              ("""INSERT INTO readiness_personal_seat(provider_id,access_mode,access_method,seat_id,required_windows)
                  VALUES(%s,'api',%s,%s,'daily')""", (provider, p['access_method'], seat))], no_slot),
            ('the agent is no longer active', [('UPDATE agent SET is_active=0 WHERE id=%s', (agent,))],
             [('UPDATE agent SET is_active=1 WHERE id=%s', (agent,))]))

    def is_active(self, cid):
        return scalar('SELECT is_active FROM k9_work_scope WHERE connection_id=%s', (cid,))

    def test_a_step_sees_a_change_of_the_place_committed_before_it(self):
        account, work = self.place()
        cid = work['connection_id']
        admit = self.b.admit
        for name, change, undo in self.place_changes(account):
            with self.subTest(change=name):
                try:
                    # The admission (its selection was made before the change): no ticket, no worker call.
                    chat = self.chat(cid, work['generation'])
                    calls = len(self.trace)
                    self.assertEqual(commit(change), 'committed')
                    self.assertEqual(self.is_active(cid), 0)
                    self.refused(lambda d: self.work(d, chat), work, 'conflict')
                    self.assertEqual(len(self.trace), calls)
                    self.assertEqual(self.admitted(chat['selection_id']), 0)
                    commit(undo)
                    # The lease: the change is committed after the admission, before the worker asks for the key.
                    calls = len(self.trace)
                    self.at_lease = lambda acct: commit(change)
                    try:
                        self.assertEqual(self.work(work), {'error': 'conflict'})
                    finally:
                        self.at_lease = None
                    self.assertEqual(self.trace[calls:], [('refused', account, 'conflict')])
                    commit(undo)
                    # The return of the text: committed after the worker's answer, before the broker returns it.
                    seen, calls = [], len(self.trace)

                    def late(cur, connection, generation):
                        seen.append(connection)
                        if len(seen) == 3:  # the return's transaction, before its first read
                            commit(change)
                        return admit(cur, connection, generation)
                    with patch.object(self.b, 'admit', late):
                        self.assertEqual(self.work(work), {'error': 'unavailable'})
                    self.assertEqual(len(seen), 3)
                    self.assertEqual(self.trace[calls:], [('work', account, cid)])
                finally:
                    commit(undo)
                self.assertEqual(self.work(work), {'text': 'QA'})

    def test_a_change_after_the_first_read_of_a_step_is_serialized_after_it(self):
        account, work = self.place()
        cid = work['connection_id']
        admit = self.b.admit
        for name, change, undo in self.place_changes(account):
            with self.subTest(change=name):
                try:
                    # In the admission, after admit's reads: the admission goes on as before the change (its rule and
                    # its chat gate change nothing of the place) and marks its selection; the lease reads the change.
                    chat = self.chat(cid, work['generation'])
                    seen, calls = [], len(self.trace)

                    def late(cur, connection, generation):
                        row = admit(cur, connection, generation)
                        seen.append(connection)
                        if len(seen) == 1:
                            self.assertEqual(commit(change, wait=5), 'committed')  # no wait for the admission
                        return row
                    with patch.object(self.b, 'admit', late):
                        self.assertEqual(self.work(work, chat), {'error': 'conflict'})
                    self.assertEqual(self.admitted(chat['selection_id']), 1)
                    self.assertEqual(self.trace[calls:], [('refused', account, 'conflict')])
                    commit(undo)
                    # In the lease, after its reads: the key is leased as before the change, the provider answers, and
                    # the return reads the change and withholds the text.
                    seen, calls = [], len(self.trace)

                    def late_lease(cur, connection, generation):
                        row = admit(cur, connection, generation)
                        seen.append(connection)
                        if len(seen) == 2:
                            self.assertEqual(commit(change, wait=5), 'committed')
                        return row
                    with patch.object(self.b, 'admit', late_lease):
                        self.assertEqual(self.work(work), {'error': 'unavailable'})
                    self.assertEqual(self.trace[calls:], [('work', account, cid)])
                finally:
                    commit(undo)
                self.assertEqual(self.work(work), {'text': 'QA'})

    def test_the_wallet_read_reads_the_place_in_both_of_its_transactions(self):
        account, work = self.place()
        cid = work['connection_id']
        gen = scalar('SELECT generation FROM k9_account WHERE account_id=%s', (account,))
        self.b.wallet_grant(dict(action='wallet_grant', connection_id=cid, request_id=str(uuid.uuid4()),
                                 generation=work['generation'], expected_generation=gen,
                                 wallet_scope='connection_exclusive', actor=base.ACTOR))
        read = dict(action='balance', connection_id=cid, generation=work['generation'])
        admit = self.b.admit
        for name, change, undo in self.place_changes(account):
            with self.subTest(change=name):
                try:
                    # Before the first transaction: no ticket, no worker call.
                    calls = len(self.trace)
                    self.assertEqual(commit(change), 'committed')
                    self.refused(self.b.balance, read, 'conflict')
                    self.assertEqual(len(self.trace), calls)
                    commit(undo)
                    # Before the second transaction (after the worker's answer): the answer is discarded.
                    seen, calls = [], len(self.trace)

                    def late(cur, connection, generation):
                        seen.append(connection)
                        if len(seen) == 3:  # the first transaction, the lease, then the second transaction
                            commit(change)
                        return admit(cur, connection, generation)
                    with patch.object(self.b, 'admit', late):
                        self.refused(self.b.balance, read, 'conflict')
                    self.assertEqual(len(seen), 3)
                    self.assertEqual(self.trace[calls:], [('balance', account, cid)])
                finally:
                    commit(undo)

    def test_the_model_change_reads_the_place_after_the_account_lock(self):
        account, work = self.place()
        cid = work['connection_id']
        agent = scalar('SELECT agent_id FROM k9_api_slot WHERE account_id=%s', (account,))
        target = dict(agent_id=agent, connection_id=cid, generation=work['generation'], actor=base.ACTOR)
        apply_locked, check_target = self.b.apply_locked, self.b.check_target
        original = scalar('SELECT model FROM k9_account WHERE account_id=%s', (account,))
        # The fixture's catalogue offers no model to change to; two QA models stand in for the catalogue (the
        # catalogue itself is the K3 suite's), the place is what this test is about.
        listed = ('qa-model-b', 'qa-model-c')
        catalogue = (patch.object(base.broker, 'listed_ids', lambda spec: list(listed)),
                     patch.object(base.broker, 'selectable', lambda current, spec: [m for m in listed if m != current]))
        for stand_in in catalogue:
            stand_in.start()
            self.addCleanup(stand_in.stop)
        for name, change, undo in self.place_changes(account):
            with self.subTest(change=name):
                try:
                    preview = self.b.model_preview(dict(target, action='model_preview'))
                    self.assertTrue(preview['selectable'], 'the test catalogue offers a model to change to')
                    revision = preview['revision']
                    body = dict(target, action='model_apply', expected_revision=revision,
                                model=preview['selectable'][0], request_id=str(uuid.uuid4()))

                    # Between transaction A and transaction B: B reads after the account lock and sees it.
                    def late_b(*args):
                        self.assertEqual(commit(change), 'committed')
                        return apply_locked(*args)
                    with patch.object(self.b, 'apply_locked', late_b):
                        self.refused(self.b.model_apply, body, 'stale_target')
                    self.assertEqual(scalar('SELECT model_revision FROM k9_account WHERE account_id=%s', (account,)),
                                     revision)
                    commit(undo)

                    # After B's reads: B changes the model as before the change; the next work call sees the change.
                    def late_check(cur, row, *args):
                        found = check_target(cur, row, *args)
                        self.assertEqual(commit(change, wait=5), 'committed')
                        return found
                    with patch.object(self.b, 'check_target', late_check):
                        answer = self.b.model_apply(dict(body, request_id=str(uuid.uuid4())))
                    self.assertEqual(answer['revision'], revision + 1)
                    self.refused(self.work, work, 'conflict')
                finally:
                    commit(undo)
                    self.apply_model(account, original)
                self.assertEqual(self.is_active(cid), 1)

    def test_the_readiness_report_reads_the_place_as_committed_and_holds_it(self):
        account, work = self.place()
        cid, cgen = work['connection_id'], work['generation']
        gen = scalar('SELECT generation FROM k9_account WHERE account_id=%s', (account,))
        for name, change, undo in self.place_changes(account):
            with self.subTest(change=name):
                try:
                    # Committed after an earlier consistent read of the reporting transaction: the report sees it.
                    with base.tx('qak9') as c:
                        c.execute('SELECT is_active FROM k9_work_scope WHERE connection_id=%s', (cid,))
                        self.assertEqual(c.fetchone()['is_active'], 1)
                        self.assertEqual(commit(change), 'committed')
                        c.execute('SELECT is_active FROM k9_work_scope WHERE connection_id=%s', (cid,))
                        self.assertEqual(c.fetchone()['is_active'], 1, 'the snapshot still shows the place')
                        with self.assertRaises(base.pymysql.MySQLError) as raised:
                            base.report(c, cid, account, gen, cgen)
                        self.assertIn('k9_readiness_denied', str(raised.exception))
                    commit(undo)
                    # Attempted before the commit of a report that read the place: the change waits for it.
                    with base.tx('qak9') as c:
                        base.report(c, cid, account, gen, cgen)
                        self.assertEqual(commit(change, wait=1), 'locked')
                    self.assertEqual(self.is_active(cid), 1)
                finally:
                    commit(undo)
                self.assertEqual(self.work(work), {'text': 'QA'})


if __name__ == '__main__':
    unittest.main(verbosity=2)
