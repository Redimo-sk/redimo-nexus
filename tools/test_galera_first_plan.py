# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only under the isolated Ubuntu 3-node quorum runner with synthetic owner data."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from copy import copy
from multiprocessing import get_context
from pathlib import Path
import os
import signal
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from uuid import uuid4

F = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0, str(F))
import agent_dispatch
import agent_readiness
import manager_bootstrap
import mistral_chat
import onboarding
from maria_owner import DatabaseUnavailable, OwnerStore
from owner_setup import SetupConflict
from risk_consent import Consent, unix_actor

PROVIDER, MODE, METHOD = "mistral", "api", "mistral_agents_api"
REQUEST = dict(provider=PROVIDER, mode=MODE, access_method=METHOD)


def test(case, paths, coordination=None):
    stores = [OwnerStore(path) for path in paths]
    primary = onboarding.Onboarding(stores[0])
    principal = unix_actor(os.getuid())
    consent = Consent(F / "START.md", stores[0])
    display = consent.snapshot(principal)
    consent.decide(principal, dict(decision="accept", sequence=display["sequence"], version=display["version"]))
    with stores[0].cursor() as cur:
        agent_readiness.bind_selected_managers(cur)
        public = manager_bootstrap.read(cur)
        cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
        thread = cur.fetchone()["id"]

    with ExitStack() as fixtures, tempfile.TemporaryDirectory() as out:
        calls = Path(out, "calls")
        entered = Path(out, "entered")
        go = Path(out, "continue")
        def plan(text):
            assert manager_bootstrap.is_public_brief(text) and text == public['brief']
            if case == "before":
                os.kill(os.getpid(), signal.SIGKILL)
            with calls.open("ab",buffering=0) as record:
                record.write(b"synthetic model call\n")
                os.fsync(record.fileno())
            if case == "after":
                os.kill(os.getpid(), signal.SIGKILL)
            if case == "delayed":
                entered.touch()
                for _ in range(300):
                    if go.exists():
                        break
                    time.sleep(.025)
                assert go.exists()
            return "Approved public fixture reply"

        for function, stub in (("ready",lambda:True),("available",lambda:True),
                               ("connect",lambda *_:None),("plan",plan)):
            fixtures.enter_context(patch.object(mistral_chat,function,stub))
        assert onboarding.API_APPS[PROVIDER] is mistral_chat
        assert primary.invoke(dict(REQUEST, action="connect", credential="localfixture",
                                   model=mistral_chat.MODEL,api_consent=True))["ready"]
        session=primary.dispatch.sessions[PROVIDER]
        assert session.bound
        assert primary.dispatch.require(thread,PROVIDER,MODE,METHOD,primary.ready) == session.generation
        def request(rid):
            return dict(REQUEST,action="assign",send_brief=True,request_id=rid,brief_digest=public['digest'])

        def worker(n):
            work=onboarding.Onboarding(stores[n])
            # Both synthetic native workers have a valid result bound to the same seat.
            # A different connection generation would be stopped by the earlier readiness gate.
            work.dispatch.sessions[PROVIDER]=copy(session)
            return work

        def state(store):
            with store.cursor() as cur:
                cur.execute("SET SESSION wsrep_sync_wait=1")
                cur.execute("""SELECT request_id,run_id,status,reply,plan_claimed FROM owner_migration_attempt
                               WHERE access_method=%s""",(METHOD,))
                return list(cur.fetchall())

        def finish(work):
            for _ in range(2000):
                if not work.active:
                    return
                time.sleep(.025)
            raise AssertionError("worker failed to finish")

        ids=[str(uuid4()),str(uuid4())]
        if case in ("ack_lost","quorum_lost","revoked"):
            class InterruptedCommitStore(OwnerStore):
                @contextmanager
                def cursor(self):
                    with super().cursor() as cur:
                        yield cur
                        claimed=(cur._executed or "").lstrip().startswith("UPDATE owner_migration_attempt SET plan_claimed=TRUE")
                    if claimed:
                        # COMMIT has succeeded. Drop its acknowledgement, or pause
                        # until the real cluster loses quorum before the final health read.
                        if case=="ack_lost":
                            raise DatabaseUnavailable()
                        if case=="revoked":
                            elsewhere = Consent(F/"START.md",stores[1])
                            prior = elsewhere.snapshot(principal)
                            elsewhere.decide(principal,dict(decision="decline",version=prior["version"],sequence=prior["sequence"]))
                            return
                        (coordination/"claimed").touch()
                        until=time.monotonic()+40
                        while not (coordination/"resume").exists():
                            if time.monotonic()>=until:raise TimeoutError("quorum transition")
                            time.sleep(.025)
            primary.store=primary.dispatch.store=InterruptedCommitStore(paths[0])
            primary.invoke(request(ids[0]))
            finish(primary)
            if case=="quorum_lost":
                assert not calls.exists()
                print("PASS quorum lost after committed claim and before native invocation: 0 vendor calls",flush=True)
                return
        elif case in ("before","after","delayed"):
            def isolated():
                primary.invoke(request(ids[0]))
                finish(primary)
            process=get_context("fork").Process(target=isolated)
            process.start()
            try:
                if case=="delayed":
                    for _ in range(200):
                        if entered.exists():break
                        time.sleep(.025)
                    assert entered.exists()
                    pending=state(stores[1])[0]
                    assert pending["plan_claimed"] and pending["status"]=="sending"
                    assert worker(1).invoke(request(ids[0]))=={"request_id":ids[0]}
                    # Re-delivery of even the exact live run is denied by the certified CAS.
                    duplicate=worker(1)
                    duplicate.run_id=pending["run_id"]
                    duplicate.deliver(PROVIDER,MODE,METHOD,ids[0],public["brief"],thread,session.generation)
                    assert state(stores[0])[0]["status"]=="sending"
                    go.touch()
                process.join(12)
                assert process.exitcode == (0 if case=="delayed" else -signal.SIGKILL), process.exitcode
            finally:
                if process.is_alive():process.kill()
                process.join()
        else:
            staged=threading.Barrier(2)
            refresh_lock=threading.Lock()
            certification=[]
            class DelayedCommitStore(OwnerStore):
                @contextmanager
                def cursor(self):
                    with super().cursor() as cur:
                        yield cur
                        # Pause both normal INSERT transactions immediately before commit.
                        last = cur._executed or ""
                        if last.lstrip().startswith("INSERT INTO owner_migration_attempt"):
                            staged.wait(timeout=8)

            def concurrent(n):
                work=worker(n)
                delayed=DelayedCommitStore(paths[n])
                work.store=work.dispatch.store=delayed
                require=work.dispatch.require
                def refreshed(*args,**kwargs):
                    # Isolate certification of the attempt from unrelated concurrent telemetry writes.
                    with refresh_lock:
                        return require(*args,**kwargs)
                work.dispatch.require=refreshed
                try:
                    work.invoke(request(ids[0] if case=="same" else ids[n]))
                except DatabaseUnavailable as exc:
                    err=exc.__context__
                    assert err and err.args[0]==1213, type(err).__name__
                    certification.append(err.args[0])
                finish(work)
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(concurrent,(0,1)))
            assert certification==[1213], certification

        expected=0 if case in ("before","ack_lost","revoked") else 1
        for n in range(3):
            rows=state(stores[n])
            assert len(rows)==1 and rows[0]["plan_claimed"],rows
            receipt=rows[0]["request_id"]
            work=worker(n)
            assert work.invoke(request(receipt))=={"request_id":receipt}
            try:work.invoke(dict(request(str(uuid4())),retry_of=receipt))
            except SetupConflict:pass
            else:raise AssertionError("second spend permitted")
            reported=work.status()["attempts"]
            actual=next(item for item in reported if item["request_id"]==receipt)
            expected_status = {"before":"uncertain", "after":"uncertain", "ack_lost":"uncertain", "revoked":"not_sent"}
            assert actual["status"] == expected_status.get(case, "answered"), actual["status"]
        assert (len(calls.read_bytes().splitlines()) if calls.exists() else 0)==expected
        print(f"PASS {case}: one durable claim, {expected} vendor call(s), consistent receipt on 3 peers",flush=True)


