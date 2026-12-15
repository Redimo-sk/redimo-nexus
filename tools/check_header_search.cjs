// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B2b-2 check: the record search lives under the header lens as the catalogue element rd-header-search
// (foundation/header-search.js and .css, pinned Studio bytes). The left box has no search field and the
// document has exactly one input[type=search] (#search). The panel opens by click, mouse hover and keyboard
// focus; the lens carries aria-controls (the panel id) and aria-expanded; moving the pointer onto the field
// keeps it open and Esc closes it and returns focus to the lens (WCAG 2.1 SC 1.4.13); the field filters the
// left-box records as before; the typed text stays after closing and reopening; nothing overflows sideways.
// Runs at 1440 px, 375 px, 320 px in Arabic (rtl), with forced colours, with touch, and without
// Element.checkVisibility() (Safari before 17.4). NEXUS_MUTATE=left|controls|focusout|pin|inside checks that the check fails.
// Run with the same Playwright and installed Chrome as check_layout_b1.cjs; no external host is contacted.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=process.env.NEXUS_SHOTS ? path.resolve(process.env.NEXUS_SHOTS) : null;
const mutate=process.env.NEXUS_MUTATE || '';
const origin='https://nexus.invalid';
const headerPins={"clean":"5a7e0c2e0ed880dbe4994b1c47d32cb2d5dd794e663ab4cfb42453c5a66396c2","focusout":"ef43849946910e848ee2931de8a392e8b588a0dbfb7352bfc4baf3df9365c7fb","pin":"269d044b0a8040af22910d099e6da08ccb3cff91866e33b9b410cc0eea154882","inside":"c43adc85b5c780013ea600176955d30e7fd9841cf5b698b942d4f268b653c24e"};
const headerMutations={"focusout":["pinned = false;\n        if (!mouseInside) show(false);","show(false);"],"pin":["        pinned = false;\n        if (!mouseInside) show(false);","        if (!mouseInside) show(false);"],"inside":["        if (event.pointerType === 'mouse') mouseInside = false;\n",""]};
const sha=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
const responsePin=Object.hasOwn(headerMutations,mutate)?headerPins[mutate]:headerPins.clean;
// R7 A8 v3 N9: modules that import open() (check_agent_result_host.cjs) keep their own NEXUS_MUTATE values and get no
// header-search.js pin; only this check's own run validates the mutation name and pins the served header-search.js,
// so a change to header-search.js needs new headerPins here and nowhere else.
let pinHeader=false;
// The same document policy the console sends when no terminal origin is configured (foundation/nexus.py console_csp).
const csp="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
const probe='Značka <b>tučná</b>';
const chats=Array.from({length:8},(_,i)=>({id:100+i,kind:'chat',name:'Syntetický rozhovor '+(i+1),detail:'Vlákno.',recipients:[]}));
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'},{code:'task',label:'Úlohy'}],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis.',recipients:[]},...chats,
     {id:109,kind:'chat',name:probe,detail:'Syntetický opis.',recipients:[]},
     {id:200,kind:'task',name:'Úloha kontrola',detail:'Syntetická úloha.'}],l0_providers:[],message:[],link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const height=820;
