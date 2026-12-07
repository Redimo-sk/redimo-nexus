# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Use the private MariaDB of test-manager-bootstrap.sh; exercise MCP stdio as distinct Unix accounts."""
import contextlib
import json
from pathlib import Path
import select
import subprocess
import sys
import uuid
import pymysql

prefix, socket = sys.argv[1:3] if len(sys.argv) >= 3 else ("", "")
root = Path(__file__).resolve().parents[1]


def sql(query, user="root", success=True, expected_error=None):
    command = [prefix + "/bin/mariadb", "--no-defaults", "--batch", "--skip-column-names",
               "--socket", socket, "--user", user, "nexus", "-e", query]
    if user != "root":
        command = ["runuser", "-u", user, "--", *command]
    result = subprocess.run(command, capture_output=True, text=True, timeout=12)
    if success:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        if expected_error:
            assert expected_error in result.stderr, result.stderr
    return result.stdout.strip()


def setup(user, *, canonical=False):
    sid, cid = str(uuid.uuid4()), str(uuid.uuid4())
    sql(f"""
    CREATE USER {user}@localhost IDENTIFIED VIA unix_socket;
    GRANT EXECUTE ON PROCEDURE nexus.bridge_read TO {user}@localhost;
    GRANT EXECUTE ON PROCEDURE nexus.bridge_ack TO {user}@localhost;
    GRANT EXECUTE ON PROCEDURE nexus.bridge_reply TO {user}@localhost;
    SET @p=(SELECT id FROM provider WHERE provider_key='grok'), @o=(SELECT id FROM person WHERE person_key='foundation-owner');
    INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,created_by)
      VALUES('{user}',@p,'fixture','fixture','usage','fixture','fixture','fixture');
    SET @sub=LAST_INSERT_ID();
    INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,created_by)
      VALUES(@p,'{user}','api_worker','allowed','https://example.invalid',UTC_TIMESTAMP(),'fixture','fixture');
    INSERT INTO seat(seat_key,subscription_id,provider_id,product,allowed_rule_id,status,source,owner_person_id,created_by)
      VALUES('{user}',@sub,@p,'fixture',LAST_INSERT_ID(),'active','fixture',@o,'fixture');
    SET @s=LAST_INSERT_ID();
    INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,status,trust_level_code,source,owner_person_id,created_by)
      VALUES('{user}','fixture','worker','xai',@s,'active','D2','fixture',@o,'fixture');
    SET @a=LAST_INSERT_ID();
    INSERT INTO app_client(device_id,product,agent_id,signed_in_seat_id,auth_state,source,owner_person_id,created_by)
      SELECT id,'fixture',@a,@s,'signed_in','fixture',@o,'fixture' FROM device WHERE device_key='synthetic-test-device';
    INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows)
      VALUES('{cid}',@a,@s,LAST_INSERT_ID(),'{user}','subscription','fixture','weekly');
    INSERT INTO readiness_selected VALUES(@a,'{cid}');
    INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by)
      VALUES('{user}','fixture','active','fixture',@o,'fixture');
    SET @project=LAST_INSERT_ID();
    INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
      VALUES(@project,@a,'developer','fixture','fixture');
    INSERT INTO owner_thread(thread_key,owner_id,project_id,title) VALUES('{user}',@o,{'NULL' if canonical else '@project'},'test');
    SET @th=LAST_INSERT_ID();
    {"CALL owner_canonical_project_thread_bind(@th,@project,'grok');" if canonical else ""}
    INSERT INTO task_agent_scope VALUES(@a,@th);
    INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('{user}',@a,task_now());
    INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until,canonical_generation,canonical_scope_epoch)
      SELECT '{sid}','{user}',@a,c.connection_id,c.generation,@project,@th,task_now()+INTERVAL 1 HOUR,v.generation,v.scope_epoch
      FROM readiness_connection c LEFT JOIN owner_canonical_project_thread v ON v.thread_id=@th AND v.project_id=@project AND v.owner_id=@o
      WHERE c.connection_id='{cid}';
    """)
    return user, sid, cid


def message(route, text):
    user, sid, cid = route
    return sql(f"""
    SET @t=(SELECT id FROM owner_thread WHERE thread_key='{user}');
    INSERT INTO owner_message(thread_id,request_id,body) VALUES(@t,UUID(),'{text}');
    SET @m=LAST_INSERT_ID(),@prov=(SELECT id FROM provider WHERE provider_key='grok');
    INSERT INTO owner_message_recipient VALUES(@m,@prov);
    INSERT INTO task(idempotency_key,title,thread_id,message_id,project_id,origin,created_by_ref,state,
      assigned_agent_id,recipient_provider_id,lease_login,lease_session,lease_epoch,attempt_no,lease_expires_at,created_at,updated_at)
    SELECT UUID(),'fixture',@t,@m,project_id,'owner','fixture','claimed',agent_id,@prov,'{user}@localhost','{sid}',1,1,
      task_now()+INTERVAL 1 HOUR,task_now(),task_now() FROM bridge_work_session WHERE session_id='{sid}';
    SELECT @m;
    """)


