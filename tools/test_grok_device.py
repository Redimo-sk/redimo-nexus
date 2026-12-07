# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The official Grok process performs its complete device flow in an offline namespace."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from datetime import datetime, timedelta, timezone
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
        if getattr(self.server,"trace_usage",False):
            print("Official fixture GET",self.path.split("?")[0])
        if self.path.partition('?')[0] == '/v1/billing':
            identity = getattr(self.server, 'identity', 'fixture')
            self.server.billing_requests = getattr(self.server, 'billing_requests', 0) + 1
            if self.headers.get('Authorization') != 'Bearer ' + identity:
                self.send(b'{}', code=401)
                return
            now = datetime.now(timezone.utc)
            body = getattr(self.server, 'billing', {"config":{"creditUsagePercent":15.0, "currentPeriod":{
                "start":(now-timedelta(days=1)).isoformat(), "end":(now+timedelta(days=6)).isoformat()}}})
        elif 'models' in self.path:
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
            body={'access_token':getattr(self.server, 'identity', 'fixture'),'token_type':'Bearer','expires_in':900,'refresh_token':'fixture'}
        elif self.path.endswith('/chat/completions'):
            req=json.loads(self.rfile.read(int(self.headers['content-length'])))
            self.server.tasks.append(req)
            if getattr(self.server, 'failure', False) and not req.get('tools'):
                self.server.failure = False
                self.send(b'{"error":{"message":"unavailable"}}',code=503)
                return
            self.send(b'data: {"choices":[{"index":0,"delta":{"role":"assistant","content":"OK"}}]}\n\n'
                      b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
                      'text/event-stream')
            return
        else:
            body={}
        self.send(json.dumps(body).encode())


def pilot(account, issuer, scratch):
    """Measure what an owner would actually approve, against the offline issuer only."""
    import hashlib
    import re
    from manager_bootstrap import DIGEST
    seed = (Path(__file__).resolve().parents[1]/'foundation'/'manager-bootstrap.sql').read_text()
    guide, task = re.search(r"VALUES \(1,'([^']+)','([^']+)','"+DIGEST+"'", seed).groups()
    prompt = guide+'\n\n'+task
    assert hashlib.sha256(prompt.encode()).hexdigest() == DIGEST
    for _ in range(2):
        issuer.tasks.clear()
        assert account.plan(prompt) == 'OK'
        titles = [r for r in issuer.tasks if [t['function']['name'] for t in r.get('tools',[])]==['session_title']]
        main = [r for r in issuer.tasks if not r.get('tools')]
        assert len(titles)==len(main)==1 and len(issuer.tasks)==2
        roles = [m['role'] for m in main[0]['messages']]
        assert roles==['system','user','user','user']
        context, workflows, body = [m['content'] for m in main[0]['messages'][1:]]
        assert body == prompt and prompt in titles[0]['messages'][1]['content']
        assert all(word in context for word in ('<user_info>', 'OS Version:', 'Shell:', 'Workspace Path:', "Today's date:", '<rules>'))
        assert str(Path(scratch)) in context and 'workflow' in workflows.lower()
        print('pilot metadata: requests=2; user blocks=3; runtime tags='+','.join(sorted(set(re.findall(r'<([a-zA-Z_][a-zA-Z0-9_-]*)>', context)))))
    # One main request fails after the issuer has received its body. A second call by Nexus
    # would be forbidden after a consumed approval; measure retries inside the native client.
    from unittest.mock import patch
    base = grok.environment
    def restricted(home):
        return dict(base(home), GROK_MAX_RETRIES='1', GROK_TURN_TRANSIENT_RETRY='0',
                    GROK_TITLE_REFRESH='0')
    for label, factory in [('normal', base), ('bounded trial', restricted)]:
        with patch.object(grok, 'environment', factory):
            issuer.tasks.clear()
            issuer.failure = True
            try:
                try:
                    answer = account.plan(prompt)
                except RuntimeError:
                    answer = None
                main = [r for r in issuer.tasks if not r.get('tools')]
                title_count = sum([t['function']['name'] for t in row.get('tools',[])] == ['session_title']
                                  for row in issuer.tasks)
                assert title_count + len(main) == len(issuer.tasks)
                assert all(row['messages'][-1]['content'] == prompt for row in main)
                if label == 'normal':
                    assert len(main) >= 2 and answer == 'OK'
                else:
                    assert len(main) == title_count == 1 and answer is None
                print('single HTTP 503 ('+label+'): main requests='+str(len(main))+
                      ', title requests='+str(len(issuer.tasks)-len(main))+
                      ', app returned success='+str(answer is not None), flush=True)
            finally:
                issuer.failure = False


def main(directory, approved_turn=None, *, generation=None, quota_only=None):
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
            if quota_only:
                try:
                    quota_only(issuer)
                finally:
                    account.disconnect()
                    issuer.shutdown()
                return
            for refused in (True,False):
                issuer.refuse=refused
                issuer.tasks=[]
                challenge=account.begin(generation)
                assert challenge['code']=='TEST-CODE'
                end=time.monotonic()+15
                while account.status()['login_state']=='pending' and time.monotonic()<end:
                    time.sleep(.1)
                assert account.status()['ready']==(not refused) and not grok.ready()
                assert len(issuer.tasks)==0
                if not refused:
                    assert account.plan(BRIEF)=='OK'
                    assert any(m.get('content') == BRIEF for q in issuer.tasks for m in q['messages'])
                    for q in issuer.tasks:
                        assert q['model']=='grok-build'
                        assert [i['function']['name'] for i in q.get('tools',[])] in ([],['session_title'])
                    if approved_turn:
                        approved_turn(issuer)
                    else:
                        pilot(account, issuer, tmp)
                account.disconnect()
                assert not list(Path(tmp).iterdir())
        issuer.shutdown()
    print('Grok device grant, rejection, separate billing, fixed brief and logout verified.')


if __name__=='__main__':
    main(Path(sys.argv[1]))
