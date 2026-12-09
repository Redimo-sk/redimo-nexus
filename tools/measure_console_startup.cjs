#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
'use strict';
// Live measurement of how fast the Nexus console opens after signing in (owner's complaint, 9. 12. 2026).
// Run on a workshop computer in its own throw-away browser profiles with a QA account; never in the owner's
// browser or with the owner's account. For each of --rounds rounds (default 3):
//   cold: a new empty profile, open the console, sign in (and accept the consent if it is shown),
//         wait until the conversation editor is usable and the history stops changing;
//   warm: the same profile (HTTP cache kept), a new page, the same steps (sign in again only if asked).
// Every time is in ms from the start of the navigation of that page. Kept per run: the sign-in request
// (start, first byte, end, status), each /state call (start, first byte, end, sizes, status), first paint,
// first contentful paint, load, when the editor is visible and usable, when the history first has items,
// when it last changed and how many items it has (a count only). Kept per resource: the path without
// query and with identifiers replaced by ":id", type, status, sizes, times, queueing, protocol, the
// Cache-Control value and whether it came from the browser cache (CDP requestServedFromCache /
// fromDiskCache / fromMemoryCache) or was revalidated (304).
// Never kept: cookies, Authorization or X-Nexus-Key headers, any other header except Cache-Control,
// response bodies, queries, history entries, conversation content, credentials.
//
// Credentials come from the environment set by the vault loader for this run only:
//   NEXUS_QA_USER, NEXUS_QA_PASSWORD (read once, removed from the environment, never printed).
// Usage:
//   node tools/measure_console_startup.cjs --origin https://HOST:8443 --out DIR
//        [--rounds 3] [--settle 30000] [--quiet-ms 1500] [--headless] [--channel chrome|chromium] [--insecure]
//        [--editor-selector CSS] [--history-selector CSS]
// Exit code 0 = measured (the verdict is in the JSON), 2 = usage, 3 = could not log in or open the console.
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');

// Selectors of the first conversation (first-chat.js: form.first-composer built by composeChat in composer.js
// with textarea[name=body]; history rows are the children of .first-transcript).
const EDITOR='form.first-composer textarea[name=body], form.nx-composer textarea[name=body]';
const HISTORY='.first-transcript';

function args(argv){
  const o={rounds:3,settle:30000,quiet:1500,channel:'chrome',headless:false,insecure:false,editor:EDITOR,history:HISTORY};
  for(let i=0;i<argv.length;i++){
    const k=argv[i],v=()=>{if(i+1>=argv.length)usage();return argv[++i];};
    if(k==='--origin')o.origin=v(); else if(k==='--out')o.out=v();
    else if(k==='--rounds')o.rounds=Number(v()); else if(k==='--settle')o.settle=Number(v());
    else if(k==='--quiet-ms')o.quiet=Number(v());
    else if(k==='--headless')o.headless=true; else if(k==='--channel')o.channel=v();
    else if(k==='--insecure')o.insecure=true;
    else if(k==='--editor-selector')o.editor=v(); else if(k==='--history-selector')o.history=v();
    else usage();
  }
  if(!o.origin || !o.out || !validOrigin(o.origin) || !(Number.isInteger(o.rounds)&&o.rounds>=1&&o.rounds<=10) ||
     !(o.settle>=2000&&o.settle<=180000) || !(o.quiet>=200&&o.quiet<=20000) || !['chrome','chromium'].includes(o.channel))usage();
  return o;
}
// https for a live console; plain http only on the loopback (the self-test server).
function validOrigin(s){
  if(/^https:\/\/[^/]+$/.test(s))return true;
  return /^http:\/\/(127\.0\.0\.1|localhost)(:[0-9]{1,5})?$/.test(s);
}
function usage(){console.error('usage: --origin https://HOST:PORT --out DIR [--rounds 1-10] [--settle ms] [--quiet-ms ms] [--headless] [--channel chrome|chromium] [--insecure] [--editor-selector CSS] [--history-selector CSS]');process.exit(2);}

