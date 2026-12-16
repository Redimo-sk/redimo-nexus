#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""DB QA of the K9 chat route of unit 0097 (contract 2001341 v5 points 5 to 5.5, the shapes of 2001471 v2, K9's S1
to S9): the selection at the owner's message (trigger k9_chat_capture), k9_chat_pending, k9_chat_claim,
k9_chat_finish, k9_chat_sweep, the journal k9_chat_event, owner_k9_chat_history and the console membership of a
provider whose chat the owner enabled. API places are made by the broker as in test_k9_broker_slot_db, with the QA
stand-in of the chat consent tables of Z1b. Synthetic accounts only: no key, no vault, no provider, no network. Run
only in a disposable container (NEXUS_K9_SLOT_QA=1)."""
from decimal import Decimal
import json
from pathlib import Path
import sys
import threading
import time
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_slot_db as slot  # noqa: E402
import test_k9_chat_consent_db as consent  # noqa: E402

base = slot.base
qa = slot.qa
scalar = slot.scalar
outcome = consent.outcome
PROVIDER = 'deepseek'
METHOD = 'deepseek_vault_api'
CONSOLE = 'qaowner'
# The white space of Python's str.isspace (the dispatcher's _text): a body and an answer need one other character.
SPACES = ('\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0 ' + ''.join(chr(c) for c in range(0x2000, 0x200b))
          + '    　')
HISTORY = ['thread', 'message', 'provider', 'connection_id', 'task_id', 'digest', 'state', 'reply', 'code']
SESSION = ('k9_qa_route', 'k9_qa_fail')


def setUpModule():
    slot.setUpModule()
    # The registered chain applied unit 0097 once; it is rerunnable, so a second run changes nothing and fails nowhere.
    base.DB.sql((base.PENDING / 'k9-chat.sql').read_text(encoding='utf-8'))


def tearDownModule():
    slot.tearDownModule()


def rows(query, args=()):
    with base.tx('root') as c:
        c.execute(query, args)
        return [tuple(r.values()) for r in c.fetchall()]


def ms(seconds):
    return Decimal(seconds).quantize(Decimal('0.001'))


def call(procedure, args=(), user=CONSOLE, at=None, autocommit=False):
    """One call of the dispatcher as MariaOwnerStore makes it (autocommit=0 without BEGIN, the console's role): its
    rows, or the message of the database error that ended the transaction. at freezes the session's clock (seconds
    since the epoch)."""
    def run(c):
        if at is not None:
            c.execute("SET time_zone='+00:00'")
            c.execute('SET timestamp=%s', (ms(at),))
        c.execute('CALL %s(%s)' % (procedure, ','.join(['%s'] * len(args))), args)
        answer = [dict(r) for r in c.fetchall()]
        while c.nextset():
            pass
        return answer
    return outcome(run, user, autocommit)


def epoch(column, selection):
    """A time column of the selection in seconds since the epoch (it is stored in UTC)."""
    with base.tx('root') as c:
        c.execute("SET time_zone='+00:00'")
        c.execute('SELECT UNIX_TIMESTAMP(%s) AS t FROM k9_chat_target WHERE id=%%s' % column, (selection,))
        return Decimal(c.fetchone()['t'])


def until(check, what, timeout=30.0):
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            raise AssertionError('timed out: ' + what)
        time.sleep(0.02)


def waiting():
    """Sessions that wait for owner_setup_lock. The process list shows the statement of a stored routine; INNODB_TRX
    may say RUNNING for such a wait (MariaDB 10.11: the locking read of one row by its key waits in the optimizer,
    state Statistics), so its LOCK WAIT is not counted."""
    return rows("""SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID<>CONNECTION_ID() AND COMMAND='Query'
                   AND INFO LIKE %s AND TIME_MS>=200""", ('%owner_setup_lock%FOR UPDATE%',))[0][0]


class ChatFlow(unittest.TestCase):
    """The broker fixture of test_k9_broker_slot_db (its setUp and helpers, none of its tests)."""
    XAI_ISSUE = slot.BrokerSlot.XAI_ISSUE       # read by the setUp of BrokerSlot
    setUp = slot.BrokerSlot.setUp
    store = slot.BrokerSlot.store
    apply_model = staticmethod(slot.BrokerSlot.apply_model)
    seat_rule = staticmethod(slot.BrokerSlot.seat_rule)
    binding = staticmethod(slot.BrokerSlot.binding)
    publish = staticmethod(consent.ChatConsent.publish)
    revoke = staticmethod(consent.ChatConsent.revoke)

    def account(self, model='qa-model-a', enable=True):
        """A new API place of DeepSeek whose chat the owner enabled. Its consent is revoked after the test: one enabled
        account of the owner and the provider, else every message is account_ambiguous."""
        account = self.store()
        self.apply_model(account, model)
        self.allow(account)
        if enable:
            self.enable(account)
        self.addCleanup(self.revoke, account, 'release')
        return account

    def allow(self, account):
        """The owner's rule allows the API worker on the account's seat, as test_k9_broker_slot_db makes it."""
        cid = self.binding(account)[0]['connection_id']
        with base.tx('root') as c:
            c.execute("""SELECT s.provider_id,s.product FROM seat s JOIN readiness_connection rc ON rc.seat_id=s.id
                         WHERE rc.connection_id=%s""", (cid,))
            seat = c.fetchone()
            c.execute("""INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,
                         source_checked_at,source,created_by) VALUES (%s,%s,'api_worker','allowed',
                         'https://example.invalid',UTC_TIMESTAMP(),'qa','qa')""", (seat['provider_id'], seat['product']))
            rule = c.lastrowid
        self.seat_rule(cid, rule)

    @staticmethod
    def supersede(cid):
        """The place ends: its connection superseded, as the broker's release writes it."""
        with base.tx('root') as c:
            c.execute("""UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3)
                         WHERE connection_id=%s""", (cid,))

    @staticmethod
    def enable(account, enabled=1):
        expected = scalar('SELECT COALESCE(MAX(revision),0) FROM owner_api_chat_consent WHERE account_id=%s', (account,))
        answer = outcome(lambda c: consent.ChatConsent.call_write(c, account, enabled, expected))
        assert isinstance(answer, tuple), answer
        return answer

    @staticmethod
    def place(account):
        with base.tx('root') as c:
            c.execute('SELECT * FROM k9_api_slot_current WHERE account_id=%s', (account,))
            return c.fetchone()

    @staticmethod
    def post(body='Ahoj K9', files=(), model=None, k9=True, origin='console', request=None, rid=None,
             targets=(PROVIDER,), **session):
        """The console's post (maria_owner.post_addressed): K9's request and model in the session around
        owner_store_message, cleared afterwards. Answers the stored message id, or the database error."""
        rid = rid or str(uuid.uuid4())
        assert set(session) <= set(SESSION), session

        def run(c):
            c.execute("SELECT id FROM owner_thread WHERE thread_key='first'")
            dest = c.fetchone()['id']
            c.execute('SET @nexus_origin=%s,@nexus_k9_request=%s,@nexus_k9_model=%s',
                      (origin, (request or rid) if k9 else None, model))
            for name, value in session.items():
                c.execute('SET @%s=%%s' % name, (value,))
            try:
                c.execute('CALL owner_store_message(%s,%s,%s,%s,NULL,%s,%s,@k9_qa_mid)',
                          (dest, rid, body, json.dumps(list(files)), json.dumps(list(targets)),
                           json.dumps(list(targets))))
            finally:
                c.execute('SET @nexus_origin=NULL,@nexus_k9_request=NULL,@nexus_k9_model=NULL,'
                          '@k9_qa_route=NULL,@k9_qa_fail=NULL')
            c.execute('SELECT @k9_qa_mid AS mid')
            return c.fetchone()['mid']
        return outcome(run)

    @staticmethod
    def target(message=None, selection=None):
        with base.tx('root') as c:
            if selection:
                c.execute('SELECT * FROM k9_chat_target WHERE id=%s', (selection,))
            else:
                c.execute('SELECT * FROM k9_chat_target WHERE message_id=%s', (message,))
            found = c.fetchall()
        assert len(found) <= 1, found
        return dict(found[0]) if found else None

    def verdict(self, message):
        self.assertIsInstance(message, int, message)
        row = self.target(message)
        return (row['state'], row['code']) if row else None

    @staticmethod
    def events(selection):
        return rows('SELECT op,from_state,to_state,code FROM k9_chat_event WHERE selection_id=%s ORDER BY id',
                    (selection,))

    def reserved(self, **post):
        message = self.post(**post)
        self.assertIsInstance(message, int, message)
        row = self.target(message)
        self.assertEqual((row['state'], row['code']), ('reserved', None), row)
        return row

    def claimed(self, **post):
        row = self.reserved(**post)
        answer = call('k9_chat_claim', (row['id'],))
        self.assertEqual((answer[0]['state'], answer[0]['code']), ('calling', None), answer)
        return row, answer[0]

    @staticmethod
    def clear():
        """Ends the selections of earlier tests: a sweep ten days ahead until nothing is left."""
        far = time.time() + 10 * 86400
        for _ in range(100):
            if call('k9_chat_sweep', at=far) == [dict(expired=0, unknown=0)]:
                return
        raise AssertionError('the sweep did not end')

    def qa_trigger(self, name, statement):
        with base.tx('root') as c:
            c.execute(statement)
        self.addCleanup(rows, 'DROP TRIGGER IF EXISTS ' + name)

    # --- the text rule --------------------------------------------------------------------------------------------

    def test_the_text_rule_is_the_dispatchers(self):
        """K9's S6: the class of str.isspace, at most 12000 characters without trimming, no NUL. U+FFFC (the body of
        a message of attachments only) and U+200B are text."""
        self.assertEqual({chr(c) for c in range(0x110000) if chr(c).isspace()}, set(SPACES))

        def valid(text):
            return scalar('SELECT k9_chat_text_valid(%s)', (text,))
        for ch in SPACES:
            self.assertEqual(valid(ch * 3), 0, hex(ord(ch)))
            self.assertEqual(valid(ch + 'a' + ch), 1, hex(ord(ch)))
        self.assertEqual([valid(SPACES), valid(None), valid(''), valid('a\x00b')], [0, 0, 0, 0])
        self.assertEqual([valid('a' * 12000), valid('a' * 12001), valid(' ' * 11999 + 'a')], [1, 0, 1])
        self.assertEqual([valid('￼'), valid('​'), valid('\U0001F600')], [1, 1, 1])

    # --- the selection at the owner's message ---------------------------------------------------------------------

    def test_a_message_to_an_enabled_provider_is_reserved_once(self):
        """Contract v5 point 5.1, K9's S1 to S5: one reserved selection with its whole target and the journal row; a
        repeated post with the same request id selects nothing again."""
        account = self.account()
        place = self.place(account)
        rid = str(uuid.uuid4())
        message = self.post(body='  Ahoj K9  ', rid=rid)
        row = self.target(message)
        expect = dict(
            provider_id=scalar('SELECT id FROM provider WHERE provider_key=%s', (PROVIDER,)),
            agent_id=place['agent_id'], seat_id=place['seat_id'], connection_id=place['connection_id'],
            connection_generation=place['connection_generation'], account_id=account,
            account_generation=place['account_generation'], method=METHOD, model='qa-model-a',
            model_revision=scalar('SELECT model_revision FROM k9_account WHERE account_id=%s', (account,)),
            consent_version=qa.CHAT_WORDING,
            consent_revision=scalar('SELECT MAX(revision) FROM owner_api_chat_consent WHERE account_id=%s',
                                    (account,)),
            state='reserved', code=None, claimed_at=None, answer=None)
        self.assertEqual({key: row[key] for key in expect}, expect)
        self.assertEqual(self.events(row['id']), [('select', None, 'reserved', None)])
        self.assertEqual(self.post(body='  Ahoj K9  ', rid=rid), message)
        self.assertEqual(rows('SELECT COUNT(*) FROM k9_chat_target WHERE message_id=%s', (message,)), [(1,)])
        self.assertEqual(len(self.events(row['id'])), 1)

    def test_only_the_consoles_request_of_this_message_is_selected(self):
        """Contract v5 point 5.1: without K9's request of this post, or from another origin, no selection."""
        self.account()
        for post in (dict(k9=False), dict(origin='bridge'), dict(request=str(uuid.uuid4()))):
            message = self.post(**post)
            self.assertIsInstance(message, int, (post, message))
            self.assertIsNone(self.target(message), post)

    def test_a_provider_is_a_member_of_the_first_thread_while_its_chat_is_on(self):
        """K9's S8: the K9 branch of owner_console_thread_members gives exactly one row (owner_store_message needs
        valid_count = 1), only in the first thread, never for Grok (unit 0077 reads the view)."""
        def count(key, first=True):
            return rows("""SELECT COUNT(*) FROM owner_console_thread_members m JOIN owner_thread t ON t.id=m.thread_id
                           WHERE (t.thread_key='first')=%s AND m.provider_key=%s""", (first, key))[0][0]
        self.assertEqual(count(PROVIDER), 0)
        self.assertEqual(self.post(), 'recipient_unavailable')
        first = self.account()
        self.assertEqual(count(PROVIDER), 1)
        second = self.account()
        self.assertEqual((count(PROVIDER), count(PROVIDER, first=False)), (1, 0))
        grok = count('grok')
        with base.tx('root') as c:
            c.execute("""INSERT INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,provider_key,access_method,
                         revision,state,consent_version,consent_lang,consent_sha256,actor) SELECT i.instance_uuid,
                         t.owner_id,%s,'grok','xai_vault_api',1,'granted',%s,'sk',%s,'k9-qa' FROM instance_identity i
                         JOIN owner_thread t ON t.thread_key='first' WHERE i.singleton=1""",
                      (str(uuid.uuid4()), qa.CHAT_WORDING, qa.sha(qa.CHAT_TEXT)))
        self.assertEqual(count('grok'), grok)
        for account in (first, second):
            self.assertIsInstance(self.revoke(account, 'release'), int)
        self.assertEqual(count(PROVIDER), 0)

    def test_two_enabled_accounts_are_ambiguous(self):
        """Contract v5 (K9's S3 with the code of Grok Boti): nobody delivers it, so not route_conflict."""
        self.account()
        self.account()
        row = self.target(self.post())
        self.assertEqual((row['state'], row['code'], row['account_id']), ('denied', 'account_ambiguous', None))
        self.assertEqual(self.events(row['id']), [('select', None, 'denied', 'account_ambiguous')])

    def test_the_body_and_the_model_decide_first(self):
        """K9's S6: body_invalid, then model_invalid (the owner's model of this message, else the account's)."""
        account = self.account()
        for body in (' \t　', 'a\x00b', SPACES):
            self.assertEqual(self.verdict(self.post(body=body)), ('denied', 'body_invalid'), repr(body))
        # A tab, not U+00A0 alone: owner_store_message keeps a text equal to '' in its collation (U+00A0 alone among
        # them) as U+FFFC, the placeholder of an attachment, so the selection never sees U+00A0 alone.
        self.assertEqual(self.verdict(self.post(body='\t', model='bad model')), ('denied', 'body_invalid'))
        self.assertEqual(self.verdict(self.post(model='bad model')), ('denied', 'model_invalid'))
        self.assertEqual(self.verdict(self.post(model='x' * 121)), ('denied', 'model_invalid'))
        row = self.reserved(model='qa-explicit/model:1@x')
        self.assertEqual(row['model'], 'qa-explicit/model:1@x')
        self.assertIsInstance(self.revoke(account, 'release'), int)
        self.account(model=None)
        self.assertEqual(self.verdict(self.post()), ('denied', 'model_invalid'))
        self.assertEqual(self.reserved(model='qa-model-c')['model'], 'qa-model-c')

    def test_the_rule_the_consent_and_the_place_refuse_at_the_selection(self):
        """The order of the selection after the body and the model: place, consent, rule."""
        account = self.account()
        place = self.place(account)
        rule = scalar('SELECT allowed_rule_id FROM seat WHERE id=%s', (place['seat_id'],))
        self.seat_rule(place['connection_id'], None)
        try:
            self.assertEqual(self.verdict(self.post()), ('denied', 'api_not_allowed'))
        finally:
            self.seat_rule(place['connection_id'], rule)
        self.assertEqual(self.verdict(self.post()), ('reserved', None))
        _, reopen = self.publish(METHOD, 'K9 QA: a new chat consent text ' + uuid.uuid4().hex)
        try:
            self.assertEqual(self.verdict(self.post()), ('denied', 'consent_missing'))
        finally:
            reopen()
        self.supersede(place['connection_id'])
        self.assertEqual(self.verdict(self.post()), ('denied', 'slot_inactive'))

    def test_another_route_of_the_recipient_is_a_conflict(self):
        """K9's S4: another route of the same message and provider, at the selection and at the claim."""
        account = self.account()
        cid = self.place(account)['connection_id']
        self.qa_trigger('k9_qa_other_route', """CREATE OR REPLACE TRIGGER k9_qa_other_route BEFORE INSERT ON
            owner_message_recipient FOR EACH ROW BEGIN IF @k9_qa_route IS NOT NULL THEN INSERT INTO
            bridge_owner_input VALUES(NEW.message_id,NEW.provider_id,@k9_qa_route,REPEAT('a',64)); END IF; END""")
        row = self.target(self.post(k9_qa_route=cid))
        self.assertEqual((row['state'], row['code']), ('denied', 'route_conflict'))
        row = self.reserved()
        with base.tx('root') as c:
            c.execute("INSERT INTO bridge_owner_input VALUES(%s,%s,%s,REPEAT('b',64))",
                      (row['message_id'], row['provider_id'], cid))
        got = call('k9_chat_claim', (row['id'],))
        self.assertEqual((got[0]['state'], got[0]['code'], got[0]['prompt']), ('denied', 'route_conflict', None))
        self.assertEqual(self.target(selection=row['id'])['state'], 'denied')

    def test_an_error_of_the_selection_is_denied_or_ends_the_message(self):
        """K9's S5: another error is denied/select_failed and the message stays; when even that row fails, or for a
        lock wait, a deadlock or an interruption, the error ends the owner's message (owner_store_message rolls
        back), never a silent loss."""
        self.account()
        self.qa_trigger('k9_qa_select_error', """CREATE OR REPLACE TRIGGER k9_qa_select_error BEFORE INSERT ON
            k9_chat_target FOR EACH ROW BEGIN IF @k9_qa_fail=1 THEN SET @k9_qa_fail=0;
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_qa_select_error'; ELSEIF @k9_qa_fail=2 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_qa_select_error'; ELSEIF @k9_qa_fail=3 THEN
            SIGNAL SQLSTATE '40001' SET MYSQL_ERRNO=1213,MESSAGE_TEXT='k9_qa_deadlock'; END IF; END""")
        message = self.post(k9_qa_fail=1)
        row = self.target(message)
        self.assertEqual((row['state'], row['code'], row['account_id'], row['agent_id']),
                         ('denied', 'select_failed', None, None))
        self.assertEqual(self.events(row['id']), [('select', None, 'denied', 'select_failed')])
        for fail, error in ((2, 'k9_qa_select_error'), (3, 'k9_qa_deadlock')):
            rid = str(uuid.uuid4())
            self.assertEqual(self.post(rid=rid, k9_qa_fail=fail), error)
            self.assertEqual(rows('SELECT COUNT(*) FROM owner_message WHERE request_id=%s', (rid,)), [(0,)])

    # --- the claim ------------------------------------------------------------------------------------------------

    def test_the_claim_answers_the_whole_body_and_binds_the_selection(self):
        """2001471 v2 point 2: the binding columns and the whole body (no TRIM, no LEFT); not_reserved and not_found
        write nothing."""
        self.account()
        body = '  Ahoj  K9 \t\n'
        row = self.reserved(body=body)
        got = call('k9_chat_claim', (row['id'],))
        self.assertEqual(got, [dict(selection_id=row['id'], state='calling', code=None, method=METHOD,
                                    connection_id=row['connection_id'],
                                    connection_generation=row['connection_generation'], model=row['model'],
                                    consent_revision=row['consent_revision'], prompt=body)])
        empty = dict(method=None, connection_id=None, connection_generation=None, model=None, consent_revision=None,
                     prompt=None)
        self.assertEqual(call('k9_chat_claim', (row['id'],)),
                         [dict(selection_id=row['id'], state='denied', code='not_reserved', **empty)])
        missing = str(uuid.uuid4())
        self.assertEqual(call('k9_chat_claim', (missing,)),
                         [dict(selection_id=missing, state='denied', code='not_found', **empty)])
        self.assertEqual(self.events(row['id']), [('select', None, 'reserved', None),
                                                  ('claim', 'reserved', 'calling', None)])
        self.assertIsNotNone(self.target(selection=row['id'])['claimed_at'])

    def test_the_claim_checks_the_model_and_the_attachments_again(self):
        """Requirement 4 (A -> B -> A of the model is generation_changed) and contract v5 point 5.1b."""
        account = self.account()
        row = self.reserved()
        self.apply_model(account, 'qa-model-b')
        self.apply_model(account, 'qa-model-a')
        got = call('k9_chat_claim', (row['id'],))
        self.assertEqual((got[0]['state'], got[0]['code']), ('denied', 'generation_changed'))
        self.assertEqual(self.events(row['id'])[-1], ('claim', 'reserved', 'denied', 'generation_changed'))
        row = self.reserved(body='', files=[dict(name='a.txt', data='YQ==')])
        got = call('k9_chat_claim', (row['id'],))
        self.assertEqual((got[0]['state'], got[0]['code']), ('denied', 'attachments_unsupported'))

    def test_the_claim_checks_the_consent_the_rule_and_the_place_again(self):
        account = self.account()
        place = self.place(account)
        rule = scalar('SELECT allowed_rule_id FROM seat WHERE id=%s', (place['seat_id'],))
        row = self.reserved()
        self.seat_rule(place['connection_id'], None)
        try:
            got = call('k9_chat_claim', (row['id'],))
        finally:
            self.seat_rule(place['connection_id'], rule)
        self.assertEqual((got[0]['state'], got[0]['code']), ('denied', 'api_not_allowed'))
        # The owner turns the chat off and on again: the selection's revision no longer counts.
        row = self.reserved()
        self.assertIsInstance(self.revoke(account, 'release'), int)
        self.enable(account)
        got = call('k9_chat_claim', (row['id'],))
        self.assertEqual((got[0]['state'], got[0]['code']), ('denied', 'consent_missing'))
        row = self.reserved()
        self.supersede(place['connection_id'])
        got = call('k9_chat_claim', (row['id'],))
        self.assertEqual((got[0]['state'], got[0]['code']), ('denied', 'slot_inactive'))

    def test_a_reservation_lives_900_seconds(self):
        """2001471 v2 points 1 and 2 with the clock frozen at 899.999 s and 900.000 s."""
        self.account()
        self.clear()
        row = self.reserved()
        start = epoch('reserved_at', row['id'])
        live = call('k9_chat_pending', (16,), at=start + Decimal('899.999'))
        self.assertEqual([r['selection_id'] for r in live], [row['id']])
        self.assertEqual(call('k9_chat_pending', (16,), at=start + 900), [])
        got = call('k9_chat_claim', (row['id'],), at=start + 900)
        self.assertEqual((got[0]['state'], got[0]['code'], got[0]['prompt']), ('denied', 'not_reserved', None))
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['state'], stored['code'], stored['claimed_at']), ('failed', 'selection_expired', None))
        self.assertEqual(self.events(row['id'])[-1], ('claim', 'reserved', 'failed', 'selection_expired'))
        row = self.reserved()
        got = call('k9_chat_claim', (row['id'],), at=epoch('reserved_at', row['id']) + Decimal('899.999'))
        self.assertEqual(got[0]['state'], 'calling')

    def test_pending_lists_live_reservations_in_order_and_waits_for_no_lock(self):
        self.account()
        self.clear()
        made = [self.reserved()['id'] for _ in range(3)]
        order = [r[0] for r in rows('SELECT id FROM k9_chat_target WHERE id IN (%s,%s,%s) ORDER BY reserved_at,id',
                                    tuple(made))]
        self.assertEqual([r['selection_id'] for r in call('k9_chat_pending', (16,))], order)
        self.assertEqual([r['selection_id'] for r in call('k9_chat_pending', (2,))], order[:2])
        for limit in (0, 17, None, -1):
            self.assertEqual(call('k9_chat_pending', (limit,)), 'k9_chat_pending_limit', limit)
        hold = base.pymysql.connect(unix_socket=str(base.DB.sock), user='root', database='nexus', autocommit=False)
        try:
            with hold.cursor() as h:
                h.execute('SELECT id FROM k9_chat_target WHERE id=%s FOR UPDATE', (order[0],))
            self.assertEqual(consent.blocked('CALL k9_chat_pending(16)'), 'done')
            self.assertEqual(call('k9_chat_sweep'), [dict(expired=0, unknown=0)])
        finally:
            hold.rollback()
            hold.close()

    # --- the finish -----------------------------------------------------------------------------------------------

    def test_the_finish_keeps_the_answer_once(self):
        """2001471 v2 point 3: answered keeps the whole text; a repeat answers the first result and writes nothing;
        another text is a conflict; another transition is not_calling."""
        self.account()
        row, _ = self.claimed()
        text = ' Odpoveď K9 \n'
        first = [dict(selection_id=row['id'], state='answered', code=None, message_id=row['message_id'])]
        self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, text)), first)
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['answer'], stored['code']), (text, None))
        self.assertTrue(stored['answered_at'] and stored['finished_at'])
        self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, text)), first)
        self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, text + 'x')), 'k9_chat_reply_conflict')
        self.assertEqual(call('k9_chat_finish', (row['id'], 'failed', 'unavailable', None)), 'k9_chat_not_calling')
        self.assertEqual(self.events(row['id'])[-1], ('finish', 'calling', 'answered', None))
        self.assertEqual(len(self.events(row['id'])), 3)
        row, _ = self.claimed()
        self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, 'a' * 12000))[0]['state'], 'answered')

    def test_an_invalid_answer_is_unknown_and_the_input_is_checked(self):
        self.account()
        for text in (' 　', 'a\x00', 'a' * 12001):
            row, _ = self.claimed()
            first = [dict(selection_id=row['id'], state='unknown', code='provider_invalid_output', message_id=None)]
            self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, text)), first)
            self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, text)), first)
            self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, 'ok')), 'k9_chat_not_calling')
            self.assertIsNone(self.target(selection=row['id'])['answer'])
        row, _ = self.claimed()
        for args in (('answered', 'unavailable', 'x'), ('answered', None, None), ('failed', None, None),
                     ('failed', 'unavailable', 'x'), ('unknown', 'Bad', None), ('denied', 'unavailable', None),
                     ('calling', None, 'x'), (None, None, None)):
            self.assertEqual(call('k9_chat_finish', (row['id'],) + args), 'k9_chat_finish_invalid', args)
        self.assertEqual(call('k9_chat_finish', (str(uuid.uuid4()), 'failed', 'unavailable', None)),
                         'k9_chat_not_found')
        reserved = self.reserved()
        self.assertEqual(call('k9_chat_finish', (reserved['id'], 'failed', 'unavailable', None)), 'k9_chat_not_calling')
        first = [dict(selection_id=row['id'], state='unknown', code='provider_timeout', message_id=None)]
        self.assertEqual(call('k9_chat_finish', (row['id'], 'unknown', 'provider_timeout', None)), first)
        self.assertEqual(call('k9_chat_finish', (row['id'], 'unknown', 'provider_timeout', None)), first)
        self.assertEqual(call('k9_chat_finish', (row['id'], 'failed', 'provider_timeout', None)), 'k9_chat_not_calling')

    def test_the_owners_revocation_during_the_work_is_kept(self):
        """Codex 15. 12. (msg_508beb88): the revocation of this chat during the work. The broker's admission is
        journaled once; after the owner turns the chat off the lease is refused and the answer is discarded."""
        account = self.account()
        row, got = self.claimed()
        bind = (row['id'], got['connection_id'], got['connection_generation'], got['consent_revision'])

        def admit(c):
            c.execute('CALL k9_chat_work_admit(%s,%s,%s,%s,@k9ok)', bind)
            c.execute('SELECT @k9ok AS ok')
            return c.fetchone()['ok']

        def lease(c):
            c.execute('SELECT k9_chat_work_gate(%s,%s,%s,%s,1) AS ok', bind)
            return c.fetchone()['ok']
        self.assertEqual([outcome(admit, 'qak9'), outcome(admit, 'qak9')], [1, 0])
        self.assertEqual(self.events(row['id'])[-1], ('admit', 'calling', 'calling', None))
        self.assertEqual(outcome(lease, 'qak9'), 1)
        self.assertIsInstance(self.revoke(account, 'release'), int)
        self.assertEqual(outcome(lease, 'qak9'), 0)
        first = [dict(selection_id=row['id'], state='discarded_after_revoke', code=None, message_id=None)]
        self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, 'Neskoro')), first)
        self.assertEqual(call('k9_chat_finish', (row['id'], 'answered', None, 'Neskoro')), first)
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['answer'], stored['work_admitted_at'] is not None), (None, True))
        self.assertEqual([e[0] for e in self.events(row['id'])], ['select', 'claim', 'admit', 'finish'])

    # --- the sweep and P3 of Codex --------------------------------------------------------------------------------

    def test_the_sweep_ends_old_reservations_and_lost_calls(self):
        """2001471 v2 point 4: reserved for 900 s ends as failed/selection_expired, calling for 390 s as
        unknown/unavailable (389.999 s stays); never back to reserved."""
        self.account()
        self.clear()
        row = self.reserved()
        start = epoch('reserved_at', row['id'])
        self.assertEqual(call('k9_chat_sweep', at=start + Decimal('899.999')), [dict(expired=0, unknown=0)])
        self.assertEqual(call('k9_chat_sweep', at=start + 900), [dict(expired=1, unknown=0)])
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['state'], stored['code'], stored['claimed_at']), ('failed', 'selection_expired', None))
        self.assertEqual(self.events(row['id'])[-1], ('sweep', 'reserved', 'failed', 'selection_expired'))
        row, _ = self.claimed()
        claimed = epoch('claimed_at', row['id'])
        self.assertEqual(call('k9_chat_sweep', at=claimed + Decimal('389.999')), [dict(expired=0, unknown=0)])
        self.assertEqual(call('k9_chat_sweep', at=claimed + 390), [dict(expired=0, unknown=1)])
        self.assertEqual(call('k9_chat_sweep', at=claimed + 420), [dict(expired=0, unknown=0)])
        stored = self.target(selection=row['id'])
        self.assertEqual((stored['state'], stored['code'], stored['answer']), ('unknown', 'unavailable', None))
        self.assertEqual(self.events(row['id'])[-1], ('sweep', 'calling', 'unknown', 'unavailable'))

    def test_the_sweep_takes_64_at_a_time_and_skips_a_locked_row(self):
        self.account()
        self.clear()
        made = [self.reserved()['id'] for _ in range(66)]
        later = time.time() + 2000
        hold = base.pymysql.connect(unix_socket=str(base.DB.sock), user='root', database='nexus', autocommit=False)
        try:
            with hold.cursor() as h:
                h.execute('SELECT id FROM k9_chat_target WHERE id=%s FOR UPDATE', (made[0],))
            self.assertEqual(call('k9_chat_sweep', at=later), [dict(expired=64, unknown=0)])
            self.assertEqual(call('k9_chat_sweep', at=later), [dict(expired=1, unknown=0)])
            self.assertEqual(self.target(selection=made[0])['state'], 'reserved')
        finally:
            hold.rollback()
            hold.close()
        self.assertEqual(call('k9_chat_sweep', at=later), [dict(expired=1, unknown=0)])

    def test_a_lost_finish_ends_unknown_and_a_lost_answer_keeps_the_finish(self):
        """P3 of Codex (msg_3cef80ef): the finish of a local method_unsupported is lost before its commit, so the
        sweep ends the call as unknown at 390 s; when only the answer of a committed finish was lost, the repeat
        answers failed/method_unsupported and writes nothing."""
        self.account()
        self.clear()
        lost, _ = self.claimed()

        def rolled_back(c):
            c.execute('CALL k9_chat_finish(%s,%s,%s,%s)', (lost['id'], 'failed', 'method_unsupported', None))
            c.fetchall()
            raise RuntimeError('the commit was lost')
        with self.assertRaises(RuntimeError):
            outcome(rolled_back)
        self.assertEqual(self.target(selection=lost['id'])['state'], 'calling')
        claimed = epoch('claimed_at', lost['id'])
        self.assertEqual(call('k9_chat_sweep', at=claimed + Decimal('389.999')), [dict(expired=0, unknown=0)])
        self.assertEqual(call('k9_chat_sweep', at=claimed + 390), [dict(expired=0, unknown=1)])
        self.assertEqual(call('k9_chat_sweep', at=claimed + 420), [dict(expired=0, unknown=0)])
        self.assertEqual(self.events(lost['id'])[-1], ('sweep', 'calling', 'unknown', 'unavailable'))
        kept, _ = self.claimed()
        first = [dict(selection_id=kept['id'], state='failed', code='method_unsupported', message_id=None)]
        self.assertEqual(call('k9_chat_finish', (kept['id'], 'failed', 'method_unsupported', None)), first)
        self.assertEqual(call('k9_chat_finish', (kept['id'], 'failed', 'method_unsupported', None)), first)
        self.assertEqual([e[0] for e in self.events(kept['id'])], ['select', 'claim', 'finish'])

    # --- the console's reading, the rights and the transaction ----------------------------------------------------

    def test_the_history_shows_the_code_and_the_answer(self):
        """Contract v5 point 5.5 and K9's S9: the columns of owner_bridge_history and the code last."""
        self.account()
        denied = self.target(self.post(model='bad model'))
        row, _ = self.claimed()
        call('k9_chat_finish', (row['id'], 'answered', None, 'Áno'))
        thread = scalar("SELECT id FROM owner_thread WHERE thread_key='first'")
        with base.tx(CONSOLE) as c:
            c.execute('SELECT * FROM owner_k9_chat_history WHERE message IN (%s,%s) ORDER BY message',
                      (denied['message_id'], row['message_id']))
            self.assertEqual([d[0] for d in c.description], HISTORY)
            got = [tuple(r.values()) for r in c.fetchall()]
        self.assertEqual(got, [(thread, denied['message_id'], PROVIDER, None, None, None, 'denied', None,
                                'model_invalid'),
                               (thread, row['message_id'], PROVIDER, row['connection_id'], None, None, 'answered',
                                'Áno', None)])

    def test_every_call_needs_a_transaction_and_only_the_console_calls(self):
        """2001471 v2 point 0: the guard of autocommit, the console's grants, no grant on the selection."""
        for procedure, args in (('k9_chat_pending', (1,)), ('k9_chat_claim', (str(uuid.uuid4()),)),
                                ('k9_chat_finish', (str(uuid.uuid4()), 'failed', 'unavailable', None)),
                                ('k9_chat_sweep', ())):
            self.assertEqual(call(procedure, args, autocommit=True), 'k9_chat_transaction_required', procedure)
        console = ' '.join(r[0] for r in rows('SHOW GRANTS FOR nexus_owner_console'))
        broker = ' '.join(r[0] for r in rows('SHOW GRANTS FOR nexus_k9'))
        for name in ('k9_chat_pending', 'k9_chat_claim', 'k9_chat_finish', 'k9_chat_sweep', 'owner_k9_chat_history'):
            self.assertIn('`%s`' % name, console)
            self.assertNotIn('`%s`' % name, broker)
        for name in ('k9_chat_select', 'k9_chat_select_deny', 'k9_chat_bound_code', 'k9_chat_text_valid'):
            self.assertNotIn('`%s`' % name, console + broker)
        def select(c):
            c.execute('CALL k9_chat_select(1,1,NULL,0,@k9s,@k9t,@k9c)')
        self.assertIn('command denied', str(outcome(select, CONSOLE)))

    # --- S2: no wait for the account a K9 writer holds ------------------------------------------------------------

    def test_s2_a_message_and_a_writer_end_without_a_deadlock(self):
        """K9's S2 and the proof Grok Boti asked for (contract v5). T0 holds owner_setup_lock; the owner's post waits
        for it; the K9 writer (k9_chat_consent_revoke, k9_chat_consent_write) locks the account, then waits for
        owner_setup_lock too. When T0 commits, the post (first in the queue) selects while the writer holds the
        account, then the writer goes on. Without a binary log or with ROW the selection's reads are consistent reads:
        no 1213, the post ends first, the selection is reserved and the claim sees the writer's revision. With a
        statement or mixed binary log they are locking reads and the race ends in a deadlock (1213): unit 0097 needs
        log_bin=OFF or binlog_format=ROW. Prints the binary log and the isolation level of this DB."""
        with base.tx('root') as c:
            c.execute('SELECT @@log_bin AS log_bin,@@binlog_format AS binlog_format,@@tx_isolation AS isolation,'
                      '@@version AS version')
            info = c.fetchone()
        sys.stderr.write('K9-S2-DB: %s\n' % json.dumps(info))
        safe = not info['log_bin'] or info['binlog_format'] == 'ROW'
        previous = None
        for writer in ('revoke', 'write'):
            with self.subTest(writer=writer):
                if previous:
                    # One enabled account per subtest: a writer that lost the deadlock left the previous one enabled.
                    self.assertNotIsInstance(self.revoke(previous, 'release'), str)
                account = previous = self.account()
                if writer == 'revoke':
                    work = lambda: self.revoke(account, 'release')  # noqa: E731
                else:
                    expected = scalar('SELECT MAX(revision) FROM owner_api_chat_consent WHERE account_id=%s',
                                      (account,))
                    work = lambda: outcome(lambda c: consent.ChatConsent.call_write(c, account, 0, expected))  # noqa
                done, errors = {}, {}

                def run(name, job):
                    try:
                        done[name] = (job(), time.monotonic())
                    except BaseException as exc:  # reported below
                        errors[name] = exc
                hold = base.pymysql.connect(unix_socket=str(base.DB.sock), user='root', database='nexus',
                                            autocommit=False)
                threads = []
                try:
                    with hold.cursor() as h:
                        h.execute('SELECT singleton FROM owner_setup_lock WHERE singleton=1 FOR UPDATE')
                    threads.append(threading.Thread(target=run, args=('post', self.post)))
                    threads[-1].start()
                    until(lambda: waiting() == 1, 'the post waits for owner_setup_lock')
                    threads.append(threading.Thread(target=run, args=('writer', work)))
                    threads[-1].start()
                    until(lambda: waiting() == 2, 'the writer waits for owner_setup_lock')
                    self.assertEqual(consent.blocked(
                        'SELECT account_id FROM k9_account WHERE account_id=%s LOCK IN SHARE MODE', (account,)),
                        'locked')
                finally:
                    hold.commit()
                    hold.close()
                    for thread in threads:
                        thread.join(120)
                self.assertEqual(errors, {})
                message, posted = done['post']
                answer, written = done['writer']
                sys.stderr.write('K9-S2-%s: post=%r writer=%r\n' % (writer, message, answer))
                if not safe:
                    self.assertTrue(any('Deadlock' in str(x) for x in (message, answer)), (message, answer))
                    continue
                self.assertIsInstance(message, int, message)
                self.assertNotIsInstance(answer, str, answer)
                self.assertLess(posted, written)
                row = self.target(message)
                self.assertEqual((row['state'], row['code']), ('reserved', None))
                got = call('k9_chat_claim', (row['id'],))
                self.assertEqual((got[0]['state'], got[0]['code']), ('denied', 'consent_missing'))

if __name__ == '__main__':
    unittest.main()
