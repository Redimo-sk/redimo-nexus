#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""HTTP checks of the module obchod, called by run_obchod_test.sh. One line per check (OK/FAIL).
Usage: test_obchod_api.py <work folder> <container name> <core folder>
Instances: synth (synthetic adapter), leak (synthetic adapter that returns forbidden keys on purpose), limit (5 requests a minute)."""
import http.client
import importlib.util
import json
import os
import re
import subprocess
import sys

WORK, NAME, CORE = sys.argv[1], sys.argv[2], sys.argv[3]
P = json.load(open(os.path.join(WORK, "ports.json"), encoding="utf-8"))
T = json.load(open(os.path.join(WORK, "tokens.json"), encoding="utf-8"))
API = "/api/v1"
count = {"ok": 0, "fail": 0}
ALL = []

spec = importlib.util.spec_from_file_location("shapes", os.path.join(CORE, "modules", "obchod", "shapes.py"))
shapes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shapes)


def check(name, cond, detail=""):
    count["ok" if cond else "fail"] += 1
    print("%s %s%s" % ("OK  " if cond else "FAIL", name, "" if cond else " :: " + str(detail)[:400]))


def sql(q):
    r = subprocess.run(["docker", "exec", NAME, "mariadb", "-N", "-B", "-e", q], capture_output=True, text=True, timeout=60)
    return r.stdout.strip() + r.stderr.strip()


def sql_as_core(q):
    r = subprocess.run(["docker", "exec", "-u", "nexus_core", NAME, "mariadb", "-N", "-B", "-e", q], capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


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
    if not path.startswith(("/obchod", "/health")):
        path = "/obchod" + path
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


def cnt(path):
    r = req("real", path)
    return len(r.data()) if r.status == 200 else "%s:%s" % (r.status, r.code())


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
OA = json.load(open(os.path.join(WORK, "openapi-business.json"), encoding="utf-8"))
BIZ = {}
for tmpl, item in OA["paths"].items():
    op = item["get"]
    if op["operationId"] in shapes.SHAPES:
        BIZ[op["operationId"]] = tmpl
check("the OpenAPI description names every route of the contract", sorted(BIZ) == sorted(shapes.SHAPES), set(shapes.SHAPES) ^ set(BIZ))

SAMPLE = {"obchod.matter": "/accounting/matters/1", "obchod.payment": "/service-payments/1", "obchod.invoice": "/invoices/peppol:1", "obchod.client_project": "/client-projects/%s",
          "obchod.client_project_releases": "/client-projects/%s/releases", "obchod.mail_draft": "/mail/drafts/1"}


def path_of(name, key):
    t = BIZ[name]
    if name in ("obchod.matter", "obchod.payment", "obchod.mail_draft"):
        return re.sub(r"\{id\}", "1", t)
    if name == "obchod.invoice":
        return t.replace("{key}", "peppol:1")
    if "{key}" in t:
        return t.replace("{key}", key)
    return t


# ---------------------------------------------------------------- synthetic instance: contract, access, paging, masking
for name in sorted(shapes.SHAPES):
    p = path_of(name, "example-client")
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
    check("synth %s: no token = 401, no role = 403, POST = 405" % name,
          (req("synth", p, token=None).status, req("synth", p, token="norole").status, req("synth", p, method="POST").status) == (401, 403, 405))

r = req("synth", "/service-payments?limit=7")
check("page size is honoured", len(r.data()) == 7 and r.json["page"]["limit"] == 7 and r.json["page"]["next_cursor"], r.text[:200])
whole = collect("synth", "/service-payments", 7)
ids = [x["id"] for x in whole or []]
check("a paged read returns every record once, newest first", whole is not None and len(ids) == 40 and len(set(ids)) == 40 and ids == sorted(ids, reverse=True), ids[:10])
r = req("synth", "/service-payments?limit=150")
check("the business page size is capped (100)", r.status == 200 and r.json["page"]["limit"] == 100, r.text[:200])
cur = req("synth", "/service-payments?limit=2").json["page"]["next_cursor"]
check("a cursor of another list is refused", req("synth", "/paid-services?cursor=" + cur).status == 400)
for bad in ("/service-payments?from=2026-13-40", "/service-payments?from=2026-11-20&to=2026-11-01", "/service-payments?nonsense=1", "/service-payments?review=bad",
            "/accounting/turnover?year=1999", "/invoices?source=other"):
    check("bad parameter is a 400: %s" % bad, req("synth", bad).status == 400)
for nf in ("/accounting/matters/99999", "/service-payments/99999", "/invoices/peppol:99999", "/invoices/other:1", "/mail/drafts/99999", "/client-projects/unknown",
           "/client-projects/unknown/releases"):
    check("unknown record is a 404: %s" % nf, req("synth", nf).status == 404)
txt = req("synth", "/accounting/matters").text
check("free text is masked (an e-mail address in a next step)", "advisor@example.org" not in txt and "[email]" in txt)
check("our own address is shown unchanged when the adapter vouches for it", "mailbox@example.org" in req("synth", "/mail/queue").text)
check("a counterparty is shortened in the list and whole in the detail", "Example Counterparty 1" not in req("synth", "/invoices").text
      and "Example Counterparty 1" in req("synth", "/invoices/peppol:1").text)

# ---------------------------------------------------------------- the leaking adapter: the core removes it
for path in ("/accounting/matters", "/service-payments", "/mail/queue"):
    r = req("leak", path)
    check("leak %s: answered" % path, r.status == 200, r.text[:200])
    forbidden = [k for k in ("body_text", "to_json", "SECRET BODY", "someone@example.org", "SK3112000000198742637541", '"account"', "192.0.2.77", "192.0.2.78", "2001:db8::7") if k in r.text]
    check("leak %s: forbidden keys and unmasked values are gone" % path, not forbidden, forbidden)
    check("leak %s: the core reports what it dropped or masked" % path, r.meta()["masking"]["dropped_keys"] + r.meta()["masking"]["masked_values"] > 0, r.meta())

# ---------------------------------------------------------------- an area that waits for its source
r = req("wait", "/invoices")
check("waiting area: an empty list that says why", r.status == 200 and r.data() == [] and r.meta().get("reason") == "waiting_for_source" and r.json["page"]["next_cursor"] is None, r.text[:300])
check("waiting area: no single record", req("wait", "/invoices/peppol:1").status == 404)
check("waiting area: the other areas still answer", req("wait", "/accounting/summary").status == 200 and req("wait", "/mail/queue").status == 200)

# ---------------------------------------------------------------- rate limit of the business modules
codes = [req("limit", "/accounting/summary").status for _ in range(7)]
check("business requests are limited (5 a minute): 429 after the budget", codes[:5] == [200] * 5 and 429 in codes[5:], codes)
r = req("limit", "/accounting/summary")
check("the limit answer says when to come back", r.status == 429 and r.headers.get("retry-after", "").isdigit() and r.code() == "rate_limited", r.text[:200])
check("the health route is not counted against the business budget", req("limit", "/health").status == 200)

bodies = "\n".join(ALL)
check("no business secret of the fixtures in any answer at all", not [v for v in ("SECRET BODY", "TAX-SECRET", "TESTBANK-8300", "mailbox-secret") if v in bodies])
print("obchod checks: %d ok, %d failed" % (count["ok"], count["fail"]))
sys.exit(1 if count["fail"] else 0)
