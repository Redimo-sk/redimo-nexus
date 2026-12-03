// SPDX-License-Identifier: AGPL-3.0-only
// Only theme values cross the boundary between the chat and the Ubuntu terminal.
(() => {
  const parentOrigin = document.querySelector('meta[name="nexus-parent-origin"]')?.content;
  if (!parentOrigin || window.parent === window) return;

  const themes = new Set(['light', 'dark', 'high-contrast']);
  const colors = ['paper', 'ink', 'muted', 'link', 'line', 'focus'];
  window.addEventListener('message', event => {
    if (event.source !== window.parent || event.origin !== parentOrigin) return;
    const message = event.data;
    if (message?.type !== 'nexus-terminal-theme' || !themes.has(message.theme)) return;
    const root = document.documentElement;
    root.dataset.nexusTheme = message.theme;
    root.style.colorScheme = message.theme === 'light' ? 'light' : 'dark';
    for (const name of colors) {
      const color = message.colors?.[name];
      const property = '--nx-terminal-' + name;
      if (typeof color === 'string' && /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(color)) {
        root.style.setProperty(property, color);
      } else {
        root.style.removeProperty(property);
      }
    }
  });
})();
