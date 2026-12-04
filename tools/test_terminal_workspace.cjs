// SPDX-License-Identifier: AGPL-3.0-only
// Real drawer in headless Chrome. Both HTTPS origins and the workspace are test fixtures.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const src=fs.readFileSync(path.join(__dirname,'../foundation/first-chat.js'),'utf8');
const owner='https://owner.test',term=owner+':8444';
const appearance=fs.readFileSync(path.join(__dirname,'../foundation/terminal-appearance.js'),'utf8');
const boot=`const pane=document.querySelector('main'),db={mode:'owner-mariadb',item:[{id:1,kind:'chat'}]},token=crypto.randomUUID();
function add(p,t,s){const e=document.createElement(t);if(s)e.textContent=s;p.append(e);return e}
function button(p,s,f){const b=add(p,'button',s);b.onclick=f;return b}
async function request(path,data){const r=await fetch(path,{method:data?'POST':'GET',body:data?JSON.stringify(data):undefined});if(!r.ok)throw Object.assign(Error(),{status:r.status});return r.json()}
`+src.slice(src.indexOf('let terminalOperation='))+`
authorizedTerminal();window.manager=()=>ownerTerminal.openManager(document.activeElement);
window.endTransport=endOwnerTerminal;`;
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try {
  const ctx=await browser.newContext();
  let ws={windows:[],revision:0,active:null,visible:false},seq=0,stale=false;
  const mutations=[],opens=[],closes=[];
  await ctx.route('**/*',async r=>{
    const url=new URL(r.request().url()),body=r.request().postDataJSON?.bind(r.request());
    const json=(obj,status=200)=>r.fulfill({status,json:obj});
    if(url.origin===term)return r.fulfill({contentType:'text/html; charset=utf-8',body:`<!doctype html><html id="system-terminal-page"><meta name="nexus-parent-origin" content="${owner}"><textarea class="xterm-helper-textarea" aria-label="Synthetic terminal input"></textarea><script>${appearance}</script>`});
    assert.equal(url.origin,owner);
    if(url.pathname==='/terminal/status')return json({available:true,origin:term,purposes:['claude_manager'],...(ws?{workspace:ws}:{})});
    if(url.pathname==='/terminal/open'){
      const data=body();opens.push(data);
      if(ws)assert.ok(ws.windows.some(w=>w.id===data.workspace));
      return json({window:(++seq).toString(16).padStart(16,'0'),proof:'a'.repeat(43),entry:term+'/terminal/enter'});
    }
    if(url.pathname==='/terminal/close'){closes.push(body());return json({});}
    if(url.pathname==='/terminal/workspace'){
      const q=body();mutations.push(q);
      if(stale){stale=false;ws.revision++;ws.windows[0].title='Other browser';}
      if(q.revision!==ws.revision)return json({},409);
      const item=ws.windows.find(w=>w.id===q.id);
      if(q.action==='create'){assert.match(q.id,/^[a-f0-9]{32}$/);ws.windows.push({id:q.id,title:'',purpose:q.purpose});ws.active=q.id;}
      else if(q.action==='select'){assert.ok(item);ws.active=q.id;}
      else if(q.action==='rename'){assert.ok(item);item.title=q.title;}
      else if(q.action==='visibility')ws.visible=q.visible;
      else if(q.action==='close'){assert.ok(item);ws.windows=ws.windows.filter(w=>w!==item);if(ws.active===q.id)ws.active=ws.windows.at(-1)?.id||null;}
      else throw Error('unexpected action');
      ws.revision++;return json({workspace:ws});
    }
    if(url.pathname==='/drawer.js')return r.fulfill({contentType:'text/javascript; charset=utf-8',body:boot});
    return r.fulfill({contentType:'text/html; charset=utf-8',body:'<div class="nx-scroll"><main data-item-id="1"><div class="first-conversation"></div></main></div><script src="/drawer.js"></script>'});
  });
  const a=await ctx.newPage();await a.goto(owner);
  const wait=async(f)=>{for(let i=0;i<100;i++){if(await f())return;await new Promise(r=>setTimeout(r,40));}throw Error('timed out: '+f)};
  const trigger=p=>p.locator('.nx-terminal-tab'),tabs=p=>p.locator('[role="tab"]');
  await wait(()=>opens.length===1);assert.equal(ws.windows.length,1);assert.equal(ws.visible,false);
  await trigger(a).click();await wait(()=>ws.visible);
  await a.evaluate(()=>window.manager());await wait(()=>opens.length===2);
  const second=ws.active,first=ws.windows[0].id;
  const manager=tabs(a).last(),input=a.locator('.nx-terminal-name');
  const terminalFrame=a.locator('.nx-terminal-view:not([data-closed]) iframe');
  const handle=await terminalFrame.elementHandle();
  const terminalInput=terminalFrame.contentFrame().locator('textarea');
  const bounds=await terminalFrame.boundingBox();
  const opensBeforeEdit=opens.length,closesBeforeEdit=closes.length;
  const beforeEdit=mutations.length;
  async function repaintAndType(value){
    await input.waitFor();
    await terminalInput.evaluate(el=>new Promise(resolve=>setTimeout(()=>{
      el.focus({preventScroll:true});resolve();
    },12)));
    assert.equal(await input.count(),1,'A child repaint closed the tab name editor');
    assert.ok(await input.evaluate(el=>el===document.activeElement));
    await a.keyboard.type(value);
    assert.equal(await input.inputValue(),value);
    assert.equal(await terminalInput.inputValue(),'');
    assert.deepEqual(await terminalFrame.boundingBox(),bounds);
    assert.ok(await handle.evaluate(f=>f.isConnected));
  }
  await manager.press('F2');await repaintAndType('Discard me');
  await a.keyboard.press('Escape');
  assert.equal(mutations.length,beforeEdit);
  assert.ok(await manager.evaluate(el=>el===document.activeElement));
  await a.locator('.nx-terminal-toolbar button').filter({hasText:'\u270e'}).click();
  await repaintAndType('My manager');await a.keyboard.press('Enter');
  await wait(()=>ws.windows[1].title==='My manager');
  assert.equal(mutations.slice(beforeEdit).filter(x=>x.action==='rename').length,1);
  await manager.press('F2');await a.keyboard.press('Tab');
  await wait(async()=>await input.count()===0);
  assert.ok(await a.locator('.nx-terminal-toolbar').evaluate(el=>el.contains(document.activeElement)));
  assert.equal(opens.length,opensBeforeEdit);assert.equal(closes.length,closesBeforeEdit);
  await terminalInput.evaluate(el=>el.focus());
  await a.keyboard.type('terminal still receives keys');
  assert.equal(await terminalInput.inputValue(),'terminal still receives keys');
  await a.reload();await wait(()=>opens.length===3);
  assert.deepEqual(opens.at(-1),{workspace:second});assert.equal(await tabs(a).count(),2);
  assert.equal(await tabs(a).last().getAttribute('aria-selected'),'true');
  await trigger(a).click();await wait(()=>!ws.visible);
  await a.reload();await wait(async()=>await tabs(a).count()===2);
  assert.equal(await trigger(a).getAttribute('aria-expanded'),'false');assert.equal(opens.length,3);
  await trigger(a).click();await wait(()=>opens.length===4);
  const b=await ctx.newPage();await b.goto(owner);await wait(()=>opens.length===5);
  const before=closes.length, secondTabTransport=seq.toString(16).padStart(16,'0');
  const survivingFrame=await a.locator('iframe').elementHandle();
  await b.evaluate(()=>endTransport());await wait(()=>closes.length>before);
  assert.ok(closes.every(x=>/^[a-f0-9]{16}$/.test(x.window)));
  assert.deepEqual(closes.slice(before),[{window:secondTabTransport}]);
  assert.ok(await survivingFrame.evaluate(f=>f===document.querySelector('#nx-terminal iframe')));
  stale=true;const c=mutations.length;await tabs(a).first().click();await wait(()=>mutations.length>c);
  await wait(async()=>await tabs(a).first().getAttribute('title')==='Other browser');
  assert.equal(mutations.length,c+1);assert.equal(ws.active,second);
  await tabs(a).first().click();await wait(()=>ws.active===first && opens.length===6);
  await tabs(a).first().press('Delete');await wait(()=>ws.windows.length===1);
  await tabs(a).last().press('Delete');await wait(()=>ws.windows.length===0);
  await a.reload();await wait(async()=>await trigger(a).getAttribute('aria-expanded')==='true');
  assert.equal(ws.windows.length,0);
  ws=null;await a.reload();await wait(()=>Object.keys(opens.at(-1)).length===0);
  assert.equal(await tabs(a).count(),1);await ctx.close();
  console.log('PASS F2, pencil, delayed cross-origin textarea focus, typing, Escape, Enter, Tab and unchanged terminal transport.');
  console.log('PASS cold start, stable ids, visible/hidden reload, Claude title, lazy transport, separate browser tab, CAS conflict, explicit closure and legacy.');
 }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
