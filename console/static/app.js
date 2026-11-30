// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
//
// nexus-console page (annex E, milestone M1, read only). Rules: no HTML strings (DOM nodes only), every text from the catalogue,
// every value with its measurement time and source, state never by colour alone, no writes.

const BASE = new URL("../", import.meta.url).pathname;
const LS_LOCALE = "nexus-locale";
const LS_FILTERS = "nexus-filters";
const LS_OPEN = "nexus-open";
const TZ = "Europe/Bratislava";
const CORE_VIEWS = ["tree", "devices", "projects", "skills"];
const BAR = [
  { id: "limits", from: "M1" }, { id: "payments", from: "M1" }, { id: "incidents", from: "M3" },
  { id: "approvals", from: "M2" }, { id: "to_classify", from: "M1" }, { id: "conflicts", from: "M1" },
];

const S = {
  config: null, session: null, locale: "sk", cat: {}, view: "tree", tree: null, treeIndex: new Map(),
  devices: null, projects: null, skills: null, selected: null, summaryEtag: null, summary: null,
  coreDownSince: null, lastOk: null, timer: null, backoff: 0, filters: new Set(), open: new Set(), modules: new Map(),
  paletteItems: [], detailToken: 0,
};

// ------------------------------------------------------------------ small helpers

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function t(key, vars) {
  let s = S.cat[key];
  if (typeof s !== "string") {
    console.warn("missing catalogue key", key);
    s = key;
  }
  if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (vars[k] === undefined || vars[k] === null ? m : String(vars[k])));
  return s;
}

function has(key) {
  return typeof S.cat[key] === "string";
}