// ---- path anonymisation: no query, no fragment, identifiers replaced by ":id".
const UUID=/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
function anonSegment(seg){
  let s;try{s=decodeURIComponent(seg);}catch{s=seg;}
  if(s==='')return s;
  if(/^[0-9]+$/.test(s))return ':id';
  s=s.replace(UUID,':id');
  if(/^[0-9a-f]{16,}$/i.test(s))return ':id';
  // A long token (base64url, session-like) with a digit and without a file extension.
  if(s.length>=20 && /^[A-Za-z0-9_-]+$/.test(s) && /[0-9]/.test(s))return ':id';
  s=s.replace(/[0-9]{4,}/g,':id').replace(/[0-9a-f]{16,}/gi,':id');
  return s.replace(/[^A-Za-z0-9._:~-]/g,'_');
}
function anonPath(url){
  let u;try{u=new URL(url);}catch{return null;}
  if(u.protocol!=='http:'&&u.protocol!=='https:')return null;
  return u.pathname.split('/').map(anonSegment).join('/')||'/';
}

// ---- CDP network recorder: keeps only numbers, the anonymous path, the type, the protocol and Cache-Control.
function header(headers,name){
  if(!headers)return null;
  for(const k of Object.keys(headers))if(k.toLowerCase()===name)return String(headers[k]).slice(0,120);
  return null;
}
function networkRecorder(origin){
  const self=new URL(origin).host,reqs=new Map(),order=[],wire=new Map();let t0=null;
  const ms=ts=>t0===null||ts==null?null:Math.round((ts-t0)*1000);
  function on(method,p){
    if(method==='Network.requestWillBeSent'){
      if(t0===null && p.type==='Document')t0=p.timestamp;
      const path=anonPath(p.request.url);if(path===null)return;
      let host;try{host=new URL(p.request.url).host;}catch{host='';}
      // A redirect reuses the request id: the earlier hop is kept as its own entry.
      const old=reqs.get(p.requestId);if(old){old.redirected=true;order.push(old);reqs.delete(p.requestId);}
      const r={id:p.requestId,path,origin:host===self?'self':'other',method:p.request.method,type:p.type||null,
        willBeSent:p.timestamp,status:null,protocol:null,cache_control:null,etag:false,from_cache:false,cache_kind:null,
        transfer_bytes:0,body_bytes:0,headersAt:null,endAt:null,failed:null,queued_ms:null,priority:p.request.initialPriority||null};
      reqs.set(p.requestId,r);
    }else if(method==='Network.requestServedFromCache'){
      const r=reqs.get(p.requestId);if(r){r.from_cache=true;r.cache_kind=r.cache_kind||'cache';}
    }else if(method==='Network.responseReceived'){
      const r=reqs.get(p.requestId);if(!r)return;
      const res=p.response;
      r.status=res.status;r.protocol=res.protocol||null;
      r.cache_control=header(res.headers,'cache-control');r.etag=header(res.headers,'etag')!==null;
      if(res.fromDiskCache){r.from_cache=true;r.cache_kind='disk';}
      if(res.fromMemoryCache){r.from_cache=true;r.cache_kind='memory';}
      if(res.fromPrefetchCache){r.from_cache=true;r.cache_kind='prefetch';}
      if(res.fromServiceWorker){r.cache_kind='service_worker';}
      const tm=res.timing;
      if(tm){r.headersAt=tm.requestTime+tm.receiveHeadersEnd/1000;
        if(tm.sendStart>=0)r.queued_ms=Math.max(0,Math.round((tm.requestTime+tm.sendStart/1000-r.willBeSent)*1000));}
      else r.headersAt=p.timestamp;
    }else if(method==='Network.responseReceivedExtraInfo'){
      // Only the status on the wire (a revalidation is 304 here and 200 in responseReceived); its headers,
      // which carry cookies, are never read.
      // It may arrive before or after the other events of the request: kept by request id.
      if(Number.isInteger(p.statusCode))wire.set(p.requestId,p.statusCode);
    }else if(method==='Network.dataReceived'){
      const r=reqs.get(p.requestId);if(r)r.body_bytes+=p.dataLength||0;
    }else if(method==='Network.loadingFinished'){
      const r=reqs.get(p.requestId);if(!r)return;
      r.endAt=p.timestamp;r.transfer_bytes=Math.round(p.encodedDataLength||0);order.push(r);reqs.delete(p.requestId);
    }else if(method==='Network.loadingFailed'){
      const r=reqs.get(p.requestId);if(!r)return;
      r.endAt=p.timestamp;r.failed=String(p.errorText||'failed').replace(/[^A-Za-z0-9_:. -]/g,'').slice(0,60);order.push(r);reqs.delete(p.requestId);
    }
  }
  function list(){
    return [...order,...reqs.values()].map(r=>({...r,wire_status:r.redirected?null:wire.get(r.id)??null})).map(r=>({path:r.path,origin:r.origin,method:r.method,type:r.type,status:r.status,
      protocol:r.protocol,priority:r.priority,start_ms:ms(r.willBeSent),queued_ms:r.queued_ms,first_byte_ms:ms(r.headersAt),end_ms:ms(r.endAt),
      duration_ms:r.endAt!=null?Math.round((r.endAt-r.willBeSent)*1000):null,transfer_bytes:r.transfer_bytes,body_bytes:r.body_bytes,
      wire_status:r.wire_status??null,cache_control:r.cache_control,etag:r.etag,from_cache:r.from_cache,cache_kind:r.cache_kind,
      revalidated:r.status===304||r.wire_status===304,
      redirected:r.redirected||false,failed:r.failed,complete:r.endAt!=null}))
      .sort((a,b)=>(a.start_ms??0)-(b.start_ms??0));
  }
  return {on,list,started:()=>t0!==null};
}

