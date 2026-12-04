# SPDX-License-Identifier: AGPL-3.0-only
"""Private MariaDB fixture and paired HTTP checks; no ecosystem data."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from test_design_catalog import main


def prepare(socket):
    import pymysql
    with pymysql.connect(unix_socket=socket, user="root", database="nexus", autocommit=True) as db, db.cursor() as c:
        c.execute("SELECT id,owner_id,title FROM owner_thread WHERE thread_key='first'")
        first, owner, title = c.fetchone()
        c.execute("INSERT INTO owner_thread(id,thread_key,owner_id,title) VALUES(90001,'fixture-twin',%s,%s)", (owner,title))
        c.execute("INSERT INTO person(person_key,display_name,kind,source,created_by) VALUES('fixture-peer','Fixture peer','external','fixture','fixture')")
        foreign = c.lastrowid
        c.execute("INSERT INTO owner_thread(id,thread_key,owner_id,title) VALUES(90002,'fixture-other-owner',%s,%s)", (foreign,title))
        c.execute("UPDATE owner_thread SET id=90003,title=%s WHERE thread_key='fixture-chat'",(title,))
        c.execute("INSERT INTO owner_checklist(owner_id,thread_id,list_key,title) VALUES(%s,%s,'foreign','Foreign fixture')",(foreign,first))
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"source.json"
        def run(thread,scope,doc,*args,ok=True):
            path.write_text(json.dumps(doc),encoding="utf-8")
            cmd=[sys.executable,"-B","foundation/import-checklist.py","--socket",socket,"--thread",str(thread),"--scope",scope,*args,str(path)]
            result=subprocess.run(cmd,capture_output=True,text=True)
            assert (result.returncode==0)==ok,(result.returncode,result.stderr)
            return result.stdout.strip()
        def example(key):
            return {"key":key,"title":"Shared title","items":[{"id":"check","title":"Fixture item","state":"done"}]}
        assert run(first,"system",example("main"))=="imported"
        assert run(first,"system",example("main"))=="unchanged"
        run(first,"system",dict(example("main"),title="Another title"),ok=False)
        run(90001,"system",example("other"),ok=False)
        run(90001,"thread",example("twin"))
        run(90002,"thread",example("foreign"),ok=False)
        page={"page":{"next_cursor":None},"data":{"checklist":{"checklist_key":"project-list","name":"Fixture project list","project":{"project_key":"fixture-project"}},"items":[{"item_key":"p","title":"Project fixture","work_state":{"value":"in_progress"}}]}}
        run(90003,"project",page,"--m1-item-count","2",ok=False)
        run(90003,"project",page,"--m1-item-count","1")
        page["data"]["checklist"]["project"]["project_key"]="fixture-foreign"
        run(90003,"project",page,"--m1-item-count","1",ok=False)


def scenario(req,key,work,maria):
    path="/checklists?thread="
    assert req(path+"1")[0]==req(path+"1",key)[0]==403
    terms=req("/consent",key)[1]
    assert req("/consent",key,dict(version=terms["version"],sequence=terms["sequence"],decision="accept"))[0]==200
    def scope(t,project=False):
        status,body=req(path+str(t)+("&scope=project" if project else ""),key)
        assert status==200 and body["source_state"]=="available"
        return body,[(row["key"],[(i["id"],i["state"]) for i in row["items"]]) for row in body["checklists"]]
    body,items=scope(1)
    assert body["scope"]=="system" and body["project_key"] is None and items==[("main",[("check","done")])]
    body,items=scope(90001)
    assert body["scope"]=="thread" and items==[("twin",[("check","done")])]
    body,items=scope(90003)
    assert body["project_key"]=="fixture-project" and items==[]
    body,items=scope(90003,True)
    assert body["scope"]=="project" and items==[("project-list",[("p","in_progress")])]
    for suffix in ["90002","90001&scope=project","4294967295"]:
        assert req(path+suffix,key)[0]==404
    for suffix in ["0","-1","1&thread=2","1&scope=system","1&junk=x"]:
        assert req(path+suffix,key)[0]==400
    assert req(path+"1")[0]==403
    print("PASS real paired HTTP and explicit consent; local and M1 imports, identical replay and conflict; same-title threads, foreign owner, system/thread/project and empty cases.")


if __name__=="__main__":
    if sys.argv[1]=="--prepare":prepare(sys.argv[2])
    else:main(sys.argv[1],scenario)
