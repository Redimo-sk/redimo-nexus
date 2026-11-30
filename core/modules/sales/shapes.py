# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Contract of the answers: the keys every row (or document) of a route must carry. Used by the tests of every adapter,
so a new adapter cannot drift from the interface. A row carries exactly these keys: the route drops every other key (masking.conform), so the interface grows only by a key added here."""

from . import base

SHAPES = {
    "sales.overview": ("areas", "branches"),
    "sales.dashboard": ("status", "as_of", "branch", "blocks", "alerts"),
    "sales.branches": ("branches",),
    "sales.clients": ("key", "name", "kind", "branch", "status", "projects", "last_activity_at", "source"),
    "sales.client": ("key", "name", "kind", "branch", "status", "projects", "last_activity_at", "source", "legal_basis", "retention_until", "contract_state"),
    "sales.opportunities": ("key", "title", "source", "skills", "branch", "status", "relevance", "budget", "location", "discovered_at", "updated_at"),
    "sales.opportunity": ("key", "title", "source", "skills", "branch", "status", "relevance", "budget", "location", "discovered_at", "updated_at", "url_host"),
    "sales.offers": ("key", "title", "client_key", "branch", "status", "version", "valid_until", "sent_at", "value", "currency", "review_state", "approval_state"),
    "sales.offer": ("key", "title", "client_key", "branch", "status", "version", "valid_until", "sent_at", "value", "currency", "review_state", "approval_state",
                    "template_key", "channel", "viewed_at", "decided_at"),
    "sales.offer_versions": ("version", "created_at", "status", "review_state", "approval_state"),
    "sales.orders": ("key", "branch", "source", "status", "product_key", "quantity", "amount", "currency", "ordered_at", "paid_at"),
    "sales.order": ("key", "branch", "source", "status", "product_key", "quantity", "amount", "currency", "ordered_at", "paid_at", "confirmation_sent_at", "invoice_state"),
    "sales.contracts": ("key", "title", "client_key", "branch", "kind", "status", "signed_at", "valid_until", "source"),
    "sales.contract": ("key", "title", "client_key", "branch", "kind", "status", "signed_at", "valid_until", "source", "milestones", "dpa"),
    "sales.price_lists": ("key", "title", "branch", "version", "currency", "valid_from", "items", "source"),
    "sales.price_items": ("product_key", "label", "amount", "currency", "period_days", "quota", "status"),
    "sales.templates": ("key", "title", "kind", "branch", "language", "version", "source"),
}

# routes whose data is one document (a dict), not a list of rows
DOCUMENTS = frozenset(("sales.overview", "sales.dashboard", "sales.branches", "sales.client", "sales.opportunity", "sales.offer", "sales.order", "sales.contract"))

DASHBOARD_BLOCKS = {
    "pipeline": ("status", "as_of", "total", "by_state", "stale_30d"),
    "offers": ("status", "as_of", "total", "by_state", "expiring_7d", "sent_unseen_5d"),
    "orders": ("status", "as_of", "total", "by_state", "stalled_14d"),
    "contracts": ("status", "as_of", "active", "expiring_30d", "expiring_60d", "expiring_90d"),
    "price_lists": ("status", "as_of", "count", "last_change"),
}
DASHBOARD_BY_STATE = {"pipeline": base.OPPORTUNITY_STATES, "offers": base.OFFER_STATES, "orders": base.ORDER_STATES}
DASHBOARD_ALERT = ("code", "severity", "count")


def _exact_keys(value, keys):
    return isinstance(value, dict) and set(value) == set(keys)


def _dashboard_problems(data):
    out = []
    if not _exact_keys(data, SHAPES["sales.dashboard"]):
        out.append("sales.dashboard: wrong keys")
    if data.get("status") not in base.DASHBOARD_STATES:
        out.append("sales.dashboard: unknown status")
    blocks = data.get("blocks")
    if not _exact_keys(blocks, DASHBOARD_BLOCKS):
        out.append("sales.dashboard: wrong blocks")
    else:
        for name, keys in DASHBOARD_BLOCKS.items():
            block = blocks[name]
            if not _exact_keys(block, keys) or block.get("status") not in base.DASHBOARD_STATES:
                out.append("sales.dashboard: wrong %s block" % name)
            elif name in DASHBOARD_BY_STATE and not _exact_keys(block["by_state"], DASHBOARD_BY_STATE[name]):
                out.append("sales.dashboard: wrong %s states" % name)
    alerts = data.get("alerts")
    if not isinstance(alerts, list):
        return out + ["sales.dashboard: alerts must be a list"]
    seen = set()
    for alert in alerts:
        if (not _exact_keys(alert, DASHBOARD_ALERT) or alert["code"] not in base.DASHBOARD_ALERTS
                or alert["severity"] not in base.DASHBOARD_SEVERITIES or alert["code"] in seen
                or type(alert["count"]) is not int or alert["count"] <= 0):
            out.append("sales.dashboard: invalid alert")
        else:
            seen.add(alert["code"])
    return out


def allowed(route_name):
    """The keys a row of the route may carry: exactly the keys of the contract."""
    return frozenset(SHAPES.get(route_name, ()))


def problems(route_name, data):
    """Returns the list of contract violations of one answer (empty = fine)."""
    need = SHAPES.get(route_name)
    if need is None:
        return ["no shape known for %s" % route_name]
    rows = [data] if route_name in DOCUMENTS else data
    if not isinstance(rows, list) or (route_name in DOCUMENTS and not isinstance(data, dict)):
        return ["%s: wrong container %s" % (route_name, type(data).__name__)]
    if route_name == "sales.dashboard":
        return _dashboard_problems(data)
    out = []
    for i, r in enumerate(rows[:50]):
        if not isinstance(r, dict):
            out.append("%s[%d]: not an object" % (route_name, i))
            continue
        miss = [k for k in need if k not in r]
        if miss:
            out.append("%s[%d]: missing %s" % (route_name, i, ",".join(miss)))
    return out
