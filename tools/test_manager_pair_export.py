# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise addressed Codex exports through the registered schema in two disposable databases."""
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

    def wire(text, mode, method):
        assert (text,mode,method)==(brief,"subscription","chatgpt_device")
        calls.append(text)
        if outcome=="uncertain":
            raise TimeoutError()
        return "Synthetic response"

    public=dict(target_connection_id=cid)
    if outcome=="disabled":
        assert not service.pair_export_enabled and request("team_targets")["targets"]==[]
        deny("manager_pair_export_unavailable",lambda:request("preview",**public))
        return
    assert service.pair_export_enabled
    assert request("preview")["state"]=="saved_local"
    assert request("preview",target_connection_id=str(uuid.uuid4()))["state"]=="saved_local"
    deny("message_unavailable",lambda:manager_message.handle(service,dict(action="team_targets",thread=thread+9999,message=message)))
    preview=request("preview",**public)
    assert preview["recipients"]=="claude,codex" and preview["preview"]==brief
    assignment=preview["assignment_id"]
    row=dict(provider="codex",connection_id=cid,assignment_id=assignment,state="review")
    assert request("team_targets")["targets"]==[row] and not calls
    send=dict(**public,connection_id=cid,assignment_id=assignment,digest=preview["digest"],confirm=True,accept_charges=False)
    for change in (dict(digest="0"*64),dict(connection_id=str(uuid.uuid4())),dict(confirm=False)):
        deny("manager_export_review_changed",lambda:request("send",**(send|change)))
    deny("codex_pilot_assignment_changed",lambda:request("send",**(send|dict(assignment_id=assignment+1))))
    def require(t,p,m,k,ready,expected):
        assert (t,p,m,k,expected)==(thread,"codex","subscription","chatgpt_device",cid)
    with patch.object(service.dispatch,"require",side_effect=require),patch("codex_adapter.execute_public_pilot",side_effect=wire):
        receipt=request("send",**send)
        assert receipt["state"]==outcome and receipt["connection_id"]==cid
        service.store=OwnerStore(socket)
        expected=row|dict(state=outcome)
        if outcome=="sent":
            expected["reply"]="Synthetic response"
        assert request("team_targets")["targets"]==[expected]
        assert request("send",**send)==receipt and calls==[brief]
        assert request("team_targets",other)["targets"]==[]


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
    sql("CALL team_pilot_set('codex',0)")
    subprocess.run([*check_client,"disabled"],check=True)
    sql("CALL team_pilot_set('codex',1)")
    subprocess.run([*check_client,outcome],check=True)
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
    # The current Codex pilot refuses an arbitrary reviewed text, even with a valid owner scope.
    sql(f"INSERT INTO manager_pair_effect(message_id,connection_id,approval) VALUES({msg},'{cid}',REPEAT('a',64))","nobody","codex_pilot_assignment_changed")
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
        print("PASS",outcome,"registered schema, exact assignment, durable replay and scope isolation")
    else:
        import qa_ai_switch
        with qa_ai_switch.switch("on"):
            for outcome in ("sent","uncertain"):
                subprocess.run(["bash","tools/test-manager-bootstrap.sh","manager-pair-export-"+outcome],
                               cwd=ROOT,env=dict(os.environ,B=str(Path(sys.argv[1]).resolve())),check=True)
