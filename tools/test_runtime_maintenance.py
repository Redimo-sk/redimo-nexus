# SPDX-License-Identifier: AGPL-3.0-only
"""Run by the disposable DB fixture under its real, nonroot console Unix identity."""
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import agent_dispatch as dispatch
import manager_bootstrap
from maria_owner import OwnerStore


def run(sock,witness):
    store=OwnerStore(sock)
    target=str(uuid4())
    calc=dispatch.AgentDispatch(store)
    calc.sessions={
        'claude':dispatch.Session('api','fixture-api',target,True,True,previously_authenticated=True),
        'codex':dispatch.Session('subscription','chatgpt',witness,True,True,previously_authenticated=True),
    }
    app=SimpleNamespace(dispatch=calc,lock=threading.Lock(),active={})
    observed=[]
    def native_ready(provider,mode,method):
        observed.append((provider,mode,method))
        return True
    app.ready=native_ready
    def report(cur,ok):
        cur.execute("SET @t=UTC_TIMESTAMP(3)")
        cur.execute("CALL readiness_local_report('claude','api','fixture-api',%s,@t,%s,%s,'official_api',NULL,NULL)",
                    (target,ok,'ready' if ok else 'offline'))
    with store.cursor() as cur:
        cur.execute("CALL readiness_personal_transition('claude','api','fixture-api',%s)",(target,))
        assert cur.fetchone()['bound']
        report(cur,True)
        original=manager_bootstrap.bind_authenticated(cur,'claude','api','fixture-api',target)
    with store.cursor() as cur: report(cur,False)
    with store.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM owner_manager_thread_live WHERE thread_id=%s",(original,))
        assert cur.fetchone()['n']==0
    calc.maintain(app)
    assert not observed  # fresh CLI status of the other account alone cannot recover a peer
    with store.cursor() as cur:
        cur.execute("SET @t=UTC_TIMESTAMP(3)")
        for kind in ('weekly','five_hour'):
            cur.execute("CALL readiness_local_window('codex','subscription','chatgpt',%s,@t,%s,17,NULL,@t+INTERVAL 1 DAY,'device_app',0,NULL)",(witness,kind))
        cur.execute("CALL readiness_local_report('codex','subscription','chatgpt',%s,@t,1,'ready','official_app',@t,NULL)",(witness,))
    calc.maintain(app)
    assert not observed  # no personal consent yet
    from pathlib import Path
    from risk_consent import Consent,unix_actor
    import os
    principal=unix_actor(os.getuid())
    consent=Consent(Path(dispatch.__file__).with_name('START.md'),store)
    initial=consent.snapshot(principal)
    consent.decide(principal,dict(version=initial['version'],sequence=initial['sequence'],decision='accept'))
    with store.provider_lock('claude'):
        calc.maintain(app)
        assert not observed
    app.active['claude']=str(uuid4())
    calc.maintain(app)
    assert not observed
    app.active.clear()
    with dispatch.maintenance(app,interval=.05):
        deadline=time.monotonic()+15
        while not observed and time.monotonic()<deadline: time.sleep(.05)
    assert observed==[('claude','api','fixture-api')],observed
    calc.maintain(app)
    with store.cursor() as cur:
        manager_bootstrap.require_current(cur,original,'claude','api','fixture-api',target)
        cur.execute("SELECT COUNT(*) AS n FROM owner_migration_attempt")
        assert cur.fetchone()['n']==0
        cur.execute("CALL readiness_personal_transition('claude',NULL,NULL,NULL)")
    print('PASS maintenance scheduler: independent heartbeat and numeric quota, blocked busy/held app, restored same real manager thread/generation, zero external assignments.')

if __name__=='__main__': run(*sys.argv[1:])
