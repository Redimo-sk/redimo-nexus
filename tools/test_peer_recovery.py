# SPDX-License-Identifier: AGPL-3.0-only
"""Integrated in test_agent_readiness.py's real disposable MariaDB fixture."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
from uuid import uuid4


def exercise_recovery(local, sql, foundation, cid, packet, env, sock):
    for name in ('meta-readiness-windows.sql','m3-task-ledger.sql','m3-task-recipient-scope.sql','m3-peer-recovery.sql'):
        applied=sql((foundation/name).read_text(),check=False)
        assert not applied.returncode,(name,applied.stderr)
    first=int(local("root","SELECT id FROM owner_thread WHERE thread_key='first'").stdout)
    local('root',f"""
        CREATE USER sys@localhost IDENTIFIED VIA unix_socket;
        CREATE USER news@localhost IDENTIFIED VIA unix_socket;
        GRANT nexus_m3_recovery TO sys@localhost;
        SET DEFAULT ROLE nexus_m3_recovery FOR sys@localhost;
        GRANT EXECUTE ON PROCEDURE nexus.m3_shadow_step TO news@localhost;
        INSERT INTO m3_shadow_worker_scope VALUES ('sys',{first}),('news',{first});
        INSERT INTO readiness_l0_grant(login_name,viewer_agent_id,thread_id,valid_from)
          SELECT IF(p.provider_key='codex','sys','news'),s.agent_id,{first},UTC_TIMESTAMP(3)-INTERVAL 1 MINUTE
          FROM readiness_personal_slot s JOIN provider p ON p.id=s.provider_id;
    """)
    def cli(thread=first):
        return subprocess.run(['runuser','-u','sys','--','env','PYTHONPATH='+env['PYTHONPATH'],
            'python3','-B',foundation/'agent_readiness.py','--recover-thread',str(thread),'--socket',sock],
            capture_output=True,text=True,env=env,timeout=12)
    def recover():
        return local('sys',f'CALL m3_recover_peer({first})').stdout.strip()
    def task(started=False):
        rid=str(uuid4())
        tid=int(local('root',f"INSERT INTO owner_message(thread_id,request_id,body) VALUES ({first},UUID(),'fixture');"
            f"CALL owner_shadow_task_create('{rid}',{first},LAST_INSERT_ID())").stdout)
        sid=str(uuid4())
        local('news',f"CALL m3_shadow_step({tid},'{sid}',0,'claim',NULL)")
        if started:
            local('news',f"CALL m3_shadow_step({tid},'{sid}',1,'begin_effect',NULL)")
        return tid,sid
    def expire(tid):
        local('root',f"UPDATE m3_task SET lease_expires_at=UTC_TIMESTAMP()-INTERVAL 1 HOUR WHERE id={tid}")
    def record_live(packet):
        # The older test uses an elapsed-time clock; this new procedure deliberately
        # ignores client time. Cross the prior observation on the real DB clock.
        import time
        until=time.monotonic()+45
        while time.monotonic()<until:
            ahead=local('root',f"SET timestamp=DEFAULT; SELECT UTC_TIMESTAMP(3)>GREATEST(r.measured_at,c.bound_at)+INTERVAL 100000 MICROSECOND FROM readiness_report r JOIN readiness_connection c USING(connection_id) WHERE connection_id='{cid}'").stdout.strip()
            if ahead=='1':
                result=local('nobody',"SET SESSION timestamp=DEFAULT;"+packet.replace("'official_app',NULL,NULL","'official_app',@t,NULL"),False)
                if result.returncode==0:
                    return
                assert any(marker in result.stderr for marker in ('invalid_readiness_report','readiness_source_denied','Duplicate entry')),result.stderr
            time.sleep(.15)
        raise AssertionError("database wall clock failed to advance past the previous test observation")
    # Server operations deliberately reset any client-controlled session clock.
    record_live(packet)
    initial=cli()
    assert initial.stdout.strip()=='idle',(initial.stderr,
        local('sys',f'CALL m3_recover_peer({first})',False).stderr,
        local('root','SELECT agent_key,identity_ok,authenticated,busy_count,required_windows,measured_at,received_at,UTC_TIMESTAMP(3) FROM owner_readiness_scope').stdout,
        local('root','SET timestamp=DEFAULT; SELECT agent_key FROM m3_recovery_health; SELECT UTC_TIMESTAMP(3),login_name,viewer_agent_id,valid_from FROM readiness_l0_grant; SELECT * FROM m3_shadow_worker_scope').stdout)
    # Time skew in the caller session must not bring a stale peer back.
    local('root',f"UPDATE readiness_report SET last_ack_at=UTC_TIMESTAMP(3)-INTERVAL 1 HOUR WHERE connection_id='{cid}'")
    assert cli().returncode
    record_live(packet.replace("five_hour',10","five_hour',100"))
    assert cli().returncode
    record_live(packet)
    transaction_probe="""import pymysql,sys
with pymysql.connect(unix_socket=sys.argv[1],user='sys',database='nexus',autocommit=True) as db:
 with db.cursor() as c:
  c.execute('START TRANSACTION')
  try: c.execute('CALL m3_recover_peer(%s)',(int(sys.argv[2]),))
  except pymysql.MySQLError as err: assert err.args[0]==1644
  else: raise AssertionError('open transaction accepted')
  c.execute('SELECT @@in_transaction')
  assert c.fetchone()==(1,)
  db.rollback()"""
    subprocess.run(['runuser','-u','sys','--','env','PYTHONPATH='+env['PYTHONPATH'],
                    'python3','-B','-c',transaction_probe,str(sock),str(first)],check=True,env=env)
    assert cli(first+9000).returncode
    tid,sid=task()
    assert recover()=='idle'
    expire(tid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes=sorted(pool.map(lambda _:recover(),range(2)))
        assert outcomes==['idle','queued'],outcomes
    assert local('root',f"SELECT CONCAT(state,':',lease_epoch,':',revision) FROM m3_task WHERE id={tid}").stdout.strip()=='queued:2:3'
    assert local('news',f"CALL m3_shadow_step({tid},'{sid}',1,'heartbeat',NULL)",False).returncode
    tid,_=task(started=True)
    expire(tid)
    local('root',f"UPDATE readiness_report SET authenticated=0 WHERE connection_id='{cid}'")
    assert cli().returncode
    record_live(packet)
    assert cli().stdout.strip()=='uncertain' and recover()=='idle'
    assert local('root',f"SELECT COUNT(*) FROM m3_task_event WHERE task_id={tid} AND new_state='uncertain'").stdout.strip()=='1'
    assert local('sys','SELECT body FROM owner_message',False).returncode
    assert local('sys','SELECT * FROM m3_recovery_health',False).returncode
    assert local('root',"SELECT COUNT(*) FROM m3_outbox WHERE mode<>'held'").stdout.strip()=='0'
    local('root',"DELETE FROM readiness_l0_grant WHERE login_name IN ('sys','news')")
    local('root',f"UPDATE readiness_report SET last_ack_at=NULL WHERE connection_id='{cid}'")  # next independent scenario
    print('PASS peer recovery through scoped Unix runner: active lease untouched; concurrent takeover fenced once; lost authentication denied; ambiguous effect recorded once; no outgoing transport.')
