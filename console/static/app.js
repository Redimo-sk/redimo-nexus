// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
//
// nexus-console page (annex E, milestone M1, read only). Rules: no HTML strings (DOM nodes only), every text from the catalogue,
// every value with its measurement time and source, state never by colour alone, no writes.

const BASE = new URL("../", import.meta.url).pathname;
const LS_LOCALE = "nexus-locale";
const LS_THEME = "redimo-theme";
const LS_FILTERS = "nexus-filters";
const LS_OPEN = "nexus-open";
const TZ = "Europe/Bratislava";
const NEXUS_OVERVIEW = "nexus/prehlad";
const CORE_VIEWS = {
  dashboard: NEXUS_OVERVIEW, conversations: "nexus/rozhovory-a-ulohy", tree: "nexus/organizacia",
  devices: "nexus/zariadenia", projects: "nexus/projekty", skills: "nexus/schopnosti",
  limits: "nexus/limity-a-platby", payments: "nexus/limity-a-platby",
};
const TREE_VIEWS = ["tree", "devices", "projects", "skills"];
// Compatibility for the bundled views whose manifests predate the nav field.
const LEGACY_MODULE_VIEWS = new Map([
  ["sales:overview", "obchod/prehlad"], ["sales:clients", "obchod/klienti"],
  ["sales:opportunities", "obchod/prilezitosti"], ["sales:offers", "obchod/ponuky"],
  ["sales:orders", "obchod/objednavky-a-zmluvy"], ["sales:prices", "obchod/cenniky-a-sablony"],
  ["obchod:economy", "obchod/ekonomika-a-dane"], ["obchod:invoices", "obchod/faktury"],
  ["obchod:payments", "nexus/limity-a-platby"], ["obchod:projects", "nexus/projekty"], ["obchod:mail", "e-maily/dorucene"],
]);
const DETAIL_VIEWS = new Map([["node", "tree"], ["agent", "tree"], ["seat", "limits"], ["device", "devices"],
  ["project", "projects"], ["skill", "skills"], ["subscription", "payments"]]);
const BAR = [
  { id: "limits", from: "M1" }, { id: "payments", from: "M1" }, { id: "incidents", from: "M3" },
  { id: "approvals", from: "M2" }, { id: "to_classify", from: "M1" }, { id: "conflicts", from: "M1" },
];

const S = {
  config: null, session: null, locale: "sk", cat: {}, view: "dashboard", tree: null, treeIndex: new Map(),
  devices: null, projects: null, skills: null, seats: null, selected: null, summaryEtag: null, summary: null,
  coreDownSince: null, lastOk: null, timer: null, backoff: 0, filters: new Set(), open: new Set(), modules: new Map(),
  detailToken: 0, routeToken: 0, refreshingSummary: false, showSummary: false, activeModule: null,
  waitingCount: null, waitingRequest: null, mailCount: null, mailRequest: null, sessionRequest: null,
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
    s = S.cat["value.other"] || "";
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
      const name = currency && new Intl.DisplayNames(S.locale, { type: "currency", fallback: "none" }).of(currency);
      if (name) return new Intl.NumberFormat(S.locale, { style: "currency", currency, currencyDisplay: "name" }).format(Number(amount));
    } catch {
      // Some imported records have no recognized currency.
    }
    return t("value.amount_without_currency", { amount: fmt.num(Number(amount)) });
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
    h("span", { class: label ? "nx-st__word" : "nx-sr" }, label || t(LEVEL_WORD[lv])));
}

function stateFreshness(state) {
  if (Date.now() - Date.parse(state?.measured_at) > 86400000) return "unverified_24h";
  return state?.freshness || "unknown";
}

// Each measured value carries a human-readable source and time.
function measured(stateObj, render) {
  if (!stateObj) return h("span", { class: "nx-muted", text: t("value.unknown") });
  const freshness = stateFreshness(stateObj);
  const wrap = h("span", { class: "nx-measured" });
  if (stateObj.value == null || freshness === "unknown") {
    wrap.append(codeEl("reason", stateObj.reason || "not_measured", { class: "nx-muted" }));
  } else if (freshness !== "unverified_24h") {
    wrap.append(render ? render(stateObj.value) : codeEl("status", stateObj.value));
  }
  wrap.append(" ", sourceLine(stateObj.measured_at, stateObj.source, freshness));
  return wrap;
}

function sourceLine(at, source, freshness) {
  const el = h("small", { class: "nx-source" });
  const when = fmt.time(at);
  const key = freshness || (when ? "fresh" : "unknown");
  el.append(codeEl("freshness", when || !has("value.freshness." + key) ? key : "unknown", {}, { when }));
  el.append(" · ", t("value.source"), " ", sourceEl(source));
  return el;
}

function sourceEl(source) {
  const group = typeof source === "string" ? source.split(":", 1)[0] : "";
  if (has("value.source." + source) || !has("value.source." + group)) return codeEl("source", source);
  return codeEl("source", group);
}

function reasonNote(key, reason) {
  const code = reason || "none";
  return h("p", { class: "nx-empty", title: unknownCodeTitle("reason", code), text: t(key, { reason: codeText("reason", code) }) });
}

function codeText(field, code, vars) {
  if (code == null || code === "") return t("value.unknown");
  const key = "value." + field + "." + code;
  return t(has(key) ? key : "value.other", vars);
}

function unknownCodeTitle(field, code) {
  return code == null || code === "" || has("value." + field + "." + code) ? null : String(code);
}

function codeEl(field, code, attrs, vars) {
  return h("span", { ...attrs, title: unknownCodeTitle(field, code), text: codeText(field, code, vars) });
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

async function signedOut(session) {
  if (!S.session?.authenticated) return;
  S.session = { authenticated: false };
  S.routeToken += 1;
  S.detailToken += 1;
  S.showSummary = false;
  S.waitingCount = S.mailCount = null;
  window.clearTimeout(S.timer);
  $("[data-nx-palette][open]")?.close();
  showSignedOut();
  banner("auth", t("error.signed_out"), h("a", { class: "nx-btn", href: loginHref(), text: t("auth.login_again") }));
  const verified = session || await loadSession();
  S.session.navigation = verified?.navigation?.filter(({ key, external }) => external && key !== "nav.admin");
  renderNavigation();
  setBrandLink();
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
  for (const a of $$("[data-nx-login]")) a.href = loginHref();
}

function pickLocale() {
  const avail = S.config.locales;
  let stored = null;
  try { stored = localStorage.getItem(LS_LOCALE); } catch { stored = null; }
  if (stored && avail.includes(stored)) return stored;
  if (avail.includes(S.session?.locale)) return S.session.locale;
  for (const l of navigator.languages || []) {
    const c = String(l).slice(0, 2).toLowerCase();
    if (avail.includes(c)) return c;
  }
  return S.config.default_locale;
}

function navIcon(id) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "nx-nav-icon");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", BASE + S.config.nav_sprite + "#" + id);
  svg.append(use);
  return svg;
}

function navTooltip(key) {
  return h("span", { class: "nx-nav-tooltip", role: "tooltip", "data-i18n": key, text: t(key) });
}

function setupNavTooltips() {
  const selector = ".nx-icon-control";
  const reset = (event) => {
    const control = event.target.closest(selector);
    if (!control || control.contains(event.relatedTarget)) return;
    control.removeAttribute("data-nx-tooltip-dismissed");
    control.removeAttribute("data-nx-tooltip-align");
    const rect = $(".nx-nav-tooltip", control)?.getBoundingClientRect();
    if (!rect?.width) return;
    if (rect.left < 0) control.setAttribute("data-nx-tooltip-align", "start");
    else if (rect.right > document.documentElement.clientWidth) control.setAttribute("data-nx-tooltip-align", "end");
  };
  document.addEventListener("pointerover", reset);
  document.addEventListener("focusin", reset);
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || $("dialog[open]")) return;
    let dismissed = false;
    for (const control of $$(selector)) {
      const tooltip = $(".nx-nav-tooltip", control);
      if (tooltip?.getClientRects().length) {
        control.setAttribute("data-nx-tooltip-dismissed", "");
        dismissed = true;
      }
    }
    if (dismissed && event.target.tagName !== "SELECT") event.preventDefault();
  });
}

// The primary navigation is always expanded on a wide screen.
function setupDisclosure(root, trigger, panel, mobile) {
  const canClose = () => !mobile || mobile.matches;
  const setOpen = (open) => {
    panel.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
  };
  const close = (restoreFocus) => {
    if (!canClose() || panel.hidden) return;
    setOpen(false);
    if (restoreFocus) trigger.focus();
  };
  const reset = () => {
    const hadFocus = panel.contains(document.activeElement);
    setOpen(!canClose());
    if (hadFocus && canClose()) trigger.focus();
  };
  reset();
  mobile?.addEventListener("change", reset);
  trigger.addEventListener("click", () => {
    if (panel.hidden) setOpen(true);
    else close(true);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !event.defaultPrevented && !panel.hidden && canClose() && !$("dialog[open]")) {
      event.preventDefault();
      close(true);
    }
  });
  document.addEventListener("click", (event) => {
    if (!root.contains(event.target)) close(false);
  });
  return close;
}

