# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run by test-official-qwen.sh in a loopback-only namespace with the pinned CLI."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from pathlib import Path
import sys
import tempfile
import threading
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import qwen_native as app
from onboarding import BRIEF, Onboarding


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['content-length'])))
        self.server.requests.append((self.path, request))
        if self.server.mode=='reject':
            self.send_response(401)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"synthetic denial"}}')
            return
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        if self.server.mode=='tool':
            deltas = [({'role':'assistant','tool_calls':[{'index':0,'id':'fixture-call','type':'function',
                'function':{'name':'read_file','arguments':'{"absolute_path":"/nonexistent/fixture"}'}}]},None),
                ({},'tool_calls')]
        else:
            deltas = [({'role':'assistant','content':self.server.answer},None),({},'stop')]
        for delta, reason in deltas:
            data = {'id':'fixture','object':'chat.completion.chunk','created':1,'model':'qwen-test',
                    'choices':[{'index':0,'delta':delta,'finish_reason':reason}]}
            self.wfile.write(('data: '+json.dumps(data)+'\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


def must_fail(fn,*args):
    try:
        fn(*args)
    except app.ProviderError:
        return
    raise AssertionError('Expected request rejection')


def check_regional_endpoints():
    endpoints = {
        'qwen_cloud_intl_standard': 'https://maas.qwencloudapi.com/compatible-mode/v1',
        'qwen_cloud_cn_standard': 'https://cn-beijing.maas.qwencloudapi.com/compatible-mode/v1',
        'qwen_qianwen_cn_standard': 'https://maas.qianwenaiapi.com/compatible-mode/v1',
        'qwen_cloud_intl_token': 'https://token-plan.maas.qwencloudapi.com/compatible-mode/v1',
    }
    assert app.CLOUD_ENDPOINTS == endpoints
    for method, endpoint in endpoints.items():
        command = app._command('qwen4-max', method=method)
        assert command[command.index('--openai-base-url') + 1] == endpoint


def check_saved_issuer_binding():
    beijing, qianwen = 'qwen_cloud_cn_standard', 'qwen_qianwen_cn_standard'
    fixture_key, model = 'sk-syntheticfixture', 'qwen4-max'
    with patch.object(app, 'available', return_value=True), \
            patch.object(app, '_run', side_effect=AssertionError('Stale credential was reused')) as run:
        # R6d stored only the method. 43ee942 could have paired the old ID with the other host.
        unpinned = (fixture_key, model, beijing)
        wrong_issuer = (*unpinned, app.CLOUD_ENDPOINTS[qianwen])
        for stale in (unpinned, wrong_issuer):
            with patch.object(app, '_session', stale):
                for method in (beijing, qianwen):
                    assert not app.ready(method)
                    must_fail(app.plan, BRIEF, method)
        bound = (*unpinned, app.CLOUD_ENDPOINTS[beijing])
        with patch.object(app, '_session', bound):
            assert app.ready(beijing) and not app.ready(qianwen)
            must_fail(app.plan, BRIEF, qianwen)
            with patch.dict(app.CLOUD_ENDPOINTS, {beijing: app.CLOUD_ENDPOINTS[qianwen]}):
                assert not app.ready(beijing)
                must_fail(app.plan, BRIEF, beijing)
        run.assert_not_called()


def check_beijing_token_unavailable():
    method = 'qwen_cloud_cn_token'
    key, model = 'sk-sp-syntheticfixture', 'qwen4-max'
    assert app.cloud_mode(method) is None
    with patch.object(app, '_session', (key, model, method)), \
            patch.object(app, 'available', return_value=True), \
            patch.object(app, '_run', side_effect=AssertionError('Disabled method started Qwen Code')) as run:
        assert not app.ready(method) and not app.ready()
        assert not Onboarding.ready('qwen', 'subscription', method)
        with TestCase().assertRaisesRegex(app.ProviderError, '^qwen_cn_token_unavailable$'):
            app.connect(key, model, method)
        with TestCase().assertRaisesRegex(app.ProviderError, '^qwen_cn_token_unavailable$'):
            app.plan(BRIEF, method)
        run.assert_not_called()


def main():
    check_regional_endpoints()
    check_saved_issuer_binding()
    check_beijing_token_unavailable()
    assert os.geteuid()!=0 and not os.getenv('QWEN_CODE_TEST_ENDPOINT')
    assert app.available() and not app.ready()
    assert app.begin()['url'].startswith('https://docs.qwencloud.com/')
    domains = {
        'qwen_cloud_intl_standard': 'maas.qwencloudapi.com',
        'qwen_cloud_cn_standard': 'cn-beijing.maas.qwencloudapi.com',
        'qwen_qianwen_cn_standard': 'maas.qianwenaiapi.com',
        'qwen_cloud_intl_token': 'token-plan.maas.qwencloudapi.com',
    }
    assert app.CLOUD_ENDPOINTS == {m: f'https://{host}/compatible-mode/v1' for m,host in domains.items()}
    methods = tuple(app.CLOUD_ENDPOINTS)
    key, model = 'sk-'+secrets.token_urlsafe(24), 'qwen-test'
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp, ThreadingHTTPServer(('127.0.0.1',0),LocalModel) as server:
        app.RUNTIME=Path(tmp)
        for method in methods:
            app.CLOUD_ENDPOINTS[method] = f'http://127.0.0.1:{server.server_port}/{method}/v1'
        server.requests=[];server.mode='ok';server.answer='OK'
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            must_fail(app.connect,'sk-sp-'+secrets.token_urlsafe(24),model)
            must_fail(app.connect,key,'other-model')
            assert not server.requests
            assert app.connect(key,model)=={'model':model} and app.ready()
            must_fail(app.plan,'Arbitrary owner text')
            server.answer='Synthetic plan.'
            assert app.plan(BRIEF)==server.answer
            assert len(server.requests)==2
            for (endpoint,request),text in zip(server.requests,(app.PROBE,BRIEF)):
                assert endpoint=='/'+app.DEFAULT_METHOD+'/v1/chat/completions' and request['model']==model
                assert not request.get('tools') and text in str(request['messages'])
                assert key not in str(request) and not list(Path(tmp).iterdir())
            server.mode='tool'
            must_fail(app.plan,BRIEF)
            assert len(server.requests)==3 and not list(Path(tmp).iterdir())
            server.mode='reject'
            must_fail(app.connect,key,model)
            assert not app.ready() and not list(Path(tmp).iterdir())
            server.mode='ok';server.answer='wrong'
            must_fail(app.connect,key,model)
            assert not app.ready()
            for method in methods:
                token_key = 'sk-sp-' + secrets.token_urlsafe(24)
                candidate = token_key if method.endswith('_token') else key
                wrong = key if method.endswith('_token') else token_key
                before = len(server.requests)
                must_fail(app.connect, wrong, model, method)
                assert len(server.requests) == before
                server.answer = 'OK'
                app.connect(candidate, model, method)
                for other in methods:
                    assert app.ready(other) == (method == other)
                    assert Onboarding.ready('qwen', app.cloud_mode(other), other) == (method == other)
                    wrong_mode = 'api' if app.cloud_mode(other) == 'subscription' else 'subscription'
                    assert not Onboarding.ready('qwen', wrong_mode, other)
                    if method != other:
                        must_fail(app.plan, BRIEF, other)
                server.answer = 'Regional fixture reply'
                assert app.plan(BRIEF, method) == server.answer
                assert len(server.requests) == before + 2
                assert all(path == f'/{method}/v1/chat/completions' and not req.get('tools')
                           for path, req in server.requests[before:])
                server.mode = 'reject'
                must_fail(app.connect, candidate, model, method)
                assert not app.ready() and len(server.requests) == before + 3
                server.mode = 'ok'
            app.disconnect();must_fail(app.plan,BRIEF)
        finally:
            server.shutdown()
    print('PASS Qwen 0.29.2: 4 explicit routes, four regional probes and plans, no cross-route dispatch, '
          'no fallback on denial, stale issuer binding refused, empty tools, disconnect, China Token Plan unavailable.')


if __name__=='__main__':
    main()
