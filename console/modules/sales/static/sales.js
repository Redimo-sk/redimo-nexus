// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
//
// Console module sales (read only): the business agenda (clients, opportunities, offers, orders, contracts, price lists).
// Rules of the console modules: DOM nodes only (no HTML strings), every text from the catalogue, every page of a list with its own time and
// source, state never by colour alone, GET only, an answer of an older request never overwrites a newer one.

const P = "/sales";
const STALE_DAYS = 30;
const DAY_MS = 86400000;
const LEVELS = {
  ok: ["won", "accepted", "signed", "paid", "fulfilled", "active", "approved", "confirmed", "published", "live"],
  warn: ["new", "stale", "in_review", "expired", "pending", "paused", "unverified", "unknown", "refunded", "withdrawn", "returned", "waiting"],
  crit: ["declined", "terminated", "cancelled", "unavailable"],
  sleep: ["lost", "ended", "superseded", "unsupported", "unconfigured", "archive"],
};
// the states and kinds the filters offer (the routes accept exactly these; the smoke test asks the API for every one)
const STATUS = {
  client: ["active", "paused", "ended", "unverified"],
  opp: ["new", "qualified", "drafted", "pitched", "negotiation", "won", "lost", "stale"],
  offer: ["draft", "in_review", "approved", "sent", "viewed", "accepted", "declined", "expired", "withdrawn"],
  order: ["pending", "confirmed", "paid", "fulfilled", "refunded", "expired", "cancelled", "superseded"],
  contract: ["draft", "sent", "signed", "published", "expired", "terminated", "unknown"],
};
const KINDS = {
  kind: ["company", "person", "project"],
  ckind: ["contract", "dpa", "terms", "other"],
  tkind: ["offer", "cover_mail", "minutes", "contract", "handover", "terms", "other"],
};

// columns: [field of the row, catalogue name of the column, kind of the cell]; kinds: t text, n number, $ money (currency of the row), d date, dt time,
// b yes/no, u:<group> code text, g:<group> state glyph with code text, and the suffix :open makes the cell the button that opens the detail
const CLIENT_COLS = [["key", "key", "t:open"], ["name", "name", "t"], ["kind", "kind", "u:kind"], ["branch", "branch", "t"], ["status", "status", "g:client"], ["projects", "projects", "n"],
  ["last_activity_at", "last_activity", "dt"], ["source", "source", "t"]];
const CLIENT_FACTS = [["key", "key", "t"], ["name", "name", "t"], ["kind", "kind", "u:kind"], ["branch", "branch", "t"], ["status", "status", "g:client"], ["projects", "projects", "n"],
  ["last_activity_at", "last_activity", "dt"], ["source", "source", "t"], ["legal_basis", "legal_basis", "u:legal"], ["retention_until", "retention", "d"],
  ["contract_state", "contract_state", "u:cstate"]];
const OPP_COLS = [["title", "title", "t:open"], ["source", "source", "t"], ["skills", "skills", "t"], ["budget", "budget", "t"], ["location", "location", "t"], ["relevance", "relevance", "n"],
  ["status", "status", "g:opp"], ["discovered_at", "discovered", "d"], ["updated_at", "updated", "dt"]];
const OPP_FACTS = [["key", "key", "t"], ["title", "title", "t"], ["source", "source", "t"], ["skills", "skills", "t"], ["branch", "branch", "t"], ["status", "status", "g:opp"],
  ["relevance", "relevance", "n"], ["budget", "budget", "t"], ["location", "location", "t"], ["discovered_at", "discovered", "d"], ["updated_at", "updated", "dt"], ["url_host", "url_host", "t"]];
const OFFER_COLS = [["key", "key", "t:open"], ["title", "title", "t"], ["client_key", "client", "t"], ["branch", "branch", "t"], ["status", "status", "g:offer"], ["version", "version", "n"],
  ["valid_until", "valid_until", "d"], ["sent_at", "sent", "dt"], ["value", "value", "$"], ["review_state", "review", "g:review"], ["approval_state", "approval", "g:approval"]];
const OFFER_FACTS = [...OFFER_COLS.map((c) => [c[0], c[1], c[2].replace(":open", "")]), ["template_key", "template", "t"], ["channel", "channel", "u:chan"], ["viewed_at", "viewed", "dt"],
  ["decided_at", "decided", "dt"]];
