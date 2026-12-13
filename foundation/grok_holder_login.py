# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Console side of the Grok card login into the holder's persistent profile (R6a.2).

The console never runs the CLI and never reads the holder's home. It asks the Grok bridge launcher on its
login socket; the launcher picks the holder, account and profile from its own configuration and accepts only
the connection it is configured with. The connection (CID) and generation never change here: no transition,
no new CID, no switch of the selection.

The challenge {url, code} lives only in this process's memory, bound to the owner's console session, the CID,
the generation and a random attempt, for at most 600 s (a shorter validity from the provider wins). Nothing of
it is logged, stored, audited or sent anywhere except in the /provider answer of that same owner session.
The verified state (OVERENE) is read again from the profile through the launcher after a console restart.

R6a-CX: the same class serves the Codex card (chatgpt_device) with its own challenge check; one instance per
provider, the same login socket and the same {op, connection} protocol (the launcher picks the provider by CID).
The Grok path is unchanged.
"""
import json
import re
import secrets
import socket
import threading
import time

import grok_device_challenge as gdc
from owner_setup import SetupConflict

try:
    from codex_adapter import VERIFY_URL as _CODEX_VERIFY_URL
except (ImportError, AttributeError):  # pragma: no cover - the console always ships codex_adapter
    _CODEX_VERIFY_URL = 'https://auth.openai.com/codex/device'

LOGIN_SOCKET = '/run/redimo-nexus-grok-bridge/login.sock'
CONNECT_SECONDS = 5
CHALLENGE_SECONDS = 30
STATE_SECONDS = 50
# The launcher waits for the CLI result up to the challenge validity plus 45 s; the console keeps the
# connection open for that whole window, because closing it cancels the attempt in the launcher.
RESULT_GRACE_SECONDS = 45
# Quota read through the launcher (op 'kvota'). The launcher first confirms the sign-in (up to 45 s without its
# cache), then measures (deadline 20 s); the console waits 70 s, as agreed with Rozhranie 2.
# The wire shape is proposed and awaits confirmation by Rozhranie 2: every key is kept here, in one place.
QUOTA_OP = 'kvota'
QUOTA_PLAN_OP = 'kvota_plan'
# 2001247 socket v1 (Rozhranie 2, d71ae616): one measurement bound to the holder's durable subscription binding.
# Only {"error": "denied"} (an older launcher) falls back to kvota_plan and then kvota; every other error ends the read.
QUOTA_DETAIL_OP = 'kvota_detail'
QUOTA_DETAIL_LIMIT = 4096  # one reply line including the newline
DETAIL_BINDING_KEYS = frozenset(('connection', 'generation', 'owner', 'project', 'thread', 'agent', 'mode', 'holder'))
DETAIL_INTS = ('prepaidBalance', 'onDemandCap', 'onDemandUsed', 'monthlyLimit', 'used')
DETAIL_IDS = ('generation', 'owner', 'project', 'thread', 'agent')
_plan_lock = threading.Lock()
_plan_sample = None  # (cid, observed_at_ms, detail dict, binding dict or None) of the last Grok read
_login_epoch = {}  # cid -> count of logins started or verified; a read older than the last one is never stored


def _forget_detail(cid):
    """R7 kolo 1, nález 5: a login for this connection ends its stored detail, and a read that began before it
    can no longer store it (the registration may belong to the previous sign-in)."""
    global _plan_sample
    with _plan_lock:
        _login_epoch[cid] = _login_epoch.get(cid, 0) + 1
        if _plan_sample is not None and _plan_sample[0] == cid:
            _plan_sample = None
QUOTA_SECONDS = 70
QUOTA_WINDOW, QUOTA_OBSERVED_MS, QUOTA_END_MS = 'window', 'observed_at_ms', 'end_ms'
QUOTA_KEYS = frozenset((QUOTA_WINDOW, QUOTA_OBSERVED_MS, QUOTA_END_MS))
# Codex answer to the same op (confirmed by Rozhranie 2, 21:07Z): {"windows": [...], "observed_at": <int s>}; every
# element has exactly the keys of codex_adapter.read_subscription_windows(). The error answer is {"error": "<code>"}.
CODEX_QUOTA_WINDOWS, CODEX_QUOTA_OBSERVED = 'windows', 'observed_at'
CODEX_QUOTA_KEYS = frozenset((CODEX_QUOTA_WINDOWS, CODEX_QUOTA_OBSERVED))
CODEX_WINDOW_KEY, CODEX_USED, CODEX_MINUTES, CODEX_RESETS = 'window_key', 'used_percent', 'window_minutes', 'resets_at'
CODEX_WINDOW_KEYS = frozenset((CODEX_WINDOW_KEY, CODEX_USED, CODEX_MINUTES, CODEX_RESETS))
# The Codex card's HolderLogin uses the default login socket fixed when the module is loaded (onboarding:
# HolderLogin(provider='codex')); the Codex quota read uses the same path through this constant, read at call time.
CODEX_LOGIN_SOCKET = LOGIN_SOCKET

# Codex challenge from the launcher (R6a-CX). Predbežné, potvrdí Rozhranie 2: the exact verification link
# (no query, no fragment), the user code pattern used by codex_selected, and the longest validity accepted.
CODEX_VERIFY_URL = _CODEX_VERIFY_URL
CODEX_CODE_PATTERN = r'[A-Za-z0-9-]{4,24}'
CODEX_MAX_SECONDS = 900


def grok_challenge(event):
    """{url, code} of a valid Grok challenge event, else None (R6a.2 check, unchanged)."""
    found = gdc.challenge(str(event.get('url', '')).encode('ascii', 'replace'))
    seconds = event.get('seconds')
    if (set(event) != {'url', 'code', 'seconds'} or found is None or found['code'] != event['code']
            or type(seconds) is not int or not 1 <= seconds <= gdc.ATTEMPT_SECONDS):
        return None
    return found


def codex_challenge(event):
    """{url, code} only for exactly {url: CODEX_VERIFY_URL, code, seconds 1..CODEX_MAX_SECONDS}, else None."""
    if set(event) != {'url', 'code', 'seconds'}:
        return None
    url, code, seconds = event['url'], event['code'], event['seconds']
    if (type(url) is not str or url != CODEX_VERIFY_URL or type(code) is not str
            or not re.fullmatch(CODEX_CODE_PATTERN, code) or type(seconds) is not int
            or not 1 <= seconds <= CODEX_MAX_SECONDS):
        return None
    return {'url': CODEX_VERIFY_URL, 'code': code}


CHALLENGES = {'grok': grok_challenge, 'codex': codex_challenge}


def checked_detail(raw):
    """2001247: the allowlisted Grok detail as grok_limits reads it, or None when any key or value is unknown.

    The console filters again what the launcher already filtered. An unknown key drops the whole detail, never the
    window. registration becomes the (subject, email) pair of grok_billing._registration."""
    from grok_billing import PLAN_NAMES, _registration
    if not isinstance(raw, dict):
        return None
    out = {}
    for key, value in raw.items():
        if key == 'plan':
            good = isinstance(value, str) and value in PLAN_NAMES
        elif key in ('start_ms', 'end_ms'):
            good = type(value) is int and 0 < value < 253402300800000
        elif key == 'cycle':
            good = type(value) is str and value in ('weekly', 'monthly')
        elif key in DETAIL_INTS:
            good = type(value) is int and 0 <= value <= 9007199254740991
        elif key in ('unified', 'on_demand_enabled'):
            good = type(value) is bool
        elif key == 'registration':
            pair = (value.get('subject'), value.get('email')) if isinstance(value, dict) else None
            good = (pair is not None and set(value) == {'subject', 'email'}
                    and _registration({'methodId': 'cached_token', 'principalType': 'User',
                                       'principalId': pair[0], 'email': pair[1]}) == pair)
            value = pair
        else:
            good = False
        if not good:
            return None
        out[key] = value
    return out


def checked_binding(raw, cid):
    """2001247: the launcher's binding for exactly this connection in subscription mode, else None."""
    if (not isinstance(raw, dict) or set(raw) != DETAIL_BINDING_KEYS or raw['connection'] != cid
            or raw['mode'] != 'subscription' or type(raw['holder']) is not str
            or not re.fullmatch(r'[0-9a-f]{64}', raw['holder'])
            or not all(type(raw[key]) is int and 0 < raw[key] < 2**64 for key in DETAIL_IDS)):
        return None
    return dict(raw)