// Runs in every page before its scripts: times (performance.now, ms from the navigation start) when the
// editor is visible and usable and when the history changes. Only a count of history rows is kept.
function pageMarks({editor,history}){
  if(window.top!==window || window.__nxStartup)return;
  const m=window.__nxStartup={editor_visible_ms:null,editor_usable_ms:null,history_first_ms:null,history_last_change_ms:null,history_items:null,
    workspace_ms:null};
  const now=()=>Math.round(performance.now());
  function check(){
    const body=document.body;
    if(body&&m.workspace_ms===null&&body.classList.contains('nx-workspace')&&!body.hasAttribute('data-risk-pending'))m.workspace_ms=now();
    const e=document.querySelector(editor);
    if(e){
      const r=e.getBoundingClientRect(),cs=getComputedStyle(e);
      const visible=r.width>0&&r.height>0&&cs.visibility!=='hidden'&&cs.display!=='none'&&!e.closest('[hidden]');
      if(visible&&m.editor_visible_ms===null)m.editor_visible_ms=now();
      if(visible&&m.editor_usable_ms===null&&!e.disabled&&!e.readOnly&&!e.closest('[inert],fieldset[disabled]')&&
         !(body&&body.hasAttribute('data-risk-pending')))m.editor_usable_ms=now();
    }
    const h=document.querySelector(history);
    if(h){const n=h.childElementCount;
      if(n!==m.history_items){m.history_items=n;m.history_last_change_ms=now();if(n>0&&m.history_first_ms===null)m.history_first_ms=now();}}
  }
  new MutationObserver(check).observe(document,{subtree:true,childList:true,attributes:true,attributeFilter:['class','hidden','disabled','readonly','inert','data-risk-pending','style']});
  addEventListener('DOMContentLoaded',check);
}

