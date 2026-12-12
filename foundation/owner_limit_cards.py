# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Read-only, paired owner view. No credentials, account store or browser-selected IDs."""
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import time
from uuid import UUID

import owner_overview as overview
from maria_owner import InactiveOwner, require_active_owner
from provider_limits_schema import valid_service, _matches, _schema


TITLES = {
    'codex': 'OpenAI Codex', 'claude': 'Anthropic Claude', 'meta': 'Meta Muse',
    'grok': 'xAI Grok', 'gemini': 'Google Gemini', 'antigravity': 'Antigravity',
    'qwen': 'Alibaba Qwen', 'kimi': 'Moonshot Kimi', 'mistral': 'Mistral',
    'deepseek': 'DeepSeek', 'groq': 'Groq', 'cerebras': 'Cerebras', 'grokbot': 'GrokBot',
}
WINDOWS = {'five_hour': '5 h', 'daily': 'Deň', 'weekly': '7 dní', 'monthly': 'Mesiac',
           'credits': 'Čerpanie'}
ADDRESS = ('provider_id', 'connection_id', 'service_id', 'access_mode')


@dataclass(frozen=True)
class Selection:
    uid: int
    thread: int
    provider: str
    connection: str
    generation: int
    seat: int
    agent: str
    mode: str
    method: str


def _utc(stamp):
    return stamp.isoformat(timespec='milliseconds') + 'Z'


def _expires(row):
    return row['measured_at'] + timedelta(seconds=row['fresh_seconds'])


def _selected(row):
    stamp, received = row['measured_at'], row['received_at']
    return (row['provider_key'] in TITLES and row['identity_ok'] == 1 and row['authenticated'] == 1
            and row['access_mode'] in ('api', 'subscription')
            and (row['access_mode'] != 'api' or row['api_allowed'] == 1)
            and type(row['generation']) is int and 0 < row['generation'] <= 2**53 - 1
            and type(row['fresh_seconds']) is int and 1 <= row['fresh_seconds'] <= 120
            and stamp and received and row['bound_at']
            and row['bound_at'] <= stamp <= received <= row['now_utc'] < _expires(row))


def _terminal(key):
    return (key.provider, key.mode, key.method) == ('claude', 'subscription', 'claude_manager_terminal')


