# SPDX-License-Identifier: AGPL-3.0-only
"""Integration test on a fresh socket-only QA database. No external provider or real credentials."""
import contextlib
import hashlib
import threading
import time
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

def run(api_first,remove_api,real=None):
    native=Native(); web=onboarding.Onboarding(Store())
    b=Broker(Database(socket,'qak9'),real.vault if real else DummyVault())
    worker=real.worker if real else 1001
    if not real:
        b.worker_uids={'nxv-grok':worker}; b.workers={worker:'nxv-grok'}
    assert b.worker_uids['nxv-grok']==worker
    expected={}
    lease_rpc=wire.rpc
    trace=[]
    def offline_rpc(path, data, **options):
        if path.name == 'lease-files.sock':
            if real:
                return lease_rpc(path,data,**options)
            assert data['action'] in ('put','delete')
            return {'written': True} if data['action']=='put' else {'deleted': True}
        assert path.name == 'worker-grok.sock' and options['expect_uid']==worker
        if data['action']=='stop':
            return {'stopped':True}
        ref=b.reader(worker,dict(action='lease',ticket=data['ticket']))['ref']
        assert ref.endswith(':'+data['account_id'])
        if real:
            real.read_own(ref, expected[data['account_id']])
        trace.append((data['action'],data['account_id'],data.get('connection_id')))
        assert b.reader(worker,dict(action='consume',ticket=data['ticket']))=={'released':True}
        assert data['account_id'] not in b.leases
        if real:
            assert not real.lease_path(ref).exists()
        return {'text':'QA'}
    def action(op, **extra):
        return web.invoke(dict(action=op,provider='grok',mode='subscription',access_method='grok_device',**extra))
    shown=b.console(0,{'action':'consent_text'})
    assert hashlib.sha256(shown['text'].encode()).hexdigest()==shown['sha256']
    consent=dict(api_consent=True,consent_version=shown['version'],consent_lang=shown['lang'],
                 consent_sha256=shown['sha256'],actor='unix:1000:fixture')
    def api_connect():
        fixture='qa-only-'+uid()
        account=b.store(dict(action='store',provider='grok',access_method='xai_vault_api',label='QA',
                             credential=fixture,request_id=uid(),**consent))['account_id']
        expected[account]=hashlib.sha256(fixture.encode()).hexdigest()
        assert 'connection_id' not in b.status(dict(action='status',account_id=account))
        with b.db.transaction() as c:
            assert b.connect(c,'grok','xai_vault_api',account,1) is None
        cid=publish_target(account,b)
        # Contract K3 v4 point 7 steps 2 and 4: an unpinned account without a confirmed model needs expected_model;
        # its effective model is the default item of the method's list (2001375), the model the card shows.
        card_model=next(m['id'] for m in b.methods['xai_vault_api']['models'] if m.get('default') is True)
        assert card_model and b.verify(dict(action='verify',account_id=account,expected_generation=1,
                                            request_id=uid(),expected_model=card_model))['state']=='verifying'
        end=time.monotonic()+30
        while True:
            state=b.status(dict(action='status',account_id=account))
            if state['state']!='verifying' or time.monotonic()>=end: break
            time.sleep(.025)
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
    def held(account,cid):
        generation=snapshot(cid)['generation']
        with b.db.transaction() as c:
            row=b.admit(c,cid,generation)
        assert row['account_id']==account
        ticket=b.ticket(row,'work',cid,generation)
        ref=b.reader(worker,dict(action='lease',ticket=ticket))['ref']
        assert account in b.leases and real.lease_path(ref).is_file()
        return ticket,ref

    def check_lease_ended(ticket):
        try: b.reader(worker,dict(action='consume',ticket=ticket))
        except wire.Refused as exc: assert exc.code=='not_found'
        else: raise AssertionError('ended lease still present')

    def isolate_api_accounts(a,k,d):
        other,oc=api_connect()
        ds,other_before=snapshot(d),snapshot(oc)
        assert a!=other and k!=oc and snapshot(k)['agent_id']!=other_before['agent_id']
        at,ar=held(a,k)
        # Keep the actual broker deadline and exercise its housekeeping loop.
        stop=threading.Event()
        monitor=threading.Thread(target=b.housekeeping,args=(stop,),daemon=True)
        monitor.start()
        try:
            end=time.monotonic()+20
            while time.monotonic()<end:
                with b.guard:
                    if a not in b.leases: break
                time.sleep(.1)
            assert a not in b.leases and not real.lease_path(ar).exists()
        finally:
            stop.set(); monitor.join(5)
        check_lease_ended(at)
        assert not monitor.is_alive() and b.drop_ticket(at)
        api_adm(other,oc)
        # Remove B with both leases present. A's file and selected device survive.
        at,ar=held(a,k); bt,br=held(other,oc)
        assert ar!=br and len(b.leases)==2
        api_remove(other)
        assert other not in b.leases and not real.lease_path(br).exists()
        check_lease_ended(bt)
        assert a in b.leases and real.lease_path(ar).is_file()
        with b.db.transaction() as c:
            try: b.admit(c,oc,other_before['generation'])
            except wire.Refused: pass
            else: raise AssertionError('removed account admitted')
        with tx('root') as c:
            c.execute('SELECT state FROM k9_account WHERE account_id=%s',(other,))
            assert c.fetchone()['state']=='removed'
        real.read_own(ar,expected[a])
        assert b.reader(worker,dict(action='consume',ticket=at))=={'released':True}
        assert b.drop_ticket(at) and b.drop_ticket(bt)
        assert not b.leases and not any(wire.LEASES.iterdir()) and snapshot(d)==ds
        api_adm(a,k)
        print('PASS two xAI API accounts, lease expiry and revocation, surviving work and device; final leases=0, files=0')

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
        if real and api_first and remove_api:
            isolate_api_accounts(a,k,d)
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
    assert not b.leases and not b.tickets and not b.redeemed
    if real: assert not any(wire.LEASES.iterdir())
    print('PASS add '+('API/device' if api_first else 'device/API')+' remove '+('API/device' if remove_api else 'device/API')+'; identities, profiles, billing, history, surviving selection')

