# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Invented observations for an explicitly synthetic installation."""

from datetime import timedelta


def rows(feed, now):
    observed = now - timedelta(minutes=5)
    recent = now - timedelta(hours=6)
    old = now - timedelta(hours=30)
    period_start = observed.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    period_end = period_start + timedelta(days=1)

    samples = {
        "backups": [
            {"device": "Demo A", "last_success_at": recent, "target_verified_at": recent + timedelta(minutes=3),
             "target_status": "verified", "restore_test_at": now - timedelta(days=5), "restore_status": "verified"},
            {"device": "Demo B", "last_success_at": old, "target_verified_at": old + timedelta(minutes=2),
             "target_status": "failed", "restore_test_at": None, "restore_status": None,
             "measured_at": old + timedelta(minutes=3)},
            {"device": "Demo C", "last_success_at": None, "target_verified_at": None,
             "target_status": None, "restore_test_at": None, "restore_status": None},
        ],
        "probes": [{"name": "Demo probe", "status": "ok"}],
        "services": [{"name": "Demo service", "status": "degraded"}],
        "maintenance": [{"name": "Demo window", "starts_at": now - timedelta(hours=2),
                         "ends_at": now - timedelta(hours=1), "result": "succeeded"}],
        "vault": [
            {"name": "demo-signing", "status": "active", "owner": "ops", "rotated_at": (now - timedelta(days=8)).date()},
            {"name": "demo-archive", "status": "retired", "owner": "Example owner label", "rotated_at": None},
        ],
        "gates": [{"kind": "access", "blocked_at": now - timedelta(minutes=10)},
                  {"kind": "policy", "blocked_at": now - timedelta(hours=3)}],
        "privacy": [{"kind": "masked", "count": 4, "period_start": period_start, "period_end": period_end},
                    {"kind": "blocked", "count": 0, "period_start": period_start, "period_end": period_end}],
    }
    return [{"measured_at": observed, **sample} for sample in samples[feed]]
