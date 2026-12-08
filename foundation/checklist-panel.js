// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
(() => {
  const label = 'Kontrolné zoznamy';
  // An agenda like the repository and the handbook (CEO 8. 12.): the same toggle in the same right column and the
  // same box; the button of the open box shows ❯ and folds it, there is no separate close button.
  const trigger = panelToggle(document.body, label, 'nx-checklist-box', toggle, NexusMenu.icon('clipcheck'));
  trigger.id = 'nx-checklist-trigger';
  trigger.classList.add('nx-repo-tab');
  trigger.hidden = true;

  const panel = add(document.body, 'div');
  panel.id = 'nx-checklist-box';
  panel.className = 'nx-terminal-panel nx-repo-panel';
  panel.hidden = true;
  panel.setAttribute('role', 'region');
  const heading = stripHeading(panel, 'h2', label);
  heading.id = 'nx-checklist-title';
  heading.tabIndex = -1;
  panel.setAttribute('aria-labelledby', heading.id);
  joinRailColumn({trigger, panel});
  const body = add(panel, 'div');
  body.className = 'nx-checklist-body';
  body.tabIndex = 0;
  const states = new Map([
    ['pending', 'Čaká'], ['in_progress', 'Prebieha'], ['done', 'Dokončené'],
    ['blocked', 'Zablokované'], ['skipped', 'Preskočené']
  ]);
  let thread = null, session = '', generation = 0, returnFocus = null;

  function currentThread() {
    if (!token || document.body.hasAttribute('data-risk-pending')) return null;
    const id = Number(pane.dataset.itemId);
    return db?.item.some(item => item.kind === 'chat' && item.id === id) ? id : null;
  }

  function dismiss(restore) {
    ++generation;
    panel.hidden = true;
    body.replaceChildren();
    trigger.setAttribute('aria-expanded', 'false');
    if (restore && !trigger.hidden) {
      const target = returnFocus?.isConnected && !returnFocus.closest('[inert],[hidden]') ? returnFocus : trigger;
      target.focus({preventScroll:true});
    }
    returnFocus = null;
  }

  function sync() {
    const next = currentThread();
    if (next === thread && token === session) return;
    const sameSession = token === session;
    thread = next;
    session = token;
    trigger.hidden = next === null;
    if (!sameSession || next === null) dismiss(false);
    else if (!panel.hidden) {
      returnFocus = trigger;
      load();
    }
  }

  function toggle() {
    if (!panel.hidden) { dismiss(true); return; }
    sync();
    if (trigger.hidden) return;
    announceRailPanel(panel.id);
    panel.hidden = false;
    trigger.setAttribute('aria-expanded', 'true');
    load();
    heading.focus({preventScroll:true});
  }

  trigger.addEventListener('pointerdown', () => {
    if (panel.hidden) returnFocus = pane.contains(document.activeElement) ? document.activeElement : trigger;
  });
  trigger.addEventListener('keydown', () => { if (panel.hidden) returnFocus = trigger; });

  function scopeBlock(parent, title) {
    const block = add(parent, 'section');
    const heading = add(block, 'h3', title);
    const status = add(block, 'p');
    status.setAttribute('role', 'status');
    status.textContent = 'Načítava sa…';
    return {block, heading, status};
  }

  function paint(view, result) {
    const {block, status} = view;
    if (result.source_state === 'unconfigured') {
      status.textContent = 'Zdroj kontrolného zoznamu ešte nie je nastavený.';
      return;
    }
    status.textContent = result.checklists.length ? '' : 'Zatiaľ bez položiek.';
    for (const list of result.checklists) {
      add(block, 'h4', list.title).dataset.userContent = '';
      if (!list.items.length) { add(block, 'p', 'Zatiaľ bez položiek.'); continue; }
      const rows = add(block, 'ul');
      for (const item of list.items) {
        const row = add(rows, 'li');
        add(row, 'span', item.title).dataset.userContent = '';
        const state = add(row, 'small', states.get(item.state));
        state.dataset.state = item.state;
      }
    }
  }

  function valid(result, id, scope, project) {
    if (result?.thread !== id || !(scope === 'thread' ? ['thread','system'].includes(result.scope) :
        result.scope === 'project' && result.project_key === project)) return false;
    if (result.project_key !== null && !(typeof result.project_key === 'string' && result.project_key.length)) return false;
    const identifier = value => typeof value === 'string' && /^[\x21-\x7e\x20]+$/.test(value) && value.trim().length > 0;
    return ['available','unconfigured'].includes(result.source_state) && Array.isArray(result.checklists) &&
      result.checklists.every(list => list && identifier(list.key) && typeof list.title === 'string' && Array.isArray(list.items) &&
        list.items.every(item => item && identifier(item.id) && typeof item.title === 'string' && states.has(item.state)));
  }

  async function load() {
    const serial = ++generation, id = thread, ownerSession = token;
    const fresh = () => serial === generation && !panel.hidden && token === ownerSession && currentThread() === id;
    if (body.contains(document.activeElement)) heading.focus({preventScroll:true});
    body.replaceChildren();
    const conversation = scopeBlock(body, 'Kontrolný zoznam vlákna');
    async function read(view, scope, project) {
      try {
        const result = await request('/checklists?thread=' + id + '&scope=' + scope);
        if (!fresh()) return;
        if (!valid(result, id, scope, project)) throw Error('Invalid checklist response');
        if (result.scope === 'system') view.heading.textContent = 'Systémový koordinačný zoznam';
        paint(view, result);
        return result;
      } catch (error) {
        if (!fresh()) return;
        view.status.textContent = [401,403,404].includes(error.status)
          ? 'Tento kontrolný zoznam nie je prístupný.' : 'Kontrolný zoznam sa nepodarilo načítať.';
        button(view.block, 'Skúsiť znova', load);
      }
    }
    const result = await read(conversation, 'thread');
    if (fresh() && result?.project_key) {
      await read(scopeBlock(body, 'Kontrolný zoznam projektu'), 'project', result.project_key);
    }
  }

  document.addEventListener('nexus:rail-opening', event => {
    if (event.detail !== panel.id && !panel.hidden) dismiss(false);
  });
  document.addEventListener('nexus:navigated', sync);
  new MutationObserver(sync).observe(document.body, {attributes:true, attributeFilter:['data-risk-pending']});
  // Another button of the column opens its own box and that announces itself: folding here on pointerdown or on
  // focus would move the column (right to left) under the pointer before the click.
  document.addEventListener('pointerdown', event => {
    if (!panel.hidden && !panel.contains(event.target) && !trigger.contains(event.target) &&
        !event.target.closest?.('body > button[aria-controls]')) dismiss(false);
  }, true);
  // Keyboard activation of a second panel has no pointerdown to dismiss this one.
  document.addEventListener('focusin', event => {
    if (!panel.hidden && !panel.contains(event.target) && event.target !== trigger &&
        !event.target.closest('body > button[aria-controls]') &&
        event.target.closest('[aria-controls], [aria-haspopup], [popover], dialog, .rd-header__toolbar, .nx-terminal-panel')) {
      dismiss(false);
    }
  });
  document.addEventListener('keydown', event => {
    const ownsFocus = panel.contains(document.activeElement) || document.activeElement === trigger;
    if (event.key === 'Escape' && !panel.hidden && ownsFocus && !document.querySelector('dialog:modal')) {
      event.preventDefault();
      event.stopImmediatePropagation();
      dismiss(true);
    }
  }, true);
  window.addEventListener('pagehide', () => dismiss(false));
  sync();
})();
