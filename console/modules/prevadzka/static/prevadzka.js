// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

const operations = [
  ["backups", "prevadzka.section.backups", "prevadzka.caption.backups", [
    ["device", "prevadzka.col.device"],
    ["compliance", "prevadzka.col.compliance", "code.compliance"],
    ["last_success_at", "prevadzka.col.last_success_at", "time"],
    ["age_seconds", "prevadzka.col.age_seconds", "duration"],
    ["target_status", "prevadzka.col.target_status", "code.target"],
    ["target_verified_at", "prevadzka.col.target_verified_at", "time"],
    ["restore_test_at", "prevadzka.col.restore_test_at", "time"],
    ["restore_status", "prevadzka.col.restore_status", "code.restore"],
  ]],
  ["probes", "prevadzka.section.probes", "prevadzka.caption.probes", [
    ["name", "prevadzka.col.probe"],
    ["status", "prevadzka.col.status", "code.monitor"],
  ]],
  ["services", "prevadzka.section.services", "prevadzka.caption.services", [
    ["name", "prevadzka.col.service"],
    ["status", "prevadzka.col.status", "code.monitor"],
  ]],
  ["maintenance", "prevadzka.section.maintenance", "prevadzka.caption.maintenance", [
    ["name", "prevadzka.col.window"],
    ["starts_at", "prevadzka.col.starts_at", "time"],
    ["ends_at", "prevadzka.col.ends_at", "time"],
    ["result", "prevadzka.col.result", "code.maintenance"],
  ]],
];

const security = [
  ["vault", "prevadzka.section.vault", "prevadzka.caption.vault", [
    ["name", "prevadzka.col.key_name"],
    ["status", "prevadzka.col.status", "code.vault"],
    ["owner", "prevadzka.col.owner", "code.owner"],
    ["rotated_at", "prevadzka.col.rotated_at", "date"],
  ]],
  ["gates", "prevadzka.section.gates", "prevadzka.caption.gates", [
    ["kind", "prevadzka.col.kind", "code.gate"],
    ["blocked_at", "prevadzka.col.blocked_at", "time"],
  ]],
  ["privacy", "prevadzka.section.privacy", "prevadzka.caption.privacy", [
    ["kind", "prevadzka.col.kind", "code.privacy"],
    ["count", "prevadzka.col.count", "number"],
    ["period_start", "prevadzka.col.period_start", "time"],
    ["period_end", "prevadzka.col.period_end", "time"],
  ]],
];

const levels = {
  "code.compliance": { met: "ok", unmet: "crit" },
  "code.monitor": { ok: "ok", degraded: "warn", down: "crit", unknown: "unknown" },
  "code.target": { verified: "ok", failed: "crit" },
  "code.restore": { verified: "ok", failed: "crit" },
  "code.maintenance": { planned: "sleep", in_progress: "warn", succeeded: "ok", failed: "crit", cancelled: "sleep" },
  "code.vault": { active: "ok", retired: "sleep" },
};

