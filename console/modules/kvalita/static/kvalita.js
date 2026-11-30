// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

const API = "/kvalita/";
const QUALITY_AREAS = ["kpis", "nonconformities", "risks", "audits", "reviews"];
const LISTS = {
  kpis: { fields: ["title", "value", "target", "unit"] },
  nonconformities: { fields: ["title", "status", "owner", "due_date", "risk_key", "rule_key"], filters: ["status", "owner"] },
  risks: { fields: ["title", "level", "owner", "status"], filters: ["status", "owner"] },
  audits: { fields: ["title", "date", "owner", "status"], filters: ["status", "owner"] },
  reviews: { fields: ["title", "date", "owner", "status"], filters: ["status", "owner"] },
  rules: { fields: ["title", "effective_date", "status"], filters: ["status"] },
};
const DETAIL_FIELDS = { risks: LISTS.risks.fields, rules: [...LISTS.rules.fields, "content"] };
const RELATIONS = { risk_key: "risks", rule_key: "rules" };
const DATES = new Set(["due_date", "date", "effective_date"]);
const CODES = new Set(["status", "level", "unit"]);

function isRouteKey(key) {
  return typeof key === "string" && key.length > 0 && key.length <= 160
    && key !== "." && !key.includes("..") && !/[^A-Za-z0-9._:-]/.test(key);
}

