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


def autocommit_call(digest):
    # The console role calls the procedure directly, without an open transaction.
    import pymysql
    db = pymysql.connect(unix_socket=SOCKET, user=pwd.getpwuid(os.getuid()).pw_name, database='nexus', autocommit=True)
    try:
        with db.cursor() as cur:
            cur.execute('SET ROLE nexus_owner_console')
            try:
                cur.execute('CALL owner_revert_project_import(%s)', (digest,))
            except pymysql.MySQLError as err:
                return err.args[:2]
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
        assert code==200,(code,plan)
        code,saved=req(path,key,dict(op='import',document=doc,confirmed=True,sha256=plan['sha256']))
        assert code==200 and saved['verified_in_db'] and not saved['already_present'],(code,saved)
        return plan['sha256']
    digest=imported()
    after=req('/state',key)[1]['item']
    assert len(after)==len(before)+3
    revert=dict(op='revert',sha256=digest,confirmed=True)
    assert req(path,obj=revert)[0]==403
    for bad in (dict(revert,confirmed=False),dict(revert,sha256='0'*63),dict(revert,document=doc),dict(op='revert',sha256=digest)):
        assert req(path,key,bad)[0]==400
    assert req('/state',key)[1]['item']==after
    if maria:
        assert autocommit_call(digest)==(1644,'invalid_request')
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
    assert req(path,key,revert)==(200,dict(sha256=digest,reverted=0,already_absent=True))
    assert not req(path,key,dict(op='preview',document=doc))[1]['already_present']
    digest=imported()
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
          'owner-only confirmed undo of one import run, no undo outside a transaction, exact state restored, repeat is a no-op, re-import works, used projects stay.')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--mariadb-socket')
    SOCKET=p.parse_args().mariadb_socket
    main(SOCKET,scenario)
