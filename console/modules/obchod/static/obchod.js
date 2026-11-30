// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
//
// Console module obchod (read only): economy, service payments, invoices, client projects, mail. Rules of the console modules:
// no HTML strings (DOM nodes only), every text from the catalogue, every value with its time and source, state never by colour alone, GET only.

const P = "/obchod";
const CRIT = new Set(["zmeskana", "failed", "payment_failed", "overdue", "prekrocene", "prekrocene_okamzite", "invalid", "rejected", "returned", "vysoke", "zastarane", "send_outcome_unknown", "chyba"]);
const WARN = new Set(["nova", "otvorena", "caka_ceo", "caka_danovy_poradca", "caka_uctovnik", "caka_advokat", "caka_tretia_strana", "v_rieseni", "neoverena", "neoverene", "na_prevereni",
  "upozornenie", "neuplne", "needs_review", "pending_scan", "pending_approval", "approved", "sending", "missing", "pending_verification", "stredne", "unverified", "paused", "expired", "not_renewing"]);
const OK = new Set(["splnena", "vyriesena", "aktivna", "overene", "ok", "paid", "sent", "active", "verified", "approved_final", "nizke"]);

function level(v) {
  const s = String(v);
  return CRIT.has(s) ? "crit" : WARN.has(s) ? "warn" : OK.has(s) ? "ok" : null;
}

function helpers(ctx) {
  const { h, t, has, fmt, ui } = ctx;
  const unknown = () => h("span", { class: "nx-muted", text: t("value.unknown") });
  const codeText = (group, v) => {
    const k = "obchod.code." + group + "." + String(v).replace("/", "").replace("internal", "inside");
    return has(k) ? t(k) : String(v);
  };
  const cell = (kind, v, row) => {
    if (v === null || v === undefined || v === "") return unknown();
    const [k, arg] = kind.split(":");
    switch (k) {
      case "n": return fmt.num(v) ?? String(v);
      case "$": return fmt.money(v, (row && row.currency) || "EUR") ?? String(v);
      case "e": return fmt.money(v, "EUR") ?? String(v);
      case "p": return fmt.pct(v) ?? String(v);
      case "d": return ui.timeEl(String(v).slice(0, 10), "date");
      case "dt": return ui.timeEl(v);
      case "b": return t(v ? "obchod.yes" : "obchod.no");
      case "u": return codeText(arg, v);
      case "g": {
        const lv = level(v);
        return lv ? ui.glyph(lv, codeText(arg, v)) : codeText(arg, v);
      }
      case "l": return Array.isArray(v) ? v.map((x) => (typeof x === "object" ? JSON.stringify(x) : String(x))).join(", ") : String(v);
      case "o": return typeof v === "object" ? Object.entries(v.by_status || v.by_state || {}).map(([a, b]) => a + " " + b).join(" · ") + (v.total !== undefined ? " (" + v.total + ")" : "") : String(v);
      case "r": return v && typeof v === "object" ? [v.system, v.version_ref, v.result, v.released_at ? fmt.date(String(v.released_at).slice(0, 10)) : null].filter(Boolean).join(" · ") : unknown();
      default: return String(v);
    }
  };
  const numeric = (kind) => ["n", "$", "e", "p"].includes(kind.split(":")[0]);
  const table = (cols, rows, onOpen) => {
    const head = h("tr", {}, ...cols.map((c) => h("th", { scope: "col", class: numeric(c[2]) ? "ob-num" : "", text: t("obchod.col." + c[1]) })));
    const body = rows.map((r) => h("tr", {}, ...cols.map((c) => {
      const inner = cell(c[2].replace(/:open$/, ""), r[c[0]], r);
      const td = h("td", { class: numeric(c[2]) ? "ob-num" : "" });
      if (c[2].endsWith(":open") && onOpen && r[c[0]] !== null && r[c[0]] !== undefined) td.append(h("button", { type: "button", class: "nx-linkbtn", onclick: () => onOpen(r) }, inner));
      else td.append(inner);
      return td;
    })));
    return h("div", { class: "ob-wrap", role: "region", tabindex: "0", "aria-label": t("obchod.title") }, h("table", { class: "ob-table" }, h("thead", {}, head), h("tbody", {}, ...body)));
  };
  const source = (meta) => (meta && meta.business ? ui.sourceLine(meta.business.measured_at, meta.business.source, meta.business.freshness) : null);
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
    const open = opts.open ? async (row) => {
      const mine = ++pick;
      detail.replaceChildren(h("p", { class: "nx-muted", text: t("value.loading") }));
      try {
        const r = await ctx.api(P + opts.open(row));
        if (mine === pick) detail.replaceChildren(...[detailView(r.data), source(r.meta)].filter(Boolean));
      } catch {
        if (mine === pick) detail.replaceChildren(oops());
      }
    } : null;
    const draw = (res, append) => {
      const rows = Array.isArray(res.data) ? res.data : [];
      shown += rows.length;
      if (!append) tbl.replaceChildren();
      if (!rows.length && !append) { tbl.append(ui.empty("obchod.empty")); }
      else if (rows.length) tbl.append(table(cols, rows, open));
      more.replaceChildren();
      const cur = res.page && res.page.next_cursor;
      more.append(h("p", { class: "ob-note", text: t("obchod.loaded", { n: String(shown) }) }));
      if (cur) {
        const btn = h("button", { type: "button", class: "ob-more", text: t("obchod.more"), onclick: async () => {
          btn.disabled = true;
          const sep = path.includes("?") ? "&" : "?";
          try {
            const next = await ctx.api(P + path + sep + "cursor=" + encodeURIComponent(cur));
            draw(next, true);
            src.replaceChildren(...[source(next.meta)].filter(Boolean));
          } catch {
            btn.disabled = false;
            more.append(oops());
          }
        } });
        more.append(btn);
      }
    };
    draw(first, false);
    const waiting = first.meta && first.meta.business && first.meta.business.reason === "waiting_for_source" ? note("obchod.waiting_source") : null;
    src.replaceChildren(...[source(first.meta)].filter(Boolean));
    out.append(...[waiting, tbl, more, src, detail].filter(Boolean));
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
    return [...[].concat(build(r.data, r.meta)), source(r.meta)].filter(Boolean);
  }

  const tabbed = (box, defs) => ui.tabs({ alive: () => box.isConnected, body: box }, defs);
  return { h, t, fmt, ui, cell, table, listPane, docPane, tabbed, facts, note, sec, codeText, source };
}

