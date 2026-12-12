// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright');
const os=require('node:os'),cp=require('node:child_process');
const root=path.resolve(__dirname,'..'), output=process.env.LIMITS_EVIDENCE;
const json=p=>JSON.parse(fs.readFileSync(path.join(root,p),'utf8'));
const base=json('docs/limits/provider-limits-v2.example.json'),legacy=json('docs/limits/provider-limits-v1.example.json');
const files=['provider-limits.js','provider-limits-model.js','provider-limits-messages.js','provider-limits-guides.js','provider-limits.css'];
const start=Date.parse('2030-01-15T10:01:00Z'),checks=[],mark=s=>checks.push(s);
const html='<!doctype html><html lang="sk"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Limits</title><link rel="icon" href="data:,"><link rel="stylesheet" href="/provider-limits.css"><style>:root{color-scheme:light dark;--studio-link:light-dark(#115766,#82d7e2);--studio-line:light-dark(#a6bac0,#687b80);--studio-sheet:light-dark(#fff,#203036);--studio-muted:light-dark(#465963,#bfd0d4)}body{font:15px/1.35 system-ui,sans-serif;background:light-dark(#f2f6f7,#152329);margin:0;padding:12px}</style><main><div id="view"></div></main></html>';
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true}),net=[],errors=[];
 const ctx=await browser.newContext({viewport:{width:1280,height:720},serviceWorkers:'block',reducedMotion:'reduce',timezoneId:'Europe/Bratislava'});
 try{
  await ctx.route('**/*',r=>{const u=new URL(r.request().url()),file=u.pathname.slice(1);
    if(u.origin!=='https://limits.test'||r.request().method()!=='GET'||(file&&!files.includes(file))){net.push(u.origin);return r.abort();}
    return r.fulfill(!file?{contentType:'text/html; charset=utf-8',body:html}:{contentType:file.endsWith('css')?'text/css':'text/javascript',body:fs.readFileSync(path.join(root,'foundation',file))});});
  const p=await ctx.newPage();p.on('pageerror',e=>errors.push(e.message));p.setDefaultTimeout(20000);
  await p.clock.install({time:new Date(start)});await p.clock.pauseAt(new Date(start+1000));await p.goto('https://limits.test/');
  await p.evaluate(async x=>{const {mountProviderLimits}=await import('/provider-limits.js');window.mount=mountProviderLimits;window.bus=new EventTarget();
   window.subscribed=0;window.unsubscribed=0;
   window.widget=mount(view,x,{subscribe:put=>{subscribed++;const fn=e=>put(e.detail);bus.addEventListener('snapshot',fn);return ()=>{unsubscribed++;bus.removeEventListener('snapshot',fn);};}});
  },base);
  const emit=x=>p.evaluate(f=>bus.dispatchEvent(new CustomEvent('snapshot',{detail:f})),x);
  const update=x=>p.evaluate(f=>widget.update(f),x);
  const cards=p.locator('.nx-limits-card:not(.nx-limits-awaiting)'),a=cards.nth(0),b=cards.nth(1),c=cards.nth(2),tip=p.locator('[role=tooltip]'),quota=a.locator('.nx-limits-grants');
  assert.equal(await cards.count(),5);assert.deepEqual(await a.locator('.nx-limits-window-name').allTextContents(),['5 h','7 dní']);
  assert.deepEqual(await b.locator('.nx-limits-window-name').allTextContents(),['7 dní']);assert.deepEqual(await c.locator('.nx-limits-window-name').allTextContents(),['Mesiac']);
  assert.match(await a.innerText(),/Využité 28 %/);assert.match(await a.innerText(),/Ručné resety 2/);assert.match(await b.innerText(),/Ručné resety 0/);
  assert.match(await a.innerText(),/Obnova plánu/);assert.match(await a.innerText(),/Merané/);assert.match(await cards.last().innerText(),/Zostáva 0 požiadaviek/);
  assert.equal(await cards.last().locator('progress,.nx-limits-window-reset,.nx-limits-grants').count(),0);
  mark('first screen, actual weekly/monthly/5h rows only, real zero and missing fields');
  const regRow='.nx-limits-account';
  const registrationTest=structuredClone(base);
  const accountProfile=registrationTest.services[0];
  accountProfile.context.registration_account={id:'fixture-account-red',label:'red@example.test'};
  registrationTest.services[1].context.registration_account={id:'fixture-account-blue',label:'blue@example.test'};
  await emit(registrationTest);
  assert.equal(await a.locator(regRow).innerText(),'Registračný účet · red@example.test');
  assert.match(await b.locator(regRow).innerText(),/blue@example\.test/);
  accountProfile.context.plan.ends_at='2030-01-15T10:01:00Z';
  await emit(registrationTest);
  const firstProfile=p.locator('article').filter({has:p.getByRole('heading',{name:accountProfile.connection_label,exact:true})});
  assert.equal(await firstProfile.locator(regRow).count(),1);
  assert.match(await firstProfile.locator(regRow).innerText(),/red@example\.test/);
  assert.equal(await firstProfile.locator('progress,.nx-limits-grants').count(),0);
  accountProfile.context.valid_until='2030-01-15T10:01:00Z';
  await emit(registrationTest);
  assert.match(await firstProfile.locator(regRow).innerText(),/Neoverený/);
  assert.doesNotMatch(await p.locator('#view').innerText(),/red@example\.test/);
  await emit(legacy);
  assert.equal(await p.locator(regRow).count(),await p.locator('article').count());
  assert.match(await p.locator(regRow).first().innerText(),/Neoverený/);
  await emit(base);
  mark('registration on the first screen follows its connection and evidence lifetime independently of the plan');

  await quota.hover();assert(await tip.isVisible());assert.match(await tip.innerText(),/26\. 1\. 2030, 06:24:00 SEČ/);
  assert.match(await tip.innerText(),/4\. 2\. 2030, 21:45:00 SEČ/);assert.match(await tip.innerText(),/Použiteľné teraz · 1/);
  await p.keyboard.press('Escape');assert(await tip.isHidden());
  const reset=a.locator('.nx-limits-window-reset').first();await reset.focus();assert.match(await tip.innerText(),/15\. 1\. 2030, 13:20:00 SEČ/);
  assert(await reset.getAttribute('aria-describedby'));await p.keyboard.press('Escape');assert(await tip.isHidden());
  await quota.focus();await p.keyboard.press('Enter');assert(await tip.isVisible());await p.keyboard.press('Escape');assert(await tip.isHidden());
  await quota.click();assert(await tip.isVisible());await p.locator('h2').click();assert(await tip.isHidden());mark('distinct exact window renewal and each grant expiry; hover, focus, Enter, Escape, outside click');
  let f=structuredClone(base);const v=f.services[0],month=structuredClone(f.services[2].windows[0]);month.scope.connection_id=v.connection_id;
  v.windows=[month];v.context.plan={name:'Mesačný plán',changed_at:'2030-01-15',previous_name:'Plus'};delete v.context.resets;
  const charge=(day)=>[{id:'nexus.billing.status',label:'Fixture',value:'active'},{id:'nexus.billing.next_charge',label:'Fixture',value:day}];
  v.context.facts=charge('2030-02-11');await emit(f);const bill=a.locator('.nx-limits-billing');assert.match(await bill.innerText(),/11\. 2\. 2030/);
  await bill.locator('button').focus();assert.doesNotMatch(await tip.innerText(),/11\. 2\. 2030, 00:00/);await p.keyboard.press('Escape');
  v.context.facts=charge('2030-03-19T13:22:00Z');const before=await b.innerText();await emit(f);assert.match(await bill.innerText(),/19\. 3\. 2030.*14:22/);assert.doesNotMatch(await bill.innerText(),/11\. 2\. 2030/);assert.deepEqual(await a.locator('.nx-limits-window-name').allTextContents(),['Mesiac']);assert.equal(await quota.count(),0);
  assert.match(await a.innerText(),/Plus → Mesačný plán/);assert.doesNotMatch(await a.innerText(),/5 h|7 dní|Ručné resety 2/);assert.equal(before,await b.innerText());
  v.windows=[];delete v.context;await emit(f);assert.equal(await cards.count(),4);await emit(base);assert.equal(await cards.count(),5);assert.equal(await p.evaluate(()=>subscribed),1);
  mark('one subscription, live plan change on same connection, old fields removed, second account untouched');
  f=structuredClone(base);f.services[0].connection_state='disconnected';f.services[1].connection_state='unknown';await emit(f);assert.equal(await cards.count(),3);
  assert.doesNotMatch(await p.locator('#view').innerText(),/Iris|Eunomia/);
  await emit(legacy);assert.equal(await cards.count(),2);assert.equal(await b.locator('li').count(),1);assert.match(await a.innerText(),/Zostáva 0 požiadaviek/);
  assert.doesNotMatch(await p.locator('#view').innerText(),/Neznáme|Nedostupné/);
  mark('v1 source compatibility, no unconnected accounts or invented placeholder rows');
  f=structuredClone(base);const w=f.services[0].windows[0];w.resets_at='2030-01-15T10:01:03Z';f.services[0].context.resets.entries[0].expires_at='2030-01-15T10:01:04Z';
  await emit(f);await p.clock.fastForward(2500);assert.equal(await a.locator('li').count(),1);
  await quota.focus();await p.clock.fastForward(1000);assert.doesNotMatch(await a.innerText(),/Ručné resety 2/);assert.match(await tip.innerText(),/Reset 2/);assert.doesNotMatch(await tip.innerText(),/Reset 1|Počet/);
  f.services[0].context.valid_until='2030-01-15T10:01:06Z';await emit(f);await p.clock.fastForward(2000);assert.equal(await quota.count(),0);assert.doesNotMatch(await a.innerText(),/Plus|Lokálne meranie/);
  f=structuredClone(base);f.services[0].context.plan.ends_at='2030-01-15T10:01:08Z';await emit(f);await p.clock.fastForward(3000);assert.equal(await cards.filter({has:p.getByRole('heading',{name:'Iris',exact:true})}).count(),0);assert.match(await p.locator('.nx-limits-awaiting').allInnerTexts().then(x=>x.join(' ')),/Iris/);
  mark('reset, measurement, plan and context deadlines; no stale number or revised grant total guessed');
  f=structuredClone(base);const grant=f.services[0].context.resets;delete grant.entries;await emit(f);await quota.hover();assert.match(await tip.innerText(),/Expirácia neuvedená/);
  f.services[0].context.plan.changed_at='2030-01-14';f.services[0].context.plan.previous_name='Starter';grant.entries=[{id:'date',label:'Deň',expires_on:'2030-02-01'}];await emit(f);
  await quota.focus();assert.match(await tip.innerText(),/Platí do 1\. 2\. 2030/);assert.doesNotMatch(await tip.innerText(),/00:00/);
  f.services[0].context.facts=[{id:'label',label:'<img src=x>',value:false}];await emit(f);assert.equal(await a.locator('img').count(),0);assert.match(await a.innerText(),/<img src=x> Nie/);
  f.services[0].context.connection_id='wrong';assert.equal(await update(f),false);assert.equal(await cards.count(),0);mark('date precision, unknown expiry, boolean false, text safety and invalid binding clears view');
  f=structuredClone(base);const member=s=>Object.fromEntries(['provider_id','connection_id','service_id','access_mode'].map(k=>[k,s[k]]));f.services[0].windows[0].scope={kind:'shared',pool_id:'demo',evidence_ref:'fixture',members:f.services.slice(0,2).map(member)};
  f.services[1].windows[0].status='non_numeric';for(const k of ['quantity','unit','value'])delete f.services[1].windows[0][k];
  await emit(f);assert.match(await a.innerText(),/Spoločná kvóta/);assert.doesNotMatch(await b.innerText(),/Spoločná kvóta/);assert.match(await b.innerText(),/neuvádza číselnú kvótu/);
  f=structuredClone(base);const only=f.services[0].windows[0];only.status='reset_only';for(const k of ['quantity','unit','value'])delete only[k];await emit(f);assert.equal(await a.locator('li').first().locator('progress,strong').count(),0);assert(await a.locator('li').first().locator('.nx-limits-window-reset').isVisible());
  const ids=Object.keys(json('foundation/provider-bootstrap.json').providers);await emit({version:2,services:ids.map(provider_id=>({...base.services[0],provider_id}))});assert.equal(await cards.count(),13);
  mark('shared scope, documented nonnumeric service and same component for all 13 provider IDs');
  await emit(base);await quota.focus();await emit(base);assert(await quota.evaluate(e=>e===document.activeElement));await p.keyboard.press('Escape');
  const more=b.locator('summary');await more.focus();await p.keyboard.press('Space');assert(await b.locator('details').evaluate(e=>e.open));await emit(base);assert(await more.evaluate(e=>e===document.activeElement && e.closest('details').open));
  for(const width of [320,390,1280,1440]){await p.setViewportSize({width,height:800});assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await p.mouse.move(0,0);await quota.hover();await tip.waitFor({state:'visible'});const box=await tip.boundingBox();assert(box.x>=0&&box.x+box.width<=width+1);await p.keyboard.press('Escape');}
  if(await more.evaluate(e=>e.closest('details').open))await more.click();
  const sizes=(await cards.evaluateAll(es=>es.map(e=>Math.round(e.getBoundingClientRect().height))));assert(Math.max(...sizes)<196,sizes.join(','));
  await p.emulateMedia({forcedColors:'active'});assert(await a.isVisible());await p.emulateMedia({colorScheme:'dark',forcedColors:'none'});assert(await a.isVisible());
  mark('focus and disclosure preserved, four viewports, bounded tooltip and compact card heights');

  await emit(base);const central=cards.filter({has:p.getByRole('heading',{name:'Tím Orion',exact:true})});
  assert.equal(await central.count(),1);assert.match(await central.innerText(),/orion@example.test/);assert.doesNotMatch(await central.innerText(),/24 požiadaviek|7 požiadaviek/);
  const dis=central.locator('.nx-limits-members>summary');await dis.focus();await p.keyboard.press('Enter');assert.match(await central.innerText(),/Atlas[\s\S]*24 požiadaviek[\s\S]*Nova[\s\S]*7 požiadaviek/);
  assert.equal(await central.locator('progress').count(),2);await emit(base);assert(await dis.evaluate(e=>e.closest('details').open && document.activeElement===e));
  let gfix=structuredClone(base);gfix.subscriptions[0].members[0].usage=[];gfix.subscriptions[0].members[1].usage[0].value=0;
  await emit(gfix);assert.match(await central.innerText(),/Atlas[\s\S]*Spotreba nezmeraná[\s\S]*Nova[\s\S]*0 požiadaviek/);assert.doesNotMatch(await central.innerText(),/24 požiadaviek/);
  gfix.subscriptions[0].members.shift();await emit(gfix);assert.match(await central.innerText(),/Spotreba agentov \(1\)/);assert.equal(await central.getByRole('heading',{name:'Atlas',exact:true}).count(),0);
  await emit(base);if(await dis.evaluate(e=>e.closest('details').open))await dis.click();mark('one subscription card, verified registration, two agents on one connection; measured, zero, absent and revoked member');

  gfix=structuredClone(base);const shared=gfix.subscriptions[0],primary=gfix.services[3];primary.context.facts=charge('2030-02-14');
  shared.summary_fields=(shared.summary_fields||[]).filter(k=>k!=='facts');await emit(gfix);
  const groupBill=central.locator(':scope > .nx-limits-billing');assert.match(await groupBill.innerText(),/nezistená/);
  if(!await dis.evaluate(e=>e.closest('details').open))await dis.click();assert.match(await central.locator('details .nx-limits-billing').innerText(),/14\. 2\. 2030/);
  shared.summary_fields.push('facts');await emit(gfix);assert.match(await groupBill.innerText(),/14\. 2\. 2030/);await emit(base);
  mark('unshared billing remains under the member; group needs explicitly scoped evidence');
  gfix=structuredClone(base);gfix.services[3].context.plan.ends_at='2030-01-15T10:00:30Z';await emit(gfix);
  if(!await dis.evaluate(e=>e.closest('details').open))await dis.click();assert.equal(await central.locator('progress').count(),0);
  assert.doesNotMatch(await central.innerText(),/62 %|77 %|24 požiadaviek|7 požiadaviek/);
  assert.match(await central.innerText(),/Spotreba nezmeraná/);await emit(base);
  mark('expired plan removes both shared and per-agent figures while registration remains verified');
  for(const [lang,word] of [['en','Manual resets'],['cs','Ruční resety']]){await p.evaluate(({lang,base})=>{widget.destroy();window.widget=mount(view,base,{locale:lang});},{lang,base});assert.match(await quota.innerText(),new RegExp(word));}
  assert.equal(await p.evaluate(()=>unsubscribed),1);assert.equal(await update({version:99,services:[]}),false);assert(await update({version:2,services:[]}));
  await p.evaluate(()=>widget.destroy());assert.equal(await cards.count(),0);assert.deepEqual(errors,[]);assert.deepEqual(net,[]);mark('three languages, disposal unsubscribes, no external traffic or JS errors');
  const mobile=await browser.newContext({viewport:{width:320,height:680},isMobile:true,hasTouch:true,serviceWorkers:'block',timezoneId:'Europe/Bratislava'});
  const temp=fs.mkdtempSync(path.join(os.tmpdir(),'limits-ui-'));
  try{const touch=await mobile.newPage();const preview=process.env.LIMITS_PREVIEW||path.join(temp,'preview.html');
    if(!process.env.LIMITS_PREVIEW)cp.execFileSync(process.env.PYTHON||'python',['-B',path.join(root,'tools/preview_provider_limits.py'),preview]);
    await touch.goto(require('node:url').pathToFileURL(preview).href);await touch.getByRole('button',{name:'Claude · obnovy'}).tap();const tg=touch.locator('.nx-limits-grants').first();await tg.tap();assert(await touch.locator('[role=tooltip]').isVisible());
    await touch.locator('h2').tap();assert(await touch.locator('[role=tooltip]').isHidden());mark('physical touch events in Chrome mobile emulation open and dismiss exact expiry');}finally{await mobile.close();fs.rmSync(temp,{recursive:true,force:true});}
  const result={browser:browser.version(),checks,passed:checks.length,external_requests:net.length,page_errors:errors,fixture_card_heights_at_1440:sizes};
  if(output){fs.mkdirSync(output,{recursive:true});fs.writeFileSync(path.join(output,'chrome.json'),JSON.stringify(result,null,2)+'\n');}console.log(JSON.stringify(result));
 }finally{await ctx.close();await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
