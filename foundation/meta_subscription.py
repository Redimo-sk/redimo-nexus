# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Use Muse Code's own browser login and its read-only allowance command."""
import json
import os
import re
import select
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlsplit

import meta_api_native as muse

ProviderError = muse.ProviderError
_slot = muse.TurnSlot()
_home = None
_login = None
_timer = None
_state = "idle"
_account = False
_last_check = 0.0
_plans = {"everyday usage", "high usage", "power usage", "maximum usage"}


def paid_allowance(report):
    if not isinstance(report, dict) or type(report.get("schemaVersion")) is not int or report["schemaVersion"] != 1:
        return False
    allowance = report.get("allowance")
    if report.get("reason") or not isinstance(allowance, dict):
        return False
    tier = allowance.get("tier")
    observed = allowance.get("asOfMs")
    return (isinstance(tier, str) and tier.lower().removeprefix("muse code ") in _plans
            and type(observed) is int and -30 <= time.time() - observed / 1000 <= 300)


def _allowance_report(home, env):
    if not muse._isolated_config(env, home):
        return None
    result = subprocess.run([str(muse.meta_native.BINARY), "usage", "--json"], cwd=home, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=10)
    if result.returncode or len(result.stdout) > 16000:
        return None
    report = json.loads(result.stdout)
    if paid_allowance(report):
        return report["allowance"]
    return None


def evidence(home, env):
    return _allowance_report(home, env) is not None


def read_subscription_allowance():
    """Minimized native measurements, without account, plan or other billing metadata."""
    if not _slot.lock.acquire(blocking=False):
        return None
    try:
        if not _account or not muse.available():
            return None
        home = _home.name
        allowance = _allowance_report(home, muse.environment(home, home))
        if allowance is None:
            return None
        return subscription_windows(allowance)
    finally:
        _slot.lock.release()


def subscription_windows(allowance):
    windows = []
    observed_ms = allowance["asOfMs"]
    for key, minutes in (("window", 300), ("weekly", 10080)):
        item = allowance.get(key)
        if not isinstance(item, dict):
            continue
        duration = item.get("windowDurationMins")
        if duration is not None and (type(duration) is not int or duration != minutes):
            continue
        used, reset = item.get("usedPercent"), item.get("resetsAtMs")
        if type(used) is not int or used < 0:
            continue
        if type(reset) is not int or not observed_ms < reset <= observed_ms + minutes * 60000:
            continue
        windows.append({"window_minutes": minutes, "used_percent": used, "resets_at": reset // 1000})
    return {"observed_at_ms": observed_ms, "windows": windows}


def _clear(state):
    global _home, _login, _timer, _account, _state, _last_check
    _slot.cancel()
    if _timer:
        _timer.cancel()
        _timer = None
    if _login:
        muse._kill(_login)
        _login.wait(timeout=5)
        _login.stdout.close()
        _login = None
    if _home:
        _home.cleanup()
        _home = None
    _state = state
    _account = False
    _last_check = 0.0


def _expire(login):
    with _slot.lock:
        if _login is login and _state == "pending":
            if login.poll() == 0:
                status()
            else:
                _clear("expired")


def _challenge(proc):
    data = b""
    deadline = time.monotonic() + 15
    while len(data) < 8192:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
            break
        chunk = os.read(proc.stdout.fileno(), 1024)
        if not chunk:
            break
        data += chunk
        code = re.search(rb"(?m)^\s*([A-Z0-9]{4}-[A-Z0-9]{4})\s*$", data)
        url = re.search(rb"https://[^\s<>]+", data)
        if code and url:
            raw = url[0].decode("ascii")
            value = code[1].decode("ascii")
            parsed = urlsplit(raw)
            if (parsed.scheme == "https" and parsed.netloc == "auth.meta.com" and parsed.path == "/oauth/device/"
                    and not parsed.fragment and parse_qs(parsed.query, strict_parsing=True) == {"code": [value]}):
                return {"url": raw, "code": value}
    raise ProviderError("Muse Code neposkytol platný prihlasovací odkaz.")


def begin():
    global _home, _state, _login, _timer
    muse.begin()
    with _slot.lock:
        if _account:
            raise ProviderError("Pred zmenou účtu odpoj existujúci účet Muse Code.")
        _clear("idle")
        try:
            _home = muse.temporary_home("muse-account-")
            home = _home.name
            env = muse.environment(home, home)
            if not muse._isolated_config(env, home):
                raise ProviderError("Skontroluj lokálnu konfiguráciu Muse Code.")
            _login = subprocess.Popen([str(muse.meta_native.BINARY), "login"], cwd=home, env=env,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077)
            challenge = _challenge(_login)
            _state = "pending"
            _timer = threading.Timer(600, _expire, args=(_login,))
            _timer.daemon = True
            _timer.start()
            return challenge
        except (OSError, ValueError, ProviderError, subprocess.SubprocessError):
            _clear("failed")
            raise ProviderError("Prihlásenie v aplikácii Muse Code sa nepodarilo spustiť.") from None


def _allowance():
    try:
        home = _home.name
        return muse.available() and evidence(home, muse.environment(home, home))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def status():
    global _state, _account, _last_check
    with _slot.lock:
        if _state == "pending" and _login.poll() is not None:
            if _login.returncode:
                _clear("failed")
            else:
                _account = True
                _timer.cancel()
        if _account and time.monotonic() - _last_check > 10:
            _state = "ready" if _allowance() else "unverified"
            _last_check = time.monotonic()
        return {"ready": _state == "ready", "login_state": _state, "account_verified": _account}


def ready():
    return status()["ready"]


def disconnect():
    with _slot.lock:
        try:
            _slot.cancel()
            if _account and muse.available():
                home = _home.name
                result = subprocess.run([str(muse.meta_native.BINARY), "logout"], cwd=home, env=muse.environment(home, home),
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
                if result.returncode:
                    raise ProviderError("Miestna relácia skončila. Odhlásenie u Meta sa nepodarilo potvrdiť.")
        except (OSError, subprocess.SubprocessError):
            raise ProviderError("Miestna relácia skončila. Over spárované zariadenia u Meta.") from None
        finally:
            _clear("idle")


def plan(prompt):
    global _state
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
        raise ProviderError("Neplatné zadanie pre Muse Code.")
    with _slot.lock:
        if not _account or not _allowance():
            if _account:
                _state = "unverified"
            raise ProviderError("Muse Code nepotvrdil aktívne predplatné.")
        home = _home.name
        epoch = _slot.epoch
    return muse._run(None, "muse-spark-1.3", prompt, epoch, slot=_slot, subscription_home=home)
