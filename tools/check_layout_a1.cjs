// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// A1 layout check: minimal window edges, three independently scrolling boxes,
// one box at a time below 900 px, keyboard focus that follows the shown box, and sign
// out at the end of the header toolbar with a label that meets WCAG 2.1 SC 1.4.13.
// Run with the same Playwright and installed Chrome as test_browser_owner_pair.cjs.
// Every request is answered by the fixture below; no external host is contacted.
// Screenshots are written only when NEXUS_SHOTS names a directory.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=process.env.NEXUS_SHOTS ? path.resolve(process.env.NEXUS_SHOTS) : null;
const origin='https://nexus.invalid';
const text='Syntetický odsek na overenie posúvania boxu. '.repeat(18)+'Koniec.';
const topics=Array.from({length:12},(_,i)=>({title:'Kapitola '+(i+1),guidance:text,kind:'rule',topic_revision:1}));
const message=Array.from({length:30},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
// Enough records to overflow the menu box (level 3 lists the conversations) at every tested size.
const chats=Array.from({length:40},(_,i)=>({id:100+i,kind:'chat',name:'Syntetický rozhovor '+(i+1),detail:'Vlákno.',recipients:[]}));
const recipients=['codex','claude','grok'].map(provider_key=>({provider_key,display_name:provider_key,modes:[]}));
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,
   kind:[{code:'chat',label:'Rozhovory'}],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.',recipients},...chats],l0_providers:recipients,message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:recipients.length,manager_providers:recipients.map(r=>r.provider_key),nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics},'/onboarding':{guide_revision:1,guide:['Príručka manažéra',...Array(6).fill(text)].join('\n\n'),attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const themes=[['svetly','light','light'],['tmavy','dark','light'],['systemovy',null,'dark'],['kontrast','hc','light']];
const widths=[1440,1024,900,899,390];
const height=820;
// Every run has the real second menu level (A2), so --nx-level2-h is never zero. Extra runs make
// that band 48 px taller and use Windows high contrast (forced colors).
const extra=[
  {theme:themes[0],width:1440,level2:48},{theme:themes[0],width:1440,resize:[390,320]},{theme:themes[0],width:899,level2:48},{theme:themes[0],width:390,level2:48},
  {theme:themes[0],width:1440,forced:true},{theme:themes[0],width:390,forced:true}
];
const boxSelector='main > .sidebar, .first-context, .first-conversation';
const boxName={nav:'sidebar',context:'first-context',chat:'first-conversation'};

async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}

