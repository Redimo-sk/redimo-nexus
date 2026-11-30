// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
//
// Console module obchod (read only). Rules of the console modules:
// no HTML strings (DOM nodes only), every text from the catalogue, every value with its time and source, state never by colour alone, GET only.

const P = "/obchod";
const CRIT = new Set(["zmeskana", "failed", "payment_failed", "overdue", "prekrocene", "prekrocene_okamzite", "invalid", "rejected", "returned", "vysoke", "high", "zastarane", "send_outcome_unknown", "chyba"]);
const WARN = new Set(["nova", "otvorena", "caka_ceo", "caka_danovy_poradca", "caka_uctovnik", "caka_advokat", "caka_tretia_strana", "v_rieseni", "neoverena", "neoverene", "na_prevereni",
  "upozornenie", "neuplne", "needs_review", "pending_scan", "pending_approval", "approved", "sending", "missing", "pending_verification", "stredne", "medium", "unverified", "paused", "expired", "not_renewing"]);
const OK = new Set(["splnena", "vyriesena", "aktivna", "overene", "ok", "paid", "sent", "active", "verified", "approved_final", "nizke", "low"]);

function level(v) {
  const s = String(v);
  return CRIT.has(s) ? "crit" : WARN.has(s) ? "warn" : OK.has(s) ? "ok" : null;
}

const INVOICE_SOURCES = ["peppol", "portal"];
const INVOICE_COLS = [["issue_date", "date", "d"], ["number", "number", "t:open"], ["direction", "direction", "u:dir"],
  ["kind", "kind", "u:invoice_kind"], ["counterparty", "counterparty", "t"], ["gross", "gross", "$"], ["due_date", "due", "d"],
  ["status", "status", "g:invoice_status"]];
const MATTER_COLS = [["title", "title", "t:open"], ["matter_key", "key", "t"], ["status", "status", "g:status"],
  ["priority", "priority", "n"], ["risk_level", "risk", "g:risk"], ["due_date", "due", "d"], ["owner", "owner", "t"],
  ["areas", "areas", "l"], ["project", "project", "t"], ["amount_eur", "amount_eur", "e"],
  ["needs_tax_advisor", "advisor", "b"], ["needs_accountant", "accountant", "b"], ["updated_at", "updated", "dt"]];
const PROJECT_COLS = [["label", "label", "t:open"], ["checklists", "checklists", "o"], ["items", "items", "o"], ["hosts", "hosts", "n"],
  ["production_touching", "production", "b"], ["last_release", "last_release", "r"], ["linked", "linked", "b"]];
const MONTH_COLS = [["month", "month", "month"], ["count", "count", "n"], ["total_eur", "total_eur", "e"], ["refunds_eur", "refunds_eur", "e"]];
const RELATIONS = { offer: ["order"], order: ["offer", "invoice"], invoice: ["order"] };
const UNAVAILABLE = new Set(["waiting_for_source", "source_unavailable", "adapter_error", "time_budget", "unconfigured", "unsupported"]);
const DASHBOARD_SEVERITY = new Map([
  ["info", "info"], ["low", "info"], ["warning", "warning"], ["warn", "warning"], ["medium", "warning"],
  ["critical", "critical"], ["crit", "critical"], ["high", "critical"], ["error", "critical"],
]);

const isState = (value) => value && typeof value === "object" && Object.hasOwn(value, "value");
const field = (value) => isState(value) ? value.value : value;
// The console proxy permits colons in invoice keys and rejects percent-encoded path characters.
const recordKey = (value) => typeof value === "string" && /^[a-zA-Z0-9_.:-]{1,160}$/.test(value) && !value.includes("..") && value !== ".";
const matterId = (value) => (typeof value === "string" || Number.isSafeInteger(value)) && /^[1-9][0-9]{0,17}$/.test(value);

