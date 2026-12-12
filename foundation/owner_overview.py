# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Read local operations, index evidence and provider limits under the paired owner role."""
from collections import Counter
from datetime import timedelta
import re
import json

import grok_limits
from maria_owner import InactiveOwner, require_active_owner
from provider_limits_schema import valid_service
from terminal_access import claude_quota_status, claude_roster


def _scope(cur, thread, agent_rows=None):
    cur.execute("""SELECT DISTINCT g.provider_key, g.connection_id, g.generation, g.seat_id,
                          s.agent_key, s.access_mode, s.access_method, s.identity_ok, s.api_allowed,
                          s.agent_id, s.display_name, s.bound_at, s.measured_at, s.received_at, s.authenticated,
                          s.fresh_seconds, UTC_TIMESTAMP(3) AS now_utc,
                          c.id AS calendar_id, c.plan_name, c.manual_event, c.status_checked_at,
                          c.price_amount, c.currency, c.renews_at, c.cadence, c.evidence_level
                   FROM owner_limits_scope g
                   JOIN owner_readiness_scope s ON s.connection_id=g.connection_id
                        AND s.seat_id=g.seat_id AND s.provider_key=g.provider_key
                   LEFT JOIN owner_calendar_agents m ON m.agent_key=s.agent_key
                        AND s.access_mode='subscription' AND s.identity_ok=1 AND s.authenticated=1
                   LEFT JOIN owner_calendar_subscriptions c ON c.id=m.subscription_id
                        AND c.provider_key=s.provider_key
                   WHERE s.thread_id=%s""", (thread,))
    scope = {}
    for row in cur.fetchall():
        if agent_rows is not None:
            agent_rows.append(row)
        scope[row["provider_key"], row["connection_id"]] = {
            k: row[k] for k in ("provider_key", "connection_id", "generation", "seat_id", "agent_key",
                                "access_mode", "access_method", "identity_ok", "api_allowed")}
    return scope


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


def _calendar(row, service):
    """The owner calendar records renewals, never promises a debit."""
    if row["access_mode"] != "subscription" or not row.get("calendar_id"):
        return None
    now, renewal = row["now_utc"], row["renews_at"]
    if not renewal or renewal < now.date():
        return None
    if row["manual_event"] is None:
        checked = row["status_checked_at"]
        if (row["evidence_level"] not in ("provider_live", "document")
                or not checked or not row["bound_at"] <= checked <= now):
            return None
    plan = service.get("context", {}).get("plan", {})
    if plan.get("name") and plan["name"] != row["plan_name"]:
        return None
    if plan.get("renews_at") and plan["renews_at"][:10] != renewal.isoformat():
        return None
    item = {"renews_at": renewal.isoformat()}
    if row["price_amount"] is not None and row["price_amount"] >= 0 and row["currency"]:
        item.update(amount=float(row["price_amount"]), currency=row["currency"],
                    period={"monthly": "P1M", "annual": "P1Y"}.get(row["cadence"]))
    return item


