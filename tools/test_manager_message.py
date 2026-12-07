# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Real isolated DB and owner access; only official client/account transport is synthetic."""
from concurrent.futures import ThreadPoolExecutor
import os
import threading
import uuid
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))


def exercise(sock, thread, cid, ids):
    from maria_owner import OwnerStore
    import manager_message
    from owner_setup import SetupConflict
    store = OwnerStore(sock)
    # The manager message operations run only on a database whose register the real runner wrote
    # (test_agent_readiness.run(registered=True)); the schema gate is never replaced.
    assert os.environ.get("NEXUS_QA_REGISTERED") == "1", "the manager message test needs a runner-installed database"
    assert store.schema_status()["state"] == "ok", store.schema_status()
    calls = []
    entered, release = threading.Event(), threading.Event()
    def wire(prompt,mode,home,model,*,single_attempt):
        assert single_attempt
        assert mode == "subscription" and prompt.startswith("Public export ")
        calls.append(prompt)
        if prompt.endswith("1"):
            entered.set()
            assert release.wait(12)
        if prompt.endswith("3"):
            raise TimeoutError()
        return "Received " + prompt
    def require(main,provider,mode,method,ready,expected):
        assert expected==cid and thread!=main and (provider,mode,method)==("codex","subscription","chatgpt")
        return cid
    onboarding = SimpleNamespace(store=store,dispatch=SimpleNamespace(require=require),ready=lambda *args:True)
    with patch("codex_adapter.ready",return_value=True),patch("codex_adapter._run_plan",wire):
        for i,mid in enumerate(ids,1):
            req=dict(action="preview",thread=thread,message=mid)
            pre=manager_message.handle(onboarding,req)
            if i>=4:
                assert pre["state"]=="saved_local",(i,pre)
                continue
            assert pre["preview"]=="Public export "+str(i)
            send=dict(req,action="send",connection_id=cid,digest=pre["digest"],confirm=True,accept_charges=False)
            try:
                manager_message.handle(onboarding,dict(send,digest="0"*64))
            except SetupConflict:
                pass
            else:
                raise AssertionError("unapproved export")
            if i==1:
                with ThreadPoolExecutor(1) as pool:
                    pending=pool.submit(manager_message.handle,onboarding,send)
                    try:
                        assert entered.wait(10)
                        assert manager_message.handle(onboarding,send)["state"]=="uncertain"
                    finally:
                        release.set()
                    sent=pending.result()
            else:
                sent=manager_message.handle(onboarding,send)
            assert sent["state"]==("sent" if i<3 else "uncertain"),sent
            assert manager_message.handle(onboarding,send)==sent
        assert calls==["Public export 1","Public export 2","Public export 3"]
    print("PASS two reviewed replies to the same manager; timeout stays uncertain; replay adds zero calls; no source text or attachments exported.")


def refused(sock, thread):
    """A fixture without the runner's register: the schema gate stays closed and every operation is refused."""
    from maria_owner import OwnerStore, SchemaNotVerified
    import manager_message
    store = OwnerStore(sock)
    state = store.schema_status()["state"]
    assert state != "ok", state
    onboarding = SimpleNamespace(store=store,dispatch=SimpleNamespace(require=lambda *a:None),ready=lambda *args:True)
    for action in ("team_targets","preview"):
        try:
            manager_message.handle(onboarding,dict(action=action,thread=thread,message=1))
        except SchemaNotVerified:
            continue
        raise AssertionError("manager message %s passed the closed schema gate" % action)
    try:
        store.post_addressed({"action":"message","thread":thread,"request_id":"00000000-0000-4000-8000-000000000001",
                              "body":"Synthetic refused message","recipients":["codex"]})
    except SchemaNotVerified:
        pass
    else:
        raise AssertionError("post_addressed passed the closed schema gate")
    print("PASS without the runner's register (%s): manager message and addressed message refused by the schema gate." % state)


def unregistered(local,sock,env,thread,cid):
    subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--client-refused",str(sock),str(thread)],env=env,check=True)