function fold(s) {
  return String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

const fmt = {
  time(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    return new Intl.DateTimeFormat(S.locale, { timeZone: TZ, day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" }).format(d);
  },
  date(iso) {
    if (!iso) return null;
    const d = new Date(iso.length === 10 ? iso + "T12:00:00Z" : iso);
    if (Number.isNaN(d.getTime())) return null;
    return new Intl.DateTimeFormat(S.locale, { timeZone: TZ, weekday: "short", day: "numeric", month: "numeric", year: "numeric" }).format(d);
  },
  pct(v) {
    return v === null || v === undefined ? null : new Intl.NumberFormat(S.locale, { maximumFractionDigits: 0 }).format(v) + " %";
  },
  money(amount, currency) {
    if (amount === null || amount === undefined) return null;
    try {
      return new Intl.NumberFormat(S.locale, { style: "currency", currency: currency || "EUR" }).format(Number(amount));
    } catch {
      return amount + " " + (currency || "");
    }
  },
  num(v) {
    return v === null || v === undefined ? null : new Intl.NumberFormat(S.locale).format(v);
  },
};

function timeEl(iso, kind = "time") {
  const txt = kind === "date" ? fmt.date(iso) : fmt.time(iso);
  if (!txt) return h("span", { class: "nx-muted", text: t("value.unknown") });
  return h("time", { datetime: iso, title: "UTC " + iso, text: txt });
}

// state glyph: shape + word, never colour alone (E.11)
const LEVEL_WORD = { ok: "state.ok", warn: "state.warn", crit: "state.crit", unknown: "state.unknown", sleep: "state.sleep", manual: "state.manual" };

function glyph(level, label) {
  const lv = LEVEL_WORD[level] ? level : "unknown";
  return h("span", { class: "nx-st nx-st--" + lv },
    h("span", { class: "nx-st__shape", "aria-hidden": "true" }),
    h("span", { class: label ? "nx-st__word" : "nx-sr", text: label || t(LEVEL_WORD[lv]) }));
}

function freshLevel(f) {
  return f === "fresh" ? "ok" : f === "stale" || f === "unverified_24h" ? "warn" : "unknown";
}

// one measured value: value, time, source; unverified_24h gets the label of rule 73
function measured(stateObj, render) {
  if (!stateObj) return h("span", { class: "nx-muted", text: t("value.unknown") });
  const wrap = h("span", { class: "nx-measured" + (stateObj.freshness === "unverified_24h" ? " nx-old" : "") });
  if (stateObj.value === null || stateObj.value === undefined) {
    wrap.append(h("span", { class: "nx-muted", text: t("value.not_found", { reason: reasonText(stateObj.reason) }) }));
  } else {
    wrap.append(render ? render(stateObj.value) : String(stateObj.value));
  }
  wrap.append(" ", sourceLine(stateObj.measured_at, stateObj.source, stateObj.freshness));
  return wrap;
}

function sourceLine(at, source, freshness) {
  const el = h("small", { class: "nx-source" });
  if (freshness === "unverified_24h" && at) {
    el.append(glyph("warn", t("fresh.unverified", { when: fmt.time(at) })));
  } else if (at) {
    el.append(t("value.measured_at"), " ", timeEl(at));
  } else {
    el.append(t("value.never_measured"));
  }
  if (source) el.append(" · ", t("value.source"), " ", h("code", { text: source }));
  return el;
}

function reasonText(r) {
  if (!r) return t("reason.none");
  return has("reason." + r) ? t("reason." + r) : r;
}

function codeText(group, code) {
  if (code === null || code === undefined || code === "") return t("value.unknown");
  const k = group + "." + code;
  return has(k) ? t(k) : String(code);
}

function codeEl(group, code) {
  return h("span", { title: code === null || code === undefined ? null : String(code), text: codeText(group, code) });
}

function facts(rows) {
  const dl = h("dl", { class: "nx-facts" });
  for (const [k, v] of rows) {
    if (v === undefined) continue;
    dl.append(h("div", { class: "nx-fact" }, h("dt", { text: t(k) }), h("dd", {}, v === null ? h("span", { class: "nx-muted", text: t("value.unknown") }) : v)));
  }
  return dl;
}

function bar(pct, level) {
  const p = h("progress", { max: "100", value: pct === null || pct === undefined ? null : String(Math.min(100, Math.max(0, pct))), class: "nx-progress nx-progress--" + (level || "unknown") });
  p.setAttribute("aria-label", pct === null || pct === undefined ? t("value.unknown") : fmt.pct(pct));
  return p;
}

function empty(key, vars) {
  return h("p", { class: "nx-empty", text: t(key, vars) });
}

function announce(text) {
  const live = $("[data-nx-live]");
  live.textContent = "";
  window.setTimeout(() => { live.textContent = text; }, 50);
}

// ------------------------------------------------------------------ API

class ApiError extends Error {
  constructor(status, code, detail) {
    super(code);
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

async function api(path, opts = {}) {
  const headers = { "X-Nexus-Console": "1", Accept: "application/json" };
  if (opts.etag) headers["If-None-Match"] = opts.etag;
  let r;
  try {
    r = await fetch(BASE + "api/v1" + path, { headers, credentials: "same-origin", cache: "no-store" });
  } catch {
    coreDown();
    throw new ApiError(0, "network", "");
  }
  if (r.status === 304) return { notModified: true, etag: opts.etag };
  let body = null;
  try {
    body = await r.json();
  } catch {
    body = null;
  }
  if (r.ok) {
    coreUp();
    return { data: body?.data, page: body?.page, meta: body?.meta, etag: r.headers.get("ETag") };
  }
  const code = body?.error?.code || "http_" + r.status;
  if (r.status === 401) signedOut();
  else if (r.status === 503 || r.status === 502) coreDown();
  throw new ApiError(r.status, code, body?.error?.detail || "");
}

async function apiAll(path, max = 10) {
  const out = [];
  let cursor = null;
  for (let i = 0; i < max; i += 1) {
    const sep = path.includes("?") ? "&" : "?";
    const res = await api(path + sep + "limit=200" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
    out.push(...(Array.isArray(res.data) ? res.data : []));
    cursor = res.page?.next_cursor;
    if (!cursor) break;
  }
  return out;
}

// ------------------------------------------------------------------ banners: core down, signed out

function banner(kind, text, action) {
  const b = $("[data-nx-banner]");
  b.replaceChildren();
  if (!kind) {
    b.hidden = true;
    return;
  }
  b.dataset.kind = kind;
  b.append(glyph(kind === "down" ? "crit" : "warn"), " ", h("span", { text }));
  if (action) b.append(" ", action);
  b.hidden = false;
}

function coreDown() {
  if (!S.coreDownSince) S.coreDownSince = new Date().toISOString();
  document.body.classList.add("nx-stale");
  banner("down", t("error.core_down", { since: fmt.time(S.coreDownSince), last: S.lastOk ? fmt.time(S.lastOk) : t("value.unknown") }));
}

function coreUp() {
  S.lastOk = new Date().toISOString();
  if (S.coreDownSince) {
    S.coreDownSince = null;
    document.body.classList.remove("nx-stale");
    banner(null);
  }
}

function signedOut() {
  banner("auth", t("error.signed_out"), h("a", { class: "nx-btn", href: BASE + "login?lang=" + S.locale, text: t("auth.login_again") }));
}

// ------------------------------------------------------------------ catalogue and language

async function loadCatalogue(loc) {
  const r = await fetch(BASE + "i18n/" + loc + ".json", { credentials: "same-origin" });
  if (!r.ok) throw new Error("catalogue");
  S.cat = await r.json();
  S.locale = loc;
  document.documentElement.lang = loc;
}

function applyStaticTexts() {
  for (const el of $$("[data-i18n]")) el.textContent = t(el.dataset.i18n);
  for (const el of $$("[data-i18n-aria]")) el.setAttribute("aria-label", t(el.dataset.i18nAria));
  for (const el of $$("[data-i18n-placeholder]")) el.setAttribute("placeholder", t(el.dataset.i18nPlaceholder));
  document.title = t("app.title");
  // the pinned theme switch and brand come from the web in Slovak: their texts follow the catalogue
  const logo = $(".rd-header__logo");
  if (logo) logo.setAttribute("aria-label", t("header.home"));
  for (const el of $$("[data-rd-studio-theme]")) {
    const lab = $(".rd-theme-toggle__sr-only", el);
    if (lab) lab.textContent = t("theme.label");
    const tip = $(".rd-tooltip", el);
    if (tip) tip.textContent = t("theme.label");
    for (const opt of $$("[data-rd-theme-value]", el)) {
      const v = opt.dataset.rdThemeValue;
      opt.dataset.rdThemeLabel = t("theme." + v);
      const l = $(".rd-theme-toggle__option-label", opt);
      if (l) l.textContent = t("theme." + v);
      if (opt.getAttribute("aria-selected") === "true") {
        const cur = $("[data-rd-theme-trigger-label]", el);
        if (cur) cur.textContent = t("theme." + v).toLocaleLowerCase(S.locale);
      }
    }
  }
  $("[data-nx-lang] .nx-lang__code").textContent = S.locale.toUpperCase();
  for (const a of $$("[data-nx-login]")) a.href = BASE + "login?lang=" + S.locale;
}

function pickLocale() {
  const avail = S.config.locales;
  let stored = null;
  try { stored = localStorage.getItem(LS_LOCALE); } catch { stored = null; }
  if (stored && avail.includes(stored)) return stored;
  for (const l of navigator.languages || []) {
    const c = String(l).slice(0, 2).toLowerCase();
    if (avail.includes(c)) return c;
  }
  return S.config.default_locale;
}

function setupLanguage() {
  const root = $("[data-nx-lang]");
  const trig = $("[data-nx-lang-trigger]", root);
  const list = $("[data-nx-lang-list]", root);
  const close = (focus) => { list.hidden = true; trig.setAttribute("aria-expanded", "false"); if (focus) trig.focus(); };
  const choose = async (loc) => {
    try { localStorage.setItem(LS_LOCALE, loc); } catch { /* private mode */ }
    await loadCatalogue(loc);
    applyStaticTexts();
    renderLangList();
    close(true);
    renderAll();
  };
  const renderLangList = () => {
    list.replaceChildren(...S.config.locales.map((loc) => h("li", {
      role: "option", tabindex: "-1", "data-value": loc, "aria-selected": String(loc === S.locale), class: "nx-lang__opt",
      lang: loc, onclick: () => choose(loc),
      onkeydown: (e) => {
        const opts = $$("[role=option]", list);
        const i = opts.indexOf(e.currentTarget);
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(loc); }
        else if (e.key === "ArrowDown") { e.preventDefault(); opts[Math.min(opts.length - 1, i + 1)].focus(); }
        else if (e.key === "ArrowUp") { e.preventDefault(); opts[Math.max(0, i - 1)].focus(); }
        else if (e.key === "Escape") { e.preventDefault(); close(true); }
      },
    }, h("span", { class: "nx-lang__code", text: loc.toUpperCase() }), " ", t("lang." + loc))));
  };
  renderLangList();
  trig.addEventListener("click", () => {
    const open = list.hidden;
    list.hidden = !open;
    trig.setAttribute("aria-expanded", String(open));
    if (open) ($("[aria-selected=true]", list) || $("[role=option]", list))?.focus();
  });
  document.addEventListener("click", (e) => { if (!root.contains(e.target)) close(false); });
}

// ------------------------------------------------------------------ module registry (docs/modules.md)

window.NexusConsole = Object.freeze({
  version: "1",
  register(def) {
    if (!def || typeof def.id !== "string" || !S.config?.modules.some((m) => m.id === def.id)) {
      console.warn("module not enabled in the configuration", def && def.id);
      return false;
    }
    if (S.modules.has(def.id)) return false;
    S.modules.set(def.id, def);
    if (S.session?.authenticated) renderViews();
    return true;
  },
  context() {
    return moduleContext();
  },
});

function moduleContext() {
  return Object.freeze({
    api: (path) => api(path), apiAll, t, has, fmt, h, ui: { glyph, measured, sourceLine, facts, bar, empty, timeEl, codeEl, tabs },
    openNode: (id) => selectNode(id), locale: () => S.locale, announce,
  });
}

function moduleViews() {
  const out = [];
  for (const m of S.config.modules) {
    for (const v of m.views) out.push({ id: m.id + ":" + v.id, module: m.id, view: v.id, title_key: v.title_key, milestone: v.milestone });
  }
  return out;
}

// ------------------------------------------------------------------ bar

function renderBar(summary) {
  const list = $("[data-nx-bar-list]");
  list.replaceChildren();
  for (const b of BAR) {
    const s = summary?.[b.id];
    let count = null;
    let level = "unknown";
    let when = null;
    if (b.id === "limits" && s) { count = s.attention; level = s.by_level?.crit ? "crit" : s.attention ? "warn" : "ok"; when = s.measured_at; }
    if (b.id === "payments" && s) { count = s.attention; level = s.failed || s.overdue ? "crit" : s.attention ? "warn" : "ok"; when = s.measured_at; }
    if (b.id === "incidents" && s) { count = s.open; level = "unknown"; }
    if (b.id === "to_classify" && s) { count = s.count; level = s.count ? "warn" : "ok"; when = s.measured_at; }
    if (b.id === "conflicts" && s) { count = s.open; level = s.open ? "warn" : "ok"; when = s.measured_at; }
    const disabled = b.from !== "M1";
    const btn = h("button", {
      type: "button", class: "nx-barbtn" + (disabled ? " nx-barbtn--off" : ""), "data-nx-bar-btn": b.id,
      "aria-disabled": disabled ? "true" : null, "aria-pressed": S.view === "bar:" + b.id ? "true" : "false",
      onclick: () => (disabled ? announce(t("bar.from", { m: b.from })) : openBarList(b.id)),
    }, disabled ? glyph("sleep") : glyph(level), h("span", { class: "nx-barbtn__label", text: t("bar." + b.id) }),
    h("span", { class: "nx-barbtn__count", text: disabled ? t("bar.from", { m: b.from }) : count === null ? "–" : fmt.num(count) }));
    if (when) btn.title = t("value.measured_at") + " " + fmt.time(when);
    list.append(h("li", {}, btn));
  }
}

async function refreshSummary() {
  window.clearTimeout(S.timer);
  if (document.hidden || !S.session?.authenticated) return;
  try {
    const r = await api("/summary", { etag: S.summaryEtag });
    if (!r.notModified) {
      S.summary = r.data;
      S.summaryEtag = r.etag;
      renderBar(S.summary);
    }
    S.backoff = 0;
  } catch {
    S.backoff = Math.min(600, Math.max(60, S.backoff * 2 || 60));
  }
  const every = (S.backoff || S.config.refresh_s || 60) * 1000;
  S.timer = window.setTimeout(refreshSummary, every);
}

async function openBarList(id) {
  setView("bar:" + id, false);
  const det = detailStart(t("bar." + id));
  try {
    if (id === "limits") await listLimits(det);
    else if (id === "payments") await listPayments(det);
    else if (id === "to_classify") await listToClassify(det);
    else if (id === "conflicts") await listConflicts(det);
  } catch (e) {
    detailError(det, e);
  }
  $$("[data-nx-bar-btn]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.nxBarBtn === id)));
}

const LEVEL_ORDER = { crit: 0, warn: 1, unknown: 2, ok: 3 };

async function listLimits(det) {
  const seats = await apiAll("/seats");
  if (!det.alive()) return;
  seats.sort((a, b) => (LEVEL_ORDER[a.limit?.level] ?? 2) - (LEVEL_ORDER[b.limit?.level] ?? 2) || (b.limit?.max_used_pct ?? -1) - (a.limit?.max_used_pct ?? -1));
  if (!seats.length) return det.body.append(empty("empty.seats"));
  const ul = h("ul", { class: "nx-rows", role: "list" });
  for (const s of seats) {
    const lv = s.status?.value === "exhausted" || s.status?.value === "blocked" ? "crit" : s.limit?.level || "unknown";
    const row = h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph(lv), h("button", { type: "button", class: "nx-linkbtn", text: s.product + (s.plan_label ? " · " + s.plan_label : ""), onclick: () => selectSeat(s.id) }),
        h("span", { class: "nx-muted", text: s.seat_key })),
      windowsTable(s.windows || []));
    ul.append(row);
  }
  det.body.append(ul);
}

function windowsTable(windows) {
  if (!windows.length) return empty("empty.no_limit_measurement");
  const tb = h("table", { class: "nx-table" }, h("thead", {}, h("tr", {},
    ...["limit.window", "limit.used", "limit.resets", "limit.measured"].map((k) => h("th", { scope: "col", text: t(k) })))));
  const body = h("tbody");
  for (const w of windows) {
    const u = w.used_pct || {};
    const lv = u.value === null || u.value === undefined ? "unknown" : u.value >= 100 ? "crit" : u.value >= 80 ? "warn" : "ok";
    body.append(h("tr", {},
      h("th", { scope: "row", text: codeText("window", w.window_kind) }),
      h("td", { "data-value": u.value ?? "" }, bar(u.value, lv), " ", u.value === null || u.value === undefined ? h("span", { class: "nx-muted", text: reasonText(u.reason) }) : fmt.pct(u.value)),
      h("td", {}, w.resets_at ? timeEl(w.resets_at) : h("span", { class: "nx-muted", text: t("value.unknown") })),
      h("td", {}, sourceLine(u.measured_at, u.source, u.freshness))));
  }
  tb.append(body);
  return tb;
}

async function listPayments(det) {
  const r = await api("/payments?within_days=30");
  if (!det.alive()) return;
  const d = r.data || {};
  const cal = h("section", { class: "nx-section", "aria-labelledby": "nx-pay-cal" }, h("h3", { id: "nx-pay-cal", text: t("payments.calendar", { days: d.within_days || 30 }) }));
  if (!(d.upcoming || []).length) cal.append(empty("empty.payments"));
  else {
    const byDate = new Map();
    for (const s of d.upcoming) {
      const k = s.payment?.next_expected || "";
      if (!byDate.has(k)) byDate.set(k, []);
      byDate.get(k).push(s);
    }
    const ol = h("ol", { class: "nx-calendar", role: "list" });
    for (const [date, subs] of byDate) {
      ol.append(h("li", { class: "nx-calendar__day" }, h("h4", {}, timeEl(date, "date")),
        h("ul", { role: "list", class: "nx-rows" }, ...subs.map(paymentRow))));
    }
    cal.append(ol);
  }
  const prob = h("section", { class: "nx-section", "aria-labelledby": "nx-pay-prob" }, h("h3", { id: "nx-pay-prob", text: t("payments.problems") }));
  if (!(d.problems || []).length) prob.append(empty("empty.payment_problems"));
  else prob.append(h("ul", { role: "list", class: "nx-rows" }, ...d.problems.map(paymentRow)));
  det.body.append(cal, prob);
}

function paymentLevel(s) {
  const st = s.payment?.status?.value;
  if (st === "failed" || st === "overdue") return "crit";
  if (s.payment?.evidence_level === "unverified" || (s.payment?.days_until !== null && s.payment?.days_until <= 7)) return "warn";
  return st === "paid" ? "ok" : "unknown";
}

function paymentRow(s) {
  const p = s.payment || {};
  const price = p.price || {};
  return h("li", { class: "nx-row" },
    h("div", { class: "nx-row__head" }, glyph(paymentLevel(s)),
      h("button", { type: "button", class: "nx-linkbtn", text: (s.provider?.name || s.provider?.key || "") + " · " + s.plan_name, onclick: () => showSubscription(s) })),
    facts([
      ["payment.expected", p.next_expected ? timeEl(p.next_expected, "date") : null],
      ["payment.amount", price.amount === null || price.amount === undefined ? null : fmt.money(price.amount, price.currency)],
      ["payment.status", measured(p.status, (v) => codeText("pay", v))],
      ["payment.evidence", codeEl("evidence", p.evidence_level)],
    ]));
}

function showSubscription(s) {
  const det = detailStart((s.provider?.name || "") + " · " + s.plan_name, "subscription");
  const p = s.payment || {};
  const price = p.price || {};
  det.body.append(facts([
    ["sub.provider", s.provider?.name || s.provider?.key || null],
    ["sub.plan", s.plan_name],
    ["sub.account", s.account_label],
    ["sub.billing", codeEl("billing", s.billing_kind)],
    ["payment.amount", price.amount === null || price.amount === undefined ? null : fmt.money(price.amount, price.currency)],
    ["sub.cadence", codeEl("cadence", price.cadence)],
    ["payment.expected", p.next_expected ? h("span", {}, timeEl(p.next_expected, "date"), " ", h("small", { class: "nx-muted", text: t("payment.expected_note") })) : null],
    ["payment.status", measured(p.status, (v) => codeText("pay", v))],
    ["payment.evidence", codeEl("evidence", p.evidence_level)],
    ["sub.last_charge", s.last_charge ? h("span", {}, timeEl(s.last_charge.occurred_at, "date"), " · ", fmt.money(s.last_charge.amount, s.last_charge.currency) || "",
      " · ", t(s.last_charge.confirmed ? "payment.confirmed" : "payment.not_confirmed")) : null],
    ["sub.payer", s.payer_label],
  ]));
}

async function listToClassify(det) {
  const devs = await apiAll("/devices?to_classify=1");
  if (!det.alive()) return;
  if (!devs.length) return det.body.append(empty("empty.to_classify"));
  det.body.append(h("p", { class: "nx-muted", text: t("classify.from_m2") }),
    h("ul", { role: "list", class: "nx-rows" }, ...devs.map((d) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph("warn"), h("button", { type: "button", class: "nx-linkbtn", text: d.display_name, onclick: () => selectDevice(d.id) })),
      facts([["device.kind", d.device_kind], ["device.seen", measured(d.status, (v) => codeText("dstatus", v))]])))));
}

async function listConflicts(det) {
  const rows = await apiAll("/conflicts?decision=open");
  if (!det.alive()) return;
  if (!rows.length) return det.body.append(empty("empty.conflicts"));
  det.body.append(h("p", { class: "nx-muted", text: t("conflict.from_m2") }),
    h("ul", { role: "list", class: "nx-rows" }, ...rows.map((c) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph(c.severity === "high" ? "crit" : "warn"), h("strong", { text: codeText("conflict", c.conflict_type) }),
        h("span", { class: "nx-muted", text: (c.entity?.type || "") + " " + (c.entity?.key || "") + (c.field_name ? " · " + c.field_name : "") })),
      facts([
        ["conflict.a", c.a ? h("span", {}, h("code", { text: c.a.source }), " ", c.value_hidden ? t("conflict.hidden") : (c.a.value ?? "")) : null],
        ["conflict.b", c.b ? h("span", {}, h("code", { text: c.b.source }), " ", c.value_hidden ? t("conflict.hidden") : (c.b.value ?? "")) : undefined],
        ["conflict.proposal", c.proposed_resolution],
        ["conflict.found", timeEl(c.created_at)],
      ])))));
}

