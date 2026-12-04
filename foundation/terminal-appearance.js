// SPDX-License-Identifier: AGPL-3.0-only
(() => {
  const parentOrigin = document.querySelector('meta[name="nexus-parent-origin"]')?.content;
  if (!parentOrigin || parent === window) return;
  try {
    const url = new URL(parentOrigin);
    if (url.origin !== parentOrigin || !['https:', 'http:'].includes(url.protocol)) return;
  } catch { return; }

  const root = document.documentElement;
  const isTerminal = root.id === 'system-terminal-page';
  const hex = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
  const themes = new Set(['light', 'dark', 'high-contrast']);
  let theme, surfaceFilter, titleNode, fallback = '', sent = '';
  let awaitingInput = false;
  function focusInput() {
    if (!document.hasFocus()) return;
    if (!isTerminal && document.activeElement?.matches('input, button, select')) return;
    const input = isTerminal ? document.querySelector('.xterm-helper-textarea') :
      document.querySelector('#login-user-input:not([disabled]), #login-password-input:not([disabled])');
    if (input?.getClientRects().length) {
      input.focus({preventScroll:true});
      awaitingInput = false;
    } else {
      awaitingInput = isTerminal;
    }
  }
  window.addEventListener('message', event => {
    if (event.source === parent && event.origin === parentOrigin && event.data?.type === 'nexus-terminal-focus') {
      focusInput();
    }
  });

  // Cockpit 314 draws the actual cells into canvas. A CSS background behind that
  // canvas is invisible. Remap its native black/white endpoints in sRGB; the
  // intermediate levels retain distinct ANSI colors, including truecolor.
  function updateSurface() {
    const selector = document.querySelector('select[aria-labelledby~="theme-select"], select#theme-select');
    if (!selector || !theme) return;
    const light = theme === 'light';
    const native = light ? 'white-theme' : 'black-theme';
    if (selector.value !== native) {
      selector.value = native;
      selector.dispatchEvent(new Event('change', {bubbles:true}));
    }
    const rgb = (name, defaultValue) => {
      let value = root.style.getPropertyValue('--nx-terminal-' + name) || defaultValue;
      if (value.length === 4) value = '#' + [...value.slice(1)].map(c => c+c).join('');
      return [1,3,5].map(i => parseInt(value.slice(i,i+2),16) / 255);
    };
    const paper = rgb('paper', light ? '#ffffff' : '#000000');
    const ink = rgb('ink', light ? '#000000' : '#ffffff');
    if (!surfaceFilter) {
      const ns = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(ns,'svg');
      svg.setAttribute('class','nx-terminal-color-map');
      svg.setAttribute('aria-hidden','true');
      const filter = document.createElementNS(ns,'filter');
      filter.id = 'nx-terminal-palette';
      filter.setAttribute('color-interpolation-filters','sRGB');
      const transfer = document.createElementNS(ns,'feComponentTransfer');
      surfaceFilter = [...'RGB'].map(c => {
        const channel = document.createElementNS(ns,'feFunc'+c);
        channel.setAttribute('type','gamma');
        transfer.append(channel);
        return channel;
      });
      filter.append(transfer);
      svg.append(filter);
      document.body.append(svg);
    }
    surfaceFilter.forEach((channel,i) => {
      const zero = light ? ink[i] : paper[i];
      const one = light ? paper[i] : ink[i];
      channel.setAttribute('amplitude',String(one-zero));
      channel.setAttribute('exponent',light ? '1.65' : '0.72');
      channel.setAttribute('offset',String(zero));
    });
  }

  function publishTitle() {
    const native = titleNode?.textContent?.trim();
    const text = native && native !== 'Terminal' ? native : fallback;
    // The title is untrusted display metadata. Never inspect terminal rows or the PAM form.
    const title = Array.from(text.replace(/[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g,'').trim()).slice(0,100).join('');
    if (title && title !== sent) {
      sent = title;
      parent.postMessage({type:'nexus-terminal-title',title},parentOrigin);
    }
  }

  if (isTerminal) {
    function attach() {
      titleNode = document.querySelector('.terminal-group > .terminal-title');
      if (!titleNode) return false;
      new MutationObserver(publishTitle).observe(titleNode,{childList:true,characterData:true,subtree:true});
      publishTitle();
      updateSurface();
      if (awaitingInput) focusInput();
      return true;
    }
    if (!attach()) {
      const mount = new MutationObserver(() => { if (attach()) mount.disconnect(); });
      mount.observe(document.getElementById('terminal'),{childList:true});
    }
    async function readIdentity() {
      const bus = window.cockpit.dbus('org.freedesktop.hostname1');
      try {
        const [user, values] = await Promise.all([window.cockpit.user(),bus.call(
          '/org/freedesktop/hostname1','org.freedesktop.DBus.Properties','Get',
          ['org.freedesktop.hostname1','Hostname'])]);
        const host = values[0]?.v;
        if (typeof host === 'string' && host) {
          fallback = user?.name ? user.name+'@'+host : host;
          publishTitle();
        }
      } finally { bus.close(); }
    }
    readIdentity().catch(() => {});
  }

  window.addEventListener('message', event => {
    if (event.source !== parent || event.origin !== parentOrigin) return;
    const message = event.data;
    if (message?.type !== 'nexus-terminal-theme' || !themes.has(message.theme)) return;
    theme = message.theme;
    root.dataset.nexusTheme = theme;
    root.style.colorScheme = theme === 'light' ? 'light' : 'dark';
    for (const name of ['paper','ink','muted','link','line','focus']) {
      const color = message.colors?.[name];
      const property = '--nx-terminal-' + name;
      if (typeof color === 'string' && hex.test(color)) root.style.setProperty(property,color);
      else root.style.removeProperty(property);
    }
    if (isTerminal) updateSurface();
  });
})();
