# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import sqlite3

from test_design_catalog import main


def scenario(req, key, work, maria):
    path='/project-import'
    def row(key,name,parent=None):
        return dict(id=key,name=name,parent=parent)
    def document(*rows):
        return dict(schema=1,projects=list(rows))
    root=row('test-root','Fictional root')
    child=row('test-child','Fictional child','test-root')
    leaf=row('test-leaf','Fictional leaf','test-child')
    doc=document(leaf,root,child)
    preview=dict(op='preview',document=doc)
    assert req(path,obj=preview)[0]==req(path,key,preview)[0]==403
    terms=req('/consent',key)[1]
    assert req('/consent',key,dict(version=terms['version'],sequence=terms['sequence'],decision='accept'))[0]==200
    before=req('/state',key)[1]['item']
    def inspect(rows):
        return req(path,key,dict(op='preview',document=rows))
    for bad in (document(root,root),document(child),document(root,row('orphan','Orphan','unknown')),
                document(root,row('a','Cycle A','b'),row('b','Cycle B','a')),document(root,row('another','Other')),
                document(root,child,row('dup','FICTIONAL CHILD','test-root')),document(row('bad/key','Name')),
                '{"schema":1,"schema":1,"projects":[]}', ' ' * 65537):
        assert inspect(bad)[0]==400
    status,plan=inspect(doc)
    assert status==200 and plan['links']==2 and plan['document']==document(root,child,leaf)
    expected=hashlib.sha256(json.dumps(plan['document'],sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    assert plan['sha256']==expected and not plan['verified_in_db']
    assert req('/state',key)[1]['item']==before
    apply=dict(op='import',document=doc,confirmed=True,sha256=expected)
    assert req(path,key,dict(apply,confirmed=False))[0]==req(path,key,dict(apply,sha256='0'*64))[0]==400
    if not maria:
        with sqlite3.connect(work/'db'/'nexus.sqlite3') as fixture:
            fixture.execute("""CREATE TRIGGER reject_test_leaf BEFORE INSERT ON item WHEN NEW.name='Fixture rejection'
                            BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
    fault=document(row('fault-root','Fixture root'),row('fault-leaf','Fixture rejection','fault-root'))
    fault_plan=inspect(fault)[1]
    assert req(path,key,dict(op='import',document=fault,confirmed=True,sha256=fault_plan['sha256']))[0] in (400,409,503)
    assert req('/state',key)[1]['item']==before and not inspect(fault)[1]['already_present']
    code,result=req(path,key,apply)
    assert code==200 and result['verified_in_db'] and result['sha256']==expected and not result['already_present']
    after=req('/state',key)[1]['item']
    assert len(after)==len(before)+3
    indexed={r['name']:r for r in after}
    assert indexed['Fictional leaf']['parent']==indexed['Fictional child']['id']
    assert indexed['Fictional child']['parent']==indexed['Fictional root']['id']
    assert req(path,key,dict(apply,document=document(child,leaf,root)))[1]['already_present']
    assert req('/state',key)[1]['item']==after
    assert inspect(document(root,row('test-child','Changed','test-root')))[0]==409
    assert inspect(document(row('other-key','Fictional root')))[0]==409
    parallel=document(row('parallel-root','Concurrent tree'),row('parallel-leaf','Concurrent leaf','parallel-root'))
    parallel_plan=inspect(parallel)[1]
    command=dict(op='import',document=parallel,confirmed=True,sha256=parallel_plan['sha256'])
    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes=list(workers.map(lambda _:req(path,key,command),range(2)))
    assert all(c==200 and body['verified_in_db'] for c,body in outcomes),outcomes
    assert sorted(body['already_present'] for _,body in outcomes)==[False,True]
    assert len(req('/state',key)[1]['item'])==len(after)+2
    print('PASS project import', 'MariaDB' if maria else 'SQLite',
          'owner/consent, invalid inputs, zero-write preview, explicit confirmation, rollback after child failure, replay, DB SHA and real parent links.')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--mariadb-socket')
    main(p.parse_args().mariadb_socket,scenario)