// ------------------------------------------------------------------ detail pane

function detailStart(title, kind) {
  S.detailToken += 1;
  const token = S.detailToken;
  const root = $("[data-nx-detail]");
  const body = h("div", { class: "nx-detail__body" });
  const head = h("header", { class: "nx-detail__head" },
    h("button", { type: "button", class: "nx-ctl nx-back", "data-nx-show": "tree", onclick: () => showPane("tree"), text: t("mobile.back") }),
    h("h1", { class: "nx-detail__title", tabindex: "-1", text: title }), kind ? h("span", { class: "nx-chip", text: t("type." + kind) }) : null);
  root.replaceChildren(head, body);
  showPane("detail");
  $(".nx-detail__title", root).focus({ preventScroll: true });
  return { body, head, alive: () => token === S.detailToken };
}

function detailError(det, e) {
  if (!det.alive()) return;
  const code = e instanceof ApiError ? e.code : "internal_error";
  det.body.append(h("p", { class: "nx-error", role: "alert" }, glyph("crit"), " ", t(has("error." + code) ? "error." + code : "error.generic")));
}

function tabs(det, defs, initial) {
  const list = h("div", { class: "nx-tabs", role: "tablist", "aria-label": t("tabs.label") });
  const panel = h("div", { class: "nx-tabpanel", role: "tabpanel", tabindex: "0" });
  const btns = [];
  const select = async (i, focus) => {
    btns.forEach((b, j) => { b.setAttribute("aria-selected", String(i === j)); b.tabIndex = i === j ? 0 : -1; });
    panel.setAttribute("aria-labelledby", btns[i].id);
    panel.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
    if (focus) btns[i].focus();
    const d = defs[i];
    if (d.from && d.from !== "M1") {
      panel.replaceChildren(h("p", { class: "nx-muted" }, glyph("sleep"), " ", t("tab.from", { m: d.from })));
      return;
    }
    try {
      const out = await d.render();
      if (!det.alive()) return;
      panel.replaceChildren(...(Array.isArray(out) ? out : [out]));
    } catch (e) {
      panel.replaceChildren();
      detailError({ body: panel, alive: det.alive }, e);
    }
  };
  defs.forEach((d, i) => {
    const id = "nx-tab-" + S.detailToken + "-" + i;
    const b = h("button", {
      type: "button", role: "tab", id, class: "nx-tab", "aria-controls": "nx-tabpanel-" + S.detailToken,
      onclick: () => select(i, false),
      onkeydown: (e) => {
        if (e.key === "ArrowRight") { e.preventDefault(); select((i + 1) % defs.length, true); }
        else if (e.key === "ArrowLeft") { e.preventDefault(); select((i - 1 + defs.length) % defs.length, true); }
        else if (e.key === "Home") { e.preventDefault(); select(0, true); }
        else if (e.key === "End") { e.preventDefault(); select(defs.length - 1, true); }
      },
    }, t(d.key), d.from && d.from !== "M1" ? h("small", { class: "nx-muted", text: " " + t("bar.from", { m: d.from }) }) : null);
    btns.push(b);
    list.append(b);
  });
  panel.id = "nx-tabpanel-" + S.detailToken;
  det.body.append(list, panel);
  select(Math.max(0, initial || 0), false);
  return { select };
}

