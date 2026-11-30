# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""D1 GET routes and measured state construction for operations and security."""
import datetime as dt
import re
from decimal import Decimal

from . import masking, synthetic, waiting
from .shapes import FIELDS, SHAPES, SOURCE_FIELDS
from .sources import compile_sources

BACKUP_LIMIT_SECONDS = 26 * 3600
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}"
                       r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?")
LABEL_FIELDS = frozenset(("device", "name"))
CODE_FIELDS = frozenset(("status", "target_status", "restore_status", "result", "kind"))
PERIOD_FIELDS = frozenset(("period_start", "period_end"))
PAST_FIELDS = frozenset(("last_success_at", "target_verified_at", "restore_test_at", "rotated_at", "blocked_at"))


def _time(raw, date_ok=False):
    if isinstance(raw, str):
        if date_ok and DATE.fullmatch(raw):
            return dt.date.fromisoformat(raw)
        if not TIMESTAMP.fullmatch(raw):
            raise ValueError("invalid timestamp")
        raw = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if isinstance(raw, dt.datetime):
        return raw if raw.tzinfo is None else raw.astimezone(dt.timezone.utc).replace(tzinfo=None)
    if date_ok and isinstance(raw, dt.date):
        return raw
    raise ValueError("expected timestamp")


def _count(raw):
    if isinstance(raw, Decimal) and raw.is_finite() and raw == raw.to_integral_value() and 0 <= raw < 2**53:
        raw = int(raw)
    if type(raw) is not int or not 0 <= raw < 2**53:
        raise ValueError("invalid count")
    return raw


def _field(api, field, raw, now):
    if raw is None:
        return None, "not_recorded"
    try:
        if field in LABEL_FIELDS:
            return masking.label(api, raw), None
        if field in CODE_FIELDS:
            return masking.code(api, raw), None
        if field == "owner":
            return masking.owner(raw), None
        if field == "count":
            return _count(raw), None
        value = _time(raw, date_ok=field == "rotated_at" or field in PERIOD_FIELDS)
        if field in PAST_FIELDS and value > (now if isinstance(value, dt.datetime) else now.date()):
            raise ValueError("future event timestamp")
        return value, None
    except masking.MaskedData:
        return None, "masked"
    except (ValueError, OverflowError):
        return None, "invalid_source_data"


def _measurement(raw, now):
    if raw is None:
        return None, "not_measured"
    try:
        at = _time(raw)
        if at > now:
            raise ValueError("future source timestamp")
        return at, None
    except (ValueError, OverflowError):
        return None, "invalid_source_data"


def _row(api, feed, raw, measured_at, reason, source, interval, now):
    if measured_at is None:
        return {field: api.state(None, None, source, interval, now, reason) for field in FIELDS[feed]}
    values = {field: _field(api, field, raw.get(field), now) for field in SOURCE_FIELDS[feed][1:]}
    if feed == "backups":
        last_success, missing = values["last_success_at"]
        if last_success is None:
            values["age_seconds"] = values["compliance"] = (None, missing)
        else:
            age = (now - last_success).total_seconds()
            values["age_seconds"] = (age, None)
            values["compliance"] = ("unmet" if age > BACKUP_LIMIT_SECONDS else "met", None)
    row = {}
    for field in FIELDS[feed]:
        value, reason = values[field]
        if isinstance(value, dt.date):
            value = api.iso(value)
        row[field] = api.state(value, measured_at, source, interval, now, reason)
    return row


def _states(api, feed, raw_rows, source, interval, now):
    if not raw_rows:
        return waiting.missing(api, source, interval, now, "no_records")
    observations = []
    for raw in raw_rows:
        if isinstance(raw, dict):
            at, reason = _measurement(raw.get("measured_at"), now)
        else:
            at, reason = None, "invalid_source_data"
        observations.append((raw, at, reason))
    measurements = [at for _, at, _ in observations if at is not None]
    if not measurements:
        invalid = any(reason == "invalid_source_data" for _, _, reason in observations)
        return waiting.missing(api, source, interval, now, "invalid_source_data" if invalid else "not_measured")
    rows = [_row(api, feed, raw, at, reason, source, interval, now) for raw, at, reason in observations]
    return api.state(rows, max(measurements), source, interval, now)


def make_routes(api):
    statements = compile_sources(api.config)
    is_synthetic = api.config.get("mode") == "synthetic"

    def read_feed(ctx, feed, now):
        if is_synthetic:
            return _states(api, feed, synthetic.rows(feed, now), "prevadzka.synthetic", ctx.interval("live"), now)
        source = "prevadzka." + feed
        if feed not in statements:
            return waiting.missing(api, source, ctx.interval("live"), now, "waiting_for_source")
        sql, interval = statements[feed]
        try:
            rows = ctx.db.all(sql, ())
        except (api.core.DependencyDown, api.core.pymysql.MySQLError):
            return waiting.missing(api, source, interval, now, "source_unavailable")
        return _states(api, feed, rows, source, interval, now)

    def view(route):
        def read(ctx):
            now = _time(ctx.now)
            return 200, {feed: read_feed(ctx, feed, now) for feed in SHAPES[route]}, None
        return read

    return [
        api.Route("prevadzka.operations", "/prevadzka/operations", view("prevadzka.operations"),
                  "Backup and restore evidence, monitoring and maintenance windows.", audit=False),
        api.Route("prevadzka.security", "/prevadzka/security", view("prevadzka.security"),
                  "Vault metadata, latest gate blocks and privacy intervention counts.", audit=False, sensitive=True),
    ]