def seeded(local,sock,env,thread,cid):
    from risk_consent import terms
    for name in ("risk-consent.sql","manager-message.sql"):
        local("root",(ROOT/"foundation"/name).read_text(encoding="utf-8").rstrip(";\n"))
    _,digest=terms(ROOT/"foundation/START.md")
    local("root",f"""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner');
        INSERT INTO risk_owner_install VALUES (1,UUID(),@o,'unix:65534:nobody');
        INSERT INTO risk_owner_terms VALUES ('{digest}','fixture');
        INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
        SELECT instance_id,owner_id,'{digest}',1 FROM risk_owner_install;
        SET @p=(SELECT id FROM project WHERE project_key='private');
        INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
        SELECT @p,c.agent_id,'lead','fixture','fixture' FROM readiness_connection c WHERE connection_id='{cid}';
        INSERT INTO manager_export_policy VALUES(@p,'fixture-policy-1',UTC_TIMESTAMP()+INTERVAL 2 HOUR);
        INSERT INTO manager_export_reporter_scope VALUES(@p,'{cid}','bin');
        GRANT nexus_manager_export_reporter TO bin@localhost""")
    ids=[]
    for i in range(1,8):
        files="""'[{"name":"fixture.txt","data":"QUJD"}]'""" if i==7 else "'[]'"
        mid=int(local("nobody",f"""CALL owner_post_addressed({thread},UUID(),'Private fixture {i}',{files},'["codex"]','["codex"]')""").stdout)
        ids.append(mid)
        if i==4:
            continue
        source=("wrong" if i==5 else f"Private fixture {i}")
        expiry=("UTC_TIMESTAMP()-INTERVAL 1 HOUR" if i==6 else "UTC_TIMESTAMP()+INTERVAL 1 HOUR")
        project_id=local("root","SELECT project_id FROM manager_export_policy").stdout.strip()
        stmt=f"CALL manager_review_text_export({mid},{project_id},'{cid}','fixture-policy-1',SHA2('{source}',256),'Public export {i}',{expiry})"
        assert local("nobody",stmt,False).returncode
        issuer=local("bin","SET ROLE nexus_manager_export_reporter;"+stmt,False)
        if i==6:
            assert issuer.returncode
        else:
            assert issuer.returncode==0,issuer.stderr
    assert local("nobody","DELETE FROM manager_export_policy",False).returncode
    local("root","SET GLOBAL init_connect=CONCAT('SET SESSION timestamp=',UNIX_TIMESTAMP(NOW(6)))")
    assert local("nobody","SELECT COUNT(*) FROM owner_manager_export_candidate").stdout.strip()=="3"
    subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--client",str(sock),str(thread),cid,*map(str,ids)],env=env,check=True)
    assert local("root","SELECT COUNT(*) FROM manager_message_effect WHERE reply IS NOT NULL").stdout.strip()=="2"
    assert local("root","SELECT COUNT(*) FROM manager_message_effect WHERE reply IS NULL").stdout.strip()=="1"
    local("root","DELETE FROM manager_export_reporter_scope")
    assert local("nobody","SELECT COUNT(*) FROM owner_manager_export_candidate").stdout.strip()=="0"
    assert local("nobody","SELECT COUNT(*) FROM manager_message_effect").stdout.strip()=="3"

def read_history(thread, ids):
    from test_manager_public_pickup import personal_http
    from owner_setup import SetupConflict
    call = personal_http()
    snapshot = call(None, "/state", method="GET")
    visible = {row["id"]:row for row in snapshot["message"]}
    mode = os.environ.get("NEXUS_QA_SINGLE_HISTORY")
    if mode:
        assert [row["id"] for row in snapshot["item"]] == [thread] and snapshot["first"] == thread
        assert set(visible) == {ids[0], ids[2], ids[3]}
        for pos, index in enumerate((0, 2, 3)):
            message = visible[ids[index]]
            assert message["recipients"] == ["codex"]
            expected = ({"state":"sent","reply":"Received Public export 1"}, {"state":"uncertain"}, None)[pos]
            assert message.get("manager_delivery") == (None if mode == "pre_effect" else expected)
        if mode == "pre_effect":
            assert call(dict(action="team_targets",thread=thread,message=ids[0]))["delivery_receipts"] == {"codex":[]}
        return
    for i, mid in enumerate(ids, 1):
        query = dict(action="team_targets", thread=thread, message=mid)
        row = call(query)
        expected = ([{"state":"answered", "reply":f"Received Public export {i}"}] if i <= 2 else
                    [{"state":"uncertain"}] if i == 3 else [])
        assert row["delivery_receipts"] == {"codex":expected}, row
        assert row["targets"] == [], row
        try:
            call(dict(query, thread=thread + 1))
        except SetupConflict as exc:
            assert str(exc) == "message_unavailable", exc
        else:
            raise AssertionError("receipt leaked into a different thread")