function helpers(ctx) {
  const { h, t, has, fmt, ui } = ctx;
  const unknown = () => h("span", { class: "nx-muted", text: t("value.unknown") });
  const label = (keys, value) => {
    const key = keys.find((k) => has(k));
    return h("span", { title: !key && value ? String(value) : null, text: t(key || "obchod.other") });
  };
  const codeText = (group, v) => {
    const suffix = v === "internal" ? "inside" : String(v).replace("/", "");
    return label(["obchod.code." + group + "." + suffix], v);
  };
  const reason = (v) => label(["obchod.reason." + v, "reason." + v], v);
  const source = (meta) => {
    const at = meta?.measured_at;
    const when = at && fmt.time(at);
    const date = at && fmt.date(at);
    const src = meta?.source;
    const result = h("small", { class: "nx-source" });
    if (when && ["stale", "unverified_24h"].includes(meta.freshness)) {
      result.append(ui.glyph("warn", t("fresh.unverified", { when: [date, when].filter(Boolean).join(" · ") })));
    } else if (when) {
      result.append(t("value.measured_at"), " ", ui.timeEl(at));
    } else {
      result.append(t("value.never_measured"));
    }
    if (src) {
      const key = "obchod.code.source." + src;
      result.append(" · ", t("value.source"), " ", has(key) ? t(key) : h("span", { title: src, text: src }));
    }
    return result;
  };
  const measured = (value, meta, render = String, missingReason) => {
    const state = isState(value) ? value : { ...meta, value };
    const why = UNAVAILABLE.has(state.reason) ? state.reason : missingReason || state.reason;
    const proof = state.source && state.measured_at && fmt.time(state.measured_at);
    const present = state.value !== null && state.value !== undefined && state.value !== "";
    const unavailable = UNAVAILABLE.has(state.reason);
    const result = h("span", { class: "nx-measured" + (state.freshness === "unverified_24h" ? " nx-old" : "") });
    if (present && proof && !unavailable) {
      result.append(render(state.value));
      if (why) result.append(" · ", h("small", { class: "nx-muted" }, reason(why)));
    } else {
      result.append(h("span", { class: "nx-muted" }, reason(why || (present ? "not_verified" : "not_reported"))));
    }
    result.append(" ", source(state));
    return result;
  };
  const cell = (kind, v, row) => {
    if (v === null || v === undefined || v === "") return unknown();
    const [k, arg] = kind.split(":");
    switch (k) {
      case "n": return fmt.num(v) ?? String(v);
      case "$": return /^[A-Z]{3}$/.test(field(row?.currency)) ? fmt.money(v, field(row.currency)) : reason("currency_missing");
      case "e": return fmt.money(v, "EUR");
      case "p": return fmt.num(v) + " %";
      case "d": return ui.timeEl(String(v).slice(0, 10), "date");
      case "dt": return ui.timeEl(v);
      case "month": {
        if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(v)) return reason("not_reported");
        return new Intl.DateTimeFormat(ctx.locale(), { year: "numeric", month: "long", timeZone: "UTC" }).format(new Date(v + "-01T00:00:00Z"));
      }
      case "b": return t(v ? "obchod.yes" : "obchod.no");
      case "u": return codeText(arg, v);
      case "g": {
        const lv = level(v);
        return lv ? h("span", {}, ui.glyph(lv), " ", codeText(arg, v)) : codeText(arg, v);
      }
      case "l": return Array.isArray(v) ? v.map((x) => (typeof x === "object" ? JSON.stringify(x) : String(x))).join(", ") : String(v);
      case "o": return typeof v === "object" && Number.isInteger(v.total) ? fmt.num(v.total) : reason("not_reported");
      case "r": return v && typeof v === "object" ? h("span", {},
        v.released_at ? ui.timeEl(v.released_at) : reason("not_reported"),
        v.result ? h("span", {}, " · ", codeText("rel", v.result)) : null) : reason("not_reported");
      default: return String(v);
    }
  };
  const numeric = (kind) => ["n", "$", "e", "p"].includes(kind.split(":")[0]);
  const table = (cols, rows, opts = {}) => {
    const heading = opts.caption || "obchod.title";
    const canOpen = opts.canOpen || ((row) => recordKey(field(row.key)));
    const head = h("tr", {}, ...cols.map((c) => h("th", { scope: "col", class: numeric(c[2]) ? "ob-num" : "", text: t("obchod.col." + c[1]) })),
      opts.related ? h("th", { scope: "col", text: t("obchod.col.related") }) : null);
    const body = rows.map((r) => h("tr", {}, ...cols.map((c) => {
      const render = (v) => cell(c[2].replace(/:open$/, ""), v, r);
      const v = field(r[c[0]]);
      const inner = opts.business ? measured(r[c[0]], opts.meta, render) : render(v);
      const td = h("td", { class: numeric(c[2]) ? "ob-num" : "" });
      if (c[2].endsWith(":open") && opts.open && v !== null && v !== undefined && (!opts.business || canOpen(r))) {
        td.append(h("button", { type: "button", class: opts.business ? "nx-btn" : "nx-linkbtn", onclick: (e) => opts.open(r, e.currentTarget) }, inner));
      } else td.append(inner);
      return td;
    }), opts.related ? h("td", {}, opts.related(r, opts.meta)) : null));
    return h("div", { class: "ob-wrap", role: "region", tabindex: "0", "aria-label": t(heading) },
      h("table", { class: "ob-table" }, h("caption", { text: t(heading) }), h("thead", {}, head), h("tbody", {}, ...body)));
  };
  const note = (key) => h("p", { class: "ob-note", text: t(key) });
  const sec = (key) => h("h3", { class: "ob-sec", text: t(key) });
  const facts = (rows) => ui.facts(rows.filter((r) => r[1] !== undefined));

  // a paged list: first page now, the next pages on request
  async function listPane(path, cols, opts = {}) {
    const first = await ctx.api(P + path);
    const out = h("div", {});
    const tbl = h("div", {});
    const more = h("div", {});
    let shown = 0;
    const detail = h("div", { "aria-live": "polite" });
    const src = h("div", {});
    let pick = 0;
    const oops = () => h("p", { class: "nx-error", role: "alert" }, ui.glyph("crit"), " ", t("error.generic"));
    const open = opts.open && !opts.business ? async (row) => {
      const mine = ++pick;
      detail.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
      try {
        const r = await ctx.api(P + opts.open(row));
        if (mine === pick) detail.replaceChildren(detailView(r.data), source(r.meta?.business));
      } catch {
        if (mine === pick) detail.replaceChildren(oops());
      }
    } : null;
    const draw = (res, append) => {
      const rows = Array.isArray(res.data) ? res.data : [];
      shown += rows.length;
      if (!append) tbl.replaceChildren();
      const meta = res.meta?.business;
      if (!rows.length && !append) {
        tbl.append(meta?.reason ? h("p", { class: "nx-muted" }, reason(meta.reason)) : ui.empty("obchod.empty"));
      } else if (rows.length) {
        tbl.append(table(cols, opts.mapRow ? rows.map(opts.mapRow) : rows, { ...opts, open: opts.business ? opts.open : open, meta }));
      }
      src.append(source(meta));
      more.replaceChildren();
      const cur = res.page?.next_cursor;
      if (!opts.business) more.append(h("p", { class: "ob-note", text: t("obchod.loaded", { n: String(shown) }) }));
      if (cur) {
        const btn = h("button", { type: "button", class: "nx-btn ob-more", text: t("obchod.more"), onclick: async () => {
          const restoreFocus = btn.matches(":focus");
          btn.disabled = true;
          const sep = path.includes("?") ? "&" : "?";
          try {
            const next = await ctx.api(P + path + sep + "cursor=" + encodeURIComponent(cur));
            draw(next, true);
            if (restoreFocus) (more.querySelector("button") || tbl.lastElementChild)?.focus();
          } catch {
            btn.disabled = false;
            if (restoreFocus) btn.focus();
            more.append(oops());
          }
        } });
        more.append(btn);
      }
    };
    draw(first, false);
    out.append(tbl, more, src, detail);
    return out;
  }

  function detailView(d) {
    const rows = [];
    for (const [k, v] of Object.entries(d || {})) {
      if (v === null || v === undefined || typeof v === "object") continue;
      const key = has("obchod.col." + k) ? "obchod.col." + k : has("obchod.fact." + k) ? "obchod.fact." + k : null;
      if (key) rows.push([key, String(v)]);
    }
    const nodes = [ui.facts(rows)];
    if (Array.isArray(d && d.events) && d.events.length) {
      nodes.push(sec("obchod.fact.related"), h("ul", { class: "ob-list" }, ...d.events.map((e) => h("li", {}, [e.event_at ? fmt.time(e.event_at) : null, e.event_type, e.actor, e.content].filter(Boolean).join(" · ")))));
    }
    return h("div", { class: "nx-row" }, ...nodes);
  }

  async function docPane(path, build) {
    const r = await ctx.api(P + path);
    return [...[].concat(build(r.data, r.meta)), source(r.meta?.business)].filter(Boolean);
  }

  const tabbed = (box, defs) => ui.tabs({ alive: () => box.isConnected, body: box }, defs);
  return { h, t, fmt, ui, cell, table, listPane, docPane, tabbed, facts, note, sec, codeText, source, measured, reason };
}

