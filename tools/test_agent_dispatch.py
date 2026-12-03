# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Private Unix-socket MariaDB, real control/DB code, synthetic native observations. No provider traffic."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
F=ROOT/"foundation"
sys.path.insert(0,str(F))


def client(sock):
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    from owner_setup import OwnerSetup,SetupConflict
    import agent_dispatch
    import manager_bootstrap
    import threading
    import agent_readiness
    import onboarding
    import owner_setup

    store=OwnerStore(sock)
    from risk_consent import Consent,unix_actor
    consent=Consent(F/'START.md',store)
    principal=unix_actor(os.getuid())
    initial=consent.snapshot(principal)
    consent.decide(principal,dict(version=initial['version'],sequence=initial['sequence'],decision='accept'))
    ob=Onboarding(store)
    setup=OwnerSetup(store)
    # A model-list/login or a reply predating the binding cannot be reused.
    for provider,method in agent_dispatch.PROBED_API_METHODS.items():
        for action,bound,expected in [('login',True,False),('connect',False,False),('connect',True,True)]:
            session=agent_dispatch.Session('api',method,str(uuid4()),bound)
            agent_dispatch.AgentDispatch.confirm(provider,session,action)
            assert bool(session.last_reply)==expected
    generation=[]
    usage=[20]
    sent=[]
    in_provider=threading.Event()
    finish_provider=threading.Event()
    read_states=owner_setup.provider_states
    local_ready=[False]
    def collect(provider,mode,**kw):
        generation.append(kw["connection_generation"])
        return dict(binding=dict(provider_key=provider,mode=mode,**kw),status="observed",observed_at=int(time.time()),
                    windows=[dict(window_minutes=m,used_percent=usage[0]) for m in (300,10080)])
    def begin():
        local_ready[0]=True
        return {"code":"fixture"}
    def plan(brief,mode):
        sent.append(brief)
        in_provider.set()
        assert finish_provider.wait(8)
        return "synthetic reply"
    slot={"provider_key":"codex","app_installed":True,"modes":["subscription"],
          "access":{"methods":[{"id":"chatgpt_device","nexus_mode":"subscription","flow":"device","app_installed":True}]}}
    with ExitStack() as stack:
        def mock(obj,key,**kw): return stack.enter_context(patch.object(obj,key,**kw))
        mock(onboarding,'catalogue',return_value=[slot])
        mock(owner_setup,'catalogue',return_value=[slot])
        mock(owner_setup,'provider_states',return_value={'codex':'unknown'})
        mock(onboarding,'application',return_value=('Codex',True,['subscription']))
        mock(ob,'ready',side_effect=lambda *_:local_ready[0])
        mock(onboarding.codex_adapter,'login_state',side_effect=lambda:'ready' if local_ready[0] else 'idle')
        mock(onboarding.codex_adapter,'begin',side_effect=begin)
        mock(onboarding.codex_adapter,'disconnect',side_effect=lambda *_:local_ready.__setitem__(0,False))
        native=mock(onboarding.codex_adapter,'plan',side_effect=plan)
        mock(agent_dispatch,'collect',side_effect=collect)
        def action(step,n,**kw):
            return dict(request_id=str(uuid4()),expected_revision=n,step=step,**kw)
        def auth(action):
            return ob.invoke(dict(action=action,provider='codex',mode='subscription',access_method='chatgpt_device'))
        ob.dispatch.restart()
        assert ob.roster()=={"agents":[]}
        count=action('manager_count',0,value=1);setup.change(count)
        assert ob.roster()=={"agents":[]}
        auth('login')  # personal login is possible before roster confirmation
        assert ob.roster()=={"agents":[]}
        seat=action('manager_slot',1,value=1,provider='codex');setup.change(seat);setup.change(seat)
        row=ob.roster()['agents'];assert len(row)==1 and row[0]["eligible"] and len(row[0]["limits"])==2,row
        assert len(set(generation))==1
        setup.change(action('nodes',2,value=1));setup.change(action('path',3,value='migration'))
        with store.cursor() as cur: public=manager_bootstrap.read(cur)
        assert not sent
        assign=dict(action='assign',provider='codex',mode='subscription',access_method='chatgpt_device',send_brief=True,
                    request_id=str(uuid4()),brief_digest=public['digest'])
        rid=assign['request_id']
        usage[0]=100;ob.dispatch.sessions['codex'].checked=0
        try: ob.invoke(assign)
        except SetupConflict: pass
        else: raise AssertionError('dispatch despite exhausted window')
        assert not sent
        # Public brief only; a stale/unknown reading causes no substitute provider call.
        usage[0]=0;ob.dispatch.sessions['codex'].checked=0
        # Force the quota to change after the accepted request, before the worker calls plan.
        original_require=ob.dispatch.require
        check_count=0
        def close_at_delivery(*args,**kwargs):
            nonlocal check_count
            check_count+=1
            if check_count==2:usage[0]=100
            return original_require(*args,**kwargs)
        with patch.object(ob.dispatch,'require',side_effect=close_at_delivery):
            assert ob.invoke(assign)=={'request_id':rid}
            for _ in range(100):
                if 'codex' not in ob.active:break
                time.sleep(.025)
        assert not sent and check_count==2
        assert ob.status()['attempts'][-1]['status']=='not_sent'
        from chat_goal import ChatGoal
        assert ChatGoal(ob).snapshot()['work_phase']=='not_sent'
        usage[0]=10
        assign=dict(assign,request_id=str(uuid4()),retry_of=rid)
        rid=assign['request_id']
        assert ob.invoke(assign)=={'request_id':rid}
        assert in_provider.wait(5)
        try:
            # Read separately while the native plan is in flight: no owner overlay.
            with store.cursor() as cur:
                row=agent_readiness.roster(cur)['agents'][0]
                assert not row['dispatchable'] and 'busy' in row['reasons'],row
            assert ob.roster()['agents'][0]['state']=='busy'
        finally:
            finish_provider.set()
        for _ in range(100):
            if 'codex' not in ob.active: break
            time.sleep(.025)
        assert sent==[public['brief']]
        with store.cursor() as cur:
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'");thread=cur.fetchone()['id']
        # A stray worker or replay of a completed attempt cannot invoke the native application.
        ob.deliver('codex','subscription','chatgpt_device',rid,public['brief'],thread,generation[-1])
        assert sent==[public['brief']]
        assert ob.invoke(assign)=={'request_id':rid} and len(sent)==1
        auth('disconnect')
        assert not ob.roster()['agents'][0]['eligible']
        auth('login')
        assert ob.roster()['agents'][0]['eligible'] and len(set(generation))==2
        with store.cursor() as cur:
            cur.execute("UPDATE owner_migration_attempt SET status='uncertain' WHERE request_id=%s",(rid,))
        retry=dict(assign,request_id=str(uuid4()),retry_of=rid)
        try: ob.invoke(retry)
        except SetupConflict: pass
        else: raise AssertionError('cross-generation retry was accepted')
        assert native.call_count==1
        # Fresh process has no claim on a previous credential and invalidates its generation.
        fresh=Onboarding(store);fresh.dispatch.restart()
        assert fresh.roster()['agents'][0]['eligible'] is False
        personal=dict(provider='codex',mode='subscription',access_method='chatgpt_device')
        assert fresh.invoke(dict(personal,action='status')) == dict(provider='codex',mode='subscription',
            ready=False,login_state='reconnect_required',account_verified=True)
        with patch.object(onboarding.codex_adapter,'ready',return_value=False):
            assert read_states([slot],fresh.dispatch)=={'codex':'unknown'}
        assert setup.snapshot()['manager_providers']==['codex']
        fresh.invoke(dict(personal,action='disconnect'))
        assert fresh.invoke(dict(personal,action='status'))['login_state']=='idle'
        fresh.invoke(dict(personal,action='login'))
        assert fresh.invoke(dict(personal,action='status'))['ready'] is True
        assert read_states([slot],fresh.dispatch)=={'codex':'ready'}
        with store.cursor() as cur:
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'");thread=cur.fetchone()['id']
        store.change(dict(action='message',thread=thread,request_id=str(uuid4()),body='local note'))
        assert native.call_count==1
    current=consent.snapshot(principal)
    consent.decide(principal,dict(version=current['version'],sequence=current['sequence'],decision='decline'))
    print('PASS empty bootstrap, slot replay, login before selection, independent quota windows, exhausted gate, fixed brief, replay, rotation, retry denial, restart, local note')


