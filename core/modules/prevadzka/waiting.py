# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Neutral responses for unavailable, unconfigured and empty feeds."""


def missing(api, source, interval, now, reason):
    return api.state(None, None, source, interval, now, reason)