def _notice_time(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise ValueError('invalid terminal timestamp')
    return datetime.fromisoformat(value[:-1] + '+00:00').timestamp()


def _bindings(cur, uid):
    thread = require_active_owner(cur)
    rows = []
    overview._scope(cur, thread, rows)
    active = {}
    counts = Counter(r['connection_id'] for r in rows)
    for r in rows:
        if counts[r['connection_id']] != 1 or not _selected(r):
            continue
        key = Selection(uid, thread, r['provider_key'], r['connection_id'], r['generation'],
                        r['seat_id'], r['agent_key'], r['access_mode'], r['access_method'])
        if _terminal(key):
            # Local attestation only. Re-check the same holder on scope polling
            # and before delivery, including replacement under the same CID.
            import claude_connection as seats
            try:
                doc = seats.lease(key.connection, uid, stored=True)
                # The local manager can suspend the same lease without rotating it.
                # status reads only the installed binary and the holder's notice.
                import claude_manager
                status = claude_manager.status(uid, key.connection)
                if status['login_state'] != 'ready' or status.get('local_hold', False) is not False:
                    continue
                ends = status.get('login_expires_at')
                until = doc['expires']
                if ends is not None:
                    until = min(until, _notice_time(ends))
                reported = status.get('reported_at')
                if isinstance(reported, str):
                    until = min(until, _notice_time(reported) + claude_manager.REPORT_FRESH)
                if until <= time.time():
                    continue
                # A shortened login must invalidate an open card at its next poll.
                # Normal report heartbeats are not changes of authorization.
                r['_terminal_binding'] = (seats.usage_binding(doc), ends)
                r['_terminal_until'] = until
            except (seats.Unavailable, OSError, KeyError, TypeError, ValueError, OverflowError):
                continue
        active[key] = r
    # Even rejected or duplicate selections reserve their connection IDs.
    # A K9 list entry without a target must not recreate one as a standalone card.
    return thread, active, set(counts)


def _api_accounts(list_accounts):
    """Only ready, uniquely identified K9 connections. Never fetch a key or run verify."""
    if list_accounts is None:
        return {}
    try:
        status, response = list_accounts()
        if status != 200 or not isinstance(response.get('accounts'), list):
            return {}
        rows = [a for a in response['accounts'] if type(a) is dict]
        connections = Counter(a.get('connection_id') for a in rows)
        accounts = Counter(a.get('account_id') for a in rows)
        result = {}
        for a in rows:
            cid, aid = a.get('connection_id'), a.get('account_id')
            if (a.get('provider') not in TITLES or a.get('state') != 'ready'
                    or connections[cid] != 1 or accounts[aid] != 1
                    or type(a.get('generation')) is not int or a['generation'] <= 0):
                continue
            try:
                if not all(type(v) is str and UUID(v).int and str(UUID(v)) == v for v in (aid,cid)):
                    continue
            except ValueError:
                continue
            result[cid] = {k:a.get(k) for k in ('connection_id','account_id','generation',
                           'provider','access_method','target','state','label')}
        return result
    except Exception:
        return {}


def _api_authorized(key, row, accounts):
    if key.mode != 'api':
        return True
    candidates = [a for a in accounts.values() if key.connection == a['connection_id']
                  or (type(a['target']) is dict and a['target'].get('connection_id') == key.connection)]
    if not candidates:
        return not key.method.endswith('_vault_api')
    if len(candidates) != 1:
        return False
    account, = candidates
    if key.provider != account['provider'] or key.method != account['access_method']:
        return False
    target = account['target']
    if target is None:
        return account['connection_id'] == key.connection
    return (type(target) is dict and target.get('connection_id') == key.connection
            and type(target.get('generation')) is int and target['generation'] == key.generation
            and type(target.get('agent_id')) is int and target['agent_id'] == row.get('agent_id'))


def _api_services(accounts, reserved, services):
    if not accounts:
        return
    from gemini_limits import from_owner_list
    gemini = {s['connection_id']:s for s in from_owner_list(list(accounts.values()))['services']}
    for cid, a in accounts.items():
        provider, method = a['provider'], a['access_method']
        target = a['target']
        # The account generation is never the selection generation. A K9 label is
        # a connection alias only. A matching name is never a membership proof.
        if target is not None or cid in reserved:
            continue
        label = a['label']
        if not isinstance(label,str) or not label.strip() or '@' in label or len(label)>90:
            label = TITLES[provider] + ' · ' + cid[-8:]
        service = gemini.get(cid) or dict(provider_id=provider,connection_id=cid,
              access_mode='api',service_id=method,service_label=TITLES[provider],
              windows=[dict(window_id='service',label='Kvóta',status='unknown',reason='not_reported')])
        service.update(connection_state='connected',connection_label=label)
        if valid_service(service):
            services.append(service)


def _lease(active, accounts, reserved):
    # A heartbeat does not prolong the lifetime of an already-rendered private sample.
    material = sorted((k.provider, k.connection, k.generation, k.method, k.mode, k.seat,
                       k.agent, k.uid, k.thread, str(row['bound_at']), row.get('calendar_id'),
                       row.get('manual_event'), row.get('_terminal_binding')) for k, row in active.items())
    digest = sha256(json.dumps([material, accounts, sorted(reserved.intersection(accounts))], sort_keys=True).encode()).hexdigest()
    seconds = min(((_expires(row) - row['now_utc']).total_seconds()
                   for row in active.values()), default=120)
    for key, row in active.items():
        if _terminal(key):
            seconds = min(seconds, row['_terminal_until'] - time.time())
    return dict(revision=digest, ttl_ms=max(0, int(seconds * 1000)))


def _fallback(key, row, readings):
    """Reuse only unambiguous, bound observations from the selected readiness view."""
    service = dict(provider_id=key.provider, connection_id=key.connection,
                   generation=key.generation, service_id=key.method,
                   service_label=TITLES[key.provider], access_mode=key.mode,
                   connection_state='connected', connection_label=TITLES[key.provider],
                   windows=[])
    # Older Codex readiness reports cannot distinguish the shared CLI root from a holder.
    if key.provider == 'codex' and key.mode == 'subscription':
        readings = []
    counts = Counter(w['window_kind'] for w in readings)
    for w in readings:
        kind = w['window_kind']
        if (kind not in WINDOWS or counts[kind] != 1 or w['bound_evidence'] != 1
                or w['window_absent'] or w['measured_at'] != row['measured_at']
                or w['source'] not in ('device_app', 'provider_portal')):
            continue
        at = w.get('native_at') or w['measured_at']
        until = at + timedelta(seconds=row['fresh_seconds'])
        reset = w['resets_at']
        if not row['bound_at'] <= at <= row['now_utc'] < until or (reset and reset <= row['now_utc']):
            continue
        window = dict(window_id=kind, label=WINDOWS[kind], measured_at=_utc(at),
                      valid_until=_utc(min(until, _expires(row))),
                      scope=dict(kind='connection', connection_id=key.connection,
                                 evidence_ref='ready.' + str(key.generation) + '.' + kind))
        if reset:
            window['resets_at'] = _utc(reset)
        if w['error_code']:
            if not (w.get('native_at') and w['error_code'] == 'native_over_quota'):
                continue
            window.update(status='exhausted')
        elif w['used_pct'] is not None and 0 <= w['used_pct'] <= 100:
            window.update(status='measured', unit='percent', quantity='used', value=float(w['used_pct']))
        elif reset:
            # Remaining amount has no unit in this view. Do not invent one.
            window['status'] = 'reset_only'
        else:
            continue
        service['windows'].append(window)
    if not service['windows']:
        service['windows'].append(dict(window_id='service', label='Kvóta', status='unknown',
                                       reason='not_reported'))
    return service


def _local_read(store, onboarding, key, row):
    """Use existing authorized handles only. No fallback to a global profile or new session."""
    if key.mode != 'subscription' or (key.provider, key.method) not in (
            ('codex', 'chatgpt_device'), ('meta', 'meta_device')):
        return []
    def selected():
        session = onboarding.dispatch.sessions.get(key.provider)
        if (session and session.bound and session.confirmed_action
                and (session.generation, session.mode, session.method) == (key.connection, key.mode, key.method)
                and key.provider not in onboarding.active):
            return session
    with store.provider_lock(key.provider, optional=True) as acquired:
        if not acquired:
            return []
        session = selected()
        if session is None:
            return []
        if key.provider == 'codex':
            from codex_holder_card import services
            from grok_holder_login import holder_quota
            sample = holder_quota('codex', key.connection)
        else:
            from meta_holder_card import services
            from meta_sessions import sessions, DEVICE
            handle = sessions.get(key.connection, DEVICE)
            sample = handle.read_subscription_allowance(precise_resets=True, card_details=True)
            if sessions.get(key.connection, DEVICE) is not handle:
                return []
        if selected() is not session:
            return []
        return services(key.connection, key.generation, sample, time.time_ns() // 1000000,
                        row['fresh_seconds'])


def _instant(value):
    return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc).replace(tzinfo=None)


