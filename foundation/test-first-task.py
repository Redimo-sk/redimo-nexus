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
    import meta_api_native
    import meta_subscription
    import codex_adapter
    import grok_account
    import grok_holder_login
    import grok_native
    import nexus
    from manager_bootstrap import is_public_brief

    grok_connected = False
    def grok_connect(key, model):
        nonlocal grok_connected
        assert key=="fixture-local" and model=="grok-fixture"
        grok_connected=True

    connected = False
    # Simulate the external holder. Selection, adoption and MariaDB checks stay real.
    fresh_setup = sys.argv[2:] != ["first-team"]
    held = calls.with_name("codex-holder")
    native_state = grok_holder_login.HolderLogin.state
    native_quota = grok_holder_login.HolderLogin.quota

    def windows():
        return [dict(window_key=key, window_minutes=minutes, used_percent=10, resets_at=int(time.time())+7200)
                for key, minutes in (("primary", 300), ("secondary", 10080))]

    def verified(cid):
        return held.is_file() and held.read_text("ascii") == cid

    def holder_quota(holder, cid, **kwargs):
        if holder.provider != "codex":
            return native_quota(holder, cid, **kwargs)
        if verified(cid):
            return windows(), int(time.time())
        return None

    def holder_state(holder, cid):
        if holder.provider != "codex":
            return native_state(holder, cid)
        return verified(cid)

    device = False

    def login():
        nonlocal device
        assert not fresh_setup, "Personal Codex must not use a shared console login"
        device=True
        return {'ready':True}
    def connect(key, model, *, api_consent=False):
        assert api_consent is True
        nonlocal connected
        assert key == "synthetic-local-fixture" and model == "meta-fixture"
        connected = True

    def disconnect():
        nonlocal connected
        connected = False

    def plan(prompt, mode=None):
        if fresh_setup:
            assert mode == "meta_device"  # No automatic fallback to another route.
        else:
            assert device
        assert is_public_brief(prompt)
        assert not any(token in prompt for token in ("SYNTHETIC_PRIVATE_MESSAGE","SYNTHETIC_PRIVATE_FILENAME",
                                                      "SYNTHETIC_PRIVATE_BYTES","SYNTHETIC_PRIVATE_HOST"))
        with calls.open("a") as out:
            out.write("delivered\n")
        if slow:
            time.sleep(60)
        return "Testovací plán. Ktorú agendu pripravíme ako prvú?"

    class MetaDevice:
        active = False

        def begin(self):
            self.active = True
            return self.status()

        def status(self):
            return dict(ready=self.active, login_state="ready" if self.active else "idle")

        def ready(self):
            return self.active

        def disconnect(self):
            self.active = False

        def read_subscription_allowance(self):
            assert self.active
            return dict(observed_at_ms=int(time.time()*1000), windows=windows())

        def plan(self, prompt):
            assert self.active
            return plan(prompt, "meta_device")

    def codex_plan(prompt, mode):
        if fresh_setup:
            calls.with_name("unexpected-codex").touch()
            raise AssertionError("Unrouted Codex plan")
        return plan(prompt, mode)

    sys.argv = ["nexus", "--mariadb-socket", db_socket, "--owner-socket", str(ticket_socket),
                "--port", str(port)]
    with ExitStack() as stack:
        if fresh_setup:
            stack.enter_context(patch.object(meta_subscription, "SubscriptionSession", MetaDevice))
            stack.enter_context(patch.object(grok_holder_login.HolderLogin, "state", holder_state))
            stack.enter_context(patch.object(grok_holder_login.HolderLogin, "quota", holder_quota))
        stack.enter_context(patch.object(meta_api_native, 'available', return_value=True))
        for name, value in {'ready':lambda:connected, 'finish':connect, 'disconnect':disconnect, 'plan':plan}.items():
            stack.enter_context(patch.object(meta_api_native.ApiSession, name, staticmethod(value)))
        for name,value in {
                "available":lambda:True,"ready":lambda mode:device and mode=='subscription',
                "login_state":lambda:'ready' if device else 'idle',"begin":login,
                "plan":codex_plan,
                "read_subscription_windows":(lambda: []) if fresh_setup else windows
        }.items():
            stack.enter_context(patch.object(codex_adapter,name,value))
        for name,value in {"available":lambda:True,"ready":lambda:grok_connected,"connect":grok_connect}.items():
            stack.enter_context(patch.object(grok_native,name,value))
        grok_device = [False]
        def grok_login(generation):
            grok_device[0] = True
            return {"ready":True}
        for name,value in {"begin":grok_login,"ready":lambda: grok_device[0],"status":lambda:{"ready":grok_device[0],"login_state":"ready" if grok_device[0] else "idle"}}.items():
            stack.enter_context(patch.object(grok_account,name,value))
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
        connect = {"provider": "meta", "action": "connect", "credential": "synthetic-local-fixture",
                   "model": "meta-fixture", "api_consent": True}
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

        if sys.argv[2:] == ["first-team"]:
            team = ["codex","claude","grok"]
            choice(0,"managers",3,manager_providers=team)
            choice(1,"nodes",1)
            choice(2,"path","migration")
            api("/provider",login)
            api("/provider",{"action":"login","provider":"grok","mode":"subscription","access_method":"grok_device"})
            flight = api("/onboarding")["first_assignment"]
            request = {"request_id":str(uuid.uuid4()),"expected_roster_revision":flight["roster_revision"],
                       "brief_digest":assignment["brief_digest"],"address_selected":True}
            assert not flight["can_address_local"] and flight["prepared_local"] is None
            assert flight["members"][1]["address_reason"]=="terminal_project_session_required"
            assert api("/first-assignment/prepare",request,expected=409)["error"]=="first_assignment_managers_unavailable"
            signals = Path(os.environ["NEXUS_TEST_TERMINAL_SIGNALS"])
            def signal_and_wait(trigger,done):
                (signals/trigger).touch()
                until = time.monotonic()+15
                while not (signals/done).exists() and time.monotonic()<until:
                    time.sleep(.1)
                assert (signals/done).exists(), "Personal terminal fixture transition timed out"
            signal_and_wait("start","ready")
            until=time.monotonic()+10
            while True:
                readiness=api("/agent-readiness")
                flight=api("/onboarding")["first_assignment"]
                if flight["can_address_local"] or time.monotonic()>=until:
                    break
                time.sleep(.2)
            assert flight["can_address_local"],(flight,readiness)
            assert flight["members"][1]=={"provider":"claude","state":"unknown","eligible":False,
                                          "addressable":True,"address_reason":None}
            api("/first-assignment/prepare",request,key="invalid",expected=403)
            with ThreadPoolExecutor(2) as pool:
                one,two=pool.map(lambda _:api("/first-assignment/prepare",request),range(2))
            assert one==two and [s["provider"] for s in one["ordered_steps"]]==team
            mid=one["addressed_message_id"]
            rows=[m for m in api("/state")["message"] if m["id"]==mid]
            assert len(rows)==1 and rows[0]["body"]==api("/onboarding")["brief"] and sorted(rows[0]["recipients"])==sorted(team)
            assert api("/manager-message",{"action":"team_targets","thread":rows[0]["thread"],"message":mid})["targets"]==[]
            first=rows[0]["thread"]
            route=f"/thread-primary?thread={first}"
            api(route,key="invalid",expected=403)
            api("/thread-primary?thread=4294967295",expected=403)
            initial=api(route)
            assert initial["state"]=="unset" and initial["revision"]==0
            claude=next(x for x in initial["choices"] if x["provider"]=="claude")
            save=dict(thread=first,expected_revision=0,request_id=str(uuid.uuid4()),confirm=True,preferred=claude)
            api("/thread-primary",dict(save,confirm=False),expected=400)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda rid:api("/thread-primary",dict(save,request_id=rid),expected=(200,409)),
                                      (save["request_id"],str(uuid.uuid4()))))
            assert sum(r.get("state")=="available" for r in results)==1
            saved=api(route)
            assert saved["preferred"]==claude and saved["revision"]==1
            def current_recipients():
                chat=next(i for i in api("/state")["item"] if i["id"]==first and i["kind"]=="chat")
                return {r["provider_key"] for r in chat["recipients"]}
            assert "claude" in current_recipients()
            guard=dict(claude,revision=1)
            message=dict(thread=first,action="message",body="Synthetic local primary receipt",request_id=str(uuid.uuid4()),
                         recipients=["claude"],primary_preference=guard)
            api("/change",{k:v for k,v in message.items() if k!="recipients"},expected=400)
            receipt=api("/change",message)
            assert receipt["delivery_state"]=="local_receipt" and receipt["agent_received"] is False
            api("/change",dict(message,recipients=["codex"]),expected=400)
            api("/change",dict(message,primary_preference=dict(guard,revision=2)),expected=409)
            signal_and_wait("revoke","revoked")
            assert api(route)["state"]=="unavailable" and api(route)["preferred"]==claude
            assert "claude" not in current_recipients()
            api("/change",dict(message,request_id=str(uuid.uuid4())),expected=409)
            assert api("/change",message)==receipt
            clear=dict(save,preferred=None,expected_revision=1,request_id=str(uuid.uuid4()))
            assert api("/thread-primary",clear)["state"]=="unset"
            assert api("/thread-primary",clear)["revision"]==2
            assert api(route)["revision"]==2
            print("PASS per-thread confirmed preference, stale generation and replayed local receipt, CAS and clear")

            flight = api("/onboarding")["first_assignment"]
            assert not flight["members"][1]["addressable"] and flight["prepared_local"]["addressed_message_id"]==mid
            assert api("/first-assignment/prepare",request)==one
            children[-1].terminate()
            children[-1].join(5)
            _, token = launch(False)
            assert api(route)["revision"]==2 and api(route)["state"]=="unset"
            after_restart=api("/onboarding")["first_assignment"]
            assert after_restart["prepared_local"]==dict(one,request_id=None) and not after_restart["members"][1]["addressable"]
            choice(3,"managers",3,manager_providers=list(reversed(team)))
            newflight=api("/onboarding")["first_assignment"]
            again={**request,"request_id":str(uuid.uuid4()),"expected_roster_revision":newflight["roster_revision"]}
            assert api("/first-assignment/prepare",again,expected=409)["error"]=="first_assignment_managers_unavailable"
            assert api("/onboarding")["first_assignment"]["prepared_local"] is None
            assert not calls.exists() or calls.read_bytes()==b""
            print("PASS one owner HTTP click in one DB, concurrent same receipt, three personal methods, retained graph after revocation, zero model calls")
            return

        api("/setup", key="wrong", expected=403)
        fresh = api("/setup")
        assert fresh["revision"]==0 and fresh["ready_providers"]==[] and fresh["verified_nodes"] is None
        assert all(fresh[key] is None for key in ("managers_target","nodes_target","path"))
        # Meta starts with an empty wizard. The catalogue cannot verify a personal Codex holder.
        assert {p: fresh["provider_states"][p] for p in ("meta", "codex")} == {
            "meta": "disconnected", "codex": "unknown"}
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
        # Select the direct test API explicitly, never a vault worker or a subscription.
        meta = {"provider": "meta", "mode": "api", "access_method": "meta_api"}
        connect.update(meta)
        api("/provider", connect, "wrong", 403)
        assert api("/provider", assignment, expected=409)["error"]=="setup_migration_required"
        api("/provider", dict(connect, api_consent=False), expected=400)
        assert api("/provider", connect)["ready"]
        connected = api("/setup")
        assert connected["ready_providers"] == ["meta"] and connected["provider_states"]["meta"] == "ready"
        api("/provider", assignment, expected=409)
        assert not calls.exists() and not api("/onboarding")["attempts"]
        choice(3,"managers",1,manager_providers=["codex"])
        def codex_status(cid, verified):
            row = api("/provider", dict(login, action="status"))
            assert row["connection_id"] == cid and row["holder_verified"] is verified
            assert row["ready"] is verified and row["login_state"] == ("ready" if verified else "idle")

        def select_codex(previous=None):
            if previous is not None:
                removed = api("/provider", dict(login, action="disconnect", connection_id=previous))
                assert removed["removed"] and not removed["ready"]
            row = api("/provider", login)
            cid = row["connection_id"]
            assert str(uuid.UUID(cid)) == cid and cid != previous
            assert row["ready"] is False and row["login_state"] == "personal_profile_required"
            codex_status(cid, False)  # Neither selection nor the old holder authorizes this CID.
            selected = api("/setup")
            assert selected["provider_states"]["codex"] == "unknown" and selected["ready_providers"] == ["meta"]
            (work / "codex-holder").write_text(cid, encoding="ascii")
            codex_status(cid, True)
            return cid

        initial_cid = select_codex()
        choice(4,"nodes",1)
        choice(5,"path","migration")
        from l0_catalog import selected_local_connections
        from maria_owner import OwnerStore

        def meta_selected(route):
            with OwnerStore(db_socket).cursor() as cur:
                row = selected_local_connections(cur)["meta"]
            assert (row["access_mode"], row["access_method"]) == (route["mode"], route["access_method"])
            return str(uuid.UUID(row["connection_id"]))

        # A verified personal Codex holder still has no individual first-plan route.
        blocked = dict(assignment, mode="subscription", access_method="chatgpt_device")
        for request in (blocked, blocked, assignment):
            assert api("/provider", request, expected=409)["error"] == "first_plan_route_unavailable"
        assert not calls.exists() and not api("/onboarding")["attempts"]
        with OwnerStore(db_socket).cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM owner_migration_attempt WHERE request_id=%s", (rid,))
            assert cur.fetchone()["n"] == 0
        assert not (work / "unexpected-codex").exists()
        codex_status(initial_cid, True)
        initial_cid = select_codex(initial_cid)
        assert api("/provider", blocked, expected=409)["error"] == "first_plan_route_unavailable"
        assert not calls.exists() and not api("/onboarding")["attempts"]
        print("PASS Codex first_plan_route_unavailable, no claim or fallback")

        # New decision, provider and request. Never retry a Codex request on another account.
        rid = str(uuid.uuid4())
        assignment = dict(assignment, **meta, request_id=rid)
        choice(6,"managers",1,manager_providers=["meta"])
        choice(7,"nodes",1)
        choice(8,"path","migration")
        assert not api("/provider", dict(meta, action="disconnect"))["ready"]
        assert api("/provider", connect)["ready"]
        direct = meta_selected(meta)
        with OwnerStore(db_socket).cursor() as cur:
            cur.execute("SELECT api_allowed FROM owner_readiness_scope WHERE connection_id=%s", (direct,))
            assert cur.fetchone()["api_allowed"] == 0
        assert api("/provider", assignment, expected=409)["error"] == "agent_readiness_required"
        assert not calls.exists() and not api("/onboarding")["attempts"]
        assert not api("/provider", dict(meta, action="disconnect", connection_id=direct))["ready"]
        # The fresh installation has no worker rule for the API. Select a distinct device plan.
        meta = dict(provider="meta", mode="subscription", access_method="meta_device")
        connect = dict(meta, action="login")
        rid = str(uuid.uuid4())
        assignment = dict(assignment, **meta, request_id=rid)
        assert api("/provider", connect)["ready"]
        first_meta = meta_selected(meta)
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
        # Owner sessions survive a restart only when the socket directory is tmpfs (/run in production).
        import owner_access
        api("/onboarding", key=previous, expected=200 if owner_access.tmpfs(work.resolve()) else 403)
        assert api("/state")["onboarding"]
        assert api("/onboarding")["attempts"][0]["status"] == "uncertain"
        assert not api("/provider", dict(meta, action="status"))["ready"]
        assert api("/setup")["provider_states"]["meta"] == "disconnected"
        choice(9,"path","new")
        assert api("/provider", assignment)["request_id"] == rid
        assert api("/provider", connect)["ready"]
        codex_status(initial_cid, True)  # The selected holder survives a console restart.
        cid = meta_selected(meta)
        assert cid != first_meta
        retry = dict(assignment, request_id=retry_id)
        api("/provider", retry, expected=400)
        retry["retry_of"] = rid
        api("/provider", retry, expected=409)
        choice(10,"path","migration")
        proposal=api("/provider",retry,expected=409)
        assert proposal["error"]=="agent_connection_changed" and proposal["review_id"]
        assert calls.read_text().splitlines()==["delivered"]
        assert len(api("/onboarding")["attempts"])==1
        declined=dict(retry,review_id=proposal["review_id"],approve_new_assignment=False)
        assert api("/provider",declined,expected=409)["error"]=="agent_connection_changed"
        # A new selection invalidates a previous review even with an unchanged public brief.
        assert not api("/provider", dict(meta, action="disconnect", connection_id=cid))["ready"]
        assert api("/provider", connect)["ready"]
        final_meta = meta_selected(meta)
        assert final_meta not in (first_meta, cid)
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
        outcomes = [(a["attempt_no"], a["status"]) for a in results]
        assert outcomes == [(1, "uncertain"), (2, "answered")], outcomes
        assert results[-1]["runtime_app"] == "Muse Code" and results[-1]["provider"] == "meta" and results[-1]["reply"].startswith("Testovací plán.")
        with OwnerStore(db_socket).cursor() as cur:
            cur.execute("SELECT request_id,reviewed_previous_request_id,connection_id,access_method,access_mode FROM owner_migration_attempt ORDER BY attempt_no")
            original,reviewed=cur.fetchall()
        assert original['request_id']==rid and original['reviewed_previous_request_id'] is None
        assert reviewed['request_id']==retry_id and reviewed['reviewed_previous_request_id']==rid
        assert original["connection_id"] == first_meta
        assert reviewed["connection_id"] == final_meta
        assert all((row["access_mode"], row["access_method"]) == ("subscription", "meta_device") for row in (original,reviewed))
        api("/provider", retry)
        choice(11,"path","new")
        assert api("/provider",assignment)["request_id"]==rid
        api("/provider", dict(retry, request_id=str(uuid.uuid4())), expected=400)
        assert calls.read_text().splitlines() == ["delivered", "delivered"]
        assert not api("/provider", dict(meta, action="disconnect"))["ready"]
        assert api("/setup")["provider_states"]["meta"] == "disconnected"
        with ThreadPoolExecutor(max_workers=2) as workers:
            # Both browser tabs submit revision 12. Exactly one appends revision 13.
            def competing_choice(nodes):
                _, result = choice(12,"nodes",nodes,expected=(200,409))
                if result.get("error")=="request_conflict":
                    return 409
                assert result["saved_revision"]==13
                return 200
            assert sorted(workers.map(competing_choice,(2,3)))==[200,409]
        assert api("/setup")["revision"]==13
        # Editing the manager roster must not reinterpret a historical single-provider plan as a team result.
        team = ["codex","claude","grok"]
        choice(13,"managers",3,manager_providers=team)
        choice(14,"path","migration")
        flight = api("/onboarding")["first_assignment"]
        assert [m["provider"] for m in flight["members"]] == team and not flight["coordinated"]
        assert flight["state"] == "waiting_for_managers" and "grok" in flight["missing"], flight
        assert api("/provider", assignment)["request_id"] == rid
        before = api("/onboarding")["attempts"]
        claim = dict(assignment,request_id=str(uuid.uuid4()))
        assert api("/provider",dict(claim,provider="grok",access_method="grok_device"),expected=409)["error"]=="first_assignment_managers_unavailable"
        def attempt(_):
            return api("/provider",claim,expected=409)["error"]
        with ThreadPoolExecutor(max_workers=2) as workers:
            assert list(workers.map(attempt,range(2))) == ["first_assignment_managers_unavailable"] * 2
        assert api("/onboarding")["attempts"] == before and calls.read_text().splitlines() == ["delivered"]*2
        assert not (work / "unexpected-codex").exists()
        print("PASS fresh Meta disconnected/ready/disconnected, Codex unknown, unverified selection, "
              "verified holder, retained selection and addressed replacement")
        print("PASS group roster in saved order, missing Grok, historical replay, two concurrent same-ID claims, zero new calls")
        print("PASS owner pairing, pre-consent 403, personal consent, persisted ordered setup, topology and provider targets, "
              "concurrent revisions, migration consent, historical replays, restart and explicit retry")
    finally:
        for proc in children:
            if proc.is_alive():
                proc.terminate()
            proc.join(5)


if __name__ == "__main__":
    if os.getuid() == 0 or len(sys.argv) not in (2,3):
        sys.exit("Run as the console service account with a disposable DB socket.")
    with tempfile.TemporaryDirectory() as work:
        test(sys.argv[1], Path(work))
