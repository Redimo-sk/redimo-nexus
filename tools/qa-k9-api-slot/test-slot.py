"""2001357. Private, disposable MariaDB with real K9 roles and no external worker."""
from contextlib import contextmanager
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import sys, json, socket, uuid, hashlib, subprocess
import pymysql
from pymysql.cursors import DictCursor
sys.path.insert(0,str(Path.cwd()/'foundation'))
from k9_broker import Broker,Database,consent_text
import k9_protocol as wire

db_path=Path(sys.argv[1])
assert db_path.is_socket() and (db_path.parent/'.xai-lifecycle-disposable').is_file()
assert {n for _,n in socket.if_nameindex()}=={'lo'}
def uid(): return str(uuid.uuid4())
CLUSTER=uid()
ACTOR='unix:1000:fixture'
class NoVault:
    cluster_id=CLUSTER

@contextmanager
def tx(role='root'):
    with pymysql.connect(unix_socket=str(db_path),user=role,database='nexus',cursorclass=DictCursor,
                         autocommit=False,read_timeout=15,write_timeout=15) as db, db.cursor() as c:
        if role!='root':
            c.execute('SET ROLE '+ROLES[role])
        try:
            yield c
            db.commit()
        except Exception:
            db.rollback()
            raise

def one(c,q,args=()):
    c.execute(q,args)
    r=c.fetchone()
    assert not c.fetchone()
    while c.nextset(): pass
    return r

def denied(code,task,role='qak9'):
    try:
        with tx(role) as c:
            task(c)
    except pymysql.MySQLError as err:
        assert err.args[0]==1644 and err.args[1]==code, err.args[:2]
    else:
        raise AssertionError(code)

def consent(c,r,phase='done',actor=ACTOR):
    a,rid,g,p,m=r
    action='store' if g==1 else 'rotate'
    Broker.begin(c,rid,action,hashlib.sha256(rid.encode()).hexdigest(),a)
    t=consent_text()
    Broker.consent(c,rid,a,action,g,p,m,(actor,t['version'],t['lang'],t['sha256']))
    if phase=='done': finish(c,r)

def finish(c,r):
    Broker.finish(c,r[1],{'account_id':r[0],'state':'key_saved','generation':r[2]})

def account(c,p='deepseek',state='key_saved',phase='done',actor=ACTOR):
    a,rid=uid(),uid()
    method={'grok':'xai_vault_api','codex':'openai_vault_api','claude':'anthropic_vault_api'}.get(p,p+'_vault_api')
    r=(a,rid,1,p,method)
    worker='nxv-'+p
    c.execute("""INSERT INTO k9_account(account_id,provider,access_method,worker,secret_ref,label,state,
     generation,kv_version,key_saved_at,verified_at,created_at,state_changed_at)
     VALUES(%s,%s,%s,%s,%s,'QA',%s,1,1,UTC_TIMESTAMP(3),IF(%s='ready',UTC_TIMESTAMP(3),NULL),UTC_TIMESTAMP(3),UTC_TIMESTAMP(3))""",
     (a,p,method,worker,':'.join(('bao',CLUSTER,worker,p,method,a)),state,state))
    consent(c,r,phase,actor)
    return r

def bind(c,r,cluster=CLUSTER,cid=None):
    a,rid,g,p,m=r
    return one(c,'CALL k9_api_slot_bind(%s,%s,%s,%s,%s,%s,%s)',(a,g,p,m,cluster,cid or uid(),rid))

def release(c,r,cid):
    return one(c,'CALL k9_api_slot_release(%s,%s,%s)',(r[0],r[2],cid))

def remove(c,r,cid):
    c.execute("UPDATE k9_connection SET state='removed',ended_at=UTC_TIMESTAMP(3) WHERE account_id=%s AND state='active'",(r[0],))
    c.execute("UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3) WHERE account_id=%s",(r[0],))
    return release(c,r,cid)

def verify(c,r):
    c.execute("UPDATE k9_account SET state='ready',verified_at=UTC_TIMESTAMP(3) WHERE account_id=%s",(r[0],))

