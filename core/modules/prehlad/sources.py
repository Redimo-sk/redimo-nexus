# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read only the fields exposed by an installation's overview projections."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

from . import masking, synthetic
from .shapes import AREAS, KINDS, STATUSES


IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
SQL_KEYS = {"adapter", "table", "columns", "open_statuses", "route_prefixes", "verification"}


def columns_for(area):
    return ("kind", "target", "measured_at", "due_at") if area == "deadlines" else ("kind", "target", "measured_at")


def is_identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def is_table(value):
    return isinstance(value, str) and value.count(".") <= 1 and all(map(is_identifier, value.split(".")))


def is_status(value):
    if type(value) is int:
        return -(2**31) <= value < 2**31
    return isinstance(value, str) and 0 < len(value) <= 64 and value == value.strip() and value.isprintable()


def is_distinct_list(values, valid, limit):
    return (isinstance(values, list) and 1 <= len(values) <= limit
            and all(map(valid, values)) and len(values) == len(set(values)))


def validate_config(section):
    if not isinstance(section, dict):
        return ["the section must be an object"]
    problems = []
    if set(section) - set(AREAS[1:]):
        problems.append("only deadlines and incidents source sections are supported")
    for area in AREAS[1:]:
        if area not in section:
            continue
        cfg = section[area]
        if not isinstance(cfg, dict) or cfg.get("adapter") not in ("waiting", "synthetic", "sql"):
            problems.append(f"{area}.adapter must be waiting, synthetic or sql")
            continue
        if cfg["adapter"] != "sql":
            if set(cfg) != {"adapter"}:
                problems.append(f"{area}: this adapter accepts only the adapter key")
            continue
        columns = cfg.get("columns")
        verification = cfg.get("verification")
        if set(cfg) != SQL_KEYS:
            problems.append(f"{area}: the sql adapter requires exactly {', '.join(sorted(SQL_KEYS))}")
        if not is_table(cfg.get("table")):
            problems.append(f"{area}.table must be a table or schema.table identifier")
        if (not isinstance(columns, dict) or set(columns) != {*columns_for(area), "status"}
                or not all(map(is_identifier, columns.values()))):
            problems.append(f"{area}.columns must map precisely the overview fields to plain identifiers")
        statuses = cfg.get("open_statuses")
        if not is_distinct_list(statuses, is_status, 32) or len({type(status) for status in statuses}) != 1:
            problems.append(f"{area}.open_statuses must contain distinct codes of the same type")
        if not is_distinct_list(cfg.get("route_prefixes"), masking.safe_prefix, 32):
            problems.append(f"{area}.route_prefixes must contain distinct #/module/view prefixes")
        if (not isinstance(verification, dict) or set(verification) != {"table", "measured_at"}
                or not is_table(verification["table"]) or not is_identifier(verification["measured_at"])):
            problems.append(f"{area}.verification must map a table and a measurement column")
    return problems


def timestamp(value):
    """Database datetimes are UTC. Also accept explicit timezone-aware UTC-convertible datetimes."""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


@dataclass
class Batch:
    rows: list | None = None
    measured_at: datetime | None = None
    reason: str | None = None


def normalize(area, rows, verified, now, prefixes=None):
    """Fail closed on incomplete rows so a partial source cannot report a verified count."""
    verified = timestamp(verified)
    if verified is None:
        return Batch(reason="source_unverified")
    if not isinstance(rows, list):
        return Batch(measured_at=verified, reason="invalid_source_data")
    clean = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            return Batch(measured_at=verified, reason="invalid_source_data")
        at = timestamp(row.get("measured_at"))
        target = masking.safe_target(row.get("target"), prefixes)
        due = timestamp(row.get("due_at"))
        if at is None or target is None or target in seen or (area == "deadlines" and due is None):
            return Batch(measured_at=verified, reason="invalid_source_data")
        seen.add(target)
        kind = masking.safe_kind(row["kind"], KINDS[area]) if row.get("kind") is not None else None
        status = "overdue" if area == "deadlines" and due < now else STATUSES[area]
        clean.append({"kind": kind, "status": status, "target": target, "measured_at": at, "due_at": due})
    measured = min((r["measured_at"] for r in clean), default=verified)
    return Batch(clean, min(verified, measured))


def quoted(name):
    return ".".join(f"`{part}`" for part in name.split("."))


class Source:
    def __init__(self, area, config):
        self.area = area
        self.adapter = config.get("adapter", "waiting")
        self.name = "synthetic" if self.adapter == "synthetic" else area
        if self.adapter != "sql":
            return
        self.prefixes = frozenset(config["route_prefixes"])
        self.statuses = tuple(config["open_statuses"])
        columns = config["columns"]
        keys = columns_for(area)
        projection = ", ".join(f"{quoted(columns[key])} AS {key}" for key in keys)
        selected = ", ".join(f"selected.{key}" for key in keys)
        placeholders = ", ".join(["%s"] * len(self.statuses))
        status = quoted(columns["status"])
        filters = f"({status} IN ({placeholders}) OR {status} IS NULL)"
        if area == "deadlines":
            due = quoted(columns["due_at"])
            filters += f" AND ({due} <= %s OR {due} IS NULL)"
        verification = config["verification"]
        # A single SELECT sees the verification ledger and rows in the same snapshot, including an empty source.
        self.sql = (
            f"SELECT proof.verified_at, selected.present, selected.status_missing, {selected} "
            f"FROM (SELECT MAX({quoted(verification['measured_at'])}) AS verified_at "
            f"FROM {quoted(verification['table'])}) AS proof "
            f"LEFT JOIN (SELECT 1 AS present, {status} IS NULL AS status_missing, {projection} FROM {quoted(config['table'])} "
            f"WHERE {filters}) AS selected ON TRUE"
        )

    def read(self, api, ctx):
        if self.adapter == "waiting":
            return Batch(reason="source_not_configured")
        now = timestamp(ctx.now)
        cutoff = now + timedelta(hours=48)
        if self.adapter == "synthetic":
            rows, verified = synthetic.read(self.area, now)
            included = [r for r in rows if r["status"] == "open" and
                        (self.area != "deadlines" or r["due_at"] <= cutoff)]
            return normalize(self.area, included, verified, now)
        args = self.statuses + ((cutoff,) if self.area == "deadlines" else ())
        try:
            records = ctx.db.all(self.sql, args)
        except (api.core.DependencyDown, api.core.pymysql.MySQLError):
            return Batch(reason="source_unavailable")
        if not records:
            return Batch(reason="source_unverified")
        verified = records[0]["verified_at"]
        if any(r["status_missing"] for r in records):
            return Batch(measured_at=timestamp(verified), reason="invalid_source_data")
        return normalize(self.area, [r for r in records if r["present"]], verified, now, self.prefixes)
