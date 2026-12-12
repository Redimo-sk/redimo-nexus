# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""One explicitly selected regional QwenCloud account through the verified Qwen Code CLI."""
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

VERSION = '0.29.2'
ROOT = Path('/opt/redimo-nexus-qwen') / VERSION
TREE_HASH = '0649097238b84707755af0a2adf209b0dc7f304ec8eeaaaf3bbe578796b5f50c'
DEFAULT_METHOD = 'qwen_cloud_intl_standard'
UNSUPPORTED_TOKEN_METHOD = 'qwen_cloud_cn_token'
TOKEN_REGION_ERROR = 'qwen_cn_token_unavailable'
CLOUD_ENDPOINTS = {
    DEFAULT_METHOD: 'https://maas.qwencloudapi.com/compatible-mode/v1',
    'qwen_cloud_cn_standard': 'https://cn-beijing.maas.qwencloudapi.com/compatible-mode/v1',
    'qwen_qianwen_cn_standard': 'https://maas.qianwenaiapi.com/compatible-mode/v1',
    'qwen_cloud_intl_token': 'https://token-plan.maas.qwencloudapi.com/compatible-mode/v1',
}
KEYS = 'https://docs.qwencloud.com/developer-guides/administration/api-keys'
RUNTIME = Path('/run/redimo-nexus')
PROBE = 'Reply only with the word OK.'
DENIED = 'web_fetch get_goal update_goal tool_call tool_search read_mcp_resource agent list_agents task_stop send_message skill read_file manage_memory search_memory zoom_image grep_search report_findings enter_worktree exit_worktree record_artifact cron_create cron_list cron_delete loop_wakeup autofix_pr glob edit notebook_edit run_shell_command'.split()
_lock = threading.RLock()
_epoch = 0
_sub_epoch = 0
_child_subscription = False
_session = None
_child = None


class ProviderError(RuntimeError):
    pass


@functools.lru_cache(maxsize=4096)
def _file_hash(path, dev, ino, size, ctime):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def release_tree(root, enforce_owner=True):
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or (enforce_owner and (info.st_uid or info.st_mode & 0o022)):
            return None
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode):
            return None
        checksum = _file_hash(path, info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns)
        digest.update((relative+'\0'+checksum+'\n').encode())
    return digest.hexdigest()


def available():
    try:
        for directory in (*reversed(ROOT.parents), ROOT):
            meta = directory.lstat()
            if not stat.S_ISDIR(meta.st_mode) or meta.st_uid or meta.st_mode & 0o022:
                return False
        return os.access(ROOT/'node/bin/node', os.X_OK) and release_tree(ROOT) == TREE_HASH
    except OSError:
        return False


def begin():
    if not available():
        raise ProviderError('Overená aplikácia Qwen Code nie je dostupná.')
    return {'url': KEYS, 'credential': 'api_key'}


def cloud_mode(method):
    if method not in CLOUD_ENDPOINTS:
        return None
    return 'subscription' if method.endswith('_token') else 'api'


def _session_matches(method=None):
    if _session is None or len(_session) != 4:
        return False
    _, _, selected, endpoint = _session
    return (selected in CLOUD_ENDPOINTS and endpoint == CLOUD_ENDPOINTS[selected]
            and (method is None or selected == method))


def ready(method=None):
    with _lock:
        return _session_matches(method) and available()


def _stop(process):
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def disconnect():
    global _epoch, _session
    with _lock:
        _epoch += 1
        _session = None
        if not _child_subscription:
            _stop(_child)


def _command(model, subscription=False, method=DEFAULT_METHOD, *, endpoint=None):
    # Bare disables implicit hooks, memory extraction and context discovery.
    # The explicit deny list removes tools on the pinned version; zero calls
    # additionally enforces an execution limit even for unexpected tool requests.
    return [str(ROOT/'node/bin/node'), str(ROOT/'lib/cli-entry.js'), '--bare',
            '--no-telemetry', '--approval-mode', 'default', '--auth-type',
            *(['qwen-subscription'] if subscription else ['openai','--openai-base-url',endpoint or CLOUD_ENDPOINTS[method]]), '--model', model, '--core-tools', 'nexus_no_tools',
            '--exclude-tools', *DENIED, '--max-tool-calls', '0', '--max-session-turns', '1',
            '--max-wall-time', '90', '--output-format', 'json',
            '--system-prompt', 'Produce a text answer only.', '-p', 'Answer the supplied task.']


def _answer(events):
    init, result = events[0], events[-1]
    if (init.get('subtype') != 'init' or init.get('tools') != [] or
            init.get('mcp_servers') != [] or init.get('qwen_code_version') != VERSION or
            result.get('type') != 'result' or result.get('is_error') is not False or
            result.get('subtype') != 'success' or type(result.get('num_turns')) is not int
            or result['num_turns'] != 1):
        raise ValueError()
    answer = result['result']
    if not isinstance(answer,str) or not 1 <= len(answer.strip()) <= 24000:
        raise ValueError()
    return answer.strip()


def _result(raw, code):
    try:
        if code:
            raise ValueError()
        return _answer(json.loads(raw))
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise ProviderError('Qwen Code neposkytol platnú textovú odpoveď. Over kľúč, model a limity účtu.') from None


def _runtime():
    if not available():
        raise ProviderError('Overená aplikácia Qwen Code nie je dostupná.')
    meta = RUNTIME.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o022:
        raise ProviderError('Skontroluj vlastníka a práva dočasného priestoru Qwen Code.')
    fs = subprocess.check_output(['/usr/bin/findmnt','-n','-o','FSTYPE','-T',str(RUNTIME)],
                                 env={'PATH':'/usr/bin:/bin'}, timeout=5)
    if fs.strip() != b'tmpfs':
        raise ProviderError('Qwen Code vyžaduje súkromný dočasný priestor v pamäti.')
    return RUNTIME


