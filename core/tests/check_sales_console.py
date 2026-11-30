#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Static checks of the Sales library used by Obchod: catalogues and archive notes, table labels, filters against the API,
module assets and safe DOM/API usage. Prints one line per check; exit code 1 on any failure.
Usage: check_sales_console.py <repository root>"""
import json
import os
import re
import sys

ROOT = sys.argv[1]
MOD = os.path.join(ROOT, "console", "modules", "sales")
sys.path.insert(0, os.path.join(ROOT, "core"))
from modules.sales import base
from modules.sales.routes import STATUS_OF

bad = 0


def check(name, cond, detail=""):
    global bad
    print("%s %s%s" % ("OK  " if cond else "FAIL", name, "" if cond else " :: " + str(detail)[:300]))
    bad += 0 if cond else 1


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


cat = {l: json.load(open(os.path.join(MOD, "i18n", l + ".json"), encoding="utf-8")) for l in ("sk", "cs", "en")}
keys = set.intersection(*(set(messages) for messages in cat.values()))
check("the three catalogues have the same keys", all(set(messages) == keys for messages in cat.values()),
      {lang: sorted(set(messages) - keys) for lang, messages in cat.items()})
check("every key starts with the module name", all(k.startswith("sales.") for messages in cat.values() for k in messages))
check("no catalogue text is empty", all(v.strip() for l in cat.values() for v in l.values()))


def placeholders(text):
    return sorted(re.findall(r"\{(\w+)\}", text))


different = sorted(k for k in keys if not placeholders(cat["sk"][k]) == placeholders(cat["cs"][k]) == placeholders(cat["en"][k]))
check("every text has the same placeholders in every language", not different, different)
archive_keys = {"sales.archive_note", "sales.archive_note_ceo", "sales.archive_note_undated", "sales.archive_note_ceo_undated"}
check("all four archive notes exist in every catalogue", archive_keys <= keys, sorted(archive_keys - keys))
check("the archive notes with a date require exactly that placeholder",
      all(placeholders(messages.get(k, "")) == ([] if k.endswith("_undated") else ["date"])
          for messages in cat.values() for k in archive_keys))
check("only the notes of a decision of the CEO name the CEO",
      all(("CEO" in messages.get(k, "")) == ("_ceo" in k) for messages in cat.values() for k in archive_keys))

src = read("console", "modules", "sales", "static", "sales.js")
used = set(re.findall(r"""["'](sales\.[a-z0-9_.-]+)["']""", src))
columns = re.findall(r'\[(?:"[a-z0-9_]+"|null), "([a-z0-9_]+)"(?:, "(?:[a-z]+|code:[a-z]+)")?\]', src)
check("record table columns are found", bool(columns))
used |= {"sales.col." + name for name in columns}
used |= {"sales.filter." + name for name in re.findall(r'\bselect\("([a-z_]+)"', src)}
missing = sorted(k for k in used if not k.endswith(".") and k not in keys)
check("every catalogue key the script names exists", not missing, missing)

status_block = re.search(r"const STATUS = \{(.*?)\n\};", src, re.S)
filters = {k: tuple(re.findall(r'"([a-z_]+)"', v)) for k, v in re.findall(r"(\w+): \[([^\]]*)\]", status_block.group(1))} if status_block else {}
check("the page script declares filters for offers and orders", set(filters) == {"offer", "order"}, sorted(filters))
for group, area in (("offer", "offers"), ("order", "orders")):
    vals = STATUS_OF.get(area, ())
    check("route filter found for %s" % group, bool(vals), area)
    check("the %s filter of the page script equals the filter of the route" % group, filters.get(group) == vals, (filters.get(group), vals))
    required = {"sales.action." + group} | {"sales.code.%s.%s" % (group, value) for value in vals}
    check("every %s status and its detail action have a text" % group, required <= keys, sorted(required - keys))

check("archive is a state of an area", "archive" in base.AREA_STATES, base.AREA_STATES)
reasons = {"sales.reason." + reason for reason in base.REASONS | {"unspecified"}}
check("every reason has a text", reasons <= keys, sorted(reasons - keys))
areas = {"sales.area." + area for area in base.MODULES}
check("every area has a name", bool(areas) and areas <= keys, sorted(areas - keys))
check("the archive helper uses the stop reason the adapters may report",
      "ceo_decision" in base.STOP_REASONS and 'stop_reason === "ceo_decision"' in src, base.STOP_REASONS)
obchod = read("console", "modules", "obchod", "static", "obchod.js")
check("the Obchod overview calls the Sales archive helper",
      "export function salesArchiveNotes(" in src and bool(re.search(r"\bsalesArchiveNotes\(", obchod)))

mj = json.load(open(os.path.join(MOD, "module.json"), encoding="utf-8"))
check("module.json: id equals the folder, files exist", mj["id"] == "sales" and all(os.path.isfile(os.path.join(MOD, "static", f)) for f in mj["scripts"] + mj["styles"]))
check("module.json: Sales is a library with a translated title and without standalone views or scripts",
      mj["title_key"] in keys and mj["views"] == [] and mj["scripts"] == [])
check("module.json: the API prefix is the module's", mj["api_prefixes"] == ["/api/v1/sales"])
check("the page script has no HTML parsing or code evaluation", not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|document\.write", src))
check("the page script makes no request but through ctx.api", not re.search(r"\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket", src))
check("the page script has no fixed date and names no source or decision", not re.search(r"\b20[0-9]{2}-[0-9]{2}-[0-9]{2}\b|[Ss]cout|(?<!ceo_)decision", src))
check("the page script mentions no agent, summary, raw payload or external id", not re.search(r"assigned_agent|summary|raw_payload|external_id", src))
css = read("console", "modules", "sales", "static", "sales.css")
check("the style sheet takes colours only from the theme tokens", not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", css))
print("console module checks failed: %d" % bad)
sys.exit(1 if bad else 0)
