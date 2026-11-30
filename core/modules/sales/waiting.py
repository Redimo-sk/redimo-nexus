# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Adapter of an area whose source does not exist yet (or is not connected yet). Every list is empty and says so (reason "waiting_for_source"),
every single record is not found, the summary says "waiting". The console shows "waiting for the source" instead of an error. Nothing is read
from anywhere."""
from .base import MODULES, NotFound, Provider, Result

_LISTS = ("clients", "opportunities", "offers", "offer_versions", "orders", "contracts", "price_lists", "price_items", "templates")
_ONES = ("client", "opportunity", "offer", "order", "contract")


class WaitingProvider(Provider):
    @staticmethod
    def validate(cfg):
        """Problems in the configuration of one area (list of strings): the waiting adapter takes no setting."""
        return ["unknown key %s" % str(k)[:40] for k in cfg if k != "adapter"]

    def _empty(self, args, limit, pos):
        return Result([], None, self.core.utcnow(), "waiting", reason="waiting_for_source")

    def _none(self, key):
        raise NotFound()

    def stats(self, args):
        return Result({"state": "waiting", "total": 0, "by_status": {}, "by_branch": {}, "activity_at": None},
                      None, self.core.utcnow(), "waiting", reason="waiting_for_source")


for _name in _LISTS:
    setattr(WaitingProvider, _name, WaitingProvider._empty)
for _name in _ONES:
    setattr(WaitingProvider, _name, WaitingProvider._none)
assert all(n in {op for ops in MODULES.values() for op in ops} for n in _LISTS + _ONES + ("stats",))