function median(xs){const v=xs.filter(x=>typeof x==='number').sort((a,b)=>a-b);if(!v.length)return null;const k=v.length>>1;return v.length%2?v[k]:Math.round((v[k-1]+v[k])/2);}
function scrub(text,secrets){let s=String(text&&text.message||text||'');for(const x of secrets)if(x)s=s.split(x).join('***');return s.replace(/[^\x20-\x7e]/g,'').slice(0,160);}

// One opening of the console in `page`: navigation, optional public warning, sign-in, consent, workspace.
async function measureOpen(page,ctx,o,cred,kind,round){
  const cdp=await ctx.newCDPSession(page);
  const net=networkRecorder(o.origin);
  for(const ev of ['Network.requestWillBeSent','Network.requestServedFromCache','Network.responseReceived','Network.responseReceivedExtraInfo','Network.dataReceived','Network.loadingFinished','Network.loadingFailed'])
    cdp.on(ev,p=>net.on(ev,p));
  await cdp.send('Network.enable');
  const run={kind,round,steps:{},verdict:null};
  const t=()=>page.evaluate(()=>Math.round(performance.now())).catch(()=>null);
  try{
    await page.goto(o.origin+'/',{waitUntil:'domcontentloaded',timeout:o.settle});
    const deadline=Date.now()+o.settle;
    let signedIn=false;
    while(Date.now()<deadline){
      const s=await page.evaluate(sel=>{
        const vis=q=>{const e=document.querySelector(q);if(!e)return false;const r=e.getBoundingClientRect();return r.width>0&&r.height>0&&!e.closest('[hidden]');};
        const btn=document.querySelector('#public-risk-next');
        return {warning:vis('#public-risk-next')&&btn&&!btn.disabled,login:vis('#ubuntu-login-form'),firstConsent:vis('#ubuntu-first-consent'),
          consent:vis('#risk-accept'),editor:!!(window.__nxStartup&&window.__nxStartup.editor_usable_ms!==null)};
      },o.editor).catch(()=>({}));
      if(s.editor)break;
      if(s.warning&&run.steps.public_warning_ms===undefined){run.steps.public_warning_ms=await t();await page.click('#public-risk-next');continue;}
      if(s.login&&!signedIn){
        const form=page.locator('#ubuntu-login-form');
        run.steps.login_form_ms=await t();
        await form.locator('[autocomplete=username]').fill(cred.user);
        const pass=form.locator('[autocomplete=current-password]');await pass.fill(cred.secret);
        if(s.firstConsent){const box=page.locator('#ubuntu-first-accept');if(!await box.isChecked())await box.check();run.steps.first_consent_shown=true;}
        const login=page.waitForResponse(r=>new URL(r.url()).pathname==='/browser/login'&&r.request().method()==='POST',{timeout:20000});
        run.steps.login_submit_ms=await t();
        await pass.press('Enter');
        const lr=await login;run.steps.login_status=lr.status();signedIn=true;
        if(lr.status()!==200){run.verdict='login_failed';break;}
        continue;
      }
      if(s.consent&&run.steps.consent_ms===undefined){
        run.steps.consent_ms=await t();
        const cr=page.waitForResponse(r=>new URL(r.url()).pathname==='/consent'&&r.request().method()==='POST',{timeout:20000}).catch(()=>null);
        await page.click('#risk-accept');const resp=await cr;run.steps.consent_status=resp?resp.status():null;run.steps.consent_done_ms=await t();
        continue;
      }
      await page.waitForTimeout(50);
    }
    if(!run.verdict){
      // Settle: the editor is usable and the history has not changed for --quiet-ms (or the deadline passed).
      let marks=null;
      while(Date.now()<deadline){
        marks=await page.evaluate(()=>({...window.__nxStartup,now:Math.round(performance.now())})).catch(()=>null);
        if(marks&&marks.editor_usable_ms!==null&&marks.now-Math.max(marks.editor_usable_ms,marks.history_last_change_ms??0)>=o.quiet)break;
        await page.waitForTimeout(100);
      }
      run.verdict=marks&&marks.editor_usable_ms!==null?'measured':'editor_not_usable';
      await page.waitForLoadState('load',{timeout:Math.max(1000,deadline-Date.now())}).catch(()=>{});
    }
    const p=await page.evaluate(()=>{
      const nav=performance.getEntriesByType('navigation')[0]||{},paint={};
      for(const e of performance.getEntriesByType('paint'))paint[e.name]=Math.round(e.startTime);
      const m=window.__nxStartup||{};
      return {first_paint_ms:paint['first-paint']??null,first_contentful_paint_ms:paint['first-contentful-paint']??null,
        document_first_byte_ms:nav.responseStart!=null?Math.round(nav.responseStart):null,
        dom_content_loaded_ms:nav.domContentLoadedEventEnd?Math.round(nav.domContentLoadedEventEnd):null,
        load_ms:nav.loadEventEnd?Math.round(nav.loadEventEnd):null,
        workspace_ms:m.workspace_ms??null,editor_visible_ms:m.editor_visible_ms??null,editor_usable_ms:m.editor_usable_ms??null,
        history_first_ms:m.history_first_ms??null,history_settled_ms:m.history_last_change_ms??null,history_items:m.history_items??null};
    }).catch(()=>({}));
    Object.assign(run,p);
  }catch(e){
    run.verdict='error';run.error=scrub(e,[cred.user,cred.secret]);
  }
  await page.waitForTimeout(300);
  const resources=net.list();
  await cdp.detach().catch(()=>{});
  run.resources=resources;
  const pick=r=>({start_ms:r.start_ms,first_byte_ms:r.first_byte_ms,end_ms:r.end_ms,duration_ms:r.duration_ms,status:r.status,
    transfer_bytes:r.transfer_bytes,body_bytes:r.body_bytes,cache_control:r.cache_control,from_cache:r.from_cache});
  const login=resources.find(r=>r.path==='/browser/login'&&r.method==='POST');
  run.login=login?pick(login):null;
  run.state_calls=resources.filter(r=>r.path==='/state'&&r.method==='GET').map(pick);
  const own=resources.filter(r=>r.origin==='self');
  run.totals={resources:own.length,transfer_bytes:own.reduce((a,r)=>a+r.transfer_bytes,0),body_bytes:own.reduce((a,r)=>a+r.body_bytes,0),
    from_cache:own.filter(r=>r.from_cache).length,revalidated:own.filter(r=>r.revalidated).length,
    no_store:own.filter(r=>/no-store/i.test(r.cache_control||'')).length,immutable:own.filter(r=>/immutable/i.test(r.cache_control||'')).length,
    max_queued_ms:Math.max(0,...own.map(r=>r.queued_ms??0)),protocols:[...new Set(own.map(r=>r.protocol).filter(Boolean))].sort()};
  return run;
}

