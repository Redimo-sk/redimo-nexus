# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only in test-official-kimi-k9.sh's network/mount namespace; fixture keys are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import uuid
import pwd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_integration_qa as qa


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        srv = self.server
        try:
            token = self.headers["Authorization"].removeprefix("Bearer ")
            if token not in srv.routes:
                srv.denied += 1
                self.send_error(401)
                return
            account, path, model = srv.routes[token]
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == path and body["model"] == model and not body.get("tools")
            texts = []
            for item in body["messages"]:
                if item["role"] == "user":
                    value = item["content"]
                    if isinstance(value, str):
                        texts.append(value)
                    else:
                        texts.extend(b["text"] for b in value if b.get("type") == "text")
            with srv.lock:
                matches = [t for t in texts if (account, t) in srv.expected]
                assert len(matches) == 1, "exact text or destination mismatch"
                text = matches[0]
                reply = srv.expected.pop((account, text))
                srv.calls.append((account, text))
            if srv.barrier is not None:
                srv.barrier.wait(timeout=12)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, reason in [({"role": "assistant", "content": reply[:4]}, None),
                                  ({"content": reply[4:]}, None), ({}, "stop")]:
                packet = {"id": "test", "object": "chat.completion.chunk", "created": 1,
                          "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                self.wfile.write(("data: " + json.dumps(packet) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        except Exception as exc:
            with srv.lock:
                srv.failures.append(type(exc).__name__)
            self.send_error(422)


@contextmanager
def fixture(base):
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca, key = base / "fixture.crt", base / "fixture.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=fixture", "-addext", "subjectAltName=DNS:api.moonshot.ai,DNS:api.kimi.ai",
                    "-keyout", key, "-out", ca], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tls.load_cert_chain(ca, key)
    with ThreadingHTTPServer(("127.0.0.1", 443), Receiver) as srv:
        srv.socket = tls.wrap_socket(srv.socket, server_side=True)
        srv.routes, srv.expected, srv.calls, srv.failures = {}, {}, [], []
        srv.barrier, srv.lock, srv.denied = None, threading.Lock(), 0
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            yield srv
        finally:
            srv.shutdown()
            thread.join(3)


METHOD = 'kimi_vault_api'
MODEL = 'kimi-k2.5'
PROBE = 'Reply with the single word OK.'
LINK = """
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from provider_application import Connection
from kimi_acp import KimiAcpApplication, Selection
from provider_bridge import ProviderLink
from bridge_link import MemoryBridge
d=json.load(sys.stdin)
app=KimiAcpApplication(Selection(Connection(d['cid'],'kimi','kimi_vault_api',d['slot'],'L0+'),d['g'],d['model']),Path(d['state']))
bridge=MemoryBridge(d['session'],d['cid'])
for mid,text in d['history']:
    bridge.deliver(mid,text)
ProviderLink(bridge,app).run_once(1)
print(json.dumps(bridge.replies))
"""


def prepare():
    # The executable adapter is copied verbatim from the release. Only the test
    # installation's CLI environment gets a local public CA. Production has no CA switch.
    tree = qa.QA.tree
    target = Path('/opt/redimo-nexus/current')
    target.mkdir(mode=0o755, parents=True)
    for name in ('kimi_acp.py','kimi_native.py','provider_application.py','k9_protocol.py','k9_client.py','local_vault.py'):
        shutil.copyfile(tree / name, target / name)
    with (target / 'kimi_native.py').open('a') as f:
        f.write("\n_qa_env = _environment\ndef _environment(home):\n"
                "    return dict(_qa_env(home),NODE_EXTRA_CA_CERTS='/run/test-kimi/fixture.crt',"
                "SSL_CERT_FILE='/run/test-kimi/fixture.crt')\n")
    shutil.copyfile(tree / ('k9-adapter-' + METHOD), qa.ADAPTERS / METHOD)
    (qa.ADAPTERS / METHOD).chmod(0o755)
    assert (qa.ADAPTERS / METHOD).read_bytes() == (tree / ('k9-adapter-' + METHOD)).read_bytes()