def card(r):
    with tx('qaowner') as c:
        value=one(c,'SELECT * FROM owner_k9_api_slots WHERE account_id=%s',(r[0],))
    if not value:
        debug_times(r[0])
    return value

def debug_times(account_id):
    with tx() as c:
        record=one(c,"""SELECT TIMESTAMPDIFF(MICROSECOND,MAX(GREATEST(a.valid_from,ap.valid_from,st.valid_from,
                         sub.valid_from,p.valid_from,d.valid_from)),CURRENT_TIMESTAMP(3)) AS age_us
          FROM k9_api_slot slot JOIN agent a ON a.id=slot.agent_id JOIN seat st ON st.id=slot.seat_id
           JOIN app_client ap ON ap.id=slot.app_id JOIN device d ON d.id=ap.device_id
           JOIN subscription sub ON sub.id=slot.subscription_id JOIN provider p ON p.id=st.provider_id
          WHERE slot.account_id=%s""",(account_id,))
        if record['age_us'] is not None and record['age_us']<0:
            print('DIAG negative elapsed since valid_from',record['age_us'])

def scope(row):
    with tx('qak9') as c:
        return one(c,'SELECT is_active,is_current FROM k9_work_scope WHERE connection_id=%s',(row['connection_id'],))

def admitted(row,want=True):
    with tx('qak9') as c:
        try:
            result=broker.admit(c,row['connection_id'],row['connection_generation'])
            assert want and result['account_id']==row['account_id']
        except wire.Refused:
            if want:
                print('DIAG unexpected refusal',row['provider_key'],scope(row))
                debug_times(row['account_id'])
                raise

ROLES={'qak9':'nexus_k9','qaowner':'nexus_owner_console'}
with tx() as c:
    assert one(c,'SELECT @@skip_networking AS offline')['offline']==1
    for name,role in ROLES.items():
        c.execute('CREATE USER %s@localhost',(name,))
        c.execute('GRANT '+role+' TO %s@localhost',(name,))
        c.execute('SET DEFAULT ROLE '+role+' FOR %s@localhost',(name,))
    inst=one(c,'SELECT instance_uuid FROM instance_identity')['instance_uuid']
    assert inst==one(c,'SELECT instance_id FROM risk_owner_install')['instance_id']
    print('PASS local installation')
broker=Broker(Database(str(db_path),'qak9'),NoVault())
with tx('qak9') as c:
    a=account(c,phase='pending')
    first=bind(c,a)
    assert first['bound']==1
    finish(c,a)
    assert first==bind(c,a)
    print('PASS new and repeat')
new_card=card(a)
assert new_card['is_active']==0
admitted(new_card,False)
with tx('qak9') as c: verify(c,a)
admitted(card(a))
print('PASS broker admission')

def baseline():
    with tx() as c:
        rows=[]
        for table in ('owner_manager_identity','readiness_personal_slot','owner_console_thread_members',
                      'task_agent_binding','project_member','task_agent_scope'):
            c.execute('SELECT * FROM '+table)
            rows.append(sorted(repr(x) for x in c.fetchall()))
        return rows

def selected(cid):
    with tx() as c:
        return one(c,"""SELECT x.connection_id,c.generation,a.id,a.agent_kind,ap.id AS app_id,
                   st.id AS seat_id,sub.billing_kind,a.status,ap.auth_state FROM readiness_connection c
                   JOIN agent a ON a.id=c.agent_id JOIN seat st ON st.id=c.seat_id
                   JOIN subscription sub ON sub.id=st.subscription_id JOIN app_client ap ON ap.id=c.app_id
                   LEFT JOIN readiness_selected x ON x.agent_id=c.agent_id AND x.connection_id=c.connection_id
                   WHERE c.connection_id=%s""",(cid,))

before=baseline()
with tx('qaowner') as c:
    grok=uid()
    assert one(c,"CALL readiness_personal_transition('grok','subscription','grok_device',%s)",(grok,))['bound']==1
