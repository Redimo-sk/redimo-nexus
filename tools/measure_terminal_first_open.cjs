#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
'use strict';
// Live measurement of the first terminal display in the Nexus console (owner's complaint: a grey or
// blank terminal on the first open and in a new window, correct after folding and reopening the panel).
// Run on the owner's computer in its own throw-away browser profile with a QA account; never in the
// owner's browser or with the owner's account. One run measures four steps:
//   A first display (one click on the terminal toggle), B new window, C fold the panel, D reopen it.
// Each step records only times, codes and counts: the frame and channel identity, PTY channel open,
// ready and first data (bytes), xterm buffer rows, painted canvas pixels, pixels of a screenshot of the
// terminal box that differ from its background, focus, and whether a short harmless marker typed
// without Enter and without another click reaches the PTY and becomes visible. It never stores terminal
// content, screenshots, cookies or credentials.
//
// Credentials come from the environment set by the vault loader for this run only:
//   NEXUS_QA_USER, NEXUS_QA_PASSWORD (read once, removed from the environment, never printed).
// Usage:
//   node tools/measure_terminal_first_open.cjs --origin https://HOST:8443 --out DIR
//        [--sums SHA256SUMS] [--headless] [--channel chrome] [--marker nxqa] [--settle 15000]
//        [--chat-selector CSS] [--insecure]
// Exit code 0 = measured (the verdict is in the JSON), 2 = usage, 3 = could not log in or open the console.
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),crypto=require('node:crypto'),zlib=require('node:zlib');

function args(argv){
  const o={settle:15000,marker:'nxqa',channel:'chrome',headless:false,insecure:false};
  for(let i=0;i<argv.length;i++){
    const k=argv[i],v=()=>{if(i+1>=argv.length)usage();return argv[++i];};
    if(k==='--origin')o.origin=v(); else if(k==='--out')o.out=v(); else if(k==='--sums')o.sums=v();
    else if(k==='--headless')o.headless=true; else if(k==='--channel')o.channel=v();
    else if(k==='--marker')o.marker=v(); else if(k==='--settle')o.settle=Number(v());
    else if(k==='--chat-selector')o.chat=v(); else if(k==='--insecure')o.insecure=true; else usage();
  }
  if(!o.origin || !o.out || !/^https:\/\/[^/]+$/.test(o.origin) || !/^[a-z]{2,8}$/.test(o.marker) ||
     !(o.settle>=2000 && o.settle<=120000))usage();
  return o;
}
function usage(){console.error('usage: --origin https://HOST:PORT --out DIR [--sums FILE] [--headless] [--channel chrome|chromium] [--marker a-z] [--settle ms] [--chat-selector CSS] [--insecure]');process.exit(2);}