function setupHeader() {
  for (const control of $$("[data-nx-icon]")) {
    const key = control.dataset.nxIcon;
    control.prepend(navIcon(S.config.nav_icons[key]));
    control.append(navTooltip(key));
  }
  const accountLink = $("[data-nx-my-account]");
  if (S.config.links.account_url) {
    accountLink.href = S.config.links.account_url;
    accountLink.hidden = false;
  }
  setBrandLink();
  const account = $("[data-nx-user]");
  setupDisclosure(account, $("[data-nx-account-trigger]", account), $("[data-nx-account-panel]", account));
  const primary = $("[data-nx-primary]");
  const links = $("[data-nx-primary-links]", primary);
  const close = setupDisclosure(primary, $("[data-nx-primary-trigger]", primary), links, window.matchMedia("(max-width: 1100px)"));
  links.addEventListener("click", (event) => {
    if (event.target.closest("a")) close(true);
  });

  const locale = $("[data-nx-locale]");
  const localeControl = $("[data-nx-locale-control]");
  const languageIcon = () => {
    const id = S.config.nav_icons["nav.language"];
    $(".nx-nav-icon", localeControl).replaceWith(navIcon(["sk", "cs", "en"].includes(S.locale) ? id + "-" + S.locale : id));
  };
  const theme = $("[data-nx-theme]");
  const themes = ["system", "light", "dark", "hc"];
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let selectedTheme;
  try { selectedTheme = localStorage.getItem(LS_THEME); } catch { /* storage unavailable */ }
  if (!themes.includes(selectedTheme)) selectedTheme = "system";
  const themeOptions = () => {
    theme.replaceChildren(...themes.map((name) => h("option", { value: name, text: t("theme." + name) })));
    theme.value = selectedTheme;
  };
  const applyTheme = () => {
    document.documentElement.dataset.theme = selectedTheme === "system" ? (system.matches ? "dark" : "light") : selectedTheme;
  };
  locale.replaceChildren(...S.config.locales.map((loc) => h("option", { value: loc, lang: loc, text: t("language." + loc) })));
  locale.value = S.locale;
  languageIcon();
  locale.addEventListener("change", async () => {
    locale.disabled = true;
    try {
      await loadCatalogue(locale.value);
      try { localStorage.setItem(LS_LOCALE, S.locale); } catch { /* storage unavailable */ }
      applyStaticTexts();
      setBrandLink();
      languageIcon();
      themeOptions();
      renderNavigationCounts();
      renderBar(S.summary);
      aboutFacts();
      applyRoute();
    } catch {
      locale.value = S.locale;
    } finally {
      locale.disabled = false;
      locale.focus({ preventScroll: true });
    }
  });
  theme.addEventListener("change", () => {
    selectedTheme = theme.value;
    try { localStorage.setItem(LS_THEME, selectedTheme); } catch { /* storage unavailable */ }
    applyTheme();
  });
  system.addEventListener("change", applyTheme);
  themeOptions();
  applyTheme();
}

function setBrandLink() {
  const logo = $(".rd-header__logo");
  if (!logo) return;
  const home = S.session?.navigation?.find(({ key }) => key === "nav.home");
  if (home) logo.href = home.href;
  else logo.removeAttribute("href");
  logo.toggleAttribute("data-nx-route", !!home && !home.external);
  logo.setAttribute("aria-label", t("header.home"));
}

function loginHref() {
  const returnTo = window.location.pathname + window.location.search;
  return BASE + "login?" + new URLSearchParams({ lang: S.locale, return_to: returnTo });
}

// ------------------------------------------------------------------ module registry (docs/modules.md)

window.NexusConsole = Object.freeze({
  version: "1",
  register(def) {
    if (!def || typeof def.id !== "string" || (S.config && !S.config.modules.some((m) => m.id === def.id))) {
      console.warn("module not enabled in the configuration", def && def.id);
      return false;
    }
    if (S.modules.has(def.id)) return false;
    S.modules.set(def.id, def);
    if (S.session?.authenticated) {
      if (S.activeModule?.module === def.id) renderModuleView(S.activeModule);
      if (def.id === "prehlad") refreshWaitingCount();
    }
    return true;
  },
  context() {
    return moduleContext();
  },
});

function moduleContext() {
  return Object.freeze({
    api: (path) => api(path), apiAll, t, has, fmt, h, ui: { glyph, measured, sourceLine, facts, bar, empty, timeEl, codeEl, tabs },
    openNode: (id) => navigateDetail("node", id), locale: () => S.locale, announce,
  });
}

function moduleViews() {
  return S.config.modules.flatMap((m) => m.views.map((v) => {
    const id = m.id + ":" + v.id;
    return { id, module: m.id, view: v.id, title_key: v.title_key, nav: v.nav, page: v.nav ?? LEGACY_MODULE_VIEWS.get(id) };
  }));
}

function renderNavigationCounts() {
  const plural = new Intl.PluralRules(S.locale);
  for (const control of $$("[data-nx-nav-count]")) {
    const value = control.dataset.nxNavCount === "waiting" ? S.waitingCount : S.mailCount;
    const badge = $(".nx-nav-badge", control);
    const formatted = fmt.num(value);
    badge.hidden = value == null;
    badge.textContent = formatted ?? "";
    const description = $("[data-nx-count-text]", control);
    const text = value == null ? "" : t("nav.count." + plural.select(value), { n: formatted });
    if (description.textContent !== text) description.textContent = text;
  }
}

function refreshWaitingCount() {
  const overview = S.modules.get("prehlad");
  if (!S.config.modules.some(({ id }) => id === "prehlad") || typeof overview?.waitingCount !== "function" || S.waitingRequest) return;
  S.waitingRequest = Promise.resolve().then(() => overview.waitingCount(moduleContext()))
    .then((count) => { S.waitingCount = S.session?.authenticated && Number.isSafeInteger(count) && count >= 0 ? count : null; })
    .catch(() => { S.waitingCount = null; })
    .finally(() => { S.waitingRequest = null; renderNavigationCounts(); });
}

function refreshMailCount() {
  if (!S.config.modules.some(({ id }) => id === "obchod") || S.mailRequest) return;
  S.mailRequest = api("/obchod/mail/health")
    .then(({ data }) => {
      const count = data?.queue?.pending_approval;
      S.mailCount = S.session?.authenticated && Number.isSafeInteger(count) && count >= 0 ? count : null;
    })
    .catch(() => { S.mailCount = null; })
    .finally(() => { S.mailRequest = null; renderNavigationCounts(); });
}

// ------------------------------------------------------------------ bar

function renderBar(summary) {
  const list = $("[data-nx-bar-list]");
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.nxBarBtn : null;
  list.replaceChildren();
  for (const b of BAR) {
    const s = summary?.[b.id];
    let count = null;
    let level = "unknown";
    let provenance = null;
    if (b.id === "limits" && s) {
      count = s.attention;
      level = s.level;
    }
    if (b.id === "payments" && s) { count = s.attention; level = s.level; }
    if (b.id === "incidents" && s) { count = s.open; level = "unknown"; }
    if (b.id === "to_classify" && s) { count = s.count; level = s.count ? "warn" : "ok"; provenance = s; }
    if (b.id === "conflicts" && s) { count = s.open; level = s.open ? "warn" : "ok"; provenance = s; }
    const disabled = b.from !== "M1";
    const btn = h("button", {
      type: "button", class: "nx-barbtn" + (disabled ? " nx-barbtn--off" : ""), "data-nx-bar-btn": b.id,
      "aria-disabled": disabled ? "true" : null, "aria-pressed": [b.id, "bar:" + b.id].includes(S.view) ? "true" : "false",
      onclick: () => (disabled ? announce(t("bar.from", { m: codeText("milestone", b.from) })) : navigateView(["limits", "payments"].includes(b.id) ? b.id : "bar:" + b.id)),
    }, disabled ? glyph("sleep") : glyph(level), h("span", { class: "nx-barbtn__label", text: t("bar." + b.id) }),
    h("span", { class: "nx-barbtn__count", text: disabled ? t("bar.from", { m: codeText("milestone", b.from) }) : count === null ? "–" :
      b.id === "limits" ? t("limit.attention_count", { n: fmt.num(count) }) : fmt.num(count) }),
    ["limits", "payments"].includes(b.id) && s ? h("small", { class: "nx-muted", text: t("limit.unverified_count", { n: fmt.num(s.unverified) }) }) : null);
    if (provenance?.measured_at) btn.title = codeText("freshness", stateFreshness(provenance), { when: fmt.time(provenance.measured_at) });
    list.append(h("li", {}, btn));
  }
  if (focused) $$("[data-nx-bar-btn]", list).find((btn) => btn.dataset.nxBarBtn === focused)?.focus({ preventScroll: true });
}

async function refreshSummary() {
  window.clearTimeout(S.timer);
  if (document.hidden || !S.session?.authenticated) return;
  refreshWaitingCount();
  refreshMailCount();
  refreshNavigationSession();
  const schedule = () => {
    S.timer = window.setTimeout(refreshSummary, (S.backoff || S.config.refresh_s || 60) * 1000);
  };
  if (!S.showSummary) {
    schedule();
    return;
  }
  if (S.refreshingSummary) return;
  S.refreshingSummary = true;
  const [summary, seats, subscriptions] = await Promise.allSettled([
    api("/summary", { etag: S.summaryEtag }), loadSeats(), apiAll("/subscriptions", Infinity),
  ]);
  if (summary.status === "fulfilled" && !summary.value.notModified) {
    S.summary = summary.value.data;
    S.summaryEtag = summary.value.etag;
  }
  const dueWithin = S.summary?.payments?.due_within_days ?? 7;
  S.summary = {
    ...S.summary,
    limits: seats.status === "fulfilled" ? summarizeLimits(seats.value.filter((s) => s.is_active)) : null,
    payments: subscriptions.status === "fulfilled" ? summarizePayments(subscriptions.value, dueWithin) : null,
  };
  S.backoff = [summary, seats, subscriptions].some((r) => r.status === "rejected") ?
    Math.min(600, Math.max(60, S.backoff * 2)) : 0;
  S.refreshingSummary = false;
  if (S.session?.authenticated) {
    renderBar(S.summary);
    renderDashboardSummary();
    window.clearTimeout(S.timer);
    schedule();
  }
}

