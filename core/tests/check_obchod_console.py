#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Static checks of the console module obchod: the three catalogues carry the same keys, every key starts with the module name, every
catalogue key the page script names exists, and the files of module.json exist. Prints one line per check; exit code 1 on any failure.
Usage: check_obchod_console.py <repository root>"""
import json
import os
import re
import sys

ROOT = sys.argv[1]
MOD = os.path.join(ROOT, "console", "modules", "obchod")
bad = 0


def check(name, cond, detail=""):
    global bad
    print("%s %s%s" % ("OK  " if cond else "FAIL", name, "" if cond else " :: " + str(detail)[:300]))
    bad += 0 if cond else 1


cat = {l: json.load(open(os.path.join(MOD, "i18n", l + ".json"), encoding="utf-8")) for l in ("sk", "cs", "en")}
check("the three catalogues have the same keys", set(cat["sk"]) == set(cat["cs"]) == set(cat["en"]), set(cat["sk"]) ^ set(cat["en"]))
check("every key starts with the module name", all(k.startswith("obchod.") for k in cat["sk"]))
check("no catalogue text is empty", all(v.strip() for l in cat.values() for v in l.values()))
alert_codes = (
    "invoices_overdue",
    "turnover_near_limit",
    "turnover_over_limit",
    "deadline_overdue",
    "deadline_soon",
    "parameter_unverified",
    "bank_statement_stale",
    "source_waiting",
)
dashboard_keys = [f"obchod.dashboard.alert.{code}" for code in alert_codes]
dashboard_keys += [f"obchod.dashboard.severity.{severity}" for severity in ("info", "warning", "critical")]
missing_dashboard_texts = [
    f"{language}: {key}"
    for language, catalogue in cat.items()
    for key in dashboard_keys
    if not catalogue.get(key, "").strip()
]
check("dashboard alert codes and severities have text in all three catalogues", not missing_dashboard_texts, missing_dashboard_texts)
src = open(os.path.join(MOD, "static", "obchod.js"), encoding="utf-8").read()
used = set(re.findall(r"""["'](obchod\.[a-z0-9_.]+)["']""", src))
used |= {"obchod.col." + m for m in re.findall(r"""\["[a-z_0-9]+", "([a-z_0-9]+)", "[a-z$]{1,2}(?::[a-z]+)?"\]""", src)}
missing = sorted(k for k in used if not k.endswith(".") and k not in cat["sk"])
check("every catalogue key the script names exists", not missing, missing)
mj = json.load(open(os.path.join(MOD, "module.json"), encoding="utf-8"))
check("module.json: id equals the folder, files exist", mj["id"] == "obchod" and all(os.path.isfile(os.path.join(MOD, "static", f)) for f in mj["scripts"] + mj["styles"]))
check("module.json: view titles exist in the catalogue", all(v["title_key"] in cat["sk"] for v in mj["views"]) and mj["title_key"] in cat["sk"])
check("the page script has no innerHTML, eval or inline handler", not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|document\.write", src))
check("the page script makes no request but through ctx.api", not re.search(r"\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket", src))
print("console module checks failed: %d" % bad)
sys.exit(1 if bad else 0)
