#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Run through test-deepseek-k9.sh only. Real vault, grants, SQL, broker and worker; synthetic TLS peer."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.server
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_integration_qa as k

METHOD, MODEL = 'deepseek_vault_api', 'deepseek-flash'
PROBE = 'Reply with the single word OK.'


class Peer(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers['content-length'])))
        key = self.headers.get('x-api-key')
        label = server.labels.get(key)
        prompt = body['messages'][0]['content']
        assert self.path == '/anthropic/v1/messages' and self.client_address[0] == '127.0.0.1'
        assert self.headers['anthropic-version'] == '2023-06-01' and body['model'] == MODEL
        assert set(body) == {'model', 'stream', 'messages', 'thinking', 'max_tokens'}
        assert body['stream'] is False and body['thinking'] == {'type': 'disabled'}
        assert body['max_tokens'] == (64 if prompt == PROBE else 2048)
        with server.lock:
            server.events.append((label, prompt))
            barrier = server.barrier
        if prompt == PROBE and barrier:
            barrier.wait(timeout=15)
        answer = 'OK' if prompt == PROBE else '%s/%s' % (label, prompt)
        code = {'reject': 401, 'redirect': 307}.get(prompt, 200) if label else 401
        if prompt == 'bad-probe':
            answer = ''
        data = json.dumps({'type': 'message', 'role': 'assistant', 'model': MODEL, 'stop_reason': 'end_turn',
                           'content': [{'type': 'text', 'text': answer}]}).encode()
        self.send_response(code)
        if code == 307:
            self.send_header('Location', 'https://api.deepseek.com/redirect-forbidden')
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def scenario(s, peer):
    s.setup_db()
    s.sql("""CALL owner_change_setup_roster(UUID(),2,'managers','3','["codex","claude","deepseek"]');
             CALL readiness_bind_selected_managers()""")
    s.services_up()
    consent = s.expect({'action': 'consent_text'}, 200)
    # k9-pripojit-3 (architect, 8. 12. 2026): the text above "Pripojiť" is empty, the click itself is the consent. This
    # revision requires exactly that consent, with no condition on the fixture (R7 of 1ff6e37 and dca28a6, finding N4).
    assert consent == {'version': 'k9-pripojit-3', 'lang': 'sk', 'text': '',
                       'sha256': hashlib.sha256(b'').hexdigest()}, consent
    k.CONSENT.update(consent_version=consent['version'], consent_lang=consent['lang'], consent_sha256=consent['sha256'])
    def connect(label):
        key = next(x for x, name in peer.labels.items() if name == label)
        _, saved = s.store('deepseek', key, 'QA ' + label, model=MODEL)
        acct = saved['account_id']
        assert saved['state'] == 'key_saved' and s.stored('deepseek', acct) == (1, key)
        cid = s.status(acct)['connection_id']
        return acct, cid, s.generation(cid)
    a, ca, ga = connect('A')
    s.verified(a, 1)
    assert s.work(ca, ga, 'first') == {'text': 'A/first'}
    b, cb, gb = connect('B')
    assert a != b and ca != cb and s.entry('deepseek', a) != s.entry('deepseek', b)
    peer.barrier = threading.Barrier(2)
    seen = len(peer.events)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(s.verified, ident, 1) for ident in (a, b)]
        for future in futures:
            future.result(timeout=100)
    peer.barrier = None
    assert sorted(peer.events[seen:]) == [('A', PROBE), ('B', PROBE)]
    assert s.work(cb, gb, 'second') == {'text': 'B/second'}
    count = len(peer.events)
    # Unit 0095: B got a K9 place of its own, A's connection stays bound; a wrong generation of it is refused.
    assert s.sql("SELECT state FROM k9_connection WHERE connection_id='%s'" % ca) == 'active'
    assert s.work(ca, ga + 1, 'stale') == {'error': 'conflict'} and len(peer.events) == count
    wrong = s.work(cb, gb, 'wrong-model', 'other-model')
    assert 'error' in wrong and len(peer.events) == count
    for prompt, code in [('reject', 'provider_rejected_key'), ('redirect', 'provider_failed'),
                         ('bad-probe', 'provider_invalid_output')]:
        count = len(peer.events)
        assert s.work(cb, gb, prompt) == {'error': code}
        assert len(peer.events) == count + 1 and peer.events[-1] == ('B', prompt)
    s.expect({'action': 'remove', 'account_id': a, 'expected_generation': 1, 'confirm': True,
              'request_id': str(uuid.uuid4())}, 200)
    assert s.stored('deepseek', a) == (0, None)
    count = len(peer.events)
    assert 'error' in s.work(ca, ga, 'removed') and len(peer.events) == count
    assert s.work(cb, gb, 'survives') == {'text': 'B/survives'}
    assert peer.events[count:] == [('B', 'survives')]
    assert s.stored('deepseek', b) == (1, next(x for x,name in peer.labels.items() if name == 'B'))
    s.no_leases()
    assert not s.sampler.hits and s.sampler.rounds > 0
    evidence = list(k.QA.answers) + [p.read_bytes() for p in k.QA.logs.iterdir() if p.is_file()]
    evidence.append((k.VAULT_DATA / 'requests.audit').read_bytes())
    for value in [*peer.labels, *k.QA.tokens]:
        assert not any(value.encode() in item for item in evidence)
    return {'distinct_vault_leaves': 2, 'distinct_account_ids': 2, 'distinct_connection_ids': 2,
            'concurrent_verified_accounts': 2, 'overlap_proven_by_tls_barrier': True,
            'selected_work_A_then_B': True, 'first_connection_stays_bound': True, 'wrong_generation_work': 'conflict',
            'after_removing_A_only_B_answered': True,
            'wrong_model_no_request': True, 'redirect_not_followed': True, 'rejected_key_and_malformed_output': True,
            'private_lease_and_work_files_remaining': 0, 'raw_keys_in_checked_outputs': 0,
            'external_routes': 0, 'upstream_model_calls': 0}


