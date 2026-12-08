# SPDX-License-Identifier: AGPL-3.0-only
"""Private MariaDB fixture and paired HTTP checks; no ecosystem data."""
import json
import os
import select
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
        # The system scope belongs to the thread bound to a project (unit 0061), never to the first conversation.
        c.execute("INSERT INTO owner_thread(id,thread_key,owner_id,title) VALUES(90004,'fixture-system',%s,%s)", (owner,title))
        c.execute("CALL owner_create_project('00000000-0000-4000-8000-000000000061','Fixture canonical project')")
        c.execute("SELECT id FROM project WHERE project_key='owner-00000000-0000-4000-8000-000000000061'")
        c.execute("CALL owner_canonical_project_thread_bind(90004,%s,'claude')", (c.fetchone()[0],))
        c.execute("INSERT INTO owner_coordination_thread(owner_id,thread_id) VALUES(%s,90004)", (owner,))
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
        run(first,"system",example("main"),ok=False)
        assert run(90004,"system",example("main"))=="imported"
        assert run(90004,"system",example("main"))=="unchanged"
        run(90004,"system",dict(example("main"),title="Another title"),ok=False)
        run(90001,"system",example("other"),ok=False)
        run(90001,"thread",example("twin"))
        run(90002,"thread",example("foreign"),ok=False)
        page={"page":{"next_cursor":None},"data":{"checklist":{"checklist_key":"project-list","name":"Fixture project list","project":{"project_key":"fixture-project"}},"items":[{"item_key":"p","title":"Project fixture","work_state":{"value":"in_progress"}}]}}
        run(90003,"project",page,"--m1-item-count","2",ok=False)
        run(90003,"project",page,"--m1-item-count","1")
        page["data"]["checklist"]["project"]["project_key"]="fixture-foreign"
        run(90003,"project",page,"--m1-item-count","1",ok=False)


