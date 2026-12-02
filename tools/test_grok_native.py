# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run the actual Grok binary against loopback with networking isolated by the test wrapper."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import grok_native as grok
from onboarding import BRIEF


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(b'{"object":"list","data":[{"id":"grok-build","object":"model","owned_by":"xai"}]}')

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers['content-length'])))
        self.server.calls.append(q)
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        text = self.server.answer
        for delta, reason in [({'role':'assistant','content':text},None),({},'stop')]:
            data = {'choices':[{'index':0,'delta':delta,'finish_reason':reason}]}
            self.wfile.write(('data: '+json.dumps(data)+'\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


class NativeGrokTest(unittest.TestCase):
    def test_account_and_brief(self):
        self.assertTrue(grok.available())
        with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp, ThreadingHTTPServer(('127.0.0.1',0),Fixture) as server:
            server.calls = []
            server.answer = 'OK'
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            self.addCleanup(server.shutdown)
            grok.RUNTIME=Path(tmp)
            grok.ENDPOINT='http://127.0.0.1:'+str(server.server_port)+'/v1'
            key='xai-fixture-without-credit'
            grok.connect(key,'grok-build')
            self.assertTrue(grok.ready())
            server.answer='Demo plan verified'
            self.assertEqual(grok.plan(BRIEF),server.answer)
            self.assertGreaterEqual(len(server.calls),2)
            for request in server.calls:
                self.assertEqual(request['model'],'grok-build')
                tools=[row['function']['name'] for row in request.get('tools',[])]
                self.assertIn(tools,([],['session_title']))
                if 'session_title' in tools:
                    self.assertIn('session title', request['messages'][0]['content'])
            grok.disconnect()
            self.assertFalse(grok.ready())
            server.answer='invalid probe'
            with self.assertRaises(RuntimeError):
                grok.connect(key,'grok-build')
            self.assertFalse(grok.ready())
            self.assertEqual(list(Path(tmp).iterdir()),[])
            server.shutdown()


if __name__ == '__main__':
    unittest.main()
