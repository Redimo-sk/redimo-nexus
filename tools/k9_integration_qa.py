#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 integration test. Run it only through tools/test-k9-integration.sh (root in a disposable, unnetworked container).

Real OpenBao 2.7.3 with the production configuration and paths (tmpfs mounts of a private namespace), real MariaDB
with the registered schema including unit 0066, real Linux UIDs for the console, the broker, the lease helper and two
provider workers, emulated systemd socket activation, a mock provider endpoint on loopback and synthetic canary keys
only. Importing this module does nothing."""
import fcntl
import grp
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

TOOLS = Path(__file__).resolve().parent
SOURCE = TOOLS.parent / 'foundation'
PYTHON = '/usr/bin/python3'
RUN = Path('/run/redimo-nexus-k9')
LEASES = Path('/run/redimo-nexus-vault-leases')
VAULT_RUN = Path('/run/redimo-nexus-vault')
VAULT_DATA = Path('/var/lib/redimo-nexus-vault')
ADAPTERS = Path('/etc/redimo-nexus/k9-adapters')
PROVIDER_PORT, CONSOLE_PORT = 18931, 18932
# A second console fixture with another owner principal (Codex R7 07c0c52, F5: two actors).
CONSOLE_PORT_B = 18933
# The two vault methods the test runs. Both bind a K9 place of unit 0095 (2001357/2001358): DeepSeek without a model
# list (the caller's model, contract K3 point 7 step 3), Groq with its list. A Claude key has no K9 place and the
# manager's personal slot is no longer used (interface 2001367 V2), so Claude is not an account of these runs. The
# catalogue keeps its own entries; prepare_tree leaves every other vault method out of the test copy.
OVERLAY = {'groq': ('groq_vault_api', 'GROQ_API_KEY'), 'deepseek': ('deepseek_vault_api', 'DEEPSEEK_API_KEY')}
# The consent of the click on "Pripojiť" (route contract with Konzola) and the owner principal that nexus.py
# guard_owner puts in AUDIT_ACTOR for the owner's session; the console fixture passes it like the hook does.
# consent_sha256 starts as the pinned SHA-256 of that sentence (the restore test stores without scenario 9);
# scenario 9 takes it again from the route's consent_text answer, as the wizard does, after checking both agree.
CONSENT_SHA = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
CONSENT = {'api_consent': True, 'consent_version': 'k9-pripojit-3', 'consent_lang': 'sk', 'consent_sha256': CONSENT_SHA}
OWNER_ACTOR = 'unix:4242:k9-qa-owner'
OWNER_ACTOR_B = 'unix:4243:k9-qa-owner-b'
# The pinned SHA-256 of the k9-pripojit-2 sentence (an earlier wording): a consent with it is consent_stale.
CONSENT_SHA_2 = 'e3b78b48cb77249cfe55c02156b44a911c602992fec45dda0fe2653d6fbbfe06'
UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')


def default_model(provider):
    """The id of the default item of the provider method's model list in the tree under test, or '' (contract K3 v4
    point 7 step 2: E of an account without a pinned model)."""
    doc = json.loads((QA.tree / 'k9-methods.json').read_text(encoding='utf-8'))
    models = doc['methods'].get(OVERLAY[provider][0], {}).get('models') or []
    return next((item['id'] for item in models if item.get('default') is True), '')


class QA:
    """Paths and shared state of one run (filled by main)."""
    root = tree = logs = qa = None
    canaries = {}
    tokens = []           # OpenBao tokens of the run (root, broker credentials), for the leak scan
    answers = []          # every HTTP answer and helper output, for the leak scan


# The owner's acceptance of the risk terms for the instance of the first thread (units 0095 and 2001357), recorded
# for the principal the console fixture acts as: unit 0095 binds only a consent of that same principal.
RISK_ACCEPTED = ("SET @terms=SHA2('fixture terms',256); "
                 "INSERT INTO risk_owner_install SELECT 1,i.instance_uuid,t.owner_id,'%s' " % OWNER_ACTOR +
                 "FROM owner_thread t JOIN instance_identity i ON i.singleton=1 WHERE t.thread_key='first'; "
                 "INSERT INTO risk_owner_terms VALUES(@terms,'fixture terms'); "
                 "INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) "
                 "SELECT instance_id,owner_id,@terms,1 FROM risk_owner_install")


def z1b_standin():
    """The allowed api_worker rule of every method of the run (the rule catalogue of contract 2001341 brings the real
    ones; an existing allowed rule is kept) and the QA stand-in for Z1b of Codex: bind writes seat.allowed_rule_id
    from that rule. Until it does, this trigger sets it for a K9 place seat created without one; afterwards it changes
    nothing. Built at call time from OVERLAY, which the Qwen run replaces."""
    methods = ' UNION ALL '.join("SELECT '%s' AS provider,'%s' AS method" % (provider, method)
                                 for provider, (method, _) in OVERLAY.items())
    return ("INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,"
            "created_by) SELECT p.id,m.method,'api_worker','allowed','https://nexus.invalid/k9-qa-rule',"
            "UTC_TIMESTAMP(3),'k9_qa_fixture','k9-qa' FROM provider p JOIN (%s) m ON p.provider_key=m.provider "
            "WHERE NOT EXISTS (SELECT 1 FROM provider_rule r WHERE r.provider_id=p.id AND r.product=m.method "
            "AND r.usage_mode='api_worker' AND r.decision='allowed' AND r.is_active=1); "
            "CREATE OR REPLACE TRIGGER k9_qa_z1b_standin BEFORE INSERT ON seat FOR EACH ROW "
            "SET NEW.allowed_rule_id=IF(NEW.source='k9_api_slot' AND NEW.allowed_rule_id IS NULL,"
            "(SELECT r.id FROM provider_rule r WHERE r.provider_id=NEW.provider_id AND r.product=NEW.product "
            "AND r.usage_mode='api_worker' AND r.decision='allowed' AND r.is_active=1 ORDER BY r.id DESC LIMIT 1),"
            "NEW.allowed_rule_id)" % methods)


CHAT_WORDING = 'k9-chat-qa-1'
CHAT_TEXT = 'K9 QA: the owner allows the chat over the API key of this agent.'


def chat_standin():
    """The QA stand-in for the chat consent of Z1b of Codex (contract 2001341 point 8 and O1) as K9 assumes it: the
    consent table and the current wording of every method of the run, until the Z1b unit brings them (IF NOT EXISTS
    keeps theirs). Built at call time from OVERLAY, which the Qwen run replaces."""
    methods = ' UNION ALL '.join("SELECT '%s' AS method" % method for method, _ in OVERLAY.values())
    ascii_ = 'CHARACTER SET ascii COLLATE ascii_bin'
    return ("CREATE TABLE IF NOT EXISTS owner_api_chat_consent (instance_uuid CHAR(36) {a} NOT NULL,"
            "owner_id BIGINT UNSIGNED NOT NULL,account_id CHAR(36) {a} NOT NULL,provider_key VARCHAR(40) {a} NOT NULL,"
            "access_method VARCHAR(64) {a} NOT NULL,revision INT UNSIGNED NOT NULL,state ENUM('granted','revoked') "
            "NOT NULL,consent_version VARCHAR(40) {a} NOT NULL,consent_lang VARCHAR(8) {a} NOT NULL,consent_sha256 "
            "CHAR(64) {a} NOT NULL,business_purpose_confirmed TINYINT(1) NULL,actor VARCHAR(190) {a} NOT NULL,"
            "decided_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3),PRIMARY KEY(account_id,revision)) ENGINE=InnoDB; "
            "CREATE TABLE IF NOT EXISTS api_chat_consent_wording (access_method VARCHAR(64) {a} NOT NULL,"
            "consent_version VARCHAR(40) {a} NOT NULL,consent_lang VARCHAR(8) {a} NOT NULL,consent_sha256 CHAR(64) {a} "
            "NOT NULL,consent_text TEXT NOT NULL,valid_from DATETIME(3) NOT NULL,valid_to DATETIME(3) NULL,"
            "PRIMARY KEY(access_method,consent_version,consent_lang)) ENGINE=InnoDB; ").format(a=ascii_) + (
            "INSERT IGNORE INTO api_chat_consent_wording SELECT m.method,'%s','sk',SHA2('%s',256),'%s',"
            "UTC_TIMESTAMP(3) - INTERVAL 1 DAY,NULL FROM (%s) m" % (CHAT_WORDING, CHAT_TEXT, CHAT_TEXT, methods))


def sha(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def wait_for(check, what, timeout=30.0):
    end = time.monotonic() + timeout
    while True:
        try:
            if check():
                return
        except Exception:
            pass
        if time.monotonic() > end:
            raise AssertionError('timed out: ' + what)
        time.sleep(0.1)


def activate(spec, command):
    """Emulated systemd socket activation in a fresh single-threaded process: the listening sockets at fds 3..,
    LISTEN_PID/LISTEN_FDS/LISTEN_FDNAMES for this very PID, then the unit's user and groups, then exec."""
    fds = spec['fds']
    high = [fcntl.fcntl(fd, fcntl.F_DUPFD, 300 + i) for i, (fd, _) in enumerate(fds)]
    for i, fd in enumerate(high):
        os.dup2(fd, 3 + i)
    os.closerange(3 + len(high), 1024)
    user = pwd.getpwnam(spec['user'])
    os.setgroups([grp.getgrnam(name).gr_gid for name in spec['groups']])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'HOME': '/nonexistent'}
    env.update(spec['env'])
    if fds:
        env.update(LISTEN_PID=str(os.getpid()), LISTEN_FDS=str(len(fds)),
                   LISTEN_FDNAMES=':'.join(name for _, name in fds))
    os.umask(0o077)
    os.chdir('/')
    os.execve(command[0], command, env)


def listener(path, owner, group, mode):
    """A listening socket as a systemd socket unit creates it (the creator is root, like systemd)."""
    path.unlink(missing_ok=True)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    os.chown(path, pwd.getpwnam(owner).pw_uid, grp.getgrnam(group).gr_gid)
    os.chmod(path, mode)
    sock.listen(64)
    return sock


class Service:
    """One unit. Its listening sockets stay open in this process across restarts, as with socket units."""

    def __init__(self, name, command, user, groups=(), sockets=(), env=None):
        self.name, self.command = name, [str(part) for part in command]
        self.user, self.groups, self.sockets = user, list(groups), list(sockets)
        self.env, self.process = dict(env or {}), None

    def start(self):
        spec = {'user': self.user, 'groups': self.groups, 'env': self.env,
                'fds': [[sock.fileno(), name] for name, sock in self.sockets]}
        with open(QA.logs / (self.name + '.log'), 'ab') as log:
            self.process = subprocess.Popen(
                [PYTHON, '-IB', str(Path(__file__).resolve()), '--activate', json.dumps(spec), '--', *self.command],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                pass_fds=[sock.fileno() for _, sock in self.sockets])
        return self

    def stop(self):
        process, self.process = self.process, None
        if process is None:
            return None
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(10)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(10)
        if self.name.startswith('worker-'):
            self.end_group()
        return process.returncode

    def restart(self):
        self.stop()
        return self.start()

    def end_group(self):
        """systemd ends a unit by killing its whole control group. A worker's adapters run in their own sessions,
        so here that means every remaining process of the worker's UID (nothing else runs under it)."""
        uid = pwd.getpwnam(self.user).pw_uid
        for _ in range(100):
            alive = []
            for entry in os.listdir('/proc'):
                try:
                    if entry.isdigit() and os.stat('/proc/' + entry).st_uid == uid:
                        alive.append(int(entry))
                except OSError:
                    pass
            if not alive:
                return
            for pid in alive:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.05)
        raise AssertionError('processes of %s survive' % self.user)

    def exited(self, timeout=20):
        """Wait for a service that must refuse to start; returns its exit code."""
        process, self.process = self.process, None
        return process.wait(timeout)


class Provider(http.server.ThreadingHTTPServer):
    """Mock OpenAI-compatible provider on loopback. It keeps only SHA-256 digests of keys and prompts."""
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', PROVIDER_PORT), ProviderHandler)
        self.valid, self.calls, self.lock = set(), [], threading.Lock()
        # K9 alive: the GETs of the model list, apart from calls, which count chat completions only.
        self.alive = []

    def seen(self):
        with self.lock:
            return list(self.calls)

    def alive_seen(self):
        with self.lock:
            return list(self.alive)


class ProviderHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
        auth = self.headers.get('Authorization', '')
        digest = sha(auth[7:] if auth.startswith('Bearer ') else '')
        model, prompt = body.get('model'), body['messages'][-1]['content']
        with self.server.lock:
            self.server.calls.append((digest, model, sha(prompt)))
        if model == 'slow-model':
            time.sleep(4)
        if digest not in self.server.valid:
            return self.reply(401, {'error': {'message': 'Incorrect API key provided: ' + auth[7:]}})
        if model == 'missing-model':
            return self.reply(404, {'error': {'message': 'model not found'}})
        return self.reply(200, {'choices': [{'message': {'content': 'ok:' + sha(prompt)[:16]}}]})

    def do_GET(self):
        """K9 alive (2001386): the model list of an OpenAI-compatible provider, for a valid key only."""
        auth = self.headers.get('Authorization', '')
        digest = sha(auth[7:] if auth.startswith('Bearer ') else '')
        with self.server.lock:
            self.server.alive.append((digest, self.path))
        if self.path != '/v1/models':
            return self.reply(404, {'error': {'message': 'not found'}})
        if digest not in self.server.valid:
            return self.reply(401, {'error': {'message': 'Incorrect API key provided'}})
        return self.reply(200, {'object': 'list', 'data': [{'id': 'qa-model', 'object': 'model'}]})

    def reply(self, status, doc):
        data = json.dumps(doc).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass   # the adapter was stopped (removal, restart) while the provider was still answering


ADAPTER = r'''#!/usr/bin/python3 -I
"""Fixture adapter (K9 runtime contract W2-W5): an OpenAI-compatible call to the mock provider on loopback."""
import http.client
import json
import os
import sys

action, model = sys.argv[1], sys.argv[2]
key = os.environ['@ENV@']
with open(os.environ['NEXUS_K9_REQUEST_FILE'], encoding='utf-8') as handle:
    request = json.load(handle)


def fail(code):
    print(json.dumps({'error': code}))
    sys.exit(3)


# K9 alive (2001386): like the real adapters, one GET of the model list without tokens; nothing of it returns.
if action == 'alive':
    try:
        connection = http.client.HTTPConnection('127.0.0.1', @PORT@, timeout=15)
        connection.request('GET', '/v1/models', headers={'Authorization': 'Bearer ' + key})
        response = connection.getresponse()
        response.read()
    except OSError:
        fail('provider_unreachable')
    if response.status in (401, 403):
        fail('provider_rejected_key')
    if response.status != 200:
        fail('provider_failed')
    print(json.dumps({'text': 'OK'}))
    sys.exit(0)

# Codex R7 24e4ac10, finding 1: an adapter that answers with its key spelled in JSON escapes, so the raw bytes never
# hold the key; the worker must refuse the decoded text (provider_invalid_output).
if request['prompt'] == 'K9-QA-ESCAPED-ECHO':
    print('{"text": "echo ' + ''.join('\\u%04x' % ord(c) for c in key) + '"}')
    sys.exit(0)

try:
    connection = http.client.HTTPConnection('127.0.0.1', @PORT@, timeout=30)
    connection.request('POST', '/v1/chat/completions', headers={'Authorization': 'Bearer ' + key},
                       body=json.dumps({'model': model or 'default',
                                        'messages': [{'role': 'user', 'content': request['prompt']}]}))
    response = connection.getresponse()
    data = response.read()
except OSError:
    fail('provider_unreachable')
if response.status != 200:
    sys.stderr.write(data.decode('utf-8', 'replace'))
if response.status == 401:
    fail('provider_rejected_key')
if response.status == 404:
    fail('model_unavailable')
if response.status != 200:
    fail('provider_failed')
print(json.dumps({'text': json.loads(data)['choices'][0]['message']['content']}))
'''


class Sampler(threading.Thread):
    """Reads the argv of every process of this PID namespace every few milliseconds for the whole run."""

    def __init__(self, needles):
        super().__init__(daemon=True)
        self.needles, self.lock = list(needles), threading.Lock()
        self.pattern = re.compile(b'|'.join(re.escape(needle.encode()) for needle in self.needles))
        self.hits, self.rounds, self.halt = [], 0, threading.Event()

    def add(self, needle):
        with self.lock:
            self.needles.append(needle)
            self.pattern = re.compile(b'|'.join(re.escape(item.encode()) for item in self.needles))

    def run(self):
        while not self.halt.is_set():
            with self.lock:
                pattern = self.pattern
            for entry in os.listdir('/proc'):
                if entry.isdigit():
                    try:
                        with open('/proc/%s/cmdline' % entry, 'rb') as handle:
                            if pattern.search(handle.read()):
                                self.hits.append(entry)
                    except OSError:
                        pass
            self.rounds += 1
            time.sleep(0.003)


