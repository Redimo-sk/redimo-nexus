# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Discover optional, read-only waiting_items(ctx) hooks on already loaded modules.

A provider returns a dict with items (the caller's pending rows) and measured_at
(UTC datetime of the complete read). Each row has kind, target and measured_at.
An empty list is a verified empty result. For an unavailable read, the provider
returns items=None with measured_at if known. See docs/prehlad.md.
"""
from .sources import Batch, normalize, timestamp


def provider_batch(module, ctx):
    hook = getattr(module, "waiting_items", None)
    if not callable(hook):
        return Batch(reason="waiting_interface_missing")
    try:
        result = hook(ctx)
    except Exception:
        # One provider must not hide the others or expose its exception contents.
        return Batch(reason="source_unavailable")
    if not isinstance(result, dict) or "items" not in result:
        return Batch(reason="invalid_source_data")
    if result["items"] is None:
        return Batch(measured_at=timestamp(result.get("measured_at")), reason="source_unavailable")
    return normalize("waiting", result["items"], result.get("measured_at"), timestamp(ctx.now))


def collect(api, ctx):
    batches = [(name, provider_batch(module, ctx)) for name, module in sorted(api.core.MODULE_OBJECTS.items())
               if name != api.name]
    available = [(name, batch) for name, batch in batches if batch.rows is not None]
    at = min((batch.measured_at for _, batch in available), default=None)
    items = [(name, row) for name, batch in available for row in batch.rows]
    if not batches:
        return batches, None, at, "no_waiting_providers"
    if len(available) != len(batches):
        return batches, items or None, at, "waiting_incomplete"
    return batches, items, at, None