def main():
    assert os.geteuid() == 0 and os.environ.get('NEXUS_K9_QA') == '1'
    assert os.getpid() == 1 and socket.if_nameindex() == [(1, 'lo')]
    assert socket.gethostbyname('api.deepseek.com') == '127.0.0.1'
    k.OVERLAY = {'deepseek': (METHOD, 'DEEPSEEK_API_KEY')}
    k.QA.root = Path(tempfile.mkdtemp())
    k.QA.root.chmod(0o755)
    k.QA.logs = k.QA.root / 'logs'
    k.QA.logs.mkdir(mode=0o700)
    k.QA.qa = k.QA.root / 'fixture.py'
    shutil.copyfile(k.__file__, k.QA.qa)
    k.QA.canaries = {label: 'sk-test-' + secrets.token_hex(24) for label in ('A','B')}
    k.prepare_tree()
    source = k.SOURCE / ('k9-adapter-' + METHOD + '.py')
    adapter = k.ADAPTERS / METHOD
    shutil.copyfile(source, adapter)
    adapter.chmod(0o755)
    assert k.sha(source.read_bytes()) == k.sha(adapter.read_bytes())
    sys.path[:0] = [str(k.QA.tree), str(k.TOOLS)]
    import local_vault as vault
    import k9_protocol as wire
    import test_agent_readiness as readiness
    assert wire.methods()[METHOD]['provider'] == 'deepseek'
    bao = k.OpenBao(sys.argv[1], vault)
    bao.start()
    init = vault.call('PUT', 'sys/init', {'secret_shares': 1, 'secret_threshold': 1})
    unseal, root = init['keys_base64'][0], init['root_token']
    k.QA.tokens.extend((unseal, root))
    bao.unseal(unseal)
    vault.provision(root)
    peer = http.server.ThreadingHTTPServer(('127.0.0.1', 443), Peer)
    peer.labels = {key: label for label,key in k.QA.canaries.items()}
    peer.barrier, peer.events, peer.lock = None, [], threading.Lock()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain('/run/mock.pem', '/run/mock.key')
    peer.socket = ctx.wrap_socket(peer.socket, server_side=True)
    threading.Thread(target=peer.serve_forever, daemon=True).start()
    sampler = k.Sampler([*peer.labels, *k.QA.tokens])
    sampler.start()
    result = {}
    def check(local, sock, env, thread, other):
        s = k.Scenario(vault, wire, bao, root, unseal, peer, local, sock, env, sampler)
        s.codex_connection = other
        s.provision()
        try:
            result.update(scenario(s, peer))
        finally:
            s.shutdown()
    try:
        os.environ['NEXUS_QA_REGISTERED'] = '1'
        readiness.run(Path('/usr'), personal_thread_check=check, registered=True)
        assert result
    finally:
        sampler.halt.set()
        peer.shutdown()
        bao.stop()
    print('DEEPSEEK_QA ' + json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # Never include subprocess input, provider bodies, keys, or vault documents in diagnostics.
        print('QA_FAILED', type(exc).__name__, [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)], file=sys.stderr)
        sys.exit(1)