// ------------------------------------------------------------------ details by node type

function nodeOf(id) {
  return S.treeIndex.get(id);
}

async function selectNode(id) {
  const n = nodeOf(id);
  S.selected = id;
  markSelected(id);
  if (!n) return;
  if (n.type === "seat") return selectSeat(n.ref, n);
  if (n.type === "agent") return selectAgent(n.ref);
  if (n.type === "device") return selectDevice(n.ref);
  if (n.type === "project") return selectProject(n.ref);
  if (n.type === "bot") return showPlain(n);
  return showPlain(n);
}

function parentsOf(id) {
  return (S.tree?.parents.get(id) || []).map(nodeOf).filter(Boolean);
}

function historyTab(entity, ref) {
  return {
    key: "tab.history", render: async () => {
      const r = await api("/history?entity=" + entity + "&id=" + ref);
      const v = r.data?.versions || [];
      if (!v.length) return empty("empty.history", { reason: reasonText(r.meta?.reason) });
      return h("ol", { class: "nx-rows", role: "list" }, ...v.map((x) => h("li", { class: "nx-row" },
        h("div", { class: "nx-row__head" }, timeEl(x.recorded_at), h("code", { class: "nx-muted", text: (r.data.source?.table || "") + " · " + String(x.row_hash).slice(0, 12) })))));
    },
  };
}

function showPlain(n) {
  const det = detailStart(n.label, n.type);
  const a = n.attrs || {};
  const rows = [["field.key", h("code", { text: n.key })]];
  if (a.kind) rows.push(["field.kind", codeEl("pkind", a.kind)]);
  if (a.unit_kind) rows.push(["field.kind", codeEl("ukind", a.unit_kind)]);
  if (a.role_kind) rows.push(["field.kind", codeEl("rkind", a.role_kind)]);
  if (a.bot_kind) rows.push(["field.kind", codeEl("bkind", a.bot_kind)], ["bot.controlled_by", a.controlled_by]);
  if (a.status) rows.push(["field.status", measured(a.status, (v) => codeText("astatus", v))]);
  const kids = (S.tree?.children.get(n.id) || []).map(nodeOf).filter(Boolean);
  tabs(det, [
    { key: "tab.overview", render: () => [facts(rows), kids.length ? h("ul", { class: "nx-rows", role: "list" }, ...kids.map((k) => h("li", { class: "nx-row" },
      h("button", { type: "button", class: "nx-linkbtn", text: k.label, onclick: () => selectNode(k.id) }), " ", h("span", { class: "nx-chip", text: t("type." + k.type) })))) : null] },
    historyTab(n.type === "org_unit" ? "org_unit" : n.type, n.ref),
  ]);
}

async function selectSeat(seatId, node) {
  // a seat in the tree hangs under its agent: the agent detail shows seat, limits and payment in one place (E.10 #2)
  const agentNode = node ? parentsOf(node.id).find((p) => p.type === "agent") : null;
  if (agentNode) return selectAgent(agentNode.ref, 0);
  const det = detailStart(t("type.seat"), "seat");
  try {
    const r = await api("/seats/" + seatId + "/limits");
    if (!det.alive()) return;
    const d = r.data;
    det.head.querySelector(".nx-detail__title").textContent = d.seat.product + (d.seat.plan_label ? " · " + d.seat.plan_label : "");
    det.body.append(limitSummary(d.limit), windowsTable(d.latest || []));
  } catch (e) {
    detailError(det, e);
  }
}

function limitSummary(l) {
  if (!l) return empty("empty.no_limit_measurement");
  return h("div", { class: "nx-limitsum" }, glyph(l.level),
    h("strong", { text: l.max_used_pct === null || l.max_used_pct === undefined ? t("limit.not_measured") : fmt.pct(l.max_used_pct) }),
    l.window_kind ? h("span", { class: "nx-muted", text: " " + codeText("window", l.window_kind) }) : null, " ",
    sourceLine(l.measured_at, l.source, l.freshness));
}

async function selectAgent(id, tabIndex) {
  const n = S.treeIndex.get("agent:" + id);
  const det = detailStart(n ? n.label : t("type.agent"), "agent");
  let a;
  try {
    a = (await api("/agents/" + id)).data;
  } catch (e) {
    return detailError(det, e);
  }
  if (!det.alive()) return;
  det.head.querySelector(".nx-detail__title").textContent = a.display_name;
  const seat = a.seat || {};
  const sub = a.subscription;
  const manual = a.autonomy_level === 3;
  const statusLv = manual ? "manual" : ["sleeping", "paused", "suspended"].includes(a.status?.value) ? "sleep" : seat.limit?.level || "unknown";
  det.head.append(glyph(statusLv, codeText("astatus", a.status?.value)));
  tabs(det, [
    { key: "tab.overview", render: () => [
      limitSummary(seat.limit),
      facts([
        ["agent.provider", seat.provider?.key || null],
        ["agent.plan", seat.product ? seat.product + (seat.plan_label ? " · " + seat.plan_label : "") : null],
        ["agent.family", a.model_family],
        ["agent.device", a.device ? h("button", { type: "button", class: "nx-linkbtn nx-devlink", onclick: () => selectDevice(a.device.id) },
          a.device.display_name + " · " + (a.device.device_class || "")) : null],
        ["agent.autonomy", a.autonomy_level ? t("autonomy." + a.autonomy_level) : null],
        ["agent.trust", a.trust_level],
        ["agent.status", measured(a.status, (v) => codeText("astatus", v))],
        ["payment.expected", sub?.payment?.next_expected ? h("span", {}, timeEl(sub.payment.next_expected, "date"), " · ", codeEl("evidence", sub.payment.evidence_level)) : null],
        ["payment.status", sub ? measured(sub.payment?.status, (v) => codeText("pay", v)) : null],
      ]),
      manual ? h("p", { class: "nx-note" }, glyph("manual"), " ", t("agent.manual_only")) : null,
      h("p", { class: "nx-muted" }, glyph("sleep"), " ", t("agent.actions_from_m2")),
    ] },
    { key: "tab.limits", render: () => [limitSummary(seat.limit), windowsTable(seat.windows || [])] },
    { key: "tab.payment", render: () => (sub ? paymentRowDetail(sub) : empty("empty.no_subscription")) },
    { key: "tab.sessions", render: () => (a.sessions?.length ? h("ul", { class: "nx-rows", role: "list" }, ...a.sessions.map((s) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, h("strong", { text: s.product + (s.version ? " " + s.version : "") }),
        h("button", { type: "button", class: "nx-linkbtn", text: s.device_key, onclick: () => selectDevice(s.device_id) })),
      facts([["session.auth", measured(s.auth_state, (v) => codeText("auth", v))]])))) : empty("empty.sessions")) },
    { key: "tab.skills", render: () => empty("empty.skills_from_m3") },
    { key: "tab.projects", render: () => (a.projects?.length ? h("ul", { class: "nx-rows", role: "list" }, ...a.projects.map((p) => h("li", { class: "nx-row" },
      h("button", { type: "button", class: "nx-linkbtn", text: p.display_name, onclick: () => selectProject(p.project_id) }), " ",
      h("span", { class: "nx-chip", text: codeText("mrole", p.member_role) })))) : empty("empty.projects")) },
    historyTab("agent", id),
    { key: "tab.actions", from: "M2", render: () => null },
  ], tabIndex || 0);
}

