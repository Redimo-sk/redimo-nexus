#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""DB QA of the owner's chat consent in unit 0097 (contract 2001341 point 8): k9_chat_consent_write,
k9_chat_consent_revoke, owner_api_chat_consent_state and owner_api_chat_wording_current, on API places the broker made
as in test_k9_broker_slot_db, with the QA stand-in of the chat consent tables of Z1b (Codex's own unit). Synthetic
accounts only: no key, no vault, no provider, no network. Run only in a disposable container (NEXUS_K9_SLOT_QA=1)."""
from pathlib import Path
import sys
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_slot_db as slot  # noqa: E402

base = slot.base
qa = slot.qa
scalar = slot.scalar
METHOD = 'deepseek_vault_api'
WORDING = (qa.CHAT_WORDING, 'sk', qa.sha(qa.CHAT_TEXT))
INVALID = 'k9_chat_consent_invalid'
STALE = 'k9_chat_consent_revision_stale'


def setUpModule():
    slot.setUpModule()


def tearDownModule():
    slot.tearDownModule()


def outcome(call, user='root', autocommit=False):
    """call(cursor) in its own transaction: its answer, or the message of the database error that ended it."""
    try:
        with base.tx(user, autocommit=autocommit) as c:
            return call(c)
    except base.pymysql.MySQLError as exc:
        return exc.args[1] if len(exc.args) > 1 else str(exc)


def blocked(statement, args=()):
    """'locked' when the statement waits for a lock longer than one second, else 'done' (always rolled back)."""
    with base.tx('root') as c:
        c.execute('SET SESSION innodb_lock_wait_timeout=1')
        try:
            c.execute(statement, args)
        except base.pymysql.MySQLError as exc:
            if exc.args[0] == 1205:
                return 'locked'
            raise
        finally:
            c.connection.rollback()
    return 'done'


class ChatConsent(unittest.TestCase):
    """The broker fixture of test_k9_broker_slot_db (its setUp and helpers, none of its tests)."""
    XAI_ISSUE = slot.BrokerSlot.XAI_ISSUE       # read by the setUp of BrokerSlot
    setUp = slot.BrokerSlot.setUp
    store = slot.BrokerSlot.store
    decision = slot.BrokerSlot.decision
    binding = staticmethod(slot.BrokerSlot.binding)

    @staticmethod
    def call_write(c, account, enabled, expected, wording=WORDING, purpose=None, actor=base.ACTOR, generation=1):
        c.execute('CALL k9_chat_consent_write(%s,%s,%s,%s,%s,%s,%s,%s,%s,@k9r,@k9s)',
                  (account, generation, enabled, expected) + tuple(wording) + (purpose, actor))
        c.execute('SELECT @k9r AS revision,@k9s AS state')
        row = c.fetchone()
        return row['revision'], row['state']

    def write(self, account, enabled, expected, user='root', autocommit=False, **extra):
        return outcome(lambda c: self.call_write(c, account, enabled, expected, **extra), user, autocommit)

    @staticmethod
    def revoke(account, reason, user='root', autocommit=False):
        def call(c):
            c.execute('CALL k9_chat_consent_revoke(%s,%s,@k9v)', (account, reason))
            c.execute('SELECT @k9v AS revision')
            return c.fetchone()['revision']
        return outcome(call, user, autocommit)

    @staticmethod
    def revisions(account):
        with base.tx('root') as c:
            c.execute("""SELECT revision,state,consent_version,business_purpose_confirmed,actor FROM owner_api_chat_consent
                         WHERE account_id=%s ORDER BY revision""", (account,))
            return [tuple(r.values()) for r in c.fetchall()]

    @staticmethod
    def card(account):
        """The console card's row of the account, read by the console role."""
        with base.tx('qaowner') as c:
            c.execute("""SELECT provider_key,access_method,revision,enabled,consent_version,wording_current
                         FROM owner_api_chat_consent_state WHERE account_id=%s""", (account,))
            return [tuple(r.values()) for r in c.fetchall()]

    @staticmethod
    def effective(account):
        return scalar('SELECT k9_chat_consent_revision(%s)', (account,))

    @staticmethod
    def publish(method, text):
        """A new open wording of the method, published as Z1a does (the open one closed in the same transaction).
        Answers (version, lang, sha) of the new one and a function that reopens the previous one."""
        version = 'k9-chat-qa-' + uuid.uuid4().hex[:8]
        with base.tx('root') as c:
            c.execute("""SELECT consent_version FROM api_chat_consent_wording WHERE access_method=%s
                         AND valid_to IS NULL""", (method,))
            previous = c.fetchone()['consent_version']
            c.execute("""UPDATE api_chat_consent_wording SET valid_to=UTC_TIMESTAMP(3) WHERE access_method=%s
                         AND valid_to IS NULL""", (method,))
            c.execute("""INSERT INTO api_chat_consent_wording VALUES(%s,%s,'sk',SHA2(%s,256),%s,
                         UTC_TIMESTAMP(3) - INTERVAL 1 SECOND,NULL)""", (method, version, text, text))

        def reopen():
            with base.tx('root') as c:
                c.execute("""UPDATE api_chat_consent_wording SET valid_to=UTC_TIMESTAMP(3) WHERE access_method=%s
                             AND valid_to IS NULL""", (method,))
                c.execute("""UPDATE api_chat_consent_wording SET valid_to=NULL WHERE access_method=%s
                             AND consent_version=%s""", (method, previous))
        return (version, 'sk', qa.sha(text)), reopen

    def test_a_grant_answers_once_a_revocation_ends_it_and_a_stale_retry_never_grants(self):
        account = self.store()
        self.assertEqual(self.card(account), [('deepseek', METHOD, 0, 0, None, None)])
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))
        # The retry of the same call (point 8.2 step 6) and the same choice again (step 8): no second revision.
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))
        self.assertEqual(self.write(account, 1, 1), (1, 'granted'))
        self.assertEqual(self.revisions(account), [(1, 'granted', qa.CHAT_WORDING, None, base.ACTOR)])
        self.assertEqual(self.effective(account), 1)
        self.assertEqual(self.card(account), [('deepseek', METHOD, 1, 1, qa.CHAT_WORDING, 1)])
        self.assertEqual(self.write(account, 0, 1), (2, 'revoked'))
        self.assertEqual(self.effective(account), 0)
        self.assertEqual(self.card(account), [('deepseek', METHOD, 2, 0, qa.CHAT_WORDING, None)])
        # The lost answer of the grant retried after the revocation never answers granted (Z3, Z12); CAS (step 7).
        self.assertEqual(self.write(account, 1, 0), STALE)
        self.assertEqual(self.write(account, 1, 1), STALE)
        self.assertEqual(self.write(account, 1, 3), STALE)
        self.assertEqual(self.write(account, 0, 1), (2, 'revoked'))
        self.assertEqual(self.write(account, 1, 2), (3, 'granted'))
        self.assertEqual([r[:2] for r in self.revisions(account)], [(1, 'granted'), (2, 'revoked'), (3, 'granted')])
        with base.tx('qaowner') as c:
            c.execute("""SELECT consent_version,consent_lang,consent_sha256,consent_text FROM owner_api_chat_wording_current
                         WHERE access_method=%s""", (METHOD,))
            self.assertEqual([tuple(r.values()) for r in c.fetchall()], [WORDING + (qa.CHAT_TEXT,)])

    def test_a_new_wording_needs_a_new_confirmation_and_a_revocation_never_fails_on_the_old_one(self):
        account = self.store()
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))
        new, reopen = self.publish(METHOD, 'K9 QA: the second chat consent wording.')
        try:
            self.assertEqual(self.card(account), [('deepseek', METHOD, 1, 0, qa.CHAT_WORDING, 0)])
            self.assertEqual(self.effective(account), 0)
            # The table of Z12: the lost grant of the old wording retried, the old wording again, the new one.
            self.assertEqual(self.write(account, 1, 0), 'k9_chat_consent_wording_stale')
            self.assertEqual(self.write(account, 1, 1), 'k9_chat_consent_wording_stale')
            self.assertEqual(self.write(account, 1, 1, wording=new), (2, 'granted'))
            self.assertEqual(self.card(account), [('deepseek', METHOD, 2, 1, new[0], 1)])
            self.assertEqual(self.write(account, 1, 1, wording=new), (2, 'granted'))
            self.assertEqual(self.write(account, 0, 2), (3, 'revoked'))
            self.assertEqual(self.revisions(account)[-1][:3], (3, 'revoked', qa.CHAT_WORDING))
        finally:
            reopen()

    def test_the_owner_the_place_the_account_and_the_form_decide(self):
        account = self.store()
        self.assertEqual(self.write(account, 1, 0, actor='unix:1001:someone-else'), 'k9_chat_consent_not_owner')
        self.assertEqual(self.write(account, 1, 0, generation=2), 'k9_chat_consent_account_changed')
        self.assertEqual(self.write(str(uuid.uuid4()), 1, 0), 'k9_chat_consent_account_changed')
        self.decision(0)
        try:
            self.assertEqual(self.card(account), [])
            self.assertEqual(self.write(account, 1, 0), 'k9_chat_consent_not_owner')
            self.assertEqual(self.write(account, 0, 0), 'k9_chat_consent_not_owner')
        finally:
            self.decision(1)
        bad = [dict(account=account.upper()), dict(wording=(qa.CHAT_WORDING, 'SK', WORDING[2])),
               dict(wording=(qa.CHAT_WORDING, 'sk\n', WORDING[2])), dict(wording=('K9', 'sk', WORDING[2])),
               dict(wording=(qa.CHAT_WORDING + '\n', 'sk', WORDING[2])),
               dict(wording=(qa.CHAT_WORDING, 'sk', WORDING[2].upper())), dict(actor='fixture'),
               dict(actor=base.ACTOR + '\n'), dict(actor='unix:1000:' + 'x' * 161), dict(enabled=2),
               dict(purpose=2), dict(expected=None)]
        for case in bad:
            with self.subTest(case=case):
                args = dict(account=account, enabled=1, expected=0)
                args.update(case)
                self.assertEqual(self.write(args.pop('account'), args.pop('enabled'), args.pop('expected'), **args),
                                 INVALID)
        self.assertEqual(self.write(account, 1, 0, autocommit=True), 'k9_chat_consent_transaction_required')
        # Only owner_api_chat_set of unit 0099 calls the write; neither the console nor the broker may.
        for user in ('qaowner', 'qak9'):
            with self.subTest(user=user):
                self.assertIn('denied', self.write(account, 1, 0, user=user))
        self.assertEqual(self.revisions(account), [])
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))

    def test_a_snapshot_of_the_caller_from_before_a_change_of_the_place_never_grants(self):
        """Freshness: the caller read the place before; a change committed since is seen by the write."""
        account = self.store()
        agent = scalar('SELECT agent_id FROM k9_api_slot WHERE account_id=%s', (account,))
        provider = scalar("SELECT id FROM provider WHERE provider_key='deepseek'")
        changes = [  # (what, change, undo)
            ('the owner rejects the risk terms', lambda: self.decision(0), lambda: self.decision(1)),
            ('the agent becomes a manager identity (a NOT EXISTS of the place view)',
             lambda: self.run_sql('INSERT INTO owner_manager_identity(provider_id,agent_id) VALUES(%s,%s)',
                                  (provider, agent)),
             lambda: self.run_sql('DELETE FROM owner_manager_identity WHERE agent_id=%s', (agent,))),
            ('the agent is no longer active', lambda: self.run_sql('UPDATE agent SET is_active=0 WHERE id=%s', (agent,)),
             lambda: self.run_sql('UPDATE agent SET is_active=1 WHERE id=%s', (agent,)))]
        for what, change, undo in changes:
            with self.subTest(what=what):
                try:
                    with base.tx('root') as c:
                        c.execute('SELECT COUNT(*) AS n FROM k9_api_slot_current WHERE account_id=%s', (account,))
                        self.assertEqual(c.fetchone()['n'], 1)
                        change()
                        c.execute('SELECT COUNT(*) AS n FROM k9_api_slot_current WHERE account_id=%s', (account,))
                        self.assertEqual(c.fetchone()['n'], 1, 'the snapshot of the caller still shows the place')
                        try:
                            answer = self.call_write(c, account, 1, 0)
                        except base.pymysql.MySQLError as exc:
                            answer = exc.args[1]
                    self.assertEqual(answer, 'k9_chat_consent_not_owner')
                finally:
                    undo()
        self.assertEqual(self.revisions(account), [])
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))

    @staticmethod
    def run_sql(statement, args=()):
        with base.tx('root') as c:
            c.execute(statement, args)

    def test_the_write_holds_what_it_decided_until_its_commit(self):
        account = self.store()
        app = scalar('SELECT app_id FROM k9_api_slot WHERE account_id=%s', (account,))
        with base.tx('root') as c:
            self.assertEqual(self.call_write(c, account, 1, 0), (1, 'granted'))
            for what, statement, args in (
                    ('a new risk decision', """INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
                      SELECT instance_id,owner_id,SHA2('fixture terms',256),0 FROM risk_owner_install""", ()),
                    ('the wording closed', """UPDATE api_chat_consent_wording SET valid_to=UTC_TIMESTAMP(3)
                      WHERE access_method=%s AND valid_to IS NULL""", (METHOD,)),
                    ('the app of the place switched off', 'UPDATE app_client SET is_active=0 WHERE id=%s', (app,)),
                    ('a revocation by the system', 'CALL k9_chat_consent_revoke(%s,%s,@k9v)', (account, 'release'))):
                with self.subTest(what=what):
                    self.assertEqual(blocked(statement, args), 'locked')
        self.assertEqual(self.card(account), [('deepseek', METHOD, 1, 1, qa.CHAT_WORDING, 1)])

    def test_the_system_revocation_writes_once_and_always_passes(self):
        account = self.store()
        self.assertEqual(self.revoke(account, 'remove'), 0)
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))
        self.assertEqual(self.revoke(account, 'release', user='qak9'), 2)
        self.assertEqual(self.revoke(account, 'release'), 2)
        self.assertEqual(self.revisions(account)[-1], (2, 'revoked', qa.CHAT_WORDING, None, 'nexus-k9:release'))
        self.assertEqual(self.effective(account), 0)
        self.assertEqual(self.revoke(account, 'other'), INVALID)
        self.assertEqual(self.revoke(account, 'Remove'), INVALID)
        self.assertEqual(self.revoke(account.upper(), 'remove'), INVALID)
        self.assertEqual(self.revoke(account, 'remove', autocommit=True), 'k9_chat_consent_transaction_required')
        self.assertIn('denied', self.revoke(account, 'remove', user='qaowner'))
        # The owner's next grant follows the system's revision.
        self.assertEqual(self.write(account, 1, 2), (3, 'granted'))

    def test_the_broker_removal_revokes_the_consent_of_the_account(self):
        account = self.store()
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))
        removed = self.b.remove(dict(action='remove', account_id=account, expected_generation=1,
                                     request_id=base.uid(), confirm=True))
        self.assertEqual(removed['state'], 'removed')
        self.assertEqual(self.revisions(account)[-1], (2, 'revoked', qa.CHAT_WORDING, None, 'nexus-k9:remove'))
        self.assertEqual(self.card(account), [])
        self.assertEqual(self.write(account, 1, 2), 'k9_chat_consent_account_changed')

    def test_the_purpose_is_kept_only_for_a_method_that_needs_it(self):
        self.assertEqual([scalar('SELECT k9_chat_consent_purpose_needed(%s)', (m,))
                          for m in ('groq_vault_api', METHOD, 'xai_vault_api', 'GROQ_VAULT_API', None)],
                         [1, 0, 0, 0, 0])
        account = self.store()
        self.assertEqual(self.write(account, 1, 0, purpose=1), (1, 'granted'))
        self.assertEqual(self.revisions(account)[-1][3], None)
        self.assertEqual(self.write(account, 1, 0, purpose=0), (1, 'granted'))
        # As if the method needed the purpose: the shipped function names groq_vault_api only, so the test replaces it
        # for this method and restores the shipped one.
        with base.tx('root') as c:
            c.execute('SHOW CREATE FUNCTION k9_chat_consent_purpose_needed')
            shipped = c.fetchone()['Create Function']
            c.execute("""CREATE OR REPLACE FUNCTION k9_chat_consent_purpose_needed(p_method VARCHAR(64) CHARACTER SET ascii
                         COLLATE ascii_bin) RETURNS TINYINT(1) DETERMINISTIC NO SQL SQL SECURITY DEFINER
                         RETURN p_method IS NOT NULL AND BINARY p_method=BINARY %s""", (METHOD,))
        try:
            other = self.store()
            self.assertEqual(self.write(other, 1, 0), 'k9_chat_consent_purpose_required')
            self.assertEqual(self.write(other, 1, 0, purpose=0), 'k9_chat_consent_purpose_required')
            self.assertEqual(self.write(other, 1, 0, purpose=1), (1, 'granted'))
            self.assertEqual(self.revisions(other)[-1][3], 1)
            self.assertEqual(self.write(other, 1, 0), 'k9_chat_consent_purpose_required')
            self.assertEqual(self.write(other, 0, 1, purpose=1), (2, 'revoked'))
            self.assertEqual(self.revisions(other)[-1][3], None)
            # The first account's grant was written without a purpose: its retry is no longer this call.
            self.assertEqual(self.write(account, 1, 0, purpose=1), STALE)
        finally:
            with base.tx('root') as c:
                c.execute('DROP FUNCTION k9_chat_consent_purpose_needed')
                c.execute(shipped)
        self.assertEqual(scalar('SELECT k9_chat_consent_purpose_needed(%s)', (METHOD,)), 0)

    def test_an_xai_place_has_its_chat_consent_too(self):
        account = self.store('grok', 'xai_vault_api', identity_confirm=self.confirm)
        self.assertEqual(self.write(account, 1, 0), (1, 'granted'))
        self.assertEqual(self.effective(account), 1)
        self.assertEqual(self.card(account), [('grok', 'xai_vault_api', 1, 1, qa.CHAT_WORDING, 1)])
        self.assertEqual(self.write(account, 0, 1), (2, 'revoked'))
        self.assertEqual(self.card(account), [('grok', 'xai_vault_api', 2, 0, qa.CHAT_WORDING, None)])


if __name__ == '__main__':
    unittest.main()
