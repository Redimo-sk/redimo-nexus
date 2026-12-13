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

# 2001357 / 0095 v2: the old broker supplies request and consent formatting only.
# Perform the exact proposed transaction order on this isolated database without a vault.
IDENTITY_SENTENCE = ('identity-1','sk',hashlib.sha256(b'isolated identity confirmation').hexdigest())
def approve(c,r,approval=None,actor=ACTOR,sentence=IDENTITY_SENTENCE):
    return one(c,'CALL k9_xai_slot_approve(%s,%s,%s,%s,%s,%s,%s,%s)',
               (r[0],r[2],r[1],approval or r[1],actor,*sentence))

def issue(c,r,approval=None,cid=None):
    return one(c,'CALL k9_xai_slot_issue(%s,%s,%s,%s,%s)',(r[0],r[2],r[1],approval or r[1],cid or uid()))

def start_store(c,actor=ACTOR):
    r=(uid(),uid(),1,'grok','xai_vault_api')
    c.execute("""INSERT INTO k9_account(account_id,provider,access_method,worker,secret_ref,label,state,
        generation,kv_version,key_saved_at,verified_at,created_at,state_changed_at)
        VALUES(%s,'grok','xai_vault_api','nxv-grok',%s,'QA','storing',1,0,NULL,NULL,UTC_TIMESTAMP(3),UTC_TIMESTAMP(3))""",
        (r[0],':'.join(('bao',CLUSTER,'nxv-grok','grok','xai_vault_api',r[0]))))
    consent(c,r,'pending',actor)
    return r

def next_request(c,r,confirmed=False):
    nr=(r[0],uid(),r[2]+1,*r[3:])
    consent(c,nr,'pending')
    if confirmed: assert approve(c,nr)=={'approved':1}
    return nr

def saved(c,r):
    if r[2]>1:
        c.execute("""UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3)
         WHERE account_id=%s AND state='active'""",(r[0],))
    c.execute("""UPDATE k9_account SET state='key_saved',generation=%s,kv_version=%s,
      key_saved_at=UTC_TIMESTAMP(3),verified_at=NULL,reason=NULL,access_granted_at=NULL
      WHERE account_id=%s AND generation=%s""",(r[2],r[2],r[0],max(1,r[2]-1)))
    assert c.rowcount==1

def publish(c,r,approval=None):
    proposed=uid()
    created=issue(c,r,approval,proposed)
    assert created==dict(issued=1,connection_id=proposed) and issue(c,r,approval)==created
    row=bind(c,r,cid=proposed)
    assert row['bound']==1 and row['connection_id']==proposed and bind(c,r)==row
    c.execute('UPDATE k9_account SET access_granted_at=UTC_TIMESTAMP(3) WHERE account_id=%s',(r[0],))
    if approval:
        Broker.finish(c,approval,dict(state='key_saved',account_id=r[0],generation=r[2],bound=True))
    else: finish(c,r)
    assert issue(c,r,approval)==created
    return row

def count_for(c,table,r):
    return one(c,'SELECT COUNT(*) AS n FROM '+table+' WHERE account_id=%s',(r[0],))['n']

def local_state(r):
    with tx() as c:
        return one(c,"""SELECT h.id AS identity_id,h.state AS identity_state,h.is_active AS active,h.valid_to,
                 (h.approved_by=ap.actor AND h.approved_at=ap.approved_at AND h.secret_ref=k.secret_ref) AS proof,
                 a.status AS agent_status,a.is_active AS agent_active,s.status AS seat_status,
                 p.is_active AS app_active,sub.is_active AS subscription_active,s.id AS seat_id,
                 sub.id AS subscription_id,p.id AS app_id,a.id AS agent_id,p.auth_state,p.signed_in_seat_id,
                 h.gateway,h.trust_level_code,h.auth_method,a.agent_kind,sub.billing_kind,rc.quota_policy
          FROM k9_xai_issued z JOIN k9_identity_approval ap ON ap.approval_request_id=z.approval_request_id
          JOIN k9_account k ON k.account_id=z.account_id JOIN identity h ON h.id=z.identity_id
          JOIN agent a ON a.id=z.agent_id JOIN seat s ON s.id=z.seat_id
          JOIN subscription sub ON sub.id=z.subscription_id JOIN app_client p ON p.id=z.app_id
          JOIN readiness_connection rc ON rc.connection_id=z.connection_id
          WHERE z.account_id=%s AND z.account_generation=%s""", (r[0],r[2]))