def _agent_records(rows, services):
    records = []
    matches = Counter((r["provider_key"], r["connection_id"], r["agent_key"]) for r in rows)
    for row in rows:
        if not row.get("identity_ok") or not row.get("authenticated"):
            continue
        if row["access_mode"] == "api" and not row["api_allowed"]:
            continue
        measured, received = row["measured_at"], row["received_at"]
        if not measured or not received or not row["bound_at"] or not row["fresh_seconds"]:
            continue
        until = min(measured, received) + timedelta(seconds=row["fresh_seconds"])
        if not row["bound_at"] <= measured <= received <= row["now_utc"] < until:
            continue
        agent, label = row["agent_key"], row["display_name"]
        if not isinstance(agent, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", agent):
            continue
        if not isinstance(label, str) or not label.strip() or "@" in label or len(label) > 128:
            continue
        for service in services:
            if (service["provider_id"] != row["provider_key"]
                    or service["connection_id"] != row["connection_id"]
                    or service["access_mode"] != row["access_mode"]
                    or service["generation"] != row["generation"]
                    or service["connection_state"] != "connected"):
                continue
            records.append(dict(provider_id=service["provider_id"], service_id=service["service_id"],
                                connection_id=row["connection_id"], generation=row["generation"],
                                access_mode=row["access_mode"], agent_id=agent, agent_label=label,
                                measured_at=measured.isoformat(timespec="milliseconds")+"Z",
                                valid_until=until.isoformat(timespec="milliseconds")+"Z"))
            if matches[row["provider_key"], row["connection_id"], agent] == 1:
                calendar = _calendar(row, service)
                if calendar:
                    records[-1]["calendar"] = calendar
    return records


def _qwen_services(scope):
    selected = {cid for (provider, cid), row in scope.items()
                if provider == "qwen" and row["access_mode"] == "api"
                and row["access_method"] == "qwen_vault_api"
                and row["identity_ok"] and row["api_allowed"]}
    if not selected:
        return []
    import k9_console
    import qwen_limits

    snapshot = qwen_limits.collect_vault_v3(
        lambda request: k9_console.handle(request, timeout=1))
    return [service for service in snapshot["services"] if service["connection_id"] in selected]


def private_vault_snapshot(store, uid, onboarding, authorized, *, check_only=False,
                           list_accounts=None, authorize_deepseek=None, grant_revision=None):
    """Use only the existing private, paired-owner route. All hooks are server-side.

    For wallet data the controller must supply both hooks. authorize_deepseek(key,
    binding) checks the selected owner, grant and wallet attribution each time.
    grant_revision() returns a non-secret local revision of the owner's grants,
    changing on revocation, reissue and reassignment. It must not contact a provider.
    Neither an API grant nor a successful probe is a wallet grant.
    """
    from hashlib import sha256
    from copy import copy
    import owner_limit_cards as cards

    qwen = ("qwen", "api", "qwen_vault_api")
    deepseek = ("deepseek", "api", "deepseek_vault_api")
    enabled = callable(authorize_deepseek) and callable(grant_revision)

    delivered = []

    def revision():
        if type(uid) is not int or uid <= 0 or not authorized():
            raise InactiveOwner()
        if not enabled:
            return None
        try:
            value = grant_revision()
        except Exception:
            raise InactiveOwner() from None
        if type(value) is not str or not value.strip() or len(value) > 128:
            raise InactiveOwner()
        return value

    def permitted(key, binding):
        try:
            return authorize_deepseek(key, binding) is True
        except Exception:
            return False

    initial = revision()

    def read_qwen(key):
        # The private handler has already matched one ready K9 account.
        if (key.provider, key.mode, key.method) != qwen or key.uid != uid or not authorized():
            return key, []
        import qwen_limits
        row = qwen_limits.service(key.connection, key.method, state="ready")
        return key, [dict(row, connection_state="connected", generation=key.generation)]

    def read_deepseek(key):
        if (not enabled or (key.provider, key.mode, key.method) != deepseek or key.uid != uid):
            return key, []
        import deepseek_limits
        binding = deepseek_limits.Binding(key.connection, key.generation, key.method)

        def current(candidate):
            return (candidate == binding and revision() == initial
                    and permitted(key, binding) and revision() == initial)

        service = deepseek_limits.read_selected_k9_v3(binding, connected=True, authorize=current)
        if service is None:
            return key, []
        delivered.append((key, binding))
        return key, [service]

    # Overlay readers only for this request. Never replace a live reader or mutate
    # the dispatcher's state. The private handler checks the K9 and SQL scope twice.
    dispatch = onboarding.dispatch
    original = dict(dispatch.owner_card_sources)
    readers = original.copy()
    readers.setdefault(qwen, read_qwen)
    if enabled:
        readers.setdefault(deepseek, read_deepseek)
    local = copy(onboarding)
    local.dispatch = copy(dispatch)
    local.dispatch.owner_card_sources = readers
    result = cards.snapshot(store, uid, local, authorized, check_only=check_only,
                            list_accounts=list_accounts)
    live = dispatch.owner_card_sources
    if (dispatch is not onboarding.dispatch or live.keys() != original.keys()
            or any(live.get(k) is not v for k, v in original.items())):
        raise InactiveOwner()
    if not enabled:
        return result
    if revision() != initial:
        raise InactiveOwner()
    if delivered and (not all(permitted(k, b) for k, b in delivered) or revision() != initial):
        raise InactiveOwner()
    lease = result if check_only else result["lease"]
    lease["revision"] = sha256(json.dumps([lease["revision"], initial]).encode()).hexdigest()
    return result


def _provider_limits(cur, thread, scope, uid, meta_resolver, agent_rows=None):
    if agent_rows is not None and type(agent_rows) is not list:
        raise TypeError("agent_rows must be a list")
    producers = (
        ("grok", lambda: grok_limits.studio_services(cur)),
        ("meta", lambda: _meta_services(scope, thread, meta_resolver)),
        ("claude", lambda: _claude_services(uid, scope)),
        ("qwen", lambda: _qwen_services(scope)),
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
    current = _scope(cur, thread, agent_rows)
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


def snapshot(store, uid, *, meta_resolver=None):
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
        limits = _provider_limits(cur, thread, scope, uid, meta_resolver)
    return {'measured': measured, 'notifications': notices, 'release': release, 'documents': documents,
            'provider_limits': limits}
