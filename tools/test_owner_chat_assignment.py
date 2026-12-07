# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""A narrow metadata resolver for a first conversation. No project scope or data export."""

def isolated_scope(local, root, aid, thread, mid, task, cid, pin):
    local("root",(root/"tools/pending-migrations/p4-owner-chat-assignment.sql").read_text())
    local("root","GRANT EXECUTE ON PROCEDURE nexus.mcp_owner_chat_assignment TO daemon@localhost,bin@localhost")
    generation,attempt=local("root",f"SELECT c.generation,t.attempt_no FROM readiness_connection c JOIN task t ON t.id={task} WHERE c.connection_id='{cid}'").stdout.split()
    args=f"{task},{thread},{mid},'{cid}',{generation},{attempt},'{pin}'"
    call=f"CALL mcp_owner_chat_assignment({args})"
    expected=[str(task),str(mid),str(thread),cid,generation,attempt]
    # The outer disposable fixture needs its project for other tests. Disable every project
    # membership of this actor only for this check, then restore the exact active set.
    projects=local("root",f"SELECT project_id FROM project_member WHERE agent_id={aid} AND is_active").stdout.split()
    assert projects and all(p.isdigit() for p in projects)
    where=f"agent_id={aid} AND project_id IN ({','.join(projects)})"
    local("root",f"UPDATE project_member SET is_active=0 WHERE {where}")
    try:
        assert local("root",f"SELECT COUNT(*) FROM mcp_terminal_nomination WHERE agent_id={aid}").stdout.strip()=="0"
        assert local("daemon",call).stdout.split()==expected
        assert not local("daemon",call.replace(pin,'0'*64)).stdout.strip()
        assert not local("daemon",call.replace(f"{task},{thread},{mid},",f"{task},{thread},{mid+1},")).stdout.strip()
        foreign=local("bin",call,False)
        assert foreign.returncode or not foreign.stdout.strip()
        local("root",f"UPDATE task SET attempt_no=attempt_no+1 WHERE id={task}")
        assert not local("daemon",call).stdout.strip()
        local("root",f"UPDATE task SET attempt_no=attempt_no-1 WHERE id={task}")
    finally:
        local("root",f"UPDATE project_member SET is_active=1 WHERE {where}")
    print("PASS projectless first-thread assignment metadata only; wrong account, message, OS identity and changed assignment refused")