def is_retired(r):
    state=local_state(r)
    assert state['identity_state']=='retired' and state['active']==0 and state['valid_to'] is not None
    assert state['agent_status']==state['seat_status']=='retired'
    assert not any(state[x] for x in ('agent_active','app_active','subscription_active','signed_in_seat_id'))

with tx('qak9') as c:
    no=start_store(c)
with tx('qak9') as c:
    saved(c,no)
    assert issue(c,no)==dict(issued=0,connection_id=None) and bind(c,no)['bound']==0
    finish(c,no)
with tx() as c:
    for table in ('k9_identity_approval','k9_xai_issued','xai_k9_account_binding','k9_connection'):
        assert count_for(c,table,no)==0
assert card(no) is None
print('PASS no identity approval means no issue, no implicit bind')

for args in (('unix:1000:other',IDENTITY_SENTENCE),(ACTOR,('identity-1','sk','f'*64+'1')),
             (ACTOR,('identity-1','en_US','a'*64)),(ACTOR,('bad version','sk','a'*64))):
    denied('k9_slot_consent_required' if args[0]!=ACTOR else 'k9_slot_invalid_request',
           lambda c:approve(c,start_store(c),actor=args[0],sentence=args[1]))
denied('k9_slot_consent_required',lambda c:approve(c,start_store(c,actor='unix:1000:other')))
denied('k9_slot_account_changed',lambda c:approve(c,account(c,phase='pending')))
denied('k9_slot_account_changed',lambda c:approve(c,no))
def conflicting_approval(c):
    r=start_store(c)
    assert approve(c,r)==dict(approved=1)
    approve(c,r,sentence=('identity-1','sk','1'*64))
denied('k9_slot_consent_required',conflicting_approval)
print('PASS wrong actor, consent actor, text metadata, method, late and conflicting approval refused')

def confirmed_store():
    with tx('qak9') as c:
        r=start_store(c)
        assert approve(c,r)==approve(c,r)==dict(approved=1)
    with tx() as c:
        assert count_for(c,'k9_identity_approval',r)==1
        assert count_for(c,'k9_xai_issued',r)==count_for(c,'xai_k9_account_binding',r)==0
    denied('k9_slot_account_changed',lambda c:issue(c,r))
    with tx('qak9') as c:
        saved(c,r)
        row=publish(c,r)
    state=local_state(r)
    assert state['proof']==state['active']==1 and state['identity_state']=='active'
    assert state['auth_method']=='vault_helper' and state['gateway']=='none' and state['trust_level_code']=='D4'
    assert state['agent_kind']=='worker' and state['billing_kind']=='usage' and state['signed_in_seat_id'] is None
    assert state['quota_policy']=='official_api_unpublished'
    assert card(r)['is_active']==0
    admitted(card(r),False)
    with tx('qak9') as c: verify(c,r)
    admitted(card(r))
    return r,row
xa,xa1=confirmed_store()
xb,xb1=confirmed_store()
a1_state,b1_state=local_state(xa),local_state(xb)
xb_saved=card(xb)
assets=('identity_id','agent_id','app_id','seat_id','subscription_id')
assert all(a1_state[k]!=b1_state[k] for k in assets)
assert baseline()==before and selected(grok)==grok_before
with tx('qak9') as c:
    assert issue(c,xa,xb[1])==dict(issued=0,connection_id=None)
    assert issue(c,(xa[0],xb[1],*xa[2:]),xa[1])==dict(issued=0,connection_id=None)
print('PASS two explicit xAI stores, tx1 has no target, tx2 proof, account separation and Grok subscription')

def skip(r):
    with tx('qak9') as c: nr=next_request(c,r)
    with tx('qak9') as c:
        saved(c,nr)
        if r[3]=='grok':
            assert issue(c,nr)==dict(issued=0,connection_id=None)
            assert bind(c,nr)['bound']==0
        finish(c,nr)
    assert card(nr) is None
    return nr
xa2=skip(xa)
admitted(dict(xa1,account_id=xa[0]),False)
with tx('qak9') as c:
    abandoned=next_request(c,xa2,True)
    xa3=next_request(c,xa2,True)
def mismatched(c):
    saved(c,xa3)
    assert issue(c,xa3,abandoned[1])['issued']==0
    assert bind(c,xa3)['bound']==0
    assert issue(c,xa3)['issued']==1
    bind(c,xa3,cluster=uid())
denied('k9_slot_account_changed',mismatched)
with tx() as c:
    assert count_for(c,'k9_xai_issued',xa)==count_for(c,'xai_k9_account_binding',xa)==1
assert local_state(xa)==a1_state
with tx('qak9') as c:
    saved(c,xa3)
    xa3_row=publish(c,xa3)
    verify(c,xa3)
