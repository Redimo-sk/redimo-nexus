#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""HTTP checks of the module sales, called by run_sales_test.sh. One line per check (OK/FAIL).
Usage: test_sales_api.py <work folder> <container name> <core folder>
Instances: synth (synthetic adapter), leak (synthetic adapter that returns forbidden keys and values on purpose), limit (5 requests a minute),
wait (the area orders waits for its source)."""
import base64
import http.client
import json
import os
import sys

WORK, NAME, CORE = sys.argv[1], sys.argv[2], sys.argv[3]
P = json.load(open(os.path.join(WORK, "ports.json"), encoding="utf-8"))
T = json.load(open(os.path.join(WORK, "tokens.json"), encoding="utf-8"))
API = "/api/v1"
count = {"ok": 0, "fail": 0}
ALL = []

sys.path.insert(0, CORE)
from modules.sales import shapes


def check(name, cond, detail=""):
    count["ok" if cond else "fail"] += 1
    print("%s %s%s" % ("OK  " if cond else "FAIL", name, "" if cond else " :: " + str(detail)[:400]))


class R:
    def __init__(self, status, headers, raw):
        self.status, self.headers, self.text = status, headers, raw.decode("utf-8", "replace")
        try:
            self.json = json.loads(self.text) if raw else None
        except ValueError:
            self.json = None

    def data(self):
        return (self.json or {}).get("data")

    def meta(self):
        return ((self.json or {}).get("meta") or {}).get("business") or {}

    def code(self):
        return ((self.json or {}).get("error") or {}).get("code")


def req(inst, path, token="ceo", method="GET"):
    if not path.startswith(("/sales", "/health")):
        path = "/sales" + path
    con = http.client.HTTPConnection("127.0.0.1", P[inst], timeout=60)
    h = {"Authorization": "Bearer " + T[token]} if token else {}
    try:
        con.request(method, API + path, headers=h)
        resp = con.getresponse()
        raw = resp.read()
        r = R(resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw)
    finally:
        con.close()
    ALL.append(r.text)
    return r


def keys(inst, path):
    r = req(inst, path)
    return [x["key"] for x in r.data()] if r.status == 200 else "%s:%s" % (r.status, r.code())


def collect(inst, path, limit):
    out, cur = [], None
    for _ in range(200):
        sep = "&" if "?" in path else "?"
        r = req(inst, "%s%slimit=%d%s" % (path, sep, limit, ("&cursor=" + cur) if cur else ""))
        if r.status != 200:
            return None
        out += r.data()
        cur = r.json["page"]["next_cursor"]
        if not cur:
            return out
    return None


# the route table the code offers (name -> template), taken from the generated description
OA = json.load(open(os.path.join(WORK, "openapi-sales.json"), encoding="utf-8"))
BIZ = {}
for tmpl, item in OA["paths"].items():
    op = item["get"]
    if op["operationId"] in shapes.SHAPES:
        BIZ[op["operationId"]] = tmpl
check("the OpenAPI description names every route of the contract", sorted(BIZ) == sorted(shapes.SHAPES), set(shapes.SHAPES) ^ set(BIZ))

SAMPLE = {"sales.client": "cl-0001", "sales.opportunity": "op-0008", "sales.offer": "of-0002", "sales.offer_versions": "of-0002", "sales.order": "or-0008",
          "sales.contract": "ct-0004", "sales.price_items": "pl-arealis"}


def path_of(name):
    return BIZ[name].replace("{key}", SAMPLE.get(name, "x"))


AREAS = ["clients", "opportunities", "offers", "orders", "contracts", "prices"]
# ---------------------------------------------------------------- synthetic instance: contract, access, metadata
for name in sorted(shapes.SHAPES):
    p = path_of(name)
    r = req("synth", p)
    listing = name not in shapes.DOCUMENTS
    ok = r.status == 200 and "data" in r.json and ("page" in r.json) == listing
    check("synth %s answers 200 with the envelope" % name, ok, "%s %s" % (r.status, r.text[:200]))
    if r.status == 200:
        pr = shapes.problems(name, r.data())
        check("synth %s keeps the contract" % name, not pr, pr)
        b = r.meta()
        check("synth %s carries business meta (module, source, measured_at, freshness, masking)" % name,
              {"module", "source", "measured_at", "freshness", "masking"} <= set(b) and b["freshness"] == "fresh", b)
        if name == "sales.dashboard":
            check("synth dashboard: metadata use the aggregate's source timestamp",
                  b.get("source") == "dashboard" and b.get("measured_at") == r.data()["as_of"], b)
        elif name not in ("sales.overview", "sales.branches"):
            check("synth %s: the source is the adapter of the configuration and no reason is given" % name, b.get("source") == "synthetic" and "reason" not in b, b)
            rows = r.data() if listing else [r.data()]
            extra = [set(x) - set(shapes.SHAPES[name]) for x in rows if set(x) - set(shapes.SHAPES[name])]
            check("synth %s: a row carries the keys of the contract and no other" % name, not extra, extra[:1])
    check("synth %s: no token = 401, no role = 403, POST = 405" % name,
          (req("synth", p, token=None).status, req("synth", p, token="norole").status, req("synth", p, method="POST").status) == (401, 403, 405))

r = req("synth", "/dashboard")
check("dashboard: all configured branches with complete synthetic data",
      r.status == 200 and r.data()["branch"] == "all" and r.data()["status"] == "ok"
      and r.data()["blocks"]["pipeline"]["total"] == 8, r.text[:200])
r = req("synth", "/dashboard?branch=arealis")
totals = (("pipeline", "total"), ("offers", "total"), ("orders", "total"), ("contracts", "active"), ("price_lists", "count"))
check("dashboard: one branch filters every counted area", r.status == 200 and r.data()["branch"] == "arealis"
      and [r.data()["blocks"][block][field] for block, field in totals] == [1, 1, 4, 1, 1], r.text[:200])
for query in ("branch=unknown", "branch=redimo,arealis", "branch=redimo&branch=arealis", "limit=1", "cursor=bad"):
    r = req("synth", "/dashboard?" + query)
    check("dashboard: rejects " + query, r.status == 400 and r.code() == "invalid_request", r.text[:200])
r = req("page1", "/dashboard")
check("dashboard: the page cap yields a partial aggregate",
      r.status == 200 and r.data()["status"] == "partial" and r.data()["blocks"]["pipeline"]["total"] == 5
      and {"code": "source_partial", "severity": "warning", "count": 2} in r.data()["alerts"], r.text[:200])
r = req("wait", "/dashboard")
check("dashboard: one waiting area leaves the others available",
      r.status == 200 and r.data()["status"] == "waiting" and r.data()["blocks"]["orders"]["as_of"] is None
      and r.data()["blocks"]["offers"]["status"] == "ok"
      and {"code": "source_waiting", "severity": "info", "count": 1} in r.data()["alerts"], r.text[:200])

opps = req("synth", "/opportunities").data()
check("opportunities carry skills and never an agent, a summary, an external id or a raw payload",
      all(x["skills"] and not ({"assigned_agent", "summary", "external_id", "raw_payload"} & set(x)) for x in opps), opps[:1])
check("the detail of an opportunity names the host of the source only", req("synth", "/opportunities/op-0008").data()["url_host"] == "portal-a.example.org")

# ---------------------------------------------------------------- paging and cursors
r = req("synth", "/orders?limit=4")
check("page size is honoured", len(r.data()) == 4 and r.json["page"]["limit"] == 4 and r.json["page"]["next_cursor"], r.text[:200])
whole = collect("synth", "/orders", 4)
ids = [x["key"] for x in whole or []]
check("a paged read returns every order once, newest first (6 orders by 4)", whole is not None and len(ids) == 6 and len(set(ids)) == 6 and ids == sorted(ids, reverse=True), ids)
r = req("synth", "/orders?limit=150")
check("the page size is capped (100)", r.status == 200 and r.json["page"]["limit"] == 100, r.text[:200])
check("a page size outside 1..200 is a 400", req("synth", "/orders?limit=0").status == 400 and req("synth", "/orders?limit=201").status == 400)
cur = req("synth", "/orders?limit=2").json["page"]["next_cursor"]
check("a cursor of another list is refused", req("synth", "/contracts?cursor=" + cur).status == 400)
check("a cursor of the same list with other filters is refused", req("synth", "/orders?status=paid&cursor=" + cur).status == 400)
check("a cursor of the same list and filters is accepted", req("synth", "/orders?limit=2&cursor=" + cur).status == 200)
cur2 = req("synth", "/offers/of-0002/versions?limit=1").json["page"]["next_cursor"]
check("a cursor of one offer is refused for another offer and accepted for its own",
      req("synth", "/offers/of-0003/versions?cursor=" + cur2).status == 400 and req("synth", "/offers/of-0002/versions?cursor=" + cur2).status == 200)
fake = base64.urlsafe_b64encode(json.dumps({"r": "sales.orders", "p": [3]}).encode()).decode().rstrip("=")
check("a cursor without the binding of this module is refused", req("synth", "/orders?cursor=" + fake).status == 400)

# ---------------------------------------------------------------- filters, bad parameters, unknown records
check("filter by branch", keys("synth", "/orders?branch=arealis") == ["or-0008", "or-0007", "or-0006", "or-0005"], keys("synth", "/orders?branch=arealis"))
check("filter by state", keys("synth", "/orders?status=paid") == ["or-0008"])
check("filter by several states and a branch", keys("synth", "/orders?status=paid,refunded&branch=arealis") == ["or-0008", "or-0005"])
check("filter by text", keys("synth", "/opportunities?q=dashboard") == ["op-0006"], keys("synth", "/opportunities?q=dashboard"))
check("filter by source and branch", keys("synth", "/opportunities?source=portal_a&branch=redimo") == ["op-0008", "op-0007", "op-0004", "op-0003"])
check("filter by kind and branch", keys("synth", "/clients?kind=company&branch=arealis") == ["cl-0004", "cl-0005"])
check("filter by state and branch (clients)", keys("synth", "/clients?status=active&branch=arealis") == ["cl-0004"])
check("filter contracts by kind", keys("synth", "/contracts?kind=dpa") == ["ct-0003"])
check("filter offers by client", keys("synth", "/offers?client=cl-0001") == ["of-0004", "of-0002"])
check("filter templates by kind", keys("synth", "/templates?kind=offer") == ["tpl-offer", "tpl-offer-b"])
check("filter price lists by branch", keys("synth", "/price-lists?branch=redimo") == ["pl-redimo"])
for bad in ("/orders?branch=nonsense", "/orders?status=bad", "/orders?nonsense=1", "/clients?kind=bad", "/orders?status=paid&status=paid", "/opportunities?q=someone@example.org",
            "/opportunities?q=192.0.2.77", "/opportunities?q=2001:db8::7", "/orders?branch=Bad%20Key"):
    check("bad parameter is a 400: %s" % bad, req("synth", bad).status == 400)
for nf in ("/clients/nope", "/opportunities/nope", "/offers/nope", "/offers/nope/versions", "/orders/nope", "/contracts/nope", "/price-lists/nope/items"):
    check("unknown record is a 404: %s" % nf, req("synth", nf).status == 404)
br = req("synth", "/branches").data()
check("the branches are the ones of the configuration (key and name)", br["branches"] == [{"key": "redimo", "label": "Redimo"}, {"key": "arealis", "label": "Arealis"}] and br["default"] == "redimo", br)

# ---------------------------------------------------------------- the overview
ov = req("synth", "/overview").data()
by = {a["area"]: a for a in ov["areas"]}
check("the overview lists the six areas in the fixed order", [a["area"] for a in ov["areas"]] == AREAS, [a["area"] for a in ov["areas"]])
check("every area reports state, number, last activity, source, branches and the stop date",
      all({"state", "total", "activity_at", "source", "by_branch", "by_status", "stopped_at", "measured_at", "reason"} <= set(a) for a in ov["areas"]))
check("the opportunities are an archive with the date of the stop and every other area is live",
      by["opportunities"]["state"] == "archive" and by["opportunities"]["stopped_at"] == "2026-11-22"
      and all(by[a]["state"] == "live" and by[a]["stopped_at"] is None for a in AREAS if a != "opportunities"), {a: (by[a]["state"], by[a]["stopped_at"]) for a in AREAS})
check("the counts by branch add up to the number of records", all(sum(a["by_branch"].values()) == a["total"] for a in ov["areas"]), {a["area"]: (a["by_branch"], a["total"]) for a in ov["areas"]})
check("the counts by state add up to the number of records", all(sum(by[a]["by_status"].values()) == by[a]["total"] for a in AREAS if a != "prices"))
check("the overview names the adapter and the time of every area", all(a["source"] == "synthetic" and a["measured_at"] for a in ov["areas"]))
check("the overview carries the branches", [b["key"] for b in ov["branches"]] == ["redimo", "arealis"])
check("the archive names the reason of its stop, no other area does", by["opportunities"]["stop_reason"] == "ceo_decision" and all(by[a]["stop_reason"] is None for a in AREAS if a != "opportunities"))
check("published terms are a state of a contract", keys("synth", "/contracts?status=published") == ["ct-0001"] and by["contracts"]["by_status"].get("published") == 1, by["contracts"]["by_status"])
for b in br["branches"]:
    for lp in ("/clients", "/opportunities", "/offers", "/orders", "/contracts", "/price-lists", "/templates"):
        rows = req("synth", "%s?branch=%s" % (lp, b["key"])).data()
        check("branch %s has records in %s, and only its own" % (b["key"], lp), bool(rows) and all(x["branch"] == b["key"] for x in rows), rows)
r = req("page1", "/offers/of-0004/versions")
check("page.default = 1: one version and a cursor for the other", len(r.data()) == 1 and r.json["page"]["limit"] == 1 and bool(r.json["page"]["next_cursor"]), r.text[:200])
got, cur = [], None
for _ in range(10):
    r = req("page1", "/price-lists/pl-redimo/items" + (("?cursor=" + cur) if cur else ""))
    got += [x["product_key"] for x in r.data()]
    cur = r.json["page"]["next_cursor"]
    if not cur:
        break
check("page.default = 1: the items of a price list come page after page, each once", got == ["hour", "maintenance", "project-package"], got)
check("the branches answer reports what it masked (nothing here)", req("synth", "/branches").meta()["masking"] == {"dropped_keys": 0, "masked_values": 0})

# ---------------------------------------------------------------- the leaking adapter: the core removes it
FORBID = ["SECRET BODY", "someone@example.org", "owner@example.org", "SK3112000000198742637541", "SECRET-TOKEN-VALUE", "192.0.2.77", "192.0.2.78", "2001:db8::7",
          "Example street 1", "+421 900 123 456", "::", "db8::7.example", "fe80::1.local"]
KEYS = ['"email"', '"contact_email"', '"phone"', '"address"', '"raw_payload"', '"iban"', '"client_ip"', '"token"', '"company_id"']
for name in sorted(shapes.SHAPES):
    if name in ("sales.overview", "sales.branches"):
        continue
    r = req("leak", path_of(name))
    check("leak %s: answered" % name, r.status == 200, r.text[:200])
    found = [k for k in FORBID + KEYS if k in r.text]
    check("leak %s: forbidden keys and unmasked values are gone" % name, not found, found)
    m = r.meta().get("masking", {})
    if name == "sales.dashboard":
        check("leak dashboard: only the aggregate contract is emitted", not shapes.problems(name, r.data()) and "Example" not in r.text)
    else:
        check("leak %s: the core reports what it dropped or masked" % name, m.get("dropped_keys", 0) + m.get("masked_values", 0) > 0, r.meta())
    check("leak %s: the rows are still there" % name, bool(r.data()))
check("leak: the words of a masked text stay", "Example" in req("leak", "/clients").text)
check("leak: the overview answers", req("leak", "/overview").status == 200)

# ---------------------------------------------------------------- an area that waits for its source
r = req("wait", "/orders")
check("waiting area: an empty list that says why", r.status == 200 and r.data() == [] and r.meta().get("reason") == "waiting_for_source" and r.meta().get("source") == "waiting"
      and r.json["page"]["next_cursor"] is None, r.text[:300])
check("waiting area: no single record", req("wait", "/orders/or-0008").status == 404)
check("waiting area: the other areas still answer", req("wait", "/clients").status == 200 and req("wait", "/contracts").status == 200 and req("wait", "/price-lists").status == 200)
wo = {a["area"]: a for a in req("wait", "/overview").data()["areas"]}
check("waiting area: the overview says waiting for the source", wo["orders"]["state"] == "waiting" and wo["orders"]["reason"] == "waiting_for_source" and wo["orders"]["total"] == 0
      and wo["clients"]["state"] == "live", wo["orders"])

# ---------------------------------------------------------------- request budget of the module
codes = [req("limit", "/clients").status for _ in range(7)]
check("requests are limited (5 a minute): 429 after the budget", codes[:5] == [200] * 5 and 429 in codes[5:], codes)
r = req("limit", "/clients")
check("the limit answer says when to come back", r.status == 429 and r.headers.get("retry-after", "").isdigit() and r.code() == "rate_limited", r.text[:200])
check("the health route is not counted against the budget", req("limit", "/health").status == 200)

bodies = "\n".join(ALL)
check("no value of the fixtures that must never leave is in any answer at all", not [v for v in FORBID if v in bodies])
print("sales checks: %d ok, %d failed" % (count["ok"], count["fail"]))
sys.exit(1 if count["fail"] else 0)