def _environment(home,tmp):
    return {'HOME':str(home),'TMPDIR':str(tmp),'PATH':'/usr/bin:/bin','LANG':'C.UTF-8',
            'NODE_DISABLE_COMPILE_CACHE':'1',
            'QWEN_CODE_SYSTEM_SETTINGS_PATH':str(Path(tmp)/'no-system-settings'),
            'QWEN_CODE_SYSTEM_DEFAULTS_PATH':str(Path(tmp)/'no-system-defaults')}


def _cancel_subscription_turn():
    global _sub_epoch
    with _lock:
        _sub_epoch += 1
        if _child_subscription:
            _stop(_child)


def _run(key, model, prompt, epoch, subscription_home=None, *, method=DEFAULT_METHOD, endpoint=None):
    global _child, _child_subscription
    subscription = subscription_home is not None
    def cancelled():
        return epoch != (_sub_epoch if subscription else _epoch)
    try:
        runtime = _runtime()
        with tempfile.TemporaryDirectory(dir=runtime,prefix='qwen-') as tmp:
            work = Path(tmp)/'work'
            work.mkdir(mode=0o700)
            env = _environment(subscription_home or tmp,tmp)
            if not subscription:
                env['OPENAI_API_KEY']=key
            with tempfile.TemporaryFile(dir=tmp) as source:
                source.write(prompt.encode());source.seek(0)
                with _lock:
                    if cancelled() or _child is not None:
                        raise ProviderError('Qwen Code pracuje alebo bolo volanie zrušené.')
                    if not subscription and (endpoint is None or endpoint != CLOUD_ENDPOINTS.get(method)):
                        raise ProviderError('Zvolený koncový bod Qwen sa zmenil. Pripoj správny účet znova.')
                    process = subprocess.Popen(_command(model,subscription,method,endpoint=endpoint), env=env, cwd=work, stdin=source,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
                    _child = process
                    _child_subscription = subscription
                try:
                    deadline = time.monotonic()+100
                    raw = bytearray()
                    while len(raw) <= 262144:
                        remaining = deadline-time.monotonic()
                        if remaining <= 0 or not select.select([process.stdout],[],[],remaining)[0]:
                            raise ProviderError('Vypršal časový limit Qwen Code.')
                        block = os.read(process.stdout.fileno(),8192)
                        if not block:
                            break
                        raw.extend(block)
                    if len(raw)>262144:
                        raise ProviderError('Odpoveď Qwen Code prekročila veľkostný limit.')
                    code = process.wait(timeout=max(0.1,deadline-time.monotonic()))
                    with _lock:
                        if cancelled():
                            raise ProviderError('Volanie Qwen Code bolo zrušené.')
                    return _result(raw,code)
                finally:
                    _stop(process)
                    process.wait(timeout=5)
                    process.stdout.close()
                    with _lock:
                        if _child is process:
                            _child = None
    except (OSError,subprocess.SubprocessError):
        raise ProviderError('Aplikáciu Qwen Code sa nepodarilo spustiť alebo ukončiť v časovom limite.') from None


def connect(key, model, method=DEFAULT_METHOD):
    global _session
    if method == UNSUPPORTED_TOKEN_METHOD:
        raise ProviderError(TOKEN_REGION_ERROR)
    mode = cloud_mode(method)
    if not mode:
        raise ProviderError('Neznámy spôsob pripojenia QwenCloud.')
    pattern = r'sk-sp-[A-Za-z0-9_-]{12,500}' if mode == 'subscription' else r'sk-(?!sp-)[A-Za-z0-9_-]{12,500}'
    if not isinstance(key,str) or not re.fullmatch(pattern, key):
        raise ProviderError('Skontroluj druh kľúča pre zvolený plán QwenCloud.')
    if not isinstance(model,str) or not re.fullmatch(r'qwen[a-z0-9._-]{1,100}',model):
        raise ProviderError('Zadaj presný identifikátor textového modelu Qwen.')
    with _lock:
        endpoint = CLOUD_ENDPOINTS[method]
        disconnect()
        epoch = _epoch
    if _run(key,model,PROBE,epoch,method=method,endpoint=endpoint).upper().strip(' .') != 'OK':
        raise ProviderError('Qwen Code nepotvrdil skúšobné spojenie.')
    with _lock:
        if epoch != _epoch or CLOUD_ENDPOINTS.get(method) != endpoint:
            raise ProviderError('Pripojenie Qwen Code bolo zrušené.')
        _session = (key,model,method,endpoint)
    return {'model':model}


def plan(prompt, method=DEFAULT_METHOD):
    if method == UNSUPPORTED_TOKEN_METHOD:
        raise ProviderError(TOKEN_REGION_ERROR)
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt != BRIEF and not is_public_brief(prompt):
        raise ProviderError('Qwen Code prijíma iba schválené prvé zadanie migrácie.')
    with _lock:
        if not _session_matches(method):
            raise ProviderError('Pripoj účet v aplikácii Qwen Code.')
        key, model, _, endpoint = _session
        epoch = _epoch
    return _run(key,model,prompt,epoch,method=method,endpoint=endpoint)


if __name__ == '__main__':
    import sys
    if len(sys.argv)!=3 or sys.argv[1]!='--verify-tree':
        raise SystemExit(2)
    raise SystemExit(0 if release_tree(Path(sys.argv[2]),False)==TREE_HASH else 1)