class Unavailable(RuntimeError):
    """A fixed code; mapped to the card's existing error texts."""


def _ask(path, op, cid, seconds, limit=1024):
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(CONNECT_SECONDS)
        conn.connect(path)
        conn.settimeout(seconds)
        conn.sendall((json.dumps({'op': op, 'connection': cid}) + '\n').encode('ascii'))
        return conn, _line(conn, limit, first_login=(op == 'login'))
    except BaseException:
        conn.close()
        raise


def _line(conn, limit=1024, *, first_login=False):
    data = b''
    while b'\n' not in data:
        # The launcher may send the verdict before the challenge is read.
        # Do not consume bytes of the next message in the first login read.
        piece = conn.recv(1 if first_login else 1024)
        if not piece:
            raise Unavailable('grok_holder_unavailable')
        data += piece
        if len(data) > limit:
            raise Unavailable('grok_holder_unavailable')
    event = json.loads(data.split(b'\n', 1)[0])
    if not isinstance(event, dict):
        raise Unavailable('grok_holder_unavailable')
    return event


class Attempt:
    def __init__(self, owner, cid, generation, conn, challenge, seconds, *, creator=None):
        self.owner, self.cid, self.generation, self.conn = owner, cid, generation, conn
        self.creator = creator  # local call identity only, never included in the challenge
        self.id = secrets.token_urlsafe(16)
        self.challenge = challenge
        self.deadline = time.monotonic() + seconds
        self.result = None

    def matches(self, owner, cid, generation):
        return (secrets.compare_digest(self.owner, owner) and self.cid == cid and self.generation == generation)

    def close(self):
        self.challenge = None
        conn, self.conn = self.conn, None
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()  # the launcher sees EOF and ends the helper and its CLI


