# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Allowlisted response fields, state metadata and masking."""
import datetime as dt
import json

from .masking import mask_text, safe_code

SOURCE = "znalosti.records"
ID_MAX = 10 ** 18 - 1


def valid_id(value):
    return type(value) is int and 1 <= value <= ID_MAX


def state(api, ctx, value, at, reason=None):
    source = "znalosti.synthetic" if api.config.get("adapter") == "synthetic" else SOURCE
    return api.state(value, at, source, ctx.interval("live"), ctx.now, reason)


def availability(api, ctx, rows):
    if rows is None:
        return state(api, ctx, None, None, "no_source")
    return state(api, ctx, True, ctx.now)


def verified_at(value, now):
    if not isinstance(value, dt.datetime):
        return None
    if value.tzinfo is not None:
        value = value.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return value if value <= now else None


def day(value):
    if isinstance(value, str):
        try:
            value = dt.date.fromisoformat(value)
        except ValueError:
            return None
    return value.isoformat() if type(value) is dt.date else None


def tag_codes(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, (list, tuple)) or any(safe_code(code) is None for code in value):
        return None
    return sorted(set(value))


def record(api, ctx, row, detail=False):
    at = verified_at(row.get("verified_at"), ctx.now)

    def field(key, transform, invalid="protected"):
        value = row.get(key)
        if value is None or isinstance(value, str) and not value.strip():
            return state(api, ctx, None, at, "not_available")
        if at is None:
            return state(api, ctx, None, None, "not_verified")
        clean = transform(value)
        return state(api, ctx, clean, at, invalid)

    def text(value):
        return mask_text(value, api.mask)

    ident = row.get("id")
    out = {
        "id": state(api, ctx, str(ident) if valid_id(ident) else None, ctx.now, "not_available"),
        "title": field("title", text),
        "tags": field("tags", tag_codes),
        "date": field("date", day, "not_available"),
        "author": field("author", safe_code),
    }
    if detail:
        out["content"] = field("content", text)
    return out


def overview(api, ctx, groups, limit):
    if groups is None:
        return {key: state(api, ctx, None, None, "no_source")
                for key in ("tags", "dates", "tags_truncated", "dates_truncated")}
    tags, dates = groups
    at = ctx.now
    by_tag = [{"tag": state(api, ctx, safe_code(code), at, "protected"),
               "count": state(api, ctx, count, at)}
              for code, count in tags[:limit]]
    by_date = [{"date": state(api, ctx, day(value), at, "not_available"),
                "count": state(api, ctx, count, at)}
               for value, count in dates[:limit]]
    return {"tags": state(api, ctx, by_tag, at), "dates": state(api, ctx, by_date, at),
            "tags_truncated": state(api, ctx, len(tags) > limit, at),
            "dates_truncated": state(api, ctx, len(dates) > limit, at)}
