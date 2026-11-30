// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
//
// Smoke test of the page script of the console module sales, called by run_sales_test.sh. A small fake DOM and a fake console context (the real
// catalogue of the module, strict: a missing key throws) run every view against the answers of the running test instances of the core
// (synthetic data). One line per check (OK/FAIL), exit code 1 on any failure.
// Usage: node smoke_sales_view.mjs <work folder of run_sales_test.sh> <repository root>
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const [WORK, ROOT] = process.argv.slice(2);
const PORTS = JSON.parse(fs.readFileSync(path.join(WORK, "ports.json"), "utf-8"));
const TOKENS = JSON.parse(fs.readFileSync(path.join(WORK, "tokens.json"), "utf-8"));
const MOD = path.join(ROOT, "console", "modules", "sales");
const CAT = JSON.parse(fs.readFileSync(path.join(MOD, "i18n", "sk.json"), "utf-8"));
Object.assign(CAT, { "value.unknown": "neznáme", "value.loading": "načítava sa", "error.generic": "chyba", "state.ok": "ok", "state.warn": "pozor", "state.crit": "chyba",
  "state.unknown": "neznáme", "state.sleep": "spí", "state.manual": "ručne" });
let okN = 0;
let badN = 0;
const check = (name, cond, detail = "") => {
  if (cond) okN += 1;
  else badN += 1;
  console.log((cond ? "OK   " : "FAIL ") + name + (cond ? "" : " :: " + String(detail).slice(0, 300)));
};

// ---- fake DOM
class Node_ {}
class Txt extends Node_ {
  constructor(s) { super(); this.data = String(s); }
  get text() { return this.data; }
}
class El extends Node_ {
  constructor(tag) { super(); this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.isConnected = true; this.value = ""; this.disabled = false; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(ev, fn) { this.on[ev] = fn; }
  append(...ks) { for (const k of ks.flat()) { if (k !== null && k !== undefined && k !== false) this.kids.push(k instanceof Node_ ? k : new Txt(k)); } }
  replaceChildren(...ks) { this.kids = []; this.append(...ks); }
  get text() { return this.kids.map((k) => k.text).join(" "); }
  find(pred, out = []) { if (pred(this)) out.push(this); for (const k of this.kids) if (k instanceof El) k.find(pred, out); return out; }
}
function h(tag, attrs, ...kids) {
  const el = new El(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.attrs.class = v;
    else if (k === "text") el.append(new Txt(v));
    else if (k.startsWith("on") && typeof v === "function") el.on[k.slice(2)] = v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  el.append(...kids);
  return el;
}
const t = (key, vars) => {
  let s = CAT[key];
  if (typeof s !== "string") throw new Error("missing catalogue key " + key);
  if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (vars[k] === undefined ? m : String(vars[k])));
  return s;
};
const has = (key) => typeof CAT[key] === "string";
const fmt = {
  time: (iso) => (iso ? String(iso).slice(0, 16).replace("T", " ") : null),
  date: (iso) => { if (!iso) return null; const d = new Date(String(iso).length === 10 ? iso + "T12:00:00Z" : iso); return Number.isNaN(d.getTime()) ? null : d.toISOString().slice(0, 10); },
  pct: (v) => (v === null || v === undefined ? null : v + " %"),
  money: (a, c) => (a === null || a === undefined ? null : a + " " + (c || "EUR")),
  num: (v) => (v === null || v === undefined ? null : String(v)),
};
const pending = [];
const ui = {
  glyph: (level, label) => h("span", { class: "nx-st nx-st--" + level, text: label || "state." + level }),
  facts: (rows) => { const dl = h("dl", { class: "nx-facts" }); for (const [k, v] of rows) { if (v !== undefined) dl.append(h("div", {}, h("dt", { text: t(k) }), h("dd", {}, v === null ? t("value.unknown") : v))); } return dl; },
  empty: (key, vars) => h("p", { class: "nx-empty", text: t(key, vars) }),
  timeEl: (iso, kind) => h("time", { datetime: iso, text: (kind === "date" ? fmt.date(iso) : fmt.time(iso)) || t("value.unknown") }),
  sourceLine: (at, source, freshness) => h("small", { class: "nx-source", text: [at, source, freshness].filter(Boolean).join(" · ") }),
  // every tab is rendered at once (the real one renders the chosen tab); the harness waits for all of them
  tabs: (det, defs) => {
    const panels = defs.map((d) => { t(d.key); const p = h("div", { class: "tabpanel" }); det.body.append(p); return p; });
    defs.forEach((d, i) => pending.push((async () => { const out = await d.render(); panels[i].replaceChildren(...(Array.isArray(out) ? out : [out])); })()));
    return { select() {} };
  },
};

// ---- the answers of the test instances, as the console gets them
function makeCtx(inst, opts = {}) {
  const log = [];
  const api = async (p) => {
    let url = p;
    if (opts.limit && /^\/sales\/(orders|contracts)(\?|$)/.test(p) && !p.includes("limit=")) url += (p.includes("?") ? "&" : "?") + "limit=" + opts.limit;
    log.push(url);
    const wait = opts.delay ? opts.delay(url) : 0;
    if (wait) await new Promise((r) => setTimeout(r, wait));
    if (opts.fail && opts.fail(url)) throw Object.assign(new Error("api"), { status: 503 });
    const res = await fetch("http://127.0.0.1:" + PORTS[inst] + "/api/v1" + url, { headers: { Authorization: "Bearer " + TOKENS.ceo } });
    const body = await res.json().catch(() => null);
    if (!res.ok || !body) throw Object.assign(new Error("http " + res.status), { status: res.status, url });
    const out = { data: body.data, page: body.page, meta: body.meta };
    return opts.patch ? opts.patch(url, out) || out : out;
  };
  return { log, ctx: { api, t, has, fmt, h, ui, locale: () => "sk", announce() {} } };
}

// the module script, run in a context whose clock stands still (the warning about a quiet source depends on the days since the last activity)
function loadModule(nowIso) {
  const fixed = Date.parse(nowIso);
  class FixedDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(fixed); }
    static now() { return fixed; }
  }
  let def = null;
  const sandbox = { window: { NexusConsole: { register(d) { def = d; return true; } } }, console, Date: FixedDate, setTimeout };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(MOD, "static", "sales.js"), "utf-8"), sandbox, { filename: "sales.js" });
  return def;
}

