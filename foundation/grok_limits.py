# SPDX-License-Identifier: AGPL-3.0-only
"""Read the xAI portion of Nexus provider-limits v1 on the active owner's DictCursor.

The caller supplies its authorized thread context and the exact selected connection UUID.
Merge a returned service into the current view. None removes a missing selection. On
database/contract errors discard the previous snapshot. No provider, key or cache I/O.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re
from uuid import UUID, uuid5


# Both views are already restricted to the owner. One statement observes one binding.
_QUERY = """
SELECT (SELECT instance_uuid FROM instance_identity WHERE singleton=1) AS instance_uuid,
       s.connection_id, s.access_mode, s.access_method, s.identity_ok, s.authenticated,
       s.evidence, s.bound_at, s.fresh_seconds, s.measured_at, UTC_TIMESTAMP(3) AS now_utc,
       w.bound_evidence, w.source, w.window_absent, w.error_code, w.used_pct,
       w.remaining_amount, w.measured_at AS window_at, w.resets_at
FROM owner_readiness_scope s
LEFT JOIN owner_readiness_windows w
  ON w.thread_id=s.thread_id AND BINARY w.agent_key=BINARY s.agent_key
 AND BINARY w.connection_id=BINARY s.connection_id AND w.window_kind='credits'
WHERE s.provider_key='grok'
"""
_METHODS = {('subscription', 'grok_device'): ('build', 'Grok Build'),
            ('api', 'xai_vault_api'): ('api', 'xAI API')}
_DIRECT_API = ('api', 'xai_api')
_METHODS_V2 = {**_METHODS, _DIRECT_API: ('api', 'xAI API cez Grok Build')}


def _utc(value):
    # The readiness views use UTC DATETIME(3), returned without tzinfo by PyMySQL.
    return value.isoformat(timespec='milliseconds') + 'Z'


def _window(row, cid):
    def missing(status, reason):
        return dict(window_id='service', label='Kvóta služby', status=status, reason=reason)

    if row['identity_ok'] != 1:
        return missing('unknown', 'ambiguous_profile')
    if row['authenticated'] != 1:
        return missing('unavailable', 'not_connected')
    if row['access_mode'] == 'api':
        return missing('unknown', 'not_reported')
    if row['window_at'] is None:
        return missing('unavailable', 'source_unavailable')
    if row['bound_evidence'] != 1:
        return missing('unknown', 'ambiguous_profile')
    if (row['evidence'] != 'official_app' or row['source'] != 'device_app'
            or row['window_absent'] != 0 or row['error_code'] is not None
            or row['remaining_amount'] is not None):
        return missing('unavailable', 'source_unavailable')
    stamp, bound, reset, now = (row[k] for k in ('window_at', 'bound_at', 'resets_at', 'now_utc'))
    ttl, used = row['fresh_seconds'], row['used_pct']
    if (not all(isinstance(t, datetime) and t.tzinfo is None for t in (stamp, bound, reset, now))
            or type(ttl) is not int or not 1 <= ttl <= 120
            or type(used) not in (int, float, Decimal)
            or not Decimal(str(used)).is_finite() or not 0 <= used <= 100
            or stamp < bound or stamp > now or not timedelta(0) < reset-stamp <= timedelta(days=32)):
        return missing('unavailable', 'source_unavailable')
    until = stamp + timedelta(seconds=ttl)
    if row['measured_at'] != stamp or now >= min(until, reset):
        return missing('stale', 'expired')
    return dict(window_id='included_usage', label='Zahrnuté čerpanie', status='measured',
                scope=dict(kind='connection', connection_id=cid,
                           evidence_ref='grok.' + cid + '.' + stamp.strftime('%Y%m%dT%H%M%S%f')),
                measured_at=_utc(stamp), valid_until=_utc(until), resets_at=_utc(reset),
                quantity='used', unit='percent', value=float(used))


def _milliseconds(utc):
    epoch = datetime(1970, 1, 1)
    return (utc - epoch) // timedelta(milliseconds=1)


# 2001247: the owner's own snapshot of the holder binding. The project is not visible to the console role; it is
# fixed by the canonical thread (owner_canonical_project_thread_binding is immutable), so the thread pins it.
_BINDING_SNAPSHOT = """
SELECT (SELECT COUNT(DISTINCT g.generation) FROM owner_limits_scope g
         WHERE g.provider_key='grok' AND BINARY g.connection_id=BINARY %(cid)s) AS generations,
       (SELECT MIN(g.generation) FROM owner_limits_scope g
         WHERE g.provider_key='grok' AND BINARY g.connection_id=BINARY %(cid)s) AS generation,
       (SELECT COUNT(*) FROM risk_console_binding) AS owners,
       (SELECT MIN(b.owner_id) FROM risk_console_binding b) AS owner,
       (SELECT COUNT(*) FROM owner_console_coordination_threads c WHERE c.thread_id=%(thread)s) AS canonical,
       (SELECT COUNT(DISTINCT s.agent_id) FROM owner_readiness_scope s
          JOIN owner_console_threads t ON t.id=s.thread_id AND t.thread_key='first'
         WHERE s.provider_key='grok' AND BINARY s.connection_id=BINARY %(cid)s AND s.access_mode='subscription'
           AND s.access_method='grok_device' AND s.identity_ok=1) AS agents,
       (SELECT MIN(s.agent_id) FROM owner_readiness_scope s
          JOIN owner_console_threads t ON t.id=s.thread_id AND t.thread_key='first'
         WHERE s.provider_key='grok' AND BINARY s.connection_id=BINARY %(cid)s AND s.access_mode='subscription'
           AND s.access_method='grok_device' AND s.identity_ok=1) AS agent,
       (SELECT COUNT(*) FROM owner_grok_live_binding l
         WHERE BINARY l.connection_id=BINARY %(cid)s AND l.generation=%(generation)s AND l.owner_id=%(owner)s
           AND l.project_id=%(project)s AND l.thread_id=%(thread)s AND l.agent_id=%(agent)s
           AND l.access_mode='subscription' AND BINARY l.holder_ref=BINARY %(holder)s) AS live
