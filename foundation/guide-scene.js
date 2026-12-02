// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// The installed web guide uses the same published modules as the workspace.
// file: uses their generated classic build because local modules require CORS.
(() => {
  const script = document.currentScript;
  const scene = document.querySelector('redimo-optics');
  if (!scene || scene.dataset.guideScene) return;
  const music = document.querySelector('redimo-hudba');
  const dir = new URL('./', script.src);
  if (music) music.setAttribute('data-rd-hudba-cesta', dir.href);
  const local = location.protocol === 'file:';
  const files = local ? ['guide-scene-offline.js'] :
    ['opticka-scena.js', 'site-tilt.js', 'site-motion.js', 'site-light.js', 'site-music.js'];
  scene.dataset.guideScene = 'loading';
  async function load() {
    for (const name of files) {
      await new Promise((ok, fail) => {
        const node = document.createElement('script');
        if (!local) node.type = 'module';
        node.src = new URL(name, dir).href;
        node.onload = ok;
        node.onerror = fail;
        document.head.appendChild(node);
      });
    }
    scene.dataset.guideScene = 'ready';
  }
  load().catch(() => { scene.dataset.guideScene = 'unavailable'; });
})();
