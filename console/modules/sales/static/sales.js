// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

const STATUS = {
  offer: ["draft", "in_review", "approved", "sent", "viewed", "accepted", "declined", "expired", "withdrawn"],
  order: ["pending", "confirmed", "paid", "fulfilled", "refunded", "expired", "cancelled", "superseded"],
};
const LEVEL = {
  approved: "ok", accepted: "ok", confirmed: "ok", paid: "ok", fulfilled: "ok",
  in_review: "warn", pending: "warn", expired: "warn", refunded: "warn", returned: "warn",
  declined: "crit", cancelled: "crit", withdrawn: "sleep", superseded: "sleep",
};

const OFFER_COLS = [
  ["title", "title"], ["branch", "branch", "branch"], ["status", "status", "code:offer"],
  ["version", "version", "number"], ["value", "value", "money"], ["valid_until", "valid_until", "date"],
  ["sent_at", "sent", "time"], ["review_state", "review", "code:review"], ["approval_state", "approval", "code:approval"],
];
const ORDER_COLS = [
  ["ordered_at", "ordered", "time"], ["status", "status", "code:order"], ["branch", "branch", "branch"],
  ["source", "source", "code:source"], ["product_key", "product", "code:product"], ["quantity", "quantity", "number"],
  ["amount", "amount", "money"], ["paid_at", "paid", "time"],
];
const VERSION_COLS = [
  ["version", "version", "number"], ["created_at", "created", "time"], ["status", "status", "code:offer"],
  ["review_state", "review", "code:review"], ["approval_state", "approval", "code:approval"],
];
const RECORDS = {
  offer: {
    path: "/sales/offers",
    title: "sales.view.offers",
    cols: OFFER_COLS,
    extra: [["channel", "channel", "code:chan"], ["viewed_at", "viewed", "time"], ["decided_at", "decided", "time"]],
  },
  order: {
    path: "/sales/orders",
    title: "sales.view.orders",
    cols: ORDER_COLS,
    extra: [["confirmation_sent_at", "confirmation", "time"], ["invoice_state", "invoice", "code:inv"]],
  },
};

const colKey = (name) => "sales.col." + name;

const codeKey = (group, value) => "sales.code." + group + "." + value;

function code(ctx, group, value) {
  const key = codeKey(group, value);
  if (!ctx.has(key)) return ctx.h("span", { title: String(value), text: ctx.t("sales.code.other") });
  const label = ctx.t(key);
  return Object.hasOwn(LEVEL, value) ? ctx.ui.glyph(LEVEL[value], label) : label;
}

export function salesArchiveNotes({ fmt, h, has, t }, areas) {
  if (!Array.isArray(areas)) return [];
  return areas.flatMap((area) => {
    if (area?.state !== "archive") return [];
    const key = "sales.area." + area.area;
    if (!has(key)) return [];
    const date = typeof area.stopped_at === "string" && /^\d{4}-\d{2}-\d{2}$/.test(area.stopped_at)
      ? fmt.date(area.stopped_at) : null;
    const ceo = area.stop_reason === "ceo_decision";
    const note = date
      ? t(ceo ? "sales.archive_note_ceo" : "sales.archive_note", { date })
      : t(ceo ? "sales.archive_note_ceo_undated" : "sales.archive_note_undated");
    return [h("p", { class: "sa-note" }, h("strong", { text: t(key) }), " · ", note)];
  });
}

async function branches(ctx) {
  try {
    const res = await ctx.api("/sales/branches");
    const rows = ctx.business.field(res.data?.branches);
    const labels = new Map();
    for (const row of Array.isArray(rows) ? rows : []) {
      const key = ctx.business.field(row.key);
      const label = ctx.business.field(row.label);
      if (typeof key === "string" && typeof label === "string" && label.trim() && label !== key) labels.set(key, label);
    }
    return { labels, meta: res.meta?.business };
  } catch {
    return { labels: new Map() };
  }
}

function formatColumn(ctx, row, column, meta, labels) {
  const { fmt, ui, h, t, business } = ctx;
  const [field, , style = "text"] = column;
  const [kind, group] = style.split(":");
  return business.measured(row[field], meta, (value) => {
    switch (kind) {
      case "code": return code(ctx, group, value);
      case "branch": return labels.get(value) || code(ctx, "branch", value);
      case "number": return fmt.num(value);
      case "money": {
        const currency = business.field(row.currency);
        if (typeof currency === "string" && /^[A-Z]{3}$/.test(currency)
            && new Intl.DisplayNames(ctx.locale(), { type: "currency", fallback: "none" }).of(currency)) return fmt.money(value, currency);
        return h("span", { title: typeof currency === "string" ? currency : null, text: t("sales.amount_currency_missing", { amount: fmt.num(value) }) });
      }
      case "date": return ui.timeEl(String(value).slice(0, 10), "date");
      case "time": return ui.timeEl(String(value));
      default: return String(value);
    }
  });
}

function detailButton(ctx, type, row) {
  const { business, fmt, h, t } = ctx;
  const key = business.field(row.key);
  if (!business.recordKey(key)) return business.reason("record_key_missing");
  const label = t("sales.action." + type);
  const title = type === "offer" ? business.field(row.title) : fmt.time(business.field(row.ordered_at));
  return h("button", {
    type: "button", class: "nx-btn", text: label,
    "aria-label": title ? t("sales.action.with_label", { action: label, label: title }) : null,
    onclick: (event) => business.openRecord(type, key, event.currentTarget),
  });
}