if __name__=='__main__':
    path=Path(sys.argv[1])
    if not path.is_socket() or not (path.parent/'.xai-lifecycle-disposable').is_file():
        raise SystemExit('Use the disposable database runner.')
    socket=str(path)
    with tx('root') as c:
        c.execute('SELECT @@skip_networking AS offline')
        assert c.fetchone()['offline']==1
        sql=Path(__file__).resolve().parents[1]/'foundation'/'xai-account-lifecycle.sql'
        c.execute("SELECT file_name,sha256,state FROM schema_migration WHERE unit_id='0077'")
        unit=c.fetchone()
        assert unit==dict(file_name=sql.name,sha256=hashlib.sha256(sql.read_bytes()).hexdigest(),state='applied')
        print('registered 0077 applied, sha256='+unit['sha256'])
        for name,role in [('qaowner','nexus_owner_console'),('qak9','nexus_k9')]:
            c.execute("CREATE USER %s@localhost",(name,))
            c.execute('GRANT '+role+' TO %s@localhost',(name,))
            c.execute('SET DEFAULT ROLE '+role+' FOR %s@localhost',(name,))
    scope=contextlib.nullcontext(None)
    if len(sys.argv)>2:
        if len(sys.argv)!=4 or sys.argv[2]!='--real-k9': raise SystemExit('invalid QA arguments')
        from xai_k9_fixture import real_k9
        scope=real_k9(Path(sys.argv[3]),path.parent)
    with scope as real:
        for api_first in (True,False):
            for remove_api in (True,False):
                run(api_first,remove_api,real)
