# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unavailable source values keep the same shape as successful responses."""
from .shapes import DOCUMENTS, GATEWAY, OUTBOX


class Unavailable(Exception):
    """Carries a fixed reason code; upstream errors and payloads stay private."""


def unavailable(api, ctx, operation, reason):
    source = OUTBOX if operation == "drafts" else GATEWAY
    return {
        field: api.state(None, None, source, ctx.interval("live"), ctx.now, reason)
        for field in DOCUMENTS[operation]
    }
