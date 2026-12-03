# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Official Codex authentication and text-only planning, with a separate home per billing route."""
import atexit
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time

BINARY = "/opt/redimo-nexus/providers/codex-0.173.0"
BINARY_SHA256 = "fd23df981d9e8453e0ce40dd40017ea0d171bc46d78e47dde3ce793ee31d9d63"
_hash_lock = threading.Lock()
_binary_cache = None
ROOT = Path("/run/redimo-nexus/codex")
# Fixed routes for the pinned official client. Never read an endpoint from owner input or environment.
_API_BASE = "https://api.openai.com/v1"
_CHATGPT_BASE = "https://chatgpt.com/backend-api"
VERIFY_URL = "https://auth.openai.com/codex/device"
_lock = threading.RLock()
_login = None
_api_session = None
_state = 'idle'
LOGIN_TTL = 15 * 60


def available():
    """Verify ownership and the official installer digest, hashing once per inode change."""
    global _binary_cache
    executable = Path(BINARY)
    try:
        for directory in executable.parents:
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o022:
                return False
        fd=os.open(executable,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as stream:
            info=os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o022
                    or not os.access(executable,os.X_OK)):
                return False
            fingerprint=(info.st_dev,info.st_ino,info.st_size,info.st_ctime_ns,info.st_mtime_ns)
            with _hash_lock:
                if _binary_cache and _binary_cache[0]==fingerprint:
                    return _binary_cache[1]
                digest=hashlib.sha256()
                while chunk:=stream.read(1<<20):
                    digest.update(chunk)
                after=os.fstat(fd)
                if (after.st_ctime_ns,after.st_mtime_ns,after.st_size)!=(info.st_ctime_ns,info.st_mtime_ns,info.st_size):
                    return False
                correct=digest.hexdigest()==BINARY_SHA256
                _binary_cache=(fingerprint,correct)
                return correct
    except OSError:
        return False


def _check_runtime(parent):
    if not available():
        raise RuntimeError("Skontroluj inštaláciu a vlastníka oficiálnej aplikácie Codex.")
    fs = subprocess.run(["/usr/bin/findmnt", "-n", "-o", "FSTYPE", "-T", str(parent)],
                        capture_output=True, timeout=5)
    if fs.returncode or fs.stdout.strip() != b"tmpfs":
        raise RuntimeError("Codex potrebuje chránený dočasný priestor v pamäti.")


def _context(root=None):
    root = ROOT if root is None else root
    _check_runtime(root.parent)
    for directory in (root, root / "home", root / "work"):
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
            raise RuntimeError("Skontroluj vlastníka a práva dočasného priestoru Codex.")
    return {"HOME": str(root / "home"), "CODEX_HOME": str(root / "home"), "PATH": "/usr/bin:/bin",
            "TMPDIR": str(root), "LANG": "C.UTF-8", "RUST_LOG": "off"}


def _stop(process):
    if process and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)


class _LoginAttempt:
    """One pinned app-server stream, including bytes after an RPC response."""

    def __init__(self, process):
        self.process = process
        self.buffer = bytearray()
        self.early_completions = []
        self.login_id = None
        self.challenge = None
        self.deadline = 0

    def message(self, deadline):
        while True:
            end = self.buffer.find(b"\n")
            if end >= 0:
                frame = bytes(self.buffer[:end])
                del self.buffer[:end+1]
                message = json.loads(frame)
                if not isinstance(message, dict):
                    raise ValueError("Invalid app-server frame")
                return message
            if len(self.buffer) >= 262144:
                raise ValueError("Oversized app-server frame")
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.process.stdout], [], [], left)[0]:
                raise TimeoutError
            chunk = os.read(self.process.stdout.fileno(), min(8192, 262144-len(self.buffer)))
            if not chunk:
                raise EOFError
            self.buffer.extend(chunk)

    def send(self, method, params, rid=None):
        msg = {"method": method, "params": params}
        if rid is not None:
            msg["id"] = rid
        self.process.stdin.write(json.dumps(msg).encode()+b"\n")
        self.process.stdin.flush()
        if rid is None:
            return
        deadline = time.monotonic()+15
        while True:
            reply = self.message(deadline)
            if reply.get("id") == rid:
                if not isinstance(reply.get("result"), dict):
                    raise ValueError("Rejected app-server request")
                return reply["result"]
            completion = self.completion(reply)
            if completion is not None:
                # The completion can precede the start reply. Keep only the
                # correlation and a fixed enum, never the provider error text.
                if len(self.early_completions)>=8:
                    raise ValueError("Unexpected login completions")
                self.early_completions.append(completion)

    @staticmethod
    def completion(message):
        if message.get('method') != 'account/login/completed':
            return None
        params = message.get('params')
        if not isinstance(params, dict) or not isinstance(params.get('loginId'), str):
            return None
        if params.get('success') is True and params.get('error') is None:
            result = 'success'
        elif isinstance(params.get('error'), str) and 'device auth timed out after 15 minutes' in params['error']:
            result = 'expired'
        else:
            result = 'failed'
        return params['loginId'], result

    def wait_completion(self):
        for login_id, result in self.early_completions:
            if login_id == self.login_id:
                return result
        while time.monotonic()<self.deadline:
            completion = self.completion(self.message(self.deadline))
            if completion is not None and completion[0] == self.login_id:
                return completion[1]
        raise TimeoutError