const views = {
  async economy(box, ctx) {
    const x = helpers(ctx);
    const { listPane, docPane, h, ui, fmt, cell, facts } = x;
    box.replaceChildren(x.note("obchod.readonly"));
    x.tabbed(box, [
      { key: "obchod.tab.overview", render: () => docPane("/accounting/summary", (d) => {
        const tn = d.turnover;
        return [facts([
          ["obchod.fact.turnover", tn ? h("span", {}, cell("$", tn.ytd_upper), " / ", cell("$", tn.limit_year), " · ", cell("p", tn.pct_upper), " ", ui.glyph(level(tn.state) || "unknown", x.codeText("tstate", tn.state))) : null],
          ["obchod.fact.deadlines_open", String(d.deadlines.open)], ["obchod.fact.deadlines_overdue", String(d.deadlines.overdue)], ["obchod.fact.deadlines_14", String(d.deadlines.due_14d)],
          ["obchod.fact.deadlines_unverified", String(d.deadlines.unverified)], ["obchod.fact.matters_open", String(d.matters.open)], ["obchod.fact.matters_ceo", String(d.matters.waiting_ceo)],
          ["obchod.fact.matters_advisor", String(d.matters.waiting_advisor)], ["obchod.fact.params_unverified", String(d.parameters.unverified)],
          ["obchod.fact.last_check", ui.measured(d.last_check, (v) => ui.timeEl(v))], ["obchod.fact.last_bank", ui.measured(d.bank, (v) => ui.timeEl(v, "date"))],
        ])];
      }) },
      { key: "obchod.tab.matters", render: () => listPane("/accounting/matters", [["matter_key", "key", "t"], ["title", "title", "t:open"], ["status", "status", "g:status"], ["project", "project", "t"], ["owner", "owner", "t"],
        ["due_date", "due", "d"], ["priority", "priority", "n"], ["risk_level", "risk", "u:risk"], ["amount_eur", "amount", "$"], ["needs_tax_advisor", "advisor", "b"], ["needs_accountant", "accountant", "b"],
        ["updated_at", "updated", "dt"]], { open: (r) => "/accounting/matters/" + r.id }) },
      { key: "obchod.tab.deadlines", render: () => listPane("/accounting/deadlines", [["title", "title", "t"], ["entity", "entity", "t"], ["period_label", "period", "t"], ["due_date", "due", "d"], ["days_left", "days_left", "n"],
        ["status", "status", "g:status"], ["owner", "owner", "t"], ["verify_status", "verify", "g:verify"]]) },
      { key: "obchod.tab.obligations", render: () => listPane("/accounting/obligations", [["title", "title", "t"], ["entity", "entity", "t"], ["provision", "provision", "t"], ["frequency", "frequency", "t"],
        ["due_rule", "rule", "t"], ["status", "status", "g:status"], ["owner", "owner", "t"], ["verify_status", "verify", "g:verify"]]) },
      { key: "obchod.tab.turnover", render: () => listPane("/accounting/turnover", [["period", "period", "t"], ["month_upper", "month_upper", "$"], ["ytd_upper", "ytd_upper", "$"], ["ytd_certain", "ytd_certain", "$"],
        ["limit_year", "limit", "$"], ["pct_upper", "pct", "p"], ["data_to", "data_to", "d"], ["complete", "complete", "b"], ["state", "status", "g:tstate"]]) },
      { key: "obchod.tab.parameters", render: () => listPane("/accounting/parameters", [["title", "title", "t"], ["value_num", "value", "n"], ["value_text", "value", "t"], ["unit", "unit", "t"], ["valid_from", "valid_from", "d"],
        ["valid_to", "valid_to", "d"], ["provision", "provision", "t"], ["verify_status", "verify", "g:verify"], ["verified_at", "verified", "dt"]]) },
      { key: "obchod.tab.bank", render: () => listPane("/accounting/bank-entries", [["date", "date", "d"], ["account_tail", "account", "t"], ["direction", "direction", "u:dir"], ["amount", "amount", "$"],
        ["kind", "kind", "t"], ["category", "category", "t"], ["statement_id", "statement", "n"]]) },
      { key: "obchod.tab.statements", render: () => listPane("/accounting/bank-statements", [["id", "id", "n"], ["account_tail", "account", "t"], ["from", "from", "d"], ["to", "to", "d"], ["processed_at", "processed", "dt"],
        ["entries", "entries", "n"]]) },
    ]);
    box.append(x.note("obchod.masked"));
  },

  async payments(box, ctx) {
    const x = helpers(ctx);
    const { listPane, docPane } = x;
    box.replaceChildren(x.note("obchod.readonly"));
    x.tabbed(box, [
      { key: "obchod.tab.documents", render: () => listPane("/service-payments", [["doc_date", "date", "d"], ["provider", "provider", "t"], ["plan", "plan", "t"], ["doc_class", "doc_class", "u:class"],
        ["doc_number", "number", "t"], ["amount", "amount", "$"], ["amount_eur", "amount_eur", "e"], ["settlement", "settlement", "t"], ["pay_status", "status", "g:pay"], ["review_status", "review", "g:review"],
        ["payer_entity", "payer", "t"], ["source", "source", "t"]]) },
      { key: "obchod.tab.services", render: () => listPane("/paid-services", [["provider", "provider", "t"], ["plan", "plan", "t"], ["billing_type", "billing", "t"], ["status", "status", "g:svc"],
        ["last_paid_amount", "last_paid", "$"], ["last_paid_date", "date", "d"], ["next_expected", "next_expected", "d"], ["cadence", "cadence", "t"], ["evidence_level", "evidence", "t"], ["payer_entity", "payer", "t"]]) },
      { key: "obchod.tab.summary", render: async () => docPane("/service-payments/summary", (d) => [
        x.facts([["obchod.col.needs_review", x.cell("n", d.needs_review)]]),
        x.table([["month", "month", "t"], ["count", "count", "n"], ["total_eur", "total_eur", "$"], ["refunds_eur", "refunds_eur", "$"]], d.months || []),
      ]) },
    ]);
  },

  async invoices(box, ctx) {
    const x = helpers(ctx);
    const cols = [["issue_date", "date", "d"], ["number", "number", "t:open"], ["direction", "direction", "u:dir"], ["kind", "kind", "t"], ["counterparty", "counterparty", "t"], ["net", "net", "$"], ["vat", "vat", "$"],
      ["gross", "gross", "$"], ["due_date", "due", "d"], ["status", "status", "t"]];
    box.replaceChildren(x.note("obchod.readonly"));
    x.tabbed(box, [
      { key: "obchod.tab.peppol", render: () => x.listPane("/invoices?source=peppol", cols, { open: (r) => "/invoices/" + encodeURIComponent(r.key) }) },
      { key: "obchod.tab.portal", render: () => x.listPane("/invoices?source=portal", cols, { open: (r) => "/invoices/" + encodeURIComponent(r.key) }) },
    ]);
  },

  async projects(box, ctx) {
    const x = helpers(ctx);
    box.replaceChildren(x.note("obchod.readonly"), await x.listPane("/client-projects", [["label", "label", "t:open"], ["key", "key", "t"], ["checklists", "checklists", "o"], ["items", "items", "o"], ["hosts", "hosts", "n"],
      ["production_touching", "production", "b"], ["last_release", "last_release", "r"], ["linked", "linked", "b"]], { open: (r) => "/client-projects/" + encodeURIComponent(r.key) }));
  },

  async mail(box, ctx) {
    const x = helpers(ctx);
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

window.NexusConsole.register({ id: "obchod", views: Object.fromEntries(Object.entries(views).map(([id, fn]) => [id, { render: fn }])) });
