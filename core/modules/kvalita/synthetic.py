# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Invented quality records for an offline preview and module tests."""
import datetime as dt
from decimal import Decimal

from . import masking
from .shapes import FILTERS, OPTIONAL_COLUMNS, REQUIRED_COLUMNS, RESTRICTIONS, page_size, timestamp


RECENT = dt.datetime(2026, 11, 30, 11, 59)
OLD = dt.datetime(2026, 11, 28, 11, 59)
ROWS = {
    "kpis": (
        dict(key="check-coverage", title="Coverage of scheduled checks", target=Decimal("97.5"), unit="percent", measured_at=RECENT),
        dict(key="check-cycle", title="Time to complete a check", target=8, unit="hours", measured_at=RECENT),
        dict(key="repeat-findings", title="Repeated findings", target=0, unit="count", measured_at=RECENT),
    ),
    "measurements": (
        dict(id=1, kpi_key="check-coverage", value=88, measured_at=OLD),
        dict(id=2, kpi_key="check-coverage", value=Decimal("96.25"), measured_at=RECENT),
        dict(id=3, kpi_key="repeat-findings", value=0, measured_at=OLD),
    ),
    "nonconformities": (
        dict(key="finding-a", title="Incomplete check record", status="open", owner="Example role A",
             due_date=dt.date(2026, 12, 2), risk_key="risk-a", rule_key="rule-a", open=1, measured_at=RECENT),
        dict(key="finding-b", title="Missing review of an example process", status="in_progress", owner="Example role B",
             due_date=None, risk_key=None, rule_key=None, open=1, measured_at=OLD),
        dict(key="finding-c", title="Follow-up documented", status="closed", owner="Example role A",
             due_date=dt.date(2026, 11, 20), open=0, measured_at=OLD),
    ),
    "risks": (
        dict(key="risk-a", title="Incomplete evidence for a check", status="mitigating", level="high",
             owner="Example role A", measured_at=RECENT),
        dict(key="risk-b", title="Delay in a routine review", status="monitoring", level="low",
             owner="Example role B", measured_at=OLD),
    ),
    "audits": (
        dict(key="audit-a", title="Example process audit", status="completed", owner="Example role C",
             date=dt.date(2026, 11, 26), measured_at=OLD),
    ),
    "reviews": (
        dict(key="review-a", title="Example management review", status="planned", owner="Example role B",
             date=dt.date(2026, 12, 4), measured_at=RECENT),
    ),
    "rules": (
        dict(key="rule-a", title="Records of scheduled checks", status="active", effective_date=dt.date(2026, 11, 1),
             content="Record the result and date of every scheduled check.", active=1, measured_at=RECENT),
        dict(key="rule-b", title="Previous check procedure", status="superseded", effective_date=dt.date(2026, 8, 1),
             content="Keep an example check record.", active=0, measured_at=OLD),
    ),
}


class SyntheticProvider:
    def __init__(self, core):
        self.core = core

    def source(self, dataset):
        return "kvalita.synthetic"

    def has(self, dataset):
        return dataset in ROWS

    def has_field(self, dataset, field):
        return field in REQUIRED_COLUMNS[dataset] or field in OPTIONAL_COLUMNS.get(dataset, ())

    def scoped(self, dataset):
        restriction = RESTRICTIONS.get(dataset)
        return [row for row in ROWS[dataset] if restriction is None or row[restriction] == 1]

    def list(self, ctx, dataset, fields, salt):
        rows = self.scoped(dataset)
        status, owner = ctx.params.get("status"), ctx.params.get("owner")
        if status is not None:
            rows = [row for row in rows if row["status"] == status]
        if owner is not None:
            rows = [row for row in rows if (masking.owner(row["owner"], salt) or {}).get("filter") == owner]
        cursor = ctx.params.get("cursor")
        if cursor:
            rows = [row for row in rows if row["key"] > cursor[0]]
        rows.sort(key=lambda row: row["key"])
        limit = page_size(ctx)
        page = rows[:limit]
        next_cursor = self.core.enc_cursor(ctx.route.name, [page[-1]["key"]]) if len(rows) > limit else None
        return page, {"limit": limit, "next_cursor": next_cursor}

    def detail(self, ctx, dataset, fields, key):
        return next((row for row in ROWS[dataset] if row["key"] == key), None)

    def filters(self, ctx, dataset):
        rows = self.scoped(dataset)
        now = timestamp(ctx.now)
        filters = {}
        for field in FILTERS[dataset]:
            stamps = {}
            for row in rows:
                if row[field] is not None and row["measured_at"] <= now:
                    stamps[row[field]] = max(row["measured_at"], stamps.get(row[field], row["measured_at"]))
            filters[field] = [{"value": value, "measured_at": at} for value, at in sorted(stamps.items())]
        return filters

    def measurements(self, ctx, keys):
        now = timestamp(ctx.now)
        rows = sorted(ROWS["measurements"], key=lambda row: (row["measured_at"], row["id"]))
        return {row["kpi_key"]: row for row in rows if row["kpi_key"] in keys and row["measured_at"] <= now}
