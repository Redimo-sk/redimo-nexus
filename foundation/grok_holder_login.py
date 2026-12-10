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
"""
import json
import secrets
import socket
import threading
import time

import grok_device_challenge as gdc
from owner_setup import SetupConflict

LOGIN_SOCKET = '/run/redimo-nexus-grok-bridge/login.sock'
CONNECT_SECONDS = 5
CHALLENGE_SECONDS = 30
STATE_SECONDS = 50
# The launcher waits for the CLI result up to the challenge validity plus 45 s; the console keeps the
# connection open for that whole window, because closing it cancels the attempt in the launcher.
RESULT_GRACE_SECONDS = 45
# Quota read through the launcher (op 'kvota'). The launcher's measurement deadline is 20 s; the console waits 25 s.
# The wire shape is proposed and awaits confirmation by Rozhranie 2: every key is kept here, in one place.
QUOTA_OP = 'kvota'
QUOTA_SECONDS = 25
QUOTA_WINDOW, QUOTA_OBSERVED_MS, QUOTA_END_MS = 'window', 'observed_at_ms', 'end_ms'
QUOTA_KEYS = frozenset((QUOTA_WINDOW, QUOTA_OBSERVED_MS, QUOTA_END_MS))


class Unavailable(RuntimeError):
    """A fixed code; mapped to the card's existing error texts."""


def _ask(path, op, cid, seconds):
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(CONNECT_SECONDS)
        conn.connect(path)
        conn.settimeout(seconds)
        conn.sendall((json.dumps({'op': op, 'connection': cid}) + '\n').encode('ascii'))
        return conn, _line(conn)
    except BaseException:
        conn.close()
        raise


def _line(conn):
    data = b''
    while b'\n' not in data:
        piece = conn.recv(1024)
        if not piece:
            raise Unavailable('grok_holder_unavailable')
        data += piece
        if len(data) > 1024:
            raise Unavailable('grok_holder_unavailable')
    event = json.loads(data.split(b'\n', 1)[0])
    if not isinstance(event, dict):
        raise Unavailable('grok_holder_unavailable')
    return event


class Attempt:
    def __init__(self, owner, cid, generation, conn, challenge, seconds):
        self.owner, self.cid, self.generation, self.conn = owner, cid, generation, conn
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


class HolderLogin:
    """One attempt per profile; the same owner session continues it, another session gets 409."""

    def __init__(self, path=LOGIN_SOCKET):
        self.path = path
        self.lock = threading.Lock()
        self.attempt = None
        self.verified = None  # (cid, generation, attempt id) of the last OVERENE seen by this attempt
        self.last = None      # the last finished attempt (its fixed result only)
        self.result_grace = RESULT_GRACE_SECONDS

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

    def cancel(self):
        with self.lock:
            attempt, self.attempt = self.attempt, None
        if attempt is not None:
            attempt.close()

    def state(self, cid):
        """grok-profil.py stav of the configured profile, through the launcher (cached there for 5 s)."""
        try:
            conn, event = _ask(self.path, 'stav', cid, STATE_SECONDS)
            conn.close()
        except (OSError, ValueError):
            raise Unavailable('grok_holder_unavailable') from None
        if set(event) == {'error'}:
            raise Unavailable('grok_holder_' + ('not_ready' if str(event['error']).startswith('nepripravene')
                                                else 'unavailable'))
        if set(event) != {'stav', 'dovod'}:
            raise Unavailable('grok_holder_unavailable')
        return event['stav'] == 'OVERENE'

    def quota(self, cid):
        """(window, observed_at_ms, end_ms) measured by the launcher for its configured profile, else None.

        Exactly the allowed keys and types are accepted: window a dict or None (grok_billing.included_window),
        observed_at_ms an int > 0, end_ms an int or None. Never raises and logs nothing.
        """
        try:
            conn, event = _ask(self.path, QUOTA_OP, cid, QUOTA_SECONDS)
            conn.close()
        except Exception:
            return None
        if set(event) != QUOTA_KEYS:
            return None
        window, ms, end_ms = event[QUOTA_WINDOW], event[QUOTA_OBSERVED_MS], event[QUOTA_END_MS]
        if window is not None and not isinstance(window, dict):
            return None
        if type(ms) is not int or ms <= 0 or (end_ms is not None and type(end_ms) is not int):
            return None
        return window, ms, end_ms

    def status(self, owner, cid, generation):
        with self.lock:
            self._expire()
            attempt = self.attempt
            if attempt is not None and attempt.result is None:
                if attempt.cid == cid and attempt.generation == generation:
                    # R6a.3: a reload in the same owner session gets its code back; another session only 'pending'.
                    if attempt.matches(owner, cid, generation) and attempt.challenge is not None:
                        return self._public(attempt)
                    return {'ready': False, 'login_state': 'pending', 'holder_verified': False}
                self.attempt = None
                attempt.close()  # the generation changed: the attempt ends
            last = self.last
        verified = self.state(cid)
        login_state = 'ready' if verified else 'idle'
        if not verified and last is not None and last.cid == cid and last.result['dovod'] == 'vyprsalo':
            login_state = 'expired'
        return {'ready': verified, 'login_state': login_state, 'holder_verified': verified}

    def begin(self, owner, cid, generation):
        with self.lock:
            self._expire()
            attempt = self.attempt
            if attempt is not None and attempt.result is None:
                if attempt.matches(owner, cid, generation) and attempt.challenge is not None:
                    return self._public(attempt)
                if attempt.cid == cid and attempt.generation == generation:
                    raise SetupConflict('grok_login_pending')  # another owner session
                self.attempt = None
                attempt.close()
            if self.state(cid):
                return {'ready': True, 'login_state': 'ready', 'holder_verified': True}
            try:
                conn, event = _ask(self.path, 'login', cid, CHALLENGE_SECONDS)
            except (OSError, ValueError):
                raise Unavailable('grok_device_login_failed') from None
            found = gdc.challenge(str(event.get('url', '')).encode('ascii', 'replace'))
            seconds = event.get('seconds')
            if (set(event) != {'url', 'code', 'seconds'} or found is None or found['code'] != event['code']
                    or type(seconds) is not int or not 1 <= seconds <= gdc.ATTEMPT_SECONDS):
                conn.close()
                if set(event) == {'error'} and str(event['error']).startswith('nepripravene'):
                    raise Unavailable('grok_holder_not_ready')
                raise Unavailable('grok_device_login_failed')
            attempt = Attempt(owner, cid, generation, conn, found, seconds)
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
        except (OSError, ValueError, AttributeError):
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
        attempt.close()

    @staticmethod
    def _public(attempt):
        left = max(0, int(attempt.deadline - time.monotonic()))
        return {'ready': False, 'login_state': 'pending', 'holder_verified': False,
                'url': attempt.challenge['url'], 'code': attempt.challenge['code'], 'expires_in': left}


def holder_quota(provider, cid):
    """Quota sample of the holder's profile through the bridge launcher; only Grok for now (Codex comes separately)."""
    if provider != 'grok':
        return None
    try:
        return HolderLogin(LOGIN_SOCKET).quota(cid)  # the module path, read at call time
    except Exception:
        return None
