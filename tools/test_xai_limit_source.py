# SPDX-License-Identifier: AGPL-3.0-only
"""Offline xAI source tests. The ACP peer below only accepts the registered metadata methods."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import grok_account
import grok_billing
import provider_observations

PEER = """#!/usr/bin/python3
import json, os, sys
from pathlib import Path
home=Path(os.environ['HOME'])
assert home==Path.cwd() and 'XAI_API_KEY' not in os.environ
for line in sys.stdin:
    frame=json.loads(line)
    name=frame['method']
    with (home/'calls').open('a') as calls: calls.write(name+'\\n')
    assert name in ('initialize','_x.ai/billing','_x.ai/auth/info')
    body={'protocolVersion':1} if name=='initialize' else (json.loads((home/'fixture').read_text()) if name=='_x.ai/billing' else {})
    print(json.dumps({'jsonrpc':'2.0','id':frame['id'],'result':body}),flush=True)
"""

class Source(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        peer=self.root/'offline-acp'
        peer.write_text(PEER); peer.chmod(0o700)
        p=patch.object(grok_billing.grok,'BINARY',peer); p.start(); self.addCleanup(p.stop)
        p=patch.object(grok_billing.grok,'available',return_value=True); p.start(); self.addCleanup(p.stop)
        now=int(time.time())
        self.start=datetime.fromtimestamp(now-500,timezone.utc).isoformat()
        self.end=datetime.fromtimestamp(now+4000,timezone.utc).isoformat()
        self.period={'start':self.start,'end':self.end}

    def profile(self, name, config):
        home=self.root/name; home.mkdir()
        (home/'fixture').write_text(json.dumps({'config':config}))
        return SimpleNamespace(generation=str(uuid4()),home=SimpleNamespace(name=str(home)),authorized=lambda:True)

    def collect(self, active, target, seat, mode='subscription'):
        with patch.object(grok_account,'_account',active),patch.object(grok_account,'_state','ready'):
            return provider_observations.collect('grok',mode,seat_id=seat,connection_generation=target.generation)

    def calls(self, account):
        f=Path(account.home.name)/'calls'
        return f.read_text().splitlines() if f.exists() else []

    def test_two_profiles_and_api(self):
        a=self.profile('a',dict(creditUsagePercent=18.25,currentPeriod=self.period))
        b=self.profile('b',dict(used={'val':7},monthlyLimit={'val':10},
                                billingPeriodStart=self.start,billingPeriodEnd=self.end))
        for account,seat,expected in [(a,12,18.3),(b,13,70.0)]:
            x=self.collect(account,account,seat)
            self.assertEqual(x['binding'],dict(seat_id=seat,connection_generation=account.generation,
                                               provider_key='grok',mode='subscription'))
            self.assertEqual((x['status'],x['source']),('observed','grok_acp_billing'))
            self.assertEqual(x['windows'],[dict(kind='credits',used_pct=expected,
                resets_at=int(datetime.fromisoformat(self.end).timestamp()),source='device_app')])
            self.assertEqual(self.calls(account),['initialize','_x.ai/billing','_x.ai/auth/info'])
        mismatch=self.collect(b,a,12)
        api=self.collect(b,b,13,'api')
        self.assertEqual((mismatch['status'],mismatch['observed_at'],mismatch['windows']),('unavailable',None,[]))
        self.assertEqual((api['status'],api['observed_at'],api['windows']),('unsupported',None,[]))
        self.assertEqual(self.calls(b),['initialize','_x.ai/billing','_x.ai/auth/info'])

    def test_no_pool_or_balance_inference(self):
        for i,config in enumerate((dict(prepaidBalance={'val':1000},currentPeriod=self.period),
                dict(creditUsagePercent=99.99,currentPeriod=self.period),
                dict(creditUsagePercent=33,currentPeriod={'start':self.start,'end':self.start})),1):
            a=self.profile(str(i),config)
            x=self.collect(a,a,i)
            self.assertEqual((x['status'],x['observed_at'],x['windows']),('unavailable',None,[]))

if __name__=='__main__':
    unittest.main()
