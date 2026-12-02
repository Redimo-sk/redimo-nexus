# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Isolated API fixture for the actual published Cerebras SDK. No live credentials."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import pwd
import ssl
import sys
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import cerebras_sdk as app
from onboarding import BRIEF


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        assert self.path=='/v1/chat/completions'
        payload=json.loads(self.rfile.read(int(self.headers['content-length'])))
        self.server.calls.append(payload)
        key=self.headers.get('Authorization')
        if key!='Bearer fixture-account-key':
            self.send_error(401)
            return
        reply='OK' if len(self.server.calls)==1 else 'A test migration plan.'
        result={'id':'fixture','object':'chat.completion','created':1,'model':payload['model'],
                'choices':[{'index':0,'finish_reason':self.server.reason,'message':{'role':'assistant','content':reply}}],
                'usage':{'prompt_tokens':5,'completion_tokens':2,'total_tokens':7}}
        data=json.dumps(result).encode()
        self.send_response(200)
        self.send_header('Content-type','application/json')
        self.send_header('Content-length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test(root):
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(root/'leaf.crt',root/'leaf.key')
    with ThreadingHTTPServer(('127.0.0.1',443),Handler) as server:
        server.socket=tls.wrap_socket(server.socket,server_side=True)
        server.calls=[]
        server.reason='stop'
        who=pwd.getpwnam('nobody')
        os.setgroups([]);os.setgid(who.pw_gid);os.setuid(who.pw_uid)
        os.chdir('/')
        threading.Thread(target=server.serve_forever,daemon=True).start()
        check=unittest.TestCase()
        assert app.available() and not app.ready()
        app.connect('fixture-account-key','gpt-oss-120b')
        assert app.ready() and app.plan(BRIEF)=='A test migration plan.'
        with check.assertRaises(ValueError):
            app.plan('An unapproved task')
        assert [p['max_completion_tokens'] for p in server.calls]==[64,2048]
        assert [p['messages'][0]['content'] for p in server.calls]==[app.PROBE,BRIEF]
        server.reason='length'
        with check.assertRaises(RuntimeError):
            app.plan(BRIEF)
        app.disconnect()
        with check.assertRaises(RuntimeError):
            app.plan(BRIEF)
        with check.assertRaises(RuntimeError):
            app.connect('fixture-invalid-key','gpt-oss-120b')
        assert len(server.calls)==4 and not app.ready()
        assert all('tools' not in p and p['model']=='gpt-oss-120b' for p in server.calls)
        server.shutdown()


if __name__=='__main__':
    test(Path(sys.argv[1]))
