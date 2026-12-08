// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Three menu levels of the Nexus console, after the two-level Redimo shell header:
//   1. the header (logo, agendas Domov and Nexus, then search, alerts, language, theme, sign out);
//   2. the band under the header with the items of the open agenda (here Nexus);
//   3. the items of the open level-2 item, listed in the left box by app.js.
// Level 1 and 2 items are icons. The name is in aria-label and in a caption shown on
// hover and keyboard focus. Level 2 shows only icons (G.22); on touch screens and below
// 900 px the open level-1 agenda also shows its name. Below 900 px the band wraps when its
// items do not fit in one row; it never scrolls sideways.
// Every icon name (the whole header: levels 1, search, alerts, language, theme, sign out; and level 2) uses one mechanism (WCAG 2.1
// SC 1.4.13): a host [data-nx-tip] holds its caption .nx-tip; the caption stays while the
// pointer moves onto it, and Escape hides it without moving focus.
// Icon paths come from the Redimo brand definition (brand.json, key "icons").
(() => {
  const icons = {
    home: '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    nexus: '<circle cx="12" cy="12" r="3"/><circle cx="12" cy="3" r="1"/><circle cx="4" cy="17" r="1"/><circle cx="20" cy="17" r="1"/><path d="M12 4v5m-7 7 4-2m6 0 4 2"/>',
    search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m15 15 5 5"/>',
    message: '<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H4l1.5-4A8.5 8.5 0 1 1 21 11.5ZM8 10h8m-8 4h5"/>',
    folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m20 0v-2a4 4 0 0 0-3-4m-3-12a4 4 0 0 1 0 8"/><circle cx="9" cy="7" r="4"/>',
    user: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    monitor: '<rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/>',
    wallet: '<path d="M20 9V6a2 2 0 0 0-2-2H5a3 3 0 0 0 0 6h15a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H5a3 3 0 0 1-3-3V7m20 6h-5a2 2 0 0 0 0 4h5"/>',
    sliders: '<path d="M5 3v5m0 4v9m7-18v10m0 4v4m7-18v3m0 4v11M2 8h6m1 9h6m1-11h6"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"/><path d="m9 12 2 2 4-4"/>',
    userkey: '<circle cx="8" cy="7" r="4"/><path d="M2 21v-2a4 4 0 0 1 4-4h5"/><circle cx="18" cy="12" r="3"/><path d="m16 14-5 5v2h2v-2h2v-2"/>',
    listclock: '<path d="M3 5h15M3 10h9M3 15h5M3 20h6"/><circle cx="17" cy="16" r="6"/><path d="M17 13v3l2 1"/>',
    document: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm0 0v6h6M8 13h8m-8 4h8"/>',
    gear: '<path d="M10 3h4l.6 2.5 1.8 1 2.5-.8 2 3.5-1.9 1.7v2.2l1.9 1.7-2 3.5-2.5-.8-1.8 1L14 21h-4l-.6-2.5-1.8-1-2.5.8-2-3.5L5 13.1v-2.2L3.1 9.2l2-3.5 2.5.8 1.8-1z"/><circle cx="12" cy="12" r="3"/>',
    sunmoon: '<path d="M10 3a7 7 0 1 0 3 13 8 8 0 0 1-3-13Zm7 1v2m0 6v2m-5-5h2m6 0h2m-2-4 1-1m-1 9 1 1"/>',
    branch: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="5" r="2"/><path d="M6 7v10m12-10c0 7-12 4-12 10"/>',
    apps: '<rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/><rect width="7" height="7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/>',
    // G.22 items added in A2d, drawn in the same 24 px stroke style as the icons above.
    zap: '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
    book: '<path d="M4 19.5V4.5A2.5 2.5 0 0 1 6.5 2H20v15H6.5A2.5 2.5 0 0 0 4 19.5Zm0 0A2.5 2.5 0 0 0 6.5 22H20v-5M8 7h8"/>',
    database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    scale: '<path d="M12 3v18m-5 0h10M4 7h16M7 7l-3 7a3 3 0 0 0 6 0zm10 0-3 7a3 3 0 0 0 6 0z"/>',
    clipcheck: '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2m1 10 2 2 4-4"/>',
    lock: '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4m-5 4v3"/>'
  };
  // Level 2 of the Nexus agenda in the order G.22 approved by the CEO. The slug is the address: #/nexus/<slug>.
  const level2 = [
    ['prehlad', 'Prehľad', 'home'],
    ['rozhovory', 'Rozhovory a úlohy', 'message'],
    ['organizacia', 'Organizácia', 'users'],
    ['zariadenia', 'Zariadenia', 'monitor'],
    ['projekty', 'Projekty', 'folder'],
    ['schopnosti', 'Schopnosti', 'zap'],
    ['limity', 'Limity a platby', 'wallet'],
    ['pamat', 'Pamäť a znalosti', 'book'],
    ['zasady', 'Zásady a pravidlá', 'scale'],
    ['kvalita', 'Kvalita a súlad', 'clipcheck'],
    ['bezpecnost', 'Bezpečnosť', 'lock'],
    ['prevadzka', 'Prevádzka', 'sliders']
  ].map(([slug, label, icon]) => ({slug, label, icon}));

  const svgNS = 'http://www.w3.org/2000/svg';
  function icon(name) {
    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    for (const [key, value] of [['fill', 'none'], ['stroke', 'currentColor'], ['stroke-width', '2'],
      ['stroke-linecap', 'round'], ['stroke-linejoin', 'round'], ['focusable', 'false'], ['aria-hidden', 'true']])
      svg.setAttribute(key, value);
    svg.classList.add('nx-icon');
    svg.innerHTML = icons[name] || icons.document;
    return svg;
  }
  // Fills the static placeholders <svg data-nx-icon="name"> in the page.
  function paintIcons(root = document) {
    for (const holder of root.querySelectorAll('svg[data-nx-icon]:empty')) {
      const fresh = icon(holder.dataset.nxIcon);
      holder.replaceChildren(...fresh.childNodes);
    }
  }

  // One icon link with its accessible name and visible caption (the Redimo shell nav_link).
  function iconLink(href, label, glyph, className) {
    const link = document.createElement('a');
    link.href = href;
    link.className = className;
    link.setAttribute('aria-label', label);
    link.append(icon(glyph));
    link.dataset.nxTip = '';
    const caption = document.createElement('span');
    caption.className = 'nx-menu-caption nx-tip';
    caption.setAttribute('aria-hidden', 'true');
    caption.textContent = label;
    link.append(caption);
    return link;
  }

  // Level 2: a nav band before main. Roving tabindex: one Tab stop, then arrows, Home and End.
  function buildLevel2() {
    let nav = document.querySelector('#nx-level2');
    if (nav) return nav;
    nav = document.createElement('nav');
    nav.id = 'nx-level2';
    nav.className = 'nx-level2';
    nav.dataset.nxMenuLevel = '2';
    nav.setAttribute('aria-label', 'Nexus');
    nav.hidden = true;
    const list = document.createElement('ul');
    list.setAttribute('role', 'list');
    for (const item of level2) {
      const li = document.createElement('li');
      const link = iconLink('#/nexus/' + item.slug, item.label, item.icon, 'nx-level2-link');
      link.dataset.nxLevel2 = item.slug;
      link.tabIndex = -1;
      li.append(link);
      list.append(li);
    }
    nav.append(list);
    const links = () => [...list.querySelectorAll('a')];
    list.addEventListener('keydown', event => {
      const all = links(), at = all.indexOf(document.activeElement);
      if (at < 0) return;
      const rtl = getComputedStyle(nav).direction === 'rtl';
      const step = {ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1}[event.key];
      let next = null;
      if (step) next = (at + step + all.length) % all.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = all.length - 1;
      else if (event.key === ' ' || event.key === 'Spacebar') { event.preventDefault(); all[at].click(); return; }
      if (next === null) return;
      event.preventDefault();
      rove(all[next]);
      all[next].focus();
    });
    const scroll = document.querySelector('.nx-scroll') || document.body;
    const main = scroll.querySelector(':scope > main') || document.querySelector('main');
    if (main && main.parentElement) main.before(nav); else scroll.prepend(nav);
    paintLevel2(null);
    return nav;
  }
  function rove(target) {
    for (const link of document.querySelectorAll('#nx-level2 a')) link.tabIndex = link === target ? 0 : -1;
  }
  // Marks the open level-2 item (aria-current="location") and makes it the Tab stop. With no item
  // open (Domov) none is marked and the first item is the Tab stop. The band wraps instead of
  // scrolling sideways (nexus-menu.css), so every item, the open one too, is always wholly in view.
  function paintLevel2(slug) {
    let current = null;
    for (const link of document.querySelectorAll('#nx-level2 a')) {
      if (link.dataset.nxLevel2 === slug) { link.setAttribute('aria-current', 'location'); current = link; }
      else link.removeAttribute('aria-current');
    }
    rove(current || document.querySelector('#nx-level2 a'));
  }
  // Level 1: the open agenda has aria-current="location" (Domov for #/, Nexus for its addresses).
  function paintLevel1(agenda) {
    for (const link of document.querySelectorAll('.nx-level1 a')) {
      const own = link.getAttribute('href') === '#/' ? 'domov' : 'nexus';
      if (own === agenda) link.setAttribute('aria-current', 'location'); else link.removeAttribute('aria-current');
    }
  }

  // Icon names (WCAG 1.4.13). Delegated, so hosts added later (level 2) need no setup.
  // A host dismissed with Escape stays hidden until both the pointer and focus have left it.
  const hostOf = node => node instanceof Element ? node.closest('[data-nx-tip]') : null;
  // Measure the actual row after wrapping and keep the caption inside the window.
  function fit(host) {
    const tip = host?.querySelector('.nx-tip');
    if (!tip || getComputedStyle(tip).position !== 'absolute') return;
    // Without transitions while measuring: a transition (also a near-zero reduced-motion one) would
    // report the old place.
    const band = host.closest('.nx-level2');
    if (band) host.toggleAttribute('data-tip-above', host.getBoundingClientRect().top > band.querySelector('a').getBoundingClientRect().bottom);
    tip.style.transition = 'none';
    tip.style.removeProperty('--nx-tip-dx');
    tip.style.removeProperty('--nx-tip-dy');
    const r = tip.getBoundingClientRect(), room = document.documentElement.clientWidth, edge = 4;
    const dx = r.left < edge ? edge - r.left : r.right > room - edge ? room - edge - r.right : 0;
    const header = host.closest('header');
    let dy = 0;
    if (header) {
      const row = document.querySelector('.nx-level2:not([hidden])');
      const bottom = header.getBoundingClientRect().bottom;
      // Use the lower inset of the header while the band is next to it. When it scrolls
      // away, the caption still belongs to the fixed header.
      dy = row && Math.abs(row.getBoundingClientRect().top - bottom) < 2
        ? row.querySelector('a').getBoundingClientRect().top - r.bottom
        : Math.max(0, bottom + 1 - r.top);
    } else if (band) {
      // Percent positioning uses the padding box. Include the thicker high-contrast border
      // so a name that spans two icons clears both of their hit areas.
      const bounds=host.getBoundingClientRect();
      dy = host.hasAttribute('data-tip-above') ? Math.floor(bounds.top-r.bottom) : Math.ceil(bounds.bottom-r.top);
    }
    if (dx) tip.style.setProperty('--nx-tip-dx', Math.round(dx) + 'px');
    if (dy) tip.style.setProperty('--nx-tip-dy', Math.floor(dy) + 'px');
    void getComputedStyle(tip).translate;
    tip.style.removeProperty('transition');
  }
  // The dismissal ends only once neither focus is in the host nor the pointer over its area (in either
  // order). The area is the host, the name and the bridge between them, read when checked, so a scroll
  // or a new layout after Escape counts. The hidden name takes no pointer, so the pointer is followed by
  // position (pointermove on the document); a pointerout with no relatedTarget means it left the window.
  // pointerleave and pointerout inside the page (also stray ones raised by hiding the name) never end it,
  // nor does arriving. Checked on pointermove, on leaving the window and on focus leaving the host.
  const dismissed = new Map();
  let pointer = null;
  const inside = (zone, x, y) => zone.some(r => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom);
  function area(host) {
    const h = host.getBoundingClientRect(), tip = host.querySelector('.nx-tip')?.getBoundingClientRect();
    const zone = [h];
    if (tip && tip.width && tip.height) {
      zone.push(tip);
      const top = tip.top >= h.bottom ? h.bottom : tip.bottom <= h.top ? tip.bottom : null;
      const bottom = tip.top >= h.bottom ? tip.top : tip.bottom <= h.top ? h.top : null;
      if (top !== null) zone.push({left: tip.left - 1, right: tip.right + 1, top, bottom});
    }
    return zone;
  }
  // Before the first pointermove the position is unknown; then :hover at Escape stands for it.
  const over = (host, state) => pointer ? inside(area(host), pointer.x, pointer.y) : state.over;
  function restore(host, focusLeft) {
    const state = dismissed.get(host);
    if (!state || over(host, state) || (!focusLeft && host.contains(document.activeElement))) return;
    dismissed.delete(host);
    delete host.dataset.tipDismissed;
  }
  const review = () => { for (const host of [...dismissed.keys()]) restore(host, false); };
  function dismiss(host) {
    if (!dismissed.has(host)) dismissed.set(host, {over: host.matches(':hover')});
    host.dataset.tipDismissed = '';
  }
  document.addEventListener('pointermove', event => {
    pointer = {x: event.clientX, y: event.clientY};
    if (dismissed.size) review();
  }, {passive: true});
  document.addEventListener('pointerout', event => {
    if (event.relatedTarget) return;
    pointer = null;
    for (const state of dismissed.values()) state.over = false;
    review();
  }, {passive: true});
  document.addEventListener('pointerover', event => {
    const host = hostOf(event.target);
    if (host && !host.contains(event.relatedTarget)) fit(host);
  });
  document.addEventListener('focusin', event => fit(hostOf(event.target)));
  document.addEventListener('focusout', event => {
    const host = hostOf(event.target);
    if (host && !host.contains(event.relatedTarget)) restore(host, true);
  });
  // Capture phase: an open composer panel stops Escape from bubbling; the name must still close.
  // A header control whose own panel is open (alerts, language, theme) counts as well: that Escape closes
  // the panel and its script returns focus to the control, where the name must not appear again.
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    for (const host of document.querySelectorAll('[data-nx-tip]'))
      if (host.matches(':hover, :focus-visible, :has(:focus-visible), [aria-expanded=true], details[open] > summary')) dismiss(host);
  }, true);

  // Place the console rail at body level before its scene components initialize.
  const rail = document.querySelector('body.nexus-console > .nx-stage > .nx-scene-rail[data-rd-side-controls]');
  if (rail) rail.parentElement.after(rail);

  // Keep the caption in sync with the localized name or a more specific hint from the control.
  function railCaption(control) {
    if (!document.body.matches('[data-rd-rail="combined"]') || control.hasAttribute('data-nx-tip')) return;
    control.dataset.nxTip = '';
    const caption = document.createElement('span');
    caption.className = 'nx-tip';
    caption.setAttribute('aria-hidden', 'true');
    control.append(caption);
    let name = '', hint = '';
    const sync = () => {
      const label = control.getAttribute('aria-label') || '';
      if (name !== label) { name = label; hint = ''; }
      if (control.hasAttribute('title')) {
        hint = control.title;
        control.removeAttribute('title');
      }
      const text = hint || name;
      if (caption.textContent !== text) caption.textContent = text;
    };
    sync();
    new MutationObserver(sync).observe(control, {attributes:true, attributeFilter:['aria-label','title']});
  }

  window.NexusMenu = Object.freeze({icons: Object.freeze({...icons}), level2: Object.freeze(level2.map(Object.freeze)),
    icon, paintIcons, iconLink, railCaption, buildLevel2, paintLevel1, paintLevel2});
  paintIcons();
})();
