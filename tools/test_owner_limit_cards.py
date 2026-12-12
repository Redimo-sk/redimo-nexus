# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated current-selection, multi-provider and revocation tests."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import json
import sys
import unittest
from unittest.mock import patch, Mock
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'foundation'))
import owner_limit_cards as cards


class Cursor:
    def __init__(self):
        self.rows=[]
        self.windows=[]
        self.after=None

    def execute(self, query, args):
        assert args == (1,)
        self.result = self.windows if 'FROM owner_readiness_windows' in query else self.rows
        if self.result is self.windows and self.after:
            self.after()

    def fetchall(self):
        return deepcopy(self.result)


class Private(unittest.TestCase):
    def setUp(self):
        active=patch.object(cards,'require_active_owner',return_value=1)
        active.start()
        self.addCleanup(active.stop)
        self.cur=Cursor()
        self.store=SimpleNamespace(cursor=lambda **kw:nullcontext(self.cur),
                                   provider_lock=lambda *a,**kw:nullcontext(True))
        self.dispatch=SimpleNamespace(owner_card_sources={},owner_subscription_groups=None,
                                      owner_meta_link=None,sessions={})
        self.app=SimpleNamespace(dispatch=self.dispatch,active=set())
        self.now=datetime.now(timezone.utc).replace(tzinfo=None,microsecond=0)
        self.stamp=int(self.now.replace(tzinfo=timezone.utc).timestamp())
        self.fixture=json.loads((ROOT/'docs/limits/provider-limits-v3.example.json').read_bytes())

    def add(self, provider, mode='subscription', method=None):
        n=len(self.cur.rows)+1
        cid=str(UUID(int=n))
        method=method or {'meta':'meta_device','codex':'chatgpt_device'}.get(provider,provider)
        row=dict(provider_key=provider,connection_id=cid,generation=n,seat_id=n,agent_key='demo'+str(n),
                 access_mode=mode,access_method=method,identity_ok=1,api_allowed=1,authenticated=1,
                 bound_at=self.now-timedelta(minutes=2),measured_at=self.now,received_at=self.now,
                 fresh_seconds=120,display_name='Agent '+str(n),now_utc=self.now,calendar_id=None)
        self.cur.rows.append(row)
        self.dispatch.sessions[provider]=SimpleNamespace(bound=True,confirmed_action=True,
                generation=cid,method=method,mode=mode)
        return row

    def read(self,auth=lambda:True,**kw):
        return cards.snapshot(self.store,1001,self.app,auth,**kw)

    def test_13_selected_sources(self):
        for p in cards.TITLES:
            row=self.add(p,'api' if p in ('deepseek','groq','cerebras') else 'subscription')
            self.cur.windows.append(dict(agent_key=row['agent_key'],connection_id=row['connection_id'],
                window_kind='weekly',used_pct=0,source='device_app',measured_at=self.now,native_at=None,
                bound_evidence=1,error_code=None,window_absent=0,resets_at=self.now+timedelta(days=2)))
        self.dispatch.sessions.clear()
        with patch.object(cards.overview.grok_limits,'studio_services',return_value=[]), \
                patch.object(cards.overview,'_claude_services',return_value=[]):
            snapshot=self.read()
        result=snapshot['provider_limits']['services']
        self.assertEqual(len(result),13)
        self.assertEqual(len(snapshot['provider_agents']),13)
        for s in result:
            self.assertTrue(cards.valid_service(s))
            w=s['windows'][0]
            if s['provider_id']=='codex':
                self.assertEqual(w['status'],'unknown')
            else:
                self.assertEqual(w['value'],0)
                self.assertIn('resets_at',w)

    def test_codex_selected_holder_and_wrong_generation(self):
        r=self.add('codex')
        sample=([dict(window_key='primary',used_percent=23,window_minutes=300,resets_at=self.stamp+200)],self.stamp)
        with patch('grok_holder_login.holder_quota',return_value=sample) as read:
            s,=self.read()['provider_limits']['services']
            self.assertEqual(s['windows'][0]['value'],23)
            read.assert_called_once_with('codex',r['connection_id'])
            self.dispatch.sessions['codex'].generation='unselected'
            s,=self.read()['provider_limits']['services']
            self.assertNotIn('value',s['windows'][0])
            self.assertEqual(read.call_count,1)

    def test_meta_resolves_live_handle_without_creation(self):
        r=self.add('meta')
        handle=Mock()
        handle.read_subscription_allowance.return_value=dict(observed_at_ms=self.stamp*1000,
            windows=[dict(window_minutes=300,used_percent=121,resets_at_ms=self.stamp*1000+120007)])
        with patch('meta_sessions.sessions.get',return_value=handle) as get:
            s,=self.read()['provider_limits']['services']
            self.assertEqual(s['windows'][0]['value'],121)
            self.assertTrue(s['windows'][0]['resets_at'].endswith('.007Z'))
            self.assertEqual(get.call_count,2)
            for call in get.call_args_list:
                self.assertEqual(call.args[0],r['connection_id'])
                self.assertFalse(call.kwargs.get('create'))
        with patch('meta_sessions.sessions.get',side_effect=[handle,Mock()]):
            s,=self.read()['provider_limits']['services']
            self.assertNotIn('value',s['windows'][0])

    def test_private_context_and_revocation(self):
        self.now=datetime(2030,1,15,10,1)
        r=self.add('codex')
        def read(key):
            s=deepcopy(self.fixture['services'][0])
            s.update(connection_id=key.connection,generation=key.generation)
            for w in s['windows']:
                w['scope']['connection_id']=key.connection
            s['context']['connection_id']=key.connection
            return key,[s]
        self.dispatch.owner_card_sources['codex','subscription','chatgpt_device']=read
        s,=self.read()['provider_limits']['services']
        self.assertEqual(s['context']['registration_account']['label'],'atlas@example.test')
        stamp=self.read(check_only=True)
        self.cur.after=lambda:r.update(generation=7)
        self.assertEqual(self.read()['provider_limits']['services'],[])
        self.assertNotEqual(stamp['revision'],self.read(check_only=True)['revision'])
        r.update(authenticated=0)
        self.assertFalse(self.read()['provider_agents'])
        with self.assertRaises(cards.InactiveOwner):
            self.read(lambda:False)

    def test_shared_subscription_requires_every_member_and_account(self):
        self.now=datetime(2030,1,15,10,1)
        rows=[self.add('codex'),self.add('codex')]
        members=[]
        for r in rows:
            members.append(dict(provider_id='codex',connection_id=r['connection_id'],service_id='codex',
                                access_mode='subscription',agent_id=r['agent_key'],agent_label=r['display_name']))
        reg={'id':'demo-reg','label':'joint@example.test'}
        claims=[{k:m[k] for k in cards.ADDRESS} for m in members]
        def read(key):
            s=deepcopy(self.fixture['services'][0])
            s.update(connection_id=key.connection,generation=key.generation)
            s['context'].update(connection_id=key.connection,registration_account=reg)
            s['windows']=s['windows'][1:]
            s['windows'][0]['scope']=dict(kind='shared',pool_id='shared-a',evidence_ref='demo',members=claims)
            return key,[s]
        self.dispatch.owner_card_sources['codex','subscription','chatgpt_device']=read
        group=dict(issuer_id='codex',subscription_id='combined',registration_account=reg,label='Demo',
                   measured_at='2030-01-15T10:00:00Z',valid_until='2030-01-15T12:00:00Z',
                   evidence_ref='demo',members=members,summary_from=claims[0],summary_fields=['facts','plan'])
        self.dispatch.owner_subscription_groups=lambda keys:[group]
        response=self.read()
        result=response['provider_limits']
        self.assertEqual(len(result['subscriptions']),1)
        self.assertEqual(len(response['provider_agents']),2)
        self.assertTrue(all(s['windows'] for s in result['services']))
        rows[1]['authenticated']=0
        result=self.read()['provider_limits']
        self.assertFalse(result['subscriptions'])
        self.assertEqual(len(result['services']),1)
        self.assertEqual(result['services'][0]['windows'],[])

    def test_global_projection_rejects_registration_and_private_rechecks_uid(self):
        self.now=datetime(2030,1,15,10,1)
        r=self.add('grok',method='grok_device')
        s=deepcopy(self.fixture['services'][0])
        s.update(provider_id='grok',connection_id=r['connection_id'],generation=1,windows=[])
        s['context']['connection_id']=r['connection_id']
        with patch.object(cards.overview,'require_active_owner',return_value=1), \
                patch.object(cards.overview.grok_limits,'studio_services',return_value=[s]):
            initial=cards.overview._scope(self.cur,1)
            public=cards.overview._provider_limits(self.cur,1,initial,1001,None)
            self.assertFalse(public['services'])
            private=self.read()
            self.assertIn('registration_account',private['provider_limits']['services'][0]['context'])
            authorization=iter([True,True,True,False])
            with self.assertRaises(cards.InactiveOwner):
                self.read(lambda:next(authorization))

    def test_k9_owner_list_and_account_rotation(self):
        item=dict(provider='gemini',access_method='gemini_vault_api',connection_id=str(UUID(int=20)),
                  account_id=str(UUID(int=21)),state='ready',generation=4,label='Demo alias')
        def listing():
            return 200,{'accounts':[item]}
        response=self.read(list_accounts=listing)
        s,=response['provider_limits']['services']
        self.assertEqual(s['service_id'],'gemini-developer-api')
        self.assertEqual(s['windows'][0]['reason'],'not_reported')
        self.assertNotIn('generation',s)
        self.assertNotIn('registration_account',json.dumps(s))
        self.assertNotIn(item['account_id'],json.dumps(response))
        item['generation']=5
        self.assertNotEqual(response['lease']['revision'],self.read(check_only=True,list_accounts=listing)['revision'])
        item['state']='removed'
        self.assertFalse(self.read(list_accounts=listing)['provider_limits']['services'])
        item['state']='ready'
        answers=iter([listing(),(200,{'accounts':[]})])
        with self.assertRaises(cards.InactiveOwner):
            self.read(list_accounts=lambda:next(answers))

    def test_denied_selected_k9_is_not_a_standalone_account(self):
        row = self.add('qwen', 'api', 'qwen_vault_api')
        # Broker.view on R6f returns a connection_id and no target object.
        item = dict(provider='qwen', access_method='qwen_vault_api', state='ready',
                    generation=44, label='Demo', account_id=str(UUID(int=20)),
                    connection_id=row['connection_id'])
        def read(**kwargs):
            return self.read(list_accounts=lambda: (200, {'accounts':[item]}), **kwargs)
        baseline = read()
        self.assertEqual(len(baseline['provider_agents']), 1)
        self.cur.after = lambda: row.update(api_allowed=0)
        denied = read()
        self.assertEqual(denied['provider_limits']['services'], [])
        self.assertEqual(denied['provider_agents'], [])
        self.assertNotEqual(baseline['lease']['revision'], read(check_only=True)['revision'])
        self.assertFalse(read()['provider_limits']['services'])
        self.cur.after = None
        row.update(api_allowed=1)
        self.cur.after = self.cur.rows.clear
        self.assertFalse(read()['provider_limits']['services'])

    def test_claude_terminal_grant_is_checked_during_delivery_and_scope_poll(self):
        import claude_connection as seats
        row = self.add('claude', method='claude_manager_terminal')
        doc = dict(uid=1001, connection=row['connection_id'], vault_version=1,
                   mount_id=12, account_pin='a'*64, expires=self.stamp + 75)
        service = dict(provider_id='claude', connection_id=row['connection_id'],
                       connection_label='Demo', access_mode='subscription', service_id='claude-code',
                       service_label='Claude Code', connection_state='connected', windows=[])
        manager = SimpleNamespace(status=Mock(return_value=dict(login_state='ready', local_hold=False)))
        with patch.dict(sys.modules, claude_manager=manager), \
                patch.object(cards.overview, '_claude_services', return_value=[service]) as load, \
                patch.object(seats, 'lease', return_value=doc) as local:
            snapshot = self.read()
            self.assertEqual(len(snapshot['provider_agents']), 1)
            self.assertTrue(0 < snapshot['lease']['ttl_ms'] <= 75000)
            self.cur.after = lambda: doc.update(mount_id=13)
            self.assertFalse(self.read()['provider_limits']['services'])
            self.assertNotEqual(snapshot['lease']['revision'], self.read(check_only=True)['revision'])
            local.side_effect = seats.Unavailable('withdrawn')
            load.reset_mock()
            self.assertFalse(self.read()['provider_agents'])
            load.assert_not_called()
            local.assert_called_with(row['connection_id'], 1001, stored=True)

    def test_claude_local_status_rechecked_on_same_lease_and_recovery(self):
        import claude_connection as seats
        row = self.add('claude', method='claude_manager_terminal')
        cid = row['connection_id']
        doc = dict(uid=1001, connection=cid, vault_version=1, mount_id=12,
                   account_pin='b'*64, expires=self.stamp + 75)
        def stamp(delta):
            return (self.now + timedelta(seconds=delta)).isoformat() + 'Z'
        report = dict(login_state='ready', local_hold=False, reported_at=stamp(0),
                      login_expires_at=stamp(35))
        manager = SimpleNamespace(status=Mock(return_value=report), REPORT_FRESH=60)
        sample = dict(at=self.stamp, binding=seats.usage_binding(doc), evidence='1'*32,
                      windows=dict(five_hour=dict(used_percentage=0, resets_at=self.stamp + 300)))
        service = seats.quota_service_v2(cid, 'Demo', 'ready', doc, sample, None, self.stamp)
        with patch.dict(sys.modules, claude_manager=manager), patch.object(cards.time, 'time', return_value=self.stamp), \
                patch.object(seats, 'lease', return_value=doc), \
                patch.object(cards.overview, '_claude_services', return_value=[service]) as load:
            baseline = self.read()
            self.assertEqual(baseline['lease']['ttl_ms'], 35000)
            self.assertEqual(baseline['provider_limits']['services'][0]['windows'][0]['value'], 0)
            for change in (dict(local_hold=True), dict(login_state='expired'), dict(login_state='idle'),
                           dict(login_state='unknown'), dict(login_state='unavailable'),
                           dict(login_state='unverified'), dict(login_expires_at=stamp(0)),
                           dict(login_expires_at='invalid'), dict(reported_at=stamp(-60))):
                with self.subTest(change=change):
                    ready = report.copy()
                    self.cur.after = lambda: report.update(change)
                    load.reset_mock()
                    invalid = self.read()
                    load.assert_called_once()
                    self.assertFalse(invalid['provider_limits']['services'])
                    self.assertFalse(invalid['provider_agents'])
                    self.cur.after = None
                    load.reset_mock()
                    scope = self.read(check_only=True)
                    self.assertEqual(scope, invalid['lease'])
                    self.assertNotEqual(scope['revision'], baseline['lease']['revision'])
                    self.assertFalse(self.read()['provider_agents'])
                    load.assert_not_called()
                    report.update(ready)
                    self.assertEqual(self.read(), baseline)
            report['login_expires_at'] = stamp(4)
            short = self.read(check_only=True)
            self.assertNotEqual(short['revision'], baseline['lease']['revision'])
            self.assertEqual(short['ttl_ms'], 4000)
            report.update(login_expires_at=None, reported_at=stamp(-40))
            self.assertEqual(self.read(check_only=True)['ttl_ms'], 20000)
            manager.status.assert_called_with(1001, cid)
            manager.status.side_effect = OSError()
            self.assertFalse(self.read()['provider_limits']['services'])

    def test_k9_target_is_not_account_generation(self):
        r=self.add('gemini','api','gemini_vault_api')
        r['agent_id']=11
        target=dict(connection_id=r['connection_id'],generation=r['generation'],agent_id=11)
        item=dict(provider='gemini',access_method='gemini_vault_api',connection_id=str(UUID(int=20)),
                  account_id=str(UUID(int=21)),state='ready',generation=4,label='Demo',target=target)
        def view():
            return self.read(list_accounts=lambda:(200,{'accounts':[item]}))['provider_limits']['services']
        self.assertEqual(len(view()),1)
        target['generation']=4
        self.assertFalse(view())
        target.update(generation=r['generation'],agent_id=12)
        self.assertFalse(view())

    def test_no_read_on_invalid_grant_or_scope_check(self):
        r=self.add('deepseek','api')
        reader=Mock()
        self.dispatch.owner_card_sources['deepseek','api','deepseek']=reader
        self.read(check_only=True)
        r.update(api_allowed=0)
        self.assertEqual(self.read()['provider_limits']['services'],[])
        r.update(api_allowed=1,now_utc=self.now+timedelta(seconds=120))
        self.assertFalse(self.read()['provider_agents'])
        reader.assert_not_called()


if __name__=='__main__':
    unittest.main()
