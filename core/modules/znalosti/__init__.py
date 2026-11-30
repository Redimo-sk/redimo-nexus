# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read-only, D1 routes for memory records."""
import datetime as dt
import re

from . import database, shapes, synthetic, waiting
from .masking import safe_code

RECORDS_ROUTE = "znalosti.records"
PAGE_SIZE = 50
DATE_PARAM = ("text:10", "record date, YYYY-MM-DD (inclusive)")
FILTERS = {"tag": ("text:64", "approved tag code"), "from": DATE_PARAM, "to": DATE_PARAM}
ADAPTERS = {"database": database.Database, "synthetic": synthetic.Synthetic, "waiting": waiting.Waiting}


def validate_config(section):
    if not isinstance(section, dict):
        return ["the section must be an object"]
    adapter = section.get("adapter", "waiting")
    if not isinstance(adapter, str) or adapter not in ADAPTERS:
        return ["adapter must be database, synthetic or waiting"]
    if adapter == "database":
        return database.validate_config(section)
    return [] if set(section) <= {"adapter"} else ["this adapter only accepts the adapter key"]


def filters(api, params):
    out = {}
    for key in ("from", "to"):
        if key in params:
            value = params[key]
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                try:
                    day = dt.date.fromisoformat(value)
                    if day.year >= 1000:
                        out[key] = day
                        continue
                except ValueError:
                    pass
            raise api.ApiError(400, "invalid_request", "invalid value for " + key)
    if "from" in out and "to" in out and out["from"] > out["to"]:
        raise api.ApiError(400, "invalid_request", "from is after to")
    if "tag" in params:
        out["tag"] = safe_code(params["tag"])
        if out["tag"] is None:
            raise api.ApiError(400, "invalid_request", "invalid value for tag")
    return out


def routes(api):
    source = ADAPTERS[api.config.get("adapter", "waiting")](api)

    def records(ctx):
        criteria = filters(api, ctx.params)
        query = ctx.params.get("q", "")
        limit = min(ctx.params.get("limit", PAGE_SIZE), ctx.app.page_max)
        position = ctx.params.get("cursor")
        after = None
        if position is not None:
            if len(position) != 1 or not shapes.valid_id(position[0]):
                raise api.ApiError(400, "invalid_request", "cursor is not valid for this list")
            after = position[0]
        rows = source.records(ctx, criteria, query, after, limit + 1)
        page = {"limit": limit, "next_cursor": None}
        ctx.meta_extra["znalosti"] = {"records": shapes.availability(api, ctx, rows)}
        if rows is None:
            return 200, [], page
        if len(rows) > limit:
            last_id = rows[limit - 1]["id"]
            if not shapes.valid_id(last_id):
                raise api.ApiError(503, "dependency_down", "the knowledge source returned an invalid record identifier")
            page["next_cursor"] = api.core.enc_cursor(RECORDS_ROUTE, [last_id])
        return 200, [shapes.record(api, ctx, row) for row in rows[:limit]], page

    def record(ctx):
        row = source.record(ctx, int(ctx.args["id"]))
        if row is None:
            raise api.ApiError(404, "not_found", "no such knowledge record")
        return 200, shapes.record(api, ctx, row, detail=True), None

    def overview(ctx):
        groups = source.overview(ctx, filters(api, ctx.params), PAGE_SIZE + 1)
        return 200, shapes.overview(api, ctx, groups, PAGE_SIZE), None

    search = api.Route(RECORDS_ROUTE, "/znalosti/records", records,
                       "Search approved record titles and contents by full text, newest ID first.",
                       {**FILTERS, "q": (api.QTEXT[0], "full-text search in the approved title and content")},
                       listing=True, audit=False, sensitive=True)
    search.params["limit"] = ("int:1:50", "page size, at most 50 (also subject to the core maximum)")
    return [
        search,
        api.Route("znalosti.record", "/znalosti/records/{id}", record,
                  "Read an approved memory record with masked content.", audit=False, obj_arg="id", sensitive=True),
        api.Route("znalosti.overview", "/znalosti/overview", overview,
                  "Summarize record counts by tag and date (up to 50 groups each).", FILTERS, audit=False, sensitive=True),
    ]
