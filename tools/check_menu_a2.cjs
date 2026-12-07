// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// A2 menu check: exactly three menu levels (header, band under the header, left box),
// icon items with accessible names, addresses with aria-current, roving arrows in level 2,
// a page that does not scroll from 900 px and the open item's name below 900 px and on touch.
// A2b: level 3 lists the records themselves (groups by kind, search filters them, a record
// has its address and aria-current), icon names meet WCAG 2.1 SC 1.4.13 (they stay under the
// pointer, Escape hides them with focus kept, they cover no control) and below 900 px focus
// follows a record chosen in the menu into the shown box.
// A2d: level 2 has the twelve items of G.22 (icons only, names on hover and focus), the kinds
// skill, rule, guide, source, quality and security have their own places, a kind without a place
// stays under Prehľad, Prehľad shows one tile per level-2 item with its count and link, Domov (#/)
// and Prehľad (#/nexus/prehlad) have their own addresses and aria-current, and at 390 px the band
// wraps inside the window (it never scrolls sideways) with every item whole and reachable by keyboard.
// Run with the same Playwright and installed Chrome as check_layout_a1.cjs.
// Every request is answered by the fixture below; no external host is contacted.
// Screenshots are written only when NEXUS_SHOTS names a directory.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=process.env.NEXUS_SHOTS ? path.resolve(process.env.NEXUS_SHOTS) : null;
const shot=(page,name)=>shots ? page.screenshot({path:path.join(shots,name)}) : null;
const origin='https://nexus.invalid';
const text='Syntetický odsek na overenie menu. '.repeat(10);
const message=Array.from({length:6},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
// Records: enough conversations to overflow the left box, two tasks, two projects, one record of
// each kind placed in A2d and a kind without a place (event), which stays a group under Prehľad.
const chats=Array.from({length:30},(_,i)=>({id:100+i,kind:'chat',name:'Syntetický rozhovor '+(i+1),detail:'Vlákno '+(i+1)+'.',recipients:[]}));
const records=[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.'},
  {id:38,kind:'chat',name:'Syntetický projekt',detail:'Projektové vlákno.',project:true,recipients:[]},
  ...chats,
  {id:60,kind:'task',name:'Úloha zálohovanie',detail:'Syntetická úloha.'},{id:61,kind:'task',name:'Úloha kontrola',detail:'Syntetická úloha.'},
  {id:70,kind:'project',name:'Projekt Alfa',detail:'Syntetický projekt.'},{id:71,kind:'project',name:'Projekt Beta',detail:'Syntetický projekt.'},
  {id:80,kind:'rule',name:'Syntetické pravidlo',detail:'Syntetický text.'},
  {id:81,kind:'skill',name:'Syntetická schopnosť',detail:'Syntetický text.'},
  {id:82,kind:'guide',name:'Syntetický návod',detail:'Syntetický text.'},{id:83,kind:'guide',name:'Syntetická znalosť',detail:'Syntetický text.'},
  {id:84,kind:'source',name:'Syntetický zdroj',detail:'Syntetický text.'},
  {id:85,kind:'quality',name:'Syntetická kontrola kvality',detail:'Syntetický text.'},
  {id:86,kind:'security',name:'Syntetické bezpečnostné opatrenie',detail:'Syntetický text.'},
  {id:87,kind:'event',name:'Syntetická udalosť',detail:'Syntetický text.'}];
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,
   kind:[{code:'chat',label:'Rozhovory'},{code:'task',label:'Úlohy'},{code:'project',label:'Projekty'},{code:'rule',label:'DNA Redimo.sk'},
     {code:'skill',label:'Schopnosti a nástroje'},{code:'guide',label:'Návody a znalosti'},{code:'source',label:'Zdroje indexu'},
     {code:'quality',label:'Kvalita a súlad'},{code:'security',label:'Bezpečnosť'},{code:'event',label:'Syntetický druh'}],
   item:records,l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:['Príručka manažéra',text].join('\n\n'),attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false},'/bootstrap-access':{open:true,verified_device:false},
 '/vector-documents':{approved:0}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const themes=[['svetly','light','light'],['tmavy','dark','dark'],['kontrast','hc','light']];
const widths=[1440,1024,390];
const height=820;
// G.22, in this order.
const level2=[['prehlad','Prehľad'],['rozhovory','Rozhovory a úlohy'],['organizacia','Organizácia'],['zariadenia','Zariadenia'],
  ['projekty','Projekty'],['schopnosti','Schopnosti'],['limity','Limity a platby'],['pamat','Pamäť a znalosti'],
  ['zasady','Zásady a pravidlá'],['kvalita','Kvalita a súlad'],['bezpecnost','Bezpečnosť'],['prevadzka','Prevádzka']];
// The tiles of Prehľad from the fixture: [level 2, count label, count]; Organizácia, Zariadenia,
// Limity a platby and Prevádzka have no kind of record in the fixture, so they count their entries.
// Decision of the owner (A2d): Prehľad has 11 tiles, one per band item except Prehľad itself, since a
// Prehľad tile on Prehľad would link to the page it is on. The check compares the tiles with the band
// read from the page (12 - 1 = 11): the same items, names and links in the order of the band.
const tiles=[['rozhovory','Počet záznamov',34],['organizacia','Počet položiek',2],['zariadenia','Počet položiek',2],
  ['projekty','Počet záznamov',3],['schopnosti','Počet záznamov',1],['limity','Počet položiek',1],['pamat','Počet záznamov',3],
  ['zasady','Počet záznamov',1],['kvalita','Počet záznamov',1],['bezpecnost','Počet záznamov',1],['prevadzka','Počet položiek',3]];