async function render(def, id, inst, opts) {
  pending.length = 0;
  const box = h("div", {});
  const c = makeCtx(inst, opts);
  await def.views[id].render(box, c.ctx);
  await Promise.all(pending.splice(0));
  return { box, c };
}
const alerts = (box) => box.find((e) => e.attrs.role === "alert").length;
const cls = (box, name) => box.find((e) => e.attrs.class === name);
const rowsOf = (box) => box.find((e) => e.tag === "tbody").reduce((n, b) => n + b.kids.length, 0);
const cats = (key, vars) => t(key, vars);

const def = loadModule("2026-12-15T12:00:00Z");
const VIEWS = ["overview", "clients", "opportunities", "offers", "orders", "prices"];
check("the script registers the module sales with its six views", !!def && def.id === "sales" && VIEWS.every((v) => def.views[v] && typeof def.views[v].render === "function"));

// ---- every view renders from the synthetic data, without an error, with its own content
const EXPECT = { overview: [cats("sales.area.contracts"), cats("sales.code.state.live")], clients: ["cl-0001", "Example Works"], opportunities: ["Example: web application for a small shop", "web, payments"],
  offers: ["of-0004", "Example: offer for the shop application"], orders: ["or-0008", "ct-0004"], prices: ["pl-redimo", "tpl-offer"] };
const rendered = {};
for (const v of VIEWS) {
  let out = null;
  let err = null;
  try { out = await render(def, v, "synth"); } catch (e) { err = e; }
  check("view " + v + " renders without an exception", !err, err && err.stack);
  if (!out) continue;
  rendered[v] = out;
  check("view " + v + " shows its content and no error", EXPECT[v].every((s) => out.box.text.includes(s)) && alerts(out.box) === 0, [alerts(out.box), out.box.text.slice(0, 200)]);
  if (v !== "overview") check("view " + v + " shows the read-only note", out.box.text.includes(cats("sales.readonly")));
}

// ---- the overview: areas, branches, the warning about a quiet source, the archive
const ov = rendered.overview.box;
check("the overview has a row for each of the six areas", ["clients", "opportunities", "offers", "orders", "contracts", "prices"].every((a) => ov.text.includes(cats("sales.area." + a))));
check("the overview has a column for each branch", ov.text.includes("Redimo") && ov.text.includes("Arealis"));
const warn = ov.find((e) => e.tag === "ul" && e.attrs.role === "status").flatMap((u) => u.kids);
check("the overview warns about a source quiet for more than 30 days (here the contracts only)", warn.length === 1 && warn[0].text.includes(cats("sales.area.contracts")), warn.map((w) => w.text));
const archive = cats("sales.archive_note_ceo", { date: "2026-11-22" });
check("the overview shows the archive with the date taken from the answer", ov.text.includes(archive) && ov.text.includes(cats("sales.code.state.archive")), ov.text.slice(0, 300));
const later = await render(loadModule("2027-06-01T12:00:00Z"), "overview", "synth");
const laterWarn = later.box.find((e) => e.tag === "ul" && e.attrs.role === "status").flatMap((u) => u.kids);
check("an archive is never warned about, every live area is", laterWarn.length === 4 && !laterWarn.some((w) => w.text.includes(cats("sales.area.opportunities"))), laterWarn.map((w) => w.text));
const wo = await render(def, "overview", "wait");
check("the overview says that the orders wait for their source", wo.box.text.includes(cats("sales.code.state.waiting")) && wo.box.text.includes(cats("sales.reason.waiting_for_source")));

