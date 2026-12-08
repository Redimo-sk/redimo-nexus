// Enhance the accessible, individually focusable controls supplied by the host.
// The component only reveals their text. It never changes recipients or delivery state.
(() => {
  if (customElements.get('rd-recipient-list')) return;
  const selector = '[data-rd-recipient-strip] > .rd-recipient-compact';
  class RecipientList extends HTMLElement {
    connectedCallback() {
      if (this.events) return;
      const events = this.events = new AbortController();
      const opts = {signal: events.signal};
      const tip = this.tip = document.createElement('span');
      tip.dataset.rdRecipientDetail = '';
      tip.setAttribute('popover','manual');
      tip.setAttribute('aria-hidden','true'); // Both strings already participate in the control's accessible name.
      if (!tip.showPopover) return;
      this.append(tip);
      let active = null;
      const itemOf = node => {
        const n = node instanceof Element && node.closest(selector);
        return n && n.closest('rd-recipient-list') === this ? n : null;
      };
      const hide = () => {active = null; if(tip.matches(':popover-open')) tip.hidePopover();};
      const position = () => {
        if (!active || !tip.matches(':popover-open')) return;
        if (!active.isConnected) {hide(); return;}
        const anchor = active.getBoundingClientRect(), strip = active.parentElement.getBoundingClientRect();
        const w = document.documentElement.clientWidth, h = document.documentElement.clientHeight;
        if (anchor.right <= Math.max(0,strip.left) || anchor.left >= Math.min(w,strip.right) || anchor.bottom <= 0 || anchor.top >= h) {hide(); return;}
        const box = tip.getBoundingClientRect(), rtl = getComputedStyle(active).direction === 'rtl';
        const x = rtl ? anchor.right-box.width : anchor.left;
        const y = anchor.bottom+box.height <= h-4 ? anchor.bottom : anchor.top-box.height;
        tip.style.left = Math.max(4,Math.min(w-box.width-4,x))+'px';
        tip.style.top = Math.max(4,Math.min(h-box.height-4,y))+'px';
      };
      const reveal = (chip, scroll) => {
        if (!chip) return;
        const name = chip.querySelector(':scope > .rd-recipient-name'), state = chip.querySelector(':scope > .rd-state-label');
        if (!name || !state) {hide(); return;}
        if (scroll) {
          const strip = chip.parentElement, s = strip.getBoundingClientRect(), r = chip.getBoundingClientRect();
          const left=s.left+strip.clientLeft, right=left+strip.clientWidth;
          const delta = r.left<left ? r.left-left : r.right>right ? r.right-right : 0;
          if (delta) strip.scrollBy({left:delta,behavior:'instant'});
        }
        active=chip;
        const text=[name.textContent.trim(),state.textContent.trim()].filter(Boolean).join(' · ');
        if(tip.textContent!==text) tip.textContent=text;
        if(!tip.matches(':popover-open')) tip.showPopover();
        position();
      };
      this.addEventListener('focusin', e=>reveal(itemOf(e.target),true),opts);
      this.addEventListener('focusout', e=>{if(!itemOf(e.relatedTarget)) hide();},opts);
      this.addEventListener('pointerover', e=>{if(e.pointerType==='mouse')reveal(itemOf(e.target),false);},opts);
      this.addEventListener('pointerout',e=>{
        if(e.pointerType==='mouse' && !this.contains(e.relatedTarget) && !itemOf(document.activeElement))hide();
      },opts);
      this.addEventListener('click',e=>reveal(itemOf(e.target),false),opts);
      document.addEventListener('pointerdown',e=>{if(!this.contains(e.target))hide();},opts);
      document.addEventListener('keydown',e=>{if(e.key==='Escape' && !e.isComposing && active)hide();},opts);
      window.addEventListener('resize',position,opts);
      document.addEventListener('scroll',position,{...opts,capture:true});
      const changes=this.changes=new MutationObserver(()=>{
        if(!active)return;
        if(!this.contains(active))hide();else reveal(active,false);
      });
      changes.observe(this,{subtree:true,characterData:true,childList:true});
    }
    disconnectedCallback() {
      this.events?.abort();this.events=null;
      this.changes?.disconnect();this.changes=null;
      this.tip?.remove();this.tip=null;
    }
  }
  customElements.define('rd-recipient-list',RecipientList);
})();
