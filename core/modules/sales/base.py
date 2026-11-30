# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Generic provider interfaces of the module sales (the business agenda) of the Core API.

An area (clients, opportunities, offers, orders, contracts, prices) is a set of read operations. An adapter implements them for one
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


class InitFailed(ProviderError):
    """The adapter of an area could not be created at the start: the area stays unavailable and the other areas work (the core answers 503, retryable)."""


class NotFound(Exception):
    """No such record, or the caller must not see it (the core answers 404)."""


class Unsupported(Exception):
    """The adapter does not offer this operation (the core answers 404 not_found)."""


class Keep(str):
    """Kept so that adapters written against the earlier interface still import: the sales module masks a Keep like every other text
    (it shows no address of ours), so marking a text gives it no exception."""
    __slots__ = ()


# area -> operations a provider may offer (the route table in routes.py calls exactly these). "stats" is the cheap summary the overview uses.
MODULES = {
    "clients": ("clients", "client", "stats"),
    "opportunities": ("opportunities", "opportunity", "stats"),
    "offers": ("offers", "offer", "offer_versions", "stats"),
    "orders": ("orders", "order", "stats"),
    "contracts": ("contracts", "contract", "stats"),
    "prices": ("price_lists", "price_items", "templates", "stats"),
}

# states of an area as the overview reports them (archive: the source no longer collects, what it collected can still be read)
AREA_STATES = ("live", "waiting", "archive", "unavailable", "unsupported")
CLIENT_STATES = ("active", "paused", "ended", "unverified")
OPPORTUNITY_STATES = ("new", "qualified", "drafted", "pitched", "negotiation", "won", "lost", "stale")
OFFER_STATES = ("draft", "in_review", "approved", "sent", "viewed", "accepted", "declined", "expired", "withdrawn")
ORDER_STATES = ("pending", "confirmed", "paid", "fulfilled", "refunded", "expired", "cancelled", "superseded")
CONTRACT_STATES = ("draft", "sent", "signed", "published", "expired", "terminated", "unknown")

# Best to worst. Each alert code occurs at most once in the dashboard.
DASHBOARD_STATES = ("ok", "partial", "waiting")
DASHBOARD_SEVERITIES = ("info", "warning", "critical")
DASHBOARD_ALERTS = ("opportunities_stale", "offers_expiring_soon", "offers_sent_unseen", "orders_stalled",
                    "contracts_expiring", "source_waiting", "source_partial")
# the reasons an answer may give (a closed list: the core never passes on a free text of an adapter); partial_result: a statistic that looked at the newest
# records only because the source is bigger than the cap of the adapter (the count is a lower bound, not the total)
REASONS = frozenset(("waiting_for_source", "source_unavailable", "adapter_error", "time_budget", "partial_result"))
# why an archive no longer collects (a closed list: the overview passes on nothing else; ceo_decision lets the console name the decision of the CEO)
STOP_REASONS = frozenset(("ceo_decision", "source_stopped"))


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


class FailedProvider(Provider):
    """Stands in for an adapter that could not be created: every operation of every area fails with InitFailed (a fixed answer, no text)."""

    def __getattr__(self, name):
        if any(name in ops for ops in MODULES.values()):
            def failed(*a, **k):
                raise InitFailed("the adapter of this area could not be created")
            return failed
        raise AttributeError(name)
