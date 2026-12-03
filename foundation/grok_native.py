# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""First-party Grok Build. The service passes only the public brief or a consented probe."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import threading
import time

VERSION = '1.0.98'
SHA256 = '60e9ae9afbe0f06ed154877593a31a26460b6bc61374ebab1ec1009261c5b0aa'
SIZE = 210447232
BINARY = Path('/opt/redimo-nexus/providers') / ('grok-' + VERSION)
RUNTIME = Path('/run/redimo-nexus')
ENDPOINT = 'https://api.x.ai/v1'
DENIED = ('Agent,run_terminal_command,read_file,search_replace,list_dir,grep,kill_command_or_subagent,'
          'todo_write,get_command_or_subagent_output,monitor,search_tool,use_tool,workflow,enter_plan_mode,'
          'exit_plan_mode,ask_user_question,send_feedback,image_gen,image_edit,image_to_video,reference_to_video,write')
OFF = ('GROK_PROMPT_SUGGESTIONS', 'GROK_SUGGESTIONS', 'GROK_SUGGESTIONS_AI', 'GROK_TURN_SUMMARY',
       'GROK_TITLE_REFRESH', 'GROK_TELEMETRY_ENABLED', 'GROK_TELEMETRY_TRACE_UPLOAD',
       'GROK_TELEMETRY_MIXPANEL_ENABLED', 'GROK_FEEDBACK_ENABLED', 'GROK_AUTO_UPDATE',
       'GROK_MANAGED_MCPS_ENABLED', 'GROK_CODEX_MCPS_ENABLED', 'GROK_CURSOR_MCPS_ENABLED',
       'GROK_CLAUDE_MCPS_ENABLED')
_session = None
_lock = threading.RLock()


@lru_cache(maxsize=2)
def _digest(path, dev, ino, ctime):
    with path.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def available():
    try:
        for path in (BINARY, *BINARY.parents):
            info = path.lstat()
            if info.st_uid or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
                return False
        info = BINARY.stat()
        return (not os.path.lexists('/etc/grok') and stat.S_ISREG(info.st_mode) and info.st_size == SIZE
                and os.access(BINARY, os.X_OK)
                and _digest(BINARY, info.st_dev, info.st_ino, info.st_ctime_ns) == SHA256)
    except OSError:
        return False


def _answer(output, model):
    events = [json.loads(line) for line in output.splitlines() if line.strip()]
    init, last = events[0], events[-1]
    if (init.get('subtype') != 'init' or init.get('model') != model or init.get('tools') != []
            or init.get('mcp_servers') != [] or init.get('skills') != [] or last.get('type') != 'result'
            or last.get('subtype') != 'success' or last.get('is_error') is not False
            or last.get('num_turns') != 1 or last.get('stop_reason') != 'end_turn'
            or any(event.get('type') not in ('system','assistant','result') for event in events)
            or any(block.get('type') not in ('thinking','text') for event in events
                   for block in event.get('message',{}).get('content',[]))):
        raise ValueError()
    text = last.get('result')
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 12000:
        raise ValueError()
    return text.strip()


def private_home():
    info = RUNTIME.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022 or
            subprocess.check_output(['/usr/bin/findmnt','-no','FSTYPE','-T',str(RUNTIME)],timeout=4).strip() != b'tmpfs'):
        raise RuntimeError('grok_private_runtime_unavailable')
    return tempfile.TemporaryDirectory(dir=RUNTIME, prefix='grok-')


def environment(home):
    env = dict.fromkeys(OFF, '0')
    env.update(HOME=str(home), TMPDIR=str(home), GROK_HOME=str(Path(home)/'.grok'), PATH='/usr/bin:/bin',
               LANG='C.UTF-8', GROK_DISABLE_AUTOUPDATER='1', DISABLE_TELEMETRY='1', BROWSER='/bin/false')
    return env


def _run(key, model, prompt, *, account_home=None, public_pilot=False):
    if (key is None) != (account_home is not None):
        raise ValueError('ambiguous_grok_billing')
    if not available():
        raise RuntimeError('grok_application_unavailable')
    try:
        with private_home() as home:
            config = Path(account_home or home) / '.grok'
            work = Path(home) / 'work'
            config.mkdir(mode=0o700,exist_ok=True)
            work.mkdir(mode=0o700)
            # The native naming request uses the same model and billing route as the owner's task.
            (config/'config.toml').write_text('[models]\nsession_summary='+json.dumps(model)+'\n',encoding='utf-8')
            env = environment(account_home or home)
            env.update(TMPDIR=home,GROK_SESSION_SUMMARY_MODEL=model)
            if public_pilot:
                env.update(GROK_MAX_RETRIES='1', GROK_TURN_TRANSIENT_RETRY='0', GROK_TITLE_REFRESH='0')
            if key is not None:
                env.update(XAI_API_KEY=key,GROK_XAI_API_BASE_URL=ENDPOINT)
            cmd = [str(BINARY),'--verbatim','--model',model,'--tools','','--disallowed-tools',DENIED,
                   '--no-memory','--no-plan','--no-subagents','--disable-web-search','--max-turns','1',
                   '--permission-mode','dontAsk','--system-prompt','Answer in plain text.',
                   '--output-format','streaming-messages-json','-p',prompt]
            proc = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                raw = bytearray()
                deadline = time.monotonic()+120
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout,selectors.EVENT_READ)
                    while len(raw) <= 262144:
                        if not selector.select(max(0,deadline-time.monotonic())) or time.monotonic() >= deadline:
                            raise TimeoutError()
                        block = os.read(proc.stdout.fileno(),8192)
                        if not block:
                            break
                        raw.extend(block)
                if len(raw)>262144 or proc.wait(timeout=max(0.1,deadline-time.monotonic())):
                    raise ValueError()
                return _answer(raw, model)
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=5)
                proc.stdout.close()
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,subprocess.SubprocessError):
        raise RuntimeError('grok_call_failed') from None


def connect(key, model):
    global _session
    if not isinstance(key,str) or not re.fullmatch(r'xai-[A-Za-z0-9._-]{12,500}',key):
        raise ValueError('invalid_grok_key')
    if not isinstance(model,str) or not re.fullmatch(r'grok-[A-Za-z0-9._-]{1,100}',model):
        raise ValueError('invalid_grok_model')
    with _lock:
        _session = None
        if _run(key,model,'Reply only with the word OK.').upper().strip(' .') != 'OK':
            raise RuntimeError('grok_probe_failed')
        _session = (key,model)


def ready():
    return _session is not None and available()


def disconnect():
    global _session
    with _lock:
        _session = None


def plan(prompt):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt != BRIEF and not is_public_brief(prompt):
        raise ValueError('unsupported_grok_task')
    with _lock:
        if _session is None:
            raise RuntimeError('grok_account_unavailable')
        return _run(*_session, prompt)