def _route_settings(method):
    endpoint = _API_BASE if method=="api" else _CHATGPT_BASE+"/codex"
    return ['model_provider="openai"',f'forced_login_method="{method}"',
            f'openai_base_url="{endpoint}"',f'chatgpt_base_url="{_CHATGPT_BASE}"',
            'cli_auth_credentials_store="file"','analytics.enabled=false']


def _start_server(root,method):
    configs=[flag for setting in _route_settings(method) for flag in ("-c",setting)]
    command=[BINARY,*configs,"app-server","--stdio"]
    env=_context(root)
    process=subprocess.Popen(command,cwd=root/"work",env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL,start_new_session=True,bufsize=0)
    rpc=_LoginAttempt(process)
    try:
        rpc.send("initialize", {"clientInfo":{"name":"redimo_nexus","title":"REDIMO Nexus","version":"1"}},1)
        rpc.send("initialized",{})
        return rpc
    except BaseException:
        _close_server(rpc)
        raise


def _close_server(rpc):
    try:
        _stop(rpc.process)
    finally:
        rpc.process.stdin.close()
        rpc.process.stdout.close()


@contextmanager
def _api_server(root):
    rpc=_start_server(root,"api")
    try:
        yield rpc
    finally:
        _close_server(rpc)


def _check_mode(mode):
    if mode not in ('api','subscription'):
        raise ValueError("Neznámy režim prihlásenia Codex.")


def _clear_login():
    global _login
    attempt = _login
    _login = None
    if attempt is not None:
        _close_server(attempt)
        attempt.challenge = None


def _auth_file(root):
    credential = root / "home" / "auth.json"
    try:
        perms = credential.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(perms.st_mode) or perms.st_uid != os.getuid() or stat.S_IMODE(perms.st_mode) != 0o600:
        raise RuntimeError("Skontroluj vlastníka a práva dočasného prihlásenia Codex.")
    return True


def _credentials_ready():
    if not _auth_file(ROOT):
        return False
    result = subprocess.run([BINARY, "login", "status"], cwd=ROOT / "work",
                            env=_context(), capture_output=True, timeout=10)
    return result.returncode == 0 and b"Logged in using ChatGPT" in (result.stderr+result.stdout).splitlines()


def _watch_login(attempt):
    global _state
    try:
        outcome = attempt.wait_completion()
    except TimeoutError:
        outcome = 'expired'
    except Exception:
        outcome = 'failed'
    with _lock:
        if _login is not attempt:
            return
        if outcome == 'success':
            try:
                # The pinned app-server emits success after persisting auth.
                outcome = 'ready' if _credentials_ready() else 'failed'
            except (OSError, RuntimeError, subprocess.SubprocessError):
                outcome = 'failed'
        _state = outcome
        _clear_login()


def login_state():
    global _state
    with _lock:
        if _state in ('pending','expired','failed'):
            return _state
        try:
            if _credentials_ready():
                _state = 'ready'
            elif _state == 'ready':
                _state = 'failed'
        except (OSError, RuntimeError, subprocess.SubprocessError):
            _state = 'failed'
        return _state


def connect_api(credential,model,*,api_consent=False):
    """Confirm account and model with one explicitly authorized, potentially billed public probe."""
    global _api_session
    if api_consent is not True:
        raise ValueError("Pripojenie vyžaduje súhlas s overením modelu cez platené API.")
    if not isinstance(credential,str) or not re.fullmatch(r"[!-~]{1,2048}",credential):
        raise ValueError("Neplatný API kľúč.")
    if not isinstance(model,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,127}",model):
        raise ValueError("Zadaj identifikátor textového modelu OpenAI.")
    with _lock:
        if _api_session:
            previous,_api_session=_api_session,None
            previous[0].cleanup()
        _check_runtime(ROOT.parent)
        private=tempfile.TemporaryDirectory(prefix="codex-api-",dir=ROOT.parent)
        root=Path(private.name)
        try:
            with _api_server(root) as rpc:
                accepted=rpc.send("account/login/start",{"type":"apiKey","apiKey":credential},2)
                account=rpc.send("account/read",{"refreshToken":False},3).get("account")
                if accepted.get("type")!="apiKey" or not isinstance(account,dict) or account.get("type")!="apiKey" or not _auth_file(root):
                    raise ValueError()
            if _run_plan("Connection check. Respond with the word OK.","api",root,model)!="OK":
                raise ValueError()
        except Exception:
            private.cleanup()
            raise RuntimeError("Codex nepotvrdil spojenie so zvoleným modelom. Skontroluj kľúč, prístup a kredit API.") from None
        _api_session=private,model


