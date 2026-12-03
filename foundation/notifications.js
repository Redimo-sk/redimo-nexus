// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
(() => {
  const bell=document.querySelector('#nx-notification-bell');
  const badge=bell.querySelector('.nx-notification-count');
  const nav=document.querySelector('#nav');
  const panel=document.createElement('section');
  panel.id='nx-notification-panel';panel.className='nx-notification-panel';
  panel.hidden=true;panel.setAttribute('role','dialog');panel.setAttribute('aria-modal','false');
  panel.setAttribute('aria-labelledby','nx-notification-title');
  const nativePopover=typeof panel.showPopover==='function';
  if(nativePopover)panel.setAttribute('popover','manual');
  bell.after(panel);
  let view=null,generation=0,refreshTimer,refreshView,visible=false,pinned=false;
  let previousFocus=null,pointerFocus=null,hoverTimer,leaveTimer,errorBox,closeButton;
  const inside=node=>node instanceof Node && (bell.contains(node) || panel.contains(node));
  const levels={info:"Informácia",warning:"Upozornenie",critical:"Kritické"};
  function paintBadge(snapshot) {
    badge.textContent=snapshot.totalCount>999?'999+':String(snapshot.totalCount);
    badge.hidden=snapshot.totalCount===0;
    bell.dataset.severity=snapshot.activeSeverity || '';
    bell.toggleAttribute('data-lit',snapshot.totalCount>0);
    bell.querySelector('[data-nx-level]').textContent=levels[snapshot.activeSeverity] || '';
    bell.querySelector('[data-nx-active]').textContent=snapshot.totalCount;
    bell.querySelector('[data-nx-unread]').textContent=snapshot.unreadCount;
  }
  async function checkBadge() {
    try { paintBadge(await request('/notifications?summary=1')); }
    catch {bell.removeAttribute('data-lit');badge.textContent='?';badge.hidden=false;bell.querySelector('[data-nx-active]').textContent='?';}
  }
  function line(parent,label,value) {
    const row=add(parent,'p');add(row,'span',label);
    row.append(' ');add(row,'strong',String(value));
  }
  function releaseDetails(parent,release) {
    if(release?.installedVersion)line(parent,'Nainštalovaná verzia',release.installedVersion);
    if(release?.availableVersion)line(parent,'Dostupná verzia',release.availableVersion);
  }
  function showReleaseState(panel,release,hasCard) {
    const key=JSON.stringify([release,hasCard]);
    if(panel.dataset.key===key)return;
    panel.dataset.key=key;
    panel.replaceChildren();
    panel.hidden=!release || (release.checkState==='verified' && hasCard);
    if(panel.hidden)return;
    const descriptions={
      never:'Kontrola vydania ešte neprebehla.',
      unconfigured:'Oficiálny zdroj aktualizácií ešte nie je nastavený.',
      unavailable:'Zdroj vydaní je momentálne nedostupný.',
      invalid:'Posledná kontrola vydania neprešla overením.',
      verified:release.updateAvailable?'Je dostupná nová verzia jadra.':'Novšia overená verzia nie je dostupná.'
    };
    add(panel,'h2','Aktualizácie jadra');
    add(panel,'p',descriptions[release.checkState]);
    if(!hasCard)releaseDetails(panel,release);
    if(release.verifiedAt)line(panel,'Posledné overenie',release.verifiedAt);
  }
  function addAction(card,item) {
    if(item.href==='/start') {
      const topology=item.module==='nexus-topology' && item.notificationType==='single-node';
      const guide=add(card,'a',topology?'Pripraviť druhý uzol':'Návod pre vlastníka');
      guide.href=topology?'/START-VM.html#priprava-druheho-uzla':'/start';
    } else if(item.href==='#first-chat') {
      const first=db.first ?? 2;
      const name=db.item.find(row=>row.id===first)?.name || 'Prvý rozhovor';
      button(card,name,()=>{
        if(pane.dataset.itemId===String(first)) {closeViews();return;}
        closeViews();openItem(first);
        const heading=pane.querySelector('h1');
        if(heading){heading.tabIndex=-1;heading.focus();}
      });
    }
  }
  function row(parent,item,release) {
    const card=add(parent,'article');card.className='nx-notification-row';card.tabIndex=-1;
    card.dataset.id=item.id;card.dataset.signature=item.revision+':'+item.isRead;
    const coreRelease=item.module==='nexus-release' && item.notificationType==='update-available';
    const builtin=coreRelease || (item.module==='nexus-topology' && item.notificationType==='single-node') ||
      (item.module==='nexus-migration' && item.notificationType==='delivery-uncertain');
    const heading=add(card,'h2',item.title);
    if(!builtin)heading.dataset.userContent='';
    if(item.body) {
      const body=add(card,'p',item.body);
      if(!builtin)body.dataset.userContent='';
    }
    if(coreRelease)releaseDetails(card,release);
    const meta=add(card,'p');meta.className='nx-notification-meta';
    add(meta,'span',levels[item.severity]);
    meta.append(' · ');add(meta,'span',item.isRead?'Prečítané':'Neprečítané');
    meta.append(' · ');add(meta,'span',item.module).dataset.userContent='';
    if(item.module!=='nexus-topology' && !coreRelease) {meta.append(' · ');add(meta,'span',item.sourceEntityId).dataset.userContent='';}
    addAction(card,item);
    if(!item.isRead) {
      const mark=button(card,'Označiť ako prečítané',async()=>{
        mark.disabled=true;
        try {
          await request('/notifications/read',{id:item.id,revision:item.revision});
          if(dialog.open && dialog.contains(mark)) {
            if(dialog.dataset.mode==='history')await refreshView();
            else {item.isRead=true;detail(item,release);}
            await checkBadge();
          }
          else checkBadge();
        } catch(e) {
          mark.disabled=false;
          if(dialog.open && dialog.contains(mark)) {
            errorBox.textContent=e.message;
            mark.focus({preventScroll:true});
          }
        }
      });
    }
    return card;
  }
  function render(scope='active',focusFilter=false) {
    const seq=++generation;
    view.replaceChildren();
    const tabs=add(view,'div');tabs.className='nx-notification-filters';
    for(const [key,text] of [['active','Aktívne'],['resolved','Vyriešené']]) {
      const tab=button(tabs,text,()=>{
        if(scope!==key){document.dispatchEvent(new Event('nexus:navigated'));render(key,true);}
      });
      tab.setAttribute('aria-pressed',String(key===scope));
      if(focusFilter && key===scope)tab.focus({preventScroll:true});
    }
    const stats=add(view,'div'),releasePanel=add(view,'section'),list=add(view,'div');
    releasePanel.hidden=true;
    line(stats,'Aktívne upozornenia','…');line(stats,'Neprečítané aktívne upozornenia','…');
    const [activeCount,unreadCount]=stats.querySelectorAll('strong');
    const empty=add(view,'p','Žiadne upozornenia v tomto zobrazení.');empty.hidden=true;
    let pages=1,requestVersion=0;
    const next=button(view,'Načítať ďalšie',()=>refresh(true));next.hidden=true;
    async function refresh(extend=false) {
      const currentVersion=++requestVersion, wanted=pages+(extend?1:0);
      const current=()=>seq===generation && currentVersion===requestVersion && dialog.open;
      if(extend)next.disabled=true;
      try {
        let cursor=null, first, count=0;
        const items=[];
        do {
          const data=await request('/notifications?scope='+scope+(cursor?'&before='+encodeURIComponent(cursor):''));
          if(!current())return;
          if(!first)first=data;
          items.push(...data.notifications);cursor=data.nextCursor;count++;
        } while(cursor && count<wanted);
        pages=count;paintBadge(first);activeCount.textContent=first.totalCount;unreadCount.textContent=first.unreadCount;
        showReleaseState(releasePanel,first.release,items.some(item=>item.module==='nexus-release' && item.notificationType==='update-available'));
        const existing=new Map([...list.children].map(card=>[card.dataset.id,card]));
        const focused=document.activeElement, focusId=focused?.closest('article')?.dataset.id;
        let anchor=list.firstElementChild, restore=null;
        for(const item of items) {
          let card=existing.get(item.id);
          existing.delete(item.id);
          if(!card || card.dataset.signature!==item.revision+':'+item.isRead) {
            const fresh=row(document.createDocumentFragment(),item,first.release);
            if(card) {if(anchor===card)anchor=fresh;card.replaceWith(fresh);}
            card=fresh;
          }
          if(card!==anchor)list.insertBefore(card,anchor);
          anchor=card.nextElementSibling;
          if(item.id===focusId)restore=card;
        }
        for(const card of existing.values())card.remove();
        if(focusId && document.activeElement!==focused) (focused.isConnected?focused:restore || closeButton).focus({preventScroll:true});
        empty.hidden=items.length>0;next.hidden=!cursor;
        if(next.hidden && document.activeElement===next)closeButton.focus({preventScroll:true});
      } catch(e) {if(current())errorBox.textContent=e.message;}
      finally {if(current())next.disabled=false;}
    }
    refreshView=()=>next.disabled?Promise.resolve():refresh();
    refresh();
  }
  const dialog=document.createElement('dialog');
  dialog.className='nx-notification-window nx-notification-panel';
  dialog.setAttribute('aria-labelledby','nx-window-title');
  document.body.append(dialog);
  let returnTo=null;
  function closeViews() {
    if(dialog.open)dialog.close();
    dismiss(true);
  }
  dialog.addEventListener('close',()=>{
    ++generation;
    if(returnTo?.isConnected)returnTo.focus({preventScroll:true});
    returnTo=null;
  });
  function windowView(title,mode) {
    if(!dialog.open){
      returnTo=previousFocus?.isConnected && previousFocus!==document.body?previousFocus:bell;
      dismiss(false);
    }
    ++generation;
    dialog.dataset.mode=mode;dialog.replaceChildren();
    const head=add(dialog,'div');head.className='nx-notification-head';
    add(head,'h2',title).id='nx-window-title';
    closeButton=button(head,'×',()=>dialog.close());
    closeButton.setAttribute('aria-label','Zavrieť upozornenia');
    errorBox=add(dialog,'p');errorBox.setAttribute('role','status');
    view=add(dialog,'div');
    if(!dialog.open)dialog.showModal();
    closeButton.focus({preventScroll:true});
  }
  function historyView() {
    windowView('Všetky upozornenia','history');
    render();
  }
  function detail(item,release) {
    windowView('Detail upozornenia','detail');
    row(view,item,release);
    if(item.createdAt)line(view,'Vytvorené',item.createdAt);
    button(view,'Všetky upozornenia',historyView);
  }
  function preview() {
    const seq=++generation;
    const list=add(view,'div');list.className='nx-preview-list';
    const all=button(view,'Všetky upozornenia',historyView);
    all.className='nx-history-link';
    let signature='',busy=false;
    refreshView=async()=>{
      if(busy)return;
      busy=true;
      try{
        const items=[];let cursor,first;
        do {
          const data=await request('/notifications?scope=active'+(cursor?'&before='+encodeURIComponent(cursor):''));
          if(seq!==generation || !visible)return;
          first??=data;
          items.push(...data.notifications);cursor=data.nextCursor;
        }while(cursor);
        paintBadge(first);errorBox.textContent='';
        const next=JSON.stringify([items,first.release]);
        if(next===signature)return;
        signature=next;
        const focus=document.activeElement, id=focus.closest('article')?.dataset.id;
        const action=focus.tagName;
        list.replaceChildren();
        for(const item of items){
          const card=add(list,'article');card.className='nx-notification-row';card.dataset.id=item.id;
          const name=add(card,'h3',item.title);
          if(!['nexus-release','nexus-migration','nexus-topology'].includes(item.module))name.dataset.userContent='';
          button(card,'Detail',()=>detail(item,first.release));
          addAction(card,item);
          if(id===item.id)card.querySelector(action)?.focus({preventScroll:true});
        }
        if(!items.length)add(list,'p','Žiadne upozornenia v tomto zobrazení.');
        if(id && !focus.isConnected && document.activeElement===document.body)all.focus({preventScroll:true});
      }catch(e){if(seq===generation)errorBox.textContent=e.message;}
      finally{busy=false;}
    };
    refreshView();
  }
  function position() {
    if(!visible)return;
    const rect=bell.getBoundingClientRect(), viewport=window.visualViewport;
    const x=viewport?.offsetLeft || 0,y=viewport?.offsetTop || 0;
    const width=Math.min(viewport?.width || Infinity,document.documentElement.clientWidth);
    const height=viewport?.height || document.documentElement.clientHeight;
    const gutter=Math.min(8,width/12), top=Math.max(y+gutter,rect.bottom+5);
    const panelWidth=Math.max(1,Math.min(450,width-2*gutter));
    const rtl=getComputedStyle(bell).direction==='rtl';
    const left=Math.max(x+gutter,Math.min(rtl?rect.left:rect.right-panelWidth,x+width-panelWidth-gutter));
    // Rects and visualViewport use viewport CSS pixels. A page-level CSS zoom
    // also scales a top-layer element's fixed offsets and physical dimensions.
    const scale=panel.currentCSSZoom || (panel.offsetWidth ? panel.getBoundingClientRect().width/panel.offsetWidth : 1) || 1;
    panel.style.width=(panelWidth/scale)+'px';panel.style.left=(left/scale)+'px';panel.style.top=(top/scale)+'px';
    panel.style.maxHeight=(Math.max(1,Math.min(600,y+height-top-gutter))/scale)+'px';
  }
  function show() {
    clearTimeout(leaveTimer);
    if(visible)return;
    visible=true;previousFocus=document.activeElement;
    panel.hidden=false;if(nativePopover)panel.showPopover();
    bell.setAttribute('aria-expanded','true');position();
    panel.replaceChildren();
    const head=add(panel,'div');head.className='nx-notification-head';
    const title=add(head,'h2','Upozornenia');title.id='nx-notification-title';
    closeButton=button(head,'×',()=>dismiss(true));
    closeButton.setAttribute('aria-label','Zavrieť upozornenia');closeButton.title='Zavrieť upozornenia';
    errorBox=add(panel,'p');errorBox.setAttribute('role','status');errorBox.className='nx-notification-status';
    view=add(panel,'div');view.className='nx-notification-agenda';
    panel.scrollTop=0;preview();
  }
  function pin(keyboard=false) {
    show();
    if(pointerFocus?.isConnected && !inside(pointerFocus))previousFocus=pointerFocus;
    pointerFocus=null;
    if(!pinned)document.dispatchEvent(new Event('nexus:navigated'));
    pinned=true;
    if(keyboard)closeButton.focus({preventScroll:true});
  }
  function dismiss(restore) {
    clearTimeout(hoverTimer);clearTimeout(leaveTimer);
    if(!visible)return;
    const manageFocus=restore && (pinned || inside(document.activeElement));
    visible=false;pinned=false;++generation;
    if(nativePopover && panel.matches(':popover-open'))panel.hidePopover();
    panel.hidden=true;bell.setAttribute('aria-expanded','false');
    if(manageFocus){
      const target=previousFocus?.isConnected && previousFocus!==document.body?previousFocus:bell;
      target.focus({preventScroll:true});
    }
    previousFocus=pointerFocus=null;
  }
  function hoverIn(e) {
    if(e.pointerType!=='mouse' || e.buttons)return;
    clearTimeout(leaveTimer);
    if(visible || bell.closest('header').querySelector('details[open],[data-rd-theme-trigger][aria-expanded=true]') ||
       document.querySelector('dialog:modal'))return;
    clearTimeout(hoverTimer);hoverTimer=setTimeout(show,100);
  }
  function hoverOut(e) {
    if(e.pointerType!=='mouse' || inside(e.relatedTarget))return;
    clearTimeout(hoverTimer);
    if(!pinned)leaveTimer=setTimeout(()=>{if(!pinned && !panel.contains(document.activeElement))dismiss(false);},260);
  }
  function enable() {
    if(!nav.childElementCount)return;
    observer.disconnect();bell.hidden=false;
    bell.addEventListener('pointerenter',hoverIn);bell.addEventListener('pointerleave',hoverOut);
    panel.addEventListener('pointerenter',()=>clearTimeout(leaveTimer));
    panel.addEventListener('pointerleave',hoverOut);
    panel.addEventListener('focusin',()=>{if(visible)pinned=true;});
    panel.addEventListener('pointerdown',()=>{if(visible)pinned=true;});
    bell.addEventListener('pointerdown',()=>{pointerFocus=document.activeElement;});
    bell.addEventListener('click',e=>{if(pinned)dismiss(true);else pin(e.detail===0);});
    bell.addEventListener('keydown',e=>{if(e.key==='ArrowDown'){e.preventDefault();pin(true);}});
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape' && visible) {
        if(pinned || inside(document.activeElement))e.preventDefault();
        dismiss(true);
      }
    });
    document.addEventListener('pointerdown',e=>{if(!inside(e.target))dismiss(false);},true);
    document.addEventListener('focusin',e=>{if(visible && !inside(e.target))dismiss(false);});
    window.addEventListener('resize',position);
    document.addEventListener('scroll',e=>{if(!panel.contains(e.target))position();},true);
    window.visualViewport?.addEventListener('resize',position);
    window.visualViewport?.addEventListener('scroll',position);
    checkBadge();
    refreshTimer=setInterval(()=>{if(!document.hidden) {if(visible || (dialog.open && dialog.dataset.mode==='history'))refreshView();else checkBadge();}},30000);
    window.addEventListener('pagehide',()=>clearInterval(refreshTimer),{once:true});
  }
  const observer=new MutationObserver(enable);
  observer.observe(nav,{childList:true});
  enable();
})();
