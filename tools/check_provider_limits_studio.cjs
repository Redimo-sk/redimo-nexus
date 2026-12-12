// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright'),root=path.resolve(__dirname,'..'),fx=JSON.parse(fs.readFileSync(path.join(root,'docs/limits/provider-limits-v3.example.json')));
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true}),checks=[],out=x=>checks.push(x);
try{const p=await browser.newPage({viewport:{width:1280,height:800},timezoneId:'Europe/Bratislava'}),errors=[],net=[];
p.on('pageerror',e=>errors.push(e.message));const names=['owner-overview.js','agent-readiness.js','provider-limits.js','provider-limits-model.js','provider-limits-messages.js','provider-limits-guides.js','provider-limits.css'];
await p.route('**/*',r=>{const u=new URL(r.request().url()),n=u.pathname.slice(1);
 if(u.origin!=='https://limits.test'||(n&&!names.includes(n))){net.push(u.origin);return r.abort();}
 return r.fulfill({contentType:n.endsWith('js')?'text/javascript':n?'text/css':'text/html',body:n?fs.readFileSync(path.join(root,'foundation',n)):'<!doctype html><html lang="sk"><meta charset="utf-8"><link rel="stylesheet" href="/provider-limits.css"><main id="root"></main></html>'});});
await p.clock.install({time:new Date('2030-01-15T10:01:00Z')});await p.goto('https://limits.test/');const pane=p.locator('nexus-provider-limits');
await p.evaluate(async fx=>{window.fx=fx;window.calls=[];window.report={notifications:{},documents:{},release:{},generated_at:'2030-01-15T10:00:00Z',provider_limits:fx};window.term={};
 const add=(p,k,t)=>{const e=document.createElement(k);if(t!=null)e.textContent=t;p.append(e);return e;};
 const button=(p,t,fn)=>{const e=add(p,'button',t);e.onclick=fn;return e;};
 window.identityStable=true;window.ui={pane:root,title:()=>{},add,button,sameOwner:()=>window.identityStable,request:async url=>{calls.push(url);if(url==='/owner-overview')return report;if(url==='/handbook')return {topics:[]};if(url==='/terminal/status'){if(window.terminalError)throw Object.assign(Error('test source failure'),{status:window.terminalError});if(window.onTerminal)await window.onTerminal();return term;}if(url==='/agent-readiness')return {agents:[],provider_limits:fx};throw Error(url);}};
 const {overview}=await import('/owner-overview.js');overview(ui);},fx);
const m=pane.locator('article').filter({hasText:'Mistral Vibe'}),missing=pane.locator('.nx-limits-awaiting');await m.waitFor();assert.match(await m.innerText(),/103,4 %/);assert.match(await m.innerText(),/Kvóta organizácie/);
assert.equal(await pane.locator('article').count(),15);assert.equal(await missing.count(),5);assert.match(await missing.allInnerTexts().then(x=>x.join(' ')),/Gemini Developer API/);assert.doesNotMatch(await missing.allInnerTexts().then(x=>x.join(' ')),/0 %/);
assert.equal(await p.evaluate(()=>calls.includes('/terminal/status')),false);out('owner overview consumes the 13-provider aggregate; real overrun text and unavailable rows');
assert.equal(await pane.locator('.nx-limits-billing').count(),15);assert.equal(await pane.locator('.nx-limits-count').innerText(),'Poskytovatelia 13 · Služby 15');
const registrations=pane.locator('article .nx-limits-account');
assert.equal(await registrations.count(),15);
for(const service of fx.services){
  const card=pane.locator('article').filter({has:p.getByRole('heading',{name:service.connection_label,exact:true})});
  const label=service.context?.registration_account?.label ?? 'Neoverený';
  assert.equal(await card.locator('.nx-limits-account').innerText(),'Registračný účet · '+label);
}
out('owner Studio entry displays each supplied registration only on its connection and explicitly labels the missing ones');
const bill=who=>pane.locator('article').filter({has:p.getByRole('heading',{name:who,exact:true})}).locator('.nx-limits-billing');
assert.match(await bill('OpenAI Codex').innerText(),/11\. 2\. 2030/);assert.match(await bill('Claude Code').innerText(),/12\. 2\. 2030.*09:30/);
assert.match(await bill('Mistral Chat API').innerText(),/bez predplatného/);assert.match(await bill('DeepSeek API').innerText(),/nezistená/);assert.match(await bill('Kimi Code').innerText(),/nenaplánovaná/);assert.doesNotMatch(await bill('GroqCloud').innerText(),/bez predplatného/);
assert.match(await missing.filter({hasText:'Gemini Developer API'}).innerText(),/Ďalšia platba · nezistená/);
out('one always visible billing line per service; date-only, exact time, no subscription, no scheduled payment and unknown API');
const noValue=pane.locator('.nx-limits-awaiting');
assert.equal(await noValue.count(),5);assert.equal(await noValue.locator('.nx-limits-guide a').count(),5);
const qwen=noValue.filter({hasText:'Qwen'});assert.match(await qwen.innerText(),/QwenCloud → Analytics → Usage/);assert.doesNotMatch(await qwen.innerText(),/Model Studio|models\/limits/);
const google=noValue.filter({hasText:'Gemini Developer API'});assert.match(await google.innerText(),/Nexus zatiaľ nezískal hodnotu kvóty/);assert.match(await google.innerText(),/Google AI Studio → Rate limits/);
assert.match(await noValue.filter({hasText:'Cerebras'}).innerText(),/Cloud Console → Limits/);
const link=google.getByRole('link');assert.equal(await link.getAttribute('href'),'https://ai.google.dev/gemini-api/docs/rate-limits');assert.equal(await link.getAttribute('referrerpolicy'),'no-referrer');await link.focus();assert(await link.evaluate(n=>n===document.activeElement));
const dataHelp=await p.evaluate(async()=>{
 const widget=document.querySelector('nexus-provider-limits'),data=structuredClone(fx),s=data.services.find(x=>x.service_id==='developer-api');
 s.context={connection_id:s.connection_id,evidence_ref:'fixture-local-reader',measured_at:'2030-01-15T10:00:00Z',valid_until:'2030-01-15T10:30:00Z',facts:[
  {id:'nexus.readout.state',label:'Fixture',value:'permission_required'},{id:'nexus.readout.location',label:'Fixture',value:'<b>Projekt A</b>'},{id:'nexus.readout.role',label:'Fixture',value:'Správca projektu'}]};
 widget.setResult({provider_limits:data});const a=[...widget.querySelectorAll('article')].find(x=>x.dataset.serviceKey.includes('developer-api'));let first=a.innerText,safe=!a.querySelector('.nx-limits-guide b');s.service_id='novy-klient';widget.setResult({provider_limits:data});
 const other=[...widget.querySelectorAll('article')].find(x=>x.dataset.serviceKey.includes('novy-klient'));let knownLinks=other.querySelectorAll('.nx-limits-guide a').length;
 s.context.valid_until='2030-01-15T10:00:30Z';s.windows[0].reason='ambiguous_profile';widget.setResult({provider_limits:data});
 let stale=[...widget.querySelectorAll('article')].find(x=>x.dataset.serviceKey.includes('novy-klient')).innerText;
 s.windows[0].reason='not_reported';s.context.valid_until='2030-01-15T10:30:00Z';s.context.facts=[{id:'sample.usage',label:'Spotreba relácie',value:18,unit:'tokens'}];widget.setResult({provider_limits:data});const onlyFacts=[...widget.querySelectorAll('article')].find(x=>x.dataset.serviceKey.includes('novy-klient')).innerText;widget.setResult({provider_limits:fx});
 return {first,safe,knownLinks,stale,onlyFacts};
});assert.match(dataHelp.first,/ďalšie oprávnenie/);assert.match(dataHelp.first,/<b>Projekt A<\/b>.*Správca projektu/);assert(dataHelp.safe);assert.match(dataHelp.onlyFacts,/nezískal hodnotu kvóty/);assert.match(dataHelp.onlyFacts,/Spotreba relácie\s+18/);assert.equal(dataHelp.knownLinks,0);assert.match(dataHelp.stale,/priradiť k tomuto profilu/);assert.doesNotMatch(dataHelp.stale,/Správca projektu|Projekt A|ďalšie oprávnenie/);
out('one ordered card per connection, verified first-screen guide, scoped diagnostics, inert text, keyboard access, expired and foreign route handling');
const signIn = pane.locator('article').filter({hasText:'atlas@example.test'}).locator('.nx-limits-agents');
await p.evaluate(()=>{
 const {provider_id,connection_id,service_id,access_mode,generation,context}=fx.services[0];
 report.provider_agents=[{provider_id,connection_id,service_id,access_mode,generation,agent_id:'demo-agent',
   agent_label:'Iris',measured_at:context.measured_at,valid_until:context.valid_until}];
});
await p.getByRole('button',{name:'Obnoviť stav'}).click();
await signIn.filter({hasText:'Iris'}).waitFor();
await p.evaluate(()=>{
 const s=structuredClone(fx.services[0]);
 delete s.context.facts;delete s.context.plan.renews_at;
 report.provider_limits={version:3,services:[s]};
 report.provider_agents[0].calendar={renews_at:'2030-02-16',amount:44,currency:'EUR',period:'P1M'};
});
await p.getByRole('button',{name:'Obnoviť stav'}).click();
await pane.locator('.nx-limits-price').filter({hasText:'Cena v kalendári'}).waitFor();
assert.match(await pane.locator('.nx-limits-price').innerText(),/44,00\s*EUR \/ mesiac/);
assert.match(await pane.innerText(),/Obnova v kalendári/);
assert.doesNotMatch(await pane.locator('.nx-limits-billing').innerText(),/16\./);
await p.evaluate(()=>{report.provider_agents[0].generation++;report.provider_limits=fx;});
await p.getByRole('button',{name:'Obnoviť stav'}).click();
await signIn.filter({hasText:'neoverené'}).waitFor();
assert.doesNotMatch(await pane.innerText(),/v kalendári/);
await p.evaluate(()=>{delete report.provider_agents;});
out('signed-in agent is removed on generation mismatch');
const renew=pane.locator('article').filter({hasText:'Claude Code'}).locator('.nx-limits-window-reset').first();assert.match(await renew.innerText(),/Obnova/);await renew.focus();assert.match(await pane.locator('[role=tooltip]').innerText(),/15\. 1\. 2030/);await p.keyboard.press('Escape');
await p.evaluate(()=>{delete report.provider_limits;const s=structuredClone(fx.services.find(x=>x.provider_id==='claude'));delete s.connection_state;delete s.context;delete s.generation;
 term={claude_limits:{version:1,services:[s]}};});await p.getByRole('button',{name:'Obnoviť stav'}).click();await p.waitForFunction(()=>document.querySelectorAll('nexus-provider-limits article').length===1);assert.match(await pane.innerText(),/23,5 %/);
await p.evaluate(()=>{term={claude_limits:{version:1,services:[{...structuredClone(window.fx.services[0])}]}};});await p.getByRole('button',{name:'Obnoviť stav'}).click();await pane.waitFor({state:'hidden'});out('older owner overview uses existing authorized terminal result, rejects bad replacements');
const refreshOverview=async()=>{await p.getByRole('button',{name:'Obnoviť stav'}).click();await p.waitForFunction(()=>![...document.querySelectorAll('button')].find(b=>b.textContent==='Obnoviť stav').disabled);};
await p.evaluate(()=>{const part=id=>({version:3,services:[structuredClone(fx.services.find(x=>x.provider_id===id))]});
  window.g=part('grok');window.c=part('claude');report.grok_limits=g;term={claude_limits:c};});
await refreshOverview();assert.equal(await pane.locator('article').count(),2);assert.equal(await pane.locator('article[data-service-key*="claude"]').count(),1);
await p.evaluate(()=>{report.grok_limits={version:3,services:[]};term={claude_limits:c,grok_limits:g};});await refreshOverview();
assert.equal(await pane.locator('article').count(),1);assert.equal(await pane.locator('article[data-service-key*="grok"]').count(),0);
await p.evaluate(()=>{report.grok_limits=g;window.terminalError=503;});await refreshOverview();assert.equal(await pane.locator('article').count(),1);assert.equal(await pane.locator('article[data-service-key*="grok"]').count(),1);
await p.evaluate(()=>{window.terminalError=403;});await refreshOverview();assert.equal(await pane.locator('article').count(),0);
await p.evaluate(()=>{window.terminalError=0;term={provider_limits:fx};});await refreshOverview();assert.equal(await pane.locator('article').count(),1);
await p.evaluate(()=>{term={claude_limits:c};window.onTerminal=async()=>{window.identityStable=false;};});await refreshOverview();assert.equal(await pane.locator('article').count(),0);
await p.evaluate(()=>{window.identityStable=true;delete window.onTerminal;delete report.grok_limits;report.provider_limits={version:3,services:[]};window.priorCalls=calls.filter(x=>x==='/terminal/status').length;});await refreshOverview();
assert.equal(await pane.locator('article').count(),0);assert(await p.evaluate(()=>priorCalls===calls.filter(x=>x==='/terminal/status').length));
out('Partial owner and terminal feeds coexist; empty owner precedence, no stale terminal, revoked or changed owner clears, complete snapshots stay authoritative');
await p.evaluate(async()=>{root.replaceChildren();const {renderReadiness}=await import('/agent-readiness.js');renderReadiness(root,{...ui,
  addBotConnectEntry(controls){ui.button(controls,'Pripojiť bota',()=>{});}
});});await m.waitFor();
await p.getByRole('button',{name:'Pripojiť bota'}).waitFor();out('Studio readiness mounts the same component on a complete scoped result');
const bridge=await p.evaluate(async()=>{const {mountProviderLimitSources}=await import('/provider-limits.js');root.replaceChildren();const widget=mountProviderLimitSources(root);const a=widget.open('claude');const data={version:3,services:[structuredClone(fx.services[1])]};
 const first=a.update(1,data),older=a.update(0,data);const b=widget.open('claude');const oldAgain=a.update(2,data);const current=b.update(3,data);
 let s=structuredClone(data.services[0]),w=s.windows[0];s.context={measured_at:w.measured_at,valid_until:w.valid_until,connection_id:s.connection_id,evidence_ref:'fixture',resets:{entries:[]}};s.windows=[{window_id:'cap',label:'Minúta',status:'capacity',unit:'requests',value:100,precision:'approximate',scope:w.scope,measured_at:w.measured_at,valid_until:w.valid_until},{window_id:'retry',label:'API',status:'retry_only',retry_at:'2030-01-15T10:02:30Z',scope:w.scope,measured_at:w.measured_at,valid_until:w.valid_until}];const ext=b.update(4,{version:3,services:[s]});
 window.fw=widget;window.feed=b;window.data=data;return {first,older,oldAgain,current,ext};});
assert.deepEqual(bridge,{first:true,older:false,oldAgain:false,current:true,ext:true});
assert.match(await p.locator('#root').innerText(),/Strop ≈ 100 požiadaviek/);assert.match(await p.locator('#root').innerText(),/Ďalší pokus/);
assert.equal(await p.locator('progress').count(),0);assert.equal(await p.locator('.nx-limits-grants').innerText(),'Ručné resety');await p.locator('.nx-limits-grants').click();assert.match(await p.locator('[role=tooltip]').innerText(),/prázdny zoznam/);await p.keyboard.press('Escape');
await p.clock.fastForward(100000);assert.doesNotMatch(await p.locator('#root').innerText(),/Ďalší pokus/);
await p.evaluate(()=>{fw.clear();if(feed.update(999,data))throw Error('obsolete handle');});assert.equal(await p.locator('article').count(),0);out('fresh handles, stale response rejection, approximate cap, retry expiry and explicit empty grant list');
assert.deepEqual(net,[]);await p.evaluate(async()=>{
 root.replaceChildren();
 const {overview}=await import('/owner-overview.js');
 window.rev='original';window.refused=false;window.reads=0;
 const request=async url=>{
   if(url==='/owner-overview')return {...report,provider_limits:{version:3,services:[]},private_cards:true};
   if(url==='/owner-limits/scope')return {revision:rev,ttl_ms:60000};
   if(url==='/owner-limits'){
     reads++;
     if(refused)throw Error('denied');
     return {provider_limits:fx,lease:{revision:rev,ttl_ms:60000}};
   }
   return {topics:[]};
 };
 overview({...ui,request,sameOwner:()=>true});
});
await pane.locator('article').filter({hasText:'atlas@example.test'}).waitFor();
await p.evaluate(()=>{rev='replacement';});
await p.clock.fastForward(12500);
await pane.waitFor({state:'hidden'});
assert.equal(await p.evaluate(()=>reads),1);
await p.evaluate(()=>{refused=true;});
await p.getByRole('button',{name:'Obnoviť stav'}).click();
await p.getByText('Súkromný prehľad sa nepodarilo overiť.').waitFor();
assert.equal(await pane.locator('article').count(),0);
out('private route checks owner selection without provider reads, clears replacement and rejects denied refresh');
assert.deepEqual(errors,[]);const result={browser:browser.version(),checks,passed:checks.length,errors,externalRequests:net.length};
if(process.env.LIMITS_EVIDENCE)fs.writeFileSync(path.join(process.env.LIMITS_EVIDENCE,'studio-qa.json'),JSON.stringify(result,null,2));console.log(JSON.stringify(result));
}finally{await browser.close()}})().catch(e=>{console.error(e);process.exitCode=1;});
