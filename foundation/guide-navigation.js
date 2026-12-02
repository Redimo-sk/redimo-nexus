// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

function installGuideNavigation(pages) {
  const article = document.querySelector('article#obsah');
  const scroller = article?.closest('.nx-scroll');
  if (!article || !scroller) return;
  const local = location.protocol === 'file:';
  const base = new URL('.', location.href);
  const localEntry = location.href.split('#')[0];
  const known = name => Object.hasOwn(pages, name);
  let pageName;
  let moving = false;
  let animation;
  let scrollTimer;

  function route(url) {
    if (url.protocol !== base.protocol || url.host !== base.host || url.search ||
        new URL('.', url).href !== base.href) return;
    let name = url.pathname.split('/').pop();
    if (name === 'start') name = 'START.html';
    let anchor;
    if (local && url.hash.startsWith('#guide=')) {
      const params = new URLSearchParams(url.hash.slice(1));
      name = params.get('guide');
      anchor = params.get('section') || '';
    } else {
      try { anchor = decodeURIComponent(url.hash.slice(1)); } catch { return; }
    }
    if (known(name) && (local || name !== 'guide-source.html')) return {name, anchor};
  }

  function addPageActions() {
    const installer = article.querySelector('[data-guide-installer]');
    if (local && installer) {
      const folder = document.createElement('a');
      folder.className = 'rd-btn guide-route';
      folder.textContent = 'Zobraziť rozbalený priečinok vydania';
      folder.href = './';
      folder.target = '_blank';
      folder.rel = 'noopener';
      folder.dataset.rdNavigation = 'managed';
      installer.after(folder);
    }
    if (local || !['http:', 'https:'].includes(location.protocol)) return;
    try {
      if (!sessionStorage.getItem('access')) return;
    } catch { return; }
    const heading = article.querySelector('h1');
    const link = document.createElement('a');
    link.dataset.guideWorkspace = '';
    link.href = '/';
    link.textContent = 'Späť do pracovného priestoru Nexus';
    heading?.after(link);
  }

  function targetURL(name, anchor) {
    if (local) {
      const params = new URLSearchParams({guide:name});
      if (anchor) params.set('section',anchor);
      return localEntry + '#' + params;
    }
    const url = new URL(name, base);
    if (anchor) url.hash = anchor;
    return url.href;
  }

  function save() {
    if (!moving && pageName) {
      const top = scroller.scrollTop;
      if (history.state?.guideTop !== top)
        history.replaceState({...history.state, guideTop:top}, '', location.href);
    }
  }

  function show(next, savedTop, transition) {
    moving = true;
    try {
      if (pageName !== next.name) {
        const page = pages[next.name];
        // All article markup is compiled from the release's versioned sources.
        article.innerHTML = page.body;
        addPageActions();
        document.title = page.title;
        pageName = next.name;
      }
      const requested = next.anchor && document.getElementById(next.anchor);
      // #obsah denotes the whole scrollable article. Announce its title instead.
      const target = requested && requested !== article && article.contains(requested)
        ? requested : article.querySelector('h1');
      if (target) {
        target.tabIndex = -1;
        target.focus({preventScroll:true});
      }
      if (Number.isFinite(savedTop)) scroller.scrollTop = savedTop;
      else if (requested && requested !== article && article.contains(requested))
        requested.scrollIntoView({block:'start',behavior:'instant'});
      else scroller.scrollTop = 0;
      animation?.cancel();
      if (transition && typeof article.animate === 'function' && !matchMedia('(prefers-reduced-motion: reduce)').matches)
        animation = article.animate([{opacity:.8},{opacity:1}], {duration:150,easing:'ease-out'});
    } finally { moving = false; }
  }

  const initial = route(new URL(location.href));
  if (!initial) return;
  addPageActions();
  pageName = location.pathname.split('/').pop();
  if (pageName === 'start') pageName = 'START.html';
  history.scrollRestoration = 'manual';
  if (location.hash || Number.isFinite(history.state?.guideTop))
    show(initial, history.state?.guideTop, false);

  // A scroll gesture can emit more updates than the browser's History API quota.
  scroller.addEventListener('scroll', () => {
    if (!scrollTimer) scrollTimer = setTimeout(() => { scrollTimer = 0; save(); }, 400);
  }, {passive:true});
  scroller.addEventListener('scrollend', save);
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const link = event.target instanceof Element && event.target.closest('a[href]');
    if (!link || link.hasAttribute('download') || (link.target && link.target !== '_self') || link.closest('redimo-page-language')) return;
    const url = new URL(link.href);
    const next = route(url);
    if (!next) return;
    if (link.getAttribute('href').startsWith('#')) next.name = pageName;
    save();
    const href = targetURL(next.name, next.anchor);
    try {
      if (location.href !== href) history.pushState({guideTop:null}, '', href);
    } catch { return; }
    event.preventDefault();
    show(next, null, true);
  });
  window.addEventListener('popstate', () => {
    const next = route(new URL(location.href));
    if (next) show(next, history.state?.guideTop, true);
  });
}
