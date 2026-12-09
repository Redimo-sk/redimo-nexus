#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
'use strict';
// Live measurement of the first terminal display in the Nexus console (owner's complaint: a grey or
// blank terminal on the first open and in a new window, correct after folding and reopening the panel).
// Run on the owner's computer in its own throw-away browser profile with a QA account; never in the
// owner's browser or with the owner's account. One run measures four steps:
//   A first display (one click, observed without typing, then the marker typed and erased), C fold and
//   D reopen the same window (marker after the reopen), then B a new window with the marker typed as soon
//   as the terminal exists.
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
  const chan=id=>{let c=st.channels.get(id);if(!c){c={id,pty:false,openAt:null,readyAt:null,closeAt:null,firstDataAt:null,firstOutAt:null,inFrames:0,inBytes:0,outBytes:0,outFrames:0,outCtrlFrames:0,outCtrlBytes:0,outInputFrames:0,outInputBytes:0,outSizes:[],sizes:[]};st.channels.set(id,c);}return c;};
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
    if(dir==='in'){c.inBytes+=n;c.inFrames++;c.firstDataAt=c.firstDataAt??now();}
    else {
      c.outBytes+=n;c.outFrames++;c.firstOutAt=c.firstOutAt??now();if(c.outSizes.length<200)c.outSizes.push(n);
      // Only the first byte is looked at: ESC starts an answer of the terminal (device attributes,
      // colour reports, focus events); anything else is typed input. The bytes are not kept.
      const first=typeof payload==='string'?body.charCodeAt(0):Buffer.from(payload)[nl+1];
      if(first===27){c.outCtrlFrames++;c.outCtrlBytes+=n;}else{c.outInputFrames++;c.outInputBytes+=n;}
    }
  }
  return {st,attach(ws){st.sockets++;ws.on('framesent',e=>frame('out',e.payload));ws.on('framereceived',e=>frame('in',e.payload));}};
}

