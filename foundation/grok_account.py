# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The owner's Grok Build device login in the official CLI, isolated from API-key billing."""
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlsplit

import grok_native as grok

_lock = threading.RLock()
_account = None
_state = 'idle'
LOGIN_TIMEOUT = 600


def _challenge(raw):
    for match in re.finditer(rb'https://[^\s<>"\x1b]+',raw):
        url = match.group().decode('ascii','strict')
        address = urlsplit(url)
        if (address.scheme != 'https' or address.netloc != 'accounts.x.ai' or
                address.path != '/oauth2/device' or address.fragment):
            continue
        params = parse_qs(address.query,strict_parsing=True)
        codes = params.get('user_code',[])
        if set(params)=={'user_code'} and len(codes)==1 and re.fullmatch(r'[A-Z0-9]{4}-[A-Z0-9]{4}',codes[0]):
            return {'url':url,'code':codes[0]}
    return None


class Account:
    def __init__(self, generation):
        self.generation = generation
        self.home = grok.private_home()
        self.process = None
        self.challenge = None

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                try:
                    os.killpg(self.process.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self.process.wait(timeout=5)
            self.process.stdout.close()
        self.home.cleanup()

    def start(self):
        self.process = subprocess.Popen([str(grok.BINARY),'login','--device-auth'],cwd=self.home.name,
            env=grok.environment(self.home.name),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,start_new_session=True,umask=0o077)
        expiry = time.monotonic()+18
        raw = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout,selectors.EVENT_READ)
            while time.monotonic()<expiry and len(raw)<8192:
                if not selector.select(max(0,expiry-time.monotonic())):
                    break
                block = os.read(self.process.stdout.fileno(),1024)
                if not block:
                    break
                raw.extend(block)
                self.challenge = _challenge(raw)
                if self.challenge:
                    return self.challenge.copy()
        raise RuntimeError('grok_device_login_unavailable')

    def authorized(self):
        # The unmodified CLI must have completed the login and written its private credential.
        # Credential contents never enter Nexus. The provider determines the account's entitlements.
        try:
            cred = Path(self.home.name)/'.grok'/'auth.json'
            info = cred.lstat()
            return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_size>0
        except OSError:
            return False


def _clear(state):
    global _account,_state
    account,_account = _account,None
    _state = state
    if account:
        account.close()


def _wait(account):
    global _state
    try:
        code = account.process.wait(timeout=LOGIN_TIMEOUT)
        state = 'ready' if code == 0 and account.authorized() else 'failed'
    except subprocess.TimeoutExpired:
        state = 'expired'
    with _lock:
        if _account is not account:
            return
        account.challenge = None
        if state=='ready':
            _state = state
        else:
            _clear(state)


def begin(generation=None):
    global _account,_state
    with _lock:
        if not grok.available():
            raise RuntimeError('grok_application_unavailable')
        if _state=='pending' and _account and _account.generation == generation and _account.challenge:
            return _account.challenge.copy()
        if _state=='ready':
            raise RuntimeError('grok_account_connected')
        _clear('idle')
        try:
            _account = Account(generation)
            challenge = _account.start()
            _state = 'pending'
            threading.Thread(target=_wait,args=(_account,),daemon=True).start()
            return challenge
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            _clear('failed')
            raise RuntimeError('grok_device_login_failed') from None


def status():
    with _lock:
        if _state == 'ready' and (not grok.available() or not _account or not _account.authorized()):
            _clear('expired')
        return {'ready': _state=='ready' and grok.available(), 'login_state':_state}


def ready():
    return status()['ready']


def read_subscription_sample(generation):
    with _lock:
        if not generation or not ready() or _account.generation != generation:
            return None
        import grok_billing
        _account.limit_sample = None
        pair = grok_billing.read(_account.home.name, with_details=True)
        if pair is None:
            return None
        window, details = pair
        ms = time.time_ns() // 1_000_000
        # The account instance owns the sample. Logout or replacement drops it.
        _account.limit_sample = (ms, details)
        return window, ms, details.get("end_ms")


def read_subscription_allowance(generation):
    sample = read_subscription_sample(generation)
    return sample[0] if sample else None


def cached_limit_details(generation, measured_ms):
    with _lock:
        if not generation or _state != 'ready' or _account is None or _account.generation != generation:
            return None
        sample = getattr(_account, "limit_sample", None)
        if sample and sample[0] == measured_ms:
            return dict(sample[1])
        return None


def disconnect():
    with _lock:
        try:
            if _state == 'ready' and _account and grok.available():
                subprocess.run([str(grok.BINARY),'logout'],env=grok.environment(_account.home.name),
                               cwd=_account.home.name,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL,timeout=8)
        finally:
            _clear('idle')


def plan(prompt):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt != BRIEF and not is_public_brief(prompt):
        raise ValueError('unsupported_grok_task')
    with _lock:
        if not ready():
            raise RuntimeError('grok_account_unavailable')
        return grok._run(None,'grok-build',prompt,account_home=_account.home.name)


PILOT_ENVELOPE = "grok-build-1.0.98-device-title-and-answer-v1"
PILOT_DISCLOSURE = {
    "version": PILOT_ENVELOPE, "client": "Grok Build 1.0.98", "method": "grok_device",
    "model": "grok-build", "billing": "provider_plan", "operations": ["session_title", "answer"],
    "brief_in_both_requests": True, "may_consume_allowance": True,
    "additional_context": ["native_system_instruction", "os", "shell", "temporary_working_directory",
                           "date", "native_rules", "built_in_workflows"],
}


def execute_public_pilot(prompt, mode, method):
    from manager_bootstrap import is_public_brief
    if (mode, method) != ("subscription", "grok_device") or not is_public_brief(prompt):
        raise ValueError("invalid_grok_pilot")
    with _lock:
        if not ready():
            raise RuntimeError("grok_account_unavailable")
        reply = grok._run(None, "grok-build", prompt, account_home=_account.home.name, public_pilot=True)
        if not reply.strip() or len(reply.encode("utf-8")) > 12000 or any(ord(char) < 32 and char not in "\n\t" for char in reply):
            raise RuntimeError("invalid_grok_pilot_reply")
        return reply
