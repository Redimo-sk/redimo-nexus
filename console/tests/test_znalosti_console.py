# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Znalosti catalogue, console loader and read-only page checks without a server."""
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
MODULE = CONSOLE / "modules" / "znalosti"
SCRIPT = MODULE / "static" / "znalosti.js"
LOCALES = ("sk", "cs", "en")
NODE = shutil.which("node")


INTERACTION_CHECK = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {script, cat, view, labels} = JSON.parse(fs.readFileSync(0, "utf8"));

const document = {activeElement: null};
class Element {
  constructor(tag, attrs = {}, children = []) {
    this.tag = tag;
    this.attrs = attrs || {};
    this.children = [];
    this.value = this.attrs.value || "";
    this.disabled = Boolean(this.attrs.disabled);
    this.hidden = Boolean(this.attrs.hidden);
    this.append(this.attrs.text, ...children);
  }
  append(...children) {
    for (const child of children.flat()) {
      if (child === undefined || child === null || child === false) continue;
      if (child instanceof Element) child.parent = this;
      this.children.push(child);
    }
  }
  replaceChildren(...children) {
    for (const child of this.children) if (child instanceof Element) child.parent = null;
    this.children = [];
    this.append(...children);
  }
  set textContent(text) { this.replaceChildren(text); }
  get textContent() { return this.children.map((c) => c instanceof Element ? c.textContent : String(c)).join(""); }
  get isConnected() { return Boolean(this.root || this.parent?.isConnected); }
  getAttribute(key) { return this.attrs[key] ?? null; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  focus() { document.activeElement = this; }
  contains(node) { return node === this || this.children.some((c) => c instanceof Element && c.contains(node)); }
}
const h = (tag, attrs, ...children) => new Element(tag, attrs, children);
const all = (node) => [node, ...node.children.filter((c) => c instanceof Element).flatMap(all)];
const marker = (root, name) => all(root).find((node) => node.getAttribute("data-znalosti") === name);
const t = (key, vars = {}) => {
  assert.equal(typeof cat[key], "string", `Missing text ${key}`);
  return cat[key].replace(/\{(\w+)\}/g, (m, k) => vars[k] ?? m);
};
const fmt = {num: (v) => String(v), date: (v) => v, time: (v) => v};
const ui = {
  facts: (rows) => h("dl", {}, rows.map(([label, value]) => h("div", {}, t(label), value))),
  timeEl: (v) => h("time", {datetime: v, text: v}),
  glyph: (_, label) => h("span", {text: label}),
  empty: (key, vars) => h("p", {text: t(key, vars)}),
};

const source = "znalosti.records";
const measured_at = "2026-02-10T09:30:00Z";
const state = (value, freshness = "fresh", reason = null) => ({
  value, source, measured_at: value === null ? null : measured_at, freshness, reason,
});
const date = "2026-01-02";
const title = "Ukážkový záznam <test>";
const row = {
  id: state("47"), title: state(title, "unverified_24h"), tags: state(["guide", "unlisted-tag"]),
  date: state(date, "stale"), author: state("unlisted-agent"),
};
let waiting = false;
const requests = [];
async function api(path) {
  const url = new URL(path, "https://example.org");
  requests.push(url);
  if (url.pathname === "/znalosti/records") return {
    data: waiting ? [] : [row],
    page: {limit: 50, next_cursor: waiting || url.searchParams.has("cursor") ? null : "test-page-2"},
    meta: {znalosti: {records: waiting ? state(null, "unknown", "no_source") : state(true)}},
  };
  if (url.pathname === "/znalosti/records/47") return {data: {
    ...row, author: state(null, "unknown", "not_available"),
    content: {...state("Maskovaný obsah <test>"), source: "znalosti.synthetic"},
  }};
  if (url.pathname === "/znalosti/overview") return {data: {
    tags: state([{tag: state("guide"), count: state(1)}]),
    dates: state([{date: state(date), count: state(1)}]),
    tags_truncated: state(false), dates_truncated: state(false),
  }};
  assert.fail(`Unexpected API path ${path}`);
}

const ctx = {api, t, has: (key) => Object.hasOwn(cat, key), h, ui, fmt, locale: () => "sk", announce: () => {}};
let def;
vm.runInNewContext(script, {window: {NexusConsole: {register: (module) => { def = module; }}}, document, URLSearchParams});
assert.equal(def.id, "znalosti");
const box = h("div");
box.root = true;
const last = () => requests.at(-1);

async function interact(name, type = "click") {
  const node = marker(box, name);
  assert.ok(node, `Missing control ${name}`);
  assert.ok(!node.disabled && !node.hidden, `Control ${name} is unavailable`);
  const listener = node.attrs["on" + type];
  assert.equal(typeof listener, "function", `Control ${name} has no ${type} action`);
  let prevented = false;
  await listener({target: node, currentTarget: node, preventDefault: () => { prevented = true; }});
  await new Promise(setImmediate);
  if (type === "submit") assert.ok(prevented, "Search should stay in the console view");
}

function checkTableDescriptions() {
  const tables = all(box).filter(({tag}) => tag === "table");
  assert.ok(tables.length, "Expected data table");
  for (const table of tables) {
    assert.ok(table.getAttribute("aria-label") || table.getAttribute("aria-labelledby") ||
      table.children.some((child) => child.tag === "caption" && child.textContent), "The table needs a description");
  }
}

async function check() {
  await def.views[view].render(box, ctx);
  await new Promise(setImmediate);
  assert.equal(last().pathname, "/znalosti/records");
  assert.ok(box.textContent.includes(title));
  assert.ok(box.textContent.includes(labels.source));
  assert.ok((box.textContent.match(/neoverené, údaj z\s/g) || []).length >= 2);
  assert.ok(box.textContent.includes(labels.other));
  assert.ok(!box.textContent.includes(source));
  for (const code of ["unlisted-agent", "unlisted-tag"]) {
    assert.ok(!box.textContent.includes(code));
    assert.ok(all(box).some((el) => (el.title || el.getAttribute("title")) === code));
  }
  assert.ok(all(marker(box, "results")).some(({tag}) => tag === "ul"));

  const q = "príručka & plán";
  for (const [name, value] of [["query", q], ["from", "2026-01-01"], ["to", "2026-02-01"]]) {
    const input = marker(box, name);
    assert.ok(input.getAttribute("aria-label") || input.getAttribute("aria-labelledby") ||
      all(box).some((el) => el.tag === "label" && (el.contains(input) ||
        (input.getAttribute("id") && el.getAttribute("for") === input.getAttribute("id")))), `Missing ${name} input label`);
    input.value = value;
  }
  await interact("filters", "submit");
  assert.equal(last().searchParams.get("q"), q);
  assert.equal(last().searchParams.get("from"), "2026-01-01");
  assert.equal(last().searchParams.get("to"), "2026-02-01");
  await interact("next");
  assert.equal(last().searchParams.get("cursor"), "test-page-2");
  assert.equal(last().searchParams.get("q"), q);
  await interact("previous");
  assert.equal(last().searchParams.get("cursor"), null);

  const trigger = marker(box, "detail");
  await interact("detail");
  assert.equal(last().pathname, "/znalosti/records/47");
  assert.ok(box.textContent.includes("Maskovaný obsah <test>"));
  assert.ok(box.textContent.includes(labels.synthetic));
  assert.ok(!box.textContent.includes("znalosti.synthetic"));
  assert.ok(box.textContent.includes(labels.missing));
  assert.ok(marker(box, "record").contains(document.activeElement));
  await interact("back");
  assert.ok(marker(box, "results"));
  assert.equal(document.activeElement, trigger);

  await interact("overview-view");
  assert.equal(last().pathname, "/znalosti/overview");
  checkTableDescriptions();
  await interact("tag");
  assert.equal(last().pathname, "/znalosti/records");
  assert.equal(last().searchParams.get("tag"), "guide");
  await interact("clear-tag");
  assert.equal(last().searchParams.get("tag"), null);
  await interact("overview-view");
  await interact("date");
  assert.equal(last().searchParams.get("from"), date);
  assert.equal(last().searchParams.get("to"), date);

  waiting = true;
  await def.views[view].render(box, ctx);
  await new Promise(setImmediate);
  assert.ok(box.textContent.includes(labels.waiting));
  assert.ok(!box.textContent.includes(title));
  assert.ok(!marker(box, "detail"));
}

check().catch((e) => { console.error(e); process.exitCode = 1; });
"""


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class ZnalostiConsoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = read_json(MODULE / "module.json")
        cls.catalogues = {locale: read_json(MODULE / "i18n" / (locale + ".json")) for locale in LOCALES}
        cls.script = SCRIPT.read_text(encoding="utf-8")

    def test_console_loads_enabled_module(self):
        cfg = read_json(ROOT / "deploy" / "templates" / "console.example.json")
        cfg["modules"] = ["znalosti"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "console.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(CONSOLE / "nexus_console.py"), "--config", str(path), "--check"],
                capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_catalogue_keys_and_placeholders_match(self):
        base = self.catalogues["sk"]
        for locale, catalogue in self.catalogues.items():
            with self.subTest(locale=locale):
                self.assertEqual(set(catalogue), set(base))
                for key, value in catalogue.items():
                    self.assertTrue(key.startswith("znalosti."), key)
                    self.assertIsInstance(value, str, key)
                    self.assertTrue(value.strip(), key)
                    self.assertEqual(set(re.findall(r"\{(\w+)\}", value)),
                                     set(re.findall(r"\{(\w+)\}", base[key])), key)

    def test_script_and_manifest_catalogue_keys_exist(self):
        self.assertEqual(self.manifest["id"], "znalosti")
        self.assertEqual(self.manifest["api_prefixes"], ["/api/v1/znalosti"])
        self.assertEqual(self.manifest["scripts"], [SCRIPT.name])
        self.assertFalse(self.manifest.get("styles"))
        self.assertTrue(self.manifest["views"])
        self.assertTrue(all(view["milestone"] == "M1" for view in self.manifest["views"]))
        keys = {self.manifest["title_key"], *(view["title_key"] for view in self.manifest["views"])}
        keys.update(re.findall(r"[\"'](znalosti\.[A-Za-z0-9_.-]+[A-Za-z0-9_])[\"']", self.script))
        keys.difference_update({"znalosti.records", "znalosti.synthetic"})  # API source identifiers
        self.assertEqual(keys - set(self.catalogues["sk"]), set())

    def test_page_uses_no_inline_code_and_goes_through_console_api(self):
        self.assertNotRegex(self.script, r"\b(innerHTML|outerHTML|insertAdjacentHTML|eval|XMLHttpRequest|"
                                         r"WebSocket|sendBeacon)\b|\bnew\s+Function\b|\bfetch\s*\(")
        self.assertNotRegex(self.script, r"\bdocument\.write\b|\.style\b|\bstyle:\s|"
                                         r"\bsetAttribute\(\s*[\"'](?:style|on\w+)[\"']")

    @unittest.skipUnless(NODE, "node is not installed")
    def test_script_syntax(self):
        result = subprocess.run([NODE, "--input-type=module", "--check"], input=self.script,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_search_detail_and_overview_interactions(self):
        catalogue = read_json(CONSOLE / "i18n" / "sk.json") | self.catalogues["sk"]
        labels = {
            "source": catalogue["znalosti.source.records"],
            "synthetic": catalogue["znalosti.source.synthetic"],
            "other": catalogue["znalosti.code.other"],
            "missing": catalogue["znalosti.reason.not_available"],
            "waiting": catalogue["znalosti.reason.no_source"],
        }
        fixture = {"script": self.script, "cat": catalogue, "view": self.manifest["views"][0]["id"], "labels": labels}
        result = subprocess.run([NODE, "-e", INTERACTION_CHECK], input=json.dumps(fixture),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