def seeded_history(local, sock, env, thread, cid):
    from test_manager_public_pickup import owner_web
    seeded(local, sock, env, thread, cid)
    ids = local("nobody", f"SELECT id FROM owner_console_messages WHERE thread_id={thread} ORDER BY id").stdout.split()
    assert len(ids) == 7
    with owner_web(sock.parent, sock, env):
        def read():
            subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--history",str(thread),*ids],
                           env=env,check=True)
        read()
        new_id = str(uuid.uuid4())
        assert local("nobody", f"CALL readiness_personal_transition('codex','subscription','chatgpt','{new_id}')").stdout.strip() == "1"
        assert local("root", f"SELECT COUNT(*) FROM readiness_selected WHERE connection_id='{new_id}'").stdout.strip() == "1"
        read()
        # Historical visibility fixture only. The actual sender requires a live manager
        # thread. Reproject three genuine messages under the first conversation after
        # login rotation; keep their original DB effects, and hide every other thread.
        first = int(local("nobody","SELECT id FROM owner_console_threads WHERE thread_key='first'").stdout)
        local("root", f"""INSERT INTO person(person_key,display_name,kind,source,created_by)
            VALUES('fixture-hidden','Synthetic','owner','fixture','fixture');
            UPDATE owner_thread SET owner_id=(SELECT id FROM person WHERE person_key='fixture-hidden') WHERE id<>{first};
            UPDATE owner_message SET thread_id={first} WHERE id IN ({ids[0]},{ids[2]},{ids[3]})""")
        thread = first
        env["NEXUS_QA_SINGLE_HISTORY"] = "first_only"
        read()
        # Emulate absence of the optional effect table without touching the actual rows.
        local("root","RENAME TABLE manager_message_effect TO fixture_saved_effect")
        try:
            env["NEXUS_QA_SINGLE_HISTORY"] = "pre_effect"
            read()
        finally:
            local("root","RENAME TABLE fixture_saved_effect TO manager_message_effect")
    assert local("nobody","SELECT COUNT(*) FROM manager_message_effect").stdout.strip() == "3"
    print("PASS separate HTTP owner sessions before/after account rotation: 2 distinct answers, 1 uncertain, 4 without evidence; original effects unchanged.")


if __name__=="__main__":
    if sys.argv[1]=="--client":
        try:
            exercise(sys.argv[2],int(sys.argv[3]),sys.argv[4],list(map(int,sys.argv[5:])))
        except Exception as exc:
            if exc.__context__: print(type(exc.__context__).__name__,flush=True)
            raise
    elif sys.argv[1]=="--history":
        read_history(int(sys.argv[2]), list(map(int, sys.argv[3:])))
    elif sys.argv[1]=="--client-refused":
        refused(sys.argv[2],int(sys.argv[3]))
    else:
        import test_agent_readiness
        # 1. On a database installed by the real runner: the manager message operations.
        os.environ["NEXUS_QA_REGISTERED"]="1"
        test_agent_readiness.run(Path(sys.argv[1]),personal_thread_check=seeded_history,registered=True)
        # 2. On the plain fixture without a register: the same operations are refused.
        del os.environ["NEXUS_QA_REGISTERED"]
        test_agent_readiness.run(Path(sys.argv[1]),personal_thread_check=unregistered)
