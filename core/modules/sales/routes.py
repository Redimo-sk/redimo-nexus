# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Route table of the module sales (the business agenda: clients, opportunities, offers, orders, contracts, price lists; all GET, role D1, addresses
under /sales). Handlers are generic: they call the operation of the adapter that the configuration names for the area, scrub the answer
(masking.scrub), keep only the keys of the contract (masking.conform) and wrap it like every other route. The module also provides the
overview (what every area reports about itself), the dashboard aggregate and the list of branches (portals).

What the handlers never pass on from an adapter: free text in the metadata (the source is the name of the adapter in the configuration, the reason
comes from a closed list), error messages (a fixed text, the class of the error goes to the log), a cursor position of another shape than one or
two integers or short plain texts. A cursor is bound to the route, the path argument and the filters it was made for."""
import datetime as dt
import hashlib
import json
import re

from . import base, masking, shapes

POS_TEXT = re.compile(r"[0-9A-Za-z._:\-]{1,80}")
BRANCH = ("keys", "branch keys, comma separated (the portal the record belongs to)")
Q = ("text:80", "search in the title and the key")


def _status_filter(states, description):
    return "list:" + "|".join(states), description


# (name, template, area, operation, kind, summary, params, sensitive, path argument)
# kind: list = keyset page, one = one record by the path argument, own = the module's own handler
SPEC = [
    ("sales.overview", "/overview", None, None, "own", "What every area reports about itself: state, number of records, last activity, source.", {}, False, None),
    ("sales.dashboard", "/dashboard", None, None, "own", "Dashboard counts and alerts for the configured branches.",
     {"branch": ("text:32", "one configured branch key; omit for all configured branches")}, False, None),
    ("sales.branches", "/branches", None, None, "own", "Branches (portals) the agenda is divided into.", {}, False, None),
    ("sales.clients", "/clients", "clients", "clients", "list", "Clients (name of the client or of the client project, never contact data).",
     {"branch": BRANCH, "kind": ("list:company|person|project", "kind of client"), "status": _status_filter(base.CLIENT_STATES, "client states"), "q": Q}, False, None),
    ("sales.client", "/clients/{key}", "clients", "client", "one", "One client: legal basis, retention, contract state.", {}, True, "key"),
    ("sales.opportunities", "/opportunities", "opportunities", "opportunities", "list", "Enquiries and opportunities from every source (newest first).",
     {"branch": BRANCH, "status": _status_filter(base.OPPORTUNITY_STATES, "opportunity states"), "source": ("keys", "sources"), "q": Q}, False, None),
    ("sales.opportunity", "/opportunities/{key}", "opportunities", "opportunity", "one", "One opportunity.", {}, True, "key"),
    ("sales.offers", "/offers", "offers", "offers", "list", "Offers sent to clients or prepared for them (newest first).",
     {"branch": BRANCH, "status": _status_filter(base.OFFER_STATES, "offer states"), "client": ("keys", "client keys"), "q": Q}, False, None),
    ("sales.offer", "/offers/{key}", "offers", "offer", "one", "One offer with the state of its review and approval.", {}, True, "key"),
    ("sales.offer_versions", "/offers/{key}/versions", "offers", "offer_versions", "list", "Versions of one offer (highest first); the client gets only a version that passed the review.", {}, True, "key"),
    ("sales.orders", "/orders", "orders", "orders", "list", "Orders received from every portal (newest first). No names, no addresses.",
     {"branch": BRANCH, "status": _status_filter(base.ORDER_STATES, "order states"), "source": ("keys", "sources")}, False, None),
    ("sales.order", "/orders/{key}", "orders", "order", "one", "One order.", {}, True, "key"),
    ("sales.contracts", "/contracts", "contracts", "contracts", "list", "Contracts, data processing agreements and terms (newest first).",
     {"branch": BRANCH, "kind": ("list:contract|dpa|terms|other", "kind of document"), "status": _status_filter(base.CONTRACT_STATES, "contract states")}, False, None),
    ("sales.contract", "/contracts/{key}", "contracts", "contract", "one", "One contract with its milestones.", {}, True, "key"),
    ("sales.price_lists", "/price-lists", "prices", "price_lists", "list", "Price lists of the branches.", {"branch": BRANCH}, False, None),
    ("sales.price_items", "/price-lists/{key}/items", "prices", "price_items", "list", "Items of one price list.", {}, False, "key"),
    ("sales.templates", "/templates", "prices", "templates", "list", "Templates of offers, cover mails, minutes, contracts and handover reports.",
     {"branch": BRANCH, "kind": ("list:offer|cover_mail|minutes|contract|handover|terms|other", "kind of template")}, False, None),
]

AREA_OF = {s[0]: s[2] for s in SPEC if s[2]}
ORDER = tuple(base.MODULES)  # the order of the areas in the overview
# the states of the records of an area (the closed list the overview counts by): taken from the filter of the route
STATUS_OF = {s[2]: tuple(s[6]["status"][0][len("list:"):].split("|")) for s in SPEC if s[4] == "list" and s[2] and "status" in s[6]}


def _plain(x):
    """A short plain text that carries no network address."""
    return isinstance(x, str) and POS_TEXT.fullmatch(x) is not None and not masking.has_address(x)


def _clean_pos(pos):
    """A position the next cursor is made of: one or two integers or short plain texts, never anything else."""
    if pos is None:
        return None
    ok = isinstance(pos, list) and 1 <= len(pos) <= 2 and all(
        (isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 10 ** 18) or _plain(x) for x in pos)
    if not ok:
        raise RuntimeError("adapter returned a cursor position of a wrong shape")
    return list(pos)


def _bind(name, args):
    """What a cursor is bound to: the route, the path argument and the filters (a cursor of another list or of other filters is refused)."""
    canon = json.dumps([name, sorted(args.items())], ensure_ascii=True, separators=(",", ":"))
    return "b." + hashlib.sha256(canon.encode("ascii")).hexdigest()[:12]


def _read_pos(core, pos, bind):
    """The position of a cursor this module made: the position of the adapter and, last, the binding to this very list."""
    if pos is None:
        return None
    bad = core.ApiError(400, "invalid_request", "cursor is not valid for this list")
    if not (isinstance(pos, list) and 2 <= len(pos) <= 3 and pos[-1] == bind):
        raise bad
    try:
        return _clean_pos(pos[:-1])
    except RuntimeError:
        raise bad


def _when(v):
    """A time an adapter reports: a datetime (naive UTC, or aware and converted to UTC); anything else is unknown (None)."""
    if not isinstance(v, dt.datetime):
        return None
    return v.astimezone(dt.timezone.utc).replace(tzinfo=None) if v.tzinfo is not None else v


def _reason(res):
    """The reason of an answer: one of the closed list (base.REASONS), anything else is reported as unspecified."""
    r = getattr(res, "reason", None)
    if not r:
        return None
    return r if isinstance(r, str) and r in base.REASONS else "unspecified"


def _meta(ctx, core, area, res, stats, source):
    measured = _when(res.measured_at)
    m = {"module": area, "source": source, "measured_at": core.iso(measured), "freshness": core.freshness(measured, 300, ctx.now), "masking": stats}
    rs = _reason(res)
    if rs:
        m["reason"] = rs
    ctx.meta_extra["business"] = m


def _check_branch(core, biz, args):
    for b in args.get("branch", []):
        if b not in biz.branch_keys:
            raise core.ApiError(400, "invalid_request", "unknown branch: %s" % b[:40])


def _check_q(core, args):
    """A search text that the masks would change (an address, a secret) is refused: the answer would hide the match, but the set of records would still give it away."""
    q = args.get("q")
    if q and masking.text(core, q) != q:
        raise core.ApiError(400, "invalid_request", "the search text looks like an address or a secret")


def make_handler(core, sp):
    name, template, area, op, kind, summary, params, sensitive, arg = sp
    allowed = shapes.allowed(name)

    def fn(ctx):
        from . import get_sales
        biz = get_sales(core, ctx)
        biz.throttle()
        if kind == "own":
            if name == "sales.dashboard":
                from . import dashboard
                branch = ctx.params.get("branch")
                if branch is not None and branch not in biz.branch_keys:
                    raise core.ApiError(400, "invalid_request", "unknown branch")
                return 200, dashboard.document(biz, ctx, branch), None
            return 200, (biz.overview(ctx) if name == "sales.overview" else biz.branches_doc(ctx)), None
        prov = biz.provider(area)
        args = dict(ctx.params)
        limit = args.pop("limit", None)
        raw_pos = args.pop("cursor", None)
        _check_branch(core, biz, args)
        _check_q(core, args)
        if arg:
            args[arg] = ctx.args[arg]
        bind = _bind(name, args)
        pos = _read_pos(core, raw_pos, bind)
        stats = {"dropped_keys": 0, "masked_values": 0}
        try:
            if kind == "list":
                limit = min(limit or biz.page_default, biz.page_max, getattr(prov, "page_caps", {}).get(op, biz.page_max))
                res = getattr(prov, op)(args, limit, pos)
            else:
                res = getattr(prov, op)(ctx.args[arg])
            data = masking.scrub(core, res.data, stats)
            if (kind == "list") != isinstance(data, list):
                raise masking.Refused("wrong container")
            data = [masking.conform(r, allowed, stats) for r in data] if kind == "list" else masking.conform(data, allowed, stats)
            nxt = _clean_pos(res.next_pos) if kind == "list" and res.next_pos else None
        except base.NotFound:
            raise core.ApiError(404, "not_found", "no such record")
        except base.Unsupported:
            raise core.ApiError(404, "not_found", "this source does not offer it")
        except ValueError:
            raise core.ApiError(400, "invalid_request", "cursor is not valid for this list")
        except Exception as e:  # only the three above keep their meaning; whatever else an adapter raises (a core.ApiError with a text of its own too) is one fixed answer, only the class goes to the log
            core.log("warning", "sales_source_error", route=name, kind=type(e).__name__)
            raise core.DependencyDown("the source of this area is not available")
        _meta(ctx, core, area, res, stats, biz.adapter_names.get(area))
        if kind == "list":
            return 200, data, {"limit": limit, "next_cursor": core.enc_cursor(name, nxt + [bind]) if nxt else None}
        return 200, data, None

    return fn


def make_routes(core):
    """Route objects for the core. The module loader registers them when the module is listed in the configuration."""
    out = []
    for sp in SPEC:
        name, template, area, op, kind, summary, params, sensitive, arg = sp
        out.append(core.Route(name, "/sales" + template, make_handler(core, sp), summary, params, listing=(kind == "list"), obj_arg=arg, sensitive=sensitive))
    return out