// ---- PNG (8-bit RGB/RGBA, not interlaced, as Chrome writes screenshots): count pixels that differ
// from the most frequent colour of the image (the terminal background). Only counts leave this function.
function inkOfPng(buf){
  if(buf.readUInt32BE(0)!==0x89504e47)throw Error('png');
  let p=8,w=0,h=0,depth=0,type=0,idat=[];
  while(p<buf.length){
    const len=buf.readUInt32BE(p),kind=buf.toString('ascii',p+4,p+8),body=buf.subarray(p+8,p+8+len);
    if(kind==='IHDR'){w=body.readUInt32BE(0);h=body.readUInt32BE(4);depth=body[8];type=body[9];if(body[12]!==0)throw Error('png interlace');}
    else if(kind==='IDAT')idat.push(body); else if(kind==='IEND')break;
    p+=12+len;
  }
  if(depth!==8 || (type!==2 && type!==6))throw Error('png format');
  const bpp=type===6?4:3,stride=w*bpp,raw=zlib.inflateSync(Buffer.concat(idat)),px=Buffer.alloc(h*stride);
  for(let y=0;y<h;y++){
    const f=raw[y*(stride+1)],src=raw.subarray(y*(stride+1)+1,(y+1)*(stride+1)),row=px.subarray(y*stride,(y+1)*stride),up=y?px.subarray((y-1)*stride,y*stride):null;
    for(let x=0;x<stride;x++){
      const a=x>=bpp?row[x-bpp]:0,b=up?up[x]:0,c=(x>=bpp&&up)?up[x-bpp]:0;let v=src[x];
      if(f===1)v+=a; else if(f===2)v+=b; else if(f===3)v+=(a+b)>>1;
      else if(f===4){const q=a+b-c,pa=Math.abs(q-a),pb=Math.abs(q-b),pc=Math.abs(q-c);v+=(pa<=pb&&pa<=pc)?a:(pb<=pc?b:c);}
      row[x]=v&255;
    }
  }
  const freq=new Map();
  for(let i=0;i<px.length;i+=bpp){const k=(px[i]<<16)|(px[i+1]<<8)|px[i+2];freq.set(k,(freq.get(k)||0)+1);}
  let bg=0,most=-1;for(const [k,n] of freq)if(n>most){most=n;bg=k;}
  const br=bg>>16,bgG=(bg>>8)&255,bb=bg&255;let ink=0;
  for(let i=0;i<px.length;i+=bpp)if(Math.abs(px[i]-br)>24||Math.abs(px[i+1]-bgG)>24||Math.abs(px[i+2]-bb)>24)ink++;
  return {width:w,height:h,ink};
}

// ---- Cockpit protocol on the terminal websocket: control frames are "\n{json}", data frames
// "<channel>\n<bytes>". Only ids, commands, window sizes and byte counts are kept.
function cockpitWire(){
  const st={sockets:0,channels:new Map(),events:[]};
  const now=()=>performance.now();
  const chan=id=>{let c=st.channels.get(id);if(!c){c={id,pty:false,openAt:null,readyAt:null,closeAt:null,firstDataAt:null,inBytes:0,outBytes:0,outFrames:0,sizes:[]};st.channels.set(id,c);}return c;};
  function frame(dir,payload){
    const text=typeof payload==='string'?payload:Buffer.from(payload).toString('latin1');
    const nl=text.indexOf('\n');if(nl<0)return;
    const id=text.slice(0,nl),body=text.slice(nl+1);
    if(id===''){
      let m;try{m=JSON.parse(body);}catch{return;}
      if(typeof m?.channel!=='string')return;
      const c=chan(m.channel);
      if(dir==='out' && m.command==='open' && m.payload==='stream'){c.pty=m.pty===true;c.openAt=now();}
      else if(dir==='in' && m.command==='ready')c.readyAt=c.readyAt??now();
      else if(m.command==='close')c.closeAt=c.closeAt??now();
      else if(dir==='out' && m.command==='options' && m.window)c.sizes.push({t:now(),rows:m.window.rows,cols:m.window.cols});
      return;
    }
    const c=st.channels.get(id);if(!c||!c.pty)return;
    const n=typeof payload==='string'?Buffer.byteLength(body):Buffer.from(payload).length-nl-1;
    if(dir==='in'){c.inBytes+=n;c.firstDataAt=c.firstDataAt??now();}
    else {c.outBytes+=n;c.outFrames++;}
  }
  return {st,attach(ws){st.sockets++;ws.on('framesent',e=>frame('out',e.payload));ws.on('framereceived',e=>frame('in',e.payload));}};
}

