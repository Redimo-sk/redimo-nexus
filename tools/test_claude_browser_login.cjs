// SPDX-License-Identifier: AGPL-3.0-only
// Regression with the distribution's actual Cockpit/xterm runtime. Every origin is intercepted.
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),zlib=require('zlib'),assert=require('node:assert/strict');
const pkg=process.env.NEXUS_COCKPIT_SYSTEM_DIR,root=path.join(__dirname,'../foundation');
const read=f=>fs.readFileSync(path.join(root,f),'utf8'), owner='https://localhost:33701',term='https://localhost:33702';
const cid=['11111111-1111-4111-8111-111111111111','22222222-2222-4222-8222-222222222222'];
const link='https://claude.ai/oauth/authorize?'+'F'.repeat(45);
const parent=read('first-chat.js'),onboard=read('onboarding.js');
// Exercise the real chooser with the shipped catalogue, as a new browser session sees it.
const modes=onboard.slice(onboard.indexOf('  function setModes('),onboard.indexOf('  const help ='));
const catalogue=JSON.parse(read('provider-access.json')).providers.claude;
const impl=parent.slice(parent.indexOf('  async function personalEntrySignature('),parent.indexOf('  async function prepare(window,initialState)'));
const chooser=onboard.slice(onboard.indexOf('  function showClaudeSubscription('),onboard.indexOf('  function showOfficialTerminal('));
const parentPage='<!doctype html><meta charset=utf-8><body><main></main><script>'+String.raw`
let requests=[],closed=[],stopWatching,fixtures={available:true,origin:TERM,claude_connections:CIDS.map((c,i)=>({connection_id:c,label:i?'Pracovný':'Osobný',can_connect:true,login_state:'idle'}))};
const life=new AbortController(),session='public-fixture-only',unlocked=()=>true,controls=document.querySelector('main');
function add(m,t,s){let n=document.createElement(t);if(s)n.textContent=s;m.append(n);return n;}
function button(m,s,fn){let n=add(m,'button',s);n.onclick=fn;return n;}const action=button;
const queueTerminal=fn=>fn(),revoke=async id=>closed.push(id);
async function request(path,data){if(path==='/terminal/status')return structuredClone(fixtures);
 if(path!=='/terminal/open')throw Error('unexpected path');requests.push(data);
 return {window:'1234567890abcdef',proof:'P'.repeat(43),entry:TERM+'/terminal/enter'};}
`.replaceAll('TERM',JSON.stringify(term)).replace('CIDS',JSON.stringify(cid))+impl+chooser+';const chat={openClaudeSignIn};showClaudeSubscription(add(controls,"p"));</script>';
const wire=String.raw`window.sent=[];window.cockpit={gettext:(a,b)=>b||a,translate(){},user:async()=>({name:"fixture",home:"/tmp",shell:"/bin/sh"}),dbus:()=>({call:async()=>[{v:"test"}],close(){}}),channel(){return {valid:true,addEventListener(k,f){if(k==="message")window.output=s=>f({},s)},removeEventListener(){},control(o){if(o.window)window.geometry=o.window},close(){},send(s){window.sent.push(s)}}}};`;
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});try{
 const ctx=await browser.newContext(),page=await ctx.newPage();ctx.setDefaultTimeout(7500);
 let clicked=0,quotaFrame=false;await ctx.route('**/*',async r=>{
 const u=new URL(r.request().url()),send=(body,contentType='text/html')=>r.fulfill({body,contentType,headers:{'Referrer-Policy':'no-referrer'}});
 if(u.origin===owner)return send(parentPage);
 if(u.origin===term){
 if(u.pathname==='/terminal/enter'){assert.equal(r.request().method(),'POST');assert.match(r.request().postData(),/^proof=P{43}&session=[A-Za-z0-9_-]{43}$/);}
 if(u.pathname==='/terminal/enter' || u.pathname.endsWith('/terminal.html'))return send(fs.readFileSync(path.join(pkg,'terminal.html'),'utf8').replace('<head>','<head><base href="/cockpit+nx1234567890abcdef/@localhost/system/">').replace('<html ','<html data-nx-claude-login="" ').replace('</head>','<meta name="nexus-parent-origin" content="'+owner+'"><meta name="nexus-purpose" content="claude_browser_login"><meta name="nexus-auth-action" content="'+(quotaFrame?'quota-view':'web-login')+'"><link rel="stylesheet" href="/appearance.css"><script defer src="/appearance.js"></script></head>'));
 if(/\/terminal\.(js|css)$/.test(u.pathname))return send(zlib.gunzipSync(fs.readFileSync(path.join(pkg,path.basename(u.pathname)+'.gz'))),u.pathname.endsWith('.js')?'text/javascript':'text/css');
 if(u.pathname.endsWith('/cockpit.js'))return send(wire,'text/javascript');
 if(u.pathname.endsWith('/po.js'))return send('','text/javascript');
 if(u.pathname==='/appearance.js')return send(read('terminal-appearance.js'),'text/javascript');
 if(u.pathname==='/appearance.css')return send(read('terminal-appearance.css'),'text/css');
 }
 if(u.href===link){assert.equal(r.request().headers().referer,undefined);clicked++;return send('<title>Public fixture</title>');}
 return r.abort();});
 page.on('pageerror',e=>console.error(e.message));await page.goto(owner);
 const choice=await page.evaluate(({source,slot})=>{
   const mode=document.createElement('select'),modeLabel=document.createElement('label'),providerKey='claude';
   const officialTerminal=m=>m?.flow==='official_terminal',vendorText=(parent,tag,m,k)=>add(parent,tag,m[k+'_sk']);
   let methods,allowedMethod=null;slot={access:slot};return eval(source+';setModes();mode.value');
 },{source:modes,slot:catalogue});
 assert.equal(choice,'claude_subscription');
 await page.getByRole('button',{name:'Pripojiť účet Pracovný'}).click();
 const f=page.frameLocator('iframe'),fr=await (await page.locator('iframe').elementHandle()).contentFrame();
 await fr.waitForFunction(()=>window.output && window.geometry)
 await fr.evaluate(l=>window.output('Opening browser to sign in…\r\nIf the browser didn\'t open, visit:\r\n'+l+'\r\n'),link);
 assert.equal(await f.getByRole('link').count(),0);
 await fr.evaluate(()=>window.output('Paste code here if prompted > '));
 const a=f.getByRole('link',{name:'Otvoriť prihlásenie Claude'});
 await a.waitFor();const pop=page.waitForEvent('popup');await a.click();const newPage=await pop;await newPage.waitForLoadState();assert.equal(await newPage.evaluate(()=>opener),null);await newPage.close();
 const input=f.getByLabel('Jednorazový kód z Claude stránky',{exact:true});await input.focus();
 await input.evaluate(n=>{const dt=new DataTransfer();dt.setData('text/plain','PUBLIC-QA-FIXTURE');n.dispatchEvent(new ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData:dt}));});
 await input.press('Enter');await fr.waitForFunction(()=>window.sent.join('').includes('PUBLIC-QA-FIXTURE\r'));
 assert.equal(await fr.evaluate(()=>window.sent.join('').split('PUBLIC-QA-FIXTURE').length-1),1);
 assert.deepEqual(await page.evaluate(()=>requests),[{purpose:'claude_browser_login',connection_id:cid[1]}]);
 assert.equal(await page.locator('input,textarea').count(),0);
 await page.evaluate(()=>fixtures.claude_connections[1].can_connect=false);await page.getByRole('button',{name:'Obnoviť stav'}).click();
 assert.equal(await page.locator('iframe').count(),0);assert.equal(await page.evaluate(()=>closed.length),1);
 assert.equal(await page.getByRole('button',{name:'Pripojiť účet Pracovný'}).isDisabled(),true);assert.equal(await page.getByRole('button',{name:'Pripojiť účet Osobný'}).isEnabled(),true);
 await page.getByRole('button',{name:'Pripojiť účet Osobný'}).click();
 const fr2=await (await page.locator('iframe').elementHandle()).contentFrame();await fr2.waitForFunction(()=>window.output && window.geometry);
 await fr2.evaluate(l=>window.output(l.replace('claude.ai/','claude.ai.invalid/')+'\r\nPaste code here if prompted > '),link);
 await fr2.waitForFunction(()=>document.querySelector('.xterm-accessibility-tree').textContent.includes('prompted'));
 assert.equal(await f.getByRole('link').count(),0);assert.equal(await f.getByLabel('Jednorazový kód z Claude stránky').count(),0);
 await page.getByRole('button',{name:'Zavrieť prihlásenie'}).click();
 assert.equal(await page.locator('iframe').count(),0);assert.equal(await page.evaluate(()=>closed.length),2);assert.equal(clicked,1);
 await page.getByRole('button',{name:'Pripojiť účet Osobný'}).click();await page.locator('iframe').waitFor();
 await page.evaluate(()=>{fixtures.claude_connections[0].login_state='ready';fixtures.claude_connections[0].reported_at='fixture-fresh';});
 await page.getByRole('button',{name:'Obnoviť stav'}).click();await page.getByText('Claude Code potvrdil prihlásenie pre Osobný.').waitFor();
 assert.equal(await page.locator('iframe').count(),0);await page.getByRole('button',{name:'Odpojiť účet Osobný'}).click();await page.locator('iframe').waitFor();
 assert.deepEqual(await page.evaluate(()=>requests.at(-1)),{purpose:'claude_browser_disconnect',connection_id:cid[0]});
 await page.evaluate(()=>{fixtures.claude_connections[0].local_hold=true;fixtures.claude_connections[0].login_state='idle';});
 await page.getByRole('button',{name:'Obnoviť stav'}).click();await page.getByText('Pripojenie Osobný je v Nexuse odpojené.').waitFor();
 await page.getByRole('button',{name:'Obnoviť účet Osobný'}).click();await page.locator('iframe').waitFor();
 assert.deepEqual(await page.evaluate(()=>requests.at(-1)),{purpose:'claude_browser_restore',connection_id:cid[0]});
 await page.evaluate(()=>{fixtures.claude_connections[0].local_hold=false;fixtures.claude_connections[0].login_state='ready';});
 await page.getByRole('button',{name:'Obnoviť stav'}).click();await page.getByText('Claude Code potvrdil prihlásenie pre Osobný.').waitFor();
 quotaFrame=true;await page.getByRole('button',{name:'Načítať limity pre Osobný'}).click();await page.locator('iframe').waitFor();
 await page.frameLocator('iframe').getByText('Čítajú sa dostupné limity z Claude Code.').waitFor();
 assert.equal(await page.frameLocator('iframe').getByLabel('Jednorazový kód z Claude stránky').count(),0);
 assert.deepEqual(await page.evaluate(()=>requests.at(-1)),{purpose:'claude_browser_usage',connection_id:cid[0]});
 await page.evaluate(()=>{fixtures.claude_connections[1].quota_panel_evidence='other';fixtures.claude_connections[0].reported_at='other-refresh';});
 await page.getByRole('button',{name:'Obnoviť stav'}).click();assert.equal(await page.locator('iframe').count(),1);
 await page.evaluate(()=>{fixtures.claude_connections[0].quota_panel_evidence='new-own-receipt';});
 await page.getByRole('button',{name:'Obnoviť stav'}).click();await page.getByText('Limity pre Osobný boli načítané.').waitFor();
 assert.equal(await page.getByRole('button',{name:'Pripojiť účet Pracovný'}).isDisabled(),true);
 console.log('PASS Chrome '+browser.version()+' / Cockpit 314: explicit B, prompted official link, native xterm paste + Enter exactly once, no parent code field, revoked B without A, explicit A cancellation, foreign hostname rejected, disconnect, restore and read usage only for the chosen account; external requests 0.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
