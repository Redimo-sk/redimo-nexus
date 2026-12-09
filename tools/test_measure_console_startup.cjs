// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Self-test of measure_console_startup.cjs without a Nexus server. A small local HTTP server plays the
// console: a sign-in form, /browser/login, two /state calls (no-store), a versioned script (immutable), a
// stylesheet with ETag (304 on revalidation), paths with numbers and a UUID, a session cookie, and an editor
// with history rows. Checks:
// 1. anonPath removes queries and replaces numbers, UUIDs and long tokens with ":id";
// 2. the written JSON holds no cookie, no response body, no session token and no credentials;
// 3. cold runs load the versioned script from the network, warm runs from the browser cache, and the
//    stylesheet with ETag is revalidated (304);
// 4. both /state calls, the sign-in, the editor and the history count are measured.
'use strict';
const assert=require('node:assert/strict'),http=require('node:http'),fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {chromium}=require('playwright');
const m=require('./measure_console_startup.cjs');

const COOKIE='COOKIE-SENTINEL-c0ffee',BODY='BODY-SENTINEL-history-text',TOKEN='TOKEN-SENTINEL-abc',USER='qa-user-sentinel',PASS='pw-SENTINEL-9';
const UUID='0f8fad5b-d9cb-469f-a165-70867728950e';

// 1. anonymisation (pure)
assert.equal(m.anonPath('https://h:8443/app.js?v=0123456789ab'),'/app.js');
assert.equal(m.anonPath('https://h/attachment?id=42'),'/attachment');
assert.equal(m.anonPath('https://h/item/12345/x'),'/item/:id/x');
assert.equal(m.anonPath('https://h/u/'+UUID+'.json'),'/u/:id.json');
assert.equal(m.anonPath('https://h/t/AbCdEfGhIjKlMnOpQrStUv12_-'),'/t/:id');
assert.equal(m.anonPath('https://h/report-20261209.json#frag'),'/report-:id.json');
assert.equal(m.anonPath('https://h/blob/'+'a'.repeat(40)),'/blob/:id');
assert.equal(m.anonPath('https://h/console-sk.json'),'/console-sk.json');
assert.equal(m.anonPath('https://h/opticke-vlakna-v3.webp'),'/opticke-vlakna-v3.webp');
assert.equal(m.anonPath('data:text/plain,x'),null);
assert.ok(m.validOrigin('https://nexus.local:8443')&&m.validOrigin('http://127.0.0.1:9')&&!m.validOrigin('http://example.com'));
console.log('1 anonymisation ok');

const PAGE=`<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="/style.css">
<script src="/app.js?v=0123456789ab"></script></head><body data-risk-pending>
<form id="ubuntu-login-form"><input autocomplete="username"><input type="password" autocomplete="current-password"><button>Prihlásiť</button></form>
<img src="/img/12345/pic.svg"><main id="content"></main></body></html>`;
const APP=`addEventListener('DOMContentLoaded',()=>{
  const form=document.querySelector('#ubuntu-login-form');
  async function state(){const r=await fetch('/state',{headers:{'X-Nexus-Key':sessionStorage.getItem('access')}});return r.json();}
  async function open(){
    const db=await state();
    form.hidden=true;document.body.classList.add('nx-workspace');
    const c=document.querySelector('#content');
    const log=document.createElement('div');log.className='first-transcript';c.append(log);
    for(const t of db.message.slice(0,3)){const p=document.createElement('p');p.textContent=t;log.append(p);}
    const f=document.createElement('form');f.className='first-composer';const ta=document.createElement('textarea');ta.name='body';f.append(ta);c.append(f);
    document.body.removeAttribute('data-risk-pending');
    await fetch('/u/${UUID}.json');
    const again=await state();
    for(const t of again.message.slice(3)){const p=document.createElement('p');p.textContent=t;log.append(p);}
  }
  form.onsubmit=async e=>{e.preventDefault();
    const r=await fetch('/browser/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:form[0].value,password:form[1].value})});
    if(!r.ok)return;sessionStorage.setItem('access',(await r.json()).session);form[1].value='';open();};
});`;
let logins=0,stateCalls=0;
const server=http.createServer((req,res)=>{
  const u=new URL(req.url,'http://x');
  const send=(code,type,body,headers={})=>{res.writeHead(code,{'Content-Type':type,...headers});res.end(body);};
  if(u.pathname==='/')return send(200,'text/html',PAGE,{'Cache-Control':'no-store','Set-Cookie':'nxsid='+COOKIE+'; HttpOnly; Path=/'});
  if(u.pathname==='/app.js')return send(200,'text/javascript',APP,{'Cache-Control':u.searchParams.get('v')==='0123456789ab'?'public, max-age=31536000, immutable':'no-cache'});
  if(u.pathname==='/style.css'){
    if(req.headers['if-none-match']==='"s1"'){res.writeHead(304,{'Cache-Control':'no-cache','ETag':'"s1"'});return res.end();}
    return send(200,'text/css','body{margin:0}',{'Cache-Control':'no-cache','ETag':'"s1"'});
  }
  if(u.pathname==='/img/12345/pic.svg')return send(200,'image/svg+xml','<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>',{'Cache-Control':'no-cache','ETag':'"i1"'});
  if(u.pathname==='/u/'+UUID+'.json')return send(200,'application/json','{}',{'Cache-Control':'no-store'});
  if(u.pathname==='/browser/login'&&req.method==='POST'){
    let b='';req.on('data',d=>b+=d);req.on('end',()=>{logins++;const j=JSON.parse(b);
      if(j.username===USER&&j.password===PASS)send(200,'application/json',JSON.stringify({session:TOKEN}),{'Cache-Control':'no-store'});
      else send(403,'application/json','{}');});
    return;
  }
  if(u.pathname==='/state'){
    stateCalls++;
    if(req.headers['x-nexus-key']!==TOKEN)return send(403,'application/json','{}');
    return send(200,'application/json',JSON.stringify({message:[BODY+1,BODY+2,BODY+3,BODY+4,BODY+5]}),{'Cache-Control':'no-store'});
  }
  send(404,'text/plain','');
});