function renderers(ctx) {
  const { h, t, has, fmt, ui } = ctx;
  const locale = ctx.locale();
  const dateTime = new Intl.DateTimeFormat(locale, {
    timeZone: "Europe/Bratislava", dateStyle: "short", timeStyle: "medium",
  });
  const secondsFormat = new Intl.NumberFormat(locale, { maximumFractionDigits: 6 });
  const time = (value) => dateTime.format(new Date(value));

  function label(family, code, fallback) {
    const key = `prevadzka.${family}.${code}`;
    return has(key) ? t(key) : t(fallback);
  }

  function provenance(state) {
    const { measured_at: at, source, freshness } = state;
    const old = freshness === "stale" || freshness === "unverified_24h";
    let verification = t("value.never_measured");
    if (at && old) {
      verification = h("span", { class: "nx-muted", text: t("fresh.unverified", { when: time(at) }) });
    } else if (at) {
      verification = h("span", {}, t("value.measured_at"), " ", h("time", { datetime: at, text: time(at) }));
    }
    return h("small", { class: "nx-source" }, verification, " · ", t("value.source"), " ",
      h("span", { title: source, text: label("source", source?.replace(/^prevadzka\./, ""), "prevadzka.source.other") }));
  }

  function measured(state, render) {
    const evidence = state ?? {};
    const missing = evidence.value === null || evidence.value === undefined;
    let value;
    if (missing) {
      const reason = label("reason", evidence.reason, "prevadzka.reason.other");
      value = h("span", { class: "nx-muted", title: evidence.reason, text: t("value.not_found", { reason }) });
    } else {
      value = render(evidence.value);
    }
    return h("span", { class: "nx-measured" }, value, " ", provenance(evidence));
  }

  function field(format, value) {
    if (format === "date" || (format === "time" && value.length === 10)) return ui.timeEl(value, "date");
    if (format === "time") return h("time", { datetime: value, text: time(value) });
    if (format === "number") return fmt.num(value);
    if (format === "duration") {
      return t("prevadzka.backup_age", {
        hours: fmt.num(Math.floor(value / 3600)),
        minutes: fmt.num(Math.floor(value / 60) % 60),
        seconds: secondsFormat.format(value % 60),
      });
    }
    if (format?.startsWith("code.")) {
      const text = label(format, value, "prevadzka.code.other");
      const byCode = levels[format];
      const level = byCode && Object.hasOwn(byCode, value) ? byCode[value] : null;
      return h("span", { title: value }, level ? ui.glyph(level, text) : text);
    }
    return h("span", { class: "nx-ti__label", text: value });
  }

  function table(caption, cols, rows) {
    // Keep the first column and stack details with their labels in the narrow console pane.
    const [primary, ...details] = cols;
    const grouped = details.length > 1;
    const labels = [primary[1], grouped ? "prevadzka.col.details" : details[0][1]];
    const head = h("tr", { role: "row" }, ...labels.map((key) => h("th", {
      role: "columnheader", scope: "col", text: t(key),
    })));
    const body = rows.map((row) => {
      const cell = ([key, , format]) => measured(row[key], (datum) => field(format, datum));
      const detail = grouped ? h("dl", { class: "nx-plain" }, ...details.map((column) =>
        h("div", { class: "nx-fact" }, h("dt", { text: t(column[1]) }), h("dd", {}, cell(column))))) : cell(details[0]);
      return h("tr", { role: "row" }, h("th", { role: "rowheader", scope: "row" }, cell(primary)), h("td", { role: "cell" }, detail));
    });
    return h("table", { class: "nx-table", role: "table" }, h("caption", { text: t(caption) }),
      h("thead", { role: "rowgroup" }, head), h("tbody", { role: "rowgroup" }, ...body));
  }

  function section([feed, title, caption, cols], state) {
    const id = `nx-prevadzka-${feed}`;
    const heading = h("h3", { id, text: t(title) });
    const rows = state?.value;
    const body = Array.isArray(rows) && rows.length
      ? [table(caption, cols, rows), provenance(state)]
      : [h("p", {}, measured(state, () => t("prevadzka.no_entries")))];
    return h("section", { class: "nx-section", "aria-labelledby": id }, heading, ...body);
  }

  return { section };
}

async function renderView(box, ctx, path, title, definitions) {
  const { h, t } = ctx;
  const panel = h("div", { "aria-busy": "true" }, h("p", { class: "nx-muted", text: t("value.loading") }));
  box.replaceChildren(h("h2", { class: "nx-detail__title", text: t(title) }), panel);
  try {
    const { data } = await ctx.api(path);
    const { section } = renderers(ctx);
    panel.replaceChildren(...definitions.map((definition) => section(definition, data?.[definition[0]])));
  } catch {
    panel.replaceChildren(h("p", { class: "nx-error", role: "alert", text: t("error.generic") }));
  } finally {
    panel.setAttribute("aria-busy", "false");
  }
}

const moduleDefinition = {
  id: "prevadzka",
  views: {
    operations: {
      render: (box, ctx) => renderView(box, ctx, "/prevadzka/operations", "prevadzka.view.operations", operations),
    },
    security: {
      render: (box, ctx) => renderView(box, ctx, "/prevadzka/security", "prevadzka.view.security", security),
    },
  },
};

// The shared console accepts registrations after loading its configuration.
const body = window.document?.body;
const register = () => window.NexusConsole.register(moduleDefinition);
if (body?.dataset.nxState === "loading") {
  const observer = new MutationObserver(() => {
    if (body.dataset.nxState === "loading") return;
    observer.disconnect();
    if (body.dataset.nxState !== "error") register();
  });
  observer.observe(body, { attributeFilter: ["data-nx-state"] });
} else if (body?.dataset.nxState !== "error") {
  register();
}
