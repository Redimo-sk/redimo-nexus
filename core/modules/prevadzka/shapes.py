# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Response and source field contracts of the two read views."""

SHAPES = {
    "prevadzka.operations": ("backups", "probes", "services", "maintenance"),
    "prevadzka.security": ("vault", "gates", "privacy"),
}

FIELDS = {
    "backups": ("device", "last_success_at", "age_seconds", "compliance", "target_verified_at", "target_status",
                "restore_test_at", "restore_status"),
    "probes": ("name", "status"),
    "services": ("name", "status"),
    "maintenance": ("name", "starts_at", "ends_at", "result"),
    "vault": ("name", "status", "owner", "rotated_at"),
    "gates": ("kind", "blocked_at"),
    "privacy": ("kind", "count", "period_start", "period_end"),
}

DERIVED = frozenset(("age_seconds", "compliance"))
SOURCE_FIELDS = {feed: ("measured_at", *(field for field in fields if field not in DERIVED))
                 for feed, fields in FIELDS.items()}


def _is_state(item):
    if not isinstance(item, dict):
        return False
    keys = {"value", "measured_at", "source", "freshness"}
    if item.get("value") is None:
        return item.keys() == keys | {"reason"} and bool(item["reason"])
    return item.keys() == keys and item["measured_at"] is not None


def problems(route_name, data):
    """Report contract violations in a resolved response, including nested states."""
    feeds = SHAPES.get(route_name)
    if feeds is None or not isinstance(data, dict) or data.keys() != set(feeds):
        return ["%s: unexpected feeds" % route_name]
    out = []
    for feed in feeds:
        section = data[feed]
        if not _is_state(section):
            out.append("%s: invalid state" % feed)
            continue
        rows = section["value"]
        if rows is None:
            continue
        if not isinstance(rows, list):
            out.append("%s: expected a list" % feed)
            continue
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or row.keys() != set(FIELDS[feed]) or not all(map(_is_state, row.values())):
                out.append("%s[%d]: invalid row" % (feed, index))
    return out
