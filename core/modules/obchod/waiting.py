# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Adapter of an area whose source does not exist yet. Every list is empty and says so (reason "waiting_for_source"), every single record is
not found. The console shows "waiting for the source" instead of an error. Nothing is read from anywhere."""
from .base import MODULES, NotFound, Provider, Result

_LISTS = ("matters", "deadlines", "obligations", "turnover", "parameters", "bank_entries", "bank_statements", "payments", "services", "invoices",
          "client_projects", "releases", "drafts", "approvals", "events")
_ONES = ("matter", "payment", "invoice", "client_project", "draft")


class WaitingProvider(Provider):
    def _empty(self, args, limit, pos):
        return Result([], None, self.core.utcnow(), "waiting", reason="waiting_for_source")

    def _none(self, key):
        raise NotFound()


for _name in _LISTS:
    setattr(WaitingProvider, _name, WaitingProvider._empty)
for _name in _ONES:
    setattr(WaitingProvider, _name, WaitingProvider._none)
assert all(n in {op for ops in MODULES.values() for op in ops} for n in _LISTS + _ONES)
