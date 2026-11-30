// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

function label(ctx, group, code, title = code) {
  const key = group + code;
  return ctx.h("span", { title, text: ctx.t(ctx.has(key) ? key : "email.other_data") });
}

function displayTime(ctx, value, key = null) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return ctx.h("span", { text: ctx.t("email.other_data") });
  const when = new Intl.DateTimeFormat(ctx.locale(), {
    timeZone: "Europe/Bratislava", dateStyle: "medium", timeStyle: "short",
  }).format(date);
  return ctx.h("time", { datetime: value, text: key ? ctx.t(key, { when }) : when });
}

function sourceLine(ctx, state) {
  const old = state?.freshness === "stale" || state?.freshness === "unverified_24h";
  const at = state?.measured_at;
  const checked = at ? displayTime(ctx, at, old ? "email.unverified" : "email.verified_at") : ctx.t("email.never_verified");
  const source = state?.source;
  return ctx.h("small", { class: "nx-source" }, checked, " · ", ctx.t("email.source_label"), " ",
    label(ctx, "email.source.", source?.replace(/^email\./, ""), source));
}

function reason(ctx, state) {
  return label(ctx, "email.reason.", state?.reason || "email_value_missing");
}

function measured(ctx, state, render = (value) => String(value)) {
  const value = state?.value;
  return ctx.h("span", { class: "nx-measured" },
    value == null ? ctx.h("span", { class: "nx-muted" }, reason(ctx, state)) : render(value), " ", sourceLine(ctx, state));
}

function facts(ctx, fields) {
  return ctx.ui.facts(fields.map(([key, state, render]) => [key, measured(ctx, state, render)]));
}

function action(ctx, key, onclick, name) {
  return ctx.h("button", { type: "button", class: "nx-btn", text: ctx.t(key), "aria-label": name, onclick });
}

function rowList(ctx, state, emptyKey, render) {
  let contents;
  const rows = state?.value;
  if (!Array.isArray(rows)) contents = ctx.h("p", { class: "nx-error", role: "alert" }, reason(ctx, state));
  else if (!rows.length) contents = ctx.ui.empty(emptyKey);
  else {
    contents = ctx.h("ul", { class: "nx-rows" });
    for (const row of rows) contents.append(ctx.h("li", { class: "nx-row" }, ...render(row)));
  }
  return ctx.h("div", {}, contents, sourceLine(ctx, state));
}

async function read(ctx, target, path) {
  target.replaceChildren(ctx.h("p", { class: "nx-muted", role: "status", text: ctx.t("email.loading") }));
  try {
    const result = await ctx.api("/email" + path);
    return target.isConnected ? result.data : null;
  } catch {
    if (target.isConnected) target.replaceChildren(ctx.h("p", { class: "nx-error", role: "alert", text: ctx.t("email.request_failed") }));
    return null;
  }
}

function section(ctx, target, headingTag, headingKey, { backKey, back, focus = Boolean(back) } = {}) {
  const heading = ctx.h(headingTag, { class: "nx-detail__title", tabindex: "-1", text: ctx.t(headingKey) });
  const content = ctx.h("div", {});
  const pane = ctx.h("section", { class: "nx-section" }, heading, content);
  if (back) {
    heading.before(action(ctx, backKey, () => {
      pane.remove();
      back();
    }));
  }
  target.replaceChildren(pane);
  if (focus) heading.focus();
  return content;
}

function selectRow() {
  const pending = new WeakSet();
  let selected = null;
  function reset(button) {
    button.setAttribute("aria-expanded", "false");
    button.removeAttribute("aria-disabled");
  }
  return async (button, open) => {
    if (button === selected || pending.has(button)) return;
    if (selected) reset(selected);
    selected = button;
    pending.add(button);
    button.setAttribute("aria-expanded", "true");
    button.setAttribute("aria-disabled", "true");
    try {
      await open(() => {
        selected = null;
        reset(button);
        button.focus();
      });
    } finally {
      pending.delete(button);
    }
  };
}

