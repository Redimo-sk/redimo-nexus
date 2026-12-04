# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Pending candidate in a disposable MariaDB only. No account or network calls."""
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))


def client(socket, main, cid, mid, timeout_mid):
    import manager_message
    from maria_owner import OwnerStore
    from owner_setup import SetupConflict
    calls = []

    def require(thread, provider, mode, method, ready, expected):
        assert (thread, provider, mode, method, expected) == (main, "codex", "subscription", "chatgpt", cid)

    def wire(text, mode, home, model, *, single_attempt):
        assert single_attempt and text == "Reviewed public text"
        calls.append(text)
        if len(calls) > 1:
            raise TimeoutError()
        return "Synthetic response"

    api = SimpleNamespace(store=OwnerStore(socket), dispatch=SimpleNamespace(require=require), ready=lambda *args: True)
    def request(message, **fields):
        return manager_message.handle(api, {"thread":main,"message":message,"action":"preview",**fields})

    def deny(expected, message, **fields):
        try:
            request(message, **fields)
        except SetupConflict as exc:
            assert str(exc) == expected
        else:
            raise AssertionError(expected)

    deny("manager_pair_export_unavailable", mid, target_connection_id=cid)
    target_request = {"thread": main, "message": mid, "action": "team_targets"}
    def targets(message, **overrides):
        return manager_message.handle(api, dict(target_request, message=message, **overrides))["targets"]

    assert targets(mid) == []
    try:
        targets(mid, thread=main + 9999)
    except SetupConflict as exc:
        assert str(exc) == "message_unavailable"
    else:
        raise AssertionError("different conversation")
    api.pair_export_enabled = True
    assert targets(mid) == [{"provider": "codex", "connection_id": cid, "state": "review"}]
    assert calls == []
    with patch("codex_adapter.ready", return_value=True), patch("codex_adapter._run_plan", wire):
        assert request(mid)["state"] == "saved_local"
        for message in (mid, timeout_mid):
            pre = request(message, target_connection_id=cid)
            assert pre["preview"] == "Reviewed public text" and pre["recipients"] == "claude,codex"
            assert request(message, target_connection_id=str(uuid.uuid4()))["state"] == "saved_local"
            send = dict(action="send", target_connection_id=cid, connection_id=cid, digest=pre["digest"],
                        confirm=True, accept_charges=False)
            deny("manager_export_review_changed", message, **dict(send, digest="0"*64))
            deny("manager_export_review_changed", message, **dict(send, connection_id=str(uuid.uuid4())))
            sent = request(message, **send)
            assert sent["state"] == ("sent" if message==mid else "uncertain")
            assert sent["connection_id"] == cid
            assert targets(message) == [{"provider": "codex", "connection_id": cid, "state": sent["state"]}]
            # A new owner-store connection after losing the previous response may only read the effect.
            api.store = OwnerStore(socket)
            assert request(message, **send) == sent
        assert calls == ["Reviewed public text"] * 2


