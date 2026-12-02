"""Exercise the isolated MariaDB owner setup schema through the service account.

Run against a disposable migrated-from-legacy database as nexus-console.
The database must hold the synthetic old roster, message and migration path
created by seed_legacy() before applying the new owner-setup.sql.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
from maria_owner import OwnerStore, RequestConflict
from owner_setup import OwnerSetup, SetupConflict


def change(setup, step, value, revision, **extra):
    payload = dict(step=step, value=value, expected_revision=revision, request_id=str(uuid.uuid4()), **extra)
    return payload, setup.change(payload)


def expect_error(error, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except error:
        return
    raise AssertionError(f'Expected {error.__name__}')


def seed_legacy(store):
    # Use the old procedure and SQL, so the seed works with the released schema.
    with store.cursor() as cur:
        for index, (step, value, roster) in enumerate((('managers','1','["codex"]'),('nodes','1',None),('path','migration',None))):
            cur.execute('CALL owner_change_setup_roster(%s,%s,%s,%s,%s)', (str(uuid.uuid4()), index, step, value, roster))
        cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
        first = cur.fetchone()['id']
        cur.execute('CALL owner_post(%s,%s,%s)', (first, str(uuid.uuid4()), 'synthetic setup test'))


def insert_attempt(cur, provider, number):
    cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
    thread = cur.fetchone()['id']
    cur.execute('SELECT id FROM provider WHERE provider_key=%s', (provider,))
    pid = cur.fetchone()['id']
    cur.execute("""INSERT INTO owner_migration_attempt
        (request_id,thread_id,provider_id,attempt_no,run_id,status,reply,access_mode,runtime_app)
        VALUES (%s,%s,%s,%s,%s,'answered','synthetic fixture','subscription','synthetic')""",
        (str(uuid.uuid4()),thread,pid,number,str(uuid.uuid4())))


def attempt(store, provider, number):
    with store.cursor() as cur:
        insert_attempt(cur, provider, number)


def fresh(store):
    setup = OwnerSetup(store)
    original = store.state()
    assert setup.snapshot()['revision'] == 0
    assert original['item'][0]['name'] == 'Prvý rozhovor'
    _, draft = change(setup,'manager_count',1,0)
    assert draft['managers_target'] is None
    expect_error(SetupConflict,change,setup,'nodes',1,1)
    _, saved = change(setup,'manager_slot',1,1,provider='codex')
    assert saved['manager_providers']==['codex'] and saved['manager_draft'] is None
    change(setup,'nodes',1,2)
    expect_error(SetupConflict,attempt,store,'codex',1)
    change(setup,'path','new',3)
    state=store.state();assert state['first']==original['first'] and state['item'][0]['name']=='Koordinácia ekosystému'
    expect_error(SetupConflict,attempt,store,'codex',1)
    change(setup,'path','migration',4)
    attempt(store,'codex',1)
    print('Fresh owner path, thread rename and migration gating passed.')


def exercise(store):
    setup = OwnerSetup(store)
    before = store.state()
    first = next(t for t in before['item'] if t['id']==before['first'])
    assert (first['name'], first['detail']) == ('Koordinácia ekosystému', 'Hlavné koordinačné vlákno CEO a manažérov L0+.')
    assert len(before['message']) == 1
    saved = setup.snapshot()
    assert saved['revision']==3 and saved['manager_draft'] is None
    assert saved['manager_providers']==['codex'] and saved['path']=='migration'
    count, res = change(setup,'manager_count',2,3)
    assert res['manager_draft']=={'target':2,'providers':[]} and res['manager_providers']==['codex']
    out_of_order=dict(step='manager_slot',value=2,provider='qwen',expected_revision=4,request_id=str(uuid.uuid4()))
    expect_error(RequestConflict,setup.change,out_of_order)
    expect_error(ValueError,change,setup,'manager_slot',1,4,provider='invalid-provider')
    options=[dict(step='manager_slot',value=1,provider=p,expected_revision=4,request_id=str(uuid.uuid4())) for p in ('claude','qwen')]
    def race(payload):
        try:return setup.change(payload)['saved_revision']
        except RequestConflict:return None
    with ThreadPoolExecutor(max_workers=2) as pool:outcomes=list(pool.map(race, options))
    assert sorted(str(i) for i in outcomes)==['5','None']
    accepted=options[outcomes.index(5)]; chosen=accepted['provider']
    assert setup.change(accepted)['manager_draft']=={'target':2,'providers':[chosen]}
    expect_error(RequestConflict,change,setup,'manager_slot',2,5,provider=chosen)
    expect_error(RequestConflict,setup.change,{**accepted,'provider':'grok'})
    attempt(store,'codex',1)
    expect_error(SetupConflict,attempt,store,chosen,1)
    assert setup.change(count)['saved_revision']==4
    _, res=change(setup,'manager_slot',2,5,provider='grok')
    assert res['manager_draft'] is None and res['manager_providers']==[chosen,'grok'] and res['managers_target']==2
    expect_error(SetupConflict,attempt,store,'codex',2)
    attempt(store,chosen,1)
    whole,res=change(setup,'managers',2,6,manager_providers=['claude','codex'])
    assert res['manager_providers']==['claude','codex']
    expect_error(RequestConflict,setup.change,{**whole,'manager_providers':['codex','claude']})
    assert setup.change(whole)['saved_revision']==7
    _,res=change(setup,'manager_count',3,7)
    _,res=change(setup,'manager_slot',1,8,provider='qwen')
    _,res=change(setup,'manager_count',1,9)
    assert res['manager_draft']=={'target':1,'providers':[]} and res['manager_providers']==['claude','codex']
    _,res=change(setup,'manager_slot',1,10,provider='qwen')
    assert res['manager_providers']==['qwen'] and res['manager_draft'] is None
    # The sending transaction may have established its read view before a roster edit.
    try:
        with store.cursor() as cur:
            cur.execute('SELECT manager_providers FROM owner_console_setup')
            cur.fetchone()
            change(setup,'managers',1,11,manager_providers=['codex'])
            insert_attempt(cur,'qwen',2)
    except SetupConflict:
        pass
    else:
        raise AssertionError('A stale transaction bypassed current roster membership')
    after=store.state();assert before['first']==after['first'] and before['message']==after['message']
    print('Legacy migration, thread identity, replay, collision, concurrency and activation passed.')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('socket',type=Path);parser.add_argument('--seed-legacy',action='store_true');parser.add_argument('--fresh',action='store_true');args=parser.parse_args()
    if args.socket.parent.parent!=Path('/run') or not args.socket.parent.name.startswith('nexus-setup-test-'):
        parser.error('Use a disposable nexus-setup-test-* socket under /run')
    store=OwnerStore(args.socket)
    if args.seed_legacy: seed_legacy(store)
    elif args.fresh: fresh(store)
    else: exercise(store)
