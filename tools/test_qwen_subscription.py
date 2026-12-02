# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Test the official paid device grant via synthetic TLS inside the private net namespace."""
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import qwen_native as app
import qwen_subscription as subscription
from onboarding import BRIEF

class Up(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def do_GET(self):self.do_POST()
 def do_POST(self):
  raw=self.rfile.read(int(self.headers.get('Content-Length',0)))
  self.server.paths.append(self.path)
  if self.path=='/api/oauth/device/code':body={'device_code':'synth-device','user_code':'SYNTH-1234','verification_uri':'https://chat.qwen.ai/authorize','verification_uri_complete':'https://chat.qwen.ai/authorize?user_code=SYNTH-1234','interval':1,'expires_in':120}
  elif self.path=='/api/oauth/token':body={'access_token':'synthetic-access','refresh_token':'synthetic-refresh','token_type':'Bearer','expires_in':3600,'scope':'fixture'}
  elif self.path=='/api/oauth/userinfo':body={'sub':'test-id','name':'Synthetic','email':'','member_type':self.server.plan}
  elif self.path=='/api/oauth/revoke':body={}
  elif self.path=='/compatible-mode/v1/models':body={'data':[{'id':'qwen3.8-max'}]}
  elif self.path=='/compatible-mode/v1/chat/completions':
   packet=json.loads(raw); self.server.inference.append(packet)
   self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
   for delta,reason in [({'role':'assistant','content':'OK'},None),({},'stop')]:
    self.wfile.write(('data: '+json.dumps({'id':'demo','object':'chat.completion.chunk','created':1,'model':'qwen3.8-max','choices':[{'index':0,'delta':delta,'finish_reason':reason}]})+'\n\n').encode())
   self.wfile.write(b'data: [DONE]\n\n');return
  else: self.send_error(404);return
  msg=json.dumps(body).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(msg)));self.end_headers();self.wfile.write(msg)

def complete():
    challenge=subscription.begin()
    assert challenge['code']=='SYNTH-1234' and challenge['url'].startswith('https://chat.qwen.ai/authorize?')
    end=time.monotonic()+15
    while time.monotonic()<end:
        state=subscription.status()
        assert set(state)=={'login_state','ready'}
        if state['login_state']!='pending':
            return state
        time.sleep(.2)
    raise AssertionError('Paid device flow timed out')


def main():
    assert os.geteuid()!=0
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        base=Path(tmp);app.RUNTIME=base/'private';app.RUNTIME.mkdir(mode=0o700)
        key=base/'key';ca=base/'ca'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
            '-subj','/CN=fixture','-addext','subjectAltName=DNS:auth.qwen.ai,DNS:api.qwen.ai',
            '-keyout',key,'-out',ca],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(ca,key)
        with ThreadingHTTPServer(('127.0.0.1',443),Up) as server:
            server.socket=tls.wrap_socket(server.socket,server_side=True)
            server.paths=[];server.inference=[]
            threading.Thread(target=server.serve_forever,daemon=True).start()
            original=app._environment
            app._environment=lambda home,tmp:{**original(home,tmp),'NODE_EXTRA_CA_CERTS':str(ca)}
            try:
                for plan in ('Free','Plus','Pro'):
                    server.plan=plan
                    state=complete()
                    if plan=='Free':
                        assert state=={'login_state':'failed','ready':False}
                    else:
                        assert state=={'login_state':'ready','ready':True} and not app.ready()
                        assert subscription.plan(BRIEF)=='OK'
                        before=len(server.inference)
                        try:subscription.plan('owner freeform')
                        except app.ProviderError:pass
                        else:raise AssertionError('Unapproved prompt accepted')
                        assert len(server.inference)==before
                    subscription.disconnect()
                    assert subscription.status()=={'ready':False,'login_state':'idle'}
                    assert not list(app.RUNTIME.iterdir())
                assert len(server.inference)==2 and all(not row.get('tools') for row in server.inference)
                assert server.paths.count('/api/oauth/revoke')>=2
            finally:
                app._environment=original;server.shutdown()
    print('PASS native Qwen Plus and Pro grants, Free refused, plan via official app with zero tools, revoke and local cleanup.')


if __name__=='__main__':
    main()
