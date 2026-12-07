# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Use the pinned native client and a private MariaDB. Never send a prompt."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time

from test_grok_device import main
import agent_readiness
import grok_account
from maria_owner import OwnerStore
from onboarding import Onboarding
from owner_setup import SetupConflict


def verify(issuer, socket):
    store = OwnerStore(socket)
    with store.cursor() as cur:
        cur.execute("""CALL owner_change_setup_roster(UUID(),0,'managers','1','["grok"]')""")
        cur.execute("CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL)")
        cur.execute("CALL owner_change_setup_roster(UUID(),2,'path','migration',NULL)")
        cur.execute("CALL readiness_bind_selected_managers()")
        cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
        thread = cur.fetchone()['id']
    service = Onboarding(store)
    route = ('grok','subscription','grok_device')
    issuer.refuse = False
    issuer.tasks = []
    def login():
        challenge = service.invoke(dict(provider=route[0], mode=route[1], access_method=route[2], action='login'))
        assert challenge['code'] == 'TEST-CODE'
        end = time.monotonic() + 15
        while grok_account.status()['login_state'] == 'pending' and time.monotonic() < end:
            time.sleep(.1)
        assert grok_account.ready()
        return service.dispatch.sessions['grok'].generation
    def check(generation, config, expected):
        issuer.billing = {'config': config}
        prior = getattr(issuer, 'billing_requests', 0)
        try:
            actual = service.dispatch.require(thread, *route, service.ready, generation)
            assert actual == generation
            granted = True
        except SetupConflict as exc:
            assert str(exc) == 'agent_readiness_required', str(exc)
            granted = False
        assert granted == (expected == 'positive')
        assert getattr(issuer, 'billing_requests', 0) == prior + 1, (prior, getattr(issuer, 'billing_requests', 0))
        with store.cursor() as cur:
            row = agent_readiness.manager_gate(cur,thread,*route,generation)
        assert row['quota'] == expected and row['dispatchable'] == granted, (row['quota'], row['reasons'])
        print('ACP GET and fresh DB gate:', expected)

    issuer.identity = 'fixture-first'
    generation = login()
    now = datetime.now(timezone.utc)
    period = dict(start=(now-timedelta(days=1)).isoformat(), end=(now+timedelta(days=6)).isoformat())
    good = dict(creditUsagePercent=18.25, currentPeriod=period)
    check(generation,{},'unknown')
    check(generation,good,'positive')
    check(generation,dict(good,creditUsagePercent=100,prepaidBalance={'val':2500}),'exhausted')
    check(generation,dict(prepaidBalance={'val':2500},currentPeriod=period),'stale')
    check(generation,dict(good,currentPeriod=dict(start=(now-timedelta(days=8)).isoformat(),
                                                end=(now-timedelta(days=1)).isoformat())),'stale')
    check(generation,dict(good,monthlyLimit={'val':100},used={'val':100}),'stale')
    check(generation,dict(good,creditUsagePercent=99.99),'stale')
    check(generation,dict(monthlyLimit={'val':1000},used={'val':200},
                          billingPeriodStart=period['start'],billingPeriodEnd=period['end']),'positive')
    check(generation,{},'stale')
    check(generation,good,'positive')
    issuer.identity = 'fixture-second'
    check(generation,good,'stale')  # issuer rejects the previous account
    service.invoke(dict(provider=route[0],mode=route[1],access_method=route[2],action='disconnect'))
    successor = login()
    assert successor != generation
    prior = issuer.billing_requests
    assert grok_account.read_subscription_allowance(generation) is None
    try:
        service.dispatch.require(thread,*route,service.ready,generation)
    except SetupConflict as exc:
        assert str(exc) == 'agent_connection_changed'
    else:
        raise AssertionError('old generation was accepted')
    assert issuer.billing_requests == prior
    check(successor,good,'positive')
    with store.cursor() as cur:
        try:
            cur.execute("CALL readiness_grok_window(%s,UTC_TIMESTAMP(3),0,UTC_TIMESTAMP(3)+INTERVAL 1 DAY)", (generation,))
        except Exception as exc:
            assert 'not_personal_manager_connection' in str(exc)
        else:
            raise AssertionError('old SQL connection was accepted')
    assert not issuer.tasks
    print('PASS two distinct device identities and generations; old generation refused before read and at DB; zero prompts')


if __name__ == '__main__':
    for kind in ('mnt','net'):
        assert Path('/proc/self/ns',kind).stat().st_ino != Path('/proc/1/ns',kind).stat().st_ino
    main(Path(sys.argv[1]), quota_only=lambda issuer: verify(issuer,sys.argv[2]))
