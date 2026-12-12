// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The real wizard, onboarding, drawer and terminal focus bridge. All hosts are simulated.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path');
const crypto=require('node:crypto'),{chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC||path.join(__dirname,'../foundation'));
const read=name=>fs.readFile(path.join(assets,name));
const owner='https://nexus.invalid',term=owner+':8444';
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2'};
const signed='Prihlásené v tomto profile. Účet Google je neoverený.';
const button=(node,name)=>node.getByRole('button',{name,exact:true});
const key=()=>crypto.randomUUID();
async function run(){
 const catalog=JSON.parse(await read('provider-access.json')).providers;
 const method=catalog.antigravity?.methods.find(m=>m.id==='antigravity_personal');
 assert.equal(method?.flow,'official_terminal');
 const slot={provider_key:'antigravity',display_name:'Antigravity',selector_label:'Antigravity',modes:[],app_installed:true,
   access:{...catalog.antigravity,methods:[{...method,app_installed:true}]}};
 const manager={provider_key:'claude',display_name:'Claude',selector_label:'Claude',modes:['subscription'],app_installed:true,access:catalog.claude};
 const ws={revision:1,visible:false,windows:[],active:null};
 const fixture={
  '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
  '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:''}],message:[],subscription:[],link:[],l0_providers:[manager,slot],
   provider_bootstrap:{schema_version:1,providers:{claude:{state:'verified',components:{}},antigravity:{state:'verified',components:{}}}}},
  '/goal':{text:'Cieľ',revision:1,phase:'direction',tasks:[]},
  '/setup':{revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',
    verified_nodes:1,ready_providers:['claude'],provider_states:{claude:'ready'}},
  '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka',attempts:[]},
  '/vault/status':{state:'ready'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
  '/agent-readiness':{agents:[]},'/transcribe/status':{available:false},'/manager-thread':{threads:[]},
  '/terminal/status':{available:true,origin:term,purposes:[],workspace:ws},
  '/subscription-calendar':{plans:[],providers:[],totals:{},today:'2026-01-01',until:'2026-01-30'}
 };
 const appearance=await read('terminal-appearance.js');
 const rows=[],launches=[],opens=[],withdrawals=[],checks=[],faults=[],errors=[];
 const ids=['a'.repeat(32),'b'.repeat(32)];
 const session=crypto.randomBytes(32).toString('base64url');
 let mismatch=true,entries=0,probes=0;
 function profile(q){
  if(q.action==='readiness'){
   assert.deepEqual(q,{action:'readiness'});
   probes++;
   if(probes===1)return {ready:false,reason:'personal_runtime_unavailable'};
   if(probes===2)return {ready:'true'};
   return {ready:true};
  }
  if(q.action==='list')return {accounts:rows.filter(r=>r.enrollment==='enrolled')};
  if(['enroll','launch_login'].includes(q.action)){
   assert.equal(q.confirm,true);assert.match(q.request_id,/^[0-9a-f-]{36}$/);
  }
  if(q.action==='enroll'){
   assert.ok(rows.length<2);
   const item={generation:key(),profile_id:key(),connection_id:key(),account_ref:null,account_verified:false,
    external_account_verified:false,enrollment:'enrolled',connected:false,native_status:'unverified',status_label:null,
    enrolled_at:'2026-01-01T10:00:00'};
   rows.push(item);return item;
  }
  const i=rows.findIndex(r=>r.generation===q.generation);
  assert.notEqual(i,-1);const row=rows[i],id=ids[i];
  if(q.action==='launch_login'){
   launches.push(q);
   const window={id,title:'Antigravity',purpose:'agy_account'};
   if(!ws.windows.some(w=>w.id===id))ws.windows.push(window);
   ws.revision++;ws.active=id;ws.visible=true;
   // Same valid generation and a real-looking terminal, wrong connection.
   if(i===1&&mismatch){mismatch=false;return {...row,connection_id:rows[0].connection_id,workspace_id:id,workspace:ws};}
   return {...row,workspace_id:id,workspace:ws};
  }
  if(q.action==='status'){
   assert.ok(opens.includes(id));checks.push(i);return Object.assign(row,{connected:true,native_status:'signed_in_profile_unverified',
    status_label:signed,account_ref:row.account_ref||key()});
  }
  assert.deepEqual(q,{action:'withdraw',generation:rows[0].generation,confirm:true});
  withdrawals.push(i);ws.windows=ws.windows.filter(w=>w.id!==id);ws.revision++;
  return Object.assign(row,{connected:false,enrollment:'withdrawn',native_status:'unverified',status_label:null,account_ref:null,cleanup_pending:false});
 }
 const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||'chrome',headless:true,
   args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND']});
 try{
  const c=await browser.newContext({viewport:{width:1440,height:900},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
  await c.addInitScript(([o,s])=>{if(location.origin===o){sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');}},[owner,session]);
  await c.route('**/*',async r=>{
   const req=r.request(),u=new URL(req.url()),reply=json=>r.fulfill({json});
   try{
    if(u.origin===term&&u.pathname==='/terminal/enter'){
     assert.equal(req.method(),'POST');entries++;
     return r.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><html id="system-terminal-page"><meta name="nexus-parent-origin" content="'+owner+'"><div id="terminal"><textarea class="xterm-helper-textarea"></textarea></div><script>'+appearance+'</script>'});
    }
    assert.equal(u.origin,owner);
    if(req.method()==='POST'){
     const q=req.postDataJSON();
     if(u.pathname==='/api-key-account'){assert.ok(['list','methods'].includes(q.action));return reply({accounts:[],methods:[]});}
     if(u.pathname==='/provider'){assert.equal(q.action,'access');return reply(q.provider==='antigravity'?slot:manager);}
     if(u.pathname==='/antigravity-profile'){
      assert.ok(req.headers()['x-nexus-key']===session,'missing owning session');
      return reply(profile(q));
     }
     if(u.pathname==='/terminal/open'){
      assert.deepEqual(q,{workspace:ids[opens.length]});assert.equal(q.workspace,ws.active);
      opens.push(q.workspace);
      return reply({window:opens.length.toString(16).padStart(16,'0'),proof:'a'.repeat(43),entry:term+'/terminal/enter'});
     }
     if(u.pathname==='/terminal/workspace'){
      assert.deepEqual(q,{action:'visibility',visible:false,revision:ws.revision});
      ws.visible=false;ws.revision++;return reply({workspace:ws});
     }
     if(u.pathname==='/terminal/close')return reply({});
     throw Error('unexpected POST '+u.pathname);
    }
    if(Object.hasOwn(fixture,u.pathname))return reply(fixture[u.pathname]);
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)&&mime[path.extname(name)]){
     const body=await read(name);return r.fulfill({body,contentType:mime[path.extname(name)]});
    }
    return r.fulfill({status:404,json:{}});
   }catch(e){faults.push(e.message);return r.fulfill({status:409,json:{}});}
  });
  const p=await c.newPage();p.setDefaultTimeout(7500);p.on('pageerror',e=>errors.push(e.message));
  await p.goto(owner+'/#/nexus/rozhovory/37');
  const dialog=p.locator('dialog.nx-wizard[open]'),drawer=p.locator('#nx-terminal');
  const group=i=>dialog.getByRole('group',{name:'Profil · '+rows[i].connection_id.slice(-8),exact:true});
  const newProfile=button(dialog,'Pripojiť nový profil Google');
  async function wizard(){
   const manager=p.locator('details.manager-settings');
   await manager.waitFor();if(!await manager.evaluate(e=>e.open))await manager.locator(':scope > summary').click();
   await button(p,'Pridať agenta alebo účet').click();
   const choice=dialog.locator('button[data-provider="antigravity"]');
   await choice.waitFor();assert.match(await choice.innerText(),/Pripojiť/);assert.ok(await choice.isEnabled());await choice.click();
   await newProfile.waitFor();assert.ok(await dialog.locator('input[value=login]').isChecked());
   assert.equal(await dialog.locator('input[name=credential]').count(),0);
  }
  async function returnFromTerminal(i){
   await dialog.waitFor({state:'detached'});
   const input=drawer.locator('.nx-terminal-view:not([data-closed]) iframe').contentFrame().locator('textarea');
   await input.waitFor();
   await p.waitForFunction(()=>document.activeElement?.tagName==='IFRAME');
   const frame=p.frames().findLast(f=>f.url()===term+'/terminal/enter');
   await frame.waitForFunction(()=>document.activeElement?.classList.contains('xterm-helper-textarea')&&document.hasFocus());
   await p.keyboard.type('ABC');assert.equal(await input.inputValue(),'ABC');
   assert.equal(opens.at(-1),ids[i]);assert.equal(entries,i+1);
   await p.locator('.nx-terminal-tab').click();await p.waitForFunction(()=>document.querySelector('#nx-terminal').hidden);
   await wizard();const current=group(i);await current.waitFor();
   assert.ok(!(await current.innerText()).includes(signed));
   await button(current,'Overiť stav profilu').click();
   await current.getByText(signed,{exact:true}).waitFor();
  }
  try{
   await wizard();
   assert.equal(probes,0);
   for(const expected of [1,2]){
    await newProfile.click();
    await dialog.getByText('Osobný terminál Antigravity zatiaľ nie je pripravený, preto sa profil nevytvoril.',{exact:true}).waitFor();
    assert.equal(probes,expected);assert.equal(rows.length,0);assert.equal(launches.length,0);
   }
   await newProfile.click();await returnFromTerminal(0);
   assert.equal(probes,3);
   await newProfile.click();await dialog.getByText('Stav profilu sa nepodarilo overiť. Stlač Obnoviť zoznam profilov.',{exact:true}).waitFor();
   assert.equal(mismatch,false);assert.deepEqual(opens,[ids[0]]);assert.equal(entries,1);
   assert.ok(await drawer.evaluate(e=>e.hidden));assert.equal(rows.length,2);
   await button(dialog,'Obnoviť zoznam profilov').click();await button(group(1),'Otvoriť prihlásenie').click();
   await returnFromTerminal(1);
   assert.equal(launches[1].request_id,launches[2].request_id);
   const B=structuredClone(rows[1]);await button(group(0),'Odpojiť profil').click();
   assert.equal(withdrawals.length,0);await button(group(0),'Potvrdiť odpojenie').click();
   await group(0).getByText('Profil je odpojený. Okná sú zatvorené a miestne prihlásenie je odstránené.',{exact:true}).waitFor();
   await button(dialog,'Obnoviť zoznam profilov').click();await group(0).waitFor({state:'detached'});
   await group(1).getByText(signed,{exact:true}).waitFor();
   const before=await group(1).getByText(signed,{exact:true}).elementHandle();
   await button(group(1),'Overiť stav profilu').click();
   await p.waitForFunction(old=>!old.isConnected,before);
   await group(1).getByText(signed,{exact:true}).waitFor();
   assert.equal(probes,4);assert.deepEqual(checks,[0,1,1]);assert.deepEqual(rows[1],B);assert.deepEqual(withdrawals,[0]);assert.deepEqual(opens,ids);
   assert.deepEqual(ws.windows.map(w=>w.id),[ids[1]]);assert.equal(launches.length,3);
   assert.deepEqual(faults,[]);assert.deepEqual(errors,[]);
   console.log('PASS Chrome '+browser.version()+' Antigravity wizard, two profiles, exact terminals and immediate ABC, mismatched connection rejected, retry, return, status and withdraw A with B intact.');
  }catch(e){console.error({faults,errors,dialog:await dialog.innerText({timeout:300}).catch(()=>null)});throw e;}
 }finally{await browser.close();}
}
run().catch(e=>{console.error(e.message);process.exitCode=1;});
