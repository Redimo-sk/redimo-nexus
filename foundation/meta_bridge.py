# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""One addressed Meta link per immutable owner selection. No provider-wide lookup."""
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import time
import threading

import agent_readiness
import bridge_link
import k9_client   # no call: the checks assert that no K9 request leaves this module
import meta_api_native as native
from meta_sessions import DEVICE, DIRECT, VAULT, sessions
from provider_application import UUID, private_directory



def denied():
    raise bridge_link.BridgeError('meta_connection_unavailable')


def _utc_ms(ms):
    sec, rem = divmod(ms, 1000)
    return (datetime.fromtimestamp(sec, timezone.utc).replace(microsecond=rem * 1000)
            .isoformat(timespec='milliseconds').replace('+00:00', 'Z'))


def _status(window_id='service', label='Muse Code', status='unavailable', reason='source_unavailable'):
    return dict(window_id=window_id, label=label, status=status, reason=reason)


_MAX_SAFE_INT = (1 << 53) - 1


def _windows(selected, report, now, card=None, *, version=1):
    if selected.mode == 'api':
        # The CLI/worker does not expose a verified team, membership or rate-limit headers.
        return [_status(label='Meta Model API', status='unknown', reason='not_reported')]
    if not isinstance(report, dict):
        return [_status()]
    at, rows = report.get('observed_at_ms'), report.get('windows')
    if type(at) is not int or at > now or not isinstance(rows, list):
        return [_status()]
    if now - at >= 300000:
        return [_status(status='stale', reason='expired')]
    by_duration = {}
    for item in rows:
        minutes = item.get('window_minutes') if isinstance(item, dict) else None
        if type(minutes) is not int or minutes not in (300, 10080) or minutes in by_duration:
            return [_status()]
        by_duration[minutes] = item
    scope = dict(kind='connection', connection_id=selected.connection_id,
                 evidence_ref=f'muse-usage:{selected.connection_id}:{at}')
    until = at + 300000
    if card is not None:
        card['connection_state'] = 'connected'  # the selected private session returned fresh paid usage
        context = dict(connection_id=selected.connection_id, evidence_ref=scope['evidence_ref'],
                       measured_at=_utc_ms(at), valid_until=_utc_ms(until))
        if 'plan_name' in report:
            context['plan'] = {'name': report['plan_name']}
        card['context'] = context
    if not by_duration:
        return [_status(status='unknown', reason='not_reported')]
    result = []
    for minutes, key, label in ((300, 'five-hour', '5 h'), (10080, 'weekly', '7 d')):
        item = by_duration.get(minutes, {})
        used, reset = item.get('used_percent'), item.get('resets_at_ms')
        valid_used = type(used) is int and used >= 0
        valid_reset = type(reset) is int and at < reset <= at + minutes * 60000
        partial = card is not None and ((used is None and valid_reset) or (reset is None and valid_used))
        if not (valid_used and valid_reset) and not partial:
            result.append(_status(key, label, 'unknown', 'not_reported'))
            continue
        if valid_reset and now >= reset:
            result.append(_status(key, label, 'stale', 'expired'))
            continue
        end = min(until, reset) if valid_reset else until
        window = dict(window_id=key, label=label, scope=scope, measured_at=_utc_ms(at), valid_until=_utc_ms(end))
        if valid_reset:
            window['resets_at'] = _utc_ms(reset)
        if not valid_used:
            window['status'] = 'reset_only'
        elif used > 100 and (version < 3 or used > _MAX_SAFE_INT):
            window['status'] = 'exhausted'
            if card is not None:
                # V2 caps the meter at 100; v3 accepts used percentages up to
                # the safe JSON integer bound. Preserve larger values as text.
                fact = dict(id=key + '-used-percent', label=label + ' · použité')
                if used <= _MAX_SAFE_INT:
                    fact.update(value=used, unit='percent')
                elif used.bit_length() <= 400:
                    fact['value'] = str(used) + ' %'  # beyond exact JavaScript number range
                if 'value' in fact:
                    context.setdefault('facts', []).append(fact)
                    context['valid_until'] = min(context['valid_until'], _utc_ms(end))
        else:
            window.update(status='measured', quantity='used', unit='percent', value=used)
        result.append(window)
    return result