def _validate(key, service, row):
    if (type(service) is not dict or service.get('provider_id') != key.provider
            or service.get('connection_id') != key.connection or service.get('access_mode') != key.mode
            or service.get('connection_state') != 'connected'
            or service.get('generation', key.generation) != key.generation):
        return None
    s = dict(service, generation=key.generation)
    if key.connection in str(s.get('connection_label', '')):
        s['connection_label'] = TITLES[key.provider] + ' · ' + key.connection[-8:]
    if not valid_service(s):
        return None
    ctx = s.get('context', {})
    if ctx.get('connection_id', key.connection) != key.connection:
        return None
    # Account labels are allowed in exactly one private field.
    public = deepcopy(s)
    public.get('context', {}).pop('registration_account', None)
    if '@' in json.dumps(public):
        return None
    for part in [ctx, *s['windows']]:
        scope = part.get('scope')
        if scope and scope.get('kind') == 'connection' and scope.get('connection_id') != key.connection:
            return None
        if 'valid_until' in part:
            at = _instant(part['measured_at'])
            if at < row['bound_at'] or at > row['now_utc']:
                return None
    if ctx and _instant(ctx['valid_until']) <= row['now_utc']:
        s.pop('context', None)
    return s


def codex_private(resolve):
    """Controller adapter. The resolver owns the UUID profile generation and record grant."""
    def read(key):
        import codex_limits
        link = resolve(key)
        if link is None or (key.provider, key.method, key.mode) != ('codex', 'chatgpt_device', 'subscription'):
            return key, []
        data = codex_limits.collect_private_limits_v3(
            link.profiles, owner=link.owner, connection=key.connection,
            expected_generation=link.profile_generation, resolve_visible=link.resolve_visible,
            resolve_active=link.resolve_active, record_if_current=link.record_if_current)
        if (not data or data.get('generation') != link.profile_generation
                or data.get('connection_id') != key.connection or resolve(key) is not link):
            return key, []
        return key, data['provider_limits']['services']
    return read