// ---- the opportunities: the archive note, the columns, the filters
const op = rendered.opportunities.box;
check("the opportunities show the archive note", op.text.includes(archive));
const heads = op.find((e) => e.tag === "th").map((e) => e.text);
check("the opportunities show title, source, skills, budget, location, relevance, status and the times, and no agent", ["title", "source", "skills", "budget", "location", "relevance", "status", "discovered", "updated"]
  .every((k) => heads.includes(cats("sales.col." + k))) && !heads.some((x) => /agent/i.test(x)), heads);
const selects = op.find((e) => e.tag === "select");
check("the opportunities have a filter of the branch and of the state, each with the choice of all", selects.length === 2 && selects[0].text.includes(cats("sales.filter.all_branches")) && selects[1].text.includes(cats("sales.filter.all_statuses")));
{
  const { box, c } = await render(def, "opportunities", "synth");
  const [sel] = box.find((e) => e.tag === "select");
  sel.value = "arealis";
  await sel.on.change();
  check("the branch filter asks the API for that branch and shows its rows only", c.log.some((u) => /\/sales\/opportunities\?branch=arealis$/.test(u)) && box.text.includes("listing package for an office")
    && !box.text.includes("web application for a small shop"), c.log);
  const [, st] = box.find((e) => e.tag === "select");
  st.value = "won";
  await st.on.change();
  check("a filter without a match says so", box.text.includes(cats("sales.empty")) && alerts(box) === 0);
}
{
  // two filters changed quickly: the slow answer of the first must not replace the second
  const { box } = await render(def, "opportunities", "synth", { delay: (u) => (/branch=redimo/.test(u) ? 200 : 0) });
  const [sel] = box.find((e) => e.tag === "select");
  sel.value = "redimo";
  const first = sel.on.change();
  sel.value = "arealis";
  await sel.on.change();
  await first;
  check("an answer of an older filter does not overwrite the newer one", box.text.includes("listing package for an office") && !box.text.includes("web application for a small shop"));
}

// ---- every state and kind of a filter is accepted by the API
{
  const probe = { [cats("sales.filter.status")]: "status", [cats("sales.filter.kind")]: "kind", [cats("sales.filter.branch")]: "branch" };
  let bad = [];
  let asked = 0;
  for (const v of ["clients", "opportunities", "offers", "orders", "prices"]) {
    const { box, c } = await render(def, v, "synth");
    const lists = c.log.filter((u) => /^\/sales\/(clients|opportunities|offers|orders|contracts|price-lists|templates)$/.test(u));
    const bars = cls(box, "sa-filters");
    for (let i = 0; i < bars.length; i += 1) {
      for (const lab of bars[i].find((e) => e.tag === "label")) {
        const sel = bars[i].find((e) => e.tag === "select" && e.attrs.id === lab.attrs.for)[0];
        for (const o of sel.find((e) => e.tag === "option" && e.attrs.value)) {
          asked += 1;
          try { await c.ctx.api(lists[i] + "?" + probe[lab.text] + "=" + encodeURIComponent(o.attrs.value)); } catch (e) { bad.push(lists[i] + " " + probe[lab.text] + "=" + o.attrs.value); }
        }
      }
    }
  }
  check("every choice of every filter is accepted by the API (" + asked + " asked)", asked > 30 && !bad.length, bad);
}