// Measures the boxes in the page. Box selectors: menu, context, conversation.
function measure(selector){
  const boxes=[...document.querySelectorAll(selector)];
  const footer=document.querySelector('footer.rd-footer').getBoundingClientRect();
  const header=document.querySelector('header.rd-header');
  const signOut=document.querySelector('#nx-logout');
  const visible=boxes.filter(b=>b.checkVisibility() && b.getBoundingClientRect().height>0);
  const doc=document.scrollingElement;
  return {
    scrollHeight:doc.scrollHeight,innerHeight,innerWidth,
    docScrollWidth:doc.scrollWidth,docClientWidth:doc.clientWidth,
    footerTop:footer.top,
    bandBottom:document.querySelector('#nx-level2')?.getBoundingClientRect().bottom ?? 0,
    bandHeight:document.querySelector('#nx-level2')?.getBoundingClientRect().height ?? 0,
    // Read where it is used: main's height subtracts --nx-level2-h (style.css), so the value main sees counts.
    level2Var:getComputedStyle(document.querySelector('main')).getPropertyValue('--nx-level2-h').trim(),
    mainHeight:document.querySelector('main').getBoundingClientRect().height,
    room:innerHeight-['header.rd-header','#nx-level2','footer.rd-footer'].reduce((sum,sel)=>sum+Math.ceil(document.querySelector(sel)?.getBoundingClientRect().height ?? 0),0),
    boxes:boxes.map(b=>{
      const r=b.getBoundingClientRect(),s=getComputedStyle(b);
      return {name:b.className||b.tagName,left:r.left,right:r.right,top:r.top,bottom:r.bottom,
        overflowY:s.overflowY,visible:visible.includes(b),scrollWidth:b.scrollWidth,clientWidth:b.clientWidth};
    }),
    visibleCount:visible.length,
    headerRight:header.querySelector('.rd-header__inner').getBoundingClientRect().right,
    signOut:signOut?{inHeader:header.contains(signOut),last:signOut.closest('.rd-header__toolbar')?.lastElementChild?.contains(signOut)===true,
      label:signOut.getAttribute('aria-label'),title:signOut.title,visible:signOut.checkVisibility(),
      right:signOut.getBoundingClientRect().right}:null,
    switcher:[...document.querySelectorAll('.nx-box-switch button')].filter(b=>b.checkVisibility()).map(b=>[b.dataset.nxBox,b.getAttribute('aria-pressed')])
  };
}
// Scrolls one box to its end and reports whether it moved while the others and the page stayed.
function scrollOne([selector,name]){
  const boxes=[...document.querySelectorAll(selector)];
  const box=boxes.find(b=>b.classList.contains(name));
  const others=boxes.filter(b=>b!==box).map(b=>b.scrollTop);
  const page=document.scrollingElement.scrollTop;
  box.scrollTop=box.scrollHeight;
  const result={moved:box.scrollTop,overflow:box.scrollHeight-box.clientHeight,
    othersStill:boxes.filter(b=>b!==box).every((b,i)=>b.scrollTop===others[i]),
    pageStill:document.scrollingElement.scrollTop===page && page===0};
  box.scrollTop=0;
  return result;
}
// The sign-out label: its state, place and any visible control it would cover.
function tipState(){
  const tip=document.querySelector('.nx-logout-tip'),button=document.querySelector('#nx-logout');
  const s=getComputedStyle(tip),r=tip.getBoundingClientRect();
  const controls='a[href],button,input,select,textarea,summary,[tabindex]:not([tabindex="-1"])';
  const covered=[...document.querySelectorAll(controls)].filter(e=>e!==button && e.checkVisibility() && !e.contains(tip)).filter(e=>{
    const q=e.getBoundingClientRect();
    return q.width>0 && q.height>0 && q.left<r.right && q.right>r.left && q.top<r.bottom && q.bottom>r.top;
  }).map(e=>e.tagName+(e.id?'#'+e.id:'')+(e.className?'.'+String(e.className).split(' ')[0]:'')+' '+(e.textContent||'').trim().slice(0,20));
  return {shown:s.opacity==='1' && s.display!=='none' && s.visibility!=='hidden',left:r.left,right:r.right,top:r.top,bottom:r.bottom,
    border:s.borderTopStyle,focused:document.activeElement===button,covered};
}
// Where keyboard focus is relative to the shown box and the switcher.
function focusState(){
  const a=document.activeElement,main=document.querySelector('main'),shown=main.dataset.nxBox;
  const box=shown==='nav'?main.querySelector(':scope > .sidebar'):shown==='chat'?document.querySelector('.first-conversation'):document.querySelector('#content');
  return {shown,element:a?(a.tagName+(a.id?'#'+a.id:'')+' '+(a.textContent||'').trim().slice(0,30)):'none',
    ok:Boolean(a && a!==document.body && a.checkVisibility() && (box?.contains(a) || a.closest('.nx-box-switch')))};
}