function summarize(runs){
  const out={};
  for(const kind of ['cold','warm']){
    const rs=runs.filter(r=>r.kind===kind&&r.verdict==='measured');
    const f=k=>median(rs.map(r=>r[k]));
    out[kind]={runs:rs.length,first_contentful_paint_ms:f('first_contentful_paint_ms'),load_ms:f('load_ms'),workspace_ms:f('workspace_ms'),
      editor_visible_ms:f('editor_visible_ms'),editor_usable_ms:f('editor_usable_ms'),history_settled_ms:f('history_settled_ms'),
      login_ms:median(rs.map(r=>r.login&&r.login.end_ms!=null?r.login.end_ms-r.login.start_ms:null)),
      state_calls:median(rs.map(r=>r.state_calls.length)),first_state_end_ms:median(rs.map(r=>r.state_calls[0]?.end_ms??null)),
      transfer_bytes:median(rs.map(r=>r.totals.transfer_bytes)),from_cache:median(rs.map(r=>r.totals.from_cache)),
      revalidated:median(rs.map(r=>r.totals.revalidated)),no_store:median(rs.map(r=>r.totals.no_store))};
  }
  return out;
}

// All rounds. `cred` is {user, secret}; the caller has already removed them from the environment.
async function measureAll(o,cred,{chromium}=require('playwright')){
  const result={tool:'measure_console_startup',version:1,started:new Date().toISOString(),origin_host:new URL(o.origin).host,
    node:process.version,platform:os.platform()+' '+os.release(),
    clock:'resource times: CDP, ms from the request of the page document; page marks: performance.now, ms from the navigation start',
    selectors:{editor:o.editor,history:o.history},runs:[],summary:null,verdict:null};
  try{result.playwright=require('playwright/package.json').version;}catch{}
  for(let round=1;round<=o.rounds;round++){
    const profile=fs.mkdtempSync(path.join(os.tmpdir(),'nexus-qa-startup-'));
    let ctx;
    try{
      ctx=await chromium.launchPersistentContext(profile,{channel:o.channel==='chromium'?undefined:o.channel,headless:o.headless,
        ignoreHTTPSErrors:o.insecure,viewport:{width:1440,height:900},args:['--no-first-run','--no-default-browser-check',...(process.env.NEXUS_MEASURE_PROXY?['--proxy-server='+process.env.NEXUS_MEASURE_PROXY]:[]),...(process.env.NEXUS_MEASURE_SPKI?['--ignore-certificate-errors-spki-list='+process.env.NEXUS_MEASURE_SPKI]:[])]});
      result.browser=ctx.browser()?.version()||result.browser||null;
      await ctx.addInitScript(pageMarks,{editor:o.editor,history:o.history});
      const cold=ctx.pages()[0]||await ctx.newPage();
      result.runs.push(await measureOpen(cold,ctx,o,cred,'cold',round));
      // Warm: the first page is closed (its polling must not overlap), the profile and its HTTP cache stay.
      const warm=await ctx.newPage();
      await cold.close().catch(()=>{});
      result.runs.push(await measureOpen(warm,ctx,o,cred,'warm',round));
    }catch(e){
      result.runs.push({kind:'cold',round,verdict:'error',error:scrub(e,[cred.user,cred.secret]),resources:[],state_calls:[],totals:{}});
    }finally{
      if(ctx)await ctx.close().catch(()=>{});
      fs.rmSync(profile,{recursive:true,force:true});
    }
  }
  result.summary=summarize(result.runs);
  const bad=result.runs.filter(r=>r.verdict!=='measured');
  result.verdict=bad.length?'incomplete:'+bad.map(r=>r.kind+r.round+'='+r.verdict).join(','):'measured';
  result.finished=new Date().toISOString();
  return result;
}

function write(result,out){
  fs.mkdirSync(out,{recursive:true});
  const file=path.join(out,'console-startup-'+result.started.replace(/[:.]/g,'')+'.json');
  fs.writeFileSync(file,JSON.stringify(result,null,1)+'\n',{mode:0o600});
  return file;
}

async function main(){
  const o=args(process.argv.slice(2));
  const cred={user:process.env.NEXUS_QA_USER||'',secret:process.env.NEXUS_QA_PASSWORD||''};
  delete process.env.NEXUS_QA_USER;delete process.env.NEXUS_QA_PASSWORD;
  if(!cred.user||!cred.secret){console.error('NEXUS_QA_USER and NEXUS_QA_PASSWORD must come from the vault loader.');process.exit(2);}
  const result=await measureAll(o,cred);
  const file=write(result,o.out);
  console.log(JSON.stringify({file,verdict:result.verdict}));
  process.exitCode=result.runs.some(r=>r.verdict==='measured')?0:3;
}
if(require.main===module)main();
module.exports={anonPath,anonSegment,networkRecorder,pageMarks,summarize,measureAll,write,validOrigin,median,EDITOR,HISTORY};
