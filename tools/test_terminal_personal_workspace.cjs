// SPDX-License-Identifier: AGPL-3.0-only
// Personal terminals. The two origins, roster and PTY are synthetic. No network.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright');
const source=name=>fs.readFileSync(path.join(__dirname,'../foundation',name),'utf8');
const src=source('first-chat.js'),appearance=source('terminal-appearance.js');
const owner='https://owner.test',term=owner+':8444';
const chatLine=src.match(/^\s*(openAntigravityTerminal:async.*),$/m)?.[1];
assert.ok(chatLine,'Antigravity must be exposed to showOnboarding');
const boot=[
  "const pane=document.querySelector('main'),db={mode:'owner-mariadb',item:[{id:1,kind:'chat'}]},token=crypto.randomUUID();",
  "function add(p,t,s){const e=document.createElement(t);if(s)e.textContent=s;p.append(e);return e}",
  "function button(p,s,f){const b=add(p,'button',s);b.onclick=f;return b}",
  "async function request(path,data){const r=await fetch(path,{method:data?'POST':'GET',body:data?JSON.stringify(data):undefined});if(!r.ok)throw Object.assign(Error(),{status:r.status});return r.json()}",
  src.slice(src.indexOf('function terminalUnavailableText'),src.indexOf('function renderFirstChat')),
  src.slice(src.indexOf('let terminalOperation=')),
  "authorizedTerminal();const chatAPI={"+chatLine+"};",
  "window.pick=async id=>{const d=document.querySelector('dialog');if(!d.open)d.showModal();const ok=await chatAPI.openAntigravityTerminal(d.querySelector('button'),id);if(ok)d.close();return ok;};"
].join('\n');
const A='a'.repeat(32),B='b'.repeat(32),C='c'.repeat(32),D='d'.repeat(32),E='e'.repeat(32);
const roster=()=>[A,B,C,D].map((id,i)=>({id,purpose:['agy_account','agy_account','codex_account','claude_manager'][i],title:'Personal'}));
const snapshot=(id,revision=2)=>({active:id,windows:roster(),visible:true,revision});
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND']});
 try{
  const ctx=await browser.newContext({serviceWorkers:'block'}),p=await ctx.newPage();
  const opens=[],closes=[],writes=[],errors=[];
  p.setDefaultTimeout(4500);p.on('pageerror',e=>errors.push(e.message));
  let ws={...snapshot(C,1),visible:false},available=true,purposes=[],deny=false,phase=null,read=0;
  function pause(at){
    let signal,release;
    const seen=new Promise(r=>signal=r),wait=new Promise(r=>release=r);
    phase={at,signal,wait};return {seen,release};
  }
  async function gate(at){if(phase?.at===at){const held=phase;phase=null;held.signal();await held.wait;}}
  await ctx.route('**/*',async r=>{
    const url=new URL(r.request().url()),json=(obj,status=200)=>r.fulfill({status,json:obj});
    if(url.origin===term&&url.pathname==='/terminal/enter')return r.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><html id="system-terminal-page"><meta name="nexus-parent-origin" content="'+owner+'"><div id="terminal"><textarea class="xterm-helper-textarea"></textarea></div><script>'+appearance+'</script>'});
    if(url.origin!==owner)return r.abort();
    if(url.pathname==='/terminal/status'){
      read++;const state={origin:term,available,purposes,workspace:ws};await gate('status');return json(state);
    }
    if(url.pathname==='/terminal/open'){
      opens.push(r.request().postDataJSON());const window=opens.length.toString(16).padStart(16,'0');
      await gate('open');return deny?json({},403):json({window,proof:'a'.repeat(43),entry:term+'/terminal/enter'});
    }
    if(url.pathname==='/terminal/workspace'){writes.push(r.request().postDataJSON());return json({},409);}
    if(url.pathname==='/terminal/close'){closes.push(r.request().postDataJSON());return json({});}
    if(url.pathname==='/drawer.js')return r.fulfill({contentType:'text/javascript; charset=utf-8',body:boot});
    return r.fulfill({contentType:'text/html; charset=utf-8',body:'<div class="nx-scroll"><main data-item-id="1"><div class="first-conversation"></div></main></div><dialog><button>Connect</button></dialog><script src="/drawer.js"></script>'});
  });
  const pick=id=>p.evaluate(id=>window.pick(id),id);
  const tabs=p.locator('#nx-terminal [role=tab]'),panel=p.locator('#nx-terminal');
  const selected=()=>p.evaluate(()=>[...document.querySelectorAll('#nx-terminal [role=tab]')].findIndex(e=>e.ariaSelected==='true'));
  const close=()=>p.evaluate(()=>document.querySelector('dialog').close());
  const until=async f=>{for(let i=0;i<80;i++){if(await f())return;await new Promise(r=>setTimeout(r,25));}throw Error('timeout '+f.toString());};
  await p.goto(owner);await until(async()=>await tabs.count()===4);
  assert.equal(await panel.evaluate(el=>el.hidden),true);
  assert.equal(await pick([A]),false);assert.equal(await pick('invalid'),false);assert.equal(read,1);
  assert.equal(await p.evaluate(()=>ownerTerminal.openManager(null,'agy_account')),false);
  for(const sample of [undefined,snapshot(B),{...snapshot(A),visible:false},snapshot(A,0),
    {...snapshot(A),windows:roster().filter(w=>w.id!==A)},
    {...snapshot(A),windows:[...roster(),roster()[0]]},
    {...snapshot(A),windows:roster().map(w=>w.id===A?{...w,purpose:'codex_account'}:w)},
    {...snapshot(A),windows:[...roster(),{id:E,purpose:'other',title:''}]}]){
    ws=sample;assert.equal(await pick(A),false);
  }
  ws=snapshot(C);assert.equal(await pick(C),false);
  ws=snapshot(A);available=false;assert.equal(await pick(A),false);available=true;
  const late=pause('status'),first=pick(A);await late.seen;await close();late.release();assert.equal(await first,false);
  assert.deepEqual(opens,[]);assert.equal(await selected(),2);
  assert.equal(await pick(B),false);ws=snapshot(B);
  const n=read;assert.equal(await pick(B),true);assert.equal(read,n+1);
  assert.deepEqual(opens,[{workspace:B}]);assert.equal(await selected(),1);
  const input=p.locator('.nx-terminal-view:not([data-closed]) iframe').contentFrame().locator('textarea');
  await until(async()=>await input.evaluate(e=>document.hasFocus()&&document.activeElement===e));
  await p.keyboard.type('ABC');assert.equal(await input.inputValue(),'ABC');
  assert.equal(await pick(B),true);assert.equal(opens.length,1);
  ws=snapshot(A,3);deny=true;assert.equal(await pick(A),false);deny=false;await close();
  assert.equal(await selected(),1);assert.equal(await input.inputValue(),'ABC');
  const delayed=pause('open'),interrupted=pick(A);await delayed.seen;await close();delayed.release();
  assert.equal(await interrupted,false);
  await until(()=>closes.length===1);assert.deepEqual(closes,[{window:'0000000000000003'}]);
  assert.equal(await selected(),1);assert.equal(await input.inputValue(),'ABC');
  assert.deepEqual(opens,[{workspace:B},{workspace:A},{workspace:A}]);
  ws=snapshot(C,4);purposes=[];await p.reload();await until(()=>opens.length===4);
  assert.equal(await selected(),2);assert.deepEqual(opens.at(-1),{workspace:C});
  // A later generic prepare must not trust a stale cached tab or a forged purpose list.
  ws=snapshot(A,5);const mismatch=pause('status');await p.reload({waitUntil:'domcontentloaded'});
  await mismatch.seen;ws={...snapshot(A,6),windows:roster().map(w=>w.id===A?{...w,purpose:'codex_account'}:w)};
  purposes=['agy_account'];mismatch.release();
  await p.waitForFunction(()=>document.querySelector('.nx-terminal-view:not([data-closed]) p')?.textContent.includes('nie je dostupné'));
  assert.equal(opens.length,4);
  ws=snapshot(D,7);purposes=[];await p.reload();
  await p.waitForFunction(()=>document.querySelector('.nx-terminal-view:not([data-closed]) p')?.textContent.includes('nie je dostupné'));
  assert.equal(opens.length,4);
  // Closing the modal while a hidden drawer waits for a ticket must not
  // reveal it. A later *manual* visit can still open that same tab.
  ws={...snapshot(A,8),visible:false};purposes=[];await p.reload();await until(async()=>await tabs.count()===4);
  ws=snapshot(A,9);const stop=pause('open'),aborted=pick(A);await stop.seen;await close();stop.release();
  assert.equal(await aborted,false);assert.equal(await panel.evaluate(el=>el.hidden),true);
  assert.equal(await panel.locator('iframe').count(),0);
  await p.locator('.nx-terminal-tab').click();
  await until(async()=>await input.evaluate(e=>document.hasFocus()&&document.activeElement===e));
  assert.equal(await selected(),0);assert.deepEqual(opens.slice(4),[{workspace:A},{workspace:A}]);
  // A second click supersedes a pending explicit visit. No handoff to B.
  ws=snapshot(B,10);const firstClick=pause('status'),superseded=pick(B);await firstClick.seen;
  ws=snapshot(A,11);await p.evaluate(id=>{window.qaLatest=window.pick(id);},A);firstClick.release();
  assert.equal(await superseded,false);assert.equal(await p.evaluate(()=>window.qaLatest),true);
  assert.equal(await selected(),0);assert.equal(opens.length,6);
  assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
  await ctx.close();
  console.log('PASS Chrome '+browser.version()+' exact agy window, no create or fallback, cancellation and revoke, ABC focus, Codex restore, mismatched purposes, Claude allowlist');
 }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
