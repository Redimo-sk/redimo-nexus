# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read contract and state conversion for the quality registry."""
import datetime as dt
import decimal
import math

from . import masking


FIELDS = {
    "kpis": ("key", "title", "target", "unit"),
    "nonconformities": ("key", "title", "status", "owner", "due_date", "risk_key", "rule_key"),
    "risks": ("key", "title", "level", "owner", "status"),
    "audits": ("key", "title", "status", "owner", "date"),
    "reviews": ("key", "title", "status", "owner", "date"),
    "rules": ("key", "title", "status", "effective_date"),
}
FILTERS = {
    name: tuple(field for field in ("status", "owner") if field in fields)
    for name, fields in FIELDS.items()
    if "status" in fields
}
RESTRICTIONS = {"nonconformities": "open", "rules": "active"}
OPTIONAL_COLUMNS = {"nonconformities": ("risk_key", "rule_key"), "rules": ("content",)}
REQUIRED_COLUMNS = {
    name: tuple(field for field in fields if field not in OPTIONAL_COLUMNS.get(name, ()))
    + ("measured_at",) + ((RESTRICTIONS[name],) if name in RESTRICTIONS else ())
    for name, fields in FIELDS.items()
}
REQUIRED_COLUMNS["measurements"] = ("id", "kpi_key", "value", "measured_at")
MAX_SAFE_INTEGER = (1 << 53) - 1


def timestamp(raw):
    if not isinstance(raw, dt.datetime):
        return None
    if raw.tzinfo is not None:
        return raw.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return raw


def date(raw):
    if isinstance(raw, dt.date):
        return raw.date().isoformat() if isinstance(raw, dt.datetime) else raw.isoformat()
    if isinstance(raw, str):
        try:
            return dt.date.fromisoformat(raw).isoformat()
        except ValueError:
            return None
    return None


def number(raw):
    if type(raw) is int:
        return str(raw) if abs(raw) > MAX_SAFE_INTEGER else raw
    if type(raw) is float and math.isfinite(raw):
        return raw
    if isinstance(raw, decimal.Decimal) and raw.is_finite():
        return format(raw, "f")
    return None


def field_value(api, field, raw, salt):
    if field in ("key", "risk_key", "rule_key"):
        return masking.identifier(api, raw, masking.KEY)
    if field in ("status", "level", "unit"):
        return masking.identifier(api, raw, masking.CODE)
    if field in ("due_date", "effective_date", "date"):
        return date(raw)
    if field in ("target", "value"):
        return number(raw)
    if field == "owner":
        return masking.owner(raw, salt)
    return masking.text(api, raw, 250 if field == "title" else None)


def state(api, ctx, value, at, source, reason=None):
    now = timestamp(ctx.now)
    measured_at = timestamp(at)
    if measured_at is not None and measured_at > now:
        measured_at = None
    if value is not None and measured_at is None:
        value, reason = None, "not_verified"
    return api.state(value, measured_at, source, ctx.interval("live"), now, reason)


def field_state(api, ctx, field, raw, at, source, salt, missing=None):
    value = field_value(api, field, raw, salt)
    reason = missing or ("not_linked" if field in ("risk_key", "rule_key") else "not_recorded")
    if raw is not None and value is None:
        reason = "redacted" if field in ("title", "content", "owner", "status", "level", "unit", "key", "risk_key", "rule_key") else "invalid_value"
    return state(api, ctx, value, at, source, reason)


def record(api, ctx, dataset, row, provider, salt, detail=False):
    fields = FIELDS[dataset] + (("content",) if dataset == "rules" and detail else ())
    at, source = row.get("measured_at"), provider.source(dataset)
    return {
        field: field_state(api, ctx, field, row.get(field), at, source, salt,
                           None if provider.has_field(dataset, field) else "not_configured")
        for field in fields
    }


def page_size(ctx):
    return ctx.params.get("limit", min(int(ctx.cfg.get("page", {}).get("default", 50)), ctx.app.page_max))