"""
_BINDING_KEYS = ('generation', 'owner', 'project', 'thread', 'agent')


def _binding_current(cursor, cid):
    """A check of the launcher's binding against one owner snapshot statement; False without a cursor."""
    def current(binding):
        if (cursor is None or binding.get('connection') != cid or binding.get('mode') != 'subscription'
                or any(type(binding.get(k)) is not int for k in _BINDING_KEYS)
                or type(binding.get('holder')) is not str or not re.fullmatch(r'[0-9a-f]{64}', binding['holder'])):
            return False
        # R7 kolo 1, nález 1: the live holder binding itself (owner_grok_live_binding) for exactly this connection,
        # generation, owner, project, thread, agent and mode, in the same statement as the selection.
        cursor.execute(_BINDING_SNAPSHOT, dict({k: binding[k] for k in _BINDING_KEYS}, cid=cid, holder=binding['holder']))
        snap = cursor.fetchone()
        return (snap is not None and snap['generations'] == 1 and snap['generation'] == binding['generation']
                and snap['owners'] == 1 and snap['owner'] == binding['owner'] and snap['canonical'] == 1
                and snap['agents'] == 1 and snap['agent'] == binding['agent'] and snap['live'] == 1)
    return current


def registration_current(cursor, cid, measured_at, label=None):
    """R7 kolo 1, nález 1: the final confirmation of a private registration detail in the owner's last snapshot.

    True only when the held sample of exactly this observation still carries a binding that the live snapshot
    confirms now and the sample was not replaced or forgotten (a new login) during that check (R7 kolo 2, nález 1:
    the same identity check as holder_detail), and when given, label is the email of that same sample; never
    raises."""
    try:
        stamp = datetime.fromisoformat(measured_at.replace('Z', '+00:00')).astimezone(timezone.utc).replace(tzinfo=None)
        from grok_holder_login import holder_detail
        detail = holder_detail(cid, _milliseconds(stamp), _binding_current(cursor, cid))
        if not isinstance(detail, dict) or 'registration' not in detail:
            return False
        return label is None or detail['registration'][1] == label
    except Exception:
        return False