assert xa3_row['connection_generation']>xa1['connection_generation'] and xa3_row['connection_id']!=xa1['connection_id']
assert all(local_state(xa3)[k]==a1_state[k] for k in assets)
assert local_state(xa3)['proof']==1 and local_state(xa3)['signed_in_seat_id'] is None
denied('k9_slot_consent_required',lambda c:issue(c,abandoned))
admitted(card(xa3))
with tx('qak9') as c: assert remove(c,xa3,xa3_row['connection_id'])['released']==1
with tx('qak9') as c: assert release(c,xa3,xa3_row['connection_id'])['released']==1
is_retired(xa3)
denied('k9_slot_release_conflict',lambda c:release(c,xa3,None))
admitted(dict(xa3_row,account_id=xa[0]),False)
assert card(xb)==xb_saved and local_state(xb)==b1_state and baseline()==before and selected(grok)==grok_before
admitted(xb_saved)
with tx() as c:
    assert count_for(c,'k9_xai_issued',xa)==count_for(c,'xai_k9_account_binding',xa)==2
print('PASS Z6 xAI gap 1 to 3, rollback after issue, exact approval, retire A including identity, preserve B')

with tx('qak9') as c:
    nr1=account(c,'groq')
    nr1_row=bind(c,nr1)
nr2=skip(nr1)
with tx('qak9') as c: nr3=next_request(c,nr2)
with tx('qak9') as c:
    saved(c,nr3)
    nr3_row=bind(c,nr3)
    finish(c,nr3)
assert nr1_row['agent_id']==nr3_row['agent_id'] and nr1_row['connection_generation']<nr3_row['connection_generation']
nr4=skip(nr3)
with tx('qak9') as c: assert remove(c,nr4,None)['released']==1
assert selected(nr3_row['connection_id'])['status']=='retired'
print('PASS Z6 non-xAI gap 1 to 3, deferred 4 release with NULL')

def set_removed(c,r):
    c.execute("UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3) WHERE account_id=%s",(r[0],))

def invalid_active_release(c):
    set_removed(c,xb)
    release(c,xb,None)
denied('k9_slot_release_conflict',invalid_active_release)
denied('k9_slot_release_conflict',lambda c:remove(c,xb,xa3_row['connection_id']))
denied('k9_slot_release_conflict',lambda c:remove(c,no,uid()))
denied('k9_slot_release_conflict',lambda c:release(c,no,None))
def wrong_unbound_cid(c):
    r=start_store(c)
    approve(c,r)
    saved(c,r)
    assert issue(c,r)['issued']==1
    remove(c,r,uid())
denied('k9_slot_release_conflict',wrong_unbound_cid)
with tx('qak9') as c:
    deferred=start_store(c)
    approve(c,deferred)
with tx('qak9') as c:
    saved(c,deferred)
    finish(c,deferred)
    for never in (no,deferred,account(c,'deepseek')):
        assert remove(c,never,None)=={'released':1}
        assert release(c,never,None)=={'released':1}
with tx() as c:
    for never in (no,deferred):
        for table in ('k9_api_slot','k9_xai_issued','xai_k9_account_binding','k9_connection'):
            assert count_for(c,table,never)==0
    assert count_for(c,'k9_identity_approval',deferred)==1
print('PASS removal of never-bound saved keys, orphan issue rejected, approval history remains')
assert local_state(xb)==b1_state and card(xb)==xb_saved

xd,xd_row=confirmed_store()
xd2=skip(xd)
xd3=skip(xd2)
def selection_swapped(c):
    new=uid()
    c.execute("""INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy)
        SELECT %s,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy
        FROM readiness_connection WHERE connection_id=%s""",(new,xd_row['connection_id']))
    c.execute('UPDATE readiness_selected SET connection_id=%s WHERE agent_id=%s',(new,xd_row['agent_id']))
    assert c.rowcount==1
def displaced_release(c):
    selection_swapped(c)
    remove(c,xd3,None)
def displaced_issue(c):
    selection_swapped(c)
    r=next_request(c,xd3,True)
    saved(c,r)
    issue(c,r)
def foreign_source(c):
    c.execute("UPDATE agent SET source='other' WHERE id=%s",(xd_row['agent_id'],))
    assert c.rowcount==1
    remove(c,xd3,None)
