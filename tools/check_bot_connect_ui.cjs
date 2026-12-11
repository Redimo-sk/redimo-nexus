// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Bot connect panel check ("Pripojiť bota"): every /bot-connect answer comes from
// tools/fixtures/bot-connect-fixture-v1.json, no external host is contacted and the clock is
// controlled, so the countdown and the 5 s polling are deterministic. At 1440 and 375 CSS px:
// 404 hides the entries; create grok-bot gives 3 texts with text 1 hidden until "Zobraziť", copy writes
// the exact value, the countdown is shown and after it the texts are gone from the DOM; create mcp gives
// 1 text; the same action repeated keeps its request_id and says texts_already_issued; refresh replaces
// the row; disconnect asks a second time and says the core is pending; gateway.public:false keeps
// Pripojiť inactive with the public address step; name_taken is said at the name; 409, 503 and 403 hide
// the data; polling runs only while the panel is open; Tab stays in the panel and Escape returns focus
// to the entry; the AX tree names the buttons and the states in words; dark theme and forced colours
// reach 4.5:1; clicks are counted; a bot in Nexus (B1) shows the share form and 403 hides it too. Mutants: texts kept
// after the countdown, polling after close, secret shown without the choice, refresh adding a row, 403 keeping the B1 share form. Screenshots only when NEXUS_SHOTS is set.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=process.env.NEXUS_SHOTS ? path.resolve(process.env.NEXUS_SHOTS) : null;
const F=require('./fixtures/bot-connect-fixture-v1.json');
const origin='https://nexus.invalid';
const NOW=Date.parse('2026-12-09T10:00:00Z');
const clone=v=>JSON.parse(JSON.stringify(v));
const allTexts=[...F.create_201.body.texts,...F.create_201_mcp.body.texts,...F.refresh_201.body.texts];
const secretValues=allTexts.filter(t=>t.secret).map(t=>t.value);
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const slot=(key,name)=>({provider_key:key,display_name:name,selector_label:name,console_url:null,app_installed:true,modes:['subscription'],access:{methods:[]}});
function appData(){
  return {
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
    '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.'}],l0_providers:[slot('claude','Claude')],message:[],link:[],subscription:[]},
    '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
    '/setup':{revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',verified_nodes:1,
      ready_providers:['claude'],provider_states:{claude:'ready'}},
    '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:[]},
    '/vault/status':{state:'ready'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/transcribe/status':{available:false},'/manager-thread':{threads:[]},'/terminal/status':{available:false,purposes:[]},
    '/agent-readiness':{agents:[]},'/subscription-calendar':{plans:[],providers:[],totals:{},today:'2026-12-09',until:'2027-01-08'}
  };
}
// The fake server: GET answers srv.get, POST follows the fixture by action and content.
function server(){
  const seen=new Map();
  return (body,srv)=>{
    if(body.action==='create'){
      if(body.name==='obsadene')return {status:409,body:{error:'name_taken'}};
      const key=body.request_id;
      if(seen.has(key))return seen.get(key)===JSON.stringify({...body,request_id:null}) ? clone(F.create_opakovanie_rovnaky_obsah_200) : clone(F.create_opakovanie_iny_obsah_409);
      seen.set(key,JSON.stringify({...body,request_id:null}));
      return clone(body.type==='mcp' ? F.create_201_mcp : F.create_201);
    }
    if(body.action==='refresh')return srv.stale ? clone(F.refresh_409_stara_generacia) : clone(F.refresh_201);
    if(body.action==='disconnect')return clone(F.disconnect_200_jadro_neoznamene);
    return {status:422,body:{error:'invalid_type'}};
  };
}
async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}
async function open(browser,width,{get=F.get_200,mutate=null,theme=null,forced=false}={}){
  const ctx=await browser.newContext({viewport:{width,height:820},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',
    forcedColors:forced?'active':'none'});
  const data=appData();
  const srv={get:clone(get),gets:0,langs:[],posts:[],post:server(),stale:false};
  await ctx.route('**/*',async r=>{
    const req=r.request(),u=new URL(req.url());
    if(u.origin!==origin)return r.abort();
    if(u.pathname==='/bot-connect'){
      if(req.method()==='GET'){srv.gets++;srv.langs.push(u.searchParams.get('lang'));return r.fulfill({status:srv.get.status,json:srv.get.body});}
      const body=JSON.parse(req.postData() || '{}');srv.posts.push(body);
      const answer=srv.post(body,srv);
      return r.fulfill({status:answer.status,json:answer.body});
    }
    if(req.method()!=='GET')return r.fulfill({json:{}});
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      let body=null;try{body=await fs.readFile(path.join(assets,name));}catch{}
      if(body){if(mutate && name==='bot-connect.js')body=mutate(String(body));
        return r.fulfill({body,contentType:mime[path.extname(name)]||'application/octet-stream'});}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(([s,t])=>{
    sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');if(t)localStorage.setItem('redimo-theme',t);
    window.__clip=[];
    Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{window.__clip.push(text);}}});
  },[session,theme]);
  const page=await ctx.newPage();
  await page.clock.install({time:NOW});
  const errors=[],logs=[];
  page.on('pageerror',err=>errors.push(err.message));
  page.on('console',m=>logs.push(m.text()));
  await page.goto(origin+'/#/nexus/rozhovory/37');
  await page.locator('#content h1').first().waitFor({state:'attached'});
  await page.waitForFunction(()=>window.nxAgentWizard && document.fonts.status==='loaded',null,{timeout:15000});
  await page.evaluate(()=>{const b=document.createElement('button');b.type='button';b.id='test-opener';b.textContent='Otvoriť sprievodcu';document.body.prepend(b);});
  let clicks=0;
  const click=async loc=>{clicks++;await loc.click();};
  return {ctx,page,srv,errors,logs,click,clicks:()=>clicks};
}
const panel=page=>page.locator('dialog.nx-bot-connect[open]');
async function startWizard(page){
  await page.evaluate(()=>{const o=document.getElementById('test-opener');o.focus();window.nxAgentWizard.open({origin:o});});
  await page.locator('dialog.nx-wizard[open]').first().waitFor();
}
async function openPanel(run){
  await startWizard(run.page);
  const entry=run.page.locator('dialog.nx-wizard[open] .nx-bot-connect-entry');
  await entry.waitFor({timeout:5000});
  await run.click(entry);
  await panel(run.page).waitFor();
  await panel(run.page).locator('ul.nx-wizard-accounts li').first().waitFor({timeout:5000});
  return entry;
}
const domHas=(page,values)=>page.evaluate(vs=>{
  const all=[document.documentElement.outerHTML,JSON.stringify({...localStorage}),JSON.stringify({...sessionStorage}),location.href].join('\n');
  return vs.filter(v=>all.includes(v));
},values);
const rows=page=>panel(page).locator('ul.nx-wizard-accounts li').evaluateAll(ls=>ls.map(l=>({
  name:l.querySelector('bdi')?.textContent,state:l.querySelector('.rd-recipient-state')?.dataset.rdState,words:l.children[1]?.textContent})));