function areaPane(area, ctx, headingLevel) {
  const { h, t, has, ui } = ctx;
  const codeKey = (group, code) => `kvalita.${group}.${code}`;
  const codeText = (group, code) => {
    const key = codeKey(group, code);
    return t(has(key) ? key : "kvalita.other");
  };
  const codeNode = (group, code) => h("span", { title: code, text: codeText(group, code) });
  const chapter = `kvalita.area.${area}`;
  const { fields, filters = [] } = LISTS[area];
  const locale = ctx.locale();
  const dateTime = new Intl.DateTimeFormat(locale, {
    timeZone: "Europe/Bratislava", dateStyle: "medium", timeStyle: "short",
  });
  const number = new Intl.NumberFormat(locale, { maximumSignificantDigits: 21 });
  const decimal = new Intl.NumberFormat(locale);
  const separator = decimal.formatToParts(1.1).find((part) => part.type === "decimal").value;
  const loading = () => h("p", { class: "nx-muted", role: "status", text: t("value.loading") });
  const error = (key = "error.generic") => h("p", { class: "nx-error", role: "alert", text: t(key) });
  const list = h("div", { "aria-live": "polite" });
  const detail = h("section", { class: "nx-section", hidden: true });
  let listRequest = 0;
  let detailRequest = 0;
  let tbody;

  function provenance(state) {
    const at = state.measured_at;
    const when = at ? dateTime.format(new Date(at)) : null;
    const old = state.freshness === "stale" || state.freshness === "unverified_24h";
    const verification = when ? h("time", {
      datetime: at,
      text: t(old ? "fresh.unverified" : "kvalita.verified_at", { when }),
    }) : t("kvalita.unknown_time");
    return h("small", { class: "nx-source" }, t("value.source"), " ",
      codeNode("source", state.source), " · ", verification);
  }

  function measured(state, render) {
    const value = state?.value;
    const content = value == null
      ? h("span", { class: "nx-muted", title: state?.reason,
        text: state?.reason ? codeText("reason", state.reason) : t("kvalita.reason.not_recorded") })
      : render(value);
    return h("span", { class: "nx-measured" }, content, state ? h("br") : null, state ? provenance(state) : null);
  }

  function display(field, value) {
    if (CODES.has(field)) return codeNode(`code.${field}`, value);
    if (DATES.has(field)) return ui.timeEl(value, "date");
    if (field === "owner") return h("span", { text: value.label });
    if (field === "content") return h("span", {}, value.split(/\r?\n/).flatMap((line, index) => [index ? h("br") : null, line]));
    if (field === "value" || field === "target") {
      if (typeof value === "number") return number.format(value);
      // SQL decimal strings retain their precision even above the JavaScript number range.
      const [whole, fraction] = value.split(".");
      const integral = decimal.format(whole === "-0" ? -0 : BigInt(whole));
      return fraction === undefined ? integral : integral + separator + fraction;
    }
    return h("span", { text: value });
  }

  function closeDetail() {
    detailRequest += 1;
    detail.hidden = true;
    detail.replaceChildren();
  }

  async function openDetail(entity, key, opener) {
    const request = ++detailRequest;
    const heading = h(headingLevel === "h2" ? "h3" : "h4", { tabindex: "-1", text: t(`kvalita.detail.${entity}`) });
    const close = h("button", { type: "button", class: "nx-btn", text: t("dialog.close"), onclick: () => {
      closeDetail();
      opener.focus();
    } });
    const content = h("div", { "aria-live": "polite" }, loading());
    detail.hidden = false;
    detail.replaceChildren(heading, close, content);
    heading.focus();
    try {
      // Route keys already use the proxy allowlist, where a colon is valid and percent escapes are rejected.
      const res = await ctx.api(`${API}${entity}/${key}`);
      if (request !== detailRequest) return;
      const record = res.data;
      content.replaceChildren(record ? ui.facts(DETAIL_FIELDS[entity].map((field) => [
        `kvalita.field.${field}`, measured(record[field], (value) => display(field, value)),
      ])) : measured(res.meta?.kvalita, () => t("kvalita.detail.unavailable")));
    } catch (e) {
      if (request === detailRequest) content.replaceChildren(error(e.status === 404 ? "kvalita.detail.unavailable" : undefined));
    }
  }

  function detailButton(entity, key, label) {
    const button = h("button", { type: "button", class: "nx-btn", text: label,
      onclick: () => openDetail(entity, key, button) });
    return button;
  }

  function tableCell(row, field) {
    return measured(row[field], (value) => {
      const linked = RELATIONS[field];
      if (linked) return isRouteKey(value) ? detailButton(linked, value, t(`kvalita.detail.${linked}`))
        : h("span", { class: "nx-muted", text: t("kvalita.detail.unavailable") });
      if (field === "title" && DETAIL_FIELDS[area] && isRouteKey(row.key?.value)) {
        return detailButton(area, row.key.value, value);
      }
      return display(field, value);
    });
  }

  function makeTable() {
    tbody = h("tbody", { role: "rowgroup" });
    return h("table", { class: "nx-table", role: "table" },
      h("caption", { class: "nx-sr", text: t(chapter) }),
      h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
        h("th", { scope: "col", role: "columnheader", text: t("kvalita.field.title") }),
        h("th", { scope: "col", role: "columnheader", text: t("kvalita.field.details") }))), tbody);
  }

  function makeFilter(name) {
    const evidence = h("div", { "aria-live": "polite" });
    let options = new Map();
    const all = () => h("option", { value: "", text: t(`kvalita.filter.all_${name}`) });
    const select = h("select", { class: "nx-ctl", disabled: true, onchange: () => {
      const state = options.get(select.value);
      evidence.replaceChildren(...(state ? [provenance(state)] : []));
      void load();
    } }, all());
    const element = h("div", {}, h("label", {}, t(`kvalita.field.${name}`), " ", select), evidence);
    const populate = (states) => {
      options = new Map(states.filter((s) => s.value != null).map((s) => [
        name === "owner" ? s.value.filter : s.value, s,
      ]));
      select.replaceChildren(all(), ...Array.from(options, ([value, state]) => h("option", {
        value,
        title: name === "status" ? state.value : null,
        text: name === "owner" ? state.value.label : codeText("code.status", state.value),
      })));
      select.disabled = !options.size;
    };
    return { name, select, element, populate };
  }

  const controls = filters.map(makeFilter);
  const filterBar = controls.length ? h("div", { class: "nx-filters", role: "group", "aria-label": t("kvalita.filter.label") },
    ...controls.map((f) => f.element)) : null;
  const more = h("div", {});

  function draw(res, query, request) {
    const rows = res.data || [];
    if (!tbody && rows.length) list.replaceChildren(makeTable());
    // Keep field labels visible in the sidebar and at the theme's mobile table breakpoint.
    for (const row of rows) tbody.append(h("tr", { role: "row" },
      h("th", { scope: "row", role: "rowheader" }, tableCell(row, "title")),
      h("td", { role: "cell" }, ui.facts(fields.slice(1).map((field) => [`kvalita.field.${field}`, tableCell(row, field)])))));
    if (!tbody) list.replaceChildren(h("p", { class: "nx-empty" }, measured(res.meta?.kvalita, () => t("kvalita.empty"))));
    more.replaceChildren();
    const cursor = res.page?.next_cursor;
    if (!cursor) return;
    const notice = h("div", { "aria-live": "polite" });
    const button = h("button", { type: "button", class: "nx-btn", text: t("kvalita.more"), onclick: async () => {
      if (button.getAttribute("aria-disabled") === "true") return;
      button.setAttribute("aria-disabled", "true");
      notice.replaceChildren();
      const params = new URLSearchParams(query);
      params.delete("filters");
      params.set("cursor", cursor);
      try {
        const next = await ctx.api(`${API}${area}?${params}`);
        if (request !== listRequest) return;
        if (next.meta?.kvalita?.value === null) {
          button.removeAttribute("aria-disabled");
          notice.replaceChildren(h("p", { class: "nx-muted" }, measured(next.meta.kvalita)));
          return;
        }
        const hadFocus = button === document.activeElement;
        draw(next, query, request);
        if (hadFocus) (more.querySelector("button") || list).focus();
      } catch {
        if (request === listRequest) notice.replaceChildren(error());
        button.removeAttribute("aria-disabled");
      }
    } });
    more.append(button, notice);
  }

  async function load(initial = false) {
    const request = ++listRequest;
    tbody = null;
    closeDetail();
    more.replaceChildren();
    list.replaceChildren(loading());
    const params = new URLSearchParams();
    if (initial && controls.length) params.set("filters", "1");
    for (const { name, select } of controls) {
      if (select.value) params.set(name, select.value);
    }
    try {
      const query = params.toString();
      const res = await ctx.api(`${API}${area}${query ? `?${query}` : ""}`);
      if (request !== listRequest) return;
      if (initial) {
        for (const control of controls) control.populate(res.meta?.kvalita_filters?.[control.name] || []);
      }
      draw(res, query, request);
    } catch {
      if (request === listRequest) list.replaceChildren(error());
    }
  }

  list.setAttribute("tabindex", "-1");
  void load(true);
  return h("section", { class: "nx-section" }, h(headingLevel, { text: t(chapter) }), filterBar, detail, list, more);
}

