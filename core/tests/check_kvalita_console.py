# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check the quality module's console contract without starting the console."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
CONSOLE = ROOT / "console"
MODULE = CONSOLE / "modules/kvalita"
LOCALES = ("sk", "cs", "en")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class KvalitaConsoleTest(unittest.TestCase):
    def setUp(self):
        self.manifest = read(MODULE / "module.json")
        self.catalogs = {locale: read(MODULE / "i18n" / (locale + ".json")) for locale in LOCALES}
        self.script = (MODULE / "static/kvalita.js").read_text(encoding="utf-8")

    def test_catalogues_have_the_same_nonempty_keys_and_cover_all_views(self):
        module_keys = set(self.catalogs["sk"])
        self.assertTrue(all(key.startswith("kvalita.") for key in module_keys))
        for locale, catalog in self.catalogs.items():
            with self.subTest(locale=locale):
                self.assertEqual(set(catalog), module_keys)
                self.assertTrue(all(isinstance(text, str) and text.strip() for text in catalog.values()))
                shared = read(CONSOLE / "i18n" / (locale + ".json"))
                literals = set(re.findall(r"""\b(?:t|error)\(["']([a-z]+\.[a-z_.]+)["']""", self.script))
                self.assertFalse(literals - (module_keys | shared.keys()))
                self.assertTrue(set(shared).isdisjoint(module_keys))
        self.assertEqual(self.manifest["id"], "kvalita")
        self.assertEqual(self.manifest["api_prefixes"], ["/api/v1/kvalita"])
        self.assertEqual({view["id"] for view in self.manifest["views"]}, {"quality", "rules"})
        for view in self.manifest["views"]:
            self.assertIn(view["title_key"], module_keys)
            self.assertEqual(view["milestone"], "M1")
        self.assertIn(self.manifest["title_key"], module_keys)
        for path in self.manifest.get("scripts", []) + self.manifest.get("styles", []):
            self.assertTrue((MODULE / "static" / path).is_file())

    def test_dynamic_catalogue_keys_for_sections_fields_and_filters(self):
        keys = set(self.catalogs["sk"])
        groups = {
            "area": ("kpis", "nonconformities", "risks", "audits", "reviews", "rules"),
            "detail": ("risks", "rules", "unavailable"),
            "field": (
                "title", "details", "value", "target", "unit", "status", "owner", "due_date",
                "risk_key", "rule_key", "level", "date", "effective_date", "content",
            ),
            "filter": ("label", "all_owner", "all_status"),
            "source.kvalita": (
                "kpis", "measurements", "nonconformities", "risks", "audits", "reviews", "rules", "synthetic",
            ),
            "reason": (
                "waiting_for_source", "source_unavailable", "not_recorded", "not_verified",
                "not_measured", "not_linked", "redacted", "not_configured", "invalid_value",
            ),
            "code.status": (
                "open", "in_progress", "closed", "active", "superseded", "planned",
                "completed", "monitoring", "mitigating",
            ),
            "code.level": ("low", "medium", "high", "critical"),
            "code.unit": ("percent", "count", "hours", "days"),
        }
        for prefix, fields in groups.items():
            self.assertFalse({f"kvalita.{prefix}.{field}" for field in fields} - keys)
        self.assertEqual(self.catalogs["sk"]["kvalita.other"], "iný údaj")

    def test_read_only_page_and_script_syntax(self):
        self.assertNotRegex(self.script, r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|eval|XMLHttpRequest|fetch|sendBeacon|WebSocket)\b")
        self.assertNotRegex(self.script, r"\bstyle\s*:")
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "kvalita.mjs"
            script.write_text(self.script, encoding="utf-8")
            subprocess.run([node, "--check", str(script)], check=True)

    def test_configuration_loads_enabled_module(self):
        cfg = read(ROOT / "deploy/templates/console.example.json")
        cfg["modules"] = ["kvalita"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "console.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            subprocess.run(
                [sys.executable, "-I", "-B", str(CONSOLE / "nexus_console.py"), "--config", str(path), "--check"],
                check=True,
            )


if __name__ == "__main__":
    unittest.main()
