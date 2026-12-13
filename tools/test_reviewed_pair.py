# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated current-schema integration; the synthetic reporter and console have distinct DB identities.
2001373 (R6b): the direct branch of a Codex chatgpt_device selection is refused; stored receipts stay readable."""
from pathlib import Path
import os
import pwd
import tempfile
import runpy
import subprocess
import sys
import time
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
from agent_dispatch import Session
from maria_owner import OwnerStore
from manager_message import handle
from onboarding import Onboarding
from owner_setup import SetupConflict
from risk_consent import terms, unix_actor

CANONICAL = os.environ.get("NEXUS_QA_CANONICAL_SINGLE") == "1"
RECIPIENTS = ["codex"] if CANONICAL else ["codex", "claude", "grok"]
SAFE = "Reviewed question about a public example."
PRIVATE = "Fixture-only original not approved for export."


def seed(socket):
    def sql(statement, user="root"):
        args = ["mariadb", "--no-defaults", "--socket="+socket, "-Ns", "nexus"]
        if user != "root":
            args = ["runuser", "-u", user, "--", *args]
        return subprocess.check_output(args, input=statement, text=True).strip()
    def owner(statement):
        return sql(statement, "nobody")
    assert sql("SELECT state FROM schema_migration WHERE unit_id='0059'") == "applied"
    assert sql("SELECT enabled FROM reviewed_codex_pair_setting WHERE singleton=1") == "0"
    _, digest = terms(ROOT / "foundation/START.md")
    actor = unix_actor(pwd.getpwnam("nobody").pw_uid)
    sql(f"""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner');
        INSERT INTO risk_owner_install VALUES (1,UUID(),@o,'{actor}');
        INSERT INTO risk_owner_terms VALUES ('{digest}','fixture');
        INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
        SELECT instance_id,owner_id,'{digest}',1 FROM risk_owner_install;
        INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by)
        VALUES('ordinary','Ordinary','active','fixture',@o,'fixture')""")
    owner("""CALL owner_change_setup_roster(UUID(),0,'managers','3','["codex","claude","grok"]');
          CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);
          CALL owner_change_setup_roster(UUID(),2,'path','new',NULL);
          CALL readiness_bind_selected_managers()""")
    tid = int(owner("SELECT id FROM owner_console_threads WHERE thread_key='first'"))
    cid = str(uuid.uuid4())
    owner(f"""CALL readiness_personal_transition('codex','subscription','chatgpt_device','{cid}');
        CALL readiness_local_report('codex','subscription','chatgpt_device','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL);
        START TRANSACTION;CALL owner_manager_thread('codex','subscription','chatgpt_device','{cid}',NULL,NULL);COMMIT""")
    pid = int(sql("SELECT id FROM project WHERE project_key='ordinary'"))
    if CANONICAL:
        sql("""INSERT INTO owner_thread(thread_key,title,owner_id)
             SELECT UUID(),'Synthetic canonical thread',owner_id FROM owner_thread WHERE thread_key='first'""")
        tid = int(sql("SELECT id FROM owner_thread WHERE title='Synthetic canonical thread'"))
        # Only the installer side is synthetic. The installed 0060 projection,
        # capture trigger and sender are exercised without replacing any of them.
        assert sql("SELECT state FROM schema_migration WHERE unit_id='0060'") == "applied"
        assert not owner(f"SELECT provider_key FROM owner_console_thread_members WHERE thread_id={tid}")
        sql("""CREATE TABLE qa_install_binding(thread_id INT UNSIGNED PRIMARY KEY,project_id BIGINT UNSIGNED,
                     owner_id BIGINT UNSIGNED,generation BIGINT UNSIGNED,scope_epoch CHAR(36) CHARACTER SET ascii COLLATE ascii_bin);
               CREATE OR REPLACE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER VIEW owner_canonical_project_thread AS
                     SELECT thread_id,project_id,owner_id,generation,scope_epoch FROM qa_install_binding""")
        owner(f"CALL owner_edit_project_manager({pid},'{cid}',0,1)")
        epoch = str(uuid.uuid4())
        sql(f"""INSERT INTO manager_pair_scope(thread_id,project_id,scope_epoch,policy_revision,valid_until)
                VALUES({tid},{pid},'{epoch}','policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR)""")
        bind = f"INSERT INTO qa_install_binding SELECT {tid},{pid},owner_id,1,'{epoch}' FROM owner_thread WHERE thread_key='first'"
        sql(bind)
        assert owner(f"SELECT provider_key FROM owner_console_thread_members WHERE thread_id={tid}") == "codex"
    recipients = '["' + '","'.join(RECIPIENTS) + '"]'
    def message(text=PRIVATE):
        return int(owner(f"""CALL owner_post_addressed({tid},UUID(),'{text}','[]','{recipients}','{recipients}')"""))
    unbound = message()
    if not CANONICAL:
        sql(f"""INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
            SELECT {pid},agent_id,'lead','fixture','fixture' FROM readiness_connection WHERE connection_id='{cid}'""")
    sql(f"""INSERT INTO manager_export_policy VALUES({pid},'policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
        INSERT INTO manager_export_reporter_scope VALUES({pid},'{cid}','bin');
        CREATE USER 'bin'@'localhost' IDENTIFIED VIA unix_socket;
        GRANT nexus_manager_export_reporter TO 'bin'@'localhost';
        SET DEFAULT ROLE nexus_manager_export_reporter FOR 'bin'@'localhost';
        INSERT IGNORE INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until)
        VALUES({tid},{pid},'policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
        CALL team_pilot_set('codex',1)""")
    if CANONICAL:
        assert owner(f"SELECT provider_key FROM owner_console_thread_members WHERE thread_id={tid}") == "codex"
        try:
            print("QA before HTTP compose: " + owner(f"SELECT COUNT(*) FROM owner_console_thread_members WHERE thread_id={tid} AND BINARY provider_key=BINARY 'codex' LOCK IN SHARE MODE"),flush=True)
        except subprocess.CalledProcessError:
            raise AssertionError("presented recipient not lockable in registered projection")
        mid, no_review, lost = map(int, subprocess.check_output(
            ["runuser","-u","nobody","--",sys.executable,"-B",__file__,"compose",str(tid)],text=True).split())
    else:
        mid, no_review, lost = message(), message(), message("Second synthetic original.")
    for reviewed_id, original, safe in ((mid, SAFE if CANONICAL else PRIVATE, SAFE), (lost, "Second synthetic original.", "synthetic server failure")):
        sql(f"CALL manager_review_pair_export({reviewed_id},'{cid}',{pid},'policy-1',SHA2('{original}',256),'{safe}',UTC_TIMESTAMP()+INTERVAL 10 MINUTE)", "bin")
    if CANONICAL:
        sql("DELETE FROM qa_install_binding")
        assert sql(f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={mid}")=="0"
        sql(bind)
        sql("UPDATE qa_install_binding SET generation=2")
        assert sql(f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={mid}")=="0"
        assert sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={mid}")=="0"
        assert sql(f"SELECT COUNT(*) FROM owner_message WHERE id={mid}")=="1"
        # Restore the original fixture binding solely to exercise its approved send.
        sql("UPDATE qa_install_binding SET generation=1")
        assert sql(f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={mid}")=="1"
    cmd=["runuser","-u","nobody","--",sys.executable,"-B",__file__,"client",socket,str(tid),cid,str(mid),str(unbound),str(no_review),str(lost)]
    effects_before=sql("SELECT COUNT(*) FROM manager_pair_effect")
    subprocess.run(cmd+["off"],check=True)
    sql("UPDATE reviewed_codex_pair_setting SET enabled=1 WHERE singleton=1")
    subprocess.run(cmd+["on"],check=True)
    # 2001373: nothing was handed over on the direct branch, under any message.
    assert sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id IN ({mid},{lost},{no_review})")=="0"
    assert sql("SELECT COUNT(*) FROM manager_pair_effect")==effects_before
    assert sql("SELECT COUNT(*) FROM manager_message_effect")=="0"
    # Results stored before the guard stay readable: one answered, one uncertain (fixtures through the owner's grant
    # while the reviewed route is enabled, as the console stored them).
    owner(f"""INSERT INTO manager_pair_effect(message_id,connection_id,approval) VALUES({mid},'{cid}',REPEAT('a',64)),({lost},'{cid}',REPEAT('b',64));
        UPDATE manager_pair_effect SET reply='Local plan.' WHERE message_id={mid} AND connection_id='{cid}'""")
    subprocess.run(cmd+["replay"],check=True)
    assert sql("SELECT COUNT(*) FROM manager_pair_effect")==str(int(effects_before)+2)
    # Reconnect an entirely different generation. The original evidence is still bound
    # to its own recipient/message even when the current account cannot send.
    if CANONICAL:
        stale = message("Synthetic account rotation")
        sql(f"CALL manager_review_pair_export({stale},'{cid}',{pid},'policy-1',SHA2('Synthetic account rotation',256),'Reviewed generation test',UTC_TIMESTAMP()+INTERVAL 10 MINUTE)", "bin")
        assert sql(f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={stale}")=="1"
        stale_cmd = cmd.copy()
        stale_cmd[-4] = str(stale)
        # No approval can be obtained on the direct branch (2001373); a retired account's old approval stays unusable.
        assert subprocess.check_output(stale_cmd+["preview_rotation"],text=True).strip()=="refused"
        digest = "0"*64
    owner(f"CALL readiness_personal_transition('codex','subscription','chatgpt_device','{uuid.uuid4()}')")
    if CANONICAL:
        assert sql(f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={stale}")=="0"
        subprocess.run(stale_cmd+["confirm_rotation"],env=dict(os.environ,NEXUS_QA_OLD_APPROVAL=digest),check=True)
        assert sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={stale}")=="0"
    sql("UPDATE reviewed_codex_pair_setting SET enabled=0 WHERE singleton=1")
    sql("CALL team_pilot_set('codex',0)")
    subprocess.run(cmd+["receipt"],check=True)
    assert sql(f"SELECT COUNT(*),COUNT(task_assignment_id) FROM manager_pair_effect WHERE message_id={mid}").split()==["1","0"]
    assert sql(f"SELECT COUNT(*),COUNT(reply) FROM manager_pair_effect WHERE message_id={lost}").split()==["1","0"]
    from test_manager_public_pickup import owner_web
    with tempfile.TemporaryDirectory() as tmp:
        directory=Path(tmp)
        directory.chmod(0o711)
        env=dict(os.environ)
        with owner_web(directory,socket,env):
            subprocess.run(cmd+["http_history"],env=env,check=True)
    assert sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id IN ({mid},{lost},{no_review})")=="2"
    print("PASS one durable effect per message, no migration assignment; both receipts survive switches off")


def client(socket,tid,cid,mid,unbound,no_review,lost,phase):
    tid,mid=int(tid),int(mid)
    if phase=="http_history":
        from test_manager_public_pickup import personal_http
        for _ in range(2):
            call=personal_http()
            for message, expected in ((int(lost),dict(state="uncertain",connection_id=cid)),
                                      (mid,dict(state="answered",connection_id=cid,reply="Local plan.")),
                                      (int(no_review),None)):
                row=call(dict(action="team_targets",thread=tid,message=message))
                assert row["delivery_receipts"]=={key:([expected] if key=="codex" and expected else []) for key in RECIPIENTS}, row
        print(f"PASS owner HTTP reload: 2 separately reviewed messages x {len(RECIPIENTS)} recipient(s), changed generation, unreviewed control")
        return
    service=Onboarding(OwnerStore(socket))
    req=dict(thread=tid,message=mid)
    def targets(message=mid):
        return handle(service,dict(thread=tid,message=message,action="team_targets"))["targets"]
    read=dict(req,action="preview",target_connection_id=cid)
    assert targets(int(unbound))==targets(int(no_review))==[]
    if phase=="preview_rotation":
        try:handle(service,read)
        except SetupConflict as e:assert str(e)=="codex_work_session_required", e
        else:raise AssertionError("direct branch accepted")
        print("refused")
        return
    if phase=="confirm_rotation":
        try:
            handle(service,dict(read,action="send",connection_id=cid,confirm=True,accept_charges=False,
                                digest=os.environ["NEXUS_QA_OLD_APPROVAL"]))
        except SetupConflict as exc:
            assert str(exc)=="manager_export_review_changed", exc
        else:
            raise AssertionError("an approval for a retired account was reused")
        return
    if phase=="off":
        assert targets()==[]
        try:handle(service,read)
        except SetupConflict as error:assert str(error)=="public_team_brief_required"
        else:raise AssertionError("ordinary opt-in was bypassed")
        return
    if phase=="receipt":
        historical = targets()
        assert len(historical)==1
        assert {k:v for k,v in historical[0].items() if v is not None}==dict(provider="codex",connection_id=cid,state="sent",reply="Local plan.")
        assert handle(service,read)["reply"]=="Local plan."
        assert handle(service,dict(read,message=int(lost)))["state"]=="uncertain"
        # With the pilot off a stored result is read only through the preview; a send is refused before any read.
        for message,approval in ((int(mid),"a"*64),(int(lost),"b"*64)):
            try:handle(service,dict(read,message=message,action="send",connection_id=cid,confirm=True,accept_charges=False,digest=approval))
            except SetupConflict as e:assert str(e)=="manager_pair_export_unavailable", e
            else:raise AssertionError("send accepted while the pilot is off")
        return
    if phase=="replay":
        # 2001373: a stored result (sent and uncertain) replays on send as the same receipt, without a provider call.
        def forbidden(*args, **kwargs):
            raise AssertionError("provider reached while replaying a stored result")
        with patch("codex_adapter.plan",side_effect=forbidden),patch("codex_adapter.execute_public_pilot",side_effect=forbidden),\
                patch("agent_dispatch.collect",side_effect=forbidden):
            for message,approval,state in ((int(mid),"a"*64,"sent"),(int(lost),"b"*64,"uncertain")):
                probe=dict(read,message=message)
                receipt=handle(service,probe)
                assert receipt["state"]==state, receipt
                replay=handle(service,dict(probe,action="send",connection_id=cid,confirm=True,accept_charges=False,digest=approval))
                assert replay==receipt, (replay, receipt)
        print("PASS 2001373 stored sent and uncertain receipts replay on send unchanged, no provider call")
        return
    # 2001373 (architect 12. 12., R6b): the reviewed text of a Codex chatgpt_device selection goes only through its work
    # session; the direct branch is refused at preview and at send before any effect or provider call.
    review=[dict(provider="codex",connection_id=cid,state="review")]
    assert targets()==review
    def forbidden(*args, **kwargs):
        raise AssertionError("provider reached on a refused direct branch")
    with patch("codex_adapter.plan",side_effect=forbidden),patch("codex_adapter.execute_public_pilot",side_effect=forbidden),\
            patch("agent_dispatch.collect",side_effect=forbidden):
        for message in (mid,int(lost)):
            probe=dict(read,message=message)
            for payload in (probe,dict(probe,action="send",connection_id=cid,confirm=True,accept_charges=False,digest="0"*64)):
                try:handle(service,payload)
                except SetupConflict as e:assert str(e)=="codex_work_session_required", e
                else:raise AssertionError("direct branch accepted")
    assert targets()==review
    print("PASS 2001373 reviewed pair: preview and send refused with codex_work_session_required, no provider call")

if __name__=="__main__":
    if sys.argv[1]=="client":client(*sys.argv[2:])
    elif sys.argv[1]=="compose":
        from test_manager_public_pickup import personal_http
        call=personal_http()
        for text in (SAFE, PRIVATE, "Second synthetic original."):
            row=call(dict(action="message",body=text,thread=int(sys.argv[2]),recipients=["codex"],
                          request_id=str(uuid.uuid4())), "/change")
            assert row["agent_received"] is False
            print(row["message_id"])
    elif CANONICAL:
        from test_manager_public_pickup import owner_web
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            folder.chmod(0o711)
            os.environ["PYTHONPATH"]=str(ROOT/"foundation")+os.pathsep+os.environ.get("PYTHONPATH","")
            os.environ["NEXUS_QA_P4_SYNTHETIC_OTHERS"]="1"
            with owner_web(folder,sys.argv[1],os.environ):
                seed(sys.argv[1])
    else:seed(sys.argv[1])
