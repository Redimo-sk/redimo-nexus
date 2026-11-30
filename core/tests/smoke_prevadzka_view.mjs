// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (path) => readFileSync(new URL(`../../${path}`, import.meta.url), "utf8");
const modulePath = "console/modules/prevadzka";
const manifest = JSON.parse(read(`${modulePath}/module.json`));
const clock = "2026-11-30T12:00:00Z";
const old = "2026-11-29T08:00:00Z";
const dateOnly = "2026-11-29";
const unknown = "sample_unknown_code";

function state(feed, value, measured_at = clock, freshness = "fresh") {
  return { value, measured_at, source: `prevadzka.${feed}`, freshness };
}

function missing(feed, reason) {
  return { ...state(feed, null, null, "unknown"), reason };
}

function rows(feed, values) {
  const record = Object.fromEntries(Object.entries(values).map(([key, value]) => [
    key, value !== null && typeof value === "object" ? value : state(feed, value),
  ]));
  return state(feed, [record]);
}

const payloads = {
  operations: {
    backups: rows("backups", {
      device: "Example device", last_success_at: state("backups", old, old, "unverified_24h"),
      age_seconds: 100800, compliance: "unmet",
      target_verified_at: missing("backups", "not_recorded"),
      target_status: missing("backups", "not_recorded"),
      restore_test_at: old, restore_status: "verified",
    }),
    probes: rows("probes", { name: "Example probe", status: unknown }),
    services: rows("services", { name: "Example service", status: "degraded" }),
    maintenance: rows("maintenance", {
      name: "Example window", starts_at: old, ends_at: clock, result: "succeeded",
    }),
  },
  security: {
    vault: rows("vault", { name: "Example key label", status: "retired", owner: "owner_masked", rotated_at: old }),
    gates: rows("gates", { kind: "policy", blocked_at: state("gates", old, clock, "stale") }),
    privacy: rows("privacy", { kind: "masked", count: 0, period_start: dateOnly, period_end: clock }),
  },
};

class Element {
  constructor(tag, attrs) {
    this.tag = tag;
    this.attrs = Object.fromEntries(Object.entries(attrs || {})
      .filter(([key, value]) => key !== "text" && value !== null && value !== undefined && value !== false));
    this.kids = [];
    this.isConnected = true;
  }

  append(...kids) {
    this.kids.push(...kids.flat().filter((child) => child !== null && child !== undefined && child !== false));
  }

  replaceChildren(...kids) {
    this.kids = [];
    this.append(...kids);
  }

  setAttribute(key, value) {
    this.attrs[key] = String(value);
  }

  get textContent() {
    return this.kids.map((child) => child instanceof Element ? child.textContent : String(child)).join("");
  }

  find(match) {
    const children = this.kids.filter((child) => child instanceof Element);
    return [...(match(this) ? [this] : []), ...children.flatMap((child) => child.find(match))];
  }
}

function h(tag, attrs, ...kids) {
  const node = new Element(tag, attrs);
  node.append(attrs?.text, ...kids);
  return node;
}

const script = read(`${modulePath}/static/prevadzka.js`);
let module;
const sandbox = {
  window: { NexusConsole: { register(definition) { module = definition; return true; } } },
};
vm.runInNewContext(script, sandbox, { filename: "prevadzka.js" });
assert.equal(module?.id, "prevadzka");
assert.deepEqual(Object.keys(module.views).sort(), ["operations", "security"]);

{
  const body = { dataset: { nxState: "loading" } };
  let ready;
  let registrations = 0;
  let disconnected = false;
  class MutationObserver {
    constructor(callback) { ready = callback; }
    observe(element, options) {
      assert.equal(element, body);
      assert(options.attributeFilter.includes("data-nx-state"));
    }
    disconnect() { disconnected = true; }
  }
  const window = { document: { body }, NexusConsole: { register() { registrations += 1; } } };
  vm.runInNewContext(script, { window, MutationObserver }, { filename: "prevadzka.js" });
  assert.equal(registrations, 0);
  body.dataset.nxState = "ready";
  ready();
  assert.equal(registrations, 1);
  assert(disconnected);
}

function makeContext(locale, data, view) {
  const catalogue = { ...JSON.parse(read(`console/i18n/${locale}.json`)),
    ...JSON.parse(read(`${modulePath}/i18n/${locale}.json`)) };
  const has = (key) => Object.hasOwn(catalogue, key);
  const t = (key, vars) => {
    assert(has(key), `Missing ${locale} catalogue key ${key}`);
    return catalogue[key].replace(/\{(\w+)\}/g, (placeholder, name) => String(vars?.[name] ?? placeholder));
  };
  const date = (value) => value.slice(0, 10);
  const ui = {
    empty: (key, vars) => h("p", { text: t(key, vars) }),
    glyph: (level, label) => h("span", { class: `nx-st nx-st--${level}`, text: label || t(`state.${level}`) }),
    timeEl: (value) => h("time", { datetime: value, text: date(value) }),
  };
  const calls = [];
  const api = async (url, options) => {
    calls.push([url, options]);
    assert.equal(url, `/prevadzka/${view}`);
    assert.equal(options, undefined);
    return { data };
  };
  return { calls, ctx: { h, t, has, ui, api, fmt: { date, time: date, num: String }, locale: () => locale, announce() {} } };
}