@dataclass(frozen=True)
class Selection:
    # The authenticated dispatcher supplies these values, never a message or its author.
    connection_id: str
    generation: int
    session: str
    thread: int
    agent: str
    seat: int
    mode: str
    method: str
    model: str

    def __post_init__(self):
        if (not all(isinstance(v, str) and UUID.fullmatch(v) for v in (self.connection_id, self.session))
                or not all(type(v) is int and v > 0 for v in (self.generation, self.thread, self.seat))
                or not isinstance(self.agent, str) or not self.agent or len(self.agent) > 160
                or (self.mode, self.method) not in (DEVICE, DIRECT, VAULT)
                or self.model not in native.STANDARD_TEXT_MODELS
                or ((self.mode, self.method) == DEVICE and self.model != 'muse-spark-1.3')):
            raise ValueError('invalid_meta_selection')


class OwnerScope:
    """Use the dispatcher's existing owner views, readiness rules and grants."""
    def __init__(self, store):
        self.store = store

    def permits(self, selected, work):
        from maria_owner import require_active_owner
        with self.store.cursor() as cur:
            require_active_owner(cur)
            cur.execute('SELECT seat_id,access_mode,access_method,api_allowed FROM owner_readiness_scope '
                        'WHERE thread_id=%s AND BINARY agent_key=BINARY %s AND provider_key=%s '
                        'AND connection_id=%s AND identity_ok=1 LIMIT 2',
                        (selected.thread, selected.agent, 'meta', selected.connection_id))
            rows = cur.fetchall()
            if (len(rows) != 1 or (rows[0]['seat_id'], rows[0]['access_mode'], rows[0]['access_method'])
                    != (selected.seat, selected.mode, selected.method)):
                return False
            if selected.mode == 'api' and not rows[0]['api_allowed']:
                return False
            if not work:
                return True
            row = agent_readiness.route_gate(cur, selected.thread, selected.agent, 'meta', selected.mode,
                                             selected.method, selected.connection_id)
            return bool(row and row['connection_id'] == selected.connection_id and row['dispatchable']
                        and row['seat_id'] == selected.seat)


