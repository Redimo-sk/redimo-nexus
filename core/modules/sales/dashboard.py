# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read-only counts and alerts for the sales dashboard."""
import datetime as dt
import time

from . import OVERVIEW_BUDGET_S, _date_text, base, call_within, shapes
from .routes import _clean_pos, _when

PAGE_CAP = 5
SOURCES = {
    "pipeline": ("opportunities", "opportunities"),
    "offers": ("offers", "offers"),
    "orders": ("orders", "orders"),
    "contracts": ("contracts", "contracts"),
    "price_lists": ("prices", "price_lists"),
}
UNAVAILABLE_REASONS = ("waiting_for_source", "source_unavailable", "adapter_error", "time_budget")
CONTRACT_WINDOWS = (("expiring_30d", 30), ("expiring_60d", 60), ("expiring_90d", 90))


def _empty_block(name):
    block = dict.fromkeys(shapes.DASHBOARD_BLOCKS[name], 0)
    block.update(status="waiting", as_of=None)
    if name in shapes.DASHBOARD_BY_STATE:
        block["by_state"] = dict.fromkeys(shapes.DASHBOARD_BY_STATE[name], 0)
    if name == "price_lists":
        block["last_change"] = None
    return block


def _oldest(times):
    return min((stamp for stamp in times if stamp is not None), default=None)


def _age_at_least(value, now, days):
    stamp = _when(value)
    if stamp is None and isinstance(value, dt.date):
        stamp = dt.datetime.combine(value, dt.time.min)
    return stamp is not None and now - stamp >= dt.timedelta(days=days)


def _date(value):
    if isinstance(value, dt.datetime):
        return _when(value).date()
    day = _date_text(value)
    return dt.date.fromisoformat(day) if day is not None else None


def _days_until(value, now):
    day = _date(value)
    return (day - now.date()).days if day is not None else None


def _count(name, block, row, now):
    state = row.get("status")
    if "by_state" in block:
        block["total"] += 1
        if isinstance(state, str) and state in block["by_state"]:
            block["by_state"][state] += 1
    if name == "pipeline" and state in ("new", "qualified", "drafted", "pitched", "negotiation", "stale"):
        updated = row.get("updated_at") or row.get("discovered_at")
        block["stale_30d"] += int(_age_at_least(updated, now, 30))
    elif name == "offers":
        if state in ("sent", "viewed"):
            days = _days_until(row.get("valid_until"), now)
            block["expiring_7d"] += int(days is not None and 0 <= days <= 7)
        if state == "sent":
            block["sent_unseen_5d"] += int(_age_at_least(row.get("sent_at"), now, 5))
    elif name == "orders" and state in ("pending", "confirmed", "paid"):
        block["stalled_14d"] += int(_age_at_least(row.get("ordered_at"), now, 14))
    elif name == "contracts" and state in ("signed", "published"):
        due = row.get("valid_until")
        days = _days_until(due, now)
        if due is None or (days is not None and days >= 0):
            block["active"] += 1
            for key, window in CONTRACT_WINDOWS:
                block[key] += int(days is not None and days <= window)
    elif name == "price_lists":
        block["count"] += 1
        day = _date(row.get("valid_from"))
        if day is not None:
            block["last_change"] = max(block["last_change"] or "", day.isoformat())


def _read_block(name, provider, op, branches, limit, now, deadline):
    if time.monotonic() >= deadline:
        return _empty_block(name)
    args = {"branch": list(branches)}
    stats = provider.stats(args)
    if stats.reason in UNAVAILABLE_REASONS or stats.data.get("state", "live") not in ("live", "archive"):
        return _empty_block(name)

    block = _empty_block(name)
    partial = stats.reason == "partial_result"
    as_of = _when(stats.measured_at)
    list_page = getattr(provider, op)
    pos = None
    seen = set()
    for _ in range(PAGE_CAP):
        if time.monotonic() >= deadline:
            return _empty_block(name)
        result = list_page(args, limit, pos)
        if result.reason in UNAVAILABLE_REASONS:
            return _empty_block(name)
        if not isinstance(result.data, list):
            raise TypeError("invalid dashboard page")
        pos = _clean_pos(result.next_pos) if result.next_pos else None
        if pos is not None and tuple(pos) in seen:
            partial = True
            break

        partial |= result.reason == "partial_result" or len(result.data) > limit
        as_of = _oldest((as_of, _when(result.measured_at)))
        for row in result.data[:limit]:
            if row.get("branch") in branches:
                _count(name, block, row, now)

        if pos is None:
            break
        seen.add(tuple(pos))
    else:
        partial = True

    block.update(status="partial" if partial else "ok", as_of=as_of)
    return block


def _alerts(blocks):
    contracts = blocks["contracts"]
    soon = contracts["expiring_30d"]
    candidates = (
        ("opportunities_stale", "info", blocks["pipeline"]["stale_30d"]),
        ("offers_expiring_soon", "warning", blocks["offers"]["expiring_7d"]),
        ("offers_sent_unseen", "warning", blocks["offers"]["sent_unseen_5d"]),
        ("orders_stalled", "warning", blocks["orders"]["stalled_14d"]),
        ("contracts_expiring", "warning" if soon else "info", soon or contracts["expiring_90d"]),
        ("source_waiting", "info", sum(block["status"] == "waiting" for block in blocks.values())),
        ("source_partial", "warning", sum(block["status"] == "partial" for block in blocks.values())),
    )
    return [{"code": code, "severity": severity, "count": count} for code, severity, count in candidates if count]


def document(biz, ctx, branch):
    core = biz.core
    deadline = time.monotonic() + OVERVIEW_BUDGET_S
    branches = (branch,) if branch is not None else tuple(b["key"] for b in biz.branches)
    blocks = {}
    now = _when(ctx.now)
    for name, (area, op) in SOURCES.items():
        provider = biz.providers.get(area)
        remaining = deadline - time.monotonic()
        if provider is None or remaining <= 0:
            blocks[name] = _empty_block(name)
            continue

        def read(name=name, provider=provider, op=op):
            limit = min(biz.page_default, biz.page_max, getattr(provider, "page_caps", {}).get(op, biz.page_max))
            return _read_block(name, provider, op, branches, limit, now, deadline)

        outcome, value = call_within(read, remaining)
        if outcome == "err" and not isinstance(value, (base.ProviderError, base.Unsupported)):
            core.log("warning", "sales_dashboard_block_failed", area=area, kind=type(value).__name__)
        blocks[name] = value if outcome == "ok" else _empty_block(name)

    oldest = _oldest(block["as_of"] for block in blocks.values())
    as_of = core.iso(oldest)
    status = max((block["status"] for block in blocks.values()), key=base.DASHBOARD_STATES.index)
    for block in blocks.values():
        block["as_of"] = core.iso(block["as_of"])
    ctx.meta_extra["business"] = {
        "module": "sales", "source": "dashboard", "measured_at": as_of,
        "freshness": core.freshness(oldest, 300, now), "masking": {"dropped_keys": 0, "masked_values": 0},
    }
    return {"status": status, "as_of": as_of, "branch": branch or "all", "blocks": blocks, "alerts": _alerts(blocks)}
