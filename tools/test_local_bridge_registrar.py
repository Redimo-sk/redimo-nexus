# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only in the private bootstrap fixture. No network, vendor process, or real credential."""
import os, pwd, subprocess, sys, json, time, uuid
from pathlib import Path
assert os.stat('/proc/self/ns/net').st_ino!=os.stat('/proc/1/ns/net').st_ino
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'foundation'),str(root/'tools/pending-migrations')]
import local_bridge_registrar as gate
import pymysql
sock=os.environ['FIXTURE_SOCKET'];prefix=os.environ['B']; mode=sys.argv[1]
if mode=='setup':
    directory=Path(sock).parent.resolve()
    assert directory.parent==Path('/tmp') and directory.name.startswith('tmp.') and Path(sock).is_socket()
    assert os.path.samefile(directory/'passwd','/etc/passwd') and any(row.split()[4]=='/etc/passwd' for row in Path('/proc/self/mountinfo').read_text().splitlines())
    assert os.stat('/proc/self/ns/mnt').st_ino!=os.stat('/proc/1/ns/mnt').st_ino
def sql(statement,user='root',fail=False):
    cmd=[prefix+'/bin/mariadb','--no-defaults','--socket='+sock,'-BN','nexus','-u'+user]
    if user!='root': cmd=['runuser','-u',user,'--',*cmd]
    if user=='nobody': statement='START TRANSACTION; '+statement+'; COMMIT'
    p=subprocess.run(cmd,input=statement,text=True,capture_output=True,timeout=12)
    if bool(p.returncode)!=fail:raise AssertionError((statement[:75],p.stderr[-500:]))
    return p.stdout.strip()
def env_for(s):
    return {**os.environ,'NEXUS_LEASE_SESSION':s,'PYTHONPATH':str(root/'foundation')+':'+os.environ.get('PYTHONPATH','')}
def spawn_lease(holder,cid,th,epoch,pin,attach=True):
    from claude_manager_scope import account_pin
    sid=str(uuid.uuid4())
    row=sql(f"CALL mcp_terminal_resume_scope('{sid}','{pin}')",holder).split('\t')
    assert row[:3]==['1',str(th),cid], row
    assert row[3]==str(epoch)
    if not attach:return sid
    row=sql(f"CALL mcp_lease_attach('{sid}',{th},'{cid}',{epoch})",holder).split('\t')
    assert row[:3]==['1',str(th),cid], row
    return sid
