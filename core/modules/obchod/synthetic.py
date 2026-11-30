# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Adapter with invented data (example.org, 192.0.2.0/24, invented names). It is the reference of the interface: the console
can be built against it, and the tests of every real adapter compare their answers with its shape. With the option
"leak_test" it deliberately returns forbidden keys and unmasked values so the tests can prove the core removes them."""
import datetime as dt

from . import base
from .base import Keep, NotFound, Provider, Result

NOW = dt.datetime(2026, 11, 29, 12, 0, 0)


def _day(n):
    return (NOW - dt.timedelta(days=n)).date()


def _page(rows, args, limit, pos, key="id"):
    """In-memory keyset page, newest (highest key) first."""
    after = base.int_pos(pos)
    rows = sorted(rows, key=lambda r: r[key], reverse=True)
    if after is not None:
        rows = [r for r in rows if r[key] < after]
    page = rows[:limit]
    return page, ([page[-1][key]] if len(rows) > limit and page else None)


class SyntheticProvider(Provider):
    def __init__(self, core, app, cfg):
        super().__init__(core, app, cfg)
        self.leak = bool(cfg.get("leak_test"))
        iso = core.iso
        self.d_matters = [{"id": i, "matter_key": "M-%03d" % i, "title": "Synthetic matter %d" % i, "project": "example-project", "areas": "vat,income",
                         "status": ["nova", "otvorena", "caka_ceo", "v_rieseni", "vyriesena"][i % 5], "priority": 1 + i % 3,
                         "risk_level": ["low", "medium", "high"][i % 3], "owner": "synthetic-owner", "due_date": iso(_day(-i)), "amount_eur": "%d.50" % (100 * i),
                         "needs_tax_advisor": i % 4 == 0, "needs_accountant": i % 5 == 0, "updated_at": iso(NOW - dt.timedelta(hours=i)),
                         "next_step": "Contact advisor at advisor@example.org"} for i in range(1, 13)]
        self.d_deadlines = [{"id": i, "obligation_key": "O-%02d" % (i % 6), "title": "Synthetic duty %d" % (i % 6), "entity": "business",
                           "period_label": "2026-%02d" % (1 + i % 12), "due_date": iso(_day(10 - 3 * i)), "status": ["otvorena", "splnena", "neoverena"][i % 3],
                           "days_left": 10 - 3 * i, "done_at": None, "channel": "portal", "owner": "synthetic-owner", "verify_status": "overene"} for i in range(1, 11)]
        self.d_obligations = [{"id": i, "obligation_key": "O-%02d" % i, "title": "Synthetic duty %d" % i, "entity": "business", "areas": "vat",
                             "provision": "Act 000/2000 §%d" % i, "frequency": "monthly", "due_rule": "25th", "status": ["aktivna", "planovana"][i % 2],
                             "owner": "synthetic-owner", "verify_status": "overene", "verified_at": iso(NOW)} for i in range(1, 7)]
        self.d_turnover = [{"period": "2026-%02d" % m, "year": 2026, "month_upper": "%d00.00" % m, "ytd_upper": "%d00.00" % (m * (m + 1) // 2),
                          "ytd_certain": "%d00.00" % (m * (m + 1) // 2 - 1), "undetermined_ytd": "100.00", "excluded_ytd": "0.00", "limit_year": "49790.00",
                          "limit_immediate": "62500.00", "pct_upper": 1.5 * m, "data_to": iso(_day(4)), "complete": m < 11, "state": "ok" if m < 11 else "neuplne",
                          "invoiced_ytd": "0.00", "measured_at": iso(NOW)} for m in range(1, 12)]
        self.d_params = [{"id": i, "param_key": "param_%d" % i, "title": "Synthetic parameter %d" % i, "value_num": "%d.0000" % i, "value_text": None, "unit": "EUR",
                        "valid_from": iso(_day(300)), "valid_to": None, "scope": "business", "provision": "Act 000/2000", "verify_status": ["overene", "neoverene"][i % 2],
                        "verified_at": iso(NOW)} for i in range(1, 9)]
        self.d_bank = [{"id": i, "account_tail": "…1234", "date": iso(_day(i)), "amount": "%d.25" % (i * 10), "direction": ["CRDT", "DBIT"][i % 2], "currency": "EUR",
                      "kind": "synthetic", "constant_symbol": "0308", "category": ["obrat", "neobrat"][i % 2], "statement_id": 1 + i // 10} for i in range(1, 31)]
        self.d_statements = [{"id": i, "account_tail": "…1234", "from": iso(_day(30 * i)), "to": iso(_day(30 * i - 29)), "processed_at": iso(NOW), "entries": 10} for i in range(1, 4)]
        self.d_payments = [{"id": i, "provider": ["Example Cloud", "Example Mail", "Example Host"][i % 3], "plan": "Plan %d" % (i % 4), "merchant": "Example Ltd",
                          "doc_type": ["receipt", "invoice", "plan_event"][i % 3], "doc_class": ["money", "money", "event"][i % 3], "doc_number": "DOC-%04d" % i,
                          "doc_date": iso(_day(i)), "period_from": iso(_day(i + 30)), "period_to": iso(_day(i)), "amount": "%d.00" % (5 + i), "currency": "EUR",
                          "vat_amount": "0.00", "vat_rate": "0.00", "amount_eur": "%d.00" % (5 + i), "settlement": "card", "pay_status": "paid", "card_last4": "4242",
                          "review_status": ["ok", "needs_review"][i % 7 == 0], "review_reason": None, "source": "synthetic", "payer_entity": "Example Business",
                          "paid_service_id": 1 + i % 5} for i in range(1, 41)]
        self.d_services = [{"id": i, "provider": "Example Cloud %d" % i, "plan": "Plan", "billing_type": "subscription", "scope": "business", "currency": "EUR",
                          "last_paid_amount": "%d.00" % (10 * i), "last_paid_date": iso(_day(i)), "last_paid_eur": "%d.00" % (10 * i), "cadence": "monthly",
                          "next_expected": iso(_day(-20 + i)), "period_end": iso(_day(-20 + i)), "status": ["active", "payment_failed", "unverified"][i % 3],
                          "status_since": iso(_day(100)), "status_reason": None, "evidence_level": "invoice", "payer_entity": "Example Business"} for i in range(1, 9)]
        self.d_invoices = [{"key": "peppol:%d" % i, "id": i, "source": "peppol", "direction": ["in", "out"][i % 2], "kind": "invoice", "number": "INV-%04d" % i,
                          "issue_date": iso(_day(i)), "due_date": iso(_day(i - 14)), "currency": "EUR", "counterparty": "Example Counterparty %d" % i,
                          "net": "%d.00" % (100 * i), "vat": "%d.00" % (20 * i), "gross": "%d.00" % (120 * i), "payable": "%d.00" % (120 * i), "status": "delivered",
                          "is_test": True, "received_at": iso(NOW), "sent_at": None, "delivered_at": None, "acknowledged_at": None} for i in range(1, 7)]
        self.d_projects = [{"key": "example-client", "label": "Example Client", "state": "active", "checklists": {"total": 3, "by_status": {"ACTIVE": 2, "COMPLETED": 1}},
                          "items": {"total": 20, "by_state": {"READY": 8, "IN_PROGRESS": 4, "DONE": 8}}, "hosts": 2,
                          "last_release": {"id": 7, "released_at": iso(_day(9)), "system": "example-app", "version_ref": "abc1234", "result": "ok"},
                          "production_touching": True, "source": "synthetic"},
                         {"key": "example-second", "label": "Example Second", "state": "active", "checklists": {"total": 1, "by_status": {"ACTIVE": 1}},
                          "items": {"total": 5, "by_state": {"READY": 5}}, "hosts": 0, "last_release": None, "production_touching": False, "source": "synthetic"}]
        self.d_releases = [{"id": i, "released_at": iso(_day(i)), "system": "example-app", "environment": "prod", "version_ref": "rev%04d" % i, "previous_ref": "rev%04d" % (i - 1),
                          "result": "ok", "method": "synthetic"} for i in range(2, 9)]
        st = ["pending_approval", "approved", "sending", "sent", "rejected", "expired", "failed", "sent"]
        self.d_drafts = [{"id": i, "status": st[i % 8], "mailbox": Keep("mailbox@example.org"), "author_agent": "synthetic-agent", "client_facing": i % 3 == 0,
                        "recipient_count": 1 + i % 3, "external_recipient_count": i % 2, "recipient_domains": "example.net", "subject": "Synthetic subject %d" % i,
                        "approval_class": ["internal", "external"][i % 2], "psych_review_status": ["not_required", "verified", "missing"][i % 3],
                        "approved_by": "synthetic-approver" if i % 8 in (1, 2, 3, 7) else None, "approved_via": ["totp_page", "api", "system"][i % 3] if i % 8 in (1, 2, 3, 7) else None,
                        "approved_at": iso(NOW - dt.timedelta(hours=i)) if i % 8 in (1, 2, 3, 7) else None, "decided_by": None, "decided_at": None, "send_attempts": 0,
                        "last_error": None, "sent_at": iso(NOW) if st[i % 8] == "sent" else None, "created_at": iso(NOW - dt.timedelta(hours=2 * i)),
                        "expires_at": iso(NOW + dt.timedelta(days=7))} for i in range(1, 25)]
        self.d_events = [{"id": i, "at": iso(NOW - dt.timedelta(minutes=i)), "actor": "synthetic-agent", "action": ["create", "approve", "send"][i % 3], "result": "ok",
                        "draft_id": 1 + i % 24, "http_status": 200} for i in range(1, 31)]

    # ---- accounting
    def summary(self, a):
        iso = self.core.iso
        return Result({"turnover": {"year": 2026, "ytd_upper": "6600.00", "limit_year": "49790.00", "pct_upper": 13.3, "state": "ok", "data_to": iso(_day(4)), "complete": False},
                       "deadlines": {"open": 3, "due_14d": 2, "overdue": 0, "unverified": 1},
                       "matters": {"open": 8, "waiting_ceo": 2, "waiting_advisor": 2},
                       "parameters": {"unverified": 4},
                       "last_check": self.core.state(iso(self.core.utcnow()), self.core.utcnow(), "synthetic", 604800, self.core.utcnow()),
                       "bank": self.core.state(iso(_day(4)), self.core.utcnow() - dt.timedelta(days=4), "synthetic", 86400, self.core.utcnow())}, measured_at=self.core.utcnow(), source="synthetic")

    def matters(self, a, limit, pos):
        rows = [r for r in self.d_matters if not a.get("status") or r["status"] in a["status"]]
        if a.get("q"):
            rows = [r for r in rows if a["q"].lower() in (r["title"] + r["matter_key"]).lower()]
        page, nxt = _page(rows, a, limit, pos)
        if self.leak:
            page = [dict(r, body_text="LEAK", note="pay to SK3112000000198742637541 from 192.0.2.77 and 2001:db8::7", **{"192.0.2.78": "key"}) for r in page]
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def matter(self, i):
        for r in self.d_matters:
            if r["id"] == i:
                return Result(dict(r, summary="Synthetic summary", legal_basis="Act 000/2000", due_basis="rule",
                                   events=[{"event_at": self.core.iso(NOW), "event_type": "poznamka", "actor": "synthetic", "content": "Synthetic event"}]), None, self.core.utcnow(), "synthetic")
        raise NotFound()

    def deadlines(self, a, limit, pos):
        rows = [r for r in self.d_deadlines if not a.get("status") or r["status"] in a["status"]]
        if a.get("within_days"):
            rows = [r for r in rows if r["days_left"] <= a["within_days"]]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def obligations(self, a, limit, pos):
        rows = [r for r in self.d_obligations if not a.get("status") or r["status"] in a["status"]]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def turnover(self, a, limit, pos):
        rows = [dict(r, id=int(r["period"][5:])) for r in self.d_turnover if not a.get("year") or r["year"] == a["year"]]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def parameters(self, a, limit, pos):
        rows = [r for r in self.d_params if not a.get("verify") or r["verify_status"] in a["verify"]]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def bank_entries(self, a, limit, pos):
        rows = [r for r in self.d_bank if (not a.get("direction") or r["direction"] == a["direction"]) and (not a.get("from") or r["date"] >= a["from"])
                and (not a.get("to") or r["date"] <= a["to"]) and (not a.get("category") or r["category"] in a["category"])]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def bank_statements(self, a, limit, pos):
        page, nxt = _page(self.d_statements, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    # ---- payments
    def payments(self, a, limit, pos):
        rows = [r for r in self.d_payments if (not a.get("doc_class") or r["doc_class"] in a["doc_class"]) and (not a.get("review") or r["review_status"] == a["review"])
                and (not a.get("provider") or r["provider"] == a["provider"]) and (not a.get("from") or r["doc_date"] >= a["from"]) and (not a.get("to") or r["doc_date"] <= a["to"])
                and (not a.get("payer") or r["payer_entity"] == a["payer"])]
        page, nxt = _page(rows, a, limit, pos)
        if self.leak:
            page = [dict(r, account="someone@example.org", subject="Invoice for someone@example.org") for r in page]
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def payment(self, i):
        for r in self.d_payments:
            if r["id"] == i:
                return Result(r, None, self.core.utcnow(), "synthetic")
        raise NotFound()

    def payment_summary(self, a):
        return Result({"from": a.get("from"), "to": a.get("to"), "months": [{"month": "2026-11", "count": 12, "total_eur": "540.00", "by_class": [{"class": "money", "count": 12}],
                                                                          "by_payer": [{"payer": "Example Business", "total_eur": "540.00"}]}], "needs_review": 3}, None, self.core.utcnow(), "synthetic")

    def services(self, a, limit, pos):
        rows = [r for r in self.d_services if not a.get("status") or r["status"] in a["status"]]
        if a.get("q"):
            rows = [r for r in rows if a["q"].lower() in (r["provider"] + r["plan"]).lower()]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    # ---- invoices
    def invoices(self, a, limit, pos):
        rows = [r for r in self.d_invoices if (not a.get("source") or r["source"] == a["source"]) and (not a.get("direction") or r["direction"] == a["direction"])]
        page, nxt = _page(rows, a, limit, pos)
        return Result([dict(r, counterparty=r["counterparty"][:3] + "…") for r in page], nxt, self.core.utcnow(), "synthetic")

    def invoice(self, key):
        for r in self.d_invoices:
            if r["key"] == key:
                return Result(r, None, self.core.utcnow(), "synthetic")
        raise NotFound()

    # ---- projects
    def client_projects(self, a, limit, pos):
        keys = sorted(p["key"] for p in self.d_projects)
        after = pos[0] if isinstance(pos, list) and len(pos) == 1 and isinstance(pos[0], str) else None
        keys = [k for k in keys if after is None or k > after]
        page = keys[:limit]
        return Result([p for p in self.d_projects if p["key"] in page], [page[-1]] if len(keys) > limit and page else None, self.core.utcnow(), "synthetic")

    def client_project(self, key):
        for r in self.d_projects:
            if r["key"] == key:
                return Result(r, None, self.core.utcnow(), "synthetic")
        raise NotFound()

    def releases(self, a, limit, pos):
        if a["key"] not in [p["key"] for p in self.d_projects]:
            raise NotFound()
        page, nxt = _page(self.d_releases, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    # ---- mail
    def health(self, a):
        return Result({"service": {"ok": True, "send_enabled": True, "version": "synthetic"}, "database": self.core.state(True, self.core.utcnow(), "synthetic", 60, self.core.utcnow()),
                       "queue": {"pending_approval": 3, "approved": 1, "sending": 0, "oldest_pending_at": self.core.iso(NOW - dt.timedelta(hours=5))}}, None, self.core.utcnow(), "synthetic")

    def drafts(self, a, limit, pos):
        queue = ("pending_approval", "approved", "sending")
        rows = [r for r in self.d_drafts if (r["status"] in queue) == (a.get("group") == "queue")]
        if a.get("status"):
            rows = [r for r in rows if r["status"] in a["status"]]
        if a.get("client_facing") is not None:
            rows = [r for r in rows if r["client_facing"] == (a["client_facing"] == "1")]
        page, nxt = _page(rows, a, limit, pos)
        if self.leak:
            page = [dict(r, body_text="SECRET BODY", to_json='["someone@example.org"]', subject="Hello someone@example.org") for r in page]
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def draft(self, i):
        for r in self.d_drafts:
            if r["id"] == i:
                return Result(r, None, self.core.utcnow(), "synthetic")
        raise NotFound()

    def approvals(self, a, limit, pos):
        rows = [{"draft_id": r["id"], "id": r["id"], "status": r["status"], "approved_by": r["approved_by"], "approved_via": r["approved_via"], "approval_class": r["approval_class"],
                 "psych_review_status": r["psych_review_status"], "decided_by": r["decided_by"], "decided_at": r["decided_at"], "approved_at": r["approved_at"]}
                for r in self.d_drafts if r["approved_at"] and (not a.get("via") or r["approved_via"] == a["via"])]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")

    def senders(self, a):
        return Result({"authors": [{"agent": "synthetic-agent", "drafts_30d": 12, "last_draft_at": self.core.iso(NOW)}],
                       "own_accounts": [{"address": Keep("mailbox@example.org"), "active": True, "note": "synthetic"}],
                       "approvers": {"configured": [{"who": "owner", "channel": "totp_page", "scope": "all"}, {"who": "manager-agent", "channel": "api", "scope": "internal, not client-facing"}], "observed_30d": []},
                       "system_services": [{"id": "synthetic-service", "templates": 2, "enabled": True}]}, None, self.core.utcnow(), "synthetic")

    def mail_routes(self, a):
        return Result({"mailboxes": [{"mailbox": Keep("mailbox@example.org"), "transport": "gmail_api", "can_compose": True, "can_send": True, "scopes_count": 3,
                                      "send_as": [Keep("alias@example.org")], "refreshed_at": self.core.iso(NOW), "last_error": None, "paused": False, "max_per_hour": 20}]},
                      None, self.core.utcnow(), "synthetic")

    def policy(self, a):
        return Result({"version": "synthetic-1", "rules": [{"id": "R1", "applies_to": "external or client-facing", "approver": "owner", "needs_code": True, "needs_review": "informative"},
                                                          {"id": "R2", "applies_to": "system messages from a registered service", "approver": "system-auto", "needs_code": False,
                                                           "needs_review": "template fingerprint"}],
                       "system_branch": {"enabled": True, "services": 1, "templates": 2, "per_recipient_per_day": 1}, "limits": {"drafts_per_hour": 30, "recipients_max": 20}},
                      None, self.core.utcnow(), "synthetic")

    def events(self, a, limit, pos):
        rows = [r for r in self.d_events if (not a.get("action") or r["action"] in a["action"]) and (not a.get("draft") or r["draft_id"] == a["draft"])]
        page, nxt = _page(rows, a, limit, pos)
        return Result(page, nxt, self.core.utcnow(), "synthetic")
