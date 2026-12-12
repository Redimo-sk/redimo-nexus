# SPDX-License-Identifier: AGPL-3.0-only
"""Offline producer and Studio input test. No native binary, model, Linux lock or DB."""
import concurrent.futures
from contextlib import ExitStack
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from uuid import UUID

if os.name == 'nt':
    # Import-only placeholders. No POSIX operation may run in this portable test.
    for module in ('fcntl', 'pwd', 'grp'):
        sys.modules.setdefault(module, ModuleType(module))
import test_meta_bridge as fixture
import meta_subscription as sub
import provider_observations as obs
import owner_overview

m = fixture.m
empty = {'version': 3, 'services': []}


def run():
    from jsonschema import Draft202012Validator, FormatChecker
    w = Path(__file__).resolve().parents[1]
    check = Draft202012Validator(json.loads((w/'foundation/provider-limits-v3.schema.json').read_bytes()),
                                 format_checker=FormatChecker()).validate
    store = fixture.Store()
    slots = {}
    seen = []
    at = int(time.time()) * 1000
    gate = threading.Barrier(2)
    hook = None
    blocked = AssertionError('unexpected model, broker or native process')
    with tempfile.TemporaryDirectory() as work, ExitStack() as stack:
        def spawn(argv, *, cwd, env, **kw):
            nonlocal gate
            assert Path(cwd).parent == Path(work) and env['HOME'] == cwd and 'META_API_KEY' not in env
            cmd = argv[1:]
            if cmd == ['config', 'status', '--json']:
                data = {'schema_version': 1, 'sources': [dict(plane=p, source_class='system_file', state='absent')
                                                           for p in ('defaults', 'policy')]}
            elif cmd == ['usage', '--json']:
                if gate is not None:
                    gate.wait(4)
                if hook is not None:
                    hook()
                data = dict(schemaVersion=1, allowance=dict(tier='Muse Code Power Usage', asOfMs=at,
                    window=dict(usedPercent=135 if Path(cwd).name=='a' else 17, resetsAtMs=at+120000),
                    weekly=dict(usedPercent=0, resetsAtMs=at+600000)))
            elif cmd == ['logout']:
                data = {}
            else:
                raise blocked
            seen.append(tuple(cmd))
            return SimpleNamespace(returncode=0, stdout=json.dumps(data).encode())
        stack.enter_context(patch.object(sub.subprocess, 'run', side_effect=spawn))
        stack.enter_context(patch.object(m.native, '_run', side_effect=blocked))
        stack.enter_context(patch.object(m.k9_client, 'work', side_effect=blocked))
        stack.enter_context(patch.object(m.native, 'available', return_value=True))
        def create(n, key):
            uid = lambda i: str(UUID(int=i))
            s = m.Selection(uid(n), n, uid(n+100), 42, 'test-agent-'+key, n, *m.DEVICE, fixture.MODEL)
            store.rows[s.connection_id] = s
            holder = object.__new__(m.MetaLink)  # Linux directory fencing has its own Linux suite.
            holder.selection, holder.scope = s, m.OwnerScope(store)
            holder.bridge = fixture.bridge_link.MemoryBridge(s.session, s.connection_id)
            holder._lock, holder._closed, holder._stopping = threading.RLock(), False, threading.Event()
            holder.route = m.DEVICE
            holder.device = holder.account = m.sessions.get(s.connection_id, m.DEVICE, create=True)
            stack.callback(m.sessions.remove, s.connection_id, m.DEVICE)
            path = Path(work)/key
            path.mkdir()
            # Synthetic in-memory account state only.
            holder.device._home = SimpleNamespace(name=str(path), cleanup=lambda: None)
            holder.device._account = True
            slots[s.connection_id] = holder
            return s
        a, b = create(11, 'a'), create(22, 'b')
        looked_up = []
        def lookup(selected):
            looked_up.append(selected)
            return slots.get(selected.connection_id)

        def row(selected):
            return dict(connection_id=selected.connection_id, generation=selected.generation,
                        agent_key=selected.agent, seat_id=selected.seat, access_mode=selected.mode,
                        access_method=selected.method, identity_ok=True, api_allowed=False)

        scope = {('meta', selected.connection_id): row(selected) for selected in (a, b)}

        def read(selected, owner_scope=scope, get_holder=lookup):
            resolver = m.owner_limits_resolver(selected, get_holder)
            services = owner_overview._meta_services(owner_scope, selected.thread, resolver)
            return {'version': 3, 'services': services}

        assert slots[a.connection_id].connection == a.connection_id
        assert slots[b.connection_id].connection == b.connection_id
        assert owner_overview._meta_services(scope, a.thread, None) == []
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            both = list(pool.map(read, [a, b]))
        gate = None
        for snap, select, expected in zip(both, (a, b), (135, 17)):
            check(snap)
            service, = snap['services']
            assert service['connection_id'] == select.connection_id
            assert [v['value'] for v in service['windows']] == [expected, 0]
            assert all(v['scope']['connection_id'] == select.connection_id for v in service['windows'])
        n = len(seen)
        assert looked_up.count(a) == looked_up.count(b) == 2
        before = len(looked_up)
        assert read(replace(a, generation=999)) == empty
        assert read(a, {('meta', b.connection_id): row(b)}) == empty
        assert m.owner_limits_resolver(a, lookup)((row(a), row(a))) is None
        api = replace(a, mode='api', method='meta_vault_api')
        assert m.owner_limits_resolver(api, lookup)((row(api),)) is None
        assert len(looked_up) == before
        _, current = m.owner_limits_resolver(a, lookup)((row(a),))
        assert current(b) is None and len(looked_up) == before
        assert read(a, get_holder=lambda _: slots[b.connection_id]) == empty
        assert obs.collect('meta', 'subscription')['status'] == 'unavailable'
        assert len(seen) == n
        store.denied_identity = set()
        hook = lambda: store.denied_identity.add(a.connection_id)
        assert read(a) == empty
        store.denied_identity.clear()
        hook = lambda: slots.pop(a.connection_id, None)
        assert read(a) == empty
        hook = None
        m.sessions.remove(a.connection_id, m.DEVICE)
        assert read(a) == empty and read(b) == both[1]
        assert seen.count(('usage', '--json')) == 5
        after = read(b)
        check(after)
        return {'synthetic': True, 'at': at, 'both': {'version': 3, 'services': [x['services'][0] for x in both]},
                'after': after}


if __name__ == '__main__':
    data = run()
    if len(sys.argv) == 2:
        Path(sys.argv[1]).write_bytes((json.dumps(data, indent=2)+'\n').encode())
    print('PASS two simultaneous profiles, exact generation, wrong holder, unbound read, identity revocation, lease rotation, removal, v3 schema; synthetic only')