def _address(service):
    return tuple(service[k] for k in ADDRESS)


def _groups(services, selected, groups):
    index = {_address(s):s for s in services}
    claims = {}
    admitted = []
    definitions = _schema()['$defs']
    for g in groups:
        if not _matches(definitions['subscription'], g, definitions):
            continue
        members = {_address(m) for m in g['members']}
        if (not members or not members <= index.keys() or members.intersection(claims)
                or ('summary_from' in g and _address(g['summary_from']) not in members)):
            continue
        for member in g['members']:
            s = index[_address(member)]
            row = selected[s['connection_id']]
            if (not row['bound_at'] <= _instant(g['measured_at']) <= row['now_utc'] < _instant(g['valid_until'])
                    or s['provider_id'] != g['issuer_id'] or s['access_mode'] != 'subscription'
                    or member['agent_id'] != row['agent_key']
                    or member['agent_label'] != row['display_name']
                    or s.get('context', {}).get('registration_account') != g['registration_account']
                    or any(u['agent_id'] != row['agent_key'] or u['connection_id'] != s['connection_id']
                           for u in member.get('usage', []))):
                break
        else:
            # A common claim cannot outlive an account's own confirmation.
            deadline = min([_instant(g['valid_until'])] +
                           [_instant(index[a]['context']['valid_until']) for a in members])
            g['valid_until'] = _utc(deadline)
            admitted.append(g)
            for addr in members:
                claims[addr] = (members, deadline)
    for s in services:
        def allowed(w):
            scope = w.get('scope', {})
            if scope.get('kind') != 'shared':
                return True
            claim = claims.get(_address(s))
            if not claim or claim[0] != {_address(m) for m in scope['members']}:
                return False
            w['valid_until'] = _utc(min(_instant(w['valid_until']), claim[1]))
            return _instant(w['measured_at']) < _instant(w['valid_until'])
        s['windows'] = [w for w in s['windows'] if allowed(w)]
    return admitted


def _readiness(cur, thread):
    cur.execute("""SELECT agent_key, connection_id, window_kind, used_pct, measured_at,
                   native_at, source, bound_evidence, resets_at, error_code, window_absent
                   FROM owner_readiness_windows WHERE thread_id=%s""", (thread,))
    by_agent = defaultdict(list)
    for row in cur.fetchall():
        by_agent[row['connection_id'], row['agent_key']].append(row)
    return by_agent


