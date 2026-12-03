# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the pending first-team unit through real isolated MariaDB socket identities."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))
from manager_bootstrap import DIGEST


def uuid4():
    return str(uuid.uuid4())


def run(prefix,socket):
    def sql(query, user="root", ok=True):
        cmd = [prefix+"/bin/mariadb","--no-defaults","--socket="+socket,"-Ns","nexus"]
        if user!="root":
            cmd=["runuser","-u",user,"--",*cmd]
        result=subprocess.run(cmd,input=query,text=True,capture_output=True)
        assert bool(result.returncode)!=ok, (query,result.stderr)
        return result.stdout.strip() if ok else result.stderr

    def change(rev,step,value,roster=None):
        members="NULL" if roster is None else "'"+json.dumps(roster)+"'"
        return sql(f"CALL owner_change_setup_roster(UUID(),{rev},'{step}','{value}',{members})","nobody")

    def call(rid,ver,ok=True):
        cmd=["runuser","-u","nobody","--",sys.executable,"-B",__file__,"client",socket,rid,str(ver)]
        proc=subprocess.run(cmd,text=True,capture_output=True)
        assert (proc.returncode==0)==ok,(proc.stdout,proc.stderr)
        return json.loads(proc.stdout) if ok else proc.stderr

    def read():
        cmd=["runuser","-u","nobody","--",sys.executable,"-B",__file__,"read",socket]
        return json.loads(subprocess.check_output(cmd,text=True))

    def counters():
        return sql("""SELECT (SELECT COUNT(*) FROM task),(SELECT COUNT(*) FROM task_dependency),
          (SELECT COUNT(*) FROM task_event),(SELECT COUNT(*) FROM task_request),(SELECT COUNT(*) FROM task_outbox),
          (SELECT COUNT(*) FROM owner_migration_attempt)""")

    def check(receipt,n):
        steps=receipt["ordered_steps"]
        assert len(steps)==n and receipt["state"]=="prepared_local" and not receipt["coordinated"]
        assert [x["step_position"] for x in steps]==list(range(1,n+1))
        assert [x["depends_on_task_id"] for x in steps]==[None]+[x["task_id"] for x in steps[:-1]]
        assert receipt["result_depends_on"]==steps[-1]["task_id"]
        assert [x["task_state"] for x in steps]==["ready"]+["new"]*(n-1)
        assert receipt["goal_state"]==receipt["result_state"]=="new"
        assert sql(f"SELECT depends_on_task_id FROM task_dependency WHERE task_id={receipt['goal_task_id']}")==str(receipt["result_task_id"])
        assert sql(f"SELECT COUNT(*) FROM task WHERE parent_task_id={receipt['goal_task_id']} AND assigned_agent_id IS NULL")==str(n+1)

    from risk_consent import terms
    _,digest=terms(ROOT/"foundation/START.md")
    sql(f"""INSERT INTO risk_owner_install SELECT 1,UUID(),id,'unix:65534:nobody' FROM person WHERE person_key='foundation-owner';
    INSERT INTO risk_owner_terms VALUES('{digest}','fixture');
    INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) SELECT instance_id,owner_id,'{digest}',1 FROM risk_owner_install;""")
    change(0,"managers",2,["grok","claude"])
    change(1,"nodes",1)
    change(2,"path","migration")
    sql("CALL readiness_bind_selected_managers()","nobody")
    assert sql("SELECT roster_revision FROM owner_console_setup","nobody")=="1"
    assert read()["can_prepare_local"] and read()["prepared_local"] is None
    rid=uuid4()
    with ThreadPoolExecutor(3) as pool:
        a,b,c=pool.map(lambda ident:call(ident,1),[rid,rid,uuid4()])
    assert a==b and a["goal_task_id"]==c["goal_task_id"]
    check(a,2)
    assert read()["prepared_local"]==dict(a,request_id=None)
    assert [s["provider"] for s in a["ordered_steps"]]==["grok","claude"]
    assert sql("SELECT COUNT(*) FROM task_outbox")=="0"
    assert sql("SELECT COUNT(*) FROM owner_migration_attempt")=="0"
    # Real K1 identity/scope checks remain separate. Give a synthetic worker scope to
    # isolate the candidate's stronger per-step assignment check.
    sql("""INSERT INTO task_agent_scope SELECT m.agent_id,t.id FROM owner_manager_identity m JOIN owner_thread t ON t.thread_key='first'""")
    sql("""UPDATE agent a JOIN owner_manager_identity m ON m.agent_id=a.id SET a.trust_level_code='D2'""")
    step=a["ordered_steps"][0]
    bad=a["ordered_steps"][1]["agent"]
    state_before=sql(f"SELECT state FROM task WHERE id={step['task_id']}")
    ver=sql(f"SELECT row_version FROM task WHERE id={step['task_id']}")
    err=sql(f"CALL owner_task_assign({step['task_id']},{ver},UUID(),'{bad}')","nobody",False)
    assert "first_team_identity_changed" in err,err
    err=sql(f"CALL owner_task_assign({step['task_id']},{ver},UUID(),'{step['agent']}')","nobody",False)
    assert "first_team_connection_unavailable" in err,err
    assert sql(f"SELECT state FROM task WHERE id={step['task_id']}")==state_before
    change(3,"managers",3,["grok","claude","codex"])
    assert call(rid,1)["goal_task_id"]==a["goal_task_id"]
    assert "request_conflict" in call(rid,4,False)
    before=counters()
    assert read()["can_prepare_local"] is False and read()["prepared_local"] is None
    assert "first_team_identity_missing" in call(uuid4(),4,False)
    assert counters()==before
    sql("CALL readiness_bind_selected_managers()","nobody")
    three=call(uuid4(),4)
    check(three,3)
    assert [s["provider"] for s in three["ordered_steps"]]==["grok","claude","codex"]
    # Use three actual scoped DB generations; no provider execution.
    gens={name:uuid4() for name in ("grok","claude","codex")}
    for name,mode,method in [("grok","subscription","grok_device"),("claude","api","anthropic_api"),("codex","subscription","chatgpt_device")]:
        cid=gens[name]
        sql(f"CALL readiness_personal_transition('{name}','{mode}','{method}','{cid}')","nobody")
        evidence="official_api" if mode=="api" else "official_app"
        sql(f"CALL readiness_local_report('{name}','{mode}','{method}','{cid}',UTC_TIMESTAMP(3),1,'ready','{evidence}',NULL,NULL)","nobody")
        sql(f"START TRANSACTION;CALL owner_manager_thread('{name}','{mode}','{method}','{cid}',NULL,NULL);COMMIT","nobody")
    for unit in ("manager-pair-export","codex-k1-pilot","grok-k1-pilot","first-team-addressed","first-team-addressed"):
        sql((ROOT/f"foundation/{unit}.sql").read_text(encoding="utf-8"))
    upgraded=read()["prepared_local"]
    assert upgraded["goal_task_id"]==three["goal_task_id"] and upgraded["addressed_message_id"] is None
    sql("CALL owner_create_project(UUID(),'Public fixture')","nobody")
    project=int(sql("SELECT id FROM project WHERE display_name='Public fixture'"))
    thread=int(sql("SELECT id FROM owner_thread WHERE thread_key='first'"))
    sql(f"""INSERT INTO manager_export_policy VALUES({project},'fixture',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
      INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until) VALUES({thread},{project},'fixture',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
      CREATE USER IF NOT EXISTS bin@localhost IDENTIFIED VIA unix_socket;
      GRANT nexus_manager_export_reporter TO bin@localhost; SET DEFAULT ROLE nexus_manager_export_reporter FOR bin@localhost""")
    for cid in gens.values():
        sql(f"""INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
          SELECT {project},agent_id,'lead','fixture','fixture' FROM readiness_connection WHERE connection_id='{cid}';
          INSERT INTO manager_export_reporter_scope VALUES({project},'{cid}','bin')""")
    def addressed(rid,gen,ok=True):
        return sql(f"CALL owner_prepare_addressed_team('{rid}',4,'{DIGEST}','{json.dumps(gen)}')","nobody",ok)
    count=sql("SELECT COUNT(*) FROM owner_message")
    assert "first_assignment_managers_unavailable" in addressed(uuid4(),dict(gens,grok=uuid4()),False)
    assert sql("SELECT COUNT(*) FROM owner_message")==count
    key=uuid4()
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda req:addressed(req,gens),[key,key,uuid4()]))
    latest=read()["prepared_local"]
    mid=latest["addressed_message_id"]
    assert mid and latest["goal_task_id"]==three["goal_task_id"]
    assert sql(f"SELECT GROUP_CONCAT(p.provider_key ORDER BY p.provider_key) FROM owner_message_recipient r JOIN provider p ON p.id=r.provider_id WHERE r.message_id={mid}")=="claude,codex,grok"
    assert sql(f"SELECT COUNT(*) FROM task WHERE parent_task_id={three['goal_task_id']} AND message_id={mid} AND recipient_provider_id IS NOT NULL")=="3"
    assert sql(f"SELECT SHA2(body,256) FROM owner_message WHERE id={mid}")==DIGEST
    assert int(sql("SELECT COUNT(*) FROM owner_message"))==int(count)+1
    actual=set(sql(f"SELECT connection_id FROM manager_pair_target WHERE message_id={mid}").splitlines())
    assert actual==set(gens.values()),actual
    eligible=set(sql(f"SELECT connection_id FROM manager_pair_eligible WHERE message={mid}").splitlines())
    assert eligible==actual,(eligible,actual,sql(f"SELECT (SELECT COUNT(*) FROM manager_pair_scope),(SELECT COUNT(*) FROM owner_manager_thread_live),(SELECT COUNT(*) FROM owner_message_recipient WHERE message_id={mid}),(SELECT COUNT(*) FROM project_member WHERE project_id={project}),(SELECT COUNT(*) FROM manager_pair_target WHERE message_id={mid} AND source_sha256='{DIGEST}')"))
    assert sql(f"SELECT COUNT(*) FROM manager_pair_review WHERE message_id={mid}")=="0"
    for cid in gens.values():
        stmt=f"CALL manager_review_pair_export({mid},'{cid}',{project},'fixture','{DIGEST}',@brief,UTC_TIMESTAMP()+INTERVAL 5 MINUTE)"
        assert "denied" in sql(stmt,"nobody",False)
        public_hex=sql("SELECT HEX(CONCAT(guide,CHAR(10),CHAR(10),migration_task)) FROM owner_public_handbook WHERE revision=1")
        sql("SET ROLE nexus_manager_export_reporter;SET @brief=CONVERT(UNHEX('"+public_hex+"') USING utf8mb4);"+stmt,"bin")
    assert sql(f"SELECT COUNT(*) FROM manager_pair_review WHERE message_id={mid}")=="3"
    assert sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={mid}")=="0"
    addressed(key,{})  # lost receipt, then account becomes unavailable
    assert read()["prepared_local"]==latest
    assert sql("SELECT COUNT(*) FROM task_agent_binding")=="0"
    assert sql("SELECT COUNT(*) FROM task_outbox WHERE task_id<>"+str(step["task_id"]))=="0" and sql("SELECT COUNT(*) FROM owner_migration_attempt")=="0"
    err=sql("UPDATE task SET title='forbidden' LIMIT 0","nobody",False)
    assert "denied" in err
    sql("REVOKE EXECUTE ON PROCEDURE nexus.owner_prepare_first_team FROM nexus_owner_console")
    assert not read()["can_prepare_local"] and read()["prepared_local"] is None
    print("PASS two and three manager graphs, fixed parent/dependencies/result, concurrent same/different requests, old receipt, atomic rollback, wrong manager denied, zero wake/dispatch.")


if __name__=="__main__":
    if sys.argv[1] in ("client","read"):
        from onboarding import Onboarding
        from maria_owner import OwnerStore
        if sys.argv[1]=="read":
            print(json.dumps(Onboarding(OwnerStore(sys.argv[2])).status()["first_assignment"]))
            sys.exit(0)
        result=Onboarding(OwnerStore(sys.argv[2])).prepare_first_team({
            "request_id":sys.argv[3],"expected_roster_revision":int(sys.argv[4]),"brief_digest":DIGEST})
        print(json.dumps(result))
    else:
        run(*sys.argv[1:])
