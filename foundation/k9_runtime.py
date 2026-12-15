# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 worker, one per provider, under its own nologin UID nxv-<provider> (W2-W5 with the adapter owners).

For a broker ticket it asks the broker for a lease, reads the key once through local_vault.read_lease, and runs
the native adapter /etc/redimo-nexus/k9-adapters/<method> with argv [adapter, action, model]. The key goes only
into the descriptor's environment variable, or one stdin line when the descriptor has env null. The prompt goes
only into a 0600 request file named by NEXUS_K9_REQUEST_FILE. The answer is one JSON line on stdout."""
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

# The units run python3 -I, which keeps the script directory off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_protocol as wire
import local_vault

PROBE_PROMPT = 'Reply with the single word OK.'
LIMITS = {'probe': 60, 'work': 300, 'balance': 20, 'alive': 20}
# K9 alive (decision A of 2001367): adapters that GET their provider's documented model list, no tokens; Qwen (Q1)
# sends one capped completion of its cheapest model (at most 40 input and 2 output tokens); xAI GETs its model list
# too (2001386 5b).
ALIVE_METHODS = frozenset(('deepseek_vault_api', 'cerebras_vault_api', 'groq_vault_api', 'mistral_vault_api',
                           'kimi_vault_api', 'meta_vault_api', 'gemini_vault_api', 'qwen_vault_api', 'xai_vault_api'))
MAX_OUTPUT = 262144
MAX_PROMPT = 600000


def parse_output(raw, returncode, key, action):
    """Strict W3/W5 reading of the adapter's stdout. Returns {'text': str} or {'error': code}.

    The key is looked for in the raw bytes and again in the decoded text that would be returned, so no JSON
    spelling of it (\\u escapes of some or all characters, an escaped solidus) reaches the broker or the owner."""
    invalid = {'error': 'provider_invalid_output'}
    if key and key.encode('utf-8') in raw:
        return invalid
    if len(raw) > MAX_OUTPUT:
        return invalid
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        return invalid
    if action == 'probe' and returncode == 0 and not text.strip():
        return {'text': ''}
    if text.endswith('\n'):
        text = text[:-1]
    if '\n' in text or not text:
        return invalid
    try:
        value = json.loads(text)
    except ValueError:
        return invalid
    if not isinstance(value, dict) or len(value) != 1:
        return invalid
    if returncode == 0:
        answer = value.get('text')
        if not isinstance(answer, str) or (key and key in answer) or (action == 'alive' and answer != 'OK'):
            return invalid
        return {'text': answer}
    code = value.get('error')
    # Only a string is looked up: a list or object would raise TypeError in the set (Codex R7 07c0c52, F1).
    return {'error': code} if isinstance(code, str) and code in wire.ADAPTER_ERRORS else invalid


class Worker:
    def __init__(self, provider, table=None, adapters=None, trusted_uid=0, broker_uid=None, run=None):
        self.provider = provider
        self.principal = wire.principal(provider)
        self.methods = {m: s for m, s in (wire.methods() if table is None else table).items()
                        if s['provider'] == provider}
        self.adapters = Path(adapters or wire.ADAPTERS)
        self.trusted_uid = trusted_uid
        self.broker_uid = wire.uid_of(wire.BROKER) if broker_uid is None else broker_uid
        self.run_dir = Path(run or wire.RUN)
        self.workdir = self.run_dir / ('work-' + provider)
        self.groups = {}
        self.lock = threading.Lock()

    def adapter(self, method):
        path = self.adapters / method
        try:
            meta = path.lstat()
            folder = self.adapters.lstat()
        except OSError:
            raise wire.Refused('unavailable') from None
        wire.require(stat.S_ISREG(meta.st_mode) and meta.st_uid == self.trusted_uid and meta.st_mode & 0o111
                     and not meta.st_mode & 0o022 and stat.S_ISDIR(folder.st_mode)
                     and folder.st_uid == self.trusted_uid and not folder.st_mode & 0o022, 'unavailable')
        return path

    def check_workdir(self):
        meta = os.lstat(self.workdir)
        wire.require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.getuid()
                     and stat.S_IMODE(meta.st_mode) == 0o700, 'unavailable')

    def handle(self, uid, data):
        wire.require(uid == self.broker_uid, 'unavailable')
        action = data.get('action')
        if action == 'stop':
            return self.stop(wire.identifier(data.get('account_id')))
        wire.require(action in LIMITS)
        account = wire.identifier(data.get('account_id'))
        ticket = wire.identifier(data.get('ticket'))
        model = data.get('model')
        if action == 'balance':
            wire.require(self.provider == 'deepseek' and model == '' and
                         set(data) == {'action', 'account_id', 'ticket', 'connection_id', 'model'})
        elif action == 'alive':
            wire.require(any(m in ALIVE_METHODS for m in self.methods) and model == '' and
                         set(data) == {'action', 'account_id', 'ticket', 'connection_id', 'model'})
        wire.require(model == '' or (isinstance(model, str) and wire.MODEL.fullmatch(model)))
        if action == 'probe':
            prompt, connection = PROBE_PROMPT, ''
        elif action in ('balance', 'alive'):
            prompt, connection = '', wire.identifier(data.get('connection_id'))
        else:
            prompt, connection = data.get('prompt'), wire.identifier(data.get('connection_id'))
            wire.require(isinstance(prompt, str) and 1 <= len(prompt) <= MAX_PROMPT)
        readers = self.run_dir / 'readers.sock'
        lease = wire.rpc(readers, {'action': 'lease', 'ticket': ticket}, timeout=30, expect_uid=self.broker_uid)
        if 'error' in lease:
            return {'error': lease['error'] if lease['error'] in wire.ERRORS else 'unavailable'}
        ref = lease.get('ref')
        fields = ref.split(':') if isinstance(ref, str) else []
        key = None
        consumed = False
        try:
            wire.require(len(fields) == 6 and fields[2] == self.principal and fields[3] == self.provider
                         and fields[4] in self.methods and fields[5] == account
                         and (action != 'balance' or fields[4] == 'deepseek_vault_api')
                         and (action != 'alive' or fields[4] in ALIVE_METHODS), 'unavailable')
            key = local_vault.read_lease(ref)
        except (local_vault.VaultError, OSError, ValueError, KeyError, TypeError):
            key = None
        finally:
            # The broker answers released only after the lease file is gone (Codex R7 24e4ac10, finding 2). Without
            # that answer the key is not used: the owner sees vault_unavailable and the broker retries the removal.
            try:
                answer = wire.rpc(readers, {'action': 'consume', 'ticket': ticket}, timeout=10,
                                  expect_uid=self.broker_uid)
                consumed = answer.get('released') is True
            except wire.Refused:
                consumed = False
        if not consumed or not isinstance(key, str) or not key:
            key = None
            return {'error': 'vault_unavailable'}
        try:
            return self.run(account, fields[4], action, model, prompt, connection, key)
        finally:
            del key

    def track(self, account, pgid, add=True):
        with self.lock:
            groups = self.groups.setdefault(account, set())
            if add:
                groups.add(pgid)
            else:
                groups.discard(pgid)
                if not groups:
                    self.groups.pop(account, None)

    def stop(self, account):
        with self.lock:
            groups = list(self.groups.get(account, ()))
        for pgid in groups:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return {'stopped': True}

    def run(self, account, method, action, model, prompt, connection, key):
        """Run the native adapter with the key (the K9 runtime contract for adapters, W2-W5)."""
        spec = self.methods[method]
        try:
            adapter = self.adapter(method)
            self.check_workdir()
        except (wire.Refused, OSError):
            return {'error': 'provider_failed'}
        fd, request = tempfile.mkstemp(dir=self.workdir, prefix='request-')
        process = reader = None
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump({'prompt': prompt, 'model': model, 'connection_id': connection}, handle)
            env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'HOME': '/nonexistent', 'NEXUS_K9_REQUEST_FILE': request}
            if spec['env'] is not None:
                env[spec['env']] = key
            process = subprocess.Popen([str(adapter), action, model], env=env, cwd='/', close_fds=True,
                                       start_new_session=True, stderr=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stdin=subprocess.PIPE if spec['env'] is None else subprocess.DEVNULL)
            self.track(account, process.pid)
            chunks = []
            reader = threading.Thread(target=self.collect, args=(process.stdout, chunks), daemon=True)
            reader.start()
            if spec['env'] is None:
                try:
                    process.stdin.write(key.encode('utf-8') + b'\n')
                    process.stdin.close()
                except OSError:
                    pass
            deadline = time.monotonic() + LIMITS[action]
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                self.kill(process)
                return {'error': 'provider_timeout'}
            reader.join(timeout=max(0.1, deadline - time.monotonic()))
            if reader.is_alive():
                self.kill(process)
                return {'error': 'provider_timeout'}
            return parse_output(b''.join(chunks), process.returncode, key, action)
        finally:
            if process is not None:
                self.kill(process)
                self.track(account, process.pid, add=False)
                if reader is not None:
                    reader.join(timeout=2)
                # A reader still blocked (a descendant escaped the group and holds the pipe) keeps its stream.
                if reader is None or not reader.is_alive():
                    process.stdout.close()
                if process.stdin is not None and not process.stdin.closed:
                    try:
                        process.stdin.close()
                    except OSError:
                        pass
            try:
                os.unlink(request)
            except FileNotFoundError:
                pass

    @staticmethod
    def collect(stream, chunks):
        size = 0
        while True:
            data = stream.read(65536)
            if not data:
                break
            if size <= MAX_OUTPUT:
                chunks.append(data)
            size += len(data)

    @staticmethod
    def kill(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def main(argv):
    if len(argv) != 3 or argv[1] != 'serve' or not local_vault.LABEL.fullmatch(argv[2]):
        print('usage: k9_runtime.py serve <provider>', file=sys.stderr)
        return 2
    worker = Worker(argv[2])
    wire.require(worker.methods and os.getuid() == wire.uid_of(worker.principal), 'unavailable')
    # Request files of an earlier process (systemd removes the RuntimeDirectory on stop; a crash may leave them).
    try:
        stale = [name for name in os.listdir(worker.workdir) if name.startswith('request-')]
    except FileNotFoundError:
        stale = []
    for name in stale:
        try:
            os.unlink(os.path.join(worker.workdir, name))
        except OSError:
            pass
    sockets = wire.activated(('worker',))
    wire.Server(sockets['worker'], worker.handle, lambda uid: uid == worker.broker_uid).serve_forever()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
