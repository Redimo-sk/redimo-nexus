// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Console binding for the Redimo.sk homepage motion control. The optical scene
// and tilt controller consume the same redimo:motion event as the public site.
const motion = document.querySelector('.console-trace [data-rd-t-pause]');
if (motion) {
  const effects = matchMedia('(prefers-reduced-motion: reduce)');
  let prefersMotion = true;
  try { prefersMotion = sessionStorage.getItem('rd-home-motion') !== 'off'; } catch {}

  function applyMotion() {
    const enabled = prefersMotion && !effects.matches;
    motion.setAttribute('aria-pressed', String(enabled));
    motion.disabled = effects.matches;
    motion.title = effects.matches ? motion.dataset.rdTReduced :
      (enabled ? motion.dataset.rdTPause : motion.dataset.rdTPlay);
    window.dispatchEvent(new CustomEvent('redimo:motion', {detail: {enabled}}));
  }
  motion.addEventListener('click', () => {
    prefersMotion = !prefersMotion;
    try { sessionStorage.setItem('rd-home-motion', prefersMotion ? 'on' : 'off'); } catch {}
    applyMotion();
  });
  effects.addEventListener('change', applyMotion);
  applyMotion();
}