function paymentRowDetail(s) {
  const wrap = h("div");
  const p = s.payment || {};
  const price = p.price || {};
  wrap.append(facts([
    ["sub.plan", s.plan_name], ["sub.account", s.account_label],
    ["payment.amount", price.amount === null || price.amount === undefined ? null : fmt.money(price.amount, price.currency)],
    ["sub.cadence", codeEl("cadence", price.cadence)],
    ["payment.expected", p.next_expected ? timeEl(p.next_expected, "date") : null],
    ["payment.status", measured(p.status, (v) => codeText("pay", v))],
    ["payment.evidence", codeEl("evidence", p.evidence_level)],
  ]));
  return wrap;
}

async function selectDevice(id) {
  const det = detailStart(t("type.device"), "device");
  let d;
  try {
    d = (await api("/devices/" + id)).data;
  } catch (e) {
    return detailError(det, e);
  }
  if (!det.alive()) return;
  det.head.querySelector(".nx-detail__title").textContent = d.display_name;
  const st = d.status?.value;
  det.head.append(glyph(st === "active" ? freshLevel(d.status.freshness) : st === "sleeping" ? "sleep" : st === "offline" ? "crit" : "unknown", codeText("dstatus", st)));
  const c = d.capacity || {};
  tabs(det, [
    { key: "tab.overview", render: () => [facts([
      ["device.class", d.device_class ? h("span", { class: "nx-chip", text: d.device_class + " · " + codeText("dclass", d.device_class) }) : null],
      ["device.kind", d.device_kind],
      ["device.os", d.os?.name ? d.os.name + (d.os.version ? " " + d.os.version : "") : null],
      ["device.use", codeEl("use", d.agent_use)],
      ["device.consent", codeEl("consent", d.user_consent?.value)],
      ["device.parent", d.parent ? h("button", { type: "button", class: "nx-linkbtn", text: d.parent.display_name, onclick: () => selectDevice(d.parent.id) }) : undefined],
      ["device.vmid", d.pve_vmid ?? undefined],
      ["device.seen", measured(d.status, (v) => codeText("dstatus", v))],
      ["device.addresses", d.interfaces?.length ? h("ul", { class: "nx-plain", role: "list" }, ...d.interfaces.map((i) => h("li", {},
        h("code", { text: i.mac }), " ", i.last_ip?.value ? h("code", { text: i.last_ip.value }) : null, " ", sourceLine(i.last_ip?.measured_at, null, i.last_ip?.freshness)))) : null],
    ]), d.conflicts?.length ? h("section", { class: "nx-section" }, h("h3", { text: t("device.conflicts") }),
      h("ul", { class: "nx-rows", role: "list" }, ...d.conflicts.map((x) => h("li", { class: "nx-row" }, glyph("warn"), " ", codeText("conflict", x.conflict_type), " · ",
        x.field_name || "", " · ", x.proposed_resolution || "")))) : null] },
    { key: "tab.capacity", render: () => (c.measured_at ? [facts([
      ["cap.cpu", [c.cpu?.model, c.cpu?.cores ? t("cap.cores", { n: c.cpu.cores }) : null, c.cpu?.threads ? t("cap.threads", { n: c.cpu.threads }) : null].filter(Boolean).join(" · ") || null],
      ["cap.ram", c.ram_mb?.total ? t("cap.ram_value", { total: fmt.num(Math.round(c.ram_mb.total / 1024)), free: c.ram_mb.free === null || c.ram_mb.free === undefined ? "?" : fmt.num(Math.round(c.ram_mb.free / 1024)) }) : null],
      ["cap.disk", c.disk?.used_pct === null || c.disk?.used_pct === undefined ? null : h("span", {}, bar(c.disk.used_pct, c.disk.used_pct >= 90 ? "crit" : c.disk.used_pct >= 80 ? "warn" : "ok"), " ", fmt.pct(c.disk.used_pct))],
      ["cap.battery", c.battery?.pct === null || c.battery?.pct === undefined ? null : h("span", {}, glyph(c.battery.pct <= 10 ? "crit" : c.battery.pct <= 30 ? "warn" : "ok"), " ", fmt.pct(c.battery.pct), c.battery.on_battery ? " · " + t("cap.on_battery") : "")],
      ["cap.sessions", c.sessions?.allowed_max ? t("cap.sessions_value", { allowed: c.sessions.allowed_max, measured: c.sessions.measured_max ?? "?" }) : null],
      ["cap.backup", c.backup?.state ? h("span", {}, codeText("backup", c.backup.state), " ", c.backup.verified_at ? timeEl(c.backup.verified_at) : "") : null],
    ]), sourceLine(c.measured_at, c.source, c.freshness)] : [empty("empty.capacity", { reason: reasonText(c.reason) })]) },
    { key: "tab.sessions", render: () => {
      const out = [];
      if (d.agents?.length) out.push(h("h3", { text: t("device.agents") }), h("ul", { class: "nx-rows", role: "list" }, ...d.agents.map((a) => h("li", { class: "nx-row" },
        h("button", { type: "button", class: "nx-linkbtn", text: a.display_name, onclick: () => selectAgent(a.id) }), " ", h("span", { class: "nx-chip", text: codeText("astatus", a.status) })))));
      if (d.sessions?.length) out.push(h("h3", { text: t("device.sessions") }), h("ul", { class: "nx-rows", role: "list" }, ...d.sessions.map((s) => h("li", { class: "nx-row" },
        h("strong", { text: s.product + (s.version ? " " + s.version : "") }), " ", measured(s.auth_state, (v) => codeText("auth", v))))));
      return out.length ? out : empty("empty.sessions");
    } },
    { key: "tab.guests", render: () => (d.children?.length ? h("ul", { class: "nx-rows", role: "list" }, ...d.children.map((g) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph(g.status?.value === "active" ? freshLevel(g.status.freshness) : "unknown"),
        h("button", { type: "button", class: "nx-linkbtn", text: (g.pve_vmid ? g.pve_vmid + " · " : "") + g.display_name, onclick: () => selectDevice(g.id) }),
        h("span", { class: "nx-chip", text: g.device_class }))))) : empty("empty.guests")) },
    historyTab("device", id),
    { key: "tab.actions", from: "M2", render: () => null },
  ]);
}

