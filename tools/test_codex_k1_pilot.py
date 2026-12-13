# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run inside test-manager-bootstrap.sh codex-k1-pilot; a personal B1 review of a Codex chatgpt_device selection is refused on
the direct branch (2001373, R6b); a stored result stays readable. The positive path returns with the bound route (R6g)."""
import hashlib
from pathlib import Path
import subprocess
import json
import os
import runpy
import sys
from types import SimpleNamespace
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))
import manager_bootstrap
import manager_message
from maria_owner import OwnerStore
from owner_setup import SetupConflict
from risk_consent import terms
from task_book import grant_statements


def _forbid_provider(service):
    """2001373 (R6b): a refused direct branch never reaches dispatch, the shared profile or the official client."""
    import codex_adapter
    def forbidden(*args, **kwargs):
        raise AssertionError("provider reached on a refused direct branch")
    codex_adapter.plan = codex_adapter.execute_public_pilot = forbidden
    service.dispatch = SimpleNamespace(require=forbidden)
    service.ready = lambda *args: True


def execute(sock, thread, message, cid, task, second):
    # 2001373 (architect 12. 12., R6b): a Codex subscription chatgpt_device selection takes the chat only through its
    # work session. The direct branch is refused at preview and at send (codex_work_session_required) before any
    # effect. The positive path (one execution, effect bound to the assignment) returns with the bound route (R6g).
    from onboarding import Onboarding
    service=Onboarding(OwnerStore(sock))
    assert service.pair_export_enabled and not service.public_pickup_enabled and not getattr(service,"grok_pilot_enabled",False)
    _forbid_provider(service)
    req=dict(action="preview",thread=thread,message=message,target_connection_id=cid)
    for action, error in (("preview","manager_pair_export_unavailable"),("preview_pickup","public_pickup_unavailable")):
        try: manager_message.handle(SimpleNamespace(), dict(req,action=action))
        except SetupConflict as exc: assert str(exc)==error
        else: raise AssertionError("disabled transport accepted")
    def targets(mid):
        return manager_message.handle(service,dict(action="team_targets",thread=thread,message=mid))["targets"]
    listed=targets(message)
    assert len(listed)==1 and type(listed[0].get("assignment_id")) is int, listed
    assignment=listed[0]["assignment_id"]
    review=[dict(provider="codex",connection_id=cid,assignment_id=assignment,state="review")]
    assert listed==review and targets(second)==review
    def refused(payload):
        try: manager_message.handle(service,payload)
        except SetupConflict as exc: assert str(exc)=="codex_work_session_required", exc
        else: raise AssertionError("direct branch accepted")
    send=dict(req,action="send",connection_id=cid,digest="a"*64,confirm=True,accept_charges=False)
    for payload in (req,dict(req,message=second),send,dict(send,assignment_id=assignment),
                    dict(send,assignment_id=assignment+1),dict(send,message=second,assignment_id=assignment)):
        refused(payload)
    assert targets(message)==review and targets(second)==review
    print("PASS 2001373 direct branch: preview and send refused with codex_work_session_required, no provider call, review unchanged")


def stored(sock, thread, message, cid):
    """A result stored before the guard stays readable and replays without reaching the provider."""
    from onboarding import Onboarding
    service=Onboarding(OwnerStore(sock))
    _forbid_provider(service)
    listed=manager_message.handle(service,dict(action="team_targets",thread=thread,message=message))["targets"]
    assert len(listed)==1 and listed[0]["state"]=="sent" and listed[0]["reply"]=="Historical fixture reply", listed
    req=dict(action="preview",thread=thread,message=message,target_connection_id=cid)
    receipt=manager_message.handle(service,req)
    assert receipt["state"]=="sent" and receipt["reply"]=="Historical fixture reply"
    replay=dict(req,action="send",connection_id=cid,digest="a"*64,confirm=True,accept_charges=False,
                assignment_id=listed[0]["assignment_id"])
    assert manager_message.handle(service,replay)==receipt
    print("PASS 2001373 stored result readable and replayed without a provider call")


def test(prefix,sock,worker_root,provider="codex",previous_sql=None,*,registered_scenario=None):
    assert provider in ("codex","grok")
    is_grok = provider == "grok"
    method = "grok_device" if is_grok else "chatgpt_device"
    mode = "api" if previous_sql else "subscription"
    if previous_sql:
        method = "openai_api"
    selected = json.dumps(["codex","claude","grok"] if is_grok else [provider,"claude"])
    size = 3 if is_grok else 2
    for ns in ("mnt","net"): assert Path("/proc/self/ns",ns).stat().st_ino!=Path("/proc/1/ns",ns).stat().st_ino
    def sql(statement,user="root",failure=None):
        cmd=[prefix+"/bin/mariadb","--no-defaults","--socket="+sock,"-Ns","nexus"]
        if user!="root":cmd=["runuser","-u",user,"--",*cmd]
        run=subprocess.run(cmd,input=statement,text=True,capture_output=True)
        if failure: assert run.returncode and failure in run.stderr,run.stderr
        else: assert run.returncode==0,run.stderr
        return run.stdout.strip()
    assert sql("SELECT @@skip_networking")=="1" and Path(sql("SELECT @@datadir")).resolve()==Path(sock).parent/"data"
    if registered_scenario is None:
        for filename,digest in [("foundation/first-team-plan.sql","bb7ac2aff92ef77673d9413bef3e6b71729a60ac1900a3e5c9f9e3ec708de81d"),("tools/pending-migrations/first-team-worker-binding.sql","ed26448447964ae69acdf8187a76ad018f282e72358f19a4b155e23d11b612ae")]:
            content=(Path(worker_root)/filename).read_bytes();assert hashlib.sha256(content).hexdigest()==digest
            sql(content.decode())
        sql((ROOT/"foundation/task-book-mcp.sql").read_text())
        for name in ("task-k1-message-protection","manager-pair-export","manager-public-pickup","codex-k1-pilot","codex-k1-pilot","grok-k1-pilot","grok-k1-pilot"):
            unit = ROOT/"foundation"/(name+".sql")
            if previous_sql and name=="manager-pair-export":
                unit = Path(os.environ["K1_PREVIOUS_PAIR_SQL"])
                assert hashlib.sha256(unit.read_bytes()).hexdigest()=="d0498a5a1437fee314bec34788b8b49b9b2e41b37080a520845e1ae2dd14e02f"
            if previous_sql and name=="codex-k1-pilot":
                unit=Path(previous_sql)
                assert hashlib.sha256(unit.read_bytes()).hexdigest()=="9c0dc5165c8cc82e3cbf09ae73d7097fe5ff1b14d20e591943dd96468b0171ca"
            sql(unit.read_text())
        sql((ROOT/"tools/pending-migrations/team-pilot-control.sql").read_text())
    assert sql("SELECT SUM(enabled) FROM team_pilot_setting")=="0"
    if not is_grok:
        sql("CALL team_pilot_set('codex',1)")
    _,digest=terms(ROOT/"foundation/START.md")
    sql(f"""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner');
        INSERT INTO risk_owner_install VALUES (1,UUID(),@o,'fixture');
        INSERT INTO risk_owner_terms VALUES ('{digest}','fixture');
        INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) SELECT instance_id,owner_id,'{digest}',1 FROM risk_owner_install;
        INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by) VALUES('pilot','Pilot','active','fixture',@o,'fixture');""")
    own=lambda command:sql(command,"nobody")
    own(f"""CALL owner_change_setup_roster(UUID(),0,'managers','{size}','{selected}');
        CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);CALL owner_change_setup_roster(UUID(),2,'path','migration',NULL);
        CALL readiness_bind_selected_managers()""")
    own(f"CALL owner_prepare_first_team(UUID(),1,'{manager_bootstrap.DIGEST}')")
    thread=int(own("SELECT id FROM owner_console_threads WHERE thread_key='first'"))
    cid=str(uuid.uuid4()); proj=int(sql("SELECT id FROM project WHERE project_key='pilot'"))
    own(f"CALL readiness_personal_transition('{provider}','{mode}','{method}','{cid}')")
    windows = "" if is_grok or previous_sql else ";".join(
        f"CALL readiness_local_window('codex','subscription','chatgpt_device','{cid}',@t,'{kind}',10,NULL,@t+INTERVAL 1 HOUR,'device_app',0,NULL)"
        for kind in ("five_hour","weekly"))
    evidence = "official_api" if previous_sql else "official_app"
    own(f"""SET @t=UTC_TIMESTAMP(3);{windows};
        CALL readiness_local_report('{provider}','{mode}','{method}','{cid}',@t,1,'ready','{evidence}',NULL,NULL);
        START TRANSACTION;CALL owner_manager_thread('{provider}','{mode}','{method}','{cid}',NULL,NULL);COMMIT;""".replace(";;",";"))
    aid=int(sql(f"SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}'"))
    sql(f"""INSERT INTO project_member(project_id,agent_id,member_role,source,created_by) VALUES({proj},{aid},'lead','fixture','fixture');
        INSERT INTO manager_export_policy VALUES({proj},'pilot',UTC_TIMESTAMP()+INTERVAL 2 HOUR);
        INSERT INTO manager_export_reporter_scope VALUES({proj},'{cid}','bin');
        CREATE USER 'bin'@'localhost' IDENTIFIED VIA unix_socket;GRANT nexus_manager_export_reporter TO 'bin'@'localhost';
        SET DEFAULT ROLE nexus_manager_export_reporter FOR 'bin'@'localhost';
        INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until) VALUES({thread},{proj},'pilot',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
        UPDATE agent SET trust_level_code='D2' WHERE id={aid};
        INSERT INTO task_agent_scope VALUES({aid},{thread}); INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('www-data',{aid},task_now());
        CREATE USER 'www-data'@'localhost' IDENTIFIED VIA unix_socket;
        GRANT EXECUTE ON PROCEDURE nexus.agent_first_team_next TO 'www-data'@'localhost';""")
    sql(";".join(grant_statements("www-data")))
    pilot=sql("SELECT TO_BASE64(CONCAT(guide,CHAR(10),CHAR(10),migration_task)) FROM owner_public_handbook WHERE revision=1").replace("\n","").replace("\\n","")
    body=f"FROM_BASE64('{pilot}')" if is_grok else "'Private source'"
    post=lambda: int(own(f"""CALL owner_post_addressed({thread},UUID(),{body},'[]','{selected}','{selected}')"""))
    mid,second=post(),post()
    for msg in (mid,second):
        sql(f"""SET ROLE nexus_manager_export_reporter;
        CALL manager_review_pair_export({msg},'{cid}',{proj},'pilot',SHA2({body},256),FROM_BASE64('{pilot}'),UTC_TIMESTAMP()+INTERVAL 10 MINUTE);""","bin")
    view="owner_grok_k1_candidate" if is_grok else "owner_codex_k1_pilot"
    query=f"SELECT COUNT(*) FROM {view} WHERE message={mid}"
    assert own(query)=="0"
    if is_grok:
        # Distinct synthetic OS/SQL identities perform the first two local K1 steps. No model is called.
        for previous,access,login in (("codex","chatgpt_device","backup"),("claude","claude_personal","man")):
            assert sql("CALL agent_first_team_next()","www-data")==""
            gen=str(uuid.uuid4())
            own(f"""CALL readiness_personal_transition('{previous}','subscription','{access}','{gen}');
                  CALL readiness_local_report('{previous}','subscription','{access}','{gen}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)""")
            prev_id=sql(f"SELECT agent_id FROM readiness_connection WHERE connection_id='{gen}'")
            sql(f"""CREATE USER '{login}'@'localhost' IDENTIFIED VIA unix_socket;
                  UPDATE agent SET trust_level_code='D2' WHERE id={prev_id};
                  INSERT INTO task_agent_scope VALUES({prev_id},{thread});
                  INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('{login}',{prev_id},task_now());
                  GRANT EXECUTE ON PROCEDURE nexus.agent_first_team_next TO '{login}'@'localhost'""")
            sql(";".join(grant_statements(login)))
            previous_task,version,_=sql("CALL agent_first_team_next()",login).split()
            sid=str(uuid.uuid4())
            sql(f"CALL agent_task_claim({previous_task},{version},'{sid}','claim:{sid}')",login)
            version=sql(f"SELECT row_version FROM task WHERE id={previous_task}")
            sql(f"CALL agent_task_heartbeat({previous_task},{version},1,'{sid}','hb:{sid}',NULL)",login)
            version=sql(f"SELECT row_version FROM task WHERE id={previous_task}")
            sql(f"CALL agent_task_submit({previous_task},{version},1,'{sid}','submit:{sid}','fixture:synthetic')",login)
    tid,ver,_=sql("CALL agent_first_team_next()","www-data").split()
    sid=str(uuid.uuid4());sql(f"CALL agent_task_claim({tid},{ver},'{sid}','claim:{sid}')","www-data")
    assert own(query)=="1"
    if registered_scenario is not None:
        registered_scenario(sql, sock, thread, mid, second, tid, proj, cid, aid)
        return
    if previous_sql:
        # The predecessor really admitted the active API account and stored its receipt.
        assignment = own(f"SELECT assignment_id FROM {view} WHERE message={mid}")
        own(f"INSERT INTO manager_pair_effect(message_id,connection_id,approval,task_assignment_id) VALUES({mid},'{cid}',REPEAT('a',64),{assignment})")
        own(f"UPDATE manager_pair_effect SET reply='Historical fixture reply' WHERE message_id={mid} AND connection_id='{cid}'")
        unit_dir=ROOT/"foundation"
        for name in ("manager-pair-export","codex-k1-pilot","grok-k1-pilot","team-pilot-control","first-team-addressed",
                     "claude-terminal-account","claude-terminal-resume"):
            sql((unit_dir/(name+".sql")).read_text())
        assert own(query)=="0"
        assert own(f"SELECT COUNT(*) FROM {view} WHERE message={second}")=="0"
        sql(f"INSERT INTO manager_pair_effect(message_id,connection_id,approval,task_assignment_id) VALUES({second},'{cid}',REPEAT('b',64),NULL)",
            "nobody","codex_pilot_assignment_changed")
        assert own(f"SELECT state FROM owner_pair_dispatch_status WHERE message={mid} AND connection_id='{cid}'")=="sent"
        assert own(f"SELECT COUNT(*) FROM owner_pair_dispatch_status WHERE message={second} AND connection_id='{cid}'")=="0"
        subprocess.run(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"legacy-reader",sock,str(thread),str(mid),cid,str(second)],check=True)
        sql("CALL team_pilot_set('codex',0)")
        subprocess.run(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"legacy-reader",sock,str(thread),str(mid),cid,str(second)],check=True)
        assert sql("SELECT COUNT(*) FROM manager_pair_effect")=="1"
        return
    if is_grok:
        # Initially the native account has no independently supplied credits observation.
        common=[sys.executable,"-B",str(ROOT/"tools/test_grok_k1_send.py"),sock,str(thread),str(mid),cid,tid,str(second)]
        subprocess.run(["runuser","-u","nobody","--",*common,"disabled"],check=True)
        sql("CALL team_pilot_set('grok',1)","nobody","denied")
        sql("CALL team_pilot_set('grok',1)")
        subprocess.run(["runuser","-u","nobody","--",*common,"unknown"],check=True)
        assert sql("SELECT COUNT(*) FROM manager_pair_effect")=="0"
        sql(f"""INSERT INTO seat_limit_window(seat_id,window_kind,remaining_amount,measured_at,measure_method,source)
           SELECT c.seat_id,'credits',0,r.measured_at,CONCAT('readiness:',c.connection_id),'provider_portal'
           FROM readiness_connection c JOIN readiness_report r ON r.connection_id=c.connection_id
           WHERE c.connection_id='{cid}'""")
        subprocess.run(["runuser","-u","nobody","--",*common,"exhausted"],check=True)
        subprocess.run([*common,"native",os.environ["GROK_FIXTURE_TLS"]],check=True)
        sql(f"""UPDATE seat_limit_window SET remaining_amount=0 WHERE measure_method=CONCAT('readiness:','{cid}')""")
        subprocess.run(["runuser","-u","nobody","--",*common,"history_quota"],check=True)
        sql(f"UPDATE task SET lease_expires_at=task_now()-INTERVAL 1 SECOND WHERE id={tid}")
        subprocess.run(["runuser","-u","nobody","--",*common,"history_expired"],check=True)
        sql("CALL team_pilot_set('grok',0)")
        subprocess.run(["runuser","-u","nobody","--",*common,"history_disabled"],check=True)
    else:
        subprocess.run(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"client",sock,str(thread),str(mid),cid,tid,str(second)],check=True)
        # 2001373: the refused direct branch left no effect of either kind.
        assert sql("SELECT COUNT(*) FROM manager_pair_effect")=="0"
        assert sql("SELECT COUNT(*) FROM manager_message_effect")=="0"
        # A result stored before the guard (fixture through the owner's own grant) stays readable.
        assignment = own(f"SELECT assignment_id FROM {view} WHERE message={mid}")
        own(f"""INSERT INTO manager_pair_effect(message_id,connection_id,approval,task_assignment_id) VALUES({mid},'{cid}',REPEAT('a',64),{assignment});
            UPDATE manager_pair_effect SET reply='Historical fixture reply' WHERE message_id={mid} AND connection_id='{cid}'""")
        subprocess.run(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"stored",sock,str(thread),str(mid),cid],check=True)
    expected = "OK" if is_grok else "Historical fixture reply"
    response = "e.reply IS NULL" if is_grok and os.environ.get("TEST_GROK_HTTP_503")=="1" else f"e.reply='{expected}'"
    assert sql(f"SELECT COUNT(*) FROM manager_pair_effect e JOIN task_assignment a ON a.id=e.task_assignment_id WHERE a.task_id={tid} AND {response}")=="1"
    sql(f"UPDATE task SET lease_expires_at=task_now()-INTERVAL 1 SECOND WHERE id={tid}")
    assert own(query)=="0"
    # B1 currently binds at most one connection per provider on a message. Test the
    # projection with two eligible accounts separately, without relaxing that constraint.
    sql("""CREATE DATABASE account_projection_fixture; USE account_projection_fixture;
      CREATE TABLE manager_pair_effect(message_id INT,connection_id CHAR(1),task_assignment_id INT,reply TEXT);
      CREATE TABLE manager_pair_target(message_id INT,connection_id CHAR(1),provider_id INT);
      CREATE TABLE provider(id INT,provider_key CHAR(5));
      CREATE TABLE owner_console_messages(id INT,thread_id INT);
      CREATE TABLE owner_manager_pair_candidate(thread INT,message INT,connection_id CHAR(1),provider CHAR(5),export_sha256 CHAR(64),mode VARCHAR(16),method VARCHAR(24));
      CREATE TABLE owner_codex_k1_pilot(thread INT,message INT,connection_id CHAR(1),assignment_id INT);
      INSERT INTO provider VALUES(1,'codex'); INSERT INTO owner_console_messages VALUES(1,11);
      INSERT INTO manager_pair_target VALUES(1,'a',1),(1,'b',1);
      INSERT INTO manager_pair_effect VALUES(1,'a',12,'fixture');
      INSERT INTO owner_manager_pair_candidate VALUES(11,1,'a','codex','x','api','openai_api'),(11,1,'b','codex','y','subscription','chatgpt_device');""")
    ddl=(ROOT/"tools/pending-migrations/codex-k1-pilot.sql").read_text().split("VIEW owner_pair_dispatch_status AS",1)[1].split(";",1)[0]
    sql("USE account_projection_fixture; CREATE VIEW owner_pair_dispatch_status AS "+ddl)
    assert sql("SELECT CONCAT(connection_id,':',state) FROM account_projection_fixture.owner_pair_dispatch_status ORDER BY 1").splitlines()==["a:sent","b:review"]
    print("PASS two-account projection: historical sent and independent review both visible")
    print("PASS real MariaDB owner, scoped reporter and independent worker; permanent effect linked to exact assignment and message/connection; expired lease unreadable")


