// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const {chromium}=require('playwright'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const src=process.argv[2],d=process.env.LIMITS_EVIDENCE;
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true}),net=[],errors=[];
try{const p=await browser.newPage({viewport:{width:1440,height:840},timezoneId:'Europe/Bratislava'});p.on('request',r=>{if(/^https?:/.test(r.url()))net.push(r.url())});p.on('pageerror',e=>errors.push(e.message));
await p.goto(require('node:url').pathToFileURL(src).href);const cards=p.locator('article.nx-limits-card:not(.nx-limits-awaiting)'),tabs=p.locator('.demo-controls');
assert.equal(await cards.count(),10);assert.equal(await p.locator('.nx-limits-awaiting').count(),5);assert.match(await p.locator('.nx-limits-awaiting').allInnerTexts().then(x=>x.join(' ')),/Gemini Developer API/);
assert.equal(await p.locator('.nx-limits-account').count(),15);
assert.equal(await p.locator('.nx-limits-account').filter({hasText:'atlas@example.test'}).count(),1);
assert.equal(await p.locator('.nx-limits-account').filter({hasText:'nova@example.test'}).count(),1);
const atlas=cards.filter({hasText:'atlas@example.test'}),comet=cards.filter({hasText:'comet@example.test'});
assert.match(await atlas.locator('.nx-limits-price').innerText(),/18,50\s*EUR \/ mesiac/);
assert.match(await comet.locator('.nx-limits-price').innerText(),/120,00\s*USD \/ rok/);
assert.match(await atlas.locator('.nx-limits-agents').innerText(),/Iris/);
assert.match(await comet.locator('.nx-limits-agents').innerText(),/Eunomia/);
assert.equal(await comet.locator('.nx-limits-grants').innerText(),'Ručné resety 0');
assert.equal(await atlas.locator('.nx-limits-grants').innerText(),'Ručné resety 1');
if(d)await p.screenshot({path:path.join(d,'13-providerov.png')});
await tabs.getByRole('button',{name:'Claude · obnovy'}).click();assert.equal(await cards.count(),1);assert.equal(await cards.locator('li').count(),3);assert.equal(await cards.locator('progress').count(),2);assert.equal(await cards.locator('.nx-limits-window-reset').count(),3);
const manual=cards.locator('.nx-limits-grants');assert.equal(await manual.innerText(),'Ručné resety 1');await manual.hover();const tip=p.getByRole('tooltip');assert.match(await tip.innerText(),/26\. 1\. 2030, 06:24:00/);assert.match(await tip.innerText(),/Pridelené|Dostupný/);
if(d)await p.screenshot({path:path.join(d,'claude-resety.png')});await p.keyboard.press('Escape');
const when=cards.locator('.nx-limits-window-reset').last();await when.focus();assert.match(await tip.innerText(),/Model A/);assert.match(await tip.innerText(),/19\. 1\. 2030/);await p.keyboard.press('Escape');
await tabs.getByRole('button',{name:'Dva účty a ručné resety'}).click();assert.match(await cards.nth(1).innerText(),/Ručné resety 0/);
await tabs.getByRole('button',{name:'Spoločné predplatné'}).click();const club=cards.filter({has:p.getByRole('heading',{name:'Spoločný tím'})});assert.match(await club.locator('.nx-limits-agents').innerText(),/Iris, Eunomia/);
assert.match(await club.locator('.nx-limits-price').innerText(),/36,00\s*EUR \/ mesiac/);
await club.getByText('Spotreba agentov (2)').click();assert.match(await club.innerText(),/Iris[\s\S]+15 požiadaviek[\s\S]+Eunomia[\s\S]+Spotreba nezmeraná/);assert.equal(await club.locator('progress').count(),1);
await tabs.getByRole('button',{name:'Zmena plánu'}).click();assert.deepEqual(await cards.first().locator('.nx-limits-window-name').allTextContents(),['Mesiac']);
await tabs.getByRole('button',{name:'Po vypršaní'}).click();assert.equal(await cards.count(),0);await tabs.getByRole('button',{name:'13 providerov'}).click();
for(const width of [320,390,1280,1440]){await p.setViewportSize({width,height:800});assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow at '+width);
 if(width===320){const v=cards.filter({hasText:'Claude Code'}).locator('.nx-limits-value').first();assert(await v.evaluate(e=>e.getBoundingClientRect().height<1.6*parseFloat(getComputedStyle(e).lineHeight)));}
 if(width===320&&d)await p.screenshot({path:path.join(d,'mobil.png')});}
assert.deepEqual(errors,[]);assert.deepEqual(net,[]);const result={browser:browser.version(),synthetic:true,scenarios:6,providerIds:13,viewports:[320,390,1280,1440],httpRequests:0,errors};
if(d)fs.writeFileSync(path.join(d,'offline.json'),JSON.stringify(result,null,2));console.log(JSON.stringify(result));
}finally{await browser.close()}})().catch(e=>{console.error(e);process.exitCode=1;});
