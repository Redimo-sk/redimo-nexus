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


def subscription_windows(allowance, *, precise_resets=False, card_details=False):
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
        valid_reset = type(reset) is int and observed_ms < reset <= observed_ms + minutes * 60000
        valid_used = type(used) is int and used >= 0
        if not (valid_used and valid_reset):
            # A partial report can still prove one field. An invalid supplied value
            # (including an expired reset) is not a missing value.
            if not card_details or not ((used is None and valid_reset) or (reset is None and valid_used)):
                continue
        row = {"window_minutes": minutes}
        if valid_used:
            row["used_percent"] = used
        if valid_reset:
            row["resets_at"] = reset // 1000
            if precise_resets or card_details:
                row["resets_at_ms"] = reset
        windows.append(row)
    result = {"observed_at_ms": observed_ms, "windows": windows}
    if card_details:
        tier = allowance.get("tier")
        normalized = tier.lower().removeprefix("muse code ") if isinstance(tier, str) else None
        if normalized in _plans:
            result["plan_name"] = normalized.title()  # only public, recognized plan names
    return result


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


class SubscriptionSession:
    """One device-login lifecycle, allowance check and turn slot for one owner selection."""
    def __init__(self):
        self._slot = muse.TurnSlot()
        self._home = self._login = self._timer = None
        self._state, self._account, self._last_check = "idle", False, 0.0

    def read_subscription_allowance(self, *, precise_resets=False, card_details=False):
        """Minimized measurements from this connection; the card can also request its public plan name."""
        if not self._slot.lock.acquire(blocking=False):
            return None
        try:
            if not self._account or not muse.available():
                return None
            home = self._home.name
            allowance = _allowance_report(home, muse.environment(home, home))
            if allowance is None:
                return None
            return subscription_windows(allowance, precise_resets=precise_resets, card_details=card_details)
        finally:
            self._slot.lock.release()

    def _clear(self, state):
        self._slot.cancel()
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._login:
            muse._kill(self._login)
            self._login.wait(timeout=5)
            self._login.stdout.close()
            self._login = None
        if self._home:
            self._home.cleanup()
            self._home = None
        self._state = state
        self._account = False
        self._last_check = 0.0

    def _expire(self, login):
        with self._slot.lock:
            if self._login is login and self._state == "pending":
                if login.poll() == 0:
                    self.status()
                else:
                    self._clear("expired")

    def begin(self):
        muse.begin()
        with self._slot.lock:
            if self._account or self._state == "pending":
                raise ProviderError("Pred zmenou účtu odpoj existujúci účet Muse Code.")
            self._clear("idle")
            try:
                self._home = muse.temporary_home("muse-account-")
                home = self._home.name
                env = muse.environment(home, home)
                if not muse._isolated_config(env, home):
                    raise ProviderError("Skontroluj lokálnu konfiguráciu Muse Code.")
                self._login = subprocess.Popen([str(muse.meta_native.BINARY), "login"], cwd=home, env=env,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077)
                challenge = _challenge(self._login)
                self._state = "pending"
                self._timer = threading.Timer(600, self._expire, args=(self._login,))
                self._timer.daemon = True
                self._timer.start()
                return challenge
            except (OSError, ValueError, ProviderError, subprocess.SubprocessError):
                self._clear("failed")
                raise ProviderError("Prihlásenie v aplikácii Muse Code sa nepodarilo spustiť.") from None

    def _allowance(self):
        try:
            home = self._home.name
            return muse.available() and evidence(home, muse.environment(home, home))
        except (OSError, ValueError, subprocess.SubprocessError):
            return False

    def status(self):
        with self._slot.lock:
            if self._state == "pending" and self._login.poll() is not None:
                if self._login.returncode:
                    self._clear("failed")
                else:
                    self._account = True
                    self._timer.cancel()
            if self._account and time.monotonic() - self._last_check > 10:
                self._state = "ready" if self._allowance() else "unverified"
                self._last_check = time.monotonic()
            return {"ready": self._state == "ready", "login_state": self._state, "account_verified": self._account}

    def ready(self):
        return self.status()["ready"]

    def disconnect(self):
        with self._slot.lock:
            try:
                self._slot.cancel()
                if self._account and muse.available():
                    home = self._home.name
                    result = subprocess.run([str(muse.meta_native.BINARY), "logout"], cwd=home, env=muse.environment(home, home),
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
                    if result.returncode:
                        raise ProviderError("Miestna relácia skončila. Odhlásenie u Meta sa nepodarilo potvrdiť.")
            except (OSError, subprocess.SubprocessError):
                raise ProviderError("Miestna relácia skončila. Over spárované zariadenia u Meta.") from None
            finally:
                self._clear("idle")

    def plan(self, prompt):
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
            raise ProviderError("Neplatné zadanie pre Muse Code.")
        with self._slot.lock:
            if not self._account or not self._allowance():
                if self._account:
                    self._state = "unverified"
                raise ProviderError("Muse Code nepotvrdil aktívne predplatné.")
            home = self._home.name
            epoch = self._slot.epoch
        return muse._run(None, "muse-spark-1.3", prompt, epoch, slot=self._slot, subscription_home=home)


# The legacy single-owner wizard keeps its own instance, outside the addressed bridge.
_default = SubscriptionSession()
read_subscription_allowance = _default.read_subscription_allowance
begin = _default.begin
status = _default.status
ready = _default.ready
disconnect = _default.disconnect
plan = _default.plan