for (const locale of ["sk", "cs", "en"]) {
  for (const view of manifest.views) {
    const data = payloads[view.id];
    const { calls, ctx } = makeContext(locale, data, view.id);
    const box = h("div", {});
    await module.views[view.id].render(box, ctx);
    const text = box.textContent;
    assert.equal(calls.length, 1);
    assert(text.includes(ctx.t(view.title_key)));
    assert.equal(box.find((element) => element.tag === "h2").length, 1);
    const sections = box.find((element) => element.tag === "section");
    assert.equal(sections.length, Object.keys(data).length);
    for (const section of sections) {
      const headings = section.find((element) => element.tag === "h3");
      assert.equal(headings.length, 1);
      assert.equal(section.attrs["aria-labelledby"], headings[0].attrs.id);
    }
    const tables = box.find((element) => element.tag === "table");
    assert.equal(tables.length, Object.keys(data).length);
    for (const table of tables) {
      assert(table.find((element) => element.tag === "caption" && element.textContent.trim()).length === 1);
      assert.equal(table.find((element) => element.tag === "th" && element.attrs.scope === "col").length, 2);
    }
    assert(box.find((element) => ["form", "input", "textarea", "select"].includes(element.tag)).length === 0);
    for (const feed of Object.keys(data)) {
      const source = `prevadzka.${feed}`;
      assert(text.includes(ctx.t(`prevadzka.source.${feed}`)));
      assert(!text.includes(source));
    }
    assert(box.find((element) => element.tag === "time" && element.attrs.datetime).length > 0);
    const stalePrefix = ctx.t("fresh.unverified", { when: "" }).trim();
    assert(text.includes(stalePrefix));
    if (view.id === "operations") {
      assert(!text.includes(unknown));
      assert(box.find((element) => element.attrs.title === unknown).length > 0);
      assert(text.includes(ctx.t("prevadzka.code.other")));
      assert(text.includes(ctx.t("prevadzka.reason.not_recorded")));
      for (const key of ["last_success_at", "target_status", "restore_test_at", "restore_status"]) {
        assert(box.find((element) => element.tag === "dt" && element.textContent === ctx.t(`prevadzka.col.${key}`)).length > 0);
      }
      assert(box.find((element) => element.attrs.class === "nx-st nx-st--crit"
        && element.textContent.includes(ctx.t("prevadzka.code.compliance.unmet"))).length > 0);
      if (locale === "sk") assert.match(text, /nesplnené/i);
    } else {
      assert(text.includes("Example key label"));
      assert(text.includes(ctx.t("prevadzka.code.vault.retired")));
      assert(text.includes(ctx.t("prevadzka.code.owner.owner_masked")));
      assert(text.includes(ctx.t("prevadzka.code.gate.policy")));
      assert(text.includes(ctx.t("prevadzka.code.privacy.masked")));
      assert(box.find((element) => element.tag === "dd" && /^0\b/.test(element.textContent)).length === 1);
      assert.equal(box.find((element) => element.attrs.datetime === dateOnly)[0].textContent, dateOnly);
    }
  }
}

for (const view of manifest.views) {
  const reason = "waiting_for_source";
  const data = Object.fromEntries(Object.keys(payloads[view.id]).map((feed) => [feed, missing(feed, reason)]));
  const { ctx } = makeContext("sk", data, view.id);
  const box = h("div", {});
  await module.views[view.id].render(box, ctx);
  assert(box.textContent.includes(ctx.t(`prevadzka.reason.${reason}`)));
  assert(!box.textContent.includes(reason));
  assert.equal(box.find((element) => element.attrs.role === "alert").length, 0);
}

{
  const synthetic = state("synthetic", "Example device");
  const backups = rows("synthetic", { ...payloads.operations.backups.value[0], device: synthetic });
  const data = { ...payloads.operations, backups };
  const { ctx } = makeContext("sk", data, "operations");
  const box = h("div", {});
  await module.views.operations.render(box, ctx);
  assert(box.textContent.includes(ctx.t("prevadzka.source.synthetic")));
  assert(!box.textContent.includes("prevadzka.synthetic"));
}

{
  const { ctx } = makeContext("sk", null, "operations");
  ctx.api = async () => { throw new Error("sample_private_failure"); };
  const box = h("div", {});
  await module.views.operations.render(box, ctx);
  assert.equal(box.find((element) => element.attrs.role === "alert").length, 1);
  assert(box.textContent.includes(ctx.t("error.generic")));
  assert(!box.textContent.includes("sample_private_failure"));
  assert.equal(box.find((element) => element.attrs["aria-busy"] === "true").length, 0);
}