const VERSION_COLS = [["version", "version", "n"], ["created_at", "created", "dt"], ["status", "status", "g:offer"], ["review_state", "review", "g:review"], ["approval_state", "approval", "g:approval"]];
const ORDER_COLS = [["key", "key", "t:open"], ["branch", "branch", "t"], ["source", "source", "t"], ["status", "status", "g:order"], ["product_key", "product", "t"], ["quantity", "quantity", "n"],
  ["amount", "amount", "$"], ["ordered_at", "ordered", "dt"], ["paid_at", "paid", "dt"]];
const ORDER_FACTS = [...ORDER_COLS.map((c) => [c[0], c[1], c[2].replace(":open", "")]), ["currency", "currency", "t"], ["confirmation_sent_at", "confirmation", "dt"], ["invoice_state", "invoice", "u:inv"]];
const CONTRACT_COLS = [["key", "key", "t:open"], ["title", "title", "t"], ["client_key", "client", "t"], ["branch", "branch", "t"], ["kind", "kind", "u:ckind"], ["status", "status", "g:contract"],
  ["signed_at", "signed", "dt"], ["valid_until", "valid_until", "d"], ["source", "source", "t"]];
const CONTRACT_FACTS = [...CONTRACT_COLS.map((c) => [c[0], c[1], c[2].replace(":open", "")]), ["milestones", "milestones", "n"], ["dpa", "dpa", "b"]];
const LIST_COLS = [["key", "key", "t:open"], ["title", "title", "t"], ["branch", "branch", "t"], ["version", "version", "t"], ["currency", "currency", "t"], ["valid_from", "valid_from", "d"],
  ["items", "items", "n"], ["source", "source", "t"]];
const ITEM_COLS = [["product_key", "product", "t"], ["label", "label", "t"], ["amount", "amount", "$"], ["currency", "currency", "t"], ["period_days", "period_days", "n"], ["quota", "quota", "n"],
  ["status", "status", "u:item"]];
const TEMPLATE_COLS = [["key", "key", "t"], ["title", "title", "t"], ["kind", "kind", "u:tkind"], ["branch", "branch", "t"], ["language", "language", "t"], ["version", "version", "t"], ["source", "source", "t"]];

function level(v) {
  const s = String(v);
  return Object.keys(LEVELS).find((k) => LEVELS[k].includes(s)) || null;
}