def _v2(service, row, duplicate, include_registration, cursor=None):
    """Enrich only the matching committed observation. This path does no provider I/O."""
    stamp, now, since, ttl = (row[k] for k in ('measured_at', 'now_utc', 'bound_at', 'fresh_seconds'))
    current = (not duplicate and row['identity_ok'] == 1
               and all(isinstance(t, datetime) and t.tzinfo is None for t in (stamp, now, since))
               and type(ttl) is int and 1 <= ttl <= 120 and since <= stamp <= now
               and now - stamp < timedelta(seconds=ttl))
    auth = row['authenticated']
    service['connection_state'] = ('connected' if current and auth == 1 else
                                   'disconnected' if current and auth == 0 else 'unknown')
    if service['connection_state'] != 'connected' or service['access_mode'] != 'subscription' or row['evidence'] != 'official_app':
        return service
    from grok_account import cached_limit_details
    cid = service['connection_id']
    measured_ms = _milliseconds(stamp)
    d = cached_limit_details(cid, measured_ms)
    if d is None:
        from grok_holder_login import holder_detail
        d = holder_detail(cid, measured_ms, _binding_current(cursor, cid))
    if not d:
        return service
    ref = 'grok.' + cid + '.' + stamp.strftime('%Y%m%dT%H%M%S%f')
    until = stamp + timedelta(seconds=ttl)
    scope = dict(kind='connection', connection_id=cid, evidence_ref=ref)
    period = 'end_ms' in d and _milliseconds(now) < d['end_ms']
    epoch = datetime(1970, 1, 1)
    facts = []
    def fact(key, label, value, **extra):
        facts.append(dict(id=key, label=label, value=value, **extra))
    if 'prepaidBalance' in d:
        if service['windows'][0]['window_id'] == 'service':
            service['windows'][0].update(window_id='included_usage', label='Zahrnuté čerpanie')
        service['windows'].append(dict(window_id='prepaid_balance', label='Predplatený kredit (centy USD)',
             status='measured', scope=scope, measured_at=_utc(stamp), valid_until=_utc(until),
             quantity='remaining', unit='USD_cent', value=d['prepaidBalance']))
    if period:
        for key, label in (('start_ms', 'Začiatok obdobia'), ('end_ms', 'Koniec obdobia')):
            if key in d:
                fact('period_' + key[:-3], label, _utc(epoch + timedelta(milliseconds=d[key])), secondary=key=='start_ms')
        if 'cycle' in d:
            fact('cycle', 'Interval čerpania', {'weekly':'Týždenný','monthly':'Mesačný'}[d['cycle']])
        for key, label in (('used','Čerpanie zahrnutého rozpočtu'), ('monthlyLimit','Zahrnutý rozpočet'),
                           ('onDemandUsed','Čerpanie nad rámec plánu'), ('onDemandCap','Limit čerpania nad rámec plánu')):
            if key in d and (not key.startswith('onDemand') or d.get('on_demand_enabled') is not False):
                fact(key, label, d[key], unit='USD_cent', secondary=True)
    for k, label in (('unified','Zjednotené účtovanie'),('on_demand_enabled','Čerpanie nad rámec plánu povolené')):
        if k in d:
            fact(k, label, d[k], secondary=True)
    account = None
    if include_registration and 'registration' in d and row.get('instance_uuid'):
        subject, email = d['registration']
        # The installation UUID namespaces a provider-issued personal subject.
        # Neither the displayed email nor a connection generation defines the ID.
        instance = UUID(str(row['instance_uuid']))
        account = {'id': str(uuid5(instance, 'grok-build:user:' + subject)), 'label': email}
    if facts or 'plan' in d or account is not None:
        end = min(until, epoch + timedelta(milliseconds=d['end_ms'])) if period else until
        ctx = dict(connection_id=cid, evidence_ref=ref, source_label='Grok Build ACP',
                   measured_at=_utc(stamp), valid_until=_utc(end))
        if facts:
            ctx['facts'] = facts
        if 'plan' in d:
            ctx['plan'] = {'name': d['plan']}
        if account is not None:
            ctx['registration_account'] = account
        service['context'] = ctx
    return service


def read_service(cursor, thread_id, connection_id, *, version=1):
    """Return one documented service or None. Never look up a replacement connection."""
    if type(version) is not int or version not in (1, 2):
        raise ValueError('unsupported limits contract')
    if type(thread_id) is not int or thread_id <= 0 or not isinstance(connection_id, str):
        raise ValueError('invalid local selection')
    try:
        valid_id = str(UUID(connection_id)) == connection_id
    except ValueError:
        valid_id = False
    if not valid_id:
        raise ValueError('invalid connection UUID')
    cursor.execute(_QUERY + " AND s.thread_id=%s AND BINARY s.connection_id=BINARY %s", (thread_id, connection_id))
    return _service(cursor.fetchall(), connection_id, version, cursor=cursor)


def _service(rows, connection_id, version, *, include_registration=False, cursor=None):
    if not rows:
        return None
    methods = {(r['access_mode'], r['access_method']) for r in rows}
    allowed = _METHODS_V2 if version == 2 else _METHODS
    if len(methods) != 1 or any(r['connection_id'] != connection_id for r in rows):
        return None
    mode, method = methods.pop()
    if (mode, method) not in allowed:
        return None
    # The direct key's original connect probe can incur charges. Only read its
    # existing official API observation. Never invoke the probe from the card.
    if (mode, method) == _DIRECT_API and any(r['evidence'] != 'official_api' for r in rows):
        return None
    service, label = allowed[mode, method]
    window = (_window(rows[0], connection_id) if len(rows) == 1 else
              dict(window_id='service', label='Kvóta služby', status='unknown', reason='ambiguous_profile'))
    output = dict(provider_id='grok', connection_id=connection_id, connection_label=connection_id,
                  service_id=service, service_label=label, access_mode=mode, windows=[window])
    return _v2(output, rows[0], len(rows) != 1, include_registration, cursor) if version == 2 else output

def studio_services(cursor, *, include_registration=False):
    """Return only this provider's selected services, from the authorized owner cursor.

    The overview has no client-supplied thread or connection. The owner views and
    readiness_selected determine membership in the same statement as the windows.
    Owner projections supporting the private registration label may opt in.
    Caller builds a new provider_limits.services list for every response; no fallback,
    provider request, secret resolution, or previous response is used here.
    """
    cursor.execute(_QUERY + """
 AND s.thread_id=(SELECT id FROM owner_console_threads WHERE thread_key='first')
 AND s.connection_id IS NOT NULL AND s.identity_ok=1
 ORDER BY BINARY s.connection_id, BINARY s.agent_key""")
    groups = {}
    for row in cursor.fetchall():
        cid = row['connection_id']
        try:
            if not isinstance(cid, str) or str(UUID(cid)) != cid:
                continue
        except ValueError:
            continue
        groups.setdefault(cid, []).append(row)
    result = []
    for cid, rows in groups.items():
        service = _service(rows, cid, 2, include_registration=include_registration, cursor=cursor)
        if service is not None:
            result.append(service)
    return result
