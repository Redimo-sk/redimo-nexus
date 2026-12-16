# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001358 (interface 2001367 V2 points 1-2, 3.5): the broker on the dedicated K9 place of unit 0095 and the
readiness report of unit 0096, against a throwaway MariaDB with the registered schema (P4).

Runs only as root in a disposable container without network, with NEXUS_K9_SLOT_QA=1 (the K9 workshop). It
reuses the database and the owner fixture of test_k9_readiness_report_db. Workers are simulated: a worker redeems
its ticket and answers QA; no provider, no real key, no vault."""
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_readiness_report_db as base  # noqa: E402
import k9_integration_qa as qa  # noqa: E402

GROK, DEEPSEEK = 1001, 1002
# SHA-256 of the reviewed final xAI identity sentence k9-xai-identita-2 (13. 12. 2026): a new wording is a new version
# with a new review, never an edit of this one.
IDENTITY_2_SHA256 = '381846419f51bc2d6ac6950d44389c6040248ce2883300db021fef446cd39fb2'


def setUpModule():
    if os.environ.get('NEXUS_K9_SLOT_QA') != '1':
        raise unittest.SkipTest('set NEXUS_K9_SLOT_QA=1 in a disposable container without network')
    os.environ['NEXUS_K9_READINESS_QA'] = '1'
    base.setUpModule()
    # The chat consent of Z1b of Codex as K9 assumes it (contract 2001341 point 8, O1), until its unit brings it.
    with base.tx('root') as c:
        for statement in qa.chat_standin().split('; '):
            c.execute(statement)
        # The xAI method of the identity test has its open wording too.
        c.execute("""INSERT IGNORE INTO api_chat_consent_wording SELECT 'xai_vault_api',%s,'sk',SHA2(%s,256),%s,
                     UTC_TIMESTAMP(3) - INTERVAL 1 DAY,NULL""", (qa.CHAT_WORDING, qa.CHAT_TEXT, qa.CHAT_TEXT))


def tearDownModule():
    base.tearDownModule()


class Vault:
    """The vault as the broker sees it: versions only; the key itself is never kept (a digest stands for it)."""
    cluster_id = base.CLUSTER

    def __init__(self):
        self.items = {}

    def ready(self):
        pass

    def state(self):
        return 'ready'

    def issue(self, method, account):
        return 'qa-only'

    def versions(self, ref):
        n = len(self.items.get(ref, ()))
        return n, ({str(n): {'destroyed': False}} if n else {})

    def write(self, ref, key, version):
        assert len(self.items.get(ref, ())) == version
        self.items.setdefault(ref, []).append(hashlib.sha256(key.encode()).hexdigest())
        return version + 1

    def prune(self, ref, version):
        pass

    def remove(self, ref):
        self.items.pop(ref, None)


def scalar(query, args=()):
    with base.tx('root') as c:
        c.execute(query, args)
        row = c.fetchone()
    return None if row is None else list(row.values())[0]


class BrokerSlot(unittest.TestCase):
    # These suites test the xAI place itself, so the xAI switch is on; test_k9_broker_xai_issue_db runs it off.
    XAI_ISSUE = True

    def setUp(self):
        wire = base.broker.wire
        self.wire = wire
        run = Path(tempfile.mkdtemp(prefix='k9-slot-run-'))
        self.addCleanup(shutil.rmtree, run, True)
        self.b = b = base.broker.Broker(base.broker.Database(str(base.DB.sock), user='qak9'), Vault(), run=run,
                                        xai_issue=self.XAI_ISSUE)
        b.worker_uids = {'nxv-grok': GROK, 'nxv-deepseek': DEEPSEEK}
        b.workers = {GROK: 'nxv-grok', DEEPSEEK: 'nxv-deepseek'}
        self.trace = []
        self.revoke_during_work = False
        self.at_lease = None
        self.flip = None
        self.change_model = None
        self.models = []

        def offline_rpc(path, data, **options):
            if path.name == 'lease-files.sock':
                return {'written': True} if data['action'] == 'put' else {'deleted': True}
            if data['action'] == 'stop':
                return {'stopped': True}
            worker = options['expect_uid']
            if (data['action'] == 'work' and self.change_model
                    and self.change_model[:2] == ('lease', data['account_id'])):
                self.apply_model(data['account_id'], self.change_model[2])
            if data['action'] == 'work' and self.at_lease:
                self.at_lease(data['account_id'])
            try:
                lease = b.reader(worker, dict(action='lease', ticket=data['ticket']))
            except wire.Refused as exc:
                # As k9_runtime: a refused lease ends the call with its code; no key, no provider.
                self.trace.append(('refused', data['account_id'], exc.code))
                return {'error': exc.code}
            assert lease['ref'].endswith(':' + data['account_id'])
            assert b.reader(worker, dict(action='consume', ticket=data['ticket'])) == {'released': True}
            self.trace.append((data['action'], data['account_id'], data.get('connection_id')))
            self.models.append(data.get('model'))
            if (data['action'] == 'work' and self.change_model
                    and self.change_model[:2] == ('answer', data['account_id'])):
                self.apply_model(data['account_id'], self.change_model[2])
            if data['action'] == 'probe' and self.flip == data['account_id']:
                # The owner changes the model A -> B -> A while the probe runs (as model_apply writes it: the model and
                # its revision, never the generation or the state).
                with base.tx('root') as c:
                    for model in ('qa-model-b', None):
                        c.execute('UPDATE k9_account SET model=%s,model_revision=model_revision+1 WHERE account_id=%s',
                                  (model, data['account_id']))
            if data['action'] == 'work' and self.revoke_during_work:
                # The owner's revocation lands after the worker answered and before the broker returns (2001341).
                with base.tx('root') as c:
                    c.execute("""UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3)
                                 WHERE connection_id=%s""", (data['connection_id'],))
            return {'text': 'QA'}
        patcher = patch.object(wire, 'rpc', offline_rpc)
        patcher.start()
        self.addCleanup(patcher.stop)
        shown = base.broker.consent_text()
        self.consent = dict(api_consent=True, consent_version=shown['version'], consent_lang=shown['lang'],
                            consent_sha256=shown['sha256'], actor=base.ACTOR)
        identity = b.identity_text({'action': 'identity_text'})
        assert hashlib.sha256(identity['text'].encode()).hexdigest() == identity['sha256']
        self.confirm = dict(version=identity['version'], lang=identity['lang'], sha256=identity['sha256'])

    @staticmethod
    def apply_model(account, model):
        """The owner's model change as model_apply writes it: the model and its revision, never the generation."""
        with base.tx('root') as c:
            c.execute('UPDATE k9_account SET model=%s,model_revision=model_revision+1 WHERE account_id=%s',
                      (model, account))

    def refused(self, call, data, code):
        try:
            answer = call(data)
        except self.wire.Refused as exc:
            self.assertEqual(exc.code, code)
            return
        self.fail('%s answered %r instead of %s' % (data['action'], answer, code))

    def store(self, provider='deepseek', method='deepseek_vault_api', **extra):
        answer = self.b.store(dict(action='store', provider=provider, access_method=method, label='QA',
                                   credential='qa-only-' + uuid.uuid4().hex, request_id=base.uid(),
                                   **self.consent, **extra))
        self.assertEqual(answer['state'], 'key_saved')
        return answer['account_id']

    @staticmethod
    def binding(account):
        with base.tx('root') as c:
            c.execute("""SELECT connection_id,account_generation,state FROM k9_connection WHERE account_id=%s
                         ORDER BY bound_at""", (account,))
            return list(c.fetchall())

    @staticmethod
    def granted(account):
        return scalar('SELECT access_granted_at IS NOT NULL FROM k9_account WHERE account_id=%s', (account,))

    @staticmethod
    def chat(cid, generation):
        """The claimed chat selection of one work call (contract 2001341 point 5a), made as the QA stand-in for
        k9_chat_select and k9_chat_claim (as k9_integration_qa.chat): the account's granted chat consent with the open
        wording (once), an owner message and a selection in state calling. A connection without a current API place
        gets an unknown selection; the broker refuses such a call before the gate."""
        selection = str(uuid.uuid4())
        # The current API place of the connection: k9_api_slot_current, or for xAI k9_xai_slot_current with the owner
        # of its agent; the seat is the connection's.
        place = """(SELECT account_id,instance_uuid,owner_id,provider_key,access_method,agent_id,connection_id,
                    account_generation FROM k9_api_slot_current UNION ALL
                    SELECT x.account_id,x.instance_uuid,a.owner_person_id,x.provider_key,x.access_method,x.agent_id,
                    x.connection_id,x.account_generation FROM k9_xai_slot_current x JOIN agent a ON a.id=x.agent_id)"""
        with base.tx('root') as c:
            c.execute("""INSERT IGNORE INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,provider_key,
                         access_method,revision,state,consent_version,consent_lang,consent_sha256,actor)
                         SELECT s.instance_uuid,s.owner_id,s.account_id,s.provider_key,s.access_method,1,'granted',
                         w.consent_version,w.consent_lang,w.consent_sha256,'k9-qa' FROM """ + place + """ s
                         JOIN api_chat_consent_wording w ON w.access_method=s.access_method AND w.valid_to IS NULL
                         WHERE s.connection_id=%s""", (cid,))
            # A trigger of owner_message updates owner_thread: read the thread first (no INSERT ... SELECT, 1442).
            c.execute("SELECT id FROM owner_thread WHERE thread_key='first'")
            c.execute('INSERT INTO owner_message(thread_id,request_id,body) VALUES (%s,%s,%s)',
                      (c.fetchone()['id'], selection, 'K9 QA chat'))
            c.execute("""INSERT INTO k9_chat_target(id,message_id,provider_id,agent_id,seat_id,connection_id,
                         connection_generation,account_id,account_generation,method,model,model_revision,consent_version,
                         consent_revision,state,claimed_at) SELECT %s,%s,st.provider_id,s.agent_id,st.id,
                         s.connection_id,%s,s.account_id,s.account_generation,s.access_method,'',
                         (SELECT k.model_revision FROM k9_account k WHERE k.account_id=s.account_id),c.consent_version,
                         c.revision,'calling',UTC_TIMESTAMP(3) FROM """ + place + """ s JOIN readiness_connection rc
                         ON rc.connection_id=s.connection_id JOIN seat st ON st.id=rc.seat_id
                         JOIN owner_api_chat_consent c ON c.account_id=s.account_id
                         AND c.revision=k9_chat_consent_revision(s.account_id) WHERE s.connection_id=%s""",
                      (selection, c.lastrowid, generation, cid))
            c.execute('SELECT consent_revision FROM k9_chat_target WHERE id=%s', (selection,))
            row = c.fetchone()
        return dict(selection_id=selection, consent_revision=row['consent_revision'] if row else 1)

    def work(self, data, chat=None):
        """One work call of the broker with its chat selection (a fresh one unless given)."""
        return self.b.work(dict(data, **(chat or self.chat(data['connection_id'], data['generation']))))

    @staticmethod
    def consent_row(account, state):
        """The owner's next chat consent revision of the account in this state, with the wording of the last one."""
        with base.tx('root') as c:
            c.execute("""INSERT INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,provider_key,
                         access_method,revision,state,consent_version,consent_lang,consent_sha256,actor)
                         SELECT instance_uuid,owner_id,account_id,provider_key,access_method,revision+1,%s,
                         consent_version,consent_lang,consent_sha256,'k9-qa' FROM owner_api_chat_consent
                         WHERE account_id=%s ORDER BY revision DESC LIMIT 1""", (state, account))

    @staticmethod
    def seat_rule(cid, rule):
        """Sets the allowed rule of the connection's seat (None: the owner's rule no longer allows the API worker). The
        readiness report of the broker may hold the seat meanwhile; a deadlock victim is retried."""
        seat = scalar('SELECT seat_id FROM readiness_connection WHERE connection_id=%s', (cid,))
        for attempt in range(20):
            try:
                with base.tx('root') as c:
                    c.execute('UPDATE seat SET allowed_rule_id=%s WHERE id=%s', (rule, seat))
                return
            except base.pymysql.err.OperationalError as exc:
                if exc.args[0] != 1213 or attempt == 19:
                    raise
                time.sleep(0.05)

    def connect(self, account, generation=1, rid=None, **extra):
        return self.b.connect(dict(action='connect', account_id=account, expected_generation=generation,
                                   request_id=rid or base.uid(), actor=base.ACTOR, **extra))

    def verified(self, account, generation=1):
        self.assertEqual(self.b.verify(dict(action='verify', account_id=account, expected_generation=generation,
                                            request_id=base.uid(), expected_model=''))['state'], 'verifying')
        end = time.monotonic() + 30
        while time.monotonic() < end:
            state = self.b.status(dict(action='status', account_id=account))
            if state['state'] != 'verifying':
                return state
            time.sleep(0.025)
        self.fail('the probe did not end')

    def decision(self, accepted):
        with base.tx('root') as c:
            c.execute("""INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
                         SELECT instance_id,owner_id,SHA2('fixture terms',256),%s FROM risk_owner_install""",
                      (accepted,))

    def test_store_binds_rotation_binds_its_generation_removal_releases(self):
        account = self.store()
        rows = self.binding(account)
        self.assertEqual([(r['account_generation'], r['state']) for r in rows], [(1, 'active')])
        self.assertEqual(self.granted(account), 1)
        self.assertEqual(scalar('SELECT COUNT(*) FROM k9_api_slot_current WHERE account_id=%s', (account,)), 1)
        rotated = self.b.rotate(dict(action='rotate', account_id=account, expected_generation=1,
                                     request_id=base.uid(), credential='qa-only-' + uuid.uuid4().hex,
                                     **self.consent))
        self.assertEqual((rotated['generation'], rotated['state']), (2, 'key_saved'))
        rows = self.binding(account)
        self.assertEqual([(r['account_generation'], r['state']) for r in rows], [(1, 'superseded'), (2, 'active')])
        self.assertNotEqual(rows[0]['connection_id'], rows[1]['connection_id'])
        self.assertEqual(self.granted(account), 1)
        removed = self.b.remove(dict(action='remove', account_id=account, expected_generation=2,
                                     request_id=base.uid(), confirm=True))
        self.assertEqual(removed['state'], 'removed')
        self.assertEqual([r['state'] for r in self.binding(account)], ['superseded', 'removed'])
        self.assertEqual(scalar('SELECT COUNT(*) FROM k9_api_slot_current WHERE account_id=%s', (account,)), 0)

    def test_refused_binding_keeps_the_key_and_connect_binds_it_later(self):
        self.decision(0)
        try:
            account = self.store()
            self.assertEqual(self.binding(account), [])
            self.assertEqual(self.granted(account), 0)
            rid = base.uid()
            self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=account,
                         expected_generation=1, request_id=rid, actor=base.ACTOR), 'consent_required')
            self.assertEqual(scalar('SELECT COUNT(*) FROM k9_request WHERE request_id=%s', (rid,)), 0)
        finally:
            self.decision(1)
        self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=account, expected_generation=2,
                     request_id=base.uid(), actor=base.ACTOR), 'conflict')
        self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=account, expected_generation=1,
                     request_id=base.uid(), actor=base.ACTOR, identity_confirm=self.confirm), 'invalid_request')
        rid = base.uid()
        answer = self.connect(account, rid=rid)
        self.assertEqual(answer, {'account_id': account, 'generation': 1, 'state': 'key_saved', 'bound': True})
        self.assertEqual(self.connect(account, rid=rid), answer)
        self.assertEqual([(r['account_generation'], r['state']) for r in self.binding(account)], [(1, 'active')])
        self.assertEqual(self.granted(account), 1)
        self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=account, expected_generation=1,
                     request_id=base.uid(), actor=base.ACTOR), 'conflict')

    def test_xai_needs_the_identity_confirmation_verify_never_binds(self):
        before = scalar('SELECT COUNT(*) FROM k9_account')
        rid = base.uid()
        self.assertEqual((self.confirm['version'], self.confirm['lang'], self.confirm['sha256']),
                         ('k9-xai-identita-2', 'sk', IDENTITY_2_SHA256))
        # A confirmation of the earlier sentence (version 1) is stale and records nothing.
        lang, first = base.broker.IDENTITY_TEXTS['k9-xai-identita-1']
        stale = dict(version='k9-xai-identita-1', lang=lang, sha256=hashlib.sha256(first.encode()).hexdigest())
        self.refused(lambda d: self.b.store(d), dict(action='store', provider='grok', access_method='xai_vault_api',
                     label='QA', credential='qa-only-x', request_id=rid, **self.consent,
                     identity_confirm=stale), 'identity_confirm_stale')
        self.refused(lambda d: self.b.store(d), dict(action='store', provider='grok', access_method='xai_vault_api',
                     label='QA', credential='qa-only-x', request_id=rid, **self.consent,
                     identity_confirm=dict(self.confirm, sha256='0' * 64)), 'identity_confirm_stale')
        self.refused(lambda d: self.b.store(d), dict(action='store', provider='deepseek',
                     access_method='deepseek_vault_api', label='QA', credential='qa-only-y', request_id=base.uid(),
                     **self.consent, identity_confirm=self.confirm), 'invalid_request')
        self.assertEqual((scalar('SELECT COUNT(*) FROM k9_account'),
                          scalar('SELECT COUNT(*) FROM k9_request WHERE request_id=%s', (rid,))), (before, 0))
        unbound = self.store('grok', 'xai_vault_api')
        self.assertEqual(self.binding(unbound), [])
        vrid = base.uid()
        self.refused(lambda d: self.b.verify(d), dict(action='verify', account_id=unbound, expected_generation=1,
                     request_id=vrid, expected_model=''), 'not_connected')
        self.assertEqual(scalar('SELECT COUNT(*) FROM k9_request WHERE request_id=%s', (vrid,)), 0)
        self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=unbound, expected_generation=1,
                     request_id=base.uid(), actor=base.ACTOR), 'identity_confirm_required')
        crid = base.uid()
        self.assertTrue(self.connect(unbound, rid=crid, identity_confirm=self.confirm)['bound'])
        self.assertEqual(scalar('SELECT consent_request_id<>approval_request_id FROM k9_identity_approval '
                                'WHERE approval_request_id=%s', (crid,)), 1)
        account = self.store('grok', 'xai_vault_api', identity_confirm=self.confirm)
        cid = self.binding(account)[0]['connection_id']
        self.assertEqual(scalar('SELECT COUNT(*) FROM k9_identity_approval WHERE account_id=%s', (account,)), 1)
        state = self.verified(account)
        self.assertEqual((state['state'], state['connection_id']), ('ready', cid))
        self.assertEqual(self.trace[-1], ('probe', account, None))
        # The probe thread reports right after it records ready (V2 point 3.5).
        end = time.monotonic() + 10
        while time.monotonic() < end and not scalar('SELECT COUNT(*) FROM readiness_report WHERE connection_id=%s',
                                                    (cid,)):
            time.sleep(0.025)
        with base.tx('root') as c:
            c.execute('SELECT authenticated,availability,evidence FROM readiness_report WHERE connection_id=%s',
                      (cid,))
            self.assertEqual(c.fetchone(), {'authenticated': 1, 'availability': 'ready', 'evidence': 'official_api'})
        generation = scalar('SELECT generation FROM readiness_connection WHERE connection_id=%s', (cid,))
        work = dict(action='work', connection_id=cid, generation=generation, model='', prompt='QA')
        self.refused(self.work, work, 'api_not_allowed')
        self.assertEqual(self.trace[-1], ('probe', account, None))
        with base.tx('root') as c:
            c.execute("""SELECT s.id,s.provider_id,s.product FROM seat s JOIN readiness_connection rc
                         ON rc.seat_id=s.id WHERE rc.connection_id=%s""", (cid,))
            seat = c.fetchone()
            c.execute("""INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,
                         source_checked_at,source,created_by) VALUES (%s,%s,'api_worker','allowed',
                         'https://example.invalid',UTC_TIMESTAMP(),'qa','qa')""", (seat['provider_id'], seat['product']))
            c.execute('UPDATE seat SET allowed_rule_id=%s WHERE id=%s', (c.lastrowid, seat['id']))
        before = scalar('SELECT last_reply_at FROM readiness_report WHERE connection_id=%s', (cid,))
        time.sleep(0.01)
        self.assertEqual(self.work(work), {'text': 'QA'})
        self.assertEqual(self.trace[-1], ('work', account, cid))
        self.assertGreater(scalar('SELECT last_reply_at FROM readiness_report WHERE connection_id=%s', (cid,)), before)
        # Contract K3 v4 point 7 (M-4): the model is fixed at admission. A change written while the call runs, before
        # the worker leases the key or after it answered, leaves the running call and its answer alone, and the next
        # call gets the new model. 2001341 withholds an answer for a changed grant only (account, key, method).
        for point, model in (('lease', 'qa-model-b'), ('answer', 'qa-model-c')):
            self.change_model = (point, account, model)
            try:
                self.assertEqual(self.work(work), {'text': 'QA'}, point)
            finally:
                self.change_model = None
            self.assertNotEqual(self.models[-1], model, point)
            self.assertEqual(self.work(work), {'text': 'QA'}, point)
            self.assertEqual(self.models[-1], model, point)
        last = scalar('SELECT last_reply_at FROM readiness_report WHERE connection_id=%s', (cid,))
        self.revoke_during_work = True
        # The provider answered before the revocation took effect: the text is withheld and the call ends unavailable
        # (unknown for the chat, contract 2001341), never as a refusal that says the provider was not called.
        self.assertEqual(self.work(work), {'error': 'unavailable'})
        self.assertEqual(self.trace[-1], ('work', account, cid))
        self.assertEqual(scalar('SELECT last_reply_at FROM readiness_report WHERE connection_id=%s', (cid,)), last)

    def test_model_revision_shows_a_change_a_b_a_during_verify(self):
        account = self.store()
        revision = self.b.status(dict(action='status', account_id=account))['revision']
        self.assertEqual(revision, scalar('SELECT model_revision FROM k9_account WHERE account_id=%s', (account,)))
        listed = [a for a in self.b.list({'action': 'list'})['accounts'] if a['account_id'] == account]
        self.assertEqual(listed[0]['revision'], revision)
        calls, rid = len(self.trace), base.uid()
        try:
            self.b.verify(dict(action='verify', account_id=account, expected_generation=1, request_id=rid,
                               expected_model='', expected_revision=revision + 1))
            self.fail('a stale revision was admitted')
        except self.wire.Refused as exc:
            self.assertEqual((exc.code, exc.extra['revision'], exc.extra['record']['account_id']),
                             ('stale_revision', revision, account))
        self.assertEqual(scalar('SELECT COUNT(*) FROM k9_request WHERE request_id=%s', (rid,)), 0)
        self.assertEqual(scalar('SELECT state FROM k9_account WHERE account_id=%s', (account,)), 'key_saved')
        self.assertEqual(len(self.trace), calls)
        self.refused(lambda d: self.b.verify(d), dict(action='verify', account_id=account, expected_generation=1,
                     request_id=base.uid(), expected_model='', expected_revision=0), 'invalid_request')
        self.flip, rid = account, base.uid()
        self.assertEqual(self.b.verify(dict(action='verify', account_id=account, expected_generation=1,
                                            request_id=rid, expected_model='', expected_revision=revision))['state'],
                         'verifying')
        end = time.monotonic() + 30
        while self.b.status(dict(action='status', account_id=account))['state'] == 'verifying':
            self.assertLess(time.monotonic(), end, 'the probe did not end')
            time.sleep(0.025)
        state = self.b.status(dict(action='status', account_id=account))
        receipt = self.b.result(dict(action='result', request_id=rid))
        # Generation, state and model are as before; only the revision tells that the model changed meanwhile.
        self.assertEqual((receipt['state'], receipt['model'], receipt['revision']), ('ready', None, revision))
        self.assertEqual((state['state'], state['generation'], state['effective_model']['id'], state['revision']),
                         ('ready', 1, None, revision + 2))
        self.assertEqual(base.broker.running_model('{"model":null,"model_origin":"adapter","revision":7}'),
                         {'model': None, 'model_origin': 'adapter', 'revision': 7})
        self.assertEqual(base.broker.running_model('{"model":"m","model_origin":"pinned"}'),
                         {'model': 'm', 'model_origin': 'pinned'})

    def test_a_key_serves_its_own_owner_on_this_installation_only(self):
        """Condition P2 of the legal review of unit 0098: the key belongs to one owner and serves only that owner's
        own installation. The key stays in this installation's vault (no action returns it). Its place (unit 0095)
        names the installation and the owner; a place that names another installation, as in a database copied into
        another Nexus, or another person is never admitted to work: no ticket, no lease, no worker call."""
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
            c.execute('UPDATE seat SET allowed_rule_id=%s WHERE id=%s', (c.lastrowid, seat['id']))
            c.execute("""INSERT INTO person(person_key,display_name,kind,source,created_by)
                         VALUES (%s,'QA family','family','qa','qa')""", ('qa-family-' + uuid.uuid4().hex[:12],))
            other = c.lastrowid
            c.execute('SELECT instance_uuid,owner_id FROM k9_api_slot WHERE account_id=%s', (account,))
            place = c.fetchone()
        work = dict(action='work', connection_id=cid, generation=generation, model='', prompt='QA')
        self.assertEqual(scalar('SELECT COUNT(*) FROM owner_k9_api_slots WHERE account_id=%s', (account,)), 1)
        self.assertEqual(self.work(work), {'text': 'QA'})
        self.assertEqual(self.trace[-1], ('work', account, cid))
        for column, foreign in (('instance_uuid', str(uuid.uuid4())), ('owner_id', other)):
            calls = len(self.trace)
            with base.tx('root') as c:
                c.execute('UPDATE k9_api_slot SET %s=%%s WHERE account_id=%%s' % column, (foreign, account))
            self.assertEqual(scalar('SELECT COUNT(*) FROM owner_k9_api_slots WHERE account_id=%s', (account,)), 0,
                             column)
            self.refused(self.work, dict(work), 'conflict')
            self.assertEqual(len(self.trace), calls, column)
            with base.tx('root') as c:
                c.execute('UPDATE k9_api_slot SET %s=%%s WHERE account_id=%%s' % column, (place[column], account))
            self.assertEqual(self.work(work), {'text': 'QA'}, column)
            self.assertEqual((len(self.trace), self.trace[-1]), (calls + 1, ('work', account, cid)), column)

    def test_the_chat_gate_admits_a_claimed_selection_once(self):
        """Contract 2001341 point 5a on the database of unit 0097: a work call needs the claimed chat selection of
        exactly this connection and generation with the owner's current chat consent revision and open wording, while
        the owner's rule allows the API worker, once. A refusal at the admission is api_not_allowed without a ticket or a
        worker call; a revocation of the consent or of the rule after the admission refuses the lease, so the worker
        never reads the key."""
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
        chat = self.chat(cid, generation)
        self.assertEqual(chat['consent_revision'], 1)
        self.assertEqual(self.work(work, chat), {'text': 'QA'})
        self.assertEqual(scalar('SELECT work_admitted_at IS NOT NULL FROM k9_chat_target WHERE id=%s',
                                (chat['selection_id'],)), 1)
        calls = len(self.trace)
        self.refused(lambda d: self.work(d, chat), work, 'api_not_allowed')        # the same selection again
        stale = self.chat(cid, generation)
        self.consent_row(account, 'revoked')
        self.refused(lambda d: self.work(d, stale), work, 'api_not_allowed')       # revoked before the call
        self.consent_row(account, 'granted')
        self.refused(lambda d: self.work(d, stale), work, 'api_not_allowed')       # a new grant does not revive it
        closed = self.chat(cid, generation)
        with base.tx('root') as c:
            c.execute('UPDATE api_chat_consent_wording SET valid_to=UTC_TIMESTAMP(3) WHERE consent_version=%s',
                      (qa.CHAT_WORDING,))
        self.refused(lambda d: self.work(d, closed), work, 'api_not_allowed')      # the wording was closed
        with base.tx('root') as c:
            c.execute('UPDATE api_chat_consent_wording SET valid_to=NULL WHERE consent_version=%s', (qa.CHAT_WORDING,))
        self.assertEqual(len(self.trace), calls)
        for name, change, undo in (('consent', lambda a: self.consent_row(a, 'revoked'),
                                    lambda: self.consent_row(account, 'granted')),
                                   ('rule', lambda a: self.seat_rule(cid, None), lambda: self.seat_rule(cid, rule))):
            self.at_lease = change
            try:
                self.assertEqual(self.work(work), {'error': 'api_not_allowed'}, name)
            finally:
                self.at_lease = None
            self.assertEqual(self.trace[-1], ('refused', account, 'api_not_allowed'), name)
            undo()
            self.assertEqual(self.work(work), {'text': 'QA'}, name)
            self.assertEqual(self.trace[-1], ('work', account, cid), name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