_UNOBSERVED = object()


class HolderLogin:
    """One attempt per profile; the same owner session continues it, another session gets 409."""

    def __init__(self, path=LOGIN_SOCKET, provider='grok'):
        self.path = path
        self.provider = provider
        self.check = CHALLENGES[provider]
        self.prefix = provider + '_'  # fixed internal codes only; nexus.py maps every Unavailable to 502
        self.lock = threading.Lock()
        self.attempt = None
        self.verified = None  # (cid, generation, attempt id) of the last OVERENE seen by this attempt
        self.last = None      # the last finished attempt (its fixed result only)
        self.result_grace = RESULT_GRACE_SECONDS

    def pending_id(self):
        """Observe the attempt before reading the selection, without nesting DB and login locks."""
        with self.lock:
            return self.attempt.id if self.attempt is not None else None

    def _close_replaced(self, attempt, observed):
        # Called under self.lock. A newer attempt may own a different selection now.
        if observed is not _UNOBSERVED and attempt.id != observed:
            raise SetupConflict('agent_connection_changed')
        self.attempt = None
        attempt.close()

    def _expire(self):
        attempt = self.attempt
        if attempt is not None and attempt.result is None and time.monotonic() >= attempt.deadline:
            self.attempt = self.last = None
            attempt.challenge = None
            attempt.result = {'stav': 'NEOVERENE', 'dovod': 'vyprsalo'}
            self.last = attempt
            if time.monotonic() >= attempt.deadline + self.result_grace:
                attempt.close()
            return attempt
        return None

    def retire(self, owner, cid, generation, *, creator):
        """A failed post-login read can retire only the attempt this call started."""
        with self.lock:
            attempt = self.attempt
            if (attempt is not None and creator is not None and attempt.creator is creator
                    and attempt.matches(owner, cid, generation)):
                self.attempt = None
                attempt.close()

    def cancel(self, cid=None):
        """Ends the running attempt; with a CID only an attempt for exactly that connection (R7 F2)."""
        with self.lock:
            attempt = self.attempt
            if attempt is None or (cid is not None and attempt.cid != cid):
                return
            self.attempt = None
        attempt.close()

    def state(self, cid):
        """grok-profil.py stav of the configured profile, through the launcher (cached there for 5 s)."""
        holder = self.prefix + 'holder_'
        try:
            conn, event = _ask(self.path, 'stav', cid, STATE_SECONDS)
            conn.close()
        except (FileNotFoundError, ConnectionRefusedError):
            # R6a-CX: no launcher on the socket is "not ready" for Codex; Grok keeps its R6a.2 answer.
            raise Unavailable(holder + ('not_ready' if self.provider != 'grok' else 'unavailable')) from None
        except (OSError, ValueError):
            raise Unavailable(holder + 'unavailable') from None
        if set(event) == {'error'}:
            raise Unavailable(holder + ('not_ready' if str(event['error']).startswith('nepripravene')
                                        else 'unavailable'))
        if set(event) != {'stav', 'dovod'}:
            raise Unavailable(holder + 'unavailable')
        return event['stav'] == 'OVERENE'

    def quota(self, cid, *, include_plan=False):
        """(window, observed_at_ms, end_ms) measured by the launcher for its configured profile, else None.

        Exactly the allowed keys and types are accepted: window a dict or None (grok_billing.included_window),
        observed_at_ms an int > 0, end_ms an int or None. Never raises and logs nothing.
        For provider 'codex' the answer is (windows, observed_at) instead, see _codex_quota.
        """
        try:
            op = QUOTA_PLAN_OP if include_plan and self.provider == 'grok' else QUOTA_OP
            conn, event = _ask(self.path, op, cid, QUOTA_SECONDS)
            conn.close()
            if op == QUOTA_PLAN_OP and event == {'error': 'denied'}:
                conn, event = _ask(self.path, QUOTA_OP, cid, QUOTA_SECONDS)
                conn.close()
        except Exception:
            return None
        if self.provider == 'codex':
            return _codex_quota(event)
        if set(event) != QUOTA_KEYS and not (include_plan and set(event) == QUOTA_KEYS | {'plan'}):
            return None
        window, ms, end_ms = event[QUOTA_WINDOW], event[QUOTA_OBSERVED_MS], event[QUOTA_END_MS]
        if window is not None and not isinstance(window, dict):
            return None
        if type(ms) is not int or ms <= 0 or (end_ms is not None and type(end_ms) is not int):
            return None
        if include_plan:
            from grok_billing import subscription_plan
            return window, ms, end_ms, subscription_plan({'subscription_tier': event.get('plan')})
        return window, ms, end_ms

    def quota_detail(self, cid):
        """(window, observed_at_ms, end_ms, detail, binding) of one Grok read, else None. Never raises, logs nothing.

        op kvota_detail first: the reply must carry exactly window, observed_at_ms, end_ms, binding and
        profile_generation, optionally detail; binding must name this connection in subscription mode. A refused or
        unknown detail costs only the detail. Only {"error": "denied"} (an older launcher) falls back to quota()
        with the plan (kvota_plan, then kvota); its binding is None. The caller compares binding with the owner's
        own snapshot before it shows any of the detail."""
        if self.provider != 'grok':
            return None
        try:
            conn, event = _ask(self.path, QUOTA_DETAIL_OP, cid, QUOTA_SECONDS, QUOTA_DETAIL_LIMIT)
            conn.close()
        except Exception:
            return None
        if event == {'error': 'denied'}:
            sample = self.quota(cid, include_plan=True)
            if sample is None:
                return None
            window, ms, end_ms, plan = sample
            return window, ms, end_ms, ({'plan': plan} if plan is not None else None), None
        try:
            keys = set(event)
            if not QUOTA_KEYS | {'binding', 'profile_generation'} <= keys <= QUOTA_KEYS | {
                    'binding', 'profile_generation', 'detail'}:
                return None
            window, ms, end_ms = event[QUOTA_WINDOW], event[QUOTA_OBSERVED_MS], event[QUOTA_END_MS]
            profile = event['profile_generation']
            if window is not None and not isinstance(window, dict):
                return None
            if (type(ms) is not int or ms <= 0 or (end_ms is not None and type(end_ms) is not int)
                    or type(profile) is not int or profile < 0):
                return None
            binding = checked_binding(event['binding'], cid)
            if binding is None:
                return None
            detail = checked_detail(event['detail']) if 'detail' in event else None
            return window, ms, end_ms, detail or None, binding
        except Exception:
            return None

    def status(self, owner, cid, generation, *, observed=_UNOBSERVED):
        with self.lock:
            self._expire()
            attempt = self.attempt
            if attempt is not None and attempt.result is None:
                if attempt.cid == cid and attempt.generation == generation:
                    # R6a.3: a reload in the same owner session gets its code back; another session only 'pending'.
                    if attempt.matches(owner, cid, generation) and attempt.challenge is not None:
                        return self._public(attempt)
                    return {'ready': False, 'login_state': 'pending', 'holder_verified': False}
                self._close_replaced(attempt, observed)
            last = self.last
        verified = self.state(cid)
        login_state = 'ready' if verified else 'idle'
        if not verified and last is not None and last.cid == cid and last.result['dovod'] == 'vyprsalo':
            login_state = 'expired'
        return {'ready': verified, 'login_state': login_state, 'holder_verified': verified}

    def begin(self, owner, cid, generation, *, observed=_UNOBSERVED, creator=None):
        if self.provider == 'grok':
            _forget_detail(cid)
        with self.lock:
            self._expire()
            attempt = self.attempt
            if attempt is not None and attempt.result is None:
                if attempt.matches(owner, cid, generation) and attempt.challenge is not None:
                    return self._public(attempt)
                if attempt.cid == cid and attempt.generation == generation:
                    raise SetupConflict('grok_login_pending')  # another owner session
                self._close_replaced(attempt, observed)
            if self.state(cid):
                return {'ready': True, 'login_state': 'ready', 'holder_verified': True}
            try:
                conn, event = _ask(self.path, 'login', cid, CHALLENGE_SECONDS)
            except (OSError, ValueError):
                raise Unavailable(self.prefix + 'device_login_failed') from None
            found = self.check(event)
            if found is None:
                conn.close()
                if set(event) == {'error'} and str(event['error']).startswith('nepripravene'):
                    raise Unavailable(self.prefix + 'holder_not_ready')
                raise Unavailable(self.prefix + 'device_login_failed')
            attempt = Attempt(owner, cid, generation, conn, found, event['seconds'], creator=creator)
            self.attempt = attempt
            threading.Thread(target=self._finish, args=(attempt,), daemon=True).start()
            return self._public(attempt)

    def _finish(self, attempt):
        conn = attempt.conn
        try:
            conn.settimeout(max(1, attempt.deadline + self.result_grace - time.monotonic()))
            event = _line(conn)
            if set(event) == {'stav', 'dovod'} and event['stav'] in ('OVERENE', 'NEOVERENE'):
                result = {'stav': event['stav'], 'dovod': str(event['dovod'])}
            else:
                result = {'stav': 'NEOVERENE', 'dovod': 'vyprsalo' if event == {'error': 'vyprsalo'} else 'zlyhanie'}
        except (OSError, ValueError, AttributeError, Unavailable):
            result = {'stav': 'NEOVERENE', 'dovod': 'zlyhanie'}
        with self.lock:
            if self.attempt is not attempt:
                attempt.close()
                return  # cancelled, replaced or expired: a late result is never recorded
            self.attempt = None
            self.last = attempt
            attempt.result = result
            if result['stav'] == 'OVERENE':
                self.verified = (attempt.cid, attempt.generation, attempt.id)
                if self.provider == 'grok':
                    _forget_detail(attempt.cid)  # a read during the login may carry the previous account
        attempt.close()

    @staticmethod
    def _public(attempt):
        left = max(0, int(attempt.deadline - time.monotonic()))
        return {'ready': False, 'login_state': 'pending', 'holder_verified': False,
                'url': attempt.challenge['url'], 'code': attempt.challenge['code'], 'expires_in': left}