function recordView(box, ctx, x) {
  const { h, t, ui, measured, reason } = x;
  const detail = h("section", { hidden: true, "aria-label": t("obchod.detail.label") });
  let request = 0;
  let opener;
  const clear = () => {
    request += 1;
    detail.hidden = true;
    detail.replaceChildren();
    opener = null;
  };
  const related = (type, row, meta) => h("ul", { class: "ob-list" }, ...RELATIONS[type].map((target) => {
    const key = field(row[target + "_key"]);
    return h("li", {}, recordKey(key)
      ? measured(row[target + "_key"], meta, () => h("button", {
        type: "button", class: "nx-btn", text: t("obchod.detail.open." + target),
        onclick: (e) => openRecord(target, key, e.currentTarget),
      }))
      : measured(null, meta, undefined, "missing_" + target));
  }));
  const factRows = (row, cols, meta) => ui.facts(cols.map(([key, label, kind]) => [
    "obchod.col." + label, measured(row[key], meta, (v) => x.cell(kind.replace(/:open$/, ""), v, row)),
  ]));
  async function openRecord(type, key, button) {
    if (!(type === "matter" ? matterId(key) : recordKey(key))) return;
    const mine = ++request;
    if (button && !detail.contains(button)) opener = button;
    const head = h("h3", { tabindex: "-1", text: t("obchod.detail." + type) });
    const close = h("button", { type: "button", class: "nx-btn", text: t("obchod.detail.close"), onclick: () => {
      const previous = opener;
      clear();
      if (previous?.isConnected) previous.focus();
    } });
    const body = h("div", { "aria-live": "polite" }, h("p", { class: "nx-muted", text: t("value.loading") }));
    detail.replaceChildren(head, close, body);
    detail.hidden = false;
    head.focus();
    try {
      let nodes;
      if (type === "offer" || type === "order") {
        const sales = await import("../sales/sales.js");
        nodes = await sales.salesRecord(type, key, ctx);
      } else if (type === "matter") {
        const r = await ctx.api(P + "/accounting/matters/" + key);
        const data = r.data || {};
        const meta = r.meta?.business;
        nodes = [factRows(data, [...MATTER_COLS, ["summary", "summary", "t"],
          ["legal_basis", "legal_basis", "t"], ["due_basis", "due_basis", "t"]], meta)];
        const events = field(data.events);
        if (Array.isArray(events) && events.length) {
          nodes.push(x.table([["event_at", "at", "dt"], ["event_type", "action", "t"],
            ["actor", "actor", "t"], ["content", "note", "t"]], events, { business: true, caption: "obchod.fact.related", meta }));
        }
      } else {
        const path = type === "invoice" ? "/invoices/" : "/client-projects/";
        const r = await ctx.api(P + path + key);
        const data = r.data || {};
        const meta = r.meta?.business;
        const cols = type === "invoice" ? [...INVOICE_COLS.filter(([key]) => key !== "due_date" || Object.hasOwn(data, key)),
          ["net", "net", "$"], ["vat", "vat", "$"]] : PROJECT_COLS;
        nodes = [factRows(data, cols, meta), type === "invoice" ? related(type, data, meta) : null].filter(Boolean);
      }
      if (mine === request && box.isConnected) body.replaceChildren(...nodes);
    } catch (e) {
      if (mine === request) body.replaceChildren(h("p", { class: "nx-error", role: "alert" },
        reason(e?.status === 404 ? "record_not_found" : "source_unavailable")));
    }
  }
  return { detail, clear, openRecord, related };
}

