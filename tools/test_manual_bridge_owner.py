# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Disposable integration. Real owner HTTP routes, 0061/0064, Unix workers and MCP; no provider traffic."""
import json
import os
import pwd
import runpy
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))


def web_fixture():
    assert set(name for _,name in socket.if_nameindex()) == {"lo"}
    import agent_dispatch, codex_adapter
    from onboarding import Onboarding
    orig=agent_dispatch.AgentDispatch.require
    def require(self,thread,provider,mode,method,ready,expected=None,**kw):
        assert (provider,mode,method)==("codex","subscription","chatgpt_device")
        self.sessions[provider]=agent_dispatch.Session(mode,method,expected,True,True)
        return orig(self,thread,provider,mode,method,ready,expected,**kw)
    def observe(provider,mode,*,seat_id,connection_generation):
        now=int(time.time())
        return dict(status="observed",observed_at=now,binding=dict(provider_key=provider,mode=mode,seat_id=seat_id,connection_generation=connection_generation),
                    windows=[dict(used_percent=20,window_minutes=w,resets_at=now+3600) for w in (300,10080)])
    # Simulate the account connected at the provider boundary. Preserve the actual HTTP origin checker.
    import maria_owner
    actual_accounts=maria_owner.connected_recipients
    maria_owner.connected_recipients=lambda rows: actual_accounts([r for r in rows if r["provider_key"]!="codex"]) | {r["provider_key"] for r in rows if r["provider_key"]=="codex"}
    def provider_off(*a,**kw):
        raise AssertionError("manual acceptance reached a provider")
    agent_dispatch.AgentDispatch.require=require
    agent_dispatch.collect=observe
    Onboarding.ready=staticmethod(lambda provider,mode,method=None: (provider,mode,method)==("codex","subscription","chatgpt_device"))
    codex_adapter.plan=codex_adapter.execute_public_pilot=provider_off
    sys.argv=sys.argv[2:]
    runpy.run_path(sys.argv[0],run_name="__main__")


def owner_phase(phase,tid,mid,cid,approval=None):
    from test_manager_public_pickup import personal_http
    from owner_setup import SetupConflict
    tid,mid=int(tid),int(mid)
    call=personal_http()
    req=dict(thread=tid,message=mid,target_connection_id=cid)
    if phase=="compose":
        data=dict(action="message",body="Fixture original omitted from reviewed export.",thread=tid,recipients=["codex"],request_id=str(uuid.uuid4()))
        row=call(data,"/change")
        assert call(data,"/change")["message_id"] == row["message_id"]
        print(row["message_id"])
        return
    if phase=="review":
        v=call(dict(req,action="preview_bridge"))
        assert v["preview"]=="Approved example only." and v["transport"]=="manual_work_session"
        print(v["digest"])
        return
    if phase=="history":
        resp=call(dict(thread=tid,message=mid,action="team_targets"))
        relevant=[x for x in resp["targets"] if x.get("connection_id")==cid]
        assert len(relevant)==1 and relevant[0]["state"]=="answered" and relevant[0]["reply"]=="Confirmed example."
        assert resp["delivery_receipts"]["codex"]==[dict(connection_id=cid,task_id=relevant[0]["task_id"],reply="Confirmed example.",state="answered")]
        return
    args=dict(req,action="approve_bridge",connection_id=cid,confirm=True,accept_charges=False,digest=approval)
    for bad in [dict(args,confirm=False),dict(args,digest="0"*64)]:
        try: call(bad)
        except SetupConflict: pass
        else: raise AssertionError("changed review accepted")
    if phase=="refused_insert":
        try:call(args)
        except SetupConflict as exc:assert str(exc)=="manual_bridge_unavailable"
        else:raise AssertionError("refused insert committed")
        return
    row=call(args)
    assert row["state"]=="bridge_queued"
    assert call(args)["state"]=="bridge_queued"
    # The original direct sender must never dispatch after the manual route has reserved this exact recipient.
    direct=call(dict(args,action="send"))
    assert direct["state"]=="bridge_queued"