def unavailable(case, path):
    store = OwnerStore(path)
    with patch.object(mistral_chat,"available",return_value=True), patch.object(mistral_chat,"ready",return_value=True), patch.object(mistral_chat,"plan") as plan:
        try:
            with store.cursor() as cur:
                agent_dispatch.first_plan_cluster(cur,PROVIDER,MODE,METHOD)
        except (agent_dispatch.ClusterDispatchUnavailable,DatabaseUnavailable):
            pass
        else:
            raise AssertionError("degraded topology admitted")
        try:
            onboarding.Onboarding(store).invoke(dict(REQUEST, action="assign", send_brief=True,
                request_id=str(uuid4()),brief_digest=manager_bootstrap.DIGEST))
        except (agent_dispatch.ClusterDispatchUnavailable,DatabaseUnavailable):
            pass
        else:
            raise AssertionError("request accepted")
        plan.assert_not_called()
        print(f"PASS {case}: topology and normal first-task entry denied, 0 vendor calls",flush=True)


if __name__=="__main__":
    if sys.argv[1] in ("pair","minority"):
        unavailable(sys.argv[1],sys.argv[2])
    elif sys.argv[1]=="quorum_lost":
        test(sys.argv[1],sys.argv[3:],Path(sys.argv[2]))
    else:
        test(sys.argv[1],sys.argv[2:])
