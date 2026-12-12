// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The real renderFirstChat, showSetupFlow, showOnboarding and nxAgentWizard, no live backend.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const source=process.env.NEXUS_SRC || path.join(__dirname,'../foundation');
function read(name) {
  const alt=process.env.NEXUS_PARKING_OVERLAY;
  return fs.readFileSync(path.join(alt && ['first-chat.js','onboarding.js'].includes(name)?alt:source,name),'utf8');
}
const app=read('app.js'),helpers=app.slice(app.indexOf('function add(parent,'),app.indexOf('async function request('));
assert.ok(helpers.includes('function ownerAccessError('));
const catalog=JSON.parse(read('provider-access.json')).providers;
const results=[],errors=[];
async function run(){
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
 try{
  for(const name of ['codex','grok']){
   const context=await browser.newContext({serviceWorkers:'block'});
   await context.route('**/*',r=>{
     if(r.request().url()==='https://nexus.invalid/')return r.fulfill({contentType:'text/html',body:'<!doctype html><meta charset="UTF-8"><main></main><button id="entry">Pripojiť</button>'});
     errors.push('unexpected request');return r.abort();
   });
   const page=await context.newPage();page.setDefaultTimeout(4500);
   page.on('pageerror',e=>{errors.push(e.message);console.error(e.message);});
   await page.goto('https://nexus.invalid/');
   const slot={provider_key:name,display_name:name,application:name,app_installed:true,modes:['subscription'],access:catalog[name]};
   await page.addScriptTag({content:helpers+FIXTURE.replace('SLOT_JSON',JSON.stringify(slot))});
   for (const f of ['onboarding.js','first-chat.js','setup-flow.js','agent-wizard.js'])await page.addScriptTag({content:read(f)});
   await page.evaluate(()=>{
    renderFirstChat({id:1},document.createElement('h1'),document.createElement('p'));
    document.querySelector('#entry').onclick=e=>nxAgentWizard.open({origin:e.target});
   });
   const tick=()=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
   const open=async()=>{await page.locator('#entry').click();await page.locator('[data-act=provider]').click();await page.locator('[name=nx-wizard-way][value=login]').check();await tick();};
   const close=async()=>{await page.locator('[data-act=close-head]').click();await tick();};
   const record=async stage=>{
    await tick();
    const row=await page.evaluate(()=>({statuses:calls.length,visible:document.querySelector('dialog [data-challenge] a')?.getAttribute('href')?.split('/').pop()||null,allCodes:document.querySelectorAll('[data-challenge]').length,timers:pollTimers.size}));
    results.push({name,stage,...row});
   };
   await tick();await open();await record('first');
   await page.evaluate(()=>{answer='denied';window.dispatchEvent(new Event('focus'));});await record('denied');
   await page.evaluate(()=>{answer='B';});await close();
   await page.evaluate(()=>{window.dispatchEvent(new Event('focus'));});await record('closed-after-denial');
   await open();await record('reopened');
   await page.evaluate(()=>{answer='hold';window.dispatchEvent(new Event('focus'));});await tick();await close();
   await page.evaluate(()=>{answer='C';});await open();await record('remounted');
   await page.evaluate(()=>{for(const respond of late)respond();});await record('late-response');
   await close();await page.evaluate(()=>{window.dispatchEvent(new Event('focus'));});await record('closed-pending');
   await context.close();
  }
  console.log(JSON.stringify({version:browser.version(),results,errors},null,2));
  assert.deepEqual(errors,[]);
  for(const name of ['codex','grok'])assert.deepEqual(results.filter(r=>r.name===name).map(r=>[r.statuses,r.visible,r.allCodes,r.timers]),[
    [1,'A',1,1],[2,null,0,0],[2,null,0,0],[3,'B',1,1],[5,'C',1,1],[5,'C',1,1],[5,null,0,0]
  ]);
 }finally{await browser.close();}
}
const FIXTURE=String.raw`
const pane=document.querySelector('main'),token='synthetic';
const slot=SLOT_JSON,nameKey=slot.provider_key;
const db={first:'qa',mode:'owner-mariadb',message:[],item:[],l0_providers:[slot],provider_bootstrap:{schema_version:1,providers:{[nameKey]:{state:'verified'}}}};
const calls=[],late=[],pollTimers=new Map();
let answer='A',timer=0;
window.setTimeout=(fn,ms)=>{if(ms===2500 || ms===5000)pollTimers.set(++timer,fn);else timer++;return timer;};
window.clearTimeout=id=>pollTimers.delete(id);
const send=(d,s=200)=>new Response(JSON.stringify(d),{status:s});
window.fetch=async (url,opt)=>{
 const obj=JSON.parse(opt.body);
 if(url==='/api-key-account')return send({accounts:[],methods:[]});
 if(url!=='/provider'||obj.provider!==nameKey||obj.action!=='status'){throw Error('unexpected action');}
 calls.push(obj.action);
 if(answer==='denied')return send({error:'personal_owner_required'},403);
 const code=answer==='hold'?'LATE':answer;
 const ok=()=>send({ready:false,login_state:'pending',url:'https://mock.invalid/'+code,code,connection_id:'test-'+code});
 if(answer==='hold')return new Promise(r=>late.push(()=>r(ok())));
 return ok();
};
function composeChat(){return {updateMembers(){},nominations(){}};}
async function request(url){
 if(url==='/onboarding')return {attempts:[]};
 if(url==='/state')return db;
 if(url==='/setup')return {revision:1,ready_providers:[]};
 if(url==='/vault/status')return {state:'ready'};
 if(url==='/goal')return {revision:1,source:'owner',goal_text:'QA'};
 throw Error('unexpected status');
}
`;run().catch(e=>{console.error(e);process.exitCode=1;});
