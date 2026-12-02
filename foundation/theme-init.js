/* ============================================================================
 * theme-init.js - Synchronny FOUC-prevention skript pre theme detection.
 *
 * Spusta sa pred renderom (`<script src=...>` v <head>) aby nastavil
 * `data-theme` atribut na <html> driv ako sa zobrazi prvy pixel.
 *
 * Logika:
 *  1. Pozri localStorage 'redimo-theme' (light/dark/hc).
 *  2. Ak nie je, pouzi system `prefers-color-scheme: dark` heuristiku.
 *  3. Pri vynimke (privatny rezim, sandbox) fallback 'light'.
 *
 * Sec/Perf Vlna 4 P0-2 fix: extract z inline `<script is:inline>` v Base.astro
 * aby Caddy CSP `script-src 'self'` (bez 'unsafe-inline') nepoblokoval theme detect.
 * ============================================================================ */

(function () {
  try {
    var stored = localStorage.getItem('redimo-theme');
    if (stored === 'light' || stored === 'dark' || stored === 'hc') {
      document.documentElement.setAttribute('data-theme', stored);
    } else {
      var system = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
      document.documentElement.setAttribute('data-theme', system);
    }
  } catch (e) {
    /* localStorage moze byt zablokovany - fallback na light theme */
    document.documentElement.setAttribute('data-theme', 'light');
  }
})();
