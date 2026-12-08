# SPDX-License-Identifier: AGPL-3.0-only
"""Integration test on a fresh socket-only QA database. No external provider or real credentials."""
import contextlib
from pathlib import Path
import sys
import uuid
from unittest.mock import patch

import pymysql
from pymysql.cursors import DictCursor

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
from k9_broker import Broker, Database
import k9_protocol as wire
import onboarding

def uid():
    return str(uuid.uuid4())

socket = None
def connect(user):
    return pymysql.connect(unix_socket=socket, user=user, database='nexus', cursorclass=DictCursor)

@contextlib.contextmanager
def tx(user):
    with connect(user) as db, db.cursor() as c:
        if user == 'qaowner':
            c.execute('SET ROLE nexus_owner_console')
        yield c
        db.commit()

class Store:
    def cursor(self):
        return tx('qaowner')
    def provider_lock(self, name):
        return contextlib.nullcontext()

class DummyVault:
    cluster_id = uid()
    def __init__(self):
        self.items = {}
    def ready(self):
        pass
    def state(self):
        return 'ready'
    def versions(self, ref):
        n = self.items.get(ref, 0)
        return n, {str(n): {'destroyed': False}} if n else {}
    def write(self, ref, ignored_synthetic_value, version):
        assert self.items.get(ref,0) == version
        self.items[ref] = version + 1
        return version + 1
    def remove(self, ref):
        self.items.pop(ref)
    def prune(self, ref, version):
        pass
    def issue(self, method, account):
        assert method == 'xai_vault_api'
        return 'qa-only'

class Native:
    def __init__(self):
        self.cid = None
    def begin(self,cid):
        assert self.cid in (None,cid)
        self.cid = cid
        return {}
    def status(self):
        return {'ready': bool(self.cid), 'login_state': 'ready' if self.cid else 'idle'}
    def disconnect(self):
        self.cid = None

def publish_target(account,broker):
    # This is the identity owner's boundary, simulated only inside this QA DB.
    # No application path is allowed to insert this identity or its permissions.
    with tx('root') as c:
        c.execute("""SELECT p.id,t.owner_id,a.primary_device_id,k.secret_ref FROM provider p
            JOIN readiness_personal_slot ps ON ps.provider_id=p.id JOIN agent a ON a.id=ps.agent_id
            JOIN owner_thread t ON t.owner_id=a.owner_person_id AND t.thread_key='first'
            JOIN k9_account k ON k.account_id=%s WHERE p.provider_key='grok'""", (account,))
        r=c.fetchone(); p,o,d=r['id'],r['owner_id'],r['primary_device_id']
        c.execute("""INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,
                   source,owner_person_id,created_by) VALUES(UUID(),%s,'QA','QA','usage','QA','qa',%s,'qa')""",(p,o))
        sub=c.lastrowid
        c.execute("""INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,primary_device_id,source,
                   owner_person_id,created_by) VALUES(UUID(),%s,%s,'xai_vault_api','active',%s,'qa',%s,'qa')""",(sub,p,d,o))
        seat=c.lastrowid
        c.execute("""INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,primary_device_id,status,
                   source,owner_person_id,created_by) VALUES(UUID(),'QA','lead','other',%s,%s,'active','qa',%s,'qa')""",(seat,d,o))
        agent=c.lastrowid
        c.execute("""INSERT INTO app_client(device_id,product,os_user,agent_id,owner_person_id,source,created_by)
                   VALUES(%s,'xai_vault_api',%s,%s,%s,'qa','qa')""", (d,account,agent,o))
        app=c.lastrowid
        cid=uid()
        c.execute("""INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,
                   access_method,required_windows,quota_policy) VALUES(%s,%s,%s,%s,'qak9','api','xai_vault_api','credits','numeric')""",
                   (cid,agent,seat,app))
        c.execute('INSERT INTO readiness_selected VALUES(%s,%s)',(agent,cid))
        c.execute("""INSERT INTO identity(identity_key,agent_id,gateway,trust_level_code,auth_method,secret_ref,state,
            approved_by,approved_at,source,owner_person_id,created_by) VALUES(UUID(),%s,'none','D4','vault_helper',
            %s,'active','qa',CURRENT_TIMESTAMP(3),'qa',%s,'qa')""",(agent,r['secret_ref'],o))
        ident=c.lastrowid
    with broker.db.transaction() as c:
        assert broker.connect(c,'grok','xai_vault_api',account,1) is None
    with tx('root') as c:
        c.execute("""INSERT INTO xai_k9_account_binding
             (account_id,account_generation,identity_id,connection_id,connection_generation,consent_request_id)
             SELECT %s,1,%s,rc.connection_id,rc.generation,cc.request_id FROM readiness_connection rc
             JOIN k9_consent cc ON cc.account_id=%s AND cc.generation=1 WHERE rc.connection_id=%s""",
             (account,ident,account,cid))
        return cid

def snapshot(cid):
    with tx('root') as c:
        c.execute("""SELECT rc.connection_id,rc.generation,rc.access_method,rc.agent_id,rc.app_id,rc.seat_id,
                     sub.billing_kind,sel.connection_id AS selected FROM readiness_connection rc JOIN seat s ON s.id=rc.seat_id
                     JOIN subscription sub ON sub.id=s.subscription_id LEFT JOIN readiness_selected sel ON sel.agent_id=rc.agent_id
                     WHERE rc.connection_id=%s""",(cid,))
        return c.fetchone()

