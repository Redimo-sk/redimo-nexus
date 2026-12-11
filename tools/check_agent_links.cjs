// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Agent links: wherever the console shows the name of an agent it can identify, the name is the
// NexusAgentCard.link control (button.nx-agent-card-open, aria-haspopup=dialog) and opens that agent's
// card over the view without changing the heading or the address; Escape gives focus back to the name.
// Covered: Organizácia (chosen managers, managers of a project's membership, agents of a project with
// a key; an agent without a key stays text), the payment calendar (the agents of a plan and the heading
// of one agent's calendar) and the agents at work in the first conversation's goal.
// Collision (R7 R6c1): a regular agent whose id equals the provider key of a manager. The names of managers
// (first conversation, Organizácia, project membership; the setup roster in check_agent_card.cjs) name the role (manager-slot:<key>), so
// they still open the L0+ manager's card, never that regular agent.
// Every request is answered by the fixture below; no external host is contacted. Synthetic data only.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const origin='https://nexus.invalid';
const csp="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
const slot={provider_key:'claude',display_name:'Claude',selector_label:'Claude',console_url:null,app_installed:true,modes:['subscription'],access:{methods:[]}};
const plan={id:5,plan:'Syntetický plán',provider:'claude',provider_name:'Syntetický poskytovateľ',price:'1.00',currency:'EUR',cadence:'monthly',
  due:'2026-12-18',basis:'renewal',upcoming:true,revision:'b'.repeat(64),agents:[{key:'agent-claude-1',name:'Claude'},{key:'agent-claude-2',name:'Pracovník'}],
  last_charge:null,manual:false,source:'owner'};
const data={
  '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
  '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
    item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis.',recipients:[{provider_key:'claude',display_name:'Claude'}]}],
    l0_providers:[slot],message:[],link:[],subscription:[]},
  '/goal':{text:'Syntetický cieľ',revision:1,phase:'sending',tasks:[{provider:'claude'}]},
  '/setup':{revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',verified_nodes:1,
    ready_providers:['claude'],provider_states:{claude:'ready'}},
  '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Syntetická príručka',attempts:[]},
  '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
  '/transcribe/status':{available:false},'/manager-thread':{threads:[]},
  '/agent-readiness':{agents:[{id:'agent-claude-1',name:'Claude',provider:'claude',role:'L0+',device:'Syntetický uzol',state:'ready',reason:'ready',eligible:true,limits:[]},
    {id:'agent-claude-2',name:'Pracovník',provider:'claude',role:null,device:'Iný uzol',state:'offline',reason:'offline',eligible:false,limits:[]}]},
  '/subscription-calendar':{plans:[plan],providers:[],totals:{},today:'2026-12-04',until:'2027-01-03'},
  '/organization':[{kind:'owner',id:'owner',parent:null,label:'Syntetický vlastník',thread_id:null},
    {kind:'manager',id:'claude',parent:null,label:'Claude',thread_id:null},
    {kind:'unit',id:'u1',parent:null,label:'Syntetický útvar',thread_id:null},
    {kind:'project',id:'9',parent:'u1',label:'Syntetický projekt',thread_id:null},
    {kind:'member',id:'2',parent:'9',label:'Pracovník',thread_id:null,agent_key:'agent-claude-2'},
    {kind:'member',id:'3',parent:'9',label:'Bez kľúča',thread_id:null}]
};
const membership={managers:[{agent_name:'Claude',provider_key:'claude',connection_id:'00000000-0000-4000-8000-000000000001',revision:1,assigned:true,external_member:false,verified:true}]};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const frames=page=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
const failures=[];
const check=(ok,what)=>{if(!ok)failures.push(what);};

