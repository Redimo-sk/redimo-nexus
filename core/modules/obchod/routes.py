# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Route table of the module obchod (business read areas; all GET, role D1, addresses under /obchod). Handlers are generic: they call the operation of the
adapter that the configuration names for the module, scrub the answer (masking.scrub) and wrap it like every other route."""
import datetime as dt
import re

from . import base, masking

DATE = ("text:10", "date, YYYY-MM-DD")
DATE_PARAMS = frozenset(("from", "to"))
DATE_RX = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
POS_TEXT = re.compile(r"^[0-9A-Za-z._:\-]{1,80}$")
REASON = re.compile(r"^[A-Za-z0-9 _:.\-]{1,100}$")

# (name, template, module, operation, kind, summary, params, sensitive, path argument)
# kind: list = keyset page, one = one record by the path argument, doc = one document
SPEC = [
    ("obchod.accounting_summary", "/accounting/summary", "accounting", "summary", "doc",
     "Economy at a glance: turnover against the limit, deadlines, open matters, unverified parameters, last check.", {}, False, None),
    ("obchod.matters", "/accounting/matters", "accounting", "matters", "list", "Economic and tax matters (highest number first).",
     {"status": ("list:nova|otvorena|caka_ceo|caka_danovy_poradca|caka_uctovnik|caka_advokat|caka_tretia_strana|v_rieseni|vyriesena|zrusena", "matter states"), "q": ("text:80", "search in title and key")},
     True, None),
    ("obchod.matter", "/accounting/matters/{id}", "accounting", "matter", "one", "One matter with its latest events.", {}, True, "id"),
    ("obchod.deadlines", "/accounting/deadlines", "accounting", "deadlines", "list", "Legal deadlines (nearest first).",
     {"status": ("list:otvorena|splnena|zmeskana|netyka_sa|neoverena", "deadline states"), "within_days": ("int:1:366", "only deadlines due within this many days")}, False, None),
    ("obchod.obligations", "/accounting/obligations", "accounting", "obligations", "list", "Obligations the deadlines come from.",
     {"status": ("list:aktivna|podmienena|planovana|ukoncena", "obligation states")}, False, None),
    ("obchod.turnover", "/accounting/turnover", "accounting", "turnover", "list", "Monthly turnover against the registration limit (latest run per month).",
     {"year": ("int:2020:2100", "calendar year")}, True, None),
    ("obchod.parameters", "/accounting/parameters", "accounting", "parameters", "list", "Tax and levy parameters with the state of their verification.",
     {"verify": ("list:overene|neoverene|na_prevereni|zastarane", "verification states"), "q": ("text:80", "search in title and key")}, False, None),
    ("obchod.bank_entries", "/accounting/bank-entries", "accounting", "bank_entries", "list",
     "Bank movements without counterparty names or texts (account shown by its last characters).",
     {"from": DATE, "to": DATE, "direction": ("enum:CRDT|DBIT", "credit or debit"), "category": ("keys", "categories")}, True, None),
    ("obchod.bank_statements", "/accounting/bank-statements", "accounting", "bank_statements", "list", "Processed bank statements.", {}, True, None),
    ("obchod.payments", "/service-payments", "payments", "payments", "list", "Documents of paid services (receipts, invoices, alerts, events).",
     {"from": DATE, "to": DATE, "doc_class": ("list:money|alert|event", "document classes"), "review": ("enum:ok|needs_review|pending_scan", "review state"),
      "provider": ("text:60", "provider name"), "payer": ("text:40", "paying entity")}, True, None),
    ("obchod.payments_summary", "/service-payments/summary", "payments", "payment_summary", "doc", "Totals per month and class.",
     {"from": DATE, "to": DATE}, True, None),
    ("obchod.payment", "/service-payments/{id}", "payments", "payment", "one", "One payment document.", {}, True, "id"),
    ("obchod.paid_services", "/paid-services", "payments", "services", "list", "Paid services with the next expected payment.",
     {"status": ("list:active|payment_failed|overdue|paused|cancelled|not_renewing|unverified", "service states"), "q": ("text:80", "search in provider and plan")}, False, None),
    ("obchod.invoices", "/invoices", "invoices", "invoices", "list", "Invoices: e-invoices (Peppol) or documents of portals.",
     {"source": ("enum:peppol|portal", "document source, default peppol"), "direction": ("enum:in|out", "received or issued"), "from": DATE, "to": DATE},
     True, None),
    ("obchod.invoice", "/invoices/{key}", "invoices", "invoice", "one", "One invoice (key = source:id).", {}, True, "key"),
    ("obchod.client_projects", "/client-projects", "projects", "client_projects", "list", "Client projects with checklist, host and release summary.",
     {}, False, None),
    ("obchod.client_project", "/client-projects/{key}", "projects", "client_project", "one", "One client project.", {}, True, "key"),
    ("obchod.client_project_releases", "/client-projects/{key}/releases", "projects", "releases", "list", "Releases of one client project (highest number first).",
     {}, True, "key"),
    ("obchod.mail_health", "/mail/health", "mail", "health", "doc", "State of the mail outbox: service, database, queue counts.", {}, False, None),
    ("obchod.mail_queue", "/mail/queue", "mail", "drafts", "list", "Drafts waiting for approval or being sent (highest number first). No bodies, no addresses.",
     {"client_facing": ("enum:1|0", "only client-facing or only internal")}, True, None),
    ("obchod.mail_history", "/mail/history", "mail", "drafts", "list", "Finished drafts: sent, rejected, expired, failed (newest first).",
     {"status": ("list:sent|rejected|cancelled|expired|failed|send_outcome_unknown", "final states")}, True, None),
    ("obchod.mail_draft", "/mail/drafts/{id}", "mail", "draft", "one", "Metadata of one draft: never the body, never the recipient addresses.", {}, True, "id"),
    ("obchod.mail_approvals", "/mail/approvals", "mail", "approvals", "list", "Approval decisions with the state of the psychological review.",
     {"via": ("enum:api|link|totp_page|series|system", "channel of the approval")}, True, None),
    ("obchod.mail_senders", "/mail/senders", "mail", "senders", "doc", "Who may create drafts, our own accounts, who may approve, system services.", {}, True, None),
    ("obchod.mail_routes", "/mail/routes", "mail", "mail_routes", "doc", "Sending routes per mailbox: transport, permissions, aliases, pauses.", {}, True, None),
    ("obchod.mail_policy", "/mail/policy", "mail", "policy", "doc", "Who may send without the code of the owner, and under which limits.", {}, True, None),
    ("obchod.mail_events", "/mail/events", "mail", "events", "list", "Audit trail of the outbox (actions and results, no content).",
     {"action": ("keys", "action names"), "draft": ("int:1:999999999999", "one draft")}, True, None),
]

MODULE_OF = {s[0]: s[2] for s in SPEC}
GROUP_ARG = {"obchod.client_project_releases": "key"}


def _check_dates(args, core):
    for k in DATE_PARAMS:
        if k in args:
            v = args[k]
            if not DATE_RX.fullmatch(v):
                raise core.ApiError(400, "invalid_request", "invalid value for %s" % k)
            try:
                dt.date.fromisoformat(v)
            except ValueError:
                raise core.ApiError(400, "invalid_request", "invalid value for %s" % k)
    if "from" in args and "to" in args and args["from"] > args["to"]:
        raise core.ApiError(400, "invalid_request", "from is after to")


def _plain(x):
    """A short plain text that carries no network address."""
    return isinstance(x, str) and POS_TEXT.fullmatch(x) is not None and not masking.IPV4.search(x) and not masking.IPV6.search(x)


def _clean_pos(pos):
    """A position the next cursor is made of: one or two integers or short plain texts, never anything else."""
    if pos is None:
        return None
    ok = isinstance(pos, list) and 1 <= len(pos) <= 2 and all(
        (isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 10 ** 18) or _plain(x) for x in pos)
    if not ok:
        raise RuntimeError("adapter returned a cursor position of a wrong shape")
    return pos


def make_handler(core, sp):
    name, template, module, op, kind, summary, params, sensitive, arg = sp

    def fn(ctx):
        from . import get_business
        biz = get_business(core, ctx)
        biz.throttle()
        prov = biz.provider(module)
        args = dict(ctx.params)
        limit = args.pop("limit", None)
        pos = args.pop("cursor", None)
        _check_dates(args, core)
        if name == "obchod.mail_queue":
            args["group"] = "queue"
        elif name == "obchod.mail_history":
            args["group"] = "history"
        try:
            if kind == "list":
                limit = min(limit or biz.page_default, biz.page_max, getattr(prov, "page_caps", {}).get(op, biz.page_max))
                if arg:
                    args[arg] = ctx.args[arg]
                res = getattr(prov, op)(args, limit, pos)
            elif kind == "one":
                v = ctx.args[arg]
                res = getattr(prov, op)(int(v) if arg == "id" else v)
            else:
                res = getattr(prov, op)(args)
        except base.NotFound:
            raise core.ApiError(404, "not_found", "no such record")
        except base.Unsupported:
            raise core.ApiError(404, "not_found", "this source does not offer it")
        except base.ProviderError as e:
            raise core.DependencyDown(str(e)[:80])
        except ValueError:
            raise core.ApiError(400, "invalid_request", "cursor is not valid for this list")
        stats = {"dropped_keys": 0, "masked_values": 0}
        data = masking.scrub(core, res.data, stats)
        if (kind == "list") != isinstance(data, list):
            raise RuntimeError("adapter returned the wrong container for %s" % name)
        measured = res.measured_at or ctx.now
        source = res.source if _plain(res.source) else "adapter"
        ctx.meta_extra["business"] = {"module": module, "source": source, "measured_at": core.iso(measured),
                                      "freshness": core.freshness(measured, 300, ctx.now), "masking": stats}
        if res.reason:
            ctx.meta_extra["business"]["reason"] = res.reason if isinstance(res.reason, str) and REASON.fullmatch(res.reason) and _plain(res.reason.replace(" ", "_")) else "unspecified"
        if kind == "list":
            return 200, data, {"limit": limit, "next_cursor": core.enc_cursor(name, _clean_pos(res.next_pos)) if res.next_pos else None}
        return 200, data, None

    return fn


def make_routes(core):
    """Route objects for the core. The module loader registers them when the module is listed in the configuration."""
    out = []
    for sp in SPEC:
        name, template, module, op, kind, summary, params, sensitive, arg = sp
        r = core.Route(name, "/obchod" + template, make_handler(core, sp), summary, params, listing=(kind == "list"), obj_arg=arg, sensitive=sensitive)
        out.append(r)
    return out
