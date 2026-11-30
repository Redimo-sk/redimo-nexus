// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

const LISTS = [
  { id: "waiting", title: "prehlad.view.waiting" },
  { id: "deadlines", title: "prehlad.view.deadlines" },
  { id: "incidents", title: "prehlad.view.incidents" },
];
const TITLE = "prehlad.title";
const DASHBOARD = "prehlad.view.dashboard";
const TARGET = /^#\/[a-z][a-z0-9_]{1,31}\/[a-z][a-z0-9_]{1,31}\/(?:[1-9][0-9]{0,17}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/;

function codeLabel(ctx, group, code) {
  const { h, has, t } = ctx;
  const key = "prehlad." + group + "." + code;
  if (has(key)) return h("span", { text: t(key) });
  if (group === "source" && typeof code === "string" && /^[a-z][a-z0-9_]{1,31}$/.test(code) && has(code + ".title")) {
    return h("span", { text: t(code + ".title") });
  }
  return h("span", { title: code, text: t("prehlad.other") });
}

function sourceLine(ctx, state) {
  const { h, t, ui, fmt } = ctx;
  const at = state?.measured_at;
  const old = at && ["stale", "unverified_24h"].includes(state.freshness);
  let verification = t("prehlad.not_verified");
  if (old) {
    verification = h("time", { datetime: at },
      ui.glyph("warn", t("prehlad.unverified", { when: fmt.time(at) })));
  } else if (at) {
    verification = h("span", {}, t("prehlad.verified"), " ", ui.timeEl(at));
  }
  return h("small", { class: "nx-source" }, t("prehlad.source"), " ",
    codeLabel(ctx, "source", state?.source), " · ", verification);
}

function measured(ctx, state, render) {
  const { h, t } = ctx;
  const value = state?.value;
  const content = value === null || value === undefined
    ? h("span", { class: "nx-muted" }, t("prehlad.missing"), " ",
      codeLabel(ctx, "reason", state?.reason || "not_measured"))
    : render(value);
  return h("span", { class: "nx-measured" }, content, " ", sourceLine(ctx, state));
}

function count(ctx, state) {
  return measured(ctx, state, (value) => ctx.fmt.num(value));
}

function targetLink(ctx, target) {
  const { h, t } = ctx;
  if (typeof target !== "string" || TARGET.exec(target)?.[0] !== target) {
    return codeLabel(ctx, "reason", "invalid_source_data");
  }
  return h("a", { class: "nx-btn", href: target, text: t("prehlad.open_item") });
}

function tableRows(ctx, def, rows) {
  const { h, ui } = ctx;
  return rows.map((row) => h("tr", {},
    h("th", { scope: "row" }, measured(ctx, row.kind, (code) => codeLabel(ctx, "kind", code))),
    h("td", {}, measured(ctx, row.status, (code) => codeLabel(ctx, "status", code))),
    def.id === "deadlines" ? h("td", {}, measured(ctx, row.due_at, (at) => ui.timeEl(at))) : null,
    h("td", {}, measured(ctx, row.target, (target) => targetLink(ctx, target)))));
}

function rowsTable(ctx, def, rows, body) {
  const { h, t } = ctx;
  const withDue = def.id === "deadlines";
  const headers = [
    "prehlad.col.item", "prehlad.col.status",
    ...(withDue ? ["prehlad.col.due"] : []), "prehlad.col.link",
  ];
  const head = h("tr", {}, ...headers.map((key) => h("th", { scope: "col", text: t(key) })));
  body.append(...tableRows(ctx, def, rows));
  return h("table", { class: "nx-table" },
    h("caption", { class: "nx-sr", text: t(def.title) }),
    h("thead", {}, head), body);
}

function coverageSection(ctx, states) {
  const { h, t } = ctx;
  return h("section", { class: "nx-section" },
    h("h4", { text: t("prehlad.coverage.title") }),
    h("ul", { class: "nx-rows" }, ...states.map((state) => h("li", { class: "nx-row" },
      measured(ctx, state, () => t("prehlad.coverage.included"))))));
}

function loadMore(ctx, def, initialCursor, body) {
  const { h, t } = ctx;
  let cursor = initialCursor;
  let loading = false;
  const status = h("p", { class: "nx-muted", role: "status" });
  const button = h("button", { type: "button", class: "nx-btn", text: t("prehlad.more") });
  button.addEventListener("click", async () => {
    if (!cursor || loading) return;
    loading = true;
    button.setAttribute("aria-disabled", "true");
    status.textContent = t("prehlad.loading");
    try {
      const page = await ctx.api("/prehlad/" + def.id + "?cursor=" + encodeURIComponent(cursor));
      const items = page.data.items;
      if (!Array.isArray(items?.value)) {
        status.replaceChildren(measured(ctx, items, () => t("prehlad.other")));
        return;
      }
      body.append(...tableRows(ctx, def, items.value));
      cursor = page.page?.next_cursor;
      status.textContent = t(cursor ? "prehlad.more_loaded" : "prehlad.no_more");
    } catch {
      status.textContent = t("prehlad.more_error");
    } finally {
      loading = false;
      if (cursor) button.setAttribute("aria-disabled", "false");
    }
  });
  return h("div", {}, button, status);
}