async function openBarList(id) {
  if (id === "limits" || id === "payments") {
    const det = detailStart(t("nav.nexus.limity-a-platby"));
    det.body.append(h("nav", { class: "nx-subviews", "aria-label": t("nav.nexus.limity-a-platby") },
      ...["limits", "payments"].map((view) => h("a", {
        class: "nx-ctl", href: viewHref(view), "data-nx-route": true, "aria-current": view === id ? "page" : null,
        text: t("view." + view),
      }))));
    try {
      await (id === "limits" ? listLimits(det) : listPayments(det));
    } catch (e) {
      detailError(det, e);
    }
    return;
  }
  const det = detailStart(t("bar." + id));
  try {
    if (id === "to_classify") await listToClassify(det);
    else if (id === "conflicts") await listConflicts(det);
  } catch (e) {
    detailError(det, e);
  }
}

const LEVEL_ORDER = { crit: 0, warn: 1, unknown: 2, ok: 3 };
let pendingSeats;

function loadSeats() {
  if (!pendingSeats) {
    pendingSeats = apiAll("/seats?active=all", Infinity)
      .then((seats) => { S.seats = seats; return seats; })
      .catch((error) => { S.seats = null; throw error; })
      .finally(() => { pendingSeats = null; });
  }
  return pendingSeats;
}

function seatName(seat) {
  return seat.product + (seat.plan_label ? " · " + seat.plan_label : "");
}

function limitLevel(limit, windows = []) {
  const freshness = stateFreshness(limit);
  return freshness === "fresh" && limit.max_used_pct != null &&
    !windows.some((w) => stateFreshness(w.used_pct) !== "fresh") && Object.hasOwn(LEVEL_ORDER, limit.level) ? limit.level : "unknown";
}

function summarizeLimits(seats) {
  let attention = 0;
  let unverified = 0;
  let critical = false;
  for (const seat of seats) {
    const level = limitLevel(seat.limit, seat.windows);
    if (level === "unknown") unverified += 1;
    if (level === "warn" || level === "crit") attention += 1;
    if (level === "crit") critical = true;
  }
  const level = critical ? "crit" : attention ? "warn" : unverified || !seats.length ? "unknown" : "ok";
  const observation = latestObservation(seats.flatMap((s) => (s.windows || []).map((w) => w.used_pct)));
  return { attention, unverified, level, observation };
}

function latestObservation(states) {
  let latest = null;
  for (const state of states) {
    if (state?.value == null || state.value === "unknown" || !fmt.time(state.measured_at)) continue;
    if (!latest || Date.parse(state.measured_at) > Date.parse(latest.measured_at)) latest = state;
  }
  return latest;
}

async function listLimits(det) {
  const seats = (await loadSeats()).filter((s) => s.is_active);
  if (!det.alive()) return;
  seats.sort((a, b) => LEVEL_ORDER[limitLevel(a.limit, a.windows)] - LEVEL_ORDER[limitLevel(b.limit, b.windows)]);
  if (!seats.length) return det.body.append(empty("empty.seats"));
  const ul = h("ul", { class: "nx-rows", role: "list" });
  for (const s of seats) {
    const lv = limitLevel(s.limit, s.windows);
    const row = h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph(lv), detailLink("seat", s.id, seatName(s))),
      facts([["field.status", measured(s.status, (v) => codeEl("seat_status", v))]]),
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
    const freshness = stateFreshness(u);
    const show = freshness === "fresh" && u.value != null;
    body.append(h("tr", {},
      h("th", { scope: "row" }, codeEl("window_kind", w.window_kind)),
      h("td", {}, show ? h("span", {}, bar(u.value), " ", fmt.pct(u.value)) : glyph("unknown"), " ",
        u.value == null ? codeEl("reason", u.reason || "not_measured", { class: "nx-muted" }) : null),
      h("td", {}, show && w.resets_at ? timeEl(w.resets_at) : h("span", { class: "nx-muted", text: t("value.unknown") })),
      h("td", {}, sourceLine(u.measured_at, u.source || "limit_register", freshness))));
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
  const problems = (d.problems || []).filter((s) => paymentLevel(s) === "crit");
  const unverified = (d.problems || []).filter((s) => paymentLevel(s) === "unknown" || s.payment?.evidence_level === "unverified");
  if (!problems.length) prob.append(empty("empty.payment_problems"));
  else prob.append(h("ul", { role: "list", class: "nx-rows" }, ...problems.map(paymentRow)));
  if (unverified.length) {
    prob.append(h("h3", { text: t("payments.unverified") }),
      h("ul", { role: "list", class: "nx-rows" }, ...unverified.map(paymentRow)));
  }
  det.body.append(cal, prob);
}

function paymentLevel(s) {
  const status = s.payment?.status;
  if (["unknown", "unverified_24h"].includes(stateFreshness(status)) || status?.value == null || status.value === "unknown") return "unknown";
  const st = status.value;
  if (st === "failed" || st === "overdue") return "crit";
  if (s.payment?.evidence_level === "unverified") return "warn";
  return st === "paid" ? "ok" : "unknown";
}

function summarizePayments(subscriptions, dueWithin) {
  let attention = 0;
  let unverified = 0;
  let critical = false;
  for (const { payment } of subscriptions) {
    const status = payment?.status;
    const checked = !["unknown", "unverified_24h"].includes(stateFreshness(status)) && status?.value && status.value !== "unknown";
    const problem = checked && ["failed", "overdue"].includes(status.value);
    const days = payment?.days_until;
    const scheduled = payment?.basis === "renews_at" && Number.isInteger(days) && days >= 0 && days <= dueWithin;
    if (!checked || payment.evidence_level === "unverified") unverified += 1;
    if (scheduled || problem) attention += 1;
    if (problem) critical = true;
  }
  const level = critical ? "crit" : attention ? "warn" : unverified || !subscriptions.length ? "unknown" : "ok";
  const observation = latestObservation(subscriptions.map((s) => s.payment?.status));
  return { attention, unverified, level, due_within_days: dueWithin, observation };
}

function paymentDate(payment) {
  const label = payment?.basis === "period_end" ? "payment.period_end" : "payment.expected";
  return [label, payment?.next_expected ? timeEl(payment.next_expected, "date") : null];
}

function paymentRow(s) {
  const p = s.payment || {};
  const price = p.price || {};
  return h("li", { class: "nx-row" },
    h("div", { class: "nx-row__head" }, glyph(paymentLevel(s)),
      detailLink("subscription", s.id, subscriptionName(s))),
    facts([
      paymentDate(p),
      ["payment.amount", price.amount === null || price.amount === undefined ? null : fmt.money(price.amount, price.currency)],
      ["payment.status", paymentStatus(p.status)],
      ["payment.evidence", codeEl("evidence_level", p.evidence_level)],
    ]));
}

function subscriptionName(subscription) {
  return [subscription.provider?.name, subscription.plan_name].filter(Boolean).join(" · ") || t("type.subscription");
}

function paymentStatus(status) {
  return measured(status && { ...status, reason: status.reason || "status_not_checked" }, (v) => codeEl("payment_status", v));
}

async function selectSubscription(id) {
  const det = detailStart(t("type.subscription"), "subscription");
  try {
    const [payments, seats] = await Promise.all([api("/payments?within_days=30"), loadSeats()]);
    if (!det.alive()) return;
    const result = payments.data || {};
    let subscription = [...(result.upcoming || []), ...(result.problems || [])].find((s) => String(s.id) === String(id));
    if (!subscription) {
      const subscriptions = await apiAll("/subscriptions?active=all", Infinity);
      subscription = subscriptions.find((s) => String(s.id) === String(id));
    }
    if (!det.alive()) return;
    if (!subscription) throw new ApiError(404, "not_found", "");
    showSubscription(det, subscription, seats.filter((s) => s.subscription_id === subscription.id));
  } catch (e) {
    detailError(det, e);
  }
}

function showSubscription(det, s, seats) {
  det.head.querySelector(".nx-detail__title").textContent = subscriptionName(s);
  const p = s.payment || {};
  const price = p.price || {};
  det.body.append(facts([
    ["sub.provider", s.provider?.name || null],
    ["sub.plan", s.plan_name],
    ["sub.account", s.account_label],
    ["sub.billing", codeEl("billing_kind", s.billing_kind)],
    ["payment.amount", price.amount === null || price.amount === undefined ? null : fmt.money(price.amount, price.currency)],
    ["sub.cadence", codeEl("cadence", price.cadence)],
    paymentDate(p),
    ["payment.status", paymentStatus(p.status)],
    ["payment.evidence", codeEl("evidence_level", p.evidence_level)],
    ["sub.last_charge", s.last_charge ? h("span", {}, timeEl(s.last_charge.occurred_at, "date"), " · ", fmt.money(s.last_charge.amount, s.last_charge.currency) || "",
      " · ", t(s.last_charge.confirmed ? "payment.confirmed" : "payment.not_confirmed")) : null],
    ["sub.payer", s.payer_label],
    ["sub.seats", seats.length ? h("ul", { class: "nx-plain", role: "list" }, ...seats.map((seat) =>
      h("li", {}, detailLink("seat", seat.id, seatName(seat))))) : undefined],
  ]));
}

async function listToClassify(det) {
  const devs = await apiAll("/devices?to_classify=1");
  if (!det.alive()) return;
  if (!devs.length) return det.body.append(empty("empty.to_classify"));
  det.body.append(h("p", { class: "nx-muted", text: t("classify.from_m2") }),
    h("ul", { role: "list", class: "nx-rows" }, ...devs.map((d) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph("warn"), detailLink("device", d.id, d.display_name)),
      facts([["device.kind", codeEl("device_kind", d.device_kind)], ["device.seen", measured(d.status, (v) => codeEl("device_status", v))]])))));
}

