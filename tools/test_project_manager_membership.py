# SPDX-License-Identifier: AGPL-3.0-only
from pathlib import Path
import sys
import subprocess
from types import SimpleNamespace
import test_agent_readiness

def check(local,sock,env,thread,cid):
    foundation=Path(__file__).resolve().parents[1]/"foundation"
    for f in ("organization-register.sql","project-manager-membership.sql"):
        local("root",(foundation/f).read_text(encoding="utf-8").rstrip(";\n"))
    local("nobody","CALL owner_create_project(UUID(),'Manager membership')")
    p=local("nobody","SELECT id FROM owner_console_organization WHERE kind='project' AND label='Manager membership'").stdout.strip()
    def change(rev,add,dest=p):
        return f"CALL owner_edit_project_manager({dest},'{cid}',{rev},{add})"
    assert local("bin",change(0,1),False).returncode
    assert local("nobody",change(0,1,"99999"),False).returncode
    local("root","SET GLOBAL init_connect=CONCAT('SET SESSION timestamp=',UNIX_TIMESTAMP(NOW(6)))")
    subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--client",str(sock),p,cid],env=env,check=True)

    row=local("nobody",f"SELECT assigned,revision FROM owner_project_manager_choices WHERE project_id={p}").stdout.split()
    assert row[0]=="1"
    assert local("nobody",change(0,1),False).returncode
    assert local("nobody",f"SELECT COUNT(*) FROM owner_console_thread_members WHERE thread_id=(SELECT thread_id FROM owner_console_organization WHERE kind='project' AND id='{p}')").stdout.strip()=="1"
    assert local("nobody",f"SELECT SUM(assigned) FROM owner_project_manager_choices WHERE project_id<>{p}").stdout.strip()=="0"
    local("root",f"UPDATE project SET status='paused' WHERE id={p}")
    local("nobody",change(row[1],0))
    local("root",f"UPDATE project SET status='active' WHERE id={p}")
    assert local("root",f"SELECT COUNT(*) FROM project_member WHERE is_active AND project_id={p}").stdout.strip()=="0"
    local("nobody",change(row[1],1))
    local("nobody","CALL readiness_personal_transition('codex',NULL,NULL,NULL)")
    assert local("root",f"SELECT COUNT(*) FROM project_member WHERE is_active AND project_id={p}").stdout.strip()=="0"
    print("PASS owner-created project, scoped add, nonowner and stale refusal, second project isolated, revoke, reconnect revocation")
def client(socket,project,cid):
    from maria_owner import OwnerStore
    from owner_setup import SetupConflict
    from project_membership import handle
    session=SimpleNamespace(generation=cid,mode="subscription",method="chatgpt",confirmed_action=True)
    ready=False
    onboarding=SimpleNamespace(store=OwnerStore(socket),dispatch=SimpleNamespace(sessions={"codex":session}),
                               ready=lambda *args:ready)
    payload={"action":"list","project":project}
    assert not handle(onboarding,payload)["managers"]
    add=dict(payload,action="add",connection_id=cid,revision=0)
    try:handle(onboarding,add)
    except SetupConflict:pass
    else:raise AssertionError("offline manager assigned")
    ready=True
    assert len(handle(onboarding,payload)["managers"])==1
    assert handle(onboarding,add)["managers"][0]["assigned"]
    ready=False
    assert handle(onboarding,payload)["managers"][0]["assigned"]

if __name__=="__main__" and sys.argv[1]=="--client":
    client(sys.argv[2],int(sys.argv[3]),sys.argv[4])
elif __name__=="__main__":
    test_agent_readiness.run(Path(sys.argv[1]),personal_thread_check=check)