// ---- the detail of a record, the versions of an offer, the items of a price list
async function openFirst(v, inst, needle, extraPath) {
  const { box, c } = await render(def, v, inst);
  const btn = box.find((e) => e.tag === "button" && e.attrs.class === "nx-linkbtn")[0];
  await btn.on.click();
  const detail = box.find((e) => e.attrs["aria-live"] === "polite")[0];
  check("the detail of the first record of " + v + " shows " + needle, detail.text.includes(needle) && alerts(box) === 0 && (!extraPath || c.log.some((u) => u.endsWith(extraPath))), [detail.text.slice(0, 200), c.log]);
}
await openFirst("clients", "synth", cats("sales.col.legal_basis"));
await openFirst("opportunities", "synth", "portal-a.example.org");
await openFirst("offers", "synth", cats("sales.sec.versions"), "/versions");
await openFirst("orders", "synth", cats("sales.col.invoice"));
await openFirst("prices", "synth", cats("sales.sec.items"), "/items");
{
  // two details opened quickly: the slow answer of the first must not replace the second
  const { box } = await render(def, "clients", "synth", { delay: (u) => (u.includes("/clients/cl-0001") ? 200 : 0) });
  const btns = box.find((e) => e.tag === "button" && e.attrs.class === "nx-linkbtn");
  const first = btns[0].on.click();
  await btns[1].on.click();
  await first;
  const detail = box.find((e) => e.attrs["aria-live"] === "polite")[0];
  check("an answer of an older detail does not overwrite the newer one", detail.text.includes("Example Studio") && !detail.text.includes("Example Works"), detail.text.slice(0, 200));
}

// ---- paging: a next page on request, its own source line, an error of a page is announced
{
  const { box } = await render(def, "orders", "synth", { limit: 4 });
  const panel = box.find((e) => e.attrs.class === "tabpanel")[0];
  const more = panel.find((e) => e.tag === "button" && e.attrs.class === "sa-more")[0];
  check("a list with more than one page offers the next page", !!more && panel.text.includes("or-0005") && !panel.text.includes("or-0004"), panel.text.slice(0, 200));
  await more.on.click();
  const src = panel.find((e) => e.attrs.class === "sa-sources")[0];
  check("the next page is added, with its own time and source", panel.text.includes("or-0003") && src.kids.length === 2, src.kids.length);
}
{
  const { box } = await render(def, "orders", "synth", { limit: 4, fail: (u) => u.includes("cursor=") });
  const more = box.find((e) => e.tag === "button" && e.attrs.class === "sa-more")[0];
  await more.on.click();
  check("a page that cannot be loaded is announced and can be tried again", alerts(box) === 1 && more.disabled === false, [alerts(box), more.disabled]);
}

// ---- the source does not answer, the area waits for its source
for (const v of VIEWS) {
  let out = null;
  try { out = await render(def, v, "synth", { fail: () => true }); } catch (e) { check("view " + v + " survives a source that does not answer", false, e.stack); continue; }
  check("view " + v + " shows an announced error when nothing answers", alerts(out.box) >= 1);
}
{
  const { box } = await render(def, "orders", "wait");
  check("an area that waits for its source says so instead of failing", box.text.includes(cats("sales.waiting_source")) && alerts(box) === 0);
}

// ---- an archive whose adapter names no reason does not attribute the stop to the CEO
{
  const strip = (u, out) => { if (u === "/sales/overview") out.data.areas.forEach((a) => { if (a.area === "opportunities") a.stop_reason = null; }); };
  const { box } = await render(def, "opportunities", "synth", { patch: strip });
  check("an archive without a stated reason shows its date and does not name the CEO", box.text.includes(cats("sales.archive_note", { date: "2026-11-22" })) && !box.text.includes("CEO"), box.text.slice(0, 200));
}

// ---- the tables under a detail are paged too (an installation may page by one record)
{
  const { box } = await render(def, "offers", "page1");
  await box.find((e) => e.tag === "button" && e.attrs.class === "nx-linkbtn")[0].on.click();
  const detail = box.find((e) => e.attrs["aria-live"] === "polite")[0];
  const moreBtn = () => detail.find((e) => e.tag === "button" && e.attrs.class === "sa-more");
  const lines = () => detail.find((e) => e.attrs.class === "sa-sources")[0].kids.length;
  check("the versions of an offer show one page and offer the next", moreBtn().length === 1 && lines() === 1, [moreBtn().length, lines()]);
  await moreBtn()[0].on.click();
  check("the next page of the versions is added with its own time and source", moreBtn().length === 0 && lines() === 2, [moreBtn().length, lines()]);
}
{
  const { box } = await render(def, "prices", "page1");
  await box.find((e) => e.tag === "button" && e.attrs.class === "nx-linkbtn")[0].on.click();
  const detail = box.find((e) => e.attrs["aria-live"] === "polite")[0];
  for (let i = 0; i < 2; i += 1) await detail.find((e) => e.tag === "button" && e.attrs.class === "sa-more")[0].on.click();
  const lines = detail.find((e) => e.attrs.class === "sa-sources")[0].kids.length;
  check("the items of a price list come page after page, a source line for each", detail.text.includes("project-package") && lines === 3, [lines, detail.text.slice(0, 200)]);
}

console.log("smoke checks of the page script: %d ok, %d failed", okN, badN);
process.exit(badN ? 1 : 0);
