#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""N2 2001327: no console catalog (console-??.json) repeats a key. A repeated key silently overrides the earlier
translation (JSON keeps the last value), e.g. "Zavrieť" became "Close" in de. --mutant re-adds such a duplicate to a
temporary copy and must be caught. Run: python3 -B tools/check_console_catalog_keys.py [--mutant]"""
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1] / "foundation"


def duplicates(text):
    seen, dup = set(), []
    def hook(pairs):
        for key, _ in pairs:
            (dup.append(key) if key in seen else seen.add(key))
        return dict(pairs)
    json.loads(text, object_pairs_hook=hook)
    return dup


def check(folder):
    bad = {}
    catalogs = sorted(folder.glob("console-??.json"))
    assert len(catalogs) == 11, [c.name for c in catalogs]
    for cat in catalogs:
        dup = duplicates(cat.read_text(encoding="utf-8"))
        if dup:
            bad[cat.name] = dup
    return bad


if __name__ == "__main__":
    if "--mutant" in sys.argv:
        with tempfile.TemporaryDirectory() as tmp:
            for cat in ROOT.glob("console-??.json"):
                text = cat.read_text(encoding="utf-8")
                if cat.name == "console-de.json":
                    text = text[:-2] + ',\n  "Zavrieť": "Close"\n}'
                Path(tmp, cat.name).write_text(text, encoding="utf-8")
            bad = check(Path(tmp))
            assert bad == {"console-de.json": ["Zavrieť"]}, bad
            print("MUTANT CAUGHT", bad)
    else:
        bad = check(ROOT)
        assert not bad, bad
        de = json.loads((ROOT / "console-de.json").read_text(encoding="utf-8"))
        assert de["Zavrieť"] == "Schließen", de["Zavrieť"]
        print("ok: 11 catalogs, no repeated key; de Zavrieť =", de["Zavrieť"])
