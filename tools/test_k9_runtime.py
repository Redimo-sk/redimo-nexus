# SPDX-License-Identifier: AGPL-3.0-only
from contextlib import contextmanager
import http.server
import json
from pathlib import Path
import secrets
import socket
import sys
import threading
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
import k9_broker
import k9_console
import k9_protocol as wire
import k9_runtime
import k9_vault
import local_vault


def test_catalogue_and_write_only_policy(monkeypatch):
    changes = []
    calls = {
        'sys/auth': {'data': {'token/': {'accessor': 'auth_token_Test'}}},
        'auth/token/create-orphan': {'auth': {}},
    }

    def call(verb, path, payload=None, token=None):
        changes.append((path, payload))
        return calls.get(path)

    monkeypatch.setattr(local_vault, 'provision', lambda _: None)
    monkeypatch.setattr(local_vault, 'call', call)
    k9_vault.configure('fixture')
    saved = dict(changes)
    policy = json.loads(saved['sys/policies/acl/k9-broker']['policy'])['path']
    for method, spec in wire.methods().items():
        provider = spec['provider']
        prefix = f'nexus/data/nxv-{provider}/{provider}/{method}/'
        assert policy[prefix + '*']['capabilities'] == ['create', 'update', 'delete']
        reader = k9_vault.policy_name(method)
        role = saved['auth/token/roles/' + reader]
        assert role['allowed_policies'] == [reader] and role['renewable'] is False
        assert role['token_explicit_max_ttl'] == '15m'
        assert json.loads(saved['sys/policies/acl/' + reader]['policy']) == {
            'path': {prefix + '{{identity.entity.aliases.auth_token_Test.name}}': {'capabilities': ['read']}}}
    assert 'sys/policies/acl/*' not in policy


def test_console_forwards_secret_once_and_only_returns_safe_state(monkeypatch):
    key = secrets.token_urlsafe(32)
    rid = str(uuid.uuid4())
    data = {'action': 'connect', 'credential': key, 'request_id': rid,
            'api_consent': True, 'model': 'fixture'}
    seen = []

    def request(endpoint, message):
        if message.pop('credential') != key:
            pytest.fail('credential missing or changed', pytrace=False)
        seen.append((endpoint, message['request_id']))
        return {'error': 'vault_locked'}

    monkeypatch.setattr(wire, 'rpc', request)
    assert k9_console.invoke('groq', 'api', 'groq_mcp_api', data) == {'ready': False, 'login_state': 'vault_locked'}
    assert seen == [('console', rid)] and 'credential' not in data


def test_peer_credentials_reject_before_decoding(tmp_path):
    called = []
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(tmp_path / 'fixture'))
        listener.listen()
        service = wire.Server(listener, lambda *args: called.append(args), lambda uid: uid < 0)
        worker = threading.Thread(target=service.handle_request)
        worker.start()
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(listener.getsockname())
        worker.join(timeout=3)
    assert not worker.is_alive()
    assert called == []


@pytest.mark.parametrize('bad', [False, True])
def test_native_environment_and_provider_echo(monkeypatch, capfd, bad):
    key = secrets.token_urlsafe(32)
    expected = secrets.token_urlsafe(32) if bad else key
    cid, lease_id, cluster, aid = [str(uuid.uuid4()) for _ in range(4)]
    ref = local_vault.reference(cluster, 'nxv-groq', 'groq', 'groq_mcp_api', aid)
    calls = []

    class Mock(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            value = self.headers['Authorization']
            correct = value == 'Bearer ' + expected
            self.send_response(200 if correct else 401)
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"fixture"}}]}' if correct else value.encode())

    with http.server.HTTPServer(('127.0.0.1', 0), Mock) as server:
        worker = threading.Thread(target=server.handle_request)
        server.timeout = 3
        worker.start()

        def request(endpoint, data):
            calls.append((endpoint, data['action']))
            if data['action'] == 'lease':
                return {'ref': ref, 'lease_id': lease_id, 'method': 'groq_mcp_api'}
            return {'released': True}

        monkeypatch.setattr(wire, 'rpc', request)
        monkeypatch.setattr(local_vault, 'read_lease', lambda ref: key)
        runtime = k9_runtime.Runtime()
        runtime.principal = 'nxv-groq'
        script = """
import http.client, os, sys
client = http.client.HTTPConnection('127.0.0.1', int(sys.argv[1]), timeout=2)
client.request('POST', '/v1/chat/completions', '{}', {'Authorization': 'Bearer ' + os.environ['GROQ_API_KEY']})
response = client.getresponse()
if response.status != 200:
    # Simulate a native client printing the untrusted provider error.
    print(response.read().decode(), file=sys.stderr)
    sys.exit(1)
"""
        with runtime.spawn_with_api_key(cid, 1, [sys.executable, '-c', script, str(server.server_port)]) as proc:
            assert proc.wait(timeout=4) == int(bad)
        worker.join(timeout=4)
    assert calls == [('readers', 'lease'), ('readers', 'consume')]
    out, err = capfd.readouterr()
    if key in out or key in err:
        pytest.fail('credential reached process output', pytrace=False)


def test_sealed_vault_reconstructs_safe_state(monkeypatch):
    cluster = str(uuid.uuid4())
    state = {'sealed': True}
    vault = k9_vault.Vault('fixture', cluster)

    def call(verb, route, payload=None, token=None):
        if route == 'sys/seal-status':
            return {**state, 'cluster_id': cluster}
        return {'auth': {'lease_duration': 900}}

    monkeypatch.setattr(local_vault, 'call', call)
    with pytest.raises(wire.Refused, match='^vault_locked$'):
        vault.cluster()
    state['sealed'] = False
    assert vault.cluster() == cluster


def test_generation_and_worker_rejected_before_vault_access():
    cid = str(uuid.uuid4())

    class Cursor:
        def execute(self, query, args):
            assert 'k9_owner_accounts' in query

        def fetchone(self):
            return {'account_id': str(uuid.uuid4()), 'worker': 'nxv-groq'}

    class Database:
        @contextmanager
        def transaction(self):
            yield Cursor()

    broker = k9_broker.Broker.__new__(k9_broker.Broker)
    broker.db = Database()
    broker.workers = {100: 'nxv-grok'}
    for generation in (0, True, None, 1):
        with pytest.raises(wire.Refused, match='^denied$'):
            broker.reader(100, {'action': 'lease', 'connection_id': cid, 'generation': generation})


def test_replayed_probe_does_not_store_or_dispatch(monkeypatch):
    aid, rid, cid = [str(uuid.uuid4()) for _ in range(3)]
    binding = {'account_id': aid, 'label': 'Fixture', 'connection_id': cid, 'kv_version': 2}

    class Cursor:
        def execute(self, query, args):
            assert query.startswith('SELECT')

        def fetchone(self):
            return receipt

    class Database:
        @contextmanager
        def transaction(self):
            yield Cursor()

    monkeypatch.setattr(k9_broker, 'account', lambda *args: binding)
    broker = k9_broker.Broker.__new__(k9_broker.Broker)
    broker.db = Database()
    broker.locks = [threading.RLock() for _ in range(64)]
    for phase, state in [('done', 'ready'), ('probing', 'probe_unknown')]:
        receipt = {'phase': phase, 'version': 2, 'result': 'ready'}
        result = broker.store_and_probe(aid, rid, str(uuid.uuid4()), secrets.token_urlsafe(32), 'fixture')
        assert result == {'ready': state == 'ready', 'account_id': aid, 'login_state': state,
                          'label': 'Fixture', 'version': 2}
