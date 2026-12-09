# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Network namespace fixture for the unmodified Groq MCP application."""
import time
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import ssl
import sys
import unittest
from unittest.mock import patch

foundation, sandbox = map(Path, sys.argv[1:3])
sys.path.insert(0, str(foundation))
import groq_chat as chat

MODEL = chat.MODELS[0]


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path != '/openai/v1/chat/completions' or self.headers['Host'] != 'api.groq.com':
            with (sandbox/'observations').open('a') as log:
                log.write('unexpected_request\n')
            self.send_error(404)
            return
        assert data['model'] == MODEL
        assert self.headers['Authorization'].startswith('Bearer '+'gsk_')
        assert data['messages'][-1]['role'] == 'user'
        assert data['stream'] is False
        prompt = data['messages'][-1]['content']
        marker = hashlib.sha256(prompt.encode()).hexdigest()
        scenario = (sandbox/'scenario').read_text()
        with (sandbox/'observations').open('a') as log:
            log.write(json.dumps([self.path, marker, data['max_completion_tokens'], scenario])+'\n')
        if scenario == 'dropped':
            self.close_connection = True
            return
        code = {'ok':200,'quota':429,'unavailable':503,'redirect':307,'denied':401,'partial':200}[scenario]
        answer = 'OK' if prompt == chat.PROBE else 'Synthetic migration plan.'
        finish = 'stop'
        if prompt == chat.PROBE:
            assert len(data['messages']) == 1
        else:
            assert len(data['messages']) == 2 and data['messages'][0]['role'] == 'system'
            marker = data['messages'][0]['content'].rsplit(' ',1)[1]
            if scenario == 'partial':
                finish, answer = 'length', 'The incomplete plan'
            else:
                answer += '\n' + marker
        result = {'choices':[{'message':{'content':answer}, 'finish_reason':finish}]} if code == 200 else {'error':{'message':'fixture'}}
        self.send_response(code)
        if code == 307:
            self.send_header('Location','https://api.groq.com/forbidden')
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())


def serve():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(sandbox/'cert.pem', sandbox/'key.pem')
    with HTTPServer(('127.0.0.1',443), Fixture) as server:
        server.socket = context.wrap_socket(server.socket,server_side=True)
        (sandbox/'listening').touch()
        server.serve_forever()


class GroqTest(unittest.TestCase):
    def test_supported_model(self):
        self.assertEqual(chat.MODELS, ('llama-3.3-70b-versatile',))
        with patch.object(chat, '_request', side_effect=AssertionError('Unsupported model reached Groq MCP')) as request:
            with self.assertRaisesRegex(ValueError, '^unsupported_groq_model$'):
                chat.connect('gsk_syntheticfixture', 'meta-llama/llama-4-scout-17b-16e-instruct')
            request.assert_not_called()

    def test_protocol_rejects_bad_frames(self):
        for frame in ('unexpected banner', 'duplicate', 'oversized'):
            with self.subTest(frame=frame):
                script = ("import sys; sys.stdout.buffer.write(" +
                          repr({'unexpected banner':b'Bad banner\n',
                                'duplicate':chat.BANNER+b'\n'+chat.BANNER+b'\n',
                                'oversized':chat.BANNER+b'\n'+b'a'*160001+b'\n'}[frame])
                          + "); sys.stdout.flush()")
                # The large synthetic output is created in the child, avoiding argv size limits.
                if frame == 'oversized':
                    script = "import sys;print('Starting Groq TTS server');sys.stdout.write('a'*160001+'\\n');sys.stdout.flush()"
                with subprocess.Popen([sys.executable,'-Iu','-c',script], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
                    try:
                        with self.assertRaises((ValueError, BrokenPipeError)):
                            chat._exchange(child, MODEL, chat.PROBE, 64)
                    finally:
                        child.kill()

    def test_wire(self):
        # Trust our local CA only in the test child. Production has no endpoint/CA setting.
        from onboarding import BRIEF
        popen = chat.subprocess.Popen
        def start(*args, **kwargs):
            if 'cwd' in kwargs:
                self.assertEqual(list(Path(kwargs['cwd']).iterdir()), [])
                self.assertFalse(any('PROXY' in k for k in kwargs['env']))
                kwargs['env']['SSL_CERT_FILE'] = str(sandbox/'cert.pem')
            return popen(*args, **kwargs)
        key = 'gsk_' + secrets.token_hex(24)
        start_time = time.monotonic()
        for _ in range(100):
            self.assertTrue(chat.available())
        print(f'100 availability checks: {1000*(time.monotonic()-start_time):.1f} ms', flush=True)
        with patch.object(chat.subprocess, 'Popen', side_effect=start):
            (sandbox/'scenario').write_text('ok')
            chat.connect(key, MODEL)
            self.assertTrue(chat.ready())
            with self.assertRaises(ValueError):
                chat.plan('Not the user-approved brief')
            self.assertEqual(chat.plan(BRIEF), 'Synthetic migration plan.')
            for failure in ('denied','unavailable','partial','dropped'):
                (sandbox/'scenario').write_text(failure)
                with self.assertRaises(RuntimeError):
                    chat.plan(BRIEF)
            chat.disconnect()
            self.assertFalse(chat.ready())
            for failure in ('quota','unavailable','dropped','redirect'):
                (sandbox/'scenario').write_text(failure)
                with self.assertRaises(RuntimeError):
                    chat.connect(key, MODEL)
                self.assertFalse(chat.ready())
        rows = [json.loads(row) for row in (sandbox/'observations').read_text().splitlines()]
        self.assertEqual([r[2:] for r in rows], [[64,'ok'],[1800,'ok'],[1800,'denied'],[1800,'unavailable'],[1800,'partial'],[1800,'dropped'],[64,'quota'],[64,'unavailable'],[64,'dropped'],[64,'redirect']])
        self.assertEqual([r[1] for r in rows], [hashlib.sha256(p.encode()).hexdigest() for p in ([chat.PROBE]+[BRIEF]*5+[chat.PROBE]*4)])
        self.assertTrue(all(r[0] == '/openai/v1/chat/completions' for r in rows))


if __name__ == '__main__':
    if sys.argv[3:] == ['serve']:
        serve()
    else:
        unittest.main(argv=[sys.argv[0]])
