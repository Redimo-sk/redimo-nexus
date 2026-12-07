# SPDX-License-Identifier: AGPL-3.0-only
"""Unnumbered candidate only. Uses private MariaDB sockets and the exact installed public guide."""
import hashlib
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from contextlib import contextmanager
import http.client
import json
import os
import pwd
import socket as sockets
import time

def synthetic_subject():
    return dict(orgId="82fa2059-c3e0-4889-a75a-9b07db4c864a",
                loggedIn=True,authMethod="claude.ai",apiProvider="firstParty",subscriptionType="max",
                email="synteticky-agent-1@example.org")

SAMPLE_REPLY = "<demo>Ă„ËťubovoĂ„ÄľnÄ‚Ëť skÄ‚ĹźÄąË‡obnÄ‚Ëť vÄ‚Ëťsledok.</demo>"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))


@contextmanager
def owner_web(root, db, env, *, fixture_entry=None):
    assert Path("/proc/self/ns/net").stat().st_ino != Path("/proc/1/ns/net").stat().st_ino
    subprocess.run(["ip","link","set","lo","up"],check=True)
    with sockets.socket() as reserve:
        reserve.bind(("127.0.0.1",0))
        port=reserve.getsockname()[1]
    account=pwd.getpwnam("nobody")
    directory=root/"http"
    directory.mkdir(mode=0o700)
    os.chown(directory,account.pw_uid,account.pw_gid)
    path=directory/"owner.sock"
    def start():
        entry=[str(ROOT/"foundation/nexus.py")]
        if fixture_entry is not None:
            entry = [str(fixture_entry), "--fixture-web", *entry]
        if os.environ.get("NEXUS_QA_P4_SYNTHETIC_OTHERS")=="1":
            entry=[str(ROOT/"tools/test_owner_chat_assignment.py"),"--synthetic-provider-status",*entry]
        return subprocess.Popen([sys.executable,"-B",*entry,"--no-browser",
                          "--owner-socket",str(path),"--mariadb-socket",str(db),"--port",str(port)],
                         env=env,user=account.pw_uid,group=account.pw_gid,extra_groups=[])
    web=start()
    try:
        until=time.monotonic()+8
        while not path.is_socket() and web.poll() is None and time.monotonic()<until:
            time.sleep(.04)
        assert path.is_socket() and web.poll() is None
        env.update(NEXUS_TEST_OWNER_PORT=str(port),NEXUS_TEST_OWNER_SOCKET=str(path))
        def restart():
            nonlocal web
            previous = web.pid
            web.terminate()
            web.wait(8)
            web = start()
            until = time.monotonic()+12
            while time.monotonic()<until:
                if web.poll() is not None:
                    raise RuntimeError("restarted service exited")
                try:
                    with sockets.create_connection(("127.0.0.1",port),.2):
                        break
                except OSError:
                    time.sleep(.05)
            else:
                raise RuntimeError("restarted service did not listen")
            assert previous != web.pid
        global restart_test_web
        restart_test_web = restart
        yield
    finally:
        web.terminate()
        web.wait(8)


def personal_http():
    from owner_setup import SetupConflict
    def post(path,key,data,method="POST"):
        port=int(os.environ["NEXUS_TEST_OWNER_PORT"])
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
        try:
            conn.request(method,path,json.dumps(data) if method=="POST" else None,{"Content-Type":"application/json","X-Nexus-Key":key,
                                                       "Origin":f"http://127.0.0.1:{port}"})
            response=conn.getresponse()
            return response.status,json.loads(response.read())
        finally:
            conn.close()
    assert post("/manager-message","",{})[0]==403
    with sockets.socket(sockets.AF_UNIX) as channel:
        channel.connect(os.environ["NEXUS_TEST_OWNER_SOCKET"])
        channel.sendall(b"SESSION\n")
        ticket=channel.makefile("rb").readline().decode().strip()
    code,paired=post("/pair",ticket,{})
    assert code==200
    def call(data,path="/manager-message",method="POST"):
        code,row=post(path,paired["session"],data,method)
        if code==409: raise SetupConflict(row["error"])
        assert code==200,(code,row.get("error"))
        return row
    return call


def owner(sock, cid, task, approve):
    import manager_message
    from maria_owner import OwnerStore
    from manager_bootstrap import is_public_brief
    from owner_setup import SetupConflict
    from onboarding import Onboarding
    app = Onboarding(OwnerStore(sock))
    req = dict(task=task,target_connection_id=cid,action="preview_pickup")
    row=manager_message.handle(app,req)
    assert row["state"]=="needs_pickup_approval" and is_public_brief(row["preview"])
    if approve:
        req.update(action="approve_pickup",digest=row["approval"],confirm=True)
        for changed in (dict(confirm=False),dict(digest="0"*64)):
            try:
                manager_message.handle(app,dict(req,**changed))
            except SetupConflict:
                pass
            else:
                raise AssertionError("unconfirmed pickup")
        for _ in range(2):
            assert manager_message.handle(app,req)["state"]=="approved_for_pickup"


def check_status(sock,thread,message,task,cid,state):
    import manager_message
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    api=Onboarding(OwnerStore(sock))
    rows=manager_message.handle(api,dict(action="team_targets",thread=thread,message=message))["targets"]
    expected=[] if state=="absent" else [dict(provider="claude",task_id=task,connection_id=cid,state=state)]
    assert rows==expected,(rows,expected)