const intruder={id:'claude',name:'Kolízny pracovník',provider:'claude',role:null,device:'Cudzí uzol',state:'offline',reason:'offline',eligible:false,limits:[]};
async function open(browser,width,collide=false){
  const ctx=await browser.newContext({viewport:{width,height:820},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
  const foreign=[];
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin!==origin){foreign.push(u.origin+u.pathname);return r.abort();}
    if(u.pathname==='/project-membership')return r.fulfill({json:membership});
    if(r.request().method()!=='GET')return r.fulfill({status:409,json:{error:'conflict'}});
    if(collide && u.pathname==='/agent-readiness')return r.fulfill({json:{agents:[...data[u.pathname].agents,intruder]}});
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      try{
        const headers=name==='index.html'?{'Content-Security-Policy':csp}:undefined;
        return await r.fulfill({body:await fs.readFile(path.join(assets,name)),contentType:mime[path.extname(name)]||'application/octet-stream',headers});
      }catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(s=>{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');},session);
  const page=await ctx.newPage();
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  await page.goto(origin+'/#/nexus/rozhovory/37');
  await page.waitForFunction(()=>document.querySelector('#content h1') && window.NexusAgentCard && document.fonts.status==='loaded',null,{timeout:10000});
  await frames(page);
  return {ctx,page,errors,foreign};
}
// Clicks one name, checks the card of that agent opened over an unchanged view, closes it with Escape.
async function viaName(page,where,locator,name){
  const link=locator.first();
  try{await link.waitFor({timeout:5000});}catch{check(false,`${where}: no link "${name}"`);return;}
  const shape=await link.evaluate(n=>[n.tagName,n.className,n.getAttribute('aria-haspopup'),n.type]);
  check(JSON.stringify(shape)===JSON.stringify(['BUTTON','nx-agent-card-open','dialog','button']),`${where}: link shape ${JSON.stringify(shape)}`);
  await link.evaluate(n=>{window.__h1=document.querySelector('#content h1');window.__hash=location.hash;window.__opener=n;});
  await link.click();
  await page.waitForFunction(()=>document.querySelector('.nx-agent-card:not([aria-busy])'),null,{timeout:5000}).catch(()=>{});
  const s=await page.evaluate(()=>({name:document.querySelector('.nx-agent-card h2')?.textContent.trim(),
    same:window.__h1?.isConnected && document.querySelector('#content h1')===window.__h1 && location.hash===window.__hash}));
  check(s.name===name && s.same,`${where}: card ${JSON.stringify(s)}`);
  await page.keyboard.press('Escape');
  await page.waitForFunction(()=>!document.querySelector('.nx-agent-card'),null,{timeout:5000}).catch(()=>{});
  check(await page.evaluate(()=>document.activeElement===window.__opener),`${where}: focus did not return to the name`);
}
async function run(browser,width,collide=false){
  const {ctx,page,errors,foreign}=await open(browser,width,collide);
  if(collide)width+=' collision';
  const context=async()=>{if(width<900){const b=page.locator('.nx-box-switch button[data-nx-box=context]');if(await b.count())await b.click();}};
  try{
    // The first conversation's goal: the agent at work.
    await context();
    await viaName(page,`${width} goal`,page.locator('.first-phase strong > button.nx-agent-card-open',{hasText:'Claude'}),'Claude');
    // Organizácia.
    await page.evaluate(()=>{location.hash='#/nexus/organizacia';});
    await page.locator('#content h1',{hasText:'Organizácia'}).waitFor({timeout:5000});
    await viaName(page,`${width} chosen managers`,page.locator('#content li > button.nx-agent-card-open',{hasText:'Claude'}),'Claude');
    for(const d of await page.locator('#content details').all())await d.evaluate(n=>{n.open=true;});
    await viaName(page,`${width} project agent`,page.locator('#content li > button.nx-agent-card-open',{hasText:'Pracovník'}),'Pracovník');
    const plain=await page.evaluate(()=>[...document.querySelectorAll('#content li')].filter(li=>li.textContent.trim()==='Bez kľúča').map(li=>!!li.querySelector('button')));
    check(JSON.stringify(plain)==='[false]',`${width}: an agent without a key is not plain text once (${JSON.stringify(plain)})`);
    await page.getByRole('button',{name:'Spravovať manažérov projektu'}).click();
    await viaName(page,`${width} project membership`,page.locator('#content div[aria-live] span > button.nx-agent-card-open',{hasText:'Claude'}),'Claude');
    // The payment calendar and the calendar of one agent.
    await page.evaluate(()=>{location.hash='#/nexus/limity/kalendar';});
    await page.locator('#content article').first().waitFor({timeout:5000});
    await viaName(page,`${width} calendar agents`,page.locator('#content dd > button.nx-agent-card-open',{hasText:'Pracovník'}),'Pracovník');
    const sep=await page.evaluate(()=>[...document.querySelectorAll('#content dd')].find(dd=>dd.querySelector('button.nx-agent-card-open'))?.textContent);
    check(sep==='Claude, Pracovník',`${width}: calendar agents text ${JSON.stringify(sep)}`);
  }finally{
    check(!errors.length,`${width}: page errors ${JSON.stringify(errors)}`);
    check(!foreign.length,`${width}: foreign requests ${JSON.stringify(foreign)}`);
    await ctx.close();
  }
}
(async()=>{
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  try{for(const w of [1440,375])await run(browser,w);await run(browser,1440,true);}
  catch(error){failures.push('run: '+error.message.split('\n')[0]);}
  finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} agent links`);process.exit(1);}
  console.log('PASS agent links: goal, chosen managers, project agents (keyless stays text), project membership and calendar agents open the card over an unchanged view; Escape returns focus (1440, 375); a regular agent with the id of a provider key never takes a manager link');
})();