const statusText=page=>panel(page).locator('.nx-wizard-status').textContent();
async function create(run,type,name){
  const p=panel(run.page);
  await run.click(p.getByRole('radio',{name:type,exact:true}));
  await p.getByRole('textbox',{name:'Meno bota'}).fill(name);
  await run.click(p.getByRole('button',{name:'Pripojiť',exact:true}));
}
function contrastProbe(){
  const canvas=document.createElement('canvas');canvas.width=canvas.height=1;
  const g=canvas.getContext('2d',{willReadFrequently:true});
  const rgba=c=>{g.clearRect(0,0,1,1);g.fillStyle='#000';g.fillStyle=c;g.fillRect(0,0,1,1);const d=g.getImageData(0,0,1,1).data;return [d[0],d[1],d[2],d[3]/255];};
  const over=(top,bottom)=>top.slice(0,3).map((v,i)=>v*top[3]+bottom[i]*(1-top[3])).concat(1);
  const background=node=>{const layers=[];
    for(let n=node;n;n=n.parentElement){const c=rgba(getComputedStyle(n).backgroundColor);if(c[3]>0)layers.push(c);if(c[3]>=1)break;}
    return layers.reverse().reduce((acc,c)=>over(c,acc),[255,255,255,1]);};
  const lum=c=>{const [r,g2,b]=c.slice(0,3).map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4;});return .2126*r+.7152*g2+.0722*b;};
  const out=[];
  for(const n of document.querySelectorAll('dialog.nx-bot-connect :is(h2,h3,legend,label span,p,dt,dd,pre,bdi,button,li > span)')){
    if(!n.checkVisibility() || !n.textContent.trim())continue;
    const bg=background(n),fg=over(rgba(getComputedStyle(n).color),bg);
    const a=lum(fg),b=lum(bg);out.push({text:n.textContent.trim().slice(0,30),ratio:Math.round((Math.max(a,b)+.05)/(Math.min(a,b)+.05)*100)/100});
  }
  return out;
}