async function selectProject(id, tabIndex) {
  const det = detailStart(t("type.project"), "project");
  let p;
  try {
    p = (await api("/projects/" + id)).data;
  } catch (e) {
    return detailError(det, e);
  }
  if (!det.alive()) return;
  det.head.querySelector(".nx-detail__title").textContent = p.display_name;
  tabs(det, [
    { key: "tab.overview", render: () => facts([
      ["field.key", h("code", { text: p.project_key })],
      ["project.unit", p.org_unit?.display_name || null],
      ["project.lead", p.lead_role?.display_name || null],
      ["project.production", t(p.production_touching ? "value.yes" : "value.no")],
      ["project.repo", p.repo_ref ? h("code", { text: p.repo_ref }) : null],
      ["project.counts", t("project.counts_value", { m: p.counts?.members ?? 0, c: p.counts?.checklists ?? 0, t: p.counts?.tasks ?? 0 })],
    ]) },
    { key: "tab.checklist", render: () => projectChecklists(p) },
    { key: "tab.tasks", render: () => projectTasks(p) },
    { key: "tab.members", render: () => (p.members?.length ? h("ul", { class: "nx-rows", role: "list" }, ...p.members.map((m) => h("li", { class: "nx-row" },
      m.member.type === "agent" ? h("button", { type: "button", class: "nx-linkbtn", text: m.member.display_name, onclick: () => selectAgent(m.member.id) }) : h("span", { text: m.member.display_name }),
      " ", h("span", { class: "nx-chip", text: codeText("mrole", m.member_role) })))) : empty("empty.members")) },
    { key: "tab.documents", render: () => [p.documents?.repo_ref ? facts([["project.repo", h("code", { text: p.documents.repo_ref })]]) : null,
      empty("empty.documents", { reason: reasonText(p.documents?.reason) })] },
    { key: "tab.limits", render: async () => {
      const r = (await api("/projects/" + id + "/limits")).data;
      if (!r.members?.length) return empty("empty.members");
      return h("ul", { class: "nx-rows", role: "list" }, ...r.members.map((m) => h("li", { class: "nx-row" },
        h("div", { class: "nx-row__head" }, h("button", { type: "button", class: "nx-linkbtn", text: m.agent.display_name, onclick: () => selectAgent(m.agent.id) })),
        limitSummary(m.limit))));
    } },
    { key: "tab.chat", from: "M2", render: () => null },
  ], tabIndex || 0);
}

async function projectChecklists(p) {
  const r = await api("/projects/" + p.id + "/checklists?limit=200");
  const lists = r.data?.checklists || [];
  if (!lists.length) return empty("empty.checklists");
  const out = h("div");
  for (const c of lists) {
    const counts = Object.entries(c.items_by_state || {}).map(([k, v]) => codeText("work", k) + " " + v).join(" · ");
    const sec = h("details", { class: "nx-checklist" },
      h("summary", {}, h("strong", { text: c.name }), " ", h("span", { class: "nx-muted", text: counts }), c.due_at ? h("span", {}, " · ", t("check.due"), " ", timeEl(c.due_at)) : null));
    sec.addEventListener("toggle", async () => {
      if (!sec.open || sec.dataset.loaded) return;
      sec.dataset.loaded = "1";
      try {
        const items = (await api("/checklists/" + encodeURIComponent(c.checklist_key) + "/items?limit=200")).data?.items || [];
        sec.append(items.length ? h("ol", { class: "nx-items", role: "list" }, ...items.map((it) => h("li", { class: "nx-item", style: null, "data-depth": String(Math.min(6, it.depth || 0)) },
          glyph(workLevel(it.work_state?.value), codeText("work", it.work_state?.value)), " ", h("span", { text: it.title }),
          it.due_at ? h("small", { class: "nx-muted" }, " · ", t("check.due"), " ", timeEl(it.due_at)) : null,
          it.updated_by_agent ? h("small", { class: "nx-muted", text: " · " + it.updated_by_agent }) : null))) : empty("empty.items"));
      } catch (e) {
        detailError({ body: sec, alive: () => true }, e);
      }
    });
    out.append(sec);
  }
  out.append(h("p", { class: "nx-muted" }, glyph("sleep"), " ", t("check.change_from_m3")));
  return out;
}

function workLevel(v) {
  const s = String(v || "").toUpperCase();
  if (["DONE", "APPROVED", "COMPLETED"].includes(s)) return "ok";
  if (["BLOCKED", "FAILED", "REJECTED"].includes(s)) return "crit";
  if (["IN_PROGRESS", "READY", "PLANNED", "IN_REVIEW"].includes(s)) return "warn";
  return "unknown";
}

async function projectTasks(p) {
  const r = await api("/tasks?project=" + encodeURIComponent(p.project_key) + "&limit=100");
  const rows = r.data || [];
  if (!rows.length) return empty("empty.tasks");
  return [h("p", { class: "nx-muted", text: t("tasks.legacy_source") }),
    h("ul", { class: "nx-rows", role: "list" }, ...rows.map((x) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph(workLevel(x.status?.value)), h("span", { text: x.title })),
      facts([["field.status", measured(x.status, (v) => codeText("task", v))], ["task.owner", x.owner_agent_id], ["task.updated", timeEl(x.updated_at)]])))),
    h("p", { class: "nx-muted" }, glyph("sleep"), " ", t("tasks.new_from_m3"))];
}

function selectSkill(s) {
  const det = detailStart(s.name, "skill");
  tabs(det, [
    { key: "tab.overview", render: () => facts([
      ["skill.description", s.description], ["skill.category", s.category], ["field.status", measured(s.status, (v) => codeText("skillst", v))],
      ["skill.command", s.command ? h("code", { text: s.command }) : null], ["value.source", h("code", { text: s.source })],
    ]) },
    { key: "tab.versions", render: async () => {
      const r = await api("/skills/" + s.id + "/versions");
      return (r.data || []).length ? null : empty("empty.history", { reason: reasonText(r.meta?.reason) });
    } },
    { key: "tab.assignments", from: "M3", render: () => null },
    { key: "tab.installs", from: "M3", render: () => null },
  ]);
}

// ------------------------------------------------------------------ views: tree, devices, projects, skills

function renderViews() {
  const box = $("[data-nx-views]");
  const views = CORE_VIEWS.map((v) => ({ id: v, title_key: "view." + v })).concat(moduleViews());
  box.replaceChildren(...views.map((v) => h("button", {
    type: "button", class: "nx-viewbtn", "aria-pressed": String(S.view === v.id), "data-view": v.id,
    onclick: () => setView(v.id, true),
  }, t(v.title_key))));
}

