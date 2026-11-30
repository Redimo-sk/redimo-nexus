# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline checks for the overview views and their SK/CS/EN catalogues."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "console/modules/prehlad"
SCRIPT = MODULE / "static/prehlad.js"
LOCALES = ("sk", "cs", "en")

sys.path.insert(0, str(ROOT / "core"))
from modules.prehlad.shapes import AREAS, KINDS, STATUSES  # noqa: E402


class OverviewConsoleTest(unittest.TestCase):
    def test_catalogues_cover_views_script_and_source_codes(self):
        manifest = json.loads((MODULE / "module.json").read_text(encoding="utf-8"))
        literal_keys = set(re.findall(r"""["'](prehlad\.[a-z0-9_.]+)["']""", SCRIPT.read_text(encoding="utf-8")))
        required = {manifest["title_key"], *(v["title_key"] for v in manifest["views"]), *literal_keys}
        required.update("prehlad.kind." + code for code in set().union(*KINDS.values(), {"other"}))
        required.update("prehlad.status." + code for code in {*STATUSES.values(), "overdue"})
        required.update("prehlad.source." + code for code in (*AREAS, "synthetic", "obchod", "sales"))
        required.update("prehlad.reason." + code for code in (
            "invalid_source_data", "kind_not_measured", "no_waiting_providers", "not_measured",
            "source_not_configured", "source_unavailable", "source_unverified", "waiting_incomplete", "waiting_interface_missing",
        ))
        base = json.loads((MODULE / "i18n/sk.json").read_text(encoding="utf-8"))
        for locale in LOCALES:
            with self.subTest(locale=locale):
                catalogue = json.loads((MODULE / "i18n" / (locale + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(set(catalogue), set(base))
                self.assertEqual(required - catalogue.keys(), set())
                for key, value in catalogue.items():
                    self.assertIsInstance(value, str, key)
                    self.assertTrue(value.strip(), key)
                    self.assertCountEqual(re.findall(r"\{(\w+)\}", value), re.findall(r"\{(\w+)\}", base[key]), key)

    def test_console_loads_enabled_module(self):
        config = json.loads((ROOT / "deploy/templates/console.example.json").read_text(encoding="utf-8"))
        config["modules"] = ["prehlad"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "console.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "console/nexus_console.py"), "--config", str(path), "--check"],
                capture_output=True, text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        log = json.loads(result.stderr)
        self.assertEqual(log["event"], "config_ok")
        self.assertEqual(log["modules"], ["prehlad"])

    def test_script_keeps_the_console_csp_contract(self):
        script = SCRIPT.read_text(encoding="utf-8")
        self.assertNotRegex(script, r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|eval)\b|\bstyle\s*:|\bdocument\.write\b|\bnew Function\b")
        self.assertNotRegex(script, r"\b(?:fetch|XMLHttpRequest|sendBeacon|WebSocket)\b")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_script_renders_registered_views(self):
        subprocess.run(["node", "--check", str(SCRIPT)], check=True)
        subprocess.run(["node", "-", str(SCRIPT), str(MODULE / "i18n/sk.json")], input=RENDER_CHECK, text=True, check=True)


RENDER_CHECK = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const [scriptPath, cataloguePath] = process.argv.slice(2);
const catalogue = JSON.parse(fs.readFileSync(cataloguePath, "utf8"));
const h = (tag, attrs, ...children) => ({
  tag, attrs, children: children.flat().filter((child) => child != null), listeners: {},
  append(...nodes) { this.children.push(...nodes); },
  replaceChildren(...nodes) { this.children = nodes; },
  setAttribute(key, value) { this.attrs[key] = value; },
  addEventListener(type, handler) { this.listeners[type] = handler; },
});
function find(node, match) {
  if (!node || typeof node !== "object") return undefined;
  if (match(node)) return node;
  return node.children.map((child) => find(child, match)).find(Boolean);
}
const t = (key, vars = {}) => {
  assert.ok(Object.hasOwn(catalogue, key), `Missing text key ${key}`);
  return catalogue[key].replace(/\{(\w+)\}/g, (_, name) => vars[name]);
};
let ready = false;
let registered;
let activeView = "tree";
let focusedView;
const listeners = {};
const location = { hash: "" };
const documentElement = {};
const pane = { firstChild: null };
const nav = {
  querySelector(selector) {
    if (selector === 'button[data-view="tree"][aria-pressed="true"]') return activeView === "tree" ? {} : null;
    const [, id] = /^button\[data-view="prehlad:([a-z]+)"\]$/.exec(selector);
    return {
      getAttribute: () => String(activeView === id),
      click: () => { activeView = id; },
      focus: () => { focusedView = id; },
    };
  },
  addEventListener() {},
};
const registry = {
  context: () => ({ has: (key) => ready && Object.hasOwn(catalogue, key) }),
  register: (module) => { registered = module; return true; },
};
const observers = new Map();
class MutationObserver {
  constructor(callback) { this.callback = callback; }
  observe(target) { observers.set(target, this.callback); }
  disconnect() {
    for (const [target, callback] of observers) if (callback === this.callback) observers.delete(target);
  }
}
vm.runInNewContext(fs.readFileSync(scriptPath, "utf8"), {
  window: { NexusConsole: registry, location, addEventListener(type, handler) { listeners[type] = handler; } },
  document: { documentElement, querySelector: (selector) => ({ "[data-nx-views]": nav, "[data-nx-tree]": pane })[selector] },
  MutationObserver,
});
assert.equal(registered, undefined);
ready = true;
observers.get(documentElement)();
assert.equal(registered.id, "prehlad");
assert.deepEqual(Object.keys(registered.views), ["dashboard", "waiting", "deadlines", "incidents"]);
assert.equal(activeView, "tree");
pane.firstChild = {};
observers.get(pane)();
assert.equal(activeView, "dashboard");
location.hash = "#/prehlad/waiting";
listeners.hashchange();
assert.equal(activeView, "waiting");
assert.equal(focusedView, "waiting");
location.hash = "#/example/deadlines/1";
listeners.hashchange();
assert.equal(activeView, "waiting");

const now = "2026-11-30T12:00:00.000Z";
const state = (value, source = "deadlines", extra = {}) => ({
  value, source, measured_at: now, freshness: "fresh", ...extra,
});
const missing = state(null, "waiting", { measured_at: null, freshness: "unknown", reason: "waiting_incomplete" });
const target = "#/example/deadlines/1";
const secondTarget = "#/example/deadlines/2";
const example = {
  kind: state("unlisted", "deadlines", { freshness: "unverified_24h" }),
  status: state("overdue"), target: state(target), due_at: state(now),
};
const calls = [];
const ctx = {
  h, t, has: registry.context().has,
  fmt: { date: () => "30. 11. 2026", time: () => "30. 11. 2026", num: String },
  ui: {
    glyph: (_, label) => h("span", { text: label }),
    timeEl: (iso) => h("time", { datetime: iso }),
    facts: (facts) => h("dl", {}, ...facts.map(([label, value]) => h("div", {}, t(label), value))),
    empty: (key) => h("p", { text: t(key) }),
  },
  async api(path) {
    calls.push(path);
    if (path.endsWith("/counts")) return { data: { waiting: missing, deadlines: state(1), incidents: state(0, "incidents") } };
    if (path.endsWith("/waiting")) return { data: { count: missing, items: missing, coverage: [missing] } };
    if (path.endsWith("/incidents")) return { data: { count: state(0, "incidents"), items: state([], "incidents") } };
    if (path.endsWith("/deadlines")) {
      return { data: { count: state(2), items: state([example]) }, page: { next_cursor: "example_cursor" } };
    }
    assert.equal(path, "/prehlad/deadlines?cursor=example_cursor");
    return { data: { count: state(2), items: state([{ ...example, target: state(secondTarget) }]) }, page: { next_cursor: null } };
  },
};

async function checkViews() {
  for (const [name, view] of Object.entries(registered.views)) {
    const box = h("div", {});
    await view.render(box, ctx);
    const nodes = JSON.stringify(box);
    assert.ok(nodes.includes(t(`prehlad.view.${name}`)));
    assert.ok(!nodes.includes('"role":"alert"'), `${name} render failed: ${nodes}`);
    if (name === "dashboard") assert.ok(nodes.includes('"href":"#/prehlad/waiting"'));
    if (name === "waiting") assert.ok(nodes.includes(t("prehlad.reason.waiting_incomplete")));
    if (name === "incidents") assert.ok(nodes.includes(t("prehlad.empty")));
    if (name === "deadlines") {
      assert.ok(nodes.includes('"tag":"caption"'));
      assert.ok(nodes.includes('"scope":"col"') && nodes.includes('"scope":"row"'));
      assert.ok(nodes.includes(`"href":"${target}"`));
      assert.ok(nodes.includes('"title":"unlisted"'));
      assert.ok(nodes.includes(catalogue["prehlad.other"]));
      assert.ok(!nodes.includes('"text":"unlisted"'));
      assert.ok(nodes.includes(t("prehlad.unverified", { when: "30. 11. 2026" })));
      assert.ok(nodes.includes(t("prehlad.source.deadlines")));
      const button = find(box, (node) => node.tag === "button" && node.attrs.text === t("prehlad.more"));
      await button.listeners.click();
      assert.ok(JSON.stringify(box).includes(`"href":"${secondTarget}"`));
      assert.equal(button.attrs["aria-disabled"], "true");
      assert.equal(find(box, (node) => node.attrs.role === "status").textContent, t("prehlad.no_more"));
      await button.listeners.click();
    }
  }
  assert.deepEqual(calls, ["/prehlad/counts", "/prehlad/waiting", "/prehlad/deadlines",
    "/prehlad/deadlines?cursor=example_cursor", "/prehlad/incidents"]);
}
checkViews().catch((error) => { console.error(error); process.exitCode = 1; });
"""


if __name__ == "__main__":
    unittest.main()
