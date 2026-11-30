# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Contract of the answers: the keys every row (or document) of a route must carry. Used by the tests of every adapter,
so a new adapter cannot drift from the interface. Extra keys are allowed (the interface only grows within v1)."""

SHAPES = {
    "obchod.accounting_summary": ("turnover", "deadlines", "matters", "parameters", "last_check", "bank"),
    "obchod.matters": ("id", "matter_key", "title", "project", "areas", "status", "priority", "risk_level", "owner", "due_date", "amount_eur",
                    "needs_tax_advisor", "needs_accountant", "updated_at"),
    "obchod.matter": ("id", "matter_key", "title", "status", "summary", "legal_basis", "due_basis", "events"),
    "obchod.deadlines": ("id", "obligation_key", "title", "entity", "period_label", "due_date", "status", "days_left", "owner", "verify_status"),
    "obchod.obligations": ("id", "obligation_key", "title", "entity", "areas", "provision", "frequency", "due_rule", "status", "owner", "verify_status"),
    "obchod.turnover": ("period", "year", "month_upper", "ytd_upper", "ytd_certain", "limit_year", "limit_immediate", "pct_upper", "data_to", "complete", "state"),
    "obchod.parameters": ("id", "param_key", "title", "value_num", "value_text", "unit", "valid_from", "valid_to", "scope", "provision", "verify_status"),
    "obchod.bank_entries": ("id", "account_tail", "date", "amount", "direction", "currency", "kind", "category", "statement_id"),
    "obchod.bank_statements": ("id", "account_tail", "from", "to", "processed_at", "entries"),
    "obchod.payments": ("id", "provider", "plan", "doc_type", "doc_class", "doc_date", "amount", "currency", "amount_eur", "settlement", "pay_status",
                     "review_status", "source", "payer_entity"),
    "obchod.payment": ("id", "provider", "plan", "doc_type", "doc_class", "doc_date", "amount", "currency", "amount_eur", "pay_status", "review_status"),
    "obchod.payments_summary": ("from", "to", "months", "needs_review"),
    "obchod.paid_services": ("id", "provider", "plan", "billing_type", "scope", "currency", "last_paid_amount", "last_paid_date", "cadence",
                          "next_expected", "status", "evidence_level", "payer_entity"),
    "obchod.invoices": ("key", "source", "direction", "kind", "number", "issue_date", "due_date", "currency", "counterparty", "gross", "status"),
    "obchod.invoice": ("key", "source", "direction", "kind", "number", "issue_date", "currency", "counterparty", "net", "vat", "gross", "status"),
    "obchod.client_projects": ("key", "label", "checklists", "items", "hosts", "last_release", "production_touching", "source"),
    "obchod.client_project": ("key", "label", "checklists", "items", "hosts", "last_release", "production_touching", "source"),
    "obchod.client_project_releases": ("id", "released_at", "system", "environment", "version_ref", "result"),
    "obchod.mail_health": ("service", "database", "queue"),
    "obchod.mail_queue": ("id", "status", "mailbox", "author_agent", "client_facing", "recipient_count", "external_recipient_count", "recipient_domains",
                       "approval_class", "psych_review_status", "created_at", "expires_at"),
    "obchod.mail_history": ("id", "status", "mailbox", "author_agent", "client_facing", "recipient_count", "approved_by", "approved_via",
                         "sent_at", "created_at"),
    "obchod.mail_draft": ("id", "status", "mailbox", "author_agent", "client_facing", "recipient_count", "recipient_domains", "subject", "approval_class",
                       "psych_review_status", "approved_by", "approved_via", "decided_by", "send_attempts", "last_error", "created_at", "expires_at"),
    "obchod.mail_approvals": ("draft_id", "status", "approved_by", "approved_via", "approval_class", "psych_review_status", "decided_by", "decided_at"),
    "obchod.mail_senders": ("authors", "own_accounts", "approvers", "system_services"),
    "obchod.mail_routes": ("mailboxes",),
    "obchod.mail_policy": ("version", "rules", "system_branch", "limits"),
    "obchod.mail_events": ("id", "at", "actor", "action", "result", "draft_id"),
}

# routes whose data is one document (a dict), not a list of rows
DOCUMENTS = frozenset(("obchod.accounting_summary", "obchod.matter", "obchod.payment", "obchod.payments_summary", "obchod.invoice", "obchod.client_project",
                       "obchod.mail_health", "obchod.mail_draft", "obchod.mail_senders", "obchod.mail_routes", "obchod.mail_policy"))


def problems(route_name, data):
    """Returns the list of contract violations of one answer (empty = fine)."""
    need = SHAPES.get(route_name)
    if need is None:
        return ["no shape known for %s" % route_name]
    rows = [data] if route_name in DOCUMENTS else data
    if not isinstance(rows, list) or (route_name in DOCUMENTS and not isinstance(data, dict)):
        return ["%s: wrong container %s" % (route_name, type(data).__name__)]
    out = []
    for i, r in enumerate(rows[:50]):
        if not isinstance(r, dict):
            out.append("%s[%d]: not an object" % (route_name, i))
            continue
        miss = [k for k in need if k not in r]
        if miss:
            out.append("%s[%d]: missing %s" % (route_name, i, ",".join(miss)))
    return out
