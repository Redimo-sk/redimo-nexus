// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
// QA dependencies: playwright, Chrome and axe-core 4.14.1 (MPL-2.0), provided by the test environment.
// Run: node tools/test_delayed_chat_ui.cjs [project-root] [baseline]
// Exercise the shipped portal using synthetic chat data and a controllably delayed receipt.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright');
const axe = require('axe-core');

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

async function check(browser, root, width, timing) {
  const origin = 'https://owner.invalid';
  const first = 1, start = 2, next = 3;
  const capture = JSON.parse(await fs.readFile(path.join(root, 'tools/fixtures/adresat-closed-route.json'), 'utf8'));
  const chat = capture.cases.find(entry => entry.item).item;
  const items = [first, start, next].map(id => ({ ...chat, id, name: 'Chat ' + id, archived: false }));
  const db = { first, mode: 'owner-mariadb', onboarding: true, kind: [{ code: 'chat', label: 'Rozhovory' }],
    item: items, message: [{ id: 498, thread: start, body: 'earlier saved message', recipients: ['claude'], attachments: [],
      at: '2026-01-01 09:59:00' },{id:499,thread:next,body:'second history',at:'2026-01-01 09:59:30',recipients:['codex']}], link: [], subscription: [], l0_providers: [], ai_manager_messages: true };
  const page = await browser.newPage({ viewport: { width, height: 900 }, reducedMotion: 'reduce' });
  page.setDefaultTimeout(7500);
  const control = deferred(), arrived = deferred();
  let failRead = false;
  const posts = [], errors = [];
  const source = 'synthetic original message', draft = 'synthetic second chat draft';
  page.on('pageerror', err => errors.push(err.message));
  await page.addInitScript(() => sessionStorage.setItem('access', 'fixture'));
  const types = { html: 'text/html', js: 'application/javascript', css: 'text/css', json: 'application/json',
    svg: 'image/svg+xml', webp: 'image/webp', woff2: 'font/woff2' };
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/change') {
      const payload = req.postDataJSON();
      posts.push({ thread: payload.thread, body: payload.body,recipients:payload.recipients });
      arrived.resolve();
      await control.promise;
      db.message.push({ id: 501, thread: start, body: payload.body, at: '2026-01-01 10:00:00', recipients: payload.recipients, attachments: [] });
      return route.fulfill({ json: { id: start, message_id: 501, recipients: payload.recipients, delivery_state: 'local_receipt', agent_received: false } });
    }
    if (url.pathname === '/state') {
      if (failRead) { failRead = false; return route.fulfill({ status: 503, json: {} }); }
      return route.fulfill({ json: db });
    }
    const fixtures = { '/consent': { accepted: true, text: 'Fixture', version: 'a'.repeat(64), sequence: 1 },
      '/notifications': { notifications: [], unreadCount: 0, totalCount: 0, nextCursor: null },
      '/setup': { revision: 1, manager_providers: [], managers_target: 1, ready_providers: [] },
      '/handbook': { topics: [] }, '/terminal/status': { available: false }, '/vault/status': { state: 'ready' } };
    if (Object.hasOwn(fixtures, url.pathname)) return route.fulfill({ json: fixtures[url.pathname] });
    const name = url.pathname.slice(1) || 'index.html';
    if (req.method() === 'GET' && /^[a-z0-9._-]+$/i.test(name)) {
      try {
        return await route.fulfill({ contentType: types[name.split('.').at(-1)] || 'application/octet-stream',
          body: await fs.readFile(path.join(root, 'foundation', name)) });
      } catch {}
    }
    return route.fulfill({ status: 404, json: {} });
  });
  try {
    const address = id => origin + '/#/nexus/rozhovory/' + id;
    await page.goto(address(start));
    const pane = page.locator('#content');
    const editor = pane.locator('form.nx-composer textarea');
    const selection=()=>pane.locator('form.nx-composer input[type=checkbox]:checked').evaluateAll(nodes=>nodes.map(el=>el.value).sort());
    await pane.locator('input[value=claude]:checked').waitFor();
    assert.deepEqual(await selection(),['claude']);
    await pane.locator('input[value=codex]').check();
    const purposeKey = await page.evaluate(async () => {
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode('redimo-nexus/chat-choice/v1\0fixture'));
      const scope = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2,'0')).join('');
      return Object.keys(sessionStorage).filter(key => key.startsWith('nx-chat-choice:')).every(key => key.startsWith('nx-chat-choice:'+scope+':'))
        && sessionStorage.getItem('nx-chat-choice:'+scope+':2') !== null;
    });
    assert.ok(purposeKey,'tab preference uses its own purpose-specific session namespace');
    await page.reload();await pane.locator('input[value=codex]:checked').waitFor();
    assert.deepEqual(await selection(),['claude','codex']);
    await editor.fill(source);
    const outgoing = page.waitForRequest(req => new URL(req.url()).pathname === '/change');
    await pane.locator('form.nx-composer button[type=submit]').click();
    await outgoing;
    await arrived.promise;
    await page.goto(address(next));
    await page.locator('#content[data-item-id="3"] form.nx-composer textarea').waitFor();
    await pane.locator('input[value=codex]:checked').waitFor();
    assert.deepEqual(await selection(),['codex']);
    await editor.fill(draft);
    await editor.press('Home');
    await editor.press('ArrowRight');
    const unchanged = el => [el.value, el.selectionStart, el.selectionEnd, document.activeElement === el];
    assert.deepEqual(await editor.evaluate(unchanged), [draft, 1, 1, true]);
    if (timing !== 'return-after-ack') {
      await page.goto(address(start));
      await page.locator('#content[data-item-id="2"] form.nx-composer textarea').waitFor();
      await editor.fill('new draft in first chat');
      await editor.press('Home');
      await editor.press('ArrowRight');
      failRead = timing === 'retry-read';
    }
    const response = page.waitForResponse(r => new URL(r.url()).pathname === '/change');
    control.resolve();
    await (await response).finished();
    if (timing === 'return-after-ack') {
      assert.deepEqual(await editor.evaluate(unchanged), [draft, 1, 1, true]);
      assert.equal(await pane.getByText(source, { exact: false }).count(), 0);
      await page.goto(address(start));
      await page.locator('#content[data-item-id="2"] form.nx-composer textarea').waitFor();
    }
    if (timing === 'retry-read') {
      const retry = pane.getByRole('button', { name: 'Obnoviť stav', exact: true });
      await retry.waitFor();
      assert.ok(await pane.getByText('earlier saved message', { exact: false }).isVisible());
      assert.deepEqual(await editor.evaluate(unchanged), ['new draft in first chat', 1, 1, true]);
      await retry.focus();
      await retry.press('Enter');
    }
    let restored = false;
    try { await pane.getByText(source, { exact: false }).waitFor({ timeout: 3500 }); restored = true; }
    catch (e) { if (e.name !== 'TimeoutError') throw e; }
    const shown = await pane.getByText(source, { exact: false }).count();
    if (timing !== 'return-after-ack') {
      assert.deepEqual(await editor.evaluate(unchanged), ['new draft in first chat', 1, 1, true]);
    }
    assert.deepEqual(posts, [{ thread: start, body: source, recipients:['claude','codex'] }]);
    assert.deepEqual(await selection(),['claude','codex']);
    assert.deepEqual(errors, []);
    await page.addScriptTag({ content: axe.source });
    const accessibility = await page.evaluate(async () => {
      const rules = ['button-name', 'label', 'aria-valid-attr-value', 'aria-valid-attr', 'aria-allowed-attr'];
      const scan = await window.axe.run('form.nx-composer', { runOnly: { type: 'rule', values: rules } });
      return { applied: scan.passes.map(r => r.id), violations: scan.violations.map(r => ({ rule: r.id, count: r.nodes.length })) };
    });
    if (timing === 'return-after-ack') {
      db.message.push({id:777,thread:start,body:'Later addressed note',recipients:['grok'],attachments:[],at:'2026-01-01 11:00:00'});
      await page.reload();await pane.locator('input[value=grok]:checked').waitFor();
      assert.deepEqual(await selection(),['grok']);
      assert.equal(posts.length,1);
    }
    return { width, timing, draftAndFocusPreserved: true, accessibility, axeVersion: axe.version,
      savedInFirst: db.message.filter(m => m.thread === start && m.body === source).length,
      shownInFirst: shown, passed: restored && shown === 1 && !accessibility.violations.length };
  } finally { control.resolve(); await page.close(); }
}

(async () => {
  const root = path.resolve(process.argv[2] || path.join(__dirname, '..'));
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const rows = [];
    const cases = process.argv[3] === 'baseline' ? ['return-after-ack'] : ['return-after-ack', 'return-before-ack', 'retry-read'];
    for (const width of [1440, 390]) for (const timing of cases) rows.push(await check(browser, root, width, timing));
    console.log(JSON.stringify(rows));
    if (!rows.every(row => row.passed)) process.exitCode = 1;
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 2; });
