// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Antigravity personal profile in the wizard "Pridať agenta alebo účet" (architect 11. 12., variant A):
// - Antigravity stays outside the access catalogue (provider-access.json, the L0 slots and the K9 catalogue
//   share that file), so it is never a manager L0 or a K9 key method;
// - its wizard row is the inventory row of the installer: active only when the installer verified it, then
//   it leads to POST /antigravity-profile (enroll, launch_login, status, launch_logout, withdraw) with the exact
//   request shapes of antigravity_enrollment.route, a new request_id for each click and confirm=true;
// - the sign-in window prepared by the server is shown by the owner terminal (adopt) and the wizard gives way;
//   without a terminal it says so in words; the page never asks for the code from Google;
// - the owner terminal accepts a server-prepared agy_account window (it used to reject the whole workspace);
// - nothing is installed or prepared from the wizard.
// Mutants of each of these steps must be caught. Every request is answered by the fixtures below.
const fs=require('node:fs/promises');
const fss=require('node:fs');
const path=require('node:path');
const crypto=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const origin='https://nexus.invalid';
const launchOptions=process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'};
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SHAPES={list:['action'],enroll:['action','confirm','request_id'],status:['action','generation'],
  launch_login:['action','confirm','generation','request_id'],launch_logout:['action','confirm','generation','request_id'],
  withdraw:['action','confirm','generation']};
const wait=async(f,what)=>{for(let i=0;i<150;i++){if(await f())return;await new Promise(r=>setTimeout(r,40));}throw Error('timed out: '+what);};

// 1. The catalogue: one file feeds l0_catalog.access_catalogue and k9_protocol.CATALOGUE; the L0 slots are SQL rows.
async function catalogue(){
  const access=JSON.parse(await fs.readFile(path.join(assets,'provider-access.json'),'utf8'));
  assert.equal(Object.hasOwn(access.providers,'antigravity'),false,'antigravity in provider-access.json');
  const methods=Object.values(access.providers).flatMap(p=>p.methods || []);
  assert.equal(methods.some(m=>/antigravity|agy/i.test(m.id)),false,'an Antigravity method in the catalogue');
  for(const name of fss.readdirSync(assets).filter(n=>n.endsWith('.sql'))){
    const sql=await fs.readFile(path.join(assets,name),'utf8');
    for(const insert of sql.match(/INSERT INTO (?:provider|l0_provider_slot)\b[^;]*;/g) || [])
      assert.equal(/antigravity/i.test(insert),false,'antigravity provider or L0 slot in '+name);
  }
  return {inAccessCatalogue:false,catalogueMethods:0};
}