function mailboxQuery(mailbox, afterId) {
  const query = new URLSearchParams({ mailbox });
  if (afterId !== undefined) query.set("after_id", afterId);
  return "?" + query.toString();
}

function isArchiveId(value) {
  return typeof value === "string" && /^[1-9]\d*$/.test(value);
}

async function renderAttachments(ctx, target, path, trigger) {
  const content = section(ctx, target, "h5", "email.heading.attachments", { focus: true });
  trigger.remove();
  const data = await read(ctx, content, path);
  if (!data) return;
  const formatSize = (size) => ctx.t("email.bytes", { size: ctx.fmt.num(size) });
  content.replaceChildren(rowList(ctx, data.attachments, "email.empty.attachments", (row) => [facts(ctx, [
    ["email.field.attachment_name", row.name],
    ["email.field.attachment_size", row.size_bytes, formatSize],
  ])]));
}

async function renderMessage(ctx, target, mailbox, row, back) {
  const content = section(ctx, target, "h4", "email.heading.message", { backKey: "email.back.messages", back });
  const path = "/messages/" + encodeURIComponent(row.id);
  const query = mailboxQuery(mailbox);
  const data = await read(ctx, content, path + query);
  if (!data) return;
  const values = [];
  const subject = data.subject?.reason === "email_value_missing" ? row.subject : data.subject;
  const receivedAt = data.received_at?.reason === "email_value_missing" ? row.received_at : data.received_at;
  if (subject?.value != null || receivedAt?.value != null || typeof data.body?.value === "string") {
    values.push(facts(ctx, [
      ["email.field.subject", subject],
      ["email.field.received_at", receivedAt, (value) => displayTime(ctx, value)],
    ]));
  }
  const body = data.body;
  if (typeof body?.value !== "string") {
    content.replaceChildren(...values, ctx.h("p", { class: "nx-error", role: "alert" }, measured(ctx, body)));
    return;
  }
  // A read-only text area preserves line breaks and wraps long text with the browser's native controls.
  const text = ctx.h("textarea", { readonly: true, rows: "12", cols: "22", wrap: "soft",
    class: "nx-row", "aria-label": ctx.t("email.field.body"), text: body.value });
  const attachments = ctx.h("div", {});
  const showAttachments = action(ctx, "email.open.attachments", (event) => {
    const button = event.currentTarget;
    if (button.hasAttribute("aria-disabled")) return;
    button.setAttribute("aria-disabled", "true");
    void renderAttachments(ctx, attachments, path + "/attachments" + query, button);
  });
  content.replaceChildren(...values, ctx.h("h5", { text: ctx.t("email.field.body") }), ctx.h("div", {}, text), sourceLine(ctx, body),
    ctx.h("div", {}, showAttachments), attachments);
}

async function renderMessages(ctx, target, mailbox, back) {
  const content = section(ctx, target, "h3", "email.heading.messages", { backKey: "email.back.mailboxes", back });
  const results = ctx.h("div", {});
  const navigation = ctx.h("div", {});
  const detail = ctx.h("div", {});
  const select = selectRow();
  content.append(results, navigation, detail);
  async function appendPage(afterId, focus) {
    const data = await read(ctx, navigation, "/messages" + mailboxQuery(mailbox, afterId));
    if (!data) return;
    const page = rowList(ctx, data.messages, "email.empty.messages", (row) => {
      const info = facts(ctx, [
        ["email.field.subject", row.subject],
        ["email.field.received_at", row.received_at, (value) => displayTime(ctx, value)],
      ]);
      if (!isArchiveId(row.id)) return [info];
      const name = row.subject?.value;
      const open = action(ctx, "email.open.message", (event) => {
        void select(event.currentTarget, (close) => renderMessage(ctx, detail, mailbox, row, close));
      }, name ? ctx.t("email.open.named_message", { name }) : null);
      open.setAttribute("aria-expanded", "false");
      return [info, open];
    });
    const heading = focus ? ctx.h("h4", { tabindex: "-1", class: "nx-detail__title", text: ctx.t("email.heading.more_results") }) : null;
    if (heading) results.append(heading);
    results.append(page);
    const next = data.next_after_id?.value;
    navigation.replaceChildren();
    if (Array.isArray(data.messages?.value) && isArchiveId(next) && BigInt(next) > BigInt(afterId)) {
      navigation.append(action(ctx, "email.more_messages", (event) => {
        const button = event.currentTarget;
        if (button.disabled) return;
        button.disabled = true;
        void appendPage(next, true);
      }));
    }
    if (heading) heading.focus();
  }
  await appendPage("0", false);
}