async function listConflicts(det) {
  const rows = await apiAll("/conflicts?decision=open");
  if (!det.alive()) return;
  if (!rows.length) return det.body.append(empty("empty.conflicts"));
  det.body.append(h("p", { class: "nx-muted", text: t("conflict.from_m2") }),
    h("ul", { role: "list", class: "nx-rows" }, ...rows.map((c) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph(["high", "blocker"].includes(c.severity) ? "crit" : "warn"),
        h("strong", {}, codeEl("conflict_type", c.conflict_type)),
        h("span", { class: "nx-muted" }, codeEl("type", c.entity?.type), c.field_name ? h("span", {}, " · ", codeEl("field_name", c.field_name)) : null)),
      facts([
        ["conflict.a", c.a ? h("span", {}, sourceEl(c.a.source), " ", conflictValue(c, c.a.value)) : null],
        ["conflict.b", c.b ? h("span", {}, sourceEl(c.b.source), " ", conflictValue(c, c.b.value)) : undefined],
        ["conflict.proposal", c.proposed_resolution],
        ["conflict.found", timeEl(c.created_at)],
      ])))));
}

function conflictValue(conflict, value) {
  if (conflict.value_hidden) return t("conflict.hidden");
  if (["display_name", "description"].includes(conflict.field_name)) return value;
  return codeEl(conflict.field_name || "conflict_value", value);
}

// ------------------------------------------------------------------ detail pane

function detailStart(title, kind) {
  S.detailToken += 1;
  const token = S.detailToken;
  const root = $("[data-nx-detail]");
  const body = h("div", { class: "nx-detail__body" });
  const head = h("header", { class: "nx-detail__head" },
    h("button", { type: "button", class: "nx-ctl nx-back", "data-nx-show": "tree", onclick: () => showPane("tree"), text: t("mobile.back") }),
    h("h1", { class: "nx-detail__title", tabindex: "-1", text: title }), kind ? codeEl("type", kind, { class: "nx-chip" }) : null);
  root.replaceChildren(head, body);
  showPane("detail");
  $(".nx-detail__title", root).focus({ preventScroll: true });
  return { body, head, alive: () => token === S.detailToken };
}

function detailError(det, e) {
  if (!det.alive()) return;
  const code = e instanceof ApiError ? e.code : "internal_error";
  det.body.append(h("p", { class: "nx-error", role: "alert" }, glyph("crit"), " ", codeEl("error_code", code)));
}

function tabs(det, defs, initial) {
  const list = h("div", { class: "nx-tabs", role: "tablist", "aria-label": t("tabs.label") });
  const panel = h("div", { class: "nx-tabpanel", role: "tabpanel", tabindex: "0" });
  const btns = [];
  let active = -1;
  const select = async (i, focus) => {
    active = i;
    btns.forEach((b, j) => { b.setAttribute("aria-selected", String(i === j)); b.tabIndex = i === j ? 0 : -1; });
    panel.setAttribute("aria-labelledby", btns[i].id);
    panel.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
    if (focus) btns[i].focus();
    const d = defs[i];
    if (d.from && d.from !== "M1") {
      panel.replaceChildren(h("p", { class: "nx-muted" }, glyph("sleep"), " ", t("tab.from", { m: codeText("milestone", d.from) })));
      return;
    }
    try {
      const out = await d.render();
      if (!det.alive() || active !== i) return;
      panel.replaceChildren(...(Array.isArray(out) ? out : [out]));
    } catch (e) {
      if (!det.alive() || active !== i) return;
      panel.replaceChildren();
      detailError({ body: panel, alive: det.alive }, e);
    }
  };
  const choose = (i, focus) => {
    rememberDetailTab(i);
    select(i, focus);
  };
  defs.forEach((d, i) => {
    const id = "nx-tab-" + S.detailToken + "-" + i;
    const b = h("button", {
      type: "button", role: "tab", id, class: "nx-tab", "aria-controls": "nx-tabpanel-" + S.detailToken,
      onclick: () => choose(i, false),
      onkeydown: (e) => {
        if (e.key === "ArrowRight") { e.preventDefault(); choose((i + 1) % defs.length, true); }
        else if (e.key === "ArrowLeft") { e.preventDefault(); choose((i - 1 + defs.length) % defs.length, true); }
        else if (e.key === "Home") { e.preventDefault(); choose(0, true); }
        else if (e.key === "End") { e.preventDefault(); choose(defs.length - 1, true); }
      },
    }, t(d.key), d.from && d.from !== "M1" ? h("small", { class: "nx-muted", text: " " + t("bar.from", { m: codeText("milestone", d.from) }) }) : null);
    btns.push(b);
    list.append(b);
  });
  panel.id = "nx-tabpanel-" + S.detailToken;
  det.body.append(list, panel);
  select(Math.min(defs.length - 1, Math.max(0, initial || 0)), false);
  return { select };
}

// ------------------------------------------------------------------ details by node type

function nodeOf(id) {
  return S.treeIndex.get(id);
}

async function selectNode(id, tabIndex) {
  const n = nodeOf(id);
  S.selected = id;
  markSelected(id);
  if (!n) return;
  if (n.type === "seat") return selectSeat(n.ref, n);
  if (n.type === "agent") return selectAgent(n.ref, tabIndex);
  if (n.type === "device") return selectDevice(n.ref, tabIndex);
  if (n.type === "project") return selectProject(n.ref, tabIndex);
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
      if (!v.length) return reasonNote("empty.history", r.meta?.reason);
      return h("ol", { class: "nx-rows", role: "list" }, ...v.map((x) => h("li", { class: "nx-row" },
        h("div", { class: "nx-row__head" }, timeEl(x.recorded_at), sourceEl(r.data.source?.table)))));
    },
  };
}

function showPlain(n) {
  const det = detailStart(n.label, n.type);
  const a = n.attrs || {};
  const rows = [];
  if (a.kind) rows.push(["field.kind", codeEl("kind", a.kind)]);
  if (a.unit_kind) rows.push(["field.kind", codeEl("unit_kind", a.unit_kind)]);
  if (a.role_kind) rows.push(["field.kind", codeEl("role_kind", a.role_kind)]);
  if (a.bot_kind) rows.push(["field.kind", codeEl("bot_kind", a.bot_kind)], ["bot.controlled_by", codeEl("controlled_by", a.controlled_by)]);
  if (a.status) rows.push(["field.status", measured(a.status, (v) => codeEl("agent_status", v))]);
  const kids = (S.tree?.children.get(n.id) || []).map(nodeOf).filter(Boolean);
  tabs(det, [
    { key: "tab.overview", render: () => [rows.length ? facts(rows) : null, kids.length ? h("ul", { class: "nx-rows", role: "list" }, ...kids.map((k) => h("li", { class: "nx-row" },
      detailLink("node", k.id, k.label), " ", codeEl("type", k.type, { class: "nx-chip" })))) : null] },
    historyTab(n.type === "org_unit" ? "org_unit" : n.type, n.ref),
  ]);
}

async function selectSeat(seatId) {
  const det = detailStart(t("type.seat"), "seat");
  try {
    const [r, seats] = await Promise.all([
      api("/seats/" + seatId + "/limits"), loadSeats(), loadTree().catch(() => null),
    ]);
    if (!det.alive()) return;
    const d = r.data;
    const seat = seats.find((s) => String(s.id) === String(seatId));
    const agents = parentsOf("seat:" + seatId).filter((n) => n.type === "agent");
    const device = relatedNode("device", seat?.primary_device_id) || (seat?.primary_device_id ?
      detailLink("device", seat.primary_device_id, t("type.device")) : null);
    det.head.querySelector(".nx-detail__title").textContent = seatName(d.seat);
    det.body.append(facts([
      ["field.status", seat ? measured(seat.status, (v) => codeEl("seat_status", v)) : undefined],
      ["type.agent", agents.length ? h("ul", { class: "nx-plain", role: "list" }, ...agents.map((n) =>
        h("li", {}, detailLink("agent", n.ref, n.label)))) : undefined],
      ["agent.device", device || undefined],
      ["agent.plan", seat?.subscription_id ? detailLink("subscription", seat.subscription_id, t("type.subscription")) : undefined],
    ]), limitSummary(d.limit, d.latest), windowsTable(d.latest || []));
  } catch (e) {
    detailError(det, e);
  }
}

function limitSummary(l, windows = [], compact = false) {
  if (!l) return empty("empty.no_limit_measurement");
  const level = limitLevel(l, windows);
  const evidence = level === "unknown" ? windows.map((w) => w.used_pct).filter(Boolean)
    .sort((a, b) => (Date.parse(a.measured_at) || Infinity) - (Date.parse(b.measured_at) || Infinity))
    .find((u) => stateFreshness(u) !== "fresh") :
    windows.find((w) => w.window_kind === l.window_kind)?.used_pct;
  const state = evidence || l;
  return h(compact ? "span" : "div", { class: compact ? "nx-ti__pct" : "nx-limitsum" }, glyph(level), " ",
    level !== "unknown" ? h("strong", { text: fmt.pct(l.max_used_pct) }) : null,
    level !== "unknown" && l.window_kind ? h("span", {}, " ", codeEl("window_kind", l.window_kind, { class: "nx-muted" })) : null,
    l.max_used_pct == null || evidence?.reason ? h("span", {}, codeEl("reason", evidence?.reason || l.reason || "not_measured"), " ") : null, " ",
    sourceLine(state.measured_at, state.source || "limit_register", stateFreshness(state)));
}

function relatedNode(kind, id, name) {
  const node = nodeOf(kind + ":" + id);
  if (["agent", "seat", "device", "project", "skill"].includes(kind) && id && (name || node)) {
    return detailLink(kind, id, name || node.label);
  }
  return node ? detailLink("node", node.id, name || node.label) : name || null;
}