// 2. The owner terminal (first-chat.js) in a real drawer: the server prepared an agy_account window.
async function terminal(browser,mutate=null){
  let src=await fs.readFile(path.join(assets,'first-chat.js'),'utf8');
  if(mutate)src=mutate(src);
  const appearance=await fs.readFile(path.join(assets,'terminal-appearance.js'),'utf8');
  const owner='https://owner.test',term=owner+':8444';
  const boot=`const pane=document.querySelector('main'),db={mode:'owner-mariadb',item:[{id:1,kind:'chat'}]},token=crypto.randomUUID();
function add(p,t,s){const e=document.createElement(t);if(s)e.textContent=s;p.append(e);return e}
function button(p,s,f){const b=add(p,'button',s);b.onclick=f;return b}
async function request(path,data){const r=await fetch(path,{method:data?'POST':'GET',body:data?JSON.stringify(data):undefined});if(!r.ok)throw Object.assign(Error(),{status:r.status});return r.json()}
`+src.slice(src.indexOf('let terminalOperation='))+`
authorizedTerminal();window.adopt=(id)=>ownerTerminal.adopt(id,document.body);`;
  const shell='1'.repeat(32),agyId='a'.repeat(32);
  let ws={windows:[{id:shell,title:'',purpose:null}],revision:1,active:shell,visible:false};
  const opens=[];
  const ctx=await browser.newContext();
  try{
    await ctx.route('**/*',async r=>{
      const url=new URL(r.request().url()),json=(obj,status=200)=>r.fulfill({status,json:obj});
      if(url.origin===term)return r.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><html id="system-terminal-page"><meta name="nexus-parent-origin" content="${owner}"><textarea aria-label="Synthetic terminal input"></textarea><script>${appearance}</script>`});
      if(url.origin!==owner)return r.abort();
      if(url.pathname==='/terminal/status')return json({available:true,origin:term,purposes:['claude_manager'],workspace:ws});
      if(url.pathname==='/terminal/open'){opens.push(r.request().postDataJSON());
        return json({window:opens.length.toString(16).padStart(16,'0'),proof:'a'.repeat(43),entry:term+'/terminal/enter'});}
      if(url.pathname==='/terminal/close')return json({});
      if(url.pathname==='/terminal/workspace')return json({},409);
      if(url.pathname==='/drawer.js')return r.fulfill({contentType:'text/javascript; charset=utf-8',body:boot});
      return r.fulfill({contentType:'text/html; charset=utf-8',body:'<div class="nx-scroll"><main data-item-id="1"><div class="first-conversation"></div></main></div><script src="/drawer.js"></script>'});
    });
    const page=await ctx.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await page.goto(owner);
    await wait(()=>page.evaluate(()=>typeof window.adopt==='function'),'drawer');
    assert.equal(await page.evaluate(()=>window.adopt('nie-je-id')),false,'an invalid window id was adopted');
    // antigravity_enrollment.route -> terminal_workspace.prepare_agy: a new active, visible agy_account window.
    ws={windows:[...ws.windows,{id:agyId,title:'',purpose:'agy_account'}],revision:2,active:agyId,visible:true};
    assert.equal(await page.evaluate(id=>window.adopt(id),agyId),true);
    await wait(()=>opens.some(o=>o.workspace===agyId),'open of the agy window');
    await wait(()=>page.evaluate(()=>!document.getElementById('nx-terminal')?.hidden),'visible terminal');
    const tabs=page.locator('#nx-terminal [role="tab"]');
    assert.equal(await tabs.count(),2);
    assert.equal(await tabs.last().getAttribute('aria-selected'),'true');
    const text=await page.locator('#nx-terminal').innerText();
    assert.equal(/Stav sa nepodarilo overiť|Pripojenie zatiaľ nie je dostupné/.test(text),false,'the terminal refused the window: '+text);
    // The bare drawer page has no theme root, so the terminal's theme observer reports one page error, as in
    // test_terminal_workspace.cjs; a refused workspace is caught inside the terminal and shows in its text above.
    assert.ok(errors.every(m=>/MutationObserver/.test(m)),errors.join(' | '));
    return {adoptedWindow:1,opens:opens.filter(o=>o.workspace===agyId).length,invalidRefused:1};
  }finally{await ctx.close();}
}

// 3. The wizard on the real console with a clean inventory and a fixture of /antigravity-profile.
function fixture(providers,projection){
  const item=[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.'}];
  return {
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
    '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item,l0_providers:providers,
      provider_bootstrap:projection,message:[],link:[],subscription:[]},
    '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
    '/setup':{revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',verified_nodes:1,
      ready_providers:['claude'],provider_states:{claude:'ready'}},
    '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:[]},
    '/vault/status':{state:'ready'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/transcribe/status':{available:false},'/manager-thread':{threads:[]},'/terminal/status':{available:false,purposes:[]},
    '/agent-readiness':{agents:[]},'/subscription-calendar':{plans:[],providers:[],totals:{},today:'2026-12-04',until:'2027-01-03'}
  };
}
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
// Server side of antigravity_enrollment.route for one owner, with its view() of a row.
function profileServer(fail={}){
  const rows=[];let withdrawCalls=0;
  const view=row=>({generation:row.generation,profile_id:row.profile,connection_id:row.connection,account_ref:null,account_verified:false,
    external_account_verified:false,enrollment:row.withdrawn?'withdrawn':'enrolled',connected:row.signedIn,
    native_status:row.signedIn?'signed_in_profile_unverified':(row.signedOut?'signed_out':'unverified'),
    status_label:row.signedIn?'Prihlásené v tomto profile, účet neoverený':null,enrolled_at:'2026-12-11T10:00:00'});
  return {rows,answer(q){
    const keys=Object.keys(q).sort();
    if(!SHAPES[q.action] || JSON.stringify(keys)!==JSON.stringify(SHAPES[q.action]))return {status:422,json:{error:'invalid_action'}};
    if(('confirm' in q && q.confirm!==true) || ['generation','request_id'].some(k=>k in q && !uuid.test(q[k])))
      return {status:422,json:{error:'invalid_profile_request'}};
    if(fail[q.action])return fail[q.action];
    if(q.action==='list')return {json:{accounts:rows.map(view)}};
    if(q.action==='enroll'){const row={generation:crypto.randomUUID(),profile:crypto.randomUUID(),connection:crypto.randomUUID(),
      signedIn:false,signedOut:false,withdrawn:false,request:q.request_id,pending:null};rows.push(row);return {json:view(row)};}
    const row=rows.find(r=>r.generation===q.generation);
    if(!row)return {status:404,json:{error:'personal_profile_unknown'}};
    if(q.action==='status'){if(row.pending==='login')row.signedIn=true;if(row.pending==='logout'){row.signedIn=false;row.signedOut=true;}
      row.pending=null;return {json:view(row)};}
    if(q.action==='withdraw'){withdrawCalls++;row.withdrawn=true;
      return withdrawCalls===1?{status:503,json:{...view(row),cleanup_pending:true}}:{json:{...view(row),cleanup_pending:false}};}
    const cmd=q.action==='launch_logout'?'logout':'login';
    if(row.withdrawn || row.signedIn!==(cmd==='logout'))return {status:409,json:{error:'personal_profile_not_pending'}};
    row.pending=cmd;
    return {json:{...view(row),workspace_id:crypto.createHash('sha256').update(q.request_id).digest('hex').slice(0,32),workspace:{}}};
  }};
}
async function console_(browser,{mutate=null,agyState='verified',fail={}}={}){
  const access=JSON.parse(await fs.readFile(path.join(assets,'provider-access.json'),'utf8')).providers;
  const providers=Object.entries(access).map(([key,v])=>({provider_key:key,display_name:key,selector_label:key,
    app_installed:false,modes:[],access:{...v,methods:v.methods.map(m=>({...m,app_installed:false}))}}));
  const states=Object.fromEntries([...providers.map(s=>s.provider_key),'antigravity','grokbot'].map(k=>[k,{
    state:k==='antigravity'?agyState:'not_prepared',observed_at:null,reason:null,components:{}}]));
  const data=fixture(providers,{schema_version:1,observed_at:null,providers:states});
  const server=profileServer(fail),posts=[];
  const ctx=await browser.newContext({viewport:{width:1280,height:820},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
  await ctx.route('**/*',async r=>{
    const req=r.request(),u=new URL(req.url());
    if(u.origin!==origin)return r.abort();
    if(req.method()!=='GET'){
      const body=req.postData() || '';posts.push({path:u.pathname,body});
      if(u.pathname==='/antigravity-profile'){const a=server.answer(JSON.parse(body));return r.fulfill({status:a.status || 200,json:a.json});}
      if(u.pathname==='/api-key-account')return r.fulfill({status:200,json:{accounts:[]}});
      return r.fulfill({json:{}});
    }
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      let body=null;try{body=await fs.readFile(path.join(assets,name));}catch{}
      if(body){if(mutate && name==='agent-wizard.js')body=mutate(String(body));
        return r.fulfill({body,contentType:mime[path.extname(name)]||'application/octet-stream'});}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(s=>{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');},session);
  const page=await ctx.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(origin+'/#/nexus/rozhovory/37');
  await page.waitForFunction(()=>document.querySelector('#content h1') && window.nxAgentWizard,null,{timeout:15000});
  // The owner terminal of the fixture has no workspace; the test records what the wizard hands to it.
  await page.evaluate(()=>{window.__adopt=[];window.__adoptAnswer=true;
    const real=typeof ownerTerminal!=='undefined' && ownerTerminal;
    const stub={adopt:(id,source)=>{window.__adopt.push(id);return window.__adoptAnswer;}};
    if(real)real.adopt=stub.adopt;else ownerTerminal=new Proxy(stub,{get:(t,k)=>k in t?t[k]:()=>{}});
    const b=document.createElement('button');b.type='button';b.id='test-opener';b.textContent='Otvoriť sprievodcu';document.body.prepend(b);});
  return {ctx,page,errors,posts,server};
}
async function openWizard(page){
  await page.evaluate(()=>{const o=document.getElementById('test-opener');o.focus();window.nxAgentWizard.open({origin:o});});
  await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
}
const row=page=>page.locator('dialog .nx-wizard-personal li[data-generation]');
async function wizardRun(browser,mutate=null){
  const {ctx,page,errors,posts}=await console_(browser,{mutate});
  const agyPosts=()=>posts.filter(p=>p.path==='/antigravity-profile').map(p=>JSON.parse(p.body));
  try{
    await openWizard(page);
    const choice=page.locator('dialog [data-provider="antigravity"]');
    assert.equal(await choice.isDisabled(),false,'the verified Antigravity row is inactive');
    assert.match(await choice.textContent(),/Antigravity.*Pripojiť/);
    await choice.click();
    await page.waitForFunction(()=>document.querySelector('dialog .nx-wizard-body h3')?.textContent==='Antigravity: osobný profil');
    await page.locator('dialog .nx-wizard-empty').waitFor();
    await page.locator('dialog [data-act="agy-enroll"]').click();
    await row(page).first().waitFor();
    assert.equal(await row(page).locator('.nx-wizard-state').textContent(),'Prihlásenie zatiaľ nie je overené');
    await row(page).locator('[data-act="agy-login"]').click();
    await wait(()=>page.evaluate(()=>!document.querySelector('dialog.nx-wizard')),'wizard gives way to the terminal');
    const adopted=await page.evaluate(()=>window.__adopt);
    assert.equal(adopted.length,1);assert.match(adopted[0],/^[0-9a-f]{32}$/);
    // Back in the wizard: the status confirms the profile; the server decides, the page only shows it.
    await openWizard(page);
    await page.locator('dialog [data-provider="antigravity"]').click();
    await row(page).first().waitFor();
    await row(page).locator('[data-act="agy-status"]').click();
    await page.waitForFunction(()=>document.querySelector('dialog .nx-wizard-personal li .nx-wizard-state')?.textContent==='Prihlásené v tomto profile, účet neoverený');
    assert.equal(await row(page).locator('[data-act="agy-login"]').count(),0);
    // Without a terminal the wizard stays and says where to continue.
    await page.evaluate(()=>{window.__adoptAnswer=false;});
    await row(page).locator('[data-act="agy-logout"]').click();
    await page.waitForFunction(()=>/prvej konverzácie/.test(document.querySelector('dialog .nx-wizard-personal li .nx-wizard-note')?.textContent || ''));
    assert.equal(await page.evaluate(()=>!!document.querySelector('dialog.nx-wizard[open]')),true);
    // Withdraw asks once; an unfinished cleanup is said and can be repeated.
    const withdraw=row(page).locator('[data-act="agy-withdraw"]');
    await withdraw.click();
    assert.equal(await withdraw.textContent(),'Naozaj odobrať');
    assert.equal(agyPosts().filter(q=>q.action==='withdraw').length,0,'withdraw without the second click');
    await withdraw.click();
    await page.waitForFunction(()=>/čistenie sa nedokončilo/.test(document.querySelector('dialog .nx-wizard-personal li .nx-wizard-note')?.textContent || ''));
    await withdraw.click();await withdraw.click();
    await page.locator('dialog .nx-wizard-empty').waitFor();
    const sent=agyPosts();
    assert.deepEqual(sent.map(q=>q.action).filter(a=>a!=='list'),['enroll','launch_login','status','launch_logout','withdraw','withdraw']);
    for(const q of sent){
      assert.deepEqual(Object.keys(q).sort(),SHAPES[q.action],'shape of '+q.action);
      if('confirm' in q)assert.equal(q.confirm,true);
    }
    const ids=sent.filter(q=>q.request_id).map(q=>q.request_id);
    assert.ok(ids.every(id=>uuid.test(id)) && new Set(ids).size===ids.length,'request_id reused');
    assert.equal(posts.some(p=>p.path==='/provider' && /"action":"(prepare|install)"/.test(p.body)),false,'the wizard installed something');
    assert.equal(posts.some(p=>p.path==='/api-key-account' && /"action":"(store|rotate)"/.test(p.body)),false);
    assert.equal(await page.locator('dialog input:not([type=radio]), dialog textarea').count(),0,'the page asks for a code');
    assert.equal(errors.length,0,errors.join(' | '));
    return {requests:sent.length,adopted:1,withoutTerminalSaid:1,withdrawConfirm:1,cleanupRepeat:1};
  }finally{await ctx.close();}
}
async function errorRun(browser){
  const {ctx,page,errors}=await console_(browser,{fail:{launch_login:{status:503,json:{error:'personal_terminal_unavailable'}}}});
  try{
    await openWizard(page);
    await page.locator('dialog [data-provider="antigravity"]').click();
    await page.locator('dialog [data-act="agy-enroll"]').click();
    await row(page).first().waitFor();
    await row(page).locator('[data-act="agy-login"]').click();
    await page.waitForFunction(()=>/Osobný terminál na tomto serveri nie je pripravený/.test(document.querySelector('dialog .nx-wizard-personal li .nx-wizard-note')?.textContent || ''));
    assert.deepEqual(await page.evaluate(()=>window.__adopt),[]);
    assert.equal(errors.length,0,errors.join(' | '));
  }finally{await ctx.close();}
  const off=await console_(browser,{agyState:'not_prepared'});
  try{
    await openWizard(off.page);
    const choice=off.page.locator('dialog [data-provider="antigravity"]');
    assert.equal(await choice.isDisabled(),true);
    assert.match(await choice.textContent(),/Inštalátor zatiaľ nepotvrdil pripravenosť pripojenia/);
  }finally{await off.ctx.close();}
  return {terminalUnavailableSaid:1,notPreparedInactive:1};
}
const mutants=[
  ['wizard: Antigravity row outside the catalogue',"if(key==='antigravity' && !slot)return","if(false)return",'wizard'],
  ['wizard: no new request_id for login',"const answer=await agy({action,generation:line.dataset.generation,request_id:crypto.randomUUID(),confirm:true});",
    "const answer=await agy({action,generation:line.dataset.generation,request_id:'00000000-0000-4000-8000-000000000001',confirm:true});",'wizard'],
  ['wizard: enroll without confirm',"agy({action:'enroll',request_id:crypto.randomUUID(),confirm:true})","agy({action:'enroll',request_id:crypto.randomUUID()})",'wizard'],
  ['wizard: stays over the terminal',"opener=null;close();\n  }\n  void reload();","\n  }\n  void reload();",'wizard'],
  ['wizard: withdraw without the second click',"if(!armed){armed=true;","if(false){armed=true;",'wizard'],
  ['terminal: rejects the agy window',"['claude_manager','claude_subscription','agy_account']","['claude_manager','claude_subscription']",'terminal'],
  ['terminal: launcher purposes for agy',"window.purpose && window.purpose!=='agy_account' && !state.purposes","window.purpose && !state.purposes",'terminal']
];
(async()=>{
  const browser=await chromium.launch(launchOptions);
  const out={};
  try{
    out.catalogue=await catalogue();
    out.terminal=await terminal(browser);
    out.wizard=await wizardRun(browser);
    out.errors=await errorRun(browser);
    let caught=0;
    for(const [name,from,to,where] of mutants){
      const mutate=t=>{if(!t.includes(from))throw Error('mutant anchor missing: '+name);return t.replace(from,to);};
      try{
        if(where==='terminal')await terminal(browser,mutate);else await wizardRun(browser,mutate);
        console.error('MUTANT SURVIVED: '+name);process.exitCode=1;
      }catch(e){if(/mutant anchor missing/.test(e.message))throw e;caught++;}
    }
    out.mutants=caught+'/'+mutants.length;
    console.log(JSON.stringify(out));
    if(!process.exitCode)console.log('PASS Antigravity personal profile: catalogue untouched, inventory row, exact requests, terminal window, mutants caught.');
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
