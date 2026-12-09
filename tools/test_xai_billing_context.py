# SPDX-License-Identifier: AGPL-3.0-only
"""Projection of one already observed ACP response. Fixtures never contain account data."""
from datetime import timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_grok_limits_v1 import A, B, T, Cursor, record
import grok_account
from grok_billing import billing_details
from grok_limits import read_service, _milliseconds

def synthetic():
    return {'config': {'creditUsagePercent':0, 'prepaidBalance':{'val':0},
                       'onDemandUsed':{'val':144}, 'onDemandCap':{'val':2500},
                       'isUnifiedBillingUser':True, 'currentPeriod':{'type':'USAGE_PERIOD_TYPE_WEEKLY',
                       'start':'2030-01-13T10:00:00+01:00','end':'2030-01-20T10:00:00.732456+01:00'},
                       'history':[{'hidden':'do not export'}]},
            'on_demand_enabled':True,'subscription_tier':'SuperGrok Heavy'}

def output(src=None, cid=A, *, saved=A, version=2, skew=0, **changes):
    r=record(cid, Decimal('0.0'))
    r.update(resets_at=T+timedelta(days=5,milliseconds=732))
    r.update(changes)
    d=billing_details(synthetic() if src is None else src,T.replace(tzinfo=timezone.utc).timestamp())
    session=SimpleNamespace(generation=saved,limit_sample=(_milliseconds(T)+skew,d))
    with patch.object(grok_account,'_account',session),patch.object(grok_account,'_state','ready'):
        return read_service(Cursor({(1,cid):[r]}),1,cid,version=version)

class Fields(unittest.TestCase):
    def test_existing_direct_api_has_its_own_state_only(self):
        route = dict(access_mode='api', access_method='xai_api', evidence='official_api')
        # A paid login probe and a subscription-cache lookup are both forbidden here.
        with patch('grok_native.connect', side_effect=AssertionError), patch.object(
                grok_account, 'cached_limit_details', side_effect=AssertionError):
            direct = output(cid=B, **route)
            self.assertEqual((direct['connection_id'], direct['service_id'], direct['connection_state']),
                             (B, 'api', 'connected'))
            self.assertEqual([(w['status'], w.get('reason'), 'value' in w) for w in direct['windows']],
                             [('unknown', 'not_reported', False)])
            self.assertNotIn('context', direct)
            self.assertIsNone(output(cid=B, version=1, **route))
            self.assertIsNone(output(cid=B, **{**route, 'evidence':'official_app'}))
            self.assertEqual(output(cid=B, identity_ok=0, **route)['connection_state'], 'unknown')
            self.assertEqual(output(cid=B, now_utc=T+timedelta(seconds=120), **route)['connection_state'], 'unknown')
            self.assertEqual(output(cid=B, authenticated=0, **route)['connection_state'], 'disconnected')
            for guide in ('grok_browser', 'grok_cloud'):
                self.assertIsNone(output(cid=B, access_method=guide))

    def test_numeric_zero_is_independent_of_missing(self):
        s=output(); pct,cash=s['windows']
        self.assertEqual((pct['unit'],pct['value']),('percent',0))
        self.assertEqual((cash['unit'],cash['value'],cash['quantity']),('USD_cent',0,'remaining'))
        self.assertNotIn('resets_at',cash)
        ctx=s['context']; self.assertNotIn('resets',ctx)
        self.assertEqual(ctx['plan'],{'name':'SuperGrok Heavy'})
        facts={v['id']:v['value'] for v in ctx['facts']}
        self.assertEqual(facts['period_end'],'2030-01-20T09:00:00.732Z')
        self.assertEqual(facts['onDemandUsed'],144)
        self.assertEqual(facts['onDemandCap'],2500)
        self.assertTrue(facts['unified'])
        self.assertNotIn('history',json.dumps(s))
        self.assertEqual(len(output({'config':{}})['windows']),1)

    def test_account_mode_stamp_and_freshness(self):
        for s in (output(cid=B),output(skew=-1),output(now_utc=T+timedelta(seconds=120)),
                  output(identity_ok=0),output(authenticated=0),
                  output(access_mode='api',access_method='xai_vault_api')):
            self.assertNotIn('context',s)
            self.assertFalse(any(w['window_id']=='prepaid_balance' for w in s['windows']))
        self.assertEqual(output(authenticated=0)['connection_state'],'disconnected')
        self.assertEqual(output(identity_ok=0)['connection_state'],'unknown')
        self.assertNotIn('connection_state',output(version=1))

    def test_missing_period_does_not_invent_reset_or_hide_cash(self):
        s=output({'config':{'prepaidBalance':{'val':138}}},window_at=None)
        self.assertEqual(s['windows'][0]['status'],'unavailable')
        self.assertEqual(s['windows'][1]['value'],138)
        self.assertNotIn('resets_at',s['windows'][1])
        self.assertNotIn('context',s)

    def test_end_only_is_information_not_quota_or_plan_renewal(self):
        src={'config':{'currentPeriod':{'end':'2030-01-20T09:00:00.732456Z'}}}
        s=output(src,window_at=None)
        self.assertNotIn('value',s['windows'][0])
        self.assertEqual([(x['id'],x['value']) for x in s['context']['facts']],
                         [('period_end','2030-01-20T09:00:00.732Z')])
        self.assertNotIn('plan',s['context'])
        self.assertNotIn('resets',s['context'])
        src['config']['currentPeriod']['start']='bad'
        self.assertNotIn('context',output(src,window_at=None))

    def test_rejects_untrusted_labels_money_and_inactive_period(self):
        src=synthetic(); src['subscription_tier']='owner@example.invalid'
        src['on_demand_enabled']=False
        src['config']['prepaidBalance']['val']=True
        s=output(src); self.assertNotIn('plan',s['context'])
        ids={v['id'] for v in s['context']['facts']}
        self.assertTrue({'onDemandUsed','onDemandCap'}.isdisjoint(ids))
        self.assertEqual(len(s['windows']),1)
        for invalid in (-1,2**53,'123',float('nan'),None):
            src['config']['prepaidBalance']['val']=invalid
            self.assertEqual(len(output(src)['windows']),1)
        src['config']['currentPeriod']['end']='2020-01-01T00:00:00Z'
        self.assertFalse(any(f['id']=='period_end' for f in output(src)['context']['facts']))

    @unittest.skipUnless(os.environ.get('NEXUS_LIMITS_SCHEMA_V2'),'shared v2 schema not supplied')
    def test_public_schema(self):
        from jsonschema import Draft202012Validator, FormatChecker
        path=Path(os.environ['NEXUS_LIMITS_SCHEMA_V2'])
        val=Draft202012Validator(json.loads(path.read_bytes()),format_checker=FormatChecker())
        for s in (output(),output(authenticated=0),output(cid=B),output({'config':{}}),
                  output(access_mode='api',access_method='xai_vault_api')):
            val.validate(dict(version=2,services=[s]))

if __name__=='__main__':
    unittest.main()
