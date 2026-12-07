# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The provider link against the real addressed message bridge and a disposable MariaDB.

Run by test-manager-bootstrap.sh in the case provider-bridge-live: unit 0064 is applied and the
independent registrar is simulated only in that isolated DB (as for addressed-message-bridge):
    python3 -B tools/test_provider_bridge_live.py "$B" "$D/db.sock"
The bridge runs as its own Unix account (runuser), the link runs a synthetic Grok application.
"""
from dataclasses import replace
import faulthandler
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "foundation"))
sys.path.insert(0, str(root / "tools"))
import bridge_link  # noqa: E402
from provider_application import Connection, ProviderApplication  # noqa: E402
from provider_bridge import ProviderLink  # noqa: E402
from provider_bridge_catalog import PROVIDERS  # noqa: E402
from test_provider_bridge import FIXTURE  # noqa: E402

prefix, socket = sys.argv[1:]
USER = "news"            # a system account no other bootstrap test uses (daemon and bin are taken)


def sql(query):
    result = subprocess.run([prefix + "/bin/mariadb", "--no-defaults", "--batch", "--skip-column-names",
                             "--socket", socket, "--user", "root", "nexus", "-e", query],
                            capture_output=True, text=True, timeout=12)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def setup():
    sid, cid = str(uuid.uuid4()), str(uuid.uuid4())
    sql(f"""
    CREATE USER {USER}@localhost IDENTIFIED VIA unix_socket;
    GRANT EXECUTE ON PROCEDURE nexus.bridge_read TO {USER}@localhost;
    GRANT EXECUTE ON PROCEDURE nexus.bridge_ack TO {USER}@localhost;
    GRANT EXECUTE ON PROCEDURE nexus.bridge_reply TO {USER}@localhost;
    SET @p=(SELECT id FROM provider WHERE provider_key='grok'), @o=(SELECT id FROM person WHERE person_key='foundation-owner');
    INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,created_by)
      VALUES('{USER}',@p,'fixture','fixture','usage','fixture','fixture','fixture');
    SET @sub=LAST_INSERT_ID();
    INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,created_by)
      VALUES(@p,'{USER}','api_worker','allowed','https://example.invalid',UTC_TIMESTAMP(),'fixture','fixture');
    INSERT INTO seat(seat_key,subscription_id,provider_id,product,allowed_rule_id,status,source,owner_person_id,created_by)
      VALUES('{USER}',@sub,@p,'fixture',LAST_INSERT_ID(),'active','fixture',@o,'fixture');
    SET @s=LAST_INSERT_ID();
    INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,status,trust_level_code,source,owner_person_id,created_by)
      VALUES('{USER}','fixture','worker','xai',@s,'active','D2','fixture',@o,'fixture');
    SET @a=LAST_INSERT_ID();
    INSERT INTO app_client(device_id,product,agent_id,signed_in_seat_id,auth_state,source,owner_person_id,created_by)
      SELECT id,'fixture',@a,@s,'signed_in','fixture',@o,'fixture' FROM device WHERE device_key='synthetic-test-device';
    INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows)
      VALUES('{cid}',@a,@s,LAST_INSERT_ID(),'{USER}','subscription','fixture','weekly');
    INSERT INTO readiness_selected VALUES(@a,'{cid}');
    INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by)
      VALUES('{USER}','fixture','active','fixture',@o,'fixture');
    SET @project=LAST_INSERT_ID();
    INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
      VALUES(@project,@a,'developer','fixture','fixture');
    INSERT INTO owner_thread(thread_key,owner_id,project_id,title) VALUES('{USER}',@o,@project,'test');
    SET @th=LAST_INSERT_ID();
    INSERT INTO task_agent_scope VALUES(@a,@th);
    INSERT INTO task_agent_binding(login_name,agent_id,valid_from) VALUES('{USER}',@a,task_now());
    INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,valid_until,canonical_generation,canonical_scope_epoch)
      SELECT '{sid}','{USER}',@a,c.connection_id,c.generation,@project,@th,task_now()+INTERVAL 1 HOUR,NULL,NULL
      FROM readiness_connection c WHERE c.connection_id='{cid}';
    """)
    return sid, cid


def message(sid, text):
    return sql(f"""
    SET @t=(SELECT id FROM owner_thread WHERE thread_key='{USER}');
    INSERT INTO owner_message(thread_id,request_id,body) VALUES(@t,UUID(),'{text}');
    SET @m=LAST_INSERT_ID(),@prov=(SELECT id FROM provider WHERE provider_key='grok');
    INSERT INTO owner_message_recipient VALUES(@m,@prov);
    INSERT INTO task(idempotency_key,title,thread_id,message_id,project_id,origin,created_by_ref,state,
      assigned_agent_id,recipient_provider_id,lease_login,lease_session,lease_epoch,attempt_no,lease_expires_at,created_at,updated_at)
    SELECT UUID(),'fixture',@t,@m,project_id,'owner','fixture','claimed',agent_id,@prov,'{USER}@localhost','{sid}',1,1,
      task_now()+INTERVAL 1 HOUR,task_now(),task_now() FROM bridge_work_session WHERE session_id='{sid}';
    SELECT @m;
    """)


def permit(sid, mid):
    """The owner approves the exported text; the bridge delivers export_text, not the raw body."""
    sql(f"""INSERT INTO bridge_manual_delivery(session_id,message_id,task_id,attempt_no,lease_epoch,source_sha,export_text,export_sha,approval_ref,valid_until)
      SELECT '{sid}',m.id,t.id,t.attempt_no,t.lease_epoch,SHA2(m.body,256),CONCAT('approved: ',m.body),
        SHA2(CONCAT('approved: ',m.body),256),UUID(),task_now()+INTERVAL 1 HOUR
      FROM owner_message m JOIN task t ON t.message_id=m.id WHERE m.id={int(mid)}""")


def open_bridge(sid, cid):
    """The launcher: start the bridge as the session's Unix account; the simulated registrar enrols its peer.

    In production only the independent registrar (bridge_register_local) may do this step.
    """
    argv = ["runuser", "-u", USER, "--", "env", "NEXUS_LEASE_SESSION=" + sid,
            "PYTHONPATH=" + str(root / "foundation") + ":" + prefix + "/lib/python3/dist-packages",
            sys.executable, "-B", str(root / "foundation/addressed_message_bridge.py"),
            "--socket", socket, "--connection-id", cid]
    bridge = bridge_link.BridgeStdio(argv, {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}, sid, cid, timeout=20)
    peer, incarnation = int(bridge.peer["db_connection"]), bridge.peer["incarnation"]
    assert str(uuid.UUID(incarnation)) == incarnation
    sql(f"DELETE FROM bridge_live_peer WHERE session_id='{sid}'")        # the previous process has ended
    sql(f"""INSERT INTO bridge_live_peer(session_id,peer_connection_id,peer_incarnation)
      SELECT g.session_id,pl.ID,'{incarnation}' FROM bridge_work_session g
      JOIN information_schema.PROCESSLIST pl ON pl.ID={peer} AND BINARY pl.USER=BINARY g.login_name
      WHERE g.session_id='{sid}' AND g.ended_at IS NULL AND g.valid_until>task_now()
        AND IS_USED_LOCK('nexus.bridge.{incarnation}')=pl.ID""")
    assert sql(f"SELECT COUNT(*) FROM bridge_live_peer WHERE session_id='{sid}' AND peer_connection_id={peer}") == "1"
    return bridge


def main():
    faulthandler.dump_traceback_later(240, exit=True)       # a hang shows where it waits
    print("live: setup", flush=True)
    sid, cid = setup()
    with tempfile.TemporaryDirectory(dir="/var/tmp") as work:
        owner_state = Path(work) / "owner"
        owner_state.mkdir(mode=0o700)
        binary = Path(work) / "fixture-cli"
        binary.write_text(f"#!{sys.executable}\n" + FIXTURE, encoding="utf-8")
        binary.chmod(0o700)
        provider = replace(PROVIDERS["grok"], binary=binary, available=lambda: True)

        def application():
            return ProviderApplication(provider, Connection(cid, "grok", "subscription", 1, "K1"), owner_state)

        events = []
        first, never = message(sid, "first question"), message(sid, "not approved")
        permit(sid, first)
        bridge = open_bridge(sid, cid)
        print("live: bridge registered", flush=True)
        try:
            link = ProviderLink(bridge, application(), log=lambda e, **f: events.append((e, f)))
            assert link.run_once() == 1, events
            print("live: first message answered", flush=True)
            bridge.reply(first, "Answer approved: first question")         # the stored answer is ours (export_text)
            try:
                bridge.reply(first, "a different text")
                raise AssertionError("a different reply was accepted")
            except bridge_link.BridgeError as err:
                assert err.code == "bridge_reply_conflict", err.code
            assert link.run_once() == 0                                     # unapproved message stays
            second = message(sid, "second question")
            permit(sid, second)
            assert link.run_once() == 1
            bridge.reply(second, "Answer approved: second question")
        finally:
            bridge.close()
        bridge = open_bridge(sid, cid)                                      # restart of the launcher
        try:
            assert ProviderLink(bridge, application()).run_once() == 0      # nothing answered twice
        finally:
            bridge.close()
        invocations = (application().profile / "invocations").read_text().splitlines()
        assert [line.rsplit('"', 2)[-2] for line in invocations] == ["approved: first question", "approved: second question"], invocations
        assert all("question" not in repr(fields) for _, fields in events), events
        assert int(never) > 0
    print("PASS: provider link over the real bridge: approved messages answered once, conflict kept, "
          "unapproved message not delivered, cursor survives a launcher restart.")


if __name__ == "__main__":
    main()