async function run(browser,{theme:[themeName,stored,scheme],width,level2=0,forced=false,resize=null},failures){
  const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',
    colorScheme:scheme,forcedColors:forced?'active':'none'});
  const label=`${themeName} ${width}${level2?' level2 '+level2:''}${forced?' forced-colors':''}${resize?' resized to '+resize.join('/'):''}`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  // A measurable state that must arrive; a timeout is recorded as a failure.
  const until=async(page,fn,arg,what)=>{
    try{await page.waitForFunction(fn,arg,{timeout:5000});return true;}catch{check(false,what);return false;}
  };
  try{
    const page=await ctx.newPage();
    const errors=[];page.on('pageerror',err=>errors.push(err.message));
    await ctx.route('**/*',async r=>{
      const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
      if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
      const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
      if(/^[\w.-]+$/.test(name)){
        try{return await r.fulfill({body:await fs.readFile(path.join(assets,name)),contentType:mime[path.extname(name)]||'application/octet-stream'});}catch{}
      }
      return r.fulfill({status:404,json:{}});
    });
    const session=crypto.randomBytes(32).toString('base64url');
    await ctx.addInitScript(([s,theme])=>{
      sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');
      if(theme)localStorage.setItem('redimo-theme',theme);else localStorage.removeItem('redimo-theme');
    },[session,stored]);
    await page.goto(origin);
    // Ready: workspace rendered, header and footer measured, sign out shown, fonts loaded.
    await page.waitForFunction(()=>document.querySelector('.first-conversation .first-log article') &&
      document.querySelector('main[data-nx-box]') && document.querySelector('#nx-logout:not([hidden])') &&
      document.documentElement.style.getPropertyValue('--nx-footer-h') && document.fonts.status==='loaded');
    // The band height is published by a ResizeObserver after the workspace first paints.
    await page.waitForFunction(()=>{
      const band=document.querySelector('#nx-level2').getBoundingClientRect();
      return band.height>0 && getComputedStyle(document.querySelector('main')).getPropertyValue('--nx-level2-h').trim()===Math.ceil(band.height)+'px';
    });
    if(level2){
      // The second menu level grows by 48 px; its measured height (--nx-level2-h) follows and the boxes shrink.
      // The value is read on main, which the boxes' height uses, and main itself must be 48 px lower.
      const before=await page.evaluate(()=>({band:document.querySelector('#nx-level2').getBoundingClientRect().height,
        main:document.querySelector('main').getBoundingClientRect().height}));
      await page.evaluate(h=>{document.querySelector('#nx-level2').style.paddingBottom=h+'px';},level2);
      await until(page,h=>getComputedStyle(document.querySelector('main')).getPropertyValue('--nx-level2-h').trim()===h+'px',
        Math.ceil(before.band+level2),'--nx-level2-h seen by main does not follow the taller band');
      const after=await page.evaluate(()=>document.querySelector('main').getBoundingClientRect().height);
      check(Math.abs(before.main-after-level2)<=1,`boxes did not shrink by the ${level2} px the band grew (main ${before.main} -> ${after})`);
    }
    const checkRecipients=async()=>{
      // B2 (a), CEO: the recipients are listed without a disclosure; the available ones are the conversation's.
      await until(page,n=>document.querySelectorAll('.first-composer .nx-manager-chip:not([data-unavailable]) input[type=checkbox]').length===n,
        recipients.length,'synthetic recipients not listed');
    };
    const frames=()=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
    const tipOpacity=(v,what)=>until(page,o=>getComputedStyle(document.querySelector('.nx-logout-tip')).opacity===o,v,what);
    const narrow=width<900;
    const checkLayout=async(s,want)=>{
      check(s.bandHeight>0 && s.level2Var===Math.ceil(s.bandHeight)+'px',`${want}: --nx-level2-h ${s.level2Var} on main for a band of ${s.bandHeight}px`);
      check(Math.abs(s.mainHeight-s.room)<=1,`${want}: boxes ${s.mainHeight}px high, the window leaves ${s.room}px under header, band and footer`);
      check(s.scrollHeight<=s.innerHeight,`${want}: page scrolls (${s.scrollHeight} > ${s.innerHeight})`);
      check(s.docScrollWidth<=s.docClientWidth,`${want}: page overflows horizontally (${s.docScrollWidth} > ${s.docClientWidth})`);
      for(const b of s.boxes.filter(b=>b.visible)){
        check(['auto','scroll'].includes(b.overflowY),`${b.name} overflow-y is ${b.overflowY}`);
        check(b.bottom<=s.footerTop+.5,`${b.name} bottom ${b.bottom} below footer ${s.footerTop}`);
        check(b.scrollWidth<=b.clientWidth,`${b.name} overflows horizontally (${b.scrollWidth} > ${b.clientWidth})`);
        check(b.top>=s.bandBottom-.5,`${b.name} starts at ${b.top}, inside the second menu level (ends ${s.bandBottom})`);
      }
      check(Math.min(...s.boxes.filter(b=>b.visible).map(b=>b.left))<=12,`${want}: first box starts far from the edge`);
      check(s.innerWidth-Math.max(...s.boxes.filter(b=>b.visible).map(b=>b.right))<=12,`${want}: last box ends far from the right edge`);
    };
    // Each shown box overflows and scrolls on its own: the others and the page stay put.
    const checkScroll=async name=>{
      // Exercise the outer conversation box as well as its independently scrolling history.
      // Keep the real three-manager roster. Supply long content only for this scroll measurement.
      const sample=name==='first-conversation'?await page.locator('.first-conversation').evaluateHandle(box=>{
        const section=document.createElement('section');
        for(let i=0;i<30;i++){
          const paragraph=document.createElement('p');
          paragraph.textContent='Syntetický odsek na overenie samostatného posúvania rozhovoru. '.repeat(3);
          section.append(paragraph);
        }
        box.append(section);
        return section;
      }):null;
      let r;
      try{
        if(!await until(page,([sel,n])=>{const b=[...document.querySelectorAll(sel)].find(x=>x.classList.contains(n));
          return b && b.scrollHeight>b.clientHeight+40;},[boxSelector,name],`${name} does not overflow`))return;
        r=await page.evaluate(scrollOne,[boxSelector,name]);
      }finally{
        if(sample){await sample.evaluate(node=>node.remove());await sample.dispose();}
      }
      check(r.moved>0,`${name} did not scroll (scrollTop ${r.moved}, overflow ${r.overflow})`);
      check(r.othersStill,`scrolling ${name} moved another box`);
      check(r.pageStill,`scrolling ${name} moved the page`);
    };
    let m=await page.evaluate(measure,boxSelector);
    if(!narrow){
      check(m.visibleCount===3,`expected 3 visible boxes, got ${m.visibleCount}`);
      check(m.switcher.length===0,'switcher shown at full width');
      await checkRecipients();m=await page.evaluate(measure,boxSelector);
      await checkLayout(m,'all');
      for(const name of Object.values(boxName))await checkScroll(name);
    }else{
      check(m.visibleCount===1,`expected 1 visible box, got ${m.visibleCount}`);
      check(m.switcher.length===3,`switcher shows ${m.switcher.length} buttons`);
      for(const box of ['nav','context','chat']){
        await page.locator(`.nx-box-switch button[data-nx-box="${box}"]`).click();
        await until(page,b=>document.querySelector('main').dataset.nxBox===b,box,`${box}: switch did not apply`);
        if(box==='chat')await checkRecipients();
        const s=await page.evaluate(measure,boxSelector);
        check(s.visibleCount===1,`${box}: ${s.visibleCount} boxes visible`);
        check(s.switcher.filter(([,p])=>p==='true').map(([n])=>n).join()===box,`${box}: aria-pressed ${JSON.stringify(s.switcher)}`);
        check(s.boxes.some(b=>b.visible && b.name.includes(boxName[box])),`${box}: ${boxName[box]} not visible`);
        await checkLayout(s,box);
        await checkScroll(boxName[box]);
        await shot(page,`a1-${themeName}-${width}${level2?'-l2':''}${forced?'-fc':''}-${box}.png`);
      }
      await page.locator('.nx-box-switch button[data-nx-box="chat"]').click();
      m=await page.evaluate(measure,boxSelector);
    }
    const so=m.signOut;
    check(so && so.inHeader && so.last,'sign out is not the last header control');
    check(so && so.visible,'sign out is not visible');
    check(so && so.label==='Odhlásiť','sign out has no accessible name');
    check(so && so.title==='','sign out has a title: a second, native tooltip next to its icon name');
    check(so && so.right<=width,'sign out is outside the window');
    check(m.innerWidth-m.headerRight<=1 && so && width-so.right<=14,'header does not reach the right edge');
    check(await page.locator('.sidebar').getByRole('button',{name:/Odpojiť prehliadač/}).count()===0,'side panel still has Odpojiť prehliadač');
    const signOut=page.getByRole('button',{name:'Odhlásiť',exact:true});
    check(await signOut.count()===1,'sign out is not exposed by role and name');
    const tip=()=>page.evaluate(tipState);
    const tipCheck=(t,what)=>{
      check(t.shown,`${what}: sign-out label hidden`);
      check(t.left>=0 && t.right<=width,`${what}: sign-out label outside the window ${t.left}..${t.right}`);
      check(t.covered.length===0,`${what}: sign-out label covers ${t.covered.join(', ')}`);
      check(t.border!=='none',`${what}: sign-out label has no border`);
    };
    await frames();
    check(!(await tip()).shown,'sign-out label shown without hover or focus');
    // Pointer: hover the icon, move onto the label; the label stays. Escape hides it, leaving restores it.
    const iconBox=await signOut.boundingBox();
    await page.mouse.move(iconBox.x+iconBox.width/2,iconBox.y+iconBox.height/2);
    if(await tipOpacity('1','hover: sign-out label not shown')){
      const t=await tip();tipCheck(t,'hover');
      await page.mouse.move((t.left+t.right)/2,(t.top+t.bottom)/2,{steps:12});
      await frames();
      tipCheck(await tip(),'pointer on label');
      await shot(page,`a1-${themeName}-${width}${level2?'-l2':''}${forced?'-fc':''}-odhlasit.png`);
      await page.keyboard.press('Escape');
      await tipOpacity('0','Escape does not hide the hovered sign-out label');
      // R7 V2c (Stavba acd232d and 0bee3d1, one test): the dismissed label and its bridge take no pointer.
      // elementFromPoint in the middle of the label is not the sign-out item (a synthetic target if nothing
      // lies there), nor is it the label at its bridge; a click there reaches exactly that element, not the
      // item. Default actions are stopped so the fixture stays put. The label stays hidden after the click
      // and while the pointer stays in its area with focus elsewhere; the pointer leaving ends the dismissal.
      const host='.rd-header__toolbar-item--logout';
      const hidden=()=>page.evaluate(h=>getComputedStyle(document.querySelector('.nx-logout-tip')).opacity==='0' &&
        document.querySelector(h).hasAttribute('data-tip-dismissed'),host);
      const dismissedNow=()=>page.evaluate(h=>document.querySelector(h).hasAttribute('data-tip-dismissed'),host);
      const x=(t.left+t.right)/2,y=(t.top+t.bottom)/2;
      const under=await page.evaluate(([h,x,y,by])=>{
        const item=document.querySelector(h),tip=item.querySelector('.nx-logout-tip');
        const name=el=>el?el.tagName+(el.id?'#'+el.id:'')+(typeof el.className==='string'&&el.className?'.'+el.className.split(' ')[0]:''):'none';
        const bridge=document.elementFromPoint(x,by);
        let el=document.elementFromPoint(x,y),synthetic=false;
        if(!el){el=document.createElement('div');el.id='nx-synthetic-target';synthetic=true;
          el.style.cssText=`position:fixed;left:${x-4}px;top:${y-4}px;width:8px;height:8px;z-index:1`;document.body.append(el);
          el=document.elementFromPoint(x,y)||el;}
        const stop=ev=>{ev.preventDefault();ev.stopImmediatePropagation();};
        window.__nxUnder={hit:el,got:null};
        for(const type of ['pointerdown','mousedown','pointerup','mouseup'])addEventListener(type,stop,{capture:true,once:true});
        addEventListener('click',ev=>{window.__nxUnder.got=ev.target;stop(ev);},{capture:true,once:true});
        return {inItem:item.contains(el),inTip:tip.contains(el),bridgeInTip:!!bridge && tip.contains(bridge),synthetic,what:name(el),bridge:name(bridge)};
      },[host,x,y,t.top-1]);
      check(!under.inItem && !under.inTip,`Escape: the hidden sign-out label still catches the pointer (${under.what})`);
      check(!under.bridgeInTip,`Escape: the bridge of the hidden sign-out label still catches the pointer (${under.bridge})`);
      await page.mouse.click(x,y);
      await frames();
      const reached=await page.evaluate(h=>{const u=window.__nxUnder,item=document.querySelector(h);
        document.querySelector('#nx-synthetic-target')?.remove();delete window.__nxUnder;
        return {ok:!!u.got && u.got===u.hit && !item.contains(u.got),what:u.got?u.got.tagName+(u.got.id?'#'+u.got.id:''):'none'};},host);
      check(reached.ok,`Escape: a click on the hidden sign-out label did not reach the element under it (${under.what}, got ${reached.what})`);
      await frames();await page.waitForTimeout(80);
      check(!(await tip()).shown && await hidden(),'Escape: the sign-out label came back after the click under it');
      await page.evaluate(h=>{if(document.querySelector(h).contains(document.activeElement))document.activeElement.blur();},host);
      await page.mouse.move(x+2,y+1);
      await frames();await page.waitForTimeout(60);
      check(await hidden(),'dismissed: sign-out label came back with the pointer in its area and focus outside');
      await page.mouse.move(width/2,height/2,{steps:4});
      await until(page,h=>!document.querySelector(h).hasAttribute('data-tip-dismissed'),host,
        'dismissed: dismissal not cleared after the pointer left with focus outside');
      // Leaving the window (pointerout with no relatedTarget) forgets the pointer position: with focus
      // elsewhere it ends the dismissal; with focus on sign out it waits for focus to leave. A pointerout
      // inside the page (a relatedTarget) does not end it.
      const leaveWindow=related=>page.evaluate(([h,related])=>document.querySelector(h).querySelector('#nx-logout').dispatchEvent(
        new PointerEvent('pointerout',{bubbles:true,composed:true,pointerType:'mouse',relatedTarget:related?document.body:null})),[host,related]);
      for(const focused of [false,true]){
        await page.mouse.move(iconBox.x+iconBox.width/2,iconBox.y+iconBox.height/2);
        await tipOpacity('1',`window exit${focused?' with focus':''}: sign-out label not shown on hover`);
        if(focused)await signOut.focus();
        await page.keyboard.press('Escape');
        await tipOpacity('0',`window exit${focused?' with focus':''}: Escape does not hide the sign-out label`);
        await leaveWindow(true);
        await frames();
        check(await dismissedNow(),`window exit${focused?' with focus':''}: a pointerout inside the page ended the dismissal`);
        await leaveWindow(false);
        await frames();
        if(focused){
          check(await dismissedNow(),'window exit with focus: leaving the window ended the dismissal while sign out has focus');
          await signOut.evaluate(b=>b.blur());
        }
        await until(page,h=>!document.querySelector(h).hasAttribute('data-tip-dismissed'),host,
          `window exit${focused?' with focus':''}: dismissal not cleared after the pointer left the window${focused?' and focus left':''}`);
      }
      await page.mouse.move(width/2,height/2);
      await tipOpacity('0','label stays after the pointer left');
      await page.mouse.move(iconBox.x+iconBox.width/2,iconBox.y+iconBox.height/2);
      await tipOpacity('1','label not restored after the pointer returned');
      await page.mouse.move(width/2,height/2);
      await tipOpacity('0','label stays after the pointer left');
    }
    // Keyboard: reach the control with Tab so :focus-visible applies as for a real user.
    await page.locator('[data-rd-theme-trigger]').focus();await page.keyboard.press('Tab');
    check(await signOut.evaluate(b=>document.activeElement===b),'Tab after the theme control does not reach sign out');
    if(await tipOpacity('1','focus: sign-out label not shown')){
      tipCheck(await tip(),'focus');
      const outline=await signOut.evaluate(b=>getComputedStyle(b).outlineStyle);
      check(outline!=='none',`sign out has no focus outline (${outline})`);
      await page.keyboard.press('Escape');
      await tipOpacity('0','Escape does not hide the focused sign-out label');
      check((await tip()).focused,'Escape moved focus away from sign out');
      await page.keyboard.press('Shift+Tab');await page.keyboard.press('Tab');
      await tipOpacity('1','label not restored after focus returned');
    }
    // Focus and pointer together (R7, WCAG 1.4.13): after Escape a pointerleave while the button
    // keeps focus, or a blur while the pointer is on the item, must not bring the label back.
    if(width===1440 || width===390){
      const dismissed=()=>page.evaluate(()=>{const t=document.querySelector('.nx-logout-tip');
        return {hidden:getComputedStyle(t).opacity==='0',focused:document.activeElement===document.querySelector('#nx-logout')};});
      const stays=async what=>{await frames();await page.waitForTimeout(80);await frames();
        const d=await dismissed();check(d.hidden,`${what}: dismissed sign-out label came back`);check(d.focused,`${what}: focus left sign out`);};
      await page.mouse.move(width/2,height/2);
      await page.locator('[data-rd-theme-trigger]').focus();await page.keyboard.press('Tab');
      if(await tipOpacity('1','combined: focused sign-out label not shown')){
        const t=await tip();
        const cx=(t.left+t.right)/2,cy=(t.top+t.bottom)/2;
        await page.mouse.move(cx,cy,{steps:6});
        await tipOpacity('1','combined: label not shown under the pointer');
        await page.keyboard.press('Escape');
        await tipOpacity('0','combined: Escape does not hide the label');
        await stays('combined Escape');
        await page.mouse.move(cx+2,cy+1);
        await stays('combined small move on the label');
        await page.locator('.rd-header__toolbar-item--logout').evaluate(e=>e.dispatchEvent(new PointerEvent('pointerleave')));
        await stays('combined pointerleave with focus');
        await page.mouse.move(width/2,height/2);
        await stays('combined pointer left, focus kept');
        await page.mouse.move(iconBox.x+iconBox.width/2,iconBox.y+iconBox.height/2);
        await stays('combined pointer back, focus kept');
        // Blur while pointed at keeps the dismissal; leaving with neither focus nor pointer restores it.
        await page.keyboard.press('Tab');
        await frames();
        check(await page.evaluate(()=>getComputedStyle(document.querySelector('.nx-logout-tip')).opacity==='0'),
          'combined blur while pointed at: dismissed label came back');
        await page.mouse.move(width/2,height/2);
        await until(page,()=>!document.querySelector('.rd-header__toolbar-item--logout').hasAttribute('data-tip-dismissed'),null,
          'combined: dismissal not cleared after focus and pointer left');
        await page.mouse.move(iconBox.x+iconBox.width/2,iconBox.y+iconBox.height/2);
        await tipOpacity('1','combined: label not restored when pointed at again');
        await page.mouse.move(width/2,height/2);
        await tipOpacity('0','combined: label stays after the pointer left');
        await page.keyboard.press('Shift+Tab');
        check(await signOut.evaluate(b=>document.activeElement===b),'combined: Shift+Tab does not return to sign out');
        await tipOpacity('1','combined: label not restored when focused again');
      }
    }
    // Below 900 px keyboard focus follows the box a switch shows (menu entry, search Enter, conversation shortcut).
    if(narrow && !level2 && !forced && themeName==='svetly'){
      const focusOk=async what=>{
        if(!await until(page,()=>{const a=document.activeElement;return a && a!==document.body && a.checkVisibility();},null,`${what}: focus is not on a visible element`))return;
        const f=await page.evaluate(focusState);
        check(f.ok,`${what}: focus ${f.element} is outside the shown ${f.shown} box and the switcher`);
      };
      const pressOn=async(locator,key='Enter')=>{await locator.focus();await page.keyboard.press(key);};
      await pressOn(page.locator('.nx-box-switch button[data-nx-box="context"]'));
      await until(page,()=>document.querySelector('main').dataset.nxBox==='context',null,'keyboard: Obsah did not show the context box');
      await pressOn(page.locator('.first-jump'));
      await until(page,()=>document.querySelector('main').dataset.nxBox==='chat',null,'keyboard: Prejsť na rozhovor did not show the conversation');
      await focusOk('Prejsť na rozhovor');
      await pressOn(page.locator('.nx-box-switch button[data-nx-box="nav"]'));
      await pressOn(page.locator('#nav').getByRole('link',{name:'Syntetický rozhovor 3',exact:true}));
      await until(page,()=>document.querySelector('main').dataset.nxBox==='context',null,'keyboard: menu entry did not show the context box');
      await focusOk('menu entry');
      await pressOn(page.locator('.nx-box-switch button[data-nx-box="nav"]'));
      // B2b-2: the record search is under the header lens; Enter on the lens opens it with focus in the field.
      await pressOn(page.locator('#nx-search-trigger'));
      await until(page,()=>document.activeElement?.id==='search',null,'keyboard: the lens did not focus the search field');
      await page.keyboard.type('Prvý');
      await until(page,()=>document.querySelectorAll('#nav a[data-nx-record]').length===1,null,'search does not filter the menu records');
      await page.keyboard.press('Enter');
      await until(page,()=>document.querySelector('main').dataset.nxBox==='context',null,'keyboard: search Enter did not show the context box');
      await focusOk('search Enter');
      await shot(page,`a1-${themeName}-${width}-fokus.png`);
    }
    // The window narrows while open: the band wraps into more rows, --nx-level2-h follows on main and the
    // boxes shrink by the band's real height; the page scrolls in neither direction.
    const wide=await page.evaluate(()=>document.querySelector('#nx-level2').getBoundingClientRect().height);
    for(const w of resize||[]){
      await page.setViewportSize({width:w,height});
      await until(page,w=>innerWidth===w && getComputedStyle(document.querySelector('main')).getPropertyValue('--nx-level2-h').trim()===
        Math.ceil(document.querySelector('#nx-level2').getBoundingClientRect().height)+'px',w,`${w}: --nx-level2-h does not follow the band after the resize`);
      await frames();
      const s=await page.evaluate(measure,boxSelector);
      if(w===320)check(s.bandHeight>wide,`${w}: band did not grow when wrapped (${wide} -> ${s.bandHeight})`);
      await checkLayout(s,`resized to ${w}`);
      await shot(page,`a1-${themeName}-${width}-na-${w}.png`);
    }
    await shot(page,`a1-${themeName}-${width}${level2?'-l2':''}${forced?'-fc':''}.png`);
    check(!errors.length,'page errors: '+errors.join(' | '));
    return {label,boxes:m.boxes.map(b=>[b.name.split(' ')[0],Math.round(b.left),Math.round(b.right),Math.round(b.top),Math.round(b.bottom),b.overflowY]),footerTop:Math.round(m.footerTop)};
  }finally{await ctx.close();}
}
(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  const runs=[...themes.flatMap(theme=>widths.map(width=>({theme,width}))),...extra];
  try{
    for(const options of runs)console.log(JSON.stringify(await run(browser,options,failures)));
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} layout checks`);process.exitCode=1;}
  else console.log(`PASS A1 layout: ${themes.length} themes x ${widths.join('/')} px, level2 48 px (boxes shrink with it), resize 1440->390->320 with a wrapped band, forced colors; ${runs.length} runs, screenshots ${shots?'in '+shots:'not written (NEXUS_SHOTS unset)'}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