class MetaLink:
    """Private to one already-authorized addressed transport. Never registers or grants a lease."""
    def __init__(self, bridge, selection, owner_state, scope):
        if bridge.connection != selection.connection_id or bridge.session != selection.session:
            raise ValueError('provider_bridge_connection_mismatch')
        self.bridge, self.selection, self.scope = bridge, selection, scope
        self._lock, self._closed = threading.RLock(), False
        self._stopping = threading.Event()
        self._check(False)
        state = Path(owner_state)
        if not state.is_absolute() or state != state.resolve(strict=True):
            raise ValueError('meta_owner_state_invalid')
        info = state.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError('meta_owner_state_invalid')
        base = private_directory(state / 'meta-bridge')
        directory = private_directory(base / selection.connection_id)
        self._revoked = directory / 'disconnected'
        self._fd = os.open(directory / 'holder.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.path.lexists(self._revoked):
                denied()
            self.route = (selection.mode, selection.method)
            self.account, self._owns = (sessions.acquire(selection.connection_id, self.route)
                                        if self.route != VAULT else (None, False))
            self.device = self.account if self.route == DEVICE else None
            self._link = bridge_link.Link(self, bridge_link.CursorStore(str(directory), selection.session), self._turn)
        except BaseException:
            os.close(self._fd)
            raise

    @property
    def connection(self):
        """Keep the message cursor bound to this holder's authorized connection."""
        return self.selection.connection_id

    def _check(self, work):
        s = self.selection
        if self._closed or self._stopping.is_set() or (self.bridge.connection, self.bridge.session) != (s.connection_id, s.session):
            denied()
        try:
            if getattr(self, 'account', None) is not None and sessions.get(s.connection_id, self.route) is not self.account:
                denied()
            permitted = self.scope.permits(s, work)
        except Exception:
            permitted = False
        if permitted is not True:
            denied()

    def begin_device(self):
        with self._lock:
            self._check(False)
            if self.device is None or self.device.status()['login_state'] in ('pending','ready','unverified'):
                denied()
            return self.device.begin()

    def connect_api(self, key, *, api_consent=False):
        """Existing owner-approved direct method only. No credential lookup and no K9 downgrade."""
        with self._lock:
            self._check(False)
            if self.route != DIRECT:
                denied()
            return self.account.finish(key, self.selection.model, api_consent=api_consent)

    def device_status(self):
        with self._lock:
            self._check(False)
            if self.device is None:
                denied()
            return self.device.status()

    def limits(self, *, version=1):
        """One replacement snapshot for this link. Opt in to v3 for native over-quota windows; retain v1/v2 output."""
        if type(version) is not int or version not in (1, 2, 3):
            raise ValueError('unsupported limits contract')
        card = {'connection_state': 'unknown'} if version >= 2 else None
        snapshot = {'version': version, 'services': []}
        with self._lock:
            try:
                self._check(False)
                report = None
                if self.device is not None:
                    try:
                        report = self.device.read_subscription_allowance(precise_resets=True, card_details=version >= 2)
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                        pass
                s = self.selection
                windows = _windows(s, report, time.time_ns() // 1000000, card, version=version)
                if card is not None and self.route == DIRECT and self.account.ready():
                    card['connection_state'] = 'connected'  # local previously confirmed session only
                self._check(False)  # discard a sample if the owner revoked the view during I/O
            except bridge_link.BridgeError:
                return snapshot
            snapshot['services'].append(dict(provider_id='meta', connection_id=s.connection_id,
                    connection_label='Muse ' + s.connection_id, access_mode=s.mode,
                    service_id='muse-code' if self.device is not None else 'meta-model-api-' + s.model,
                    service_label='Muse Code' if self.device is not None else 'Meta Model API / ' + s.model,
                    windows=windows, **(card or {})))
            return snapshot

    # bridge_link.Link calls these in order, even when recovering a cached reply.
    def read(self, after):
        self._check(True)
        if self.route == VAULT:
            # meta_vault_api goes through the K9 chat route (contract 2001341 point 7), never through this link.
            # Refused before the ack and before Link records an intent, so no offer ends as an unknown outcome.
            denied()
        if self.account is not None and not self.account.ready():
            denied()
        return self.bridge.read(after)

    def ack(self, mid):
        self._check(True)
        return self.bridge.ack(mid)

    def reply(self, mid, answer):
        self._check(True)
        return self.bridge.reply(mid, answer)

    def _turn(self, prompt):
        self._check(True)
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
            raise bridge_link.ProviderFailure('provider_invalid_input')
        s = self.selection
        # No retry of an external turn and no alternative billing route, even on failure.
        try:
            if self.device is not None:
                return self.device.plan(prompt)   # checks the paid allowance of only this tmpfs home
            if self.route == DIRECT:
                return self.account.plan(prompt, model=s.model)
            denied()   # the vault route is closed (read refuses it first); no K9 call and no provider call
        except bridge_link.BridgeError:
            raise
        except Exception:
            pass
        raise bridge_link.ProviderFailure('provider_outcome_unknown')

    def run_once(self, limit=1):
        with self._lock:
            self._check(True)
            count = 0
            while count < limit and self._link.step() != 'idle':
                count += 1
            return count

    def disconnect(self):
        """Owner action. Fence this UUID across restarts without touching another lease or vault key."""
        self._stopping.set()
        with self._lock:
            if self._closed:
                return
            fd = os.open(self._revoked, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            try:
                self._close(revoke=True)
            finally:
                self._closed = True

    def _close(self, *, revoke=False):
        self._closed = True
        try:
            if self.account is not None and (revoke or self._owns):
                sessions.remove(self.selection.connection_id, self.route, expected=self.account, keep_wizard=not revoke)
        finally:
            try:
                self.bridge.close()
            finally:
                os.close(self._fd)

    def close(self):
        """Holder shutdown. A new approved holder must authenticate a fresh device session."""
        with self._lock:
            if not self._closed:
                self._close()


def owner_limits_v3(expected, current_link):
    """Read the selected K7 holder only. The caller supplies its authorized, live resolver.

    The resolver returns the existing holder for this exact selection or None and must
    revalidate the owner's grant and current lease on each call. Never open a new link.
    """
    empty = {'version': 3, 'services': []}
    if not isinstance(expected, Selection):
        return empty
    link = current_link(expected)
    if not isinstance(link, MetaLink) or link.selection != expected:
        return empty
    snapshot = link.limits(version=3)
    if current_link(expected) is not link or link.selection != expected:
        return empty
    return snapshot


def owner_limits_resolver(selected, lookup_current):
    """Build the Meta producer callback for one server-selected K7 lease.

    The console provides the exact dispatch Selection and an authoritative lookup
    for the current owner. On each call lookup_current must check the owner grant
    and lease and return the existing MetaLink or None. It must not open a holder.
    """
    if not isinstance(selected, Selection):
        raise ValueError('invalid_meta_selection')

    def current_link(expected):
        if expected != selected:
            return None
        return lookup_current(selected)

    def resolve(eligible):
        rows = [row for row in eligible if row['connection_id'] == selected.connection_id]
        if len(rows) != 1:
            return None
        row = rows[0]
        if (row['generation'], row['agent_key'], row['seat_id'], row['access_mode'],
                row['access_method']) != (selected.generation, selected.agent, selected.seat,
                                          selected.mode, selected.method):
            return None
        if not row['identity_ok'] or (selected.mode == 'api' and not row['api_allowed']):
            return None
        return selected, current_link

    return resolve
