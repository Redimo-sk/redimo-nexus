# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated K9 balance route and certificate-verified loopback DeepSeek double."""
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'foundation'))
import deepseek_limits as limits
import k9_broker as broker
import k9_client as client
import k9_runtime as runtime

spec = importlib.util.spec_from_file_location('adapter', ROOT / 'foundation/k9-adapter-deepseek_vault_api.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
CONNECTIONS = ['00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002']
ACCOUNTS = ['00000000-0000-4000-8000-000000000011', '00000000-0000-4000-8000-000000000012']
KEYS = ['sk-synthetic-balance-a-1234', 'sk-synthetic-balance-b-1234']
TICKET = '00000000-0000-4000-8000-000000000021'
METHOD = 'deepseek_vault_api'


class BalanceRouteTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        cert, key = directory / 'cert.pem', directory / 'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                        '-keyout', str(key), '-out', str(cert), '-days', '1',
                        '-subj', '/CN=api.deepseek.com', '-addext', 'subjectAltName=DNS:api.deepseek.com'],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.requests = []
        self.after_read = lambda: None
        self.status = 200
        fixture = self

        class Double(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                idx = KEYS.index(self.headers['Authorization'].removeprefix('Bearer '))
                fixture.requests.append(('GET', self.path, idx))
                response = {'is_available': bool(idx), 'balance_infos': [
                    {'currency': 'USD', 'total_balance': ('0.00', '12.30')[idx],
                     'granted_balance': '0.00', 'topped_up_balance': ('0.00', '12.30')[idx]}],
                     'unrelated': 'synthetic account metadata'}
                self.send_response(fixture.status)
                self.send_header('Content-Type', 'application/json')
                if fixture.status == 302:
                    self.send_header('Location', 'https://other.invalid/')
                self.end_headers()
                self.wfile.write(json.dumps(response).encode())

        server = ThreadingHTTPServer(('127.0.0.1', 0), Double)
        stack.callback(server.server_close)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stack.callback(server.shutdown)
        context = ssl.create_default_context(cafile=str(cert))
        real_connection = adapter.http.client.HTTPSConnection

        class Loopback(real_connection):
            def connect(self):
                self.sock = self._context.wrap_socket(
                    self._create_connection(server.server_address, self.timeout), server_hostname=self.host)

        stack.enter_context(patch.object(adapter, 'http', SimpleNamespace(
            client=SimpleNamespace(HTTPSConnection=Loopback))))
        stack.enter_context(patch.object(adapter.ssl, 'create_default_context', return_value=context))
        stack.enter_context(patch.object(client.wire, 'rpc', side_effect=self.rpc))
        stack.enter_context(patch.object(client.wire, 'uid_of', return_value=1001))
        self.broker = broker.Broker.__new__(broker.Broker)
        self.broker.adapter_guard = lambda data: False
        self.broker.db = self
        self.broker.vault = type('Vault', (), {'ready': lambda _: None})()
        self.broker.methods = {METHOD: {'provider': 'deepseek'}}
        self.broker.unreconciled = set()
        self.broker.worker_socket = lambda row: 'worker'
        self.broker.worker_uid = lambda row: 1002
        self.broker.ticket = self.issue
        self.broker.drop_ticket = lambda ticket: self.redeemed
        self.worker = runtime.Worker('deepseek', table={METHOD: {'provider': 'deepseek'}}, broker_uid=1001)
        self.worker.run = self.adapter_run
        self.active_generations = [3, 5]
        self.wallet_granted = True
        # K9 2001318: the broker's own grant records (k9_grant), separate from the owner hook above. A grant names
        # the readiness generation it was given for; a later reassignment does not move it.
        self.broker_grants = [True, True]
        self.grant_generations = list(self.active_generations)
        self.active_bindings = 1
        self.override_provider = False
        self.now = datetime(2026, 12, 12, 10, tzinfo=timezone.utc)

    @contextmanager
    def transaction(self):
        yield self

    def execute(self, query, params):
        target = params[0]
        if 'FROM k9_work_scope' in query:
            idx = CONNECTIONS.index(target)
            self.row = dict(account_id=ACCOUNTS[idx], binding_state='active',
                            connection_generation=self.active_generations[idx], is_current=1,
                            is_active=1, access_mode='api', access_method=METHOD,
                            provider_key='deepseek' if not self.override_provider else 'groq',
                            account_generation=1)
        elif 'FROM k9_grant' in query:
            idx = ACCOUNTS.index(target)
            self.assertEqual(params, (ACCOUNTS[idx], CONNECTIONS[idx]))
            grant = dict(grant_id=TICKET, actor='unix:101:owner', account_id=ACCOUNTS[idx], account_generation=1,
                         connection_id=CONNECTIONS[idx], connection_generation=self.grant_generations[idx],
                         wallet_scope='connection_exclusive', expires_at=self.now)
            self.rows = [grant] if self.broker_grants[idx] else []
        elif 'FROM k9_connection' in query:
            self.row = dict(n=self.active_bindings)
        else:
            self.row = dict(account_id=target, state='ready', generation=1, kv_version=1,
                            access_method=METHOD, provider='deepseek' if not self.override_provider else 'groq',
                            secret_ref='synthetic')

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def issue(self, row, action, connection, generation):
        self.assertEqual(action, 'balance')
        self.assertEqual(ACCOUNTS[CONNECTIONS.index(connection)], row['account_id'])
        self.account = row['account_id']
        self.redeemed = False
        return TICKET

    def rpc(self, socket, data, **options):
        if str(socket).endswith('console.sock'):
            return self.broker.console(1001, data)
        if socket == 'worker':
            return self.worker.handle(1001, data)
        self.assertEqual(data['ticket'], TICKET)
        if data['action'] == 'lease':
            self.redeemed = True
            return {'ref': ':'.join(('qa', 'qa', self.worker.principal, 'deepseek', METHOD, self.account))}
        self.assertEqual(data['action'], 'consume')
        return {'released': True}

    def adapter_run(self, account, method, action, model, prompt, connection, key):
        self.assertEqual((action, model, prompt), ('balance', '', ''))
        self.assertEqual(CONNECTIONS[ACCOUNTS.index(account)], connection)
        with patch.object(adapter, 'request', return_value=''), patch.object(sys, 'argv', ['adapter', action, model]), patch.dict(adapter.os.environ, {'DEEPSEEK_API_KEY': key}):
            try:
                result, rc = {'text': adapter.run()}, 0
            except adapter.Refused as error:
                result, rc = {'error': error.args[0]}, 1
        self.after_read()
        return runtime.parse_output(json.dumps(result).encode(), rc, key, action)

    def read(self, idx=0, generation=None):
        binding = limits.Binding(CONNECTIONS[idx], generation or self.active_generations[idx], METHOD)
        def authorize(selected):
            return self.wallet_granted and selected == binding
        with patch.object(runtime.local_vault, 'read_lease', side_effect=lambda ref: KEYS[ACCOUNTS.index(ref.split(':')[-1])]):
            return limits.read_selected_k9_v3(binding, connected=True, authorize=authorize, clock=lambda: self.now)

    def test_exact_wallets_remain_separate(self):
        a, b = self.read(), self.read(1)
        from provider_limits_schema import valid_service
        self.assertTrue(valid_service(a))
        self.assertTrue(valid_service(b))
        self.assertEqual((a['generation'], b['generation']), (3, 5))
        self.assertEqual([x['windows'][0]['value'] for x in (a, b)], [0, 12.30])
        self.assertEqual(self.requests, [('GET', '/user/balance', 0), ('GET', '/user/balance', 1)])
        self.assertNotIn('unrelated', json.dumps((a,b)))

    def test_stale_generation_prevents_request(self):
        row = self.read(generation=2)
        self.assertEqual(row['windows'][0]['reason'], 'source_unavailable')
        self.assertEqual(self.requests, [])

    def test_rotation_during_read_discards_result(self):
        self.after_read = lambda: self.active_generations.__setitem__(0, 4)
        row = self.read()
        self.assertNotIn('value', row['windows'][0])
        self.assertEqual(len(self.requests), 1)

    def test_no_grant_and_revoked_grant(self):
        self.wallet_granted = False
        self.assertIsNone(self.read())
        self.assertEqual(self.requests, [])
        self.wallet_granted = True
        self.after_read = lambda: setattr(self, 'wallet_granted', False)
        self.assertIsNone(self.read())
        self.assertEqual(len(self.requests), 1)

    def test_broker_refuses_without_its_grant(self):
        """K9 2001318: the broker reads no wallet without its own valid grant, even when the owner hook allows it."""
        for change in (lambda: self.broker_grants.__setitem__(0, False),
                       lambda: setattr(self, 'active_bindings', 2),
                       lambda: self.grant_generations.__setitem__(0, 2)):
            self.broker_grants, self.grant_generations, self.active_bindings = [True, True], [3, 5], 1
            change()
            row = self.read()
            self.assertNotIn('value', row['windows'][0])
            self.assertEqual(self.requests, [])

    def test_broker_grant_revoked_during_read_discards_result(self):
        self.after_read = lambda: self.broker_grants.__setitem__(0, False)
        row = self.read()
        self.assertNotIn('value', row['windows'][0])
        self.assertEqual(self.requests, [('GET', '/user/balance', 0)])

    def test_redirect_is_never_followed(self):
        self.status = 302
        row = self.read()
        self.assertNotIn('value', row['windows'][0])
        self.assertEqual(self.requests, [('GET', '/user/balance', 0)])

    def test_worker_refuses_payload_with_prompt(self):
        with self.assertRaises(runtime.wire.Refused):
            self.worker.handle(1001, dict(action='balance', ticket=TICKET, account_id=ACCOUNTS[0],
                                          connection_id=CONNECTIONS[0], model='', prompt='synthetic prompt'))
        self.assertEqual(self.requests, [])

    def test_owner_card_requires_explicit_scope_and_uses_same_binding(self):
        from test_qwen_private_card import CardFixture
        import owner_overview as overview
        import k9_console
        # The HTTP endpoint cannot grant itself access to wallet reads.
        self.assertNotIn('balance', k9_console.ACTIONS)
        cur = CardFixture()
        cur.add('deepseek', METHOD, CONNECTIONS[0], 3)
        # SQL selects UTC_TIMESTAMP(3) afresh after the HTTPS request.
        original_fetch = cur.fetchall
        def fetched():
            rows = original_fetch()
            current = datetime.now(timezone.utc).replace(tzinfo=None)
            return [dict(row, now_utc=current) for row in rows]
        cur.fetchall = fetched
        def authorize(key, binding):
            return ((key.uid, key.thread, key.provider) == (101, cur.thread, 'deepseek') and
                    binding == limits.Binding(CONNECTIONS[0], 3, METHOD))
        with patch.object(runtime.local_vault, 'read_lease', return_value=KEYS[0]):
            with self.assertRaises(TypeError):
                overview._provider_limits(self, cur.thread, {}, 101, None, authorize)
            for args in ({}, {'authorize_deepseek': authorize}, {'grant_revision': lambda: 'a'},
                         {'grant_revision': lambda: 'a', 'authorize_deepseek': lambda *_: False}):
                services = cur.read(**args)['provider_limits']['services']
                self.assertFalse(any('value' in w for row in services for w in row['windows']))
            self.assertEqual(self.requests, [])
            options = dict(authorize_deepseek=authorize, grant_revision=lambda: 'a')
            lease = cur.read(check_only=True, **options)
            self.assertEqual(self.requests, [])
            snapshot = cur.read(**options)
            self.assertEqual(snapshot['lease']['revision'], lease['revision'])
            result = snapshot['provider_limits']
        self.assertEqual(result['version'], 3)
        self.assertEqual(len(result['services']), 1)
        self.assertEqual(result['services'][0]['connection_id'], CONNECTIONS[0])
        self.assertEqual(result['services'][0]['windows'][0]['value'], 0)
        self.assertEqual(self.requests, [('GET', '/user/balance', 0)])


if __name__ == '__main__':
    unittest.main(verbosity=2)
