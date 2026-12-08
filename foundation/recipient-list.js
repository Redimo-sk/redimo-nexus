// Enhance the accessible, individually focusable controls supplied by the host.
// The component only reveals their text. It never changes recipients or delivery state.
(() => {
  if (customElements.get('rd-recipient-list')) return;
  const selector = '[data-rd-recipient-strip] > .rd-recipient-compact';
  // Keep the most recent index detail per surface. A dialog or popover inside
  // another surface gets its own Escape path and cannot dismiss the outer one.
  const indexOwners = new WeakMap();
  const surfaceOf = el => el.closest('dialog[open],[role="dialog"],[role="alertdialog"],[popover]:popover-open') || el.ownerDocument;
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
      let indexSurface = null, readingTouch=null;
      const actionable='a[href],button,input,textarea,select,summary,[tabindex],[role="button"],[contenteditable="true"]';
      const insideDetail = e => {
        if(!active || !tip.matches(':popover-open')) return false;
        const r=tip.getBoundingClientRect();
        return e.clientX>=r.left && e.clientX<r.right && e.clientY>=r.top && e.clientY<r.bottom;
      };
      // The detail contains text only. Keep it readable while the mouse is over
      // its painted rectangle, without intercepting the next control's real click.
      const mouseOutside = e => {
        if(e.pointerType!=='mouse' || this.contains(e.target) || insideDetail(e)) return;
        const focused=itemOf(document.activeElement);
        if(!focused) hide(); else if(focused!==active) reveal(focused,false);
      };
      const scrollDetail = e => {
        if(e.ctrlKey || surfaceOf(e.target)!==indexSurface || !insideDetail(e) || tip.scrollHeight<=tip.clientHeight ||
           e.target.closest?.('input,textarea,select,[contenteditable="true"]')) return;
        const unit=e.deltaMode===1 ? parseFloat(getComputedStyle(tip).fontSize) : e.deltaMode===2 ? tip.clientHeight : 1;
        const before=tip.scrollTop;
        tip.scrollTop+=e.deltaY*unit;
        if(tip.scrollTop!==before)e.preventDefault();
      };
      const beginRead = e => {
        readingTouch=null;
        if(e.touches.length!==1 || surfaceOf(e.target)!==indexSurface || !insideDetail(e.touches[0]) || tip.scrollHeight<=tip.clientHeight ||
           e.target.closest?.(actionable))return;
        readingTouch={y:e.touches[0].clientY,top:tip.scrollTop};
      };
      const moveRead = e => {
        if(e.touches.length!==1)readingTouch=null; // Leave pinch zoom to the browser.
        if(!readingTouch)return;
        const dy=readingTouch.y-e.touches[0].clientY;
        if(Math.abs(dy)<5)return;
        const before=tip.scrollTop;
        tip.scrollTop=readingTouch.top+dy;
        if(tip.scrollTop!==before && e.cancelable)e.preventDefault();
      };
      const endRead = () => {readingTouch=null;};
      let reading=null;
      // Only an overflowing detail needs custom scroll handlers on its transparent surface.
      const readingEvents = enable => {
        if(Boolean(reading)===enable)return;
        if(!enable){reading.abort();reading=null;endRead();return;}
        reading=new AbortController();
        const {signal}=reading;
        document.addEventListener('wheel',scrollDetail,{signal,passive:false});
        document.addEventListener('touchstart',beginRead,{signal,passive:true});
        document.addEventListener('touchmove',moveRead,{signal,passive:false});
        document.addEventListener('touchend',endRead,{signal});
        document.addEventListener('touchcancel',endRead,{signal});
      };
      const releaseIndex = () => {
        if (!indexSurface) return;
        indexSurface.removeEventListener('keydown', onIndexEscape, true);
        document.removeEventListener('pointermove',mouseOutside);
        readingEvents(false);
        if (indexOwners.get(indexSurface)===hide) indexOwners.delete(indexSurface);
        indexSurface=null;
      };
      const hide = this.hideDetail = () => {
        active=null;
        releaseIndex();
        if(tip.matches(':popover-open')) tip.hidePopover();
      };
      const onIndexEscape = e => {
        if((e.key==='PageUp'||e.key==='PageDown') && active===itemOf(e.target) && !e.isComposing && !e.defaultPrevented &&
           tip.matches(':popover-open') && tip.scrollHeight>tip.clientHeight &&
           !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
          const before=tip.scrollTop;
          tip.scrollTop+=(e.key==='PageDown'?1:-1)*tip.clientHeight*.85;
          if(tip.scrollTop!==before)e.preventDefault();
          return;
        }
        const target = e.target instanceof Element ? e.target : document.activeElement;
        if(e.key!=='Escape' || e.isComposing || e.defaultPrevented || !target || !indexSurface ||
           !tip.matches(':popover-open') || surfaceOf(target)!==indexSurface) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        hide();
      };
      const claimIndex = () => {
        if(this.dataset.rdVariant!=='index') {releaseIndex(); return;}
        const surface=surfaceOf(this);
        if(indexSurface===surface) return;
        releaseIndex();
        indexOwners.get(surface)?.();
        indexSurface=surface;
        indexOwners.set(surface,hide);
        surface.addEventListener('keydown',onIndexEscape,true);
        document.addEventListener('pointermove',mouseOutside,{passive:true});
      };
      const position = () => {
        if (!active || !tip.matches(':popover-open')) return;
        if (!active.isConnected) {hide(); return;}
        const anchor = active.getBoundingClientRect(), strip = active.parentElement.getBoundingClientRect();
        const w = document.documentElement.clientWidth, h = document.documentElement.clientHeight;
        if (anchor.right <= Math.max(0,strip.left) || anchor.left >= Math.min(w,strip.right) || anchor.bottom <= 0 || anchor.top >= h) {hide(); return;}
        const view=this.dataset.rdVariant==='index' && window.visualViewport;
        if(view) {
          tip.style.maxInlineSize='min(32rem, '+Math.max(1,view.width-8)+'px)';
          tip.style.maxBlockSize=Math.max(1,view.height-8)+'px';
        }
        const box = tip.getBoundingClientRect(), rtl = getComputedStyle(active).direction === 'rtl';
        const x = rtl ? anchor.right-box.width : anchor.left;
        const y = anchor.bottom+box.height <= h-4 ? anchor.bottom : anchor.top-box.height;
        if(this.dataset.rdVariant==='index') {
          // Prefer an adjacent free side. A bounded hit sample selects a reading
          // position; pointer transparency independently protects every hit pixel.
          const left=view?view.offsetLeft:0, top=view?view.offsetTop:0;
          const keep=(v,start,end)=>Math.max(start+4,Math.min(end-4,v));
          const edge=rtl?anchor.left-box.width:anchor.right, other=rtl?anchor.right:anchor.left-box.width;
          const xs=left+(view?view.width:w)-box.width, ys=top+(view?view.height:h)-box.height;
          const sides=[[x,anchor.bottom],[x,anchor.top-box.height],[edge,anchor.top],[other,anchor.top]];
          let best=Infinity, placed;
          for(const [sx,sy] of sides) {
            const l=keep(sx,left,xs),t=keep(sy,top,ys);
            const overlaps=l<anchor.right && l+box.width>anchor.left && t<anchor.bottom && t+box.height>anchor.top;
            let score=overlaps?8:0;
            for(const [dx,dy] of [[.06,.1],[.5,.1],[.94,.1],[.5,.5],[.06,.9],[.5,.9],[.94,.9]]) {
              if(document.elementFromPoint(l+box.width*dx,t+box.height*dy)?.closest(actionable)) score++;
            }
            if(score<best){best=score; placed=[l,t];}
            if(!score)break;
          }
          tip.style.left=placed[0]+'px';tip.style.top=placed[1]+'px';
          readingEvents(tip.scrollHeight>tip.clientHeight);return;
        }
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
        claimIndex();
        active=chip;
        const text=[name.textContent.trim(),state.textContent.trim()].filter(Boolean).join(' · ');
        if(tip.textContent!==text) tip.textContent=text;
        if(!tip.matches(':popover-open')) tip.showPopover();
        position();
      };
      this.addEventListener('focusin', e=>reveal(itemOf(e.target),true),opts);
      this.addEventListener('focusout', e=>{if(!itemOf(e.relatedTarget)) hide();},opts);
      // A scrolling strip can fire pointerover under a stationary mouse just
      // after Tab focused a different recipient. Only mouse movement changes
      // the opt-in index's hover target. Click and keyboard retain their paths.
      let mouseX, mouseY;
      this.addEventListener('pointerover',e=>{
        if(e.pointerType==='mouse' && this.dataset.rdVariant!=='index')reveal(itemOf(e.target),false);
      },opts);
      this.addEventListener('pointermove',e=>{
        if(this.dataset.rdVariant!=='index' || e.pointerType!=='mouse' ||
           (e.clientX===mouseX && e.clientY===mouseY && !e.movementX && !e.movementY))return;
        mouseX=e.clientX; mouseY=e.clientY;
        const chip=itemOf(e.target);
        if(chip && chip!==active)reveal(chip,false);
      },opts);
      this.addEventListener('pointerout',e=>{
        if(e.pointerType!=='mouse' || this.contains(e.relatedTarget))return;
        const focused=itemOf(document.activeElement);
        if(this.dataset.rdVariant==='index') {
          mouseX=e.clientX; mouseY=e.clientY;
          if(insideDetail(e))return;
          if(active && focused && active!==focused)reveal(focused,false);
        }
        if(!focused)hide();
      },opts);
      this.addEventListener('click',e=>reveal(itemOf(e.target),false),opts);
      document.addEventListener('pointerdown',e=>{
        if(this.contains(e.target))return;
        if(this.dataset.rdVariant==='index' && e.pointerType==='touch' && reading &&
           insideDetail(e) && !e.target.closest?.(actionable))return;
        hide();
      },opts);
      document.addEventListener('keydown',e=>{
        if(e.key==='Escape' && !e.isComposing && active && this.dataset.rdVariant!=='index')hide();
      },opts);
      window.addEventListener('resize',position,opts);
      if(this.dataset.rdVariant==='index') {
        window.visualViewport?.addEventListener('resize',position,opts);
        window.visualViewport?.addEventListener('scroll',position,opts);
      }
      document.addEventListener('scroll',position,{...opts,capture:true});
      const changes=this.changes=new MutationObserver(()=>{
        if(!active)return;
        if(!this.contains(active))hide();else reveal(active,false);
      });
      changes.observe(this,{subtree:true,characterData:true,childList:true});
    }
    disconnectedCallback() {
      this.hideDetail?.();this.hideDetail=null;
      this.events?.abort();this.events=null;
      this.changes?.disconnect();this.changes=null;
      this.tip?.remove();this.tip=null;
    }
  }
  customElements.define('rd-recipient-list',RecipientList);
})();
