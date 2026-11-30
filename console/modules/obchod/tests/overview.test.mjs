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
const checkedAt = "2026-11-30T12:00:00Z";
const olderAt = "2026-11-28T12:00:00Z";
const staleAt = "2026-11-30T08:00:00Z";
const waitingAt = "2026-11-30T12:01:00Z";
const unknownSource = "unmapped-fixture-source";
const unknownReason = "unmapped_fixture_reason";
const invoiceDate = "2026-11-27";
const dashboardPath = "/obchod/dashboard";
const dashboardAsOf = "2026-11-29T12:00:00Z";
const dashboardMeasuredAt = "2026-11-30T12:02:00Z";
const dashboardBlocks = {
  turnover: { ytd_upper: "7314.28", limit_year: "49790.00", pct_upper: 14.7 },
  deadlines: { due_14d: 17, overdue: 3 },
  invoices_overdue: { count: 2413 },
};
const dashboardAlert = { code: "invoices_overdue", severity: "warning", count: 3761 };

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

function dashboardResponse(status, blocks = dashboardBlocks, alerts = [dashboardAlert]) {
  return response({ status, as_of: dashboardAsOf, blocks, alerts }, "synthetic", dashboardMeasuredAt, "fresh");
}

function fixture() {
  const peppol = response([{ number: "Synthetic invoice", issue_date: invoiceDate }], "synthetic", staleAt, "stale");
  peppol.page = { next_cursor: "opaque-fixture-cursor" };
  const portal = response([], "waiting", waitingAt, "fresh", "waiting_for_source");
  portal.page = { next_cursor: null };
  return new Map([
    ["/sales/overview", response({ areas: [
      { area: "offers", total: 7, state: "live", ...business("synthetic", olderAt, "unverified_24h") },
      { area: "orders", total: null, state: "unavailable", ...business(unknownSource, null, "unknown", unknownReason) },
    ] }, "overview", checkedAt, "fresh")],
    [dashboardPath, dashboardResponse("ok")],
    ["/obchod/invoices?source=peppol&limit=1", peppol],
    ["/obchod/invoices?source=portal&limit=1", portal],
    ["/obchod/accounting/summary", response({
      turnover: { year: 2026, ytd_upper: "6600.00", limit_year: "49790.00", pct_upper: 13.3 },
      deadlines: { open: 3, due_14d: 2, overdue: 0 },
      matters: { open: 8 },
    }, "synthetic", checkedAt, "fresh")],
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

async function loadConsole(ctx) {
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
  return registered;
}

async function renderView(ctx, id) {
  const registered = await loadConsole(ctx);
  const box = h("div", {});
  await registered.get("obchod").views[id].render(box, ctx);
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

test("the manifest and registered views expose five ordered Obchod destinations and three reassigned destinations", async () => {
  const [obchod, sales] = await Promise.all([json("console/modules/obchod/module.json"), json("console/modules/sales/module.json")]);
  assert.deepEqual(obchod.views.map(({ id, nav }) => [id, nav]), [
    ["overview", "obchod/prehlad"],
    ["offers", "obchod/ponuky"],
    ["orders", "obchod/objednavky-a-zmluvy"],
    ["invoices", "obchod/faktury"],
    ["accounting", "obchod/ekonomika-a-dane"],
    ["payments", "nexus/limity-a-platby"],
    ["projects", "nexus/projekty"],
    ["mail", "e-maily/prehlad"],
  ]);
  const registered = await loadConsole({});
  assert.deepEqual(Object.keys(registered.get("obchod").views), obchod.views.map(({ id }) => id));
  assert.deepEqual(obchod.api_prefixes, ["/api/v1/obchod", "/api/v1/sales"]);
  assert.deepEqual(sales.views, []);
});

for (const locale of locales) {
  test(`${locale}: the dashboard shows the four areas and the new summary with source measurements`, async () => {
    const replies = fixture();
    const { ctx, calls } = await mockConsole(locale, replies);
    const box = await renderView(ctx, "overview");

    assert.equal(box.find((node) => node.tag === "nav").length, 0);
    assert.deepEqual(calls.sort(), [...replies.keys()].sort());
    const offers = box.find((node) => node.tag === "div" && node.children[0]?.tag === "dt" && node.children[0].text === ctx.t("obchod.view.offers"))[0];
    assert.ok(offers, box.text);
    assert.ok(offers.children[1].text.startsWith(ctx.fmt.num(7)), offers.text);
    assert.ok(box.text.includes(ctx.fmt.money("6600.00", "EUR")), box.text);
    for (const key of ["offers", "orders", "invoices", "economy"]) {
      assert.ok(box.text.includes(ctx.t(`obchod.view.${key}`)), box.text);
    }
    for (const at of [olderAt, staleAt]) {
      const when = `${ctx.fmt.date(at)} · ${ctx.fmt.time(at)}`;
      assert.ok(box.text.includes(ctx.t("fresh.unverified", { when })), box.text);
    }
    assert.ok(box.find((node) => node.tag === "time" && node.attributes.datetime === checkedAt).length, box.text);
    assert.ok(box.find((node) => node.tag === "time" && node.attributes.datetime === waitingAt).length, box.text);
    assert.ok(box.text.includes(ctx.t("obchod.code.source.synthetic")), box.text);
    assert.ok(box.text.includes(ctx.t("obchod.other")), box.text);
    const peppol = box.find((node) => node.tag === "li" && node.text.includes(ctx.t("obchod.tab.peppol")))[0];
    assert.ok(peppol, box.text);
    assert.ok(peppol.text.includes(ctx.t("obchod.invoice.latest")), peppol.text);
    assert.ok(peppol.text.includes("Synthetic invoice"), peppol.text);
    assert.ok(peppol.find((node) => node.tag === "time" && node.attributes.datetime === invoiceDate).length, peppol.text);
    const portal = box.find((node) => node.tag === "li" && node.text.includes(ctx.t("obchod.tab.portal")))[0];
    assert.ok(portal.text.includes(ctx.t("obchod.reason.waiting_for_source")), portal.text);
    assert.ok(!portal.find((node) => node.children.includes(ctx.fmt.num(0))).length, portal.text);
    assert.ok(box.text.includes(unknownSource) && !box.text.includes(unknownReason), box.text);
    assert.ok(box.find((node) => node.attributes.title?.includes(unknownReason)).length, unknownReason);
    assert.ok(!box.text.includes("opaque-fixture-cursor"), box.text);
    for (const key of ["title", "status.ok", "turnover", "deadlines", "invoices_overdue", "alerts", "alert.invoices_overdue", "severity.warning"]) {
      assert.ok(box.text.includes(ctx.t(`obchod.dashboard.${key}`)), box.text);
    }
    assert.ok(box.find((node) => node.tag === "time" && node.attributes.datetime === dashboardAsOf).length, box.text);
    assert.ok(box.find((node) => node.tag === "time" && node.attributes.datetime === dashboardMeasuredAt).length, box.text);
    assert.ok(box.text.includes(ctx.fmt.money(dashboardBlocks.turnover.ytd_upper, "EUR")), box.text);
    assert.ok(box.text.includes(ctx.fmt.num(dashboardBlocks.deadlines.due_14d)), box.text);
    assert.ok(box.text.includes(ctx.fmt.num(dashboardBlocks.invoices_overdue.count)), box.text);
    assert.ok(box.text.includes(ctx.fmt.num(dashboardAlert.count)), box.text);
  });
}

test("a failed sales source leaves invoice and accounting data visible", async () => {
  const replies = fixture();
  replies.set("/sales/overview", new Error("unavailable fixture"));
  const { ctx, calls } = await mockConsole("en", replies);
  const box = await renderView(ctx, "overview");
  assert.deepEqual(calls.sort(), [...replies.keys()].sort());
  assert.ok(box.text.includes(ctx.t("obchod.reason.source_unavailable")), box.text);
  assert.ok(box.text.includes("Synthetic invoice"), box.text);
  assert.ok(box.text.includes(ctx.fmt.money("6600.00", "EUR")), box.text);
});

test("the last invoice remains visible without a count when the one-row page has no next cursor", async () => {
  const replies = fixture();
  replies.get("/obchod/invoices?source=peppol&limit=1").page.next_cursor = null;
  const { ctx } = await mockConsole("en", replies);
  const box = await renderView(ctx, "overview");
  const peppol = box.find((node) => node.tag === "li" && node.text.includes(ctx.t("obchod.tab.peppol")))[0];

  assert.ok(peppol, box.text);
  assert.ok(peppol.text.includes("Synthetic invoice"), peppol.text);
  assert.ok(!peppol.find((node) => node.children.includes(ctx.fmt.num(1))).length, peppol.text);
});

test("a missing or waiting dashboard source shows the translated waiting state without figures", async () => {
  const missing = (status) => Object.assign(new Error("dashboard fixture"), { status });
  for (const reply of [missing(404), missing(501), dashboardResponse("waiting")]) {
    const replies = fixture();
    replies.set(dashboardPath, reply);
    const { ctx, calls } = await mockConsole("sk", replies);
    const box = await renderView(ctx, "overview");

    assert.ok(calls.includes(dashboardPath), calls);
    const [summary] = box.find((node) => node.tag === "section" &&
      node.children.some((child) => child instanceof Element && child.textContent === ctx.t("obchod.dashboard.title")));
    assert.ok(summary, box.text);
    assert.ok(summary.text.includes(ctx.t("obchod.dashboard.status.waiting")), summary.text);
    assert.ok(box.text.includes("Synthetic invoice"), box.text);
    assert.ok(box.text.includes(ctx.fmt.money("6600.00", "EUR")), box.text);
    assert.equal(summary.find((node) => node.tag === "time").length, 0);
    assert.doesNotMatch(summary.text, /\d/u);
  }
});

test("a partial dashboard displays available data and a translated fallback for an unfamiliar alert", async () => {
  const replies = fixture();
  const alert = { code: "new_fixture_alert", severity: "info", count: 0 };
  replies.set(dashboardPath, dashboardResponse("partial", { invoices_overdue: dashboardBlocks.invoices_overdue }, [alert]));
  const { ctx } = await mockConsole("en", replies);
  const box = await renderView(ctx, "overview");

  assert.ok(box.text.includes(ctx.t("obchod.dashboard.status.partial")), box.text);
  assert.ok(box.text.includes(ctx.fmt.num(dashboardBlocks.invoices_overdue.count)), box.text);
  assert.ok(!box.text.includes(ctx.fmt.money(dashboardBlocks.turnover.ytd_upper, "EUR")), box.text);
  assert.ok(box.text.includes(ctx.t("obchod.dashboard.alert.unknown")), box.text);
  assert.ok(!box.text.includes(alert.code), box.text);
});

test("the sales overview preserves archive dates and decision-specific notes", async () => {
  const replies = fixture();
  const dated = "2026-11-22";
  const ignored = "2026-11-23";
  replies.get("/sales/overview").data.areas = [
    { area: "opportunities", state: "archive", stopped_at: dated, stop_reason: "ceo_decision" },
    { area: "clients", state: "archive", stopped_at: dated, stop_reason: "source_stopped" },
    { area: "contracts", state: "archive", stop_reason: "ceo_decision" },
    { area: "prices", state: "archive", stop_reason: "source_stopped" },
    { area: "offers", state: "live", stopped_at: ignored, stop_reason: "ceo_decision" },
    { area: "orders", state: "waiting", stopped_at: ignored, stop_reason: "source_stopped" },
  ];
  const { ctx, calls } = await mockConsole("en", replies);
  const box = await renderView(ctx, "overview");

  for (const suffix of ["", "_ceo", "_undated", "_ceo_undated"]) {
    const expected = ctx.t(`sales.archive_note${suffix}`, { date: ctx.fmt.date(dated) });
    assert.equal(box.find((node) => node.tag === "p" && node.text.endsWith(expected)).length, 1, expected);
  }
  assert.ok(!box.text.includes(ctx.fmt.date(ignored)), box.text);
  assert.equal(calls.filter((path) => path === "/sales/overview").length, 1);
});

test("a late dashboard response stays out of a newly selected view", async () => {
  const replies = fixture();
  let finishDashboard;
  const dashboard = replies.get(dashboardPath);
  replies.set(dashboardPath, new Promise((resolve) => { finishDashboard = () => resolve(dashboard); }));
  replies.set("/obchod/invoices?source=peppol", replies.get("/obchod/invoices?source=peppol&limit=1"));
  const { ctx, calls } = await mockConsole("en", replies);
  const registered = await loadConsole(ctx);
  const { overview, invoices } = registered.get("obchod").views;
  const box = h("div", {});

  const pending = overview.render(box, ctx);
  await invoices.render(box, ctx);
  assert.ok(calls.includes(dashboardPath), calls);
  finishDashboard();
  await pending;

  assert.ok(box.text.includes(ctx.t("obchod.subtitle.invoices")), box.text);
  assert.ok(!box.text.includes(ctx.t("obchod.dashboard.title")), box.text);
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
  const box = await renderView(ctx, "offers");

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
  for (const [view, path, , value, caption] of cases) {
    const box = await renderView(ctx, view);
    assert.ok(calls.includes(path), calls);
    assert.ok(box.text.includes(ctx.has(value) ? ctx.t(value) : value), box.text);
    assert.ok(box.find((node) => node.tag === "caption" && node.text === ctx.t(caption)).length, box.text);
    assert.ok(!box.text.includes("opaque-product") && !box.text.includes("fixture-project"), box.text);
  }
});

test("invoices explain a pending connection with the returned measurement time", async () => {
  const replies = fixture();
  replies.set("/obchod/invoices?source=peppol", replies.get("/obchod/invoices?source=peppol&limit=1"));
  replies.set("/obchod/invoices?source=portal", replies.get("/obchod/invoices?source=portal&limit=1"));
  const { ctx, calls } = await mockConsole("en", replies);
  const box = await renderView(ctx, "invoices");

  assert.ok(box.text.includes(ctx.t("obchod.subtitle.invoices")), box.text);
  await click(box, ctx, "obchod.tab.portal");
  assert.deepEqual(calls, ["/obchod/invoices?source=peppol", "/obchod/invoices?source=portal"]);
  assert.ok(box.text.includes(ctx.t("obchod.reason.waiting_for_source")), box.text);
  assert.ok(box.text.includes(ctx.t("obchod.code.source.waiting")), box.text);
  assert.ok(box.find((node) => node.tag === "time" && node.attributes.datetime === waitingAt).length, box.text);
});

test("accounting exposes all its sections, matter detail and bank fields without counterparties", async () => {
  const replies = fixture();
  const fresh = (data) => ({ ...response(data, "synthetic", checkedAt, "fresh"), page: { next_cursor: null } });
  const sections = [
    ["matters", "matters", { id: 42, title: "Synthetic matter", status: "otvorena" }, "Synthetic matter"],
    ["deadlines", "deadlines", { title: "Synthetic deadline" }, "Synthetic deadline"],
    ["obligations", "obligations", { title: "Synthetic obligation" }, "Synthetic obligation"],
    ["turnover", "turnover", { ytd_upper: "6500.00" }, "6500.00"],
    ["parameters", "parameters", { title: "Synthetic parameter" }, "Synthetic parameter"],
    ["bank", "bank-entries", { account_tail: "7890", amount: "120.50", currency: "EUR", counterparty: "Hidden counterparty" }, "7890"],
    ["statements", "bank-statements", { account_tail: "5678", entries: 3, counterparty: "Hidden counterparty" }, "5678"],
  ];
  for (const [, path, data] of sections) replies.set(`/obchod/accounting/${path}`, fresh([data]));
  replies.set("/obchod/accounting/matters/42", fresh({ id: 42, title: "Synthetic matter", summary: "Synthetic matter detail",
    events: [{ event_at: checkedAt, event_type: "poznamka", content: "Synthetic matter event" }] }));
  const { ctx, calls } = await mockConsole("en", replies);
  const box = await renderView(ctx, "accounting");
  assert.ok(box.text.includes(ctx.t("obchod.subtitle.economy")), box.text);
  assert.ok(box.text.includes(ctx.fmt.money("6600.00", "EUR")), box.text);
  assert.deepEqual(calls, ["/obchod/accounting/summary"]);

  for (const [tab, path, , value] of sections) {
    await click(box, ctx, `obchod.tab.${tab}`);
    assert.equal(calls.at(-1), `/obchod/accounting/${path}`);
    assert.ok(box.text.includes(tab === "turnover" ? ctx.fmt.money(value, "EUR") : value), box.text);
    assert.ok(!box.text.includes("Hidden counterparty"), box.text);
    if (tab === "matters") {
      const [matter] = box.find((node) => node.tag === "button" && node.text.startsWith(value));
      await matter.attributes.onclick({ currentTarget: matter });
      assert.equal(calls.at(-1), "/obchod/accounting/matters/42");
      assert.ok(box.text.includes("Synthetic matter detail") && box.text.includes("Synthetic matter event"), box.text);
    }
  }
});