function setView(v, render) {
  S.view = v;
  $$("[data-nx-views] [data-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === v)));
  $$("[data-nx-bar-btn]").forEach((b) => b.setAttribute("aria-pressed", String("bar:" + b.dataset.nxBarBtn === v)));
  if (render) renderLeft();
}

async function loadTree() {
  const r = await api("/tree");
  const d = r.data || { nodes: [], edges: [], roots: [] };
  const children = new Map();
  const parents = new Map();
  S.treeIndex = new Map(d.nodes.map((n) => [n.id, n]));
  for (const e of d.edges) {
    if (!children.has(e.parent)) children.set(e.parent, []);
    children.get(e.parent).push(e.child);
    if (!parents.has(e.child)) parents.set(e.child, []);
    parents.get(e.child).push(e.parent);
  }
  S.tree = { roots: d.roots, children, parents, measuredAt: r.meta?.register?.measured_at };
}

function nodeLevel(n) {
  const a = n.attrs || {};
  if (a.autonomy_level === 3) return "manual";
  if (n.type === "seat") return a.limit?.level || "unknown";
  const st = a.status?.value ?? a.status;
  if (["sleeping", "paused", "suspended"].includes(st)) return "sleep";
  if (a.status && typeof a.status === "object" && a.status.freshness === "unverified_24h") return "warn";
  if (st === "offline" || st === "blocked") return "crit";
  return null;
}

function nodeAlert(n) {
  const a = n.attrs || {};
  if (n.type === "seat" && a.limit) {
    if (a.limit.freshness === "unverified_24h" && a.limit.measured_at) return t("fresh.unverified", { when: fmt.time(a.limit.measured_at) });
    if (a.limit.reason === "not_measured") return t("limit.not_measured");
  }
  if (a.status && typeof a.status === "object" && a.status.freshness === "unverified_24h") return t("fresh.unverified_short");
  return null;
}

function passesFilters(n) {
  if (!S.filters.size) return true;
  const lv = nodeLevel(n);
  if (S.filters.has("problems") && !(lv === "warn" || lv === "crit" || (n.type === "seat" && (n.attrs?.limit?.level === "unknown")))) return false;
  if (S.filters.has("sleeping") && lv !== "sleep") return false;
  if (S.filters.has("manual") && lv !== "manual") return false;
  return true;
}

function renderFilters() {
  const box = $("[data-nx-filters]");
  const show = S.view === "tree";
  box.hidden = !show;
  box.replaceChildren(...["problems", "sleeping", "manual"].map((f) => h("button", {
    type: "button", class: "nx-chipbtn", "aria-pressed": String(S.filters.has(f)),
    onclick: () => { S.filters.has(f) ? S.filters.delete(f) : S.filters.add(f); saveSet(LS_FILTERS, S.filters); renderFilters(); renderLeft(); },
  }, t("filter." + f))));
}

function saveSet(key, set) {
  try { localStorage.setItem(key, JSON.stringify(Array.from(set).slice(0, 500))); } catch { /* private mode */ }
}

function loadSet(key) {
  try { return new Set(JSON.parse(localStorage.getItem(key) || "[]")); } catch { return new Set(); }
}

// WAI-ARIA tree: role=tree, treeitem with aria-level/aria-expanded, arrow keys, Enter selects
function treeWidget(label, roots, kidsOf, renderItem, defaultOpen) {
  const tree = h("ul", { class: "nx-treeview", role: "tree", "aria-label": label });
  const build = (item, level, parentUl) => {
    const kids = kidsOf(item);
    const id = item.key;
    const isOpen = kids.length ? (S.open.has(id) ? true : S.open.has("!" + id) ? false : defaultOpen(item, level)) : null;
    const li = h("li", { role: "treeitem", "aria-level": String(level), "aria-selected": String(S.selected === id), tabindex: "-1", "data-key": id,
      "aria-expanded": kids.length ? String(isOpen) : null, class: "nx-ti" });
    const row = h("div", { class: "nx-ti__row" });
    if (kids.length) row.append(h("span", { class: "nx-ti__twist", "aria-hidden": "true" }));
    row.append(...renderItem(item));
    li.append(row);
    if (kids.length) {
      const g = h("ul", { role: "group", class: "nx-ti__group" });
      g.hidden = !isOpen;
      for (const k of kids) build(k, level + 1, g);
      li.append(g);
    }
    parentUl.append(li);
  };
  for (const r of roots) build(r, 1, tree);
  const first = $("[role=treeitem]", tree);
  if (first) first.tabIndex = 0;
  const visible = () => $$("[role=treeitem]", tree).filter((x) => !x.closest("[role=group][hidden]"));
  const toggle = (li, open) => {
    if (!li.hasAttribute("aria-expanded")) return;
    const g = li.querySelector(":scope > [role=group]");
    const want = open === undefined ? li.getAttribute("aria-expanded") !== "true" : open;
    li.setAttribute("aria-expanded", String(want));
    g.hidden = !want;
    S.open.delete(li.dataset.key);
    S.open.delete("!" + li.dataset.key);
    S.open.add((want ? "" : "!") + li.dataset.key);
    saveSet(LS_OPEN, S.open);
  };
  const focus = (li) => {
    $$("[role=treeitem]", tree).forEach((x) => { x.tabIndex = -1; });
    li.tabIndex = 0;
    li.focus();
  };
  tree.addEventListener("click", (e) => {
    const li = e.target.closest("[role=treeitem]");
    if (!li) return;
    if (e.target.closest(".nx-ti__twist")) { toggle(li); focus(li); return; }
    if (e.target.closest("button")) return; // a device label inside the row has its own action
    focus(li);
    tree.dispatchEvent(new CustomEvent("nx-select", { detail: li.dataset.key }));
  });
  tree.addEventListener("keydown", (e) => {
    const li = e.target.closest("[role=treeitem]");
    if (!li || e.target !== li) return;
    const vis = visible();
    const i = vis.indexOf(li);
    if (e.key === "ArrowDown" && i < vis.length - 1) { e.preventDefault(); focus(vis[i + 1]); }
    else if (e.key === "ArrowUp" && i > 0) { e.preventDefault(); focus(vis[i - 1]); }
    else if (e.key === "Home") { e.preventDefault(); focus(vis[0]); }
    else if (e.key === "End") { e.preventDefault(); focus(vis[vis.length - 1]); }
    else if (e.key === "ArrowRight") {
      e.preventDefault();
      if (li.getAttribute("aria-expanded") === "false") toggle(li, true);
      else if (li.getAttribute("aria-expanded") === "true") { const c = $("[role=treeitem]", li); if (c) focus(c); }
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      if (li.getAttribute("aria-expanded") === "true") toggle(li, false);
      else { const p = li.parentElement.closest("[role=treeitem]"); if (p) focus(p); }
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      tree.dispatchEvent(new CustomEvent("nx-select", { detail: li.dataset.key }));
    }
  });
  return tree;
}

function markSelected(key) {
  $$("[data-nx-tree] [role=treeitem]").forEach((x) => x.setAttribute("aria-selected", String(x.dataset.key === key)));
}

function monogram(type) {
  return h("span", { class: "nx-mono nx-mono--" + type, "aria-hidden": "true", text: t("mono." + type) });
}

function renderOrgTree(box) {
  const tr = S.tree;
  const q = fold($("[data-nx-tree-search]").value);
  const matches = (n) => !q || fold(n.label).includes(q) || fold(n.key).includes(q);
  const keep = new Map();
  const visit = (id, seen) => {
    if (keep.has(id)) return keep.get(id);
    if (seen.has(id)) return false;
    seen.add(id);
    const n = nodeOf(id);
    const kids = (tr.children.get(id) || []).filter((k) => visit(k, seen));
    const ok = !!n && ((matches(n) && passesFilters(n)) || kids.length > 0);
    keep.set(id, ok);
    return ok;
  };
  const roots = tr.roots.filter((r) => visit(r, new Set()));
  if (!roots.length) return box.replaceChildren(empty(q ? "empty.search" : "empty.tree"));
  const items = (ids) => ids.filter((id) => keep.get(id)).map((id) => ({ key: id, node: nodeOf(id) }));
  const w = treeWidget(t("tree.title"), items(roots), (it) => items(tr.children.get(it.key) || []), (it) => {
    const n = it.node;
    const out = [monogram(n.type), h("span", { class: "nx-ti__label", text: n.label })];
    const lv = nodeLevel(n);
    if (n.type === "seat") {
      const l = n.attrs.limit || {};
      out.push(glyph(lv || "unknown"), h("span", { class: "nx-ti__pct", text: l.max_used_pct === null || l.max_used_pct === undefined ? t("limit.not_measured") : fmt.pct(l.max_used_pct) }));
    } else if (lv) out.push(glyph(lv));
    if (n.type === "device") out.push(h("span", { class: "nx-chip", text: n.attrs.device_class }));
    const al = nodeAlert(n);
    if (al) out.push(h("span", { class: "nx-badge", text: al }));
    return out;
  }, (it, level) => (q ? true : level <= 4));
  w.addEventListener("nx-select", (e) => selectNode(e.detail));
  box.replaceChildren(w, S.tree.measuredAt ? sourceLine(S.tree.measuredAt, "nexus (register)", null) : null);
  if (q) $$("[role=treeitem]", w).forEach((li) => { const n = nodeOf(li.dataset.key); if (n && matches(n)) li.classList.add("nx-hit"); });
}

async function renderDevices(box) {
  if (!S.devices) S.devices = await apiAll("/devices");
  const q = fold($("[data-nx-tree-search]").value);
  const byId = new Map(S.devices.map((d) => [d.id, d]));
  const match = (d) => !q || fold(d.display_name).includes(q) || fold(d.device_key).includes(q) || String(d.pve_vmid || "") === q;
  const kidsOf = new Map();
  for (const d of S.devices) {
    if (d.parent_device_id && byId.has(d.parent_device_id)) {
      if (!kidsOf.has(d.parent_device_id)) kidsOf.set(d.parent_device_id, []);
      kidsOf.get(d.parent_device_id).push(d);
    }
  }
  const classes = ["K1", "K2", "K3", "K4", "K5", "K6", "K7"];
  const devItem = (d) => ({ key: "device:" + d.id, dev: d });
  const roots = classes.map((k) => {
    const top = S.devices.filter((d) => d.device_class === k && !(d.parent_device_id && byId.has(d.parent_device_id)))
      .filter((d) => match(d) || (kidsOf.get(d.id) || []).some(match));
    return { key: "class:" + k, cls: k, items: top };
  }).filter((c) => c.items.length);
  if (!roots.length) return box.replaceChildren(empty(q ? "empty.search" : "empty.devices"));
  const w = treeWidget(t("view.devices"), roots, (it) => {
    if (it.cls) return it.items.map(devItem);
    return (kidsOf.get(it.dev.id) || []).filter((d) => !q || match(d) || match(it.dev)).map(devItem);
  }, (it) => {
    if (it.cls) return [h("span", { class: "nx-chip", text: it.cls }), h("span", { class: "nx-ti__label", text: codeText("dclass", it.cls) }), h("span", { class: "nx-muted", text: String(it.items.length) })];
    const d = it.dev;
    const st = d.status?.value;
    return [monogram("device"), h("span", { class: "nx-ti__label", text: (d.pve_vmid ? d.pve_vmid + " · " : "") + d.display_name }),
      glyph(st === "active" ? freshLevel(d.status.freshness) : st === "sleeping" ? "sleep" : st === "offline" ? "crit" : "unknown", codeText("dstatus", st))];
  }, (it) => (q ? true : it.cls ? !["K6", "K7"].includes(it.cls) : false));
  w.addEventListener("nx-select", (e) => { if (e.detail.startsWith("device:")) selectDevice(Number(e.detail.slice(7))); });
  box.replaceChildren(w);
}

async function renderProjects(box) {
  if (!S.projects) S.projects = await apiAll("/projects");
  const q = fold($("[data-nx-tree-search]").value);
  const list = S.projects.filter((p) => !q || fold(p.display_name).includes(q) || fold(p.project_key).includes(q));
  if (!list.length) return box.replaceChildren(empty(q ? "empty.search" : "empty.projects"));
  const w = treeWidget(t("view.projects"), list.map((p) => ({ key: "project:" + p.id, p })), () => [], (it) => [
    monogram("project"), h("span", { class: "nx-ti__label", text: it.p.display_name }),
    h("span", { class: "nx-muted", text: t("project.counts_short", { c: it.p.counts?.checklists ?? 0, t: it.p.counts?.tasks ?? 0 }) })], () => false);
  w.addEventListener("nx-select", (e) => selectProject(Number(e.detail.slice(8))));
  box.replaceChildren(w);
}

async function renderSkills(box) {
  if (!S.skills) S.skills = await apiAll("/skills");
  const q = fold($("[data-nx-tree-search]").value);
  const list = S.skills.filter((s) => !q || fold(s.name).includes(q) || fold(s.description).includes(q));
  if (!list.length) return box.replaceChildren(empty(q ? "empty.search" : "empty.skills"));
  const w = treeWidget(t("view.skills"), list.map((s) => ({ key: "skill:" + s.id, s })), () => [], (it) => [
    monogram("skill"), h("span", { class: "nx-ti__label", text: it.s.name }), h("span", { class: "nx-muted", text: it.s.category || "" })], () => false);
  w.addEventListener("nx-select", (e) => { const s = S.skills.find((x) => "skill:" + x.id === e.detail); if (s) selectSkill(s); });
  box.replaceChildren(w, h("p", { class: "nx-muted", text: t("skills.count", { n: S.skills.length }) }));
}

async function renderLeft() {
  const box = $("[data-nx-tree]");
  renderFilters();
  const v = S.view.startsWith("bar:") ? "tree" : S.view;
  try {
    if (v === "tree") {
      if (!S.tree) await loadTree();
      renderOrgTree(box);
    } else if (v === "devices") await renderDevices(box);
    else if (v === "projects") await renderProjects(box);
    else if (v === "skills") await renderSkills(box);
    else if (v.includes(":")) {
      const [mid, vid] = v.split(":");
      const m = S.modules.get(mid);
      box.replaceChildren();
      if (m?.views?.[vid]?.render) await m.views[vid].render(box, moduleContext());
      else box.append(empty("empty.module", { m: mid }));
    }
  } catch (e) {
    box.replaceChildren();
    detailError({ body: box, alive: () => true }, e);
  }
}

// ------------------------------------------------------------------ palette (Ctrl+K, /)

function paletteIndex() {
  const items = [];
  for (const v of CORE_VIEWS) items.push({ label: t("view." + v), kind: t("palette.view"), run: () => { setView(v, true); showPane("tree"); } });
  for (const b of BAR.filter((x) => x.from === "M1")) items.push({ label: t("bar." + b.id), kind: t("palette.list"), run: () => openBarList(b.id) });
  for (const n of S.treeIndex.values()) items.push({ label: n.label, kind: t("type." + n.type), extra: n.key, run: () => selectNode(n.id) });
  for (const d of S.devices || []) items.push({ label: d.display_name, kind: t("type.device"), extra: d.device_key + " " + (d.pve_vmid || ""), run: () => selectDevice(d.id) });
  for (const p of S.projects || []) items.push({ label: p.display_name, kind: t("type.project"), extra: p.project_key, run: () => selectProject(p.id) });
  for (const s of S.skills || []) items.push({ label: s.name, kind: t("type.skill"), run: () => selectSkill(s) });
  items.push({ label: t("about.title"), kind: t("palette.action"), run: () => $("[data-nx-about]").showModal() });
  return items;
}

function setupPalette() {
  const dlg = $("[data-nx-palette]");
  const input = $("[data-nx-palette-input]");
  const res = $("[data-nx-palette-results]");
  let hits = [];
  let cur = 0;
  const draw = () => {
    res.replaceChildren(...hits.slice(0, 30).map((it, i) => h("li", {
      role: "option", id: "nx-pal-" + i, "aria-selected": String(i === cur), class: "nx-palette__item",
      onclick: () => { dlg.close(); it.run(); },
    }, h("span", { text: it.label }), " ", h("small", { class: "nx-muted", text: it.kind }))));
    input.setAttribute("aria-activedescendant", hits.length ? "nx-pal-" + cur : "");
  };
  const search = () => {
    const q = fold(input.value);
    const all = paletteIndex();
    hits = q ? all.filter((it) => fold(it.label + " " + (it.extra || "")).includes(q)) : all.slice(0, 12);
    cur = 0;
    draw();
  };
  const open = async () => {
    if (!S.session?.authenticated) return;
    input.value = "";
    dlg.showModal();
    search();
    // devices, projects and skills are loaded once so that search finds them too (E.3, E.10 #19)
    try {
      if (!S.devices) S.devices = await apiAll("/devices");
      if (!S.projects) S.projects = await apiAll("/projects");
      if (!S.skills) S.skills = await apiAll("/skills");
      if (dlg.open) search();
    } catch { /* the tree part still works */ }
  };
  input.addEventListener("input", search);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); cur = Math.min(hits.length - 1, cur + 1); draw(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); cur = Math.max(0, cur - 1); draw(); }
    else if (e.key === "Enter" && hits[cur]) { e.preventDefault(); dlg.close(); hits[cur].run(); }
  });
  $("[data-nx-palette-open]").addEventListener("click", open);
  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); open(); }
    else if (e.key === "/" && !typing && !dlg.open) { e.preventDefault(); open(); }
  });
}

