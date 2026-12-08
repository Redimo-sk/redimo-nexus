// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// A2 router check (R7 A2-r2): one click adds at most one history entry, also for a link the router
// rewrites and for the item already open; a module that arrives late draws or reports only while its
// address is still open (also when the address changed before its hashchange); the first route is the
// address open once /state has loaded, and an access ticket never stays in the address; level 1 marks
// Domov or Nexus from the router; in forced colours the floating name of the open icon keeps Canvas and
// CanvasText; at 320 and 390 CSS px the band of the twelve A2d items (G.22) wraps: every level-2 item is
// reachable by pointer, touch and keyboard without the page or the band scrolling sideways and the open
// item is whole with its icon (level 2 shows icons only; the name is its accessible name and floating name).
// Run with the same Playwright and installed Chrome as check_menu_a2.cjs.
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
const message=[{id:1,thread:37,body:'Skúšobná správa',created_at:'2026-02-01 09:00:00',attachments:[]}];
const records=[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.'},
  {id:38,kind:'chat',name:'Druhý rozhovor',detail:'Syntetické vlákno.',recipients:[]},
  {id:60,kind:'task',name:'Úloha zálohovanie',detail:'Syntetická úloha.'},
  {id:70,kind:'project',name:'Projekt Alfa',detail:'Syntetický projekt.'},
  {id:80,kind:'rule',name:'Syntetické pravidlo',detail:'Syntetický text.'}];
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,
   kind:[{code:'chat',label:'Rozhovory'},{code:'task',label:'Úlohy'},{code:'project',label:'Projekty'},{code:'rule',label:'DNA Redimo.sk'},{code:'subscription',label:'Predplatné'}],
   item:records,l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra\n\nSyntetický text.',attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false},'/bootstrap-access':{open:true,verified_device:false},
 '/vector-documents':{approved:0}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
// The twelve level-2 items of G.22 (A2d), in band order, as in check_menu_a2.cjs.
const level2=[['prehlad','Prehľad'],['rozhovory','Rozhovory a úlohy'],['organizacia','Organizácia'],['zariadenia','Zariadenia'],
  ['projekty','Projekty'],['schopnosti','Schopnosti'],['limity','Limity a platby'],['pamat','Pamäť a znalosti'],
  ['zasady','Zásady a pravidlá'],['kvalita','Kvalita a súlad'],['bezpecnost','Bezpečnosť'],['prevadzka','Prevádzka']];
const height=820;
// A promise that settles within ms, else fails with what.
const within=(promise,ms,what)=>{let t;return Promise.race([promise,new Promise((_,no)=>{t=setTimeout(()=>no(Error(what+` within ${ms} ms`)),ms);})]).finally(()=>clearTimeout(t));};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
// hooks: pathname -> async (route) => handled (true) or not; a hook can delay or fail one request.
async function context(browser,width,{hooks={},extra={}}={}){
  const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',colorScheme:'light',...extra});
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
    if(hooks[u.pathname] && await hooks[u.pathname](r))return;
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      try{return await r.fulfill({body:await fs.readFile(path.join(assets,name)),contentType:mime[path.extname(name)]||'application/octet-stream'});}catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(s=>{
    sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');localStorage.setItem('redimo-theme','light');
  },session);
  return ctx;
}
const frames=page=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
// Domov (#/) marks no level-2 item and no entry (A2d): it is drawn once Domov is marked in level 1.
async function settled(page){
  await page.waitForFunction(()=>(location.hash==='#/' ? document.querySelector('.nx-level1 a[href="#/"][aria-current="location"]') && document.querySelector('#content h1') :
    document.querySelector('#nx-level2 a[aria-current="location"]') && document.querySelector('#nav a[aria-current="page"]')) && document.fonts.status==='loaded' &&
    document.documentElement.style.getPropertyValue('--nx-level2-h'),null,{timeout:5000});
  await frames(page);
}
async function open(page,hash=''){await page.goto(origin+'/'+hash);await settled(page);}
const where=page=>page.evaluate(()=>({hash:location.hash,length:history.length,
  level1:[...document.querySelectorAll('.nx-level1 a[aria-current]')].map(a=>a.getAttribute('aria-label')+':'+a.getAttribute('aria-current')),
  level2:document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2,
  heading:document.querySelector('#content h1')?.textContent.trim(),status:document.querySelector('#status').textContent}));
const waitHash=(page,hash)=>page.waitForFunction(h=>location.hash===h,hash,{timeout:5000});

