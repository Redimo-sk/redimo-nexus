// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Regression (CEO, grey terminal pane 9. 12. 2026): after the handoff the drawer cleared its status and hid
// the retry button, so a terminal page that never drew a prompt left an empty pane with no way out.
// The drawer now shows that the terminal is loading until the page reports nexus-terminal-ready, shows the
// general unavailable text and "Obnoviť stav" on nexus-terminal-not-ready (or after 30 s shown without any report), hides
// them again on a late ready, ignores the same messages from any other source, and a retry drops the
// unready frame and its ticket before it opens the window again. Real drawer (first-chat.js), headless Chrome.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const current=fs.readFileSync(path.join(__dirname,'../foundation/first-chat.js'),'utf8');
const owner='https://owner.test',term=owner+':8444';
const page=`<!doctype html><html id="system-terminal-page"><div id="terminal"></div>
<script>window.say=type=>parent.postMessage({type},${JSON.stringify(owner)});</script>`;
const boot=src=>`const pane=document.querySelector('main'),db={mode:'owner-mariadb',item:[{id:1,kind:'chat'}]},token=crypto.randomUUID();
function add(p,t,s){const e=document.createElement(t);if(s)e.textContent=s;p.append(e);return e}
function button(p,s,f){const b=add(p,'button',s);b.onclick=f;return b}
async function request(path,data){const r=await fetch(path,{method:data?'POST':'GET',body:data?JSON.stringify(data):undefined});if(!r.ok)throw Object.assign(Error(),{status:r.status});return r.json()}
`+src.slice(src.indexOf('function terminalUnavailableText'),src.indexOf('function renderFirstChat'))+src.slice(src.indexOf('let terminalOperation='))+`
authorizedTerminal();`;
async function scenario(browser,src){
 const ctx=await browser.newContext();
 const ws={windows:[],revision:0,active:null,visible:false};let seq=0;
 const opens=[],closes=[];
 try{
  await ctx.route('**/*',async r=>{
   const url=new URL(r.request().url()),body=r.request().postDataJSON?.bind(r.request());
   const json=(obj,status=200)=>r.fulfill({status,json:obj});
   if(url.origin===term)return r.fulfill({contentType:'text/html; charset=utf-8',body:page});
   assert.equal(url.origin,owner);
   if(url.pathname==='/terminal/status')return json({available:true,origin:term,purposes:['claude_manager'],workspace:ws});
   if(url.pathname==='/terminal/open'){opens.push(body());
     return json({window:(++seq).toString(16).padStart(16,'0'),proof:'a'.repeat(43),entry:term+'/terminal/enter'});}
   if(url.pathname==='/terminal/close'){closes.push(body());return json({});}
   if(url.pathname==='/terminal/workspace'){
    const q=body();
    if(q.revision!==ws.revision)return json({},409);
    if(q.action==='create'){ws.windows.push({id:q.id,title:'',purpose:q.purpose});ws.active=q.id;}
    else if(q.action==='select')ws.active=q.id;
    else if(q.action==='visibility')ws.visible=q.visible;
    ws.revision++;return json({workspace:ws});
   }
   if(url.pathname==='/drawer.js')return r.fulfill({contentType:'text/javascript; charset=utf-8',body:boot(src)});
   return r.fulfill({contentType:'text/html; charset=utf-8',body:'<div class="nx-scroll"><main data-item-id="1"><div class="first-conversation"></div></main></div><script src="/drawer.js"></script>'});
  });
  const a=await ctx.newPage();await a.goto(owner);
  const wait=async(f,ms=6000)=>{const until=Date.now()+ms;while(Date.now()<until){if(await f())return true;await new Promise(r=>setTimeout(r,100));}return false;};
  const frame=()=>a.frames().find(f=>f.url().startsWith(term) && !f.isDetached());
  const status=()=>a.locator('.nx-terminal-view [role=status]').first().textContent();
  const retry=a.locator('.nx-terminal-view button',{hasText:'Obnoviť stav'}).first();
  const say=type=>frame().evaluate(t=>window.say(t),type);
  const out={};
  assert.ok(await wait(()=>opens.length===1),'cold start opens the first window');
  await a.locator('.nx-terminal-tab').click();assert.ok(await wait(()=>ws.visible));
  assert.ok(await wait(async()=>Boolean(frame())),'terminal frame present');
  out.loading=await wait(async()=>await status()==='Načítava sa…',3000) && await retry.isHidden();
  // The same message from the console's own origin is not the terminal page.
  await a.evaluate(()=>window.postMessage({type:'nexus-terminal-ready'},'*'));
  await a.waitForTimeout(500);out.foreignIgnored=await status()==='Načítava sa…';
  // No report while shown: after 30 s the owner sees the error and the retry button.
  out.fallback=await wait(async()=>await status()==='Terminál nie je dostupný. Obnov stav a skús znova.' && await retry.isVisible(),36000);
  if(!out.fallback)return out;  // the drawer before the fix: stop here, the caller checks the flags
  // Retry drops the unready frame and its ticket, then opens the same window again.
  const old=await a.locator('#nx-terminal iframe').elementHandle();
  await retry.click();
  out.reopened=await wait(()=>opens.length===2);
  out.ticketDropped=closes.some(c=>c.window===(1).toString(16).padStart(16,'0'));
  out.oldFrameGone=await old.evaluate(f=>!f.isConnected);
  assert.ok(await wait(async()=>Boolean(frame())),'second frame present');
  out.loadingAgain=await wait(async()=>await status()==='Načítava sa…',3000);
  await say('nexus-terminal-not-ready');
  out.notReady=await wait(async()=>await status()==='Terminál nie je dostupný. Obnov stav a skús znova.' && await retry.isVisible(),3000);
  await say('nexus-terminal-ready');
  out.lateReadyHides=await wait(async()=>await status()==='' && await retry.isHidden(),3000);
  return out;
 }finally{await ctx.close();}
}
(async()=>{
 const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||'chrome',headless:true});
 try{
  const good=await scenario(browser,current);
  for(const [k,v] of Object.entries(good))assert.equal(v,true,k+' '+JSON.stringify(good));
  assert.equal(Object.keys(good).length,9);
  if(process.env.BASE_FIRST_CHAT){
   const mutant=await scenario(browser,fs.readFileSync(process.env.BASE_FIRST_CHAT,'utf8'));
   assert.equal(mutant.loading,false,'the drawer before the fix must be caught');
  }
  console.log('PASS Chrome '+browser.version()+': loading until ready, error and retry on not-ready and after 30 s shown, late ready hides them, foreign source ignored, retry drops the unready frame and ticket'+(process.env.BASE_FIRST_CHAT?', previous drawer caught':'')+'.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
