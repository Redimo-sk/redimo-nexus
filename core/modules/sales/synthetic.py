# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Synthetic adapter of the module sales: invented data in the real shape of every route, so the console and the tests work without any real source.
Names are examples (example.org, "Example ..."); nothing here describes a real client, order or price. The adapter is deterministic: the same call
always gives the same rows."""
import datetime as dt

from . import base
from .base import NotFound, Provider, Result

SRC = "synthetic"
BRANCHES = ("redimo", "arealis")
ARCHIVE_STOPPED = "2026-11-22"  # invented: the opportunities of the synthetic data are an archive (their source stopped collecting)
ARCHIVE_REASON = "ceo_decision"  # invented as well


def _d(day):
    return dt.date.fromisoformat(day)


def _t(day, hh=9):
    return dt.datetime.fromisoformat(day + "T%02d:00:00" % hh)


CLIENTS = [
    {"key": "cl-0001", "name": "Example Works (client project)", "kind": "project", "branch": "redimo", "status": "active", "projects": 2, "last_activity_at": _t("2026-11-20"),
     "source": SRC, "legal_basis": "contract", "retention_until": _d("2031-12-31"), "contract_state": "signed"},
    {"key": "cl-0002", "name": "Example Studio (client project)", "kind": "project", "branch": "redimo", "status": "active", "projects": 1, "last_activity_at": _t("2026-11-02"),
     "source": SRC, "legal_basis": "contract", "retention_until": _d("2031-12-31"), "contract_state": "sent"},
    {"key": "cl-0003", "name": "Example Foods Ltd.", "kind": "company", "branch": "redimo", "status": "paused", "projects": 0, "last_activity_at": _t("2026-08-14"),
     "source": SRC, "legal_basis": "legitimate_interest", "retention_until": _d("2028-08-14"), "contract_state": "none"},
    {"key": "cl-0004", "name": "Example Realty Office", "kind": "company", "branch": "arealis", "status": "active", "projects": 0, "last_activity_at": _t("2026-11-25"),
     "source": SRC, "legal_basis": "contract", "retention_until": _d("2031-12-31"), "contract_state": "terms_accepted"},
    {"key": "cl-0005", "name": "Example Agency", "kind": "company", "branch": "arealis", "status": "unverified", "projects": 0, "last_activity_at": _t("2026-10-03"),
     "source": SRC, "legal_basis": "consent", "retention_until": _d("2027-10-03"), "contract_state": "none"},
    {"key": "cl-0006", "name": "Example Person (sole trader)", "kind": "person", "branch": "redimo", "status": "ended", "projects": 0, "last_activity_at": _t("2025-12-01"),
     "source": SRC, "legal_basis": "contract", "retention_until": _d("2030-12-01"), "contract_state": "ended"},
]
OPPS = [
    {"key": "op-0008", "title": "Example: web application for a small shop", "source": "portal_a", "branch": "redimo", "status": "new", "relevance": 82, "budget": "1000-2000 EUR",
     "location": "remote", "skills": "web, payments", "discovered_at": _t("2026-11-27", 7), "updated_at": _t("2026-11-27", 7), "url_host": "portal-a.example.org"},
    {"key": "op-0007", "title": "Example: data export tool", "source": "portal_a", "branch": "redimo", "status": "qualified", "relevance": 74, "budget": "500 EUR",
     "location": "remote", "skills": "data, export", "discovered_at": _t("2026-11-25", 7), "updated_at": _t("2026-11-26", 8), "url_host": "portal-a.example.org"},
    {"key": "op-0006", "title": "Example: reporting dashboard", "source": "contact_form", "branch": "redimo", "status": "drafted", "relevance": 90, "budget": "",
     "location": "SK", "skills": "web, reporting", "discovered_at": _t("2026-11-20", 10), "updated_at": _t("2026-11-22", 12), "url_host": None},
    {"key": "op-0005", "title": "Example: listing package for an office", "source": "portal_b", "branch": "arealis", "status": "pitched", "relevance": 66, "budget": "",
     "location": "SK", "skills": "listings, maps", "discovered_at": _t("2026-11-10", 10), "updated_at": _t("2026-11-18", 15), "url_host": None},
    {"key": "op-0004", "title": "Example: integration with an accounting tool", "source": "portal_a", "branch": "redimo", "status": "won", "relevance": 88, "budget": "3000 EUR",
     "location": "remote", "skills": "integration, accounting", "discovered_at": _t("2026-10-02", 9), "updated_at": _t("2026-10-30", 9), "url_host": "portal-a.example.org"},
    {"key": "op-0003", "title": "Example: logo and landing page", "source": "portal_a", "branch": "redimo", "status": "lost", "relevance": 41, "budget": "150 EUR",
     "location": "remote", "skills": "design, web", "discovered_at": _t("2026-09-18", 9), "updated_at": _t("2026-10-05", 9), "url_host": "portal-a.example.org"},
    {"key": "op-0002", "title": "Example: old request", "source": "portal_c", "branch": "redimo", "status": "stale", "relevance": 30, "budget": "",
     "location": "", "skills": "web", "discovered_at": _t("2026-06-18", 9), "updated_at": _t("2026-09-18", 9), "url_host": "portal-c.example.org"},
    {"key": "op-0001", "title": "Example: another old request", "source": "portal_c", "branch": "redimo", "status": "stale", "relevance": 25, "budget": "",
     "location": "", "skills": "data", "discovered_at": _t("2026-06-18", 8), "updated_at": _t("2026-09-18", 9), "url_host": "portal-c.example.org"},
]
OFFERS = [
    {"key": "of-0004", "title": "Example: offer for the shop application", "client_key": "cl-0001", "branch": "redimo", "status": "in_review", "version": 2, "valid_until": _d("2026-12-20"),
     "sent_at": None, "value": 1800, "currency": "EUR", "review_state": "pending", "approval_state": "none", "template_key": "tpl-offer", "channel": "mail",
     "viewed_at": None, "decided_at": None},
    {"key": "of-0003", "title": "Example: offer for the dashboard", "client_key": "cl-0002", "branch": "redimo", "status": "sent", "version": 1, "valid_until": _d("2026-12-05"),
     "sent_at": _t("2026-11-21", 11), "value": 2400, "currency": "EUR", "review_state": "approved", "approval_state": "approved", "template_key": "tpl-offer", "channel": "mail",
     "viewed_at": None, "decided_at": None},
    {"key": "of-0002", "title": "Example: offer for the accounting integration", "client_key": "cl-0001", "branch": "redimo", "status": "accepted", "version": 3, "valid_until": _d("2026-10-31"),
     "sent_at": _t("2026-10-08", 10), "value": 3000, "currency": "EUR", "review_state": "approved", "approval_state": "approved", "template_key": "tpl-offer", "channel": "client_zone",
     "viewed_at": _t("2026-10-09", 8), "decided_at": _t("2026-10-12", 16)},
    {"key": "of-0001", "title": "Example: offer for the office package", "client_key": "cl-0004", "branch": "arealis", "status": "expired", "version": 1, "valid_until": _d("2026-11-15"),
     "sent_at": _t("2026-11-01", 10), "value": 240, "currency": "EUR", "review_state": "approved", "approval_state": "approved", "template_key": "tpl-offer-b", "channel": "mail",
     "viewed_at": _t("2026-11-02", 9), "decided_at": None},
]
VERSIONS = {
    "of-0004": [{"version": 2, "created_at": _t("2026-11-28", 9), "status": "in_review", "review_state": "pending", "approval_state": "none"},
                {"version": 1, "created_at": _t("2026-11-24", 9), "status": "withdrawn", "review_state": "returned", "approval_state": "none"}],
    "of-0003": [{"version": 1, "created_at": _t("2026-11-19", 9), "status": "sent", "review_state": "approved", "approval_state": "approved"}],
    "of-0002": [{"version": 3, "created_at": _t("2026-10-07", 9), "status": "accepted", "review_state": "approved", "approval_state": "approved"},
                {"version": 2, "created_at": _t("2026-10-05", 9), "status": "withdrawn", "review_state": "returned", "approval_state": "none"},
                {"version": 1, "created_at": _t("2026-10-02", 9), "status": "withdrawn", "review_state": "returned", "approval_state": "none"}],
    "of-0001": [{"version": 1, "created_at": _t("2026-10-30", 9), "status": "expired", "review_state": "approved", "approval_state": "approved"}],
}
ORDERS = [
    {"key": "or-0008", "branch": "arealis", "source": "portal_b", "status": "paid", "product_key": "monthly_access", "quantity": 1, "amount": 3.99, "currency": "EUR",
     "ordered_at": _t("2026-11-15", 10), "paid_at": _t("2026-11-15", 10), "confirmation_sent_at": _t("2026-11-15", 10), "invoice_state": "none"},
    {"key": "or-0007", "branch": "arealis", "source": "portal_b", "status": "expired", "product_key": "featured_listing", "quantity": 1, "amount": 13, "currency": "EUR",
     "ordered_at": _t("2026-11-14", 8), "paid_at": None, "confirmation_sent_at": None, "invoice_state": "none"},
    {"key": "or-0006", "branch": "arealis", "source": "portal_b", "status": "pending", "product_key": "single_contact", "quantity": 1, "amount": 1.49, "currency": "EUR",
     "ordered_at": _t("2026-11-13", 17), "paid_at": None, "confirmation_sent_at": None, "invoice_state": "none"},
    {"key": "or-0005", "branch": "arealis", "source": "portal_b", "status": "refunded", "product_key": "credit_pack", "quantity": 1, "amount": 25, "currency": "EUR",
     "ordered_at": _t("2026-11-10", 12), "paid_at": _t("2026-11-10", 12), "confirmation_sent_at": _t("2026-11-10", 12), "invoice_state": "none"},
    {"key": "or-0004", "branch": "redimo", "source": "client_zone", "status": "confirmed", "product_key": "project-package", "quantity": 1, "amount": 3000, "currency": "EUR",
     "ordered_at": _t("2026-10-12", 16), "paid_at": None, "confirmation_sent_at": _t("2026-10-12", 17), "invoice_state": "waiting_for_source"},
    {"key": "or-0003", "branch": "redimo", "source": "mail", "status": "fulfilled", "product_key": "maintenance", "quantity": 3, "amount": 120, "currency": "EUR",
     "ordered_at": _t("2026-09-01", 9), "paid_at": _t("2026-09-10", 9), "confirmation_sent_at": _t("2026-09-01", 10), "invoice_state": "waiting_for_source"},
]
CONTRACTS = [
    {"key": "ct-0004", "title": "Example: contract for work (shop application)", "client_key": "cl-0001", "branch": "redimo", "kind": "contract", "status": "signed",
     "signed_at": _t("2026-10-14", 12), "valid_until": _d("2027-10-14"), "source": SRC, "milestones": 3, "dpa": True},
    {"key": "ct-0003", "title": "Example: data processing agreement", "client_key": "cl-0001", "branch": "redimo", "kind": "dpa", "status": "signed",
     "signed_at": _t("2026-10-14", 12), "valid_until": None, "source": SRC, "milestones": 0, "dpa": True},
    {"key": "ct-0002", "title": "Example: contract for work (dashboard)", "client_key": "cl-0002", "branch": "redimo", "kind": "contract", "status": "sent",
     "signed_at": None, "valid_until": None, "source": SRC, "milestones": 4, "dpa": False},
    {"key": "ct-0001", "title": "Example: general terms", "client_key": None, "branch": "arealis", "kind": "terms", "status": "published",
     "signed_at": None, "valid_until": None, "source": SRC, "milestones": 0, "dpa": False},
]
PRICE_LISTS = [
    {"key": "pl-redimo", "title": "Example price list (main branch)", "branch": "redimo", "version": "2026-11", "currency": "EUR", "valid_from": _d("2026-11-01"), "items": 3, "source": SRC},
    {"key": "pl-arealis", "title": "Example price list (portal)", "branch": "arealis", "version": "pc-example", "currency": "EUR", "valid_from": _d("2026-11-15"), "items": 4, "source": SRC},
]
PRICE_ITEMS = {
    "pl-redimo": [
        {"product_key": "hour", "label": "Hour of development", "amount": 40, "currency": "EUR", "period_days": None, "quota": None, "status": "active"},
        {"product_key": "maintenance", "label": "Maintenance per month", "amount": 40, "currency": "EUR", "period_days": 30, "quota": None, "status": "active"},
        {"product_key": "project-package", "label": "Project package", "amount": 3000, "currency": "EUR", "period_days": None, "quota": None, "status": "active"},
    ],
    "pl-arealis": [
        {"product_key": "monthly_access", "label": "Access per month", "amount": 3.99, "currency": "EUR", "period_days": 30, "quota": 100, "status": "active"},
        {"product_key": "single_contact", "label": "One contact", "amount": 1.49, "currency": "EUR", "period_days": None, "quota": 1, "status": "active"},
        {"product_key": "featured_listing", "label": "Featured listing", "amount": 13, "currency": "EUR", "period_days": 30, "quota": None, "status": "active"},
        {"product_key": "credit_pack", "label": "Credit pack", "amount": 25, "currency": "EUR", "period_days": None, "quota": None, "status": "paused"},
    ],
}
TEMPLATES = [
    {"key": "tpl-offer", "title": "Example offer", "kind": "offer", "branch": "redimo", "language": "sk", "version": "3", "source": SRC},
    {"key": "tpl-offer-b", "title": "Example offer (portal)", "kind": "offer", "branch": "arealis", "language": "sk", "version": "1", "source": SRC},
    {"key": "tpl-cover", "title": "Example cover mail", "kind": "cover_mail", "branch": "redimo", "language": "sk", "version": "2", "source": SRC},
    {"key": "tpl-minutes", "title": "Example minutes of a meeting", "kind": "minutes", "branch": "redimo", "language": "en", "version": "1", "source": SRC},
    {"key": "tpl-contract", "title": "Example contract for work", "kind": "contract", "branch": "redimo", "language": "sk", "version": "4", "source": SRC},
]


def _match(row, args):
    """The filters every list route accepts (branch, status, kind, source, client, q); a filter that a row has no field for does not exclude it."""
    for k in ("branch", "status", "kind", "source", "client"):
        want = args.get(k)
        if want:
            have = row.get("client_key" if k == "client" else k)
            if have not in want:
                return False
    q = args.get("q")
    if q:
        ql = q.lower()
        if ql not in str(row.get("title") or row.get("name") or row.get("label") or "").lower() and ql not in str(row.get("key") or row.get("product_key") or "").lower():
            return False
    return True


LEAK = {"email": "someone@example.org", "contact_email": "owner@example.org", "phone": "+421 900 123 456", "address": "Example street 1", "raw_payload": "SECRET BODY",
        "company_id": "00000000", "iban": "SK3112000000198742637541", "client_ip": "192.0.2.77", "token": "SECRET-TOKEN-VALUE"}


def _leaky(row):
    """The leak test: what an adapter must never return, put into the row on purpose (the core has to drop or mask it)."""
    r = dict(row)
    r.update(LEAK)
    for k in ("title", "name", "label"):
        if r.get(k):
            r[k] = "%s, write to someone@example.org or call from 192.0.2.78 / 2001:db8::7 / :: / fe80::1.local / 2001:db8::7.example" % r[k]
    return r


def _page(rows, args, limit, pos, now, source=SRC, reason=None, leak=False):
    off = base.int_pos(pos) or 0
    sel = [(_leaky(r) if leak else dict(r)) for r in rows if _match(r, args)]
    page = sel[off:off + limit]
    nxt = [off + limit] if len(sel) > off + limit else None
    return Result(page, nxt, now, source, reason)


class SyntheticProvider(Provider):
    """All six areas from the invented data above (the module config names the adapter per area; every area answers from its own list)."""

    @staticmethod
    def validate(cfg):
        """Problems in the configuration of one area (list of strings)."""
        out = ["unknown key %s" % str(k)[:40] for k in cfg if k not in ("adapter", "leak_test")]
        if "leak_test" in cfg and not isinstance(cfg["leak_test"], bool):
            out.append("leak_test must be true or false")
        return out

    def _now(self):
        return self.core.utcnow()

    def _leak(self):
        return bool((self.cfg or {}).get("leak_test"))

    def _one(self, rows, key):
        for r in rows:
            if r["key"] == key:
                return _leaky(r) if self._leak() else dict(r)
        raise NotFound()

    # clients
    def clients(self, args, limit, pos):
        return _page(CLIENTS, args, limit, pos, self._now(), leak=self._leak())

    def client(self, key):
        return Result(self._one(CLIENTS, key), None, self._now(), SRC)

    # opportunities
    def opportunities(self, args, limit, pos):
        return _page(OPPS, args, limit, pos, self._now(), leak=self._leak())

    def opportunity(self, key):
        return Result(self._one(OPPS, key), None, self._now(), SRC)

    # offers
    def offers(self, args, limit, pos):
        return _page(OFFERS, args, limit, pos, self._now(), leak=self._leak())

    def offer(self, key):
        return Result(self._one(OFFERS, key), None, self._now(), SRC)

    def offer_versions(self, args, limit, pos):
        self._one(OFFERS, args["key"])
        return _page(VERSIONS.get(args["key"], []), {}, limit, pos, self._now(), leak=self._leak())

    # orders
    def orders(self, args, limit, pos):
        return _page(ORDERS, args, limit, pos, self._now(), leak=self._leak())

    def order(self, key):
        return Result(self._one(ORDERS, key), None, self._now(), SRC)

    # contracts
    def contracts(self, args, limit, pos):
        return _page(CONTRACTS, args, limit, pos, self._now(), leak=self._leak())

    def contract(self, key):
        return Result(self._one(CONTRACTS, key), None, self._now(), SRC)

    # prices
    def price_lists(self, args, limit, pos):
        return _page(PRICE_LISTS, args, limit, pos, self._now(), leak=self._leak())

    def price_items(self, args, limit, pos):
        self._one(PRICE_LISTS, args["key"])
        return _page(PRICE_ITEMS.get(args["key"], []), {}, limit, pos, self._now(), leak=self._leak())

    def templates(self, args, limit, pos):
        return _page(TEMPLATES, args, limit, pos, self._now(), leak=self._leak())

    def stats(self, args):
        """The summary of the area this provider serves. The module config names the area; the provider knows its own through cfg['area']."""
        area = (self.cfg or {}).get("area")
        rows = {"clients": CLIENTS, "opportunities": OPPS, "offers": OFFERS, "orders": ORDERS, "contracts": CONTRACTS, "prices": PRICE_LISTS}.get(area)
        if rows is None:
            raise base.Unsupported("stats")
        by_status, by_branch = {}, {}
        for r in rows:
            if r.get("status"):
                by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            by_branch[r["branch"]] = by_branch.get(r["branch"], 0) + 1
        acts = [r.get("last_activity_at") or r.get("updated_at") or r.get("sent_at") or r.get("ordered_at") or r.get("signed_at") for r in rows]
        acts = [a for a in acts if a]
        state = {"state": "archive", "stopped_at": ARCHIVE_STOPPED, "stop_reason": ARCHIVE_REASON} if area == "opportunities" else {"state": "live"}
        return Result(dict(state, total=len(rows), by_status=by_status, by_branch=by_branch, activity_at=max(acts) if acts else None), None, self._now(), SRC)
