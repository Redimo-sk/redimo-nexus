# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R352. Isolated MariaDB and Linux paths. No credentials, real accounts or native login."""
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
import os, stat, sys, subprocess

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import codex_personal as personal
import codex_enrollment as enrollment
from onboarding import Onboarding
from owner_setup import OwnerSetup, provider_states
from maria_owner import OwnerStore
from l0_catalog import selected_local_connections

def run_owner(sock,volume):
    uid=os.getuid()
    store=OwnerStore(sock)
    assert uid==65534 and store.schema_status()["state"]=="ok"
    ob=Onboarding(store)
    setup=OwnerSetup(store)
    def step(step,n,**kw):
        with patch('owner_setup.provider_states',return_value={}):
            setup.change(dict(step=step,expected_revision=n,request_id=str(uuid4()),**kw))
    def ref(action,**kw):
        return enrollment.route(ob,uid,dict(action=action,**kw))
    def enroll():
        rc,state=ref("enroll",request_id=str(uuid4()),confirm=True)
        assert rc==200 and state["native_status"]=="unverified"
        return state
    def status(state):
        return ref("status",generation=state["generation"])
    def path(state):
        return volume/str(uid)/state["generation"]/state["profile_id"]
    def binding():
        with store.cursor() as cur:
            return selected_local_connections(cur).get("codex")
    def sqlone(query,args=()):
        with store.cursor() as cur:
            cur.execute(query,args);return cur.fetchone()
    a,b=enroll(),enroll()
    assert a['generation']!=b['generation'] and a['profile_id']!=b['profile_id']
    pa,pb=path(a),path(b)
    for folder,label in ((pa,b'A'),(pb,b'B')):
        folder.parent.mkdir(mode=0o700);folder.mkdir(mode=0o700)
        (folder/'marker').write_bytes(label)
    def stable_b():
        return [(p.stat().st_dev,p.stat().st_ino,p.stat().st_uid,stat.S_IMODE(p.stat().st_mode)) for p in
                (pb.parent,pb,pb/'marker')],(pb/'marker').read_bytes()
    b0=stable_b()
    calls=[]
    def cli(cmd,*,cwd,env,**kwargs):
        assert cmd[-2:]==['login','status'] and 'cli_auth_credentials_store="file"' in cmd
        assert env['CODEX_HOME']==env['HOME'] and 'OPENAI_API_KEY' not in env
        dest=Path(env['HOME'])
        assert dest in (pa,pb)
        calls.append((dest,(dest/'marker').read_bytes()))
        return subprocess.CompletedProcess(cmd,1,b'',b'')
    def controller(owner,op,*,generation,profile):
        assert owner==uid and op=='codex-profile-status'
        try: answer=personal.run('status',generation,profile)
        except (ValueError,OSError): answer='unverified'
        return dict(ok=True,state=answer)
    with patch.object(personal,'VOLUME',volume),patch.object(personal.codex_adapter,'available',return_value=True),patch.object(
        personal.subprocess,'run',side_effect=cli),patch.object(enrollment.ControllerClient,'request',side_effect=controller):
        assert status(a)==(200,a) and status(b)==(200,b) and calls==[(pa,b'A'),(pb,b'B')]
        pa.chmod(0o750)
        assert status(a)==(200,a) and len(calls)==2
        pa.chmod(0o700)
        orig=pa.with_name('original')
        pa.rename(orig);pa.symlink_to(pb,target_is_directory=True)
        assert status(a)==(200,a) and len(calls)==2
        pa.unlink();orig.rename(pa)
        with patch.object(personal,'VOLUME',volume/'missing'):
            assert status(a)==(200,a) and len(calls)==2
        wrong_owner=volume/'wrong'/str(uid)
        assert wrong_owner.stat().st_uid==0
        with patch.object(personal,'VOLUME',volume/'wrong'):
            assert status(a)==(200,a) and len(calls)==2
        payload=dict(action='status',generation=a['generation'],profile=b['profile_id'])
        assert enrollment.route(ob,uid,payload)[0]==422 and len(calls)==2
        assert not enrollment.permitted_launch(store,uid,a['generation'],b['profile_id'],'login')
        assert enrollment.route(ob,uid+1,dict(action='status',generation=a['generation']))[0]==404
        assert not enrollment.permitted_launch(store,uid,a['generation'],a['profile_id'],'invalid')
        # A concurrent replacement during a mock observation is never promoted.
        def replaced(cmd,**kw):
            pa.rename(orig);pa.mkdir(mode=0o700)
            return subprocess.CompletedProcess(cmd,0,b'Logged in using ChatGPT\n',b'')
        with patch.object(personal.subprocess,'run',side_effect=replaced):
            assert status(a)==(200,a)
        pa.rmdir();orig.rename(pa)
        step('manager_count',0,value=1);step('manager_slot',1,value=1,provider='codex')
        step('nodes',2,value=1);step('path',3,value='migration')
        cid=str(uuid4())
        assert sqlone("CALL readiness_personal_transition('codex','subscription','chatgpt_device',%s)",(cid,))['bound']==1
        sqlone("CALL readiness_local_report('codex','subscription','chatgpt_device',%s,UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)",(cid,))
        def observed():
            return sqlone("SELECT identity_ok,authenticated,availability,measured_at,received_at FROM owner_readiness_scope WHERE connection_id=%s LIMIT 1",(cid,))
        prior=observed();assert prior['authenticated']==1 and prior['availability']=='ready'
        before=binding();assert before and before['connection_id']==cid
        for _ in range(2):
            ob=Onboarding(store);ob.dispatch.restart()
            now=observed()
            assert now['authenticated']==0 and not now['identity_ok'] and now['availability']=='offline'
            assert (prior['measured_at'],prior['received_at'])==(now['measured_at'],now['received_at'])
            assert binding()==before
            assert not ob.roster()['agents'][0]['eligible']
        slot={'provider_key':'codex','app_installed':True,'modes':['subscription'],
              'access':{'methods':[{'id':'chatgpt_device','nexus_mode':'subscription','app_installed':True,'flow':'device'}]}}
        opts=dict(provider='codex',mode='subscription',access_method='chatgpt_device')
        with patch('onboarding.catalogue',return_value=[slot]),patch('codex_adapter.begin',side_effect=AssertionError),patch(
            'codex_adapter.login_state',side_effect=AssertionError),patch('codex_adapter.disconnect',side_effect=AssertionError):
            for op in ('login','status','disconnect'):
                old=ob.invoke(dict(opts,action=op))
                assert old['native_status']=='unverified' and old['profile_endpoint']=='/codex-profile' and not old['ready']
            assert provider_states([slot])=={'codex':'unknown'} and binding()==before
            assert not ob.invoke(dict(opts,action='disconnect',connection_id=str(uuid4())))['removed']
            assert binding()==before
            assert ob.invoke(dict(opts,action='disconnect',connection_id=cid))['removed']
            assert binding() is None
            ob.dispatch.restart()
            assert binding() is None
        assert ref('withdraw',generation=a['generation'],confirm=True)[1]['enrollment']=='withdrawn'
        assert status(a)[1]['enrollment']=='withdrawn'
        assert not enrollment.permitted_launch(store,uid,a['generation'],a['profile_id'],'login')
        assert enrollment.permitted_launch(store,uid,b['generation'],b['profile_id'],'login')
        assert status(b)==(200,b) and calls==[(pa,b'A'),(pb,b'B'),(pb,b'B')]
        assert stable_b()==b0 and (pa/'marker').read_bytes()==b'A'
    print('PASS R352 isolated: A/B canonical paths and markers, UID/mode/inode, wrong owner/mode, substitution, absent volume, crossed/withdrawn identity, unchanged B, twice suspended DB selection, exact revoke, no resurrection or native call.')