def run(api_first,remove_api):
    native=Native(); web=onboarding.Onboarding(Store())
    b=Broker(Database(socket,'qak9'),DummyVault()); b.worker_uids={'nxv-grok':1001}; b.workers={1001:'nxv-grok'}
    trace=[]
    def offline_rpc(path, data, **options):
        if path.name == 'lease-files.sock':
            return {'written': True} if data['action']=='put' else {'released': True}
        assert path.name == 'worker-grok.sock' and options['expect_uid']==1001
        if data['action']=='stop':
            return {'stopped':True}
        ref=b.reader(1001,dict(action='lease',ticket=data['ticket']))['ref']
        assert ref.endswith(':'+data['account_id'])
        trace.append((data['action'],data['account_id'],data.get('connection_id')))
        b.reader(1001,dict(action='consume',ticket=data['ticket']))
        return {'text':'QA'}
    def action(op, **extra):
        return web.invoke(dict(action=op,provider='grok',mode='subscription',access_method='grok_device',**extra))
    consent=dict(api_consent=True,consent_version='qa.1',consent_lang='sk',actor='unix:1000:fixture')
    def api_connect():
        account=b.store(dict(action='store',provider='grok',access_method='xai_vault_api',label='QA',
                             credential='qa-fixture-value',request_id=uid(),**consent))['account_id']
        assert 'connection_id' not in b.status(dict(action='status',account_id=account))
        with b.db.transaction() as c:
            assert b.connect(c,'grok','xai_vault_api',account,1) is None
        cid=publish_target(account,b)
        with patch('threading.Thread.start',lambda thread: thread.run()):
            assert b.verify(dict(action='verify',account_id=account,expected_generation=1,request_id=uid()))['state']=='verifying'
        state=b.status(dict(action='status',account_id=account))
        assert state['state']=='ready' and state['connection_id']==cid
        assert trace[-1]==('probe',account,None)
        return account,cid
    def api_adm(account,cid):
        with b.db.transaction() as c:
            assert b.admit(c,cid,snapshot(cid)['generation'])['account_id']==account
        assert b.work(dict(action='work',connection_id=cid,generation=snapshot(cid)['generation'],
                           model='',prompt='QA'))=={'text':'QA'}
        assert trace[-1]==('work',account,cid)
    def api_remove(account,generation=1):
        assert b.remove(dict(action='remove',account_id=account,expected_generation=generation,
                             request_id=uid(),confirm=True))['state']=='removed'
    slot={'provider_key':'grok','app_installed':True,'modes':['subscription'],
          'access':{'methods':[{'id':'grok_device','nexus_mode':'subscription','flow':'device','app_installed':True}]}}
    with patch.object(onboarding,'catalogue',return_value=[slot]),patch.dict(onboarding.SUBSCRIPTION_APPS,grok=native),patch.object(wire,'rpc',offline_rpc):
        if api_first:
            a,k=api_connect(); original=snapshot(k); d=action('login')['connection_id']; assert original==snapshot(k)
        else:
            d=action('login')['connection_id']; original=snapshot(d); a,k=api_connect(); assert original==snapshot(d)
        ds,ks=snapshot(d),snapshot(k)
        assert ds['billing_kind']=='subscription' and ks['billing_kind']=='usage'
        assert all(ds[f]!=ks[f] for f in ('connection_id','generation','agent_id','app_id','seat_id'))
        assert ds['selected']==d and ks['selected']==k
        assert action('login')['connection_id']==d and action('status')['connection_id']==d
        try: action('disconnect',connection_id=k)
        except ValueError as exc: assert 'agent_connection_changed' in str(exc)
        else: raise AssertionError('stale device action accepted')
        api_adm(a,k)
        if remove_api:
            # Rotation never inherits work authorization or reuses the old selection.
            rot=b.rotate(dict(action='rotate',account_id=a,expected_generation=1,request_id=uid(),
                              credential='replacement-qa-fixture',**consent))
            assert rot['generation']==2 and 'connection_id' not in b.status(dict(action='status',account_id=a))
            assert snapshot(d)==ds and native.cid==d
            api_remove(a,2); assert snapshot(d)==ds and action('status')['ready'] and native.cid==d
            action('disconnect',connection_id=d)
        else:
            action('disconnect',connection_id=d); assert snapshot(k)==ks and native.cid is None
            api_adm(a,k); api_remove(a)
        assert snapshot(d)['selected']!=d
        with b.db.transaction() as c:
            try: b.admit(c,k,ks['generation'])
            except wire.Refused: pass
            else: raise AssertionError('removed API admitted')
        assert snapshot(d)['generation']==ds['generation'] and snapshot(k)['generation']==ks['generation']
        with tx('root') as c:
            c.execute("""SELECT b.account_id,c.access_method FROM k9_connection b JOIN readiness_connection c
                         ON c.connection_id=b.connection_id WHERE b.connection_id=%s""",(k,))
            assert c.fetchone()=={'account_id':a,'access_method':'xai_vault_api'}
    print('PASS add '+('API/device' if api_first else 'device/API')+' remove '+('API/device' if remove_api else 'device/API')+'; identities, profiles, billing, history, surviving selection')

if __name__=='__main__':
    path=Path(sys.argv[1])
    if not path.is_socket() or not (path.parent/'.xai-lifecycle-disposable').is_file():
        raise SystemExit('Use the disposable database runner.')
    socket=str(path)
    with tx('root') as c:
        c.execute('SELECT @@skip_networking AS offline')
        assert c.fetchone()['offline']==1
        for name,role in [('qaowner','nexus_owner_console'),('qak9','nexus_k9')]:
            c.execute("CREATE USER %s@localhost",(name,))
            c.execute('GRANT '+role+' TO %s@localhost',(name,))
            c.execute('SET DEFAULT ROLE '+role+' FOR %s@localhost',(name,))
    for api_first in (True,False):
        for remove_api in (True,False):
            run(api_first,remove_api)