async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}
// Mutations change only the served copy, never the source file.
function served(name,body){
  // A8 N4. Change only this intercepted response. Neither file nor manifest is changed.
  if(name==='header-search.js'){
    if(sha(body)!==headerPins.clean)throw Error('unexpected Studio header-search.js');
    if(!Object.hasOwn(headerMutations,mutate))return body;
    const [before,after]=headerMutations[mutate],s=body.toString('utf8');
    if(s.split(before).length!==2)throw Error('ambiguous '+mutate+' mutation');
    const changed=Buffer.from(s.replace(before,after));
    if(sha(changed)!==responsePin || responsePin===headerPins.clean)throw Error('mutation pin mismatch');
    return changed;
  }
  if(name==='app.js' && mutate==='agent-name'){
    const source=body.toString('utf8');
    return source.replace('agent_id:agent.id,provider:agent.provider,name:agent.name',
      'agent_id:agent.name,provider:agent.provider,name:agent.name');
  }
  if(name!=='index.html')return body;
  let html=body.toString('utf8');
  if(mutate==='left')html=html.replace('<nav aria-label="Položky"','<label><span class="nx-field-label">Vyhľadať záznam</span> <input id="search-left" type="search"/></label>\n<nav aria-label="Položky"');
  if(mutate==='controls')html=html.replace('aria-controls="nx-search-panel" ','');
  return html;
}
async function open(browser,width,{forced=false,legacy=false,touch=false,lang=null}={}){
  const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',offline:true,permissions:[],reducedMotion:'reduce',
    forcedColors:forced?'active':'none',hasTouch:touch,isMobile:false});
  const foreign=[];
  await ctx.routeWebSocket('**/*',ws=>{foreign.push('websocket');ws.close();});
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin!==origin){foreign.push(u.origin+u.pathname);return r.abort();}
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      try{
        const headers=name==='index.html'?{'Content-Security-Policy':csp}:undefined;
        return await r.fulfill({body:served(name,await fs.readFile(path.join(assets,name))),contentType:mime[path.extname(name)]||'application/octet-stream',headers});
      }catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(([s,l])=>{
    window.__cspViolations=[];
    document.addEventListener('securitypolicyviolation',e=>{window.__cspViolations.push(e.violatedDirective+' '+(e.blockedURI||''));});
    sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');
    if(l)localStorage.setItem('redimo-preferred-locale',l);},[session,lang]);
  if(legacy)await ctx.addInitScript(()=>{delete Element.prototype.checkVisibility;});
  const page=await ctx.newPage();
  page.__foreign=foreign;
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  page.on('request',req=>{try{const u=new URL(req.url());if(u.origin!==origin)foreign.push(u.origin+u.pathname);}catch{}});
  const js=pinHeader ? page.waitForResponse(resp=>new URL(resp.url()).pathname==='/header-search.js' && resp.status()===200,{timeout:15000}) : null;
  const [headerResponse]=await Promise.all([js,page.goto(origin+'/#/nexus/rozhovory')]);
  if(pinHeader){
    const actualPin=sha(await headerResponse.body());
    if(actualPin!==responsePin)throw Error('browser did not receive expected header-search.js');
    page.__a8Pin=actualPin;
  }
  // Wait on DOM state without injecting a polling function into the CSP-protected page.
  await page.locator('main[data-nx-box]').waitFor({state:'attached'});
  await page.locator('#nav a').first().waitFor({state:'attached'});
  await page.locator('#nx-logout:not([hidden])').waitFor({state:'attached'});
  if(lang)await page.locator('html[dir="rtl"]').waitFor({state:'attached'});
  await page.evaluate(()=>document.fonts.ready.then(()=>true));
  await settle(page);
  return {ctx,page,errors};
}
async function noteSecurity(page,errors){
  const violations=await page.evaluate(()=>window.__cspViolations||[]);
  for(const item of violations)if(!errors.includes('CSP '+item))errors.push('CSP '+item);
  for(const item of page.__foreign||[])if(!errors.includes('foreign '+item))errors.push('foreign '+item);
}
async function settle(page){
  await page.evaluate(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})))
    .then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))));
}
// State read without Element.checkVisibility(), so the legacy run measures the same way.
const state=page=>page.evaluate(()=>{
  const shown=n=>!!n && n.getClientRects().length>0 && getComputedStyle(n).visibility!=='hidden';
  const lens=document.querySelector('#nx-search-trigger'),field=document.querySelector('#search');
  const panelId=lens?.getAttribute('aria-controls'),panel=panelId ? document.getElementById(panelId) : null;
  const r=field?.getBoundingClientRect();
  const atField=r && r.width>0 ? document.elementFromPoint(r.left+r.width/2,r.top+r.height/2) : null;
  const doc=document.scrollingElement;
  return {
    searches:document.querySelectorAll('input[type="search"]').length,
    leftSearch:document.querySelectorAll('aside.sidebar input, aside.sidebar label').length,
    inHost:!!field?.closest('rd-header-search [data-rd-search-panel]') && !!field?.closest('header.rd-header'),
    ready:document.querySelector('rd-header-search')?.hasAttribute('data-rd-search-ready') ?? false,
    controls:panelId,controlsPanel:!!panel && panel.contains(field),expanded:lens?.getAttribute('aria-expanded'),
    lensShown:shown(lens),open:shown(panel) && shown(field),onTop:atField===field || !!atField && field.contains(atField),
    focus:document.activeElement?.id || document.activeElement?.tagName,value:field?.value,
    records:[...document.querySelectorAll('#nav a[data-nx-record]')].map(a=>a.textContent.trim()),
    overflow:[doc.scrollWidth,doc.clientWidth],
    panel:panel ? (({left,right,top,bottom})=>({left,right,top,bottom}))(panel.getBoundingClientRect()) : null,
    vw:document.documentElement.clientWidth,dir:document.documentElement.dir||'ltr'
  };
});
async function run(browser,width,failures,options={}){
  const label=`${width}${options.lang?'-'+options.lang:''}${options.forced?'-fc':''}${options.touch?'-touch':''}${options.legacy?'-legacy':''}`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const {ctx,page,errors}=await open(browser,width,options);
  try{
    const mark=await page.evaluate(probe=>{
      const a=[...document.querySelectorAll('#nav a')].find(n=>n.textContent.includes(probe));
      const bad=[...document.querySelectorAll('#nav a[href]')].map(n=>n.getAttribute('href')).filter(h=>/^(javascript:|data:)/i.test(h||''));
      return {text:a?.textContent.trim()||'',href:a?.getAttribute('href')||'',tag:!!a?.querySelector('b'),bad};
    },probe);
    check(mark.text===probe && mark.href==='#/nexus/rozhovory/109' && !mark.tag && !mark.bad.length,`synthetic link ${JSON.stringify(mark)}`);
    let s=await state(page);
    if(options.legacy)check(await page.evaluate(()=>!('checkVisibility' in Element.prototype)),'checkVisibility still present');
    if(options.lang)check(s.dir==='rtl',`direction ${s.dir}`);
    check(s.searches===1,`input[type=search] count ${s.searches}`);
    check(s.leftSearch===0,`the left box still has a search field (${s.leftSearch})`);
    check(s.inHost && s.ready,`field is not in the ready rd-header-search panel ${JSON.stringify([s.inHost,s.ready])}`);
    check(!!s.controls && s.controlsPanel,`lens aria-controls "${s.controls}" does not name the field's panel`);
    check(s.lensShown && s.expanded==='false' && !s.open,`closed at start ${JSON.stringify(s)}`);
    const lens=page.locator('#nx-search-trigger'),field=page.locator('#search');
    if(!options.touch){
      // R7 N1. A click (unlike hover) pins the lens. With a stationary mouse over the
      // input, Tab releases the pin, but only pointerleave may close this preview.
      const probe=async()=>{
        await settle(page);
        const snapshot=await state(page);
        return {...await page.evaluate(()=>{
          const host=document.querySelector('rd-header-search');
          return {outside:!host.contains(document.activeElement),mouseOnField:document.querySelector('#search').matches(':hover'),mouseInHost:host.matches(':hover')};
        }),open:snapshot.open,expanded:snapshot.expanded,focus:snapshot.focus};
      };
      const is=(x,open)=>x.open===open && x.expanded===String(open);
      await lens.click();
      const click=await probe();
      check(is(click,true) && click.focus==='search','N1.click '+JSON.stringify(click));
      await field.hover();
      const hover=await probe();
      check(is(hover,true) && hover.focus==='search' && hover.mouseOnField,'N1.hover '+JSON.stringify(hover));
      await page.keyboard.press('Tab');
      const tab=await probe();
      check(tab.outside && tab.mouseOnField && is(tab,true),'N1.tab '+JSON.stringify(tab));
      await page.mouse.move(1,height-2);
      const leave=await probe();
      check(leave.outside && !leave.mouseInHost && is(leave,false),'N1.leave '+JSON.stringify(leave));
      // If the previous assertion failed, reset visible state with Escape. No new
      // mouse input: the next keyboard departure must not inherit stale mouseInside.
      if(leave.open){await page.keyboard.press('Escape');await settle(page);}
      await page.keyboard.press('Shift+Tab');
      const back=await probe();
      check(!back.mouseInHost && back.focus==='nx-search-trigger' && is(back,true),'N2.back '+JSON.stringify(back));
      await page.keyboard.press('Shift+Tab');
      const away=await probe();
      check(away.outside && !away.mouseInHost && is(away,false),'N2.away '+JSON.stringify(away));
      console.log('A8 '+JSON.stringify({label,mutation:mutate||'clean',received:page.__a8Pin,click,hover,tab,leave,back,away}));
      if(away.open){await page.keyboard.press('Escape');await settle(page);}
    }else console.log('A8 '+JSON.stringify({label,mutation:mutate||'clean',received:page.__a8Pin,touch:true}));
    // 1. Click (or tap): opens, focus in the field; a second activation closes and returns focus to the lens.
    if(options.touch)await lens.tap();else await lens.click();
    await settle(page);s=await state(page);
    check(s.expanded==='true' && s.open && s.onTop && s.focus==='search',`click/tap open ${JSON.stringify(s)}`);
    check(s.panel && s.panel.left>=-.5 && s.panel.right<=s.vw+.5,`panel outside the viewport ${JSON.stringify(s.panel)} vw ${s.vw}`);
    check(s.overflow[0]<=s.overflow[1],`horizontal overflow when open ${s.overflow}`);
    await shot(page,`b2b2-${label}-open.png`);
    // The second activation of the lens closes the panel and returns the focus to the lens (R7 84026235, B12).
    if(options.touch)await lens.tap();else await lens.click();
    await settle(page);s=await state(page);
    check(s.expanded==='false' && !s.open && s.focus==='nx-search-trigger',`second activation ${JSON.stringify(s)}`);
    if(options.touch)await lens.tap();else await lens.click();
    await settle(page);s=await state(page);
    check(s.expanded==='true' && s.open && s.focus==='search',`open again ${JSON.stringify(s)}`);
    // 2. Search filters the left-box records as before (also opens the menu box below 900 px).
    await field.fill('kontrola');await settle(page);
    s=await state(page);
    check(s.records.join()==='Úloha kontrola',`filter "kontrola": ${JSON.stringify(s.records)}`);
    await field.fill('rozhovor 1');await settle(page);
    s=await state(page);
    check(JSON.stringify(s.records)===JSON.stringify(['Syntetický rozhovor 1']),`filter "rozhovor 1": ${JSON.stringify(s.records)}`);
    const shownBox=await page.evaluate(()=>{const n=document.querySelector('main > .sidebar');return n.getClientRects().length>0 && n.getBoundingClientRect().width>40;});
    check(shownBox,'the filtered menu is not shown');
    check(s.open && s.focus==='search',`typing closed the panel ${JSON.stringify(s)}`);
    // 3. Esc closes and returns focus to the lens; the text stays.
    await page.keyboard.press('Escape');await settle(page);s=await state(page);
    check(s.expanded==='false' && !s.open && s.focus==='nx-search-trigger',`Esc ${JSON.stringify(s)}`);
    check(s.value==='rozhovor 1',`text lost after closing: "${s.value}"`);
    // 4. Keyboard: Tab away and back to the lens opens by focus; Enter keeps it open with focus in the field.
    await page.keyboard.press('Shift+Tab');await settle(page);
    s=await state(page);check(!s.open && s.expanded==='false',`focus leaving did not close ${JSON.stringify(s)}`);
    await page.keyboard.press('Tab');await settle(page);s=await state(page);
    check(s.focus==='nx-search-trigger' && s.open && s.expanded==='true',`keyboard focus open ${JSON.stringify(s)}`);
    await page.keyboard.press('Enter');await settle(page);s=await state(page);
    check(s.open && s.focus==='search' && s.value==='rozhovor 1',`Enter on the lens ${JSON.stringify(s)}`);
    await page.keyboard.press('Escape');await settle(page);
    if(!options.touch){
      // 5. Mouse hover opens; moving onto the field keeps it (SC 1.4.13); leaving closes it.
      await page.evaluate(()=>document.activeElement?.blur());
      await page.mouse.move(1,height-2);await settle(page);
      const box=await lens.boundingBox();
      await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await settle(page);
      s=await state(page);check(s.open && s.expanded==='true',`hover open ${JSON.stringify(s)}`);
      // CEO 7. 12.: the cursor is in the field at once, so typing can start without a click.
      check(s.focus==='search',`hover did not put the cursor into the field ${JSON.stringify(s)}`);
      // The field itself is visible: its own edge contrasts at least 3:1 with the panel (WCAG 1.4.11).
      const edge=await field.evaluate(f=>{
        const lum=c=>{const m=c.match(/[\d.]+/g).map(Number);const [r,g,b]=m.slice(0,3).map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4;});return .2126*r+.7152*g+.0722*b;};
        const s=getComputedStyle(f),p=getComputedStyle(f.closest('[data-rd-search-panel]'));
        const [x,y]=[lum(s.borderTopColor),lum(p.backgroundColor)].sort((a,b)=>b-a);
        return {width:parseFloat(s.borderTopWidth),style:s.borderTopStyle,ratio:+((x+.05)/(y+.05)).toFixed(2)};});
      check(options.forced || (edge.width>=1 && edge.style!=='none' && edge.ratio>=3),`the search field has no visible edge ${JSON.stringify(edge)}`);
      const f=await field.boundingBox();
      await page.mouse.move(f.x+f.width/2,f.y+f.height/2,{steps:8});await settle(page);
      s=await state(page);check(s.open && s.onTop,`pointer on the field closed it ${JSON.stringify(s)}`);
      // Esc with the pointer still resting on the field closes at once and returns the focus to the lens (B12).
      await page.keyboard.press('Escape');await settle(page);s=await state(page);
      check(!s.open && s.expanded==='false' && s.focus==='nx-search-trigger',`Esc under a resting pointer ${JSON.stringify(s)}`);
      // Open again by hover (the focus Esc left on the lens released first, as at the start of this block),
      // then leaving with the pointer closes it.
      await page.mouse.move(1,height-2);await settle(page);
      await page.evaluate(()=>document.activeElement?.blur());
      await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await settle(page);
      await page.mouse.move(f.x+f.width/2,f.y+f.height/2,{steps:8});await settle(page);
      s=await state(page);check(s.open && s.expanded==='true',`hover reopen ${JSON.stringify(s)}`);
      // A8: the focus leaves while the pointer stays on the field: the panel stays open until the pointer leaves.
      await page.evaluate(()=>document.activeElement?.blur());await settle(page);
      s=await state(page);check(s.open && s.expanded==='true' && s.focus!=='search',`focus leaving under the pointer closed it ${JSON.stringify(s)}`);
      await page.mouse.move(1,height-2);await settle(page);
      s=await state(page);check(!s.open && s.expanded==='false' && s.focus!=='search',`pointer leaving did not close ${JSON.stringify(s)}`);
    }
    // 6. Reopen: the text is still there and the filter still applies.
    if(options.touch)await lens.tap();else await lens.click();
    await settle(page);s=await state(page);
    check(s.open && s.value==='rozhovor 1' && JSON.stringify(s.records)===JSON.stringify(['Syntetický rozhovor 1']),`reopen ${JSON.stringify(s)}`);
    // Enter in the field opens the first record it left, as before.
    await field.press('Enter');
    await page.waitForURL('**/#/nexus/rozhovory/100',{timeout:5000}).catch(()=>{});
    check(await page.evaluate(()=>location.hash)==='#/nexus/rozhovory/100','Enter did not open the first record');
    // Clearing restores every record.
    if(!(await state(page)).open){if(options.touch)await lens.tap();else await lens.click();await settle(page);}
    await field.fill('');await settle(page);s=await state(page);
    check(s.records.length===11,`clearing the search leaves ${s.records.length} records`);
    await page.keyboard.press('Escape');await settle(page);
    s=await state(page);
    check(s.overflow[0]<=s.overflow[1],`horizontal overflow ${s.overflow}`);
    check(s.searches===1,`input[type=search] count at the end ${s.searches}`);
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
    return label;
  }finally{await ctx.close();}
}
module.exports={open,data,origin,noteSecurity};
if(require.main===module) (async()=>{
  if(mutate && !Object.hasOwn(headerMutations,mutate) && !['left','controls'].includes(mutate))throw Error('unknown mutation');
  pinHeader=true;
  if(shots)await fs.mkdir(shots,{recursive:true});
  // A mutation must change the served copy, otherwise the run would prove nothing.
  served('header-search.js',await fs.readFile(path.join(assets,'header-search.js')));
  const browser=await chromium.launch({...(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'}),headless:true,args:['--disable-background-networking','--disable-sync',
     '--disable-extensions','--disable-component-update','--no-default-browser-check','--no-first-run',
     '--host-resolver-rules=MAP * ~NOTFOUND','--disable-features=MediaRouter,OptimizationHints,AutofillServerCommunication']});
  console.log('Chrome '+browser.version());
  const failures=[];
  const runs=[[1440],[375],[320,{lang:'ar'}],[1440,{lang:'ar'}],[1440,{forced:true}],[375,{touch:true}],[1440,{legacy:true}],[375,{legacy:true}]];
  try{for(const [w,o] of runs){
    try{console.log('run '+await run(browser,w,failures,o));}
    catch(err){failures.push(`${w} ${JSON.stringify(o||{})}: ${err.message.split('\n')[0]}`);}
  }}
  finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} header search checks${mutate?' (mutation '+mutate+')':''}`);process.exitCode=1;}
  else console.log(`PASS header search: one input[type=search] under the lens (rd-header-search), none in the left box, open by click, hover and keyboard, aria-controls/aria-expanded, pointer on the field keeps it, Esc closes and returns focus, filter and Enter as before, text kept, no overflow; ${runs.length} runs${mutate?' (mutation '+mutate+')':''}, screenshots ${shots?'in '+shots:'not written (NEXUS_SHOTS unset)'}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