grok_before=selected(grok)
assert grok_before['billing_kind']=='subscription'
with tx('qak9') as c:
    b=account(c)
    b_row=bind(c,b)
    verify(c,b)
saved_b=card(b)
state_a=selected(first['connection_id'])
state_b=selected(b_row['connection_id'])
assert state_a['agent_kind']==state_b['agent_kind']=='worker'
assert state_a['billing_kind']==state_b['billing_kind']=='usage'
assert all(state_a[f]!=state_b[f] for f in ('id','app_id','seat_id','generation','connection_id'))
print('PASS two distinct K9 workers and personal Grok')
denied('k9_slot_account_changed',lambda c:bind(c,a,cluster=uid()))
denied('k9_slot_account_changed',lambda c:bind(c,(a[0],a[1],a[2]+1,*a[3:])))
denied('k9_slot_account_changed',lambda c:bind(c,(*a[:3],'groq','groq_vault_api')))
denied('k9_slot_consent_required',lambda c:bind(c,(a[0],b[1],*a[2:])))
denied('k9_slot_consent_required',lambda c:bind(c,account(c,actor='unix:1000:other')))
for provider in ('claude','codex'):
    denied('k9_slot_account_changed',lambda c:bind(c,account(c,provider)))
for state in ('key_saved','ready','failed'):
    with tx('qak9') as c:
        saved=account(c,'gemini',state=state)
    assert card(saved) is None
    with tx('qak9') as c: assert bind(c,saved)['bound']==1
    assert card(saved)['state']=='key_saved' and card(saved)['is_active']==0
    admitted(card(saved),False)
print('PASS wrong cluster, generation, method, consent, holder, forbidden providers, saved key reattachment')

before_rotation=card(a)
old_attempt=(a[0],uid(),2,*a[3:])
rotated=(a[0],uid(),2,*a[3:])
with tx('qak9') as c:
    consent(c,old_attempt,'pending')
    consent(c,rotated,'pending')
    c.execute("UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3) WHERE account_id=%s",(a[0],))
    c.execute("UPDATE k9_account SET state='key_saved',generation=2,kv_version=2,verified_at=NULL WHERE account_id=%s",(a[0],))
    changed=bind(c,rotated)
    assert changed['agent_id']==first['agent_id'] and changed['connection_id']!=first['connection_id']
    assert changed['connection_generation']>first['connection_generation']
    finish(c,rotated)
denied('k9_slot_consent_required',lambda c:bind(c,old_attempt))
denied('k9_slot_account_changed',lambda c:bind(c,a))
def duplicate_done(c):
    finish(c,old_attempt)
    bind(c,rotated)
denied('k9_slot_consent_required',duplicate_done)
with tx('qak9') as c:
    assert bind(c,rotated)==changed
    verify(c,rotated)
admitted(card(rotated))
admitted(before_rotation,False)
admitted(dict(card(rotated),connection_generation=first['connection_generation']),False)
assert card(b)==saved_b and selected(grok)==grok_before
print('PASS rotation pins only the exact pending request; two done, stale generation and stale CID refused')

denied('k9_slot_release_conflict',lambda c: remove(c,rotated,b_row['connection_id']))
with tx('qak9') as c:
    assert remove(c,rotated,changed['connection_id'])['released']==1
    assert release(c,rotated,changed['connection_id'])['released']==1
assert card(rotated) is None and selected(changed['connection_id'])['status']=='retired'
admitted(dict(changed,account_id=a[0]),False)
assert card(b)==saved_b and selected(b_row['connection_id'])==state_b
admitted(card(b))
print('PASS remove A idempotently; B and old identity survive')

for provider in ('qwen','meta','mistral','kimi','groq','cerebras'):
    with tx('qak9') as c:
        extra=account(c,provider)
        assert bind(c,extra)['bound']==1
        verify(c,extra)
    admitted(card(extra))
assert baseline()==before
print('PASS 8 non-xAI API methods without altering managers or project rights')

