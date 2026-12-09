#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline Linux QA. Run as root on QA; namespaces, mounts and credentials are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import pwd
import secrets
import shutil
import ssl
import subprocess
import sys
import threading
import tempfile
from unittest.mock import Mock, patch
from uuid import uuid4

SRC = Path(__file__).resolve().parents[1] / 'foundation'
METHOD = 'groq_vault_api'
MODEL = 'openai/gpt-oss-120b'
ENTERPRISE = 'llama-3.3-70b-versatile'
HOST = 'api.groq.com'
BASE = Path('/run/redimo-nexus-k9')


def check(ok, label):
    if not ok:
        raise AssertionError(label)


def run(*cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def isolated_linux():
    if os.geteuid() != 0:
        raise SystemExit('Run only on isolated Linux QA with permission for mount and network namespaces.')
    if len(sys.argv) == 1:
        os.execvp('unshare', ['unshare', '--mount', '--net', '--pid', '--fork', '--mount-proc',
                  '--kill-child', '--propagation', 'private', sys.executable, '-IB', __file__, '--isolated',
                  os.readlink('/proc/self/ns/net'), os.readlink('/proc/self/ns/mnt')])
    check(len(sys.argv) == 4 and sys.argv[1] == '--isolated' and
          sys.argv[2] != os.readlink('/proc/self/ns/net') and sys.argv[3] != os.readlink('/proc/self/ns/mnt')
          and os.getpid() == 1, 'refuse any mounts outside the test namespaces')
    run('mount', '--make-rprivate', '/')
    run('mount', '-t', 'tmpfs', '-o', 'mode=0755', 'tmpfs', '/run')
    run('ip', 'link', 'set', 'lo', 'up')
    check(sorted(os.listdir('/sys/class/net')) == ['lo'] or
          subprocess.check_output(['ip','-o','link','show']).count(b'\n') == 1, 'loopback only')
    BASE.mkdir()
    hostfile = BASE/'hosts'
    hostfile.write_text('127.0.0.1 localhost api.groq.com\n')
    run('mount', '--bind', hostfile, '/etc/hosts')
    cert, private = fixture_certificate(BASE)
    ca = Path(ssl.get_default_verify_paths().openssl_cafile).resolve(strict=True)
    run('mount', '--bind', cert, ca)
    exercise(BASE, BASE, cert, private, privileged=True)


def fixture_certificate(folder):
    cert, private = folder/'qa.crt', folder/'qa.key'
    run('openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN='+HOST,
        '-addext','subjectAltName=DNS:'+HOST,'-keyout',private,'-out',cert)
    return cert, private


def check_broker_selection(accounts, connections, entry):
    from k9_broker import Broker, wire
    broker = Broker(Mock(), Mock(), table={METHOD: entry})
    for label, saved_generation, connection_generation in [('A', 2, 4), ('B', 5, 9)]:
        account = accounts[label]
        conn = connections[label]
        row = dict(account_id=account, access_method=METHOD, provider='groq', state='ready', generation=saved_generation)
        scope = dict(account_id=account, access_method=METHOD, provider_key='groq', binding_state='active',
                     access_mode='api', is_current=1, is_active=1, connection_generation=connection_generation,
                     account_generation=saved_generation)
        def cursor(scope_row):
            cur = Mock()
            cur.fetchone.side_effect = [scope_row, row]
            return cur
        cur = cursor(scope)
        check(broker.admit(cur, conn, connection_generation)['account_id'] == account, 'exact current account')
        check([c.args[1] for c in cur.execute.call_args_list] == [(conn,), (account,)], 'connection-to-account lookup')
        for observed, requested in [(scope, connection_generation - 1),
                                    (dict(scope, account_generation=saved_generation-1), connection_generation),
                                    (dict(scope, is_current=0), connection_generation)]:
            with patch.object(wire, 'rpc') as dispatch:
                try:
                    broker.admit(cursor(observed), conn, requested)
                except wire.Refused as err:
                    check(err.code == 'conflict', 'stale generation refused')
                else:
                    raise AssertionError('stale binding admitted')
                dispatch.assert_not_called()


def exercise(base, programs, cert, private, *, privileged):
    adapters = programs/'adapters'
    adapters.mkdir(mode=0o755)
    candidate = adapters/METHOD
    source = SRC/('k9-adapter-'+METHOD+'.py')
    user = pwd.getpwnam('nobody') if privileged else pwd.getpwuid(os.getuid())
    wd = base/'work-groq'
    wd.mkdir(mode=0o700)
    if privileged:
        os.chown(wd, user.pw_uid, user.pw_gid)

    sys.path.insert(0,str(SRC))
    import k9_runtime as k9
    entry = k9.wire.methods().get(METHOD)
    check(entry is not None, 'release catalogue does not enable groq_vault_api')
    check(entry['provider']=='groq' and entry['env']=='GROQ_API_KEY','shipped catalogue binding')
    worker = k9.Worker('groq', table={METHOD:entry}, adapters=adapters, trusted_uid=os.getuid(),
                       broker_uid=user.pw_uid, run=base)
    accounts = {label:str(uuid4()) for label in ('A','B')}
    conns = {label:str(uuid4()) for label in accounts}
    check_broker_selection(accounts, conns, entry)
    keys = {label:'gsk_'+secrets.token_hex(18) for label in accounts}
    arrived = {label:threading.Event() for label in accounts}
    resume = threading.Event()
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            try:
                label = next((x for x in keys if self.headers.get('Authorization') == 'Bearer '+keys[x]), None)
                check(label and self.path=='/openai/v1/chat/completions' and self.headers['Host']==HOST,'fixed route')
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                prompt = body['messages'][0]['content']
                expected_model = ENTERPRISE if prompt == 'enterprise' else MODEL
                check(body['model'] == expected_model and body['stream'] is False, 'explicit model')
                if expected_model == MODEL:
                    check(body['reasoning_effort'] == 'low' and body['include_reasoning'] is False,
                          'bounded reasoning; only final text requested')
                    check(body['max_completion_tokens'] == (256 if prompt == k9.PROBE_PROMPT else 1800),
                          'explicit token budget')
                else:
                    check('reasoning_effort' not in body and 'include_reasoning' not in body, 'legacy request shape')
                calls.append((label,prompt))
                if prompt in ('hold-A','hold-B'):
                    check(prompt=='hold-'+label,'account pairing')
                    arrived[label].set()
                    check(resume.wait(20),'fixture timeout')
                status = {'redirect':307,'denied':401,'limited':429}.get(prompt,200)
                self.send_response(status)
                if status==307:
                    self.send_header('Location','https://'+HOST+'/not-used')
                self.end_headers()
                answer = ('OK' if prompt==k9.PROBE_PROMPT else label+' reply')
                if prompt=='echo':
                    answer=keys[label]
                content = {'model':ENTERPRISE if prompt=='mismatch' else expected_model,
                           'choices':[{'finish_reason':'length' if prompt=='partial' else 'stop',
                           'message':{'role':'assistant','content':answer}}]}
                self.wfile.write(json.dumps(content).encode())
            except (BrokenPipeError,ConnectionResetError,ssl.SSLEOFError):
                pass

    httpd=ThreadingHTTPServer(('127.0.0.1',443 if privileged else 0),Provider)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert,private)
    httpd.socket=ctx.wrap_socket(httpd.socket,server_side=True)
    if privileged:
        shutil.copyfile(source, candidate)
    else:
        # In a developer checkout use a private TLS peer, retaining Groq's hostname
        # for TLS verification and the Host header. The worker starts the actual
        # adapter entry point with its normal request file and per-account key.
        candidate.write_text(f'''#!/usr/bin/python3 -I
import http.client, runpy, socket, ssl, sys
from pathlib import Path
from types import SimpleNamespace
def audit(event, args):
    if event == 'socket.getaddrinfo' and args[0] != '127.0.0.1':
        raise AssertionError('fixture resolution outside loopback')
    if event == 'socket.connect' and args[1] != ('127.0.0.1', {httpd.server_port}):
        raise AssertionError('fixture connection outside loopback')
sys.addaudithook(audit)
class FixtureTLS(http.client.HTTPSConnection):
    def __init__(self, host, timeout):
        assert host == 'api.groq.com'
        super().__init__(host, timeout=timeout, context=ssl.create_default_context(cafile={str(cert)!r}))
        self._create_connection = lambda *args: socket.create_connection(('127.0.0.1', {httpd.server_port}), timeout)
main = runpy.run_path({str(source)!r})['main']
main.__globals__['http'] = SimpleNamespace(client=SimpleNamespace(HTTPSConnection=FixtureTLS,
                                                               HTTPException=http.client.HTTPException))
main.__globals__['WORKDIR'] = Path({str(wd)!r})
sys.exit(main())
''')
    candidate.chmod(0o755)
    if privileged:
        os.setgroups([]); os.setgid(user.pw_gid); os.setuid(user.pw_uid)
    server=threading.Thread(target=httpd.serve_forever,daemon=True)
    server.start()
    # Synthetic grants replace only broker ticket delivery and vault reads.
    # The worker handles account references, cancellation, files, processes, and the real adapter.
    tickets = {}
    revoked = set()
    prefixes = {x:'bao:qa:nxv-groq:groq:'+METHOD+':'+accounts[x] for x in accounts}
    def fake_rpc(_, msg, **kwargs):
        if msg['action']=='consume':
            return {'released': tickets.pop(msg['ticket'], None) is not None}
        check(msg['action']=='lease' and set(msg)=={'action','ticket'},'ticket-only lease')
        ref=tickets[msg['ticket']]
        if ref in revoked:
            tickets.pop(msg['ticket'])
            return {'error':'not_found'}
        return {'ref':ref}
    def read(ref):
        return next(keys[x] for x in accounts if ref==prefixes[x])
    def invoke(x,prompt,action='work',model=MODEL):
        ticket=str(uuid4()); tickets[ticket]=prefixes[x]
        return worker.handle(user.pw_uid,dict(action=action,account_id=accounts[x],ticket=ticket,
                             model=model,prompt=prompt,connection_id=conns[x]))
    try:
        with patch.object(k9.wire,'rpc',side_effect=fake_rpc), patch.object(k9.local_vault,'read_lease',side_effect=read):
            for x in accounts:
                check(invoke(x,'','probe')=={'text':'OK'},'probe '+x)
            with ThreadPoolExecutor(2) as pool:
                a=pool.submit(invoke,'A','hold-A')
                b=pool.submit(invoke,'B','hold-B')
                try:
                    check(all(e.wait(10) for e in arrived.values()),'concurrent provider requests')
                    # Mirror the broker's committed removal of A's binding before
                    # its worker stop. This fixture does not test the database transaction.
                    revoked.add(prefixes['A'])
                    check(worker.handle(user.pw_uid,{'action':'stop','account_id':accounts['A']})=={'stopped':True},'stop A')
                    check('error' in a.result(timeout=5),'A was cancelled')
                    check(not b.done(),'B still connected')
                finally:
                    resume.set()
                check(b.result(timeout=10)=={'text':'B reply'},'B finished its own request')
            check(invoke('A','after-revocation')=={'error':'not_found'},'A cannot work on a revoked binding')
            check(invoke('B','after-A')=={'text':'B reply'},'B remains usable')
            check(invoke('B','enterprise',model=ENTERPRISE)=={'text':'B reply'},'explicit enterprise selection')
            for prompt,code in [('redirect','provider_failed'),('denied','provider_rejected_key'),
                                ('limited','provider_failed'),('partial','provider_invalid_output'),
                                ('echo','provider_invalid_output'),('mismatch','provider_invalid_output')]:
                check(invoke('B',prompt)=={'error':code},'closed '+prompt)
            count=len(calls)
            for model in ('','unselected'):
                check(invoke('B','blocked',model=model)=={'error':'model_unavailable'},'no fallback')
            check(len(calls)==count==12 and not list(wd.iterdir()) and not worker.groups
                  and not tickets,'no retry or residual work')
    finally:
        resume.set(); httpd.shutdown(); httpd.server_close(); server.join(5)
    print('PASS 2 probes; A/B concurrent; stop A only; revoked A refused, B completes and answers again; '
          'explicit GPT-OSS and enterprise models; 6 closed responses; no model fallback/retry; '
          'empty workdir; external egress disabled.')


if __name__ == '__main__':
    if sys.argv[1:] == ['--local-fixture']:
        with tempfile.TemporaryDirectory() as code, tempfile.TemporaryDirectory(dir='/dev/shm') as data:
            base = Path(data)
            exercise(base, Path(code), *fixture_certificate(base), privileged=False)
    else:
        isolated_linux()
