# SPDX-License-Identifier: AGPL-3.0-only
"""Integrated private MariaDB + pinned Grok Build over one isolated TLS issuer."""
import json
import os
from pathlib import Path
import runpy
import sys
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"foundation"))
import agent_dispatch
import grok_account
import grok_native
import manager_bootstrap
import manager_message
from maria_owner import OwnerStore
from owner_setup import SetupConflict


def verify(sock, thread, message, cid, task, second, stage, directory=None):
    thread, message, task, second = map(int,(thread,message,task,second))
    payload = dict(thread=thread,message=message,target_connection_id=cid,action="preview")
    def check(issuer=None):
        store=OwnerStore(sock)
        dispatch=agent_dispatch.AgentDispatch(store)
        dispatch.sessions["grok"]=agent_dispatch.Session("subscription","grok_device",cid,True,confirmed_action=True)
        def ready(provider,mode,method):
            assert (provider,mode,method)==("grok","subscription","grok_device")
            return stage=="unknown" or (grok_account.ready() and not grok_native.ready())
        from onboarding import Onboarding
        service=Onboarding(store)
        service.dispatch, service.ready = dispatch, ready
        assert not service.pair_export_enabled
        def targets(mid=message):
            return manager_message.handle(service,dict(action="team_targets",thread=thread,message=mid))["targets"]
        if stage.startswith("history_"):
            assert service.grok_pilot_enabled == (stage!="history_disabled")
            receipt=manager_message.handle(service,payload)
            expected_state="uncertain" if os.environ.get("TEST_GROK_HTTP_503")=="1" else "sent"
            assert receipt["state"]==expected_state
            assert targets()==[dict(task_id=task,assignment_id=receipt["assignment_id"],connection_id=cid,
                                    provider="grok",state=expected_state,**({"reply":"OK"} if expected_state=="sent" else {}))]
            assert targets(second)==[]
            replay=dict(payload,action="send",connection_id=cid,assignment_id=receipt["assignment_id"],
                        confirm=True,digest="consumed",accepted_envelope=grok_account.PILOT_ENVELOPE,accept_charges=True)
            if stage!="history_disabled":
                assert manager_message.handle(service,replay)==receipt
            else:
                try: manager_message.handle(service,replay)
                except SetupConflict as exc: assert str(exc)=="manager_pair_export_unavailable"
                else: raise AssertionError("disabled send exposed an action")
            return
        if stage=="disabled":
            assert not service.grok_pilot_enabled and targets()==[]
            try: manager_message.handle(service,payload)
            except SetupConflict as exc: assert str(exc)=="manager_pair_export_unavailable"
            else: raise AssertionError("disabled preview accepted")
            return
        assert service.grok_pilot_enabled
        row=manager_message.handle(service,payload)
        assert row["provider"]=="grok" and row["task_id"]==task and row["native_envelope"]==grok_account.PILOT_DISCLOSURE
        send=dict(payload,action="send",confirm=True,digest=row["digest"],connection_id=cid,
                  accept_charges=True,assignment_id=row["assignment_id"])
        def refused(req,reason):
            try: manager_message.handle(service,req)
            except SetupConflict as exc: assert str(exc)==reason,(str(exc),reason)
            else: raise AssertionError("unapproved request accepted")
        refused(send,"grok_pilot_approval_changed")
        send["accepted_envelope"]=grok_account.PILOT_ENVELOPE
        refused(dict(send,accept_charges=False),"grok_pilot_approval_changed")
        refused(dict(send,assignment_id=row["assignment_id"]+1),"grok_pilot_assignment_changed")
        if stage=="exhausted":
            import agent_readiness
            with store.cursor() as cur:
                gate=agent_readiness.manager_gate(cur,thread,"grok","subscription","grok_device",cid)
                assert gate["quota"]=="exhausted"
            assert targets()==[]
            return
        if stage=="unknown":
            assert targets()==[]
            refused(send,"agent_readiness_required")
            return
        service.dispatch.refresh("grok",ready,required=True)
        expected=dict(task_id=task,assignment_id=row["assignment_id"],connection_id=cid,provider="grok",state="review")
        assert targets()==[expected],targets()
        issuer.tasks.clear()
        failed=os.environ.get("TEST_GROK_HTTP_503")=="1"
        issuer.failure=failed
        receipt=manager_message.handle(service,send)
        assert receipt["state"]==("uncertain" if failed else "sent") and receipt.get("reply")== (None if failed else "OK")
        assert targets()==[dict(expected,state=receipt["state"],**({"reply":"OK"} if receipt["state"]=="sent" else {}))] and targets(second)==[]
        assert receipt["assignment_id"]==row["assignment_id"]
        assert receipt["accepted_envelope"]==grok_account.PILOT_ENVELOPE
        assert manager_message.handle(service,send)==receipt
        refused(dict(payload,message=second),"grok_pilot_attempt_consumed")
        assert len(issuer.tasks)==2
        main=[r for r in issuer.tasks if not r.get("tools")]
        title=[r for r in issuer.tasks if [x["function"]["name"] for x in r.get("tools",[])]==["session_title"]]
        assert len(main)==len(title)==1
        assert main[0]["messages"][-1]["content"]==row["preview"] and row["preview"] in title[0]["messages"][1]["content"]
        assert manager_bootstrap.is_public_brief(row["preview"])
        assert "Private source" not in json.dumps(issuer.tasks)
        # Official command reports the plan allowance only via the vendor background service.
        # Inspect return code and schema only; never output credentials, values or diagnostic text.
        home=grok_account._account.home.name
        issuer.trace_usage=True
        import signal
        import time
        env=grok_native.environment(home)
        path=Path(home)/".grok"/"leader-pilot.sock"
        launch=subprocess.Popen([str(grok_native.BINARY),"agent","leader","--relay-on-demand","--no-auto-update","--leader-socket",str(path)],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,env=env,cwd=home)
        try:
            until=time.monotonic()+3
            while not path.exists() and time.monotonic()<until and launch.poll() is None:
                time.sleep(.05)
            completed=subprocess.run([str(grok_native.BINARY),"usage","--json","--leader-socket",str(path)],env=env,cwd=home,
                                     stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8)
            print("Isolated leader-backed usage result:",completed.returncode,"JSON" if completed.stdout.startswith(b"{") else "no JSON")
        except subprocess.TimeoutExpired:
            print("Isolated leader usage deadline")
        finally:
            try: os.killpg(launch.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            launch.wait(3)
        try:
            completed=subprocess.run([str(grok_native.BINARY),"usage","--json"],env=grok_native.environment(home),cwd=home,
                                     stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12)
            try: keys=sorted(json.loads(completed.stdout))
            except (ValueError,TypeError): keys=[]
            print("Isolated Grok usage --json rc",completed.returncode,"fields",keys)
        except subprocess.TimeoutExpired:
            print("Isolated Grok usage --json reached deadline")
        print("PASS distinct Grok generation/worker, two explicitly reviewed requests, one durable receipt, replay added zero requests")
    if stage in ("unknown","disabled","exhausted") or stage.startswith("history_"):
        check()
    else:
        runpy.run_path(str(ROOT/"tools/test_grok_device.py"))["main"](Path(directory),check,generation=cid)


if __name__=="__main__":
    verify(*sys.argv[1:])
