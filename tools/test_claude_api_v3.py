# SPDX-License-Identifier: AGPL-3.0-only
"""Consented API response projection. All credentials, services and limits are synthetic."""
import json,os,unittest
from pathlib import Path
import sys,uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import claude_connection as seats
A,B=str(uuid.UUID(int=1)),str(uuid.UUID(int=2));NOW=1800000000
S='qa-model-group'
def group(cid):
    return {'kind':'organization','pool_id':'qa-org','evidence_ref':'qa-limit-scope',
            'members':[dict(provider_id='claude',connection_id=cid,service_id=S,access_mode='api')]}
def api(**opts):
    fixture=dict(connection_state='connected',request_generation='generation-a',current_generation='generation-a',
                 scopes={k:group(A) for k in ('tokens','requests','input-tokens','priority-output-tokens')}|
                 {'retry_evidence':'qa-retry-observation'},http_status=429,measured_at=NOW,valid_until=NOW+45,now=NOW)
    headers={'Anthropic-Ratelimit-Requests-Limit':'30','anthropic-ratelimit-tokens-reset':'2030-01-15T13:00:00Z',
             'anthropic-ratelimit-input-tokens-remaining':'0','anthropic-priority-output-tokens-remaining':'2000',
             'retry-after':'90'}
    h=opts.pop('headers',headers);fixture.update(opts)
    return seats.api_quota_service_v3(A,'QA',S,h,**fixture)
class ApiLimits(unittest.TestCase):
    def test_scoped_shape(self):
        row=api();wins={w['window_id']:w for w in row['windows']}
        self.assertEqual(wins['requests']['status'],'capacity')
        self.assertNotIn('quantity',wins['requests'])
        self.assertEqual((wins['input-tokens']['value'],wins['input-tokens']['precision']),(0,'approximate'))
        self.assertEqual(wins['tokens']['status'],'reset_only')
        self.assertEqual(wins['priority-output-tokens']['unit'],'tokens');self.assertEqual(wins['request-retry']['status'],'retry_only')
        self.assertNotIn('resets_at',wins['request-retry']);self.assertEqual(wins['request-retry']['scope']['connection_id'],A)
        self.assertNotIn('context',row)
        if os.getenv('NEXUS_LIMITS_SCHEMA_V3'):
            import jsonschema as js
            js.Draft202012Validator(json.loads(Path(os.environ['NEXUS_LIMITS_SCHEMA_V3']).read_bytes()),
                                    format_checker=js.Draft202012Validator.FORMAT_CHECKER).validate({'version':3,'services':[row]})
    def test_expiry_generation_and_service(self):
        for opt in ({'request_generation':'previous'},{'connection_state':'disconnected'},{'now':NOW+45},
                    {'http_status':401},{'scopes':{'requests':group(B)}},
                    {'scopes':{'requests':group(A)|{'kind':'shared'}}},
                    {'headers':{'retry-after':'45','Retry-After':'60'}}):
            self.assertEqual(api(**opt)['windows'],[])
        self.assertFalse(any(w['status']=='retry_only' for w in api(http_status=200)['windows']))
        self.assertEqual(api(scopes={},headers={'anthropic-workspace-id':'untrusted','retry-after':'9'})['windows'],[])
    def test_no_unknown_secret_or_guessed_retry(self):
        self.assertEqual(api(headers={'Authorization':'synthetic-never-retain','retry-after':'0'})['windows'],[])
        self.assertEqual(api(headers={'anthropic-ratelimit-tokens-reset':'2030-01-15'})['windows'],[])
        w=api(headers={'anthropic-ratelimit-requests-limit':'10','anthropic-ratelimit-requests-remaining':'0'})['windows'][0]
        self.assertEqual((w['precision'],w['value'],w['quantity']),('exact',0,'remaining'))
        self.assertNotIn('resets_at',w)
if __name__=='__main__':unittest.main()