function salesList(ctx, { path, title, cols, labels, type }) {
  const { business, h, t, ui } = ctx;
  const columns = type ? [...cols, [null, "related"], [null, "detail"]] : cols;
  const heads = h("tr", {}, ...columns.map(([, name, kind]) =>
    h("th", { scope: "col", class: kind === "number" || kind === "money" ? "sa-num" : "", text: t(colKey(name)) })));
  const body = h("tbody", {});
  const table = h("div", { class: "sa-wrap", role: "region", tabindex: "0", "aria-label": t(title), hidden: true },
    h("table", { class: "sa-table" }, h("caption", { text: t(title) }), h("thead", {}, heads), body));
  const status = h("div", { role: "status" });
  const errors = h("div", {});
  let seq = 0;
  let loading = false;
  let nextPath = null;
  const more = h("button", {
    type: "button", class: "nx-btn sa-more", text: t("sales.more"),
    onclick: async () => {
      if (loading || !nextPath) return;
      await loadPage(nextPath, seq, false);
    },
  });
  const pagination = h("div", { hidden: true }, more);
  const node = h("div", {}, status, table, pagination, errors);

  function addRow(row, meta) {
    const cells = cols.map((column) => {
      const kind = column[2];
      return h("td", { class: kind === "number" || kind === "money" ? "sa-num" : "" }, formatColumn(ctx, row, column, meta, labels));
    });
    if (type) cells.push(h("td", {}, business.related(type, row, meta)), h("td", {}, detailButton(ctx, type, row)));
    const tr = h("tr", { tabindex: "-1" }, ...cells);
    body.append(tr);
    return tr;
  }

  async function loadPage(url, version, first) {
    errors.replaceChildren();
    loading = true;
    more.setAttribute("aria-disabled", "true");
    try {
      const res = await ctx.api(url);
      if (version !== seq) return;
      if (!Array.isArray(res.data)) throw new TypeError("List response must contain an array");
      const meta = res.meta?.business;
      const reason = meta?.reason;
      const entries = reason === "waiting_for_source" ? [] : res.data;
      const added = entries.map((row) => addRow(row, meta));
      if (added.length) table.hidden = false;
      status.replaceChildren();
      if (reason || (first && !entries.length)) {
        status.append(reason ? h("p", {}, business.reason(reason)) : ui.empty("sales.empty"), business.source(meta));
      }
      const cursor = reason === "waiting_for_source" ? null : res.page?.next_cursor;
      nextPath = cursor ? firstPath + (firstPath.includes("?") ? "&" : "?") + "cursor=" + encodeURIComponent(cursor) : null;
      if (nextPath === url) nextPath = null;
      if (!first && added.length && more.matches(":focus")) added[0].focus();
      pagination.hidden = nextPath === null;
    } catch {
      if (version !== seq) return;
      if (first) status.replaceChildren();
      errors.replaceChildren(h("p", { class: "nx-error", role: "alert" }, ui.glyph("crit"), " ", t("error.generic")));
    } finally {
      if (version === seq) {
        loading = false;
        more.setAttribute("aria-disabled", "false");
      }
    }
  }

  let firstPath;
  async function load(params = new URLSearchParams()) {
    const version = ++seq;
    const query = params.toString();
    firstPath = path + (query ? "?" + query : "");
    nextPath = null;
    body.replaceChildren();
    table.hidden = true;
    pagination.hidden = true;
    status.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
    await loadPage(firstPath, version, true);
  }

  return { node, load };
}

async function showRecords(box, ctx, type) {
  const { business, h, t } = ctx;
  box.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
  const { labels, meta } = await branches(ctx);
  const list = salesList(ctx, { ...RECORDS[type], labels, type });
  const select = (name, all, options) => {
    const ctrl = h("select", { class: "sa-select", name, onchange: () => {
      business.clearRecord();
      return refresh();
    } },
      h("option", { value: "", text: t(all) }), ...options.map(([value, text]) => h("option", { value, text })));
    return { ctrl, container: h("label", { class: "sa-filter" }, t("sales.filter." + name), ctrl) };
  };
  const branch = labels.size ? select("branch", "sales.filter.all_branches", [...labels]) : null;
  const status = select("status", "sales.filter.all_statuses", STATUS[type].map((value) => [value, t(codeKey(type, value))]));
  const filters = h("div", { class: "sa-filters", role: "group", "aria-label": t("sales.filter.label") },
    branch?.container, status.container);

  function refresh() {
    const params = new URLSearchParams();
    if (branch?.ctrl.value) params.set("branch", branch.ctrl.value);
    if (status.ctrl.value) params.set("status", status.ctrl.value);
    return list.load(params);
  }

  box.replaceChildren(filters, branch ? business.source(meta) : null, list.node);
  await refresh();
}

export const salesViews = {
  offers: (box, ctx) => showRecords(box, ctx, "offer"),
  orders: (box, ctx) => showRecords(box, ctx, "order"),
};

export async function salesRecord(type, key, ctx) {
  const { business, h, t, ui } = ctx;
  if (!Object.hasOwn(RECORDS, type) || !business.recordKey(key)) return [business.reason("record_key_missing")];
  const { path, cols, extra } = RECORDS[type];
  const url = path + "/" + key;
  const [res, { labels }] = await Promise.all([ctx.api(url), branches(ctx)]);
  const row = res.data;
  const meta = res.meta?.business;
  const facts = ui.facts([...cols, ...extra].map((column) => [colKey(column[1]), formatColumn(ctx, row, column, meta, labels)]));
  const nodes = [facts, business.related(type, row, meta)];
  if (type === "offer") {
    const title = "sales.sec.versions";
    const versions = salesList(ctx, { path: url + "/versions", title, cols: VERSION_COLS, labels });
    await versions.load();
    nodes.push(h("h4", { class: "sa-sec", text: t(title) }), versions.node);
  }
  return nodes;
}
