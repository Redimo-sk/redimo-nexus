# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Disposable MariaDB only. Run as the console OS account: python3 test-first-task.py DB_SOCKET."""
import json
from concurrent.futures import ThreadPoolExecutor
import multiprocessing
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import uuid
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from unittest.mock import patch


def server(db_socket, ticket_socket, port, calls, slow):
    from contextlib import ExitStack
    import claude_native
    import codex_adapter
    import nexus
    from manager_bootstrap import is_public_brief

    connected = False
    device = False
    def login():
        nonlocal device
        device=True
        return {'ready':True}
    def connect(key, model, *, api_consent=False):
        assert api_consent is True
        nonlocal connected
        assert key == "synthetic-local-fixture" and model == "claude-fixture"
        connected = True

    def disconnect():
        nonlocal connected
        connected = False

    def plan(prompt):
        assert device and is_public_brief(prompt)
        assert not any(token in prompt for token in ("SYNTHETIC_PRIVATE_MESSAGE","SYNTHETIC_PRIVATE_FILENAME",
                                                      "SYNTHETIC_PRIVATE_BYTES","SYNTHETIC_PRIVATE_HOST"))
        with calls.open("a") as out:
            out.write("delivered\n")
        if slow:
            time.sleep(60)
        return "Testovací plán. Ktorú agendu pripravíme ako prvú?"

    sys.argv = ["nexus", "--mariadb-socket", db_socket, "--owner-socket", str(ticket_socket),
                "--port", str(port)]
    with ExitStack() as stack:
        for name, value in {"available":lambda:True, "ready":lambda:connected,
                            "finish":connect, "disconnect":disconnect, "plan":plan}.items():
            stack.enter_context(patch.object(claude_native, name, value))
        for name,value in {
                "available":lambda:True,"ready":lambda mode:device and mode=='subscription',
                "login_state":lambda:'ready' if device else 'idle',"begin":login,
                "plan":lambda prompt,mode:plan(prompt),
                "read_subscription_windows":lambda:[{'window_key':key,'window_minutes':minutes,'used_percent':10,
                                                       'resets_at':int(time.time())+7200}
                                                      for key,minutes in [('primary',300),('secondary',10080)]]
        }.items():
            stack.enter_context(patch.object(codex_adapter,name,value))
        nexus.main()


