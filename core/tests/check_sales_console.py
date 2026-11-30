#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Static checks of the console module sales: the three catalogues carry the same keys and the same placeholders, every key starts with the module
name, every catalogue key the page script names exists, the filters of the page script equal the filters of the routes, every state, kind, reason
and area state has a text in every language, and the files of module.json exist. Prints one line per check; exit code 1 on any failure.
Usage: check_sales_console.py <repository root>"""
import json
import os
import re
import sys

ROOT = sys.argv[1]
MOD = os.path.join(ROOT, "console", "modules", "sales")
sys.path.insert(0, os.path.join(ROOT, "core"))
from modules.sales import _routes, base

bad = 0


def check(name, cond, detail=""):
    global bad
    print("%s %s%s" % ("OK  " if cond else "FAIL", name, "" if cond else " :: " + str(detail)[:300]))
    bad += 0 if cond else 1


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


cat = {l: json.load(open(os.path.join(MOD, "i18n", l + ".json"), encoding="utf-8")) for l in ("sk", "cs", "en")}
check("the three catalogues have the same keys", set(cat["sk"]) == set(cat["cs"]) == set(cat["en"]), set(cat["sk"]) ^ set(cat["en"]))
check("every key starts with the module name", all(k.startswith("sales.") for k in cat["sk"]))
check("no catalogue text is empty", all(v.strip() for l in cat.values() for v in l.values()))
ph = lambda s: sorted(re.findall(r"\{(\w+)\}", s))
check("every text has the same placeholders in every language", all(ph(cat["sk"][k]) == ph(cat["cs"][k]) == ph(cat["en"][k]) for k in cat["sk"]),
      [k for k in cat["sk"] if not ph(cat["sk"][k]) == ph(cat["cs"][k]) == ph(cat["en"][k])])
check("both archive notes carry the date placeholder", all(ph(cat[l][k]) == ["date"] for l in cat for k in ("sales.archive_note", "sales.archive_note_ceo")))
check("only the notes of a decision of the CEO name the CEO", all("CEO" not in cat[l][k] for l in cat for k in ("sales.archive_note", "sales.archive_note_undated"))
      and all("CEO" in cat[l][k] for l in cat for k in ("sales.archive_note_ceo", "sales.archive_note_ceo_undated")))
src = read("console", "modules", "sales", "static", "sales.js")
used = set(re.findall(r"""["'](sales\.[a-z0-9_.]+)["']""", src))
used |= {"sales.col." + m for m in re.findall(r"""\["[a-z_0-9]+", "([a-z_0-9]+)", "[a-z$]{1,2}(?::[a-z]+)?"\]""", src)}
missing = sorted(k for k in used if not k.endswith(".") and k not in cat["sk"])
check("every catalogue key the script names exists", not missing, missing)

route_params = {spec[0]: spec[6] for spec in _routes.SPEC}


def route_list(name, param):
    kind = route_params.get(name, {}).get(param, ("", ""))[0]
    return kind[len("list:"):].split("|") if kind.startswith("list:") else None


# the groups of codes shown through codeText(group, value) and the filters the page script offers
GROUPS = {"client": ("sales.clients", "status"), "opp": ("sales.opportunities", "status"), "offer": ("sales.offers", "status"), "order": ("sales.orders", "status"),
          "contract": ("sales.contracts", "status"), "kind": ("sales.clients", "kind"), "ckind": ("sales.contracts", "kind"), "tkind": ("sales.templates", "kind")}
for group, (route, param) in GROUPS.items():
    vals = route_list(route, param)
    check("route filter found for %s" % group, bool(vals), route)
    if not vals:
        continue
    absent = [c for c in vals if "sales.code.%s.%s" % (group, c) not in cat["sk"]]
    check("every %s code of the routes has a text" % group, not absent, absent)
    block = {"status": "STATUS", "kind": "KINDS"}[param]
    m = re.search(r"const %s = \{(.*?)\n\};" % block, src, re.S)
    js = {k: re.findall(r'"([a-z_]+)"', v) for k, v in re.findall(r"(\w+): \[([^\]]*)\]", m.group(1))} if m else {}
    check("the %s filter of the page script equals the filter of the route" % group, js.get(group) == vals, (js.get(group), vals))

base_src = read("core", "modules", "sales", "base.py")
states = re.search(r"AREA_STATES = \(([^)]*)\)", base_src)
states = re.findall(r'"([a-z_]+)"', states.group(1)) + ["unconfigured"] if states else []
check("archive is a state of an area", "archive" in states, states)
check("every state of an area has a text", all("sales.code.state." + s in cat["sk"] for s in states), states)
check("every dashboard status has a text", all("sales.code.state." + s in cat["sk"] for s in base.DASHBOARD_STATES))
check("every dashboard alert has a text", all("sales.alert." + code in cat["sk"] for code in base.DASHBOARD_ALERTS))
reasons = re.findall(r'"([a-z_]+)"', re.search(r"REASONS = frozenset\(\((.*?)\)\)", base_src, re.S).group(1)) + ["unspecified"]
check("every reason has a text", all("sales.reason." + r in cat["sk"] for r in reasons), reasons)
areas = re.findall(r'^    "([a-z]+)": \(', base_src, re.M)
check("every area has a name", bool(areas) and all("sales.area." + a in cat["sk"] for a in areas), areas)
stops = re.findall(r'"([a-z_]+)"', re.search(r"STOP_REASONS = frozenset\(\((.*?)\)\)", base_src, re.S).group(1))
check("the page script names the reason of the stop that names the CEO, and the adapters may report it", "ceo_decision" in stops and 'stop_reason === "ceo_decision"' in src, stops)

mj = json.load(open(os.path.join(MOD, "module.json"), encoding="utf-8"))
check("module.json: id equals the folder, files exist", mj["id"] == "sales" and all(os.path.isfile(os.path.join(MOD, "static", f)) for f in mj["scripts"] + mj["styles"]))
check("module.json: view titles exist in the catalogue", all(v["title_key"] in cat["sk"] for v in mj["views"]) and mj["title_key"] in cat["sk"])
check("module.json: the API prefix is the module's", mj["api_prefixes"] == ["/api/v1/sales"])
check("the page script has no innerHTML, eval or inline handler", not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|document\.write", src))
check("the page script makes no request but through ctx.api", not re.search(r"\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket", src))
check("the page script has no fixed date and names no source or decision", not re.search(r"\b20[0-9]{2}-[0-9]{2}-[0-9]{2}\b|[Ss]cout|(?<!ceo_)decision", src))
check("the opportunities show skills and never an agent, a summary or an external id", "skills" in src and not re.search(r"assigned_agent|summary|raw_payload|external_id", src))
css = read("console", "modules", "sales", "static", "sales.css")
check("the style sheet takes colours only from the theme tokens", not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", css))
print("console module checks failed: %d" % bad)
sys.exit(1 if bad else 0)
