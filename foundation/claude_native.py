# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Text-only Claude Code slot for one owner. No API client or persistent credential."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import tempfile
import threading
import time

BINARY = Path('/opt/redimo-nexus-claude/claude')
CHECKSUM = '4c00839cf46beb2b38ec310105f2d538f7f9321fe46c636299b74bcab94626b1'
RUNTIME = Path('/run/redimo-nexus')
MANAGED = Path('/etc/claude-code')
_lock = threading.RLock()
_generation = 0
_session = None
_process = None


class ProviderError(RuntimeError):
    pass


@functools.lru_cache(maxsize=2)
def _integrity(path, device, inode, size, ctime):
    with path.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest() == CHECKSUM


def installed():
    """Verify the pinned vendor executable and its entire root-owned path."""
    try:
        for path in (*reversed(BINARY.parents), BINARY):
            info = path.lstat()
            if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
                return False
        if not stat.S_ISREG(info.st_mode) or not os.access(BINARY, os.X_OK):
            return False
        return _integrity(BINARY, info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns)
    except OSError:
        return False


def available():
    """The automated Console route additionally needs an isolated settings environment."""
    if not installed():
        return False
    try:
        MANAGED.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def _check_available():
    if not available():
        raise ProviderError('Overená izolovaná aplikácia Claude Code nie je dostupná.')


def begin():
    _check_available()
    return {'url':'https://platform.claude.com/settings/keys', 'credential':'api_key'}


def _kill(process):
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def disconnect():
    global _generation, _session
    with _lock:
        _generation += 1
        _session = None
        _kill(_process)


def ready():
    with _lock:
        return _session is not None and available()


def _context():
    info = RUNTIME.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ProviderError('Skontroluj vlastníka a práva dočasného priestoru Claude Code.')
    fs = subprocess.run(['/usr/bin/findmnt','-n','-o','FSTYPE','-T',str(RUNTIME)],
                        capture_output=True, timeout=5, env={'PATH':'/usr/bin:/bin'})
    if fs.returncode or fs.stdout.strip() != b'tmpfs':
        raise ProviderError('Claude Code vyžaduje súkromný dočasný priestor v pamäti.')
    return tempfile.TemporaryDirectory(prefix='claude-',dir=RUNTIME)


def _run(key, model, prompt, generation, budget):
    global _process
    _check_available()
    try:
        with _context() as directory, tempfile.TemporaryFile(dir=directory) as source:
            source.write(prompt.encode('utf-8')); source.seek(0)
            env = {'HOME':directory, 'TMPDIR':directory, 'CLAUDE_CONFIG_DIR':directory,
                   'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','DISABLE_UPDATES':'1',
                   'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC':'1','ANTHROPIC_API_KEY':key}
            cmd = [str(BINARY),'-p','--bare','--model',model,'--tools','','--disable-slash-commands',
                   '--permission-mode','dontAsk','--strict-mcp-config','--mcp-config','{"mcpServers":{}}',
                   '--setting-sources','','--no-session-persistence','--max-turns','1',
                   '--max-budget-usd',budget,'--output-format','json']
            with _lock:
                if generation != _generation or _process is not None:
                    raise ProviderError('Volanie Claude Code bolo zrušené alebo aplikácia práve pracuje.')
                process = subprocess.Popen(cmd, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                           env=env, cwd=directory, start_new_session=True)
                _process = process
            try:
                deadline = time.monotonic()+120
                raw = bytearray()
                while len(raw)<=131072:
                    remaining = deadline-time.monotonic()
                    if remaining <= 0 or not select.select([process.stdout],[],[],remaining)[0]:
                        raise ProviderError('Vypršal časový limit Claude Code.')
                    block = os.read(process.stdout.fileno(),8192)
                    if not block:
                        break
                    raw.extend(block)
                if len(raw)>131072:
                    raise ProviderError('Odpoveď Claude Code prekročila veľkostný limit.')
                code = process.wait(timeout=max(0.1,deadline-time.monotonic()))
                with _lock:
                    if generation != _generation:
                        raise ProviderError('Volanie Claude Code bolo zrušené.')
                try:
                    result = json.loads(raw)
                except ValueError:
                    result = None
                if not isinstance(result,dict) or result.get('type') != 'result':
                    raise ProviderError('Aplikácia Claude Code neposkytla čitateľnú odpoveď.')
                if result.get('subtype') == 'error_max_budget_usd':
                    raise ProviderError('Claude Code dosiahol rozpočet volania.')
                if code or result.get('is_error') is not False or result.get('subtype') != 'success':
                    raise ProviderError('Claude Code odmietol volanie. Over kľúč, model a limity účtu.')
                answer = result.get('result')
                if not isinstance(answer,str) or not 1<=len(answer.strip())<=24000:
                    raise ProviderError('Claude Code neposkytol text v povolenom rozsahu.')
                return answer.strip()
            finally:
                _kill(process)
                process.wait(timeout=5)
                process.stdout.close()
                with _lock:
                    if _process is process:
                        _process = None
    except (OSError,subprocess.SubprocessError):
        raise ProviderError('Aplikáciu Claude Code sa nepodarilo spustiť alebo ukončiť v časovom limite.') from None


def finish(key, model, *, api_consent=False):
    global _session
    if api_consent is not True:
        raise ProviderError('Potvrď účtovanie v Claude Console vrátane overovacieho volania.')
    if not isinstance(key,str) or not re.fullmatch(r'sk-ant-api[A-Za-z0-9_-]{12,500}',key):
        raise ProviderError('Zadaj platný kľúč Anthropic Console.')
    if not isinstance(model,str) or not re.fullmatch(r'claude-[A-Za-z0-9._-]{1,120}',model):
        raise ProviderError('Zadaj presný identifikátor modelu Claude.')
    with _lock:
        disconnect()
        generation = _generation
    result = _run(key,model,'Reply only with the word OK.',generation,'0.10')
    if result.upper().strip(' .') != 'OK':
        raise ProviderError('Claude Code nepotvrdil skúšobné spojenie.')
    with _lock:
        if generation != _generation:
            raise ProviderError('Pripojenie Claude Code bolo zrušené.')
        _session = (key,model)
    return {'model':model}


def plan(prompt):
    if not isinstance(prompt,str) or not 1<=len(prompt.strip())<=12000:
        raise ProviderError('Neplatné zadanie pre Claude Code.')
    with _lock:
        if _session is None:
            raise ProviderError('Pripoj účet v aplikácii Claude Code.')
        key, model = _session
        generation = _generation
    return _run(key,model,prompt,generation,'0.75')