async function renderMailboxes(box, ctx) {
  const content = section(ctx, box, "h2", "email.view.mailboxes");
  const results = ctx.h("div", {});
  const messages = ctx.h("div", {});
  const select = selectRow();
  content.append(results, messages);
  const data = await read(ctx, results, "/mailboxes");
  if (!data) return;
  results.replaceChildren(rowList(ctx, data.mailboxes, "email.empty.mailboxes", (row) => {
    const mailboxName = (number) => ctx.t("email.mailbox_number", { number: ctx.fmt.num(number) });
    const info = facts(ctx, [
      ["email.field.mailbox", row.label, mailboxName],
      ["email.field.last_success_at", row.last_success_at, (value) => displayTime(ctx, value)],
      ["email.field.consecutive_failures", row.consecutive_failures, ctx.fmt.num],
      ["email.field.last_skipped_count", row.last_skipped_count, ctx.fmt.num],
    ]);
    if (typeof row.key !== "string" || !row.key) return [info];
    const name = row.label?.value;
    const open = action(ctx, "email.open.mailbox", (event) => {
      void select(event.currentTarget, (close) => renderMessages(ctx, messages, row.key, close));
    }, name ? ctx.t("email.open.named_mailbox", { name: mailboxName(name) }) : null);
    open.setAttribute("aria-expanded", "false");
    return [info, open];
  }));
}

function approvalLink(ctx, state) {
  if (state?.value == null) return measured(ctx, state);
  try {
    const url = new URL(state.value);
    if (url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash) {
      return measured(ctx, state, () => ctx.h("a", { class: "nx-btn", href: url.href, rel: "noreferrer",
        text: ctx.t("email.open.approval") }));
    }
  } catch {
    // An invalid destination stays inert.
  }
  return measured(ctx, { ...state, value: null, reason: "email_invalid_response" });
}

async function renderDrafts(box, ctx) {
  const content = section(ctx, box, "h2", "email.view.drafts");
  const data = await read(ctx, content, "/drafts");
  if (!data) return;
  const rows = rowList(ctx, data.drafts, "email.empty.drafts", (row) => [facts(ctx, [
    ["email.field.status", row.status, (value) => label(ctx, "email.status.", value)],
    ["email.field.created_at", row.created_at, (value) => displayTime(ctx, value)],
  ])]);
  content.replaceChildren(ctx.h("p", {}, approvalLink(ctx, data.approval_url)), rows);
  if (Array.isArray(data.drafts?.value)) content.prepend(ctx.h("p", { class: "nx-muted", text: ctx.t("email.draft_limit") }));
}

function register() {
  if (document.body.dataset.nxState === "error") return;
  window.NexusConsole.register({
    id: "email",
    views: {
      mailboxes: { render: renderMailboxes },
      drafts: { render: renderDrafts },
    },
  });
}

// The console loads its configuration asynchronously before it accepts modules.
if (document.body.dataset.nxState === "loading") {
  const observer = new MutationObserver(() => {
    if (document.body.dataset.nxState === "loading") return;
    observer.disconnect();
    register();
  });
  observer.observe(document.body, { attributes: true, attributeFilter: ["data-nx-state"] });
} else {
  register();
}
