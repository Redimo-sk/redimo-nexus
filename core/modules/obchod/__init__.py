# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Module `obchod` of the Core API: accounting, payments, invoices, client projects, mail. Read only, role D1.

Switch on with "modules": ["obchod"] and a section "module_config": {"obchod": {...}} in core.json (docs/obchod.md). The module never
stores what it shows: every request reads from the source the section names and the answer is masked on the way out. Adapters of a
private layer (folder core/private, when it exists) add sources; this public tree offers the synthetic adapter with invented data.
"""
import importlib.util
import os
import sys

from . import base, masking, routes as _routes, shapes, synthetic, waiting  # noqa: F401

# the private adapters import the package under a short name; the submodules must be the same objects (one class per exception and type)
def _aliases():
    """The short names the private adapters import. All of them are checked first, then written: no half state."""
    want = {"nexus_business": sys.modules[__name__]}
    for n in ("base", "masking", "shapes", "synthetic", "waiting"):
        want["nexus_business." + n] = sys.modules[__name__ + "." + n]
    for name, module in want.items():
        if sys.modules.get(name, module) is not module:
            raise ImportError("the module name %s is already taken by another module" % name)
    sys.modules.update(want)


_aliases()

ADAPTERS = {"synthetic": synthetic.SyntheticProvider, "waiting": waiting.WaitingProvider}
_STATE = {}
_PRIVATE_LOADED = []


def load_private():
    """Adapters of a private layer: core/private/__init__.py with register(adapters), when that folder exists."""
    if _PRIVATE_LOADED:
        return
    here = os.path.dirname(os.path.abspath(__file__))
    init = os.path.join(os.path.dirname(os.path.dirname(here)), "private", "__init__.py")
    if not os.path.isfile(init):
        _PRIVATE_LOADED.append(True)
        return
    spec = importlib.util.spec_from_file_location("nexus_private", init, submodule_search_locations=[os.path.dirname(init)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["nexus_private"] = mod
    try:
        spec.loader.exec_module(mod)
        mod.register(ADAPTERS)
    except Exception:
        for name in [n for n in sys.modules if n == "nexus_private" or n.startswith("nexus_private.")]:
            sys.modules.pop(name, None)
        raise
    _PRIVATE_LOADED.append(True)


def validate_config(cfg):
    """Hook of the module loader: problems in the section (list of strings, empty = fine). Any problem stops the start."""
    load_private()
    out = []
    if not isinstance(cfg, dict):
        return ["the section must be an object"]
    if not cfg:
        return []  # not configured: the module loads (for the OpenAPI text) and every route answers 503 until a section is given
    page = cfg.get("page", {})
    if not isinstance(page, dict):
        return ["page must be an object"]
    for k in ("default", "max"):
        if k in page and (not isinstance(page[k], int) or not 1 <= page[k] <= 200):
            out.append("page.%s must be an integer 1..200" % k)
    if "requests_per_minute" in cfg and (not isinstance(cfg["requests_per_minute"], int) or not 1 <= cfg["requests_per_minute"] <= 100000):
        out.append("requests_per_minute must be an integer 1..100000")
    areas = cfg.get("areas")
    if not isinstance(areas, dict) or not areas:
        out.append("areas must name at least one area")
        return out
    for m, mc in areas.items():
        if m not in base.MODULES:
            out.append("areas.%s: unknown area" % m)
        elif not isinstance(mc, dict) or mc.get("adapter") not in ADAPTERS:
            out.append("areas.%s.adapter: unknown adapter %r" % (m, mc.get("adapter") if isinstance(mc, dict) else mc))
        elif hasattr(ADAPTERS[mc["adapter"]], "validate"):
            out += ["areas.%s: %s" % (m, p) for p in ADAPTERS[mc["adapter"]].validate(mc)]
    return out


class Business:
    def __init__(self, core, app, cfg):
        self.core, self.app, self.cfg = core, app, cfg
        load_private()
        self.page_max = min(int(cfg.get("page", {}).get("max", 100)), 200)
        self.page_default = min(int(cfg.get("page", {}).get("default", 50)), self.page_max)
        self.bucket = core.Bucket(int(cfg.get("requests_per_minute", 120)))
        self.providers = {}
        for area, mc in cfg["areas"].items():
            self.providers[area] = ADAPTERS[mc["adapter"]](core, app, mc)

    def provider(self, area):
        p = self.providers.get(area)
        if p is None:
            raise self.core.ApiError(503, "dependency_down", "the area %s is not configured here" % area)
        return p

    def throttle(self):
        wait = self.bucket.take()
        if wait:
            raise self.core.ApiError(429, "rate_limited", "obchod: request rate exceeded", retryable=True, headers={"Retry-After": str(wait)})


def get_business(core, ctx):
    b = getattr(ctx.app, "obchod", None)
    if b is None:
        raise core.ApiError(503, "dependency_down", "the module obchod is not configured here")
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
        raise ValueError("the module obchod is listed in modules but module_config.obchod is empty")
    app.obchod = Business(api.core, app, api.config)
