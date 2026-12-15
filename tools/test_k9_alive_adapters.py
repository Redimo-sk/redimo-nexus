#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001386: the alive action of the K9 adapters and the runtime (decision A of 2001367).

Synthetic keys and a synthetic provider origin only. Alive sends one GET to the provider's documented model list,
with no body and no prompt, answers {"text": "OK"} and returns nothing of the list."""
import contextlib
import email.message
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
FOUNDATION = ROOT / 'foundation'
sys.path.insert(0, str(FOUNDATION))
# Imported from this tree first, so an installed release never answers for the code under test.
import cerebras_sdk  # noqa: E402
import k9_protocol  # noqa: E402,F401
import k9_runtime  # noqa: E402
import kimi_acp  # noqa: E402,F401
import kimi_native  # noqa: E402,F401
import meta_api_native  # noqa: E402,F401
import meta_k9_adapter  # noqa: E402

CONNECTION = '0f8e2c1a-6b3d-4e5f-9a7b-1c2d3e4f5a6b'
ACCOUNT = '1a2b2c1a-6b3d-4e5f-9a7b-1c2d3e4f5a6b'
MODEL_LIST = b'{"object":"list","data":[{"id":"synthetic-model","object":"model"}]}'
GEMINI_LIST = b'{"models":[{"name":"models/gemini-synthetic"}],"nextPageToken":"synthetic"}'
KEYS = {
    'groq': 'gsk_syntheticAliveKey0001',
    'mistral': 'synthetic-alive-mistral-0001',
    'deepseek': 'sk-synthetic-alive-0001',
    'gemini': 'synthetic-alive-gemini-0001',
    'kimi': 'sk-synthetic-alive-0001',
    'meta': 'synthetic.alive.meta.0001',
    'cerebras': 'csk-synthetic-alive-0001',
}
# host, path, header that carries the key, its prefix
EXPECTED = {
    'groq': ('api.groq.com', '/openai/v1/models', 'Authorization', 'Bearer '),
    'mistral': ('api.mistral.ai', '/v1/models', 'Authorization', 'Bearer '),
    'deepseek': ('api.deepseek.com', '/models', 'Authorization', 'Bearer '),
    'gemini': ('generativelanguage.googleapis.com', '/v1beta/models?pageSize=1', 'x-goog-api-key', ''),
    'kimi': ('api.moonshot.ai', '/v1/models', 'Authorization', 'Bearer '),
    'meta': ('api.meta.ai', '/v1/models', 'Authorization', 'Bearer '),
    'cerebras': ('api.cerebras.ai', '/v1/models', 'Authorization', 'Bearer '),
}
MODELS = {'groq': 'llama-3.3-70b-versatile', 'mistral': 'mistral-small-latest', 'deepseek': 'deepseek-v4-flash',
          'gemini': 'gemini-2.5-flash', 'kimi': 'kimi-k2.5', 'meta': 'muse-spark-1.1',
          'cerebras': 'llama3.1-8b'}


class Endpoint:
    """A synthetic provider origin: records every request and answers one fixed response."""

    def __init__(self, status=200, body=MODEL_LIST, content_type='application/json'):
        self.status, self.body, self.content_type, self.calls = status, body, content_type, []

    def connection(self):
        endpoint = self

        class Connection:
            def __init__(self, host, timeout=None, context=None, **kwargs):
                self.host, self.timeout = host, timeout

            def request(self, method, path, body=None, headers=None):
                endpoint.calls.append({'host': self.host, 'method': method, 'path': path, 'body': body,
                                       'headers': dict(headers or {}), 'timeout': self.timeout})

            def getresponse(self):
                headers = email.message.Message()
                headers['Content-Type'] = endpoint.content_type
                body = endpoint.body
                return SimpleNamespace(status=endpoint.status, headers=headers,
                                       read=lambda limit=-1: body if limit is None or limit < 0 else body[:limit])

            def close(self):
                pass

        return Connection


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, FOUNDATION / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def request_file(directory, model, prompt):
    path = Path(directory) / 'request-alive'
    path.write_text(json.dumps({'prompt': prompt, 'model': model, 'connection_id': CONNECTION}))
    path.chmod(0o600)
    return path


def stdout_of(function):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        function()
    return json.loads(out.getvalue())


def run_groq(endpoint, work, model, prompt):
    adapter = load('k9_alive_groq', 'k9-adapter-groq_vault_api.py')
    adapter.WORKDIR = Path(work)
    path = request_file(work, model, prompt)
    env = {'GROQ_API_KEY': KEYS['groq'], 'NEXUS_K9_REQUEST_FILE': str(path)}
    with mock.patch.dict(os.environ, env), mock.patch.object(sys, 'argv', ['adapter', 'alive', model]), \
            mock.patch.object(adapter.http.client, 'HTTPSConnection', endpoint.connection()):
        return stdout_of(adapter.main)


def run_mistral(endpoint, work, model, prompt):
    adapter = load('k9_alive_mistral', 'k9-adapter-mistral_vault_api.py')
    doc = {'prompt': prompt, 'model': model, 'connection_id': CONNECTION}
    return adapter.call('alive', model, doc, KEYS['mistral'], transport=endpoint.connection())


def run_deepseek(endpoint, work, model, prompt):
    adapter = load('k9_alive_deepseek', 'k9-adapter-deepseek_vault_api.py')
    adapter.WORK = Path(work)
    path = request_file(work, model, prompt)
    env = {'DEEPSEEK_API_KEY': KEYS['deepseek'], 'NEXUS_K9_REQUEST_FILE': str(path)}
    with mock.patch.dict(os.environ, env), mock.patch.object(sys, 'argv', ['adapter', 'alive', model]), \
            mock.patch.object(adapter, 'http', SimpleNamespace(client=SimpleNamespace(
                HTTPSConnection=endpoint.connection()))), \
            mock.patch.object(adapter.ssl, 'create_default_context', return_value=None):
        try:
            return {'text': adapter.run()}
        except adapter.Refused as exc:
            return {'error': exc.args[0]}
        except Exception:  # the mapping of the adapter's __main__ block
            return {'error': 'provider_failed'}


def run_gemini(endpoint, work, model, prompt):
    adapter = load('k9_alive_gemini', 'k9-adapter-gemini_vault_api.py')
    path = request_file(work, model, prompt)
    env = {'GEMINI_API_KEY': KEYS['gemini'], 'NEXUS_K9_REQUEST_FILE': str(path)}
    with mock.patch.dict(os.environ, env), mock.patch.object(sys, 'argv', ['adapter', 'alive', model]), \
            mock.patch.object(adapter.http.client, 'HTTPSConnection', endpoint.connection()):
        return stdout_of(adapter.main)


def run_kimi(endpoint, work, model, prompt):
    adapter = load('k9_alive_kimi', 'k9-adapter-kimi_vault_api.py')
    adapter.BASE = Path(work).resolve()
    path = request_file(adapter.BASE, model, prompt)
    env = {'NEXUS_KIMI_KEY': KEYS['kimi'], 'NEXUS_K9_REQUEST_FILE': str(path)}
    with mock.patch.dict(os.environ, env), mock.patch.object(sys, 'argv', ['adapter', 'alive', model]), \
            mock.patch.object(adapter.http.client, 'HTTPSConnection', endpoint.connection()):
        try:
            return {'text': adapter.main()}
        except Exception as exc:  # the mapping of the adapter's __main__ block
            known = isinstance(exc, adapter.ProviderFailure) and str(exc) in adapter.ADAPTER_ERRORS
            return {'error': str(exc) if known else 'provider_failed'}


def run_meta(endpoint, work, model, prompt):
    work = Path(work).resolve()
    path = request_file(work, model, prompt)
    stdin = SimpleNamespace(buffer=io.BytesIO(KEYS['meta'].encode() + b'\n'))
    with mock.patch.dict(os.environ, {'NEXUS_K9_REQUEST_FILE': str(path)}), \
            mock.patch.object(meta_k9_adapter, 'WORK', work), mock.patch.object(sys, 'stdin', stdin), \
            mock.patch.object(meta_k9_adapter.http.client, 'HTTPSConnection', endpoint.connection()):
        return stdout_of(lambda: meta_k9_adapter.main(['alive', model]))


def run_cerebras(endpoint, work, model, prompt):
    adapter = load('k9_alive_cerebras', 'k9-adapter-cerebras_vault_api.py')
    path = request_file(work, model, prompt)
    with mock.patch.dict(os.environ, {'NEXUS_K9_REQUEST_FILE': str(path)}), \
            mock.patch.object(adapter.http.client, 'HTTPSConnection', endpoint.connection()):
        return adapter.invoke('alive', model, key=KEYS['cerebras'])


RUNNERS = {'groq': run_groq, 'mistral': run_mistral, 'deepseek': run_deepseek, 'gemini': run_gemini,
           'kimi': run_kimi, 'meta': run_meta, 'cerebras': run_cerebras}


class AliveAdapters(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='k9-alive-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def alive(self, name, endpoint, model='', prompt=''):
        return RUNNERS[name](endpoint, tempfile.mkdtemp(dir=self.root), model, prompt)

    def test_alive_is_one_tokenless_get_of_the_model_list(self):
        for name, (host, path, header, prefix) in EXPECTED.items():
            with self.subTest(adapter=name):
                endpoint = Endpoint(body=GEMINI_LIST if name == 'gemini' else MODEL_LIST)
                self.assertEqual(self.alive(name, endpoint), {'text': 'OK'})
                self.assertEqual(len(endpoint.calls), 1)
                call = endpoint.calls[0]
                self.assertEqual((call['host'], call['method'], call['path'], call['body']),
                                 (host, 'GET', path, None))
                self.assertEqual(call['headers'][header], prefix + KEYS[name])
                # The runtime stops alive after LIMITS['alive'] = 20 s; Gemini keeps its shared 40 s socket timeout.
                self.assertLessEqual(call['timeout'], 40 if name == 'gemini' else 20)

    def test_nothing_of_the_list_reaches_the_answer(self):
        for name in EXPECTED:
            with self.subTest(adapter=name):
                body = (b'{"models":[{"name":"models/secret-model-name"}]}' if name == 'gemini'
                        else b'{"object":"list","data":[{"id":"secret-model-name"}]}')
                answer = self.alive(name, Endpoint(body=body))
                self.assertEqual(answer, {'text': 'OK'})
                self.assertNotIn('secret-model-name', json.dumps(answer))

    def test_a_rejected_key_is_reported(self):
        for name in EXPECTED:
            for status in (401, 403):
                with self.subTest(adapter=name, status=status):
                    if name == 'gemini' and status == 403:
                        continue  # the Gemini adapter maps only 401 to a rejected key (unchanged by alive)
                    self.assertEqual(self.alive(name, Endpoint(status=status, body=b'{}')),
                                     {'error': 'provider_rejected_key'})

    def test_a_failing_service_is_never_ready(self):
        for name in EXPECTED:
            for status in (404, 429, 503):
                with self.subTest(adapter=name, status=status):
                    answer = self.alive(name, Endpoint(status=status, body=b'{}'))
                    self.assertIn(answer.get('error'), {'provider_unreachable', 'provider_failed',
                                                        'model_unavailable'})
                    self.assertNotIn('text', answer)

    def test_an_answer_that_is_no_model_list_is_invalid(self):
        for name in EXPECTED:
            for body in (b'<html>synthetic</html>', b'[]', b'{"object":"list"}'):
                with self.subTest(adapter=name, body=body):
                    self.assertEqual(self.alive(name, Endpoint(body=body)), {'error': 'provider_invalid_output'})

    def test_alive_never_carries_a_prompt_or_a_model(self):
        for name in EXPECTED:
            with self.subTest(adapter=name, case='prompt'):
                endpoint = Endpoint()
                answer = self.alive(name, endpoint, prompt='Reply with the single word OK.')
                self.assertIn('error', answer)
                self.assertEqual(endpoint.calls, [])
            with self.subTest(adapter=name, case='model'):
                endpoint = Endpoint()
                answer = self.alive(name, endpoint, model=MODELS[name])
                self.assertIn('error', answer)
                self.assertEqual(endpoint.calls, [])

    def test_alive_needs_the_bound_connection(self):
        for name in EXPECTED:
            with self.subTest(adapter=name):
                endpoint = Endpoint()
                work = tempfile.mkdtemp(dir=self.root)
                with mock.patch(__name__ + '.CONNECTION', ''):
                    answer = RUNNERS[name](endpoint, work, '', '')
                self.assertIn('error', answer)
                self.assertEqual(endpoint.calls, [])

    def test_cerebras_alive_uses_the_sdk_origin(self):
        adapter = load('k9_alive_cerebras_origin', 'k9-adapter-cerebras_vault_api.py')
        self.assertEqual(urllib.parse.urlsplit(cerebras_sdk.ENDPOINT).hostname, adapter.HOST)

    def test_kimi_and_meta_alive_use_the_native_origin(self):
        self.assertEqual(urllib.parse.urlsplit(kimi_native.API).hostname, EXPECTED['kimi'][0])
        self.assertEqual(urllib.parse.urlsplit(meta_api_native.API).hostname, EXPECTED['meta'][0])


QWEN_KEY = 'sk-synthetic-alive-qwen-0001'
QWEN_ORIGIN = ('ap-southeast-1.maas.qwencloudapi.com', 'POST', '/compatible-mode/v1/chat/completions')


def run_qwen(endpoint, work, model, prompt, key=QWEN_KEY):
    adapter = load('k9_alive_qwen', 'k9-adapter-qwen_vault_api.py')
    adapter.WORK = Path(work)
    path = request_file(work, model, prompt)
    env = {'OPENAI_API_KEY': key, 'NEXUS_K9_REQUEST_FILE': str(path)}
    with mock.patch.dict(os.environ, env), \
            mock.patch.object(adapter.http.client, 'HTTPSConnection', endpoint.connection()):
        return stdout_of(lambda: adapter.main(['alive', model]))


class QwenAlive(unittest.TestCase):
    """Q1 of 2001367 (architect 12. 12.): QwenCloud has no tokenless key check, so alive is one capped completion of
    the cheapest model (qwen3.7-flash), thinking off, at most 40 input and 2 output tokens; nothing of it returns."""

    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work)

    @staticmethod
    def body(finish='stop', content='OK', prompt_tokens=12, completion_tokens=1, **extra):
        answer = {'id': 'synthetic', 'object': 'chat.completion', 'model': 'qwen3.7-flash',
                  'choices': [{'index': 0, 'finish_reason': finish,
                               'message': {'role': 'assistant', 'content': content}}],
                  'usage': {'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens}}
        answer.update(extra)
        return json.dumps(answer).encode()

    def test_one_capped_completion_of_the_cheapest_model(self):
        endpoint = Endpoint(body=self.body(content='synthetic-answer-that-never-returns'))
        self.assertEqual(run_qwen(endpoint, self.work, '', ''), {'text': 'OK'})
        self.assertEqual(len(endpoint.calls), 1)
        call = endpoint.calls[0]
        self.assertEqual((call['host'], call['method'], call['path']), QWEN_ORIGIN)
        self.assertEqual(json.loads(call['body']),
                         {'model': 'qwen3.7-flash', 'messages': [{'role': 'user', 'content': 'OK'}], 'stream': False,
                          'enable_thinking': False, 'max_completion_tokens': 2})
        self.assertEqual(call['headers']['Authorization'], 'Bearer ' + QWEN_KEY)
        self.assertLessEqual(call['timeout'], 15)

    def test_a_short_or_empty_reply_is_alive(self):
        for body in (self.body(finish='length', content=''), self.body(content=None), self.body(completion_tokens=0)):
            with self.subTest(body=body[:120]):
                self.assertEqual(run_qwen(Endpoint(body=body), self.work, '', ''), {'text': 'OK'})

    def test_usage_above_the_cap_or_missing_is_invalid(self):
        bodies = (self.body(prompt_tokens=41), self.body(completion_tokens=3), self.body(prompt_tokens=0),
                  self.body(prompt_tokens='12'), self.body(completion_tokens=True), self.body(usage=None),
                  json.dumps({'choices': json.loads(self.body())['choices']}).encode())
        for body in bodies:
            with self.subTest(body=body[-90:]):
                self.assertEqual(run_qwen(Endpoint(body=body), self.work, '', ''), {'error': 'provider_invalid_output'})

    def test_answers_of_the_service(self):
        cases = ((401, 'provider_rejected_key'), (403, 'provider_failed'), (404, 'provider_failed'),
                 (400, 'provider_failed'), (402, 'provider_failed'), (408, 'provider_timeout'),
                 (504, 'provider_timeout'), (429, 'provider_unreachable'), (500, 'provider_unreachable'))
        for status, code in cases:
            with self.subTest(status=status):
                self.assertEqual(run_qwen(Endpoint(status=status, body=b'{}'), self.work, '', ''), {'error': code})
        for body in (b'not json', b'[]', self.body(finish='tool_calls'), self.body(choices=[]),
                     self.body(choices={'0': {}}), self.body(content=7)):
            with self.subTest(body=body[:60]):
                self.assertEqual(run_qwen(Endpoint(body=body), self.work, '', ''), {'error': 'provider_invalid_output'})

    def test_refused_before_any_request(self):
        cases = (('qwen3.7-flash', '', QWEN_KEY, 'provider_failed'),
                 ('', 'Reply with the single word OK.', QWEN_KEY, 'provider_failed'),
                 ('', '', 'not-a-qwen-key', 'provider_rejected_key'))
        for model, prompt, key, code in cases:
            with self.subTest(model=model, prompt=prompt, key=key):
                endpoint = Endpoint(body=self.body())
                self.assertEqual(run_qwen(endpoint, self.work, model, prompt, key), {'error': code})
                self.assertEqual(endpoint.calls, [])


class AliveRuntime(unittest.TestCase):
    def test_the_answer_must_be_exactly_ok(self):
        key = 'synthetic-runtime-key-0001'
        self.assertEqual(k9_runtime.parse_output(b'{"text":"OK"}\n', 0, key, 'alive'), {'text': 'OK'})
        for raw in (b'{"text":"synthetic-model"}\n', b'{"text":""}\n', b'', b'{"text":"OK","x":1}\n'):
            with self.subTest(raw=raw):
                self.assertEqual(k9_runtime.parse_output(raw, 0, key, 'alive'), {'error': 'provider_invalid_output'})

    def test_alive_methods_have_their_adapter(self):
        self.assertEqual(k9_runtime.LIMITS['alive'], 20)
        self.assertEqual(k9_runtime.ALIVE_METHODS,
                         # xAI's alive action has its own test (tools/test_k9_xai_alive.py).
                         frozenset(name + '_vault_api' for name in EXPECTED) | {'qwen_vault_api', 'xai_vault_api'})
        for method in k9_runtime.ALIVE_METHODS:
            self.assertTrue((FOUNDATION / ('k9-adapter-' + method + '.py')).is_file(), method)

    def worker(self, provider, method):
        return k9_runtime.Worker(provider, table={method: {'provider': provider, 'env': 'SYNTHETIC_KEY'}},
                                 broker_uid=1001)

    def test_the_worker_runs_alive_without_prompt_and_model(self):
        worker = self.worker('groq', 'groq_vault_api')
        ref = ':'.join(('bao', 'synthetic-cluster', worker.principal, 'groq', 'groq_vault_api', ACCOUNT))
        answers = iter(({'ref': ref}, {'released': True}))
        seen = []
        with mock.patch.object(k9_runtime.wire, 'rpc', side_effect=lambda *a, **k: next(answers)), \
                mock.patch.object(k9_runtime.local_vault, 'read_lease', return_value=KEYS['groq']), \
                mock.patch.object(worker, 'run', side_effect=lambda *args: seen.append(args) or {'text': 'OK'}):
            answer = worker.handle(1001, {'action': 'alive', 'account_id': ACCOUNT, 'ticket': CONNECTION,
                                          'connection_id': CONNECTION, 'model': ''})
        self.assertEqual(answer, {'text': 'OK'})
        self.assertEqual(seen, [(ACCOUNT, 'groq_vault_api', 'alive', '', '', CONNECTION, KEYS['groq'])])

    def test_the_worker_refuses_alive_without_an_alive_adapter_or_with_a_model(self):
        cases = ((self.worker('codex', 'openai_vault_api'), ''), (self.worker('groq', 'groq_vault_api'),
                                                              'llama-3.3-70b-versatile'))
        for worker, model in cases:
            with self.subTest(provider=worker.provider, model=model):
                with mock.patch.object(k9_runtime.wire, 'rpc') as rpc, self.assertRaises(k9_runtime.wire.Refused):
                    worker.handle(1001, {'action': 'alive', 'account_id': ACCOUNT, 'ticket': CONNECTION,
                                         'connection_id': CONNECTION, 'model': model})
                rpc.assert_not_called()


if __name__ == '__main__':
    unittest.main()