if __name__=='__main__':
    if sys.argv[1]=='owner':
        run_owner(sys.argv[2],Path(sys.argv[3]))
    else:
        # Only from the private namespace created by test-manager-bootstrap.sh.
        assert os.geteuid()==0 and Path('/proc/self/ns/mnt').stat().st_ino!=Path('/proc/1/ns/mnt').stat().st_ino
        sock=sys.argv[1]
        volume=Path(sys.argv[2]); uid=65534
        sub=volume/str(uid);sub.mkdir(mode=0o700);os.chown(sub,uid,uid)
        wrong=volume/'wrong';wrong.mkdir(mode=0o711)
        # Install only the wrong-owner scope; any request below it must stop before native invocation.
        scope=wrong/str(uid);scope.mkdir(mode=0o711)
        client=[os.environ['B']+'/bin/mariadb','--no-defaults','--socket='+sock,'-Ns','nexus']
        def sql(query):return subprocess.check_output(client,input=query,text=True).strip()
        sql("INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal) SELECT 1,UUID(),owner_id,'unix:65534:nobody' FROM owner_thread WHERE thread_key='first'")
        subprocess.run(['runuser','-u','nobody','--',sys.executable,'-B',__file__,'owner',sock,str(volume)],check=True)
        sel=sql("SELECT COUNT(*) FROM readiness_selected s JOIN readiness_connection c USING(connection_id) WHERE c.access_method='chatgpt_device'")
        state=sql("SELECT CONCAT(r.authenticated,':',r.availability,':',app.auth_state) FROM readiness_report r JOIN readiness_connection c USING(connection_id) JOIN app_client app ON app.id=c.app_id WHERE c.access_method='chatgpt_device'")
        assert sel=='0' and state=='0:offline:unknown',(sel,state)
        print('PASS SQL readback: no selected readiness after explicit revoke and latest report inactive.')
        as_owner=['runuser','-u','nobody','--',*client]
        def own(query): return subprocess.check_output(as_owner,input=query,text=True).strip()
        cid=str(uuid4())
        assert own(f"CALL readiness_personal_transition('codex','subscription','chatgpt_device','{cid}')")=='1'
        def newlease(target):
            lease=str(uuid4())
            sql(f"""INSERT INTO mcp_launch_lease(lease_uuid,login_name,agent_id,seat_id,connection_id,generation,thread_id,epoch,state,issued_at,attach_by)
                 SELECT '{lease}','nobody',agent_id,seat_id,connection_id,generation,(SELECT id FROM owner_thread WHERE thread_key='first'),1,'issued',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6)+INTERVAL 1 MINUTE
                 FROM readiness_connection WHERE connection_id='{target}'""")
            return lease
        other=sql(f"SELECT connection_id FROM readiness_connection WHERE access_method='chatgpt_device' AND connection_id<>'{cid}'")
        l1,l2=newlease(cid),newlease(other)
        def leases():
            return [sql(f"SELECT state FROM mcp_launch_lease WHERE lease_uuid='{key}'") for key in (l1,l2)]
        seat=f"SELECT seat_id FROM readiness_connection WHERE connection_id='{cid}'"
        sql(f"UPDATE seat SET valid_from=CURRENT_TIMESTAMP-INTERVAL 2 DAY, valid_to=CURRENT_TIMESTAMP-INTERVAL 1 DAY WHERE id=({seat})")
        def expiry(): return sql(f"SELECT valid_to FROM seat WHERE id=({seat}) AND valid_to<CURRENT_TIMESTAMP(3)")
        expired=expiry();assert expired
        assert sql(f"CALL owner_codex_readiness('suspend','{cid}')")=='0' and leases()==['issued','issued']
        assert own(f"CALL owner_codex_readiness('suspend','{cid}')")=='1'
        assert leases()==['revoked','issued'] and expiry()==expired
        assert own(f"CALL owner_codex_readiness('revoke','{other}')")=='0' and leases()==['revoked','issued']
        print('PASS wrong reporter and stale ID refused, only target lease revoked, original expired seat unchanged.')