denied('k9_slot_release_conflict',displaced_release,'root')
denied('k9_slot_selection_changed',displaced_issue,'root')
denied('k9_slot_release_conflict',foreign_source,'root')
denied('k9_slot_release_conflict',lambda c:remove(c,xd2,None))
denied('k9_slot_release_conflict',lambda c:remove(c,xd3,xd_row['connection_id']))
denied('k9_slot_release_conflict',lambda c:release(c,xd3,None))
with tx('qak9') as c: assert remove(c,xd3,None)['released']==1
is_retired(xd)
assert selected(xd_row['connection_id'])['connection_id'] is None
with tx('qak9') as c: assert release(c,xd3,None)['released']==1
is_retired(xd)
admitted(xb_saved)
assert local_state(xb)==b1_state and card(xb)==xb_saved and selected(grok)==grok_before
print('PASS delayed xAI release after gaps, reject changed selection/source, active binding, wrong account/CID/generation')

with tx('qak9') as c:
    external=account(c,'grok')
external_cid=fixture.publish_target(external[0],broker)
with tx('qak9') as c:
    assert bind(c,external)['connection_id']==external_cid
external2=skip(external)
denied('k9_slot_release_conflict',lambda c:remove(c,external2,None))
def external_rotation(c):
    r=next_request(c,external2,True)
    saved(c,r)
    issue(c,r)
denied('k9_slot_existing_binding',external_rotation)
assert selected(external_cid)['connection_id']==external_cid and selected(external_cid)['status']=='active'
print('PASS external issuer asset cannot be recycled or retired through deferred release')

def changed_origin(c):
    c.execute("UPDATE agent SET source='qa_external' WHERE id=%s",(xb_saved['agent_id'],))
    assert c.rowcount==1
    assert one(c,'SELECT 1 FROM owner_k9_api_slots WHERE account_id=%s',(xb[0],)) is None
    assert one(c,'SELECT is_active FROM k9_work_scope WHERE connection_id=%s',(xb_saved['connection_id'],))['is_active']==0
    bind(c,xb)
denied('k9_slot_existing_binding',changed_origin,'root')
assert card(xb)==xb_saved and selected(grok)==grok_before
def without_first(c):
    q=start_store(c)
    approve(c,q)
    saved(c,q)
    c.execute("UPDATE owner_thread SET thread_key='qa-other' WHERE thread_key='first'")
    assert c.rowcount==1
    issue(c,q)
denied('k9_slot_consent_required',without_first,'root')
def grok_absent(c):
    q=start_store(c)
    approve(c,q)
    saved(c,q)
    c.execute("UPDATE provider SET is_active=0 WHERE provider_key='grok'")
    assert c.rowcount==1
    issue(c,q)
denied('k9_slot_unavailable',grok_absent,'root')

with tx('qak9') as c:
    withdraw=start_store(c)
    approve(c,withdraw)
def late_withdraw(c):
    one(c,"SELECT state FROM k9_account WHERE account_id=%s",(withdraw[0],))
    decision(0)
    saved(c,withdraw)
    issue(c,withdraw)
denied('k9_slot_consent_required',late_withdraw)
assert card(xb) is None and scope(xb_saved)['is_active']==0
admitted(xb_saved,False)
decision(1)
assert card(xb)==xb_saved and selected(grok)==grok_before
print('PASS foreign origin, first thread missing, revoked owner after tx1 despite old snapshot, 0077 work gate closed')

def denied_sql(role,stmt,error):
    try:
        with tx(role) as c:
            c.execute(stmt)
    except pymysql.MySQLError as err:
        assert err.args[0]==error,err.args[0]
    else:
        raise AssertionError('role-grant')
for role in ('qak9','qaowner'):
    for table in ('k9_identity_approval','k9_xai_issued','xai_k9_account_binding','identity'):
        denied_sql(role,'DELETE FROM '+table+' WHERE FALSE',1142)
        denied_sql(role,'INSERT INTO '+table+' SELECT * FROM '+table+' WHERE FALSE',1142)
    for table in ('k9_identity_approval','k9_xai_issued','k9_xai_owned'):
        denied_sql(role,'SELECT 1 FROM '+table+' WHERE FALSE',1142)
    denied_sql(role,'CALL k9_xai_slot_check(NULL,NULL,NULL,NULL,@a,@b,@c,@d)',1370)
denied_sql('qaowner','CALL k9_xai_slot_approve(NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL)',1370)
denied_sql('qaowner','CALL k9_xai_slot_issue(NULL,NULL,NULL,NULL,NULL)',1370)
print('PASS private approval, private issue, no direct DML or new console execution privileges')

with tx('qak9') as c:
    race_x=start_store(c)
    approve(c,race_x)
