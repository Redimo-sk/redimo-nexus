// SPDX-License-Identifier: AGPL-3.0-only
// Real HTTP GET to the release handler and real wizard view. All account inputs are fixtures.
const {chromium}=require('playwright'),assert=require('node:assert/strict'),fs=require('fs'),path=require('path');
(async()=>{const origin='http://127.0.0.1:'+process.argv[2],stage=process.argv[3];
const source=fs.readFileSync(path.join(__dirname,'../foundation/onboarding.js'),'utf8');
const chooser=source.slice(source.indexOf('  function showClaudeSubscription('),source.indexOf('  function showOfficialTerminal('));
const browser=await chromium.launch({channel:'chrome',headless:true});
try{const ctx=await browser.newContext({locale:'sk-SK',serviceWorkers:'block'}),p=await ctx.newPage();p.setDefaultTimeout(7500);
let external=0, measuredResponses=0,lastStatus;const errors=[];
p.on('pageerror',e=>errors.push(e.message));const shell=`<!doctype html><html lang="sk"><meta charset="utf-8"><body><main></main><script type="module">
const controls=document.querySelector('main'),chat={};let stopWatching;
function add(m,t,s){let n=document.createElement(t);if(s)n.textContent=s;m.append(n);return n;}
function button(m,s,fn){let n=add(m,'button',s);n.onclick=fn;return n;} const action=button;
async function request(path){const r=await fetch(path,{headers:{'X-Nexus-Key':'fixture-claude-r3-holder'}});if(!r.ok)throw Error('refused');return r.json();}
${chooser};showClaudeSubscription(add(controls,'p'));</script></body></html>`;
await p.route('**/*',async r=>{let u=new URL(r.request().url());if(u.origin!==origin){external++;return r.abort();}
if(u.pathname==='/qa-shell')return r.fulfill({contentType:'text/html; charset=utf-8',body:shell});
return r.continue();});
p.on('response',r=>{if(new URL(r.url()).pathname==='/terminal/status'){lastStatus=r.status();measuredResponses++;}});
await p.goto(origin+'/qa-shell');const host=p.locator('nexus-provider-limits');
const waitForMeters=(n)=>p.waitForFunction(n=>document.querySelectorAll('nexus-provider-limits progress').length===n,n);
await waitForMeters(2);let nums=()=>host.locator('progress').evaluateAll(ns=>ns.map(n=>Number(n.value)).sort((a,b)=>a-b));assert.deepEqual(await nums(),[0,37]);
const row=(label)=>host.locator('article.nx-limits-card').filter({hasText:label});
assert.equal(await row('QA A').locator('progress').evaluate(n=>n.value),0);
assert.equal(await row('QA B').locator('progress').evaluate(n=>n.value),37);
assert.equal(lastStatus,200);assert.ok((await host.innerText()).includes('QA A')&&(await host.innerText()).includes('QA B'));
fs.writeFileSync(stage,'lost');await p.getByRole('button',{name:'Obnoviť stav',exact:true}).click();
await waitForMeters(1);assert.deepEqual(await nums(),[37]);assert.equal(await row('QA A').locator('progress').count(),0);assert.equal(await row('QA B').locator('progress').evaluate(n=>n.value),37);assert.ok((await host.innerText()).includes('QA B'));
fs.writeFileSync(stage,'unbound');await p.getByRole('button',{name:'Obnoviť stav',exact:true}).click();
await host.waitFor({state:'hidden'});assert.equal(lastStatus,403);assert.ok(measuredResponses>=3);assert.equal(await host.locator('progress').count(),0);
assert.deepEqual(errors,[]);assert.equal(external,0);console.log(JSON.stringify({chrome:browser.version(),actual_http_status_route:true,actual_chooser:true,actual_card:true,two_synthetic_accounts:true,zero_distinct:true,only_A_unavailable_then_only_B_remains:true,owner_session_loss_http:403,card_clears:true,external:0}));
}finally{await browser.close()}})().catch(e=>{console.error(e.message);process.exitCode=1;});