if mode=='setup':
    from risk_consent import terms
    _,dig=terms(root/'foundation/START.md')
    sql(f"""INSERT INTO risk_owner_install SELECT 1,UUID(),owner_id,'unix:65534:nobody' FROM owner_thread WHERE thread_key='first';
    INSERT INTO risk_owner_terms VALUES ('{dig}','fixture');
    INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) SELECT instance_id,owner_id,'{dig}',1 FROM risk_owner_install;""")
    cid=str(uuid.uuid4()); rid=str(uuid.uuid4())
    sql("CALL owner_change_setup_roster(UUID(),0,'managers','1','[\"claude\"]'); CALL readiness_bind_selected_managers()", 'nobody')
    m="'claude','subscription','claude_manager_terminal'"
    assert sql(f"CALL readiness_personal_transition({m},'{cid}')",'nobody')=='1'
    sql(f"CALL readiness_local_report({m},'{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL); CALL owner_manager_thread({m},'{cid}',NULL,NULL)",'nobody')
    sql(f"CALL owner_create_project('{rid}','Synthetic project')",'nobody')
    proj=int(sql(f"SELECT id FROM project WHERE project_key='owner-{rid}'"))
    th=int(sql(f"SELECT id FROM owner_thread WHERE project_id={proj} ORDER BY id LIMIT 1"))
    rev=int(sql(f"SELECT revision FROM owner_project_manager_choices WHERE project_id={proj} AND connection_id='{cid}'",'nobody'))
    sql(f"CALL owner_edit_project_manager({proj},'{cid}',{rev},1)",'nobody')
    own=int(sql("SELECT owner_id FROM risk_console_binding"))
    aid=int(sql(f"SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}'")); worker='nxbridge-'+str(aid)
    assert os.geteuid()==0
    # passwd lives in a test-private bind mount and the file system vanishes with the fixture.
    with open('/etc/passwd','a') as f:f.write(f"{worker}:x:48129:65534:fixture:/nonexistent:/usr/sbin/nologin\n")
    holder='nx-test-holder'; reg=gate.REGISTRAR
    end=sql("SELECT DATE_FORMAT(task_now()+INTERVAL 1 HOUR,'%Y-%m-%d %H:%i:%s')")
    proc=subprocess.run([sys.executable,'-I','-B',str(root/'tools/claude-manager-seat.py'),'grant','--login',holder,'--connection',cid,
        '--project',str(proj),'--valid-until',end,'--socket',sock],capture_output=True,text=True)
    assert proc.returncode==0,proc.stdout+proc.stderr
    pin='a'*64 # local synthetic claim in place of a first-party auth-status result
    offer=sql("CALL mcp_terminal_offer()",holder).split('\t')
    assert offer[0]==cid and int(offer[3])==proj, offer
    manager_thread,epoch=map(int,offer[1:3])
    assert sql(f"CALL mcp_terminal_confirm_offer('{cid}',{manager_thread},{epoch},{proj},'{pin}')",holder)=='1'
    gen=int(sql(f"SELECT generation FROM readiness_connection WHERE connection_id='{cid}'"))
    sql(f"CREATE USER '{reg}'@localhost IDENTIFIED VIA unix_socket; CREATE USER '{worker}'@localhost IDENTIFIED VIA unix_socket; GRANT EXECUTE ON PROCEDURE nexus.bridge_register_local TO '{reg}'@localhost;")
    for n in ('read','ack','reply'):sql(f"GRANT EXECUTE ON PROCEDURE nexus.bridge_{n} TO '{worker}'@localhost")
    print('Fixture PUBLIC schema grants (schema names only):',sql("SELECT Db FROM mysql.db WHERE BINARY User=BINARY 'PUBLIC' ORDER BY Db").splitlines(),flush=True)
    for principal in (reg,worker):
        minimal=sql(f"SELECT bridge_minimal_principal('{principal}')")
        if minimal!='1':
            for tab in ('global_priv','db','tables_priv','columns_priv','procs_priv','roles_mapping','proxies_priv'):
                print('fixture PUBLIC rows',tab,sql(f"SELECT COUNT(*) FROM mysql.{tab} WHERE BINARY User=BINARY 'PUBLIC'"),flush=True)
            print('fixture PUBLIC grants',sql('SHOW GRANTS FOR PUBLIC'),flush=True)
            raise AssertionError(('fixture must have a minimal principal',principal,minimal))
    sql("GRANT SELECT ON nexus.project TO PUBLIC")
    assert sql(f"SELECT bridge_minimal_principal('{reg}'),bridge_minimal_principal('{worker}')")=='0\t0'
    sql("REVOKE SELECT ON nexus.project FROM PUBLIC")
    assert sql(f"SELECT bridge_minimal_principal('{reg}'),bridge_minimal_principal('{worker}')")=='1\t1'
    print('PASS minimal fixture identity and rejection of ambient PUBLIC privilege on nexus.project',flush=True)
    transitions=('project_status','membership','member_expiry','scope_restore','project_epoch','project_delete','holder_validity',
                 'suspension','owner_consent','account_delete','selected_again')
    for variant in ('wrong_account','wrong_generation','wrong_owner','wrong_project','wrong_worker_uid',*('normal',)*5,'repeat_closed','superseded','extended_privilege',
                    'issuer_privilege','provider_exit','revoke','account_changed','expires','shorten_active','worker_exit',*transitions,'db_restart','fresh_after_restart'):
        if variant=='repeat_closed':
            args2=[sys.executable,'-B',__file__,'supervise','wrong_reused_lease']
            second=subprocess.run(args2,env={**env_for(sid),'TEST_CONTEXT':json.dumps(args)},text=True,capture_output=True,timeout=10)
            assert second.returncode==0 and second.stdout.strip()=='rejected',second.stderr
            print('PASS same consumed session refused on ordinary registration',flush=True)
            continue
        child_attaches=variant in ('normal','fresh_after_restart')
        sid=spawn_lease(holder,cid,manager_thread,epoch,pin,not child_attaches)
        assert sql(f"SELECT COUNT(*) FROM bridge_claude_launch WHERE sid='{sid}' AND thread_id={th} AND project_id={proj}")==('0' if child_attaches else '1')
        if variant=='expires':sql(f"UPDATE mcp_terminal_account SET valid_until=task_now()+INTERVAL 3 SECOND WHERE connection_id='{cid}'")
        # Supervision and all nested assertions run in a separate process, dropping root after fixture startup.
        args=dict(owner=own,connection=cid,generation=gen,project=proj,thread=th,holder=holder,worker=worker,session=sid,provider='claude',authority='confirmed-project-lease')
        proc=subprocess.Popen([sys.executable,'-B',__file__,'supervise',variant],env={**env_for(sid),'TEST_CONTEXT':json.dumps(args),'TEST_MANAGER_THREAD':str(manager_thread),'TEST_EPOCH':str(epoch)},stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            signal=proc.stdout.readline().strip()
            if variant.startswith('wrong_'):
                assert signal=='rejected' and proc.wait(5)==0,variant
                print('PASS',variant,flush=True)
                continue
            assert signal=='ready',variant
            # A separate trusted connection may observe liveness without claiming the worker identity.
            assert sql(f"SELECT bridge_local_grant_live('{sid}','{cid}',{th},{proj}),bridge_local_holder('{sid}','{cid}',{th},{proj}) IS NULL")=='1\t1'
            assert sql(f"SELECT COUNT(*) FROM bridge_live_peer bp JOIN information_schema.PROCESSLIST ip ON ip.ID=bp.issuer_connection_id AND ip.USER='{reg}' JOIN bridge_claude_launch a ON a.sid='{sid}' AND IS_USED_LOCK(a.issuer_lock)=ip.ID WHERE bp.session_id='{sid}'")=='1'
            if variant in transitions:
                mid=(f"project_id={proj} AND agent_id={aid} AND BINARY source_ref=BINARY '{cid}'")
                look=f"SELECT ended_at IS NOT NULL FROM bridge_work_session WHERE session_id='{sid}'"
                iq='INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) SELECT instance_id,owner_id,'+f"'{dig}',"
                edits={
                    'project_status':(f'UPDATE project SET is_active=0 WHERE id={proj}',f'UPDATE project SET is_active=1 WHERE id={proj}'),
                    'membership':(f'UPDATE project_member SET is_active=0 WHERE {mid}',f'UPDATE project_member SET is_active=1 WHERE {mid}'),
                    'member_expiry':(f'UPDATE project_member SET valid_to=task_now() WHERE {mid}',f'UPDATE project_member SET valid_to=NULL WHERE {mid}'),
                    'scope_restore':(f'DELETE FROM task_agent_scope WHERE agent_id={aid} AND thread_id={th}',f'INSERT INTO task_agent_scope VALUES({aid},{th})'),
                    'project_epoch':(f"UPDATE mcp_terminal_confirmed_project SET epoch=epoch+1 WHERE connection_id='{cid}'",f"UPDATE mcp_terminal_confirmed_project SET epoch={epoch} WHERE connection_id='{cid}'"),
                    'project_delete':(f"DELETE FROM mcp_terminal_confirmed_project WHERE connection_id='{cid}'",f"INSERT INTO mcp_terminal_confirmed_project VALUES('{cid}',{manager_thread},{epoch},{proj})"),
                    'holder_validity':(f"UPDATE task_agent_binding SET valid_to=task_now() WHERE login_name='{holder}'",f"UPDATE task_agent_binding SET valid_to='{end}' WHERE login_name='{holder}'"),
                    'suspension':(f"INSERT INTO mcp_terminal_suspension VALUES('{cid}',task_now())",f"DELETE FROM mcp_terminal_suspension WHERE connection_id='{cid}'"),
                    'owner_consent':(iq+'0 FROM risk_owner_install',iq+'1 FROM risk_owner_install'),
                    'account_delete':(f"DELETE FROM mcp_terminal_account WHERE connection_id='{cid}'",f"INSERT INTO mcp_terminal_account VALUES('{cid}','{holder}',NULL,'{end}')"),
                    'selected_again':(f"DELETE FROM readiness_selected WHERE agent_id={aid}",f"INSERT INTO readiness_selected(agent_id,connection_id) VALUES({aid},'{cid}')")}
                away,back=edits[variant]
                sql(away);assert sql(look)=='1',variant
                sql(back)
                if variant=='selected_again':
                    # Selecting the connection again does not restore project membership. Use the normal owner operation.
                    rev=int(sql(f"SELECT revision FROM owner_project_manager_choices WHERE project_id={proj} AND connection_id='{cid}'",'nobody'))
                    sql(f"CALL owner_edit_project_manager({proj},'{cid}',{rev},1)",'nobody')
                if variant=='account_delete':assert sql(f"CALL mcp_terminal_confirm_offer('{cid}',{manager_thread},{epoch},{proj},'{pin}')",holder)=='1'
                assert sql(look)=='1' and sql(f"SELECT bridge_local_grant_live('{sid}','{cid}',{th},{proj})")=='0',variant
            if variant=='superseded':
                newer=spawn_lease(holder,cid,manager_thread,epoch,pin)
                assert newer!=sid and sql(f"SELECT ended_at IS NOT NULL FROM bridge_work_session WHERE session_id='{sid}'")=='1'
                newest={**args,'session':newer}
                new=subprocess.Popen([sys.executable,'-B',__file__,'supervise','successor'],env={**env_for(newer),'TEST_CONTEXT':json.dumps(newest)},stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
                try:
                    assert new.stdout.readline().strip()=='ready'
                    assert sql(f"SELECT COUNT(*) FROM bridge_work_session WHERE connection_id='{cid}' AND ended_at IS NULL")=='1'
                    assert sql(f"SELECT bridge_local_grant_live('{sid}','{cid}',{th},{proj}),bridge_local_grant_live('{newer}','{cid}',{th},{proj})")=='0\t1'
                    new.stdin.write('continue\n');new.stdin.flush();assert new.wait(10)==0
                finally:
                    if new.poll() is None:new.kill();new.wait()
            if variant=='issuer_privilege':sql(f"GRANT SELECT ON nexus.project TO '{reg}'@localhost")
            if variant=='normal':
                # Synthetic approval ONLY, separate from the owner application's publishing feature.
                sql(f"""INSERT INTO owner_message(thread_id,request_id,body) VALUES({th},UUID(),'SYNTHETIC REGISTERED RECEIVER');
                SET @m=LAST_INSERT_ID(),@prov=(SELECT id FROM provider WHERE provider_key='claude');
                INSERT INTO owner_message_recipient VALUES(@m,@prov);
                INSERT INTO task(idempotency_key,title,thread_id,message_id,project_id,origin,created_by_ref,state,
                  assigned_agent_id,recipient_provider_id,lease_login,lease_session,lease_epoch,attempt_no,lease_expires_at,created_at,updated_at)
                SELECT UUID(),'fixture',{th},@m,{proj},'owner','fixture','claimed',{aid},@prov,'{holder}@localhost','{sid}',1,1,
                  task_now()+INTERVAL 1 HOUR,task_now(),task_now();
                INSERT INTO bridge_manual_delivery(session_id,message_id,task_id,attempt_no,lease_epoch,source_sha,approval_ref,valid_until,export_text,export_sha)
                SELECT '{sid}',m.id,t.id,1,1,SHA2(m.body,256),'synthetic-only',task_now()+INTERVAL 1 HOUR,m.body,SHA2(m.body,256)
                FROM owner_message m JOIN task t ON t.message_id=m.id WHERE m.id=@m;""")
            if variant=='db_restart':
                # The caller is the required private namespace fixture, with its own local datadir.
                d=Path(sock).parent
                assert d.is_relative_to(Path('/tmp')) and d.joinpath('db.pid').is_file()
                sql('SHUTDOWN')
                # Under a CPU quota the shutdown and the InnoDB start can take seconds: wait up to 60 s each.
                stop=time.monotonic()+60
                while d.joinpath('db.pid').exists() and time.monotonic()<stop:
                    time.sleep(.05)
                restart=subprocess.Popen([prefix+'/sbin/mariadbd','--no-defaults','--user=root','--basedir='+prefix,'--datadir='+str(d/'data'),'--socket='+sock,'--pid-file='+str(d/'db.pid'),'--skip-networking','--log-error='+str(d/'restart-test.log'),'--lc-messages-dir='+prefix+'/share/mysql'])
                ready=time.monotonic()+60
                while True:
                    try:
                        if sql('SELECT 1')=='1':break
                    except AssertionError:
                        if time.monotonic()>=ready:raise
                        time.sleep(.1)
                assert sql('SELECT COUNT(*) FROM bridge_live_peer')=='0'
                assert sql(f"SELECT bridge_local_grant_live('{sid}','{cid}',{th},{proj})")=='0'

            if variant=='expires':
                deadline=time.monotonic()+12
                while sql(f"SELECT task_now()>=valid_until FROM bridge_work_session WHERE session_id='{sid}'")!='1':
                    assert time.monotonic()<deadline,'DB grant clock did not reach its actual expiry'
                    time.sleep(.15)
                assert sql(f"SELECT bridge_local_grant_live('{sid}','{cid}',{th},{proj})")=='0'

            if variant=='shorten_active':
                sql(f"UPDATE mcp_terminal_account SET valid_until=task_now()+INTERVAL 1 SECOND WHERE connection_id='{cid}'")
                sql(f"UPDATE mcp_terminal_account SET valid_until='{end}' WHERE connection_id='{cid}'")
                assert sql(f"SELECT ended_at IS NOT NULL FROM bridge_work_session WHERE session_id='{sid}'")=='1'
            if variant=='extended_privilege':sql(f"GRANT SELECT ON nexus.project TO '{worker}'@localhost")
            if variant=='revoke':sql(f"UPDATE mcp_launch_lease SET state='revoked',ended_at=task_now() WHERE lease_uuid='{sid}'")
            if variant=='account_changed':
                sql(f"UPDATE mcp_terminal_account SET account_pin=REPEAT('b',64) WHERE connection_id='{cid}'")
                sql(f"UPDATE mcp_terminal_account SET account_pin=NULL WHERE connection_id='{cid}'")
                assert sql(f"CALL mcp_terminal_confirm_offer('{cid}',{manager_thread},{epoch},{proj},'{pin}')",holder)=='1'
                assert sql(f"SELECT ended_at IS NOT NULL FROM bridge_work_session WHERE session_id='{sid}'")=='1'
            if variant=='normal':
                vals=sql(f"SELECT bridge_local_grant_live('{sid}','{cid}',{th},{proj}),ended_at IS NULL,valid_until>task_now(),last_position FROM bridge_work_session WHERE session_id='{sid}'")
                assert vals=='1\t1\t1\t1',('ordinary delivery before read',vals)
            proc.stdin.write('continue\n');proc.stdin.flush()
            assert proc.wait(12)==0,variant
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
        if variant=='expires':sql(f"UPDATE mcp_terminal_account SET valid_until='{end}' WHERE connection_id='{cid}'")
        if variant=='issuer_privilege':sql(f"REVOKE SELECT ON nexus.project FROM '{reg}'@localhost")
        if variant=='extended_privilege':sql(f"REVOKE SELECT ON nexus.project FROM '{worker}'@localhost")
        assert sql(f"SELECT bridge_local_grant_live('{sid}','{cid}',{th},{proj})")=='0'
        print('PASS',variant,flush=True)
        if variant=='fresh_after_restart':
            sql('SHUTDOWN');restart.wait(10)
    print('PASS fresh synthetic registrations, terminal policy transitions, child exits and new lease after restart.')
elif mode=='supervise':
    from dataclasses import replace
    import select
    start=gate.ApprovedStart(**json.loads(os.environ['TEST_CONTEXT']))
    variant=sys.argv[2]
    if variant=='wrong_account': start=replace(start,holder='nx-test-other')
    if variant=='wrong_generation': start=replace(start,generation=start.generation+1)
    if variant=='wrong_owner': start=replace(start,owner=start.owner+1)
    if variant=='wrong_project': start=replace(start,project=start.project+1)
    hu=pwd.getpwnam(start.holder).pw_uid;wu=pwd.getpwnam(start.worker).pw_uid;ru=pwd.getpwnam(gate.REGISTRAR).pw_uid
    child_args=dict(group=65534,extra_groups=[])
    if variant in ('normal','fresh_after_restart'):
        # The supervised synthetic holder itself attaches over its authenticated local SQL channel.
        # This measures the intended launcher handoff; the DB still has no provider PID column.
        attached = """import os,sys,pymysql
s,c,th,epoch,dbsock=sys.argv[1:]
db=pymysql.connect(unix_socket=dbsock,user=os.environ['FIXTURE_HOLDER'],database='nexus',autocommit=True)
with db.cursor() as cur:
    cur.execute('CALL mcp_lease_attach(%s,%s,%s,%s)',(s,int(th),c,int(epoch)))
    row=cur.fetchone()
    assert row and row[0]==1
print(os.getpid(),os.geteuid(),flush=True)
sys.stdin.buffer.read()
db.close()
"""
        import nexus_bridge_launcher as launcher
        provider=launcher.spawn(pwd.getpwnam(start.holder),[sys.executable,'-B','-c',attached,start.session,start.connection,
            os.environ['TEST_MANAGER_THREAD'],os.environ['TEST_EPOCH'],sock],{**os.environ,'FIXTURE_HOLDER':start.holder})
        assert select.select([provider.stdout],[],[],4)[0]
        assert provider.stdout.readline().decode().strip()==f'{provider.pid} {hu}'
    else:
        provider=subprocess.Popen(['/usr/bin/cat'],user=hu,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,**child_args)
    worker_args=[sys.executable,'-B',str(root/'foundation/addressed_message_bridge.py'),'--socket',sock,'--connection-id',start.connection]
    if variant in ('normal','fresh_after_restart'):
        worker=launcher.spawn(pwd.getpwnam(start.worker),worker_args,os.environ.copy())
    else:
        worker=subprocess.Popen(worker_args,user=(hu if variant=='wrong_worker_uid' else wu),
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,**child_args)
    os.setgroups([]);os.setgid(65534);os.setuid(ru)
    try:
        # A caller-submitted ID or unrelated principal cannot be used instead of the original owned handles.
        for bad in (replace(start,provider='grok'),replace(start,provider='codex'),replace(start,authority='owner-chat'),replace(start,holder=start.worker)):
            try:
                with gate.registered(bad,provider,worker,_socket=sock):raise AssertionError('unsupported activation')
            except gate.Unavailable:pass
        if variant.startswith('wrong_'):
            try:
                with gate.registered(start,provider,worker,_socket=sock):raise AssertionError('bad scope accepted')
            except (pymysql.MySQLError,gate.Unavailable) as err:
                assert 'bridge_unavailable' in str(err),err
                print('rejected',flush=True)
            sys.exit(0)
        def read_ok():
            rpc={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'bridge_read','arguments':{'connection_id':start.connection,'after_id':'0'}}}
            worker.stdin.write((json.dumps(rpc)+'\n').encode());worker.stdin.flush()
            assert select.select([worker.stdout],[],[],3)[0]
            r=json.loads(worker.stdout.readline())
            return ('result' in r and not r['result'].get('isError')),r
        with gate.registered(start,provider,worker,_socket=sock,discard_worker_stderr=True) as closed:
            worker.stdin.write(b'{"jsonrpc":"2.0","id":9,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n');worker.stdin.flush()
            assert 'result' in json.loads(worker.stdout.readline())
            ok,r=read_ok();assert ok,r
            print('ready',flush=True)
            assert input()=='continue'
            if variant=='provider_exit':
                provider.stdin.close();provider.wait(3);assert closed.wait(3);assert not read_ok()[0]
            elif variant=='worker_exit':
                worker.stdin.close();worker.wait(3);assert closed.wait(3)
            elif variant in ('fresh_after_restart','successor'):assert read_ok()[0]
            elif variant=='db_restart':assert closed.wait(3) and not read_ok()[0]
            elif variant in ('superseded','project_status','membership','member_expiry','scope_restore','project_epoch','project_delete','holder_validity','suspension','owner_consent','account_delete','selected_again','issuer_privilege','revoke','account_changed','db_restart','extended_privilege','expires','shorten_active'):assert not read_ok()[0]
            else:
                ok,row=read_ok();assert ok,row
                msg=json.loads(row['result']['content'][0]['text'])['message']
                assert msg['text']=='SYNTHETIC REGISTERED RECEIVER'
                for n,extra in (('bridge_ack',{}),('bridge_reply',{'text':'SYNTHETIC LOCAL ONLY'})):
                    rpc={'jsonrpc':'2.0','id':11,'method':'tools/call','params':{'name':n,'arguments':{'connection_id':start.connection,'session_id':start.session,'message_id':msg['message_id'],**extra}}}
                    worker.stdin.write((json.dumps(rpc)+'\n').encode());worker.stdin.flush()
                    r=json.loads(worker.stdout.readline());assert not r['result'].get('isError'),r
        if worker.poll() is None:assert not read_ok()[0]
    finally:
        if not worker.stdin.closed:worker.stdin.close()
        if not provider.stdin.closed:provider.stdin.close()
        worker.wait(3);provider.wait(3)
