# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Module `sales` of the Core API: the business agenda (clients, opportunities, offers, orders, contracts, price lists). Read only, role D1.

Switch on with "modules": ["sales"] and a section "module_config": {"sales": {...}} in core.json (docs/sales.md). The module never stores what it
shows: every request reads from the source the section names and the answer is masked on the way out. Every record belongs to a branch (a portal):
the branches are listed in the configuration (key and name), a new branch is a line there and no change of code. Adapters of a private layer
(folder core/private/sales, when it exists) add sources; this public tree offers the synthetic adapter with invented data and the waiting adapter
for an area whose source does not exist yet.
"""
import datetime as dt
import importlib.util
import os
import re
import sys
import threading
import time

from . import base, masking, routes as _routes, shapes, synthetic, waiting  # noqa: F401


def _aliases():
    """The short names the private adapters import (nexus_sales and its submodules). All of them are checked first, then written: no half state."""
    want = {"nexus_sales": sys.modules[__name__]}
    for n in ("base", "masking", "shapes", "synthetic", "waiting"):
        want["nexus_sales." + n] = sys.modules[__name__ + "." + n]
    for name, module in want.items():
        if sys.modules.get(name, module) is not module:
            raise ImportError("the module name %s is already taken by another module" % name)
    sys.modules.update(want)


_aliases()

ADAPTERS = {"synthetic": synthetic.SyntheticProvider, "waiting": waiting.WaitingProvider}
BUILTIN = dict(ADAPTERS)
_STATE = {}
_PRIVATE_LOADED = []
BRANCH_KEY = re.compile(r"[a-z][a-z0-9_-]{1,31}")
# the name of a branch: letters (with diacritics), digits, spaces and . , ( ) & / ' - ; no @, no ://, no long numbers (checked apart), at most 60 characters
LABEL = re.compile(r"(?:[^\W_]|[ .,()&/'\-]){1,60}")
LONG_DIGITS = re.compile(r"[0-9]{6,}")
ADAPTER_NAME = re.compile(r"[a-z][a-z0-9_]{1,39}")
STOPPED_RX = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TOP_KEYS = ("page", "requests_per_minute", "branches", "areas")
MAX_BRANCHES = 20
OVERVIEW_BUDGET_S = 20.0  # the whole overview: the areas are asked one after another, what is left of this time is what the next call may take
STUCK_MAX = 8             # calls of adapters that may run at once (a late call keeps its place until it ends); above it no new call is started
_STUCK = {"n": 0}
_STUCK_LOCK = threading.Lock()


def _int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _date_text(v):
    """A date an adapter reports: YYYY-MM-DD text that is a real date, or a date; anything else is None."""
    if isinstance(v, dt.datetime):
        return None
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, str) and STOPPED_RX.fullmatch(v):
        try:
            return dt.date.fromisoformat(v).isoformat()
        except ValueError:
            return None
    return None


def call_within(fn, seconds):
    """Runs fn() in a daemon thread (it never keeps the process from ending) and waits at most `seconds` for it. Returns ("ok", value), ("err",
    exception), ("late", None) when the time was up (the call is left running, and keeps its place until it ends) or ("busy", None) when STUCK_MAX
    calls run already or the thread cannot be started (nothing is left running). The place is taken under the lock before the thread starts and
    given back, in the thread, when the call ends."""
    with _STUCK_LOCK:
        if _STUCK["n"] >= STUCK_MAX:
            return "busy", None
        _STUCK["n"] += 1
    box = {}
    done = threading.Event()

    def run():
        try:
            box["v"] = fn()
        except Exception as e:  # handed over to the caller
            box["e"] = e
        finally:
            with _STUCK_LOCK:
                _STUCK["n"] -= 1
            done.set()

    try:
        threading.Thread(target=run, daemon=True, name="sales-area").start()
    except Exception:  # the thread did not start: the place goes back at once
        with _STUCK_LOCK:
            _STUCK["n"] -= 1
        return "busy", None
    if not done.wait(max(seconds, 0.0)):
        return "late", None
    if "e" in box:
        return "err", box["e"]
    return "ok", box.get("v")


def load_private():
    """Adapters of a private layer: core/private/sales/__init__.py with register(adapters), when that folder exists. The adapters are registered
    in a copy and checked; only a complete, valid set is taken over. A failure leaves no half state (no adapter, no module), and the next call tries again."""
    if _PRIVATE_LOADED:
        return
    here = os.path.dirname(os.path.abspath(__file__))
    init = os.path.join(os.path.dirname(os.path.dirname(here)), "private", "sales", "__init__.py")
    if not os.path.isfile(init):
        _PRIVATE_LOADED.append(True)
        return
    spec = importlib.util.spec_from_file_location("nexus_sales_private", init, submodule_search_locations=[os.path.dirname(init)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["nexus_sales_private"] = mod
    staged = dict(ADAPTERS)
    try:
        spec.loader.exec_module(mod)
        mod.register(staged)
        for n, cls in staged.items():
            if n in BUILTIN:
                if cls is not BUILTIN[n]:
                    raise ImportError("a private adapter must not replace the built-in adapter %s" % n)
            elif not (isinstance(n, str) and ADAPTER_NAME.fullmatch(n) and isinstance(cls, type) and issubclass(cls, base.Provider)):
                raise ImportError("a private adapter has a wrong name or is not a subclass of base.Provider")
    except Exception:
        for name in [n for n in sys.modules if n == "nexus_sales_private" or n.startswith("nexus_sales_private.")]:
            sys.modules.pop(name, None)
        raise
    ADAPTERS.update(staged)
    _PRIVATE_LOADED.append(True)


def validate_config(cfg):
    """Hook of the module loader: problems in the section (list of strings, empty = fine). Any problem stops the start."""
    try:
        load_private()
    except Exception as e:
        return ["the private adapters could not be loaded (%s)" % type(e).__name__]
    if not isinstance(cfg, dict):
        return ["the section must be an object"]
    if not cfg:
        return []  # not configured: the module loads (for the OpenAPI text) and the start refuses until a section is given
    out = ["unknown key %s in the section" % str(k)[:40] for k in cfg if k not in TOP_KEYS]
    page = cfg.get("page", {})
    if not isinstance(page, dict):
        out.append("page must be an object")
    else:
        out += ["unknown key %s in page" % str(k)[:40] for k in page if k not in ("default", "max")]
        for k in ("default", "max"):
            if k in page and not _int(page[k], 1, 200):
                out.append("page.%s must be an integer 1..200" % k)
        if _int(page.get("default"), 1, 200) and _int(page.get("max"), 1, 200) and page["default"] > page["max"]:
            out.append("page.default must not exceed page.max")
    if "requests_per_minute" in cfg and not _int(cfg["requests_per_minute"], 1, 100000):
        out.append("requests_per_minute must be an integer 1..100000")
    branches = cfg.get("branches")
    seen = set()
    if not isinstance(branches, list) or not branches:
        out.append("branches must list at least one branch")
    elif len(branches) > MAX_BRANCHES:
        out.append("branches must list at most %d branches" % MAX_BRANCHES)
    else:
        for i, b in enumerate(branches):
            if not isinstance(b, dict):
                out.append("branches[%d] must be an object" % i)
                continue
            out += ["branches[%d]: unknown key %s" % (i, str(k)[:40]) for k in b if k not in ("key", "label")]
            if not (isinstance(b.get("key"), str) and BRANCH_KEY.fullmatch(b["key"])):
                out.append("branches[%d].key must match %s" % (i, BRANCH_KEY.pattern))
                continue
            if b["key"] in seen:
                out.append("branches[%d].key %s is listed twice" % (i, b["key"]))
            seen.add(b["key"])
            if "label" in b:
                lab = b["label"]
                if not (isinstance(lab, str) and LABEL.fullmatch(lab)):
                    out.append("branches[%d].label must be a plain name of 1..60 characters: letters, digits, spaces and . , ( ) & / ' -" % i)
                elif LONG_DIGITS.search(lab) or masking.has_address(lab):
                    out.append("branches[%d].label must not hold a long number or a network address" % i)
    areas = cfg.get("areas")
    if not isinstance(areas, dict) or not areas:
        out.append("areas must name at least one area")
        return out
    for m, mc in areas.items():
        if m not in base.MODULES:
            out.append("areas.%s: unknown area" % str(m)[:40])
        elif not isinstance(mc, dict):
            out.append("areas.%s must be an object" % m)
        elif not isinstance(mc.get("adapter"), str) or mc["adapter"] not in ADAPTERS:
            out.append("areas.%s.adapter: unknown adapter" % m)
        elif hasattr(ADAPTERS[mc["adapter"]], "validate"):
            try:
                out += ["areas.%s: %s" % (m, str(p)[:120]) for p in ADAPTERS[mc["adapter"]].validate(mc)]
            except Exception:
                out.append("areas.%s: the adapter could not check its configuration" % m)
    return out


class Sales:
    def __init__(self, core, app, cfg):
        self.core, self.app, self.cfg = core, app, cfg
        load_private()
        self.page_max = min(int(cfg.get("page", {}).get("max", 100)), 200)
        self.page_default = min(int(cfg.get("page", {}).get("default", 50)), self.page_max)
        self.bucket = core.Bucket(int(cfg.get("requests_per_minute", 120)))
        self.branches = [{"key": b["key"], "label": b.get("label", b["key"])} for b in cfg["branches"]]
        self.branch_keys = frozenset(b["key"] for b in self.branches)
        self.providers = {}
        self.adapter_names = {}
        for area, mc in cfg["areas"].items():
            self.adapter_names[area] = mc["adapter"]
            try:
                self.providers[area] = ADAPTERS[mc["adapter"]](core, app, dict(mc, area=area))
            except Exception as e:  # one adapter that cannot be created does not stop the module: its area is unavailable, the log names the class only
                core.log("warning", "sales_adapter_init_failed", area=area, kind=type(e).__name__)
                self.providers[area] = base.FailedProvider(core, app, {"area": area})

    def provider(self, area):
        p = self.providers.get(area)
        if p is None:
            raise self.core.ApiError(503, "dependency_down", "the area %s is not configured here" % area)
        return p

    def throttle(self):
        wait = self.bucket.take()
        if wait:
            raise self.core.ApiError(429, "rate_limited", "sales: request rate exceeded", retryable=True, headers={"Retry-After": str(wait)})

    def _branches_out(self, stats):
        """The branches as they leave the module (the list route and the overview): the names go through the masks of the core, every change is counted in stats."""
        return [{"key": b["key"], "label": masking.text(self.core, b["label"], stats)} for b in self.branches]

    def branches_doc(self, ctx):
        stats = {"dropped_keys": 0, "masked_values": 0}
        doc = {"branches": self._branches_out(stats), "default": self.branches[0]["key"]}
        ctx.meta_extra["business"] = {"module": "sales", "source": "configuration", "measured_at": self.core.iso(ctx.now), "freshness": "fresh", "masking": stats}
        return doc

    @staticmethod
    def _count_map(v, allowed):
        """by_status / by_branch as a small map text -> integer. The keys come from a closed list (the states of the area, the branches of the
        configuration); every other key is counted under "other", so a hostile adapter cannot widen the answer or put a text into a key."""
        out = {}
        if isinstance(v, dict):
            for k, n in list(v.items())[:masking.MAX_ITEMS]:
                if isinstance(n, int) and not isinstance(n, bool) and 0 <= n < 10 ** 12:
                    key = k if isinstance(k, str) and k in allowed else "other"
                    out[key] = out.get(key, 0) + n
        return out

    def _read_stats(self, e, area, res, stats):
        """What an adapter reported about its area, checked and cleaned into the entry e of the overview (anything wrong is an exception: adapter_error)."""
        core = self.core
        d = masking.scrub(core, res.data, stats) if isinstance(res.data, dict) else {}
        state = d.get("state", "live")
        if state not in base.AREA_STATES:
            raise masking.Refused("unknown state")
        e["state"] = "waiting" if res.reason == "waiting_for_source" else state
        total = d.get("total")
        e["total"] = total if _int(total, 0, 10 ** 12 - 1) else None
        e["by_status"] = self._count_map(d.get("by_status"), _routes.STATUS_OF.get(area, ()))
        e["by_branch"] = self._count_map(d.get("by_branch"), self.branch_keys)
        act = d.get("activity_at")
        e["activity_at"] = core.iso(act) if isinstance(act, (dt.datetime, dt.date)) else None
        e["measured_at"] = core.iso(_routes._when(res.measured_at))
        e["stopped_at"] = _date_text(d.get("stopped_at"))
        sr = d.get("stop_reason")
        e["stop_reason"] = sr if isinstance(sr, str) and sr in base.STOP_REASONS else None
        e["source"] = self.adapter_names.get(area)
        e["reason"] = _routes._reason(res)

    def _area_failed(self, e, area, exc):
        if isinstance(exc, base.Unsupported):
            e["state"] = "unsupported"
        elif isinstance(exc, base.InitFailed):
            e["state"], e["reason"] = "unavailable", "adapter_error"
        elif isinstance(exc, base.ProviderError):
            e["state"], e["reason"] = "unavailable", "source_unavailable"
        else:  # an adapter that breaks must not take the overview down; the log names the class only
            self.core.log("warning", "sales_overview_area_failed", area=area, kind=type(exc).__name__)
            e["state"], e["reason"] = "unavailable", "adapter_error"

    def overview(self, ctx):
        """One entry per area, in the fixed order: state, number of records, last activity, source. The areas are asked one after another, each call
        in its own daemon thread and no longer than what is left of OVERVIEW_BUDGET_S; an area that fails or is late does not stop the others."""
        core = self.core
        stats = {"dropped_keys": 0, "masked_values": 0}
        t0 = time.monotonic()
        areas = []
        for area in _routes.ORDER:
            e = {"area": area, "adapter": self.adapter_names.get(area), "state": "unconfigured", "total": None, "by_status": {}, "by_branch": {},
                 "activity_at": None, "measured_at": None, "stopped_at": None, "stop_reason": None, "source": None, "reason": None}
            prov = self.providers.get(area)
            if prov is not None:
                remaining = OVERVIEW_BUDGET_S - (time.monotonic() - t0)
                kind, val = ("late", None) if remaining <= 0 else call_within(lambda p=prov: p.stats({}), remaining)
                if kind in ("late", "busy"):
                    e["state"], e["reason"] = "unavailable", "time_budget"
                elif kind == "err":
                    self._area_failed(e, area, val)
                else:
                    try:
                        self._read_stats(e, area, val, stats)
                    except Exception as exc:
                        self._area_failed(e, area, exc)
            areas.append(e)
        out = {"areas": areas, "branches": self._branches_out(stats)}
        ctx.meta_extra["business"] = {"module": "sales", "source": "overview", "measured_at": core.iso(ctx.now), "freshness": "fresh", "masking": stats}
        return out


def get_sales(core, ctx):
    b = getattr(ctx.app, "sales", None)
    if b is None:
        raise core.ApiError(503, "dependency_down", "the module sales is not configured here")
    return b


def routes(api):
    """Hook of the module loader."""
    _STATE["api"] = api
    return _routes.make_routes(api.core)


def start(app):
    """Hook of the module loader: runs once when the service has its database pool."""
    api = _STATE["api"]
    if not api.config:
        # listed in "modules" but without a section: a configuration error, the service does not start (the OpenAPI text still works, it never starts the service)
        raise ValueError("the module sales is listed in modules but module_config.sales is empty")
    app.sales = Sales(api.core, app, api.config)
