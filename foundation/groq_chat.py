# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Text-only GroqCloud via the local, pinned first-party Groq MCP application."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import select
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

REVISION = '34da4ef1f97c362eff5f02d297cee3aece112fb0'
ROOT = Path('/opt/redimo-nexus-groq-chat') / REVISION
LOCK = Path(__file__).with_name('groq-chat-lock.json')
ENTRY_SHA256 = 'd6ce64c8868fce984d753a941e05c0bf3432261a5cee4b38fd63ebeca61556c4'
RUNTIME = Path('/run/redimo-nexus')
MODELS = ('llama-3.3-70b-versatile', 'meta-llama/llama-4-scout-17b-16e-instruct')
PROBE = 'Reply only with the word OK.'
BANNER = b'Starting Groq TTS server'
PROTOCOL = '2024-11-05'
_guard = threading.Lock()
_busy = threading.Lock()
_session = None
_child = None
_generation = 0


def protected(path, directory):
    meta = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    return kind(meta.st_mode) and meta.st_uid == 0 and not meta.st_mode & 0o022


@functools.lru_cache(maxsize=16384)
def _file_sum(path, device, inode, ctime, size):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def tree_digest(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        meta = path.lstat()
        if stat.S_ISDIR(meta.st_mode):
            if not protected(path, True):
                return None
            continue
        if not protected(path, False):
            return None
        checksum = _file_sum(path, meta.st_dev, meta.st_ino, meta.st_ctime_ns, meta.st_size)
        digest.update((path.relative_to(root).as_posix()+'\0'+checksum+'\n').encode())
    return digest.hexdigest()


def verify(root):
    return tree_digest(root) == json.loads(LOCK.read_bytes())['tree_sha256']


def host_prerequisites():
    return (sys.version_info[:2] == (3,12) and os.uname().machine == 'x86_64'
            and all(os.access('/usr/bin/'+cmd, os.X_OK) for cmd in ('ld', 'objdump')))


def begin():
    if not available():
        raise RuntimeError('groq_chat_unavailable')
    return {'url':'https://console.groq.com/keys', 'credential':'api_key'}


def available():
    try:
        entry = ROOT/'app'/'server.py'
        if not host_prerequisites() or not all(protected(p, True) for p in entry.parents) or not protected(entry, False):
            return False
        meta = entry.stat()
        return _file_sum(entry, meta.st_dev, meta.st_ino, meta.st_ctime_ns, meta.st_size) == ENTRY_SHA256
    except (OSError, ValueError, KeyError):
        return False


def _stop(process):
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def disconnect():
    global _generation, _session
    with _guard:
        _generation += 1
        _session = None
        _stop(_child)


def ready():
    with _guard:
        return _session is not None and available()


def _send(process, obj):
    process.stdin.write(json.dumps({'jsonrpc':'2.0', **obj}, separators=(',',':')).encode()+b'\n')
    process.stdin.flush()


def _exchange(process, model, prompt, limit):
    buffer = bytearray()
    deadline = time.monotonic() + 80

    def line():
        while b'\n' not in buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                raise ValueError('timeout')
            chunk = os.read(process.stdout.fileno(), 8192)
            if not chunk or len(buffer) + len(chunk) > 160000:
                raise ValueError('invalid Groq output')
            buffer.extend(chunk)
        end = buffer.index(b'\n')
        message = bytes(buffer[:end])
        del buffer[:end+1]
        return message

    def result(number):
        obj = json.loads(line())
        if obj.get('jsonrpc') != '2.0' or type(obj.get('id')) is not int or obj['id'] != number or 'error' in obj:
            raise ValueError('invalid response')
        return obj['result']

    if line() != BANNER:
        raise ValueError('invalid startup')
    _send(process, {'id':1, 'method':'initialize', 'params':{
        'protocolVersion':PROTOCOL, 'capabilities':{},
        'clientInfo':{'name':'redimo-nexus','version':'1'}}})
    hello = result(1)
    if (hello.get('protocolVersion') != PROTOCOL or hello['serverInfo'].get('name') != 'groq-mcp'
            or 'tools' not in hello['capabilities']):
        raise ValueError('invalid peer')
    _send(process, {'method':'notifications/initialized'})
    messages = [{'role':'user','content':prompt}]
    marker = None
    if prompt != PROBE:
        # The vendor returns text only; require evidence that the final line arrived.
        marker = 'NEXUS-END-' + secrets.token_hex(16)
        messages.insert(0, {'role':'system','content':
            'After the complete plan, append this exact marker on a new final line: ' + marker})
    _send(process, {'id':2, 'method':'tools/call', 'params':{
        'name':'chat_completion', 'arguments':{
            'model':model, 'messages':messages,
            'max_completion_tokens':limit, 'save_to_file':False}}})
    reply = result(2)
    if reply.get('isError') is not False or len(reply['content']) != 1 or buffer:
        raise ValueError('Groq call failed')
    item = reply['content'][0]
    if item.get('type') != 'text' or not isinstance(item.get('text'),str) or not 1 <= len(item['text'].strip()) <= 24000:
        raise ValueError('invalid Groq text')
    answer = item['text'].strip()
    if marker:
        body, separator, last = answer.rpartition('\n')
        if not separator or last != marker or not body.strip() or marker in body:
            raise ValueError('incomplete Groq plan')
        return body.strip()
    return answer


def _request(key, model, prompt, limit, generation):
    global _child
    if not available() or not verify(ROOT):
        raise RuntimeError('groq_chat_unavailable')
    meta = RUNTIME.lstat()
    if (not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o022
            or subprocess.check_output(['/usr/bin/findmnt','--first-only','-n','-o','FSTYPE','-T',str(RUNTIME)],
                                       env={'PATH':'/usr/bin:/bin'}, timeout=5).strip() != b'tmpfs'):
        raise RuntimeError('groq_runtime_unsafe')
    with tempfile.TemporaryDirectory(dir=RUNTIME) as cwd:
        env = {'GROQ_API_KEY':key, 'HOME':cwd, 'TMPDIR':cwd,
               'ALSA_CONFIG_PATH':str(ROOT/'app'/'asound.conf'), 'JACK_NO_START_SERVER':'1',
               'LANG':'C.UTF-8', 'PATH':'/usr/bin:/bin', 'LD_LIBRARY_PATH':str(ROOT/'lib')}
        # The pinned app imports its own dependencies; no project or user Python paths.
        program = [sys.executable,'-IBSu',str(Path(__file__).resolve()),'--vendor']
        with _guard:
            if generation != _generation:
                raise RuntimeError('groq_account_changed')
            process = subprocess.Popen(program, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, env=env, cwd=cwd,
                                       start_new_session=True, umask=0o077)
            _child = process
        try:
            return _exchange(process, model, prompt, limit)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
            raise RuntimeError('groq_chat_call_failed') from None
        finally:
            _stop(process)
            process.wait()
            process.stdin.close()
            process.stdout.close()
            with _guard:
                if _child is process:
                    _child = None


def connect(key, model):
    global _session, _generation
    if not isinstance(key,str) or not re.fullmatch(r'gsk_[a-zA-Z0-9]{12,256}', key):
        raise ValueError('invalid_groq_key')
    if model not in MODELS:
        raise ValueError('unsupported_groq_model')
    if not _busy.acquire(blocking=False):
        raise RuntimeError('groq_chat_busy')
    try:
        with _guard:
            _generation += 1
            epoch = _generation
            _session = None
        if _request(key, model, PROBE, 64, epoch).upper().strip(' .') != 'OK':
            raise RuntimeError('groq_chat_probe_failed')
        with _guard:
            if epoch != _generation:
                raise RuntimeError('groq_account_changed')
            _session = (key, model)
    finally:
        _busy.release()


def plan(prompt):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt != BRIEF and not is_public_brief(prompt):
        raise ValueError('unsupported_groq_task')
    if not _busy.acquire(blocking=False):
        raise RuntimeError('groq_chat_busy')
    try:
        with _guard:
            if _session is None:
                raise RuntimeError('groq_chat_disconnected')
            credentials, epoch = _session, _generation
        answer = _request(*credentials, prompt, 1800, epoch)
        with _guard:
            if _generation != epoch:
                raise RuntimeError('groq_account_changed')
        return answer
    finally:
        _busy.release()


if __name__ == '__main__' and sys.argv[1:] == ['--vendor']:
    import runpy
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    sys.path[:0] = [str(ROOT/'app'), str(ROOT/'python')]
    runpy.run_path(str(ROOT/'app/server.py'), run_name='__main__')
