// Enhance a persistent, host-owned search field. The host owns filtering or submission.
(() => {
  if (customElements.get('rd-header-search')) return;

  class HeaderSearch extends HTMLElement {
    connectedCallback() {
      queueMicrotask(() => {
        if (this.isConnected && !this.listeners) this.bind();
      });
    }

    disconnectedCallback() {
      this.listeners?.abort();
      this.listeners = null;
    }

    bind() {
      const trigger = this.querySelector('button[aria-controls]');
      const panel = this.querySelector('[data-rd-search-panel]');
      const field = panel?.querySelector('input[type="search"]');
      if (!trigger || !field || !panel.id || trigger.getAttribute('aria-controls') !== panel.id) return;
      const listeners = new AbortController();
      this.listeners = listeners;
      const options = {signal: listeners.signal};
      let pinned = false;
      let returningFocus = false;

      const place = () => {
        if (panel.hidden) return;
        const anchor = this.getBoundingClientRect();
        const width = panel.getBoundingClientRect().width;
        const preferred = getComputedStyle(this).direction === 'rtl' ? anchor.right - width : anchor.left;
        const last = document.documentElement.clientWidth - width - 8;
        panel.style.left = (Math.max(8, Math.min(preferred, last)) - anchor.left) + 'px';
      };
      const show = visible => {
        const opening = visible && panel.hidden;
        panel.hidden = !visible;
        trigger.setAttribute('aria-expanded', String(visible));
        if (!visible) pinned = false;
        if (opening) place();
      };
      const restoreTrigger = () => {
        returningFocus = true;
        trigger.focus({preventScroll: true});
        returningFocus = false;
      };

      this.addEventListener('pointerenter', event => {
        if (event.pointerType === 'mouse') show(true);
      }, options);
      this.addEventListener('pointerleave', () => {
        if (!pinned && !this.contains(document.activeElement)) show(false);
      }, options);
      this.addEventListener('focusin', () => {
        if (!returningFocus) show(true);
      }, options);
      this.addEventListener('focusout', event => {
        if (!this.contains(event.relatedTarget)) show(false);
      }, options);
      window.addEventListener('resize', place, options);
      trigger.addEventListener('click', () => {
        if (pinned && !panel.hidden) {
          show(false);
          restoreTrigger();
        } else {
          show(true);
          pinned = true;
          field.focus({preventScroll: true});
        }
      }, options);
      document.addEventListener('pointerdown', event => {
        if (!panel.hidden && !this.contains(event.target)) show(false);
      }, {capture: true, signal: listeners.signal});
      document.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || event.isComposing || panel.hidden) return;
        const within = this.contains(document.activeElement);
        show(false);
        if (within) {
          event.preventDefault();
          restoreTrigger();
        }
      }, options);
      trigger.hidden = false;
      this.dataset.rdSearchReady = '';
      show(this.contains(document.activeElement));
      place();
    }
  }

  const define = () => {
    if (!customElements.get('rd-header-search')) customElements.define('rd-header-search', HeaderSearch);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', define, {once: true});
  else define();
})();