async function selectAgent(id, tabIndex) {
  const n = S.treeIndex.get("agent:" + id);
  const det = detailStart(n ? n.label : t("type.agent"), "agent");
  let a;
  try {
    const [response] = await Promise.all([api("/agents/" + id), loadTree().catch(() => null)]);
    a = response.data;
  } catch (e) {
    return detailError(det, e);
  }
  if (!det.alive()) return;
  det.head.querySelector(".nx-detail__title").textContent = a.display_name;
  const seat = a.seat || {};
  const sub = a.subscription;
  const manual = a.autonomy_level === 3;
  const freshness = stateFreshness(a.status);
  const statusLv = manual ? "manual" : freshness === "fresh" && ["sleeping", "paused"].includes(a.status?.value) ? "sleep" : limitLevel(seat.limit, seat.windows);
  det.head.append(glyph(statusLv, measured(a.status, (v) => codeEl("agent_status", v))));
  tabs(det, [
    { key: "tab.overview", render: () => [
      limitSummary(seat.limit, seat.windows),
      facts([
        ["agent.provider", sub?.provider?.name || (seat.provider ? codeEl("provider", seat.provider.key) : null)],
        ["agent.seat", seat.id ? detailLink("seat", seat.id, seatName(seat)) : null],
        ["agent.plan", sub ? detailLink("subscription", sub.id, subscriptionName(sub)) : null],
        ["agent.family", codeEl("model_family", a.model_family)],
        ["agent.device", a.device ? h("span", {}, detailLink("device", a.device.id, a.device.display_name), " · ", codeEl("device_class", a.device.device_class)) : null],
        ["agent.autonomy", codeEl("autonomy_level", a.autonomy_level)],
        ["agent.trust", codeEl("trust_level", a.trust_level)],
        ["agent.status", measured(a.status, (v) => codeEl("agent_status", v))],
        paymentDate(sub?.payment),
        ["payment.status", sub ? paymentStatus(sub.payment?.status) : null],
      ]),
      manual ? h("p", { class: "nx-note" }, glyph("manual"), " ", t("agent.manual_only")) : null,
      h("p", { class: "nx-muted" }, glyph("sleep"), " ", t("agent.actions_from_m2")),
    ] },
    { key: "tab.limits", render: () => [seat.id ? detailLink("seat", seat.id, seatName(seat)) : null, limitSummary(seat.limit, seat.windows), windowsTable(seat.windows || [])] },
    { key: "tab.payment", render: () => (sub ? paymentRowDetail(sub) : empty("empty.no_subscription")) },
    { key: "tab.sessions", render: () => (a.sessions?.length ? h("ul", { class: "nx-rows", role: "list" }, ...a.sessions.map((s) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, h("strong", { text: s.product + (s.version ? " " + s.version : "") }),
        relatedNode("device", s.device_id) || (s.device_id ? detailLink("device", s.device_id, t("type.device")) : null)),
      facts([["session.auth", measured(s.auth_state, (v) => codeEl("auth_state", v))]])))) : empty("empty.sessions")) },
    { key: "tab.skills", render: () => reasonNote("empty.skills_for_agent", a.skills?.reason) },
    { key: "tab.projects", render: () => (a.projects?.length ? h("ul", { class: "nx-rows", role: "list" }, ...a.projects.map((p) => h("li", { class: "nx-row" },
      detailLink("project", p.project_id, p.display_name), " ",
      codeEl("member_role", p.member_role, { class: "nx-chip" })))) : empty("empty.projects")) },
    historyTab("agent", id),
    { key: "tab.actions", from: "M2", render: () => null },
  ], tabIndex || 0);
}

function paymentRowDetail(s) {
  const wrap = h("div");
  const p = s.payment || {};
  const price = p.price || {};
  wrap.append(facts([
    ["sub.plan", detailLink("subscription", s.id, subscriptionName(s))], ["sub.account", s.account_label],
    ["payment.amount", price.amount === null || price.amount === undefined ? null : fmt.money(price.amount, price.currency)],
    ["sub.cadence", codeEl("cadence", price.cadence)],
    paymentDate(p),
    ["payment.status", paymentStatus(p.status)],
    ["payment.evidence", codeEl("evidence_level", p.evidence_level)],
  ]));
  return wrap;
}

function deviceStatus(status) {
  return measured(status && { ...status, reason: status.reason || "never_seen" }, (v) => codeEl("device_status", v));
}

function deviceLevel(status) {
  if (["unknown", "unverified_24h"].includes(stateFreshness(status))) return "unknown";
  if (status?.value === "active") return stateFreshness(status) === "fresh" ? "ok" : "warn";
  if (status?.value === "sleeping") return "sleep";
  return status?.value === "offline" ? "crit" : "unknown";
}

async function selectDevice(id, tabIndex) {
  const det = detailStart(t("type.device"), "device");
  let d;
  try {
    const [response] = await Promise.all([api("/devices/" + id), loadTree().catch(() => null)]);
    d = response.data;
  } catch (e) {
    return detailError(det, e);
  }
  if (!det.alive()) return;
  det.head.querySelector(".nx-detail__title").textContent = d.display_name;
  det.head.append(glyph(deviceLevel(d.status), deviceStatus(d.status)));
  const c = d.capacity || {};
  tabs(det, [
    { key: "tab.overview", render: () => [facts([
      ["device.class", d.device_class ? codeEl("device_class", d.device_class, { class: "nx-chip" }) : null],
      ["device.kind", codeEl("device_kind", d.device_kind)],
      ["device.os", d.os?.name ? d.os.name + (d.os.version ? " " + d.os.version : "") : null],
      ["device.use", codeEl("agent_use", d.agent_use)],
      ["device.consent", codeEl("user_consent", d.user_consent?.value)],
      ["device.parent", d.parent ? detailLink("device", d.parent.id, d.parent.display_name) : undefined],
      ["device.vmid", d.pve_vmid ?? undefined],
      ["device.seen", deviceStatus(d.status)],
      ["device.addresses", d.interfaces?.length ? h("ul", { class: "nx-plain", role: "list" }, ...d.interfaces.map((i) => h("li", {},
        h("code", { text: i.mac }), " ", measured(i.last_ip, (address) => h("code", { text: address }))))) : null],
    ]), d.conflicts?.length ? h("section", { class: "nx-section" }, h("h3", { text: t("device.conflicts") }),
      h("ul", { class: "nx-rows", role: "list" }, ...d.conflicts.map((x) => h("li", { class: "nx-row" }, glyph("warn"), " ", codeEl("conflict_type", x.conflict_type), " · ",
        codeEl("field_name", x.field_name), " · ", x.proposed_resolution || "")))) : null] },
    { key: "tab.capacity", render: () => [c.measured_at && stateFreshness(c) !== "unverified_24h" ? facts([
      ["cap.cpu", [c.cpu?.model, c.cpu?.cores ? t("cap.cores", { n: c.cpu.cores }) : null, c.cpu?.threads ? t("cap.threads", { n: c.cpu.threads }) : null].filter(Boolean).join(" · ") || null],
      ["cap.ram", c.ram_mb?.total ? t("cap.ram_value", { total: fmt.num(Math.round(c.ram_mb.total / 1024)), free: c.ram_mb.free === null || c.ram_mb.free === undefined ? "?" : fmt.num(Math.round(c.ram_mb.free / 1024)) }) : null],
      ["cap.disk", c.disk?.used_pct === null || c.disk?.used_pct === undefined ? null : h("span", {}, bar(c.disk.used_pct, c.disk.used_pct >= 90 ? "crit" : c.disk.used_pct >= 80 ? "warn" : "ok"), " ", fmt.pct(c.disk.used_pct))],
      ["cap.battery", c.battery?.pct === null || c.battery?.pct === undefined ? null : h("span", {}, glyph(c.battery.pct <= 10 ? "crit" : c.battery.pct <= 30 ? "warn" : "ok"), " ", fmt.pct(c.battery.pct), c.battery.on_battery ? " · " + t("cap.on_battery") : "")],
      ["cap.sessions", c.sessions?.allowed_max ? t("cap.sessions_value", { allowed: c.sessions.allowed_max, measured: c.sessions.measured_max ?? "?" }) : null],
      ["cap.backup", c.backup?.state ? h("span", {}, codeEl("backup_state", c.backup.state), " ", c.backup.verified_at ? timeEl(c.backup.verified_at) : "") : null],
    ]) : !c.measured_at ? reasonNote("empty.capacity", c.reason) : glyph("unknown"), sourceLine(c.measured_at, c.source, stateFreshness(c))] },
    { key: "tab.sessions", render: () => {
      const out = [];
      if (d.agents?.length) out.push(h("h3", { text: t("device.agents") }), h("ul", { class: "nx-rows", role: "list" }, ...d.agents.map((a) => h("li", { class: "nx-row" },
        detailLink("agent", a.id, a.display_name), " ",
        nodeOf("agent:" + a.id)?.attrs?.status ? measured(nodeOf("agent:" + a.id).attrs.status, (v) => codeEl("agent_status", v)) : null))));
      if (d.sessions?.length) out.push(h("h3", { text: t("device.sessions") }), h("ul", { class: "nx-rows", role: "list" }, ...d.sessions.map((s) => h("li", { class: "nx-row" },
        h("strong", { text: s.product + (s.version ? " " + s.version : "") }), " ", measured(s.auth_state, (v) => codeEl("auth_state", v)), " ",
        s.agent_id ? relatedNode("agent", s.agent_id) || detailLink("agent", s.agent_id, t("type.agent")) : null))));
      return out.length ? out : empty("empty.sessions");
    } },
    { key: "tab.guests", render: () => (d.children?.length ? h("ul", { class: "nx-rows", role: "list" }, ...d.children.map((g) => h("li", { class: "nx-row" },
      h("div", { class: "nx-row__head" }, glyph(deviceLevel(g.status), deviceStatus(g.status)),
        detailLink("device", g.id, (g.pve_vmid ? g.pve_vmid + " · " : "") + g.display_name),
        codeEl("device_class", g.device_class, { class: "nx-chip" }))))) : empty("empty.guests")) },
    historyTab("device", id),
    { key: "tab.actions", from: "M2", render: () => null },
  ], tabIndex);
}

