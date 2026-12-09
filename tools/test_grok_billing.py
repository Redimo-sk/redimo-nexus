# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Use the pinned native client and a private MariaDB. Never send a prompt."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import sys
import time

from test_grok_device import main
import agent_readiness
import grok_account
import grok_limits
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
            limited = grok_limits.read_service(cur, thread, generation)
            assert limited['connection_id'] == generation and limited['service_id'] == 'build'
            detail = grok_limits.read_service(cur, thread, generation, version=2)
            assert detail['connection_id'] == generation
            assert grok_limits.studio_services(cur) == [detail]
        # Optional acceptance of the Integrator's separate owner-overview glue.
        # This path is reachable only inside the mock issuer and private DB test.
        emit = os.environ.get('NEXUS_XAI_STUDIO_QA')
        if emit and expected == 'positive' and config.get('currentPeriod',{}).get('type'):
            import owner_overview
            counters = (issuer.billing_requests,len(issuer.tasks))
            response = owner_overview.snapshot(store, os.getuid())
            actual = response['provider_limits']
            with store.cursor() as cur:
                cur.execute("SELECT generation FROM owner_limits_scope WHERE connection_id=%s", (generation,))
                revision = cur.fetchone()['generation']
            assert actual == {'version': 3, 'services': [dict(detail, generation=revision)]}
            assert counters == (issuer.billing_requests,len(issuer.tasks))
            with open(emit, 'w', encoding='utf-8') as out:
                json.dump(response, out)
            print('PASS authorized owner-overview, same selected xAI generation; card read causes zero provider calls')
        if 'prepaidBalance' in config:
            assert detail['connection_state'] == 'connected'
            cash = next(w for w in detail['windows'] if w['window_id'] == 'prepaid_balance')
            assert (cash['quantity'], cash['unit'], cash['value']) == ('remaining','USD_cent',config['prepaidBalance']['val'])
            assert cash['scope']['connection_id'] == generation and 'resets_at' not in cash
        if config.get('currentPeriod', {}).get('type') and expected in ('positive','exhausted'):
            facts = {f['id']:f['value'] for f in detail['context']['facts']}
            assert facts['cycle'] == 'Týždenný'
            assert facts['period_end'] == limited['windows'][0]['resets_at']
        w = limited['windows'][0]
        if expected in ('positive', 'exhausted'):
            assert w['status'] == 'measured' and w['scope']['connection_id'] == generation
            assert w['value'] == float(row['windows'][0]['used_pct'])
        else:
            assert 'value' not in w, w
        assert row['quota'] == expected and row['dispatchable'] == granted, (row['quota'], row['reasons'])
        print('ACP GET and fresh DB gate:', expected)

    issuer.identity = 'fixture-first'
    generation = login()
    now = datetime.now(timezone.utc)
    period = dict(type='USAGE_PERIOD_TYPE_WEEKLY', start=(now-timedelta(days=1)).isoformat(),
                  end=(now+timedelta(days=6)).replace(microsecond=732456).isoformat())
    good = dict(creditUsagePercent=18.25, currentPeriod=period)
    check(generation,{},'unknown')
    check(generation,good,'positive')
    check(generation,dict(good,creditUsagePercent=100,prepaidBalance={'val':2500}),'exhausted')
    check(generation,dict(prepaidBalance={'val':0},currentPeriod=period),'stale')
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
    with store.cursor() as cur:
        assert grok_limits.studio_services(cur) == []
    if os.environ.get('NEXUS_XAI_STUDIO_QA'):
        import owner_overview
        services = owner_overview.snapshot(store, os.getuid())['provider_limits']['services']
        assert all(service['provider_id'] != 'grok' for service in services)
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
        assert grok_limits.read_service(cur, thread, generation) is None
        assert grok_limits.read_service(cur, thread + 9000000, successor) is None
        print('PASS v1 reads bound owner views; disconnected UUID and wrong thread return no row')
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