def live_update(socket):
    # The console runs as the normal unprivileged user. Only this fixture's local
    # administrator invokes the operational command, between two authenticated GETs.
    env = dict(os.environ, PYTHONPATH=str(Path("foundation").resolve()) + ":" + os.environ["PYTHONPATH"])
    owner = subprocess.Popen(["runuser", "-u", "nobody", "--", sys.executable, "-B", __file__, socket],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    def command(thread, scope, checklist, item, expected, target):
        return [sys.executable, "-B", "foundation/import-checklist.py", "--socket", socket,
                "--thread", str(thread), "--scope", scope, "--set-state", checklist, item, expected, target]
    def change(*args, expected_output=None):
        proc = subprocess.run(command(*args), capture_output=True, text=True, timeout=15)
        if expected_output is None:
            assert proc.returncode != 0
        else:
            assert proc.returncode == 0 and proc.stdout.strip() == expected_output, proc.stderr
    try:
        assert select.select([owner.stdout], [], [], 40)[0]
        assert owner.stdout.readline().strip() == "READY_FOR_CHECKLIST_UPDATE"
        change(1, "thread", "main", "check", "done", "blocked")
        change(90002, "thread", "main", "check", "done", "blocked")
        change(90003, "thread", "project-list", "p", "in_progress", "done")
        change(90004, "system", "main", "missing", "done", "blocked")
        change(90004, "system", "main", "check", "done", "blocked", expected_output="updated")
        change(90004, "system", "main", "check", "done", "blocked", expected_output="unchanged")
        change(90004, "system", "main", "check", "done", "skipped")
        # Same initial state and distinct targets. Only one transaction can win.
        processes = [subprocess.Popen(command(90001, "thread", "twin", "check", "done", target),
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for target in ("pending", "skipped")]
        for proc in processes:
            proc.communicate(timeout=20)
        assert sorted(proc.returncode for proc in processes) == [0, 1]
        change(90003, "project", "project-list", "p", "in_progress", "done", expected_output="updated")
        stdout, _ = owner.communicate("reopen\n", timeout=30)
        assert owner.returncode == 0 and "PASS real paired HTTP" in stdout, stdout
        print(stdout.strip())
        print("PASS scoped state update, replay, stale expectation, two competing writers and immediate paired HTTP readback")
    finally:
        if owner.poll() is None:
            owner.stdin.close()
            owner.wait(timeout=20)


def refresh_cases(sock):
    """Apply a complete reviewed revision only to its locked, expected local predecessor."""
    import pymysql
    with tempfile.TemporaryDirectory() as name:
        tmp=Path(name)
        def file(label,doc):
            path=tmp/(label+".json")
            path.write_text(json.dumps(doc),encoding="utf-8")
            return str(path)
        def cmd(thread,scope,*args):
            return [sys.executable,"-B","foundation/import-checklist.py","--socket",sock,"--thread",str(thread),"--scope",scope,*args]
        def call(command,ok=True):
            result=subprocess.run(command,capture_output=True,text=True,timeout=20)
            assert (result.returncode==0)==ok,(result.returncode,result.stderr)
            return (result.stdout if ok else result.stderr).strip()
        def pin(thread=90004,scope="system"):
            value=call(cmd(thread,scope,"--fingerprint","refresh"))
            assert len(value)==64 and int(value,16)>=0
            return value
        def row(key,title,state):
            return {"id":key,"title":title,"state":state}
        original={"key":"refresh","title":"Register","items":[row("a","Pripravené · A","pending"),row("b","B","done")]}
        changed={"key":"refresh","title":"New register","items":[row("b","B","done"),row("new","New","pending"),row("a","Aktuálny názov A","in_progress")]}
        old=file("old",original);new=file("new",changed)
        for t,scope in [(90004,"system"),(90001,"thread"),(90003,"project")]:
            assert call(cmd(t,scope,old))=="imported"
        prev=pin();other=pin(90001,"thread");project=pin(90003,"project")
        assert len({prev,other,project})==3
        with pymysql.connect(unix_socket=sock,user="root",database="nexus",autocommit=True) as db,db.cursor() as c:
            c.execute("SELECT owner_id FROM owner_coordination_thread WHERE thread_id=90004")
            owner=c.fetchone()[0]
            c.execute("DELETE FROM owner_coordination_thread WHERE owner_id=%s",(owner,))
            try:
                for mode in ("system","thread"):
                    call(cmd(90004,mode,"--fingerprint","refresh"),False)
                    call(cmd(90004,mode,old),False)
                    call(cmd(90004,mode,"--replace-if-sha256",prev,new),False)
                c.execute("SELECT COUNT(*) FROM owner_coordination_thread WHERE owner_id=%s",(owner,))
                assert c.fetchone()[0]==0
            finally:
                c.execute("INSERT INTO owner_coordination_thread(owner_id,thread_id) VALUES(%s,90004)",(owner,))
        assert pin()==prev
        def update(expected,path,thread=90004,scope="system"):
            return cmd(thread,scope,"--replace-if-sha256",expected,path)
        call(cmd(90004,"system",new),False)
        for t,scope in [(90001,"thread"),(90003,"project"),(90002,"thread"),(90004,"thread"),(1,"system")]:
            call(update(prev,new,t,scope),False)
        call(update(prev,file("missing-list",dict(changed,key="absent"))),False)
        short=file("short",dict(changed,items=changed["items"][1:2]))
        assert "2 existing item(s) missing" in call(update(prev,short),False)
        assert pin()==prev
        # The real CLI must roll back a failure after the parent title and positions have been updated.
        with pymysql.connect(unix_socket=sock,user="root",database="nexus",autocommit=True) as db,db.cursor() as c:
            c.execute("""CREATE TRIGGER fixture_refresh_failure BEFORE INSERT ON owner_checklist_item FOR EACH ROW
                         BEGIN IF NEW.item_key='new' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fixture'; END IF; END""")
            try:
                call(update(prev,new),False)
                assert pin()==prev
                assert call(cmd(90004,"system",old))=="unchanged"
            finally:
                c.execute("DROP TRIGGER fixture_refresh_failure")
        call(cmd(90004,"system","--set-state","refresh","a","pending","blocked"))
        call(update(prev,new),False)
        assert call(update(pin(),new))=="updated"
        new_pin=pin();assert new_pin!=prev
        assert call(update(new_pin,new))=="unchanged"
        call(update(prev,new),False)
        assert pin()==new_pin and call(cmd(90004,"system",new))=="unchanged"
        proposals=[file("candidate-"+key,dict(changed,title=key)) for key in ["one","two"]]
        processes=[subprocess.Popen(update(new_pin,path),stdout=subprocess.PIPE,stderr=subprocess.PIPE) for path in proposals]
        for proc in processes:proc.communicate(timeout=20)
        assert sorted(proc.returncode for proc in processes)==[0,1]
        winner=proposals[next(i for i,proc in enumerate(processes) if proc.returncode==0)]
        assert call(cmd(90004,"system",winner))=="unchanged"
        assert pin(90001,"thread")==other and pin(90003,"project")==project
        print("PASS complete refresh, predecessor scope, missing IDs, rollback, replay, competing writers, unchanged neighbours")


def scenario(req,key,work,maria):
    path="/checklists?thread="
    assert req(path+"1")[0]==req(path+"1",key)[0]==403
    terms=req("/consent",key)[1]
    assert req("/consent",key,dict(version=terms["version"],sequence=terms["sequence"],decision="accept"))[0]==200
    def scope(t,project=False):
        status,body=req(path+str(t)+("&scope=project" if project else ""),key)
        assert status==200 and body["source_state"]=="available"
        return body,[(row["key"],[(i["id"],i["state"]) for i in row["items"]]) for row in body["checklists"]]
    body,items=scope(90004)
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
    print("READY_FOR_CHECKLIST_UPDATE", flush=True)
    assert sys.stdin.readline().strip()=="reopen"
    assert scope(90004)[1]==[("main",[("check","blocked")])]
    assert scope(90001)[1][0][1][0][1] in ("pending","skipped")
    assert scope(90003,True)[1]==[("project-list",[("p","done")])]
    print("PASS real paired HTTP and explicit consent; local and M1 imports, identical replay and conflict; same-title threads, foreign owner, system/thread/project and empty cases.")


if __name__=="__main__":
    if sys.argv[1]=="--prepare":prepare(sys.argv[2])
    elif sys.argv[1]=="--live":
        live_update(sys.argv[2])
        refresh_cases(sys.argv[2])
    else:main(sys.argv[1],scenario)