(async()=>{
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const origin='http://127.0.0.1:'+server.address().port;
  const out=fs.mkdtempSync(path.join(os.tmpdir(),'nexus-startup-test-'));
  try{
    const o={origin,out,rounds:2,settle:20000,quiet:500,channel:'chromium',headless:true,insecure:false,editor:m.EDITOR,history:m.HISTORY};
    const result=await m.measureAll(o,{user:USER,secret:PASS},{chromium});
    const file=m.write(result,out);
    const text=fs.readFileSync(file,'utf8');
    assert.equal(fs.statSync(file).mode&0o777,0o600);
    // 2. nothing secret or personal leaves the page
    for(const s of [COOKIE,BODY,TOKEN,USER,PASS,'nxsid','Set-Cookie','set-cookie','X-Nexus-Key','x-nexus-key','?v=','?id='])
      assert.ok(!text.includes(s),'output contains '+s);
    console.log('2 no cookie, body, token or credentials in output ok');
    assert.equal(result.verdict,'measured',JSON.stringify(result.runs.map(r=>[r.kind,r.verdict,r.error])));
    assert.equal(result.runs.length,4);
    const res=(r,p)=>r.resources.find(x=>x.path===p);
    for(const r of result.runs){
      // 4. measured steps
      assert.equal(r.state_calls.length,2,r.kind+' state calls');
      for(const s of r.state_calls){assert.ok(s.end_ms>=s.first_byte_ms&&s.first_byte_ms>=s.start_ms&&s.body_bytes>0,'state timing '+JSON.stringify(s));assert.equal(s.cache_control,'no-store');}
      assert.equal(r.steps.login_status,200);assert.ok(r.login&&r.login.end_ms>=r.login.start_ms);
      assert.ok(r.editor_usable_ms>0&&r.editor_visible_ms>0&&r.workspace_ms>0,'editor marks');
      assert.equal(r.history_items,5);assert.ok(r.history_first_ms>0&&r.history_settled_ms>=r.history_first_ms);
      assert.ok(r.first_contentful_paint_ms>0&&r.load_ms>0,"paint and load "+JSON.stringify([r.kind,r.first_paint_ms,r.first_contentful_paint_ms,r.load_ms,r.dom_content_loaded_ms]));
      assert.ok(res(r,'/img/:id/pic.svg')&&res(r,'/u/:id.json'),'anonymised paths present');
      assert.ok(r.resources.every(x=>!x.path.includes('?')&&!x.path.includes(UUID)&&!x.path.includes('12345')));
      // 3. cache distinction
      const app=res(r,'/app.js'),css=res(r,'/style.css'),doc=res(r,'/');
      assert.match(app.cache_control,/immutable/);
      assert.equal(doc.from_cache,false);assert.equal(doc.cache_control,'no-store');
      if(r.kind==='cold'){assert.equal(app.from_cache,false,'cold app.js from network');assert.equal(css.status,200);assert.equal(css.revalidated,false);assert.ok(app.transfer_bytes>0);}
      else{assert.equal(app.from_cache,true,'warm app.js from cache');assert.ok(app.cache_kind);assert.equal(css.revalidated,true,"warm style.css revalidated "+JSON.stringify(css));assert.equal(css.from_cache,false);}
    }
    assert.equal(result.summary.cold.runs,2);assert.equal(result.summary.warm.runs,2);
    assert.equal(result.summary.cold.state_calls,2);
    assert.ok(result.summary.warm.from_cache>=1&&result.summary.cold.from_cache===0);
    console.log('3 cold from network, warm from cache, ETag revalidated ok');
    console.log('4 state calls, sign-in, editor and history measured ok (logins '+logins+', state '+stateCalls+')');
    console.log('PASS test_measure_console_startup');
  }catch(e){
    console.log('FAIL test_measure_console_startup: '+(e&&e.stack||e));process.exitCode=1;
  }finally{
    server.close();fs.rmSync(out,{recursive:true,force:true});
  }
})();