def _codex_window(item):
    """True only for exactly {window_key: str, used_percent: int|float 0..100 (not bool),
    window_minutes: int|None, resets_at: int|None}."""
    if not isinstance(item, dict) or set(item) != CODEX_WINDOW_KEYS:
        return False
    used, minutes, reset = item[CODEX_USED], item[CODEX_MINUTES], item[CODEX_RESETS]
    return (type(item[CODEX_WINDOW_KEY]) is str and type(used) in (int, float) and 0 <= used <= 100
            and (minutes is None or type(minutes) is int) and (reset is None or type(reset) is int))


def _codex_quota(event):
    """(windows, observed_at) of a valid Codex 'kvota' answer, else None (also for {"error": ...})."""
    try:
        if set(event) != CODEX_QUOTA_KEYS:
            return None
        windows, observed = event[CODEX_QUOTA_WINDOWS], event[CODEX_QUOTA_OBSERVED]
        if type(windows) is not list or type(observed) is not int or observed <= 0:
            return None
        if not all(_codex_window(item) for item in windows):
            return None
        return windows, observed
    except Exception:
        return None


def holder_plan(cid, measured_ms):
    """Return only the optional plan from the exact observation committed by readiness."""
    with _plan_lock:
        # A bound sample (kvota_detail) is shown only through holder_detail with the owner's binding check.
        if _plan_sample is not None and _plan_sample[:2] == (cid, measured_ms) and _plan_sample[3] is None:
            return (_plan_sample[2] or {}).get('plan')
    return None


