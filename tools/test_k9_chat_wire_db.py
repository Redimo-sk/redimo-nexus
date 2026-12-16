#!/usr/bin/env python3
"""K9 2001471 + 2001342: the WIRE caller of Codex (provider_bridge.for_k9_selection, agent_dispatch._k9_pending and
_k9_sweep) against the real procedures of unit 0097 in MariaDB, not a model of their answers.

1. pending lists a reserved selection; the caller claims it with the real row (the whole body, the binding, integers),
   the broker's work admits it once, the finish answers with the owner's message; a second delivery, a second claim and
   an unknown selection are refused without work. A place whose account is not ready is selected and claimed too; the
   broker's admission refuses its work as conflict before any lease, so the caller finishes failed/conflict.
2. The refusals of the claim reach the caller as SelectionRefused with the same code and stay committed:
   generation_changed, attachments_unsupported and route_conflict; no work, nothing pending.
3. P3 of Codex: the local method_unsupported finishes failed once. Its finish lost before the commit leaves the call
   calling and the caller's sweep ends it as unknown/unavailable at 390 s (389.999 s stays, 420 s changes nothing); only
   its acknowledgement lost keeps failed/method_unsupported. No work in either case; the other selection stays pending.
4. The bounds and the locks through the caller: pending lists a reservation until 899.999 s and never at 900 s, when the
   claim refuses it as not_reserved and writes failed/selection_expired; at 899.999 s it is claimed. pending and the
   sweep never wait for a locked row; the sweep skips it until it is free.
5. The answer rules of both sides meet: 12 000 characters are answered; 12 001, white space only (str.isspace) and NUL
   end unknown/unavailable without a text; the owner's revocation during the work discards the answer.

Run: NEXUS_K9_SLOT_QA=1 python3 -B tools/test_k9_chat_wire_db.py in a disposable container without network, on a tree
with the WIRE caller of 2001342 (else the module is skipped)."""
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_chat_flow_db as flow  # noqa: E402
import agent_dispatch as dispatch  # noqa: E402
import provider_bridge as bridge  # noqa: E402

base, epoch, ms = flow.base, flow.epoch, flow.ms
WIRE = all(hasattr(module, name) for module, name in (
    (bridge, 'for_k9_selection'), (dispatch, '_k9_pending'), (dispatch, '_k9_sweep')))


def setUpModule():
    if not WIRE:
        raise unittest.SkipTest('this tree has no WIRE caller of 2001342 (provider_bridge.for_k9_selection)')
    flow.setUpModule()


def tearDownModule():
    flow.tearDownModule()


def console(at=None):
    """A dedicated connection of the console as MariaOwnerStore keeps it for the dispatcher (autocommit=0, the console's
    role), idle; at freezes its clock (seconds since the epoch)."""
    db = base.pymysql.connect(unix_socket=str(base.DB.sock), user=flow.CONSOLE, database='nexus', autocommit=False,
                              cursorclass=base.pymysql.cursors.DictCursor, read_timeout=30, write_timeout=30)
    with db.cursor() as c:
        c.execute('SET ROLE ' + base.ROLES[flow.CONSOLE])
        if at is not None:
            c.execute("SET time_zone='+00:00'")
            c.execute('SET timestamp=%s', (ms(at),))
    db.commit()
    return db


class Store:
    """The dispatcher's store as MariaOwnerStore lends it: one transaction of the console per cursor, committed after
    the block, rolled back on an error; at freezes the clock."""

    def __init__(self, at=None):
        self.at = at

    @contextmanager
    def cursor(self):
        db = console(self.at)
        try:
            with db.cursor() as c:
                yield c
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()


class Lossy:
    """The caller's connection whose second commit (the finish after the claim) is lost: 'write' fails before the
    commit, so the caller rolls it back; 'ack' commits and loses only the server's answer."""

    def __init__(self, db, loss):
        self.db, self.loss, self.commits = db, loss, 0

    def __getattr__(self, name):
        return getattr(self.db, name)

    def commit(self):
        self.commits += 1
        if self.commits == 2:
            if self.loss == 'ack':
                self.db.commit()
            raise base.pymysql.err.OperationalError(2013, 'Lost connection to server during query')
        self.db.commit()