def permit_sql(route, mid):
    _, sid, _ = route
    return f"""INSERT INTO bridge_manual_delivery(session_id,message_id,task_id,attempt_no,lease_epoch,source_sha,export_text,export_sha,approval_ref,valid_until)
      SELECT '{sid}',m.id,t.id,t.attempt_no,t.lease_epoch,SHA2(m.body,256),CONCAT('approved: ',m.body),SHA2(CONCAT('approved: ',m.body),256),UUID(),task_now()+INTERVAL 1 HOUR
      FROM owner_message m JOIN task t ON t.message_id=m.id WHERE m.id={int(mid)}"""


def permit(route, mid):
    sql(permit_sql(route, mid))


@contextlib.contextmanager
def client(route, *, enroll):
    user, sid, cid = route
    command = ["runuser", "-u", user, "--", "env", "NEXUS_LEASE_SESSION=" + sid,
               "PYTHONPATH=" + str(root / "foundation") + ":" + prefix + "/lib/python3/dist-packages",
               sys.executable, "-B", str(root / "foundation/addressed_message_bridge.py"),
               "--socket", socket, "--connection-id", cid]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
        assert select.select([p.stderr],[],[],8)[0], "no handshake on the local launcher's pipe"
        label, number, incarnation = p.stderr.readline().split()
        assert label == "bridge_peer" and str(uuid.UUID(incarnation)) == incarnation
        if enroll:
            # This trusted test issuer launched this child from its own approved session.
            # It verifies the DB principal and that this exact live connection owns the lock.
            peer = int(number)
            sql(f"""INSERT INTO bridge_live_peer(session_id,peer_connection_id,peer_incarnation)
              SELECT g.session_id,pl.ID,'{incarnation}' FROM bridge_work_session g
              JOIN information_schema.PROCESSLIST pl ON pl.ID={peer} AND BINARY pl.USER=BINARY g.login_name
              WHERE g.session_id='{sid}' AND g.ended_at IS NULL AND g.valid_until>task_now()
                AND IS_USED_LOCK('nexus.bridge.{incarnation}')=pl.ID""")
            assert sql(f"SELECT COUNT(*) FROM bridge_live_peer WHERE session_id='{sid}' AND peer_connection_id={peer}")== "1"
        counter = 0
        def request(method, params):
            nonlocal counter
            counter += 1
            p.stdin.write(json.dumps(dict(jsonrpc="2.0",id=counter,method=method,params=params))+"\n")
            p.stdin.flush()
            assert select.select([p.stdout],[],[],12)[0], "no MCP response"
            row = json.loads(p.stdout.readline())
            assert row["id"] == counter
            return row["result"]
        def call(name, body, error=None):
            raw = request("tools/call", {"name":name,"arguments":{"connection_id":cid,**body}})
            result = json.loads(raw["content"][0]["text"])
            if error:
                assert raw.get("isError") and result["error"] == error, result
            else:
                assert not raw.get("isError"), result
            return result
        def duplicates(name, data):
            nonlocal counter
            params = {"name": name, "arguments": {"connection_id": cid, **data}}
            expected = {counter + 1, counter + 2}
            for req_id in sorted(expected):
                p.stdin.write(json.dumps(dict(jsonrpc="2.0",id=req_id,method="tools/call",params=params))+"\n")
            counter += 2
            p.stdin.flush()
            responses = {}
            for _ in range(2):
                response = json.loads(p.stdout.readline())
                assert not response["result"].get("isError"), response
                responses[response["id"]] = json.loads(response["result"]["content"][0]["text"])
            assert set(responses) == expected
            left, right = responses.values()
            assert left == right
            return left
        call.duplicates = duplicates
        try:
            request("initialize", {"protocolVersion":"2025-06-18"})
            assert [x["name"] for x in request("tools/list", {})["tools"]] == ["bridge_read","bridge_ack","bridge_reply"]
            yield call
        finally:
            p.stdin.close()
            p.wait(timeout=8)