def holder_binding(cid, measured_ms):
    """The launcher's binding of exactly this held observation (a copy), else None."""
    with _plan_lock:
        sample = _plan_sample
    if sample is None or sample[:2] != (cid, measured_ms) or sample[3] is None:
        return None
    return dict(sample[3])


def holder_detail(cid, measured_ms, binding_current):
    """2001247: a copy of the detail of exactly this committed observation, else None.

    A sample read through kvota_detail is returned only when binding_current(binding) confirms the binding against
    the owner's snapshot at this moment. A legacy sample (kvota_plan, no binding) yields at most its plan."""
    with _plan_lock:
        sample = _plan_sample
    if sample is None or sample[:2] != (cid, measured_ms) or not sample[2]:
        return None
    detail, binding = dict(sample[2]), sample[3]
    if binding is None:
        return {'plan': detail['plan']} if 'plan' in detail else None
    try:
        current = binding_current(dict(binding)) is True
    except Exception:
        current = False
    with _plan_lock:
        if _plan_sample is not sample:
            return None
    return detail if current else None


def holder_quota(provider, cid):
    """Quota sample of the holder's profile through the bridge launcher, else None; never raises.

    grok: (window, observed_at_ms, end_ms); codex: (windows, observed_at). Other providers: None.
    """
    global _plan_sample
    try:
        if provider == 'grok':
            with _plan_lock:
                _plan_sample = None
                epoch = _login_epoch.get(cid, 0)
            sample = HolderLogin(LOGIN_SOCKET).quota_detail(cid)
            if sample is not None:
                window, ms, end_ms, detail, binding = sample
                if detail:
                    with _plan_lock:
                        if _login_epoch.get(cid, 0) == epoch:
                            _plan_sample = (cid, ms, detail, binding)
                return window, ms, end_ms
        if provider == 'codex':
            return HolderLogin(CODEX_LOGIN_SOCKET, provider='codex').quota(cid)
    except Exception:
        return None
    return None