function navigation(box, x, label, views, beforeSelect) {
  const { h, t, reason } = x;
  const buttons = [];
  const panel = h("div", {});
  const nav = h("nav", { "aria-label": t(label), class: "nx-views" });
  const add = (key, onSelect) => {
    const button = h("button", {
      type: "button", class: "nx-viewbtn", "aria-pressed": "false", onclick: onSelect, text: t(key),
    });
    buttons.push(button);
    nav.append(button);
  };
  async function select(i) {
    beforeSelect?.();
    buttons.forEach((button, n) => button.setAttribute("aria-pressed", String(n === i)));
    // Replace the previous panel before issuing a request so late results stay in their own panel.
    const page = h("section", {}, h("h3", { class: "ob-sec", text: t(views[i].key) }));
    const content = h("div", {}, h("p", { class: "nx-muted", role: "status", text: t("value.loading") }));
    page.append(content);
    panel.replaceChildren(page);
    try {
      const out = await views[i].render(content);
      if (out) content.replaceChildren(...[].concat(out));
    } catch {
      content.replaceChildren(h("p", { class: "nx-error", role: "alert" }, reason("source_unavailable")));
    }
  }
  views.forEach(({ key }, i) => add(key, () => select(i)));
  box.replaceChildren(nav, panel);
  return select(0);
}

function accountingSummary(x, response, compact = false) {
  const { turnover, deadlines, matters, parameters, last_check, bank } = response?.data || {};
  const meta = response?.meta?.business;
  const read = (value, kind) => x.measured(value, meta, (v) => x.cell(kind, v),
    response ? undefined : "source_unavailable");
  const rows = [
    ["obchod.col.ytd_upper", read(turnover?.ytd_upper, "e")],
    ["obchod.col.limit", read(turnover?.limit_year, "e")],
    ["obchod.col.pct", read(turnover?.pct_upper, "p")],
    ["obchod.fact.deadlines_14", read(deadlines?.due_14d, "n")],
    ["obchod.fact.deadlines_overdue", read(deadlines?.overdue, "n")],
    ["obchod.fact.matters_open", read(matters?.open, "n")],
  ];
  if (!compact) rows.push(
    ["obchod.col.year", read(turnover?.year, "t")],
    ["obchod.col.status", read(turnover?.state, "g:tstate")],
    ["obchod.col.complete", read(turnover?.complete, "b")],
    ["obchod.col.data_to", read(turnover?.data_to, "d")],
    ["obchod.fact.deadlines_open", read(deadlines?.open, "n")],
    ["obchod.fact.deadlines_unverified", read(deadlines?.unverified, "n")],
    ["obchod.fact.matters_ceo", read(matters?.waiting_ceo, "n")],
    ["obchod.fact.matters_advisor", read(matters?.waiting_advisor, "n")],
    ["obchod.fact.params_unverified", read(parameters?.unverified, "n")],
    ["obchod.fact.last_check", read(last_check, "dt")],
    ["obchod.fact.last_bank", read(bank, "d")],
  );
  return [x.facts(rows)];
}