def snapshot(store, uid, onboarding, authorized, *, check_only=False, list_accounts=None):
    """Rebuild from the current first-thread owner selection. Never accept a browser address."""
    if type(uid) is not int or uid <= 0 or not authorized():
        raise InactiveOwner()
    accounts = _api_accounts(list_accounts)
    if not authorized():
        raise InactiveOwner()
    with store.cursor(read_committed=True) as cur:
        thread, initial, reserved = _bindings(cur, uid)
        if check_only:
            return _lease(initial, accounts, reserved)
        native = defaultdict(list)
        for provider, load in (
            ('grok', lambda: overview.grok_limits.studio_services(cur, include_registration=True)),
            ('claude', lambda: overview._claude_services(uid, {(k.provider,k.connection):r for k,r in initial.items()})),
        ):
            if not any(k.provider == provider for k in initial):
                continue
            try:
                for s in load():
                    native[provider, s['connection_id']].append(s)
            except Exception:
                continue
    dispatch = onboarding.dispatch
    delivered = {}
    for key, row in initial.items():
        if not _api_authorized(key, row, accounts):
            continue
        if not authorized():
            raise InactiveOwner()
        candidates = native[key.provider, key.connection]
        reader = None
        try:
            reader = dispatch.owner_card_sources.get((key.provider, key.mode, key.method))
            if reader is not None:
                # An explicit resolver is authoritative even when revoked. Never switch profiles.
                binding, result = reader(key)
                if binding != key or not result:
                    continue
                candidates = result
            elif key.provider == 'meta' and dispatch.owner_meta_link is not None:
                candidates = overview._meta_services({('meta',key.connection):row}, thread,
                                                     dispatch.owner_meta_link)
                if not candidates:
                    continue
            elif key.provider in ('codex', 'meta'):
                candidates = _local_read(store, onboarding, key, row)
            delivered[key] = deepcopy(candidates)
        except Exception:
            if reader is None and (key.provider == 'codex' or (key.provider == 'meta' and dispatch.owner_meta_link is None)):
                delivered[key] = []
    groups = []
    if dispatch.owner_subscription_groups is not None:
        try:
            groups = deepcopy(list(dispatch.owner_subscription_groups(tuple(delivered))))
        except Exception:
            groups = []
    if not authorized():
        raise InactiveOwner()
    final_accounts = _api_accounts(list_accounts) if accounts else {}
    if accounts != final_accounts:
        raise InactiveOwner()
    with store.cursor(read_committed=True) as cur:
        if require_active_owner(cur) != thread or not authorized():
            raise InactiveOwner()
        readings = _readiness(cur, thread)
        current_thread, current, final_reserved = _bindings(cur, uid)
        if current_thread != thread or not authorized():
            raise InactiveOwner()
    services, selected = [], {}
    for key, candidates in delivered.items():
        row = current.get(key)
        if not row or row['bound_at'] != initial[key]['bound_at'] or not _api_authorized(key, row, accounts):
            continue
        if _terminal(key) and row['_terminal_binding'] != initial[key]['_terminal_binding']:
            continue
        valid = []
        for candidate in candidates:
            try:
                service = _validate(key, candidate, row)
                if service:
                    valid.append(service)
            except (TypeError, KeyError, ValueError, OverflowError):
                continue
        if not valid:
            if _terminal(key):
                # No live roster/report or a revoked lease cannot authorize a fallback.
                continue
            service = _fallback(key, row, readings[key.connection, key.agent])
            if valid_service(service):
                valid.append(service)
        counts = Counter(map(_address, valid))
        services.extend(s for s in valid if counts[_address(s)] == 1)
        selected[key.connection] = row
    subscriptions = _groups(services, selected, groups)
    _api_services(accounts, reserved | final_reserved, services)
    limits = dict(version=3, services=services, subscriptions=subscriptions)
    return dict(provider_limits=limits, provider_agents=overview._agent_records(list(selected.values()),services),
                lease=_lease(current, accounts, final_reserved))
