# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001342/2001471, contract 2001341 point 5a (freshness of the decision) on the database of unit 0097: the broker
admits and leases a chat work call only by the selection, the owner's chat consent and its wording as committed
(k9_chat_work_gate and k9_chat_consent_held: locking reads).

- A revocation, a new grant or a closed wording committed by another transaction after this transaction's first
  consistent read (REPEATABLE READ) refuses the admission (api_not_allowed: no ticket, no worker call, the selection
  stays not admitted) and the lease (the worker never reads the key).
- A revocation, a closed wording or the end of the selection attempted between the gate and the commit waits for the
  commit (lock wait 1205): the call goes on by the consent in force when it was admitted and leased, and the next call
  sees the change.
- A lock wait at the gate ends the call as unavailable, not api_not_allowed; the gate never locks the account row,
  which the K9 writers lock before the readiness rows (no deadlock with k9_readiness_report).

Runs like test_k9_broker_slot_db, on its fixture and database: only as root in a disposable container without
network, with NEXUS_K9_SLOT_QA=1."""
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_slot_db as slot  # noqa: E402
import k9_integration_qa as qa  # noqa: E402

base, scalar = slot.base, slot.scalar
METHOD = 'deepseek_vault_api'
TESTS = ('test_the_admission_reads_the_consent_committed_after_its_first_read',
         'test_the_lease_reads_the_consent_committed_after_the_admission',
         'test_a_change_waits_for_the_admission_and_the_lease_that_read_the_consent',
         'test_a_lock_wait_at_the_gate_is_unavailable_not_a_refusal',
         'test_the_gate_leaves_the_account_row_to_its_writers')
# The owner's next chat consent revision of the account in a state, with the wording of the last one: a new row,
# never an update (contract 2001341 point 8).
NEXT = """INSERT INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,provider_key,access_method,revision,state,
          consent_version,consent_lang,consent_sha256,actor) SELECT instance_uuid,owner_id,account_id,provider_key,
          access_method,revision+1,%s,consent_version,consent_lang,consent_sha256,'k9-qa' FROM owner_api_chat_consent
          WHERE account_id=%s ORDER BY revision DESC LIMIT 1"""
CLOSE = 'UPDATE api_chat_consent_wording SET valid_to=UTC_TIMESTAMP(3) WHERE access_method=%s AND consent_version=%s'
OPEN = 'UPDATE api_chat_consent_wording SET valid_to=NULL WHERE access_method=%s AND consent_version=%s'
# A failed or unknown selection carries a code (unit 0097); the assignments run from left to right.
SELECTION = "UPDATE k9_chat_target SET state=%s,code=IF(state IN ('denied','failed','unknown'),'qa_state',NULL) WHERE id=%s"


def setUpModule():
    slot.setUpModule()


def tearDownModule():
    slot.tearDownModule()


def load_tests(loader, tests, pattern):
    """Only the tests of this file, not the ones BrokerChatFresh inherits from BrokerSlot."""
    return unittest.TestSuite(BrokerChatFresh(name) for name in TESTS)


def write(statement, args, wait=None):
    """Another transaction writes and commits; wait bounds its lock wait in seconds."""
    with base.tx('root') as c:
        if wait:
            c.execute('SET SESSION innodb_lock_wait_timeout=%s', (wait,))
        c.execute(statement, args)


class BrokerChatFresh(slot.BrokerSlot):
    def place(self):
        """A verified DeepSeek account on its K9 place with the owner's rule for the API worker and the chat consent:
        a chat work call is admitted. Returns the account and the work call."""
        account = self.store()
        cid = self.binding(account)[0]['connection_id']
        self.assertEqual(self.verified(account)['state'], 'ready')
        generation = scalar('SELECT generation FROM readiness_connection WHERE connection_id=%s', (cid,))
        end = time.monotonic() + 10     # the probe reports right after ready; let it finish first
        while time.monotonic() < end and not scalar('SELECT COUNT(*) FROM readiness_report WHERE connection_id=%s',
                                                    (cid,)):
            time.sleep(0.025)
        with base.tx('root') as c:
            c.execute("""SELECT s.provider_id,s.product FROM seat s JOIN readiness_connection rc ON rc.seat_id=s.id
                         WHERE rc.connection_id=%s""", (cid,))
            seat = c.fetchone()
            c.execute("""INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,
                         source_checked_at,source,created_by) VALUES (%s,%s,'api_worker','allowed',
                         'https://example.invalid',UTC_TIMESTAMP(),'qa','qa')""", (seat['provider_id'], seat['product']))
            rule = c.lastrowid
        self.seat_rule(cid, rule)
        work = dict(action='work', connection_id=cid, generation=generation, model='', prompt='QA')
        self.assertEqual(self.work(work), {'text': 'QA'})
        return account, work

    @staticmethod
    def changes(account):
        """The owner's changes that end the consent a selection was made with: (name, change, undo); a change and an
        undo are (statement, args), undo None when the next selection needs none."""
        return (('revoked', (NEXT, ('revoked', account)), (NEXT, ('granted', account))),
                ('granted again', (NEXT, ('granted', account)), None),
                ('wording closed', (CLOSE, (METHOD, qa.CHAT_WORDING)), (OPEN, (METHOD, qa.CHAT_WORDING))))

    def admitted(self, selection):
        return scalar('SELECT work_admitted_at IS NOT NULL FROM k9_chat_target WHERE id=%s', (selection,))

    def test_the_admission_reads_the_consent_committed_after_its_first_read(self):
        account, work = self.place()
        admit = self.b.admit
        for name, change, undo in self.changes(account):
            chat = self.chat(work['connection_id'], work['generation'])
            calls = len(self.trace)

            def late(cur, connection, generation):
                row = admit(cur, connection, generation)  # the admission's first consistent reads are done
                write(*change)
                return row
            with patch.object(self.b, 'admit', late):
                self.refused(lambda d: self.work(d, chat), work, 'api_not_allowed')
            self.assertEqual(len(self.trace), calls, name)  # no ticket, no lease, no worker call
            self.assertEqual(self.admitted(chat['selection_id']), 0, name)
            if undo:
                write(*undo)
            self.assertEqual(self.work(work), {'text': 'QA'}, name)

    def test_the_lease_reads_the_consent_committed_after_the_admission(self):
        account, work = self.place()
        admit = self.b.admit
        for name, change, undo in self.changes(account):
            calls, seen = len(self.trace), []

            def late(cur, connection, generation):
                row = admit(cur, connection, generation)
                seen.append(connection)
                if len(seen) == 2:  # the lease: its transaction has read the account and the scope
                    write(*change)
                return row
            with patch.object(self.b, 'admit', late):
                self.assertEqual(self.work(work), {'error': 'api_not_allowed'}, name)
            self.assertEqual(len(seen), 2, name)
            # the worker got no key and called no provider: the refused lease is its only trace
            self.assertEqual(self.trace[calls:], [('refused', account, 'api_not_allowed')], name)
            if undo:
                write(*undo)
            self.assertEqual(self.work(work), {'text': 'QA'}, name)

    def test_a_change_waits_for_the_admission_and_the_lease_that_read_the_consent(self):
        account, work = self.place()
        work_model, chat_gate = self.b.work_model, self.b.chat_gate
        revoked, _, closed = self.changes(account)
        for name, change, undo in (revoked, closed, ('selection ended', None, None)):
            chat = self.chat(work['connection_id'], work['generation'])
            if change is None:  # the selection of this very call ends meanwhile (as the sweep of unit 0097 ends it)
                change, undo = (SELECTION, ('failed', chat['selection_id'])), (SELECTION, ('calling', chat['selection_id']))
            waits = []

            def attempt():
                try:
                    write(*change, wait=1)
                except base.pymysql.MySQLError as exc:
                    waits.append(exc.args[0])
                else:
                    waits.append('written')
                    write(*undo)

            def admitted(row, requested):  # in the admission's transaction, after its gate
                attempt()
                return work_model(row, requested)

            def gate(cur, selection, connection, generation, revision, admit):  # the lease's gate, then the change
                held = chat_gate(cur, selection, connection, generation, revision, admit=admit)
                if not admit:
                    attempt()
                return held
            with patch.object(self.b, 'work_model', admitted), patch.object(self.b, 'chat_gate', gate):
                self.assertEqual(self.work(work, chat), {'text': 'QA'}, name)
            self.assertEqual(waits, [1205, 1205], name)
            if change[0] == SELECTION:
                continue
            stale = self.chat(work['connection_id'], work['generation'])
            write(*change, wait=1)  # after the commit at once; the next call sees it
            self.refused(lambda d: self.work(d, stale), work, 'api_not_allowed')
            self.assertEqual(self.admitted(stale['selection_id']), 0, name)
            write(*undo)
            self.assertEqual(self.work(work), {'text': 'QA'}, name)

    def test_a_lock_wait_at_the_gate_is_unavailable_not_a_refusal(self):
        """A lock the gate waits for past innodb_lock_wait_timeout (here the open wording, held by another transaction)
        is no answer of the gate: the admission and the lease end as unavailable, never api_not_allowed; the admission
        writes nothing and the lease reads no key."""
        account, work = self.place()
        hold = ('SELECT 1 FROM api_chat_consent_wording WHERE access_method=%s AND consent_version=%s FOR UPDATE',
                (METHOD, qa.CHAT_WORDING))
        before = scalar('SELECT @@GLOBAL.innodb_lock_wait_timeout')
        write('SET GLOBAL innodb_lock_wait_timeout=%s', (1,))   # the broker connects anew for each transaction
        try:
            chat = self.chat(work['connection_id'], work['generation'])
            calls = len(self.trace)
            with base.tx('root') as c:
                c.execute(*hold)
                self.refused(lambda d: self.work(d, chat), work, 'unavailable')
            self.assertEqual(len(self.trace), calls)  # no ticket, no lease, no worker call
            self.assertEqual(self.admitted(chat['selection_id']), 0)
            admit, seen = self.b.admit, []
            with base.tx('root') as c:
                def late(cur, connection, generation):
                    row = admit(cur, connection, generation)
                    seen.append(connection)
                    if len(seen) == 2:  # the lease: the wording is held until the lease has ended
                        c.execute(*hold)
                    return row
                calls = len(self.trace)
                with patch.object(self.b, 'admit', late):
                    self.assertEqual(self.work(work), {'error': 'unavailable'})
            self.assertEqual(len(seen), 2)
            self.assertEqual(self.trace[calls:], [('refused', account, 'unavailable')])  # no key, no provider call
        finally:
            write('SET GLOBAL innodb_lock_wait_timeout=%s', (before,))
        self.assertEqual(self.work(work), {'text': 'QA'})

    def test_the_gate_leaves_the_account_row_to_its_writers(self):
        """The K9 writers lock the account row first and the readiness rows after it (k9_readiness_report). The
        admission and the lease hold the readiness rows of the rule, so the gate must not lock the account row: during
        both another transaction locks it at once, and the call goes on."""
        account, work = self.place()
        work_model, chat_gate = self.b.work_model, self.b.chat_gate
        waits = []

        def attempt():
            try:
                write('SELECT account_id FROM k9_account WHERE account_id=%s FOR UPDATE', (account,), wait=1)
            except base.pymysql.MySQLError as exc:
                waits.append(exc.args[0])
            else:
                waits.append('locked')

        def admitted(row, requested):  # in the admission's transaction, after its gate
            attempt()
            return work_model(row, requested)

        def gate(cur, selection, connection, generation, revision, admit):  # the lease's gate, then the attempt
            held = chat_gate(cur, selection, connection, generation, revision, admit=admit)
            if not admit:
                attempt()
            return held
        with patch.object(self.b, 'work_model', admitted), patch.object(self.b, 'chat_gate', gate):
            self.assertEqual(self.work(work), {'text': 'QA'})
        self.assertEqual(waits, ['locked', 'locked'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
