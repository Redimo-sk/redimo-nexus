# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
import argparse
from concurrent.futures import ThreadPoolExecutor
import threading
import os
import pwd
import uuid

from test_design_catalog import main

SOCKET = None


def direct_call(run, digest, autocommit):
    # The console role calls the procedure directly as the first statement; without autocommit it is rolled back.
    import pymysql
    db = pymysql.connect(unix_socket=SOCKET, user=pwd.getpwuid(os.getuid()).pw_name, database='nexus', autocommit=autocommit)
    try:
        with db.cursor() as cur:
            cur.execute('SET ROLE nexus_owner_console')
            try:
                cur.execute('CALL owner_revert_project_import(%s,%s)', (run, digest))
            except pymysql.MySQLError as err:
                return err.args[:2]
            finally:
                db.rollback()
    finally:
        db.close()
    return None


def scenario(req, key, work, maria):
    path='/project-import'
    def row(key,name,parent=None):
        return dict(id=key,name=name,parent=parent)
    doc=dict(schema=1,projects=[row('undo-root','Fictional undo root'),row('undo-child','Fictional undo child','undo-root'),
                                row('undo-leaf','Fictional undo leaf','undo-child')])
    terms=req('/consent',key)[1]
    assert req('/consent',key,dict(version=terms['version'],sequence=terms['sequence'],decision='accept'))[0]==200
    before=req('/state',key)[1]['item']
    def imported():
        code,plan=req(path,key,dict(op='preview',document=doc))
        assert code==200 and plan['run_id'] is None,(code,plan)
        code,saved=req(path,key,dict(op='import',document=doc,confirmed=True,sha256=plan['sha256']))
        assert code==200 and saved['verified_in_db'] and not saved['already_present'] and saved['run_id'],(code,saved)
        again=req(path,key,dict(op='import',document=doc,confirmed=True,sha256=plan['sha256']))
        assert again[0]==200 and again[1]['already_present'] and again[1]['run_id']==saved['run_id'],again
        return plan['sha256'],saved['run_id']
    digest,run=imported()
    after=req('/state',key)[1]['item']
    assert len(after)==len(before)+3
    revert=dict(op='revert',sha256=digest,confirmed=True,run_id=run)
    assert req(path,obj=revert)[0]==403
    for bad in (dict(revert,confirmed=False),dict(revert,sha256='0'*63),dict(revert,document=doc),dict(op='revert',sha256=digest),
                dict(revert,run_id=str(run)),dict(revert,run_id=True),dict(revert,run_id=0)):
        assert req(path,key,bad)[0]==400
    for stranger in (dict(revert,run_id=run+1000),dict(revert,sha256='f'*64)):
        assert req(path,key,stranger)==(409,dict(error='project_import_conflict')),stranger
    assert req('/state',key)[1]['item']==after
    if maria:
        assert direct_call(run,digest,True)==(1644,'invalid_request')
        assert direct_call(run,digest,False) is None
        assert direct_call(run+1000,digest,False)==(1644,'request_conflict')
        assert req('/state',key)[1]['item']==after
    start=threading.Barrier(2)
    def undo():
        start.wait(timeout=5)
        return req(path,key,revert)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=[f.result(timeout=15) for f in [pool.submit(undo),pool.submit(undo)]]
    assert sorted((code,data.get('reverted'),data.get('already_absent')) for code,data in results)==[
        (200,0,True),(200,3,False)],results
    assert req('/state',key)[1]['item']==before
    assert req(path,key,revert)==(200,dict(run_id=run,sha256=digest,state='reverted',reverted=0,already_absent=True,
                                           current_run_id=None))
    assert not req(path,key,dict(op='preview',document=doc))[1]['already_present']
    old=revert
    digest,run=imported()
    assert run!=old['run_id'] and digest==old['sha256']
    second=req('/state',key)[1]['item']
    # Stara poziadavka zachova druhy beh: the replayed request names run 1, run 2 stays.
    assert req(path,key,old)==(200,dict(run_id=old['run_id'],sha256=digest,state='reverted',reverted=0,already_absent=True,
                                        current_run_id=run))
    assert req('/state',key)[1]['item']==second
    revert=dict(old,run_id=run)
    used=next(i['id'] for i in req('/state',key)[1]['item'] if i['name']=='Fictional undo leaf')
    if maria:
        activity=dict(action='message',request_id=str(uuid.uuid4()),thread=used,body='Fictional note after import')
    else:
        activity=dict(action='link',id=used,target=2)
    assert req('/change',key,activity)[0]==200
    kept=req('/state',key)[1]['item']
    assert req(path,key,revert)[0]==409
    assert req('/state',key)[1]['item']==kept
    assert req(path,key,dict(op='preview',document=doc))[1]['already_present']
    print('PASS project import revert', 'MariaDB' if maria else 'SQLite',
          'owner-only confirmed undo of one named import run, no undo outside a transaction, exact state restored, repeat is a no-op, re-import works, a replayed old request keeps the second run, used projects stay.')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--mariadb-socket')
    SOCKET=p.parse_args().mariadb_socket
    main(SOCKET,scenario)