function helpers(ctx) {
  const { h, t, has, fmt, ui } = ctx;
  const enc = encodeURIComponent;
  let uid = 0;
  const unknown = () => h("span", { class: "nx-muted", text: t("value.unknown") });
  const codeText = (group, v) => {
    const k = "sales.code." + group + "." + String(v);
    return has(k) ? t(k) : String(v);
  };
  const cell = (kind, v, row) => {
    if (v === null || v === undefined || v === "") return unknown();
    const [k, arg] = kind.split(":");
    switch (k) {
      case "n": return fmt.num(v) ?? String(v);
      case "$": return fmt.money(v, (row && row.currency) || "EUR") ?? String(v);
      case "d": return ui.timeEl(String(v).slice(0, 10), "date");
      case "dt": return ui.timeEl(String(v));
      case "b": return t(v ? "sales.yes" : "sales.no");
      case "u": return codeText(arg, v);
      case "g": {
        const lv = level(v);
        return lv ? ui.glyph(lv, codeText(arg, v)) : codeText(arg, v);
      }
      default: return String(v);
    }
  };
  const numeric = (kind) => ["n", "$"].includes(kind.split(":")[0]);
  const note = (key) => h("p", { class: "sa-note", text: t(key) });
  const sec = (key) => h("h3", { class: "sa-sec", text: t(key) });
  const oops = () => h("p", { class: "nx-error", role: "alert" }, ui.glyph("crit"), " ", t("error.generic"));
  const source = (meta) => (meta && meta.business ? ui.sourceLine(meta.business.measured_at, meta.business.source, meta.business.freshness) : null);
  const tabbed = (box, defs) => ui.tabs({ alive: () => box.isConnected, body: box }, defs);

  // a table whose rows can be added page after page
  const makeTable = (cols, onOpen) => {
    const head = h("tr", {}, ...cols.map((c) => h("th", { scope: "col", class: numeric(c[2]) ? "sa-num" : "", text: t("sales.col." + c[1]) })));
    const tbody = h("tbody", {});
    const node = h("div", { class: "sa-wrap", role: "region", tabindex: "0", "aria-label": t("sales.title") }, h("table", { class: "sa-table" }, h("thead", {}, head), tbody));
    const add = (rows) => rows.forEach((r) => tbody.append(h("tr", {}, ...cols.map((c) => {
      const inner = cell(c[2].replace(/:open$/, ""), r[c[0]], r);
      const td = h("td", { class: numeric(c[2]) ? "sa-num" : "" });
      if (c[2].endsWith(":open") && onOpen && r[c[0]] !== null && r[c[0]] !== undefined) td.append(h("button", { type: "button", class: "nx-linkbtn", onclick: () => onOpen(r) }, inner));
      else td.append(inner);
      return td;
    }))));
    return { node, add };
  };

  // filters: selects with an "all" first; query() gives the query string of the chosen values
  const filterBar = (defs, onChange) => {
    const ctrls = defs.map((d) => {
      const id = "sa-f-" + (++uid);
      const sel = h("select", { id, class: "sa-select", onchange: () => onChange() },
        h("option", { value: "", text: t(d.all) }), ...d.options.map(([v, label]) => h("option", { value: v, text: label })));
      return { d, sel, node: h("div", { class: "sa-filter" }, h("label", { for: id, text: t(d.label) }), sel) };
    });
    const node = h("div", { class: "sa-filters", role: "group", "aria-label": t("sales.filter.label") }, ...ctrls.map((c) => c.node));
    const query = () => ctrls.filter((c) => c.sel.value).map((c) => c.d.param + "=" + enc(c.sel.value)).join("&");
    return { node, query };
  };
  const branchFilter = (branches) => ({ param: "branch", label: "sales.filter.branch", all: "sales.filter.all_branches", options: branches });
  const statusFilter = (g) => ({ param: "status", label: "sales.filter.status", all: "sales.filter.all_statuses", options: STATUS[g].map((v) => [v, codeText(g, v)]) });
  const kindFilter = (g) => ({ param: "kind", label: "sales.filter.kind", all: "sales.filter.all_kinds", options: KINDS[g].map((v) => [v, codeText(g, v)]) });
  const branchOptions = async () => {
    try {
      const r = await ctx.api(P + "/branches");
      return ((r.data && r.data.branches) || []).map((b) => [b.key, b.label || b.key]);
    } catch {
      return [];
    }
  };

  // an archive: the source no longer collects; the date comes from the answer (stopped_at), never from this script
  const archiveText = (a) => {
    const d = a && a.stopped_at ? fmt.date(String(a.stopped_at).slice(0, 10)) : null;
    const ceo = !!a && a.stop_reason === "ceo_decision"; // only an adapter that says so lets the note name the CEO
    if (d) return t(ceo ? "sales.archive_note_ceo" : "sales.archive_note", { date: d });
    return t(ceo ? "sales.archive_note_ceo_undated" : "sales.archive_note_undated");
  };
  const archiveNote = (a) => (a && a.state === "archive" ? h("p", { class: "sa-note" }, ui.glyph("sleep", codeText("state", "archive")), " ", archiveText(a)) : null);
  const areaState = async (area) => {
    try {
      const r = await ctx.api(P + "/overview");
      return ((r.data && r.data.areas) || []).find((a) => a.area === area) || null;
    } catch {
      return null;
    }
  };

  // the detail of one record: facts of the record, what the view adds, and the time and source of the answer
  const detailOf = (pathOf, facts, extra) => async (row) => {
    const r = await ctx.api(P + pathOf(row));
    const d = r.data || {};
    const more = extra ? await extra(row) : [];
    return [ui.facts(facts.map((f) => ["sales.col." + f[1], cell(f[2], d[f[0]], d)])), ...more, source(r.meta)].filter(Boolean);
  };
  // a table below a detail (versions of an offer, items of a price list): paged like every list, every page with its own time and source
  const subTable = (sectionKey, cols, pathOf) => async (row) => [sec(sectionKey), ...await listPane(pathOf(row), cols, {})];

  // a paged list with filters: the first page now, the next pages on request; every page has its own source line
  async function listPane(path, cols, opts = {}) {
    const bar = opts.filters && opts.filters.length ? filterBar(opts.filters, () => load()) : null;
    const waiting = h("div", {});
    const tbl = h("div", {});
    const more = h("div", {});
    const srcs = h("ul", { class: "sa-sources" });
    const detail = h("div", { "aria-live": "polite" });
    let seq = 0; // the list now shown; an answer that belongs to an older one is dropped
    let pick = 0; // the detail now shown; same rule
    let table = null;
    let shown = 0;
    let pages = 0;
    const open = opts.open ? async (row) => {
      const mine = ++pick;
      detail.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
      try {
        const nodes = await opts.open(row);
        if (mine === pick) detail.replaceChildren(...nodes);
      } catch {
        if (mine === pick) detail.replaceChildren(oops());
      }
    } : null;
    const url = (extra) => {
      const q = [bar && bar.query(), extra].filter(Boolean).join("&");
      return P + path + (q ? "?" + q : "");
    };
    const draw = (res, mine, first) => {
      const rows = Array.isArray(res.data) ? res.data : [];
      pages += 1;
      shown += rows.length;
      if (!table && rows.length) {
        table = makeTable(cols, open);
        tbl.replaceChildren(table.node);
      }
      if (table) table.add(rows);
      else tbl.replaceChildren(ui.empty("sales.empty"));
      srcs.append(h("li", {}, t("sales.page_n", { n: String(pages) }), " ", source(res.meta)));
      if (res.meta && res.meta.business && res.meta.business.reason === "waiting_for_source") waiting.replaceChildren(note("sales.waiting_source"));
      more.replaceChildren(h("p", { class: "sa-note", text: t("sales.loaded", { n: String(shown) }) }));
      const cur = res.page && res.page.next_cursor;
      if (cur) {
        const err = h("div", {});
        const btn = h("button", { type: "button", class: "sa-more", text: t("sales.more"), onclick: async () => {
          btn.disabled = true;
          err.replaceChildren();
          try {
            const next = await ctx.api(first + (first.includes("?") ? "&" : "?") + "cursor=" + enc(cur));
            if (mine === seq) draw(next, mine, first);
          } catch {
            if (mine === seq) {
              btn.disabled = false;
              err.replaceChildren(oops());
            }
          }
        } });
        more.append(btn, err);
      }
    };
    async function load() {
      const mine = ++seq;
      pick += 1;
      table = null;
      shown = 0;
      pages = 0;
      for (const n of [waiting, more, srcs, detail]) n.replaceChildren();
      tbl.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
      const first = url();
      let res;
      try {
        res = await ctx.api(first);
      } catch {
        if (mine === seq) tbl.replaceChildren(oops());
        return;
      }
      if (mine === seq) draw(res, mine, first);
    }
    await load();
    return [bar && bar.node, waiting, tbl, more, srcs, opts.open ? detail : null].filter(Boolean);
  }

  return { h, t, has, fmt, ui, cell, makeTable, listPane, tabbed, note, sec, oops, source, codeText, branchOptions, branchFilter, statusFilter, kindFilter, archiveNote, archiveText,
    areaState, detailOf, subTable, enc };
}