function paymentSummary(x, response) {
  const data = response?.data;
  const meta = response?.meta?.business;
  return [
    x.facts([["obchod.col.needs_review", x.measured(data?.needs_review, meta, x.fmt.num, response ? undefined : "source_unavailable")]]),
    Array.isArray(data?.months) && data.months.length
      ? x.table(MONTH_COLS, data.months, { business: true, meta, caption: "obchod.tab.summary" })
      : null,
  ].filter(Boolean);
}

const tryRead = (ctx, path) => ctx.api(path).catch(() => null);

function salesAreaMeta(area, response) {
  const age = Date.parse(response?.meta?.generated_at || response?.meta?.business?.measured_at) - Date.parse(area?.measured_at);
  // The overview has a verification timestamp for each area rather than an area freshness field.
  const freshness = Number.isFinite(age) ? (age > 86400000 ? "unverified_24h" : age > 600000 ? "stale" : "fresh") : "unknown";
  return {
    source: area?.source, measured_at: area?.measured_at, freshness: area?.freshness || freshness,
    reason: area?.reason || ({ waiting: "waiting_for_source", unavailable: "source_unavailable",
      unconfigured: "unconfigured", unsupported: "unsupported" })[area?.state],
  };
}

async function readDashboard(ctx) {
  try {
    return await ctx.api(P + "/dashboard");
  } catch (error) {
    return { data: { status: [404, 501].includes(error?.status) ? "waiting" : "unavailable" } };
  }
}

function dashboardSummary(ctx, x, response) {
  const { h, t, fmt, ui, facts, measured, reason } = x;
  const section = h("section", { "aria-label": t("obchod.dashboard.title") }, x.sec("obchod.dashboard.title"));
  const { status, as_of, blocks, alerts } = response?.data || {};
  if (status === "waiting") {
    section.append(x.note("obchod.dashboard.status.waiting"));
    return section;
  }
  if (status !== "ok" && status !== "partial") {
    section.append(h("p", { class: "nx-muted" }, reason("source_unavailable")));
    return section;
  }

  const asOf = typeof as_of === "string" && fmt.time(as_of) ? as_of : null;
  const business = response.meta?.business;
  const meta = { ...business, measured_at: business?.measured_at ?? asOf };
  const read = (value, kind, proof = meta) => {
    const raw = field(value);
    const n = typeof raw === "number" || (typeof raw === "string" && raw.trim()) ? Number(raw) : NaN;
    const valid = kind === "n" ? Number.isSafeInteger(n) && n >= 0 : Number.isFinite(n);
    return measured(raw == null || valid ? value : null, proof, (v) => x.cell(kind, v));
  };
  const renderBlock = (key, value, kind, columns) => {
    const data = field(value);
    const fields = columns.filter(([name]) => data && Object.hasOwn(data, name));
    const proof = isState(value) ? { ...meta, ...value } : meta;
    return h("section", {}, h("h4", { class: "ob-sec", text: t(key) }), fields.length
      ? facts(fields.map(([name, label, format]) => [label, read(data[name], format || kind, proof)]))
      : h("p", {}, read(value, kind)));
  };
  section.append(
    h("p", {}, status === "ok" ? ui.glyph("ok", t("obchod.dashboard.status.ok")) : ui.glyph("warn", t("obchod.dashboard.status.partial")),
      asOf ? h("span", {}, " · ", t("obchod.dashboard.as_of"), " ", ui.timeEl(asOf, asOf.length === 10 ? "date" : "time")) : null),
    renderBlock("obchod.dashboard.turnover", blocks?.turnover, "e", [
      ["ytd_certain", "obchod.col.ytd_certain"], ["ytd_upper", "obchod.col.ytd_upper"], ["limit_year", "obchod.col.limit"],
      ["pct_upper", "obchod.col.pct", "p"],
    ]),
    renderBlock("obchod.dashboard.deadlines", blocks?.deadlines, "n", [
      ["open", "obchod.fact.deadlines_open"], ["due_14d", "obchod.fact.deadlines_14"],
      ["overdue", "obchod.fact.deadlines_overdue"], ["unverified", "obchod.fact.deadlines_unverified"],
    ]),
    renderBlock("obchod.dashboard.invoices_overdue", blocks?.invoices_overdue, "n", [["count", "obchod.col.count"]]),
  );

  const items = Array.isArray(alerts) ? alerts.filter((alert) => typeof alert?.code === "string") : [];
  if (items.length) {
    section.append(h("h4", { class: "ob-sec", text: t("obchod.dashboard.alerts") }),
      h("ul", { class: "ob-list" }, ...items.map(({ code, severity, count }) => {
        const key = "obchod.dashboard.alert." + code;
        const severityKey = DASHBOARD_SEVERITY.get(severity) || "unknown";
        const glyph = { critical: "crit", warning: "warn" }[severityKey] || "unknown";
        return h("li", {}, ui.glyph(glyph, t("obchod.dashboard.severity." + severityKey)), " ",
          t(ctx.has(key) ? key : "obchod.dashboard.alert.unknown"), " · ", read(count, "n"));
      })));
  }
  return section;
}

