# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise addressed Codex exports through the registered schema in two disposable databases.
2001373 (R6b): the direct branch of a Codex chatgpt_device selection is refused; a stored sent/uncertain receipt replays."""
import os
from pathlib import Path
import subprocess
import sys
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))


def client(socket, thread, cid, message, other, outcome):
    import manager_bootstrap
    import manager_message
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    from owner_setup import SetupConflict

    calls = []
    service = Onboarding(OwnerStore(socket))
    with service.store.cursor() as cur:
        cur.execute("SELECT guide,migration_task FROM owner_public_handbook WHERE revision=1")
        handbook=cur.fetchone()
    brief=handbook["guide"]+"\n\n"+handbook["migration_task"]
    assert manager_bootstrap.is_public_brief(brief)
    def request(action, mid=message, **fields):
        return manager_message.handle(service,dict(thread=thread,message=mid,action=action,**fields))

    def deny(expected, operation):
        try:
            operation()
        except SetupConflict as exc:
            assert str(exc)==expected, exc
        else:
            raise AssertionError(expected)

    def forbidden(*args, **kwargs):
        calls.append(args)
        raise AssertionError("provider reached on a refused direct branch")
    guards = (patch.object(service.dispatch,"require",side_effect=forbidden),
              patch("codex_adapter.execute_public_pilot",side_effect=forbidden),patch("codex_adapter.plan",side_effect=forbidden))

    public=dict(target_connection_id=cid)
    if outcome=="disabled":
        assert not service.pair_export_enabled and request("team_targets")["targets"]==[]
        deny("manager_pair_export_unavailable",lambda:request("preview",**public))
        return
    assert service.pair_export_enabled
    listed=request("team_targets")["targets"]
    assert len(listed)==1 and type(listed[0].get("assignment_id")) is int, listed
    assignment=listed[0]["assignment_id"]
    send=dict(**public,connection_id=cid,assignment_id=assignment,digest="0"*64,confirm=True,accept_charges=False)
    if outcome.startswith("stored-"):
        # A result stored before the guard (2001373) stays readable and replays without a provider call.
        state=outcome.split("-",1)[1]
        expected=dict(provider="codex",connection_id=cid,assignment_id=assignment,state=state,
                      **({"reply":"Synthetic response"} if state=="sent" else {}))
        assert listed==[expected], listed
        with guards[0],guards[1],guards[2]:
            receipt=request("preview",**public)
            assert receipt["state"]==state and receipt["connection_id"]==cid
            assert request("send",**send)==receipt and not calls
        assert request("team_targets",other)["targets"]==[]
        return
    assert request("preview")["state"]=="saved_local"
    assert request("preview",target_connection_id=str(uuid.uuid4()))["state"]=="saved_local"
    deny("message_unavailable",lambda:manager_message.handle(service,dict(action="team_targets",thread=thread+9999,message=message)))
    row=dict(provider="codex",connection_id=cid,assignment_id=assignment,state="review")
    assert listed==[row]
    # 2001373 (architect 12. 12., R6b): a Codex chatgpt_device selection takes the public brief only through its work
    # session; the direct branch is refused at preview and at send before any effect. The positive path (one execution,
    # effect bound to the exact assignment, durable sent/uncertain receipt) returns with the bound route (R6g).
    with guards[0],guards[1],guards[2]:
        deny("codex_work_session_required",lambda:request("preview",**public))
        for change in ({},dict(assignment_id=assignment+1),dict(confirm=False),dict(connection_id=str(uuid.uuid4()))):
            deny("codex_work_session_required",lambda:request("send",**(send|change)))
        assert request("team_targets")["targets"]==[row] and not calls
        # The second message still shares the unconsumed attempt; nothing consumed it.
        assert request("team_targets",other)["targets"]==[row]
    assert brief

def verified_scenario(outcome,sql,socket,thread,mid,other,task,project,cid,agent):
    own=lambda q: sql(q,"nobody")
    def count(query):
        return int(sql("SELECT COUNT(*) FROM "+query))
    def post(files="[]",members='["codex","claude"]'):
        return int(own(f"""CALL owner_post_addressed({thread},UUID(),'Private fixture','{files}','{members}','{members}')"""))
    def review(msg,connection=cid,source="Private fixture",expiry="UTC_TIMESTAMP()+INTERVAL 5 MINUTE",failure=None,output="'Reviewed synthetic text'"):
        sql(f"""CALL manager_review_pair_export({msg},'{connection}',{project},'pilot',SHA2('{source}',256),
            {output},{expiry})""","bin",failure)
    denied="export_reporter_out_of_scope"
    eligible=lambda msg:count(f"owner_manager_pair_candidate WHERE message={msg} AND connection_id='{cid}'")
    scope=f"INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until) VALUES({thread},{project},'pilot',UTC_TIMESTAMP()+INTERVAL 1 HOUR)"
    sql(scope,"nobody","denied")
    assert count(f"manager_pair_effect WHERE message_id IN ({mid},{other})")==0
    check_client=["runuser","-u","nobody","--",sys.executable,"-B",__file__,"--client",socket,str(thread),cid,str(mid),str(other)]
    effects_before=count("manager_pair_effect")
    sql("CALL team_pilot_set('codex',0)")
    subprocess.run([*check_client,"disabled"],check=True)
    sql("CALL team_pilot_set('codex',1)")
    subprocess.run([*check_client,outcome],check=True)
    # 2001373: the refused direct branch left no effect of either kind, under any message.
    assert count(f"manager_pair_effect WHERE message_id IN ({mid},{other})")==0 and count("manager_message_effect")==0
    assert count("manager_pair_effect")==effects_before
    assignment=own(f"SELECT assignment_id FROM owner_codex_k1_pilot WHERE message={mid} AND connection_id='{cid}'")
    own(f"INSERT INTO manager_pair_effect(message_id,connection_id,approval,task_assignment_id) VALUES({mid},'{cid}',REPEAT('a',64),{assignment})")
    if outcome=="sent":
        own(f"UPDATE manager_pair_effect SET reply='Synthetic response' WHERE message_id={mid} AND connection_id='{cid}'")
    subprocess.run([*check_client,"stored-"+outcome],check=True)
    assert count(f"manager_pair_effect WHERE message_id={mid} AND connection_id='{cid}'")==1
    assert count(f"manager_pair_effect WHERE message_id={other}")==0

    # New messages can be reviewed for more than one legitimate connection. Only the
    # Codex subscription is a Codex transport target; a second review grants no send.
    claude=str(uuid.uuid4())
    own(f"""CALL readiness_personal_transition('claude','subscription','claude_manager_terminal','{claude}');
        CALL readiness_local_report('claude','subscription','claude_manager_terminal','{claude}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL);
        START TRANSACTION;CALL owner_manager_thread('claude','subscription','claude_manager_terminal','{claude}',NULL,NULL);COMMIT""")
    sql(f"""INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
         SELECT {project},agent_id,'lead','fixture','fixture' FROM readiness_connection WHERE connection_id='{claude}';
         INSERT INTO manager_export_reporter_scope VALUES({project},'{claude}','bin')""")
    msg=post()
    review(post('[{"name":"fixture.txt","data":"QUJD"}]'),failure=denied)
    review(msg,source="Other source",failure=denied)
    review(msg,expiry="UTC_TIMESTAMP()-INTERVAL 1 MINUTE",failure=denied)
    sql(f"CALL manager_review_pair_export({msg},'{cid}',{project},'pilot',SHA2('Private fixture',256),'test',UTC_TIMESTAMP()+INTERVAL 1 MINUTE)","nobody","denied")
    review(msg)
    review(msg,claude,failure="public_brief_required")
    handbook=sql("SELECT HEX(CONCAT(guide,CHAR(10,10),migration_task)) FROM owner_public_handbook WHERE revision=1")
    recipients='["codex","claude"]'
    public=f"CONVERT(0x{handbook} USING utf8mb4)"
    shared=own(f"CALL owner_post_addressed({thread},UUID(),{public},'[]','{recipients}','{recipients}')")
    for connection,export in ((cid,"'Distinct Codex fixture'"),(claude,public)):
        sql(f"""CALL manager_review_pair_export({shared},'{connection}',{project},'pilot',SHA2({public},256),
            {export},UTC_TIMESTAMP()+INTERVAL 5 MINUTE)""","bin")
    assert sql(f"SELECT COUNT(DISTINCT export_sha256) FROM manager_pair_review WHERE message_id={shared}")=="2"
    assert count(f"manager_pair_review WHERE message_id={shared}")==2
    assert count(f"owner_manager_pair_candidate WHERE message={shared}")==eligible(shared)==1
    # The current Codex pilot refuses an arbitrary reviewed text, even with a valid owner scope. Since
    # reviewed-codex-pair.sql the refusal comes from team_pilot_check_dispatch (FOLLOWS manager_pair_k1_require_attempt):
    # without the reviewed-pair setting a non-handbook Codex effect is reviewed_pair_unavailable.
    sql(f"INSERT INTO manager_pair_effect(message_id,connection_id,approval) VALUES({msg},'{cid}',REPEAT('a',64))","nobody","reviewed_pair_unavailable")
    assert count(f"manager_pair_effect WHERE message_id={msg}")==0
    own("""CALL owner_change_setup_roster(UUID(),3,'managers','3','["codex","claude","qwen"]')""")
    triple=post(members='["codex","claude","qwen"]')
    review(triple)
    assert own(f"SELECT recipients FROM owner_manager_pair_candidate WHERE message={triple}")=="claude,codex,qwen"
    for off,on in [
        (f"UPDATE project_member SET is_active={{}} WHERE project_id={project} AND agent_id={agent}",(0,1)),
        (f"UPDATE owner_message SET body={{}} WHERE id={msg}",("'Changed source'","'Private fixture'")),
        (f"UPDATE manager_pair_review SET valid_until=UTC_TIMESTAMP(){{}}INTERVAL 5 MINUTE WHERE message_id={msg}",("-","+")),
    ]:
        sql(off.format(on[0]));assert not eligible(msg)
        sql(off.format(on[1]));assert eligible(msg)
    current=own(f"SELECT manager_thread FROM owner_manager_pair_candidate WHERE message={msg}")
    own(f"START TRANSACTION;CALL owner_manager_thread('codex','subscription','chatgpt_device','{cid}',{current},UUID());COMMIT")
    assert not eligible(msg)
    fresh=post()
    review(fresh);assert eligible(fresh)
    sql(f"DELETE FROM manager_pair_scope WHERE thread_id={thread}")
    historical=post()
    sql(scope)
    review(historical,failure=denied)
    assert not eligible(fresh)
    assert count("manager_pair_effect")==1


if __name__=="__main__":
    if sys.argv[1]=="--client":
        _,_,sock,t,c,m,other,outcome=sys.argv
        client(sock,int(t),c,int(m),int(other),outcome)
    elif sys.argv[1]=="--registered":
        from functools import partial
        from test_codex_k1_pilot import test
        _,_,prefix,sock,outcome=sys.argv
        assert outcome in ("sent","uncertain")
        test(prefix,sock,None,registered_scenario=partial(verified_scenario,outcome))
        print("PASS",outcome,"registered schema: direct branch refused (2001373), stored receipt replayed, scope isolation")
    else:
        import qa_ai_switch
        with qa_ai_switch.switch("on"):
            for outcome in ("sent","uncertain"):
                subprocess.run(["bash","tools/test-manager-bootstrap.sh","manager-pair-export-"+outcome],
                               cwd=ROOT,env=dict(os.environ,B=str(Path(sys.argv[1]).resolve())),check=True)
