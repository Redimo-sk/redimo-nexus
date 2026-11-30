# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""REDIMO Nexus overview: pending decisions, upcoming or overdue work, open incidents."""
from . import masking, waiting
from .shapes import AREAS
from .sources import Source, timestamp, validate_config  # validate_config is a module loader hook


def page_rows(api, ctx, area, rows):
    default = max(1, min(int(ctx.cfg.get("page", {}).get("default", 50)), ctx.app.page_max))
    limit = ctx.params.get("limit", default)
    cursor = ctx.params.get("cursor")
    if cursor is not None:
        valid = isinstance(cursor, list) and len(cursor) == 2 and all(isinstance(v, str) for v in cursor)
        if valid and area == "deadlines":
            valid = len(cursor[0]) == 26 and masking.safe_target(cursor[1]) is not None
        elif valid:
            valid = masking.safe_target(cursor[0]) is not None and api.core.MODULE_NAME.fullmatch(cursor[1]) is not None
        if not valid:
            raise api.ApiError(400, "invalid_request", "cursor is not valid for this list")
    page = {"limit": limit, "next_cursor": None}
    if rows is None:
        return None, page
    if area == "deadlines":
        def key(item):
            return item[1]["due_at"].isoformat(timespec="microseconds"), item[1]["target"]
    else:
        def key(item):
            return item[1]["target"], item[0]
    rows = sorted(rows, key=key)
    if cursor is not None:
        position = tuple(cursor)
        rows = [row for row in rows if key(row) > position]
    items = rows[:limit]
    if len(rows) > limit:
        page["next_cursor"] = api.core.enc_cursor(f"prehlad.{area}", list(key(items[-1])))
    return items, page


def routes(api):
    sources = {area: Source(area, api.config.get(area, {})) for area in AREAS[1:]}

    def measured(ctx, source, value, at, reason=None):
        return api.state(value, at, source, ctx.interval("live"), timestamp(ctx.now), reason)

    def row_states(ctx, source, row, area):
        at = row["measured_at"]
        states = {
            "kind": measured(ctx, source, row["kind"], at, "kind_not_measured"),
            "status": measured(ctx, source, row["status"], at),
            "target": measured(ctx, source, row["target"], at),
        }
        if area == "deadlines":
            states["due_at"] = measured(ctx, source, api.iso(row["due_at"]), at)
        return states

    def section(ctx, area):
        coverage = []
        if area == "waiting":
            coverage, rows, at, reason = waiting.collect(api, ctx)
            source = area
        else:
            adapter = sources[area]
            batch = adapter.read(api, ctx)
            source, at, reason = adapter.name, batch.measured_at, batch.reason
            rows = [(source, row) for row in batch.rows] if batch.rows is not None else None
        count = len(rows) if reason is None and rows is not None else None
        return measured(ctx, source, count, at, reason), rows, coverage, at

    def counts(ctx):
        return 200, {area: section(ctx, area)[0] for area in AREAS}, None

    def listing(area):
        def handler(ctx):
            count, rows, coverage, at = section(ctx, area)
            rows, page = page_rows(api, ctx, area, rows)
            items = [row_states(ctx, name, row, area) for name, row in rows] if rows is not None else None
            data = {"count": count, "items": measured(ctx, count["source"], items, at, count.get("reason"))}
            if area == "waiting":
                data["coverage"] = [measured(ctx, name, True if batch.rows is not None else None, batch.measured_at, batch.reason)
                                    for name, batch in coverage]
            return 200, data, page
        return handler

    return [
        api.Route("prehlad.counts", "/prehlad/counts", counts, "Measured counts for the overview and header.", audit=False),
        api.Route("prehlad.waiting", "/prehlad/waiting", listing("waiting"), "Pending decisions and approvals from enabled modules.", listing=True, audit=False),
        api.Route("prehlad.deadlines", "/prehlad/deadlines", listing("deadlines"), "Open deadlines due within 48 hours or overdue.", listing=True, audit=False),
        api.Route("prehlad.incidents", "/prehlad/incidents", listing("incidents"), "Open incidents and nonconformities.", listing=True, audit=False),
    ]