async function dashboard(ctx, x) {
  const [sales, accounting, summary, ...invoicePages] = await Promise.all([
    tryRead(ctx, "/sales/overview"),
    tryRead(ctx, P + "/accounting/summary"),
    readDashboard(ctx),
    ...INVOICE_SOURCES.map((source) => tryRead(ctx, P + "/invoices?source=" + source + "&limit=1")),
  ]);
  const { h, t, fmt, measured, facts } = x;
  const rows = ["offers", "orders"].map((name) => {
    const area = sales?.data?.areas?.find((a) => a.area === name);
    const meta = salesAreaMeta(area, sales);
    if (!area) meta.reason = sales ? "not_reported" : "source_unavailable";
    return ["obchod.view." + name, measured(area?.total, meta, fmt.num)];
  });
  const invoices = INVOICE_SOURCES.map((name, i) => {
    const r = invoicePages[i];
    const meta = r?.meta?.business;
    const invoice = Array.isArray(r?.data) ? r.data[0] : null;
    return h("li", {}, h("strong", { text: t("obchod.tab." + name) }), invoice ? [
      h("p", { class: "ob-note", text: t("obchod.invoice.latest") }), facts([
        ["obchod.col.number", measured(invoice.number, meta)],
        ["obchod.col.date", measured(invoice.issue_date, meta, (value) => x.cell("d", value, invoice))],
      ]),
    ] : h("span", {}, " ", measured(null, meta, undefined, r ? undefined : "source_unavailable")));
  });
  const archiveNotes = ctx.has("sales.title") && sales?.data?.areas
    ? (await import("../sales/sales.js")).salesArchiveNotes(ctx, sales.data.areas) : [];
  return [
    facts(rows), ...archiveNotes,
    x.sec("obchod.view.invoices"), h("ul", { class: "ob-list" }, ...invoices),
    h("h3", { class: "ob-sec", text: t("obchod.view.economy") }), ...accountingSummary(x, accounting, true),
    dashboardSummary(ctx, x, summary),
  ];
}

function pageView(title, render, subtitle) {
  return { async render(box, ctx) {
    const x = helpers(ctx);
    const { h, t, reason, note } = x;
    const page = h("section", {}, h("h2", { class: "ob-sec", text: t(title) }), subtitle ? note(subtitle) : null);
    const body = h("div", {}, h("p", { class: "nx-muted", role: "status", text: t("value.loading") }));
    const scoped = { ...ctx };
    const record = recordView(page, scoped, x);
    scoped.business = { measured: x.measured, source: x.source, reason, field, recordKey, related: record.related,
      openRecord: record.openRecord, clearRecord: record.clear };
    page.append(record.detail, body);
    box.replaceChildren(page);
    try {
      const out = await render(body, scoped, x);
      if (out) body.replaceChildren(...[].concat(out));
    } catch {
      body.replaceChildren(h("p", { class: "nx-error", role: "alert" }, reason("source_unavailable")));
    }
  } };
}

function salesView(view) {
  return async (box, ctx, x) => {
    if (!ctx.has("sales.title")) return x.h("p", { class: "nx-muted" }, x.reason("sales_view_unconfigured"));
    const sales = await import("../sales/sales.js");
    box.replaceChildren();
    await sales.salesViews[view](box, ctx);
  };
}

