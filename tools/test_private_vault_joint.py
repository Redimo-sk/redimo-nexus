# SPDX-License-Identifier: AGPL-3.0-only
"""
Synthetic integration via AgentDispatch, owner_limit_cards and the v3 producers.
Run from the checkout with python3 -IB tools/test_private_vault_joint.py -v.
No external processes, sockets, real identities or secrets.
"""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'foundation'))

class InactiveOwner(Exception):
    pass

# Interpose only the boundaries. Exercise real private selection, producer
# validation, agent grouping and readback using the installed v3 schema.
stubs = dict(
    maria_owner=NS(InactiveOwner=InactiveOwner, require_active_owner=lambda cur: cur.thread),
    grok_limits=NS(studio_services=None),
    terminal_access=NS(claude_roster=lambda uid: {}, claude_quota_status=lambda uid, slots: []),
    k9_client=NS(deepseek_balance=None),
    k9_console=NS(handle=None),
    risk_consent=NS(), qwen_native=NS(), agent_readiness=NS(), manager_bootstrap=NS(),
    owner_setup=NS(SetupConflict=RuntimeError), provider_observations=NS(collect=None),
    l0_catalog=NS(unavailable_manager_api=None, selected_local_connections=None))
with patch.dict(sys.modules, stubs):
    for name in ('agent_dispatch', 'owner_overview', 'owner_limit_cards'):
        sys.modules.pop(name, None)
    import owner_overview as overview
    import owner_limit_cards as cards
    import agent_dispatch
    import deepseek_limits
    from provider_limits_schema import valid_service
    stubs.update(owner_overview=overview, owner_limit_cards=cards,
                 agent_dispatch=agent_dispatch, deepseek_limits=deepseek_limits)

def uuid(i):
    return str(UUID(int=i))

def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

class Cursor:
    def __init__(self):
        self.thread = 71
        self.rows = []
        self.after = None
    def execute(self, query, args):
        assert args == (self.thread,)
        if 'FROM owner_readiness_windows' in query:
            self.data = []
            if self.after:
                self.after()
        else:
            assert 'FROM owner_limits_scope' in query
            self.data = [dict(r, now_utc=now()) for r in self.rows]
    def fetchall(self):
        return deepcopy(self.data)

def basic(s):
    return dict(provider_id=s.provider, connection_id=s.connection, generation=s.generation,
                access_mode=s.mode, service_id=s.method, service_label='Test',
                connection_label='Demo', connection_state='connected',
                windows=[dict(window_id='service', label='Quota', status='unknown', reason='not_reported')])