async function main(){
  const o=args(process.argv.slice(2));
  const user=process.env.NEXUS_QA_USER||'',secret=process.env.NEXUS_QA_PASSWORD||'';
  delete process.env.NEXUS_QA_USER;delete process.env.NEXUS_QA_PASSWORD;
  if(!user||!secret){console.error('NEXUS_QA_USER and NEXUS_QA_PASSWORD must come from the vault loader.');process.exit(2);}
  const {chromium}=require('playwright');
  fs.mkdirSync(o.out,{recursive:true});
  const profile=fs.mkdtempSync(path.join(os.tmpdir(),'nexus-qa-terminal-'));
  const result={tool:'measure_terminal_first_open',version:1,started:new Date().toISOString(),origin_host:new URL(o.origin).host,
    node:process.version,playwright:require('playwright/package.json').version,platform:os.platform()+' '+os.release(),steps:{},assets:[],verdict:null};
  const wire=cockpitWire(),assets=new Map();
  let ctx;
  try{
    ctx=await chromium.launchPersistentContext(profile,{channel:o.channel==='chromium'?undefined:o.channel,headless:o.headless,
      ignoreHTTPSErrors:o.insecure,viewport:null,args:['--no-first-run','--no-default-browser-check']});
    result.browser=ctx.browser()?.version()||null;
    const page=ctx.pages()[0]||await ctx.newPage();
    result.user_agent=await page.evaluate(()=>navigator.userAgent);
    page.on('websocket',ws=>wire.attach(ws));
    page.on('response',async r=>{
      try{
        const t=r.request().resourceType();if(!['script','stylesheet','document'].includes(t)||r.status()!==200)return;
        const u=new URL(r.url()),name=path.posix.basename(u.pathname)||'/';
        const body=await r.body();
        assets.set(u.host+' '+u.pathname,{host:u.host,name,type:t,bytes:body.length,sha256:crypto.createHash('sha256').update(body).digest('hex')});
      }catch{}
    });
    // Log in with the QA account (the console's own form; no other route).
    await page.goto(o.origin+'/',{waitUntil:'domcontentloaded'});
    const form=page.locator('#ubuntu-login-form');
    await form.waitFor({state:'visible',timeout:20000});
    await form.locator('[autocomplete=username]').fill(user);
    const pass=form.locator('[autocomplete=current-password]');await pass.fill(secret);
    const login=page.waitForResponse(r=>new URL(r.url()).pathname==='/browser/login',{timeout:20000});
    await pass.press('Enter');
    const lr=await login;result.login_status=lr.status();
    if(lr.status()!==200){result.verdict='login_failed';return finish(result,o,assets);}
    const trigger=page.locator('[aria-controls="nx-terminal"]');
    if(!await trigger.isVisible().catch(()=>false)){
      // The terminal toggle belongs to an open conversation.
      if(o.chat)await page.locator(o.chat).first().click();
      else{await page.getByText('Rozhovory',{exact:true}).first().click().catch(()=>{});
        await page.locator('[data-kind="chat"],.nx-list [role="link"],.nx-list a').first().click().catch(()=>{});}
    }
    await trigger.waitFor({state:'visible',timeout:20000}).catch(()=>{});
    if(!await trigger.isVisible().catch(()=>false)){result.verdict='console_without_terminal_toggle';return finish(result,o,assets);}
    await page.waitForTimeout(1500);

    const frameOf=async()=>{
      const el=await page.$('.nx-terminal-view:not([data-closed]) iframe');
      return el?{el,frame:await el.contentFrame()}:null;
    };
    const ptyChannels=()=>[...wire.st.channels.values()].filter(c=>c.pty);
    async function probe(){
      const at=await frameOf();const s={frame:!!at};
      if(!at||!at.frame)return s;
      try{
        Object.assign(s,await at.frame.evaluate(()=>{
          window.__nxqa ||= crypto.randomUUID();
          const vp=document.querySelector('.xterm-viewport'),sa=document.querySelector('.xterm-scroll-area');
          let painted=0,canvases=[];
          for(const cv of document.querySelectorAll('.xterm-screen canvas')){
            canvases.push([cv.width,cv.height]);
            const g=cv.width&&cv.height?cv.getContext('2d',{willReadFrequently:true}):null;if(!g)continue;
            const d=g.getImageData(0,0,cv.width,cv.height).data;for(let i=3;i<d.length;i+=4)if(d[i])painted++;
          }
          const a=document.activeElement;
          return {frame_token:window.__nxqa,xterm:!!document.querySelector('#the-terminal .xterm'),
            buffer_px:sa?Math.round(sa.getBoundingClientRect().height):null,viewport_px:vp?vp.clientHeight:null,
            canvases,painted_px:painted,frame_focus:a?(a.classList.contains('xterm-helper-textarea')?'xterm':a.tagName.toLowerCase()):null,
            visibility:document.visibilityState};
        }));
      }catch(e){s.frame_error=String(e.message).slice(0,80);}
      const box=await at.el.boundingBox();
      s.box=box?{w:Math.round(box.width),h:Math.round(box.height)}:null;
      if(box&&box.width>4&&box.height>4){
        try{const shot=inkOfPng(await page.screenshot({clip:box,type:'png',animations:'disabled'}));s.screen_ink_px=shot.ink;s.screen_px=shot.width*shot.height;}
        catch(e){s.screen_error=String(e.message).slice(0,80);}
      }
      s.page_focus=await page.evaluate(()=>{const a=document.activeElement;return a?(a.tagName==='IFRAME'?(a.closest('.nx-terminal-view:not([data-closed])')?'terminal_frame':'other_frame'):a.tagName.toLowerCase()):null;});
      return s;
    }
    async function step(name,action,{expectNew}){
      const before=new Set(ptyChannels().map(c=>c.id)),prior=await probe();
      const rel=()=>Math.round(performance.now()-t);
      const rec={name,timeline:{}};
      const openResp=page.waitForResponse(r=>new URL(r.url()).pathname==='/terminal/open',{timeout:o.settle}).then(r=>{rec.timeline.window_issued_ms=rel();rec.window_status=r.status();}).catch(()=>{});
      const enterResp=page.waitForResponse(r=>new URL(r.url()).pathname==='/terminal/enter',{timeout:o.settle}).then(r=>{rec.timeline.frame_entered_ms=rel();rec.enter_status=r.status();}).catch(()=>{});
      const t=performance.now();
      await action();
      rec.timeline.click_ms=0;
      const deadline=t+o.settle;let last=null;
      while(performance.now()<deadline){
        last=await probe();
        const chs=ptyChannels().filter(c=>!before.has(c.id));
        const ch=chs.at(-1)||null;
        if(last.frame&&rec.timeline.frame_seen_ms===undefined)rec.timeline.frame_seen_ms=rel();
        if(last.xterm&&rec.timeline.xterm_ms===undefined)rec.timeline.xterm_ms=rel();
        if(ch?.openAt&&rec.timeline.pty_open_ms===undefined)rec.timeline.pty_open_ms=Math.round(ch.openAt-t);
        if(ch?.readyAt&&rec.timeline.pty_ready_ms===undefined)rec.timeline.pty_ready_ms=Math.round(ch.readyAt-t);
        if(ch?.firstDataAt&&rec.timeline.pty_first_data_ms===undefined)rec.timeline.pty_first_data_ms=Math.round(ch.firstDataAt-t);
        if(last.painted_px>0&&rec.timeline.first_painted_ms===undefined)rec.timeline.first_painted_ms=rel();
        if(last.screen_ink_px>200&&rec.timeline.first_visible_ms===undefined)rec.timeline.first_visible_ms=rel();
        if(rec.timeline.first_visible_ms!==undefined&&(!expectNew||rec.timeline.pty_first_data_ms!==undefined))break;
        await page.waitForTimeout(100);
      }
      await Promise.race([Promise.all([openResp,enterResp]),page.waitForTimeout(50)]);
      rec.settled=last;
      const fresh=ptyChannels().filter(c=>!before.has(c.id));
      rec.new_pty_channels=fresh.length;
      rec.same_frame=prior.frame_token!==undefined&&last?.frame_token===prior.frame_token;
      const live=fresh.at(-1)||ptyChannels().filter(c=>!c.closeAt).at(-1)||null;
      rec.pty={in_bytes:live?.inBytes??0,sizes:(live?.sizes||[]).map(z=>({rows:z.rows,cols:z.cols}))};
      // Marker typed without Enter and without another click: does it reach the PTY and get painted?
      if(name!=='C_fold'){
        const out0=live?.outBytes??0,ink0=last?.screen_ink_px??0,paint0=last?.painted_px??0;
        await page.keyboard.type(o.marker,{delay:40});
        await page.waitForTimeout(1500);
        const after=await probe();
        rec.marker={sent_bytes:(live?.outBytes??0)-out0,screen_ink_delta:(after.screen_ink_px??0)-ink0,painted_delta:(after.painted_px??0)-paint0,
          page_focus:after.page_focus,frame_focus:after.frame_focus};
        // Remove the marker from the QA shell line again (same number of Backspaces), nothing is run.
        if(rec.marker.sent_bytes>0)for(let i=0;i<o.marker.length;i++)await page.keyboard.press('Backspace');
        await page.waitForTimeout(300);
      }
      rec.class=classify(rec,expectNew);
      return rec;
    }
    function classify(r,expectNew){
      const s=r.settled||{};
      if(!s.frame)return 'no_frame';
      if(expectNew&&!r.new_pty_channels)return 'no_pty_channel';
      if(r.pty.in_bytes===0&&expectNew)return 'no_pty_data';
      if(!(s.painted_px>0))return (s.buffer_px>0||r.pty.in_bytes>0)?'data_not_painted':'nothing_painted';
      if(!(s.screen_ink_px>200))return 'painted_not_visible';
      if(r.marker&&r.marker.sent_bytes===0)return 'input_not_received';
      if(r.marker&&!(r.marker.screen_ink_delta>0))return 'input_not_visible';
      return 'ok';
    }
    const trig=()=>trigger.click();
    result.steps.A_first=await step('A_first',trig,{expectNew:true});
    const plus=page.getByRole('button',{name:'Nové okno terminálu'});
    result.steps.B_new_window=await step('B_new_window',()=>plus.click(),{expectNew:true});
    result.steps.C_fold=await step('C_fold',trig,{expectNew:false});
    result.steps.D_reopen=await step('D_reopen',trig,{expectNew:false});
    const ok=['A_first','B_new_window','D_reopen'].every(k=>result.steps[k].class==='ok');
    result.verdict=ok?'pass':'fail:'+['A_first','B_new_window','D_reopen'].map(k=>k+'='+result.steps[k].class).join(',');
    return finish(result,o,assets);
  }catch(e){
    result.verdict='error';result.error=String(e&&e.message||e).replace(/[^\x20-\x7e]/g,'').slice(0,160);
    return finish(result,o,assets,3);
  }finally{
    if(ctx)await ctx.close().catch(()=>{});
    fs.rmSync(profile,{recursive:true,force:true});
  }
}
function finish(result,o,assets,code=0){
  result.assets=[...assets.values()].sort((a,b)=>(a.host+a.name).localeCompare(b.host+b.name));
  if(o.sums){
    const sums=new Map();
    for(const line of fs.readFileSync(o.sums,'utf8').split('\n')){const m=/^([0-9a-f]{64}) [ *](.+)$/.exec(line);if(m)sums.set(path.posix.basename(m[2]),m[1]);}
    for(const a of result.assets)a.release=sums.has(a.name)?(sums.get(a.name)===a.sha256?'match':'differs'):'not_in_release';
  }
  result.finished=new Date().toISOString();
  const file=path.join(o.out,'terminal-first-open-'+result.started.replace(/[:.]/g,'')+'.json');
  fs.writeFileSync(file,JSON.stringify(result,null,1)+'\n',{mode:0o600});
  console.log(JSON.stringify({file,verdict:result.verdict}));
  process.exitCode=code;
}
if(require.main===module)main();
module.exports={inkOfPng,cockpitWire};