def mcp_pickup(server,socket,env,tid,lease,thread,cid,epoch,answer=False,ceo_text=None,chat=None,waiting=False):
    import json
    import select
    # Keep isolated Python mode, even when the real Ubuntu dependency is in a test prefix.
    prefix = str(Path(sys.argv[1])/"lib/python3/dist-packages")
    launch = "import runpy,sys;sys.path.append(sys.argv.pop(1));sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')"
    args=["runuser","-u","daemon","--",sys.executable,"-I","-B","-c",launch,prefix,__file__,"--mcp-test-status",server,"--terminal-account","--socket",str(socket)]
    if waiting:
        args += ["--await-chat-generation",cid]
    else:
        args += ["--expect-thread",str(thread),"--expect-generation",cid,"--expect-epoch",str(epoch)]
    if chat and not waiting:
        args.append("--owner-chat")
    proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=dict(env,NEXUS_LEASE_SESSION=lease))
    def exchange(i,method,params):
        obj=dict(jsonrpc="2.0",method=method,params=params)
        if i is not None:
            obj["id"]=i
        proc.stdin.write((json.dumps(obj)+"\n").encode())
        proc.stdin.flush()
        if i is not None:
            assert select.select([proc.stdout],[],[],10)[0],"MCP did not respond"
            response=json.loads(proc.stdout.readline())
            assert response.get("id")==i
            return response["result"]
    try:
        exchange(1,"initialize",{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}})
        exchange(None,"notifications/initialized",{})
        names=[x["name"] for x in exchange(2,"tools/list",{})["tools"]]
        if chat:
            assert set(names)=={"next","pickup_ceo","ack_ceo","reply_ceo"}
            def tool(idx,name,**arguments):
                return exchange(idx,"tools/call",{"name":name,"arguments":arguments})
            if waiting:
                assert tool(61,"next")["isError"]
                assert not tool(62,"next").get("isError")
            chat(tool)
            return
        assert "pickup_public" in names
        if ceo_text:
            args={"name":"pickup_ceo","arguments":{"task_id":tid}}
            row=exchange(3,"tools/call",args)["structuredContent"]
            receipt=row.pop("receipt")
            assert len(receipt)==64
            assert row=={"task_id":tid,"safe_text":ceo_text,"safe_sha256":hashlib.sha256(ceo_text.encode()).hexdigest()}
            assert exchange(4,"tools/call",args)["isError"]
            assert exchange(40,"tools/call",{"name":"ack_ceo","arguments":{"task_id":tid,"receipt":"A"*64}})["isError"]
            assert exchange(41,"tools/call",{"name":"ack_ceo","arguments":{"task_id":tid,"receipt":receipt}})["structuredContent"]["state"]=="received"
            for seq in (5,6):
                result=exchange(seq,"tools/call",{"name":"reply_ceo","arguments":{"task_id":tid,"receipt":receipt,"reply":SAMPLE_REPLY}})
                assert result.get("structuredContent")=={"state":"answered","task_id":tid},result
            assert exchange(7,"tools/call",{"name":"reply_ceo","arguments":{"task_id":tid,"receipt":receipt,"reply":"different"}})["isError"]
            return receipt
        result=exchange(3,"tools/call",{"name":"pickup_public","arguments":{"task_id":tid}})
        assert not result.get("isError"),result.get("content")
        row=result["structuredContent"]
        import manager_bootstrap
        assert set(row)=={"task_id","export_text","export_sha256"} and row["task_id"]==tid
        assert manager_bootstrap.is_public_brief(row["export_text"]) and row["export_sha256"]==manager_bootstrap.DIGEST
        assert exchange(4,"tools/call",{"name":"pickup_public","arguments":{"task_id":tid}})["isError"]
        if answer:
            def submit(seq,text):
                return exchange(seq,"tools/call",{"name":"reply_public","arguments":{"task_id":tid,"reply":text}})
            for seq in (5,6):
                assert submit(seq,SAMPLE_REPLY)["structuredContent"]=={"task_id":tid,"state":"answered"}
            assert submit(7,"A different reply")["isError"]

    finally:
        proc.stdin.close()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def scenario(local,socket,env,private,codex,provider):
    import test_manager_message
    import manager_bootstrap
    test_manager_message.seeded(local,socket,env,private,codex)
    raw_local = local
    def local(user, sql, check=True):
        result=raw_local(user,sql,False)
        if check and result.returncode:
            raise AssertionError(result.stderr.splitlines()[-1])
        return result
    def install(rel):
        local("root",(ROOT/rel).read_text().rstrip(";\n"))
    # Every positive check below runs on the schema the runner installed and registered (all units of the
    # release manifest). Nothing is reinstalled over it in the ordinary run. Schema-changing cases follow the
    # last positive check (incomplete_schema); only the separate NEXUS_QA_HISTORICAL=1 run rewrites units.
    server=Path(sys.argv[3]).resolve()
    local("nobody", """CALL owner_change_setup_roster(UUID(),2,'managers','3','["codex","claude","grok"]')""")
    local("nobody","CALL readiness_bind_selected_managers()")
    cid=str(uuid.uuid4())
    mode,method,proof = ("subscription","claude_manager_terminal","official_app") if provider=="claude" else ("api","fixture","official_api")
    import claude_manager_scope
    account_pin = claude_manager_scope.account_pin(synthetic_subject())
    assert account_pin is not None
    assert local("nobody",f"CALL readiness_personal_transition('{provider}','{mode}','{method}','{cid}')").stdout.strip()=="1"
    local("nobody",f"CALL readiness_local_report('{provider}','{mode}','{method}','{cid}',UTC_TIMESTAMP(3),1,'ready','{proof}',NULL,NULL)")
    local("nobody",f"CALL owner_manager_thread('{provider}','{mode}','{method}','{cid}',NULL,NULL)")
    def scalar(sql):
        return local("root",sql).stdout.strip()
    project=int(scalar("SELECT project_id FROM manager_export_policy"))
    thread=int(scalar(f"SELECT MIN(id) FROM owner_thread WHERE project_id={project}"))
    aid=int(scalar(f"SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}'"))
    agent=scalar(f"SELECT agent_key FROM agent WHERE id={aid}")
    local("root",f"""INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
     VALUES({project},{aid},'lead','fixture','fixture');
     INSERT INTO task_agent_scope VALUES({aid},{thread});
     UPDATE agent SET trust_level_code='D2' WHERE id={aid};
     INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('daemon',{aid},task_now()-INTERVAL 1 MINUTE);
     GRANT EXECUTE ON PROCEDURE nexus.agent_public_pickup TO daemon@localhost,bin@localhost;
     GRANT EXECUTE ON PROCEDURE nexus.mcp_claude_launch_scope TO daemon@localhost;
     GRANT EXECUTE ON PROCEDURE nexus.mcp_terminal_launch_scope TO daemon@localhost,bin@localhost;
     GRANT EXECUTE ON PROCEDURE nexus.mcp_lease_attach TO daemon@localhost;
     GRANT EXECUTE ON PROCEDURE nexus.mcp_presence_beat TO daemon@localhost;
     INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until)
     VALUES({thread},{project},'fixture-policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
     INSERT INTO manager_export_reporter_scope VALUES({project},'{cid}','bin')""")
    for proc in ("mcp_terminal_offer","mcp_terminal_confirm_offer","mcp_terminal_resume_scope","mcp_terminal_confirm"):
        local("root",f"GRANT EXECUTE ON PROCEDURE nexus.{proc} TO daemon@localhost,bin@localhost")
    if provider=="grok":
        # Comparable fixture: the same login, grants and nomination row, already holding the exact account
        # pin as if confirmed. The current routine still issues no lease to a non-terminal connection.
        local("root",f"""INSERT INTO mcp_terminal_account VALUES('{cid}','daemon',SHA2(CONCAT('{cid}',':','{account_pin}'),256),
          task_now()+INTERVAL 1 HOUR)""")
        assert not local("daemon","CALL mcp_terminal_offer()").stdout.strip()
        assert local("daemon",f"CALL mcp_terminal_confirm('{cid}','{account_pin}')").stdout.strip()=="0"
    if provider=="claude":
        local("root",f"INSERT INTO mcp_terminal_account VALUES('{cid}','daemon',NULL,task_now()+INTERVAL 1 HOUR)")
        assert not local("daemon",f"CALL mcp_terminal_launch_scope('{uuid.uuid4()}','{account_pin}')").stdout.strip()
        assert local("bin",f"CALL mcp_terminal_confirm('{cid}','{account_pin}')",False).returncode
        shown=local("daemon","CALL mcp_terminal_offer()").stdout.strip().split("\t",4)
        assert len(shown)==5 and shown[0]==cid
        assert not local("bin","CALL mcp_terminal_offer()").stdout.strip()
        assert local("daemon",f"CALL mcp_terminal_confirm_offer('{cid}',{shown[1]},{shown[2]},{int(shown[3])+1},'{account_pin}')").stdout.strip()=="0"
        assert local("daemon",f"CALL mcp_terminal_confirm_offer('{cid}',{shown[1]},{shown[2]},{shown[3]},'{account_pin}')").stdout.strip()=="1"
        subprocess.run(["runuser","-u","daemon","--",sys.executable,__file__,"--holder",str(socket),cid],check=True,env=env)
        for expected_pin,expected_result in ((account_pin,'1'),(account_pin,'1'),('0'*64,'0')):
            assert local("daemon",f"CALL mcp_terminal_confirm('{cid}','{expected_pin}')").stdout.strip()==expected_result
        assert not local("daemon",f"CALL mcp_claude_launch_scope('{uuid.uuid4()}')").stdout.strip()
        assert not local("daemon",f"CALL mcp_terminal_launch_scope('{uuid.uuid4()}','{'0'*64}')").stdout.strip()
        local("root","GRANT EXECUTE ON PROCEDURE nexus.mcp_terminal_binding_matches TO daemon@localhost,bin@localhost")
        assert local("daemon",f"CALL mcp_terminal_binding_matches('{cid}','{account_pin}')").stdout.strip()=="1"
        assert local("bin",f"CALL mcp_terminal_binding_matches('{cid}','{account_pin}')").stdout.strip()=="0"
        # Access methods cannot be changed in place; a complete API replacement is tested below.
        assert local("root",f"UPDATE readiness_connection SET access_mode='api',access_method='anthropic_api' WHERE connection_id='{cid}'",False).returncode
        local("root",f"UPDATE mcp_terminal_account SET valid_until=task_now()-INTERVAL 1 SECOND WHERE connection_id='{cid}'")
        assert not local("daemon",f"CALL mcp_terminal_launch_scope('{uuid.uuid4()}','{account_pin}')").stdout.strip()
        local("root",f"UPDATE mcp_terminal_account SET valid_until=task_now()+INTERVAL 1 HOUR WHERE connection_id='{cid}'")
    def launch():
        lease=str(uuid.uuid4())
        scope=local("daemon",f"CALL mcp_terminal_launch_scope('{lease}','{account_pin}')").stdout.strip()
        return lease,scope
    if os.environ.get("NEXUS_QA_G6")=="1" and provider=="claude":
        lease,scope=launch()
        version,main_thread,generation,epoch=scope.split()
        assert generation==cid
        local("daemon",f"CALL mcp_lease_attach('{lease}',{main_thread},'{cid}',{epoch})")
        restart_test_web()
        assert scalar(f"SELECT state FROM mcp_launch_lease WHERE lease_uuid='{lease}'")=="revoked"
        assert scalar(f"SELECT authenticated FROM readiness_report WHERE connection_id='{cid}'")=="0"
        assert scalar(f"SELECT COUNT(*) FROM readiness_selected WHERE connection_id='{cid}'")=="1"
        def resume(pin):
            return local("daemon",f"CALL mcp_terminal_resume_scope('{uuid.uuid4()}','{pin}')").stdout.strip()
        assert not resume('0'*64)
        local("root",f"UPDATE mcp_terminal_account SET valid_until=task_now()-INTERVAL 1 SECOND WHERE connection_id='{cid}'")
        assert not resume(account_pin)
        local("root",f"UPDATE mcp_terminal_account SET valid_until=task_now()+INTERVAL 1 HOUR WHERE connection_id='{cid}'")
        local("root",f"DELETE FROM task_agent_scope WHERE thread_id={thread} AND agent_id={aid}")
        assert not resume(account_pin)
        local("root",f"INSERT INTO task_agent_scope VALUES({aid},{thread})")
        assert resume(account_pin).split()==[version,main_thread,cid,epoch]
        assert scalar(f"SELECT CONCAT(authenticated,':',availability,':',last_reply_at IS NULL) FROM readiness_report WHERE connection_id='{cid}'")=="1:offline:1"
        assert local("nobody",f"CALL readiness_personal_transition('claude','subscription','claude_manager_terminal','{uuid.uuid4()}')").stdout.strip()=="1"
        assert not resume(account_pin)
        print("PASS actual owner service restart: prior lease revoked, same thread/epoch/generation restored only by a fresh exact account; expired, wrong account, revoked membership and replaced generation refused; zero model calls")
        return
    def modes(expected):
        subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--modes",str(socket),expected],env=env,check=True)
    # The fixture is installed through the runner. Without its register the same schema is refused.
    local("root","RENAME TABLE schema_migration TO schema_migration_hidden")
    subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--gate-closed",str(socket)],env=env,check=True)
    local("root","RENAME TABLE schema_migration_hidden TO schema_migration")
    modes("off")
    for user in ("nobody","bin","daemon"):
        assert local(user,"CALL team_pilot_set('claude',1)",False).returncode
        assert local(user,"UPDATE team_pilot_setting SET enabled=1",False).returncode
    # R7 V3 mixed-1 finding 3: nothing here removes or reinstalls a unit. Every schema-changing case runs in
    # incomplete_schema() only after the last positive check of the run.
    def isolate_dispatch():
        # R7 V3 oprava-codex-3: team_pilot_check_dispatch must hold on its own. manager_pair_k1_require_attempt,
        # which runs first in register order, is replaced by an empty trigger of the same name (the schema check
        # counts names), only after incomplete_schema() and the last positive check. Production keeps both layers.
        local("root","""CREATE TRIGGER manager_pair_k1_require_attempt BEFORE INSERT ON manager_pair_effect
            FOR EACH ROW BEGIN END""")
    def incomplete_schema():
        # A missing pilot trigger refuses both pair pilots; the schema is not repaired afterwards.
        local("root","DROP TRIGGER manager_pair_k1_require_attempt")
        for mode in ("codex","grok"):
            refused=local("root",f"CALL team_pilot_set('{mode}',1)",False)
            assert refused.returncode and "team_pilot_schema_incomplete" in refused.stderr,(mode,refused.stderr)
        assert scalar("SELECT GROUP_CONCAT(mode,':',enabled ORDER BY mode) FROM team_pilot_setting WHERE mode<>'claude'")=="codex:0,grok:0"
        print("PASS without manager_pair_k1_require_attempt neither the Codex nor the Grok pilot can be enabled (team_pilot_schema_incomplete)")
    local("root","CALL team_pilot_set('claude',1)")
    modes("claude")
    local("root","GRANT EXECUTE ON PROCEDURE nexus.agent_reply_public TO daemon@localhost,bin@localhost")
    lease,scope=launch()
    recipients=f"""'["codex","{provider}"]'"""
    digest=manager_bootstrap.DIGEST
    dbbrief="(SELECT CONCAT(guide,CHAR(10,10),migration_task) FROM owner_public_handbook WHERE revision=1)"
    def message(source):
        return int(local("nobody",f"CALL owner_post_addressed({thread},UUID(),{source},'[]',{recipients},{recipients})").stdout)
    def issue(mid, source_hash):
        return f"""SET ROLE nexus_manager_export_reporter;
         CALL manager_review_pair_export({mid},'{cid}',{project},'fixture-policy-1','{source_hash}',
             CONVERT(0x{brief_hex} USING utf8mb4),UTC_TIMESTAMP()+INTERVAL 15 MINUTE)"""
    def task(mid):
        local("nobody",f"CALL owner_task_create(UUID(),{thread},{mid},'Public pilot','{agent}',0,0)")
        return int(scalar(f"SELECT id FROM task WHERE message_id={mid} AND assigned_agent_id={aid}"))
    def app(tid,yes):
        local("root","SET GLOBAL init_connect=CONCAT('SET SESSION timestamp=',UNIX_TIMESTAMP(NOW(6)))")
        subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--owner",str(socket),cid,str(tid),str(int(yes))],env=env,check=True)
    brief_hex=scalar(f"SELECT HEX({dbbrief})")
    assert hashlib.sha256(bytes.fromhex(brief_hex)).hexdigest()==digest
    brief="CONVERT(0x"+brief_hex+" USING utf8mb4)"
    # R7 V3 codex-3 finding 1: the database itself refuses a pair effect without the application. Grok needs its
    # native envelope and the public handbook digest; Claude has no reviewed pair transport.
    probe=message(brief)
    local("bin",issue(probe,digest))
    probe_cid=cid  # the probe's own pair; cid is reassigned later in the scenario
    probe_pair=(f"SELECT COUNT(*) FROM manager_pair_target b JOIN provider p ON p.id=b.provider_id "
                f"WHERE b.message_id={probe} AND b.connection_id='{probe_cid}' AND p.provider_key='{provider}'")
    assert scalar(probe_pair)=="1"
    def effect_refused(envelope,*codes):
        run=local("nobody",f"""INSERT INTO manager_pair_effect(message_id,connection_id,approval,native_envelope)
            VALUES({probe},'{probe_cid}',REPEAT('c',64),{envelope})""",False)
        assert run.returncode and any(code in run.stderr for code in codes),run.stderr
    if provider=="claude":
        # In register order manager_pair_k1_require_attempt (0047) fires before team_pilot_check_dispatch (0048);
        # either layer refuses here. The dispatch trigger's own answer is checked alone in isolate_dispatch().
        effect_refused("NULL","pair_transport_unreviewed","codex_pilot_assignment_changed")
    else:
        local("root","CALL team_pilot_set('grok',1)")
        effect_refused("NULL","grok_pilot_approval_changed","codex_pilot_assignment_changed")
        effect_refused("'grok-synthetic-unapproved-envelope'","grok_pilot_approval_changed")
        other="SHA2('Synthetic other text',256)"
        local("root",f"""UPDATE manager_pair_review SET export_text='Synthetic other text',export_sha256={other}
            WHERE message_id={probe} AND connection_id='{cid}'""")
        effect_refused("NULL","grok_pilot_approval_changed")
        effect_refused("'grok-build-1.0.98-device-title-and-answer-v1'","grok_pilot_approval_changed")
        local("root","CALL team_pilot_set('grok',0)")
    assert scalar(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={probe}")=="0"
    local("root",f"DELETE FROM manager_pair_review WHERE message_id={probe}")
    print("PASS database refuses",provider,"pair effects outside the reviewed transport"
          +(" (no envelope, handbook or other digest, envelope with other digest)" if provider=="grok" else ""))
    if provider=="grok":
        assert not scope
        assert not local("daemon",f"CALL mcp_claude_launch_scope('{uuid.uuid4()}')").stdout.strip()
        assert local("daemon",f"CALL agent_public_pickup('{lease}',1)",False).returncode
        print("PASS Grok with the same grants and a confirmed-pin nomination gets no lease from mcp_terminal_launch_scope "
              "(nor the old ABI) and cannot pick up")
        # Last positive check of the Grok run is above. From here the schema is changed and never repaired.
        incomplete_schema()
        isolate_dispatch()
        local("root","CALL team_pilot_set('grok',1)")
        isolated=message(brief)
        local("bin",issue(isolated,digest))
        def isolated_effect(envelope):
            return local("nobody",f"""INSERT INTO manager_pair_effect(message_id,connection_id,approval,native_envelope)
                VALUES({isolated},'{cid}',REPEAT('d',64),{envelope})""",False)
        for envelope in ("NULL","'grok-synthetic-unapproved-envelope'","'grok-build-1.0.98-device-title-and-answer-v0'"):
            run=isolated_effect(envelope)
            assert run.returncode and "grok_pilot_approval_changed" in run.stderr,(envelope,run.stderr)
        assert scalar(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={isolated}")=="0"
        run=isolated_effect("'grok-build-1.0.98-device-title-and-answer-v1'")
        assert not run.returncode,run.stderr
        assert scalar(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={isolated}")=="1"
        local("root","CALL team_pilot_set('grok',0)")
        print("PASS team_pilot_check_dispatch alone, public handbook digest: no, unapproved or other envelope version "
              "refused (grok_pilot_approval_changed); the approved envelope passes the trigger")
        return
    assert scope, 'authenticated Claude lease was not issued'
    protocol,personal_thread,generation,epoch=scope.split()
    assert protocol=="1" and generation==cid
    local("daemon",f"CALL mcp_lease_attach('{lease}',{personal_thread},'{cid}',{epoch})")
    arbitrary=message("'synthetic ordinary text'")
    assert local("bin",issue(arbitrary,hashlib.sha256(b"synthetic ordinary text").hexdigest()),False).returncode
    bad=task(arbitrary)
    assert scalar(f"SELECT COUNT(*) FROM owner_public_pickup_candidate WHERE task_id={bad}")=="0"
    # A second live head on the same connection must not abort the owner's transaction.
    local("root",f"""INSERT INTO owner_thread(thread_key,owner_id,title)
        SELECT UUID(),owner_id,'second fixture head' FROM owner_thread WHERE id={thread};
        INSERT INTO manager_thread_epoch(thread_id,connection_id,epoch) VALUES(LAST_INSERT_ID(),'{cid}',999)""")
    ambiguous=message(brief)
    assert scalar(f"SELECT COUNT(*) FROM owner_message WHERE id={ambiguous}")=="1"
    assert scalar(f"SELECT COUNT(*) FROM manager_pair_target WHERE message_id={ambiguous} AND connection_id='{cid}'")=="0"
    local("root",f"DELETE FROM manager_thread_epoch WHERE connection_id='{cid}' AND epoch=999")
    mid=message(brief)
    # A worker may not issue even the independently public text.
    local("root",f"INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('bin',{aid},UTC_TIMESTAMP())")
    assert local("bin",issue(mid,digest),False).returncode
    local("root","DELETE FROM task_agent_binding WHERE login_name='bin'")
    local("bin",issue(mid,digest))
    tid=task(mid)
    claim=f"CALL agent_public_pickup('{lease}',{tid})"
    for name,q in (
        ("eligible",f"SELECT COUNT(*) FROM manager_pair_eligible WHERE message={mid} AND connection_id='{cid}'"),
        ("public review",f"SELECT COUNT(*) FROM manager_pair_review WHERE message_id={mid} AND BINARY SHA2(export_text,256)='{digest}'"),
        ("public source",f"SELECT COUNT(*) FROM manager_pair_eligible WHERE message={mid} AND source_sha256='{digest}' AND provider='{provider}'"),
        ("valid task",f"SELECT COUNT(*) FROM task WHERE id={tid} AND assigned_agent_id={aid} AND task_recipient_allows(id,{aid}) AND state='assigned'"),
        ("owner candidate",f"SELECT COUNT(*) FROM owner_public_pickup_candidate WHERE task_id={tid}")):
        assert scalar(q)=="1",name
    def status(expected):
        local("root","SET GLOBAL init_connect=CONCAT('SET SESSION timestamp=',UNIX_TIMESTAMP(NOW(6)))")
        subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--status",str(socket),str(thread),
                        str(mid),str(tid),cid,expected],env=env,check=True)
    assert local("bin","SELECT COUNT(*) FROM owner_public_pickup_status",False).returncode
    status("pickup")
    app(tid,False)
    assert local("daemon",claim,False).returncode
    app(tid,True)
    status("approved_for_pickup")
    local("root","CALL team_pilot_set('claude',0)")
    modes("off")
    status("absent")
    assert local("daemon",claim,False).returncode
    local("root","CALL team_pilot_set('claude',1)")
    status("approved_for_pickup")
    assert int(scalar(f"SELECT COUNT(*) FROM owner_public_pickup_status WHERE thread={private} AND message={mid}"))==0
    original_deadline=scalar(f"SELECT valid_until FROM manager_pair_review WHERE message_id={mid} AND connection_id='{cid}'")
    local("root",f"UPDATE manager_pair_review SET valid_until=UTC_TIMESTAMP()-INTERVAL 1 SECOND WHERE message_id={mid} AND connection_id='{cid}'")
    assert local("daemon",claim,False).returncode
    status("absent")
    local("root",f"UPDATE manager_pair_review SET valid_until='{original_deadline}' WHERE message_id={mid} AND connection_id='{cid}'")
    # Same owner message, a distinct real task and a valid worker identity for its sibling.
    sibling=int(scalar(f"SELECT id FROM task WHERE message_id={mid} AND id<>{tid}"))
    local("root",f"""INSERT INTO task_agent_binding(login_name,agent_id,valid_from)
        SELECT 'sys',agent_id,task_now()-INTERVAL 1 MINUTE FROM readiness_connection WHERE connection_id='{codex}';
        CREATE USER sys@localhost IDENTIFIED VIA unix_socket;
        GRANT EXECUTE ON PROCEDURE nexus.agent_public_pickup TO sys@localhost;
        INSERT INTO task_agent_scope SELECT agent_id,{thread} FROM readiness_connection WHERE connection_id='{codex}'""")
    assert local("sys",claim,False).returncode
    assert local("daemon",f"CALL agent_public_pickup('{lease}',{sibling})",False).returncode
    assert local("bin",claim,False).returncode
    assert local("daemon","SELECT export_text FROM manager_pair_review",False).returncode
    local("root",f"UPDATE project_member SET is_active=0 WHERE project_id={project} AND agent_id={aid}")
    assert local("daemon",claim,False).returncode
    local("root",f"UPDATE project_member SET is_active=1 WHERE project_id={project} AND agent_id={aid}")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:local("daemon",claim,False),range(2)))
    assert sorted(x.returncode==0 for x in results)==[False,True]
    winner=next(x.stdout for x in results if x.returncode==0)
    assert winner.strip().endswith(digest) and "synthetic ordinary text" not in winner
    assert local("daemon",claim,False).returncode
    status("picked_up")
    local("root",f"UPDATE manager_pair_review SET valid_until=UTC_TIMESTAMP()-INTERVAL 1 SECOND WHERE message_id={mid} AND connection_id='{cid}'")
    status("picked_up")
    assert scalar("SELECT COUNT(*) FROM manager_public_pickup WHERE collected_at IS NOT NULL")=="1"
    assert scalar(f"SELECT COUNT(*) FROM manager_pair_effect WHERE connection_id='{cid}'")=="0"
    if provider=="claude" and len(sys.argv)>3:
        for_mcp=message(brief)
        local("bin",issue(for_mcp,digest))
        mcp_task=task(for_mcp)
        app(mcp_task,True)
        args = [sys.executable, "-B", __file__, "--launcher", str(socket)]
        foreign = subprocess.check_output(["runuser", "-u", "bin", "--", *args], env=env, text=True)
        assert json.loads(foreign) is None
        out = subprocess.check_output(["runuser", "-u", "daemon", "--", *args], env=env, text=True)
        configs, launch_env = json.loads(out)
        assert configs[:2] == ["--strict-mcp-config", "--mcp-config"] and configs[3:] == ["--permission-mode", "default"]
        only = json.loads(configs[2])["mcpServers"]
        assert list(only) == ["nexus"]
        config = only["nexus"]
        assert config["command"] == "/usr/bin/python3"
        assert config["args"][-1] == "--terminal-account"
        call = config["args"][:-1]
        assert call[:5] == ["-I", "-B", str(Path(server).resolve()), "--socket", str(socket)]
        assert call[5::2] == ["--expect-thread","--expect-generation","--expect-epoch"]
        personal_thread,generation,epoch = call[6::2]
        # The lease (class T4) reaches the application only through its process environment, never argv.
        assert config["env"] == {"NEXUS_LEASE_SESSION": "${NEXUS_LEASE_SESSION}"}
        new_lease = launch_env["NEXUS_LEASE_SESSION"]
        assert list(launch_env) == ["NEXUS_LEASE_SESSION"] and str(uuid.UUID(new_lease)) == new_lease
        assert new_lease not in json.dumps(configs)
        assert generation == cid
        assert local("daemon",f"CALL agent_public_pickup('{lease}',{mcp_task})",False).returncode
        mcp_pickup(server,socket,env,mcp_task,new_lease,personal_thread,cid,epoch)
        lease=new_lease
        vendor=os.environ.get("NEXUS_QA_CLAUDE_BINARY")
        if vendor:
            follow=message(brief)
            local("bin",issue(follow,digest))
            native_task=task(follow)
            app(native_task,True)
            vendor_args=subprocess.check_output(["runuser","-u","daemon","--",*args],env=env,text=True)
            vendor_argv,vendor_env=json.loads(vendor_args)
            native_config=json.loads(vendor_argv[2])
            entry=native_config["mcpServers"]["nexus"]
            lease=vendor_env["NEXUS_LEASE_SESSION"]
            assert entry["env"]=={"NEXUS_LEASE_SESSION":"${NEXUS_LEASE_SESSION}"} and lease not in vendor_args.replace(json.dumps(vendor_env),"")
            original=entry["args"]
            assert original[:3]==["-I","-B",str(server)] and original[-1]=="--terminal-account"
            prefix=str(Path(sys.argv[1])/"lib/python3/dist-packages")
            driver="import runpy,sys;sys.path.append(sys.argv.pop(1));sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')"
            entry["args"]=original[:2]+["-c",driver,prefix,__file__,"--mcp-test-status"]+original[2:]
            subprocess.run(["runuser","-u","daemon","--",sys.executable,__file__,"--native-turn",vendor,
                            str(native_task),digest],input=json.dumps(native_config),text=True,env=dict(env,NEXUS_LEASE_SESSION=lease),check=True)
            assert scalar(f"SELECT COUNT(*) FROM manager_public_pickup WHERE task_id={native_task} AND collected_at IS NOT NULL")=="1"
            print("PASS pinned native Claude Code -> real scoped stdio -> approved DB pickup, synthetic loopback model only")
        print("PASS authenticated local MCP stdio tools/call, exact approved bytes, second read withheld")
    if provider=="claude":
        project_thread=thread
        thread=int(scalar("SELECT id FROM owner_thread WHERE thread_key='first' AND project_id IS NULL"))
        local("root",f"""INSERT INTO task_agent_scope VALUES({aid},{thread});
          INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until)
          VALUES({thread},{project},'fixture-policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR)""")
        recipients="""'["claude","codex","grok"]'"""
        private_msg=message("'Synthetic private note'")
        private_task=task(private_msg)
        assert local("bin",issue(private_msg,hashlib.sha256(b"Synthetic private note").hexdigest()),False).returncode
        assert local("daemon",f"CALL agent_public_pickup('{lease}',{private_task})",False).returncode
        registered_dlp="ceo-text-dlp.sql" in {u["file"] for u in json.loads((ROOT/"foundation/schema-migrations.json").read_text())["units"]}
        if os.environ.get("NEXUS_QA_CEO_DLP") and not registered_dlp:
            # The candidate unit is not in this release manifest; it is never installed beside the runner.
            print("skip CEO-text DLP pickup: tools/pending-migrations/ceo-text-dlp.sql is not a registered unit of this release")
        if os.environ.get("NEXUS_QA_CEO_DLP") and registered_dlp:
            from test_ceo_dlp import verify
            local("root",f"""UPDATE project_member SET source='owner-manager-assignment',source_ref='{cid}',
               created_by='owner-console',owner_person_id=(SELECT owner_person_id FROM project WHERE id={project})
               WHERE agent_id={aid} AND project_id={project}""")
            assert local("daemon",f"CALL mcp_terminal_confirm_offer('{cid}',{personal_thread},{epoch},{project},'{account_pin}')").stdout.strip()=="1"
            local("root","GRANT EXECUTE ON PROCEDURE nexus.dlp_assess_ceo_text TO bin@localhost,daemon@localhost")
            local("root","GRANT EXECUTE ON PROCEDURE nexus.agent_pickup_ceo_text TO daemon@localhost,bin@localhost")
            local("root","GRANT EXECUTE ON PROCEDURE nexus.agent_reply_ceo TO daemon@localhost,bin@localhost")
            for recipients in ("""'["claude"]'""","""'["claude","codex","grok"]'"""):
                mid=int(local("nobody",f"""SET SESSION timestamp=DEFAULT;CALL owner_post_addressed({thread},UUID(),
                    'Synthetic source annotation and public planning note','[]',{recipients},{recipients})""").stdout)
                tid=task(mid)
                verify(local,scalar,project,cid,lease,thread,mid,tid,socket,env,
                    lambda text:mcp_pickup(server,socket,env,tid,lease,personal_thread,cid,epoch,ceo_text=text))
            # Restore the historical membership for the independent API-upgrade scenario below.
            local("root",f"""UPDATE project_member SET source='fixture',source_ref=NULL,created_by='fixture',owner_person_id=NULL
               WHERE agent_id={aid} AND project_id={project} AND source='owner-manager-assignment' AND source_ref='{cid}'""")
            print("PASS DLP-pinned CEO text, one and three recipients, personal owner HTTP approval and single safe-output MCP collection")
        if os.environ.get("NEXUS_QA_P4_SYNTHETIC_OTHERS"):
            # Personal enrollment uses the same legitimate per-account confirmation as normal setup.
            assert local("daemon",f"CALL mcp_terminal_confirm('{cid}','{account_pin}')").stdout.strip()=="1"
            from test_owner_chat_assignment import isolated_scope
            isolated_scope(local,ROOT,aid,thread,private_msg,private_task,cid,account_pin,task,server,socket,env)
        main_msg=message(brief)
        local("bin",issue(main_msg,digest))
        main_task=task(main_msg)
        def first_http(expected,approve=False):
            local("root","SET GLOBAL init_connect=CONCAT('SET SESSION timestamp=',UNIX_TIMESTAMP(NOW(6)))")
            subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--first",
                            str(socket),str(thread),str(main_msg),str(main_task),cid,expected,str(int(approve))],env=env,check=True)
        assert scalar(f"SELECT mcp_thread_live({aid},{thread})")=="0"
        local("root",f"DELETE FROM task_agent_scope WHERE agent_id={aid} AND thread_id={project_thread}")
        # A second valid project and active scope cannot stand in for the one named by the export.
        other_key=str(uuid.uuid4())
        local("nobody",f"CALL owner_create_project('{other_key}','Other synthetic project')")
        other_project,other_chat=scalar("""SELECT p.id,t.id FROM project p JOIN owner_thread t ON t.project_id=p.id
                                      WHERE p.display_name='Other synthetic project'""").split()
        local("root",f"""INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
                         VALUES({other_project},{aid},'lead','fixture','fixture');
                         INSERT INTO task_agent_scope VALUES({aid},{other_chat})""")
        assert scalar(f"SELECT mcp_thread_live({aid},{other_chat})")=="1"
        first_http("blocked")
        local("root",f"INSERT INTO task_agent_scope VALUES({aid},{project_thread})")
        first_http("pickup",True)
        local("root",f"DELETE FROM task_agent_scope WHERE agent_id={aid} AND thread_id={project_thread}")
        assert local("daemon",f"CALL agent_public_pickup('{lease}',{main_task})",False).returncode
        first_http("blocked")
        local("root",f"INSERT INTO task_agent_scope VALUES({aid},{project_thread})")
        # A fresh launch supersedes the earlier lease; it grants no access while merely issued.
        initial_lease=lease
        lease,scope=launch()
        first_http("blocked")
        _,pers,gen,ep=scope.split()
        local("daemon",f"CALL mcp_lease_attach('{lease}',{pers},'{gen}',{ep})")
        first_http("approved_for_pickup")
        for login,lease_ref in (("bin",lease),("daemon",initial_lease)):
            assert local(login,f"CALL agent_public_pickup('{lease_ref}',{main_task})",False).returncode
        local("root",f"UPDATE task SET attempt_no=attempt_no+1 WHERE id={main_task}")
        assert local("daemon",f"CALL agent_public_pickup('{lease}',{main_task})",False).returncode
        local("root",f"UPDATE task SET attempt_no=attempt_no-1 WHERE id={main_task}")
        local("root","GRANT EXECUTE ON PROCEDURE nexus.mcp_task_read TO daemon@localhost")
        assert local("daemon",f"CALL mcp_task_read('{lease}',{main_task})",False).returncode
        mcp_pickup(server,socket,env,main_task,lease,pers,cid,ep)
        assert local("daemon",f"CALL agent_public_pickup('{lease}',{main_task})",False).returncode
        first_http("picked_up")
        # Disabling new pickups must preserve the owner's already recorded collection.
        local("root","CALL team_pilot_set('claude',0)")
        try:
            first_http("picked_up")
        finally:
            local("root","CALL team_pilot_set('claude',1)")
        assert scalar(f"SELECT mcp_thread_live({aid},{thread})")=="0"
        assert scalar(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={main_msg}")=="0"
        assert local("bin",f"CALL agent_reply_public('{lease}',{main_task},'other')",False).returncode
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(lambda value:local("daemon",f"CALL agent_reply_public('{lease}',{main_task},'{value}')",False),
                                   ("First concurrent reply","Second concurrent reply")))
        assert sorted(row.returncode==0 for row in outcomes)==[False,True]
        assert "reply_conflict" in next(row.stderr for row in outcomes if row.returncode)
        assert scalar(f"SELECT COUNT(*) FROM manager_pickup_reply WHERE task_id={main_task}")=="1"
        def new_reply_task():
            nonlocal main_msg,main_task
            main_msg=message(brief)
            local("bin",issue(main_msg,digest))
            main_task=task(main_msg)
            first_http("pickup",True)
            assert local("daemon",f"CALL agent_reply_public('{lease}',{main_task},'before pickup')",False).returncode
        new_reply_task()
        mcp_pickup(server,socket,env,main_task,lease,pers,cid,ep,answer=True)
        first_http("answered")
        recipients="""'["claude"]'"""
        new_reply_task()
        mcp_pickup(server,socket,env,main_task,lease,pers,cid,ep,answer=True)
        first_http("answered")
        local("root",f"UPDATE project_member SET is_active=0 WHERE project_id={project} AND agent_id={aid}")
        same_bytes=SAMPLE_REPLY.encode().hex()
        assert local("daemon",f"CALL agent_reply_public('{lease}',{main_task},CONVERT(0x{same_bytes} USING utf8mb4))",False).returncode
        local("root",f"UPDATE project_member SET is_active=1 WHERE project_id={project} AND agent_id={aid}")
        assert scalar(f"SELECT COUNT(*) FROM manager_pickup_reply WHERE task_id={main_task}")=="1"
        reply_again=f"CALL agent_reply_public('{lease}',{main_task},CONVERT(0x{same_bytes} USING utf8mb4))"
        local("root",f"UPDATE task SET attempt_no=attempt_no+1 WHERE id={main_task}")
        assert local("daemon",reply_again,False).returncode
        first_http("answered")
        assert local("daemon","SELECT reply FROM manager_pickup_reply",False).returncode
        assert local("bin","SELECT reply FROM owner_public_pickup_reply",False).returncode
        reply_scope=(main_task,main_msg,thread,cid)
        recipients=f"""'["codex","{provider}"]'"""
        thread=project_thread
        print("PASS Claude reply through MCP for three recipients and one recipient, owner HTTP, replay, concurrent conflict, actor and project isolation")
        print("PASS first-chat exact public pickup, one collection; missing or issued lease, foreign login, superseded lease and changed assignment refused; no generic first-chat read and zero provider sends")
        if os.environ.get("NEXUS_QA_CEO_DLP") == "focused":
            main_task, main_msg, thread, cid = reply_scope
            replacement = str(uuid.uuid4())
            assert local("nobody", f"CALL readiness_personal_transition('claude','subscription','claude_manager_terminal','{replacement}')").stdout.strip()=="1"
            for _ in range(2):
                first_http("answered")
            print("PASS original Claude receipt and reply after connection rotation and repeated owner reads")
            return  # End of the optional DLP and public first-chat scenario, before legacy API upgrade fixtures.
    # Separate historical fixture (own invocation and database, NEXUS_QA_HISTORICAL=1): it rewrites the schema
    # with the pre-0050 MCP unit to recreate an authentic old grant. The ordinary run never rewrites the schema.
    if os.environ.get("NEXUS_QA_HISTORICAL")=="1":
        second=message(brief)
        local("bin",issue(second,digest))
        second_task=task(second)
        app(second_task,True)
        current=int(scalar(f"SELECT thread_id FROM owner_manager_thread_live WHERE connection_id='{cid}'"))
        local("nobody",f"CALL owner_manager_thread('{provider}','{mode}','{method}','{cid}',{current},UUID())")
        assert local("daemon",f"CALL agent_public_pickup('{lease}',{second_task})",False).returncode
        last=message(brief)
        local("bin",issue(last,digest))
        last_task=task(last)
        app(last_task,True)
        replacement=str(uuid.uuid4())
        assert local("nobody",f"CALL readiness_personal_transition('{provider}','api','anthropic_api','{replacement}')").stdout.strip()=="1"
        assert local("daemon",f"CALL agent_public_pickup('{lease}',{last_task})",False).returncode
        local("nobody",f"CALL readiness_local_report('{provider}','api','anthropic_api','{replacement}',UTC_TIMESTAMP(3),1,'ready','official_api',NULL,NULL)")
        local("nobody",f"CALL owner_manager_thread('{provider}','api','anthropic_api','{replacement}',NULL,NULL)")
        local("root",f"INSERT INTO mcp_terminal_account VALUES('{replacement}','daemon',NULL,task_now()+INTERVAL 1 HOUR)")
        assert local("daemon",f"CALL mcp_terminal_confirm('{replacement}','{account_pin}')").stdout.strip()=="0"
        # Recreate an authentic pre-account-only grant and an approved, uncollected project task.
        # This fixture is isolated. Reinstall the candidate before testing either old or new calls.
        install("foundation/task-book-mcp.sql")
        install("tools/pending-migrations/manager-public-pickup.sql")
        legacy=str(uuid.uuid4())
        _,pth,gen,ep=local("daemon",f"CALL mcp_claude_launch_scope('{legacy}')").stdout.strip().split()
        assert gen==replacement
        local("daemon",f"CALL mcp_lease_attach('{legacy}',{pth},'{gen}',{ep})")
        cid=replacement
        local("root",f"INSERT INTO manager_export_reporter_scope VALUES({project},'{cid}','bin')")
        pending=message(brief)
        local("bin",issue(pending,digest))
        legacy_task=task(pending)
        app(legacy_task,True)
        assert scalar(f"SELECT COUNT(*) FROM owner_public_pickup_candidate WHERE task_id={legacy_task}")=="1"
        assert scalar(f"SELECT mcp_lease_live({aid},'{cid}',{pth},{ep})")=="1"
        history_sql="SELECT task_id FROM owner_public_pickup_status WHERE state='picked_up' ORDER BY task_id"
        history=scalar(history_sql)
        assert history
        install("tools/pending-migrations/claude-terminal-account.sql")
        assert scalar(f"SELECT mcp_lease_live({aid},'{cid}',{pth},{ep})")=="0"
        assert not local("daemon",f"CALL mcp_claude_launch_scope('{uuid.uuid4()}')").stdout.strip()
        assert not local("daemon",f"CALL mcp_terminal_launch_scope('{uuid.uuid4()}','{account_pin}')").stdout.strip()
        assert scalar(f"SELECT COUNT(*) FROM owner_public_pickup_candidate WHERE task_id={legacy_task}")=="0"
        assert scalar(history_sql)==history
        refused=local("daemon",f"CALL agent_public_pickup('{legacy}',{legacy_task})",False)
        assert refused.returncode and "scope_revoked" in refused.stderr and not refused.stdout.strip()
        assert scalar(f"SELECT collected_at IS NULL FROM manager_public_pickup WHERE task_id={legacy_task}")=="1"
        print("PASS authenticated legacy API: no new lease, previously active lease denied an approved project task, receipt unconsumed")
    historical=os.environ.get("NEXUS_QA_HISTORICAL")=="1"
    local("root","CALL team_pilot_set('claude',0)")
    modes("off")
    main_task,main_msg,thread,cid=reply_scope
    restart_test_web()
    first_http("answered")
    print("PASS actual owner web service restart: the new process and owner session still show the stored reply after deactivation"
          +(" and after the account generation change" if historical else ""))
    print("PASS",provider,"owner preview, approval/replay, worker issuer denied, ordinary text denied, foreign login, membership withdrawal, "
          "concurrent one-shot pickup, expiry, disable/enable, zero send effects"
          +(", thread reset, account generation change" if historical else ""))
    # Last positive check of the Claude run is above. From here the schema is changed and never repaired.
    local("root","CALL team_pilot_set('claude',1)")
    local("root","DROP TRIGGER team_pilot_check_pickup")
    modes("incomplete")
    local("root","CALL team_pilot_set('claude',0)")
    modes("off")
    incomplete_schema()
    isolate_dispatch()
    # The probe pair still exists exactly as created (same message, original connection, provider Claude),
    # so the refusal below comes from the Claude branch for that pair.
    assert scalar(probe_pair)=="1"
    for envelope in ("NULL","'grok-build-1.0.98-device-title-and-answer-v1'"):
        effect_refused(envelope,"pair_transport_unreviewed")
    assert scalar(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={probe} AND connection_id='{probe_cid}'")=="0"
    print("PASS team_pilot_check_dispatch alone refuses a Claude pair effect with or without an envelope (pair_transport_unreviewed)")
    print("PASS admin-only activation; default off; incomplete schema rejected for an active Claude option and for enabling "
          "the Codex or Grok pilot; disable stops already approved MCP collection")


if __name__=="__main__":
    if sys.argv[1]=="--first":
        from owner_setup import SetupConflict
        import manager_bootstrap
        _,thread,message,task,cid,expected,approve=sys.argv[2:]
        call=personal_http()
        data=call(dict(action="team_targets",thread=int(thread),message=int(message)))
        scope=dict(task=int(task),target_connection_id=cid)
        if expected=="blocked":
            assert data["targets"]==[] and data["blocked"]==[dict(task_id=int(task),connection_id=cid,provider="claude",reason="public_pickup_project_lease_required")],data
            try: call(dict(scope,action="preview_pickup"))
            except SetupConflict as exc: assert str(exc)=="public_pickup_project_lease_required"
            else: raise AssertionError("unscoped preview")
        else:
            expected_row=dict(task_id=int(task),connection_id=cid,provider="claude",state=expected)
            if expected=="answered":
                expected_row["reply"]=SAMPLE_REPLY
            assert expected_row in data["targets"],data
            if approve=="1":
                offer=call(dict(scope,action="preview_pickup"))
                assert manager_bootstrap.is_public_brief(offer["preview"])
                assert call(dict(scope,action="approve_pickup",digest=offer["approval"],confirm=True))["state"]=="approved_for_pickup"
    elif sys.argv[1]=="--gate-closed":
        from onboarding import Onboarding
        from maria_owner import OwnerStore, SchemaNotVerified
        service=Onboarding(OwnerStore(sys.argv[2]))
        try:
            service.pair_export_enabled
        except SchemaNotVerified:
            pass
        else:
            raise AssertionError("a schema without its register was served")
    elif sys.argv[1]=="--modes":
        from onboarding import Onboarding
        from maria_owner import OwnerStore
        from owner_setup import SetupSchemaUnavailable
        service=Onboarding(OwnerStore(sys.argv[2]))
        assert not service.pair_export_enabled and not getattr(service,"grok_pilot_enabled",False)
        if sys.argv[3]=="incomplete":
            try: service.public_pickup_enabled
            except SetupSchemaUnavailable: pass
            else: raise AssertionError("incomplete active schema served")
        else:
            assert service.public_pickup_enabled==(sys.argv[3]=="claude")
    elif sys.argv[1]=="--holder":
        import claude_manager_scope
        claude_manager_scope.SOCKET=sys.argv[2]
        assert claude_manager_scope.confirm_account(sys.argv[3],claude_manager_scope.account_pin(synthetic_subject()))
    elif sys.argv[1]=="--native-turn":
        from test_manager_native_turn import turn
        turn(sys.argv[2],json.load(sys.stdin),int(sys.argv[3]),sys.argv[4])
    elif sys.argv[1]=="--mcp-test-status":
        # Replace only the interactive person's account measurement. All MCP and DB checks are real.
        import importlib.util
        import claude_manager, claude_manager_scope
        claude_manager.claude_native.installed = lambda: True
        claude_manager._sign_in = lambda profile,binding: (claude_manager_scope.account_pin(synthetic_subject()),None)
        if "--await-chat-generation" in sys.argv:
            import tempfile
            synthetic_profile = tempfile.TemporaryDirectory()
            from types import SimpleNamespace
            profile=SimpleNamespace(root=Path(synthetic_profile.name))
            claude_manager.Profile=lambda:profile
            generation=sys.argv[sys.argv.index("--await-chat-generation")+1]
            pin=claude_manager_scope.account_pin(synthetic_subject())
            assert claude_manager._seal(profile,pin,generation)
            states=iter([None])
            claude_manager._sign_in=lambda profile,binding:(next(states,pin),None)
        path=sys.argv[2]
        spec=importlib.util.spec_from_file_location("nexus_test_mcp",path)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.exit(module.main(sys.argv[3:]))
    elif sys.argv[1]=="--launcher":
        import claude_manager_scope as bridge
        bridge.SOCKET=sys.argv[2]  # isolate the real MariaDB socket in this QA namespace
        scope=bridge.read_scope(bridge.account_pin(synthetic_subject()))
        print(json.dumps([bridge.arguments(scope),bridge.environment(scope)] if scope else None))
    elif sys.argv[1]=="--status":
        check_status(sys.argv[2],int(sys.argv[3]),int(sys.argv[4]),int(sys.argv[5]),sys.argv[6],sys.argv[7])
    elif sys.argv[1]=="--owner":
        owner(sys.argv[2],sys.argv[3],int(sys.argv[4]),int(sys.argv[5]))
    else:
        import test_agent_readiness
        provider=sys.argv[2]
        assert provider in ("claude","grok")
        os.environ["NEXUS_QA_REGISTERED"]="1"   # the fixture below is installed through the runner
        test_agent_readiness.run(Path(sys.argv[1]),personal_thread_check=lambda *args:scenario(*args,provider),
                                 start_fixture_service=owner_web if provider=="claude" else None, registered=True)