class Joint(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, stubs)
        modules.start()
        self.addCleanup(modules.stop)
        self.owner = True
        self.rev = 'a'
        self.cur = Cursor()
        self.store = NS(cursor=lambda read_committed: nullcontext(self.cur))
        self.onboarding = NS(active=set(), dispatch=agent_dispatch.AgentDispatch(self.store))
        self.accounts = []
        for n, (provider, method) in enumerate([
            ('qwen', 'qwen_vault_api'), ('qwen', 'qwen_vault_api'),
            ('deepseek', 'deepseek_vault_api'), ('deepseek', 'deepseek_vault_api'),
            ('codex', 'chatgpt_device'), ('meta', 'meta_device'), ('grok', 'grok_device'),
            ('claude', 'claude_device')
        ], 1):
            stamp = now()
            mode = 'api' if n <= 4 else 'subscription'
            self.cur.rows.append(dict(provider_key=provider,connection_id=uuid(n),
                generation=n+10,seat_id=n,agent_key='test'+str(n),agent_id=n,
                display_name='Agent '+str(n),access_mode=mode,access_method=method,
                identity_ok=1,api_allowed=1,authenticated=1,calendar_id=None,
                measured_at=stamp,received_at=stamp,bound_at=stamp-timedelta(minutes=2),
                fresh_seconds=120))
            if n <= 4:
                self.accounts.append(dict(provider=provider, state='ready', generation=n+100,
                    account_id=uuid(n+30), connection_id=uuid(n+20), label='private@example.test',
                    access_method=method,target=dict(connection_id=uuid(n),generation=n+10,agent_id=n)))
            if provider in ('codex','meta'):
                self.onboarding.dispatch.owner_card_sources[provider, mode, method] = lambda s:(s,[basic(s)])
        overview.grok_limits.studio_services = lambda *a, **k: [basic(cards.Selection(
            500,71,'grok',uuid(7),17,7,'test7','subscription','grok_device'))]
        self.wallet = Mock(return_value=dict(is_available=False, balance_infos=[dict(
            currency='USD',total_balance='0.00',granted_balance='0.00',topped_up_balance='0.00')]))
        sys.modules['k9_client'].deepseek_balance = self.wallet
        self.grant = Mock(side_effect=lambda k,b: (
            k == cards.Selection(500,71,'deepseek',uuid(3),13,3,'test3','api','deepseek_vault_api')
            and b == deepseek_limits.Binding(uuid(3),13,'deepseek_vault_api')))
        self.k9_list = Mock(side_effect=lambda:(200,{'accounts':deepcopy(self.accounts)}))
        self.auth = lambda:self.owner
    def snapshot(self, **kw):
        opts = dict(list_accounts=self.k9_list,authorize_deepseek=self.grant,grant_revision=lambda:self.rev)
        return overview.private_vault_snapshot(self.store,500,self.onboarding,self.auth,**(opts|kw))
    def rows(self, result):
        items = result['provider_limits']['services']
        self.assertTrue(all(valid_service(i) for i in items))
        self.assertEqual(len(items), len({i['connection_id'] for i in items}))
        self.assertNotIn('@', json.dumps(result))
        self.assertNotIn(uuid(33), json.dumps(result))
        return {UUID(i['connection_id']).int:i for i in items}
    def test_existing_dispatch_revoked_mid_request(self):
        dispatch = self.onboarding.dispatch
        self.cur.after = lambda: dispatch.owner_card_sources.pop(('codex', 'subscription', 'chatgpt_device'))
        with self.assertRaises(InactiveOwner):
            self.snapshot()
    def test_dispatch_private_readers_run_on_real_instance(self):
        reader = Mock(side_effect=lambda k:(k,[basic(k)]))
        dispatch = self.onboarding.dispatch
        dispatch.owner_card_sources['qwen','api','qwen_vault_api'] = reader
        with patch.object(cards, 'snapshot', wraps=cards.snapshot) as call:
            rows = self.rows(self.snapshot())
        self.assertIsInstance(call.call_args.args[2].dispatch, agent_dispatch.AgentDispatch)
        self.assertIsNot(call.call_args.args[2].dispatch, dispatch)
        self.assertEqual(reader.call_count, 2)
        self.assertEqual(rows[1]['connection_label'], 'Demo')
        self.assertEqual(rows[2]['connection_label'], 'Demo')
    def test_selected_sources_coexist(self):
        registry = dict(self.onboarding.dispatch.owner_card_sources)
        result = self.snapshot()
        rows = self.rows(result)
        self.assertEqual(set(rows), {1,2,3,5,6,7,8})
        self.assertEqual([rows[i]['windows'][0]['status'] for i in (1,2)], ['unknown','unknown'])
        self.assertEqual(rows[1]['connection_label'], 'Qwen · '+uuid(1)[-8:])
        self.assertEqual(rows[3]['windows'][0]['value'], 0)
        self.assertEqual(rows[3]['windows'][0]['scope']['connection_id'], uuid(3))
        self.assertEqual(rows[3]['generation'], 13)
        self.assertEqual(rows[3]['context']['facts'][0]['value'], False)
        self.assertEqual(len(result['provider_agents']), 7)
        self.wallet.assert_called_once_with(uuid(3),13,socket_path=None)
        self.assertEqual(self.k9_list.call_count, 2)
        self.assertEqual(self.onboarding.dispatch.owner_card_sources, registry)
    def test_no_grant_no_read(self):
        for opts in ({'authorize_deepseek':None},{'grant_revision':None},
                     {'authorize_deepseek':lambda *_:1},{'authorize_deepseek':lambda *_:False}):
            with self.subTest(opts=tuple(opts)):
                result = self.snapshot(**opts)
                self.assertNotIn('balance-usd',json.dumps(result))
                self.assertNotIn('balance-sufficient',json.dumps(result))
                self.assertTrue({1,2,5,6,7,8} <= set(self.rows(result)))
                self.wallet.assert_not_called()
        for value in (None, '', '  ', 1, 'x'*129):
            with self.assertRaises(InactiveOwner):
                self.snapshot(grant_revision=lambda:value)
        self.wallet.assert_not_called()
    def test_revoked_inside_grant_check_no_read(self):
        def revoke(*args):
            self.rev = 'revoked'
            return True
        with self.assertRaises(InactiveOwner):
            self.snapshot(authorize_deepseek=revoke)
        self.wallet.assert_not_called()
    def test_grant_error(self):
        fail = Mock(side_effect=RuntimeError('test'))
        with self.assertRaises(InactiveOwner):
            self.snapshot(grant_revision=fail)
        rows = self.rows(self.snapshot(authorize_deepseek=fail))
        self.assertEqual(set(rows), {1,2,5,6,7,8})
        self.wallet.assert_not_called()
    def test_broker_error(self):
        self.wallet.side_effect = TimeoutError()
        self.assertEqual(set(self.rows(self.snapshot())), {1,2,5,6,7,8})
        self.wallet.assert_called_once()
    def test_broker_unavailable_not_zero(self):
        self.wallet.return_value = None
        row = self.rows(self.snapshot())[3]
        self.assertNotIn('context',row)
        self.assertNotIn('value',row['windows'][0])
        self.assertNotEqual(row['windows'][0]['status'],'measured')
    def test_no_inference_between_readiness_and_account_generation(self):
        def wrong_scope(key, binding):
            return key.generation == self.accounts[2]['generation']
        self.assertEqual(set(self.rows(self.snapshot(authorize_deepseek=wrong_scope))), {1,2,5,6,7,8})
        self.wallet.assert_not_called()
    def test_exact_endpoint_without_any_optional_hooks(self):
        result = overview.private_vault_snapshot(self.store,500,self.onboarding,self.auth,
                                                  list_accounts=self.k9_list)
        original = cards.snapshot(self.store,500,self.onboarding,self.auth,list_accounts=self.k9_list)
        self.assertEqual(result['lease']['revision'], original['lease']['revision'])
        self.assertNotIn('balance-sufficient', json.dumps(result))
        self.wallet.assert_not_called()
    def test_existing_specialist_has_precedence_and_no_fallback(self):
        self.onboarding.dispatch.owner_card_sources['deepseek','api','deepseek_vault_api'] = lambda k:(k,[])
        rows = self.rows(self.snapshot())
        self.assertNotIn(3, rows)
        self.wallet.assert_not_called()
    def test_revocation_after_read_omits_target(self):
        grants = iter([True,False,False])
        rows = self.rows(self.snapshot(authorize_deepseek=lambda *a:next(grants)))
        self.wallet.assert_called_once()
        self.assertEqual(set(rows), {1,2,5,6,7,8})
    def test_late_revocation_no_response(self):
        def revoke():
            self.grant.side_effect = lambda *a:False
        self.cur.after = revoke
        with self.assertRaises(InactiveOwner):
            self.snapshot()
        self.wallet.assert_called_once()
    def test_owner_lost(self):
        self.cur.after = lambda:setattr(self,'owner',False)
        with self.assertRaises(InactiveOwner):
            self.snapshot()
        self.wallet.assert_called_once()
        self.k9_list.reset_mock()
        with self.assertRaises(InactiveOwner):
            self.snapshot()
        self.k9_list.assert_not_called()
    def test_revision_and_scope(self):
        revision = self.snapshot()['lease']['revision']
        self.assertEqual(revision,self.snapshot(check_only=True)['revision'])
        self.rev = 'b'
        self.assertNotEqual(revision,self.snapshot(check_only=True)['revision'])
        self.wallet.assert_called_once()
        self.cur.after = lambda:setattr(self,'rev','c')
        with self.assertRaises(InactiveOwner):
            self.snapshot()
    def test_rebind_after_read(self):
        for field in ('api_allowed','identity_ok','generation','seat_id','authenticated','bound_at'):
            with self.subTest(field=field):
                row = self.cur.rows[2]
                saved = row[field]
                self.cur.after = lambda:row.update({field:0})
                rows = self.rows(self.snapshot())
                self.assertEqual(set(rows), {1,2,5,6,7,8})
                row[field] = saved
        self.assertEqual(self.wallet.call_count,6)
    def test_ready_target_mismatch(self):
        for field in ('agent_id','generation','connection_id'):
            with self.subTest(field=field):
                target = self.accounts[2]['target']
                saved = target[field]
                target[field] = 9999
                self.assertNotIn(3,self.rows(self.snapshot()))
                self.wallet.assert_not_called()
                target[field] = saved
    def test_k9_account_changes(self):
        changed = deepcopy(self.accounts)
        changed[2]['generation'] += 1
        self.k9_list.side_effect = [(200,dict(accounts=self.accounts)),(200,dict(accounts=changed))]
        with self.assertRaises(InactiveOwner):
            self.snapshot()
        self.wallet.assert_called_once()
    def test_no_k9_target_no_wallet(self):
        rows = self.rows(self.snapshot(list_accounts=None))
        self.assertEqual(set(rows),{5,6,7,8})
        self.wallet.assert_not_called()
    def test_agent_rows_never_authorizes(self):
        wrong = Mock(return_value=True)
        scope = overview._scope(self.cur,71)
        with self.assertRaises(TypeError):
            overview._provider_limits(self.cur,71,scope,500,None,wrong)
        wrong.assert_not_called()
        self.wallet.assert_not_called()
    def test_common_scope_only_qwen_metadata(self):
        scope = overview._scope(self.cur,71)
        qwen = [dict(a,target=None,connection_id=a['target']['connection_id']) for a in self.accounts[:2]]
        lookup = Mock(return_value=(200,dict(accounts=qwen)))
        sys.modules['k9_console'].handle = lookup
        rows = []
        result = overview._provider_limits(self.cur,71,scope,500,None,rows)
        lookup.assert_called_once_with({'action':'list','provider':'qwen'}, timeout=1)
        self.assertEqual(len(rows),8)
        self.assertEqual({s['connection_id'] for s in result['services']},{uuid(1),uuid(2),uuid(7)})
        self.assertNotIn('@',json.dumps(result))
        self.wallet.assert_not_called()
    def test_scope_read_never_fetches_balance(self):
        self.snapshot(check_only=True)
        self.grant.assert_not_called()
        self.wallet.assert_not_called()

if __name__ == '__main__':
    unittest.main()