def ready(mode='subscription'):
    _check_mode(mode)
    if mode=='subscription':
        return login_state()=='ready'
    with _lock:
        if not _api_session:
            return False
        root=Path(_api_session[0].name)
        try:
            if not _auth_file(root):
                return False
            with _api_server(root) as rpc:
                account=rpc.send("account/read",{"refreshToken":False},2).get("account")
                return isinstance(account,dict) and account.get("type")=="apiKey"
        except (OSError,ValueError,RuntimeError,EOFError,subprocess.SubprocessError):
            return False


def read_subscription_windows():
    """Only read account usage. Do not start a model turn or initiate login."""
    if not _lock.acquire(blocking=False):
        return None
    try:
        if _login is not None or not _auth_file(ROOT):
            return None
        rpc = _start_server(ROOT, "chatgpt")
        try:
            result = rpc.send("account/rateLimits/read", {}, 2)
        finally:
            _close_server(rpc)
        # Discard model-specific/other buckets and all account and billing metadata.
        buckets = result.get("rateLimitsByLimitId")
        if isinstance(buckets, dict) and buckets:
            snapshot = buckets.get("codex")
        else:
            snapshot = result.get("rateLimits")
        if not isinstance(snapshot, dict) or snapshot.get("limitId") not in (None, "codex"):
            return None
        windows = []
        for name in ("primary", "secondary"):
            window = snapshot.get(name)
            if not isinstance(window, dict):
                continue
            used = window.get("usedPercent")
            if type(used) is not int or not 0 <= used <= 100:
                continue
            minutes = window.get("windowDurationMins")
            reset = window.get("resetsAt")
            windows.append({"window_key": name, "used_percent": used,
                            "window_minutes": minutes if type(minutes) is int and 0 < minutes <= 2147483647 else None,
                            "resets_at": reset if type(reset) is int and 0 < reset < 253402300800 else None})
        return windows or None
    finally:
        _lock.release()


def begin():
    global _login, _state
    with _lock:
        state = login_state()
        if state == 'ready':
            raise RuntimeError("Codex je už prihlásený.")
        if state == 'pending' and _login is not None:
            return dict(_login.challenge)
        _clear_login()
        try:
            _login = _start_server(ROOT,"chatgpt")
            reply = _login.send("account/login/start", {"type": "chatgptDeviceCode"}, 2)
            code, login_id = reply.get("userCode"), reply.get("loginId")
            if (reply.get("type") != "chatgptDeviceCode" or reply.get("verificationUrl") != VERIFY_URL
                    or not isinstance(login_id, str) or not 1<=len(login_id)<=256
                    or not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9-]{4,24}", code)):
                raise ValueError("Invalid device challenge")
            challenge = {"url":VERIFY_URL,"code":code}
            _login.login_id = login_id
            _login.challenge = challenge
            _login.deadline = time.monotonic()+LOGIN_TTL
            _state = 'pending'
            threading.Thread(target=_watch_login,args=(_login,),name="codex-device-login",daemon=True).start()
            return dict(challenge)
        except Exception:
            _state = 'failed'
            _clear_login()
            raise RuntimeError("Prihlásenie Codex sa nepodarilo začať. Over spojenie a povolenie device login.") from None


def disconnect(mode='subscription'):
    global _state, _api_session
    _check_mode(mode)
    with _lock:
        if mode=='api':
            if _api_session:
                private,_model=_api_session
                _api_session=None
                try:
                    with _api_server(Path(private.name)) as rpc:
                        rpc.send('account/logout',{},2)
                finally:
                    private.cleanup()
            return
        _clear_login()
        if ROOT.exists():
            _context()
            shutil.rmtree(ROOT)
        _state = 'idle'