barrier_x=Barrier(2,timeout=10)
def race_commit(n):
    with tx('qak9') as c:
        one(c,'SELECT state FROM k9_account WHERE account_id=%s',(race_x[0],))
        barrier_x.wait()
        locked=one(c,'SELECT state FROM k9_account WHERE account_id=%s FOR UPDATE',(race_x[0],))
        if locked['state']=='storing':
            saved(c,race_x)
            return publish(c,race_x)
        original=issue(c,race_x)
        assert original['issued']==1
        return bind(c,race_x,cid=original['connection_id'])
with ThreadPoolExecutor(2) as pool:
    race1,race2=pool.map(race_commit,range(2))
assert race1==race2
with tx() as c:
    for table in ('k9_identity_approval','k9_xai_issued','xai_k9_account_binding','k9_connection'):
        assert count_for(c,table,race_x)==1
print('PASS concurrent xAI tx2 with stale snapshots returns one worker, one identity and one CID')

# Only this temporary QA database models the action extension planned in 0096.
with tx() as c:
    c.execute("ALTER TABLE k9_request MODIFY action ENUM('store','rotate','verify','remove','connect') NOT NULL")
print('FIXTURE connect enum only, not a 0096 implementation')
def begin_connect(c,r,action='connect'):
    rid=uid()
    Broker.begin(c,rid,action,hashlib.sha256(rid.encode()).hexdigest(),r[0])
    return rid
def invalid_connect(c,case):
    r=account(c,'grok',phase='pending' if case=='pending' else 'done')
    if case=='duplicate':
        consent(c,(r[0],uid(),*r[2:]))
    if case=='bad_done':
        Broker.finish(c,r[1],dict(state='key_saved',generation=r[2]+1,account_id=r[0]))
    if case=='wrong_holder':
        r=account(c,'grok',actor='unix:1000:other')
    rid=begin_connect(c,r,'verify' if case=='verify' else 'connect')
    approve(c,r,rid)
for case in ('pending','duplicate','bad_done','wrong_holder','verify'):
    denied('k9_slot_consent_required',lambda c:invalid_connect(c,case))
for state in ('key_saved','ready','failed'):
    with tx('qak9') as c:
        cr=account(c,'grok',state=state)
    assert card(cr) is None
    with tx('qak9') as c:
        rid=begin_connect(c,cr)
        assert issue(c,cr,rid)['issued']==0 and bind(c,cr)['bound']==0
        assert approve(c,cr,rid)==dict(approved=1)
        assert issue(c,cr,cr[1])['issued']==0
        publish(c,cr,rid)
    assert card(cr)['is_active']==0 and card(cr)['state']=='key_saved'
    admitted(card(cr),False)
    with tx('qak9') as c:
        assert issue(c,cr,rid)['issued']==1
    denied('k9_slot_existing_binding',lambda c:approve(c,cr,begin_connect(c,cr)))
assert baseline()==before and selected(grok)==grok_before and local_state(xb)==b1_state and card(xb)==xb_saved
admitted(xb_saved)
print('PASS explicit connect of saved, ready, failed states without inherited readiness; malformed or competing consent denied')
print('PASS exact manager roster, personal Grok, xAI B and project permissions unchanged after all scenarios')

for choice in ('grok','deepseek'):
    if choice=='grok':
        shared,shared_row=confirmed_store()
    else:
        with tx('qak9') as c:
            shared=account(c,choice)
            shared_row=bind(c,shared)
    sid=selected(shared_row['connection_id'])['seat_id']
    with tx('qak9') as c:
        assert one(c,'SELECT agent_id FROM k9_work_scope WHERE connection_id=%s',(shared_row['connection_id'],))['agent_id']==shared_row['agent_id']
        # Establish a snapshot before someone else starts using the subscription.
        with tx() as other:
            other.execute("""INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,source,owner_person_id,created_by)
                SELECT UUID(),subscription_id,provider_id,product,'active','qa_other',owner_person_id,'qa_other'
                FROM seat WHERE id=%s""",(sid,))
            assert other.rowcount==1
            sibling=other.lastrowid
        assert remove(c,shared,shared_row['connection_id'])['released']==1
    with tx() as c:
        assert one(c,"""SELECT s.status AS st,s.is_active AS active,sub.is_active AS billing FROM seat s
                      JOIN subscription sub ON sub.id=s.subscription_id WHERE s.id=%s""",(sibling,))==dict(st='active',active=1,billing=1)
        assert one(c,"SELECT status FROM seat WHERE id=%s",(sid,))['status']=='retired'
assert card(xb)==xb_saved and selected(grok)==grok_before and baseline()==before
print('PASS work scope exposes the exact agent, shared xAI and non-xAI subscriptions survive a late sibling seat')