def main():
    assert sql("SELECT sha256 FROM schema_migration WHERE unit_id='0061' AND file_name='canonical-project-thread.sql'") == "3754341a6a40e301f84613b27ff509db996ddf6e1875ae9036b1e53bd65fa63e"
    a, b = setup("daemon"), setup("bin", canonical=True)
    assert sql("SELECT COUNT(*) FROM owner_canonical_project_thread live JOIN owner_thread th ON th.id=live.thread_id WHERE th.project_id IS NULL AND th.thread_key='bin'") == "1"
    a1, a2, never = [message(a,x) for x in ("lower id approved later","first delivery","unapproved")]
    b1 = message(b,"other project")
    permit(a,a2)
    permit(b,b1)
    initial = {"after_id":"0"}
    with client(a,enroll=True) as ca, client(b,enroll=True) as cb:
        key = {"session_id":a[1],"message_id":a2}
        ca("bridge_ack",key,"bridge_unavailable")
        assert cb("bridge_read",initial)["message"]["text"] == "approved: other project"
        first = ca("bridge_read",initial)
        assert first["message"] == {"message_id":a2,"text":"approved: first delivery"}
        assert ca("bridge_read",initial) == first
        assert ca("bridge_read",{"after_id":first["after_id"]})["message"] is None
        ca("bridge_reply",{**key,"text":"before ACK"},"bridge_unavailable")
        ack = ca.duplicates("bridge_ack",key)
        assert ack["state"] == "received" and ca("bridge_ack",key) == ack
        reply = ca.duplicates("bridge_reply",{**key,"text":"answer"})
        assert reply["state"] == "answered" and ca("bridge_reply",{**key,"text":"answer"}) == reply
        assert ca("bridge_ack",key) == ack
        ca("bridge_reply",{**key,"text":"changed"},"bridge_reply_conflict")
        ca("bridge_ack",{**key,"message_id":never},"bridge_unavailable")
        cb("bridge_ack",{"session_id":b[1],"message_id":a2},"bridge_unavailable")
        cb("bridge_read",{"after_id":first["after_id"]},"bridge_cursor_invalid")
        ca("bridge_read",{**initial,"connection_id":b[2]},"bridge_unavailable")
        for login in (a[0],b[0]):
            sql(f"CALL bridge_read('{a[1]}','{a[2]}',0)",login,False,"bridge_unavailable")
        with client(a,enroll=False) as same_login:
            same_login("bridge_read",initial,"bridge_unavailable")
            same_login("bridge_read",{"after_id":first["after_id"]},"bridge_unavailable")
            same_login("bridge_ack",key,"bridge_unavailable")
        with client((a[0],str(uuid.uuid4()),a[2]),enroll=False) as no_grant:
            no_grant("bridge_read",initial,"bridge_unavailable")
        sql("DELETE FROM bridge_live_peer",a[0],False)
        sql("SELECT * FROM owner_message", a[0], False)
        sql("UPDATE bridge_work_session SET ended_at=NULL", a[0], False)
        permit(a,a1)
        late = ca("bridge_read",{"after_id":first["after_id"]})
        assert late["message"] == {"message_id":a1,"text":"approved: lower id approved later"}
        # A second approval cannot commit and become visible ahead of an earlier uncommitted position.
        newer, older = message(a,"write lock holder"), message(a,"second approval")
        conn = pymysql.connect(unix_socket=socket,user="root",database="nexus",autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute(permit_sql(a,newer))
                sql("SET SESSION innodb_lock_wait_timeout=1;"+permit_sql(a,older),success=False,expected_error="ERROR 1205")
                conn.commit()
            permit(a,older)
        finally:
            conn.close()
        locked = ca("bridge_read",{"after_id":late["after_id"]})
        assert locked["message"]["message_id"] == newer
        unlocked = ca("bridge_read",{"after_id":locked["after_id"]})
        assert unlocked["message"]["message_id"] == older
        # Even a misbound permit from the test issuer cannot override the live task, project or thread.
        permit(a,b1)
        ca("bridge_read",{"after_id":unlocked["after_id"]},"bridge_unavailable")
        assert sql(f"SELECT offered_at IS NULL FROM bridge_manual_delivery WHERE session_id='{a[1]}' AND message_id={b1}") == "1"
        for update,undo in (
          ("lease_epoch=2","lease_epoch=1"), ("attempt_no=2","attempt_no=1"),
          ("lease_session=UUID()",f"lease_session='{a[1]}'"), ("lease_expires_at=task_now()-INTERVAL 1 SECOND","lease_expires_at=task_now()+INTERVAL 1 HOUR")):
            sql(f"UPDATE task SET {update} WHERE message_id={a2}")
            ca("bridge_read",initial,"bridge_unavailable")
            ca("bridge_ack",key,"bridge_unavailable")
            sql(f"UPDATE task SET {undo} WHERE message_id={a2}")
        sql(f"INSERT INTO owner_message_upload(message_id,position,name,content) VALUES({a2},0,'fixture','test')")
        ca("bridge_read",initial,"bridge_unavailable")
        sql(f"DELETE FROM owner_message_upload WHERE message_id={a2}")
        sql(f"UPDATE owner_message SET body='changed' WHERE id={a2}")
        ca("bridge_read",initial,"bridge_unavailable")
        sql(f"UPDATE owner_message SET body='first delivery' WHERE id={a2}")
        sql(f"UPDATE project_member pm JOIN bridge_work_session g ON g.project_id=pm.project_id AND pm.agent_id=g.agent_id SET pm.is_active=0 WHERE g.session_id='{a[1]}'")
        ca("bridge_ack",key,"bridge_unavailable")
        sql(f"UPDATE project_member pm JOIN bridge_work_session g ON g.project_id=pm.project_id AND pm.agent_id=g.agent_id SET pm.is_active=1 WHERE g.session_id='{a[1]}'")
        sql(f"""SET @other=UUID();INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows)
          SELECT @other,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows FROM readiness_connection WHERE connection_id='{a[2]}';
          UPDATE readiness_selected SET connection_id=@other WHERE connection_id='{a[2]}'""")
        ca("bridge_read",initial,"bridge_unavailable")
        ca("bridge_reply",{**key,"text":"answer"},"bridge_unavailable")
        assert cb("bridge_read",initial)["message"]["message_id"] == b1
        bkey = {"session_id":b[1],"message_id":b1}
        assert cb("bridge_ack",bkey)["state"] == "received"
        assert cb("bridge_reply",{**bkey,"text":"original scope answer"})["state"] == "answered"
        # An authorization scoped to a permanent generation cannot follow its replacement.
        oldgen, epoch = sql("SELECT generation,scope_epoch FROM owner_canonical_project_thread").split()
        sql(f"CALL owner_canonical_project_thread_rotate({int(oldgen)},NULL)")
        newgen, newepoch = sql("SELECT generation,scope_epoch FROM owner_canonical_project_thread").split()
        assert oldgen != newgen and epoch != newepoch
        cb("bridge_read",initial,"bridge_unavailable")
        cb("bridge_ack",bkey,"bridge_unavailable")
        cb("bridge_reply",{**bkey,"text":"original scope answer"},"bridge_unavailable")
        sql(f"UPDATE bridge_work_session SET canonical_generation={int(newgen)},canonical_scope_epoch='{newepoch}' WHERE session_id='{b[1]}'",
            success=False,expected_error="bridge_session_immutable")
        # Same connection and same local login, new independently registered session. Old approvals stay closed.
        replacement = str(uuid.uuid4())
        sql(f"""START TRANSACTION; UPDATE bridge_work_session SET ended_at=task_now() WHERE session_id='{b[1]}';
          INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until,canonical_generation,canonical_scope_epoch)
          SELECT '{replacement}',login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until,{int(newgen)},'{newepoch}'
          FROM bridge_work_session WHERE session_id='{b[1]}'; COMMIT""")
        cb("bridge_read",initial,"bridge_unavailable")
        cb("bridge_ack",{"session_id":b[1],"message_id":b1},"bridge_unavailable")
        with client((b[0],replacement,b[2]),enroll=True) as fresh:
            assert fresh("bridge_read",initial)["message"] is None
            fresh("bridge_ack",{"session_id":replacement,"message_id":b1},"bridge_unavailable")
            authorized = (b[0],replacement,b[2])
            new_mid = message(authorized,"new authorized scope")
            permit(authorized,new_mid)
            assert fresh("bridge_read",initial)["message"] == {"message_id":new_mid,"text":"approved: new authorized scope"}
            nk = {"session_id":replacement,"message_id":new_mid}
            assert fresh("bridge_ack",nk)["state"] == "received"
            assert fresh("bridge_reply",{**nk,"text":"new answer"})["state"] == "answered"
            # A revoked worker cannot borrow the replacement's public UUID or physical metadata.
            sql(f"CALL bridge_read('{replacement}','{b[2]}',0)",b[0],False,"bridge_unavailable")
            sql(f"DELETE FROM bridge_live_peer WHERE session_id='{replacement}'")
            fresh("bridge_read",initial,"bridge_unavailable")
    assert sql("SELECT COUNT(*) FROM bridge_manual_delivery WHERE acknowledged_at IS NOT NULL AND answered_at IS NOT NULL")=="3"
    print("PASS: real MariaDB + MCP stdio, released 0061, ordinary and canonical threads, three manual operations, two Unix principals, rotation and independent reauthorization.")

if __name__ == "__main__":
    main()