def execute_public_pilot(prompt, mode, method):
    """The B1 sender calls this only after committing its owner-approved recipient effect."""
    from manager_bootstrap import is_public_brief
    if (mode, method) not in {("subscription", "chatgpt_device"), ("api", "openai_api")}:
        raise ValueError("invalid_codex_pilot_method")
    if not is_public_brief(prompt):
        raise ValueError("invalid_codex_pilot_digest")
    reply = plan(prompt, mode, single_attempt=True)
    if len(reply.encode("utf-8")) > 12000 or any(ord(char) < 32 and char not in "\n\t" for char in reply):
        raise RuntimeError("invalid_codex_pilot_reply")
    return reply


def _bounded_turn(proc, prompt, limit=256*1024):
    """Stream stdin/stdout concurrently and stop the native process on a deadline or size limit."""
    remaining = memoryview(prompt.encode("utf-8"))
    output = bytearray()
    deadline = time.monotonic() + 120
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("codex_turn_timeout")
            readable, writable, _ = select.select([proc.stdout], [proc.stdin] if remaining else [], [], left)
            if writable:
                count = os.write(proc.stdin.fileno(), remaining[:4096])
                remaining = remaining[count:]
                if not remaining:
                    proc.stdin.close()
            if readable:
                chunk = os.read(proc.stdout.fileno(), min(65536, limit + 1 - len(output)))
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > limit:
                    raise RuntimeError("codex_turn_too_large")
        proc.wait(timeout=max(0,deadline-time.monotonic()))
        if remaining:
            raise RuntimeError("codex_turn_input_incomplete")
        return output
    finally:
        _stop(proc)


def plan(prompt,mode='subscription',*,single_attempt=False):
    _check_mode(mode)
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= 12000:
        raise ValueError("Neplatné zadanie.")
    with _lock:
        if not ready(mode):
            raise RuntimeError("Najprv prihlás Codex.")
        root = ROOT if mode=='subscription' else Path(_api_session[0].name)
        model = None if mode=='subscription' else _api_session[1]
        return _run_plan(prompt,mode,root,model,single_attempt=single_attempt)


def _run_plan(prompt,mode,root,model,*,single_attempt=False):
    auth_method = "chatgpt" if mode=='subscription' else "api"
    config = [*_route_settings(auth_method),'mcp_servers={}', 'approval_policy="never"', 'web_search="disabled"', 'tools.experimental_request_user_input.enabled=false', 'history.persistence="none"',
              'hooks.PreToolUse=[{hooks=[{type="command",command="exit 2",onFailure="block"}]}]']
    if single_attempt:
        endpoint = _API_BASE if auth_method=="api" else _CHATGPT_BASE+"/codex"
        config[0] = 'model_provider="nexus_verified_openai"'
        prefix = "model_providers.nexus_verified_openai."
        config.extend(prefix+entry for entry in ('name="OpenAI"', f'base_url="{endpoint}"', 'wire_api="responses"',
                      'requires_openai_auth=true', 'request_max_retries=0', 'stream_max_retries=0', 'supports_websockets=false'))
    flags = [value for setting in config for value in ("-c", setting)]
    for feature in ("goals", "shell_tool", "unified_exec", "apply_patch_freeform", "view_image", "image_generation",
                    "apps", "plugins", "multi_agent", "multi_agent_v2", "js_repl", "computer_use", "code_mode"):
        flags += ["--disable", feature]
    model_flags = [] if mode=='subscription' else ["--model",model]
    command = [BINARY, *flags, "exec", *model_flags,"--ignore-user-config","--ignore-rules","--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
               "--json", "-"]
    with subprocess.Popen(command, env=_context(root), cwd=root / "work", stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True) as proc:
        try:
            if single_attempt:
                output = _bounded_turn(proc,prompt)
            else:
                output, _ = proc.communicate(prompt.encode(), timeout=120)
        except subprocess.TimeoutExpired:
            _stop(proc)
            raise RuntimeError("Codex prekročil čas na odpoveď.") from None
    if proc.returncode:
        raise RuntimeError("Codex nevrátil plán. Over účet, pripojenie a dostupný limit.")
    parts = []
    completed = False
    for line in output.splitlines():
        event = json.loads(line)
        item = event.get("item", {})
        if single_attempt and event.get("type")=="turn.failed":
            raise RuntimeError("codex_turn_invalid")
        if item and item.get("type") not in {"agent_message", "reasoning", "error"}:
            raise RuntimeError("Codex nepoužil režim textového plánu.")
        if event.get("type") == "item.completed" and item.get("type") == "agent_message":
            if single_attempt:
                parts.clear()  # The last completed assistant response is the one returned to the owner.
            parts.append(item["text"])
        if event.get("type") == "turn.completed":
            completed = True
    result = "\n".join(parts).strip()
    if not completed or not result or len(result) > 16000:
        raise RuntimeError("Codex neposkytol úplný textový plán.")
    return result


atexit.register(_clear_login)