async function selectProject(id, tabIndex) {
  const det = detailStart(t("type.project"), "project");
  let p;
  try {
    const [response] = await Promise.all([api("/projects/" + id), loadTree().catch(() => null)]);
    p = response.data;
  } catch (e) {
    return detailError(det, e);
  }
  if (!det.alive()) return;
  det.head.querySelector(".nx-detail__title").textContent = p.display_name;
  tabs(det, [
    { key: "tab.overview", render: () => facts([
      ["project.unit", relatedNode("org_unit", p.org_unit?.id, p.org_unit?.display_name)],
      ["project.lead", relatedNode("role", p.lead_role?.id, p.lead_role?.display_name)],
      ["project.production", t(p.production_touching ? "value.yes" : "value.no")],
      ["project.counts", t("project.counts_value", { m: p.counts?.members ?? 0, c: p.counts?.checklists ?? 0, t: p.counts?.tasks ?? 0 })],
    ]) },
    { key: "tab.checklist", render: () => projectChecklists(p) },
    { key: "tab.tasks", render: () => projectTasks(p) },
    { key: "tab.members", render: () => (p.members?.length ? h("ul", { class: "nx-rows", role: "list" }, ...p.members.map((m) => h("li", { class: "nx-row" },
      relatedNode(m.member.type, m.member.id, m.member.display_name),
      " ", codeEl("member_role", m.member_role, { class: "nx-chip" })))) : empty("empty.members")) },
    { key: "tab.documents", render: () => reasonNote("empty.documents", p.documents?.reason) },
    { key: "tab.limits", render: async () => {
      const r = (await api("/projects/" + id + "/limits")).data;
      if (!r.members?.length) return empty("empty.members");
      return h("ul", { class: "nx-rows", role: "list" }, ...r.members.map((m) => h("li", { class: "nx-row" },
        h("div", { class: "nx-row__head" }, detailLink("agent", m.agent.id, m.agent.display_name),
          m.seat_id ? detailLink("seat", m.seat_id, t("type.seat")) : null),
        limitSummary(m.limit, m.windows))));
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
    const counts = Object.entries(c.items_by_state || {}).map(([state, count]) =>
      h("span", {}, " · ", codeEl("work_state", state), " ", fmt.num(count)));
    const sec = h("details", { class: "nx-checklist" },
      h("summary", {}, h("strong", { text: c.name }), h("span", { class: "nx-muted" }, counts), c.due_at ? h("span", {}, " · ", t("check.due"), " ", timeEl(c.due_at)) : null));
    sec.addEventListener("toggle", async () => {
      if (!sec.open || sec.dataset.loaded) return;
      sec.dataset.loaded = "1";
      try {
        const items = (await api("/checklists/" + encodeURIComponent(c.checklist_key) + "/items?limit=200")).data?.items || [];
        sec.append(items.length ? h("ol", { class: "nx-items", role: "list" }, ...items.map((it) => h("li", { class: "nx-item", "data-depth": String(Math.min(6, it.depth || 0)) },
          glyph(workLevel(it.work_state?.value), codeEl("work_state", it.work_state?.value)), " ", h("span", { text: it.title }),
          it.due_at ? h("small", { class: "nx-muted" }, " · ", t("check.due"), " ", timeEl(it.due_at)) : null))) : empty("empty.items"));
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
      h("div", { class: "nx-row__head" }, glyph(stateFreshness(x.status) === "unverified_24h" ? "unknown" : workLevel(x.status?.value)), h("span", { text: x.title })),
      facts([["field.status", measured(x.status, (v) => codeEl("task_status", v))], ["task.updated", timeEl(x.updated_at)]])))),
    h("p", { class: "nx-muted" }, glyph("sleep"), " ", t("tasks.new_from_m3"))];
}

function selectSkill(s, tabIndex) {
  const det = detailStart(s.name, "skill");
  tabs(det, [
    { key: "tab.overview", render: () => facts([
      ["skill.description", s.description], ["skill.category", codeEl("category", s.category)],
      ["field.status", measured(s.status, (v) => codeEl("skill_status", v))], ["value.source", sourceEl(s.source)],
    ]) },
    { key: "tab.versions", render: async () => {
      const r = await api("/skills/" + s.id + "/versions");
      return (r.data || []).length ? null : reasonNote("empty.history", r.meta?.reason);
    } },
    { key: "tab.assignments", from: "M3", render: () => null },
    { key: "tab.installs", from: "M3", render: () => null },
  ], tabIndex);
}

// ------------------------------------------------------------------ navigation

function viewDefinitions() {
  const core = Object.entries(CORE_VIEWS).map(([id, page]) => ({ id, page, title_key: "view." + id }));
  const alerts = BAR.filter((b) => b.from === "M1" && alertView(b.id).startsWith("bar:"))
    .map(({ id }) => ({ id: alertView(id), page: NEXUS_OVERVIEW, title_key: "bar." + id }));
  return [...core, ...moduleViews(), ...alerts];
}

function defaultView(page, views) {
  if (page === NEXUS_OVERVIEW) return views.find((v) => v.id === "dashboard");
  return views.find((v) => v.nav === page) ?? views.find((v) => v.page === page);
}

function navigationLink({ key, href, external, address = key }, current, suffix = "") {
  const count = address === "e-maily" ? "mail" : address === "e-maily/na-schvalenie" ? "approval" : null;
  const description = count ? "nx-nav-count-" + count + suffix : null;
  return h("a", {
    class: "nx-ctl nx-icon-control", href, "data-nx-route": !external,
    "aria-current": current ? "page" : null, "aria-label": t(key),
    "data-nx-nav-count": count, "aria-describedby": description,
  }, navIcon(S.config.nav_icons[address]),
  count && h("span", { class: "nx-nav-badge", "aria-hidden": "true", hidden: true }),
  count && h("span", { class: "nx-sr", id: description, "data-nx-count-text": true }),
  current && h("span", { class: "nx-nav-current-label", "aria-hidden": "true", text: t(key) }), navTooltip(key));
}

function renderNavigation(page = null) {
  const agenda = page?.split("/")[0];
  const primary = $("[data-nx-primary-links]");
  const secondary = $("[data-nx-secondary-links]");
  const preview = $("[data-nx-primary-current]");
  const active = document.activeElement;
  const focusedList = active?.matches("a") && [primary, secondary, preview].find((list) => list.contains(active));
  const entries = S.session?.navigation || [];
  const current = entries.find((entry) => !entry.external && (entry.key === "nav.home" ? page === "" : agenda === entry.agenda));
  const primaryLink = (entry, suffix) => navigationLink({ ...entry, address: entry.agenda ?? entry.key }, entry === current, suffix);
  primary.replaceChildren(...entries.map((entry) => h("li", {}, primaryLink(entry))));
  preview.replaceChildren(...(current ? [primaryLink(current, "-preview")] : []));
  preview.hidden = !current;
  $("[data-nx-primary]").hidden = !entries.length;
  const slugs = S.config.navigation[agenda] || [];
  secondary.replaceChildren(...slugs.map((slug) => {
    const target = agenda + "/" + slug;
    return h("li", {}, navigationLink({ key: "nav." + agenda + "." + slug, href: pageHref(target), address: target }, target === page));
  }));
  $("[data-nx-secondary]").hidden = !slugs.length;
  renderNavigationCounts();
  if (focusedList) $$("a", focusedList).find((link) => link.href === active.href)?.focus({ preventScroll: true });
}

function pageHref(page, params) {
  const query = new URLSearchParams(params).toString();
  return BASE + (page ? page + "/" : "") + (query ? "?" + query : "");
}

function viewHref(view, detail = {}) {
  const views = viewDefinitions();
  const definition = views.find((v) => v.id === view);
  if (!definition?.page) return pageHref(NEXUS_OVERVIEW);
  const { page } = definition;
  const params = {};
  if (defaultView(page, views)?.id !== view) params.view = view;
  if (detail.kind) {
    params.kind = detail.kind;
    params.id = detail.id;
    if (Number.isInteger(detail.tabIndex)) params.tab = detail.tabIndex;
  }
  return pageHref(page, params);
}

function validDetail(kind, id) {
  return DETAIL_VIEWS.has(kind) && (kind === "node" ? /^[a-z_]+:[1-9][0-9]*$/.test(id) : /^[1-9][0-9]*$/.test(id));
}

function tabIndex(tab) {
  return /^[0-9]+$/.test(tab) && Number.isSafeInteger(Number(tab)) ? Number(tab) : undefined;
}

function migrateLegacyRoute() {
  const { hash, pathname, search } = window.location;
  if (hash.startsWith("#nx/")) {
    let href = pageHref(NEXUS_OVERVIEW);
    try {
      const parts = hash.slice(4).split("/").map(decodeURIComponent);
      const [oldView, kind, id, tab] = parts;
      const view = oldView === "client-projects" ? "obchod:projects" : oldView;
      if (parts.length === 1) href = viewHref(view);
      else if (parts.length <= 4 && DETAIL_VIEWS.get(kind) === view && validDetail(kind, id)) {
        href = viewHref(view, { kind, id, tabIndex: tabIndex(tab) });
      }
    } catch { /* malformed legacy address */ }
    window.history.replaceState(null, "", href);
  } else if ([BASE + "index.html", BASE + "static/index.html"].includes(pathname)) {
    window.history.replaceState(null, "", BASE + search + hash);
  }
}

function currentRoute() {
  const path = window.location.pathname.slice(BASE.length).replace(/\/$/, "");
  const page = Object.hasOwn(S.config.navigation, path) ? path + "/prehlad" : path;
  const views = viewDefinitions();
  if (!page) {
    const home = views.filter((v) => v.module === "prehlad");
    return { page, definition: home.find((v) => v.view === "dashboard") ?? home[0] ?? defaultView(NEXUS_OVERVIEW, views) };
  }
  const query = new URLSearchParams(window.location.search);
  const kind = query.get("kind");
  const id = query.get("id");
  const detailView = DETAIL_VIEWS.get(kind);
  const valid = validDetail(kind, id) && CORE_VIEWS[detailView] === page;
  const definition = (valid && views.find((v) => v.id === detailView)) ||
    views.find((v) => v.page === page && v.id === query.get("view")) || defaultView(page, views);
  return { page, definition, kind: valid ? kind : null, id, tabIndex: tabIndex(query.get("tab")) };
}

function navigate(href) {
  if (window.location.pathname + window.location.search + window.location.hash !== href) {
    window.history.pushState(null, "", href);
  }
  applyRoute();
}

function navigateView(view) {
  navigate(viewHref(view));
}

function navigateDetail(kind, id) {
  navigate(viewHref(DETAIL_VIEWS.get(kind), { kind, id }));
}

function detailLink(kind, id, label, tab) {
  const href = viewHref(DETAIL_VIEWS.get(kind), { kind, id, tabIndex: tab });
  return h("a", { class: "nx-linkbtn", href, "data-nx-route": true }, label);
}

function rememberDetailTab(tab) {
  const { definition, kind, id } = currentRoute();
  if (kind && definition.id === S.view) {
    window.history.replaceState(null, "", viewHref(S.view, { kind, id, tabIndex: tab }));
  }
}

async function renderRoutedDetail(route, routeToken) {
  const { kind, id, tabIndex } = route;
  if (kind === "agent") return selectAgent(id, tabIndex);
  if (kind === "seat") return selectSeat(id);
  if (kind === "device") return selectDevice(id, tabIndex);
  if (kind === "project") return selectProject(id, tabIndex);
  if (kind === "subscription") return selectSubscription(id);
  if (kind === "node") {
    if (!S.tree) await loadTree();
    if (routeToken !== S.routeToken) return;
    if (nodeOf(id)) return selectNode(id, tabIndex);
  } else if (kind === "skill") {
    if (!S.skills) S.skills = await apiAll("/skills");
    if (routeToken !== S.routeToken) return;
    const skill = S.skills.find((s) => String(s.id) === id);
    if (skill) return selectSkill(skill, tabIndex);
  }
  const det = detailStart(t("error.not_found"));
  detailError(det, new ApiError(404, "not_found", ""));
}

function alertView(id) {
  return id === "limits" || id === "payments" ? id : "bar:" + id;
}

async function applyRoute() {
  if (!S.session?.authenticated) return;
  const token = ++S.routeToken;
  const route = currentRoute();
  const { page, definition } = route;
  S.view = definition?.id;
  S.activeModule = definition?.module ? definition : null;
  S.selected = route.kind === "node" ? route.id : route.kind ? route.kind + ":" + route.id : null;
  renderNavigation(page);
  const tree = TREE_VIEWS.includes(S.view);
  $("[data-nx-work]").dataset.nxLayout = tree ? "tree" : "detail";
  $("[data-nx-mobilenav]").hidden = !tree;
  const showSummary = !!definition && !definition.module;
  $("[data-nx-bar]").hidden = !showSummary;
  if (showSummary && !S.showSummary) {
    S.showSummary = true;
    refreshSummary();
  }
  S.showSummary = showSummary;
  $$("[data-nx-bar-btn]").forEach((b) => b.setAttribute("aria-pressed", String(alertView(b.dataset.nxBarBtn) === S.view)));
  const leftReady = renderLeft();
  S.detailToken += 1;
  $("[data-nx-detail]").replaceChildren();
  try {
    if (route.kind) {
      if (route.kind === "node" || route.kind === "skill") await leftReady;
      if (token === S.routeToken) await renderRoutedDetail(route, token);
    } else if (!definition) {
      const det = detailStart(t("nav." + page.replace("/", ".")));
      det.body.append(empty("nav.preparing"));
    } else if (definition.module) await renderModuleView(definition);
    else if (BAR.some((b) => b.from === "M1" && alertView(b.id) === S.view)) await openBarList(S.view.replace(/^bar:/, ""));
    else if (S.view === "conversations") await renderConversations();
    else if (S.view === "dashboard") {
      const det = detailStart(t("view.dashboard"));
      det.body.append(h("section", { "data-nx-dashboard-summary": "" }));
      renderDashboardSummary();
    } else {
      detailStart(t(definition.title_key));
      if (tree && window.matchMedia("(max-width: 839px)").matches) {
        showPane("tree");
        $("#nx-tree-title").focus({ preventScroll: true });
      }
    }
  } catch (e) {
    if (token === S.routeToken) detailError(detailStart(t("error.generic")), e);
  }
}

function renderDashboardSummary() {
  const target = $("[data-nx-dashboard-summary]");
  if (!target) return;
  const rows = [["limits", "limit_register"], ["payments", "nexus.subscription"]];
  target.replaceChildren(h("h2", {}, t("dashboard.latest_observations")), facts(rows.map(([view, source]) => {
    const state = S.summary?.[view]?.observation;
    return ["view." + view, sourceLine(state?.measured_at, state?.source || source, stateFreshness(state))];
  })));
}

async function renderModuleView(view) {
  const det = detailStart(t(view.title_key));
  const render = S.modules.get(view.module)?.views?.[view.view]?.render;
  if (!render) {
    const module = S.config.modules.find((m) => m.id === view.module);
    det.body.append(empty("empty.module", { m: t(module.title_key) }));
    return;
  }
  try {
    await render(det.body, moduleContext());
  } catch (e) {
    detailError(det, e);
  }
}

async function renderConversations() {
  const det = detailStart(t("view.conversations"));
  det.body.append(empty("chat.from_m2"), h("h2", {}, t("tab.tasks")), empty("tasks.legacy_source"));
  try {
    const tasks = (await api("/tasks?limit=30")).data || [];
    if (!det.alive()) return;
    det.body.append(tasks.length ? h("ul", { class: "nx-rows", role: "list" }, ...tasks.map((task) => h("li", { class: "nx-row" },
      h("strong", {}, task.title || t("value.unknown")), " ", measured(task.status, (v) => codeEl("task_status", v)), " ", timeEl(task.created_at)))) : empty("empty.tasks"));
  } catch (e) {
    detailError(det, e);
  }
}

let pendingTree;

function loadTree() {
  if (S.tree) return Promise.resolve();
  if (!pendingTree) pendingTree = fetchTree().finally(() => { pendingTree = null; });
  return pendingTree;
}

async function fetchTree() {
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
  S.tree = { roots: d.roots, children, parents, register: r.meta?.register };
}

function nodeLevel(n) {
  const a = n.attrs || {};
  if (n.type === "seat") return limitLevel(a.limit);
  if (a.autonomy_level === 3) return "manual";
  if (a.status && typeof a.status === "object" && ["unknown", "unverified_24h"].includes(stateFreshness(a.status))) return "unknown";
  const st = a.status?.value ?? a.status;
  if (["sleeping", "paused", "suspended"].includes(st)) return "sleep";
  if (st === "offline" || st === "blocked") return "crit";
  return null;
}

function passesFilters(n) {
  if (!S.filters.size) return true;
  const lv = nodeLevel(n);
  if (S.filters.has("problems") && lv !== "warn" && lv !== "crit") return false;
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

function renderOrgTree(box, seats) {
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
      const seat = seats.get(String(n.ref));
      out.push(seat ? limitSummary(seat.limit, seat.windows, true) : glyph("unknown"));
    }
    else if (lv && n.type !== "device") out.push(glyph(lv));
    if (n.type === "device") {
      out.push(codeEl("device_class", n.attrs.device_class, { class: "nx-chip" }),
        glyph(deviceLevel(n.attrs.status), deviceStatus(n.attrs.status)));
    }
    return out;
  }, (it, level) => (q ? true : level <= 4));
  w.addEventListener("nx-select", (e) => navigateDetail("node", e.detail));
  box.replaceChildren(w, S.tree.register ? sourceLine(S.tree.register.measured_at, S.tree.register.source, stateFreshness(S.tree.register)) : null);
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
    if (it.cls) return [codeEl("device_class", it.cls, { class: "nx-ti__label" }), h("span", { class: "nx-muted", text: fmt.num(it.items.length) })];
    const d = it.dev;
    return [monogram("device"), h("span", { class: "nx-ti__label", text: (d.pve_vmid ? d.pve_vmid + " · " : "") + d.display_name }),
      glyph(deviceLevel(d.status), deviceStatus(d.status))];
  }, (it) => (q ? true : it.cls ? !["K6", "K7"].includes(it.cls) : false));
  w.addEventListener("nx-select", (e) => { if (e.detail.startsWith("device:")) navigateDetail("device", e.detail.slice(7)); });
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
  w.addEventListener("nx-select", (e) => navigateDetail("project", e.detail.slice(8)));
  box.replaceChildren(w);
}

