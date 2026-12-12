# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Read local operations, index evidence and provider limits under the paired owner role."""
from collections import Counter
import json

import grok_limits
from maria_owner import InactiveOwner, require_active_owner
from provider_limits_schema import valid_service
from terminal_access import claude_quota_status, claude_roster


def _scope(cur, thread):
    cur.execute("""SELECT DISTINCT g.provider_key, g.connection_id, g.generation, g.seat_id,
                          s.agent_key, s.access_mode, s.access_method, s.identity_ok, s.api_allowed
                   FROM owner_limits_scope g
                   JOIN owner_readiness_scope s ON s.connection_id=g.connection_id
                        AND s.seat_id=g.seat_id AND s.provider_key=g.provider_key
                   WHERE s.thread_id=%s""", (thread,))
    return {(row["provider_key"], row["connection_id"]): row for row in cur.fetchall()}


def _claude_services(uid, scope):
    selected = {cid for provider, cid in scope if provider == "claude"}
    if not selected or type(uid) is not int or uid <= 0:
        return []
    slots = {cid: entry for cid, entry in (claude_roster(uid) or {}).items() if cid in selected}
    # The terminal roster labels are local owner input and may contain account details.
    return [dict(service, connection_label=service["connection_id"])
            for service, _ in claude_quota_status(uid, slots)]


def _meta_services(scope, thread, resolver):
    if resolver is None:
        return []
    import meta_bridge

    eligible = {cid: row for (provider, cid), row in scope.items()
                if provider == "meta" and row["identity_ok"]
                and (row["access_mode"] != "api" or row["api_allowed"])}
    if not eligible:
        return []
    # The optional in-process resolver supplies the already-authorized holder's
    # selection and its live lookup. Session and model belong to that holder.
    resolved = resolver(tuple(row.copy() for row in eligible.values()))
    if resolved is None:
        return []
    expected, current_link = resolved
    if not isinstance(expected, meta_bridge.Selection):
        return []
    row = eligible.get(expected.connection_id)
    if row is None:
        return []
    selection = meta_bridge.Selection(row["connection_id"], row["generation"], expected.session,
                                     thread, row["agent_key"], row["seat_id"], row["access_mode"],
                                     row["access_method"], expected.model)
    if selection != expected:
        return []
    return meta_bridge.owner_limits_v3(selection, current_link)["services"]


def _deepseek_services(cur, thread, scope, authorize):
    if authorize is None:
        return []
    import deepseek_limits

    def current_grant(binding):
        key = ('deepseek', binding.connection_id)
        if require_active_owner(cur) != thread or _scope(cur, thread).get(key) != scope[key]:
            return False
        return authorize(thread, binding) is True

    rows = []
    for (provider, cid), row in scope.items():
        if (provider == 'deepseek' and row['identity_ok'] and row['api_allowed'] and
                row['access_mode'] == 'api' and row['access_method'] == 'deepseek_vault_api'):
            binding = deepseek_limits.Binding(cid, row['generation'], row['access_method'])
            result = deepseek_limits.read_selected_k9_v3(binding, connected=True, authorize=current_grant)
            if result is not None:
                rows.append(result)
    return rows


def _provider_limits(cur, thread, scope, uid, meta_resolver, deepseek_authorize=None):
    producers = (
        ("grok", lambda: grok_limits.studio_services(cur)),
        ("meta", lambda: _meta_services(scope, thread, meta_resolver)),
        ("claude", lambda: _claude_services(uid, scope)),
        ("deepseek", lambda: _deepseek_services(cur, thread, scope, deepseek_authorize)),
    )
    readings = []
    for provider, read in producers:
        try:
            contribution = [(provider, service) for service in read()]
        except Exception:
            # A failed producer has no contribution to this snapshot.
            continue
        readings.extend(contribution)

    if require_active_owner(cur) != thread:
        raise InactiveOwner()
    current = _scope(cur, thread)
    services = []
    for provider, service in readings:
        if not isinstance(service, dict) or service.get("provider_id") != provider:
            continue
        cid = service.get("connection_id")
        key = (provider, cid)
        if not isinstance(cid, str) or key not in scope or current.get(key) != scope[key]:
            continue
        generation = scope[key]["generation"]
        if "generation" in service and (type(service["generation"]) is not int or service["generation"] != generation):
            continue
        if provider == "grok" and service.get("connection_state") == "disconnected":
            continue
        service = dict(service, generation=generation)
        if not valid_service(service) or "@" in json.dumps(service):
            continue
        context = service.get("context")
        if context and (context["connection_id"] != cid or "registration_account" in context):
            continue
        if any("scope" in window and window["scope"].get("connection_id") != cid for window in service["windows"]):
            continue
        services.append(service)

    def address(service):
        return tuple(service[key] for key in ("provider_id", "connection_id", "service_id", "access_mode"))

    counts = Counter(map(address, services))
    return {"version": 3, "services": [service for service in services if counts[address(service)] == 1]}


def snapshot(store, uid, *, meta_resolver=None, deepseek_authorize=None):
    # Both scope reads must see the latest committed selection on this cursor.
    with store.cursor(read_committed=True) as cur:
        thread = require_active_owner(cur)
        scope = _scope(cur, thread)
        cur.execute("""SELECT severity, COUNT(*) AS n FROM owner_console_notifications
                       WHERE status='active' GROUP BY severity""")
        notices = {'info': 0, 'warning': 0, 'critical': 0}
        notices.update((row['severity'], row['n']) for row in cur.fetchall())
        cur.execute("SELECT check_state, checked_at, verified_at, update_available FROM owner_console_release")
        release = cur.fetchone()
        if release:
            for field in ('checked_at', 'verified_at'):
                value = release[field]
                release[field] = value.isoformat()+'Z' if value else None
        # The owner view restricts project membership, file types and input size.
        # Aggregate only redacted states: names, file contents and hashes stay in DB.
        cur.execute("""SELECT CASE
                         WHEN approved_sha IS NULL THEN IF(cleanup_pending,'revoked_cleanup_pending','unapproved')
                         WHEN BINARY current_sha <> BINARY approved_sha THEN 'changed'
                         WHEN BINARY indexed_sha = BINARY approved_sha THEN 'indexed'
                         ELSE 'approved' END AS state, COUNT(*) AS n
                       FROM owner_vector_documents GROUP BY state""")
        documents = {row['state']: row['n'] for row in cur.fetchall()}
        cur.execute("SELECT UTC_TIMESTAMP() AS measured")
        measured = cur.fetchone()['measured'].isoformat()+'Z'
        limits = _provider_limits(cur, thread, scope, uid, meta_resolver, deepseek_authorize)
    return {'measured': measured, 'notifications': notices, 'release': release, 'documents': documents,
            'provider_limits': limits}
