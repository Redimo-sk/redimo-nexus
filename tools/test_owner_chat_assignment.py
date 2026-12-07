# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""A narrow metadata resolver for a first conversation. No project scope or data export."""

def isolated_scope(local, root, aid, thread, mid, task, cid, pin, make_task, server, socket, env):
    assert (root/"foundation/p4-owner-chat-assignment.sql").is_file()
    local("root","GRANT EXECUTE ON PROCEDURE nexus.mcp_owner_chat_assignment TO daemon@localhost,bin@localhost")
    generation,attempt=local("root",f"SELECT c.generation,t.attempt_no FROM readiness_connection c JOIN task t ON t.id={task} WHERE c.connection_id='{cid}'").stdout.split()
    args=f"{task},{thread},{mid},'{cid}',{generation},{attempt},'{pin}'"
    call=f"CALL mcp_owner_chat_assignment({args})"
    expected=[str(task),str(mid),str(thread),cid,generation,attempt]
    # The outer disposable fixture needs its project for other tests. Disable every project
    # membership of this actor only for this check, then restore the exact active set.
    projects=local("root",f"SELECT project_id FROM project_member WHERE agent_id={aid} AND is_active").stdout.split()
    assert projects and all(p.isdigit() for p in projects)
    where=f"agent_id={aid} AND project_id IN ({','.join(projects)})"
    local("root",f"UPDATE project_member SET is_active=0 WHERE {where}")
    try:
        assert local("root",f"SELECT COUNT(*) FROM mcp_terminal_nomination WHERE agent_id={aid}").stdout.strip()=="0"
        assert local("daemon",call).stdout.split()==expected
        assert not local("daemon",call.replace(pin,'0'*64)).stdout.strip()
        assert not local("daemon",call.replace(f"{task},{thread},{mid},",f"{task},{thread},{mid+1},")).stdout.strip()
        foreign=local("bin",call,False)
        assert foreign.returncode or not foreign.stdout.strip()
        local("root",f"UPDATE task SET attempt_no=attempt_no+1 WHERE id={task}")
        assert not local("daemon",call).stdout.strip()
        local("root",f"UPDATE task SET attempt_no=attempt_no-1 WHERE id={task}")
        check_direct(local,root,aid,thread,cid,pin,make_task,server,socket,env)
    finally:
        local("root",f"UPDATE project_member SET is_active=1 WHERE {where}")
    print("PASS projectless first-thread assignment metadata only; wrong account, message, OS identity and changed assignment refused")
import hashlib
import json
import subprocess
import sys
import uuid
from pathlib import Path


