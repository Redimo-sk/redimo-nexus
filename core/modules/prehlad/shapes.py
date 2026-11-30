# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Shared vocabulary for measured overview responses."""

AREAS = ("waiting", "deadlines", "incidents")
KINDS = {
    "waiting": frozenset(("decision", "approval")),
    "deadlines": frozenset(("deadline",)),
    "incidents": frozenset(("incident", "nonconformity")),
}
STATUSES = {"waiting": "pending", "deadlines": "due_soon", "incidents": "open"}