def seeded(local, socket, env, private, cid):
    import test_manager_message
    test_manager_message.seeded(local, socket, env, private, cid)
    main = int(local("nobody", "SELECT id FROM owner_console_threads WHERE thread_key='first'").stdout)
    pid = int(local("root","SELECT project_id FROM manager_export_policy").stdout)
    unit = (ROOT / "tools/pending-migrations/manager-pair-export.sql").read_text().rstrip(";\n")
    for _ in range(2):
        local("root", unit)
    other = str(uuid.uuid4())
    assert local("nobody", f"CALL readiness_personal_transition('claude','api','fixture','{other}')").stdout.strip()=="1"
    local("nobody", f"CALL readiness_local_report('claude','api','fixture','{other}',UTC_TIMESTAMP(3),1,'ready','official_api',NULL,NULL)")
    local("nobody", f"CALL owner_manager_thread('claude','api','fixture','{other}',NULL,NULL)")
    local("root", f"""INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
                      SELECT {pid},agent_id,'lead','fixture','fixture' FROM readiness_connection WHERE connection_id='{other}'""")
    def post(files="[]", recipients='["codex","claude"]'):
        stmt = f"""CALL owner_post_addressed({main},UUID(),'Private synthetic input','{files}',
                    '{recipients}','{recipients}')"""
        return int(local("nobody",stmt).stdout)
    historical = post()
    scope = f"INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until) VALUES({main},{pid},'fixture-policy-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR)"
    assert local("nobody",scope,False).returncode
    local("root", scope)
    local("root", f"INSERT INTO manager_export_reporter_scope VALUES({pid},'{cid}','bin')")
    ids=[post(),post(),post(),post('[{"name":"fixture.txt","data":"QUJD"}]')]
    def review(mid, user="bin", expiry="UTC_TIMESTAMP()+INTERVAL 15 MINUTE", digest="Private synthetic input", ok=True):
        stmt=f"CALL manager_review_pair_export({mid},'{cid}',{pid},'fixture-policy-1',SHA2('{digest}',256),'Reviewed public text',{expiry})"
        result=local(user,("SET ROLE nexus_manager_export_reporter;" if user=="bin" else "")+stmt,False)
        assert (result.returncode==0)==ok,(mid,result.stderr)
    review(historical,ok=False)
    review(ids[3],ok=False)
    review(ids[0],"nobody",ok=False)
    review(ids[0],digest="Different source",ok=False)
    review(ids[0],expiry="UTC_TIMESTAMP()-INTERVAL 1 MINUTE",ok=False)
    for mid in ids[:3]:
        review(mid)
    local("root",f"INSERT INTO manager_export_reporter_scope VALUES({pid},'{other}','bin')")
    # A legitimate second attestation belongs to its own pair. No Claude transport is enabled.
    local("bin",f"""SET ROLE nexus_manager_export_reporter;
         CALL manager_review_pair_export({ids[0]},'{other}',{pid},'fixture-policy-1',SHA2('Private synthetic input',256),
                                   'Different public text',UTC_TIMESTAMP()+INTERVAL 10 MINUTE)""")
    assert local("root",f"SELECT COUNT(*) FROM manager_pair_review WHERE message_id={ids[0]}").stdout.strip()=="2"
    assert local("nobody",f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={ids[0]}").stdout.strip()=="1"
    subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--client",str(socket),str(main),cid,
                    str(ids[0]),str(ids[1])],env=env,check=True)
    local("nobody", """CALL owner_change_setup_roster(UUID(),2,'managers','3','["codex","claude","qwen"]')""")
    triple = post(recipients='["codex","claude","qwen"]')
    review(triple)
    assert local("nobody",f"SELECT recipients FROM owner_manager_pair_candidate WHERE message={triple}").stdout.strip()=="claude,codex,qwen"
    view = f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={ids[2]}"
    assert local("nobody",view).stdout.strip()=="1"
    local("root",f"UPDATE project_member pm JOIN readiness_connection c ON c.agent_id=pm.agent_id SET pm.is_active=0 WHERE c.connection_id='{cid}' AND pm.project_id={pid}")
    assert local("nobody",view).stdout.strip()=="0"
    local("root",f"UPDATE project_member pm JOIN readiness_connection c ON c.agent_id=pm.agent_id SET pm.is_active=1 WHERE c.connection_id='{cid}' AND pm.project_id={pid}")
    local("root",f"UPDATE owner_message SET body='Changed synthetic source' WHERE id={ids[2]}")
    assert local("nobody",view).stdout.strip()=="0"
    local("root",f"UPDATE owner_message SET body='Private synthetic input' WHERE id={ids[2]}")
    assert local("nobody",view).stdout.strip()=="1"
    local("root","UPDATE manager_pair_review SET valid_until=UTC_TIMESTAMP()-INTERVAL 1 SECOND WHERE message_id="+str(ids[2]))
    assert local("nobody",view).stdout.strip()=="0"
    local("root",f"UPDATE manager_pair_review SET valid_until=UTC_TIMESTAMP()+INTERVAL 15 MINUTE WHERE message_id={ids[2]}")
    local("nobody",f"CALL owner_manager_thread('codex','subscription','chatgpt','{cid}',{private},UUID())")
    assert local("nobody",view).stdout.strip()=="0"
    fresh = post()
    review(fresh)
    assert local("nobody",f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={fresh}").stdout.strip()=="1"
    local("root",f"DELETE FROM manager_pair_scope WHERE thread_id={main}")
    local("root",scope)
    assert local("nobody",f"SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={fresh}").stdout.strip()=="0"
    assert local("nobody","SELECT COUNT(*) FROM manager_pair_effect").stdout.strip()=="2"
    print("PASS pair preview, independent approval, account/epoch isolation, expiry, no historical binding, attachment refusal, one effect and uncertain replay.")


if __name__ == "__main__":
    if sys.argv[1]=="--client":
        client(sys.argv[2],int(sys.argv[3]),sys.argv[4],int(sys.argv[5]),int(sys.argv[6]))
    else:
        import test_agent_readiness
        os.environ["NEXUS_QA_REGISTERED"]="1"   # test_manager_message.seeded needs a runner-installed database
        test_agent_readiness.run(Path(sys.argv[1]),personal_thread_check=seeded,registered=True)