sys.path.insert(0,str(Path.cwd()/'tools'))
import test_xai_lifecycle_db as fixture
fixture.socket=str(db_path)
xai=[]
for _ in range(2):
    with tx('qak9') as c:
        r=account(c,'grok')
        assert bind(c,r)==dict(bound=0,agent_id=None,connection_id=None,connection_generation=None)
    assert card(r) is None
    target=fixture.publish_target(r[0],broker)
    with tx('qak9') as c:
        row=bind(c,r)
        assert row['connection_id']==target and row==bind(c,r)
        verify(c,r)
    xai.append((r,card(r)))
    admitted(card(r))
assert xai[0][1]['agent_id']!=xai[1][1]['agent_id'] and selected(grok)==grok_before
with tx('qak9') as c:
    assert remove(c,xai[0][0],xai[0][1]['connection_id'])['released']==1
admitted(xai[0][1],False)
assert card(xai[0][0]) is None and card(xai[1][0])==xai[1][1]
admitted(xai[1][1])
assert selected(grok)==grok_before and baseline()==before
print('PASS xAI 0077 with real approval projection, two targets, revoke A, preserve B and Grok subscription')

def decision(accepted):
    with tx() as c:
        c.execute("""INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
          SELECT instance_id,owner_id,digest,%s FROM risk_owner_decision ORDER BY seq DESC LIMIT 1""",(accepted,))
        assert c.rowcount==1

def stale_risk(c):
    one(c,"SELECT state FROM k9_account WHERE account_id=%s",(b[0],))
    decision(0)
    bind(c,b)

denied('k9_slot_consent_required',stale_risk)
for r,active in [(b,saved_b),xai[1]]:
    assert card(r) is None and scope(active)['is_active']==0
    admitted(active,False)
    denied('k9_slot_consent_required',lambda c:bind(c,r))
assert selected(grok)==grok_before
decision(1)
for r,active in [(b,saved_b),xai[1]]:
    assert card(r)==active and scope(active)['is_active']==1
    admitted(active)
print('PASS withdrawal hides xAI 0077 and dedicated K9, deactivates both in work scope, Grok subscription untouched')

def wrong_selection(c):
    new=uid()
    c.execute("""INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy)
      SELECT %s,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy
      FROM readiness_connection WHERE connection_id=%s""",(new,b_row['connection_id']))
    c.execute('UPDATE readiness_selected SET connection_id=%s WHERE agent_id=%s',(new,b_row['agent_id']))
    assert c.rowcount==1
    remove(c,b,b_row['connection_id'])

def wrong_seat(c):
    c.execute('UPDATE agent SET seat_id=NULL WHERE id=%s',(b_row['agent_id'],))
    assert c.rowcount==1
    remove(c,b,b_row['connection_id'])

for case in (wrong_selection,wrong_seat):
    denied('k9_slot_release_conflict',case,'root')
    assert card(b)==saved_b and selected(b_row['connection_id'])==state_b
print('PASS release refused after a change of seat or selection')

with tx('qak9') as c: race=account(c,'groq')
barrier=Barrier(2,timeout=10)
def racing_bind(_):
    with tx('qak9') as c:
        one(c,'SELECT state FROM k9_account WHERE account_id=%s',(race[0],))
        barrier.wait()
        return bind(c,race)
with ThreadPoolExecutor(2) as pool:
    first_race,second_race=list(pool.map(racing_bind,range(2)))
assert first_race==second_race
print('PASS two concurrent requests with preexisting snapshots return one CID')

for role,statement,err in [('qak9','DELETE FROM k9_api_slot WHERE FALSE',1142),
                            ('qaowner','DELETE FROM k9_api_slot WHERE FALSE',1142),
                            ('qaowner','CALL k9_api_slot_bind(NULL,NULL,NULL,NULL,NULL,NULL,NULL)',1370),
                            ('qaowner','CALL k9_api_slot_release(NULL,NULL,NULL)',1370)]:
    try:
        with tx(role) as c:
            c.execute(statement)
    except pymysql.MySQLError as denied_err:
        assert denied_err.args[0]==err,denied_err.args[0]
    else:
        raise AssertionError('role-grant')
print('PASS no direct slot mutation by the broker or console, no bind or release by the console')