// ------------------------------------------------------------------ panes on a phone

function showPane(p) {
  document.body.dataset.nxPane = p;
  $$("[data-nx-mobilenav] [data-nx-show]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.nxShow === p)));
}

// ------------------------------------------------------------------ start

function renderAll() {
  if (!S.session?.authenticated) return;
  renderViews();
  renderBar(S.summary);
  renderLeft();
  aboutFacts();
}

function aboutFacts() {
  const c = S.config;
  $("[data-nx-about-facts]").replaceChildren(...[
    ["about.version", c.version], ["about.release", c.release], ["about.milestone", c.milestone], ["about.theme", c.theme],
    ["about.modules", c.modules.length ? c.modules.map((m) => m.id + " " + m.version).join(", ") : t("value.none")],
  ].map(([k, v]) => h("div", { class: "nx-fact" }, h("dt", { text: t(k) }), h("dd", { text: v }))));
  for (const a of $$("[data-nx-source-link]")) {
    if (c.source_url) a.href = c.source_url;
    else a.removeAttribute("href");
  }
}

async function boot() {
  try {
    S.config = await (await fetch(BASE + "config.json", { credentials: "same-origin" })).json();
    await loadCatalogue(pickLocale());
  } catch {
    document.body.dataset.nxState = "error";
    return;
  }
  applyStaticTexts();
  setupLanguage();
  setupPalette();
  S.filters = loadSet(LS_FILTERS);
  S.open = loadSet(LS_OPEN);
  $("[data-nx-tree-search]").addEventListener("input", () => renderLeft());
  $$("[data-nx-mobilenav] [data-nx-show]").forEach((b) => b.addEventListener("click", () => showPane(b.dataset.nxShow)));
  $$("[data-nx-about-open]").forEach((b) => b.addEventListener("click", () => $("[data-nx-about]").showModal()));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshSummary(); });
  aboutFacts();
  let sess;
  try {
    sess = await (await fetch(BASE + "session", { credentials: "same-origin", cache: "no-store" })).json();
  } catch {
    sess = { authenticated: false };
  }
  S.session = sess;
  if (!sess.authenticated) {
    document.body.dataset.nxState = "signedout";
    $("[data-nx-signin]").hidden = false;
    return;
  }
  document.body.dataset.nxState = "ready";
  $("[data-nx-user]").hidden = false;
  $("[data-nx-user-name]").textContent = sess.name || "";
  $("[data-nx-logout] input[name=csrf]").value = sess.csrf;
  $("[data-nx-bar]").hidden = false;
  $("[data-nx-work]").hidden = false;
  $("[data-nx-mobilenav]").hidden = false;
  showPane("tree");
  renderBar(null);
  renderAll();
  refreshSummary();
}

boot();