// 1. History: one click is at most one Back; a click on the open item adds nothing.
async function historyChecks(browser,failures){
  const check=(ok,what)=>{if(!ok)failures.push('history: '+what);};
  const ctx=await context(browser,1440);
  try{
    const page=await ctx.newPage();
    const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await open(page,'#/nexus/prehlad');
    let s=await where(page);const start=s.hash,base=s.length;
    check(start==='#/nexus/prehlad',`Prehľad opens at ${start}`);
    // A level-2 link the router rewrites: #/nexus/rozhovory -> #/nexus/rozhovory/rozhovory.
    const band=page.locator('#nx-level2 a[data-nx-level2="rozhovory"]');
    check(await band.getAttribute('href')==='#/nexus/rozhovory','level-2 link is not the short address');
    await band.click();
    await waitHash(page,'#/nexus/rozhovory/rozhovory');
    s=await where(page);check(s.length===base+1,`first click added ${s.length-base} entries`);
    await band.dblclick();
    await frames(page);
    s=await where(page);
    check(s.length===base+1 && s.hash==='#/nexus/rozhovory/rozhovory',`double click on the open item: ${s.length-base} entries, ${s.hash}`);
    await page.goBack();
    await page.waitForFunction(h=>location.hash===h && document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2==='prehlad',start,{timeout:5000})
      .catch(()=>check(false,'one Back after the double click does not return to Prehľad'));
    s=await where(page);check(s.heading==='Prehľad' && s.level2==='prehlad',`after Back: ${JSON.stringify(s)}`);
    await page.goForward();await waitHash(page,'#/nexus/rozhovory/rozhovory');
    // Level 1: Nexus (#/nexus -> the landing record) and Domov (#/), each clicked twice.
    s=await where(page);let n=s.length;
    const nexus=page.locator('.nx-level1 a[aria-label="Nexus"]'),home=page.locator('.nx-level1 a[aria-label="Domov"]');
    await nexus.click();await waitHash(page,'#/nexus/rozhovory/37');
    await nexus.click();await frames(page);
    s=await where(page);check(s.length===n+1 && s.hash==='#/nexus/rozhovory/37',`Nexus clicked twice: ${s.length-n} entries, ${s.hash}`);
    check(s.level1.join()==='Nexus:location',`level 1 on Nexus: ${s.level1}`);
    await home.click();await waitHash(page,'#/');
    await home.click();await frames(page);
    // Domov opens the dashboard of Prehľad under its own address and marks no level-2 item (A2d).
    s=await where(page);check(s.length===n+2 && s.level2===undefined && s.heading==='Prehľad',`Domov clicked twice: ${s.length-n-1} entries, ${JSON.stringify(s)}`);
    check(s.level1.join()==='Domov:location',`level 1 on Domov: ${s.level1}`);
    await page.goBack();await waitHash(page,'#/nexus/rozhovory/37');
    s=await where(page);check(s.level1.join()==='Nexus:location',`level 1 after Back from Domov: ${s.level1}`);
    // A level-3 record, clicked twice (from a new load, so no forward entries remain).
    await open(page,'#/nexus/rozhovory/37');
    n=(await where(page)).length;
    const record=page.locator('#nav a[data-nx-record="60"]');
    await record.click();await waitHash(page,'#/nexus/rozhovory/60');
    await record.click();await frames(page);
    s=await where(page);check(s.length===n+1,`record clicked twice: ${s.length-n} entries`);
    await page.goBack();await waitHash(page,'#/nexus/rozhovory/37');
    // Level 1 from the address: a new load of #/ marks Domov and keeps #/; another address marks Nexus.
    await open(page,'#/');
    s=await where(page);check(s.hash==='#/' && s.level1.join()==='Domov:location' && s.level2===undefined && s.heading==='Prehľad',`load of #/: ${JSON.stringify(s)}`);
    await open(page,'#/nexus/projekty');
    s=await where(page);check(s.level1.join()==='Nexus:location',`load of #/nexus/projekty: level 1 ${s.level1}`);
    const html=await fs.readFile(path.join(assets,'index.html'),'utf8');
    const nav=html.match(/<nav class="nx-level1"[\s\S]*?<\/nav>/)?.[0] || '';
    check(nav && !/aria-current/.test(nav),'index.html marks a level-1 item itself');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
}

// 2. A module held (page.route) until the page left or stayed: success and failure.
// Waiting: the page imports the same module itself; the app's own import settles first, then two frames.
async function lateModules(browser,failures){
  const cases=[
    ['katalog','/design-catalog.js','Dizajnový katalóg','Katalóg sa nepodarilo otvoriť.','prevadzka','instalacia','#/nexus/prevadzka/zdroj'],
    ['kalendar','/subscription-calendar.js','Kalendár platieb','Kalendár sa nepodarilo načítať.','limity','predplatne','#/nexus/limity/predplatne']];
  for(const [entry,module,heading,error,l2,from,away] of cases)
    for(const fail of [false,true])for(const leave of ['stay','link','pushState']){
      const label=`late ${entry} ${fail?'rejected':'loaded'} ${leave}`;
      const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
      let requested,release;const asked=new Promise(r=>{requested=r;}),released=new Promise(r=>{release=r;});
      const ctx=await context(browser,1440,{hooks:{[module]:async r=>{requested();await released;
        if(fail){await r.fulfill({status:404,contentType:'text/javascript',body:''});return true;}return false;}}});
      try{
        const page=await ctx.newPage();
        const errors=[];page.on('pageerror',e=>errors.push(e.message));
        await open(page,`#/nexus/${l2}/${from}`);
        const before=(await where(page)).heading;
        await page.locator(`#nav a[data-nx-level3="${entry}"]`).click();
        await within(asked,5000,`${label}: ${module} was not requested`);
        if(leave==='link'){
          // A click on another entry: its content is drawn at once.
          const target=away.split('/').pop();
          await page.locator(`#nav a[data-nx-level3="${target}"]`).click();
          await waitHash(page,away);
        }else if(leave==='pushState'){
          // The address changes without a hashchange (as before its event is handled).
          await page.evaluate(h=>history.pushState(null,'',h),away);
        }
        const after=(await where(page)).heading;
        const answered=within(page.waitForResponse(r=>new URL(r.url()).pathname===module,{timeout:5000}),5000,`${label}: the held ${module} was not delivered`);
        release();await answered;
        await page.evaluate(m=>import(m).catch(()=>{}),module);
        await frames(page);await frames(page);
        const s=await where(page);
        if(leave==='stay'){
          if(fail)check(s.status===error && s.heading!==heading,`failure not reported: ${JSON.stringify(s)}`);
          else check(s.heading===heading && s.status==='',`content not drawn: ${JSON.stringify(s)}`);
        }else{
          check(s.heading===after && s.heading!==heading,`late module replaced the newer content (${after} -> ${s.heading}, was ${before})`);
          check(s.status==='',`late module wrote "${s.status}" after leaving`);
          check(s.hash===away,`address ${s.hash}`);
        }
        check(!errors.length,'page errors: '+errors.join(' | '));
      }finally{release();await ctx.close();}
    }
}

// 2b. R7 k2: the project import's refresh (its "Otvoriť aktualizované projekty" button) asks /state; the
// answer is held while the user opens Prehľad. Once it arrives, Prehľad stays: no Projekty content is drawn.
async function importRefresh(browser,failures){
  const check=(ok,what)=>{if(!ok)failures.push('import refresh: '+what);};
  let hold=null,asked,release;
  const requested=new Promise(r=>{asked=r;}),released=new Promise(r=>{release=r;});
  const ctx=await context(browser,1440,{hooks:{'/state':async r=>{
    if(!hold)return false;
    asked();await released;await r.fulfill({json:data['/state']});return true;}}});
  try{
    const page=await ctx.newPage();
    const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await open(page,'#/nexus/projekty');
    const show=page.locator('#content details button',{hasText:'Otvoriť aktualizované projekty'});
    await show.waitFor({state:'attached',timeout:5000});
    check((await where(page)).heading==='Projekty','Projekty did not open');
    await page.locator('#content details summary',{hasText:'Importovať strom projektov'}).click();
    await show.evaluate(b=>{b.hidden=false;});
    hold=true;
    await show.click();
    await within(requested,5000,'import refresh: /state was not requested');
    await page.locator('#nx-level2 a[data-nx-level2="prehlad"]').click();
    await page.waitForFunction(()=>location.hash==='#/nexus/prehlad' && document.querySelector('#content h1')?.textContent.trim()==='Prehľad',null,{timeout:5000})
      .catch(()=>{throw Error('import refresh: Prehľad did not open while /state was held');});
    const answered=page.waitForResponse(r=>new URL(r.url()).pathname==='/state',{timeout:5000})
      .catch(()=>{throw Error('import refresh: the held /state answer was not delivered within 5 s');});
    release();await answered;
    await frames(page);await frames(page);
    const s=await where(page);
    const projects=await page.evaluate(()=>Boolean(document.querySelector('#content details summary')?.textContent.includes('Importovať strom projektov')));
    check(s.heading==='Prehľad' && s.hash==='#/nexus/prehlad',`after the held /state: ${JSON.stringify(s)}`);
    check(!projects,'Projekty content (import) drawn over Prehľad');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{release();await ctx.close();}
}
// 2d. R7 B1k2 finding 1: a record form whose /change answer comes after the user has left. Neither the
// success (the new record is not opened over the other page) nor the failure (no message) acts there.
async function lateChange(browser,failures){
  for(const fail of [false,true]){
    const label='late /change '+(fail?'failure':'success');
    const check=(ok,what)=>{if(!ok)failures.push(label+': '+what);};
    let asked,release;
    const requested=new Promise(r=>{asked=r;}),released=new Promise(r=>{release=r;});
    const ctx=await context(browser,1440,{hooks:{'/change':async r=>{
      asked();await released;
      await r.fulfill(fail?{status:400,json:{}}:{json:{id:70}});return true;}}});
    try{
      const page=await ctx.newPage();
      const errors=[];page.on('pageerror',e=>errors.push(e.message));
      await open(page,'#/nexus/projekty');
      const name=page.locator('#content form input[name="name"]');
      await name.waitFor({state:'visible',timeout:5000});
      await name.fill('Projekt Beta');await name.press('Enter');
      await within(requested,5000,label+': /change was not requested');
      await page.locator('#nx-level2 a[data-nx-level2="prehlad"]').click();
      await page.waitForFunction(()=>location.hash==='#/nexus/prehlad' && document.querySelector('#content h1')?.textContent.trim()==='Prehľad',null,{timeout:5000})
        .catch(()=>{throw Error(label+': Prehľad did not open while /change was held');});
      const answered=page.waitForResponse(r=>new URL(r.url()).pathname==='/change',{timeout:5000})
        .catch(()=>{throw Error(label+': the held /change answer was not delivered within 5 s');});
      release();await answered;
      await sleep(200);await frames(page);await frames(page);
      const s=await where(page);
      check(s.heading==='Prehľad' && s.hash==='#/nexus/prehlad','after the held /change: '+JSON.stringify(s));
      check(s.status==='','message written after leaving: "'+s.status+'"');
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{release();await ctx.close();}
  }
}// 2e. Two /state requests in flight; the older answer arrives last and must not replace the newer
// state. The import is finished through its own controls (example, preview, consent, import). Its
// "Otvoriť aktualizované projekty" button then asks /state and that answer is held. A new project is
// created (its /state answer carries id 71). The held, older answer follows. The project stays as a
// visible link in the project list.
async function staleState(browser,failures){
  const check=(ok,what)=>{if(!ok)failures.push('stale /state: '+what);};
  const created={id:71,kind:'project',name:'Projekt Beta',detail:''};
  const sample=[{id:'sample-garden',name:'Ukážková záhrada',parent:null},{id:'sample-orchard',name:'Ovocný sad',parent:'sample-garden'}];
  const sha='ab'.repeat(32);
  let phase=0,asked,release;
  const requested=new Promise(r=>{asked=r;}),released=new Promise(r=>{release=r;});
  const ctx=await context(browser,1440,{hooks:{
    '/state':async r=>{
      if(phase===1){phase=2;asked();await released;await r.fulfill({json:data['/state']});return true;}
      if(phase===2){await r.fulfill({json:{...data['/state'],item:[...records,created]}});return true;}
      return false;},
    '/change':async r=>{await r.fulfill({json:{id:71}});return true;},
    '/project-import':async r=>{
      let body={};try{body=r.request().postDataJSON()||{};}catch{}
      const plan={sha256:sha,document:{schema:1,projects:sample},already_present:false,links:sample.length-1};
      if(body.op==='preview'){await r.fulfill({json:{...plan,verified_in_db:false}});return true;}
      if(body.op==='import' && body.confirmed===true && body.sha256===sha){await r.fulfill({json:{...plan,verified_in_db:true}});return true;}
      await r.fulfill({status:400,json:{error:'synthetic'}});return true;}}});
  try{
    const page=await ctx.newPage();
    const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await open(page,'#/nexus/projekty');
    await page.locator('#content details summary',{hasText:'Importovať strom projektov'}).click();
    await page.getByRole('button',{name:'Použiť vymyslený príklad',exact:true}).click();
    await page.getByRole('button',{name:'Skontrolovať bez uloženia',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('#content details [role=status]')?.textContent.includes('Náhľad bez zápisu'),null,{timeout:5000});
    await page.getByRole('checkbox',{name:'Potvrdzujem import zobrazených projektov do miestnej databázy.'}).check();
    await page.getByRole('button',{name:'Importovať projekty',exact:true}).click();
    const show=page.locator('#content details button',{hasText:'Otvoriť aktualizované projekty'});
    const revealed=await show.waitFor({state:'visible',timeout:5000}).then(()=>true).catch(()=>false);
    check(revealed,'import did not reveal "Otvoriť aktualizované projekty"');
    if(!revealed)return;
    phase=1;
    await show.click();
    await within(requested,5000,'stale /state: the first /state was not requested');
    const name=page.locator('#content form input[name="name"]');
    await name.fill('Projekt Beta');
    const newer=page.waitForResponse(r=>new URL(r.url()).pathname==='/state',{timeout:5000});
    await name.press('Enter');await newer;
    await page.waitForFunction(()=>document.querySelector('#content h1')?.textContent.trim()==='Projekt Beta',null,{timeout:5000})
      .catch(()=>{throw Error('stale /state: the created project was not opened');});
    const older=page.waitForResponse(r=>new URL(r.url()).pathname==='/state',{timeout:5000})
      .catch(()=>{throw Error('stale /state: the held answer was not delivered within 5 s');});
    release();await older;
    await sleep(200);await frames(page);
    phase=0;
    await page.locator('#nx-level2 a[data-nx-level2="prehlad"]').click();
    await waitHash(page,'#/nexus/prehlad');
    await page.locator('#nx-level2 a[data-nx-level2="projekty"]').click();
    await waitHash(page,'#/nexus/projekty');await frames(page);await frames(page);
    const link=await page.evaluate(()=>{
      const list=document.querySelector('#nav');
      const a=list?.querySelector('a[data-nx-record="71"]');
      if(!a)return {found:false};
      const r=a.getBoundingClientRect();
      return {found:true,href:a.getAttribute('href'),text:a.textContent.trim(),
        inList:a.closest('#nav')===list,
        visible:typeof a.checkVisibility==='function' && a.checkVisibility() && r.width>0 && r.height>0 && r.bottom>0 && r.top<innerHeight};
    });
    check(link.found && link.inList && link.href==='#/nexus/projekty/71' && link.text==='Projekt Beta' && link.visible,
      'the older /state answer replaced the newer state: project 71 is not a visible list link '+JSON.stringify(link));
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{release();await ctx.close();}
}// 2c. Prehľad ekosystému whose module answers 404: the message is shown while its entry is open, the
// heading already drawn stays, and no message is written once the address has moved on.
async function overviewImportFailure(browser,failures){
  for(const leave of [false,true]){
    const label=`overview import 404${leave?' after leaving':''}`;
    const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
    let requested,release;const asked=new Promise(r=>{requested=r;});
    const gate=new Promise(r=>{release=r;});
    const ctx=await context(browser,1440,{hooks:{'/owner-overview.js':async r=>{
      requested();await gate;
      await r.fulfill({status:404,contentType:'text/javascript',body:''});return true;}}});
    try{
      const page=await ctx.newPage();
      const errors=[];page.on('pageerror',e=>errors.push(e.message));
      await open(page,'#/nexus/prehlad');
      const before=(await where(page)).heading;
      await page.locator('#nav a[data-nx-level3="ekosystem"]').click();
      await within(asked,5000,label+': /owner-overview.js was not requested');
      if(leave){
        await page.locator('#nx-level2 a[data-nx-level2="projekty"]').click();
        await page.waitForFunction(()=>location.hash.startsWith('#/nexus/projekty') && document.querySelector('#content h1')?.textContent.trim()==='Projekty',null,{timeout:5000});
        const left=await where(page);
        check(left.hash.startsWith('#/nexus/projekty') && left.heading==='Projekty',`left page before the 404: ${JSON.stringify(left)}`);
        const answered=page.waitForResponse(r=>new URL(r.url()).pathname==='/owner-overview.js',{timeout:5000})
          .catch(()=>{throw Error(label+': the held 404 was not delivered within 5 s');});
        release();await answered;
        await frames(page);await frames(page);
        const s=await where(page);
        check(s.hash.startsWith('#/nexus/projekty') && s.heading==='Projekty',`after the 404 the previous page was drawn again: ${JSON.stringify(s)}`);
        check(s.status==='',`message written after leaving: ${JSON.stringify(s)}`);
      }else{
        release();
        await page.waitForFunction(()=>document.querySelector('#status')?.textContent==='Prehľad ekosystému sa nepodarilo načítať.',null,{timeout:5000});
        const s=await where(page);
        const visible=await page.evaluate(()=>{const n=document.querySelector('#status');return !!(n && n.checkVisibility() && n.getBoundingClientRect().height>0);});
        check(s.status==='Prehľad ekosystému sa nepodarilo načítať.' && visible,`failure not shown: ${JSON.stringify(s)} visible=${visible}`);
        check(s.hash==='#/nexus/prehlad/ekosystem',`address ${s.hash}`);
        check(s.heading===before && s.heading,`heading changed: ${before} -> ${s.heading}`);
      }
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{release();await ctx.close();}
  }
}

// 3. Start: /state is held; meanwhile the address changes and Back and Forward run. The address open
// once /state arrives is opened and kept; an access ticket is gone from the address and from history.
async function startChecks(browser,failures){
  const ticket='A'.repeat(43);
  // expected: the exact fragment while /state is held (the ticket is already gone, nothing else is added).
  for(const [name,first,expected] of [['menu address','#/nexus/projekty','#/nexus/projekty'],['ticket','#ticket='+ticket,'']]){
    const check=(ok,what)=>{if(!ok)failures.push(`start ${name}: ${what}`);};
    let release,held=false;const gate=new Promise(r=>{release=r;});
    let asked;const waiting=new Promise(r=>{asked=r;});
    const ctx=await context(browser,1440,{hooks:{'/state':async r=>{
      if(held)return false;held=true;asked();await gate;return false;}}});
    try{
      const page=await ctx.newPage();
      const errors=[];page.on('pageerror',e=>errors.push(e.message));
      const urls=[];page.on('framenavigated',f=>{if(f===page.mainFrame())urls.push(f.url());});
      await page.goto(origin+'/'+first);
      await waiting;
      const loaded=await page.evaluate(()=>location.href);
      const leak=u=>/ticket/.test(u) || u.includes(ticket);
      check(!leak(loaded),`ticket still in the address while waiting: ${loaded}`);
      const startHash=await page.evaluate(()=>location.hash);
      check(startHash===expected,`fragment while /state is held: "${startHash}", expected "${expected}"`);
      await page.evaluate(()=>{location.hash='#/nexus/limity';});
      await waitHash(page,'#/nexus/limity');
      await page.goBack();await waitHash(page,startHash);
      await page.goForward();await waitHash(page,'#/nexus/limity');
      release();
      await settled(page);
      const s=await where(page);
      check(s.hash.startsWith('#/nexus/limity') && s.level2==='limity',`newer address replaced: ${JSON.stringify(s)}`);
      check(!leak(await page.evaluate(()=>location.href)),'ticket in the address after start');
      // History: Back reaches the entry of the first load, which holds no ticket either.
      await page.goBack();await waitHash(page,startHash);
      const back=await page.evaluate(()=>location.href);
      check(!leak(back),`ticket in history (Back): ${back}`);
      await page.goForward();
      await page.waitForFunction(()=>location.hash.startsWith('#/nexus/limity'),null,{timeout:5000}).catch(()=>check(false,'Forward does not return to Limity a platby'));
      const forward=await page.evaluate(()=>location.href);
      check(!leak(forward),`ticket in history (Forward): ${forward}`);
      // The first entry is the load itself; no later address holds the ticket.
      check(!urls.slice(1).some(leak),`ticket in a navigated address: ${urls.slice(1).filter(leak)}`);
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{release();await ctx.close();}
  }
}

// 5. Forced colours: the floating name of the open level-2 icon has Canvas, CanvasText and a CanvasText
// border at 1440 and 390 px (A2d level 2 shows icons only, so its name always floats); the name drawn
// inside the open level-1 item (390 px) takes that item's own colours.
async function forcedChecks(browser,failures){
  for(const width of [1440,390]){
    const check=(ok,what)=>{if(!ok)failures.push(`forced-colors ${width}: ${what}`);};
    const ctx=await context(browser,width,{extra:{forcedColors:'active'}});
    try{
      const page=await ctx.newPage();
      await open(page,'#/nexus/projekty');
      const sel='#nx-level2 a[aria-current]';
      {
        const box=await page.locator(sel).boundingBox();
        await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
        await page.waitForFunction(s=>getComputedStyle(document.querySelector(s+' .nx-tip')).opacity==='1',sel,{timeout:5000})
          .catch(()=>check(false,'open icon name not shown on hover'));
      }
      const c=await page.evaluate(sel=>{
        const probe=document.createElement('div');probe.style.cssText='forced-color-adjust:none;background:Canvas;color:CanvasText;border:1px solid CanvasText';
        const hi=document.createElement('div');hi.style.cssText='forced-color-adjust:none;background:Highlight;color:HighlightText';
        document.body.append(probe,hi);
        const p=getComputedStyle(probe),h=getComputedStyle(hi),link=document.querySelector(sel),tip=getComputedStyle(link.querySelector('.nx-tip'));
        const r={tip:[tip.backgroundColor,tip.color,tip.borderTopColor,tip.position],canvas:[p.backgroundColor,p.color],
          highlight:[h.backgroundColor,h.color],link:[getComputedStyle(link).backgroundColor,getComputedStyle(link).color]};
        const one=document.querySelector('.nx-level1 a[aria-current]'),oneTip=one && getComputedStyle(one.querySelector('.nx-tip'));
        r.level1=one && {tip:[oneTip.backgroundColor,oneTip.color,oneTip.position],link:getComputedStyle(one).color};
        probe.remove();hi.remove();return r;
      },sel);
      check(c.tip[3]==='absolute','name is not floating');
      check(c.tip[0]===c.canvas[0] && c.tip[1]===c.canvas[1] && c.tip[2]===c.canvas[1],
        `floating name of the open icon ${c.tip.slice(0,3)} is not Canvas/CanvasText ${c.canvas}`);
      check(c.link[0]===c.highlight[0],`open icon is not Highlight ${c.link}`);
      if(width<900){
        const l=c.level1;
        check(l && l.tip[2]==='static','level-1 name is not inside the open item');
        check(l && l.tip[1]===l.link,`level-1 name inside the open item ${l && l.tip} on ${l && l.link}`);
      }
      await shot(page,`r3-forced-${width}-aktivna.png`);
    }finally{await ctx.close();}
  }
}

// 6. 320 and 390 CSS px: the band wraps. No item is hidden, neither the page nor the band scrolls sideways,
// every level-2 item is in the window, on top, reached by keyboard and opened by pointer, and the open item
// shows its icon and its whole name. Then the window narrows while open (1440 -> 390 -> 320).
async function bandState(page){
  return page.evaluate(()=>{
    const d=document.scrollingElement,band=document.querySelector('#nx-level2 ul'),b=band.getBoundingClientRect(),cs=getComputedStyle(band);
    const items=[...band.querySelectorAll('a')].map(a=>{const r=a.getBoundingClientRect(),hit=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
      return {slug:a.dataset.nxLevel2,shown:a.checkVisibility() && r.width>0 && r.height>0,left:r.left,right:r.right,top:Math.round(r.top),
        inside:r.left>=b.left-.5 && r.right<=b.right+.5 && r.left>=0 && r.right<=innerWidth,onTop:Boolean(hit && a.contains(hit))};});
    const a=band.querySelector('a[aria-current]'),c=a?.querySelector('.nx-menu-caption'),icon=a?.querySelector('.nx-icon');
    const l=a?.getBoundingClientRect(),r=c?.getBoundingClientRect(),i=icon?.getBoundingClientRect();
    band.scrollLeft=40;const moved=band.scrollLeft;band.scrollLeft=0;
    return {page:[d.scrollWidth,d.clientWidth],band:moved,overflowX:cs.overflowX,wrap:cs.flexWrap,
      rows:new Set(items.map(x=>x.top)).size,items,
      open:a && {slug:a.dataset.nxLevel2,text:c.textContent,label:a.getAttribute('aria-label'),opacity:getComputedStyle(c).opacity,
        floating:getComputedStyle(c).position==='absolute',
        inside:l.left>=b.left-.5 && l.right<=b.right+.5 && l.left>=0 && l.right<=innerWidth,
        icon:Boolean(i && i.width>0 && i.left>=l.left-.5 && i.right<=l.right+.5 && i.top>=l.top-.5 && i.bottom<=l.bottom+.5)}};
  });
}
function bandCheck(s,check,what){
  check(s.page[0]<=s.page[1],`${what}: page overflows sideways ${s.page}`);
  // A band that can scroll sideways moves when told to; one that cannot stays at 0 (overflow visible).
  check(s.band===0 && !['auto','scroll'].includes(s.overflowX),`${what}: band scrolls sideways (${s.band}px, ${s.overflowX})`);
  check(s.wrap==='wrap',`${what}: band does not wrap (${s.wrap})`);
  check(s.items.length===level2.length,`${what}: ${s.items.length} items`);
  for(const x of s.items)check(x.shown && x.inside && x.onTop,`${what}: ${x.slug} hidden, outside or covered ${JSON.stringify(x)}`);
  // A2d (G.22): the open item is an icon like the others; its name is its accessible name and the floating
  // name shown on hover and focus (check_menu_a2.cjs), so here it must be whole in the band with its icon.
  const o=s.open;
  check(o && o.text===o.label && o.floating && o.inside && o.icon,`${what}: open item not whole ${JSON.stringify(o)}`);
  check(s.rows>1,`${what}: the band of ${s.items.length} items does not wrap (${s.rows} row)`);
}
async function narrowChecks(browser,failures){
  for(const width of [320,390]){
    const check=(ok,what)=>{if(!ok)failures.push(`${width}: ${what}`);};
    const ctx=await context(browser,width,{extra:{hasTouch:width===390}});
    try{
      const page=await ctx.newPage();
      const errors=[];page.on('pageerror',e=>errors.push(e.message));
      await open(page,'#/nexus/rozhovory/37');
      let s=await bandState(page);bandCheck(s,check,'Rozhovory a úlohy');
      const header=await page.evaluate(()=>[...document.querySelectorAll('header .rd-header__inner :is(a,button,summary)')]
        .filter(e=>e.checkVisibility()).map(e=>e.getBoundingClientRect()).filter(r=>r.left<-.5 || r.right>innerWidth+.5).length);
      check(header===0,`${header} header controls outside the window`);
      await shot(page,`r3-${width}-pas.png`);
      // Keyboard: Home, then the arrows reach every item in order; each is in view with its outline, on top.
      await page.locator('#nx-level2 a[aria-current]').focus();
      await page.keyboard.press('Home');
      const seen=[];
      for(let i=0;i<level2.length;i++){
        const f=await page.evaluate(()=>{const a=document.activeElement;if(!a?.dataset.nxLevel2)return null;
          const r=a.getBoundingClientRect(),o=parseFloat(getComputedStyle(a).outlineWidth)+parseFloat(getComputedStyle(a).outlineOffset);
          const hit=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
          return {slug:a.dataset.nxLevel2,inView:r.left-o>=0 && r.right+o<=innerWidth && r.top-o>=0,top:Boolean(hit && a.contains(hit))};});
        check(f && f.inView && f.top,`keyboard item ${i}: ${JSON.stringify(f)}`);
        if(f)seen.push(f.slug);
        await page.keyboard.press('ArrowRight');
      }
      check(seen.join()===level2.map(l=>l[0]).join(),`keyboard reached ${seen}`);
      // Pointer (320) or touch (390): each item opens where it is; the band wraps and stays whole each time.
      for(const [slug,label] of level2){
        const sel=`#nx-level2 a[data-nx-level2="${slug}"]`;
        const box=await page.locator(sel).boundingBox();
        if(width===390)await page.touchscreen.tap(box.x+box.width/2,box.y+box.height/2);
        else await page.mouse.click(box.x+box.width/2,box.y+box.height/2);
        await page.waitForFunction(s=>document.querySelector('#nx-level2 a[aria-current]')?.dataset.nxLevel2===s,slug,{timeout:5000})
          .catch(()=>check(false,`${slug}: ${width===390?'tap':'click'} does not open it`));
        await frames(page);
        bandCheck(await bandState(page),check,label);
      }
      await shot(page,`r3-${width}-pas-prevadzka.png`);
      // The twelve real A2d items: all present, none a copy; bandCheck above holds for each of them.
      const twelve=await page.evaluate(()=>{const all=[...document.querySelectorAll('#nx-level2 ul > li > a')];
        return {count:all.length,slugs:all.map(a=>a.dataset.nxLevel2).join()};});
      check(twelve.count===12 && twelve.slugs===level2.map(l=>l[0]).join(),`twelve items: ${JSON.stringify(twelve)}`);
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  // The window narrows while open: the band wraps at once and stays whole.
  const check=(ok,what)=>{if(!ok)failures.push(`resize: ${what}`);};
  const ctx=await context(browser,1440);
  try{
    const page=await ctx.newPage();
    await open(page,'#/nexus/rozhovory/37');
    for(const width of [390,320]){
      await page.setViewportSize({width,height});
      await page.waitForFunction(w=>innerWidth===w,width,{timeout:5000});await frames(page);
      bandCheck(await bandState(page),check,`${width} after resize`);
    }
  }finally{await ctx.close();}
}

(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  try{
    await historyChecks(browser,failures);console.log('checked history');
    await lateModules(browser,failures);console.log('checked late modules');
    await importRefresh(browser,failures);console.log('checked import refresh with held /state');
    await lateChange(browser,failures);console.log('checked late /change (2 cases)');
    await staleState(browser,failures);console.log('checked stale /state');
    await overviewImportFailure(browser,failures);console.log('checked overview import failure');
    await startChecks(browser,failures);console.log('checked start');
    await forcedChecks(browser,failures);console.log('checked forced colours');
    await narrowChecks(browser,failures);console.log('checked band at 320/390 px');
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} route checks`);process.exitCode=1;}
  else console.log(`PASS A2 router: history, late modules (12 cases), import refresh with held /state, late /change (2 cases), stale /state, overview import 404 (2 cases), start with held /state, level 1 aria-current, forced colours 1440/390, band of the 12 A2d items wrapping at 320/390 px and on resize; screenshots ${shots?'in '+shots:'not written (NEXUS_SHOTS unset)'}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
