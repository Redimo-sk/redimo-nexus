# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Invented overview source with fixtures relative to the caller's clock."""
from datetime import timedelta


def read(area, now):
    """Return source rows and their independent verification time."""
    if area == "deadlines":
        hour = now.replace(minute=0, second=0, microsecond=0)
        examples = (
            ("deadline", "open", timedelta(hours=-1), now - timedelta(days=2)),
            ("kind_99", "open", timedelta(hours=17), now),
            ("deadline", "open", timedelta(hours=48), now),
            ("deadline", "open", timedelta(hours=49), now),
            ("deadline", "closed", timedelta(hours=1), now),
        )
        rows = [
            {"kind": kind, "status": status, "target": f"#/example/deadlines/{record}",
             "due_at": hour + offset, "measured_at": measured_at}
            for record, (kind, status, offset, measured_at) in enumerate(examples, 1)
        ]
    elif area == "incidents":
        examples = (("incident", "open"), ("nonconformity", "open"), ("incident", "closed"))
        rows = [
            {"kind": kind, "status": status, "target": f"#/example/incidents/{record}", "measured_at": now}
            for record, (kind, status) in enumerate(examples, 1)
        ]
    else:
        raise ValueError("unknown overview source area")
    return rows, now