def test(db_socket, work):
    calls = work / "calls"
    opener = build_opener(ProxyHandler({}))
    children = []
    token = ""
    url = ""

    def api(path, body=None, key=None, expected=200):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(url + path, data=data, headers={
            "X-Nexus-Key": token if key is None else key, "Content-Type": "application/json"})
        try:
            with opener.open(req, timeout=5) as res:
                status, result = res.status, json.load(res)
        except HTTPError as err:
            status, result = err.code, json.load(err)
        assert status in (expected if isinstance(expected, tuple) else (expected,)), (path, status, expected, result)
        return result

    def launch(slow):
        nonlocal url
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        ticket_socket = work / f"owner-{len(children)}.sock"
        proc = multiprocessing.Process(target=server, args=(db_socket, ticket_socket, port, calls, slow))
        children.append(proc)
        proc.start()
        for _ in range(100):
            if ticket_socket.exists():
                break
            assert proc.is_alive()
            time.sleep(.05)
        with socket.socket(socket.AF_UNIX) as channel:
            channel.settimeout(4)
            channel.connect(str(ticket_socket))
            channel.sendall(b"SESSION\n")
            with channel.makefile("r") as stream:
                ticket = stream.readline(100).strip()
        url = f"http://127.0.0.1:{port}"
        session = api("/pair", {}, ticket)["session"]
        api("/pair", {}, ticket, 403)
        return proc, session

    try:
        proc, token = launch(True)
        assert api("/onboarding", expected=403) == {"error": "risk_consent_required"}
        notice = api("/consent")
        assert notice["accepted"] is False and notice["sequence"] == 0
        decision = api("/consent", {"version": notice["version"], "sequence": notice["sequence"],
                                    "decision": "accept"})
        assert decision["accepted"] is True and decision["sequence"] == 1
        connect = {"provider": "claude", "action": "connect", "credential": "synthetic-local-fixture",
                   "model": "claude-fixture", "api_consent": True}
        rid, retry_id = str(uuid.uuid4()), str(uuid.uuid4())
        login={"action":"login","provider":"codex","mode":"subscription","access_method":"chatgpt_device"}
        assignment = {"provider": "codex", "action": "assign", "request_id": rid, "send_brief": True}
        preview=api("/onboarding")
        assignment["brief_digest"]=preview["brief_digest"]
        assert preview["guide"] in preview["brief"]
        assert "SYNTHETIC_PRIVATE_" not in preview["brief"]
        assert "Priprav plán migrácie" in preview["brief"]
        def choice(revision,step,value,expected=200,**fields):
            body = dict(request_id=str(uuid.uuid4()),expected_revision=revision,step=step,value=value,**fields)
            result = api("/setup",body,expected=expected)
            return body,result

        api("/setup", key="wrong", expected=403)
        fresh = api("/setup")
        assert fresh["revision"]==0 and fresh["ready_providers"]==[] and fresh["verified_nodes"] is None
        assert all(fresh[key] is None for key in ("managers_target","nodes_target","path"))
        assert fresh["provider_states"]["claude"]=="disconnected" and fresh["provider_states"]["codex"]=="disconnected"
        choice(0,"path","migration",409)
        choice(0,"nodes",1,409)
        choice(0,"managers",True,400)
        initial,planned = choice(0,"managers",3)
        assert planned["ready_providers"]==[] and planned["managers_target"]==3
        choice(0,"managers",2,409)
        choice(1,"path","migration",409)
        choice(1,"nodes",3)
        choice(2,"path","new")
        assert api("/setup",initial)["saved_revision"]==1
        api("/setup",dict(initial,value=1),expected=409)
        assert api("/setup")["verified_nodes"] is None
        api("/onboarding", key="wrong", expected=403)
        api("/provider", connect, "wrong", 403)
        assert api("/provider", assignment, expected=409)["error"]=="setup_migration_required"
        api("/provider", dict(connect, api_consent=False), expected=400)
        assert api("/provider", connect)["ready"]
        assert api("/setup")["ready_providers"]==["claude"]
        api("/provider", assignment, expected=409)
        assert not calls.exists() and not api("/onboarding")["attempts"]
        choice(3,"managers",1,manager_providers=["codex"])
        assert api("/provider",login)["ready"]
        choice(4,"nodes",1)
        choice(5,"path","migration")
        api("/provider", dict(assignment, send_brief=False), expected=400)
        stale=dict(assignment)
        stale.pop("brief_digest")
        api("/provider",stale,expected=409)
        api("/provider",dict(assignment,brief_digest="0"*64),expected=409)
        assert not calls.exists() and not api("/onboarding")["attempts"]
        assert api("/provider", assignment)["request_id"] == rid
        for _ in range(100):
            if calls.exists() and calls.read_text().splitlines() == ['delivered']:
                break
            time.sleep(.05)
        assert calls.read_text().splitlines() == ["delivered"]
        assert api("/onboarding")["attempts"][0]["status"] == "sending"
        proc.terminate()
        proc.join(5)
        previous = token
        _, token = launch(False)
        api("/onboarding", key=previous, expected=403)
        assert api("/state")["onboarding"]
        assert api("/onboarding")["attempts"][0]["status"] == "uncertain"
        assert not api("/provider", {"action": "status", "provider": "claude"})["ready"]
        choice(6,"path","new")
        assert api("/provider", assignment)["request_id"] == rid
        assert api("/provider", connect)["ready"]
        assert api("/provider",login)["ready"]
        retry = dict(assignment, request_id=retry_id)
        api("/provider", retry, expected=400)
        retry["retry_of"] = rid
        api("/provider", retry, expected=409)
        choice(7,"path","migration")
        proposal=api("/provider",retry,expected=409)
        assert proposal["error"]=="agent_connection_changed" and proposal["review_id"]
        assert calls.read_text().splitlines()==["delivered"]
        assert len(api("/onboarding")["attempts"])==1
        declined=dict(retry,review_id=proposal["review_id"],approve_new_assignment=False)
        assert api("/provider",declined,expected=409)["error"]=="agent_connection_changed"
        # A fresh login invalidates a previous review even with an unchanged public brief.
        assert api("/provider",login)["ready"]
        approval=dict(retry,review_id=proposal["review_id"],approve_new_assignment=True)
        changed=api("/provider",approval,expected=409)
        assert changed["review_id"]!=proposal["review_id"]
        assert calls.read_text().splitlines()==["delivered"]
        retry=dict(approval,review_id=changed["review_id"])
        api("/provider",retry)
        for _ in range(100):
            results = api("/onboarding")["attempts"]
            if results[-1]["status"] == "answered":
                break
            time.sleep(.05)
        assert [(a["attempt_no"], a["status"]) for a in results] == [(1, "uncertain"), (2, "answered")]
        assert results[-1]["runtime_app"] == "OpenAI Codex" and results[-1]["provider"] == "codex" and results[-1]["reply"].startswith("Testovací plán.")
        from maria_owner import OwnerStore
        with OwnerStore(db_socket).cursor() as cur:
            cur.execute("SELECT request_id,reviewed_previous_request_id,connection_id FROM owner_migration_attempt ORDER BY attempt_no")
            original,reviewed=cur.fetchall()
            # The first plan is one regular task-book task; the uncertain attempt was not re-run blindly.
            cur.execute("SELECT state,attempt_no,evidence_ref FROM owner_console_task_book WHERE origin='owner' AND max_attempts=20")
            book=cur.fetchall()
        assert [(b['state'],b['attempt_no'],b['evidence_ref'][:7]) for b in book]==[('done',2,'sha256:')]
        assert original['request_id']==rid and original['reviewed_previous_request_id'] is None
        assert reviewed['request_id']==retry_id and reviewed['reviewed_previous_request_id']==rid
        assert reviewed['connection_id']!=original['connection_id']
        api("/provider", retry)
        choice(8,"path","new")
        assert api("/provider",assignment)["request_id"]==rid
        api("/provider", dict(retry, request_id=str(uuid.uuid4())), expected=400)
        assert calls.read_text().splitlines() == ["delivered", "delivered"]
        assert not api("/provider", {"action": "disconnect", "provider": "claude"})["ready"]
        with ThreadPoolExecutor(max_workers=2) as workers:
            # Both browser tabs submit revision 9. Exactly one appends revision 10.
            def competing_choice(nodes):
                _, result = choice(9,"nodes",nodes,expected=(200,409))
                if result.get("error")=="request_conflict":
                    return 409
                assert result["saved_revision"]==10
                return 200
            assert sorted(workers.map(competing_choice,(2,3)))==[200,409]
        assert api("/setup")["revision"]==10
        print("PASS owner pairing, pre-consent 403, personal consent, persisted ordered setup, topology and provider targets, "
              "concurrent revisions, migration consent, historical replays, restart and explicit retry")
    finally:
        for proc in children:
            if proc.is_alive():
                proc.terminate()
            proc.join(5)


if __name__ == "__main__":
    if os.getuid() == 0 or len(sys.argv) != 2:
        sys.exit("Run as the console service account with a disposable DB socket.")
    with tempfile.TemporaryDirectory() as work:
        test(sys.argv[1], Path(work))