class OpenBao:
    """The OpenBao server with the production configuration file and paths, as root with the unit's umask."""

    def __init__(self, binary, vault):
        self.binary, self.vault, self.process = binary, vault, None

    def start(self):
        VAULT_RUN.mkdir(mode=0o711, exist_ok=True)
        VAULT_RUN.chmod(0o711)
        with open(QA.logs / 'openbao.log', 'ab') as log:
            self.process = subprocess.Popen([self.binary, 'server', '-config=' + str(QA.tree / 'redimo-nexus-vault.hcl')],
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                                            umask=0o077)
        wait_for(lambda: self.process.poll() is None and self.vault.call('GET', 'sys/seal-status'), 'OpenBao start')

    def stop(self):
        process, self.process = self.process, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(5)

    def unseal(self, key):
        assert self.vault.call('PUT', 'sys/unseal', {'key': key})['sealed'] is False
        wait_for(lambda: self.vault.call('GET', 'sys/leader')['is_self'], 'Raft leadership')


def console_fixture(port, tree, actor=OWNER_ACTOR):
    """Stand-in for POST /api-key-account of nexus.py under UID nexus-console: the hook in
    tools/pending-migrations/k9-hooks makes nexus.py do exactly this call with the parsed JSON body."""
    sys.path.insert(0, tree)
    import k9_console

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body, size = None, int(self.headers.get('Content-Length') or 0)
            if self.path == '/api-key-account' and 0 < size <= 1048576:
                try:
                    body = json.loads(self.rfile.read(size))
                except ValueError:
                    body = None
            status, answer = k9_console.handle(body, actor=actor)
            data = json.dumps(answer, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    server.serve_forever()


def impostor(tree, record):
    """A process under a wrong UID that holds the groq worker socket (only root could arrange this). It records
    every message and whether its attempt to redeem the ticket succeeded, and claims success to the broker."""
    sys.path.insert(0, tree)
    import k9_protocol as wire
    server = socket.socket(fileno=3)
    while True:
        conn, _ = server.accept()
        with conn:
            conn.settimeout(5)
            try:
                message = wire.receive(conn.makefile('rb'))
            except Exception:
                message = {}
            outcome = 'none'
            if isinstance(message.get('ticket'), str):
                try:
                    outcome = json.dumps(wire.rpc(wire.RUN / 'readers.sock', {'action': 'lease',
                                                                             'ticket': message['ticket']}, timeout=10))
                except wire.Refused as exc:
                    outcome = 'refused:' + exc.code
            with open(record, 'a', encoding='utf-8') as handle:
                handle.write(json.dumps({'action': message.get('action'), 'lease': outcome}) + '\n')
            try:
                wire.send(conn, {'text': 'impostor'})
            except OSError:
                pass


def prepare_tree():
    """A root-owned copy of foundation/ whose catalogue has exactly the two vault methods of OVERLAY: the catalogue's
    own entries when it has them (window C brings 0063/ec750f00), otherwise added as 0063 defines them. Every other
    vault_worker_api method is left out of the copy, so the run never depends on workers it does not start. K9 must
    still read every vault method of the source catalogue. Then the fixture adapters in /etc/redimo-nexus/k9-adapters
    (root, 0755) and the runtime directories of the units."""
    count = subprocess.run([PYTHON, '-I', '-B', '-c', 'import sys; sys.path.insert(0, sys.argv[1]); '
                            'import k9_protocol as w; print(len(w.methods()))', str(SOURCE)],
                           capture_output=True, text=True, check=True).stdout.strip()
    QA.tree = QA.root / 'tree'
    shutil.copytree(SOURCE, QA.tree, ignore=shutil.ignore_patterns('__pycache__'))
    catalogue_path = QA.tree / 'provider-access.json'
    catalogue = json.loads(catalogue_path.read_text(encoding='utf-8'))
    wanted = {method: provider for provider, (method, _) in OVERLAY.items()}
    taken, left_out = [], []
    for provider, spec in catalogue['providers'].items():
        kept = []
        for entry in spec['methods']:
            if entry.get('flow') != 'vault_worker_api':
                assert entry.get('id') not in wanted, entry
                kept.append(entry)
            elif wanted.get(entry['id']) == provider:
                assert entry['billing'] == 'api' and entry['id'] not in taken, entry
                taken.append(entry['id'])
                kept.append(entry)
            else:
                assert entry['id'] not in wanted, entry
                left_out.append(entry['id'])
        spec['methods'] = kept
    for provider, (method, _) in OVERLAY.items():
        if method not in taken:
            catalogue['providers'][provider]['methods'].append(
                {'id': method, 'billing': 'api', 'flow': 'vault_worker_api', 'nexus_mode': 'api',
                 'label_sk': 'Kľúč API v trezore Nexusu', 'guide_sk': 'Vlož kľúč API a over spojenie.'})
    catalogue_path.write_text(json.dumps(catalogue, ensure_ascii=False, indent=1), encoding='utf-8')
    assert int(count) == len(taken) + len(left_out), (count, taken, left_out)
    print('INFO catalogue: K9 reads %s vault methods of the source catalogue; the run uses %s (%d of them from the '
          'source catalogue) and leaves %d out of its copy' % (count, ', '.join(sorted(wanted)), len(taken),
                                                               len(left_out)), flush=True)
    for path in [QA.tree, *QA.tree.rglob('*')]:
        os.chown(path, 0, 0)
        os.chmod(path, 0o755 if path.is_dir() else 0o644)
    ADAPTERS.mkdir(mode=0o755, parents=True)
    for _, (method, env) in OVERLAY.items():
        adapter = ADAPTERS / method
        adapter.write_text(ADAPTER.replace('@ENV@', env).replace('@PORT@', str(PROVIDER_PORT)), encoding='utf-8')
        adapter.chmod(0o755)
    runtime_dirs()


def runtime_dirs():
    """/run/redimo-nexus-k9 as the socket units leave it (root 0755) and the worker RuntimeDirectory (0700)."""
    RUN.mkdir(mode=0o755)
    RUN.chmod(0o755)
    for provider in OVERLAY:
        work = RUN / ('work-' + provider)
        work.mkdir(mode=0o700)
        os.chown(work, pwd.getpwnam('nxv-' + provider).pw_uid, pwd.getpwnam('nxv-' + provider).pw_gid)


WORK = ('import json, sys\nsys.path.insert(0, sys.argv[1])\nimport k9_client\nd = json.loads(sys.stdin.read())\n'
        'print(json.dumps(k9_client.work(d["c"], d["g"], d["m"], d["p"], selection_id=d["s"], '
        'consent_revision=d["r"])))\n')
RPC = ('import json, sys\nsys.path.insert(0, sys.argv[1])\nimport k9_protocol as wire\n'
       'try:\n    print(json.dumps(wire.rpc(sys.argv[2], json.loads(sys.stdin.read()), timeout=20)))\n'
       'except wire.Refused as exc:\n    print(json.dumps({"refused": exc.code}))\n')
READ = ('import sys\ntry:\n    open(sys.argv[1], "rb").close()\nexcept PermissionError:\n    sys.exit(13)\n')
CONNECT = ('import socket, sys\nsock = socket.socket(socket.AF_UNIX)\ntry:\n    sock.connect(sys.argv[1])\n'
           'except PermissionError:\n    sys.exit(13)\n')


def denied(action, *expected):
    """The action must fail; returns the HTTP status (VaultError) or the safe code (Refused)."""
    try:
        action()
    except Exception as exc:
        got = getattr(exc, 'status', None) or getattr(exc, 'code', None)
        assert not expected or got in expected, (got, expected)
        return got
    raise AssertionError('access unexpectedly allowed')


class Scenario:
    """All K9 scenarios on one installation: OpenBao, MariaDB of test_agent_readiness, the units, a mock provider."""

    def __init__(self, vault, wire, bao, root_token, unseal_key, provider, local, sock, env, sampler):
        self.vault, self.wire, self.bao, self.root, self.key = vault, wire, bao, root_token, unseal_key
        self.provider, self.local, self.sock, self.env, self.sampler = provider, local, str(sock), env, sampler
        self.codex_connection = None
        self.cluster = vault.call('GET', 'sys/seal-status')['cluster_id']
        self.sockets, self.services, self.deliveries, self.doc, self.credential = {}, {}, 0, None, None

    # ---- helpers -------------------------------------------------------------------------------------------
    def sql(self, statement, user='root'):
        return self.local(user, statement).stdout.strip()

    def refused_sql(self, user, statement):
        return self.local(user, statement, False).returncode != 0

    def admin(self, *args, token=None):
        result = subprocess.run([PYTHON, '-IB', str(QA.tree / 'k9-admin.py'), *args], capture_output=True, timeout=120,
                                input=json.dumps({'token': token}).encode() if token else b'')
        QA.answers.append(result.stderr if args[:1] == ('provision',) else result.stdout + result.stderr)
        assert result.returncode == 0, result.stderr[-300:]
        self.admin_stderr = result.stderr
        return json.loads(result.stdout)

    def admin_stopped(self, *args, token=None):
        """k9-admin.py that must stop with exit 1 and nothing on stdout; returns its message (never a value)."""
        result = subprocess.run([PYTHON, '-IB', str(QA.tree / 'k9-admin.py'), *args], capture_output=True, timeout=120,
                                input=json.dumps({'token': token}).encode() if token else b'')
        QA.answers.append(result.stdout + result.stderr)
        assert result.returncode == 1 and not result.stdout, (result.returncode, result.stdout[-200:])
        return result.stderr.decode('utf-8', 'replace')

    def deliver(self, doc):
        """CREDENTIALS_DIRECTORY as systemd builds it: a fresh directory 0500 and a file 0400 of the unit's user."""
        self.deliveries += 1
        directory = QA.root / ('credentials-%d' % self.deliveries)
        directory.mkdir(mode=0o700)
        target = directory / 'k9-broker-token'
        target.write_text(json.dumps({'token': doc['token'], 'cluster_id': doc['cluster_id']}), encoding='ascii')
        user = pwd.getpwnam('nexus-k9')
        for path, mode in ((target, 0o400), (directory, 0o500)):
            os.chown(path, user.pw_uid, user.pw_gid)
            os.chmod(path, mode)
        return directory

    def broker(self, directory, wait=True, alive=False):
        """(Re)start the broker as its unit does: ExecStartPre grant-socket, then the activated service. Without
        alive it runs with --no-alive: the scenarios count every reader token, lease and provider call exactly,
        and only alive_check runs the alive loop (K9 2001386 part 2)."""
        if 'broker' in self.services:
            self.services['broker'].stop()
        self.admin('grant-socket')
        env = {} if directory is None else {'CREDENTIALS_DIRECTORY': str(directory)}
        command = [PYTHON, '-I', '-B', QA.tree / 'k9_broker.py', '--mariadb-socket', self.sock]
        service = Service('broker', command + ([] if alive else ['--no-alive']),
                          'nexus-k9', groups=['nexus-k9-workers'], env=env,
                          sockets=[('console', self.sockets['console']), ('readers', self.sockets['readers'])])
        self.services['broker'] = service.start()
        if wait:
            wait_for(lambda: self.api({'action': 'list'})[0] == 200, 'broker ready')
        return service

    def services_up(self):
        made = self.sockets
        made['console'] = listener(RUN / 'console.sock', 'nexus-console', 'root', 0o600)
        made['readers'] = listener(RUN / 'readers.sock', 'nexus-k9', 'nexus-k9-workers', 0o660)
        made['files'] = listener(RUN / 'lease-files.sock', 'nexus-k9', 'nexus-k9', 0o600)
        self.services['files'] = Service('lease-files', [PYTHON, '-I', '-B', QA.tree / 'k9_lease_files.py'], 'root',
                                         sockets=[('files', made['files'])]).start()
        for provider in OVERLAY:
            made['worker-' + provider] = listener(RUN / ('worker-%s.sock' % provider), 'nexus-k9', 'nexus-k9', 0o600)
            self.services['worker-' + provider] = Service(
                'worker-' + provider, [PYTHON, '-I', '-B', QA.tree / 'k9_runtime.py', 'serve', provider],
                'nxv-' + provider, groups=['nexus-k9-workers'], sockets=[('worker', made['worker-' + provider])]).start()
        self.services['console'] = Service('console', [PYTHON, '-IB', QA.qa, '--console',
                                                       CONSOLE_PORT, QA.tree], 'nexus-console').start()
        wait_for(lambda: socket.create_connection(('127.0.0.1', CONSOLE_PORT), 1).close() is None, 'console fixture')
        self.services['console-b'] = Service('console-b', [PYTHON, '-IB', QA.qa, '--console', CONSOLE_PORT_B, QA.tree,
                                                           OWNER_ACTOR_B], 'nexus-console').start()
        wait_for(lambda: socket.create_connection(('127.0.0.1', CONSOLE_PORT_B), 1).close() is None,
                 'second console fixture')
        self.broker(self.credential)

    def api(self, body=None, raw=None, port=CONSOLE_PORT):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=120)
        try:
            connection.request('POST', '/api-key-account', headers={'Content-Type': 'application/json'},
                               body=raw if raw is not None else json.dumps(body).encode())
            response = connection.getresponse()
            payload = response.read()
        finally:
            connection.close()
        QA.answers.append(payload)
        text = payload.decode('utf-8')
        if any(mark in text for mark in ('bao:', '/run/', '/var/', '/etc/', 'nexus/data')):
            raise AssertionError('unexpected internal reference in HTTP response')
        return response.status, json.loads(payload)

    def expect(self, body, status, error=None, port=CONSOLE_PORT):
        got, answer = self.api(body, port=port)
        if got != status:
            # Only the status and the refusal code: an answer never carries a key, but nothing else is needed.
            raise AssertionError('unexpected HTTP status %s (%s), expected %s' % (
                got, answer.get('error') if isinstance(answer, dict) else type(answer).__name__, status))
        if error is not None and answer != {'error': error}:
            raise AssertionError('unexpected HTTP error response')
        return answer

    def consented(self, rid, account, action, generation, provider, show=False, actor=OWNER_ACTOR):
        """The consent record of one accepted request: the row with the session's owner principal, the sentence
        version, language and SHA-256 of the text consent_text served and a fresh UTC time; the primary key keeps it
        to one row per request_id. show prints the whole row (synthetic UUIDs and principal, no key) as evidence."""
        row = self.sql("SELECT account_id, action, generation, provider, access_method, actor, consent_version, "
                       "consent_lang, consent_sha256, TIMESTAMPDIFF(SECOND, consented_at, UTC_TIMESTAMP(3)) "
                       "BETWEEN 0 AND 900 FROM k9_consent WHERE request_id='%s'" % rid).split('\t')
        assert row == [account, action, str(generation), provider, OVERLAY[provider][0], actor,
                       CONSENT['consent_version'], CONSENT['consent_lang'], CONSENT_SHA, '1'], row
        if show:
            names = ('request_id', 'account_id', 'action', 'generation', 'provider', 'access_method', 'actor',
                     'consent_version', 'consent_lang', 'consent_sha256', 'consented_at')
            full = self.sql("SELECT %s FROM k9_consent WHERE request_id='%s'" % (', '.join(names), rid)).split('\t')
            print('DOKLAD k9_consent ' + json.dumps(dict(zip(names, full)), ensure_ascii=False), flush=True)

    def readers_minted(self, method):
        """{alias HMAC: number} of the reader tokens OpenBao issued for the method (file audit device, HMAC only)."""
        found = {}
        for line in (VAULT_DATA / 'requests.audit').read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            request = entry.get('request') or {}
            if entry.get('type') == 'response' and not entry.get('error') \
                    and request.get('path') == 'auth/token/create/k9-reader-' + method:
                alias = (request.get('data') or {}).get('entity_alias')
                found[alias] = found.get(alias, 0) + 1
        return found

    def binding(self, account_a, connection_a, generation_a, account_b, connection_b, generation_b):
        """Codex condition 1 (before K9 is switched on): with two accounts of one method the server issues a lease
        only for the account bound to the admitted call, and no changed UUID gets another account's key. The
        server-side evidence is the OpenBao audit: each admitted work or verification mints exactly one reader token,
        for the alias of the bound account only. The ACL template alone would not prove it, because the reader role
        accepts any account alias of its method; the broker decides from the database (k9_work_scope, the ticket and
        the worker UID) before any token exists."""
        method = OVERLAY['deepseek'][0]
        a1, b1 = QA.canaries['a1'], QA.canaries['b1']
        hashed = {}
        for account in (account_a, account_b):
            answer = self.vault.call('POST', 'sys/audit-hash/nexus', {'input': account}, self.root)
            hashed[account] = answer.get('hash') or answer['data']['hash']
        assert hashed[account_a] != hashed[account_b]

        def minted():
            counts = self.readers_minted(method)
            return counts.get(hashed[account_a], 0), counts.get(hashed[account_b], 0), sum(counts.values())

        start = minted()
        assert self.work(connection_b, generation_b, 'Väzba B') == {'text': 'ok:' + sha('Väzba B')[:16]}
        assert self.last_key() == sha(b1)
        after_b = minted()
        assert after_b == (start[0], start[1] + 1, start[2] + 1), (start, after_b)
        self.verified(account_a, 1)
        assert self.last_key() == sha(a1)
        after_a = minted()
        assert after_a == (after_b[0] + 1, after_b[1], after_b[2] + 1), (after_b, after_a)
        calls = len(self.provider.seen())
        tries = [(connection_a, generation_a + 1, 'conflict'), (connection_b, generation_b + 1, 'conflict'),
                 (connection_b.upper(), generation_b, 'invalid_request'), (account_a, generation_b, 'not_found'),
                 (account_b, generation_b, 'not_found'), (str(uuid.uuid4()), generation_b, 'not_found')]
        if generation_b > 1:
            tries.append((connection_b, generation_b - 1, 'conflict'))
        for target, generation, want in tries:
            assert self.work(target, generation, 'Cudzí účet') == {'error': want}, (target, generation, want)
        readers = RUN / 'readers.sock'
        forged = {'action': 'lease', 'ticket': secrets.token_hex(32)}
        assert self.rpc_as('nxv-deepseek', readers, forged) == {'error': 'not_found'}
        ref_a = self.sql("SELECT secret_ref FROM k9_account WHERE account_id='%s'" % account_a)
        extras = ({'account_id': account_a}, {'ref': ref_a}, {'connection_id': connection_b},
                  {'action': 'consume', 'account_id': account_a})
        for extra in extras:
            assert self.rpc_as('nxv-deepseek', readers, dict(forged, **extra)) == {'error': 'invalid_request'}, extra
        # A reference cannot point at another account's leaf (CHECK and UNIQUE); a worker or the console cannot
        # change a binding (no database access at all); the binding of B is unchanged.
        assert self.refused_sql('root', "UPDATE k9_account SET secret_ref='%s' WHERE account_id='%s'"
                                % (ref_a.replace(account_a, account_b), account_a))
        for user in ('nxv-deepseek', 'nexus-console'):
            assert self.refused_sql(user, "UPDATE k9_connection SET account_id='%s' WHERE connection_id='%s'"
                                    % (account_a, connection_b)), user
        assert self.sql("SELECT account_id FROM k9_connection WHERE connection_id='%s'" % connection_b) == account_b
        assert self.sql("SELECT secret_ref FROM k9_account WHERE account_id='%s'" % account_a) == ref_a
        assert minted() == after_a and len(self.provider.seen()) == calls, (minted(), after_a)
        assert self.work(connection_b, generation_b, 'Väzba B znova') == {'text': 'ok:' + sha('Väzba B znova')[:16]}
        assert self.last_key() == sha(b1) and minted() == (after_a[0], after_a[1] + 1, after_a[2] + 1)
        self.no_leases()
        print('PASS Codex condition 1 (binding): two accounts of one method; every admitted call minted exactly one '
              'reader token, for the bound account (OpenBao audit), and the provider got that key; %d changed UUIDs '
              '(a wrong generation of either connection, case, an account id as connection, a lease naming an '
              'account, reference or connection, a swapped reference, a rebinding by a worker or the console) minted '
              'nothing and called no provider' % (len(tries) + 1 + len(extras) + 3), flush=True)

    def recovery_rights(self):
        """Codex condition 2 (the K9 side of the first initialisation): the holder of the vault recovery is not K9.
        The delivered credential holds only the broker token, its accessor and the cluster id, never key shares or a
        root or recovery token; the broker and reader policies have no sys/ path and no sudo; the broker token and a
        reader token are refused every seal, step-down, key rotation, raft snapshot or peer change, policy, audit,
        mount, auth, orphan token, role and identity operation. Unsealing stays with the owner (PGP handoff of the
        initialisation, test-local-vault) and needs neither K9 nor a delivery from .230."""
        call, broker = self.vault.call, self.doc['token']
        assert set(self.doc) <= {'token', 'accessor', 'cluster_id'}, sorted(self.doc)
        names = ['k9-broker'] + ['k9-reader-' + method for method, _ in OVERLAY.values()]
        for name in names:
            policy = call('GET', 'sys/policies/acl/' + name, None, self.root)['data']['policy']
            assert 'sudo' not in policy and '"sys/' not in policy and 'root' not in policy, (name, policy)
        if 'accessor' in self.doc:
            info = call('POST', 'auth/token/lookup-accessor', {'accessor': self.doc['accessor']}, self.root)['data']
            assert info['policies'] == ['k9-broker'] and info['orphan'] is True, info
        attempts = [('PUT', 'sys/seal', {}), ('PUT', 'sys/step-down', {}), ('PUT', 'sys/rotate', {}),
                    ('GET', 'sys/key-status', None), ('GET', 'sys/storage/raft/snapshot', None),
                    ('POST', 'sys/storage/raft/snapshot-force', {}), ('GET', 'sys/storage/raft/configuration', None),
                    ('POST', 'sys/storage/raft/remove-peer', {'server_id': 'qa'}),
                    ('PUT', 'sys/policies/acl/k9-broker', {'policy': 'path "sys/*" { capabilities = ["sudo"] }'}),
                    ('PUT', 'sys/audit/qa', {'type': 'file', 'options': {'file_path': '/tmp/qa.audit'}}),
                    ('POST', 'sys/mounts/qa', {'type': 'kv'}), ('POST', 'sys/auth/qa', {'type': 'userpass'}),
                    ('POST', 'auth/token/create-orphan', {}), ('POST', 'auth/token/roles/k9-reader-qa', {}),
                    ('POST', 'identity/entity', {'name': 'qa'}), ('GET', 'sys/raw/core/keyring', None)]
        for method, route, payload in attempts:
            denied(lambda: call(method, route, payload, broker), 403, 404)
            reader = call('POST', 'auth/token/create/k9-reader-' + OVERLAY['deepseek'][0],
                          {'entity_alias': str(uuid.uuid4())}, broker)['auth']['client_token']
            QA.tokens.append(reader)
            denied(lambda: call(method, route, payload, reader), 403, 404)
        assert call('GET', 'sys/seal-status', None, self.root)['sealed'] is False
        print('PASS Codex condition 2 (K9 side): the credential holds only token, accessor and cluster id; broker and '
              'reader policies have no sys/ path and no sudo; %d seal, step-down, rotation, raft, policy, audit, '
              'mount, auth, token, role and identity operations refused to the broker and to a reader; unsealing '
              'stays with the owner' % len(attempts), flush=True)

    def store(self, provider, key, label, model=None, expected=True):
        body = {'action': 'store', 'provider': provider, 'access_method': OVERLAY[provider][0], 'label': label,
                'credential': key, **CONSENT, 'request_id': str(uuid.uuid4())}
        if model:
            body['model'] = model
        if expected:
            # The R6 wizard confirms the model it shows (contract K3 v4 point 7 step 4, M-12): the model asked for,
            # else the default item of the method's list, else '' (the adapter decides).
            body['expected_model'] = model or default_model(provider)
        answer = self.expect(dict(body), 200)
        return body, answer

    def status(self, account):
        return self.expect({'action': 'status', 'account_id': account}, 200)

    def verified(self, account, generation, want='ready', model=None):
        body = {'action': 'verify', 'account_id': account, 'expected_generation': generation,
                'request_id': str(uuid.uuid4())}
        if model:
            body['model'] = model
        assert self.expect(body, 200) == {'account_id': account, 'state': 'verifying'}
        final = {}

        def done():
            final.update(self.expect({'action': 'result', 'request_id': body['request_id']}, 200))
            return final['state'] in ('ready', 'failed')
        wait_for(done, 'verification', 90)
        assert final['state'] == want, final
        # a2cdf688: the receipt names the model revision of its admission (A -> B -> A); with no model change
        # meanwhile it is the revision the status shows. The scenarios compare the rest of the receipt as before.
        revision = final.pop('revision', None)
        assert type(revision) is int and revision == self.status(account)['revision'], (revision, final)
        self.last_revision = revision
        return body, final

    def receipt(self, rid):
        """The result of a verification without the model revision of its admission (a2cdf688), which must be a whole
        number; the scenarios compare the rest."""
        answer = self.expect({'action': 'result', 'request_id': rid}, 200)
        revision = answer.pop('revision', None)
        assert type(revision) is int and revision >= 1, (revision, answer)
        return answer

    def chat(self, connection, generation, model=''):
        """The claimed K9 chat selection a work call needs (contract 2001341 point 5a), made directly as the QA stand-in
        for k9_chat_select and k9_chat_claim: the account's granted consent with the current wording (once), an owner
        message and a selection in state calling. A connection without a current API place gets an unknown selection;
        the broker refuses such a call before the gate."""
        selection = str(uuid.uuid4())
        if not (isinstance(connection, str) and UUID.fullmatch(connection) and type(generation) is int
                and generation > 0 and self.sql("SELECT COUNT(*) FROM k9_api_slot_current WHERE connection_id='%s'"
                                                % connection) == '1'):
            return selection, 1
        done = self.local('root', "INSERT IGNORE INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,"
                 "provider_key,access_method,"
                 "revision,state,consent_version,consent_lang,consent_sha256,actor) SELECT s.instance_uuid,s.owner_id,"
                 "s.account_id,s.provider_key,s.access_method,1,'granted',w.consent_version,w.consent_lang,"
                 "w.consent_sha256,'k9-qa' FROM k9_api_slot_current s JOIN api_chat_consent_wording w ON "
                 "w.access_method=s.access_method AND w.valid_to IS NULL WHERE s.connection_id='%s'; "
                 "SET @k9_qa_thread=(SELECT id FROM owner_thread WHERE thread_key='first'); INSERT INTO "
                 "owner_message(thread_id,request_id,body) VALUES (@k9_qa_thread,'%s','K9 QA chat'); "
                 "INSERT INTO k9_chat_target(id,message_id,provider_id,agent_id,seat_id,"
                 "connection_id,connection_generation,account_id,account_generation,method,model,model_revision,consent_version,"
                 "consent_revision,state,claimed_at) SELECT '%s',LAST_INSERT_ID(),st.provider_id,s.agent_id,s.seat_id,"
                 "s.connection_id,%d,s.account_id,s.account_generation,s.access_method,'%s',(SELECT k.model_revision FROM "
                 "k9_account k WHERE k.account_id=s.account_id),c.consent_version,c.revision,"
                 "'calling',UTC_TIMESTAMP(3) FROM k9_api_slot_current s JOIN seat st ON st.id=s.seat_id JOIN "
                 "owner_api_chat_consent c ON c.account_id=s.account_id AND c.revision=k9_chat_consent_revision("
                 "s.account_id) WHERE s.connection_id='%s'"
                 % (connection, selection, selection, generation, model, connection), False)
        assert done.returncode == 0, 'chat stand-in: ' + done.stderr[-400:]
        revision = self.sql("SELECT consent_revision FROM k9_chat_target WHERE id='%s'" % selection)
        return selection, (int(revision) if revision.isdigit() else 1)

    def work(self, connection, generation, prompt, model='', chat=None):
        selection, revision = chat or self.chat(connection, generation, model)
        result = subprocess.run(['runuser', '-u', 'nexus-console', '--', PYTHON, '-IB', '-c', WORK, str(QA.tree)],
                                input=json.dumps({'c': connection, 'g': generation, 'm': model, 'p': prompt,
                                                  's': selection, 'r': revision}),
                                capture_output=True, text=True, timeout=400)
        QA.answers.append((result.stdout + result.stderr).encode())
        assert result.returncode == 0, result.stderr[-400:]
        return json.loads(result.stdout)

    def chat_gate(self, connection, generation):
        """Contract 2001341 point 5a: the broker admits a work call only for a claimed chat selection of exactly this
        connection and generation with the owner's current chat consent revision and wording, and only once. Every
        refusal is api_not_allowed before the adapter: the provider is not called and the journal names only the
        selection and the code. A malformed selection never reaches the broker."""
        calls = len(self.provider.seen())
        journal = lambda: (QA.logs / 'broker.log').read_text(encoding='utf-8', errors='replace')
        account, method = self.sql("SELECT CONCAT(account_id,' ',access_method) FROM k9_api_slot_current "
                                   "WHERE connection_id='%s'" % connection).split()
        grant = ("INSERT INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,provider_key,access_method,"
                 "revision,state,consent_version,consent_lang,consent_sha256,actor) SELECT instance_uuid,owner_id,"
                 "account_id,provider_key,access_method,revision+1,'%s',consent_version,consent_lang,consent_sha256,"
                 "'k9-qa' FROM owner_api_chat_consent WHERE account_id='" + account + "' ORDER BY revision DESC LIMIT 1")
        refused = []

        def refuse(prompt, chat):
            assert self.work(connection, generation, prompt, chat=chat) == {'error': 'api_not_allowed'}, prompt
            refused.append(chat[0])
        # 1. Reserved, not claimed.
        chat = self.chat(connection, generation)
        self.sql("UPDATE k9_chat_target SET state='reserved',claimed_at=NULL WHERE id='%s'" % chat[0])
        refuse('Nevybraný cieľ', chat)
        # 2. One admission per selection: the first call answers, the same selection again is refused.
        chat = self.chat(connection, generation)
        prompt = 'Jeden výber, jedno volanie'
        assert self.work(connection, generation, prompt, chat=chat) == {'text': 'ok:' + sha(prompt)[:16]}
        assert self.sql("SELECT work_admitted_at IS NOT NULL FROM k9_chat_target WHERE id='%s'" % chat[0]) == '1'
        calls += 1
        refuse(prompt + ' znova', chat)
        # 3. Another consent revision than the claimed one.
        chat = self.chat(connection, generation)
        refuse('Iná revízia', (chat[0], chat[1] + 1))
        # 4. A selection of another generation of the connection.
        chat = self.chat(connection, generation)
        self.sql("UPDATE k9_chat_target SET connection_generation=connection_generation+1000 WHERE id='%s'" % chat[0])
        refuse('Iná generácia výberu', chat)
        # 5. The owner revoked the consent after the claim; a new grant does not revive the old selection.
        chat = self.chat(connection, generation)
        self.sql(grant % 'revoked')
        refuse('Odvolaný súhlas', chat)
        self.sql(grant % 'granted')
        refuse('Stará revízia po novom súhlase', chat)
        # 6. The wording changed after the claim: the consent counts again only after the owner confirms it.
        chat = self.chat(connection, generation)
        self.sql("UPDATE api_chat_consent_wording SET valid_to=UTC_TIMESTAMP(3) WHERE access_method='%s' AND "
                 "valid_to IS NULL; INSERT INTO api_chat_consent_wording VALUES('%s','k9-chat-qa-2','sk',"
                 "SHA2('K9 QA: new wording',256),'K9 QA: new wording',UTC_TIMESTAMP(3),NULL)" % (method, method))
        refuse('Zmenené znenie', chat)
        self.sql("UPDATE api_chat_consent_wording SET valid_to=UTC_TIMESTAMP(3) WHERE access_method='%s' AND "
                 "consent_version='k9-chat-qa-2'; UPDATE api_chat_consent_wording SET valid_to=NULL WHERE "
                 "access_method='%s' AND consent_version='%s'" % (method, method, CHAT_WORDING))
        prompt = 'Po návrate znenia'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        calls += 1
        # 7. A malformed selection never reaches the broker.
        works = lambda: sum(' action=work ' in line for line in journal().splitlines())
        before = works()
        for bad in (('NOT-A-UUID', 1), (chat[0].upper(), 1), (chat[0], 0), (chat[0], True), (chat[0], '1'),
                    (chat[0], 2 ** 32)):
            assert self.work(connection, generation, 'Zlý výber', chat=bad) == {'error': 'invalid_request'}, bad
        assert works() == before, (works(), before)
        assert len(self.provider.seen()) == calls, (len(self.provider.seen()), calls)
        text = journal()
        for selection in refused:
            assert 'k9-broker: refuse action=work selection=%s code=api_not_allowed' % selection in text, selection
        print('PASS chat gate: %d refusals before the adapter (unclaimed, second admission, other revision, other '
              'generation, revoked, stale wording), malformed selections never reach the broker' % len(refused))

    def rpc_as(self, user, path, message):
        result = subprocess.run(['runuser', '-u', user, '--', PYTHON, '-IB', '-c', RPC, str(QA.tree), str(path)],
                                input=json.dumps(message), capture_output=True, text=True, timeout=60)
        QA.answers.append((result.stdout + result.stderr).encode())
        assert result.returncode == 0, result.stderr[-400:]
        return json.loads(result.stdout)

    def can_connect(self, user, path):
        result = subprocess.run(['runuser', '-u', user, '--', PYTHON, '-IB', '-c', CONNECT, str(path)],
                                capture_output=True, timeout=30)
        assert result.returncode in (0, 13), result.stderr[-300:]
        return result.returncode == 0

    def readable(self, user, path):
        result = subprocess.run(['runuser', '-u', user, '--', PYTHON, '-IB', '-c', READ, str(path)],
                                capture_output=True, timeout=30)
        assert result.returncode in (0, 13), result.stderr[-300:]
        return result.returncode == 0

    def versions(self, provider, account):
        """{version: destroyed} of one leaf as the administrator sees it."""
        meta = self.vault.call('GET', 'nexus/metadata/' + self.entry(provider, account), None, self.root)['data']
        return {int(n): bool(v.get('destroyed')) for n, v in meta['versions'].items()}

    def provision(self, *args):
        """Issue an ephemeral fixture credential using the product vault policy and synthetic owner.
        The real CLI stores its encrypted document locally; test-local-vault.sh --k9-product verifies that boundary."""
        if not set(args) & {'--first', '--expect-cluster-id'}:
            args = (('--expect-cluster-id', self.cluster) if self.doc else ('--first',)) + args
        # The integration fixture owns its disposable vault and emulates the credential DIRECTORY below.
        # The product CLI emits only status; use the vault operation directly for this fixture's synthetic token.
        import k9_vault
        expected = args[args.index('--expect-cluster-id')+1] if '--expect-cluster-id' in args else None
        period = args[args.index('--period')+1] if '--period' in args else k9_vault.PERIOD
        report = {}
        self.doc = k9_vault.provision(self.root, self.wire.methods(), period, expected, report)
        assert report['cluster_id'] == self.cluster and report['broker_tokens'] == 1
        self.provision_report = report
        QA.tokens.append(self.doc['token'])
        self.sampler.add(self.doc['token'])
        self.credential = self.deliver(self.doc)
        return self.doc

    def generation(self, connection):
        return int(self.sql("SELECT generation FROM readiness_connection WHERE connection_id='%s'" % connection))

    def entry(self, provider, account):
        return 'nxv-%s/%s/%s/%s' % (provider, provider, OVERLAY[provider][0], account)

    def stored(self, provider, account):
        """(current version, value) as the administrator sees it; (0, None) when nothing is left."""
        try:
            meta = self.vault.call('GET', 'nexus/metadata/' + self.entry(provider, account), None, self.root)
        except self.vault.VaultError as exc:
            assert exc.status == 404, exc.status
            return 0, None
        try:
            value = self.vault.call('GET', 'nexus/data/' + self.entry(provider, account), None,
                                    self.root)['data']['data']['value']
        except self.vault.VaultError:
            value = None
        return meta['data']['current_version'], value

    def last_key(self):
        return self.provider.seen()[-1][0]

    def no_leases(self):
        assert list(LEASES.iterdir()) == [], 'lease file left behind'
        for provider in OVERLAY:
            assert list((RUN / ('work-' + provider)).iterdir()) == [], 'request file left behind'

    # ---- scenarios -----------------------------------------------------------------------------------------
    def setup_db(self):
        """The harness leaves Codex and Claude as members of the first thread with personal slots; a K9 key is never
        bound to them (interface 2001367 V2): every DeepSeek and Groq account gets its own K9 place (unit 0095). The
        broker login exactly as the installer hook creates it."""
        self.local('root', "SET GLOBAL init_connect=''")
        self.local('root', "CREATE USER 'nexus-k9'@localhost IDENTIFIED VIA unix_socket; "
                           "GRANT nexus_k9 TO 'nexus-k9'@localhost; SET DEFAULT ROLE nexus_k9 FOR 'nexus-k9'@localhost")
        assert self.refused_sql('nobody', 'SELECT COUNT(*) FROM k9_account')
        # The owner accepted the risk terms of this installation (the fixture of test_k9_readiness_report_db): unit
        # 0095 binds the K9 place of an account only then (2001358, V2 point 1.1), else store leaves it unbound.
        self.local('root', RISK_ACCEPTED)
        self.local('root', z1b_standin())
        self.local('root', chat_standin())

    def route_basics(self):
        """Scenario 9: the route contract and every code a request alone can cause; nothing is stored."""
        # The sentence the wizard shows comes from the broker (Codex R7 24e4ac10, finding 5): version, language,
        # text and the SHA-256 of its UTF-8 bytes; store and rotate send the three back.
        sentence = self.expect({'action': 'consent_text'}, 200)
        assert set(sentence) == {'version', 'lang', 'text', 'sha256'} and sentence['version'] == 'k9-pripojit-3' \
            and sentence['lang'] == 'sk' and sentence['sha256'] == CONSENT_SHA \
            and hashlib.sha256(sentence['text'].encode('utf-8')).hexdigest() == CONSENT_SHA, sentence
        CONSENT['consent_sha256'] = sentence['sha256']
        # Evidence for Konzola (route contract): the answer exactly as the wizard receives it.
        print('DOKLAD consent_text HTTP 200 ' + json.dumps(sentence, ensure_ascii=False, sort_keys=True), flush=True)
        self.expect({'action': 'consent_text', 'lang': 'en'}, 400, 'invalid_request')
        # Route contract version 2 (architect 12. 12., Konzola 2000938): methods lists every vault method of the
        # table with the broker's one adapter check; an adapter taken away shows false at once and store of its
        # method is refused before the vault (unsupported_method), put back it shows true again.
        installed = [{'id': method, 'adapter': True} for method in sorted(m for m, _ in OVERLAY.values())]
        listed = self.expect({'action': 'methods'}, 200)
        assert listed == {'methods': installed}, listed
        print('DOKLAD methods HTTP 200 ' + json.dumps(listed, sort_keys=True), flush=True)
        self.expect({'action': 'methods', 'provider': 'groq'}, 400, 'invalid_request')
        groq = OVERLAY['groq'][0]
        aside = ADAPTERS.parent / 'k9-adapter-aside'
        (ADAPTERS / groq).rename(aside)
        try:
            listed = self.expect({'action': 'methods'}, 200)
            assert listed == {'methods': [dict(item, adapter=item['id'] != groq) for item in installed]}, listed
            self.expect({'action': 'store', 'provider': 'groq', 'access_method': groq, 'label': 'Bez adaptéra',
                         'credential': QA.canaries['tmp'], **CONSENT, 'request_id': str(uuid.uuid4())}, 400,
                        'unsupported_method')
        finally:
            aside.rename(ADAPTERS / groq)
        assert self.expect({'action': 'methods'}, 200) == {'methods': installed}
        assert self.expect({'action': 'list'}, 200) == {'accounts': [], 'operations': ['model_preview', 'model_apply']}
        for raw in (b'', b'not json', b'[1]', b'"list"'):
            assert self.api(raw=raw) == (400, {'error': 'invalid_request'}), raw
        for body in ({'action': 'nope'}, {'action': 'list', 'extra': 1}, {'action': 'status'},
                     {'action': 'status', 'account_id': 'not-an-id'},
                     {'action': 'work', 'connection_id': str(uuid.uuid4()), 'generation': 1, 'model': '', 'prompt': 'x'}):
            self.expect(body, 400, 'invalid_request')
        self.expect({'action': 'list', 'provider': 'nope'}, 400, 'unsupported_method')
        bad = QA.canaries['bad']
        base = {'action': 'store', 'provider': 'groq', 'access_method': 'groq_vault_api', 'label': 'Skúška',
                'credential': bad, **CONSENT, 'request_id': str(uuid.uuid4())}
        cases = [(dict(base, access_method='groq_api'), 'unsupported_method'),
                 (dict(base, provider='deepseek'), 'unsupported_method'),
                 (dict(base, provider='codex', access_method='openai_vault_api'), 'unsupported_method'),
                 (dict(base, api_consent=False), 'consent_required'),
                 ({k: v for k, v in base.items() if k != 'api_consent'}, 'consent_required'),
                 (dict(base, label='kľúč ' + bad), 'label_invalid'), (dict(base, label=bad[:20]), 'label_invalid'),
                 (dict(base, label='x' * 61), 'label_invalid'), (dict(base, label=' okraj'), 'label_invalid'),
                 (dict(base, label=''), 'label_invalid'), (dict(base, credential='short'), 'invalid_request'),
                 (dict(base, credential='with inner space'), 'invalid_request'), (dict(base, credential=7), 'invalid_request'),
                 (dict(base, request_id='not-a-uuid'), 'invalid_request'), (dict(base, model='bad model'), 'invalid_request'),
                 (dict(base, model='m-' + bad), 'invalid_request'),
                 ({k: v for k, v in base.items() if k != 'consent_version'}, 'consent_required'),
                 ({k: v for k, v in base.items() if k != 'consent_lang'}, 'consent_required'),
                 (dict(base, consent_version='K9 pripojit'), 'invalid_request'),
                 (dict(base, consent_version='k' * 41), 'invalid_request'),
                 (dict(base, consent_version=2), 'invalid_request'), (dict(base, consent_lang='SK'), 'invalid_request'),
                 (dict(base, consent_lang='sk-sk'), 'invalid_request'), (dict(base, consent_lang=''), 'invalid_request'),
                 ({k: v for k, v in base.items() if k != 'consent_sha256'}, 'consent_required'),
                 (dict(base, consent_sha256=CONSENT_SHA.upper()), 'invalid_request'),
                 (dict(base, consent_sha256=CONSENT_SHA[:63]), 'invalid_request'),
                 (dict(base, consent_sha256=None), 'invalid_request'),
                 (dict(base, actor=OWNER_ACTOR), 'invalid_request')]
        for body, code in cases:
            self.expect(body, 400, code)
        # Well formed, but not the sentence the broker serves now: 409 consent_stale, nothing stored.
        for body in (dict(base, consent_version='k9-pripojit-1'), dict(base, consent_version='k9-pripojit-2'),
                     dict(base, consent_lang='en'),
                     dict(base, consent_sha256=hashlib.sha256(b'another sentence').hexdigest())):
            stale = self.expect(dict(body, credential=QA.canaries['tmp']), 409, 'consent_stale')
        print('DOKLAD consent_stale HTTP 409 %s for consent_version k9-pripojit-1 and k9-pripojit-2, for consent_lang en '
              'and for the '
              'SHA-256 of another sentence; k9_consent rows %s, k9_account rows %s'
              % (json.dumps(stale), self.sql('SELECT COUNT(*) FROM k9_consent'),
                 self.sql('SELECT COUNT(*) FROM k9_account')), flush=True)
        missing = str(uuid.uuid4())
        self.expect({'action': 'status', 'account_id': missing}, 404, 'not_found')
        common = {'account_id': missing, 'expected_generation': 1}
        self.expect(dict(common, action='verify', request_id=str(uuid.uuid4())), 404, 'not_found')
        self.expect(dict(common, action='rotate', credential=QA.canaries['tmp'], **CONSENT,
                         request_id=str(uuid.uuid4())), 404, 'not_found')
        self.expect(dict(common, action='rotate', credential=QA.canaries['tmp'], request_id=str(uuid.uuid4())),
                    400, 'consent_required')
        self.expect(dict(common, action='rotate', credential=QA.canaries['tmp'], api_consent=True,
                         consent_version=CONSENT['consent_version'], request_id=str(uuid.uuid4())),
                    400, 'consent_required')
        self.expect(dict(common, action='remove', confirm=True, request_id=str(uuid.uuid4())), 404, 'not_found')
        self.expect(dict(common, action='remove', request_id=str(uuid.uuid4())), 400, 'invalid_request')
        self.expect(dict(common, action='verify', expected_generation=0, request_id=str(uuid.uuid4())),
                    400, 'invalid_request')
        assert self.expect({'action': 'result', 'request_id': str(uuid.uuid4())}, 200) == {'state': 'unknown'}
        assert self.expect({'action': 'list'}, 200) == {'accounts': [], 'operations': ['model_preview', 'model_apply']}
        assert self.sql('SELECT COUNT(*) FROM k9_account') == '0' and self.sql('SELECT COUNT(*) FROM k9_request') == '0'
        assert self.sql('SELECT COUNT(*) FROM k9_consent') == '0'
        denied(lambda: self.vault.call('LIST', 'nexus/metadata/nxv-groq', None, self.root), 404)
        print('PASS scenario 9 (route): consent_text serves version, language, text and SHA-256 of the sentence; '
              'methods lists the vault methods with the adapter check (an adapter taken away: false, store of its '
              'method unsupported_method); '
              'shapes, invalid_request, unsupported_method, consent_required (api_consent, consent_version, '
              'consent_lang, consent_sha256), consent_stale 409 for another version, language or text, a '
              'browser-named actor refused, label_invalid, not_found, result unknown; nothing stored in OpenBao or '
              'MariaDB', flush=True)

    def first_account(self):
        """Scenarios 1 and 8: stored through the HTTP route, the value only in OpenBao, reference and version in the
        database; a repeated request_id neither stores nor verifies again."""
        a1 = QA.canaries['a1']
        body, answer = self.store('deepseek', a1, 'Účet A', model='qa-model')
        account = answer['account_id']
        assert UUID.fullmatch(account) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z', answer['key_saved_at'])
        assert answer == {'account_id': account, 'provider': 'deepseek', 'access_method': 'deepseek_vault_api', 'label': 'Účet A',
                          'state': 'key_saved', 'key_saved_at': answer['key_saved_at'], 'generation': 1}, answer
        assert self.stored('deepseek', account) == (1, a1)
        row = self.sql("SELECT state, generation, kv_version, secret_ref, model FROM k9_account WHERE account_id='%s'"
                       % account).split('\t')
        assert row == ['key_saved', '1', '1', 'bao:%s:%s' % (self.cluster, self.entry('deepseek', account).replace('/', ':')),
                       'qa-model'], row
        view = self.status(account)
        connection = view['connection_id']
        assert view['state'] == 'key_saved' and 'access_granted_at' in view and 'verified_at' not in view, view
        assert self.sql("SELECT access_mode, access_method, reporter FROM readiness_connection WHERE connection_id='%s'"
                        % connection).split('\t') == ['api', 'deepseek_vault_api', 'nexus-k9']
        assert self.sql("SELECT COUNT(*) FROM readiness_selected WHERE connection_id='%s'" % connection) == '1'
        assert self.sql("SELECT state, account_generation FROM k9_connection WHERE connection_id='%s'"
                        % connection).split('\t') == ['active', '1']
        assert self.api(body) == (200, answer)
        assert self.api(dict(body, credential=QA.canaries['tmp'])) == (200, answer)
        assert self.stored('deepseek', account) == (1, a1)
        self.consented(body['request_id'], account, 'store', 1, 'deepseek', show=True)
        self.expect(dict(body, label='Iný názov'), 409, 'conflict')
        assert self.expect({'action': 'result', 'request_id': body['request_id']}, 200) == answer
        assert self.sql('SELECT COUNT(*) FROM k9_account') == '1' and self.provider.seen() == []
        verify, final = self.verified(account, 1)
        assert final == {'account_id': account, 'state': 'ready', 'model': 'qa-model', 'model_origin': 'pinned'}, final
        assert self.last_key() == sha(a1) and self.provider.seen()[-1][1] == 'qa-model'
        calls = len(self.provider.seen())
        assert self.api(verify) == (200, dict(final, revision=self.last_revision))
        assert len(self.provider.seen()) == calls
        view = self.status(account)
        assert view['state'] == 'ready' and 'verified_at' in view
        self.no_leases()
        generation = self.generation(connection)
        assert self.work(connection, generation, 'Úloha pre A') == {'text': 'ok:' + sha('Úloha pre A')[:16]}
        assert self.last_key() == sha(a1)
        self.no_leases()
        print('PASS scenarios 1 and 8: HTTP store, value only in OpenBao (version 1), reference and version in the DB, '
              'binding to a new readiness connection; repeated store and verify answered from the record', flush=True)
        return account, connection, generation

    def second_account(self, account_a, connection_a, generation_a):
        """Scenario 2: two accounts of one provider, each with its own key and its own K9 place (unit 0095)."""
        a1, b1 = QA.canaries['a1'], QA.canaries['b1']
        _, answer = self.store('deepseek', b1, 'Účet B')
        account_b = answer['account_id']
        connection_b = self.status(account_b)['connection_id']
        assert connection_b != connection_a
        # A method without a model list takes the caller's model (origin caller, contract K3 point 7 step 3): a model
        # the provider does not know ends as model_unavailable.
        _, final = self.verified(account_b, 1, want='failed', model='missing-model')
        assert final == {'account_id': account_b, 'state': 'failed', 'reason': 'model_unavailable',
                         'model': 'missing-model', 'model_origin': 'caller'}, final
        assert self.status(account_b)['reason'] == 'model_unavailable'
        _, final = self.verified(account_b, 1)
        assert final == {'account_id': account_b, 'state': 'ready', 'model': None, 'model_origin': 'adapter'}, final
        assert self.last_key() == sha(b1)
        generation_b = self.generation(connection_b)
        assert self.work(connection_b, generation_b, 'Úloha pre B') == {'text': 'ok:' + sha('Úloha pre B')[:16]}
        assert self.last_key() == sha(b1)
        # Unit 0095: B got a place of its own, so A's connection stays bound and works with A's key.
        assert self.work(connection_a, generation_a, 'Úloha pre A') == {'text': 'ok:' + sha('Úloha pre A')[:16]}
        assert self.last_key() == sha(a1)
        assert self.sql("SELECT state FROM k9_connection WHERE connection_id='%s'" % connection_a) == 'active'
        self.verified(account_a, 1)
        assert self.last_key() == sha(a1)
        assert self.stored('deepseek', account_a) == (1, a1) and self.stored('deepseek', account_b) == (1, b1)
        listing = self.expect({'action': 'list', 'provider': 'deepseek'}, 200)['accounts']
        assert [entry['account_id'] for entry in listing] == [account_a, account_b]
        # A list filtered by provider answers as in release 5, without operations (contract K3 point 6, D1.7).
        assert self.expect({'action': 'list', 'provider': 'groq'}, 200) == {'accounts': []}
        slow = {'action': 'verify', 'account_id': account_b, 'expected_generation': 1, 'model': 'slow-model',
                'request_id': str(uuid.uuid4())}
        assert self.expect(slow, 200) == {'account_id': account_b, 'state': 'verifying'}
        assert self.expect({'action': 'result', 'request_id': slow['request_id']}, 200)['state'] == 'verifying'
        self.expect({'action': 'rotate', 'account_id': account_b, 'credential': QA.canaries['b2'], **CONSENT,
                     'expected_generation': 1, 'request_id': str(uuid.uuid4())}, 409, 'busy')
        self.expect({'action': 'verify', 'account_id': account_b, 'expected_generation': 1,
                     'request_id': str(uuid.uuid4())}, 409, 'busy')
        assert self.status(account_b)['state'] == 'verifying'
        wait_for(lambda: self.expect({'action': 'result', 'request_id': slow['request_id']}, 200)['state'] == 'ready',
                 'slow verification', 60)
        assert self.stored('deepseek', account_b) == (1, b1)
        self.no_leases()
        print('PASS scenario 2: two DeepSeek accounts side by side, each verified and working with its own key; the '
              'first connection stays bound in its own K9 place; busy during a running verification; a model unknown '
              'to the provider ends as model_unavailable', flush=True)
        return account_b, connection_b, generation_b

    def other_provider(self):
        """Another provider, with a model list, in its own K9 place (unit 0095): stored, bound, verified; failure
        reasons."""
        c1, bad = QA.canaries['c1'], QA.canaries['bad']
        _, answer = self.store('groq', c1, 'Groq')
        account_c = answer['account_id']
        view = self.status(account_c)
        assert UUID.fullmatch(view.get('connection_id') or '') and 'access_granted_at' in view, view
        # K3 (contract v4 point 7 step 3): the default item of the Groq list admits no other model from the caller;
        # the refusal comes before a worker or the provider is asked.
        groq_model, calls = default_model('groq'), len(self.provider.seen())
        assert groq_model, 'the Groq method of the tree has no default model'
        self.expect({'action': 'verify', 'account_id': account_c, 'expected_generation': 1, 'model': 'missing-model',
                     'request_id': str(uuid.uuid4())}, 409, 'conflict')
        assert len(self.provider.seen()) == calls
        _, final = self.verified(account_c, 1)
        assert final == {'account_id': account_c, 'state': 'ready', 'model': groq_model, 'model_origin': 'default'}
        assert self.last_key() == sha(c1) and 'reason' not in self.status(account_c)
        assert self.provider.seen()[-1][1] == groq_model
        # The guard since R6 (2000951): with the adapter of its method taken away, rotate and verify of the stored
        # account are refused before the vault and a worker (unsupported_method); no request or consent row is
        # written and the leaf keeps version 1 with its key. Put back, the account is ready as before.
        groq = OVERLAY['groq'][0]
        aside = ADAPTERS.parent / 'k9-adapter-aside'
        rows = "SELECT (SELECT COUNT(*) FROM k9_request), (SELECT COUNT(*) FROM k9_consent)"
        before = self.sql(rows)
        (ADAPTERS / groq).rename(aside)
        try:
            self.expect({'action': 'rotate', 'account_id': account_c, 'credential': QA.canaries['tmp'], **CONSENT,
                         'expected_generation': 1, 'request_id': str(uuid.uuid4())}, 400, 'unsupported_method')
            self.expect({'action': 'verify', 'account_id': account_c, 'expected_generation': 1,
                         'request_id': str(uuid.uuid4())}, 400, 'unsupported_method')
        finally:
            aside.rename(ADAPTERS / groq)
        assert self.sql(rows) == before, (before, self.sql(rows))
        assert self.stored('groq', account_c) == (1, c1) and self.versions('groq', account_c) == {1: False}
        assert self.status(account_c)['state'] == 'ready'
        _, answer = self.store('groq', bad, 'Neplatný kľúč')
        account_d = answer['account_id']
        _, final = self.verified(account_d, 1, want='failed')
        assert final == {'account_id': account_d, 'state': 'failed', 'reason': 'provider_rejected_key',
                         'model': groq_model, 'model_origin': 'default'}
        assert self.last_key() == sha(bad)
        self.no_leases()
        print('PASS second provider: stored in its own K9 place (unit 0095), the default model of its list sent to '
              'the provider and another model from the caller refused (conflict, no provider call), '
              'provider_rejected_key, ready with its own key; with its adapter taken away rotate and verify unsupported_method without a '
              'request, consent or vault change (2000951)', flush=True)
        return account_c, account_d

    def rotation(self, account_a, connection_a, account_b, connection_b, generation_b):
        """Scenario 3: a new KV version and a new generation; the old generation and the replaced connection are
        refused; new work goes with the new key; the replaced value is destroyed in OpenBao."""
        a1, a2, b2 = QA.canaries['a1'], QA.canaries['a2'], QA.canaries['b2']
        body = {'action': 'rotate', 'account_id': account_a, 'credential': a2, **CONSENT,
                'expected_generation': 1, 'request_id': str(uuid.uuid4())}
        answer = self.expect(dict(body), 200)
        assert set(answer) == {'account_id', 'state', 'key_saved_at', 'generation'} and answer['generation'] == 2 \
            and answer['state'] == 'key_saved', answer
        assert self.api(dict(body)) == (200, answer)
        assert self.api(dict(body, credential=QA.canaries['tmp'])) == (200, answer)
        assert self.stored('deepseek', account_a) == (2, a2)
        self.consented(body['request_id'], account_a, 'rotate', 2, 'deepseek')
        assert self.versions('deepseek', account_a) == {1: True, 2: False}
        view = self.status(account_a)
        assert view['generation'] == 2 and view['state'] == 'key_saved', view
        # Unit 0095: the connection of generation 1 is superseded and generation 2 is bound in the same place.
        assert view.get('connection_id') not in (None, connection_a), view
        assert self.sql("SELECT state FROM k9_connection WHERE connection_id='%s'" % connection_a) == 'superseded'
        self.expect(dict(body, request_id=str(uuid.uuid4())), 409, 'conflict')
        self.expect({'action': 'verify', 'account_id': account_a, 'expected_generation': 1,
                     'request_id': str(uuid.uuid4())}, 409, 'conflict')
        self.verified(account_a, 2)
        assert self.last_key() == sha(a2)
        # B the same way; its new connection works only after generation 2 is verified.
        answer = self.expect({'action': 'rotate', 'account_id': account_b, 'credential': b2, **CONSENT,
                              'expected_generation': 1, 'request_id': str(uuid.uuid4())}, 200)
        assert answer['generation'] == 2, answer
        view = self.status(account_b)
        connection = view.get('connection_id')
        assert connection and connection != connection_b and 'access_granted_at' in view, view
        assert self.sql("SELECT state FROM k9_connection WHERE connection_id='%s'" % connection_b) == 'superseded'
        assert self.sql("SELECT account_generation FROM k9_connection WHERE connection_id='%s'" % connection) == '2'
        generation = self.generation(connection)
        assert self.work(connection_b, generation_b, 'Stará generácia') == {'error': 'not_found'}
        assert self.work(connection, generation, 'Pred overením') == {'error': 'conflict'}
        self.verified(account_b, 2)
        assert self.last_key() == sha(b2)
        prompt = 'Nová práca B'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        assert self.last_key() == sha(b2) and self.stored('deepseek', account_b) == (2, b2)
        assert self.versions('deepseek', account_b) == {1: True, 2: False}
        # Both accounts verify at the same time, each with its own key.
        before = len(self.provider.seen())
        states = []
        threads = [threading.Thread(target=lambda one=one: states.append(self.verified(one, 2)[1]['state']))
                   for one in (account_a, account_b)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(150)
        assert states == ['ready', 'ready'], states
        assert sorted(call[0] for call in self.provider.seen()[before:]) == sorted([sha(a2), sha(b2)])
        assert sha(a1) not in [call[0] for call in self.provider.seen()[before:]]
        self.no_leases()
        print('PASS scenario 3: rotation writes version 2 with CAS and destroys version 1, generation 2; the stale '
              'generation and the superseded connection are refused; new work and parallel verifications use the '
              'new keys; a repeated request_id does not rotate again', flush=True)
        return connection, generation

    def refusals(self, account_a, connection, generation):
        """Scenario 6: a foreign or forged connection and invalid, old or unassigned generations are refused."""
        other = self.codex_connection
        other_generation = self.generation(other)
        assert self.work(other, other_generation, 'Cudzie spojenie') == {'error': 'not_found'}
        assert self.work(str(uuid.uuid4()), 1, 'Neznáme spojenie') == {'error': 'not_found'}
        for wrong in sorted({generation + 1, generation + 1000, 2 ** 31 - 1, max(1, generation - 1)} - {generation}):
            assert self.work(connection, wrong, 'Nepridelená generácia') == {'error': 'conflict'}, wrong
        for wrong in (0, -1, '1', 1.5, True, None):
            assert self.work(connection, wrong, 'Neplatná generácia') == {'error': 'invalid_request'}, wrong
        for target, model, prompt in (('not-a-uuid', '', 'x'), (connection, 'bad model', 'x'), (connection, '', '')):
            assert self.work(target, generation, prompt, model) == {'error': 'invalid_request'}
        # A forged binding of a K9 account to the owner's Codex subscription connection is never admitted.
        account_generation = self.sql("SELECT generation FROM k9_account WHERE account_id='%s'" % account_a)
        self.sql("INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at) "
                 "VALUES ('%s','%s',%s,'active',UTC_TIMESTAMP(3))" % (other, account_a, account_generation))
        assert self.work(other, other_generation, 'Podvrhnutá väzba') == {'error': 'conflict'}
        self.sql("UPDATE k9_connection SET state='removed',ended_at=UTC_TIMESTAMP(3) WHERE connection_id='%s'" % other)
        assert self.work(other, other_generation, 'Podvrhnutá väzba') == {'error': 'not_found'}
        # Codex R7 24e4ac10, finding 1: the adapter answers with its key spelled in JSON escapes (no raw key bytes);
        # the worker refuses the decoded text and the caller never gets it.
        seen = len(self.provider.seen())
        assert self.work(connection, generation, 'K9-QA-ESCAPED-ECHO') == {'error': 'provider_invalid_output'}
        assert len(self.provider.seen()) == seen
        assert self.work(connection, generation, 'Po odmietnutej odpovedi')['text'].startswith('ok:')
        self.no_leases()
        print('PASS scenario 6 (connections): foreign and unknown connections not_found, unassigned and old '
              'generations conflict, invalid generations and inputs invalid_request, a forged binding to another '
              'provider\'s connection conflict; an adapter answer with the key in JSON escapes is '
              'provider_invalid_output and the next work answers', flush=True)

    def impostor_check(self, account_b, connection, generation):
        """Scenario 6 (wrong worker UID): a process under nxv-groq holds the DeepSeek worker socket. The broker's
        requests reach it, its lease attempts are refused, it gets no key and its claimed success is not trusted."""
        spool = QA.root / 'impostor'
        spool.mkdir(mode=0o700)
        os.chown(spool, pwd.getpwnam('nxv-groq').pw_uid, pwd.getpwnam('nxv-groq').pw_gid)
        record = spool / 'record.jsonl'
        calls = len(self.provider.seen())
        self.services['worker-deepseek'].stop()
        self.services['impostor'] = Service('impostor', [PYTHON, '-IB', QA.qa, '--impostor', QA.tree, record],
                                            'nxv-groq', groups=['nexus-k9-workers'],
                                            sockets=[('worker', self.sockets['worker-deepseek'])]).start()
        try:
            assert self.work(connection, generation, 'Pre podvodníka') == {'error': 'unavailable'}
            _, final = self.verified(account_b, 2, want='failed')
            assert final == {'account_id': account_b, 'state': 'failed', 'reason': 'provider_unreachable',
                             'model': None, 'model_origin': 'adapter'}, final
        finally:
            self.services.pop('impostor').stop()
            self.services['worker-deepseek'].start()
        refused = json.dumps({'error': 'not_found'})
        lines = [json.loads(line) for line in record.read_text(encoding='utf-8').splitlines()]
        assert lines == [{'action': 'work', 'lease': refused}, {'action': 'probe', 'lease': refused}], lines
        assert len(self.provider.seen()) == calls
        self.verified(account_b, 2)
        prompt = 'Po podvodníkovi'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        assert self.last_key() == sha(QA.canaries['b2'])
        self.no_leases()
        print('PASS scenario 6 (worker UID): a wrong UID on the worker socket gets every lease refused (not_found), '
              'no key and no provider call; its claimed success leaves work unavailable and the account failed', flush=True)

    def callers(self, account_a):
        """Scenario 6 (callers): only the console reaches the broker, only workers its readers socket, only the
        broker the lease helper and the workers; a lease file is readable only by its worker; OpenBao is reachable
        only by the broker and the workers."""
        users = ('nexus-console', 'nexus-k9', 'nxv-deepseek', 'nxv-groq', 'nobody')
        allowed = {RUN / 'console.sock': {'nexus-console'},
                   RUN / 'readers.sock': {'nexus-k9', 'nxv-deepseek', 'nxv-groq'},
                   RUN / 'lease-files.sock': {'nexus-k9'},
                   RUN / 'worker-deepseek.sock': {'nexus-k9'},
                   RUN / 'worker-groq.sock': {'nexus-k9'},
                   VAULT_RUN / 'bao.sock': {'nexus-k9', 'nxv-deepseek', 'nxv-groq'}}
        for path, who in allowed.items():
            for user in users:
                assert self.can_connect(user, path) == (user in who), (str(path), user)
        # Each service checks its peer UID itself, even for a caller that can open the socket.
        lease = {'action': 'lease', 'ticket': str(uuid.uuid4())}
        assert self.rpc_as('root', RUN / 'console.sock', {'action': 'list'}) == {'refused': 'unavailable'}
        assert self.rpc_as('root', RUN / 'console.sock', {'action': 'methods'}) == {'refused': 'unavailable'}
        assert self.rpc_as('nexus-k9', RUN / 'readers.sock', lease) == {'refused': 'unavailable'}
        assert self.rpc_as('nxv-groq', RUN / 'readers.sock', lease) == {'error': 'not_found'}
        assert self.rpc_as('root', RUN / 'worker-deepseek.sock', {'action': 'stop', 'account_id': account_a}) \
            == {'refused': 'unavailable'}
        ref = self.sql("SELECT secret_ref FROM k9_account WHERE account_id='%s'" % account_a)
        files = RUN / 'lease-files.sock'
        assert self.rpc_as('root', files, {'action': 'delete', 'ref': ref}) == {'refused': 'unavailable'}
        placeholder = 'qa-lease-placeholder-' + secrets.token_hex(4)
        assert self.rpc_as('nexus-k9', files, {'action': 'put', 'ref': ref, 'token': placeholder}) == {'written': True}
        path = LEASES / sha(ref)
        meta, folder = path.lstat(), LEASES.lstat()
        assert meta.st_uid == pwd.getpwnam('nxv-deepseek').pw_uid and stat.S_IMODE(meta.st_mode) == 0o600
        assert folder.st_uid == 0 and stat.S_IMODE(folder.st_mode) == 0o711
        assert self.readable('nxv-deepseek', path)
        for user in ('nxv-groq', 'nexus-console', 'nexus-k9', 'nobody'):
            assert not self.readable(user, path), user
        forged = ref.replace(':nxv-deepseek:', ':nxv-groq:', 1)
        assert self.rpc_as('nexus-k9', files, {'action': 'put', 'ref': forged, 'token': placeholder}) \
            == {'error': 'unavailable'}
        assert self.rpc_as('nexus-k9', files, {'action': 'delete', 'ref': ref}) == {'deleted': True}
        assert not path.exists()
        self.no_leases()
        print('PASS scenario 6 (callers): socket permissions and peer UID checks admit only the console, the '
              'workers, the broker and root\'s helper; a lease file is 0600 for its own worker in a root 0711 '
              'directory; a forged worker in a reference is refused', flush=True)

    def restarts(self, account_b, connection, generation):
        """Scenario 5: restarts of the broker, the console, the workers and the lease helper need no new key; a
        verification cut by a broker restart ends failed (never silently ready); a lease file left by the earlier
        broker process is deleted before new leases are issued."""
        ref = self.sql("SELECT secret_ref FROM k9_account WHERE account_id='%s'" % account_b)
        stale = {'action': 'put', 'ref': ref, 'token': 'qa-stale-lease-' + secrets.token_hex(4)}
        assert self.rpc_as('nexus-k9', RUN / 'lease-files.sock', stale) == {'written': True}
        slow = {'action': 'verify', 'account_id': account_b, 'expected_generation': 2, 'model': 'slow-model',
                'request_id': str(uuid.uuid4())}
        assert self.expect(slow, 200)['state'] == 'verifying'
        time.sleep(0.5)
        self.broker(self.credential)
        assert self.receipt(slow['request_id']) == \
            {'account_id': account_b, 'state': 'failed', 'reason': 'provider_unreachable', 'model': 'slow-model',
             'model_origin': 'caller'}
        assert not (LEASES / sha(ref)).exists()
        self.verified(account_b, 2)
        for name in ('console', 'worker-deepseek', 'worker-groq', 'files'):
            self.services[name].restart()
        wait_for(lambda: socket.create_connection(('127.0.0.1', CONSOLE_PORT), 1).close() is None, 'console fixture')
        prompt = 'Po reštarte služieb'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        assert self.last_key() == sha(QA.canaries['b2'])
        self.verified(account_b, 2)
        self.no_leases()
        print('PASS scenario 5 (restarts): broker, console, workers and lease helper restarted without a new key; '
              'an interrupted verification ended failed/provider_unreachable; a stale lease file was deleted', flush=True)

    def sealed(self, account_b, connection, generation, account_c):
        """Scenarios 5 and 10: a sealed vault answers vault_locked (store, verify, rotate, remove, status, list,
        work and a lease asked for while sealed) without a leak; after unsealing everything works with no new key."""
        locked = 'vault_locked'
        self.services['worker-deepseek'].stop()
        rid = str(uuid.uuid4())
        assert self.expect({'action': 'verify', 'account_id': account_b, 'expected_generation': 2,
                            'request_id': rid}, 200)['state'] == 'verifying'
        self.vault.call('PUT', 'sys/seal', None, self.root)
        self.services['worker-deepseek'].start()
        wait_for(lambda: self.expect({'action': 'result', 'request_id': rid}, 200)['state'] == 'failed',
                 'lease while sealed', 60)
        assert self.receipt(rid) == \
            {'account_id': account_b, 'state': 'failed', 'reason': locked, 'model': None, 'model_origin': 'adapter'}
        tmp = QA.canaries['tmp']
        self.expect({'action': 'store', 'provider': 'deepseek', 'access_method': OVERLAY['deepseek'][0], 'label': 'Zapečatené',
                     'credential': tmp, **CONSENT, 'request_id': str(uuid.uuid4())}, 423, locked)
        self.expect({'action': 'verify', 'account_id': account_b, 'expected_generation': 2,
                     'request_id': str(uuid.uuid4())}, 423, locked)
        self.expect({'action': 'rotate', 'account_id': account_b, 'credential': tmp, **CONSENT,
                     'expected_generation': 2, 'request_id': str(uuid.uuid4())}, 423, locked)
        self.expect({'action': 'remove', 'account_id': account_c, 'expected_generation': 1, 'confirm': True,
                     'request_id': str(uuid.uuid4())}, 423, locked)
        view = self.status(account_b)
        assert view['state'] == locked and 'reason' not in view, view
        assert {entry['state'] for entry in self.expect({'action': 'list'}, 200)['accounts']} == {locked}
        assert self.expect({'action': 'methods'}, 200) == {'methods': [
            {'id': method, 'adapter': True} for method in sorted(m for m, _ in OVERLAY.values())]}
        assert self.work(connection, generation, 'Zapečatený trezor') == {'error': locked}
        assert self.sql("SELECT COUNT(*) FROM k9_account WHERE label='Zapečatené'") == '0'
        self.bao.unseal(self.key)
        view = self.status(account_b)
        assert view['state'] == 'failed' and view['reason'] == locked, view
        self.verified(account_b, 2)
        prompt = 'Po odomknutí'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        assert self.last_key() == sha(QA.canaries['b2'])
        self.no_leases()
        print('PASS scenarios 5 and 10 (sealed): store, verify, rotate, remove 423 vault_locked, status and list '
              'show vault_locked, methods answers, work and a lease while sealed refused with vault_locked; after '
              'unsealing verify and work succeed with the stored key', flush=True)

    def vault_restart(self, account_b, connection, generation):
        """An OpenBao restart recreates its socket without the ACL: the broker answers vault_unavailable until its
        unit restarts with the vault (PartOf=redimo-nexus-vault.service, ExecStartPre grant-socket)."""
        self.bao.stop()
        self.bao.start()
        assert self.status(account_b)['state'] == 'vault_unavailable'
        self.bao.unseal(self.key)
        assert not self.can_connect('nexus-k9', VAULT_RUN / 'bao.sock')
        self.expect({'action': 'verify', 'account_id': account_b, 'expected_generation': 2,
                     'request_id': str(uuid.uuid4())}, 424, 'vault_unavailable')
        self.broker(self.credential)
        assert self.can_connect('nexus-k9', VAULT_RUN / 'bao.sock')
        assert self.can_connect('nxv-deepseek', VAULT_RUN / 'bao.sock')
        self.verified(account_b, 2)
        prompt = 'Po reštarte OpenBao'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        print('PASS OpenBao restart: vault_unavailable until the broker unit restarts with the vault (grant-socket); '
              'then verify and work with the stored key', flush=True)

    def full_restart(self, account_b, connection, generation):
        """Scenario 10 (reboot): every service and OpenBao stop, /run is empty, OpenBao starts sealed, the credential
        is delivered anew into a new CREDENTIALS_DIRECTORY; after unsealing no key is entered again."""
        for name in list(self.services):
            self.services.pop(name).stop()
        self.bao.stop()
        for sock in self.sockets.values():
            sock.close()
        self.sockets.clear()
        for path in (RUN, LEASES):
            shutil.rmtree(path, ignore_errors=True)
        runtime_dirs()
        self.bao.start()
        self.credential = self.deliver(self.doc)
        self.services_up()
        assert self.status(account_b)['state'] == 'vault_locked'
        assert self.work(connection, generation, 'Po štarte zapečatené') == {'error': 'vault_locked'}
        self.bao.unseal(self.key)
        self.verified(account_b, 2)
        prompt = 'Po reštarte celého stroja'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        assert self.last_key() == sha(QA.canaries['b2'])
        self.no_leases()
        print('PASS scenario 10 (reboot): fresh /run, sealed start answers vault_locked, newly delivered credential, '
              'after unsealing verify and work succeed without a new key', flush=True)

    def credentials(self, account_b):
        """Scenario 10: without a valid credential the broker refuses to start (exit 78, message without a value);
        a wrong token or a credential of another installation gives vault_unavailable; a new delivery works."""
        log = QA.logs / 'broker.log'
        start = log.stat().st_size
        empty = QA.root / 'credentials-empty'
        empty.mkdir(mode=0o500)
        os.chown(empty, pwd.getpwnam('nexus-k9').pw_uid, pwd.getpwnam('nexus-k9').pw_gid)
        invalid = self.deliver({'token': 'not a token!', 'cluster_id': self.cluster})
        # Codex, posudok 24.6 v2: a credential without the cluster_id is invalid; the broker never adopts one.
        bare = self.deliver({'token': self.doc['token'], 'cluster_id': None})
        for directory in (None, empty, invalid, bare):
            assert self.broker(directory, wait=False).exited() == 78
        text = log.read_bytes()[start:].decode('utf-8', 'replace')
        assert text.count('credential k9-broker-token is missing or invalid') == 4, text[-400:]

        def verify():
            return {'action': 'verify', 'account_id': account_b, 'expected_generation': 2,
                    'request_id': str(uuid.uuid4())}
        self.broker(self.deliver({'token': 's.' + secrets.token_urlsafe(18), 'cluster_id': self.cluster}))
        self.expect(verify(), 424, 'vault_unavailable')
        self.broker(self.deliver({'token': self.doc['token'], 'cluster_id': str(uuid.uuid4())}))
        assert self.status(account_b)['state'] == 'vault_unavailable'
        self.expect(verify(), 424, 'vault_unavailable')
        self.credential = self.deliver(self.doc)
        self.broker(self.credential)
        self.verified(account_b, 2)
        print('PASS scenario 10 (credential): missing, empty, invalid and cluster-less credential exit 78 with a '
              'message without a '
              'value; an unknown token and another installation give 424 vault_unavailable; a new delivery works',
              flush=True)

    def snapshot(self, image=None):
        """Raft snapshot save (no image) or restore of the running OpenBao through the API, the administrator token
        only in a request header (no CLI, nothing in argv or a process environment); the image stays in memory."""
        connection = self.vault.LocalHTTP('localhost', timeout=120)
        try:
            connection.request('GET' if image is None else 'POST', '/v1/sys/storage/raft/snapshot', body=image,
                               headers={'X-Vault-Token': self.root})
            response = connection.getresponse()
            body = response.read()
        finally:
            connection.close()
        assert response.status in (200, 204), response.status
        return body

    def restore_check(self, account_a, account_b, connection, generation, account_c):
        """Codex condition 3: OpenBao restored from a raft snapshot older than a rotation and a new account. Unchanged
        accounts keep working without a new key; the rotated and the new account fail with vault_unavailable and
        never get the older restored key; the key entered again goes over the restored version with CAS and the
        older one is destroyed; an account whose leaf the restore lost is removed through the route."""
        c1, c2, c3, g1 = (QA.canaries[name] for name in ('c1', 'c2', 'c3', 'g1'))
        image = self.snapshot()
        assert image, 'empty snapshot'
        body = {'action': 'rotate', 'account_id': account_c, 'credential': c2, **CONSENT, 'expected_generation': 1,
                'request_id': str(uuid.uuid4())}
        assert self.expect(dict(body), 200)['generation'] == 2
        self.verified(account_c, 2)
        assert self.last_key() == sha(c2) and self.stored('groq', account_c) == (2, c2)
        account_g = self.store('groq', g1, 'Po snímke')[1]['account_id']
        self.verified(account_g, 1)
        assert self.last_key() == sha(g1)
        # The outage: the running vault comes back from the older snapshot.
        self.snapshot(image)
        del image
        wait_for(lambda: self.vault.call('GET', 'sys/leader')['is_self'], 'restored vault')
        assert self.vault.call('GET', 'sys/seal-status')['sealed'] is False
        wait_for(lambda: self.status(account_a)['state'] not in ('vault_locked', 'vault_unavailable'), 'broker')
        # The restored c1 is there unless the broker already reconciled (it does when it sees the vault become
        # ready again during the restore): then c1 is destroyed and C and G already wait as failed/vault_unavailable.
        assert self.stored('groq', account_c) in ((1, c1), (1, None)) and self.stored('groq', account_g) == (0, None)
        before = len(self.provider.seen())
        self.verified(account_a, 2)
        assert self.last_key() == sha(QA.canaries['a2'])
        prompt = 'Po obnove trezoru'
        assert self.work(connection, generation, prompt) == {'text': 'ok:' + sha(prompt)[:16]}
        assert self.last_key() == sha(QA.canaries['b2'])
        seen = len(self.provider.seen())
        for account, expected in ((account_c, 2), (account_g, 1)):
            _, final = self.verified(account, expected, want='failed')
            assert final == {'account_id': account, 'state': 'failed', 'reason': 'vault_unavailable',
                             'model': default_model('groq'), 'model_origin': 'default'}, final
            assert self.status(account)['reason'] == 'vault_unavailable'
        assert len(self.provider.seen()) == seen, 'a provider was called without the owner key'
        assert sha(c1) not in [call[0] for call in self.provider.seen()[before:]]
        # The owner enters the key again: written over the restored version with CAS, the older key destroyed.
        body = {'action': 'rotate', 'account_id': account_c, 'credential': c3, **CONSENT, 'expected_generation': 2,
                'request_id': str(uuid.uuid4())}
        answer = self.expect(dict(body), 200)
        assert answer['generation'] == 3 and answer['state'] == 'key_saved', answer
        self.consented(body['request_id'], account_c, 'rotate', 3, 'groq')
        assert self.stored('groq', account_c) == (2, c3) and self.versions('groq', account_c) == {1: True, 2: False}
        self.verified(account_c, 3)
        assert self.last_key() == sha(c3)
        assert self.expect({'action': 'remove', 'account_id': account_g, 'expected_generation': 1, 'confirm': True,
                            'request_id': str(uuid.uuid4())}, 200)['state'] == 'removed'
        assert self.stored('groq', account_g) == (0, None)
        self.no_leases()
        print('PASS Codex condition 3 (recovery): OpenBao restored from a raft snapshot taken before a rotation and a '
              'new account; unchanged accounts verify and work with their stored keys; the rotated and the new '
              'account fail with vault_unavailable, the older restored key is never leased and no provider is called; '
              'the key entered again goes over the restored version with CAS and the older one is destroyed; the '
              'lost account is removed through the route', flush=True)

    def tokens(self, account_a, account_b, account_c):
        """Codex conditions on the real OpenBao with the broker credential itself: (d) one reader role per method;
        (a) a reader reads its one leaf once and nothing else; no alias, policy or parameter reaches another
        account, method, mount or the token API; (b) the broker revokes and administers nothing, provisioning
        revokes only earlier K9 broker tokens and their readers; (c) the 168 h period, renewal, expiry."""
        call, broker = self.vault.call, self.doc['token']
        main, groq = OVERLAY['deepseek'][0], OVERLAY['groq'][0]
        leaf_a, leaf_b, leaf_c = ['nexus/data/' + self.entry(provider, account) for provider, account in
                                  (('deepseek', account_a), ('deepseek', account_b), ('groq', account_c))]
        prefix = self.entry('deepseek', account_a).rsplit('/', 1)[0]

        def mint(method, alias, **extra):
            body = {'entity_alias': alias}
            body.update(extra)
            auth = call('POST', 'auth/token/create/k9-reader-' + method, body, broker)['auth']
            QA.tokens.append(auth['client_token'])
            return auth

        def lookup(accessor):
            return call('POST', 'auth/token/lookup-accessor', {'accessor': accessor}, self.root)['data']

        for method in (main, groq):
            role = call('GET', 'auth/token/roles/k9-reader-' + method, None, self.root)['data']
            assert role['allowed_policies'] == ['k9-reader-' + method] and role['token_num_uses'] == 1 \
                and role['renewable'] is False and role['orphan'] is False and role['token_explicit_max_ttl'] == 900 \
                and role['allowed_entity_aliases'] == ['*-*-*-*-*'], role
        for method, other in ((groq, main), (main, groq)):
            for policies in (['k9-reader-' + method], 'k9-reader-' + method, ['k9-reader-' + other],
                             ['k9-reader-' + method, 'k9-reader-' + other], ['k9-broker'], ['root'], ['default']):
                denied(lambda: mint(method, account_a, policies=policies), 400, 403)
            for extra in ({'ttl': '24h'}, {'num_uses': 0}, {'period': '1h'}, {'renewable': True}, {'no_parent': True},
                          {'explicit_max_ttl': '0'}, {'meta': {'k9': 'k9-broker'}}, {'display_name': 'x'}):
                denied(lambda: mint(method, account_a, **extra), 400, 403)
        denied(lambda: call('POST', 'auth/token/create/k9-reader-nope', {'entity_alias': account_a}, broker), 400, 403)
        auth = mint(main, account_a)
        assert auth['renewable'] is False and 0 < auth['lease_duration'] <= 900 \
            and auth.get('token_policies', auth.get('policies')) == ['k9-reader-' + main], auth
        reader = auth['client_token']
        assert call('GET', leaf_a, None, reader)['data']['data']['value'] == QA.canaries['a2']
        denied(lambda: call('GET', leaf_a, None, reader), 403)
        attempts = [('GET', leaf_b, None), ('GET', leaf_c, None),
                    ('GET', 'nexus/metadata/' + self.entry('deepseek', account_a), None), ('LIST', 'nexus/metadata/' + prefix, None),
                    ('POST', leaf_a, {'data': {'value': 'x'}, 'options': {'cas': 2}}), ('POST', 'auth/token/create', {}),
                    ('POST', 'auth/token/renew-self', {}), ('GET', 'auth/token/lookup-self', None),
                    ('GET', 'sys/mounts', None), ('LIST', 'identity/entity/id', None)]
        for method, route, payload in attempts:
            token = mint(main, account_a)['client_token']
            denied(lambda: call(method, route, payload, token), 403)
        token = mint(main, account_c)['client_token']
        denied(lambda: call('GET', leaf_c, None, token), 403)
        token = mint(main, account_c)['client_token']
        denied(lambda: call('GET', 'nexus/data/' + self.entry('deepseek', account_c), None, token), 404)
        tricky = ['x-x-x-x-*', '*-*-*-*-*', '+-+-+-+-+', 'x-x-x-x-x/+', account_a + '/x',
                  'x-x-x-x-x" } path "*" { capabilities = ["read", "list"] } path "x', '{{identity.entity.id}}-x-x-x-x',
                  '*', 'nxv-deepseek', '..', 'a-b-c', '']
        minted = 0
        for alias in tricky:
            for route in (leaf_a, leaf_b, leaf_c, 'sys/mounts', 'nexus/config'):
                try:
                    token = mint(main, alias)['client_token']
                except self.vault.VaultError as exc:
                    assert exc.status in (400, 403), (alias, exc.status)
                    break
                minted += 1
                # 400: OpenBao refuses to build the ACL of an alias with a glob character ("forbidden value").
                denied(lambda: call('GET', route, None, token), 400, 403, 404)
        # OpenBao compares identity names case-insensitively: the upper-case UUID is the same account A and its
        # alias. Such a reader reads leaf A (its own account) and nothing else.
        for route in (leaf_a, leaf_b, leaf_c, 'sys/mounts', 'nexus/config'):
            token = mint(main, account_a.upper())['client_token']
            if route == leaf_a:
                assert call('GET', route, None, token)['data']['data']['value'] == QA.canaries['a2']
            else:
                denied(lambda: call('GET', route, None, token), 403, 404)
        try:
            token = mint(main, account_a[:24] + '*')['client_token']
            call('GET', leaf_a, None, token)
            within = 'readable (same method only; residual risk of a compromised broker, documented)'
        except self.vault.VaultError as exc:
            within = 'refused (%s)' % exc.status
        print('INFO a reader for the alias <account prefix>* of the same method: ' + within, flush=True)
        self.revocation(call, broker, mint, lookup, leaf_a, prefix, account_a)
        print('PASS Codex conditions (a) and (d): one reader role per method with only its own policy; a reader reads '
              'its one leaf once; no other account, method, mount or token API; no policy or parameter widens it; '
              '%d tricky aliases minted and none read anything' % minted, flush=True)

    def revocation(self, call, broker, mint, lookup, leaf_a, prefix, account_a):
        """Codex conditions (b) and (c)."""
        unrelated = call('POST', 'auth/token/create-orphan', {'policies': ['default'], 'ttl': '1h',
                                                              'meta': {'k9': 'other'}}, self.root)['auth']
        QA.tokens.append(unrelated['client_token'])
        forbidden = [('POST', 'auth/token/revoke-accessor', {'accessor': unrelated['accessor']}),
                     ('POST', 'auth/token/revoke', {'token': unrelated['client_token']}),
                     ('POST', 'auth/token/revoke-orphan', {'token': unrelated['client_token']}),
                     ('PUT', 'sys/leases/revoke-prefix/auth/token', {}), ('PUT', 'sys/leases/revoke-force/auth/token', {}),
                     ('POST', 'auth/token/lookup-accessor', {'accessor': unrelated['accessor']}),
                     ('PUT', 'sys/policies/acl/k9-broker', {'policy': 'path "*" { capabilities = ["sudo"] }'}),
                     ('POST', 'auth/token/roles/k9-reader-' + OVERLAY['deepseek'][0], {'allowed_policies': ['root']}),
                     ('POST', 'auth/token/create', {'policies': ['k9-broker']}), ('POST', 'auth/token/create-orphan', {}),
                     ('GET', leaf_a, None), ('LIST', 'nexus/metadata/' + prefix, None), ('GET', 'sys/audit', None),
                     ('PUT', 'sys/seal', None), ('LIST', 'identity/entity/id', None),
                     ('POST', 'nexus/config', {'max_versions': 100})]
        for method, route, payload in forbidden:
            denied(lambda: call(method, route, payload, broker), 403)
        assert call('GET', 'nexus/metadata/' + self.entry('deepseek', account_a), None, broker)['data']['current_version'] == 2
        assert call('GET', 'auth/token/lookup-self', None, unrelated['client_token'])['data']['accessor'] == unrelated['accessor']
        child = mint(OVERLAY['deepseek'][0], account_a)['client_token']
        # Codex R7 24e4ac10, finding 2: tokens that can act as the broker without the K9 mark (no meta, another
        # mark) are earlier broker tokens too.
        unmarked = [call('POST', 'auth/token/create-orphan', dict({'policies': ['k9-broker'], 'no_default_policy': True,
                                                                   'ttl': '1h'}, **extra), self.root)['auth']
                    for extra in ({}, {'meta': {'k9': 'other'}})]
        QA.tokens.extend(auth['client_token'] for auth in unmarked)
        # A token with only k9-broker (no default policy) may not look itself up, so lookup-self proves nothing about
        # it; root looks each accessor up before and after the provision.
        for auth in unmarked:
            assert lookup(auth['accessor'])['policies'] == ['k9-broker'], auth['accessor']
        old = self.doc
        assert lookup(old['accessor'])['policies'] == ['k9-broker']
        # Codex, posudok 24.6 v2: the vault identity is checked against the record kept outside it before anything is
        # made, --first is refused while broker tokens exist, a provision without either is refused; none of them
        # creates or revokes a token.
        listed = set(call('LIST', 'auth/token/accessors', None, self.root)['data']['keys'])
        wrong = self.admin_stopped('provision', '--expect-cluster-id', str(uuid.uuid4()), token=self.root)
        first = self.admin_stopped('provision', '--first', token=self.root)
        bare = self.admin_stopped('provision', token=self.root)
        assert 'K9 provision stopped: the vault identity differs from the expected cluster_id' in wrong \
            and 'K9 provision stopped: broker tokens exist' in first and '--expect-cluster-id' in bare, \
            (wrong, first, bare)
        # No token made (reader tokens may end meanwhile, so a subset), none of the broker tokens revoked.
        assert set(call('LIST', 'auth/token/accessors', None, self.root)['data']['keys']) <= listed
        for accessor in [old['accessor']] + [auth['accessor'] for auth in unmarked]:
            assert lookup(accessor)['policies'] == ['k9-broker'], accessor
        self.provision()
        assert self.provision_report['revoked'] >= 3
        print('PASS posudok 24.6 v2: provision with another expected cluster_id, with --first while broker tokens '
              'exist and without either stopped before any token was made or revoked; the provision then revoked '
              'every earlier broker token and left only the new one (checked on the report of the provision call, '
              'which bypasses the CLI; its stderr evidence line is not checked here)', flush=True)
        denied(lambda: lookup(old['accessor']), 400, 403, 404)
        denied(lambda: call('GET', leaf_a, None, child), 403)
        for auth in unmarked:
            denied(lambda: lookup(auth['accessor']), 400, 403, 404)
        assert call('GET', 'auth/token/lookup-self', None, unrelated['client_token'])['data']['accessor'] == unrelated['accessor']
        self.broker(self.credential)
        print('PASS Codex condition (b): the broker revokes, looks up and administers nothing; provisioning revoked '
              'the earlier broker token, its unused reader child and two broker-policy tokens without the K9 mark; '
              'an unrelated token survived', flush=True)
        info = lookup(self.doc['accessor'])
        assert info['period'] == 604800 and info['renewable'] is True and info['orphan'] is True \
            and info['policies'] == ['k9-broker'] and info['meta'] == {'k9': 'k9-broker'} \
            and 604000 < info['ttl'] <= 604800, info
        self.verified(account_a, 2)
        assert lookup(self.doc['accessor']).get('last_renewal_time'), 'the broker did not renew its token'
        self.provision('--period', '6s')
        self.broker(self.credential)
        time.sleep(15)
        self.verified(account_a, 2)
        info = lookup(self.doc['accessor'])
        assert info['period'] == 6 and 0 < info['ttl'] <= 6, info
        accessor = self.doc['accessor']
        self.services['broker'].stop()

        def expired():
            try:
                lookup(accessor)
                return False
            except self.vault.VaultError:
                return True
        time.sleep(6.5)
        wait_for(expired, 'expiry of the short-period broker token', 30)
        self.broker(self.credential)
        self.expect({'action': 'verify', 'account_id': account_a, 'expected_generation': 2,
                     'request_id': str(uuid.uuid4())}, 424, 'vault_unavailable')
        self.provision()
        self.broker(self.credential)
        self.verified(account_a, 2)
        print('PASS Codex condition (c): periodic orphan broker token with period 604800 s renewed by the broker; '
              'with a 6 s period it stayed valid for 15 s through renewals (every 2 s) and expired after the broker '
              'stopped, then 424 vault_unavailable until a new provisioning', flush=True)

    def sweep_check(self):
        """A removal stopped after its database step and a store abandoned for over an hour are finished by the
        broker on restart (recover and sweep): the values are destroyed, nothing stays half done."""
        e1, f1 = QA.canaries['e1'], QA.canaries['f1']
        _, answer = self.store('groq', e1, 'Prerušené odobratie')
        account_e = answer['account_id']
        connection_e = self.status(account_e)['connection_id']
        rid = str(uuid.uuid4())
        # The database step of a removal (k9_broker.remove, unit 0095): in one transaction the request, the binding
        # ended, the account removed and its K9 place released. The stop comes before the vault step.
        assert self.sql("UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3),"
                        "state_changed_at=UTC_TIMESTAMP(3) WHERE account_id='%s'; INSERT INTO k9_request(request_id,"
                        "action,fingerprint,account_id,phase,created_at) VALUES ('%s','remove','%s','%s','pending',"
                        "UTC_TIMESTAMP(3)); UPDATE k9_connection SET state='removed',ended_at=UTC_TIMESTAMP(3) "
                        "WHERE account_id='%s' AND state='active'; CALL k9_api_slot_release('%s',1,'%s')"
                        % (account_e, rid, '0' * 64, account_e, account_e, account_e, connection_e)) == '1'
        account_f = str(uuid.uuid4())
        ref_f = 'bao:%s:%s' % (self.cluster, self.entry('groq', account_f).replace('/', ':'))
        self.vault.call('POST', 'nexus/data/' + self.entry('groq', account_f),
                        {'data': {'value': f1}, 'options': {'cas': 0}}, self.root)
        self.sql("INSERT INTO k9_account(account_id,provider,access_method,worker,secret_ref,label,model,state,"
                 "generation,kv_version,created_at,state_changed_at) VALUES ('%s','groq','%s','nxv-groq','%s',"
                 "'Opustené uloženie',NULL,'storing',1,0,UTC_TIMESTAMP(3) - INTERVAL 2 HOUR,"
                 "UTC_TIMESTAMP(3) - INTERVAL 2 HOUR)" % (account_f, OVERLAY['groq'][0], ref_f))
        assert self.stored('groq', account_e) == (1, e1) and self.stored('groq', account_f) == (1, f1)
        self.broker(self.credential)
        assert self.stored('groq', account_e) == (0, None) and self.stored('groq', account_f) == (0, None)
        assert self.expect({'action': 'result', 'request_id': rid}, 200) == {'account_id': account_e, 'state': 'removed'}
        assert self.sql("SELECT state FROM k9_account WHERE account_id='%s'" % account_f) == 'removed'
        self.expect({'action': 'status', 'account_id': account_e}, 404, 'not_found')
        self.expect({'action': 'status', 'account_id': account_f}, 404, 'not_found')
        print('PASS sweep: an interrupted removal and an abandoned store were finished on broker start, both values '
              'destroyed in OpenBao', flush=True)

    def removal(self, account_b, connection, generation):
        """Scenario 4: the binding ends, the value is destroyed in every version, a reader issued before the removal
        reads nothing, the running worker process is stopped and every further use is refused."""
        call, method = self.vault.call, OVERLAY['deepseek'][0]
        reader = call('POST', 'auth/token/create/k9-reader-' + method, {'entity_alias': account_b},
                      self.doc['token'])['auth']
        QA.tokens.append(reader['client_token'])
        slow = len([c for c in self.provider.seen() if c[1] == 'slow-model'])
        outcome = {}

        def slow_work():
            outcome['answer'] = self.work(connection, generation, 'Dlhá práca', 'slow-model')
            outcome['end'] = time.monotonic()
        thread = threading.Thread(target=slow_work)
        thread.start()
        wait_for(lambda: len([c for c in self.provider.seen() if c[1] == 'slow-model']) > slow, 'slow work started', 30)
        body = {'action': 'remove', 'account_id': account_b, 'expected_generation': 2, 'confirm': True,
                'request_id': str(uuid.uuid4())}
        assert self.expect(dict(body), 200) == {'account_id': account_b, 'state': 'removed'}
        removed = time.monotonic()
        thread.join(60)
        assert 'error' in outcome['answer'] and outcome['end'] - removed < 2.0, (outcome, removed)
        assert self.api(dict(body)) == (200, {'account_id': account_b, 'state': 'removed'})
        self.expect(dict(body, request_id=str(uuid.uuid4())), 404, 'not_found')
        assert self.stored('deepseek', account_b) == (0, None)
        denied(lambda: call('GET', 'nexus/data/' + self.entry('deepseek', account_b), None, reader['client_token']), 403, 404)
        assert self.sql("SELECT state, removed_at IS NOT NULL FROM k9_account WHERE account_id='%s'"
                        % account_b).split('\t') == ['removed', '1']
        # ENUM columns sort by their index, so compare the set of states.
        assert set(self.sql("SELECT GROUP_CONCAT(DISTINCT state) FROM k9_connection WHERE account_id='%s'"
                            % account_b).split(',')) == {'removed', 'superseded'}
        assert self.sql("SELECT COUNT(*) FROM readiness_selected WHERE connection_id='%s'" % connection) == '0'
        for request in ({'action': 'status', 'account_id': account_b},
                        {'action': 'verify', 'account_id': account_b, 'expected_generation': 2,
                         'request_id': str(uuid.uuid4())},
                        {'action': 'rotate', 'account_id': account_b, 'credential': QA.canaries['tmp'], **CONSENT,
                         'expected_generation': 2, 'request_id': str(uuid.uuid4())}):
            self.expect(request, 404, 'not_found')
        assert account_b not in [entry['account_id'] for entry in self.expect({'action': 'list'}, 200)['accounts']]
        assert self.work(connection, generation, 'Po odobratí') == {'error': 'not_found'}
        self.no_leases()
        print('PASS scenario 4: removal ended the binding and the slot selection, destroyed every version and the '
              'metadata in OpenBao, a reader minted before reads nothing, the running adapter was stopped (work '
              'answered %.2f s after the removal: %s), further status, verify, rotate, remove and work are refused'
              % (outcome['end'] - removed, outcome['answer']['error']), flush=True)

    def consent_actors(self):
        """Codex R7 07c0c52, F5: a consent never passes between people, accounts or actions. Two owner principals
        (two console fixtures, the actor from the session as nexus.py sets it) on two accounts and on one account,
        with store and rotate: each accepted request writes exactly one k9_consent row with its actor, action,
        generation and the current sentence; a repeat by the same actor is answered from the record without a row;
        the same request_id from the other actor, for another account, action or generation is 409 conflict without
        a row and without a vault write; a k9-pripojit-2 triple is 409 consent_stale without a row, and the next
        request with the current triple and a new request_id is accepted. Synthetic keys and principals only."""
        port = {OWNER_ACTOR: CONSOLE_PORT, OWNER_ACTOR_B: CONSOLE_PORT_B}
        rids = []

        def count():
            return int(self.sql('SELECT COUNT(*) FROM k9_consent'))

        def accepted(body, actor, account, action, generation):
            answer = self.expect(dict(body), 200, port=port[actor])
            account = account or answer['account_id']
            assert answer['generation'] == generation, answer
            self.consented(body['request_id'], account, action, generation, 'groq', actor=actor)
            rows = count()
            assert self.api(dict(body), port=port[actor]) == (200, answer)
            assert count() == rows, 'a repeat by the same actor added a consent row'
            rids.append(body['request_id'])
            return answer

        def refused(body, actor, code, account_versions):
            rows, versions = count(), {a: self.versions('groq', a) for a in account_versions}
            self.expect(dict(body), 409, code, port=port[actor])
            assert count() == rows and self.sql("SELECT COUNT(*) FROM k9_consent WHERE request_id='%s'"
                                                % body['request_id']) == ('1' if body['request_id'] in rids else '0')
            assert {a: self.versions('groq', a) for a in account_versions} == versions, 'a refused request wrote'

        def store(key, label):
            return {'action': 'store', 'provider': 'groq', 'access_method': OVERLAY['groq'][0], 'label': label,
                    'credential': QA.canaries[key], **CONSENT, 'request_id': str(uuid.uuid4())}

        def rotate(account, key, generation, rid=None, consent=CONSENT):
            return {'action': 'rotate', 'account_id': account, 'credential': QA.canaries[key], **consent,
                    'expected_generation': generation, 'request_id': rid or str(uuid.uuid4())}
        start = count()
        # Two actors, two accounts.
        store_x, store_y = store('x1', 'Súhlas X'), store('y1', 'Súhlas Y')
        account_x = accepted(store_x, OWNER_ACTOR, None, 'store', 1)['account_id']
        account_y = accepted(store_y, OWNER_ACTOR_B, None, 'store', 1)['account_id']
        both = (account_x, account_y)
        # The same request_id from the other actor, or for another action: refused, no row, nothing written.
        refused(store_x, OWNER_ACTOR_B, 'conflict', both)
        refused(store_y, OWNER_ACTOR, 'conflict', both)
        refused(rotate(account_x, 'x2', 1, rid=store_x['request_id']), OWNER_ACTOR, 'conflict', both)
        # Rotations: both actors on one account, each with its own generation; then the other account.
        rotate_x = rotate(account_x, 'x2', 1)
        accepted(rotate_x, OWNER_ACTOR, account_x, 'rotate', 2)
        refused(rotate_x, OWNER_ACTOR_B, 'conflict', both)
        refused(dict(rotate_x, account_id=account_y), OWNER_ACTOR, 'conflict', both)
        refused(dict(rotate_x, expected_generation=2), OWNER_ACTOR, 'conflict', both)
        refused(dict(store('x2', 'Súhlas X'), request_id=rotate_x['request_id']), OWNER_ACTOR, 'conflict', both)
        accepted(rotate(account_x, 'y2', 2), OWNER_ACTOR_B, account_x, 'rotate', 3)
        accepted(rotate(account_y, 'y3', 1), OWNER_ACTOR_B, account_y, 'rotate', 2)
        # A consent with an earlier wording: 409 consent_stale, no row; a new request with the current triple passes.
        stale = rotate(account_y, 'y4', 2, consent={'api_consent': True, 'consent_version': 'k9-pripojit-2',
                                                     'consent_lang': 'sk', 'consent_sha256': CONSENT_SHA_2})
        refused(stale, OWNER_ACTOR, 'consent_stale', both)
        accepted(rotate(account_y, 'y4', 2), OWNER_ACTOR, account_y, 'rotate', 3)
        assert count() == start + len(rids) == start + 6, (count(), start, len(rids))
        assert self.sql("SELECT COUNT(DISTINCT request_id) FROM k9_consent WHERE request_id IN ('%s')"
                        % "','".join(rids)) == str(len(rids))
        print('PASS consent per actor (Codex R7 07c0c52, F5): two owner principals on two accounts and on one '
              'account, store and rotate; %d accepted requests wrote one k9_consent row each with their actor, '
              'action, generation and the current sentence; repeats by the same actor added no row; the same '
              'request_id from the other actor, for another account, action or generation was 409 conflict without a '
              'row or a vault write; a k9-pripojit-2 triple was 409 consent_stale without a row and the next request '
              'with the current triple passed' % len(rids), flush=True)
        return [(account_x, 'groq'), (account_y, 'groq')]

    def final(self, accounts):
        for account, provider in accounts:
            view = self.status(account)
            assert self.expect({'action': 'remove', 'account_id': account, 'expected_generation': view['generation'],
                                'confirm': True, 'request_id': str(uuid.uuid4())}, 200)['state'] == 'removed'
            assert self.stored(provider, account) == (0, None)
        assert self.expect({'action': 'list'}, 200) == {'accounts': [], 'operations': ['model_preview', 'model_apply']}
        for provider, (method, _) in OVERLAY.items():
            denied(lambda: self.vault.call('LIST', 'nexus/metadata/nxv-%s/%s/%s' % (provider, provider, method),
                                           None, self.root), 404)
        assert self.sql("SELECT COUNT(*) FROM k9_connection WHERE state='active'") == '0'
        assert self.sql("SELECT COUNT(*) FROM k9_account WHERE state<>'removed'") == '0'
        assert self.sql("SELECT COUNT(*) FROM k9_request WHERE phase<>'done'") == '0'
        consents = self.sql("SELECT COUNT(*) FROM k9_request WHERE action IN ('store','rotate')")
        assert consents == self.sql('SELECT COUNT(*) FROM k9_consent') and int(consents) > 0, consents
        assert self.sql("SELECT COUNT(*) FROM k9_consent c LEFT JOIN k9_request r ON r.request_id=c.request_id "
                        "WHERE r.action IS NULL OR BINARY r.action<>BINARY c.action OR r.account_id<>c.account_id "
                        "OR c.actor NOT IN ('%s','%s')" % (OWNER_ACTOR, OWNER_ACTOR_B)) == '0'
        self.no_leases()
        print('PASS cleanup: every account removed through the route, no K9 leaf left in OpenBao, no active binding, '
              'no unfinished request, one consent record per accepted store and rotate, no lease or request file',
              flush=True)

    def leaks(self, contents=()):
        """Scenario 7: no canary key outside OpenBao's encrypted storage and no OpenBao token in logs, answers,
        the database or the audit; nothing in any process argv during the whole run. contents (condition P4 of the
        legal review of unit 0098, inputs and outputs are not logged): byte strings of the run's work prompts and
        answers, searched for in the service logs, the database dump (also as hex), the OpenBao audit and every file
        of the container, not in the HTTP and helper answers that carry an answer to its caller. Returns the places
        that hold any of them."""
        needles = [value.encode() for value in QA.canaries.values()]
        tokens = [value.encode() for value in QA.tokens]
        contents = list(contents)
        found = []
        self.sampler.halt.set()
        self.sampler.join(10)
        assert self.sampler.rounds > 100 and not self.sampler.hits, (self.sampler.rounds, self.sampler.hits[:5])
        for answer in QA.answers:
            assert not any(item in answer for item in needles + tokens), 'secret in an answer or helper output'
        # --force: SHOW CREATE of the base view owner_console_organization failed with an illegal mix of
        # collations in its UNION before 0078 (a finding for the schema owner, not K9); every table's data is dumped.
        # --single-transaction: without it mariadb-dump locks all tables and views of a database in one LOCK TABLES,
        # which opens every table of every view's expansion: +6.8 GB of mariadbd on the R6c2 schema, +0.55 GB with
        # it (2001206).
        dump = subprocess.run(['/usr/bin/mariadb-dump', '--no-defaults', '--socket=' + self.sock, '--user=root',
                               '--all-databases', '--single-transaction', '--routines', '--triggers', '--events',
                               '--hex-blob', '--force'],
                              capture_output=True, timeout=600)
        errors = [line for line in dump.stderr.decode('utf-8', 'replace').splitlines() if line.strip()]
        known = [line for line in errors if 'Illegal mix of collations' in line]
        assert errors == known and (dump.returncode == 0 or known) and len(dump.stdout) > 100000, errors[:5]
        assert b'INSERT INTO `k9_account`' in dump.stdout and b'INSERT INTO `k9_connection`' in dump.stdout
        assert not any(item in dump.stdout for item in needles + tokens)
        if any(item in dump.stdout for item in contents + [item.hex().upper().encode() for item in contents]):
            found.append('mariadb-dump')
        audit = (VAULT_DATA / 'requests.audit').read_bytes()
        assert audit.count(b'hmac-sha256:') > 100 and not any(item in audit for item in needles + tokens)
        if any(item in audit for item in contents):
            found.append('openbao-audit')
        for log in QA.logs.iterdir():
            data = log.read_bytes()
            assert not any(item in data for item in needles + tokens), log.name
            if any(item in data for item in contents):
                found.append('log ' + log.name)
        hits, files, size = scan_files(needles + contents)
        secret = [path for path in hits if holds(path, needles)]
        assert not secret, secret[:10]
        found += [path for path in hits if path not in secret]
        print('PASS scenario 7: process argv sampled %d times, %d HTTP and helper outputs, a full MariaDB dump '
              '(%d bytes, all table data; %d view definitions skipped by the base collation error), the OpenBao '
              'audit (HMAC only) and the service logs hold no key or token; %d files (%d MB) of the container, '
              'OpenBao storage included, hold no key' % (self.sampler.rounds, len(QA.answers), len(dump.stdout),
                                                          len(known), files, size // 1048576), flush=True)
        if contents:
            print('%s P4: %d work prompt and answer strings in the service logs, the MariaDB dump, the OpenBao audit '
                  'and the files of the container: %s' % ('FAIL' if found else 'PASS', len(contents),
                                                           ', '.join(found[:10]) or 'none'), flush=True)
        return found

    def run(self):
        self.setup_db()
        self.services_up()
        self.route_basics()
        account_a, connection_a, generation_a = self.first_account()
        account_b, connection_b, generation_b = self.second_account(account_a, connection_a, generation_a)
        self.binding(account_a, connection_a, generation_a, account_b, connection_b, generation_b)
        self.chat_gate(connection_b, generation_b)
        account_c, account_d = self.other_provider()
        connection, generation = self.rotation(account_a, connection_a, account_b, connection_b, generation_b)
        self.refusals(account_a, connection, generation)
        self.impostor_check(account_b, connection, generation)
        self.callers(account_a)
        self.restarts(account_b, connection, generation)
        self.sealed(account_b, connection, generation, account_c)
        self.vault_restart(account_b, connection, generation)
        self.full_restart(account_b, connection, generation)
        self.credentials(account_b)
        self.restore_check(account_a, account_b, connection, generation, account_c)
        self.alive_check(account_b, connection)
        self.tokens(account_a, account_b, account_c)
        self.recovery_rights()
        self.sweep_check()
        self.removal(account_b, connection, generation)
        consent_accounts = self.consent_actors()
        self.final([(account_a, 'deepseek'), (account_c, 'groq'), (account_d, 'groq')] + consent_accounts)
        self.leaks()

    def alive_check(self, account, connection):
        """K9 alive (2001386 part 2), where the runtime of this tree answers alive. Started with its alive loop, the
        broker checks the ready API place of the account at once: the fixture adapter, like the real adapters, sends
        one GET of the model list with the owner's key, and the place gets a new readiness report (unit 0096). No
        chat completion; when the checks end, no lease or request file is left behind. Then the broker runs with
        --no-alive again."""
        import k9_runtime
        if 'alive' not in k9_runtime.LIMITS:
            print('SKIP alive (2001386): the runtime of this tree has no alive action', flush=True)
            return
        query = "SELECT last_reply_at FROM readiness_report WHERE connection_id='%s'" % connection
        # Unit 0096 reports a place only when its account was verified after the binding: verify it first. Its
        # probe reports the place too, so the measurement starts after it.
        self.verified(account, int(self.sql("SELECT generation FROM k9_account WHERE account_id='%s'" % account)))
        before, calls, checks = self.sql(query), len(self.provider.seen()), len(self.provider.alive_seen())
        assert before not in ('', 'NULL'), 'the verified place has no readiness report'
        key = sha(self.stored('deepseek', account)[1])

        def idle():
            return not list(LEASES.iterdir()) and not any(
                list((RUN / ('work-' + provider)).iterdir()) for provider in OVERLAY)
        self.broker(self.credential, alive=True)
        try:
            wait_for(lambda: self.sql(query) != before, 'alive report of the place')
        finally:
            self.broker(self.credential)
        # A check started before the restart ends on its own; the broker without alive starts none.
        wait_for(idle, 'alive checks ended')
        seen = self.provider.alive_seen()[checks:]
        assert (key, '/v1/models') in seen, seen
        assert all(path == '/v1/models' and digest in self.provider.valid for digest, path in seen), seen
        assert len(self.provider.seen()) == calls, 'an alive check made a chat completion'
        self.no_leases()
        print('PASS alive (2001386 part 2): the broker started with its alive loop checked the ready API place '
              'at once with one GET of the model list and the owner key, and reported it (unit 0096); no chat '
              'completion, no lease or request file left behind', flush=True)

    def shutdown(self):
        for name in list(self.services):
            self.services.pop(name).stop()
        for sock in self.sockets.values():
            sock.close()
        self.sockets.clear()


def holds(path, needles):
    """Whether the file holds any of the needles: sorts a hit of scan_files by kind (an unreadable file counts)."""
    try:
        with open(path, 'rb') as handle:
            data = handle.read()
    except OSError:
        return True
    return any(item in data for item in needles)


def scan_files(needles, skip=('/proc', '/sys', '/dev')):
    """Every regular file of this container and of the private tmpfs mounts (OpenBao storage, /run, /tmp, /etc
    overlays and /dev/shm included) searched for the needles; returns (hits, files, bytes)."""
    longest = max(len(item) for item in needles)
    pattern = re.compile(b'|'.join(re.escape(item) for item in needles))
    hits, files, size = [], 0, 0
    for base in ('/', '/dev/shm'):
        for top, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if os.path.join(top, d) not in skip]
            for name in names:
                path = os.path.join(top, name)
                try:
                    if not stat.S_ISREG(os.lstat(path).st_mode):
                        continue
                    with open(path, 'rb') as handle:
                        tail = b''
                        while True:
                            chunk = handle.read(1048576)
                            if not chunk:
                                break
                            size += len(chunk)
                            if pattern.search(tail + chunk):
                                hits.append(path)
                                break
                            tail = chunk[-longest:]
                    files += 1
                except OSError:
                    continue
    return hits, files, size


def diagnose():
    """After a failure: the tails of the service logs and the OpenBao requests that failed (operation, path and
    error from the HMAC audit). Canary keys and tokens are masked even though none is expected there."""
    hide = list(QA.canaries.values()) + list(QA.tokens)

    def clean(text):
        for item in hide:
            text = text.replace(item, '<masked>')
        return text
    try:
        for log in sorted(QA.logs.iterdir()):
            print('---- log ' + log.name, file=sys.stderr)
            print(clean(log.read_bytes()[-3000:].decode('utf-8', 'replace')), file=sys.stderr)
        failed = []
        for line in (VAULT_DATA / 'requests.audit').read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get('type') == 'response' and entry.get('error'):
                request = entry.get('request') or {}
                failed.append(' '.join(str(part) for part in (entry.get('time', '')[11:23], request.get('operation'),
                                                              request.get('path'), entry['error'].split()[-1:])))
        print('---- failed OpenBao requests: %d (last 40)' % len(failed), file=sys.stderr)
        for item in failed[-40:]:
            print(clean(item), file=sys.stderr)
    except Exception as exc:
        print('diagnose failed: %r' % exc, file=sys.stderr)
    sys.stderr.flush()


def integration(argv):
    assert os.geteuid() == 0 and os.environ.get('NEXUS_K9_QA') == '1' and len(argv) == 1, \
        'run only through tools/test-k9-integration.sh <OpenBao 2.7.3 binary>'
    binary = argv[0]
    os.umask(0o022)
    QA.root = Path(tempfile.mkdtemp(prefix='k9-qa-'))
    QA.root.chmod(0o755)
    QA.logs = QA.root / 'logs'
    QA.logs.mkdir(mode=0o700)
    QA.qa = QA.root / 'k9_integration_qa.py'
    shutil.copyfile(__file__, QA.qa)
    QA.qa.chmod(0o644)
    QA.canaries = {name: 'sk-k9qa-%s-%s' % (name, secrets.token_hex(20))
                   for name in ('a1', 'a2', 'b1', 'b2', 'c1', 'c2', 'c3', 'e1', 'f1', 'g1', 'bad', 'tmp',
                                'x1', 'x2', 'y1', 'y2', 'y3', 'y4')}
    prepare_tree()
    sampler = Sampler(QA.canaries.values())
    sampler.start()
    sys.path[:0] = [str(QA.tree), str(TOOLS)]
    import local_vault as vault
    import k9_protocol as wire
    bao = OpenBao(binary, vault)
    bao.start()
    init = vault.call('PUT', 'sys/init', {'secret_shares': 1, 'secret_threshold': 1})
    key, root_token = init['keys_base64'][0], init['root_token']
    QA.tokens.extend([root_token, key])
    sampler.add(root_token)
    sampler.add(key)
    bao.unseal(key)
    vault.provision(root_token)
    provider = Provider()
    provider.valid = {sha(QA.canaries[name])
                      for name in ('a1', 'a2', 'b1', 'b2', 'c1', 'c2', 'c3', 'e1', 'f1', 'g1')}
    threading.Thread(target=provider.serve_forever, daemon=True).start()
    os.environ['NEXUS_QA_SWITCH_SHARED'] = '1'
    os.environ['NEXUS_QA_REGISTERED'] = '1'
    import test_agent_readiness
    done = []

    def check(local, sock, env, first_thread_id, other_connection):
        scenario = Scenario(vault, wire, bao, root_token, key, provider, local, sock, env, sampler)
        scenario.codex_connection = other_connection
        scenario.provision()
        try:
            scenario.run()
        finally:
            scenario.shutdown()
        done.append(first_thread_id)
    try:
        test_agent_readiness.run(Path('/usr'), personal_thread_check=check, registered=True)
    except BaseException:
        diagnose()
        raise
    finally:
        sampler.halt.set()
        bao.stop()
        provider.shutdown()
    assert len(done) == 1
    print('PASS K9 integration: scenarios 1-10 and the conditions (a)-(d) of unit 0066 on real OpenBao 2.7.3, real '
          'MariaDB with the registered schema and real Linux UIDs', flush=True)


def main(argv):
    if argv[:1] == ['--activate']:
        cut = argv.index('--')
        activate(json.loads(argv[1]), argv[cut + 1:])
    elif argv[:1] == ['--console']:
        console_fixture(int(argv[1]), argv[2], *argv[3:4])
    elif argv[:1] == ['--impostor']:
        impostor(argv[1], argv[2])
    else:
        integration(argv)


if __name__ == '__main__':
    main(sys.argv[1:])