def http_check(sock):
    import http.client
    import http.server
    import json
    import queue
    import secrets
    import threading
    import nexus
    token=secrets.token_urlsafe(32)
    started=queue.Queue()
    class Server(http.server.ThreadingHTTPServer):
        def serve_forever(self):
            started.put(self)
            return super().serve_forever(.01)
    class Paired:
        def __init__(self,*args):pass
        def close(self):pass
        def valid(self,key):return key==token
        def uid(self,key):return os.getuid() if self.valid(key) else None
    with patch.object(nexus,'ThreadingHTTPServer',Server),patch.object(nexus,'OwnerAccess',Paired),patch.object(
            sys,'argv',['nexus','--mariadb-socket',sock,'--owner-socket','fixture','--no-browser']):
        worker=threading.Thread(target=nexus.main,daemon=True);worker.start()
        server=started.get(timeout=5)
        def request(path,key=None,body=None):
            client=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            try:
                headers={'Content-Type':'application/json'}
                if key:headers['X-Nexus-Key']=key
                client.request('POST' if body is not None else 'GET',path,json.dumps(body) if body is not None else None,headers)
                r=client.getresponse();return r.status,json.loads(r.read())
            finally:client.close()
        try:
            assert request('/agent-readiness')[0]==403
            assert request('/agent-readiness',token)==(403,{'error':'risk_consent_required'})
            status,terms=request('/consent',token);assert status==200
            assert request('/consent',token,dict(version=terms['version'],sequence=terms['sequence'],decision='accept'))[0]==200
            status,body=request('/agent-readiness',token)
            assert status==200 and len(body['agents'])==1 and not body['agents'][0]['eligible']
            assert 'connection_id' not in body['agents'][0] and 'seat_id' not in body['agents'][0]
            print('PASS HTTP denies unpaired and pre-consent requests; scoped owner sees minimized roster after consent')
        finally:server.shutdown();worker.join(5)