// Runs inside the terminal frame: identity token, xterm buffer line count, canvas pixels, focus. Counts only.
function frameProbe(marker){
          window.__nxqa ||= crypto.randomUUID();
          // xterm instance of Cockpit's Terminal component (React state node), only for counting lines.
          let term=null;
          for(const el of [document.getElementById('the-terminal'),...document.querySelectorAll('#the-terminal *')].slice(0,60)){
            const k=el&&Object.keys(el).find(x=>x.startsWith('__reactFiber$'));if(!k)continue;
            for(let f=el[k];f&&!term;f=f.return){const t=f.stateNode&&f.stateNode.terminal;if(t&&t.buffer&&t.buffer.active)term=t;}
            if(term)break;
          }
          let lines=null;
          // Only the visible rows (viewportY .. viewportY+rows) count; lines in the history are no screen.
          let history=null;
          if(term){lines=0;history=0;const b=term.buffer.active,top=b.viewportY,end=Math.min(b.length,top+term.rows);
            for(let i=0;i<b.length;i++){const l=b.getLine(i);if(l&&l.translateToString(true).trim().length){if(i>=top&&i<end)lines++;else history++;}}}
          let painted=0,canvases=[];
          for(const cv of document.querySelectorAll('.xterm-screen canvas')){
            canvases.push([cv.width,cv.height]);
            const g=cv.width&&cv.height?cv.getContext('2d',{willReadFrequently:true}):null;if(!g)continue;
            // The text layer also paints the cell background: a glyph pixel differs from the most
            // frequent colour of the layer. Other layers (cursor, selection) are not text.
            if(!cv.classList.contains('xterm-text-layer'))continue;
            const d=g.getImageData(0,0,cv.width,cv.height).data,seen=new Map();let ground=0,most=0;
            for(let i=0;i<d.length;i+=4*61){const k=((d[i]<<24)|(d[i+1]<<16)|(d[i+2]<<8)|d[i+3])>>>0,n=(seen.get(k)||0)+1;seen.set(k,n);if(n>most){most=n;ground=k;}}
            const r=ground>>>24,gr=(ground>>>16)&255,bl=(ground>>>8)&255,al=ground&255;
            for(let i=0;i<d.length;i+=4)if(Math.abs(d[i]-r)>24||Math.abs(d[i+1]-gr)>24||Math.abs(d[i+2]-bl)>24||Math.abs(d[i+3]-al)>24)painted++;
          }
          // Flags of the cursor line only: is it on screen, does it end with a shell prompt, does the
          // marker follow that prompt. The text itself never leaves the frame.
          // The cursor line is on screen only when its buffer index (baseY+cursorY) lies in the viewport
          // (viewportY .. viewportY+rows-1). In a viewport scrolled into the history an older line is no
          // current prompt: every cursor flag is false then.
          let cursor=null;
          if(term){
            const b=term.buffer.active,abs=b.baseY+b.cursorY,vis=abs-b.viewportY,onScreen=vis>=0&&vis<term.rows;
            const line=onScreen?b.getLine(abs):null,left=line?line.translateToString(true,0,b.cursorX):'';
            const screen=document.querySelector('#the-terminal .xterm-screen')?.getBoundingClientRect();
            const promptEnd=/[$#%>]\s*$/,hasMarker=onScreen&&Boolean(marker)&&left.endsWith(marker);
            cursor={on_screen:onScreen,nonempty:onScreen&&left.trim().length>0,prompt:onScreen&&promptEnd.test(left),
              marker:hasMarker,marker_after_prompt:hasMarker&&promptEnd.test(left.slice(0,left.length-marker.length)),row_in_view:false};
            if(onScreen&&screen&&term.rows>0){
              const h=screen.height/term.rows,y=screen.top+vis*h;
              cursor.row={x:Math.round(screen.left),y:Math.round(y),w:Math.round(screen.width),h:Math.max(1,Math.round(h))};
              cursor.row_in_view=y>=0&&y+h<=innerHeight+1&&screen.left>=0&&screen.right<=innerWidth+1;
            }
          }
          const a=document.activeElement;
          return {frame_token:window.__nxqa,cursor,xterm:!!document.querySelector('#the-terminal .xterm'),xterm_instance:!!term,
            nonempty_lines:lines,history_lines:history,canvases,painted_px:painted,
            frame_focus:a?(a.classList.contains('xterm-helper-textarea')?'xterm':a.tagName.toLowerCase()):null,
            visibility:document.visibilityState};
}

// A prompt is visible when the cursor line is on screen and in the page view, ends with a prompt
// character and has ink in the screenshot of that row.
function promptVisible(s){
  const c=s&&s.cursor||{};
  return Boolean(c.on_screen&&c.row_in_view&&c.prompt&&s.row_ink_px>0);
}
// Pure verdict of one step record (numbers and flags only). ok needs all of: the bound tab and frame,
// terminal focus (page and xterm), for the reopen the same frame and PTY channel as the first display
// (`same` is that record), screen lines, paint and ink, and
//   - without a marker: a visible prompt in the settled state;
//   - with a marker: a visible prompt before typing (except `immediate`, where it is only recorded as
//     prompt_before_typing), then exactly the marker as typed input, shown after the prompt in a
//     visible cursor row whose ink grew.
function classify(r,{expectNew=false,same=null,marker='',immediate=false}={}){
  const before=r.settled||{},s=(r.marker?r.after:before)||{},c=s.cursor||{};
  if(!r.tab_bound)return 'tab_not_bound';
  if(!s.frame)return 'no_frame';
  if(r.name==='C_fold')return 'folded';
  if(expectNew&&!r.new_pty_channels)return 'no_pty_channel';
  if(same&&(r.new_pty_channels||!r.frame_token||r.frame_token!==same.frame_token||!r.channel_id||r.channel_id!==same.channel_id))return 'identity_changed';
  const inb=r.channel?.in_bytes??0;
  if(expectNew&&inb===0)return 'no_pty_data';
  if(s.nonempty_lines===0)return 'data_without_screen_lines';
  if(!(s.painted_px>0))return 'data_not_painted';
  if(!(s.screen_ink_px>200))return 'painted_not_visible';
  if(!(immediate&&r.marker)&&!promptVisible(before))return 'prompt_not_visible';
  if(s.page_focus!=='terminal_frame'||s.frame_focus!=='xterm')return 'focus_missing';
  if(r.marker){
    if(!(r.marker.input_bytes>0))return 'input_not_received';
    if(r.marker.input_bytes!==marker.length)return 'input_not_exact';
    if(!c.marker_after_prompt)return 'marker_not_in_prompt_line';
    if(!c.on_screen||!c.row_in_view||!(s.row_ink_px>0)||!(r.marker.row_ink_after>r.marker.row_ink_before))return 'input_not_visible';
  }
  return 'ok';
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
      ignoreHTTPSErrors:o.insecure,viewport:null,args:['--no-first-run','--no-default-browser-check',...(process.env.NEXUS_MEASURE_PROXY?['--proxy-server='+process.env.NEXUS_MEASURE_PROXY]:[])]});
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
    // The public start page first shows the risk notice; its Continue button reveals the login form.
    const notice=page.locator('#public-risk-next');
    await notice.waitFor({state:'visible',timeout:20000}).catch(()=>{});
    if(await notice.isVisible().catch(()=>false)){await page.waitForFunction(()=>!document.querySelector('#public-risk-next').disabled,null,{timeout:20000}).catch(()=>{});await notice.click();}
    const form=page.locator('#ubuntu-login-form');
    await form.waitFor({state:'visible',timeout:20000});
    await form.locator('[autocomplete=username]').fill(user);
    const pass=form.locator('[autocomplete=current-password]');await pass.fill(secret);
    const login=page.waitForResponse(r=>new URL(r.url()).pathname==='/browser/login',{timeout:20000});
    await pass.press('Enter');
    const lr=await login;result.login_status=lr.status();
    if(lr.status()!==200){result.verdict='login_failed';return finish(result,o,assets);}
    // A first login of the owner shows the risk consent of the workspace; the measurement accepts it
    // (workshop trial owner) and records only that it was shown.
    const consent=page.locator('#risk-accept');
    await consent.waitFor({state:'visible',timeout:8000}).catch(()=>{});
    if(await consent.isVisible().catch(()=>false)){
      for(const box of await page.locator('input[type=checkbox]:visible').all())await box.check().catch(()=>{});
      await page.waitForFunction(()=>!document.querySelector('#risk-accept').disabled,null,{timeout:20000}).catch(()=>{});
      await consent.click();result.risk_consent_shown=true;
      await page.waitForFunction(()=>!document.body.hasAttribute('data-risk-pending'),null,{timeout:20000}).catch(()=>{});
    }
    const trigger=page.locator('[aria-controls="nx-terminal"]');
    // The workspace opens the first conversation after /state; wait for it before navigating anywhere.
    await trigger.waitFor({state:'visible',timeout:15000}).catch(()=>{});
    if(!await trigger.isVisible().catch(()=>false)){
      // The terminal toggle belongs to an open conversation.
      if(o.chat)await page.locator(o.chat).first().click();
      else{await page.getByText('Rozhovory',{exact:true}).first().click().catch(()=>{});
        await page.locator('[data-kind="chat"],.nx-list [role="link"],.nx-list a').first().click().catch(()=>{});}
    }
    await trigger.waitFor({state:'visible',timeout:20000}).catch(()=>{});
    if(!await trigger.isVisible().catch(()=>false)){result.verdict='console_without_terminal_toggle';return finish(result,o,assets);}
    await page.waitForTimeout(1500);

    // The frame of a step is bound to the tab selected for it (aria-selected tab -> aria-controls view),
    // never to a CSS state during the asynchronous switch.
    async function selectedTabId(){
      return page.evaluate(()=>document.querySelector('.nx-terminal-tabs [role="tab"][aria-selected="true"]')?.id||null);
    }
    async function frameOfTab(tabId){
      if(!tabId)return null;
      const el=await page.$('#'+tabId.replace(/[^A-Za-z0-9_-]/g,'')+'');
      if(!el)return null;
      const view=await el.getAttribute('aria-controls');
      const fr=view?await page.$('#'+view.replace(/[^A-Za-z0-9_-]/g,'')+' iframe'):null;
      return fr?{el:fr,frame:await fr.contentFrame()}:null;
    }
    const ptyChannels=()=>[...wire.st.channels.values()].filter(c=>c.pty);
    const snap=c=>c?{in_frames:c.inFrames,in_bytes:c.inBytes,out_frames:c.outFrames,out_bytes:c.outBytes,answer_frames:c.outCtrlFrames,answer_bytes:c.outCtrlBytes,input_frames:c.outInputFrames,input_bytes:c.outInputBytes}:null;
    async function probe(tabId){
      const at=await frameOfTab(tabId);const s={frame:!!at};
      if(!at||!at.frame)return s;
      try{
        Object.assign(s,await at.frame.evaluate(frameProbe,o.marker));
      }catch(e){s.frame_error=String(e.message).slice(0,80);}
      const box=await at.el.boundingBox();
      s.box=box?{w:Math.round(box.width),h:Math.round(box.height)}:null;
      const vp=page.viewportSize()||await page.evaluate(()=>({width:innerWidth,height:innerHeight}));
      if(box&&box.width>4&&box.height>4&&box.x>=0&&box.x+box.width<=vp.width+1){
        try{const shot=inkOfPng(await page.screenshot({clip:box,type:'png',animations:'disabled'}));s.screen_ink_px=shot.ink;s.screen_px=shot.width*shot.height;
          const r=s.cursor?.row;
          if(r&&s.cursor.row_in_view){const row=inkOfPng(await page.screenshot({clip:{x:box.x+r.x,y:box.y+r.y,width:r.w,height:r.h},type:'png',animations:'disabled'}));s.row_ink_px=row.ink;}}
        catch(e){s.screen_error=String(e.message).slice(0,80);}
      } else s.screen_offscreen=true;
      s.page_focus=await page.evaluate(()=>{const a=document.activeElement;return a?(a.tagName==='IFRAME'?(a.closest('.nx-terminal-view:not([data-closed])')?'terminal_frame':'other_frame'):a.tagName.toLowerCase()):null;});
      return s;
    }
    // One step: action, then observe up to --settle; optionally type the marker (immediately when the
    // terminal exists, or after the observation) and measure it from the current channel offset.
    async function step(name,action,{expectNew,marker,immediate,bindNewTab,same}){
      const before=new Set(ptyChannels().map(c=>c.id)),priorTab=await selectedTabId();
      const prior=priorTab?await probe(priorTab):{};
      const rec={name,timeline:{}};
      const t=performance.now(),rel=()=>Math.round(performance.now()-t);
      const openResp=page.waitForResponse(r=>new URL(r.url()).pathname==='/terminal/open',{timeout:o.settle}).then(r=>{rec.timeline.window_issued_ms=rel();rec.window_status=r.status();}).catch(()=>{});
      const enterResp=page.waitForResponse(r=>new URL(r.url()).pathname==='/terminal/enter',{timeout:o.settle}).then(r=>{rec.timeline.frame_entered_ms=rel();rec.enter_status=r.status();}).catch(()=>{});
      await action();
      let tabId=priorTab;
      if(bindNewTab){const until=performance.now()+5000;
        while(performance.now()<until){const id=await selectedTabId();if(id&&(id!==priorTab||(!prior.frame&&await frameOfTab(id)))){tabId=id;break;}await page.waitForTimeout(50);}}
      else if(!tabId)tabId=await selectedTabId();
      rec.tab_bound=!!tabId&&(!bindNewTab||tabId!==priorTab||!prior.frame);
      const channelOf=()=>expectNew?(ptyChannels().filter(c=>!before.has(c.id)).at(-1)||null):(ptyChannels().filter(c=>!c.closeAt).at(-1)||null);
      const deadline=t+o.settle;let last=null;
      while(performance.now()<deadline){
        last=await probe(tabId);
        const ch=channelOf();
        if(last.frame&&rec.timeline.frame_seen_ms===undefined)rec.timeline.frame_seen_ms=rel();
        if(last.xterm&&rec.timeline.xterm_ms===undefined)rec.timeline.xterm_ms=rel();
        if(ch?.openAt&&rec.timeline.pty_open_ms===undefined)rec.timeline.pty_open_ms=Math.max(0,Math.round(ch.openAt-t));
        if(ch?.readyAt&&rec.timeline.pty_ready_ms===undefined)rec.timeline.pty_ready_ms=Math.max(0,Math.round(ch.readyAt-t));
        if(ch?.firstDataAt&&rec.timeline.pty_first_data_ms===undefined)rec.timeline.pty_first_data_ms=Math.max(0,Math.round(ch.firstDataAt-t));
        if(ch?.firstOutAt&&rec.timeline.first_response_ms===undefined)rec.timeline.first_response_ms=Math.max(0,Math.round(ch.firstOutAt-t));
        if(last.nonempty_lines>0&&rec.timeline.first_nonempty_line_ms===undefined)rec.timeline.first_nonempty_line_ms=rel();
        if(last.painted_px>0&&rec.timeline.first_painted_ms===undefined)rec.timeline.first_painted_ms=rel();
        if(last.screen_ink_px>200&&rec.timeline.first_visible_ms===undefined)rec.timeline.first_visible_ms=rel();
        if(immediate&&last.xterm)break;
        if(!immediate&&rec.timeline.first_visible_ms!==undefined&&rec.timeline.first_nonempty_line_ms!==undefined)break;
        if(name==='C_fold'&&performance.now()-t>1500)break;
        await page.waitForTimeout(100);
      }
      await Promise.race([Promise.all([openResp,enterResp]),page.waitForTimeout(50)]);
      const ch=channelOf();
      rec.settled=last;rec.new_pty_channels=ptyChannels().filter(c=>!before.has(c.id)).length;
      rec.same_frame=prior.frame_token!==undefined&&last?.frame_token===prior.frame_token;
      rec.channel=snap(ch);rec.channel_id=ch?.id??null;rec.frame_token=last?.frame_token??null;
      // Frames the page sent on the PTY channel before any typing are the terminal's own answers
      // (device attributes, colour reports, focus): counts and sizes only.
      rec.answers_before_typing={frames:ch?ch.outCtrlFrames:0,bytes:ch?ch.outCtrlBytes:0,input_frames:ch?ch.outInputFrames:0,sizes:ch?ch.outSizes.slice(0,20):[]};
      rec.sizes=(ch?.sizes||[]).map(z=>({rows:z.rows,cols:z.cols}));
      if(marker){
        const off=snap(ch),row0=last?.row_ink_px??0,ink0=last?.screen_ink_px??0,paint0=last?.painted_px??0,lines0=last?.nonempty_lines??null;
        const tm=performance.now();
        await page.keyboard.type(o.marker,{delay:40});
        await page.waitForTimeout(2000);
        const after=await probe(tabId),now=snap(ch);
        rec.after=after;
        rec.marker={typed_at_ms:Math.round(tm-t),focus_before:{page:last?.page_focus??null,frame:last?.frame_focus??null},
          input_bytes:(now?.input_bytes??0)-(off?.input_bytes??0),answer_frames_while_typing:(now?.answer_frames??0)-(off?.answer_frames??0),
          in_prompt_line:Boolean(after.cursor?.marker_after_prompt),row_visible:Boolean(after.cursor?.row_in_view),
          row_ink_before:row0,row_ink_after:after.row_ink_px??null,
          sent_frames:(now?.out_frames??0)-(off?.out_frames??0),sent_bytes:(now?.out_bytes??0)-(off?.out_bytes??0),
          received_frames:(now?.in_frames??0)-(off?.in_frames??0),received_bytes:(now?.in_bytes??0)-(off?.in_bytes??0),
          nonempty_lines_after:after.nonempty_lines,nonempty_lines_delta:(after.nonempty_lines!=null&&lines0!=null)?after.nonempty_lines-lines0:null,
          painted_delta:(after.painted_px??0)-paint0,screen_ink_after:after.screen_ink_px??null,screen_ink_delta:(after.screen_ink_px??0)-ink0,
          page_focus:after.page_focus,frame_focus:after.frame_focus};
        if(rec.marker.sent_bytes>0)for(let i=0;i<o.marker.length;i++)await page.keyboard.press('Backspace');
        await page.waitForTimeout(300);
        // The prompt before typing is its own check; for the immediate marker it is only recorded.
        rec.prompt_before_typing=promptVisible(last);
      }
      // Identity against the first display, compared while both tokens still exist (booleans only leave).
      if(same)rec.same_as_first={frame:Boolean(rec.frame_token)&&rec.frame_token===same.frame_token,channel:Boolean(rec.channel_id)&&rec.channel_id===same.channel_id};
      rec.class=classify(rec,{expectNew,same,marker:o.marker,immediate});
      return rec;
    }
    const trig=()=>trigger.click();
    // Same QA window before and after folding, then separately a new window with an immediate marker.
    // The first display is observed before typing (timeline, settled), then the marker is typed too.
    // The console may restore an open terminal panel from the server (a window of an earlier visit):
    // close it first, so the first step is the owner opening the terminal, and record that it was open.
    if(await page.evaluate(()=>document.getElementById('nx-terminal')?.hidden===false)){
      result.panel_restored_open=true;await trig();
      await page.waitForFunction(()=>document.getElementById('nx-terminal')?.hidden!==false,null,{timeout:10000}).catch(()=>{});
      await page.waitForTimeout(1000);
    }
    result.steps.A_first=await step('A_first',trig,{expectNew:true,marker:true,bindNewTab:true});
    result.steps.C_fold=await step('C_fold',trig,{expectNew:false,marker:false});
    result.steps.D_reopen=await step('D_reopen',trig,{expectNew:false,marker:true,same:result.steps.A_first});
    const plus=page.getByRole('button',{name:'Nové okno terminálu'});
    // The new window button lives in the open panel; reopen it if the previous step left it closed.
    if(await page.evaluate(()=>document.getElementById('nx-terminal')?.hidden!==false)){await trig();await page.waitForTimeout(1500);}
    result.steps.B_new_window=await step('B_new_window',()=>plus.click(),{expectNew:true,marker:true,immediate:true,bindNewTab:true});
    // Tokens are removed only after every comparison (same_as_first is set inside the step).
    for(const k of Object.keys(result.steps)){const r=result.steps[k];delete r.frame_token;delete r.channel_id;if(r.settled){delete r.settled.frame_token;}if(r.after){delete r.after.frame_token;}}
    const keys=['A_first','D_reopen','B_new_window'];
    const ok=keys.every(k=>result.steps[k].class==='ok');
    result.verdict=ok?'pass':'fail:'+keys.map(k=>k+'='+result.steps[k].class).join(',');
    // Deciding signal (architect, 9. 12.): content bytes arrived and the canvas has no pixels -> H3;
    // only a title or a few bytes arrived and content follows only after a frame sent at reopen -> lead of Codex.
    const A=result.steps.A_first,D=result.steps.D_reopen;
    result.branch=(A.class==='data_not_painted')?'H3_not_painted':
      ((A.class==='data_without_screen_lines'||A.class==='painted_not_visible')&&D.channel&&A.channel&&D.channel.in_bytes>A.channel.in_bytes&&D.channel.out_frames>A.channel.out_frames)?'codex_waiting_for_answers':
      (A.class==='ok'?'first_display_ok':'undecided');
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
module.exports={inkOfPng,cockpitWire,frameProbe,classify,promptVisible};