if __name__=="__main__":
    if sys.argv[1]=="client":
        _,_,sock,t,m,c,task,second=sys.argv
        execute(sock,int(t),int(m),c,int(task),int(second))
    elif sys.argv[1]=="stored":
        _,_,sock,t,m,c=sys.argv
        stored(sock,int(t),int(m),c)
    elif sys.argv[1]=="legacy-reader":
        from onboarding import Onboarding
        _,_,sock,thread,mid,cid,second=sys.argv
        service=Onboarding(OwnerStore(sock))
        def preview(message):
            return manager_message.handle(service,dict(action="preview",thread=int(thread),message=int(message),target_connection_id=cid))
        assert preview(mid)["reply"]=="Historical fixture reply" and preview(mid)["state"]=="sent"
        if service.pair_export_enabled:
            assert preview(second)["state"]=="saved_local"
        else:
            listed=manager_message.handle(service,dict(action="team_targets",thread=int(thread),message=int(mid)))
            assert any(row["state"]=="sent" and row["connection_id"]==cid and row.get("reply")=="Historical fixture reply" for row in listed["targets"])
            try: preview(second)
            except SetupConflict as exc: assert str(exc)=="manager_pair_export_unavailable"
            else: raise AssertionError("disabled pilot offered fresh work")
        print("PASS retired healthy API seat: historical reply retained, second reviewed export blocked, zero new effects")
    else:test(*sys.argv[1:])