# 2001446: A denied attempt never established the target generation. A fresh request
# must work even when its predecessor has a durable refusal for that same number.
def refusal_then_retry(provider, error):
    if provider == 'grok':
        prior, old = confirmed_store()
    else:
        with tx('qak9') as c:
            prior = account(c, provider)
            old = bind(c, prior)
    with tx('qak9') as c:
        rejected = next_request(c, prior, confirmed=provider == 'grok')
    with tx('qak9') as c:
        answer = dict(error=error)
        if error == 'stale_model':
            answer['record'] = dict(account_id=prior[0], account_generation=prior[2])
        Broker.finish(c, rejected[1], answer)
    # R2-4. Advance only inside the rollback, otherwise account_changed
    # (or the later successful request) masks the rejected consent.
    def reuse(c):
        saved(c, rejected)
        bind(c, rejected)
    denied('k9_slot_consent_required', reuse)
    with tx('qak9') as c:
        fresh = next_request(c, prior, confirmed=provider == 'grok')
        assert rejected[1] != fresh[1] and rejected[2] == fresh[2] == 2
    with tx('qak9') as c:
        saved(c, fresh)
        if provider == 'grok':
            new = publish(c, fresh)
        else:
            new = bind(c, fresh)
            finish(c, fresh)
        assert new['bound'] == 1 and new['agent_id'] == old['agent_id']
        assert new['connection_id'] != old['connection_id']
        assert new['connection_generation'] > old['connection_generation']
    denied('k9_slot_consent_required', lambda c: bind(c, rejected))
    with tx('qak9') as c:
        assert bind(c, fresh) == new
        assert json.loads(one(c, 'SELECT response FROM k9_request WHERE request_id=%s',
                              (rejected[1],))['response']) == answer

def ambiguous_completion(provider):
    # R2-2. The same transaction must accept a well-formed refusal.
    grok_path = provider == 'grok'
    if grok_path:
        previous, _ = confirmed_store()
    else:
        with tx('qak9') as c:
            previous = account(c, provider)
            bind(c, previous)

    def retry(c, wrong):
        earlier = next_request(c, previous, confirmed=grok_path)
        Broker.finish(c, earlier[1], wrong)
        later = next_request(c, previous, confirmed=grok_path)
        saved(c, later)
        if grok_path:
            assert issue(c, later)['issued'] == 1
        else:
            assert bind(c, later)['bound'] == 1
        finish(c, later)

    for wrong in (dict(error='conflict', state='key_saved'),
                  dict(error='stale_model', record=dict(account_id=uid(), account_generation=1)),
                  dict(error='stale_model', record=dict(account_id=previous[0], account_generation=2)),
                  dict(error='unknown'), dict()):
        denied('k9_slot_consent_required', lambda c: retry(c, wrong))
    with tx('qak9') as c:
        retry(c, dict(error='conflict'))

assert card(xb) == xb_saved and selected(grok) == grok_before and baseline() == before

# R7 N2: once this account used the local issuer it cannot switch to an
# external 0077 target just because the next generation has a new CID.
def later_external():
    prior, old = confirmed_store()
    fresh = skip(prior)
    target = uid()
    # The unique identity reference remains in place. Simulate an external
    # reassignment in the later generation without changing the prior issuance.
    with tx() as c:
        c.execute("UPDATE agent SET source='qa_external' WHERE id=%s", (old['agent_id'],))
        assert c.rowcount == 1
        c.execute("""INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,
                      access_method,required_windows,quota_policy)
                     SELECT %s,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy
                     FROM readiness_connection WHERE connection_id=%s""", (target, old['connection_id']))
        c.execute('UPDATE readiness_selected SET connection_id=%s WHERE connection_id=%s',
                  (target, old['connection_id']))
        assert c.rowcount == 1
        c.execute("""INSERT INTO xai_k9_account_binding(account_id,account_generation,identity_id,connection_id,
                     connection_generation,consent_request_id)
                     SELECT z.account_id,%s,z.identity_id,rc.connection_id,rc.generation,%s
                     FROM k9_xai_issued z JOIN readiness_connection rc ON rc.connection_id=%s
                     WHERE z.account_id=%s AND z.account_generation=1""", (fresh[2], fresh[1], target, prior[0]))
        assert c.rowcount == 1
    with tx('qak9') as c:
        assert one(c, 'SELECT connection_id FROM xai_k9_account_target WHERE account_id=%s',
                   (fresh[0],)) == dict(connection_id=target)
        assert bind(c, fresh)['bound'] == 0
    assert selected(target)['connection_id'] == target
    assert local_state(prior)['active'] == 1