// Relative luminance contrast of two computed CSS colours (rgb/rgba; alpha over the second colour).
function contrastIn(fg,bg){
  const parse=c=>{const m=c.match(/[\d.]+/g).map(Number);return m.length>3?m:[...m,1];};
  const lum=([r,g,b])=>{const f=v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4;};return .2126*f(r)+.7152*f(g)+.0722*f(b);};
  const [b0,b1,b2]=parse(bg),[f0,f1,f2,fa]=parse(fg);
  const mixed=[f0*fa+b0*(1-fa),f1*fa+b1*(1-fa),f2*fa+b2*(1-fa)];
  const a=lum(mixed),b=lum([b0,b1,b2]);
  return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
}
async function context(browser,[,stored,scheme],width,extra={},answers=data){
  const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',colorScheme:scheme,...extra});
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
    if(Object.hasOwn(answers,u.pathname))return r.fulfill({json:answers[u.pathname]});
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
  return ctx;
}
// Ready: the menu is painted (Domov marks only level 1), the band is measured, fonts are loaded and two frames have passed.
const frames=page=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
async function settled(page){
  await page.waitForFunction(()=>(location.hash==='#/' ? document.querySelector('.nx-level1 a[href="#/"][aria-current="location"]') &&
      document.querySelector('#content .nx-tiles') : document.querySelector('#nx-level2 a[aria-current="location"]') &&
    document.querySelector('#nav a[aria-current="page"]')) && document.fonts.status==='loaded' &&
    document.documentElement.style.getPropertyValue('--nx-level2-h'));
  await frames(page);
}
async function open(page,hash=''){
  await page.goto(origin+'/'+hash);
  await settled(page);
}
const state=page=>page.evaluate(()=>({
  hash:location.hash,
  level1:[...document.querySelectorAll('.nx-level1 a[aria-current]')].map(a=>[a.getAttribute('aria-label'),a.getAttribute('aria-current')]),
  level2:[...document.querySelectorAll('#nx-level2 a[aria-current]')].map(a=>[a.dataset.nxLevel2,a.getAttribute('aria-current')]),
  level3:[...document.querySelectorAll('#nav a[aria-current]')].map(a=>[a.dataset.nxLevel3,a.getAttribute('aria-current')]),
  heading:document.querySelector('#content h1')?.textContent.trim()
}));
async function run(browser,theme,width,failures){
  const [themeName]=theme,label=`${themeName} ${width}`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const ctx=await context(browser,theme,width);
  try{
    const page=await ctx.newPage();
    const errors=[];page.on('pageerror',err=>errors.push(err.message));
    await open(page);
    // Exactly three menu levels, each a labelled nav; level 3 holds no nested navigation.
    const structure=await page.evaluate(()=>{
      const navs=[...document.querySelectorAll('nav[data-nx-menu-level]')];
      const level3=document.querySelector('nav[data-nx-menu-level="3"]');
      return {levels:navs.map(n=>n.dataset.nxMenuLevel),labels:navs.map(n=>n.getAttribute('aria-label')||''),
        visible:navs.map(n=>n.checkVisibility()),
        headerNavs:[...document.querySelectorAll('header nav')].length,
        nested:level3.querySelectorAll('nav,details,[aria-expanded],ul ul').length,
        level1:[...document.querySelectorAll('nav[data-nx-menu-level="1"] a')].map(a=>a.getAttribute('aria-label')),
        level2:[...document.querySelectorAll('#nx-level2 a')].map(a=>[a.dataset.nxLevel2,a.getAttribute('aria-label')]),
        named:[...document.querySelectorAll('nav[data-nx-menu-level="1"] a,#nx-level2 a,#nx-search-trigger')].every(a=>(a.getAttribute('aria-label')||'').trim().length>1),
        icons:[...document.querySelectorAll('nav[data-nx-menu-level="1"] a,#nx-level2 a,#nx-search-trigger')].every(a=>a.querySelector('svg path,svg circle,svg rect')),
        toolbar:[...document.querySelector('.rd-header__toolbar').children].map(c=>c.querySelector('button,summary')?.getAttribute('aria-label')||c.className)};
    });
    check(structure.levels.join()==='1,2,3',`menu levels ${structure.levels}`);
    check(structure.labels.every(Boolean),'a menu level has no aria-label');
    check(structure.visible.every(Boolean)||width<900,'a menu level is hidden');
    check(structure.headerNavs===1,`header has ${structure.headerNavs} nav elements`);
    check(structure.nested===0,'level 3 contains nested navigation');
    check(structure.level1.join()==='Domov,Nexus',`level 1 ${structure.level1}`);
    check(JSON.stringify(structure.level2)===JSON.stringify(level2),`level 2 ${JSON.stringify(structure.level2)}`);
    check(structure.named,'a level 1 or 2 item has no accessible name');
    check(structure.icons,'a level 1 or 2 item has no icon');
    check(/Hľadať/.test(structure.toolbar[0]) && /Upozornenia/.test(structure.toolbar[1]) && /locale/.test(structure.toolbar[2]) &&
      /theme/.test(structure.toolbar[3]) && /Odhlásiť/.test(structure.toolbar[4]),`toolbar order ${structure.toolbar}`);
    for(const [slug,name] of level2)check(await page.getByRole('link',{name,exact:true}).and(page.locator('#nx-level2 a')).count()===1,`no link named ${name}`);
    // Landing: the first conversation under Rozhovory a úlohy.
    let s=await state(page);
    check(s.hash==='#/nexus/rozhovory/37',`landing address ${s.hash}`);
    check(JSON.stringify(s.level2)==='[["rozhovory","location"]]',`landing level 2 ${JSON.stringify(s.level2)}`);
    check(JSON.stringify(s.level3)==='[["rozhovory","page"]]',`landing level 3 ${JSON.stringify(s.level3)}`);
    // Clicking each level-2 item marks it and its first entry.
    const first={prehlad:'agenda',rozhovory:'rozhovory',organizacia:'organizacia',zariadenia:'kluce',projekty:'projekty',schopnosti:'schopnosti',
      limity:'kalendar',pamat:'navody',zasady:'pravidla',kvalita:'kvalita',bezpecnost:'bezpecnost',prevadzka:'instalacia'};
    if(width<900)await page.locator('.nx-box-switch button[data-nx-box="nav"]').click();
    for(const [slug] of level2){
      await page.locator(`#nx-level2 a[data-nx-level2="${slug}"]`).click();
      await page.waitForFunction(slug=>document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2===slug,slug);
      s=await state(page);
      check(JSON.stringify(s.level2)===JSON.stringify([[slug,'location']]),`${slug}: level 2 ${JSON.stringify(s.level2)}`);
      check(JSON.stringify(s.level3)===JSON.stringify([[first[slug],'page']]),`${slug}: level 3 ${JSON.stringify(s.level3)}`);
      check(slug==='prehlad' ? s.hash==='#/nexus/prehlad' : s.hash.startsWith('#/nexus/'+slug),`${slug}: address ${s.hash}`);
      if(width>=900){
        const scroll=await page.evaluate(()=>document.scrollingElement.scrollHeight-innerHeight);
        check(scroll<=0,`${slug}: page scrolls by ${scroll}px`);
      }
    }
    // A level-3 click: Agenti under Organizácia.
    await page.locator('#nx-level2 a[data-nx-level2="organizacia"]').click();
    if(width<900)await page.locator('.nx-box-switch button[data-nx-box="nav"]').click();
    await page.locator('#nav a[data-nx-level3="agenti"]').click();
    await page.waitForFunction(()=>location.hash==='#/nexus/organizacia/agenti' && document.querySelector('#nav a[data-nx-level3="agenti"][aria-current="page"]'));
    s=await state(page);
    check(JSON.stringify(s.level3)==='[["agenti","page"]]',`agenti: level 3 ${JSON.stringify(s.level3)}`);
    // Back returns to the previous entry.
    await page.goBack();await page.waitForFunction(()=>location.hash!=='#/nexus/organizacia/agenti');
    s=await state(page);
    check(s.hash==='#/nexus/organizacia/organizacia' && JSON.stringify(s.level3)==='[["organizacia","page"]]',`back: ${JSON.stringify(s)}`);
    // Opening an address (new load and reload) opens the right items.
    for(const [hash,l2,l3,heading] of [['#/nexus/prevadzka/zdroj','prevadzka','zdroj','Zdroj tejto verzie'],
      ['#/nexus/projekty/38','projekty','projekty','Syntetický projekt'],['#/nexus/zariadenia/pristup','zariadenia','pristup','Prístup z tohto zariadenia'],
      ['#/nexus/neznama','rozhovory','rozhovory','Prvý rozhovor']]){
      await open(page,hash);
      if(hash==='#/nexus/prevadzka/zdroj'){await page.reload();await settled(page);}
      s=await state(page);
      check(JSON.stringify(s.level2)===JSON.stringify([[l2,'location']]) && JSON.stringify(s.level3)===JSON.stringify([[l3,'page']]),
        `address ${hash}: ${JSON.stringify(s)}`);
      if(heading)check(s.heading===heading,`address ${hash}: heading ${s.heading}`);
    }
    // Roving tabindex and arrows in level 2.
    await open(page,'#/nexus/projekty');
    const stops=await page.evaluate(()=>[...document.querySelectorAll('#nx-level2 a')].map(a=>a.tabIndex));
    check(stops.filter(t=>t===0).length===1 && stops[4]===0,`level 2 tab stops ${stops}`);
    const focused=()=>page.evaluate(()=>document.activeElement?.dataset.nxLevel2);
    await page.locator('#nx-level2 a[data-nx-level2="projekty"]').focus();
    await page.keyboard.press('ArrowRight');check(await focused()==='schopnosti','ArrowRight does not move to Schopnosti');
    await page.keyboard.press('ArrowLeft');await page.keyboard.press('ArrowLeft');check(await focused()==='zariadenia','ArrowLeft does not move back');
    await page.keyboard.press('End');check(await focused()==='prevadzka','End does not reach Prevádzka');
    await page.keyboard.press('ArrowRight');check(await focused()==='prehlad','ArrowRight does not wrap to Prehľad');
    await page.keyboard.press('Home');await page.keyboard.press('ArrowLeft');check(await focused()==='prevadzka','ArrowLeft does not wrap to Prevádzka');
    await page.keyboard.press('Enter');
    await page.waitForFunction(()=>location.hash.startsWith('#/nexus/prevadzka'));
    await page.locator('#nx-level2 a[data-nx-level2="limity"]').focus();await page.keyboard.press(' ');
    await page.waitForFunction(()=>location.hash==='#/nexus/limity');
    // Focus is visible and the order is level 1, level 2, left box.
    const outline=await page.locator('#nx-level2 a[data-nx-level2="limity"]').evaluate(a=>getComputedStyle(a).outlineStyle);
    check(outline!=='none',`level 2 focus outline ${outline}`);
    await page.locator('#nx-logout').focus();await page.keyboard.press('Tab');
    check(await focused()==='limity','Tab after sign out does not reach the open level 2 item');
    if(width>=900){
      await page.keyboard.press('Tab');
      // B1: the left box starts with its fold grip, then its list (B2b-2: the record search is under the header lens).
      check(await page.evaluate(()=>document.activeElement?.matches('main > #nx-sidebar-toggle.nx-terminal-icon')),'Tab after level 2 does not reach the left box');
      await page.keyboard.press('Tab');
      check(await page.evaluate(()=>!!document.activeElement?.closest('#nav')),'Tab after the fold grip does not reach the left-box list');
      check(await page.evaluate(()=>!document.querySelector('aside.sidebar input, aside.sidebar label')),'the left box still has a search field');
    }
    await page.locator('.nx-level1 a[aria-label="Domov"]').focus();await page.keyboard.press('Tab');
    check(await page.evaluate(()=>document.activeElement?.getAttribute('aria-label'))==='Nexus','Tab after Domov does not reach Nexus');
    // Search icon opens the record search under it (rd-header-search) and focuses the field.
    await page.locator('#nx-search-trigger').click();
    check(await page.evaluate(()=>document.activeElement?.id==='search' && !!document.activeElement.closest('header rd-header-search') &&
      document.querySelector('#nx-search-trigger').getAttribute('aria-expanded')==='true'),'search icon does not open and focus the search field under it');
    await page.keyboard.press('Escape');
    // Contrast of the open item in levels 2 and 3 (icon 3:1, caption text 4.5:1 when shown).
    const colours=await page.evaluate(()=>{
      const l2=document.querySelector('#nx-level2 a[aria-current]'),c2=getComputedStyle(l2);
      const l3=document.querySelector('#nav a[aria-current]'),c3=getComputedStyle(l3);
      const sheet=getComputedStyle(document.body).backgroundColor;
      return {fg:c2.color,bg:c2.backgroundColor,bar:c3.borderTopColor,face:sheet,text3:c3.color};
    });
    const ratio=contrastIn(colours.fg,colours.bg);
    check(ratio>=4.5,`level 2 open item contrast ${ratio.toFixed(2)} (${colours.fg} on ${colours.bg})`);
    const ratioBar=contrastIn(colours.bar,colours.face);
    check(ratioBar>=3,`level 3 open marker contrast ${ratioBar.toFixed(2)} (${colours.bar} on ${colours.face})`);
    // Captions: level 2 shows only icons (G.22), names on hover; below 900 px the open level-1 agenda keeps its name.
    if(width>=900){
      const target=page.locator('#nx-level2 a[data-nx-level2="zariadenia"]');
      await page.mouse.move(0,0);
      check(await target.locator('.nx-menu-caption').evaluate(c=>getComputedStyle(c).opacity)==='0','caption shown without hover');
      await target.hover();
      check(await page.waitForFunction(t=>getComputedStyle(t).opacity==='1',await target.locator('.nx-menu-caption').elementHandle(),{timeout:5000}).then(()=>true,()=>false),'caption hidden on hover');
      await page.mouse.move(0,0);
    }else{
      await page.mouse.move(0,height-1);await page.evaluate(()=>document.activeElement?.blur());
      const shown=await page.evaluate(()=>[...document.querySelectorAll('.nx-level1 a[aria-current] .nx-menu-caption')]
        .map(c=>{const r=c.getBoundingClientRect(),st=getComputedStyle(c);return st.opacity==='1' && r.width>8 && r.right<=innerWidth && r.left>=0;}));
      check(shown.length===1 && shown.every(Boolean),`open agenda name not visible below 900 px ${shown}`);
      const band=await page.evaluate(()=>getComputedStyle(document.querySelector('#nx-level2 a[aria-current] .nx-menu-caption')).opacity);
      check(band==='0',`open level 2 item shows its name without hover or focus (opacity ${band})`);
    }
    const header=await page.evaluate(()=>[...document.querySelectorAll('header .rd-header__inner a, header .rd-header__inner button, header .rd-header__inner summary')]
      .filter(e=>e.checkVisibility()).map(e=>e.getBoundingClientRect()).every(r=>r.right<=innerWidth+.5 && r.left>=-.5));
    check(header,'a header control is outside the window');
    const band=await page.evaluate(()=>{const r=document.querySelector('#nx-level2').getBoundingClientRect();
      return {h:r.height,var:getComputedStyle(document.documentElement).getPropertyValue('--nx-level2-h').trim()};});
    check(band.var===Math.ceil(band.h)+'px',`--nx-level2-h ${band.var} for a band of ${band.h}px`);
    await open(page,'#/nexus/rozhovory/37');
    await shot(page,`a2-${themeName}-${width}.png`);
    if(width<900){
      await page.locator('.nx-box-switch button[data-nx-box="nav"]').click();
      await shot(page,`a2-${themeName}-${width}-menu.png`);
    }
    await open(page,'#/nexus/organizacia/agenti');
    await shot(page,`a2-${themeName}-${width}-organizacia.png`);
    await levelThree(page,themeName,width,check);
    await homeAndOverview(page,themeName,width,check);
    await band390(page,themeName,width,check);
    await iconNames(page,themeName,width,check);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
}
// Windows high contrast (forced colors) at 1440 and 390 px: the icon names, Escape and the dismissed area.
async function forced(browser,failures){
  for(const width of [1440,390]){
    const check=(ok,what)=>{if(!ok)failures.push(`svetly ${width} forced-colors: ${what}`);};
    const ctx=await context(browser,themes[0],width,{forcedColors:'active'});
    try{
      const page=await ctx.newPage();
      const errors=[];page.on('pageerror',err=>errors.push(err.message));
      await iconNames(page,'svetly-fc',width,check);
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
}
// A touch screen at full width: level 2 stays icons only (G.22); the open agenda in level 1 shows its name.
async function touch(browser,failures){
  const theme=themes[0];
  const ctx=await context(browser,theme,1440,{hasTouch:true,isMobile:true});
  try{
    const page=await ctx.newPage();
    await open(page,'#/nexus/projekty');
    const hover=await page.evaluate(()=>matchMedia('(hover: none)').matches);
    const visible=sel=>page.locator(sel).evaluate(c=>{const r=c.getBoundingClientRect();return getComputedStyle(c).opacity==='1' && r.width>8;});
    const band=await visible('#nx-level2 a[aria-current] .nx-menu-caption'),agenda=await visible('.nx-level1 a[aria-current] .nx-menu-caption');
    const named=await page.locator('#nx-level2 a[aria-current]').getAttribute('aria-label');
    if(!hover)failures.push('touch 1440: (hover: none) is not emulated');
    else{
      if(band)failures.push('touch 1440: open level 2 item shows its name (icons only)');
      if(!agenda)failures.push('touch 1440: open agenda has no visible name');
      if(named!=='Projekty')failures.push(`touch 1440: open level 2 item named ${named}`);
    }
    await shot(page,'a2-svetly-1440-dotyk.png');
  }finally{await ctx.close();}
}
// The records listed in the left box: group headings and record links.
const leftBox=page=>page.evaluate(()=>({
  hash:location.hash,
  groups:[...document.querySelectorAll('#nav h2')].map(h=>h.textContent.trim()),
  records:[...document.querySelectorAll('#nav a[data-nx-record]')].map(a=>a.textContent.trim()),
  current:[...document.querySelectorAll('#nav a[aria-current]')].map(a=>[a.dataset.nxLevel3,a.dataset.nxRecord||null,a.getAttribute('aria-current')]),
  nested:document.querySelectorAll('#nav :is(nav,details,[aria-expanded],ul ul)').length,
  heading:document.querySelector('#content h1')?.textContent.trim(),
  form:[...document.querySelectorAll('#content h2')].some(h=>h.textContent.trim()==='Pridať záznam')
}));
const names=list=>records.filter(list).map(r=>r.name);
async function levelThree(page,themeName,width,check){
  const narrow=width<900;
  const menu=async()=>{if(narrow)await page.locator('.nx-box-switch button[data-nx-box="nav"]').click();};
  // Rozhovory a úlohy: two kinds, so two group headings with their records under them.
  await open(page,'#/nexus/rozhovory');
  let b=await leftBox(page);
  check(b.groups.join()==='Rozhovory,Úlohy',`level 3 groups of Rozhovory a úlohy: ${b.groups}`);
  check(JSON.stringify(b.records)===JSON.stringify(names(r=>r.kind==='chat').concat(names(r=>r.kind==='task'))),`level 3 records of Rozhovory a úlohy: ${b.records.length}`);
  check(b.nested===0,'level 3 has nested navigation or an expanding group');
  check(JSON.stringify(b.current)==='[["rozhovory",null,"page"]]' && b.form===false,`kind page of conversations: ${JSON.stringify(b)}`);
  // Many records scroll inside the left box only.
  if(!narrow){
    const scroll=await page.evaluate(()=>{const box=document.querySelector('main > .sidebar');box.scrollTop=box.scrollHeight;
      const r={moved:box.scrollTop,page:document.scrollingElement.scrollTop,doc:document.scrollingElement.scrollHeight-innerHeight};box.scrollTop=0;return r;});
    check(scroll.moved>0 && scroll.page===0 && scroll.doc<=0,`many records do not scroll in the left box ${JSON.stringify(scroll)}`);
  }
  // Choosing a record: aria-current, address, context in the middle box, conversation on the right.
  await menu();
  await page.locator('#nav a[data-nx-record="61"]').click();
  await page.waitForFunction(()=>location.hash==='#/nexus/rozhovory/61' && document.querySelector('#content h1')?.textContent.trim()==='Úloha kontrola');
  b=await leftBox(page);
  check(JSON.stringify(b.current)==='[["ulohy","61","page"]]',`task record: current ${JSON.stringify(b.current)}`);
  if(narrow)check(await page.evaluate(()=>document.querySelector('main').dataset.nxBox)==='context','record choice does not show the context box');
  await menu();
  await page.locator('#nav a[data-nx-record="105"]').click();
  await page.waitForFunction(()=>location.hash==='#/nexus/rozhovory/105' && document.querySelector('#content h1')?.textContent.trim()==='Syntetický rozhovor 6');
  b=await leftBox(page);
  check(JSON.stringify(b.current)==='[["rozhovory","105","page"]]',`chat record: ${JSON.stringify(b.current)}`);
  // Only the first conversation has its own right box (A1); another one shows its history and composer.
  check(await page.getByRole('heading',{name:'Rozhovor CEO'}).count()===1,'chat record: no conversation shown');
  // Back and reload keep the address and the marked record.
  await page.goBack();
  await page.waitForFunction(()=>location.hash==='#/nexus/rozhovory/61' && document.querySelector('#nav a[data-nx-record="61"][aria-current="page"]'));
  await page.reload();await settled(page);
  b=await leftBox(page);
  check(b.hash==='#/nexus/rozhovory/61' && JSON.stringify(b.current)==='[["ulohy","61","page"]]' && b.heading==='Úloha kontrola',`reload of a record: ${JSON.stringify(b)}`);
  // The group heading opens the kind without a record: import and "Pridať záznam" stay in the middle box.
  await menu();
  await page.locator('#nav h2 a[data-nx-level3="ulohy"]').click();
  await page.waitForFunction(()=>location.hash==='#/nexus/rozhovory/ulohy' && document.querySelector('#nav h2 a[aria-current="page"]'));
  b=await leftBox(page);
  check(JSON.stringify(b.current)==='[["ulohy",null,"page"]]' && b.form && b.heading==='Úlohy',`kind page of tasks: ${JSON.stringify(b)}`);
  // Search filters the records in the left box; Enter opens the first one left.
  await menu();
  // B2b-2: the field is under the header lens; the lens opens it.
  const searchField=async()=>{if(!await page.locator('#search').isVisible())await page.locator('#nx-search-trigger').click();return page.locator('#search');};
  await (await searchField()).fill('kontrola');
  await page.waitForFunction(()=>document.querySelectorAll('#nav a[data-nx-record]').length===1);
  b=await leftBox(page);
  check(b.records.join()==='Úloha kontrola' && b.hash==='#/nexus/rozhovory/ulohy',`search: ${JSON.stringify(b.records)} ${b.hash}`);
  await (await searchField()).fill('rozhovor 1');
  await page.waitForFunction(()=>document.querySelectorAll('#nav a[data-nx-record]').length>1);
  b=await leftBox(page);
  const want=names(r=>/rozhovor 1/i.test(r.name+' '+r.detail));
  check(JSON.stringify(b.records)===JSON.stringify(want),`search "rozhovor 1": ${b.records}`);
  await (await searchField()).press('Enter');
  await page.waitForFunction(id=>document.querySelector(`#nav a[data-nx-record="${id}"][aria-current="page"]`),records.find(r=>r.name===want[0]).id);
  if(narrow){
    await page.waitForFunction(()=>{const a=document.activeElement;return a && a!==document.body && a.checkVisibility();});
    const f=await page.evaluate(focusState);
    check(f.ok && f.shown==='context',`search Enter: focus ${f.element} outside the shown ${f.shown} box`);
  }
  await menu();
  await (await searchField()).fill('');
  await page.keyboard.press('Escape');
  await page.waitForFunction(n=>document.querySelectorAll('#nav a[data-nx-record]').length===n,names(r=>['chat','task'].includes(r.kind)).length);
  // Projekty: one kind, its records directly; the level-2 address shows import and the form.
  await open(page,'#/nexus/projekty');
  b=await leftBox(page);
  const projects=names(r=>r.kind==='project' || r.project);
  check(b.groups.join()==='Projekty' && JSON.stringify(b.records)===JSON.stringify(projects),`level 3 of Projekty: ${JSON.stringify(b)}`);
  check(b.form && JSON.stringify(b.current)==='[["projekty",null,"page"]]',`kind page of projects: ${JSON.stringify(b)}`);
  await menu();
  await page.locator('#nav a[data-nx-record="70"]').click();
  await page.waitForFunction(()=>location.hash==='#/nexus/projekty/70' && document.querySelector('#nav a[data-nx-record="70"][aria-current="page"]'));
  b=await leftBox(page);
  check(JSON.stringify(b.current)==='[["projekty","70","page"]]' && b.heading==='Projekt Alfa',`project record: ${JSON.stringify(b)}`);
  // A2d places: each kind under its level-2 item, guide and source as two groups; a kind without
  // a place stays a group under Prehľad, after the dashboard and the overview entries.
  for(const [l2,groups,kinds] of [['schopnosti','Schopnosti a nástroje',['skill']],['pamat','Návody a znalosti,Zdroje indexu',['guide','source']],
    ['zasady','DNA Redimo.sk',['rule']],['kvalita','Kvalita a súlad',['quality']],['bezpecnost','Bezpečnosť',['security']],
    ['prehlad','Syntetický druh',['event']]]){
    await open(page,'#/nexus/'+l2);
    b=await leftBox(page);
    const want=kinds.flatMap(k=>names(r=>r.kind===k));
    check(b.groups.join()===groups && JSON.stringify(b.records)===JSON.stringify(want),`${l2}: groups ${b.groups} records ${b.records}`);
  }
  check(JSON.stringify(await page.evaluate(()=>[...document.querySelectorAll('#nav a[data-nx-level3]:not([data-nx-record]):not(h2 a)')].map(a=>a.dataset.nxLevel3)))===
    '["agenda","ekosystem"]','Prehľad entries are not Prehľad agendy and Prehľad ekosystému');
  await open(page,'#/nexus/pamat');
  await menu();
  await page.locator('#nav a[data-nx-record="84"]').click();
  await page.waitForFunction(()=>location.hash==='#/nexus/pamat/84' && document.querySelector('#nav a[data-nx-record="84"][aria-current="page"]'));
  b=await leftBox(page);
  check(JSON.stringify(b.current)==='[["zdroje","84","page"]]' && b.heading==='Syntetický zdroj',`source record: ${JSON.stringify(b)}`);
  // Below 900 px the keyboard choice of a record moves focus into the shown box.
  if(narrow){
    await open(page,'#/nexus/rozhovory/37');
    await page.locator('.nx-box-switch button[data-nx-box="nav"]').focus();await page.keyboard.press('Enter');
    await page.locator('#nav a[data-nx-record="60"]').focus();await page.keyboard.press('Enter');
    await page.waitForFunction(()=>location.hash==='#/nexus/rozhovory/60' && document.querySelector('main').dataset.nxBox==='context');
    await page.waitForFunction(()=>{const a=document.activeElement;return a && a!==document.body && a.checkVisibility();});
    const f=await page.evaluate(focusState);
    check(f.ok && f.shown==='context',`record from the menu: focus ${f.element} outside the shown ${f.shown} box`);
    await shot(page,`a2b-${themeName}-${width}-zaznam-fokus.png`);
  }
  await open(page,'#/nexus/rozhovory/37');
  await menu();
  await shot(page,`a2b-${themeName}-${width}-uroven3.png`);
}
// Domov (#/) and Prehľad (#/nexus/prehlad): the same dashboard, own addresses, own aria-current;
// one tile per level-2 item except Prehľad with its icon, name, count from the fixture and a working link.
const dashboard=page=>page.evaluate(()=>[...document.querySelectorAll('#content .nx-tiles > li > a.nx-tile')].map(a=>({
  slug:a.dataset.nxTile,href:a.getAttribute('href'),name:a.querySelector('.nx-tile-name')?.textContent.trim(),
  what:a.querySelector('.nx-tile-count > span')?.textContent.trim()||null,count:a.querySelector('[data-nx-count]')?.textContent.trim()||null,
  icon:Boolean(a.querySelector('svg.nx-icon path,svg.nx-icon rect,svg.nx-icon circle,svg.nx-icon ellipse')),label:a.textContent.replace(/\s+/g,' ').trim()})));
// The band items as the page shows them: slug, link and accessible name.
const bandItems=page=>page.evaluate(()=>[...document.querySelectorAll('#nx-level2 a')].map(a=>({slug:a.dataset.nxLevel2,href:a.getAttribute('href'),name:a.getAttribute('aria-label')})));
// What the user sees after Back to Prehľad: its address, its heading, Prehľad marked in level 2 and
// newly drawn tiles that are visible (in the shown box below 900 px). The tiles left before the click
// are marked data-nx-before, so they cannot pass for the tiles drawn after Back.
function overviewShown(){
  const tiles=document.querySelector('#content .nx-tiles'),h=document.querySelector('#content h1');
  return location.hash==='#/nexus/prehlad' && h?.textContent.trim()==='Prehľad' &&
    document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2==='prehlad' &&
    Boolean(tiles) && !tiles.hasAttribute('data-nx-before') && tiles.checkVisibility() &&
    [...tiles.querySelectorAll('a.nx-tile')].some(a=>a.checkVisibility());
}
async function homeAndOverview(page,themeName,width,check){
  const narrow=width<900;
  const content=async()=>{if(narrow && await page.evaluate(()=>document.querySelector('main').dataset.nxBox)!=='context')
    await page.locator('.nx-box-switch button[data-nx-box="context"]').click();};
  const want=tiles.map(([slug,what,count])=>({slug,href:'#/nexus/'+slug,name:level2.find(l=>l[0]===slug)[1],what,count:String(count)}));
  for(const [hash,level1,level2Now,level3Now] of [['#/','Domov','[]','[]'],['#/nexus/prehlad','Nexus','[["prehlad","location"]]','[["agenda","page"]]']]){
    await open(page,hash);
    let s=await state(page);
    check(s.hash===hash,`${hash}: address became ${s.hash}`);
    check(JSON.stringify(s.level1)===JSON.stringify([[level1,'location']]),`${hash}: level 1 aria-current ${JSON.stringify(s.level1)}`);
    check(JSON.stringify(s.level2)===level2Now,`${hash}: level 2 aria-current ${JSON.stringify(s.level2)}`);
    check(JSON.stringify(s.level3)===level3Now,`${hash}: level 3 aria-current ${JSON.stringify(s.level3)}`);
    check(s.heading==='Prehľad',`${hash}: heading ${s.heading}`);
    const got=await dashboard(page);
    check(JSON.stringify(got.map(({slug,href,name,what,count})=>({slug,href,name,what,count})))===JSON.stringify(want),`${hash}: tiles ${JSON.stringify(got)}`);
    // Full coverage: the tiles are the band without Prehľad, item by item in the band's order.
    const band=(await bandItems(page)).filter(b=>b.slug!=='prehlad');
    check(band.length===11 && got.length===band.length,`${hash}: ${got.length} tiles for ${band.length} band items without Prehľad`);
    check(JSON.stringify(got.map(({slug,href,name})=>({slug,href,name})))===JSON.stringify(band),
      `${hash}: tiles differ from the band without Prehľad ${JSON.stringify(got.map(t=>t.slug))} vs ${JSON.stringify(band.map(b=>b.slug))}`);
    check(got.every(t=>t.icon && t.label.startsWith(t.name)),`${hash}: a tile has no icon or name`);
    if(hash==='#/'){await page.reload();await settled(page);s=await state(page);
      check(s.hash==='#/' && JSON.stringify(s.level2)==='[]' && JSON.stringify(s.level1)==='[["Domov","location"]]',`reload of Domov: ${JSON.stringify(s)}`);}
    await shot(page,`a2d-${themeName}-${width}-${hash==='#/'?'domov':'prehlad'}.png`);
  }
  // Every tile opens its level-2 item; one Back returns to Prehľad with its tiles. A step that does
  // not settle within 5 s is reported with the tile, the address, the history length and the heading,
  // and the next tile starts from a fresh load of #/nexus/prehlad (no wait for a tile that is not there).
  const where=()=>page.evaluate(()=>`address ${location.hash}, history length ${history.length}, heading ${document.querySelector('#content h1')?.textContent.trim()}`);
  const fresh=async()=>{await page.goto('about:blank');await open(page,'#/nexus/prehlad');};
  const step=(fn,arg)=>page.waitForFunction(fn,arg,{timeout:5000}).then(()=>true,()=>false);
  const overview=overviewShown;
  for(const t of want){
    await content();
    if(!await step(slug=>document.querySelector(`#content a.nx-tile[data-nx-tile="${slug}"]`)?.checkVisibility(),t.slug)){
      check(false,`tile ${t.slug} is not shown on Prehľad before its click (${await where()})`);
      await fresh();await content();
      // A tile that is missing from a fresh Prehľad too cannot be clicked; the next tile goes on.
      if(!await step(slug=>document.querySelector(`#content a.nx-tile[data-nx-tile="${slug}"]`)?.checkVisibility(),t.slug))continue;
    }
    await page.evaluate(()=>document.querySelector('#content .nx-tiles')?.setAttribute('data-nx-before',''));
    await page.locator(`#content a.nx-tile[data-nx-tile="${t.slug}"]`).click({timeout:5000});
    if(!await step(slug=>document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2===slug && location.hash.startsWith('#/nexus/'+slug),t.slug)){
      check(false,`tile ${t.slug} does not open its item ${t.href} (${await where()})`);
      await fresh();continue;
    }
    await page.goBack();
    // Checked before the next step may switch the box: below 900 px Back itself must show the tiles.
    if(!await step(overview)){check(false,`Back after tile ${t.slug} does not show Prehľad with its tiles (${await where()}, box ${await page.evaluate(()=>document.querySelector('main').dataset.nxBox)})`);await fresh();}
  }
  // The last item's content, loaded or not, must not replace Prehľad after Back.
  await frames(page);
  if(!await step(overview))check(false,`Prehľad replaced after Back from the last tile (${await where()})`);
  // Domov and Prehľad swap aria-current through their own links.
  await page.locator('.nx-level1 a[href="#/"]').click();
  await page.waitForFunction(()=>location.hash==='#/' && !document.querySelector('#nx-level2 a[aria-current]') && document.querySelector('.nx-level1 a[href="#/"][aria-current]'),null,{timeout:5000})
    .catch(()=>check(false,'Domov link does not open #/ without Prehľad marked'));
  await page.locator('#nx-level2 a[data-nx-level2="prehlad"]').click();
  await page.waitForFunction(()=>location.hash==='#/nexus/prehlad' && document.querySelector('#nx-level2 a[data-nx-level2="prehlad"][aria-current]') &&
    !document.querySelector('.nx-level1 a[href="#/"][aria-current]') && document.querySelector('.nx-level1 a[href="#/nexus"][aria-current]'),null,{timeout:5000})
    .catch(()=>check(false,'Prehľad link does not mark Prehľad and Nexus instead of Domov'));
}
// A late module (R7 A2d bod 2): the calendar of Limity a platby is held until Prehľad is back. The tile Limity
// is followed by Back before it arrives; once the module has been served and evaluated, Prehľad with
// its tiles must still be what the user sees (routeStillOpen in openCalendar).
// A promise that settles within ms, else fails with what.
const within=(promise,ms,what)=>{let t;return Promise.race([promise,new Promise((_,no)=>{t=setTimeout(()=>no(Error(what+` within ${ms} ms`)),ms);})]).finally(()=>clearTimeout(t));};
async function lateModule(browser,failures){
  for(const width of [1440,390]){
    const check=(ok,what)=>{if(!ok)failures.push(`late module ${width}: ${what}`);};
    let release;const released=new Promise(r=>{release=r;});
    const ctx=await context(browser,themes[0],width);
    try{
      const page=await ctx.newPage();
      const errors=[];page.on('pageerror',err=>errors.push(err.message));
      let requested,served;
      const asked=new Promise(r=>{requested=r;}),done=new Promise(r=>{served=r;});
      await page.route('**/subscription-calendar.js',async r=>{
        requested();
        await released;
        await r.fulfill({body:await fs.readFile(path.join(assets,'subscription-calendar.js')),contentType:'text/javascript'});
        served();
      });
      await open(page,'#/nexus/prehlad');
      await page.waitForFunction(overviewShown,null,{timeout:5000}).catch(()=>check(false,'Prehľad tiles not shown at the start'));
      await page.evaluate(()=>document.querySelector('#content .nx-tiles')?.setAttribute('data-nx-before',''));
      await page.locator('#content a.nx-tile[data-nx-tile="limity"]').click({timeout:5000});
      await page.waitForFunction(()=>location.hash==='#/nexus/limity' && document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2==='limity',null,{timeout:5000})
        .catch(()=>check(false,'tile Limity does not open Limity a platby'));
      const wasAsked=await within(asked.then(()=>true),5000,'the calendar module was not requested').catch(()=>false);
      check(wasAsked,'Limity a platby does not ask for the calendar module');
      await page.goBack();
      await page.waitForFunction(overviewShown,null,{timeout:5000}).catch(()=>check(false,'Back does not show Prehľad with its tiles before the module arrives'));
      // The module arrives; the same import in the page settles after the app's own import has resolved.
      release();
      await within(done,5000,'late module: the held calendar module was not served within 5 s');
      await page.evaluate(()=>import('/subscription-calendar.js').then(()=>{}));
      await frames(page);
      const v=await page.evaluate(()=>({hash:location.hash,heading:document.querySelector('#content h1')?.textContent.trim(),
        tiles:Boolean(document.querySelector('#content .nx-tiles')?.checkVisibility()),box:document.querySelector('main').dataset.nxBox}));
      check(await page.evaluate(overviewShown),`the late calendar replaced Prehľad after Back ${JSON.stringify(v)}`);
      await shot(page,`a2d-late-${width}-prehlad.png`);
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{release();await ctx.close();}
    console.log('checked late module',width);
  }
}
// Counts that are not known (R7 A2d bod 3): a level-2 item with no kind of record and no other entry
// (Bezpečnosť without the kind security) shows no number, and a kind in the schema without records
// (quality) shows 0. An unknown count is never shown as zero.
async function unknownCounts(browser,failures){
  const check=(ok,what)=>{if(!ok)failures.push(`unknown counts: ${what}`);};
  const state={...data['/state'],kind:data['/state'].kind.filter(k=>k.code!=='security'),item:records.filter(r=>!['security','quality'].includes(r.kind))};
  const ctx=await context(browser,themes[0],1440,{},{...data,'/state':state});
  try{
    const page=await ctx.newPage();
    const errors=[];page.on('pageerror',err=>errors.push(err.message));
    await open(page,'#/nexus/prehlad');
    const got=await dashboard(page);
    const want=tiles.map(([slug,what,count])=>slug==='bezpecnost' ? [slug,null,null] : slug==='kvalita' ? [slug,'Počet záznamov','0'] : [slug,what,String(count)]);
    check(JSON.stringify(got.map(t=>[t.slug,t.what,t.count]))===JSON.stringify(want),`tiles ${JSON.stringify(got.map(t=>[t.slug,t.what,t.count]))}`);
    const security=got.find(t=>t.slug==='bezpecnost');
    check(security && !/\d/.test(security.label),`Bezpečnosť without a known count shows a number: ${security?.label}`);
    const band=(await bandItems(page)).filter(b=>b.slug!=='prehlad');
    check(JSON.stringify(got.map(({slug,href,name})=>({slug,href,name})))===JSON.stringify(band),'tiles differ from the band without Prehľad');
    await shot(page,'a2d-nezname-pocty-1440.png');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  console.log('checked unknown counts');
}
// Below 900 px a click on Prehľad shows its tiles first with focus on their heading; the list is one
// tap on Menu away, with focus then in the list. A reload of #/nexus/prehlad shows the tiles too;
// another item with a list (Pamäť a znalosti) keeps its list first. From 900 px both boxes are shown.
async function overviewFirst(browser,failures){
  for(const width of [390,899,900]){
    const check=(ok,what)=>{if(!ok)failures.push(`overview ${width}: ${what}`);};
    const ctx=await context(browser,themes[0],width);
    try{
      const page=await ctx.newPage();
      const view=()=>page.evaluate(()=>{const a=document.activeElement,h=document.querySelector('#content h1');
        return {box:document.querySelector('main').dataset.nxBox,tiles:Boolean(document.querySelector('#content .nx-tiles')?.checkVisibility()),
          nav:document.querySelector('main > .sidebar').checkVisibility(),switcher:document.querySelector('.nx-box-switch').checkVisibility(),
          heading:a===h && h.textContent.trim()==='Prehľad',inList:Boolean(a && document.querySelector('#nav').contains(a) && a.checkVisibility()),
          current:a?.getAttribute('aria-current')==='page'};});
      await open(page,'#/nexus/rozhovory/37');
      await page.locator('#nx-level2 a[data-nx-level2="prehlad"]').click();
      await page.waitForFunction(()=>location.hash==='#/nexus/prehlad' && document.querySelector('#content .nx-tiles'),null,{timeout:5000})
        .catch(()=>check(false,'Prehľad does not open'));
      await frames(page);
      let v=await view();
      if(width<900){
        check(v.box==='context' && v.tiles && !v.nav,`Prehľad does not show its tiles first ${JSON.stringify(v)}`);
        check(v.heading,`focus is not on the Prehľad heading ${JSON.stringify(v)}`);
        await shot(page,`a2p-${width}-prehlad.png`);
        await page.locator('.nx-box-switch button[data-nx-box="nav"]').click();
        await frames(page);v=await view();
        check(v.box==='nav' && v.nav,`one tap on Menu does not show the list ${JSON.stringify(v)}`);
        check(v.inList && v.current,`focus is not on the open entry of the list after Menu ${JSON.stringify(v)}`);
        if(width===390){
          await open(page,'#/nexus/prehlad');await page.reload();await settled(page);v=await view();
          check(v.box==='context' && v.tiles,`reload of #/nexus/prehlad does not show the tiles ${JSON.stringify(v)}`);
          await page.locator('#nx-level2 a[data-nx-level2="pamat"]').click();
          await page.waitForFunction(()=>location.hash.startsWith('#/nexus/pamat'),null,{timeout:5000}).catch(()=>check(false,'Pamäť a znalosti does not open'));
          await frames(page);v=await view();
          check(v.box==='nav' && v.nav,`Pamäť a znalosti does not show its list first ${JSON.stringify(v)}`);
        }
      }else check(v.nav && v.tiles && !v.switcher,`from 900 px both boxes are not shown ${JSON.stringify(v)}`);
    }finally{await ctx.close();}
    console.log('checked overview',width);
  }
}
// The band never runs past the window; below 900 px it wraps instead of scrolling sideways (neither
// the band nor the page scrolls) and every item is reached by the arrows, shown whole in the band and
// in the window, on top, with a visible focus outline.
async function band390(page,themeName,width,check){
  await open(page,'#/nexus/rozhovory/37');
  const m=await page.evaluate(()=>{const nav=document.querySelector('#nx-level2'),ul=nav.querySelector('ul'),r=nav.getBoundingClientRect(),cs=getComputedStyle(ul);
    // A band that can scroll sideways moves when told to; one that cannot stays at 0.
    ul.scrollLeft=40;const moved=ul.scrollLeft;ul.scrollLeft=0;
    const links=[...ul.querySelectorAll('a')].filter(a=>a.checkVisibility());
    return {left:r.left,right:r.right,doc:document.scrollingElement.scrollWidth,win:innerWidth,moved,overflowX:cs.overflowX,wrap:cs.flexWrap,
      rows:new Set(links.map(a=>Math.round(a.getBoundingClientRect().top))).size,links:links.length};});
  check(m.left>=0 && m.right<=m.win+.5 && m.doc<=m.win,`band outside the window ${JSON.stringify(m)}`);
  check(m.links===12,`band shows ${m.links} of 12 items`);
  check(m.moved===0 && !['auto','scroll'].includes(m.overflowX),`band scrolls sideways (${m.moved}px, ${m.overflowX})`);
  if(width<900)check(m.wrap==='wrap',`band below 900 px does not wrap (${m.wrap})`);
  if(width===390)check(m.rows>1,`band of twelve items at 390 px does not wrap (${m.rows} row)`);
  await page.locator('#nx-level2 a[tabindex="0"]').focus();await page.keyboard.press('Home');
  const seen=[];
  for(let i=0;i<12;i++){
    if(i)await page.keyboard.press('ArrowRight');
    await frames(page);
    const f=await page.evaluate(()=>{const a=document.activeElement,ul=document.querySelector('#nx-level2 ul');
      if(!a?.dataset.nxLevel2)return null;const r=a.getBoundingClientRect(),b=ul.getBoundingClientRect();
      const hit=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
      return {slug:a.dataset.nxLevel2,whole:r.left>=b.left-.5 && r.right<=b.right+.5 && r.left>=0 && r.right<=innerWidth+.5 && r.top>=0,
        onTop:Boolean(hit && a.contains(hit)),outline:getComputedStyle(a).outlineStyle};});
    if(!f){check(false,`item ${i+1} not reached by the arrows`);break;}
    seen.push(f.slug);
    check(f.whole,`${f.slug}: focused item not shown whole in the band`);
    check(f.onTop,`${f.slug}: focused item is covered`);
    check(f.outline!=='none',`${f.slug}: focused item has no outline`);
  }
  check(seen.join()===level2.map(l=>l[0]).join(),`arrows reach ${seen}`);
  if(width===390){
    await shot(page,`a2d-${themeName}-390-pas-koniec.png`);
    await page.keyboard.press('Enter');
    // The address changes at once; the item is marked on hashchange, a task later. The band does not scroll.
    await page.waitForFunction(()=>location.hash.startsWith('#/nexus/prevadzka') && document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2==='prevadzka');
    await frames(page);
    const visible=await page.evaluate(()=>{const ul=document.querySelector('#nx-level2 ul'),a=ul.querySelector('a[aria-current]'),b=ul.getBoundingClientRect(),r=a.getBoundingClientRect();
      const hit=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
      return r.left>=b.left-.5 && r.right<=b.right+.5 && r.left>=0 && r.right<=innerWidth+.5 && ul.scrollLeft===0 && Boolean(hit && a.contains(hit));});
    check(visible,'open item at the end of the band is not whole in the band and the window');
  }
  // Leave no band item focused: the icon-name checks start without focus in the band.
  await page.evaluate(()=>document.activeElement?.blur());
}
// Where keyboard focus is relative to the shown box and the switcher (as in check_layout_a1.cjs).
function focusState(){
  const a=document.activeElement,main=document.querySelector('main'),shown=main.dataset.nxBox;
  const box=shown==='nav'?main.querySelector(':scope > .sidebar'):shown==='chat'?document.querySelector('.first-conversation'):document.querySelector('#content');
  return {shown,element:a?(a.tagName+(a.id?'#'+a.id:'')+' '+(a.textContent||'').trim().slice(0,30)):'none',
    ok:Boolean(a && a!==document.body && a.checkVisibility() && (box?.contains(a) || a.closest('.nx-box-switch')))};
}
// An icon name: shown, inside the window, on top where it is drawn, covering no other control.
function tipState(selector){
  const host=document.querySelector(selector),tip=host.querySelector('.nx-tip'),s=getComputedStyle(tip),r=tip.getBoundingClientRect();
  const controls='a[href],button,input,select,textarea,summary,[tabindex]:not([tabindex="-1"])';
  // The part of a control that is drawn: its box clipped by every scrolling or clipping ancestor.
  const drawn=e=>{
    let q=e.getBoundingClientRect(),box={left:q.left,top:q.top,right:q.right,bottom:q.bottom};
    for(let a=e.parentElement;a;a=a.parentElement){
      if(getComputedStyle(a).overflow==='visible')continue;
      const c=a.getBoundingClientRect();
      box={left:Math.max(box.left,c.left),top:Math.max(box.top,c.top),right:Math.min(box.right,c.right),bottom:Math.min(box.bottom,c.bottom)};
    }
    return box;
  };
  const covered=[...document.querySelectorAll(controls)].filter(e=>!host.contains(e) && !e.contains(host) && e.checkVisibility()).filter(e=>{
    const q=drawn(e);
    return q.right>q.left && q.bottom>q.top && q.left<r.right && q.right>r.left && q.top<r.bottom && q.bottom>r.top;
  }).map(e=>{const q=drawn(e);return e.tagName+(e.id?'#'+e.id:'')+' '+(e.getAttribute('aria-label')||e.textContent||'').trim().slice(0,20)+
    ` at ${Math.round(q.left)},${Math.round(q.top)}..${Math.round(q.right)},${Math.round(q.bottom)}`;});
  const top=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
  return {shown:s.opacity==='1' && s.display!=='none' && s.visibility!=='hidden',left:r.left,right:r.right,top:r.top,bottom:r.bottom,
    onTop:Boolean(top && tip.contains(top)),covered,focus:document.activeElement===host || host.contains(document.activeElement)};
}
// A name dismissed with Escape while pointed at (R7 V2c): it takes no pointer, so elementFromPoint and
// a click in the middle of its area reach what lies under it (a synthetic target if nothing does); it
// stays hidden while the pointer stays in the area, also with focus elsewhere, and once the pointer
// leaves with focus elsewhere the dismissal ends and pointing at the icon shows the name again.
// t is the name's place measured while it was shown.
async function dismissedArea(page,sel,t,width,height,check,name){
  const hidden=()=>page.evaluate(sel=>{const h=document.querySelector(sel);
    return getComputedStyle(h.querySelector('.nx-tip')).opacity==='0' && h.hasAttribute('data-tip-dismissed');},sel);
  const settle=()=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const x=(t.left+t.right)/2,y=(t.top+t.bottom)/2;
  const under=await page.evaluate(([sel,x,y])=>{
    const tip=document.querySelector(sel).querySelector('.nx-tip');
    let el=document.elementFromPoint(x,y),synthetic=false;
    if(!el){el=document.createElement('div');el.id='nx-synthetic-target';synthetic=true;
      el.style.cssText=`position:fixed;left:${x-4}px;top:${y-4}px;width:8px;height:8px;z-index:1`;document.body.append(el);
      el=document.elementFromPoint(x,y)||el;}
    window.__nxUnder=el;window.__nxClicked=null;
    // The click is only recorded; a link under the name must not navigate during the check.
    addEventListener('click',e=>{window.__nxClicked=e.target;e.preventDefault();e.stopPropagation();},{capture:true,once:true});
    return {inTip:tip.contains(el),synthetic,what:el?el.tagName+(el.id?'#'+el.id:'')+(el.className&&typeof el.className==='string'?'.'+el.className.split(' ')[0]:''):'none'};
  },[sel,x,y]);
  check(!under.inTip,`${name} dismissed: elementFromPoint in the name area returns the name (${under.what})`);
  await page.mouse.click(x,y);
  const got=await page.evaluate(()=>{const c=window.__nxClicked,u=window.__nxUnder;document.querySelector('#nx-synthetic-target')?.remove();
    return {ok:Boolean(c && u && (c===u || u.contains(c))),what:c?c.tagName+(c.id?'#'+c.id:''):'none'};});
  check(got.ok,`${name} dismissed: click in the name area did not reach ${under.what} (got ${got.what})`);
  await settle();
  check(await hidden(),`${name} dismissed: name came back after a click in its area`);
  // Pointer stays in the area, focus outside the host: still hidden.
  await page.evaluate(sel=>{const h=document.querySelector(sel);if(h.contains(document.activeElement))document.activeElement.blur();},sel);
  await page.mouse.move(x+2,y+1);
  await settle();await page.waitForTimeout(60);
  check(await hidden(),`${name} dismissed: name came back with the pointer still in its area and focus outside`);
  // Pointer leaves the area, focus outside: the dismissal ends; pointing again shows the name.
  await page.mouse.move(width/2,height-120,{steps:4});
  await page.waitForFunction(sel=>!document.querySelector(sel).hasAttribute('data-tip-dismissed'),sel,{timeout:5000})
    .catch(()=>check(false,`${name} dismissed: dismissal not cleared after the pointer left with focus outside`));
  const icon=await page.locator(sel).boundingBox();
  await page.mouse.move(icon.x+icon.width/2,icon.y+icon.height/2);
  await page.waitForFunction(sel=>getComputedStyle(document.querySelector(sel).querySelector('.nx-tip')).opacity==='1',sel,{timeout:5000})
    .catch(()=>check(false,`${name} dismissed: name not shown when pointed at again`));
  // Leaving the window (pointerout with no relatedTarget) forgets the pointer position, so with focus
  // elsewhere the dismissal ends; a pointerout inside the page (a relatedTarget) does not end it.
  await page.keyboard.press('Escape');
  await page.waitForFunction(sel=>{const h=document.querySelector(sel);
    return h.hasAttribute('data-tip-dismissed') && getComputedStyle(h.querySelector('.nx-tip')).opacity==='0';},sel,{timeout:5000})
    .catch(()=>check(false,`${name} window exit: Escape does not hide the name`));
  const leave=related=>page.evaluate(([sel,related])=>document.querySelector(sel).dispatchEvent(
    new PointerEvent('pointerout',{bubbles:true,composed:true,pointerType:'mouse',relatedTarget:related?document.body:null})),[sel,related]);
  await leave(true);await settle();
  check(await page.evaluate(sel=>document.querySelector(sel).hasAttribute('data-tip-dismissed'),sel),`${name} window exit: a pointerout inside the page ended the dismissal`);
  await leave(false);
  await page.waitForFunction(sel=>!document.querySelector(sel).hasAttribute('data-tip-dismissed'),sel,{timeout:5000})
    .catch(()=>check(false,`${name} window exit: dismissal not cleared after the pointer left the window with focus outside`));
}
// Alerts, language and theme (R7 A2-r2 4): their names are .nx-tip captions of the shared mechanism, with
// no title (no second, native tooltip) and no .rd-tooltip; the accessible names stay single. With a panel
// open the name is not shown; Escape closes the panel and the name stays hidden on the control focus
// returns to, until pointer and focus have left it. Pointing at any of the three opens its panel (their
// scripts), so the panel takes the name's place; with focus the name shows, Escape hides it, a click in
// its area reaches what lies under it and the dismissal ends once focus and pointer have left.
async function headerPanels(page,width,check,opacity){
  const controls=[['Upozornenia','#nx-notification-bell','button',/^Upozornenia$/],['Jazyk','[data-rd-locale-trigger]',null,null],
    ['Téma','[data-rd-theme-trigger]','button',/^Téma: \S/]];
  for(const [name,sel,role,accessible] of controls){
    const m=await page.evaluate(sel=>{const h=document.querySelector(sel),tips=h.querySelectorAll('.nx-tip');
      return {host:h.hasAttribute('data-nx-tip'),tips:[...tips].map(t=>t.textContent.trim()+':'+t.getAttribute('aria-hidden')),
        titles:[h,...h.querySelectorAll('*')].filter(e=>e.hasAttribute('title')).length,legacy:h.querySelectorAll('.rd-tooltip').length,shown:h.checkVisibility()};},sel);
    check(m.host && m.tips.join()===name+':true' && !m.titles && !m.legacy && m.shown,`${name}: not one aria-hidden .nx-tip of the shared mechanism ${JSON.stringify(m)}`);
    if(role)check(await page.getByRole(role,{name:accessible}).count()===1,`${name}: accessible name changed`);
  }
  check(await page.evaluate(()=>document.querySelectorAll('header [title], header .rd-tooltip').length)===0,'header still has a title or .rd-tooltip');
  if(width<900)return;
  const away=[width/2,height-120];
  const hidden=async(sel,what)=>{await frames(page);check(await page.evaluate(sel=>getComputedStyle(document.querySelector(sel).querySelector('.nx-tip')).opacity==='0',sel),what);};
  const cleared=(sel,what)=>page.waitForFunction(sel=>!document.querySelector(sel).hasAttribute('data-tip-dismissed'),sel,{timeout:5000}).catch(()=>check(false,what));
  const expanded=([sel,want])=>{const h=document.querySelector(sel);
    return (h.tagName==='SUMMARY' ? h.parentElement.open : h.getAttribute('aria-expanded')==='true')===want;};
  for(const [name,sel] of controls){
    // Pointing opens the panel, which takes the name's place; Escape closes it and the name stays hidden.
    const b=await page.locator(sel).boundingBox();
    await page.mouse.move(...away);
    await page.mouse.move(b.x+b.width/2,b.y+b.height/2);
    await page.waitForFunction(expanded,[sel,true],{timeout:5000}).catch(()=>check(false,`${name}: pointing does not open the panel`));
    await opacity(sel,'0',`${name}: name shown over the panel opened by pointing`);
    await page.keyboard.press('Escape');
    await page.waitForFunction(expanded,[sel,false],{timeout:5000}).catch(()=>check(false,`${name}: Escape does not close the panel opened by pointing`));
    await hidden(sel,`${name}: name shown after Escape closed the panel opened by pointing`);
    await page.mouse.move(...away);
    await page.locator('#nx-search-trigger').focus();
    await cleared(sel,`${name}: dismissal not cleared after pointer and focus left`);
    // Focus shows the name; Escape hides it; a click in its area reaches what lies under it.
    await page.locator('#nx-search-trigger').focus();
    for(let i=0;i<4 && !await page.evaluate(sel=>document.activeElement===document.querySelector(sel),sel);i++)await page.keyboard.press('Tab');
    if(!await opacity(sel,'1',`${name} focus: name not shown`))continue;
    const t=await page.evaluate(tipState,sel);
    await page.keyboard.press('Escape');
    await opacity(sel,'0',`${name}: Escape does not hide the focused name`);
    const x=(t.left+t.right)/2,y=(t.top+t.bottom)/2;
    const under=await page.evaluate(([sel,x,y])=>{const el=document.elementFromPoint(x,y);window.__nxClicked=null;
      addEventListener('click',e=>{window.__nxClicked=e.target;e.preventDefault();e.stopPropagation();},{capture:true,once:true});
      return {inTip:Boolean(el && document.querySelector(sel).querySelector('.nx-tip').contains(el)),what:el?.tagName||'none'};},[sel,x,y]);
    check(!under.inTip,`${name}: the hidden name still takes the pointer (${under.what})`);
    await page.mouse.click(x,y);
    check(await page.evaluate(sel=>{const c=window.__nxClicked;return Boolean(c) && !document.querySelector(sel).contains(c);},sel),`${name}: a click under the hidden name did not reach what lies there`);
    await page.locator('#nx-search-trigger').focus();await page.mouse.move(...away);
    await cleared(sel,`${name}: dismissal after focus not cleared once focus and pointer left`);
  }
  // Language and theme: opened by keyboard (focus moves into the theme list) and by a click.
  for(const [name,sel] of [['Jazyk','[data-rd-locale-trigger]'],['Téma','[data-rd-theme-trigger]']]){
    for(const how of ['keyboard','pointer']){
      await page.mouse.move(...away);
      if(how==='keyboard'){await page.locator(sel).focus();await page.keyboard.press('Enter');}
      else{const b=await page.locator(sel).boundingBox();await page.mouse.click(b.x+b.width/2,b.y+b.height/2);}
      await page.waitForFunction(expanded,[sel,true],{timeout:5000}).catch(()=>check(false,`${name} ${how}: panel does not open`));
      await opacity(sel,'0',`${name} ${how}: name shown over the open panel`);
      await page.keyboard.press('Escape');
      await page.waitForFunction(expanded,[sel,false],{timeout:5000})
        .catch(()=>check(false,`${name} ${how}: Escape does not close the panel`));
      await hidden(sel,`${name} ${how}: name shown after Escape closed the panel`);
      check(await page.evaluate(sel=>document.querySelector(sel).hasAttribute('data-tip-dismissed'),sel),`${name} ${how}: control not dismissed by that Escape`);
      await page.mouse.move(...away);
      await page.locator('#nx-search-trigger').focus();
      await cleared(sel,`${name} ${how}: dismissal not cleared after pointer and focus left`);
    }
  }
}
async function iconNames(page,themeName,width,check){
  await open(page,'#/nexus/rozhovory/37');
  const narrow=width<900;
  const opacity=(sel,v,what)=>page.waitForFunction(([sel,v])=>getComputedStyle(document.querySelector(sel).querySelector('.nx-tip')).opacity===v,[sel,v],{timeout:5000})
    .then(()=>true,()=>{check(false,what);return false;});
  // B2b-2: the lens (Hľadať) opens its search panel on hover and focus; the panel names itself, so the
  // lens is checked below like the other header panels instead of as a name host.
  const hosts=[['Domov','.nx-level1 a[aria-label="Domov"]'],['Odhlásiť','.rd-header__toolbar-item--logout'],
    ['Prehľad','#nx-level2 a[data-nx-level2="prehlad"]'],['Zariadenia','#nx-level2 a[data-nx-level2="zariadenia"]'],
    ['Pamäť a znalosti','#nx-level2 a[data-nx-level2="pamat"]'],['Bezpečnosť','#nx-level2 a[data-nx-level2="bezpecnost"]'],['Prevádzka','#nx-level2 a[data-nx-level2="prevadzka"]']];
  const tipCheck=(t,what)=>{
    check(t.shown,`${what}: name hidden`);
    check(t.left>=0 && t.right<=width,`${what}: name outside the window ${Math.round(t.left)}..${Math.round(t.right)}`);
    check(t.onTop,`${what}: name is covered`);
    check(t.covered.length===0,`${what}: name at ${Math.round(t.left)},${Math.round(t.top)}..${Math.round(t.right)},${Math.round(t.bottom)} covers ${t.covered.join(', ')}`);
  };
  // Pointer: point at the icon, move onto its name; the name stays. Escape hides it with focus kept.
  for(const [name,sel] of hosts){
    // The band wraps, so every item is already in view where it is; nothing is scrolled first.
    const icon=await page.locator(sel).boundingBox();
    await page.mouse.move(icon.x+icon.width/2,icon.y+icon.height/2);
    if(!await opacity(sel,'1',`${name} hover: name not shown`)){
      if(process.env.DEBUG_TIP)console.log(name,await page.evaluate(([sel,x,y])=>{const h=document.querySelector(sel),e=document.elementFromPoint(x,y);
        return {hover:h.matches(':hover'),dismissed:h.dataset.tipDismissed,at:e?.outerHTML.slice(0,120),focus:document.activeElement?.outerHTML.slice(0,80)};},[sel,icon.x+icon.width/2,icon.y+icon.height/2]));
      continue;}
    let t=await page.evaluate(tipState,sel);tipCheck(t,`${name} hover`);
    await page.mouse.move((t.left+t.right)/2,(t.top+t.bottom)/2,{steps:10});
    await frames(page);
    t=await page.evaluate(tipState,sel);tipCheck(t,`${name} pointer on the name`);
    if(name==='Zariadenia')await shot(page,`a2b-${themeName}-${width}-nazov-ikony.png`);
    const before=await page.evaluate(()=>document.activeElement?.outerHTML.slice(0,80));
    await page.keyboard.press('Escape');
    await opacity(sel,'0',`${name}: Escape does not hide the name under the pointer`);
    check(await page.evaluate(()=>document.activeElement?.outerHTML.slice(0,80))===before,`${name}: Escape moved focus`);
    if(name==='Domov' || name==='Zariadenia')await dismissedArea(page,sel,t,width,height,check,name);
    await page.mouse.move(width/2,height-120);
    await opacity(sel,'0',`${name}: name stays after the pointer left`);
  }
  // Keyboard: reach each icon with Tab or the arrows, so :focus-visible applies as for a real user.
  const viaTab=async(from,sel)=>{await page.locator(from).focus();await page.keyboard.press('Tab');
    return page.evaluate(sel=>{const h=document.querySelector(sel);return document.activeElement===h || h.contains(document.activeElement);},sel);};
  const keyboard=[['Domov','.nx-level1 a[aria-label="Domov"]',()=>viaTab('.rd-header__logo','.nx-level1 a[aria-label="Domov"]')],
    // The lens's open panel holds the record search, so Tab from the lens reaches the field, then alerts.
    ['Upozornenia','#nx-notification-bell',async()=>{await page.locator('#nx-search-trigger').focus();await page.keyboard.press('Tab');
      if(await page.evaluate(()=>document.activeElement?.id)!=='search')return false;
      await page.keyboard.press('Tab');return page.evaluate(()=>document.activeElement===document.querySelector('#nx-notification-bell'));}],
    ['Jazyk','[data-rd-locale-trigger]',()=>viaTab('#nx-notification-bell','[data-rd-locale-trigger]')],
    ['Téma','[data-rd-theme-trigger]',()=>viaTab('[data-rd-locale-trigger]','[data-rd-theme-trigger]')],
    ['Odhlásiť','.rd-header__toolbar-item--logout',()=>viaTab('[data-rd-theme-trigger]','.rd-header__toolbar-item--logout')],
    ['Projekty','#nx-level2 a[data-nx-level2="projekty"]',async()=>{
      await page.locator('#nx-level2 a[aria-current]').focus();
      for(let i=0;i<12 && !await page.evaluate(()=>document.activeElement?.dataset.nxLevel2==='projekty');i++)await page.keyboard.press('ArrowRight');
      return page.evaluate(()=>document.activeElement?.dataset.nxLevel2==='projekty');}]];
  // The lens: Tab from Nexus reaches it, pointing or focus opens its panel (rd-header-search) and hides its
  // name (the panel names itself, as for alerts, language and theme); Escape closes it and keeps focus on the lens.
  {
    const lens='#nx-search-trigger',open=()=>page.evaluate(()=>document.querySelector('#nx-search-trigger').getAttribute('aria-expanded')==='true' &&
      document.querySelector('#nx-search-panel').getClientRects().length>0);
    await page.mouse.move(width/2,height-120);
    if(!await viaTab('.nx-level1 a[aria-label="Nexus"]',lens))check(false,'Hľadať: not reached by keyboard');
    else{
      check(await open(),'Hľadať focus: panel not open');
      await opacity(lens,'0','Hľadať focus: name shown over the open panel');
      await page.keyboard.press('Escape');
      check(!await open() && await page.evaluate(()=>document.activeElement?.id==='nx-search-trigger'),'Hľadať: Escape does not close the panel with focus on the lens');
    }
    await page.evaluate(()=>document.activeElement?.blur());
    const b=await page.locator(lens).boundingBox();
    await page.mouse.move(b.x+b.width/2,b.y+b.height/2);
    await page.waitForFunction(()=>document.querySelector('#nx-search-trigger').getAttribute('aria-expanded')==='true',null,{timeout:5000})
      .catch(()=>check(false,'Hľadať hover: panel not open'));
    await opacity(lens,'0','Hľadať hover: name shown over the open panel');
    await page.mouse.move(width/2,height-120);
    await page.waitForFunction(()=>document.querySelector('#nx-search-trigger').getAttribute('aria-expanded')==='false',null,{timeout:5000})
      .catch(()=>check(false,'Hľadať: panel stays after the pointer left'));
  }
  for(const [name,sel,reach] of keyboard){
    if(!await reach()){check(false,`${name}: not reached by keyboard`);continue;}
    if(!await opacity(sel,'1',`${name} focus: name not shown`))continue;
    tipCheck(await page.evaluate(tipState,sel),`${name} focus`);
    await page.keyboard.press('Escape');
    await opacity(sel,'0',`${name}: Escape does not hide the focused name`);
    check((await page.evaluate(tipState,sel)).focus,`${name}: Escape moved focus away from the icon`);
  }
  if(narrow)check(await page.evaluate(()=>getComputedStyle(document.querySelector('.nx-level1 a[aria-current] .nx-tip')).opacity)==='1','open agenda name hidden after Escape');
  await headerPanels(page,width,check,opacity);
  // Focus and pointer together (R7, WCAG 1.4.13), as in check_layout_a1.cjs for sign out: a name
  // dismissed with Escape stays hidden until focus and the pointer have both left the host.
  // Tab into the band lands on its roving stop; the arrows then reach the item.
  const viaArrows=slug=>async()=>{
    await page.locator('#nx-level2 a[tabindex="0"]').focus();await page.keyboard.press('Shift+Tab');await page.keyboard.press('Tab');
    for(let i=0;i<12 && !await page.evaluate(s=>document.activeElement?.dataset.nxLevel2===s,slug);i++)await page.keyboard.press('ArrowRight');
    return page.evaluate(s=>document.activeElement?.dataset.nxLevel2===s,slug);};
  const combined=[['Domov','.nx-level1 a[aria-label="Domov"]',()=>viaTab('.rd-header__logo','.nx-level1 a[aria-label="Domov"]')],
    ['Projekty','#nx-level2 a[data-nx-level2="projekty"]',viaArrows('projekty')],
    ['Kvalita a súlad','#nx-level2 a[data-nx-level2="kvalita"]',viaArrows('kvalita')]];
  for(const [name,sel,reach] of combined){
    const away=[width/2,height-120];
    const stays=async what=>{await frames(page);await page.waitForTimeout(80);await frames(page);
      const d=await page.evaluate(sel=>{const h=document.querySelector(sel);
        return {hidden:getComputedStyle(h.querySelector('.nx-tip')).opacity==='0',focus:document.activeElement===h || h.contains(document.activeElement)};},sel);
      check(d.hidden,`${name} combined ${what}: dismissed name came back`);return d;};
    await page.mouse.move(...away);
    if(!await reach()){check(false,`${name} combined: not reached by Tab`);continue;}
    if(!await opacity(sel,'1',`${name} combined: focused name not shown`))continue;
    const t=await page.evaluate(tipState,sel),cx=(t.left+t.right)/2,cy=(t.top+t.bottom)/2;
    await page.mouse.move(cx,cy,{steps:6});
    await opacity(sel,'1',`${name} combined: name not shown under the pointer`);
    await page.keyboard.press('Escape');
    await opacity(sel,'0',`${name} combined: Escape does not hide the name`);
    check((await stays('Escape')).focus,`${name} combined: Escape moved focus away from the icon`);
    await page.locator(sel).evaluate(h=>{h.dispatchEvent(new PointerEvent('pointerleave'));h.dispatchEvent(new PointerEvent('pointerout',{bubbles:true}));});
    check((await stays('synthetic pointerleave and pointerout')).focus,`${name} combined: focus left after pointerleave`);
    await page.mouse.move(...away);
    await stays('pointer left, focus kept');
    await page.mouse.move(cx,cy,{steps:4});
    await stays('pointer back, focus kept');
    await page.keyboard.press('Tab');
    check(!(await stays('Tab away while pointed at')).focus,`${name} combined: Tab did not move focus away`);
    await page.mouse.move(...away);
    await page.waitForFunction(sel=>!document.querySelector(sel).hasAttribute('data-tip-dismissed'),sel,{timeout:5000})
      .catch(()=>check(false,`${name} combined: dismissal not cleared after focus and pointer left`));
    await page.keyboard.press('Shift+Tab');
    check(await page.evaluate(sel=>{const h=document.querySelector(sel);return document.activeElement===h || h.contains(document.activeElement);},sel),
      `${name} combined: Shift+Tab does not return to the icon`);
    await opacity(sel,'1',`${name} combined: name not shown when focused again`);
  }
}
(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  try{
    for(const theme of themes)for(const width of widths){await run(browser,theme,width,failures);console.log('checked',theme[0],width);}
    await forced(browser,failures);console.log('checked forced-colors 1440/390');
    await touch(browser,failures);
    await overviewFirst(browser,failures);
    await lateModule(browser,failures);
    await unknownCounts(browser,failures);
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} menu checks`);process.exitCode=1;}
  else console.log(`PASS A2 menu: ${themes.length} themes x ${widths.join('/')} px, forced colors 1440/390 and touch, G.22 band of 12, kind places, Prehľad tiles, Domov and Prehľad, Prehľad tiles first below 900 px, late module after Back, unknown and zero counts, level 3 records, icon names (WCAG 1.4.13); screenshots ${shots?'in '+shots:'not written (NEXUS_SHOTS unset)'}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
