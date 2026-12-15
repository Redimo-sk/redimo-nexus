# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run bash tools/test-k9-integration.sh --qwen /path/to/bao in a disposable Linux QA."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import traceback
import uuid

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import k9_integration_qa as qa

METHOD = 'qwen_vault_api'
HOST = 'ap-southeast-1.maas.qwencloudapi.com'
# The default item of the shipped list of the method (contract K3 v4 point 6, 2001375): a model outside a valid
# list is model_unsupported.
MODEL = 'qwen3.7-plus'
PROBE = 'Reply with the single word OK.'


def install_fixture_tls(root):
    assert [name for _, name in socket.if_nameindex()] == ['lo']
    # This file is replaced only by a bind mount inside the private mount namespace.
    hosts = root / 'hosts'
    hosts.write_text('127.0.0.1 localhost ' + HOST + '\n::1 localhost\n')
    subprocess.run(['mount', '--bind', hosts, '/etc/hosts'], check=True)
    key, cert = root / 'fixture.key', root / 'fixture.crt'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-keyout', key, '-out', cert, '-subj', '/CN=' + HOST,
                    '-addext', 'subjectAltName=DNS:' + HOST], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(['mount', '--bind', cert, Path(ssl.get_default_verify_paths().cafile).resolve()], check=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    return ctx


class Transport:
    def __init__(self, keys, ctx):
        self.by_key = {qa.sha(key): label for label, key in keys.items()}
        self.calls = []
        self.both = None
        self.b_started = threading.Event()
        self.b_release = threading.Event()
        transport = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                assert self.path == '/compatible-mode/v1/chat/completions' and self.headers['Host'] == HOST
                assert self.headers['Authorization'].startswith('Bearer ')
                label = transport.by_key[qa.sha(self.headers['Authorization'][7:])]
                doc = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert doc == {'model': MODEL, 'stream': False,
                               'messages': [{'role': 'user', 'content': doc['messages'][0]['content']}]}
                prompt = doc['messages'][0]['content']
                if prompt == PROBE:
                    reply = 'OK'
                else:
                    assert prompt in {'A-before', 'B-before', 'B-during', 'B-after'} and prompt.startswith(label)
                    reply = label + '-' + qa.sha(prompt)[:12]
                transport.calls.append((label, prompt))
                if prompt == PROBE and transport.both:
                    transport.both.wait(20)
                if prompt == 'B-during':
                    transport.b_started.set()
                    assert transport.b_release.wait(30)
                answer = json.dumps({'model': MODEL, 'choices': [{'finish_reason': 'stop', 'message':
                                     {'role': 'assistant', 'content': reply}}]}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

        self.server = ThreadingHTTPServer(('127.0.0.1', 443), Handler)
        self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def accounts(s, keys, transport):
    import qwen_limits
    def limits():
        return qwen_limits.collect_vault_v1(s.api)
    s.setup_db()
    s.sql("""CALL owner_change_setup_roster(UUID(),2,'managers','3','["codex","claude","qwen"]');
             CALL readiness_bind_selected_managers()""")
    s.services_up()
    # Contract K3 v4 D1.7: the unfiltered list also names the model change operations.
    assert s.expect({'action': 'list'}, 200) == {'accounts': [], 'operations': ['model_preview', 'model_apply']}
    assert transport.calls == [] and limits() == {'version': 1, 'services': []}
    print('PASS installed before login: adapter integrity and empty account list; zero network requests', flush=True)

    def store(label):
        body, row = s.store('qwen', keys[label], 'QA ' + label, MODEL)
        account = row['account_id']
        assert row['state'] == 'key_saved' and s.stored('qwen', account) == (1, keys[label])
        s.consented(body['request_id'], account, 'store', 1, 'qwen')
        conn = s.status(account)['connection_id']
        return account, conn, s.generation(conn)

    def work(pair, marker):
        assert s.work(pair[1], pair[2], marker, MODEL) == {'text': marker[0] + '-' + qa.sha(marker)[:12]}

    a = store('A')
    assert not transport.calls
    s.verified(a[0], 1)
    work(a, 'A-before')
    b = store('B')
    assert a[0] != b[0] and a[1] != b[1]
    transport.both = threading.Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        probes = [pool.submit(s.verified, pair[0], 1) for pair in (a, b)]
        for future in probes:
            future.result()
    transport.both = None
    work(b, 'B-before')
    snapshot = limits()
    assert snapshot['version'] == 1
    assert {row['connection_id'] for row in snapshot['services']} == {a[1], b[1]}
    assert all(row['provider_id'] == 'qwen' and row['service_id'] == METHOD and row['access_mode'] == 'api'
               and row['windows'] == [{'window_id':'service','label':'Kvóta','status':'unknown','reason':'not_reported'}]
               for row in snapshot['services'])
    b_service = next(row for row in snapshot['services'] if row['connection_id'] == b[1])
    before = len(transport.calls)
    # Unit 0095: B got a K9 place of its own, A's connection stays bound; a wrong generation of it is refused.
    assert s.sql("SELECT state FROM k9_connection WHERE connection_id='%s'" % a[1]) == 'active'
    assert s.work(a[1], a[2] + 1, 'A-old-slot', MODEL) == {'error': 'conflict'}
    # Contract K3 v4 point 7 step 3: '' is the pinned model of B now; another model is refused before any request.
    assert s.work(b[1], b[2], 'B-other-model', 'qwen-other-model') == {'error': 'conflict'}
    assert before == len(transport.calls)
    print('PASS two distinct vault leaves, account and connection IDs; two concurrent account-bound TLS probes; '
          'A and B each answered with its own credential; A stays bound in its own K9 place, a wrong generation of its '
          'connection and another model sent zero requests', flush=True)
    def history(account):
        consent = s.sql("SELECT request_id,action FROM k9_consent WHERE account_id='%s' ORDER BY request_id" % account)
        requests = s.sql("SELECT request_id,action,phase,finished_at FROM k9_request WHERE account_id='%s' "
                         "ORDER BY request_id" % account)
        assert consent and requests
        return consent, requests
    history_b = history(b[0])
    view_b = s.status(b[0])
    assert history_b and history_b != history(a[0])
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(work, b, 'B-during')
        try:
            assert transport.b_started.wait(20)
            removal = {'action': 'remove', 'account_id': a[0], 'expected_generation': 1,
                       'confirm': True, 'request_id': str(uuid.uuid4())}
            assert s.expect(removal, 200) == {'account_id': a[0], 'state': 'removed'}
            assert s.stored('qwen', a[0]) == (0, None)
            assert s.stored('qwen', b[0]) == (1, keys['B'])
            s.expect({'action': 'status', 'account_id': a[0]}, 404, 'not_found')
            before = len(transport.calls)
            s.expect({'action': 'verify', 'account_id': a[0], 'expected_generation': 1,
                      'request_id': str(uuid.uuid4())}, 404, 'not_found')
            assert s.work(a[1], a[2], 'A-removed', MODEL) == {'error': 'not_found'}
            assert before == len(transport.calls)
        finally:
            transport.b_release.set()
        pending.result()
    work(b, 'B-after')
    assert history_b == history(b[0]) and view_b == s.status(b[0])
    assert limits() == {'version':1, 'services':[b_service]}
    print('PASS Qwen limits v1 via the owner K9 route: distinct A/B rows, unsupported counts and reset omitted; '
          'after removal only the identical B row remains', flush=True)
    assert [i['account_id'] for i in s.expect({'action':'list','provider':'qwen'}, 200)['accounts']] == [b[0]]
    assert sorted(transport.calls) == sorted([('A', PROBE), ('A', 'A-before'), ('A', PROBE), ('B', PROBE),
                                              ('B', 'B-before'), ('B', 'B-during'), ('B', 'B-after')])
    s.no_leases()
    assert not any(key.encode() in msg for key in keys.values() for msg in qa.QA.answers)
    print('PASS removed A: no vault metadata or key, reverify and work refused before TLS; '
          'B finished in-flight work and answered again on unchanged connection, generation, request/consent history and key; '
          'TLS counts A=3 B=4; request/lease residue=0; credentials in captured console outputs=0', flush=True)


def run(bao):
    assert os.geteuid() == 0 and os.environ.get('NEXUS_K9_QA') == '1'
    for mount in ('/run', '/var/lib/redimo-nexus-vault', '/etc/redimo-nexus'):
        assert subprocess.check_output(['findmnt','-f','-n','-o','FSTYPE','--mountpoint',mount]).strip() == b'tmpfs'
    assert [name for _, name in socket.if_nameindex()] == ['lo']
    q = qa.QA
    q.root = Path(tempfile.mkdtemp(dir='/run', prefix='qwen-k9-'))
    q.root.chmod(0o755)
    q.logs = q.root / 'logs'
    q.logs.mkdir(mode=0o700)
    q.qa = q.root / 'k9_integration_qa.py'
    shutil.copyfile(qa.__file__, q.qa)
    qa.OVERLAY = {'qwen': (METHOD, 'OPENAI_API_KEY')}
    source = qa.SOURCE / ('k9-adapter-' + METHOD + '.py')
    expected = [line.split()[0] for line in (qa.SOURCE/'SHA256SUMS').read_text().splitlines()
                if line.split()[-1] == source.name]
    assert expected == [hashlib.sha256(source.read_bytes()).hexdigest()]
    spec = json.loads((qa.SOURCE/'k9-methods.json').read_text())['methods'][METHOD]
    assert (spec['provider'], spec['env']) == ('qwen', 'OPENAI_API_KEY')
    assert [item['id'] for item in spec['models'] if item.get('default') is True] == [MODEL]
    qa.prepare_tree()
    installed = qa.ADAPTERS / METHOD
    shutil.copyfile(source, installed)
    assert expected == [hashlib.sha256(installed.read_bytes()).hexdigest()]
    assert installed.stat().st_uid == 0 and installed.stat().st_mode & 0o777 == 0o755
    keys = {label: 'sk-ws-' + secrets.token_hex(24) for label in ('A','B')}
    transport = Transport(keys, install_fixture_tls(q.root))
    sys.path[:0] = [str(q.tree), str(qa.TOOLS)]
    import k9_protocol as wire
    import local_vault as vault
    import test_agent_readiness
    bao = qa.OpenBao(bao, vault)
    try:
        bao.start()
        init = vault.call('PUT', 'sys/init', {'secret_shares': 1, 'secret_threshold': 1})
        token, unseal = init['root_token'], init['keys_base64'][0]
        bao.unseal(unseal)
        vault.provision(token)
        def check(local, sock, env, *unused):
            s = qa.Scenario(vault, wire, bao, token, unseal, transport, local, sock, env, qa.Sampler(keys.values()))
            try:
                s.provision()
                accounts(s, keys, transport)
            finally:
                s.shutdown()
        os.environ['NEXUS_QA_REGISTERED'] = '1'
        test_agent_readiness.run(Path('/usr'), personal_thread_check=check, registered=True)
    finally:
        bao.stop()
        transport.server.shutdown()
        transport.server.server_close()
    print('PASS Qwen K9 account lifecycle: real local OpenBao, MariaDB and K9 broker/worker; loopback TLS only', flush=True)


if __name__ == '__main__':
    try:
        run(sys.argv[1])
    except Exception as exc:
        # Keep assertions, credentials and subprocess output out of an exported QA log.
        print('FAIL', type(exc).__name__, ' '.join(f'{f.name}:{f.lineno}' for f in traceback.extract_tb(exc.__traceback__)),
              file=sys.stderr)
        sys.exit(1)