# R7 N3: committed issuance without any corresponding K9 connection,
# including one after an earlier, superseded binding and a later gap.
def unbound_issue(prior=None):
    with tx('qak9') as c:
        if prior is None:
            r = start_store(c)
            assert approve(c, r)['approved'] == 1
        else:
            r = next_request(c, prior, confirmed=True)
    with tx('qak9') as c:
        saved(c, r)
        target = issue(c, r)
        assert target['issued'] == 1
        finish(c, r)
    return r, target['connection_id']

def retire_unbound(prior=None):
    r, target = unbound_issue(prior)
    assert selected(target)['connection_id'] == target
    assert local_state(r)['active'] == 1
    end = skip(r) if prior else r
    denied('k9_slot_release_conflict', lambda c: remove(c, end, target))
    def displaced(c):
        c.execute('UPDATE agent SET source=%s WHERE id=(SELECT agent_id FROM readiness_connection WHERE connection_id=%s)',
                  ('other', target))
        assert c.rowcount == 1
        remove(c, end, None)
    denied('k9_slot_release_conflict', displaced, 'root')
    def switched(c):
        new = uid()
        c.execute("""INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,
                      access_method,required_windows,quota_policy)
                     SELECT %s,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy
                     FROM readiness_connection WHERE connection_id=%s""", (new, target))
        c.execute('UPDATE readiness_selected SET connection_id=%s WHERE connection_id=%s', (new, target))
        assert c.rowcount == 1
        remove(c, end, None)
    denied('k9_slot_release_conflict', switched, 'root')
    assert selected(target)['connection_id'] == target and local_state(r)['active'] == 1
    with tx('qak9') as c:
        assert remove(c, end, None) == dict(released=1)
    is_retired(r)
    with tx('qak9') as c:
        assert release(c, end, None) == dict(released=1)
    assert selected(target)['connection_id'] is None
    is_retired(r)

# R2-3. Change one fact at a time on an issued but not yet bound rotation.
def unbound_conflicts():
    prior, _ = confirmed_store()
    r, target = unbound_issue(prior)
    assert r[2] == 2
    original = local_state(r)
    with tx() as c:
        foreign = account(c)
    def flags(c):
        row = one(c, """SELECT z.account_generation > k.generation AS future,
            EXISTS(SELECT 1 FROM xai_k9_account_binding xb WHERE xb.account_id=k.account_id
                AND xb.account_generation>z.account_generation) AS newer_binding,
            EXISTS(SELECT 1 FROM k9_connection b WHERE b.account_id=k.account_id
                AND b.state<>'superseded') AS removed,
            EXISTS(SELECT 1 FROM k9_connection b WHERE b.connection_id=z.connection_id) AS occupied
            FROM k9_account k JOIN k9_xai_issued z ON z.account_id=k.account_id
            WHERE k.account_id=%s ORDER BY z.account_generation DESC LIMIT 1""", (r[0],))
        assert set(row) == {'future', 'newer_binding', 'removed', 'occupied'}
        assert set(row.values()) <= {0, 1}
        return {name for name, value in row.items() if value}

    def conflict(c, case):
        end = r
        if case == 'future':
            c.execute('UPDATE k9_account SET generation=1 WHERE account_id=%s AND generation=2', (r[0],))
            end = prior
        elif case == 'newer_binding':
            end = next_request(c, r)
            saved(c, end)
            finish(c, end)
            alternate = uid()
            c.execute("""INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,
                      access_method,required_windows,quota_policy)
                     SELECT %s,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy
                     FROM readiness_connection WHERE connection_id=%s""", (alternate, target))
            c.execute("""INSERT INTO xai_k9_account_binding(account_id,account_generation,identity_id,connection_id,
                        connection_generation,consent_request_id)
                        SELECT z.account_id,%s,z.identity_id,rc.connection_id,rc.generation,%s
                        FROM k9_xai_issued z JOIN readiness_connection rc ON rc.connection_id=%s
                        WHERE z.account_id=%s AND z.account_generation=2""", (end[2], end[1], alternate, r[0]))
        elif case == 'removed':
            c.execute("UPDATE k9_connection SET state='removed' WHERE account_id=%s AND state='superseded'",
                      (r[0],))
        else:
            assert case == 'occupied'
            c.execute("""INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at)
                         VALUES(%s,%s,1,'active',UTC_TIMESTAMP(3))""", (target, foreign[0]))
        assert c.rowcount == 1
        assert flags(c) == {case}
        remove(c, end, None)
    with tx() as c:
        assert flags(c) == set()
    for case in ('future', 'newer_binding', 'removed', 'occupied'):
        denied('k9_slot_release_conflict', lambda c: conflict(c, case), 'root')
        with tx() as c:
            assert flags(c) == set()
        assert selected(target)['connection_id'] == target and local_state(r) == original
    with tx('qak9') as c:
        assert remove(c, r, None) == dict(released=1)
    is_retired(r)

