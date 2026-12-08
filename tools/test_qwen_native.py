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


def main():
    assert os.geteuid()!=0 and not os.getenv('QWEN_CODE_TEST_ENDPOINT')
    assert app.available() and not app.ready()
    assert app.begin()['url'].startswith('https://docs.qwencloud.com/')
    domains = {
        'qwen_cloud_intl_standard': 'maas.qwencloudapi.com',
        'qwen_cloud_cn_standard': 'cn-beijing.maas.qwencloudapi.com',
        'qwen_cloud_intl_token': 'token-plan.maas.qwencloudapi.com',
        'qwen_cloud_cn_token': 'token-plan.maas.qianwenaiapi.com',
    }
    assert app.CLOUD_ENDPOINTS == {m: f'https://{host}/compatible-mode/v1' for m,host in domains.items()}
    key, model = 'sk-'+secrets.token_urlsafe(24), 'qwen-test'
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp, ThreadingHTTPServer(('127.0.0.1',0),LocalModel) as server:
        app.RUNTIME=Path(tmp)
        for method in domains:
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
            for method in domains:
                token_key = 'sk-sp-' + secrets.token_urlsafe(24)
                candidate = token_key if method.endswith('_token') else key
                wrong = key if method.endswith('_token') else token_key
                before = len(server.requests)
                must_fail(app.connect, wrong, model, method)
                assert len(server.requests) == before
                server.answer = 'OK'
                app.connect(candidate, model, method)
                for other in domains:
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
    print('PASS Qwen 0.29.2: 4 regional billing routes, 4 probes + 4 public plans, no cross-route dispatch, '
          '4 denials without fallback; empty tools, bad probe, disconnect.')


if __name__=='__main__':
    main()