def main(prefix, db):
    from risk_consent import terms, unix_actor
    from test_manager_public_pickup import owner_web
    import test_addressed_message_bridge as peer
    peer.prefix,peer.socket=prefix,db
    sql=peer.sql
    owner=lambda text:sql(text,"nobody")
    assert set(name for _,name in socket.if_nameindex())=={"lo"}
    assert sql("SELECT COUNT(*),SUM(body='SYNTHETIC_PRIVATE_MESSAGE') FROM owner_message").split()==["1","1"]
    assert sql("SELECT COUNT(*) FROM owner_canonical_project_thread")=="0"
    _,digest=terms(ROOT/"foundation/START.md")
    actor=unix_actor(pwd.getpwnam("nobody").pw_uid)
    sql(f"""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner');
        INSERT INTO risk_owner_install VALUES (1,UUID(),@o,'{actor}');
        INSERT INTO risk_owner_terms VALUES ('{digest}','fixture');
        INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
        SELECT instance_id,owner_id,'{digest}',1 FROM risk_owner_install;
        INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by)
        VALUES('bridge-proj','Bridge QA','active','fixture',@o,'fixture')""")
    owner("""CALL owner_change_setup_roster(UUID(),0,'managers','3','["codex","claude","grok"]');
          CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);
          CALL owner_change_setup_roster(UUID(),2,'path','new',NULL);
          CALL readiness_bind_selected_managers()""")
    cid,sid=str(uuid.uuid4()),str(uuid.uuid4())
    holder=("daemon",sid,cid)
    with tempfile.TemporaryDirectory() as tmp:
      d=Path(tmp);d.chmod(0o711);env=dict(os.environ)
      with owner_web(d,db,env,fixture_entry=Path(__file__)):
        owner(f"""CALL readiness_personal_transition('codex','subscription','chatgpt_device','{cid}');
        CALL readiness_local_report('codex','subscription','chatgpt_device','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL);
        START TRANSACTION;CALL owner_manager_thread('codex','subscription','chatgpt_device','{cid}',NULL,NULL);COMMIT""")
        pid=int(sql("SELECT id FROM project WHERE project_key='bridge-proj'"))
        sql("""INSERT INTO owner_thread(thread_key,title,owner_id)
             SELECT UUID(),'Bridge canonical',owner_id FROM owner_thread WHERE thread_key='first'""")
        tid=int(sql("SELECT id FROM owner_thread WHERE title='Bridge canonical'"))
        owner(f"CALL owner_edit_project_manager({pid},'{cid}',0,1)")
        sql(f"""INSERT INTO manager_pair_scope(thread_id,project_id,scope_epoch,policy_revision,valid_until)
                VALUES({tid},{pid},UUID(),'policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
            CALL owner_canonical_project_thread_bind({tid},{pid},'codex');
            INSERT INTO manager_export_policy VALUES({pid},'policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
            INSERT INTO manager_export_reporter_scope VALUES({pid},'{cid}','bin');
            CREATE USER 'bin'@'localhost' IDENTIFIED VIA unix_socket;
            GRANT nexus_manager_export_reporter TO 'bin'@'localhost';
            SET DEFAULT ROLE nexus_manager_export_reporter FOR 'bin'@'localhost';
            CALL team_pilot_set('codex',1);UPDATE reviewed_codex_pair_setting SET enabled=1 WHERE singleton=1;
            CREATE USER daemon@localhost IDENTIFIED VIA unix_socket;
            GRANT EXECUTE ON PROCEDURE nexus.bridge_read TO daemon@localhost;
            GRANT EXECUTE ON PROCEDURE nexus.bridge_ack TO daemon@localhost;
            GRANT EXECUTE ON PROCEDURE nexus.bridge_reply TO daemon@localhost;
            SET @a=(SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}');
            INSERT IGNORE INTO task_agent_scope VALUES(@a,{tid});
            INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('daemon',@a,task_now());
            INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until,canonical_generation,canonical_scope_epoch)
            SELECT '{sid}','daemon',@a,c.connection_id,c.generation,{pid},{tid},task_now()+INTERVAL 1 HOUR,v.generation,v.scope_epoch
            FROM readiness_connection c JOIN owner_canonical_project_thread v ON v.thread_id={tid} WHERE c.connection_id='{cid}';""")
        old=int(owner(f"""CALL owner_post_addressed({tid},UUID(),'Unproven origin','[]','["codex"]','["codex"]')"""))
        assert sql(f"SELECT COUNT(*) FROM bridge_owner_input WHERE message_id={old}")=="0"
        mid=int(subprocess.check_output(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"--owner","compose",str(tid),"0",cid],env=env,text=True,timeout=40).strip())
        assert sql(f"SELECT COUNT(*) FROM bridge_owner_input WHERE message_id={mid} AND connection_id='{cid}'")=="1"
        sql(f"""INSERT INTO task(idempotency_key,title,thread_id,message_id,project_id,origin,created_by_ref,state,
           assigned_agent_id,recipient_provider_id,lease_login,lease_session,lease_epoch,attempt_no,lease_expires_at,created_at,updated_at)
           SELECT UUID(),'bridge approved task',{tid},{mid},{pid},'owner','fixture','claimed',g.agent_id,p.id,'daemon@localhost','{sid}',1,1,
           task_now()+INTERVAL 1 HOUR,task_now(),task_now() FROM bridge_work_session g JOIN provider p ON p.provider_key='codex' WHERE g.session_id='{sid}'""")
        sql(f"""CALL manager_review_pair_export({mid},'{cid}',{pid},'policy-1',SHA2('Fixture original omitted from reviewed export.',256),'Approved example only.',UTC_TIMESTAMP()+INTERVAL 10 MINUTE)""","bin")
        def phase(name,*args):
            return subprocess.check_output(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"--owner",name,str(tid),str(mid),cid,*args],
                                           env=env,text=True,timeout=40).strip()
        with peer.client(holder,enroll=True) as worker:
            token=phase("review");assert len(token)==64
            assert worker("bridge_read",{"after_id":"0"})["message"] is None
            sql("CREATE TRIGGER qa_refuse_bridge BEFORE INSERT ON bridge_manual_delivery FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manual_bridge_changed'")
            phase("refused_insert",token)
            assert sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={mid}")==sql(f"SELECT COUNT(*) FROM bridge_manual_delivery WHERE message_id={mid}")=="0"
            sql("DROP TRIGGER qa_refuse_bridge")
            phase("approve",token)
            sql("UPDATE reviewed_codex_pair_setting SET enabled=0 WHERE singleton=1")
            worker("bridge_read",{"after_id":"0"},"bridge_unavailable")
            sql("UPDATE reviewed_codex_pair_setting SET enabled=1 WHERE singleton=1")
            assert sql(f"SELECT COUNT(*) FROM bridge_manual_delivery WHERE message_id={mid}")==sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={mid}")=="1"
            item=worker("bridge_read",{"after_id":"0"})["message"]
            assert item=={"message_id":str(mid),"text":"Approved example only."}
            key=dict(message_id=str(mid),session_id=sid)
            assert worker("bridge_ack",key)["state"]=="received"
            assert worker("bridge_reply",dict(key,text="Confirmed example."))["state"]=="answered"
        phase("history")
    print("PASS: real authorized owner HTTP review/confirm/retry, registered 0061/0064, separately reviewed export only, MCP ACK/reply, durable history; no provider calls.")


if __name__=="__main__":
    if sys.argv[1]=="--fixture-web":web_fixture()
    elif sys.argv[1]=="--owner":owner_phase(*sys.argv[2:])
    else:main(*sys.argv[1:])
