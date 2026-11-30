// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

const RECORDS = "/znalosti/records";
const OVERVIEW = "/znalosti/overview";
const SOURCES = new Map([
  ["znalosti.records", "znalosti.source.records"],
  ["znalosti.synthetic", "znalosti.source.synthetic"],
]);

function stateDisplay(ctx) {
  const { h, t, has } = ctx;
  const clock = new Intl.DateTimeFormat(ctx.locale(), {
    timeZone: "Europe/Bratislava", dateStyle: "medium", timeStyle: "short",
  });

  function code(group, value) {
    const key = `znalosti.code.${group}.${value}`;
    const known = has(key);
    return h("span", { text: t(known ? key : "znalosti.code.other"), title: known ? null : value });
  }

  function sourceLine(state) {
    const date = new Date(state?.measured_at || NaN);
    let verified = t("value.never_measured");
    if (!Number.isNaN(date.getTime())) {
      const when = clock.format(date);
      const stale = state.freshness === "stale" || state.freshness === "unverified_24h";
      const text = stale ? t("fresh.unverified", { when }) : t("znalosti.source.verified_at", { when });
      verified = h("time", { datetime: state.measured_at, text });
    }
    const known = SOURCES.get(state?.source);
    const source = h("span", {
      title: known ? null : state?.source,
      text: t(known ?? "znalosti.code.other"),
    });
    return h("small", { class: "nx-source" }, verified, " · ", t("value.source"), " ", source);
  }

  function measured(state, render) {
    let value;
    if (state?.value === null || state?.value === undefined) {
      const reason = `znalosti.reason.${state?.reason ?? "not_available"}`;
      const known = has(reason);
      value = h("span", {
        class: "nx-muted",
        title: known ? null : state?.reason,
        text: t("value.not_found", { reason: t(known ? reason : "znalosti.code.other") }),
      });
    } else {
      value = render(state.value);
    }
    return h("span", { class: "nx-measured" }, value, " ", sourceLine(state));
  }

  return { code, measured, sourceLine };
}

