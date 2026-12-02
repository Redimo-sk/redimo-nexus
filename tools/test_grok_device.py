# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The official Grok process performs its complete device flow in an offline namespace."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import pwd
import ssl
import sys
import tempfile
import threading
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import grok_account as account
import grok_native as grok
from onboarding import BRIEF


class Issuer(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,data,content='application/json',code=200):
        self.send_response(code)
        self.send_header('Content-type',content)
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if 'models' in self.path:
            body={'object':'list','data':[{'id':'grok-build','object':'model','owned_by':'xai'}]}
        else:
            body={}
        self.send(json.dumps(body).encode())

    def do_POST(self):
        if self.path=='/oauth2/device/code':
            body={'verification_uri':'https://accounts.x.ai/oauth2/device',
                  'verification_uri_complete':'https://accounts.x.ai/oauth2/device?user_code=TEST-CODE',
                  'device_code':'fixture','user_code':'TEST-CODE','expires_in':90,'interval':1}
        elif self.path=='/oauth2/token':
            if self.server.refuse:
                self.send(b'{"error":"access_denied"}',code=400)
                return
            body={'access_token':'fixture','token_type':'Bearer','expires_in':900,'refresh_token':'fixture'}
        elif self.path.endswith('/chat/completions'):
            req=json.loads(self.rfile.read(int(self.headers['content-length'])))
            self.server.tasks.append(req)
            self.send(b'data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"OK"}}]}\n\n'
                      b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
                      'text/event-stream')
            return
        else:
            body={}
        self.send(json.dumps(body).encode())


def main(directory):
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(directory/'leaf.crt',directory/'leaf.key')
    with ThreadingHTTPServer(('127.0.0.1',443),Issuer) as issuer:
        issuer.socket=tls.wrap_socket(issuer.socket,server_side=True)
        who=pwd.getpwnam('nobody')
        os.setgroups([]);os.setgid(who.pw_gid);os.setuid(who.pw_uid)
        os.chdir('/')
        threading.Thread(target=issuer.serve_forever,daemon=True).start()
        with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
            grok.RUNTIME=Path(tmp)
            for refused in (True,False):
                issuer.refuse=refused
                issuer.tasks=[]
                challenge=account.begin()
                assert challenge['code']=='TEST-CODE'
                end=time.monotonic()+15
                while account.status()['login_state']=='pending' and time.monotonic()<end:
                    time.sleep(.1)
                assert account.status()['ready']==(not refused) and not grok.ready()
                assert len(issuer.tasks)==0
                if not refused:
                    assert account.plan(BRIEF)=='OK'
                    assert any(BRIEF in str(q['messages']) for q in issuer.tasks)
                    for q in issuer.tasks:
                        assert q['model']=='grok-build'
                        assert [i['function']['name'] for i in q.get('tools',[])] in ([],['session_title'])
                account.disconnect()
                assert not list(Path(tmp).iterdir())
        issuer.shutdown()
    print('Grok device grant, rejection, separate billing, fixed brief and logout verified.')


if __name__=='__main__':
    main(Path(sys.argv[1]))
