// SPDX-License-Identifier: AGPL-3.0-only
// Check the shipped, offline guide. Do not send the guide or any user data over the network.
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');
(async () => {
  const root = process.env.NEXUS_SRC || path.resolve(__dirname, '../foundation');
  const browser = await chromium.launch({channel: 'chrome'});
  try {
    for (const width of [1366, 1920]) {
      for (const theme of ['light', 'dark']) {
        const ctx = await browser.newContext({viewport:{width,height:900},colorScheme:theme,reducedMotion:'reduce'});
        try {
          await ctx.route(/^https?:/, route => route.abort());
          const page = await ctx.newPage();
          await page.goto(pathToFileURL(path.join(root,'START.html')).href);
          const scene = page.locator('redimo-optics');
          assert.equal(await scene.count(),1);
          const state = await scene.evaluate(e => ({
            opacity:getComputedStyle(e).opacity,
            size:e.getBoundingClientRect().width,
            reduced:matchMedia('(prefers-reduced-motion: reduce)').matches,
            overlays:[...e.querySelectorAll('.rd-illumination,.rd-sheen,.rd-svetlo')].map(n=>getComputedStyle(n).display),
          }));
          assert.equal(state.opacity,'1');
          assert.equal(state.reduced,true);
          assert(state.size > width * .95);
          assert(state.overlays.length && state.overlays.every(v=>v==='none'));
        } finally { await ctx.close(); }
      }
    }
    console.log('Offline guide: static scene visible with reduced motion at both desktop widths and in both themes.');
  } finally { await browser.close(); }
})().catch(err=>{console.error(err.message);process.exitCode=1;});