function renderMemory(box, ctx) {
  const { h, t, ui, fmt } = ctx;
  const { code, measured, sourceLine } = stateDisplay(ctx);
  const panel = h("div", {});
  const feedback = h("div", {});
  const status = h("div", { class: "nx-muted", role: "status" });
  let mode;
  let activeTag;
  let request = 0;

  function action(label, name, onclick, attrs = {}) {
    return h("button", { type: "button", class: "nx-ctl", "data-znalosti": name, onclick, ...attrs }, label);
  }

  function input(label, name, type, attrs) {
    const field = h("input", { type, "data-znalosti": name, ...attrs });
    return [field, h("label", { class: "nx-search" }, h("span", { text: t(label) }), field)];
  }

  const [query, queryLabel] = input("znalosti.filter.query", "query", "search", { maxlength: 80, autocomplete: "off" });
  const dateRange = { min: "1000-01-01", max: "9999-12-31" };
  const [from, fromLabel] = input("znalosti.filter.from", "from", "date", dateRange);
  const [to, toLabel] = input("znalosti.filter.to", "to", "date", dateRange);
  const queryBox = h("div", {}, queryLabel);
  const tagBox = h("div", { class: "nx-filters" });
  const searchMode = action(t("znalosti.mode.search"), "search-view", () => filter("search"));
  const overviewMode = action(t("znalosti.mode.overview"), "overview-view", () => filter("overview"));
  const submit = action(t("znalosti.action.search"), "submit", null, { type: "submit", class: "nx-btn nx-btn--primary" });
  const form = h("form", {
    role: "search", "aria-label": t("znalosti.title"), "data-znalosti": "filters",
    onsubmit: (event) => { event.preventDefault(); return filter(mode, true); },
  }, queryBox, fromLabel, toLabel, tagBox, submit);
  const root = h("section", { class: "nx-section", "aria-labelledby": "znalosti-heading" },
    h("h3", { id: "znalosti-heading", text: t("znalosti.title") }),
    h("div", { class: "nx-filters", role: "group", "aria-label": t("views.label") }, searchMode, overviewMode),
    form, status, feedback, panel);

  async function load(path, draw) {
    const current = ++request;
    const alive = () => current === request && root.isConnected;
    feedback.replaceChildren();
    status.textContent = t("value.loading");
    panel.setAttribute("aria-busy", "true");
    try {
      const response = await ctx.api(path);
      if (alive()) draw(response);
    } catch (error) {
      if (alive()) {
        const key = error?.status === 404 ? "znalosti.error.not_found" : "error.generic";
        feedback.replaceChildren(h("p", { class: "nx-error", role: "alert", text: t(key) }));
      }
    } finally {
      if (alive()) {
        status.textContent = "";
        panel.setAttribute("aria-busy", "false");
      }
    }
  }

  function date(value) {
    return ui.timeEl(value, "date");
  }

  function tags(values) {
    if (!values.length) return t("znalosti.tags.empty");
    return h("span", {}, ...values.flatMap((value, i) => [i ? ", " : null, code("tag", value)]));
  }

  function recordFacts(record) {
    return [
      ["znalosti.field.tags", measured(record.tags, tags)],
      ["znalosti.field.date", measured(record.date, date)],
      ["znalosti.field.author", measured(record.author, (value) => code("author", value))],
    ];
  }

  function openRecord(id, origin, results) {
    const heading = h("h4", { tabindex: "-1", text: t("znalosti.heading.record") });
    const body = h("div", {});
    const back = action(t("znalosti.action.back"), "back", () => {
      request += 1;
      panel.setAttribute("aria-busy", "false");
      status.textContent = "";
      feedback.replaceChildren();
      panel.replaceChildren(results);
      origin.focus();
    });
    panel.replaceChildren(h("section", { "data-znalosti": "record" }, heading, back, body));
    heading.focus();
    return load(`${RECORDS}/${encodeURIComponent(id)}`, ({ data }) => {
      body.append(ui.facts([
        ["znalosti.field.title", measured(data.title, (value) => value)],
        ...recordFacts(data),
        ["znalosti.field.content", measured(data.content, (value) => {
          const text = h("span", {});
          for (const [index, line] of value.split(/\r?\n/).entries()) {
            if (index) text.append(h("br", {}));
            text.append(h("span", { text: line }));
          }
          return text;
        })],
      ]));
    });
  }

  function resultRow(record, results) {
    const id = record.id?.value;
    const open = () => openRecord(id, button, results);
    const title = record.title?.value;
    const button = id == null ? null : action(title ?? t("znalosti.action.detail"), "detail", open);
    const titleLine = title == null ? [measured(record.title, () => ""), button] : [measured(record.title, (value) => button || value)];
    return h("li", { class: "nx-row" }, h("div", { class: "nx-row__head" }, ...titleLine), ui.facts(recordFacts(record)));
  }

  function page(criteria, cursors, focus) {
    const params = new URLSearchParams(criteria);
    const cursor = cursors.at(-1);
    if (cursor) params.set("cursor", cursor);
    const path = params.size ? `${RECORDS}?${params}` : RECORDS;
    return load(path, ({ data, page: paging, meta }) => {
      const heading = h("h4", { tabindex: "-1", text: t("znalosti.heading.results") });
      const results = h("section", { "data-znalosti": "results" }, heading);
      const availability = meta?.znalosti?.records;
      if (availability?.value !== true) {
        results.append(h("p", {}, measured(availability, () => "")));
      } else {
        results.append(h("p", {}, sourceLine(availability)));
        results.append(data.length ? h("ul", { class: "nx-rows" }, ...data.map((record) => resultRow(record, results))) : ui.empty("znalosti.results.empty"));
      }
      const controls = h("div", { class: "nx-filters" });
      if (cursors.length > 1) controls.append(action(t("znalosti.action.previous"), "previous", () => page(criteria, cursors.slice(0, -1), true)));
      if (paging?.next_cursor) controls.append(action(t("znalosti.action.next"), "next", () => page(criteria, [...cursors, paging.next_cursor], true)));
      results.append(controls);
      panel.replaceChildren(results);
      if (focus) heading.focus();
    });
  }

  function overviewGroup(key, field, column, values, truncated, render, use) {
    const group = h("section", { class: "nx-section" }, h("h5", { text: t(key) }));
    if (!Array.isArray(values?.value)) {
      group.append(h("p", {}, measured(values, () => "")));
      return group;
    }
    group.append(h("p", {}, sourceLine(values)));
    if (values.value.length) {
      const head = h("tr", {}, h("th", { scope: "col", text: t(column) }),
        h("th", { scope: "col", text: t("znalosti.field.count") }));
      const rows = values.value.map((row) => h("tr", {},
        h("th", { scope: "row" }, measured(row[field], (value) => action(render(value), field, () => use(row[field])))),
        h("td", {}, measured(row.count, (value) => fmt.num(value)))));
      group.append(h("table", { class: "nx-table" }, h("caption", { class: "nx-sr", text: t(key) }), h("thead", {}, head), h("tbody", {}, ...rows)));
    } else {
      group.append(ui.empty("znalosti.overview.empty"));
    }
    if (truncated?.value === true) {
      group.append(h("p", { class: "nx-note" }, measured(truncated, () => t("znalosti.overview.truncated"))));
    }
    return group;
  }

  function overview(criteria, focus) {
    const path = criteria.size ? `${OVERVIEW}?${criteria}` : OVERVIEW;
    return load(path, ({ data }) => {
      const heading = h("h4", { tabindex: "-1", text: t("znalosti.mode.overview") });
      const switchToSearch = () => {
        query.value = "";
        return filter("search", true);
      };
      const byTag = overviewGroup("znalosti.heading.tags", "tag", "znalosti.field.tag", data.tags, data.tags_truncated,
        (value) => code("tag", value), (state) => { activeTag = state; return switchToSearch(); });
      const byDate = overviewGroup("znalosti.heading.dates", "date", "znalosti.field.date", data.dates, data.dates_truncated,
        date, (state) => { from.value = state.value; to.value = state.value; return switchToSearch(); });
      panel.replaceChildren(h("section", { "data-znalosti": "overview" }, heading, byTag, byDate));
      if (focus) heading.focus();
    });
  }

  function filter(nextMode, focus = false) {
    const invalid = Boolean(from.value && to.value && from.value > to.value);
    from.setAttribute("aria-invalid", String(invalid));
    to.setAttribute("aria-invalid", String(invalid));
    if (invalid) {
      feedback.replaceChildren(h("p", { class: "nx-error", role: "alert", text: t("znalosti.filter.invalid_dates") }));
      to.focus();
      return;
    }

    mode = nextMode;
    const searching = mode === "search";
    searchMode.setAttribute("aria-pressed", String(searching));
    overviewMode.setAttribute("aria-pressed", String(!searching));
    queryBox.hidden = !searching;
    submit.textContent = t(searching ? "znalosti.action.search" : "znalosti.action.filter");
    tagBox.replaceChildren();
    if (activeTag) {
      tagBox.append(measured(activeTag, (value) => code("tag", value)), action(t("znalosti.action.clear_tag"), "clear-tag", () => {
        activeTag = null;
        return filter(mode, true);
      }));
    }

    const criteria = new URLSearchParams();
    if (searching && query.value.trim()) criteria.set("q", query.value.trim());
    if (activeTag) criteria.set("tag", activeTag.value);
    if (from.value) criteria.set("from", from.value);
    if (to.value) criteria.set("to", to.value);
    panel.replaceChildren();
    return searching ? page(criteria, [null], focus) : overview(criteria, focus);
  }

  box.replaceChildren(root);
  return filter("search");
}

window.NexusConsole.register({ id: "znalosti", views: { memory: { render: renderMemory } } });
