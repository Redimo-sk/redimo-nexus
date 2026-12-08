# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Requires test-official-kimi.sh: no external route and only locally issued test credentials."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
import secrets
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import kimi_native as app
from onboarding import BRIEF


class Vendor(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        self.do_POST()

    def do_POST(self):
        data=self.rfile.read(int(self.headers.get('Content-Length',0)))
        self.server.paths.append(self.path)
        if self.path=='/api/oauth/device_authorization':
            body={'device_code':'synth-device','user_code':'SYNTH-1234',
                  'verification_uri':'https://www.kimi.ai/authorize',
                  'verification_uri_complete':'https://www.kimi.ai/authorize?user_code=SYNTH-1234',
                  'interval':1,'expires_in':40}
        elif self.path=='/api/oauth/token':
            body={'access_token':'synthetic-membership','refresh_token':'synthetic-refresh','token_type':'Bearer','expires_in':3600}
        elif self.path=='/coding/v1/models':
            body={'data':[{'id':'kimi-for-coding','limit':{'context':131072}}]}
        elif self.path.endswith('/chat/completions'):
            packet=json.loads(data)
            # Classify synthetic credentials locally; never log auth or device identifiers.
            credential=self.headers['Authorization'].split()[-1]
            kind=self.server.key_methods.get(credential)
            if not kind:
                self.send_response(401);self.end_headers();return
            expected='/v1/chat/completions' if kind=='moonshot_api' else '/coding/v1/chat/completions'
            assert self.path==expected and not packet.get('tools')
            self.server.calls.append((kind,packet))
            self.server.device_ids.add(self.headers.get('X-Msh-Device-Id'))
            self.send_response(200);self.send_header('Content-type','text/event-stream');self.end_headers()
            for delta,reason in [({'role':'assistant','content':'OK'},None),({},'stop')]:
                data={'id':'fixture','object':'chat.completion.chunk','created':1,'model':packet['model'],
                      'choices':[{'index':0,'delta':delta,'finish_reason':reason}]}
                self.wfile.write(('data: '+json.dumps(data)+'\n\n').encode())
            self.wfile.write(b'data: [DONE]\n\n')
            return
        else:self.send_error(404);return
        encoded=json.dumps(body).encode()
        self.send_response(200);self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(encoded)));self.end_headers();self.wfile.write(encoded)


def must_fail(fn,*args):
    try:fn(*args)
    except app.ProviderError:return
    raise AssertionError('Expected request rejection')


def check_membership_key_unavailable():
    method = 'kimi_membership_key'
    with patch.object(app, 'Account', side_effect=AssertionError('Disabled method created a Kimi account')) as account, \
            patch.object(app.subprocess, 'Popen', side_effect=AssertionError('Disabled method started Kimi Code')) as popen:
        with TestCase().assertRaisesRegex(app.ProviderError, '^kimi_membership_endpoint_unverified$'):
            app.connect('sk-syntheticfixture', 'kimi-for-coding', method)
        assert not app.ready(method)
        assert app.status(method) == {
            'ready': False, 'login_state': 'unavailable', 'error': 'kimi_membership_endpoint_unverified',
        }
        account.assert_not_called()
        popen.assert_not_called()


def main():
    check_membership_key_unavailable()
    assert os.geteuid()!=0 and app.available()
    methods=('kimi_device','moonshot_api')
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        base=Path(tmp);app.RUNTIME=base/'private';app.RUNTIME.mkdir(mode=0o700)
        key=base/'key';ca=base/'ca'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
            '-subj','/CN=fixture','-addext','subjectAltName=DNS:auth.kimi.ai,DNS:api.kimi.ai,DNS:api.moonshot.ai',
            '-keyout',key,'-out',ca],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(ca,key)
        with ThreadingHTTPServer(('127.0.0.1',443),Vendor) as server:
            server.socket=tls.wrap_socket(server.socket,server_side=True)
            keys={m:'sk-'+secrets.token_urlsafe(24) for m in methods if m!='kimi_device'}
            server.key_methods={v:k for k,v in keys.items()}
            server.key_methods['synthetic-membership']='kimi_device'
            server.calls=[];server.paths=[];server.device_ids=set()
            threading.Thread(target=server.serve_forever,daemon=True).start()
            original=app._environment
            app._environment=lambda home:{**original(home),'NODE_EXTRA_CA_CERTS':str(ca),'SSL_CERT_FILE':str(ca)}
            try:
                assert all(not app.ready(m) for m in methods)
                must_fail(app.connect,keys['moonshot_api'],'kimi-k2.5','kimi_device')
                v=app.begin();assert v['code']=='SYNTH-1234' and v['url'].startswith('https://www.kimi.ai/')
                end=time.monotonic()+15
                while time.monotonic()<end and not app.ready('kimi_device'):time.sleep(.1)
                assert app.status('kimi_device')=={'ready':True,'login_state':'ready'} and not server.calls
                assert not app.ready('moonshot_api') and not app.ready('kimi_membership_key')
                app.connect(keys['moonshot_api'],'kimi-k2.5','moonshot_api')
                for m in methods:
                    assert app.plan(BRIEF,m)=='OK'
                    must_fail(app.plan,'Arbitrary user content',m)
                assert [c[0] for c in server.calls]==['moonshot_api',*methods]
                assert len(server.device_ids)==1 and None not in server.device_ids
                app.disconnect('kimi_device')
                assert not app.ready('kimi_device') and app.ready('moonshot_api')
                must_fail(app.connect,'sk-'+secrets.token_urlsafe(24),'kimi-k2.5','moonshot_api')
                assert not app.ready('moonshot_api')
            finally:
                for m in methods:app.disconnect(m)
                app._environment=original;server.shutdown()
            assert not list(app.RUNTIME.iterdir())
    print('PASS 2.8.1: native global device grant, Moonshot key probe, 2 isolated fixed plans, single device identity, no tools, rejection and cleanup.')


if __name__=='__main__':main()