def unbound_shared():
    r, target = unbound_issue()
    sid = local_state(r)['seat_id']
    with tx('qak9') as c:
        assert count_for(c, 'k9_connection', r) == 0
        with tx() as other:
            other.execute("""INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,source,owner_person_id,created_by)
                SELECT UUID(),subscription_id,provider_id,product,'active','qa_other',owner_person_id,'qa_other'
                FROM seat WHERE id=%s""", (sid,))
            assert other.rowcount == 1
            sibling = other.lastrowid
        assert remove(c, r, None) == dict(released=1)
    with tx('qak9') as c:
        assert release(c, r, None) == dict(released=1)
    state = local_state(r)
    assert state['identity_state'] == 'retired' and state['valid_to'] is not None
    assert state['seat_status'] == state['agent_status'] == 'retired'
    assert not any(state[x] for x in ('active', 'agent_active', 'app_active', 'signed_in_seat_id'))
    assert selected(target)['connection_id'] is None
    with tx() as c:
        assert one(c, """SELECT s.status AS st,s.is_active AS active,sub.is_active AS billing FROM seat s
                      JOIN subscription sub ON sub.id=s.subscription_id WHERE s.id=%s AND sub.id=%s""",
                   (sibling, state['subscription_id'])) == dict(st='active', active=1, billing=1)

# R7 N8: verify the exact byte comparison in the installed procedure as
# well as the refusal of an existing reference. The unique index on identity
# can reject a collision independently of this guard.
def exact_ref():
    with tx('qak9') as c:
        r = start_store(c)
        assert approve(c, r)['approved'] == 1
    with tx('qak9') as c:
        saved(c, r)
    def occupied(c):
        c.execute("""INSERT INTO identity(identity_key,agent_id,gateway,trust_level_code,auth_method,secret_ref,state,
                     approved_by,approved_at,source,owner_person_id,created_by)
                     SELECT UUID(),z.agent_id,'none','D4','vault_helper',k.secret_ref,'disabled',
                     'qa',CURRENT_TIMESTAMP(3),'qa',ap.owner_id,'qa' FROM k9_account k CROSS JOIN k9_xai_issued z
                     JOIN k9_identity_approval ap ON ap.approval_request_id=z.approval_request_id
                     WHERE k.account_id=%s AND z.account_id=%s AND z.account_generation=1""", (r[0], xb[0]))
        assert c.rowcount == 1
        issue(c, r)
    denied('k9_slot_existing_binding', occupied, 'root')
    with tx() as c:
        routine = one(c, """SELECT ROUTINE_DEFINITION AS body FROM information_schema.ROUTINES
                            WHERE ROUTINE_SCHEMA='nexus' AND ROUTINE_NAME='k9_xai_slot_issue'
                            AND ROUTINE_TYPE='PROCEDURE'""")['body']
        assert 'WHERE BINARY h.secret_ref=BINARY ref_arg FOR UPDATE' in routine

failed = []
checks = [('2001446-' + provider + '-' + error, lambda p=provider, e=error: refusal_then_retry(p, e))
          for provider in ('deepseek', 'grok') for error in ('conflict', 'stale_model')]
checks.extend([('2001446-ambiguous', lambda: ambiguous_completion('deepseek')),
               ('2001514-ambiguous-grok', lambda: ambiguous_completion('grok')),
               ('2001514-unbound-conflicts', unbound_conflicts), ('2001514-unbound-shared', unbound_shared),
               ('N2', later_external), ('N3-first', retire_unbound),
               ('N3-gap', lambda: retire_unbound(confirmed_store()[0])), ('N8', exact_ref)])
for title, check in checks:
    try:
        check()
    except (AssertionError, pymysql.MySQLError) as error:
        trace = error.__traceback__
        while trace.tb_next is not None and trace.tb_next.tb_frame.f_code.co_filename == __file__:
            trace = trace.tb_next
        print('FAIL', title, type(error).__name__, trace.tb_lineno,
              error.args[0] if isinstance(error, pymysql.MySQLError) else 'assertion')
        failed.append(title)
    else:
        print('PASS', title)
assert not failed, failed
assert card(xb) == xb_saved and selected(grok) == grok_before and baseline() == before