function listView(ctx, def, { data, page }) {
  const { h, t, ui } = ctx;
  const rows = data.items?.value;
  const content = [ui.facts([["prehlad.count", count(ctx, data.count)]])];
  if (rows?.length || page?.next_cursor) {
    const body = h("tbody", {});
    content.push(rowsTable(ctx, def, rows || [], body));
    if (page?.next_cursor) content.push(loadMore(ctx, def, page.next_cursor, body));
  } else if (Array.isArray(rows)) {
    content.push(ui.empty("prehlad.empty"));
  } else if (data.items?.reason !== data.count?.reason) {
    content.push(h("p", {}, measured(ctx, data.items, () => t("prehlad.other"))));
  }
  if (data.coverage?.length) content.push(coverageSection(ctx, data.coverage));
  return content;
}

function dashboardView(ctx, { data }) {
  const { h, t, ui } = ctx;
  return [
    ui.facts(LISTS.map(({ id, title }) => [title, count(ctx, data[id])])),
    h("nav", { class: "nx-views", "aria-label": t("prehlad.dashboard_links") },
      ...LISTS.map(({ id, title }) => h("a", {
        class: "nx-btn", href: "#/prehlad/" + id, text: t(title),
      }))),
  ];
}

async function renderView(box, ctx, title, endpoint, build) {
  const { h, t } = ctx;
  const content = h("div", { "aria-busy": "true" },
    h("p", { class: "nx-muted", text: t("prehlad.loading") }));
  box.replaceChildren(h("section", { class: "nx-section" }, h("h3", { text: t(title) }), content));
  try {
    const response = await ctx.api("/prehlad/" + endpoint);
    content.replaceChildren(...build(ctx, response));
  } catch {
    content.replaceChildren(h("p", { class: "nx-error", role: "alert", text: t("prehlad.error") }));
  } finally {
    content.setAttribute("aria-busy", "false");
  }
}

const views = {
  dashboard: { render: (box, ctx) => renderView(box, ctx, DASHBOARD, "counts", dashboardView) },
};
for (const def of LISTS) {
  views[def.id] = {
    render: (box, ctx) => renderView(box, ctx, def.title, def.id, (c, response) => listView(c, def, response)),
  };
}

const registry = window.NexusConsole;
const ready = () => registry.context().has(TITLE);

function register() {
  if (!registry.register({ id: "prehlad", views }) || typeof registry.navigate === "function") return;
  // The original console exposes its module views as buttons. Route only Prehľad here
  // until the shared console can navigate module hashes on its own.
  const nav = document.querySelector("[data-nx-views]");
  if (!nav) return;
  const pane = document.querySelector("[data-nx-tree]");
  const viewButton = (id) => nav.querySelector(`button[data-view="prehlad:${id}"]`);
  const selectHash = (focus) => {
    if (pane && !pane.firstChild) return;
    const hash = window.location.hash;
    const view = hash === "" ? "dashboard" : /^#\/prehlad\/(dashboard|waiting|deadlines|incidents)$/.exec(hash)?.[1];
    if (!view) return;
    const button = viewButton(view);
    if (button && button.getAttribute("aria-pressed") !== "true") {
      button.click();
      if (focus) button.focus();
    }
  };
  window.addEventListener("hashchange", () => selectHash(true));
  // Keep a manually selected module view addressable and leave the shell's other views alone.
  nav.addEventListener("click", (event) => {
    const id = event.target.closest("button[data-view]")?.dataset.view;
    if (event.isTrusted && id?.startsWith("prehlad:")) {
      window.location.hash = "#/prehlad/" + id.slice("prehlad:".length);
    }
  });
  const selectInitial = () => {
    if (!viewButton("dashboard") || (pane && !pane.firstChild)) return false;
    if (window.location.hash || nav.querySelector('button[data-view="tree"][aria-pressed="true"]')) {
      selectHash(false);
    }
    return true;
  };
  if (!selectInitial()) {
    // Let the shell complete its first asynchronous tree render before replacing it.
    const signIn = new MutationObserver(() => { if (selectInitial()) signIn.disconnect(); });
    signIn.observe(nav, { childList: true });
    if (pane) signIn.observe(pane, { childList: true });
  }
}
if (ready()) {
  register();
} else {
  // The console loads its catalogue asynchronously, then sets the document language.
  const startup = new MutationObserver(() => {
    if (!ready()) return;
    startup.disconnect();
    register();
  });
  startup.observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
}
