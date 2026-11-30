// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Run with node --experimental-vm-modules --test console/modules/obchod/tests/overview.test.mjs.

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { SourceTextModule, createContext } from "node:vm";

const root = new URL("../../../../", import.meta.url);
const read = (path) => readFile(new URL(path, root), "utf8");
const json = async (path) => JSON.parse(await read(path));
const locales = ["sk", "cs", "en"];
const views = ["overview", "offers", "orders", "invoices", "payments", "projects"];
const planned = ["clients", "opportunities", "prices", "economy", "marketing", "law"];
const checkedAt = "2026-11-30T12:00:00Z";
const olderAt = "2026-11-28T12:00:00Z";
const staleAt = "2026-11-30T08:00:00Z";
const unknownSource = "unmapped-fixture-source";
const unknownReason = "unmapped_fixture_reason";

class Element {
  constructor(tag, attributes = {}) {
    this.tag = tag;
    this.attributes = { ...attributes };
    this.children = [];
    this.isConnected = true;
    this.disabled = attributes.disabled === true;
    this.textContent = attributes.text || "";
    delete this.attributes.text;
  }

  append(...children) {
    this.children.push(...children.flat().filter((child) => child != null && child !== false));
  }

  replaceChildren(...children) {
    this.children = [];
    this.textContent = "";
    this.append(...children);
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  removeAttribute(name) {
    delete this.attributes[name];
  }

  focus() {}

  contains(node) {
    return this.find((child) => child === node).length > 0;
  }

  get text() {
    return [this.textContent, ...this.children.map((child) => child instanceof Element ? child.text : String(child))].join("");
  }

  find(match) {
    const nodes = this.children.filter((child) => child instanceof Element).flatMap((child) => child.find(match));
    return match(this) ? [this, ...nodes] : nodes;
  }
}

function h(tag, attributes, ...children) {
  const element = new Element(tag, attributes);
  element.append(...children);
  return element;
}

function business(source, measuredAt, freshness, reason) {
  return { source, measured_at: measuredAt, freshness, reason };
}

function response(data, source, measuredAt, freshness, reason) {
  return { data, meta: { business: business(source, measuredAt, freshness, reason) } };
}

function fixture() {
  const peppol = response([{ number: "Synthetic invoice" }], "synthetic", staleAt, "stale");
  peppol.page = { next_cursor: "opaque-fixture-cursor" };
  const portal = response([], "waiting", null, "unknown", "waiting_for_source");
  portal.page = { next_cursor: null };
  return new Map([
    ["/sales/overview", response({ areas: [
      { area: "offers", total: 7, state: "live", ...business("synthetic", olderAt, "unverified_24h") },
      { area: "orders", total: null, state: "unavailable", ...business(unknownSource, null, "unknown", unknownReason) },
    ] }, "overview", checkedAt, "fresh")],
    ["/obchod/invoices?source=peppol&limit=1", peppol],
    ["/obchod/invoices?source=portal&limit=1", portal],
    ["/obchod/service-payments/summary", response({ months: [{ month: "2026-11", count: 12, total_eur: "540.25" }], needs_review: 3 }, "synthetic", checkedAt, "fresh")],
  ]);
}

async function mockConsole(locale, replies) {
  const catalogues = await Promise.all([json(`console/i18n/${locale}.json`),
    ...["obchod", "sales"].map((module) => json(`console/modules/${module}/i18n/${locale}.json`))]);
  const catalogue = Object.assign({}, ...catalogues);
  const has = (key) => Object.hasOwn(catalogue, key);
  const t = (key, vars = {}) => {
    assert.ok(has(key), `${locale}: missing catalogue entry ${key}`);
    return catalogue[key].replace(/\{(\w+)\}/g, (placeholder, name) => vars[name] ?? placeholder);
  };
  const fmt = { num: (value) => new Intl.NumberFormat(locale).format(value),
    money: (value, currency) => new Intl.NumberFormat(locale, { style: "currency", currency }).format(value),
    date: (value) => value?.slice(0, 10) ?? null, time: (value) => value?.slice(0, 16).replace("T", " ") ?? null };
  const calls = [];
  const ctx = {
    api: async (path) => {
      calls.push(path);
      assert.ok(replies.has(path), `unexpected GET ${path}`);
      const reply = replies.get(path);
      if (reply instanceof Error) throw reply;
      return reply;
    },
    h, t, has, fmt, locale: () => locale, announce() {},
    ui: {
      empty: (key, vars) => h("p", { text: t(key, vars) }),
      facts: (rows) => h("dl", {}, ...rows.map(([key, value]) => h("div", {}, h("dt", { text: t(key) }), h("dd", {}, value)))),
      glyph: (level, label) => h("span", { "data-level": level, text: label }),
      timeEl: (value, kind) => h("time", { datetime: value, text: fmt[kind === "date" ? "date" : "time"](value) }),
    },
  };
  return { ctx, calls };
}

async function loadOverview(ctx) {
  const registered = new Map();
  class FixedDate extends Date {
    constructor(...args) { super(...(args.length ? args : [checkedAt])); }
    static now() { return Date.parse(checkedAt); }
  }
  const context = createContext({ Date: FixedDate, URL, URLSearchParams,
    window: { NexusConsole: { register: (definition) => registered.set(definition.id, definition), context: () => ctx } } });
  const modules = new Map();
  async function load(url) {
    if (modules.has(url.href)) return modules.get(url.href);
    const [, name, file] = /^\/nexus\/modules\/(obchod|sales)\/([\w.-]+)$/.exec(url.pathname) ?? [];
    assert.ok(name && file, `unknown console asset ${url}`);
    const module = new SourceTextModule(await read(`console/modules/${name}/static/${file}`), {
      context, identifier: url.href,
      async importModuleDynamically(specifier, from) {
        const imported = await load(new URL(specifier, from.identifier));
        if (imported.status === "linked") await imported.evaluate();
        return imported;
      },
    });
    modules.set(url.href, module);
    await module.link((specifier, from) => load(new URL(specifier, from.identifier)));
    return module;
  }
  const module = await load(new URL("https://example.org/nexus/modules/obchod/obchod.js"));
  await module.evaluate();
  const box = h("div", {});
  await registered.get("obchod").views.overview.render(box, ctx);
  return box;
}

async function click(root, ctx, key) {
  const buttons = root.find((node) => node.tag === "button" && node.text === ctx.t(key));
  assert.equal(buttons.length, 1, `expected one action ${key}`);
  const [button] = buttons;
  assert.equal(typeof button.attributes.onclick, "function");
  await button.attributes.onclick({ currentTarget: button });
}

test("SK/CS/EN match in both sales catalogues, including translatable variables", async () => {
  for (const module of ["obchod", "sales"]) {
    const catalogues = await Promise.all(locales.map((locale) => json(`console/modules/${module}/i18n/${locale}.json`)));
    const signature = (catalogue) => Object.fromEntries(Object.entries(catalogue).sort().map(([key, value]) => {
      assert.ok(key.startsWith(`${module}.`), key);
      assert.ok(value.trim(), key);
      return [key, value.match(/\{\w+\}/g)?.sort() ?? []];
    }));
    for (const catalogue of catalogues.slice(1)) assert.deepEqual(signature(catalogue), signature(catalogues[0]));
    assert.deepEqual(catalogues.map((catalogue) => catalogue[`${module}.title`]), ["Obchod", "Obchod", "Sales"]);
  }
});

test("one sales entry advertises the overview, with mail separate", async () => {
  const [obchod, sales] = await Promise.all([json("console/modules/obchod/module.json"), json("console/modules/sales/module.json")]);
  assert.deepEqual(obchod.views.map(({ id }) => id), ["overview", "mail"]);
  assert.deepEqual(sales.views, []);
});

for (const locale of locales) {
  test(`${locale}: the dashboard reads existing sources and exposes six active and six planned views`, async () => {
    const replies = fixture();
    const { ctx, calls } = await mockConsole(locale, replies);
    const box = await loadOverview(ctx);

    const navigation = box.find((node) => node.tag === "nav");
    assert.ok(navigation.length);
    assert.ok(navigation.every((node) => node.attributes["aria-label"] || node.attributes["aria-labelledby"]));
    const navButtons = navigation.flatMap((node) => node.find((child) => child.tag === "button"));
    const isDisabled = (node) => node.disabled || node.attributes["aria-disabled"] === "true";
    assert.deepEqual(navButtons.filter((node) => !isDisabled(node)).map((node) => node.text), views.map((id) => ctx.t(`obchod.view.${id}`)));
    const disabled = navButtons.filter(isDisabled);
    assert.equal(disabled.length, planned.length);
    planned.forEach((id, index) => {
      assert.ok(disabled[index].text.includes(ctx.t(`obchod.nav.${id}`)));
      assert.ok(disabled[index].text.includes(ctx.t("obchod.preparing")));
    });
    assert.deepEqual(calls.sort(), [...replies.keys()].sort());
    assert.ok(box.text.includes(ctx.fmt.num(7)), box.text);
    assert.ok(box.text.includes(ctx.fmt.money("540.25", "EUR")), box.text);
    for (const at of [olderAt, staleAt]) {
      const when = `${ctx.fmt.date(at)} · ${ctx.fmt.time(at)}`;
      assert.ok(box.text.includes(ctx.t("fresh.unverified", { when })), box.text);
    }
    assert.ok(box.find((node) => node.tag === "time" && node.attributes.datetime === checkedAt).length, box.text);
    assert.ok(box.text.includes(ctx.t("obchod.code.source.synthetic")), box.text);
    assert.ok(box.text.includes(ctx.t("obchod.other")), box.text);
    assert.ok(box.text.includes(ctx.t("obchod.reason.invoice_total_missing")), box.text);
    assert.ok(!box.find((node) => node.text === ctx.fmt.num(0)).length, box.text);
    assert.ok(!box.text.includes(unknownSource) && !box.text.includes(unknownReason), box.text);
    for (const code of [unknownSource, unknownReason]) {
      assert.ok(box.find((node) => node.attributes.title?.includes(code)).length, `no diagnostic title for ${code}`);
    }
    assert.ok(!box.text.includes("opaque-fixture-cursor"), box.text);
  });
}

test("a failed sales source leaves invoice and payment data visible", async () => {
  const replies = fixture();
  replies.set("/sales/overview", new Error("unavailable fixture"));
  const { ctx, calls } = await mockConsole("en", replies);
  const box = await loadOverview(ctx);
  assert.deepEqual(calls.sort(), [...replies.keys()].sort());
  assert.ok(box.text.includes(ctx.t("obchod.reason.source_unavailable")), box.text);
  assert.ok(box.text.includes(ctx.t("obchod.reason.invoice_total_missing")), box.text);
  assert.ok(box.text.includes(ctx.fmt.money("540.25", "EUR")), box.text);
});

test("related record actions follow explicit keys and explain missing relationships", async () => {
  const replies = fixture();
  const orderKey = "fixture-order";
  const invoiceKey = "peppol:fixture-invoice";
  const fresh = (data) => response(data, "synthetic", checkedAt, "fresh");
  const offers = fresh([
    { key: "fixture-offer", title: "Synthetic offer with order", order_key: { value: orderKey, ...business("synthetic", checkedAt, "fresh") } },
    { key: "fixture-offer-missing", title: "Synthetic offer without order" },
  ]);
  offers.page = { next_cursor: null };
  replies.set("/sales/branches", fresh({ branches: [] }));
  replies.set("/sales/offers", offers);
  replies.set(`/sales/orders/${orderKey}`, fresh({ key: orderKey, invoice_key: invoiceKey, status: "confirmed" }));
  replies.set(`/obchod/invoices/${invoiceKey}`, fresh({ key: invoiceKey, number: "Synthetic invoice 42", order_key: orderKey }));
  const { ctx, calls } = await mockConsole("en", replies);
  const box = await loadOverview(ctx);

  await click(box, ctx, "obchod.view.offers");
  assert.ok(box.text.includes(ctx.t("obchod.reason.missing_order")), box.text);
  assert.ok(!calls.some((path) => path.startsWith("/sales/orders")), calls);
  await click(box, ctx, "obchod.detail.open.order");
  const detail = box.find((node) => node.attributes["aria-label"] === ctx.t("obchod.detail.label"))[0];
  assert.ok(detail.text.includes(ctx.t("obchod.detail.order")), detail.text);
  assert.ok(detail.text.includes(ctx.t("obchod.reason.missing_offer")), detail.text);
  assert.ok(calls.includes(`/sales/orders/${orderKey}`), calls);
  await click(detail, ctx, "obchod.detail.open.invoice");
  assert.ok(detail.text.includes("Synthetic invoice 42"), detail.text);
  assert.ok(calls.includes(`/obchod/invoices/${invoiceKey}`), calls);
  assert.ok(!box.text.includes(orderKey) && !box.text.includes(invoiceKey), box.text);
});

test("orders, invoices, payments and projects keep their existing list reads", async () => {
  const replies = fixture();
  const fresh = (data) => ({ ...response(data, "synthetic", checkedAt, "fresh"), page: { next_cursor: null } });
  const cases = [
    ["orders", "/sales/orders", { key: "fixture-order", product_key: "opaque-product", status: "confirmed" }, "sales.code.order.confirmed", "sales.view.orders"],
    ["invoices", "/obchod/invoices?source=peppol", { key: "peppol:fixture", number: "INV-01" }, "INV-01", "obchod.tab.peppol"],
    ["payments", "/obchod/service-payments", { provider: "Example Service", amount: "12.50", currency: "EUR" }, "Example Service", "obchod.tab.documents"],
    ["projects", "/obchod/client-projects", { key: "fixture-project", label: "Example Project", hosts: 0 }, "Example Project", "obchod.view.projects"],
  ];
  replies.set("/sales/branches", fresh({ branches: [] }));
  for (const [, path, row] of cases) replies.set(path, fresh([row]));
  const { ctx, calls } = await mockConsole("en", replies);
  const box = await loadOverview(ctx);

  for (const [view, path, , value, caption] of cases) {
    await click(box, ctx, `obchod.view.${view}`);
    assert.ok(calls.includes(path), calls);
    assert.ok(box.text.includes(ctx.has(value) ? ctx.t(value) : value), box.text);
    assert.ok(box.find((node) => node.tag === "caption" && node.text === ctx.t(caption)).length, box.text);
    assert.ok(!box.text.includes("opaque-product") && !box.text.includes("fixture-project"), box.text);
  }
});
