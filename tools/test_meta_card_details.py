# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Synthetic CLI stdout at the subprocess boundary, through the real connection and parser."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import test_meta_bridge as fixture
import meta_subscription as sub

m = fixture.m
AT = 1894701600123
FIVE, WEEK = AT + 61789, AT + 604799676
ALPHA = dict(tier='Muse Code Power Usage', asOfMs=AT,
             window=dict(windowDurationMins=300, usedPercent=135, resetsAtMs=FIVE),
             weekly=dict(usedPercent=0, resetsAtMs=WEEK))


class Details(unittest.TestCase):
    setUp = fixture.Routed.setUp
    context = fixture.Routed.context
    open = fixture.Routed.open

    def profile(self, link):
        home = tempfile.TemporaryDirectory(dir='/dev/shm')
        self.addCleanup(home.cleanup)
        link.device._home, link.device._account = home, True
        return home.name

    def mock_usage(self, records, hook=None):
        def read(argv, cwd, env, **kwargs):
            if argv[1:] == ['logout'] and cwd in records and env['HOME'] == cwd:
                return SimpleNamespace(returncode=0, stdout=b'')
            self.assertEqual(argv[1:], ['usage', '--json'])
            self.assertEqual(env['HOME'], cwd)
            self.assertNotIn('META_API_KEY', env)
            if hook: hook(cwd)
            return SimpleNamespace(returncode=0, stdout=json.dumps(dict(schemaVersion=1, allowance=records[cwd])).encode())
        self.stack.enter_context(patch.object(sub.muse,'available',return_value=True))
        self.stack.enter_context(patch.object(sub.muse,'_isolated_config',return_value=True))
        self.stack.enter_context(patch.object(sub.subprocess,'run',side_effect=read))
        self.stack.enter_context(patch.object(sub.time,'time',return_value=AT / 1000))
        self.stack.enter_context(patch.object(m.time,'time_ns',return_value=AT * 1000000))
        self.stack.enter_context(patch.object(m.native,'_run',side_effect=AssertionError('unexpected turn')))
        self.stack.enter_context(patch.object(m.k9_client,'work',side_effect=AssertionError('unexpected K9 request')))

    def card(self, link, version=2):
        result = link.limits(version=version)
        if path := os.environ.get(f'NEXUS_LIMITS_V{version}_SCHEMA'):
            from jsonschema import Draft202012Validator, FormatChecker
            Draft202012Validator(json.loads(Path(path).read_bytes()),format_checker=FormatChecker()).validate(result)
        return result

    def test_owner_limits_requires_same_authorized_holder_and_generation(self):
        a, _, first = self.context(31, m.DEVICE)
        b, _, second = self.context(32, m.DEVICE)
        ha, hb = self.profile(first), self.profile(second)
        self.mock_usage({ha: ALPHA, hb: ALPHA})
        empty = {'version': 3, 'services': []}
        current = {a.connection_id: first, b.connection_id: second}
        resolve = lambda selected: current.get(selected.connection_id)
        self.assertEqual(m.owner_limits_v3(a, resolve)['services'][0]['connection_id'], a.connection_id)
        with patch.object(first.device, 'read_subscription_allowance') as source:
            self.assertEqual(m.owner_limits_v3(replace(a, generation=a.generation + 1), resolve), empty)
            self.assertEqual(m.owner_limits_v3(a, lambda _: second), empty)
            self.assertEqual(m.owner_limits_v3(a, lambda _: None), empty)
            source.assert_not_called()
        def rotate(_):
            current.pop(a.connection_id, None)
        self.mock_usage({ha: ALPHA, hb: ALPHA}, rotate)
        self.assertEqual(m.owner_limits_v3(a, resolve), empty)
        self.assertEqual(m.owner_limits_v3(b, resolve)['services'][0]['connection_id'], b.connection_id)

    def test_view_identity_revoked_while_reading_discards_snapshot(self):
        a, _, first = self.context(41, m.DEVICE)
        home = self.profile(first)
        self.store.denied_identity = set()
        self.mock_usage({home: ALPHA}, lambda _: self.store.denied_identity.add(a.connection_id))
        self.assertEqual(m.owner_limits_v3(a, lambda _: first), {'version': 3, 'services': []})

    def test_partial_reset_overage_plan_zero_and_legacy_view(self):
        _,_,link = self.context(32,m.DEVICE)
        home = self.profile(link)
        records={home:dict(ALPHA)}
        self.mock_usage(records)
        data = self.card(link)
        row, = data['services']
        ctx = row['context']
        self.assertEqual((row['connection_state'],ctx['plan'],ctx['connection_id']),('connected',{'name':'Power Usage'},row['connection_id']))
        self.assertEqual([(w['status'],w.get('value'),w['resets_at']) for w in row['windows']],
                         [('exhausted',None,m._utc_ms(FIVE)),('measured',0,m._utc_ms(WEEK))])
        self.assertEqual([(f['id'],f['value'],f['unit']) for f in ctx['facts']],[('five-hour-used-percent',135,'percent')])
        self.assertEqual(ctx['valid_until'],m._utc_ms(FIVE))
        self.assertNotIn('resets',ctx)
        self.assertNotIn('registration_account',ctx)
        self.assertNotIn('subscriptions',data)
        old=link.limits()
        self.assertEqual(old['version'],1)
        self.assertNotIn('context',old['services'][0])
        self.assertEqual(old['services'][0]['windows'][0]['status'],'exhausted')
        # Only the clock reading is supplied. No invented zero.
        records[home]['weekly']={'resetsAtMs':WEEK}
        rw=self.card(link)['services'][0]['windows'][1]
        self.assertEqual((rw['status'],rw['resets_at']),('reset_only',m._utc_ms(WEEK)))
        self.assertNotIn('value',rw)
        # Native use is known but its reset is not.
        records[home]['weekly']={'usedPercent':0}
        rw=self.card(link)['services'][0]['windows'][1]
        self.assertEqual((rw['value'],rw['valid_until']),(0,m._utc_ms(AT+300000)))
        self.assertNotIn('resets_at',rw)

    def test_two_accounts_large_weekly_value_revocation_and_expiry(self):
        a,_,la=self.context(11,m.DEVICE)
        b,_,lb=self.context(12,m.DEVICE)
        ha,hb=self.profile(la),self.profile(lb)
        records={ha:ALPHA,hb:dict(ALPHA, tier='High Usage',window=dict(usedPercent=0,resetsAtMs=FIVE),
                                  weekly=dict(usedPercent=9007199254740993,resetsAtMs=WEEK))}
        sync=threading.Barrier(2)
        def hook(home):
            if sync: sync.wait(4)
        self.mock_usage(records,hook)
        with ThreadPoolExecutor(2) as pool:
            ra,rb=[x['services'][0] for x in pool.map(self.card,(la,lb))]
        sync=None
        self.assertEqual([(r['connection_id'],r['context']['plan']['name']) for r in (ra,rb)],
                         [(a.connection_id,'Power Usage'),(b.connection_id,'High Usage')])
        self.assertEqual(rb['context']['facts'][0]['value'],'9007199254740993 %')
        self.assertEqual(rb['context']['facts'][0]['id'],'weekly-used-percent')
        with patch.object(m.time,'time_ns',return_value=FIVE*1000000):
            r=self.card(la)['services'][0]
            self.assertEqual(r['windows'][0]['status'],'stale')
            self.assertNotIn('facts',r['context'])
        del self.store.rows[a.connection_id]
        self.assertEqual(self.card(la),{'version':2,'services':[]})
        self.assertEqual(self.card(lb)['services'][0],rb)
        with patch.object(m.time,'time_ns',return_value=(AT+300000)*1000000):
            self.assertNotIn('context',self.card(lb)['services'][0])

    def test_opt_in_v3_preserves_native_overage_in_its_own_window(self):
        a,_,la=self.context(11,m.DEVICE)
        b,_,lb=self.context(12,m.DEVICE)
        ha,hb=self.profile(la),self.profile(lb)
        records={ha:dict(ALPHA), hb:dict(ALPHA,window={'resetsAtMs':FIVE},
                                         weekly=dict(usedPercent=101,resetsAtMs=WEEK))}
        self.mock_usage(records)
        ra,rb=[self.card(link,3)['services'][0] for link in (la,lb)]
        for row,sel in ((ra,a),(rb,b)):
            self.assertEqual(row['connection_id'],sel.connection_id)
            self.assertTrue(all(w['scope']['kind']=='connection' and w['scope']['connection_id']==sel.connection_id for w in row['windows']))
            self.assertNotIn('facts',row['context'])
            self.assertNotIn('resets',row['context'])
            self.assertFalse(any(k in w for w in row['windows'] for k in ('precision','starts_at','retry_at','total')))
        aw,az=ra['windows']; br,bw=rb['windows']
        self.assertEqual((aw['status'],aw['unit'],aw['quantity'],aw['value']),('measured','percent','used',135))
        self.assertEqual((aw['resets_at'],aw['valid_until']),(m._utc_ms(FIVE),m._utc_ms(FIVE)))
        self.assertEqual((az['value'],bw['value'],bw['valid_until']),(0,101,m._utc_ms(AT+300000)))
        self.assertEqual(br['status'],'reset_only')
        self.assertNotIn('value',br)
        self.assertEqual(la.limits()['services'][0]['windows'][0]['status'],'exhausted')
        prior=self.card(la,2)['services'][0]
        self.assertEqual(prior['windows'][0]['status'],'exhausted')
        self.assertEqual(prior['context']['facts'][0]['value'],135)
        with patch.object(m.time,'time_ns',return_value=FIVE*1000000):
            r=self.card(la,3)['services'][0]
            self.assertEqual(r['windows'][0]['status'],'stale')
            self.assertNotIn('value',r['windows'][0])
            self.assertEqual(r['windows'][1]['value'],0)
        la.disconnect()
        self.assertEqual(self.card(la,3),{'version':3,'services':[]})
        self.assertEqual(self.card(lb,3)['services'][0],rb)

    def test_v3_safe_integer_boundary_and_unsupported_api_scope(self):
        _,_,link=self.context(11,m.DEVICE)
        h=self.profile(link); records={h:dict(ALPHA)}
        self.mock_usage(records)
        for n in (100,101,2**53-1,2**53,2**53+1):
            with self.subTest(n=n):
                records[h]['window']=dict(usedPercent=n,resetsAtMs=FIVE)
                r=self.card(link,3)['services'][0]
                w=r['windows'][0]
                if n <= 2**53-1:
                    self.assertEqual((w['status'],w['value']),('measured',n))
                    self.assertNotIn('facts',r['context'])
                else:
                    self.assertEqual(w['status'],'exhausted')
                    self.assertNotIn('value',w)
                    self.assertEqual(r['context']['facts'][0]['value'],str(n)+' %')
        for route in (m.DIRECT,m.VAULT):
            _,_,api=self.context(22,route)
            r=self.card(api,3)['services'][0]
            self.assertEqual(r['windows'],[m._status(label='Meta Model API',status='unknown',reason='not_reported')])
            self.assertNotIn('context',r)

    def test_revoked_during_read_api_and_unknowns(self):
        a,_,link=self.context(21,m.DEVICE)
        home=self.profile(link)
        def revoke(_): del self.store.rows[a.connection_id]
        self.mock_usage({home:ALPHA},revoke)
        self.assertEqual(self.card(link)['services'],[])
        for route in (m.VAULT,m.DIRECT):
            _,_,l=self.context(33,route)
            r=self.card(l)['services'][0]
            self.assertEqual(r['connection_state'],'unknown')
            self.assertNotIn('context',r)
            self.assertEqual((r['windows'][0]['status'],r['windows'][0]['reason']),('unknown','not_reported'))
        for bad in (True,4,'2'):
            with self.assertRaises(ValueError):link.limits(version=bad)


if __name__=='__main__': unittest.main()
