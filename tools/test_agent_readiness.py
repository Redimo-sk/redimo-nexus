# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise real MariaDB Unix socket identities in a disposable, unnetworked database."""
from datetime import datetime, timedelta, timezone
from contextlib import ExitStack
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

FOUNDATION=Path(__file__).resolve().parents[1]/"foundation"
DDL=("foundation-mariadb.sql","owner-chat.sql","message-uploads.sql","attachment-readers.sql","migration-task.sql",
     "provider-catalog.sql","provider-mode.sql","chat-goal.sql","notifications.sql","owner-setup.sql","thread-recipients.sql","agent-readiness.sql")


def run(prefix, rotation_delay=0, personal_thread_check=None, start_fixture_service=None, registered=False, ai_messages=True):
    env=dict(os.environ,LD_LIBRARY_PATH=str(prefix/"lib/x86_64-linux-gnu"),
             PYTHONPATH=os.pathsep.join((str(FOUNDATION),str(prefix/"lib/python3/dist-packages"))))
    with tempfile.TemporaryDirectory() as work, ExitStack() as services:
        # V3 is installed with messages to AI managers on. The fixture changes /etc only in a private mount
        # namespace (or, where that is impossible, under an exclusive lock) and restores it exactly
        # (tools/qa_ai_switch.py); concurrent runs never see or restore each other's switch.
        import qa_ai_switch
        services.enter_context(qa_ai_switch.switch("on" if ai_messages else "off"))
        root=Path(work);root.chmod(0o755)
        dbdir=root/"db";sock=root/"db.sock"
        with (root/"db.log").open("wb") as stream:
            subprocess.run([prefix/"bin/mariadb-install-db","--no-defaults","--force","--skip-test-db","--basedir="+str(prefix),"--datadir="+str(dbdir)],env=env,stdout=stream,stderr=stream,check=True)
            server=subprocess.Popen([prefix/"sbin/mariadbd","--no-defaults","--skip-networking","--user=root","--basedir="+str(prefix),"--datadir="+str(dbdir),"--socket="+str(sock),"--pid-file="+str(root/"pid")],env=env,stdout=stream,stderr=stream)
            try:
                for _ in range(120):
                    if sock.is_socket():break
                    time.sleep(.1)
                # Pin the disposable DB session clock to elapsed monotonic time. WSL's host
                # synchronization can move CLOCK_REALTIME backwards while a test is running.
                initial_epoch=time.time()
                monotonic_start=time.monotonic()
                def clock_sql():
                    return "SET SESSION timestamp="+format(initial_epoch+time.monotonic()-monotonic_start,".6f")
                def sql(query,user="root",check=True):
                    args=[prefix/"bin/mariadb","--no-defaults","--socket="+str(sock),"--user="+user,"--batch","--skip-column-names"]
                    if user!="root":
                        args=["runuser","-u",user,"--","env","LD_LIBRARY_PATH="+env["LD_LIBRARY_PATH"],*args]
                    return subprocess.run(args,input=clock_sql()+";\n"+query,text=True,env=env,capture_output=True,check=check)
                def prepare_python_session():
                    sql("SET GLOBAL init_connect='"+clock_sql()+"'")
                if registered:
                    # The schema through the real runner and its register, as a clean installation
                    # (init-owner-db.sh): the owner service's schema gate then serves this database.
                    import hashlib
                    release=hashlib.sha256((FOUNDATION/"SHA256SUMS").read_bytes()).hexdigest()
                    first_flags=["--clean"]
                    if os.environ.get("NEXUS_QA_P4_PREDECESSOR"):
                        previous=Path(os.environ["NEXUS_QA_P4_PREDECESSOR"])
                        known=subprocess.run([sys.executable,"-I","-B",str(previous/"nexus_migrate.py"),"apply","--clean",
                                              "--socket",str(sock),"--release",release,"--client",str(prefix/"bin/mariadb")],
                                             env=env,capture_output=True,text=True)
                        assert known.returncode==0,(known.stdout[-500:],known.stderr[-1500:])
                        identity=sql("USE nexus; SELECT instance_uuid FROM instance_identity").stdout.strip()
                        first_flags=[]
                    d=subprocess.run([sys.executable,"-I","-B",str(FOUNDATION/"nexus_migrate.py"),"apply",*first_flags,
                                      "--socket",str(sock),"--release",release,"--client",str(prefix/"bin/mariadb")],
                                     env=env,capture_output=True,text=True)
                    assert d.returncode==0,("runner",d.stdout[-500:],d.stderr[-1500:])
                    if not first_flags:
                        subprocess.run(d.args,env=env,capture_output=True,check=True)
                        assert sql("USE nexus; SELECT instance_uuid FROM instance_identity").stdout.strip()==identity
                        print("PASS upgrade and replay on original database identity",flush=True)
                else:
                    for name in (*DDL,"agent-readiness.sql","manager-threads.sql"):
                        d=sql((FOUNDATION/name).read_text(),check=False)
                        assert d.returncode==0,(name,d.stderr)
                if start_fixture_service:
                    services.enter_context(start_fixture_service(root, sock, env))
                cid=str(uuid.uuid4());other=str(uuid.uuid4())
                sql("""USE nexus;
CREATE USER nobody@localhost IDENTIFIED VIA unix_socket; GRANT nexus_owner_console TO nobody@localhost; SET DEFAULT ROLE nexus_owner_console FOR nobody@localhost;
CREATE USER daemon@localhost IDENTIFIED VIA unix_socket; GRANT nexus_readiness_reporter TO daemon@localhost; SET DEFAULT ROLE nexus_readiness_reporter FOR daemon@localhost;
CREATE USER bin@localhost IDENTIFIED VIA unix_socket; GRANT nexus_readiness_reporter TO bin@localhost; SET DEFAULT ROLE nexus_readiness_reporter FOR bin@localhost;
SET @o=(SELECT id FROM person WHERE person_key='foundation-owner'),@p=(SELECT id FROM provider WHERE provider_key='codex');
INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,created_by) VALUES ('trial',@p,'fixture','fixture','usage','fixture','fixture','fixture');
INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,created_by) VALUES(@p,'fixture','api_worker','allowed','https://example.invalid',UTC_TIMESTAMP(),'fixture','fixture');
INSERT INTO seat(seat_key,subscription_id,provider_id,product,allowed_rule_id,status,source,owner_person_id,created_by) SELECT 'trial',id,@p,'fixture',(SELECT id FROM provider_rule WHERE product='fixture'),'active','fixture',@o,'fixture' FROM subscription WHERE subscription_key='trial';
SET @s=LAST_INSERT_ID();
INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,status,source,owner_person_id,created_by) VALUES ('a','A','lead','openai',@s,'active','fixture',@o,'fixture'),('b','B','worker','openai',@s,'active','fixture',@o,'fixture');
SET @a=(SELECT id FROM agent WHERE agent_key='a');
INSERT INTO device(device_key,display_name,device_class,device_kind,status,user_consent,source,owner_person_id,created_by) VALUES('qa','QA','K1','server','active','granted','fixture',@o,'fixture');
INSERT INTO app_client(device_id,product,signed_in_seat_id,agent_id,auth_state,source,owner_person_id,created_by) VALUES(LAST_INSERT_ID(),'fixture',@s,@a,'signed_in','fixture',@o,'fixture');
INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows) VALUES ('CID',@a,@s,LAST_INSERT_ID(),'daemon','subscription','fixture-login','weekly,daily');
INSERT INTO readiness_selected VALUES (@a,'CID');
CALL owner_change_setup_roster(UUID(),0,'managers','1','["codex"]');
CALL owner_link_manager_identity('codex','a');
INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by) VALUES('private','private','active','fixture',@o,'fixture');
INSERT INTO owner_thread(thread_key,owner_id,project_id,title) VALUES('private',@o,LAST_INSERT_ID(),'private');
""".replace("CID",cid))
                def stamp(delta=0):
                    return sql("SELECT DATE_FORMAT(UTC_TIMESTAMP(3)+INTERVAL "+str(int(delta))+" SECOND,'%Y-%m-%dT%H:%i:%s.%fZ')").stdout.strip()
                def report(windows,*,user="daemon",con=cid,active="ready",proof="official_app",authenticated=True,reply=None,ack=None,measured=None):
                    data=dict(connection_id=con,measured_at=measured or stamp(),authenticated=authenticated,availability=active,evidence=proof,windows=windows,last_reply_at=reply,last_ack_at=ack)
                    prepare_python_session()
                    return subprocess.run(["runuser","-u",user,"--","env","PYTHONPATH="+env["PYTHONPATH"],"python3","-B",FOUNDATION/"agent_readiness.py","--import-report","--socket",sock],input=json.dumps(data),env=env,text=True,capture_output=True).returncode
                def read(mode="subscription",method="fixture-login",con=cid):
                    cli="""import agent_readiness as a,sys,pymysql,json
with pymysql.connect(unix_socket=sys.argv[1],user='nobody',database='nexus',cursorclass=pymysql.cursors.DictCursor) as db:
 with db.cursor() as c:
  c.execute("SET ROLE nexus_owner_console")
  c.execute("SELECT id,thread_key FROM owner_console_threads")
  ids={r['thread_key']:r['id'] for r in c.fetchall()}
  r=a.roster(c,ids['first'])
  assert sorted(x['agent'] for x in r['agents'])==['a','b']
  assert a.snapshot(c,ids['private'],'a') is None
  assert a.gate(c,ids['first'],'b',sys.argv[4])['dispatchable'] is False
  print(json.dumps(a.manager_gate(c,ids['first'],'codex',sys.argv[2],sys.argv[3],sys.argv[4])))"""
                    prepare_python_session()
                    r=subprocess.run(["runuser","-u","nobody","--","env","PYTHONPATH="+env["PYTHONPATH"],"python3","-B","-c",cli,str(sock),mode,method,con],env=env,capture_output=True,text=True)
                    assert r.returncode==0,r.stderr
                    return json.loads(r.stdout)
                daily=dict(kind="daily",remaining=4,source="device_app",resets_at=stamp(1200))
                weekly=dict(kind="weekly",used_pct=30,source="provider_portal",resets_at=stamp(3600))
                assert read()["dispatchable"] is False
                assert report([daily,weekly],user="bin")!=0 and report([],user="nobody")!=0
                assert sql("SELECT * FROM nexus.readiness_connection","daemon",False).returncode!=0
                assert report([daily])==0 and read()["quota"]=="unknown"
                assert report([daily,weekly])==0 and read()["dispatchable"]
                assert read(method="other") is None
                assert read(con=other)["dispatchable"] is False
                rc=report([daily,dict(weekly,used_pct=100)]); result=read();assert rc==0 and result["quota"]=="exhausted",(rc,result)
                assert report([daily,weekly],active="busy")==0 and not read()["dispatchable"]
                assert report([daily,weekly],authenticated=False)==0 and not read()["dispatchable"]
                assert report([dict(daily,resets_at=stamp(-1)),weekly])==0 and read()["quota"]=="stale"
                sql("USE nexus;UPDATE readiness_report SET measured_at=UTC_TIMESTAMP()-INTERVAL 3 MINUTE")
                assert "stale" in read()["reasons"]
                sql("USE nexus; INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy) SELECT '"+other+"',agent_id,seat_id,app_id,'bin','api','fixture-api','','official_api_unpublished' FROM readiness_connection;UPDATE readiness_selected SET connection_id='"+other+"'")
                assert report([],con=cid)!=0 and report([],con=other)!=0
                time.sleep(rotation_delay)
                # A rotated connection cannot reuse evidence established before its registration.
                assert report([],user="bin",con=other,proof="official_api",reply=stamp(-60))!=0
                assert report([],user="bin",con=other,proof="official_api",ack=stamp(-60))!=0
                assert report([],user="bin",con=other,proof="official_api")==0
                assert read("api","fixture-api",other)["quota"]=="unknown"
                completed=stamp()
                result=report([],user="bin",con=other,proof="official_api",reply=completed,measured=completed)
                assert result==0,(completed,sql("SELECT UTC_TIMESTAMP(3),c.bound_at,r.measured_at FROM nexus.readiness_connection c LEFT JOIN nexus.readiness_report r USING(connection_id) WHERE c.connection_id='"+other+"'").stdout)
                assert read("api","fixture-api",other)["windows"]==[]
                confirmed=read("api","fixture-api",other)
                assert confirmed["quota"]=="unpublished_verified",confirmed
                assert sql("USE nexus;UPDATE readiness_selected SET connection_id='"+cid+"'",check=False).returncode!=0
                sql("USE nexus;UPDATE app_client SET auth_state='signed_out'")
                assert not read("api","fixture-api",other)["dispatchable"]
                # An imported manager identity is not claimed. A new approved slot is personal.
                sql("""USE nexus; CALL owner_change_setup_roster(UUID(),1,'managers','2','["codex","claude"]');
                    CALL readiness_bind_selected_managers(); CALL readiness_bind_selected_managers();""")
                assert sql("SELECT COUNT(*) FROM nexus.readiness_personal_slot").stdout.strip()=="1"
                def local(user,statement,check=True):
                    return sql("USE nexus;START TRANSACTION;"+statement+";COMMIT;",user,check)
                # Switch the independent fixture manager to Codex for its real native limit windows.
                local("root","DELETE FROM owner_manager_identity WHERE provider_id=(SELECT id FROM provider WHERE provider_key='codex'); CALL readiness_bind_selected_managers()")
                local_id=str(uuid.uuid4())
                assert local("nobody","CALL readiness_personal_transition('codex','subscription','chatgpt','"+local_id+"')").stdout.strip()=="1"
                assert local("nobody","CALL readiness_local_report('codex','subscription','chatgpt','"+cid+"',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)",False).returncode!=0
                packet="""SET @t=UTC_TIMESTAMP(3); BEGIN;
                    CALL readiness_local_window('codex','subscription','chatgpt','CID',@t,'five_hour',10,NULL,@t+INTERVAL 1 HOUR,'device_app',0,NULL);
                    CALL readiness_local_window('codex','subscription','chatgpt','CID',@t,'weekly',20,NULL,@t+INTERVAL 1 DAY,'device_app',0,NULL);
                    CALL readiness_local_report('codex','subscription','chatgpt','CID',@t,1,'ready','official_app',NULL,NULL);
                    COMMIT;""".replace("CID",local_id)
                local("nobody",packet)
                # A known UUID from the owner's different provider cannot submit a Muse measurement.
                assert local("nobody","CALL readiness_meta_window('"+local_id+
                             "',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3),'weekly',20,UTC_TIMESTAMP(3)+INTERVAL 1 DAY)",False).returncode!=0
                state=local("nobody","SELECT identity_ok,local_manager,authenticated,availability FROM owner_readiness_scope WHERE connection_id='"+local_id+"'").stdout.strip()
                state_rows=state.splitlines()
                assert "1\t1\t1\tready" in state_rows,state
                bind="CALL owner_manager_thread('codex','subscription','chatgpt','"+local_id+"',"
                first=local("nobody",bind+"NULL,NULL)").stdout.strip()
                assert local("nobody",bind+"NULL,NULL)").stdout.strip()==first
                assert local("bin",bind+"NULL,NULL)",False).returncode
                if personal_thread_check:
                    prepare_python_session()
                    personal_thread_check(local, sock, env, int(first), local_id)
                    return
                from test_peer_recovery import exercise_recovery
                def autocommit_local(user,statement,check=True):
                    return sql("USE nexus;"+statement,user,check)
                exercise_recovery(autocommit_local,sql,FOUNDATION,local_id,packet,env,sock)
                if not registered:
                    sql((FOUNDATION/"risk-consent.sql").read_text())   # the runner already installed unit 0027
                local('root',"INSERT INTO risk_owner_install SELECT 1,UUID(),id,'unix:65534:nobody' FROM person WHERE person_key='foundation-owner'")
                sql("SET GLOBAL init_connect=''")
                subprocess.run(["runuser","-u","nobody","--","env","PYTHONPATH="+env["PYTHONPATH"],
                                "python3","-B",Path(__file__).with_name("test_runtime_maintenance.py"),sock,local_id],
                               env=env,check=True)

                local("nobody","CALL owner_post("+first+",UUID(),'synthetic')")
                reset=str(uuid.uuid4())
                new=local("nobody",bind+first+",'"+reset+"')").stdout.strip()
                assert new!=first and local("nobody",bind+first+",'"+reset+"')").stdout.strip()==new
                assert local("nobody",bind+first+",UUID())",False).returncode
                assert local("nobody","CALL owner_post("+first+",UUID(),'too late')",False).returncode
                assert local("nobody","SELECT COUNT(*) FROM owner_console_messages WHERE thread_id="+first).stdout.strip()=="1"
                assert local("nobody","SELECT provider_key FROM owner_console_thread_members WHERE thread_id="+new).stdout.strip()=="codex"
                # Two independent MariaDB connections request the same next epoch.
                from concurrent.futures import ThreadPoolExecutor
                replay=str(uuid.uuid4())
                def simultaneous(_):
                    r=local("nobody",bind+new+",'"+replay+"')",False)
                    assert r.returncode==0,r.stderr
                    return r.stdout.strip()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    left,right=pool.map(simultaneous,range(2))
                assert left==right and left!=new
                assert local("nobody","CALL readiness_personal_transition('codex',NULL,NULL,NULL)").stdout.strip()=="0"
                assert not local("nobody","SELECT thread_id FROM owner_manager_thread_live").stdout.strip()
                assert local("nobody","CALL owner_post("+left+",UUID(),'after logout')",False).returncode
                assert local("nobody",packet,False).returncode!=0
                assert local("root","SELECT COUNT(*) FROM readiness_report WHERE connection_id='"+local_id+"'").stdout.strip()=="1"
                assert local("root","SHOW COLUMNS FROM owner_migration_attempt LIKE 'connection_id'").stdout
                local("nobody","CALL owner_change_setup(UUID(),2,'nodes','1'); CALL owner_change_setup(UUID(),3,'path','migration')")
                before=local("root","SELECT COUNT(*) FROM owner_notification").stdout
                ticket=str(uuid.uuid4())
                # On the registered schema an attempt must name the confirmed public handbook (manager-bootstrap.sql trigger).
                hb_col,hb_val=(",handbook_revision",",1") if registered else ("","")
                local("nobody","INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,runtime_app"+hb_col+") SELECT '"+ticket+"',t.id,p.id,1,UUID(),'sending','fixture-app'"+hb_val+" FROM owner_console_threads t JOIN provider p ON p.provider_key='codex' WHERE t.thread_key='first'; UPDATE owner_migration_attempt SET status='not_sent' WHERE request_id='"+ticket+"'")
                assert local("root","SELECT status,status+0,connection_id FROM owner_migration_attempt WHERE request_id='"+ticket+"'").stdout.strip()=="not_sent\t4\tNULL"
                assert local("root","SELECT COUNT(*) FROM owner_notification").stdout==before
                local("root","CREATE USER games@localhost IDENTIFIED VIA unix_socket;GRANT nexus_readiness_reader TO games@localhost; SET DEFAULT ROLE nexus_readiness_reader FOR games@localhost;")
                assert not local("games","SELECT * FROM l0_readiness_threads").stdout.strip()
                local("root","INSERT INTO readiness_l0_grant(login_name,viewer_agent_id,thread_id) SELECT 'games',ps.agent_id,t.id FROM readiness_personal_slot ps JOIN provider p ON p.id=ps.provider_id JOIN owner_thread t ON t.thread_key='first' WHERE p.provider_key='claude'")
                assert local("games","SELECT COUNT(*) FROM l0_readiness_threads").stdout.strip()=="1"
                assert local("games","SELECT COUNT(*) FROM l0_readiness_agents").stdout.strip()!="0"
                assert local("games","SELECT * FROM owner_readiness_scope",False).returncode!=0
                assert local("games","SELECT connection_id FROM l0_readiness_agents",False).returncode!=0
                assert local("games","CALL readiness_bind_selected_managers()",False).returncode!=0
                assert local("games","SELECT COUNT(*) FROM l0_readiness_agents WHERE thread_id=(SELECT 99999)").stdout.strip()=="0"
                def l0(user,thread):
                    prepare_python_session()
                    return subprocess.run(["runuser","-u",user,"--","env","PYTHONPATH="+env["PYTHONPATH"],"python3","-B",FOUNDATION/"agent_readiness.py","--view-thread",str(thread),"--socket",sock],env=env,capture_output=True,text=True)
                first_id=int(local("root","SELECT id FROM owner_thread WHERE thread_key='first'").stdout)
                private_id=int(local("root","SELECT id FROM owner_thread WHERE thread_key='private'").stdout)
                legitimate=l0("games",first_id)
                assert legitimate.returncode==0,legitimate.stderr
                visible=json.loads(legitimate.stdout)["agents"]
                assert sum(r["local_manager"] for r in visible)==2
                assert all("connection_id" not in r and "dispatchable" not in r for r in visible)
                assert l0("games",private_id).returncode!=0 and l0("bin",first_id).returncode!=0
                # A non-manager cannot become a reader even if its login is granted a thread by mistake.
                local("root","INSERT INTO readiness_l0_grant SELECT 'games',a.id,t.id,UTC_TIMESTAMP(3),NULL FROM agent a JOIN owner_thread t ON t.thread_key='private' WHERE a.agent_key='b'")
                assert l0("games",private_id).returncode!=0
                # An imported manager without membership of the project cannot read its thread.
                local("root","INSERT INTO readiness_l0_grant SELECT 'games',ps.agent_id,t.id,UTC_TIMESTAMP(3),NULL FROM readiness_personal_slot ps JOIN provider p ON p.id=ps.provider_id JOIN owner_thread t ON t.thread_key='private' WHERE p.provider_key='claude'")
                assert l0("games",private_id).returncode!=0
                claude_id=str(uuid.uuid4())
                assert local("nobody","CALL readiness_personal_transition('claude','api','fixture-api','"+claude_id+"')").stdout.strip()=="1"
                def sending(attempt_no):
                    rid=str(uuid.uuid4())
                    local("nobody","INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,runtime_app,connection_id"+hb_col+") SELECT '"+rid+"',t.id,p.id,"+str(attempt_no)+",UUID(),'sending','fixture-app','"+claude_id+"'"+hb_val+" FROM owner_console_threads t JOIN provider p ON p.provider_key='claude' WHERE t.thread_key='first'")
                    return rid
                request=sending(1)
                def busy_for(rid):
                    code="""import agent_readiness as a,sys,pymysql
with pymysql.connect(unix_socket=sys.argv[1],user='nobody',database='nexus',cursorclass=pymysql.cursors.DictCursor) as db:
 with db.cursor() as c:
  s=a.manager_gate(c,int(sys.argv[2]),'claude','api','fixture-api',sys.argv[3],own_request_id=sys.argv[4] or None)
  print('busy' in s['reasons'])"""
                    prepare_python_session()
                    check=subprocess.run(["runuser","-u","nobody","--","env","PYTHONPATH="+env["PYTHONPATH"],"python3","-B","-c",code,str(sock),str(first_id),claude_id,rid],capture_output=True,env=env,text=True,check=True)
                    return check.stdout.strip()=="True"
                assert busy_for("") and busy_for(str(uuid.uuid4())) and not busy_for(request)
                states=json.loads(l0("games",first_id).stdout)["agents"]
                assert any(a["availability"]=="busy" and a["provider"]=="claude" for a in states)
                assert local("games","SELECT busy_request_id FROM l0_readiness_agents",False).returncode!=0
                second=sending(2)
                assert busy_for(request) and busy_for(second)
                local("nobody","UPDATE owner_migration_attempt SET status='not_sent' WHERE request_id IN ('"+request+"','"+second+"')")
                assert not busy_for("")
                local("root","INSERT INTO project_member(project_id,agent_id,member_role,source,created_by) SELECT pr.id,ps.agent_id,'lead','fixture','fixture' FROM project pr JOIN readiness_personal_slot ps JOIN provider p ON p.id=ps.provider_id WHERE pr.project_key='private' AND p.provider_key='claude'")
                scoped=l0("games",private_id)
                assert scoped.returncode==0 and len(json.loads(scoped.stdout)["agents"])==1
                local("root","UPDATE project_member SET is_active=0 WHERE project_id=(SELECT id FROM project WHERE project_key='private')")
                assert l0("games",private_id).returncode!=0
                local("root","CREATE USER mail@localhost IDENTIFIED VIA unix_socket;GRANT nexus_readiness_reader TO mail@localhost; SET DEFAULT ROLE nexus_readiness_reader FOR mail@localhost;")
                assert l0("mail",first_id).returncode!=0
                local("root","UPDATE readiness_l0_grant SET login_name='mail' WHERE login_name='games'")
                assert l0("mail",first_id).returncode==0 and l0("games",first_id).returncode!=0
                local("root","INSERT INTO readiness_l0_grant SELECT 'games',a.id,t.id,UTC_TIMESTAMP(3),NULL FROM agent a JOIN owner_thread t ON t.thread_key='first' WHERE a.agent_key='b'")
                assert l0("games",first_id).returncode!=0
                local("root","UPDATE readiness_l0_grant SET valid_from=UTC_TIMESTAMP()-INTERVAL 2 HOUR,valid_to=UTC_TIMESTAMP()-INTERVAL 1 HOUR")
                assert l0("mail",first_id).returncode!=0
                local("root","DELETE FROM readiness_l0_grant")
                assert local("games","SELECT COUNT(*) FROM l0_readiness_agents").stdout.strip()=="0"
                print("PASS real MariaDB: scoped reporters, identity, all windows, missing/zero/stale/reset, busy, method, project, rotation, official API policy, personal slots, delegated L0 roster, foreign project denial, login rotation and revocation")
            finally:
                server.terminate();server.wait(10)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix",type=Path,default=Path("/usr"))
    parser.add_argument("--rotation-delay",type=float,default=0)
    args=parser.parse_args()
    # The standalone run prepares the schema like the suites of the shared fixture: through the real runner and
    # its register (nexus_migrate.py apply --clean), so the owner store's schema gate serves this database.
    os.environ["NEXUS_QA_REGISTERED"]="1"
    run(args.mariadb_prefix,args.rotation_delay,registered=True)