def exercise(prefix):
    env=dict(os.environ,LD_LIBRARY_PATH=str(prefix/'lib/x86_64-linux-gnu'),
             PYTHONPATH=os.pathsep.join((str(F),str(prefix/'lib/python3/dist-packages'))))
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp);base.chmod(0o755)
        sock=base/'db.sock'
        flags=['--no-defaults','--basedir='+str(prefix),'--datadir='+str(base/'db')]
        with (base/'log').open('wb') as log:
            subprocess.run([prefix/'bin/mariadb-install-db',*flags,'--force','--skip-test-db'],env=env,stdout=log,stderr=log,check=True)
            server=subprocess.Popen([prefix/'sbin/mariadbd',*flags,'--skip-networking','--user=root','--socket='+str(sock),'--pid-file='+str(base/'pid')],env=env,stdout=log,stderr=log)
            try:
                for _ in range(120):
                    if sock.is_socket():break
                    time.sleep(.1)
                def sql(text):subprocess.run([prefix/'bin/mariadb','--no-defaults','--socket='+str(sock),'--user=root'],input=text,text=True,env=env,check=True,stdout=subprocess.DEVNULL)
                import re
                import json
                names=[u['file'] for u in json.loads((F/'schema-migrations.json').read_text())['units'] if u['kind']=='baseline']
                for name in dict.fromkeys(names+['agent-readiness.sql']): sql((F/name).read_text())
                sql("CREATE USER nobody@localhost IDENTIFIED VIA unix_socket; GRANT nexus_owner_console TO nobody@localhost; SET DEFAULT ROLE nexus_owner_console FOR nobody@localhost;")
                sql("USE nexus; INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal) SELECT 1,UUID(),owner_id,'unix:65534:nobody' FROM owner_thread WHERE thread_key='first'")
                subprocess.run(['runuser','-u','nobody','--','env','LD_LIBRARY_PATH='+env['LD_LIBRARY_PATH'],'PYTHONPATH='+env['PYTHONPATH'],'/usr/bin/python3','-B',__file__,'--client',str(sock)],check=True)
            finally: server.terminate();server.wait(10)


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('--client');args.add_argument('--mariadb-prefix',type=Path,default=Path('/usr'))
    opts=args.parse_args()
    if opts.client:
        client(opts.client)
        http_check(opts.client)
    else:
        exercise(opts.mariadb_prefix)