def check_direct(local,root,aid,thread,cid,pin,make_task,server,socket,env):
    from test_manager_public_pickup import mcp_pickup,SAMPLE_REPLY
    for name in ("open","attach","next","pickup","reply","close"):
        local("root",f"GRANT EXECUTE ON PROCEDURE nexus.mcp_owner_chat_{name} TO daemon@localhost,bin@localhost")
    launched=subprocess.check_output(["runuser","-u","daemon","--",sys.executable,str(root/"tools/test_manager_public_pickup.py"),
                                     "--launcher",str(socket)],env=env,text=True)
    config,settings=json.loads(launched)
    argv=json.loads(config[config.index("--mcp-config")+1])["mcpServers"]["nexus"]["args"]
    assert "--owner-chat" in argv and "--terminal-account" in argv
    lease=settings["NEXUS_LEASE_SESSION"]
    epoch=int(argv[argv.index("--expect-epoch")+1]);first=int(argv[argv.index("--expect-thread")+1])
    assert first==thread
    sample="Prepare a numbered list of three synthetic folders."
    sha=hashlib.sha256(sample.encode()).hexdigest()
    def owner(action,*args):
        return json.loads(subprocess.check_output(["runuser","-u","nobody","--",sys.executable,__file__,"--http",action,*map(str,args)],
                                                 env=env,text=True))
    def conversation(tool,recipients):
        rid=str(uuid.uuid4())
        m=owner("post",rid,thread,sample,recipients)["message_id"]
        assert owner("post",rid,thread,sample,recipients)["message_id"]==m
        t=make_task(m)
        assert local("root",f"SELECT COUNT(*) FROM p4_owner_chat_intake WHERE message_id={m} AND thread_id={thread} AND source_sha='{sha}'").stdout.strip()=="1"
        assert tool(3,"next")["structuredContent"]["assignment"] is None
        # The real content decision is unresolved. This isolated fake permits only the
        # exact known synthetic sequence and an exact new intake, never other text.
        local("root",f"""CREATE OR REPLACE SQL SECURITY DEFINER VIEW p4_chat_content_permit AS
        SELECT i.message_id,i.source_sha,m.body AS export_text,i.source_sha AS export_sha FROM p4_owner_chat_intake i
        JOIN owner_message m ON m.id=i.message_id WHERE i.message_id={m} AND i.source_sha='{sha}' AND SHA2(m.body,256)='{sha}'""")
        assert tool(4,"next")["structuredContent"]["assignment"]=={"task_id":t,"thread_id":thread,"message_id":m}
        out=tool(5,"pickup_ceo",task_id=t)["structuredContent"]
        assert out["safe_text"]==sample and out["safe_sha256"]==sha
        assert tool(6,"pickup_ceo",task_id=t)["isError"]
        assert owner("state",thread,m)["targets"]==[dict(task_id=t,connection_id=cid,state="ceo_issued",provider="claude")]
        assert tool(7,"ack_ceo",task_id=t,receipt="A"*64)["isError"]
        assert tool(8,"ack_ceo",task_id=t,receipt=out["receipt"])["structuredContent"]["state"]=="received"
        assert owner("state",thread,m)["targets"][0]["state"]=="ceo_picked_up"
        for seq in (9,10):
            assert tool(seq,"reply_ceo",task_id=t,receipt=out["receipt"],reply=SAMPLE_REPLY)["structuredContent"]["state"]=="answered"
        assert tool(11,"reply_ceo",task_id=t,receipt=out["receipt"],reply="another")["isError"]
        local("root",f"UPDATE task SET attempt_no=attempt_no+1 WHERE id={t}")
        assert tool(12,"reply_ceo",task_id=t,receipt=out["receipt"],reply=SAMPLE_REPLY)["isError"]
        assert owner("state",thread,m)["targets"]==[dict(task_id=t,connection_id=cid,state="answered",reply=SAMPLE_REPLY,provider="claude")]
        assert local("root",f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={m}").stdout.strip()=="0"
    def excluded_origins(tool):
        # The account and thread still exist; local storage alone must never create an intake.
        for kind in ("legacy", "enriched", "attachment", "agent"):
            rid=str(uuid.uuid4())
            body=f"Synthetic origin regression {kind}"
            m=owner("sample",rid,thread,body,"claude",kind)["message_id"]
            assert local("root",f"SELECT COUNT(*) FROM p4_owner_chat_intake WHERE message_id={m}").stdout.strip()=="0"
            if kind=="legacy":
                assert owner("post",rid,thread,body,"claude")["message_id"]==m
                assert local("root",f"SELECT COUNT(*) FROM p4_owner_chat_intake WHERE message_id={m}").stdout.strip()=="0"
            assert tool(70,"next")["structuredContent"]["assignment"] is None
        print("PASS newly typed content distinguished from server addition, agent, attachment and historical replay")

    def interleaved(tool):
        # Both assignments use the same actor, first thread, generation and lease.
        # Only the source message/task and its individual receipt distinguish them.
        rows = []
        for label in ("alpha", "beta"):
            body = f"Synthetic folder {label}."
            message = owner("post", str(uuid.uuid4()), thread, body, "codex,claude,grok")["message_id"]
            rows.append((message, make_task(message), body, hashlib.sha256(body.encode()).hexdigest()))
        # Model exact separately approved outputs, without re-reading private message bodies.
        permits = " UNION ALL ".join(
            f"SELECT {mid} AS message_id, '{digest}' AS source_sha, "
            f"CONVERT(0x{body.encode().hex()} USING utf8mb4) AS export_text, '{digest}' AS export_sha"
            for mid, _, body, digest in rows
        )
        local("root", "CREATE OR REPLACE SQL SECURITY DEFINER VIEW p4_chat_content_permit AS " + permits)
        receipts = []
        for idx, (mid, task, body, digest) in enumerate(rows):
            result = tool(100+idx, "next")
            assert not result.get("isError"), result.get("content")
            assert result["structuredContent"]["assignment"] == dict(task_id=task, message_id=mid, thread_id=thread)
            picked = tool(102+idx, "pickup_ceo", task_id=task)["structuredContent"]
            assert (picked["task_id"], picked["safe_text"], picked["safe_sha256"]) == (task, body, digest)
            receipts.append(picked["receipt"])
        assert receipts[0] != receipts[1]
        for idx in (1, 0):
            mid, task, body, _ = rows[idx]
            wrong, right = receipts[1-idx], receipts[idx]
            for action, args in (("ack_ceo", {}), ("reply_ceo", {"reply":body})):
                assert tool(104+idx, action, task_id=task, receipt=wrong, **args)["isError"]
            assert owner("state", thread, mid)["targets"][0]["state"] == "ceo_issued"
            assert tool(106+idx, "ack_ceo", task_id=task, receipt=right)["structuredContent"]["state"] == "received"
            assert tool(108+idx, "reply_ceo", task_id=task, receipt=right, reply=body)["structuredContent"]["state"] == "answered"
        for mid, task, body, _ in rows:
            assert owner("state", thread, mid)["targets"] == [dict(task_id=task, connection_id=cid, state="answered", reply=body, provider="claude")]
        for _ in range(2):
            for mid, task, body, _ in reversed(rows):
                history = owner("state", thread, mid)
                assert (history["thread"], history["message"]) == (thread, mid)
                assert history["delivery_receipts"] == {
                    "codex": [], "grok": [],
                    "claude": [dict(task_id=task, connection_id=cid, state="answered", reply=body)]}
        print("PASS two messages on one thread and lease: swapped receipts rejected, reverse replies correlated in owner history")

    def check(tool):
        excluded_origins(tool)
        conversation(tool,"claude")
        conversation(tool,"codex,claude,grok")
        interleaved(tool)
    mcp_pickup(server,socket,env,0,lease,thread,cid,epoch,chat=check,waiting=True)
    print("PASS projectless personal HTTP compose, authorized restricted stdio worker, synthetic-only content, receipt and fresh owner history")


if __name__=="__main__":
    if sys.argv[1]=="--synthetic-provider-status":
        import os,runpy
        assert os.environ["NEXUS_QA_P4_SYNTHETIC_OTHERS"]=="1"
        assert {name for _,name in __import__("socket").if_nameindex()}=={"lo"}
        import maria_owner
        real = maria_owner.connected_recipients
        def sandbox_accounts(slots):
            active = {s["provider_key"] for s in slots if s["provider_key"] in ("codex","grok")}
            return active | real([s for s in slots if s["provider_key"] not in active])
        maria_owner.connected_recipients = sandbox_accounts
        # Test-only sources for ordinary local writes. Preserve the real HTTP and SQL handlers.
        from contextvars import ContextVar
        qa_available=ContextVar("qa_available",default=False)
        post=maria_owner.OwnerStore.post_addressed
        def qa_post(store,data,*,owner_input=None):
            text=data.get("body")
            if text=="Synthetic origin regression enriched":
                data={**data,"body":text+" + server context"}
            elif text=="Synthetic origin regression legacy" and not getattr(qa_post,"did_legacy",False):
                owner_input=None
                qa_post.did_legacy=True
            elif text=="Synthetic origin regression agent":
                owner_input=None
            token=qa_available.set(isinstance(text,str) and text.startswith("Synthetic origin regression "))
            try:
                return post(store,data,owner_input=owner_input)
            finally:
                qa_available.reset(token)
        maria_owner.OwnerStore.post_addressed=qa_post
        # The fixture has available accounts even when writing an attachment through the old local route.
        maria_owner.connected_recipients=lambda slots: sandbox_accounts(slots) | {s["provider_key"] for s in slots if qa_available.get() and s["provider_key"]=="claude"}
        sys.argv=sys.argv[2:]
        runpy.run_path(sys.argv[0],run_name="__main__")
        raise SystemExit
    from test_manager_public_pickup import personal_http
    call=personal_http()
    if sys.argv[2] in ("post","sample"):
        payload=dict(action="message",thread=int(sys.argv[4]),request_id=sys.argv[3],body=sys.argv[5],recipients=sys.argv[6].split(","))
        if sys.argv[2]=="sample" and sys.argv[7]=="attachment":
            payload["attachments"]=[{"name":"example.txt","data":"eA=="}]
        value=call(payload,"/change")
    else:
        value=call(dict(action="team_targets",thread=int(sys.argv[3]),message=int(sys.argv[4])))
    print(json.dumps(value))
