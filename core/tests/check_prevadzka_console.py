# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check registration, catalogues and rendering of the read-only console module."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "console/modules/prevadzka"
SCRIPT = MODULE / "static/prevadzka.js"
LOCALES = ("sk", "cs", "en")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class PrevadzkaConsoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = read_json(MODULE / "module.json")
        cls.catalogues = {locale: read_json(MODULE / "i18n" / (locale + ".json"))
                          for locale in LOCALES}
        cls.source = SCRIPT.read_text(encoding="utf-8")

    def test_console_loads_enabled_module(self):
        config = read_json(ROOT / "deploy/templates/console.example.json")
        config["modules"] = ["prevadzka"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "console.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = subprocess.run([sys.executable, "-I", "-B", "console/nexus_console.py",
                                     "--config", str(path), "--check"],
                                    cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_manifest_views_and_proxy_prefix(self):
        self.assertEqual(self.manifest["id"], "prevadzka")
        self.assertEqual(self.manifest["scripts"], [SCRIPT.name])
        self.assertEqual(self.manifest.get("styles", []), [])
        self.assertEqual(self.manifest["api_prefixes"], ["/api/v1/prevadzka"])
        self.assertEqual({view["id"]: view["milestone"] for view in self.manifest["views"]},
                         {"operations": "M1", "security": "M1"})

    def test_catalogue_coverage_and_placeholders(self):
        base = self.catalogues["sk"]
        required = set(re.findall(r'''["'](prevadzka\.[a-z0-9_.]*[a-z0-9_])["']''', self.source))
        required.add(self.manifest["title_key"])
        required.update(view["title_key"] for view in self.manifest["views"])
        self.assertTrue(all(key.startswith("prevadzka.") for key in base))
        for locale, names in self.catalogues.items():
            with self.subTest(locale=locale):
                self.assertEqual(names.keys(), base.keys())
                self.assertFalse(required - names.keys())
                for key, value in names.items():
                    self.assertIsInstance(value, str, key)
                    self.assertTrue(value.strip(), key)
                    self.assertCountEqual(re.findall(r"\{(\w+)\}", value),
                                          re.findall(r"\{(\w+)\}", base[key]), key)

    def test_scripts_respect_console_boundaries(self):
        self.assertNotRegex(self.source, r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|eval|Function)\b|document\.write")
        self.assertNotRegex(self.source, r"\b(?:fetch|XMLHttpRequest|sendBeacon|WebSocket)\b")
        self.assertNotRegex(self.source, r"\bstyle\s*:|\.style\b|\bsetAttribute\s*\(\s*['\"]style['\"]")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_page_script_syntax(self):
        self.run_node("--check", str(SCRIPT))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_rendering(self):
        self.run_node(str(Path(__file__).with_name("smoke_prevadzka_view.mjs").resolve()))

    def run_node(self, *args):
        result = subprocess.run(["node", *args], cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