def approved(s, cid):
    # Two pre-approved test seats in the owner's real, freshly migrated MariaDB.
    # No actual owner's identity, grant or credential is imported.
    s.sql("""
    SET @p=(SELECT id FROM provider WHERE provider_key='kimi');
    SET @o=(SELECT owner_id FROM owner_thread WHERE thread_key='first');
    SET @d=(SELECT id FROM device WHERE device_key='qa');
    INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,owner_person_id,created_by)
     VALUES(UUID(),@p,'fixture','fixture','usage','fixture','fixture',@o,'fixture');
    SET @sub=LAST_INSERT_ID();
    INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,owner_person_id,created_by)
     VALUES(@p,'CID','api_worker','allowed','https://example.invalid/fixture',UTC_TIMESTAMP(3),'fixture',@o,'fixture');
    INSERT INTO seat(seat_key,subscription_id,provider_id,product,allowed_rule_id,status,source,owner_person_id,created_by)
     VALUES(UUID(),@sub,@p,'CID',LAST_INSERT_ID(),'active','fixture',@o,'fixture');
    SET @seat=LAST_INSERT_ID();
    INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,status,source,owner_person_id,created_by)
     VALUES('CID','QA','worker','moonshot',@seat,'active','fixture',@o,'fixture');
    SET @a=LAST_INSERT_ID();
    INSERT INTO app_client(device_id,product,signed_in_seat_id,agent_id,auth_state,source,owner_person_id,created_by)
     VALUES(@d,'fixture',@seat,@a,'signed_in','fixture',@o,'fixture');
    INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows)
     VALUES('CID',@a,@seat,LAST_INSERT_ID(),'daemon','api','kimi_vault_api','credits');
    INSERT INTO readiness_selected VALUES(@a,'CID')
    """.replace('CID',cid))