async function renderSkills(box) {
  if (!S.skills) S.skills = await apiAll("/skills");
  const q = fold($("[data-nx-tree-search]").value);
  const list = S.skills.filter((s) => !q || fold(s.name).includes(q) || fold(s.description).includes(q));
  if (!list.length) return box.replaceChildren(empty(q ? "empty.search" : "empty.skills"));
  const w = treeWidget(t("view.skills"), list.map((s) => ({ key: "skill:" + s.id, s })), () => [], (it) => [
    monogram("skill"), h("span", { class: "nx-ti__label", text: it.s.name }), it.s.category ? codeEl("category", it.s.category, { class: "nx-muted" }) : null], () => false);
  w.addEventListener("nx-select", (e) => navigateDetail("skill", e.detail.slice(6)));
  box.replaceChildren(w, h("p", { class: "nx-muted", text: t("skills.count", { n: S.skills.length }) }));
}

async function renderLeft() {
  const host = $("[data-nx-tree]");
  const box = h("div");
  renderFilters();
  const v = S.view;
  $("[data-nx-tree-search]").closest("label").hidden = !TREE_VIEWS.includes(v);
  host.replaceChildren();
  if (!TREE_VIEWS.includes(v)) return;
  host.append(box);
  try {
    if (v === "tree") {
      const [, seats] = await Promise.all([loadTree(), S.seats || loadSeats().catch(() => [])]);
      renderOrgTree(box, new Map(seats.map((s) => [String(s.id), s])));
    } else if (v === "devices") await renderDevices(box);
    else if (v === "projects") await renderProjects(box);
    else if (v === "skills") await renderSkills(box);
  } catch (e) {
    box.replaceChildren();
    detailError({ body: box, alive: () => true }, e);
  }
}