async function runMain(browser,width,failures,mutate=null){
  const label='main '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await open(browser,width,{mutate});const {page,srv}=run;
  try{
    const entry=await openPanel(run);
    const p=panel(page);
    check(await p.evaluate(d=>d.matches(':modal')),'panel is not a modal dialog');
    const ax=await p.ariaSnapshot();
    for(const want of ['dialog "Pripojiť bota"','button "Zavrieť"','button "Pripojiť"','button "Obnoviť"','button "Odpojiť"','radio "Grok Bot"','textbox "Meno bota"',
      'Čaká na pripojenie','Pripojený','Odpojený','Platnosť vypršala'])check(ax.includes(want),'AX tree misses '+want);
    const r0=await rows(page);
    check(JSON.stringify(r0.map(r=>[r.name,r.state]))===JSON.stringify([['iris','pending'],['eunomia','complete'],['pomocnik','blocked'],['skuska','blocked']]),'rows '+JSON.stringify(r0));
    const level=await p.getByRole('combobox',{name:'Úroveň'}).inputValue();
    check(level===F.get_200.body.levels[0].level_id,'default level not chosen '+level);
    // Keyboard: Tab stays inside and reaches every control of the flow.
    const seen=new Set();let inside=true;
    for(let i=0;i<24;i++){await page.keyboard.press('Tab');
      const f=await page.evaluate(()=>{const a=document.activeElement;
        // A native modal dialog lets Tab pass to the browser itself (body here), never to the page behind it.
        return {inside:!!a.closest('dialog.nx-bot-connect') || a===document.body,name:a.matches('input,select')?a.name:(a.getAttribute('aria-label')||a.textContent.trim())};});
      inside&&=f.inside;seen.add(f.name);}
    check(inside,'Tab left the panel');
    for(const want of ['Zavrieť','type','name','level_id','Obnoviť','Odpojiť'])check(seen.has(want),'Tab never reached '+want+' '+JSON.stringify([...seen]));
    const overflow=await p.evaluate(d=>d.scrollWidth-d.clientWidth);check(overflow<=0,'horizontal overflow '+overflow);
    // Create grok-bot: three texts, text 1 hidden, exact copies, countdown.
    await create(run,'Grok Bot','iris');
    const texts=p.locator('dl dd pre');await texts.nth(2).waitFor();
    check(await texts.count()===3,'grok-bot texts '+await texts.count());
    check(await texts.nth(0).textContent()==='••••','secret text shown without the choice');
    check((await domHas(page,secretValues)).length===0,'secret value in the DOM before Zobraziť');
    check(await texts.nth(1).textContent()===F.create_201.body.texts[1].value,'text 2 not shown');
    check(await page.evaluate(()=>document.activeElement?.tagName==='H3'),'focus not on the texts heading');
    const timer=await p.getByRole('timer').textContent();check(/^(30:00|29:[0-5]\d)$/.test(timer),'countdown '+timer);
    const copies=p.getByRole('button',{name:'Kopírovať'});
    for(let i=0;i<3;i++)await run.click(copies.nth(i));
    const clip=await page.evaluate(()=>window.__clip);
    check(JSON.stringify(clip)===JSON.stringify(F.create_201.body.texts.map(t=>t.value)),'clipboard values differ');
    check(await statusText(page)==='Text skopírovaný.','copy not confirmed in the status');
    const grokClicks=run.clicks();check(grokClicks===6,'grok-bot clicks '+grokClicks);
    const show=p.locator('button[data-show]');await show.click();
    check(await texts.nth(0).textContent()===F.create_201.body.texts[0].value && await show.getAttribute('aria-expanded')==='true','Zobraziť does not show');
    await show.click();check(await texts.nth(0).textContent()==='••••','Skryť does not hide');
    await shot(page,`bot-${width}-texts.png`);
    // After the countdown the texts are gone from the DOM and from memory-backed controls.
    await page.clock.fastForward('31:00');
    await p.locator('dl dd pre').first().waitFor({state:'detached',timeout:3000}).catch(()=>{});
    check(await p.locator('dl dd pre').count()===0,'texts kept in the DOM after the countdown');
    check((await domHas(page,F.create_201.body.texts.map(t=>t.value))).length===0,'text values left after the countdown');
    check((await statusText(page)).startsWith('Platnosť textov vypršala'),'expiry not said');
    // The same action repeated: same request_id, texts_already_issued.
    await create(run,'Grok Bot','iris');
    await p.getByText('Texty už boli vydané. Ak ich nemáš, použi Obnoviť.').waitFor({timeout:3000}).catch(()=>{});
    const creates=srv.posts.filter(b=>b.action==='create');
    check(creates.length===2 && creates[0].request_id===creates[1].request_id && /^[0-9a-f-]{36}$/.test(creates[0].request_id),'repeated action changed its request_id');
    check(await statusText(page)==='Texty už boli vydané. Ak ich nemáš, použi Obnoviť.','texts_already_issued not said');
    check(await p.locator('dl dd pre').count()===0,'values shown for texts_already_issued');
    // Refresh replaces the row named by replaces.
    const before=(await rows(page)).length;
    await p.getByRole('group',{name:'iris'}).getByRole('button',{name:'Obnoviť'}).click();
    await p.locator('dl dd pre').first().waitFor({timeout:3000});
    const r1=await rows(page);
    check(r1.length===before && r1.filter(r=>r.name==='iris').length===1,'refresh did not replace the row '+JSON.stringify(r1));
    // Disconnect asks a second time and says the core is pending; texts are removed.
    const off=p.getByRole('group',{name:'eunomia'}).getByRole('button',{name:'Odpojiť'});
    const posts=srv.posts.length;await off.click();
    check(srv.posts.length===posts && await p.getByRole('group',{name:'eunomia'}).getByRole('button',{name:'Naozaj odpojiť'}).count()===1,'disconnect did not ask again');
    await p.getByRole('group',{name:'eunomia'}).getByRole('button',{name:'Naozaj odpojiť'}).click();
    await p.getByText('Odpojené v bráne, jadro ešte nepotvrdilo.').waitFor({timeout:3000}).catch(()=>{});
    check(await statusText(page)==='Odpojené v bráne, jadro ešte nepotvrdilo.','core pending not said');
    // The gateway names types in the console language: lang on the panel reads, create and refresh, not on disconnect.
    const named=srv.langs.filter(l=>l!==null);
    check(named.length>0 && named.every(l=>l==='sk'),'panel read without lang=sk '+JSON.stringify(srv.langs));
    check(srv.posts.filter(b=>b.action==='create'||b.action==='refresh').every(b=>b.lang==='sk')
      && srv.posts.filter(b=>b.action==='disconnect').every(b=>!('lang' in b)),'lang missing on create or refresh '+JSON.stringify(srv.posts));
    check((await rows(page)).find(r=>r.name==='eunomia')?.words==='Odpojený','disconnected row state');
    check((await domHas(page,secretValues)).length===0,'texts kept after disconnect');
    // name_taken at the name.
    await create(run,'Grok Bot','obsadene');
    const nameBox=p.getByRole('textbox',{name:'Meno bota'});
    await p.getByText('Toto meno bota sa už používa.').waitFor({timeout:3000}).catch(()=>{});
    check(await nameBox.getAttribute('aria-invalid')==='true' && (await nameBox.getAttribute('aria-describedby'))==='nx-bot-connect-name-error','name_taken not at the name');
    check(await nameBox.evaluate(n=>n===document.activeElement),'focus not on the name after name_taken');
    // Polling only while open.
    srv.get=clone(F.get_200);
    const g0=srv.gets;await page.clock.runFor(15000);
    check(srv.gets-g0>=2,'no polling while open ('+(srv.gets-g0)+')');
    check(await p.locator('ul.nx-wizard-accounts').isVisible(),'roster not back after a good poll');
    // Escape closes, focus returns to the entry, polling stops, nothing is kept.
    await page.keyboard.press('Escape');await panel(page).waitFor({state:'detached'});
    check(await entry.evaluate(n=>n===document.activeElement),'Escape did not return focus to the entry');
    const g1=srv.gets;await page.clock.runFor(20000);
    check(srv.gets===g1,'polling after close ('+(srv.gets-g1)+')');
    check((await domHas(page,allTexts.map(t=>t.value))).length===0,'text values kept after close');
    check(!run.logs.some(l=>allTexts.some(t=>l.includes(t.value))),'text value logged');
    check(!run.errors.length,'page errors '+run.errors.join(' | '));
  }finally{await run.ctx.close();}
  return label;
}
async function runMcp(browser,width,failures){
  const label='mcp '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await open(browser,width);
  try{
    await openPanel(run);const p=panel(run.page);
    await create(run,'Iný bot s MCP','pomocnik2');
    await p.locator('dl dd pre').first().waitFor();
    check(await p.locator('dl dd pre').count()===1,'mcp texts');
    await run.click(p.getByRole('button',{name:'Kopírovať'}));
    const clip=await run.page.evaluate(()=>window.__clip);
    check(clip.length===1 && clip[0]===F.create_201_mcp.body.texts[0].value,'mcp copy');
    check(run.clicks()===4,'mcp clicks '+run.clicks());
  }finally{await run.ctx.close();}
}
async function runHidden(browser,width,failures){
  const label='404 '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await open(browser,width,{get:F.get_404_funkcia_nie_je});
  try{
    await startWizard(run.page);await run.page.clock.runFor(1000);
    check(await run.page.locator('.nx-bot-connect-entry').count()===0,'entry shown without /bot-connect');
  }finally{await run.ctx.close();}
}
async function runGateway(browser,width,failures){
  const label='gateway '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await open(browser,width,{get:F.get_200_bez_verejnej_adresy});
  try{
    await startWizard(run.page);
    await run.page.locator('dialog.nx-wizard[open] .nx-bot-connect-entry').click();
    const p=panel(run.page);await p.getByRole('button',{name:'Pripojiť',exact:true}).waitFor();
    check(await p.getByRole('button',{name:'Pripojiť',exact:true}).isDisabled(),'Pripojiť active without a public address');
    check(await p.getByText('Zapnúť verejnú adresu').isVisible() && await p.getByText('Bez verejnej adresy sa bot z cloudu nepripojí.').isVisible(),'public address step not visible');
    check(run.srv.posts.length===0,'server action called');
    await shot(run.page,`bot-${width}-gateway.png`);
  }finally{await run.ctx.close();}
}
async function runErrors(browser,width,failures){
  const label='errors '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await open(browser,width);const {page,srv}=run;
  try{
    await openPanel(run);const p=panel(page);const roster=p.locator('ul.nx-wizard-accounts');
    srv.stale=true;
    await p.getByRole('group',{name:'iris'}).getByRole('button',{name:'Obnoviť'}).click();
    await page.clock.runFor(500);
    check(!await roster.isVisible() && (await statusText(page)).startsWith('Pripojenie sa medzitým zmenilo'),'409 did not hide the data');
    srv.get={status:503,body:{error:'gateway_unavailable'}};await page.clock.runFor(6000);
    check(!await roster.isVisible() && await statusText(page)==='Brána botov je dočasne nedostupná.','503 did not hide the data');
    srv.get=clone(F.get_200);await page.clock.runFor(6000);
    check(await roster.isVisible(),'roster not back after 503');
    srv.get={status:403,body:{error:'personal_owner_required'}};await page.clock.runFor(6000);
    check(!await roster.isVisible() && await p.locator('form:visible').count()===0 && await statusText(page)==='Nexus neoveril prístup vlastníka.','403 did not hide the data');
    const g=srv.gets;await page.clock.runFor(20000);check(srv.gets===g,'polling after 403');
    check(srv.posts.filter(b=>b.action==='refresh').length===1,'409 was repeated');
  }finally{await run.ctx.close();}
}
// A bot in Nexus (B1, grok-nexus) adds data.b1 and the share form; 403 must hide it like the other data.
function getB1(){
  const g=clone(F.get_200);
  g.body.types.push({id:'grok-nexus',label:'Grok v Nexuse',needs_texts:false,needs_public_address:false});
  g.body.bots.push({connection_id:'con_00000000000000b1',generation:1,name:'grok',type:'grok-nexus',level_id:g.body.bots[0].level_id,
    state:'connected',expires_at:null});
  g.body.b1={share_pct:37,split_mode:'equal',used_pct:12,bots_used_pct:4};
  return g;
}
async function runShare(browser,width,failures,mutate=null){
  const label='b1 share '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await open(browser,width,{get:getB1(),mutate});const {page,srv}=run;
  try{
    await openPanel(run);const p=panel(page);
    const share=p.getByRole('spinbutton',{name:'Podiel botov na predplatnom Groka (%)'});
    await share.waitFor({timeout:5000});
    check(await share.inputValue()==='37' && await share.isVisible(),'share form not shown with the B1 setting');
    srv.get={status:403,body:{error:'personal_owner_required'}};await page.clock.runFor(6000);
    check(await statusText(page)==='Nexus neoveril prístup vlastníka.','403 not announced');
    check(await p.locator('form:visible').count()===0 && !await share.isVisible(),'403 did not hide the B1 share form');
  }finally{await run.ctx.close();}
}
async function runContrast(browser,mode,failures){
  const label='contrast '+mode;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await open(browser,1440,mode==='dark'?{theme:'dark'}:{forced:true});
  try{
    await openPanel(run);await create(run,'Grok Bot','iris');await panel(run.page).locator('dl dd pre').first().waitFor();
    const texts=await run.page.evaluate(contrastProbe);const low=texts.filter(t=>t.ratio<4.5);
    check(texts.length>=15 && !low.length,`${texts.length} texts, below 4.5:1 ${JSON.stringify(low.slice(0,4))}`);
    const small=await panel(run.page).locator('button').evaluateAll(bs=>bs.filter(b=>b.checkVisibility()).map(b=>{const r=b.getBoundingClientRect();return [b.textContent,r.width,r.height];}).filter(([,w,h])=>w<44||h<44));
    check(!small.length,'targets below 44 px '+JSON.stringify(small));
    console.log(`${label} min contrast ${Math.min(...texts.map(t=>t.ratio))} over ${texts.length} texts`);
  }finally{await run.ctx.close();}
}
const mutants=[
  ['texty ostanú v DOM po odpočte',s=>s.replace('    texts.replaceChildren();\n','')],
  // Close forgets to stop the timer and the request controller; the poll no longer asks whether the panel is open.
  ['polling po zatvorení',s=>s.replace('    controller.abort();\n    clearInterval(pollTimer);\n','').replace('if (!live() || busy || reading) return;','if (denied || busy || reading) return;')],
  ['secret zobrazený bez voľby',s=>s.replace("text.secret ? '••••' : text.value","text.value")],
  ['refresh pridá riadok',s=>s.replace('const id = data.replaces ?? data.connection_id ?? payload.connection_id;','const id = data.connection_id ?? payload.connection_id;')],
  ['403 nechá formulár podielu B1',s=>s.replace('      shareForm.hidden = true;\n      hideBots();\n','      hideBots();\n'),runShare]
];
async function runMutants(browser){
  let caught=0;const out=[];
  const source=String(await fs.readFile(path.join(assets,'bot-connect.js')));
  for(const [name,edit,scenario=runMain] of mutants){
    if(edit(source)===source){out.push(name+': mutant not applied');continue;}
    const local=[];
    try{await scenario(browser,1440,local,edit);}catch(e){local.push('error '+String(e.message).slice(0,80));}
    if(local.length){caught++;out.push(name+': caught ('+local[0].slice(0,140)+')');}else out.push(name+': survived');
  }
  return {caught,out};
}
if(require.main===module)(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  try{
    const guard=async(name,fn)=>{try{await fn();}catch(e){failures.push(name+': '+String(e.message).split(String.fromCharCode(10))[0]);}};
    for(const width of [1440,375]){
      for(const [name,fn] of [['404',runHidden],['main',runMain],['mcp',runMcp],['gateway',runGateway],['errors',runErrors],['b1 share',runShare]])
        await guard(name+' '+width,()=>fn(browser,width,failures));
    }
    for(const mode of ['dark','forced'])await guard('contrast '+mode,()=>runContrast(browser,mode,failures));
    const m=await runMutants(browser);
    for(const line of m.out)console.log('mutant '+line);
    if(m.caught!==mutants.length)failures.push(`mutants caught ${m.caught}/${mutants.length}`);
    if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} bot connect checks`);process.exitCode=1;}
    else console.log(`PASS bot connect panel: 404 hides the entries; grok-bot 3 texts (text 1 hidden, exact copies, countdown, gone after it); mcp 1 text; repeated action keeps request_id (texts_already_issued); refresh replaces the row; disconnect asks twice (core pending); no public address keeps Pripojiť inactive; name_taken at the name; 409/503/403 hide the data (403 also the B1 share form); polling only while open; Tab inside, Escape back to the entry; AX names and states in words; dark and forced colours >= 4.5:1, targets >= 44 px; clicks grok-bot 6, mcp 4; 1440/375; mutants caught ${m.caught}/${mutants.length}`);
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
