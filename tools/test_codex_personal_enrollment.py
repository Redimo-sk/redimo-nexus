# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run against the disposable socket initialized by tools/test-manager-bootstrap.sh."""
import json
from pathlib import Path
import subprocess
import sys
import uuid

def main(prefix,socket):
    def sql(stmt, owner=False):
        cmd=[prefix+'/bin/mariadb','--no-defaults','--socket='+socket,'-Ns','nexus']
        if owner:
            cmd=['runuser','-u','nobody','--',*cmd]
        return subprocess.check_output(cmd,input=stmt,text=True).strip()
    body=Path('foundation/codex-personal-enrollment.sql').read_text()
    sql(body)
    assert sql("SELECT COUNT(*) FROM data_class WHERE table_name='codex_personal_enrollment' AND unit_id='0062' AND class='T3' AND retention_profile='while_active'")=="8"
    assert sql("SELECT COUNT(*) FROM information_schema.TABLE_PRIVILEGES WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='codex_personal_enrollment' AND GRANTEE LIKE '%nexus_owner_console%'")=="0"
    assert sql("SELECT COUNT(*) FROM task")=="0"
    sql("INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal) SELECT 1,UUID(),owner_id,'unix:65534:nobody' FROM owner_thread WHERE thread_key='first'")
    subprocess.run(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"http",socket],check=True)
    assert sql("SELECT COUNT(*) FROM task")=="0"
    rows=sql("SELECT generation FROM codex_personal_enrollment ORDER BY enrolled_at").splitlines()
    assert len(rows)==2
    snapshot=sql("SELECT * FROM codex_personal_enrollment ORDER BY generation")
    sql(body)
    assert sql("SELECT * FROM codex_personal_enrollment ORDER BY generation")==snapshot
    # Change a real independent task's lifecycle; enrollment must not depend on it.
    sql("""INSERT INTO task(idempotency_key,title,thread_id,origin,created_by_ref,state,created_at,updated_at)
      SELECT UUID(),'Synthetic',id,'owner','fixture','ready',task_now(),task_now() FROM owner_thread WHERE thread_key='first';
      UPDATE task SET state='done',row_version=row_version+1,updated_at=task_now() WHERE created_by_ref='fixture';""")
    subprocess.run(["runuser","-u","nobody","--",sys.executable,"-B",__file__,"http",socket,rows[1]],check=True)
    assert rows[1] in sql(f"CALL owner_codex_profile('status',65534,'{rows[1]}')",True)
    assert not sql(f"CALL owner_codex_profile('status',65533,'{rows[1]}')",True)
    print("PASS two registrations before any task; isolation across UID, completion of unrelated task; no assignment or readiness grant.")

def http_probe(socket,restarted_generation=None):
    import http.client
    import http.server
    import os
    import queue
    import secrets
    import threading
    from unittest.mock import patch
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
    import nexus
    key=secrets.token_urlsafe(32)
    started=queue.Queue()
    class TestServer(http.server.ThreadingHTTPServer):
        def serve_forever(self):
            started.put(self)
            super().serve_forever(.01)
    class Paired:
        def __init__(self,*args): pass
        def close(self): pass
        def valid(self,token): return token==key
        def uid(self,token): return os.getuid() if self.valid(token) else None
    with patch.object(nexus,"ThreadingHTTPServer",TestServer),patch.object(nexus,"OwnerAccess",Paired),patch.object(
        sys,"argv",["nexus","--mariadb-socket",socket,"--owner-socket","fixture","--no-browser"]):
        worker=threading.Thread(target=nexus.main,daemon=True)
        worker.start()
        server=started.get(timeout=12)
        def request(path,payload=None,paired=True):
            client=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=8)
            headers={"Content-Type":"application/json"}
            if paired: headers["X-Nexus-Key"]=key
            try:
                client.request("GET" if payload is None else "POST",path,None if payload is None else json.dumps(payload),headers)
                reply=client.getresponse()
                return reply.status,json.loads(reply.read())
            finally: client.close()
        try:
            listing={"action":"list"}
            if restarted_generation:
                rc,rows=request("/codex-profile",listing)
                assert rc==200 and [row["enrollment"] for row in rows["accounts"]]==["withdrawn","enrolled"]
                rc,state=request("/codex-profile",dict(action="status",generation=restarted_generation))
                assert rc==200 and state["enrollment"]=="enrolled" and state["native_status"]=="unverified"
                print("PASS fresh HTTP process after completed task: both prior registrations and explicit revocation preserved.")
                return
            assert request("/codex-profile",listing,False)[0]==403
            assert request("/codex-profile",listing)[0]==403
            rc,terms=request("/consent")
            assert rc==200
            assert request("/consent",dict(version=terms["version"],sequence=terms["sequence"],decision="accept"))[0]==200
            assert request("/codex-profile",listing)==(200,{"accounts":[]})
            enroll=dict(action="enroll",request_id=str(uuid.uuid4()),confirm=True)
            assert request("/codex-profile",dict(enroll,confirm=False))[0]==422
            rc,first=request("/codex-profile",enroll)
            assert rc==200 and first["enrollment"]=="enrolled" and first["native_status"]=="unverified"
            assert request("/codex-profile",enroll)==(200,first)
            rc,second=request("/codex-profile",dict(enroll,request_id=str(uuid.uuid4())))
            assert rc==200 and first["generation"]!=second["generation"] and first["profile_id"]!=second["profile_id"]
            rows=request("/codex-profile",listing)[1]["accounts"]
            assert rows==[first,second]
            body=dict(action="status",generation=first["generation"])
            with patch("codex_enrollment.ControllerClient.request", return_value={"ok":True,"state":"signed_in"}) as native:
                assert request("/codex-profile",body)[1]["native_status"]=="signed_in"
                native.assert_called_once_with(os.getuid(),"codex-profile-status",generation=first["generation"],profile=first["profile_id"])
            launch=dict(action="launch_login",generation=first["generation"],request_id=str(uuid.uuid4()),confirm=True)
            assert request("/codex-profile",launch)==(503,{"error":"personal_terminal_unavailable"})
            with patch("terminal_access.Terminal.offered",return_value=True),patch(
                    "terminal_workspace.WorkspaceStore.prepare_codex",return_value={"workspace_id":"a"*32}) as prepare:
                assert request("/codex-profile",launch)==(200,{"workspace_id":"a"*32})
                prepare.assert_called_once_with(os.getuid(),first["generation"],first["profile_id"],"login",launch["request_id"])
            for state in (first,second):
                rc,response=request("/codex-profile",dict(action="open_login",generation=state["generation"],confirm=True))
                assert rc==200 and response["terminal_command"].split()[-2:]==[state["generation"],state["profile_id"]]
            assert request("/codex-profile",dict(body,action="withdraw",confirm=True))[1]["enrollment"]=="withdrawn"
            assert request("/codex-profile",enroll)[1]["enrollment"]=="withdrawn"
            assert request("/codex-profile",dict(body,action="open_login",confirm=True))[0]==409
            assert request("/codex-profile",dict(body,action="open_logout",confirm=True))[0]==200
            assert request("/codex-profile",dict(body,generation=second["generation"]))==(200,second)
            print("PASS real Nexus HTTP and MariaDB: pairing, consent, first use, idempotent enrollment, full native command without typing UUIDs, sibling isolation and revocation.")
        finally:
            server.shutdown()
            worker.join(8)

if __name__=="__main__":
    if sys.argv[1]=="http":
        http_probe(*sys.argv[2:])
    else:
        main(*sys.argv[1:])
