# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated QA for the official statusLine producer. Optional schema path from the limits module."""
import io,json,os,sys,stat,tempfile,time,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import claude_connection as seats
import claude_manager as cm
A=str(uuid.UUID(int=1)); B=str(uuid.UUID(int=2)); SESSION=str(uuid.UUID(int=3))
NOW=1800000000
doc=lambda cid:{'uid':58001,'connection':cid,'mount_id':21,'vault_version':2,'account_pin':'d'*64}
def sample(cid=A):
    return {'at':NOW,'binding':seats.usage_binding(doc(cid)),'evidence':'a'*32,
            'windows':{'five_hour':{'used_percentage':0,'resets_at':NOW+600},'seven_day':{'used_percentage':73.5,'resets_at':NOW+70000}}}
def row(cid=A,state='ready',d=None,s=None,now=NOW):
    return seats.quota_service(cid,'QA '+cid[-1],state,doc(cid) if d is None else d,s,now)
class Limits(unittest.TestCase):
    def test_contract(self):
        rows=[row(s=sample()),row(B,'unavailable')]
        if os.environ.get('NEXUS_LIMITS_SCHEMA'):
            import jsonschema
            jsonschema.Draft202012Validator(json.loads(Path(os.environ['NEXUS_LIMITS_SCHEMA']).read_text())).validate({'version':1,'services':rows})
        five,week=rows[0]['windows']
        self.assertEqual((five['quantity'],five['unit'],five['value'],week['value']),('used','percent',0,73.5))
        self.assertEqual(five['scope']['connection_id'],A)
        self.assertNotIn('value',rows[1]['windows'][0])
    def test_connections_binding_and_freshness(self):
        for r in (row(B,s=sample(A)),row(s=sample(B)),row(s=sample(),d=doc(B)),
                  row(s=sample(),d=dict(doc(A),account_pin='e'*64)),row(s=sample(),d=dict(doc(A),vault_version=3)),
                  row(s=sample(),now=NOW+60),row(s=sample(),now=NOW-1),row(state='idle',s=sample())):
            self.assertNotIn('value',r['windows'][0])
        self.assertEqual(row(B,s=sample(B))['windows'][0]['scope']['connection_id'],B)
    def test_api_is_explicit_and_needs_scope(self):
        members=[{'provider_id':'claude','connection_id':cid,'service_id':'messages-model-group','access_mode':'api'} for cid in (A,B)]
        proof={'kind':'shared','pool_id':'qa-model-pool','evidence_ref':'qa-headers','members':members}
        headers={'anthropic-ratelimit-requests-remaining':'0','anthropic-ratelimit-requests-limit':'10','anthropic-ratelimit-requests-reset':'2030-01-15T13:00:00Z','retry-after':'90'}
        def api(h=headers,p=proof):return seats.api_quota_service(A,'QA','messages-model-group',h,pool=p,measured_at=NOW,valid_until=NOW+45,now=NOW)
        r=api();self.assertEqual((r['access_mode'],r['windows'][0]['value'],r['windows'][0]['total']),('api',0,10))
        if os.environ.get('NEXUS_LIMITS_SCHEMA'):
            import jsonschema
            jsonschema.Draft202012Validator(json.loads(Path(os.environ['NEXUS_LIMITS_SCHEMA']).read_text())).validate({'version':1,'services':[r,row(s=sample())]})
        for failure in (api(p=None),api(p=proof|{'members':[members[0],members[0]]}),api(h={'retry-after':'90'}),api(h=None)):
            self.assertNotIn('value',failure['windows'][0])
    def test_missing_and_invalid(self):
        for bad in (True,-1,101,float('nan'),float('inf'),'2'):
            self.assertEqual(seats.usage_windows({'five_hour':{'used_percentage':bad}},NOW),{})
        self.assertEqual(seats.usage_windows({'context_window':{'used_percentage':9},'spend_limit':{'used_percentage':1}},NOW),{})
        self.assertEqual(seats.usage_windows({'five_hour':{'used_percentage':2,'resets_at':NOW}},NOW),{})
        s=sample();s['windows'].pop('seven_day')
        self.assertEqual(row(s=s)['windows'][1]['status'],'unavailable')
        self.assertEqual(row()['windows'][0]['reason'],'not_reported')
    @unittest.skipUnless(os.geteuid()==0,'needs isolated Linux synthetic UIDs')
    def test_subprocess_capture_private_acl(self):
        uid,service,other=58001,58002,58003
        def lane(user,run):
            child=os.fork()
            if child==0:
                try:
                    os.setgroups([]);os.setgid(user);os.setuid(user);run();os._exit(0)
                except BaseException:os._exit(17)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child,0)[1]),0)
        with tempfile.TemporaryDirectory(dir='/run') as d:
            base=Path(d);base.chmod(0o711);reports=base/'notices';reports.mkdir()
            os.chown(reports,service,uid);reports.chmod(0o1731)
            profile=SimpleNamespace(connection=A,root=base,config=base/'config')
            data={'session_id':SESSION,'transcript_path':'/must-never-leave','rate_limits':sample()['windows']}
            def holder():
                os.environ['CLAUDE_CONFIG_DIR']=str(profile.config)
                with patch.object(cm,'_read',return_value={'session':SESSION}),patch.object(cm.claude_native,'installed',return_value=True),patch.object(seats,'lease',return_value=doc(A)),patch.object(cm,'_sign_in',return_value=('d'*64,None)),patch.object(cm.time,'time',return_value=NOW):
                    for supplied,code in ((dict(data,session_id=B),1),(data,0)):
                        with patch.object(sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps(supplied).encode()))):
                            if cm._usage_capture(profile)!=code:raise AssertionError()
                    first=cm._usage_read(uid,A)
                    with patch.object(cm.time,'time',return_value=NOW+20),patch.object(sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps(data).encode()))):
                        if cm._usage_capture(profile)!=0 or cm._usage_read(uid,A)!=first:raise AssertionError()

            with patch.object(cm,'REPORTS',reports):
                lane(uid,holder)
                def reader():
                    s=cm._usage_read(uid,A)
                    if s['windows']['five_hour']['used_percentage']!=0 or '/must-never-leave' in json.dumps(s) or B in json.dumps(s):raise AssertionError()
                    if cm._usage_read(uid,B) is not None:raise AssertionError()
                lane(service,reader)
                def denied():
                    if cm._usage_read(uid,A) is not None:raise AssertionError()
                lane(other,denied)
    def test_no_override_of_existing_settings(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);cfg=p/'config';cfg.mkdir();work=p/'work';work.mkdir()
            prof=SimpleNamespace(root=p,work=work,config=cfg,connection=A)
            with patch.object(cm.claude_native,'MANAGED',p/'administrator'):
                opts=cm._usage_options(prof);self.assertEqual(opts[0],'--settings')
                command=json.loads(opts[1])['statusLine']['command']
                self.assertIn(A,command);self.assertIn('quota-statusline',command)
                (cfg/'settings.json').touch();self.assertEqual(cm._usage_options(prof),[])
if __name__=='__main__':unittest.main()
