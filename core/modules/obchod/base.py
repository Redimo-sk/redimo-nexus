# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Generic provider interfaces of the business read modules of the Core API.

A module (accounting, payments, invoices, projects, mail) is a set of read operations. An adapter implements them for one
concrete source. The core knows only these interfaces: it never learns what stands behind them (database, file, remote
service). Every operation returns a Result; nothing here can write.
"""


class Result:
    """What an operation returns: the data, the position of the next page, and where and when it was read."""
    __slots__ = ("data", "next_pos", "measured_at", "source", "reason")

    def __init__(self, data, next_pos=None, measured_at=None, source=None, reason=None):
        self.data, self.next_pos, self.measured_at, self.source, self.reason = data, next_pos, measured_at, source, reason


class ProviderError(Exception):
    """The source is not available (the core answers 503, retryable)."""


class NotFound(Exception):
    """No such record, or the caller must not see it (the core answers 404)."""


class Unsupported(Exception):
    """The adapter does not offer this operation (the core answers 404 not_found)."""


class Keep(str):
    """A text an adapter has verified as safe to show unchanged (for example one of our own mailbox addresses).
    Everything else is passed through the masks of the core."""
    __slots__ = ()


# module -> operations a provider may offer (the route table in routes.py calls exactly these)
MODULES = {
    "accounting": ("summary", "matters", "matter", "deadlines", "obligations", "turnover", "parameters", "bank_entries", "bank_statements"),
    "payments": ("payments", "payment", "payment_summary", "services"),
    "invoices": ("invoices", "invoice"),
    "projects": ("client_projects", "client_project", "releases"),
    "mail": ("health", "drafts", "draft", "approvals", "senders", "mail_routes", "policy", "events"),
}


class Provider:
    """Base of every adapter. Operations that an adapter does not define raise Unsupported."""
    module = ""

    def __init__(self, core, app, cfg):
        self.core, self.app, self.cfg = core, app, cfg

    def __getattr__(self, name):
        if any(name in ops for ops in MODULES.values()):
            def missing(*a, **k):
                raise Unsupported(name)
            return missing
        raise AttributeError(name)


def keyset_page(rows, limit, key):
    """rows were fetched with LIMIT limit+1 ordered by `key` (descending); returns the page and the next position."""
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, ([rows[-1][key]] if more and rows else None)


def int_pos(pos):
    """A cursor position that must be one integer (otherwise the cursor is refused as invalid)."""
    if pos is None:
        return None
    if not (isinstance(pos, list) and len(pos) == 1 and isinstance(pos[0], int) and not isinstance(pos[0], bool) and 0 <= pos[0] < 10 ** 18):
        raise ValueError("bad cursor")
    return pos[0]
