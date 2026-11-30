# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check the email console assets and translations without a live service."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "console/modules/email"
SOURCES = ("gateway", "outbox", "configuration")
GATEWAY_ERRORS = (401, 403, 404, 409, 410, 413, 421, 423, 429)
REASONS = (
    "not_configured", "credential_unavailable", "gateway_unavailable", "invalid_response",
    "identity_mismatch", "mailbox_not_granted", "masking_required", "integrity_conflict",
    "body_limit", "end_of_list", "value_missing", "archive_unverified", "approval_link_missing",
    "outbox_not_configured",
)
STATUSES = (
    "pending_approval", "approved", "rejected", "cancelled", "expired", "sending",
    "sent", "failed", "send_outcome_unknown",
)

RENDER_CHECK = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const catalogue = JSON.parse(readFileSync(process.argv[2], "utf8"));
let definition;
let changed;
globalThis.window = { NexusConsole: { register: (value) => { definition = value; } } };
globalThis.document = { body: { dataset: { nxState: "loading" } } };
globalThis.MutationObserver = class {
  constructor(callback) { changed = callback; }
  observe() {}
  disconnect() {}
};
await import(pathToFileURL(process.argv[1]));
assert.equal(definition, undefined);
document.body.dataset.nxState = "ready";
changed();
assert.equal(definition.id, "email");

function h(tag, attrs, ...children) {
  return { tag, attrs, children, isConnected: true,
    replaceChildren(...items) { this.children = items; },
    append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); },
  };
}
function nodes(node) {
  return typeof node === "object" && node ? [node, ...node.children.flatMap(nodes)] : [];
}
const state = (value, source) => ({ value, source, measured_at: "2026-10-01T08:00:00Z", freshness: "unverified_24h" });
const status = "fixture_unrecognized_status";
let approval = "https://approval.example.org/outbox";
const box = h("div", {});
const ctx = {
  h, has: (key) => Object.hasOwn(catalogue, key),
  t: (key, vars) => catalogue[key].replace(/\{(\w+)\}/g, (_, name) => vars?.[name] ?? ""),
  locale: () => "sk",
  ui: { facts: (rows) => h("dl", {}, ...rows.map(([, value]) => value)) },
  api: async (path) => {
    assert.equal(path, "/email/drafts");
    return { data: {
      drafts: state([{ status: state(status, "email.outbox") }], "email.outbox"),
      approval_url: state(approval, "email.configuration"),
    } };
  },
};
await definition.views.drafts.render(box, ctx);
const visible = nodes(box);
assert.ok(visible.some((node) => node.attrs?.title === status && node.attrs.text === catalogue["email.other_data"]));
assert.ok(visible.every((node) => !String(node.attrs?.text).includes(status)));
assert.ok(visible.some((node) => node.tag === "a" && node.attrs.href === approval));
approval = "javascript:fixture";
await definition.views.drafts.render(box, ctx);
assert.ok(nodes(box).every((node) => node.tag !== "a"));
"""


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class EmailConsoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = read_json(MODULE / "module.json")
        cls.catalogues = {locale: read_json(MODULE / "i18n" / (locale + ".json"))
                          for locale in ("sk", "cs", "en")}
        cls.script = (MODULE / "static/email.js").read_text(encoding="utf-8")

    def test_console_loads_module(self):
        config = read_json(ROOT / "deploy/templates/console.example.json")
        config["modules"] = ["email"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "console.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "console/nexus_console.py"),
                                     "--config", str(path), "--check"],
                                    capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_catalogues_cover_script_and_manifest(self):
        expected = set(self.catalogues["sk"])
        used = set(re.findall(r"""['\"](email\.[a-z0-9_.]+)['\"]""", self.script))
        used = {key for key in used if not key.endswith(".")}
        used.add(self.manifest["title_key"])
        used.update(view["title_key"] for view in self.manifest["views"])
        used.update("email.source." + source for source in SOURCES)
        used.update("email.reason.email_" + reason for reason in REASONS)
        used.update("email.reason.email_gateway_%d" % status for status in GATEWAY_ERRORS)
        used.update("email.status." + status for status in STATUSES)
        for locale, catalogue in self.catalogues.items():
            with self.subTest(locale=locale):
                self.assertEqual(set(catalogue), expected)
                self.assertFalse(used - set(catalogue))
                self.assertTrue(all(key.startswith("email.") for key in catalogue))
                self.assertTrue(all(isinstance(text, str) and text.strip() for text in catalogue.values()))

    def test_script_uses_inert_dom_and_console_transport(self):
        self.assertNotRegex(self.script, r"\b(?:innerHTML|outerHTML|insertAdjacentHTML)\b|document\.write\b")
        self.assertNotRegex(self.script, r"\b(?:eval|Function|fetch)\s*\(|\b(?:XMLHttpRequest|WebSocket|sendBeacon)\b")
        self.assertNotRegex(self.script, r"\.style\b|[\"']style[\"']\s*:")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_node_syntax(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "email.mjs"
            path.write_text(self.script, encoding="utf-8")
            result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_registration_and_draft_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "email.mjs"
            path.write_text(self.script, encoding="utf-8")
            result = subprocess.run(["node", "--input-type=module", "--eval", RENDER_CHECK, str(path),
                                     str(MODULE / "i18n/sk.json")], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