const views = {
  async payments(box, ctx, x) {
    const { listPane } = x;
    return navigation(box, x, "obchod.view.payments", [
      { key: "obchod.tab.documents", render: () => listPane("/service-payments", [["doc_date", "date", "d"], ["provider", "provider", "t"], ["plan", "plan", "t"], ["doc_class", "doc_class", "u:class"],
        ["doc_number", "number", "t"], ["amount", "amount", "$"], ["amount_eur", "amount_eur", "e"], ["settlement", "settlement", "u:settlement"], ["pay_status", "status", "g:pay"],
        ["review_status", "review", "g:review"], ["payer_entity", "payer", "t"], ["source", "source", "u:source"]], { business: true, caption: "obchod.tab.documents" }) },
      { key: "obchod.tab.services", render: () => listPane("/paid-services", [["provider", "provider", "t"], ["plan", "plan", "t"], ["billing_type", "billing", "u:billing"], ["status", "status", "g:svc"],
        ["last_paid_amount", "last_paid", "$"], ["last_paid_date", "date", "d"], ["next_expected", "next_expected", "d"], ["cadence", "cadence", "u:cadence"],
        ["evidence_level", "evidence", "u:evidence"], ["payer_entity", "payer", "t"]], { business: true, caption: "obchod.tab.services" }) },
      { key: "obchod.tab.summary", render: async () => paymentSummary(x, await ctx.api(P + "/service-payments/summary")) },
    ]);
  },

  async invoices(box, ctx, x) {
    return navigation(box, x, "obchod.view.invoices", INVOICE_SOURCES.map((name) => ({
      key: "obchod.tab." + name,
      render: () => x.listPane("/invoices?source=" + name, INVOICE_COLS, { business: true, caption: "obchod.tab." + name,
        open: (row, button) => ctx.business.openRecord("invoice", field(row.key), button),
        related: (row, meta) => ctx.business.related("invoice", row, meta) }),
    })), ctx.business.clearRecord);
  },

  async accounting(box, ctx, x) {
    const list = (tab, path, cols, opts = {}) => {
      const key = "obchod.tab." + tab;
      return { key, render: () => x.listPane("/accounting/" + path, cols, { business: true, caption: key, ...opts }) };
    };
    return navigation(box, x, "obchod.view.economy", [
      { key: "obchod.tab.summary", render: async () => accountingSummary(x, await ctx.api(P + "/accounting/summary")) },
      list("matters", "matters", MATTER_COLS, {
        canOpen: (row) => matterId(field(row.id)),
        open: (row, button) => ctx.business.openRecord("matter", field(row.id), button),
      }),
      list("deadlines", "deadlines", [["title", "title", "t"], ["obligation_key", "obligation", "t"],
        ["entity", "entity", "t"], ["period_label", "period", "t"], ["due_date", "due", "d"], ["days_left", "days_left", "n"],
        ["status", "status", "g:status"], ["owner", "owner", "t"], ["verify_status", "verify", "g:verify"]]),
      list("obligations", "obligations", [["title", "title", "t"], ["obligation_key", "key", "t"], ["entity", "entity", "t"],
        ["areas", "areas", "l"], ["provision", "provision", "t"], ["frequency", "frequency", "t"], ["due_rule", "rule", "t"],
        ["status", "status", "g:status"], ["owner", "owner", "t"], ["verify_status", "verify", "g:verify"]]),
      list("turnover", "turnover", [["period", "period", "month"], ["month_upper", "month_upper", "e"],
        ["ytd_certain", "ytd_certain", "e"], ["ytd_upper", "ytd_upper", "e"], ["limit_year", "limit", "e"],
        ["limit_immediate", "limit_immediate", "e"], ["pct_upper", "pct", "p"], ["data_to", "data_to", "d"],
        ["complete", "complete", "b"], ["state", "status", "g:tstate"]]),
      list("parameters", "parameters", [["title", "title", "t"], ["param_key", "key", "t"], ["value", "value", "t"],
        ["unit", "unit", "t"], ["valid_from", "valid_from", "d"], ["valid_to", "valid_to", "d"],
        ["scope", "scope", "t"], ["provision", "provision", "t"], ["verify_status", "verify", "g:verify"]], {
        mapRow: (row) => ({ ...row, value: field(row.value_num) == null ? row.value_text : row.value_num }),
      }),
      list("bank", "bank-entries", [["account_tail", "account", "t"], ["date", "date", "d"], ["amount", "amount", "$"],
        ["direction", "direction", "u:dir"], ["kind", "kind", "t"], ["category", "category", "t"], ["statement_id", "statement", "n"]]),
      list("statements", "bank-statements", [["id", "statement", "n"], ["account_tail", "account", "t"], ["from", "from", "d"],
        ["to", "to", "d"], ["processed_at", "processed", "dt"], ["entries", "entries", "n"]]),
    ], ctx.business.clearRecord);
  },

  async projects(_box, ctx, x) {
    return x.listPane("/client-projects", PROJECT_COLS, { business: true, caption: "obchod.view.projects",
      open: (row, button) => ctx.business.openRecord("project", field(row.key), button) });
  },

  async mail(box, ctx, x) {
    const { listPane, docPane, h, ui, cell, facts, table, sec } = x;
    const draftCols = [["id", "id", "t:open"], ["status", "status", "g:mail"], ["mailbox", "mailbox", "t"], ["author_agent", "author", "t"], ["client_facing", "client_facing", "b"], ["recipient_count", "recipients", "n"],
      ["external_recipient_count", "external", "n"], ["recipient_domains", "domains", "t"], ["approval_class", "class", "u:aclass"], ["psych_review_status", "psych", "g:psych"],
      ["created_at", "created", "dt"], ["expires_at", "expires", "dt"]];
    const openDraft = { open: (r) => "/mail/drafts/" + r.id };
    box.replaceChildren(x.note("obchod.readonly"), x.note("obchod.mail_approve"));
    x.tabbed(box, [
      { key: "obchod.tab.overview", render: async () => {
        const hl = await docPane("/mail/health", (d) => [facts([
          ["obchod.fact.ok", d.service.ok === null ? null : cell("b", d.service.ok)], ["obchod.fact.send_enabled", d.service.send_enabled === null || d.service.send_enabled === undefined ? null : cell("b", d.service.send_enabled)],
          ["obchod.fact.version", d.service.version === null || d.service.version === undefined ? null : String(d.service.version)],
          ["obchod.fact.pending", String(d.queue.pending_approval)], ["obchod.fact.approved", String(d.queue.approved)], ["obchod.fact.sending", String(d.queue.sending)],
          ["obchod.fact.oldest", d.queue.oldest_pending_at ? ui.timeEl(d.queue.oldest_pending_at) : null]])]);
        return [...hl, sec("obchod.sec.queue"), await listPane("/mail/queue", draftCols, openDraft)];
      } },
      { key: "obchod.tab.history", render: () => listPane("/mail/history", draftCols, openDraft) },
      { key: "obchod.tab.approvals", render: () => listPane("/mail/approvals", [["draft_id", "id", "n"], ["status", "status", "g:mail"], ["approved_by", "approved_by", "t"], ["approved_via", "via", "u:via"],
        ["approval_class", "class", "u:aclass"], ["psych_review_status", "psych", "g:psych"], ["psych_verdict", "verdict", "g:psych"], ["psych_rounds", "rounds", "n"], ["approved_at", "approved_at", "dt"],
        ["decided_by", "decided_by", "t"], ["decided_at", "decided_at", "dt"]]) },
      { key: "obchod.tab.senders", render: () => docPane("/mail/senders", (d) => [
        sec("obchod.sec.authors"), table([["agent", "agent", "t"], ["drafts_30d", "drafts_30d", "n"], ["last_draft_at", "last_draft", "dt"]], d.authors || []),
        sec("obchod.sec.own"), table([["address", "address", "t"], ["active", "active", "b"], ["note", "note", "t"]], d.own_accounts || []),
        sec("obchod.sec.approvers_cfg"), table([["who", "who", "t"], ["channel", "channel", "t"], ["scope", "scope", "t"]], (d.approvers && d.approvers.configured) || []),
        sec("obchod.sec.approvers_obs"), table([["by", "approved_by", "t"], ["via", "via", "u:via"], ["count", "count_obs", "n"], ["last_at", "last_at", "dt"]], (d.approvers && d.approvers.observed_30d) || []),
        sec("obchod.sec.services"), table([["id", "key", "t"], ["purpose", "note", "t"], ["approval", "approver", "t"]], d.system_services || []),
      ]) },
      { key: "obchod.tab.routes", render: () => docPane("/mail/routes", (d) => [table([["mailbox", "mailbox", "t"], ["transport", "transport", "u:transport"], ["can_compose", "can_compose", "b"], ["can_send", "can_send", "b"],
        ["scopes_count", "scopes", "n"], ["send_as", "send_as", "l"], ["refreshed_at", "refreshed", "dt"], ["paused", "paused", "b"], ["max_per_hour", "max_hour", "n"], ["last_error", "error", "t"]], d.mailboxes || [])]) },
      { key: "obchod.tab.policy", render: () => docPane("/mail/policy", (d) => [
        x.note("obchod.policy_note"), sec("obchod.sec.rules"),
        table([["id", "id", "t"], ["applies_to", "applies_to", "t"], ["approver", "approver", "t"], ["needs_code", "needs_code", "t"], ["review", "review", "t"]], d.rules || []),
        sec("obchod.sec.system_branch"), h("ul", { class: "ob-list" }, ...Object.entries(d.system_branch || {}).map(([k, v]) => h("li", {}, h("code", { text: k }), ": ", typeof v === "object" ? JSON.stringify(v) : String(v)))),
        sec("obchod.sec.limits"), h("ul", { class: "ob-list" }, ...Object.entries(d.limits || {}).map(([k, v]) => h("li", {}, h("code", { text: k }), ": ", String(v)))),
      ]) },
      { key: "obchod.tab.events", render: () => listPane("/mail/events", [["id", "id", "n"], ["at", "at", "dt"], ["actor", "actor", "t"], ["action", "action", "t"], ["result", "result", "t"], ["draft_id", "id", "n"]]) },
    ]);
  },
};

window.NexusConsole.register({ id: "obchod", views: {
  overview: pageView("obchod.view.overview", (_box, ctx, x) => dashboard(ctx, x)),
  offers: pageView("obchod.view.offers", salesView("offers")),
  orders: pageView("obchod.view.orders", salesView("orders")),
  invoices: pageView("obchod.view.invoices", views.invoices, "obchod.subtitle.invoices"),
  accounting: pageView("obchod.view.economy", views.accounting, "obchod.subtitle.economy"),
  payments: pageView("obchod.view.payments", views.payments),
  projects: pageView("obchod.view.projects", views.projects),
  mail: pageView("obchod.view.mail", views.mail),
} });