class Work:
    """The transport of the WIRE caller (selection_id and consent_revision keyword-only, as _check_transport wants):
    records each call; answer is the provider's answer or a callable of the call that returns it."""

    def __init__(self, answer=None):
        self.calls, self.answer = [], answer

    def __call__(self, cid, generation, model, prompt, *, selection_id, consent_revision):
        self.calls.append((cid, generation, model, prompt, selection_id, consent_revision))
        if callable(self.answer):
            return self.answer(cid, generation, model, prompt, selection_id, consent_revision)
        return self.answer


class WireFlow(flow.ChatFlow):
    """The fixture of ChatFlow (its broker, accounts and helpers), none of its tests."""

    def owner_db(self, at=None):
        db = console(at)
        self.addCleanup(db.close)
        return db

    def target_state(self, selection):
        row = self.target(selection=selection)
        return row['state'], row['code']

    def ready(self, account, model='qa-model-a'):
        """The owner's verify of the account with its pinned model; the probe makes it ready."""
        answer = self.b.verify(dict(action='verify', account_id=account, expected_generation=1, request_id=base.uid(),
                                    expected_model=model))
        self.assertEqual(answer['state'], 'verifying')
        status = lambda: self.b.status(dict(action='status', account_id=account))['state']      # noqa: E731
        flow.until(lambda: status() != 'verifying', 'the probe did not end')
        return status()

    def broker_work(self, seen):
        """The transport as k9_client.work makes it, to the fixture's broker: its answer or {'error': code}."""
        def work(cid, generation, model, prompt, selection, revision):
            try:
                answer = self.b.work(dict(action='work', connection_id=cid, generation=generation, model=model,
                                          prompt=prompt, selection_id=selection, consent_revision=revision))
            except self.wire.Refused as exc:
                answer = {'error': exc.code}
            seen.append(answer)
            return answer
        return Work(work)

    def claim_refused(self, selection, code, db=None, work=None):
        """The caller's claim of the selection is refused with the code, without work."""
        work = work or Work({'text': 'nikdy'})
        with self.assertRaises(bridge.SelectionRefused) as refused:
            bridge.for_k9_selection(db or self.owner_db(), selection, work=work)
        self.assertEqual((refused.exception.code, work.calls), (code, []))

    def test_the_caller_takes_the_real_rows_and_the_broker_admits_one_work(self):
        account = self.account()
        self.assertEqual(self.ready(account), 'ready')
        self.clear()
        body = 'Ahoj K9 – celé telo správy\n'
        row = self.reserved(body=body)
        self.assertEqual(dispatch._k9_pending(Store(), 16), (row['id'],))
        seen = []
        work = self.broker_work(seen)
        selected = bridge.for_k9_selection(self.owner_db(), row['id'], work=work)
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['state'], stored['code']), ('calling', None))
        self.assertEqual(
            (selected.selection_id, selected.method, selected.connection_id, selected.connection_generation,
             selected.model, selected.consent_revision),
            (stored['id'], stored['method'], stored['connection_id'], stored['connection_generation'], stored['model'],
             stored['consent_revision']))
        self.assertEqual((type(selected.connection_generation), type(selected.consent_revision)), (int, int))
        self.assertEqual(dispatch._k9_pending(Store(), 16), ())
        got = selected.deliver()
        self.assertEqual(seen, [{'text': 'QA'}], self.trace[-3:])
        self.assertEqual(got, bridge.Outcome('answered', None, row['message_id']))
        self.assertEqual(work.calls, [(stored['connection_id'], stored['connection_generation'], stored['model'], body,
                                       row['id'], stored['consent_revision'])])
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['state'], stored['code'], stored['answer']), ('answered', None, 'QA'))
        self.assertEqual([e[0] for e in self.events(row['id'])], ['select', 'claim', 'admit', 'finish'])
        with self.assertRaises(bridge.SelectionRefused) as again:      # one selection is delivered once
            selected.deliver()
        self.assertEqual(again.exception.code, 'not_reserved')
        self.claim_refused(row['id'], 'not_reserved')
        self.claim_refused(str(uuid.uuid4()), 'not_found')
        self.assertEqual(len(work.calls), 1)

    def test_a_place_not_ready_ends_failed_without_a_provider_call(self):
        self.account()                                  # never verified: the account is not ready
        self.clear()
        row, seen, calls = self.reserved(), [], len(self.trace)
        got = bridge.for_k9_selection(self.owner_db(), row['id'], work=self.broker_work(seen)).deliver()
        self.assertEqual((seen, got), ([{'error': 'conflict'}], bridge.Outcome('failed', 'conflict', None)))
        self.assertEqual(self.target_state(row['id']), ('failed', 'conflict'))
        self.assertEqual(len(self.trace), calls)        # no lease, no provider call

    def test_the_refusals_of_the_claim_reach_the_caller_committed(self):
        account = self.account()
        cid = self.place(account)['connection_id']
        self.clear()
        changed = self.reserved()['id']
        self.apply_model(account, 'qa-model-b')
        self.apply_model(account, 'qa-model-a')
        attached = self.reserved(body='', files=[dict(name='a.txt', data='YQ==')])['id']
        routed = self.reserved()
        with base.tx('root') as c:
            c.execute("INSERT INTO bridge_owner_input VALUES(%s,%s,%s,REPEAT('b',64))",
                      (routed['message_id'], routed['provider_id'], cid))
        for selection, code in ((changed, 'generation_changed'), (attached, 'attachments_unsupported'),
                                (routed['id'], 'route_conflict')):
            with self.subTest(code=code):
                self.claim_refused(selection, code)
                self.assertEqual(self.target_state(selection), ('denied', code))      # committed by the caller
                self.assertEqual(self.events(selection)[-1], ('claim', 'reserved', 'denied', code))
        self.assertEqual(dispatch._k9_pending(Store(), 16), ())

    def test_a_local_refusal_finishes_failed_and_its_lost_finish_ends_cleanly(self):
        self.account()
        work = Work({'text': 'nikdy'})
        with patch.object(bridge, '_released', lambda method: False):      # the method is not released here
            self.clear()
            kept = self.reserved()['id']
            self.claim_refused(kept, 'method_unsupported', work=work)
            self.assertEqual(self.target_state(kept), ('failed', 'method_unsupported'))
            self.assertEqual([e[0] for e in self.events(kept)], ['select', 'claim', 'finish'])
            for loss, end in (('write', ('unknown', 'unavailable')), ('ack', ('failed', 'method_unsupported'))):
                with self.subTest(loss=loss):
                    self.clear()
                    lost, other = self.reserved()['id'], self.reserved()['id']
                    with self.assertRaises(bridge.K9DispatchError) as failed:
                        bridge.for_k9_selection(Lossy(self.owner_db(), loss), lost, work=work)
                    self.assertEqual(str(failed.exception), 'k9_transaction_unknown')
                    before = ('calling', None) if loss == 'write' else end
                    self.assertEqual(self.target_state(lost), before)
                    self.assertEqual(dispatch._k9_pending(Store(), 16), (other,))
                    claimed = epoch('claimed_at', lost)
                    dispatch._k9_sweep(Store(at=claimed + Decimal('389.999')))
                    self.assertEqual(self.target_state(lost), before)
                    dispatch._k9_sweep(Store(at=claimed + 390))
                    self.assertEqual(self.target_state(lost), end)
                    dispatch._k9_sweep(Store(at=claimed + 420))
                    self.assertEqual(self.target_state(lost), end)
                    self.assertIsNone(self.target(selection=lost)['answer'])
                    self.assertEqual(dispatch._k9_pending(Store(), 16), (other,))
        self.assertEqual(work.calls, [])

    def test_the_bounds_and_the_locks_through_the_caller(self):
        self.account()
        self.clear()
        late = self.reserved()['id']
        start = epoch('reserved_at', late)
        self.assertEqual(dispatch._k9_pending(Store(at=start + Decimal('899.999')), 16), (late,))
        self.assertEqual(dispatch._k9_pending(Store(at=start + 900), 16), ())
        self.claim_refused(late, 'not_reserved', db=self.owner_db(at=start + 900))
        self.assertEqual(self.target_state(late), ('failed', 'selection_expired'))
        live = self.reserved()['id']
        selected = bridge.for_k9_selection(self.owner_db(at=epoch('reserved_at', live) + Decimal('899.999')), live,
                                           work=Work({'text': 'nikdy'}))
        self.assertEqual((selected.selection_id, self.target_state(live)), (live, ('calling', None)))
        locked, free = self.reserved()['id'], self.reserved()['id']
        later = time.time() + 2000
        hold = base.pymysql.connect(unix_socket=str(base.DB.sock), user='root', database='nexus', autocommit=False)
        try:
            with hold.cursor() as h:
                h.execute('SELECT id FROM k9_chat_target WHERE id=%s FOR UPDATE', (locked,))
            began = time.monotonic()
            self.assertCountEqual(dispatch._k9_pending(Store(), 16), (locked, free))
            dispatch._k9_sweep(Store(at=later))
            self.assertLess(time.monotonic() - began, 5)        # no lock wait (the timeout is 50 s)
            self.assertEqual((self.target_state(locked), self.target_state(free)),
                             (('reserved', None), ('failed', 'selection_expired')))
        finally:
            hold.rollback()
            hold.close()
        dispatch._k9_sweep(Store(at=later))
        self.assertEqual(self.target_state(locked), ('failed', 'selection_expired'))

    def test_the_answer_rules_of_the_caller_and_of_the_sql_meet(self):
        account = self.account()
        self.clear()
        for text, end in (('a' * 12000, 'answered'), ('a' * 12001, 'unknown'), (' \x85\t　', 'unknown'),
                          ('a\0b', 'unknown')):
            with self.subTest(length=len(text), end=end):
                row = self.reserved()
                got = bridge.for_k9_selection(self.owner_db(), row['id'], work=Work({'text': text})).deliver()
                stored = self.target(selection=row['id'])
                if end == 'answered':
                    self.assertEqual(got, bridge.Outcome('answered', None, row['message_id']))
                    self.assertEqual((stored['state'], stored['answer']), ('answered', text))
                else:
                    self.assertEqual(got, bridge.Outcome('unknown', 'unavailable', None))
                    self.assertEqual((stored['state'], stored['code'], stored['answer']),
                                     ('unknown', 'unavailable', None))
        # The broker admitted the call and the provider answered; the owner revoked the chat before the finish.
        row, seen = self.reserved(), []

        def late(cid, generation, model, prompt, selection, revision):
            def admit(c):
                c.execute('CALL k9_chat_work_admit(%s,%s,%s,%s,@k9ok)', (selection, cid, generation, revision))
                c.execute('SELECT @k9ok AS ok')
                return c.fetchone()['ok']
            seen.append(flow.outcome(admit, 'qak9'))
            seen.append(self.revoke(account, 'release'))
            return {'text': 'Neskoro'}
        got = bridge.for_k9_selection(self.owner_db(), row['id'], work=Work(late)).deliver()
        self.assertEqual(seen[0], 1)
        self.assertIsInstance(seen[1], int)
        self.assertEqual(got, bridge.Outcome('discarded_after_revoke', None, None))
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['state'], stored['answer']), ('discarded_after_revoke', None))


def load_tests(loader, tests, pattern):
    """Only the tests of this file, not the ones WireFlow inherits from ChatFlow."""
    suite = unittest.TestSuite()
    for name in loader.getTestCaseNames(WireFlow):
        if name in WireFlow.__dict__:
            suite.addTest(WireFlow(name))
    return suite


if __name__ == '__main__':
    unittest.main(verbosity=2)