const moduleDefinition = {
  id: "kvalita",
  views: {
    quality: {
      render(box, ctx) {
        const { h, t } = ctx;
        const pane = h("div", {});
        const buttons = QUALITY_AREAS.map((area, index) => h("button", {
          type: "button", class: "nx-viewbtn", "aria-pressed": String(index === 0), text: t(`kvalita.area.${area}`),
          onclick: () => {
            for (const button of buttons) button.setAttribute("aria-pressed", String(button === buttons[index]));
            pane.replaceChildren(areaPane(area, ctx, "h3"));
          },
        }));
        box.replaceChildren(h("h2", { text: t("kvalita.view.quality") }),
          h("div", { class: "nx-views", role: "group", "aria-label": t("kvalita.view.quality") }, ...buttons), pane);
        pane.replaceChildren(areaPane(QUALITY_AREAS[0], ctx, "h3"));
      },
    },
    rules: {
      render(box, ctx) {
        box.replaceChildren(areaPane("rules", ctx, "h2"));
      },
    },
  },
};

// The console reads its configuration asynchronously before it can accept registrations.
const page = document.body;
if (page.dataset.nxState === "ready") {
  window.NexusConsole.register(moduleDefinition);
} else if (page.dataset.nxState === "loading") {
  const observer = new MutationObserver(() => {
    if (page.dataset.nxState === "loading") return;
    observer.disconnect();
    if (page.dataset.nxState === "ready") window.NexusConsole.register(moduleDefinition);
  });
  observer.observe(page, { attributes: true, attributeFilter: ["data-nx-state"] });
}