// ------------------------------------------------------------------ palette (Ctrl+K, /)

function paletteIndex() {
  const items = [{ label: t("nav.home"), typeLabel: t("palette.view"), run: () => navigate(BASE) }];
  for (const [agenda, slugs] of Object.entries(S.config.navigation)) {
    const title = S.session.navigation.find((link) => link.agenda === agenda)?.key;
    for (const slug of slugs) {
      items.push({ label: t("nav." + agenda + "." + slug), extra: title ? t(title) : "", typeLabel: t("palette.view"),
        run: () => navigate(pageHref(agenda + "/" + slug)) });
    }
  }
  const views = viewDefinitions();
  for (const v of views) {
    if (v.page && defaultView(v.page, views) !== v) {
      items.push({ label: t(v.title_key), typeLabel: t(v.id.startsWith("bar:") ? "palette.list" : "palette.view"),
        run: () => navigateView(v.id) });
    }
  }
  for (const n of S.treeIndex.values()) items.push({ label: n.label, typeCode: n.type, extra: n.key, run: () => navigateDetail("node", n.id) });
  for (const d of S.devices || []) items.push({ label: d.display_name, typeLabel: t("type.device"), extra: d.device_key + " " + (d.pve_vmid || ""), run: () => navigateDetail("device", d.id) });
  for (const p of S.projects || []) items.push({ label: p.display_name, typeLabel: t("type.project"), extra: p.project_key, run: () => navigateDetail("project", p.id) });
  for (const s of S.skills || []) items.push({ label: s.name, typeLabel: t("type.skill"), run: () => navigateDetail("skill", s.id) });
  items.push({ label: t("about.title"), typeLabel: t("palette.action"), run: () => $("[data-nx-about]").showModal() });
  return items;
}

function setupPalette() {
  const dlg = $("[data-nx-palette]");
  const input = $("[data-nx-palette-input]");
  const res = $("[data-nx-palette-results]");
  const trigger = $("[data-nx-palette-open]");
  const closeButton = $("[data-nx-palette-close]");
  let hits = [];
  let cur = 0;
  let backdropPressed = false;
  const close = () => {
    dlg.close();
    trigger.focus();
  };
  const choose = (item) => {
    close();
    item.run();
  };
  const backdrop = (event) => {
    const rect = dlg.getBoundingClientRect();
    return event.target === dlg && (event.clientX < rect.left || event.clientX >= rect.right || event.clientY < rect.top || event.clientY >= rect.bottom);
  };
  const draw = () => {
    res.replaceChildren(...hits.map((it, i) => h("li", {
      role: "option", id: "nx-pal-" + i, "aria-selected": String(i === cur), class: "nx-palette__item",
      onclick: () => choose(it),
    }, h("span", { text: it.label }), " ", h("small", { class: "nx-muted" }, it.typeCode ? codeEl("type", it.typeCode) : it.typeLabel))));
    if (hits.length) input.setAttribute("aria-activedescendant", "nx-pal-" + cur);
    else input.removeAttribute("aria-activedescendant");
  };
  const search = () => {
    const q = fold(input.value);
    const all = paletteIndex();
    hits = q ? all.filter((it) => fold(it.label + " " + (it.extra || "")).includes(q)).slice(0, 30) : all.slice(0, 12);
    cur = 0;
    draw();
  };
  const open = async () => {
    if (!S.session?.authenticated || $("dialog[open]")) return;
    input.value = "";
    dlg.showModal();
    input.focus();
    search();
    await Promise.allSettled([
      S.tree || loadTree(),
      S.devices || apiAll("/devices").then((items) => { S.devices = items; }),
      S.projects || apiAll("/projects").then((items) => { S.projects = items; }),
      S.skills || apiAll("/skills").then((items) => { S.skills = items; }),
    ]);
    if (dlg.open) search();
  };
  input.addEventListener("input", search);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" && hits.length) { e.preventDefault(); cur = Math.min(hits.length - 1, cur + 1); draw(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); cur = Math.max(0, cur - 1); draw(); }
    else if (e.key === "Enter" && hits[cur]) { e.preventDefault(); choose(hits[cur]); }
  });
  trigger.addEventListener("click", open);
  closeButton.addEventListener("click", close);
  dlg.addEventListener("cancel", (event) => { event.preventDefault(); close(); });
  dlg.addEventListener("pointerdown", (event) => { backdropPressed = backdrop(event); });
  dlg.addEventListener("click", (event) => {
    if (backdropPressed && backdrop(event)) close();
    backdropPressed = false;
  });
  dlg.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
    } else if (event.key === "Tab") {
      event.preventDefault();
      (document.activeElement === input ? closeButton : input).focus();
    }
  });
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

function aboutFacts() {
  const c = S.config;
  $("[data-nx-about-facts]").replaceChildren(...[
    ["about.version", c.version], ["about.release", c.release], ["about.milestone", codeEl("milestone", c.milestone)],
    ["about.theme", codeEl("theme", c.theme)],
    ["about.modules", c.modules.length ? c.modules.map((m) => t(m.title_key) + " " + m.version).join(", ") : t("value.none")],
  ].map(([k, v]) => h("div", { class: "nx-fact" }, h("dt", { text: t(k) }), h("dd", {}, v))));
  for (const a of $$("[data-nx-source-link]")) {
    if (c.source_url) a.href = c.source_url;
    else a.removeAttribute("href");
  }
}

async function loadSession() {
  try {
    const response = await fetch(BASE + "session", { credentials: "same-origin", cache: "no-store" });
    if (response.ok) return await response.json();
  } catch { /* the console remains signed out if the session cannot be verified */ }
  return null;
}

function refreshNavigationSession() {
  if (S.sessionRequest) return;
  S.sessionRequest = loadSession().then((session) => {
    if (!session || !S.session?.authenticated) return;
    if (!session.authenticated) return signedOut(session);
    if (JSON.stringify(session.navigation) !== JSON.stringify(S.session.navigation)) {
      S.session = session;
      renderNavigation(currentRoute().page);
    }
  }).finally(() => { S.sessionRequest = null; });
}

function showSignedOut() {
  document.body.dataset.nxState = "signedout";
  $("[data-nx-signin]").hidden = false;
  for (const selector of ["bar", "work", "mobilenav", "palette-open", "waiting", "branch", "locale-control", "theme-control", "user"]) {
    $("[data-nx-" + selector + "]").hidden = true;
  }
  renderNavigation();
  setBrandLink();
}

async function boot() {
  try {
    [S.config, S.session] = await Promise.all([
      fetch(BASE + "config.json", { credentials: "same-origin" }).then((r) => r.json()),
      loadSession().then((session) => session || { authenticated: false }),
    ]);
    for (const id of S.modules.keys()) {
      if (!S.config.modules.some((m) => m.id === id)) S.modules.delete(id);
    }
    await loadCatalogue(pickLocale());
  } catch {
    document.body.dataset.nxState = "error";
    return;
  }
  migrateLegacyRoute();
  document.documentElement.dataset.nxThemePackage = S.config.theme;
  applyStaticTexts();
  setupHeader();
  setupPalette();
  S.filters = loadSet(LS_FILTERS);
  S.open = loadSet(LS_OPEN);
  $("[data-nx-tree-search]").addEventListener("input", () => renderLeft());
  $$("[data-nx-mobilenav] [data-nx-show]").forEach((b) => b.addEventListener("click", () => showPane(b.dataset.nxShow)));
  $$("[data-nx-about-open]").forEach((b) => b.addEventListener("click", () => $("[data-nx-about]").showModal()));
  $(".nx-skip").addEventListener("click", (event) => {
    if (!S.session?.authenticated) return;
    event.preventDefault();
    showPane("detail");
    $("#nx-main").focus();
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshSummary(); });
  aboutFacts();
  const sess = S.session;
  if (!sess.authenticated) {
    showSignedOut();
    return;
  }
  document.body.dataset.nxState = "ready";
  for (const selector of ["work", "palette-open", "waiting", "locale-control", "theme-control", "user"]) {
    $("[data-nx-" + selector + "]").hidden = false;
  }
  const { branch } = S.config;
  if (branch) {
    const characters = Array.from(branch);
    $("[data-nx-branch-name]").textContent = characters.length > 8 ? characters.slice(0, 8).join("") + "…" : branch;
    $("[data-nx-branch-full]").textContent = branch;
    $("[data-nx-branch]").hidden = false;
  }
  $("[data-nx-logout] input[name=csrf]").value = sess.csrf;
  renderBar(null);
  document.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest("a[data-nx-route]");
    if (!link) return;
    event.preventDefault();
    navigate(link.pathname + link.search);
  });
  window.addEventListener("popstate", () => {
    migrateLegacyRoute();
    applyRoute();
  });
  applyRoute();
  if (!S.showSummary) refreshSummary();
}

setupNavTooltips();
if (document.body.hasAttribute("data-nx-state")) boot();