def check(s):
    s.setup_db()
    s.services_up()
    assert s.expect({'action':'list'},200) == {'accounts':[]}
    assert not s.readable('nxv-kimi',Path('/opt/redimo-nexus-kimi/device_id'))
    assert s.readable('nxv-kimi',Path('/etc/redimo-nexus/k9-kimi-device-id'))
    groups=subprocess.check_output(['id','-Gn','nxv-kimi'],text=True).split()
    assert 'nexus-owners' not in groups
    assert {name for _,name in socket.if_nameindex()} == {'lo'}
    installed=subprocess.run(['runuser','-u','nexus-console','--',qa.PYTHON,'-IB','-c',
                              'import sys;sys.path.insert(0,sys.argv[1]);import k9_console;'
                              'sys.exit(0 if k9_console.kimi_installed() else 1)',str(qa.QA.tree)])
    assert installed.returncode==0
    ids=[str(uuid.uuid4()) for _ in range(2)]
    for cid in ids:
        approved(s,cid)
    assert s.sql("SELECT COUNT(DISTINCT connection_id) FROM owner_readiness_scope WHERE provider_key='kimi' "
                 "AND identity_ok=1 AND api_allowed=1 AND access_method='kimi_vault_api' "
                 "AND thread_id=(SELECT id FROM owner_thread WHERE thread_key='first')")=='2'
    # Exercise the exact SQL used by the owner endpoint under the fixture owner role.
    import k9_console
    class OwnerCursor:
        def execute(self, query):
            self.rows=s.sql(query,'nobody').splitlines()
        def fetchall(self):
            return [row.split('\t',1)[0] for row in self.rows]
    assert set(k9_console.kimi_choices(OwnerCursor()))==set(ids)
    generations=[s.generation(cid) for cid in ids]
    state=Path(tempfile.mkdtemp(dir='/tmp'));owner=pwd.getpwnam('nexus-console')
    os.chown(state,owner.pw_uid,owner.pw_gid)
    sessions=[str(uuid.uuid4()),str(uuid.uuid4())]
    accounts=[]
    histories=[[],[]]
    def link(i,mid,prompt):
        histories[i].append([mid,prompt])
        value=dict(history=histories[i],cid=ids[i],slot=i+1,g=generations[i],model=MODEL,state=str(state),session=sessions[i],mid=mid,prompt=prompt)
        proc=subprocess.run(['runuser','-u','nexus-console','--',qa.PYTHON,'-IB','-c',LINK,str(qa.QA.tree)],
                            input=json.dumps(value),capture_output=True,text=True,timeout=100)
        assert proc.returncode==0, 'keyless ProviderLink failed'
        return json.loads(proc.stdout).get(str(mid))
    with fixture(Path('/run/test-kimi')) as srv:
        for i,cid in enumerate(ids):
            key=qa.QA.canaries[['a1','b1'][i]]
            body={'action':'store','provider':'kimi','access_method':METHOD,'model':MODEL,'credential':key,
                  'request_id':str(uuid.uuid4()),'selected_connection_id':cid,'label':'QA '+str(i+1),**qa.CONSENT}
            if i==0:
                s.expect(dict(body,selected_connection_id=s.codex_connection,request_id=str(uuid.uuid4())),409,'conflict')
            stored=s.expect(dict(body),200)
            assert stored['state']=='key_saved' and not srv.calls
            accounts.append(stored['account_id'])
            s.consented(body['request_id'],stored['account_id'],'store',1,'kimi')
            srv.routes[key]=(i,'/v1/chat/completions',MODEL)
            s.expect(dict(body,request_id=str(uuid.uuid4())),409,'conflict')
        assert len(set(accounts))==2
        for i,account in enumerate(accounts):
            srv.expected[i,PROBE]='OK'
            try:
                s.verified(account,1,model=MODEL)
            except AssertionError:
                print('Probe diagnostic:',len(srv.calls),'exact requests;',srv.failures,'receiver errors;',
                      srv.denied,'unauthorized requests.',flush=True)
                raise
            assert s.status(account)['connection_id']==ids[i]
        group='Spoločná otázka „žltý kôň“ 🐴\nSecond line: "--flag" | $HOME.'
        for i in range(2):
            srv.expected[i,group]='odpoveď-'+str(i)
        srv.barrier=threading.Barrier(2)
        with ThreadPoolExecutor(2) as pool:
            jobs=[pool.submit(link,i,17,group) for i in range(2)]
            assert [j.result(timeout=100) for j in jobs]==['odpoveď-0','odpoveď-1']
        srv.barrier=None
        assert s.work(ids[0],generations[0]+871,'stale',MODEL)=={'error':'conflict'}
        assert s.work(ids[1],generations[1],'wrong-model','kimi-other')=={'error':'conflict'}
        s.expect({'action':'remove','account_id':accounts[0],'expected_generation':1,'confirm':True,
                  'request_id':str(uuid.uuid4())},200)
        assert s.work(ids[0],generations[0],'removed',MODEL)=={'error':'not_found'}
        s.expect({'action':'rotate','account_id':accounts[1],'credential':qa.QA.canaries['b2'],
                  'expected_generation':1,'request_id':str(uuid.uuid4()),'selected_connection_id':ids[0],
                  **qa.CONSENT},409,'conflict')
        assert s.status(accounts[1])['state']=='ready' and s.status(accounts[1])['connection_id']==ids[1]
        follow='Iba druhý účet.\nA ešte jeden riadok.'
        srv.expected[1,follow]='iba-druhý'
        assert link(1,18,follow)=='iba-druhý'
        assert [x[0] for x in histories[0]] == [17] and [x[0] for x in histories[1]] == [17,18]
        assert srv.calls[-1]==(1,follow)
        for i,cid in enumerate(ids):
            assert (state/'provider-bridge'/cid/'state.json').is_file()
            assert (state/'providers'/'kimi'/str(i+1)/METHOD/cid).is_dir()
        assert len(srv.calls)==5 and not srv.failures and not srv.expected and not srv.denied
        assert not list((qa.RUN/'work-kimi').iterdir()) and not list(qa.LEASES.iterdir())
        assert not s.sampler.hits and s.sampler.rounds > 0
        needles=[v.encode() for v in [*qa.QA.canaries.values(),*qa.QA.tokens]]
        streams=[*qa.QA.answers,(qa.VAULT_DATA/'requests.audit').read_bytes(),
                 *(f.read_bytes() for f in qa.QA.logs.iterdir())]
        assert all(not any(value in stream for value in needles) for stream in streams)
        print('PASS installed before login; 2 approved seats, 2 vault accounts, 2 native probes and 3 exact '
              'application replies; wrong model, duplicate binding and stale generation refused; '
              'removing A preserved B, isolated histories, no residual job/lease, loopback only.',flush=True)


if __name__=='__main__':
    qa.OVERLAY={'kimi':(METHOD,'NEXUS_KIMI_KEY')}
    qa.integration(sys.argv[1:], provider_check=check, prepare_provider=prepare)
