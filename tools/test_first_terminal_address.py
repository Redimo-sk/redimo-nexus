# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated test provisioner. The service and the terminal each keep their own Unix identity."""
import os
import subprocess
import sys
import time
import uuid
from hashlib import sha256
from pathlib import Path

def main(db_socket, signal_dir):
    def sql(statement, user="root"):
        args = [os.environ["B"] + "/bin/mariadb", "--no-defaults", "--socket=" + db_socket, "-Ns", "nexus"]
        if user != "root":
            args = ["runuser", "-u", user, "--", *args]
        proc = subprocess.run(args, input=statement, text=True, capture_output=True)
        assert proc.returncode == 0, proc.stderr.splitlines()[-1:]
        return proc.stdout.strip()

    def wait(name):
        for _ in range(1200):
            if (signal_dir / name).exists():
                return
            time.sleep(.1)
        raise TimeoutError(name)

    wait("start")
    cid, lease = str(uuid.uuid4()), str(uuid.uuid4())
    pin = sha256(b"isolated account observation").hexdigest()
    sql("CALL owner_create_project(UUID(),'Terminal fixture')","nobody")
    project, project_thread = sql("SELECT p.id,t.id FROM project p JOIN owner_thread t ON t.project_id=p.id WHERE p.display_name='Terminal fixture'").split()
    first = sql("SELECT id FROM owner_thread WHERE thread_key='first'")
    sql(f"CALL readiness_personal_transition('claude','subscription','claude_manager_terminal','{cid}')","nobody")
    sql(f"CALL readiness_local_report('claude','subscription','claude_manager_terminal','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)","nobody")
    for attempt in range(5):
        try:
            sql(f"START TRANSACTION; CALL owner_manager_thread('claude','subscription','claude_manager_terminal','{cid}',NULL,NULL); COMMIT","nobody")
            break
        except AssertionError as exc:
            if "1213" not in str(exc) or attempt==4:
                raise
            time.sleep(.15)
    aid = sql(f"SELECT agent_id FROM readiness_connection WHERE connection_id='{cid}'")
    sql(f"""INSERT INTO manager_export_policy VALUES({project},'fixture',task_now()+INTERVAL 1 HOUR);
        INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until) VALUES({first},{project},'fixture',task_now()+INTERVAL 1 HOUR);

        INSERT INTO task_agent_scope VALUES({aid},{project_thread});
        UPDATE agent SET trust_level_code='D2' WHERE id={aid};
        INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('daemon',{aid},task_now()-INTERVAL 1 MINUTE);
        CREATE USER IF NOT EXISTS daemon@localhost IDENTIFIED VIA unix_socket;
        INSERT INTO mcp_terminal_account VALUES('{cid}','daemon',NULL,task_now()+INTERVAL 1 HOUR);""")
    sql(f"CALL owner_edit_project_manager({project},'{cid}',0,1)", "nobody")
    for proc in ("mcp_terminal_confirm_offer","mcp_terminal_offer","mcp_terminal_launch_scope","mcp_lease_attach"):
        sql(f"GRANT EXECUTE ON PROCEDURE nexus.{proc} TO daemon@localhost")
    offer = sql("CALL mcp_terminal_offer()", "daemon").split("\t")
    assert len(offer)==5 and offer[0]==cid and offer[3]==project, offer
    _,thread,epoch,_,_ = offer
    def confirm(proj, account):
        return sql(f"CALL mcp_terminal_confirm_offer('{cid}',{thread},{epoch},{proj},'{account}')","daemon")
    assert confirm(int(project)+1,pin)=="0"
    assert confirm(project,pin)=="1"
    assert confirm(project,"0"*64)=="0"
    def visible():
        return sql(f"CALL owner_first_terminal_scope({first})","nobody")
    assert visible()==""
    sql(f"CALL mcp_terminal_launch_scope('{lease}','{pin}')","daemon")
    assert visible()==""
    sql(f"CALL mcp_lease_attach('{lease}',{thread},'{cid}',{epoch})","daemon")
    assert visible()==cid
    sql("CALL owner_create_project(UUID(),'Other terminal fixture')","nobody")
    other = sql("SELECT id FROM project WHERE display_name='Other terminal fixture'")
    for mutation in [
        f"UPDATE manager_pair_scope SET project_id={other} WHERE thread_id={first}",
        f"UPDATE mcp_terminal_confirmed_project SET project_id={other} WHERE connection_id='{cid}'",

        f"UPDATE project_member SET source='fixture' WHERE project_id={project} AND agent_id={aid}",
        f"UPDATE mcp_terminal_account SET valid_until=task_now()-INTERVAL 1 SECOND WHERE connection_id='{cid}'",
        f"UPDATE mcp_launch_lease SET seen_at=task_now()-INTERVAL 9 HOUR WHERE lease_uuid='{lease}'",
        f"UPDATE mcp_launch_lease SET generation=generation+1 WHERE lease_uuid='{lease}'",
        f"UPDATE mcp_terminal_account SET account_pin=SHA2('different synthetic account',256) WHERE connection_id='{cid}'",
        f"UPDATE manager_pair_scope SET valid_until=task_now()-INTERVAL 1 SECOND WHERE thread_id={first}",
        f"UPDATE mcp_terminal_confirmed_project SET epoch=epoch+1 WHERE connection_id='{cid}'",
        f"INSERT INTO mcp_launch_lease SELECT UUID(),login_name,agent_id,seat_id,connection_id,generation,thread_id,epoch,state,issued_at,attach_by,attached_at,seen_at,ended_at,end_reason,superseded_by FROM mcp_launch_lease WHERE lease_uuid='{lease}'",
    ]:
        assert sql("START TRANSACTION;"+mutation+";SELECT COUNT(*) FROM owner_first_terminal_address;ROLLBACK")=="0",mutation
    assert visible()==cid
    subprocess.run(["runuser","-u","nobody","--","touch",str(signal_dir/"ready")],check=True)
    wait("revoke")
    sql(f"UPDATE mcp_terminal_account SET valid_until=task_now() WHERE connection_id='{cid}'")
    assert visible()==""
    # A fresh authenticated generation of the same provider has not received the old nomination.
    new_cid=str(uuid.uuid4())
    sql(f"CALL readiness_personal_transition('claude','subscription','claude_manager_terminal','{new_cid}')","nobody")
    sql(f"CALL readiness_local_report('claude','subscription','claude_manager_terminal','{new_cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)","nobody")
    assert sql(f"SELECT COUNT(*) FROM readiness_selected WHERE connection_id='{new_cid}'")=="1"
    assert visible()==""
    subprocess.run(["runuser","-u","nobody","--","touch",str(signal_dir/"revoked")],check=True)
    print("PASS personal confirmation, selected account, lease attached, expiry/rotation/ambiguous lease rejected")
if __name__ == "__main__":
    main(sys.argv[1],Path(sys.argv[2]))