const views = {
  async overview(box, ctx) {
    const x = helpers(ctx);
    const { h, t, has, fmt, ui } = ctx;
    box.replaceChildren(x.note("sales.readonly"), h("p", { class: "nx-muted", text: t("value.loading") }));
    let r;
    try {
      r = await ctx.api(P + "/overview");
    } catch {
      box.replaceChildren(x.note("sales.readonly"), x.oops());
      return;
    }
    const d = r.data || {};
    const areas = Array.isArray(d.areas) ? d.areas : [];
    const branches = Array.isArray(d.branches) ? d.branches : [];
    const now = Date.now();
    const days = (a) => {
      const ts = Date.parse(a.activity_at || "");
      return Number.isNaN(ts) ? null : Math.floor((now - ts) / DAY_MS);
    };
    const quiet = (a) => a.state === "live" && days(a) !== null && days(a) > STALE_DAYS; // an archive is quiet on purpose and never warned about
    const name = (a) => (has("sales.area." + a.area) ? t("sales.area." + a.area) : String(a.area));
    const heads = ["sales.col.area", "sales.col.state", "sales.col.total", "sales.col.last_activity", "sales.col.source"];
    const head = h("tr", {}, ...heads.map((k) => h("th", { scope: "col", class: k === "sales.col.total" ? "sa-num" : "", text: t(k) })),
      ...branches.map((b) => h("th", { scope: "col", class: "sa-num", text: b.label || b.key })));
    const rows = areas.map((a) => {
      const why = a.state === "archive" ? x.archiveText(a) : a.reason ? (has("sales.reason." + a.reason) ? t("sales.reason." + a.reason) : String(a.reason)) : null;
      return h("tr", {},
        h("th", { scope: "row", text: name(a) }),
        h("td", {}, ui.glyph(level(a.state) || "unknown", x.codeText("state", a.state)), why ? h("div", {}, h("small", { class: "nx-muted", text: why })) : null),
        h("td", { class: "sa-num" }, a.total === null || a.total === undefined ? h("span", { class: "nx-muted", text: t("value.unknown") }) : (fmt.num(a.total) ?? String(a.total))),
        h("td", {}, a.activity_at ? ui.timeEl(String(a.activity_at)) : h("span", { class: "nx-muted", text: t("value.unknown") }),
          quiet(a) ? h("div", {}, ui.glyph("warn", t("sales.stale_cell", { days: String(days(a)) }))) : null),
        h("td", {}, a.adapter ? h("code", { text: a.adapter }) : h("span", { class: "nx-muted", text: t("value.unknown") })),
        ...branches.map((b) => h("td", { class: "sa-num" }, a.state === "live" || a.state === "archive" ? (fmt.num((a.by_branch && a.by_branch[b.key]) || 0) ?? "0") : h("span", { class: "nx-muted", text: t("value.unknown") }))));
    });
    const stale = areas.filter(quiet);
    const warnings = stale.length
      ? h("ul", { class: "sa-list", role: "status" }, ...stale.map((a) => h("li", {}, ui.glyph("warn"), " ",
        t("sales.stale", { area: name(a), days: String(days(a)), date: fmt.date(String(a.activity_at).slice(0, 10)) || "" }))))
      : h("p", { class: "sa-note", role: "status", text: t("sales.no_warnings", { days: String(STALE_DAYS) }) });
    box.replaceChildren(x.note("sales.readonly"), x.note("sales.masked"), x.sec("sales.sec.warnings"), warnings,
      h("div", { class: "sa-wrap", role: "region", tabindex: "0", "aria-label": t("sales.view.overview") }, h("table", { class: "sa-table" }, h("thead", {}, head), h("tbody", {}, ...rows))),
      x.source(r.meta));
  },

  async clients(box, ctx) {
    const x = helpers(ctx);
    box.replaceChildren(x.note("sales.readonly"), x.note("sales.masked"));
    const br = await x.branchOptions();
    box.append(...await x.listPane("/clients", CLIENT_COLS, { filters: [x.branchFilter(br), x.statusFilter("client"), x.kindFilter("kind")],
      open: x.detailOf((r) => "/clients/" + x.enc(r.key), CLIENT_FACTS) }));
  },

  async opportunities(box, ctx) {
    const x = helpers(ctx);
    box.replaceChildren(x.note("sales.readonly"), x.note("sales.masked"));
    const [br, state] = await Promise.all([x.branchOptions(), x.areaState("opportunities")]);
    const arch = x.archiveNote(state);
    if (arch) box.append(arch);
    box.append(...await x.listPane("/opportunities", OPP_COLS, { filters: [x.branchFilter(br), x.statusFilter("opp")],
      open: x.detailOf((r) => "/opportunities/" + x.enc(r.key), OPP_FACTS) }));
  },

  async offers(box, ctx) {
    const x = helpers(ctx);
    box.replaceChildren(x.note("sales.readonly"), x.note("sales.offers_note"));
    const br = await x.branchOptions();
    box.append(...await x.listPane("/offers", OFFER_COLS, { filters: [x.branchFilter(br), x.statusFilter("offer")],
      open: x.detailOf((r) => "/offers/" + x.enc(r.key), OFFER_FACTS, x.subTable("sales.sec.versions", VERSION_COLS, (r) => "/offers/" + x.enc(r.key) + "/versions")) }));
  },

  async orders(box, ctx) {
    const x = helpers(ctx);
    box.replaceChildren(x.note("sales.readonly"), x.note("sales.masked"));
    const br = await x.branchOptions();
    x.tabbed(box, [
      { key: "sales.tab.orders", render: () => x.listPane("/orders", ORDER_COLS, { filters: [x.branchFilter(br), x.statusFilter("order")],
        open: x.detailOf((r) => "/orders/" + x.enc(r.key), ORDER_FACTS) }) },
      { key: "sales.tab.contracts", render: () => x.listPane("/contracts", CONTRACT_COLS, { filters: [x.branchFilter(br), x.statusFilter("contract"), x.kindFilter("ckind")],
        open: x.detailOf((r) => "/contracts/" + x.enc(r.key), CONTRACT_FACTS) }) },
    ]);
  },

  async prices(box, ctx) {
    const x = helpers(ctx);
    box.replaceChildren(x.note("sales.readonly"));
    const br = await x.branchOptions();
    x.tabbed(box, [
      { key: "sales.tab.price_lists", render: () => x.listPane("/price-lists", LIST_COLS, { filters: [x.branchFilter(br)],
        open: x.subTable("sales.sec.items", ITEM_COLS, (r) => "/price-lists/" + x.enc(r.key) + "/items") }) },
      { key: "sales.tab.templates", render: () => x.listPane("/templates", TEMPLATE_COLS, { filters: [x.branchFilter(br), x.kindFilter("tkind")] }) },
    ]);
  },
};

window.NexusConsole.register({ id: "sales", views: Object.fromEntries(Object.entries(views).map(([id, fn]) => [id, { render: fn }])) });
