// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Regression: after a restart of the terminal service the Cockpit session ends while the
// owner's tmux session keeps running. The terminal page reports the lost transport once; the console
// drops only the dead frame and its ticket and attaches the same workspace window again. Real drawer
// (first-chat.js) in headless Chrome; both HTTPS origins, the workspace and Cockpit are fixtures.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const src=fs.readFileSync(path.join(__dirname,'../foundation/first-chat.js'),'utf8');
const appearanceSource=fs.readFileSync(path.join(__dirname,'../foundation/terminal-appearance.js'),'utf8');
const owner='https://owner.test',term=owner+':8444';
const cockpit='window.cockpit={user:async()=>({name:"qa"}),dbus:()=>({call:async()=>[{v:"nexus-fixture"}],close(){},'+
  'addEventListener(k,f){if(k==="close")(window.closers=window.closers||[]).push(f)}})};'+
  'window.dropTransport=problem=>(window.closers||[]).forEach(f=>f({},problem?{problem}:{}));';
const boot=`const pane=document.querySelector('main'),db={mode:'owner-mariadb',item:[{id:1,kind:'chat'}]},token=crypto.randomUUID();
function add(p,t,s){const e=document.createElement(t);if(s)e.textContent=s;p.append(e);return e}
function button(p,s,f){const b=add(p,'button',s);b.onclick=f;return b}
async function request(path,data){const r=await fetch(path,{method:data?'POST':'GET',body:data?JSON.stringify(data):undefined});if(!r.ok)throw Object.assign(Error(),{status:r.status});return r.json()}
`+src.slice(src.indexOf('let terminalOperation='))+`
authorizedTerminal();`;
async function scenario(browser,appearance){
 const ctx=await browser.newContext();
 const ws={windows:[],revision:0,active:null,visible:false};let seq=0;
 const mutations=[],opens=[],closes=[];
 try{
  await ctx.route('**/*',async r=>{
   const url=new URL(r.request().url()),body=r.request().postDataJSON?.bind(r.request());
   const json=(obj,status=200)=>r.fulfill({status,json:obj});
   if(url.origin===term)return r.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><html id="system-terminal-page"><meta name="nexus-parent-origin" content="${owner}"><textarea class="xterm-helper-textarea" aria-label="Synthetic terminal input"></textarea><div id="terminal"></div><script>${cockpit}</script><script>${appearance}</script>`});
   assert.equal(url.origin,owner);
   if(url.pathname==='/terminal/status')return json({available:true,origin:term,purposes:['claude_manager'],workspace:ws});
   if(url.pathname==='/terminal/open'){const data=body();opens.push(data);assert.ok(ws.windows.some(w=>w.id===data.workspace));
     return json({window:(++seq).toString(16).padStart(16,'0'),proof:'a'.repeat(43),entry:term+'/terminal/enter'});}
   if(url.pathname==='/terminal/close'){closes.push(body());return json({});}
   if(url.pathname==='/terminal/workspace'){
    const q=body();mutations.push(q);
    if(q.revision!==ws.revision)return json({},409);
    if(q.action==='create'){ws.windows.push({id:q.id,title:'',purpose:q.purpose});ws.active=q.id;}
    else if(q.action==='select')ws.active=q.id;
    else if(q.action==='visibility')ws.visible=q.visible;
    else throw Error('unexpected action '+q.action);
    ws.revision++;return json({workspace:ws});
   }
   if(url.pathname==='/drawer.js')return r.fulfill({contentType:'text/javascript; charset=utf-8',body:boot});
   return r.fulfill({contentType:'text/html; charset=utf-8',body:'<div class="nx-scroll"><main data-item-id="1"><div class="first-conversation"></div></main></div><script src="/drawer.js"></script>'});
  });
  const a=await ctx.newPage();await a.goto(owner);
  const wait=async(f,ms=6000)=>{const until=Date.now()+ms;while(Date.now()<until){if(await f())return true;await new Promise(r=>setTimeout(r,50));}return false;};
  const frame=()=>a.frames().find(f=>f.url().startsWith(term) && !f.isDetached());
  const ready=async()=>wait(async()=>{const f=frame();return Boolean(f && await f.evaluate(()=>Array.isArray(window.closers) && window.closers.length>0).catch(()=>false));});
  assert.ok(await wait(()=>opens.length===1),'cold start opens the first window');
  await a.locator('.nx-terminal-tab').click();assert.ok(await wait(()=>ws.visible));
  assert.ok(await ready(),'terminal page watches its transport');
  const windowId=ws.windows[0].id,firstTicket=(1).toString(16).padStart(16,'0');
  const out={};
  // Our own close (no problem) is not a lost transport.
  await frame().evaluate(()=>dropTransport());
  await a.waitForTimeout(1800);out.ownCloseIgnored=opens.length===1 && closes.length===0;
  // A lost transport attaches the same workspace window again, once.
  const old=await a.locator('#nx-terminal iframe').elementHandle();
  await frame().evaluate(()=>{dropTransport('disconnected');dropTransport('terminated');});
  out.reattached=await wait(()=>opens.length===2);
  out.sameWindow=JSON.stringify(opens.slice(1))===JSON.stringify([{workspace:windowId}]);
  out.ticketDropped=closes.some(c=>c.window===firstTicket);
  out.oldFrameGone=await old.evaluate(f=>!f.isConnected);
  out.workspaceIntact=ws.windows.length===1 && !mutations.some(m=>m.action==='close');
  await a.waitForTimeout(1200);out.once=opens.length===2;
  // Hidden panel: the window attaches only when the owner opens it again.
  if(out.reattached){
   assert.ok(await ready(),'second terminal page watches its transport');
   await a.locator('.nx-terminal-tab').click();assert.ok(await wait(()=>!ws.visible));
   await frame().evaluate(()=>dropTransport('disconnected'));
   await a.waitForTimeout(2500);out.hiddenWaits=opens.length===2;
   await a.locator('.nx-terminal-tab').click();
   out.hiddenAttachesOnOpen=await wait(()=>opens.length===3 && JSON.stringify(opens[2])===JSON.stringify({workspace:windowId}));
  }
  return out;
 }finally{await ctx.close();}
}
(async()=>{
 const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||'chrome',headless:true});
 try{
  const good=await scenario(browser,appearanceSource);
  for(const [k,v] of Object.entries(good))assert.equal(v,true,k+' '+JSON.stringify(good));
  assert.equal(Object.keys(good).length,9);
  const line="        parent.postMessage({type:'nexus-terminal-disconnected'}, parentOrigin);\n";
  assert.equal(appearanceSource.split(line).length,2,'mutant anchor');
  const mutant=await scenario(browser,appearanceSource.replace(line,''));
  assert.equal(mutant.reattached,false,'mutant without the report must be caught');
  console.log('PASS Chrome '+browser.version()+': lost transport attaches the same workspace window once, old ticket dropped, workspace intact, own close ignored, hidden window attaches on open, mutant caught.');
 }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});