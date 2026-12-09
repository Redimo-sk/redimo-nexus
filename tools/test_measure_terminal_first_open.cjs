// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Self-test of measure_terminal_first_open.cjs without a live console:
// 1. inkOfPng counts exactly the pixels of a known box in a Chrome screenshot;
// 2. cockpitWire keeps only ids, sizes and byte counts of the Cockpit protocol;
// 4. with NEXUS_COCKPIT_SYSTEM_DIR (Ubuntu cockpit-system 314-1): frameProbe finds the xterm instance of
//    Cockpit's Terminal and counts its non-empty lines and painted pixels (numbers only).
// 3. a websocket opened inside a cross-origin iframe (site isolation, as the terminal on its own port)
//    reaches page.on('websocket'), and the PTY channel open, ready, first data and input bytes are seen.
// 5. classify as a pure function on synthetic records: ok for A, B (immediate) and D, exact marker
//    bytes, identity change of D, missing focus; frameProbe in a viewport scrolled into the history.
'use strict';
const assert=require('node:assert/strict'),http=require('node:http'),crypto=require('node:crypto');
const {chromium}=require('playwright');
const {inkOfPng,cockpitWire,frameProbe,classify,promptVisible}=require('./measure_terminal_first_open.cjs');
const fs=require('node:fs'),path=require('node:path'),zlib=require('node:zlib');

function wsServer(server,onOpen){
  server.on('upgrade',(req,sock)=>{
    const key=req.headers['sec-websocket-key'];
    const accept=crypto.createHash('sha1').update(key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    sock.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: '+accept+'\r\n\r\n');
    const send=t=>{const b=Buffer.from(t);const h=b.length<126?Buffer.from([0x81,b.length]):Buffer.from([0x81,126,b.length>>8,b.length&255]);sock.write(Buffer.concat([h,b]));};
    let buf=Buffer.alloc(0);
    sock.on('data',d=>{buf=Buffer.concat([buf,d]);
      while(buf.length>=2){let len=buf[1]&127,off=2;if(len===126){len=buf.readUInt16BE(2);off=4;}
        if(buf.length<off+4+len)break;const mask=buf.subarray(off,off+4),body=Buffer.from(buf.subarray(off+4,off+4+len));
        for(let i=0;i<body.length;i++)body[i]^=mask[i&3];buf=buf.subarray(off+4+len);onOpen.message?.(body.toString(),send);}});
    onOpen(send);
  });
}

async function cockpitProbe(b){
  const pkg=process.env.NEXUS_COCKPIT_SYSTEM_DIR;if(!pkg)return 'skipped (no NEXUS_COCKPIT_SYSTEM_DIR)';
  const line=fs.readFileSync(path.join(__dirname,'check_terminal_grid.cjs'),'utf8').split(String.fromCharCode(10)).find(l=>l.startsWith('const wire='));
  const wire=new Function(line+';return wire;')();
  const owner='http://localhost:33741',term='http://127.0.0.1:33742',account='/cockpit+nx0123456789abcdef/@localhost/system/terminal.html';
  const c=await b.newContext({viewport:{width:1000,height:700}}),p=await c.newPage();
  await c.route('**/*',async r=>{
    const u=new URL(r.request().url()),send=(body,ct='text/html')=>r.fulfill({body,contentType:ct});
    if(u.origin===owner)return send('<iframe src="'+term+account+'" style="position:fixed;left:0;top:0;width:800px;height:600px;border:0"></iframe>');
    if(u.origin===term){
      if(u.pathname===account)return send(fs.readFileSync(path.join(pkg,'terminal.html'),'utf8'));
      if(u.pathname.endsWith('/terminal.css')||u.pathname.endsWith('/terminal.js'))return send(zlib.gunzipSync(fs.readFileSync(path.join(pkg,path.basename(u.pathname)+'.gz'))),u.pathname.endsWith('.css')?'text/css':'text/javascript');
      if(u.pathname.endsWith('/cockpit.js'))return send(wire,'text/javascript');
      if(u.pathname.endsWith('/po.js'))return send('','text/javascript');
    }
    return r.abort();
  });
  await p.goto(owner);
  const f=p.frames().find(x=>x.url().startsWith(term));
  await f.waitForFunction(()=>typeof window.printTest==='function'&&document.querySelector('#the-terminal .xterm'),null,{timeout:15000});
  const empty=await f.evaluate(frameProbe);
  const CR=String.fromCharCode(13),LF=String.fromCharCode(10);
  await f.evaluate(([cr,lf])=>{for(let i=0;i<3;i++)window.printTest('line '+i+cr+lf);},[CR,LF]);
  await p.waitForTimeout(600);
  const full=await f.evaluate(frameProbe);
  // Cursor line flags: a prompt, then the marker typed after it.
  await f.evaluate(s=>window.printTest(s),'owner@nexus:~$ ');
  await p.waitForTimeout(300);
  const prompt=await f.evaluate(frameProbe,'nxqa');
  await f.evaluate(s=>window.printTest(s),'nxqa');
  await p.waitForTimeout(300);
  const typed=await f.evaluate(frameProbe,'nxqa');
  assert.deepEqual([prompt.cursor.on_screen,prompt.cursor.prompt,prompt.cursor.marker,prompt.cursor.row_in_view],[true,true,false,true],JSON.stringify(prompt.cursor));
  assert.deepEqual([typed.cursor.marker,typed.cursor.marker_after_prompt],[true,true],JSON.stringify(typed.cursor));
  assert.ok(typed.cursor.row.h>0&&typed.cursor.row.y>=0);
  // Viewport scrolled into the history: the prompt at the bottom is no current prompt on screen.
  await f.evaluate(([cr,lf])=>{let s=cr+lf;for(let i=0;i<60;i++)s+='hist '+i+cr+lf;window.printTest(s+'owner@nexus:~$ ');},[CR,LF]);
  await p.waitForTimeout(600);
  const atBottom=await f.evaluate(frameProbe,'nxqa');
  const up=await f.evaluate(scrollTerm,-20);
  await p.waitForTimeout(300);
  const away=await f.evaluate(frameProbe,'nxqa');
  const down=await f.evaluate(scrollTerm,0);
  await p.waitForTimeout(300);
  const back=await f.evaluate(frameProbe,'nxqa');
  assert.ok(up.found&&up.viewportY<up.baseY&&down.viewportY===down.baseY,JSON.stringify([up,down]));
  assert.deepEqual([atBottom.cursor.on_screen,atBottom.cursor.prompt],[true,true],JSON.stringify(atBottom.cursor));
  assert.deepEqual([away.cursor.on_screen,away.cursor.prompt,away.cursor.marker,away.cursor.marker_after_prompt,away.cursor.row_in_view,'row' in away.cursor],[false,false,false,false,false,false],JSON.stringify(away.cursor));
  assert.deepEqual([back.cursor.on_screen,back.cursor.prompt,back.cursor.row_in_view],[true,true,true],JSON.stringify(back.cursor));
  assert.equal(back.cursor.row.y,atBottom.cursor.row.y,'row rectangle from the visible index');
  // Everything scrolled into the history: no visible line and no glyph, although the layer is opaque.
  await f.evaluate(([cr,lf])=>{let s='';for(let i=0;i<120;i++)s+=cr+lf;window.printTest(s);},[CR,LF]);
  await p.waitForTimeout(600);
  const scrolled=await f.evaluate(frameProbe,'nxqa');
  assert.deepEqual([scrolled.nonempty_lines,scrolled.history_lines>=4,scrolled.painted_px],[0,true,0],JSON.stringify({l:scrolled.nonempty_lines,h:scrolled.history_lines,p:scrolled.painted_px}));
  await c.close();
  assert.equal(empty.xterm_instance,true,'xterm instance found');assert.equal(empty.nonempty_lines,0);assert.equal(empty.painted_px,0,'background is no glyph');
  assert.equal(full.nonempty_lines,3);assert.equal(full.cursor.prompt,false);assert.ok(full.painted_px>0,'painted');assert.equal(full.frame_token,empty.frame_token);
  return 'xterm instance found, 0 then 3 visible lines, glyph pixels 0 then '+(full.painted_px>0?'>0':'0')+', history only: 0 visible lines and 0 glyph pixels, scrolled viewport: cursor flags false, back at bottom: true';
}
// Runs in the terminal frame: the same xterm lookup as frameProbe, then scrollLines(n) or, for 0,
// scrollToBottom. Returns only buffer positions.
function scrollTerm(n){
  let term=null;
  for(const el of [document.getElementById('the-terminal'),...document.querySelectorAll('#the-terminal *')].slice(0,60)){
    const k=el&&Object.keys(el).find(x=>x.startsWith('__reactFiber$'));if(!k)continue;
    for(let f=el[k];f&&!term;f=f.return){const t=f.stateNode&&f.stateNode.terminal;if(t&&t.buffer&&t.buffer.active)term=t;}
    if(term)break;
  }
  if(!term)return {found:false};
  if(n)term.scrollLines(n);else term.scrollToBottom();
  const b=term.buffer.active;return {found:true,viewportY:b.viewportY,baseY:b.baseY};
}
// classify on synthetic records (flags and numbers only).
function classifyCases(){
  const M='abc';
  const cur=(o)=>Object.assign({on_screen:true,row_in_view:true,prompt:true,marker:false,marker_after_prompt:false},o);
  const view=(o)=>Object.assign({frame:true,nonempty_lines:3,painted_px:500,screen_ink_px:5000,row_ink_px:300,page_focus:'terminal_frame',frame_focus:'xterm',cursor:cur()},o);
  // After typing: "bash-5.2$ abc" -> ends with a letter, marker after the prompt.
  const typed=(o)=>view(Object.assign({row_ink_px:420,cursor:cur({prompt:false,marker:true,marker_after_prompt:true})},o));
  const mk=(o)=>Object.assign({input_bytes:3,row_ink_before:300,row_ink_after:420,row_visible:true,in_prompt_line:true},o);
  const A={name:'A_first',tab_bound:true,new_pty_channels:1,channel:{in_bytes:120},frame_token:'f1',channel_id:'4',settled:view(),after:typed(),marker:mk()};
  const B={name:'B_new_window',tab_bound:true,new_pty_channels:1,channel:{in_bytes:90},frame_token:'f2',channel_id:'6',
    settled:view({nonempty_lines:0,painted_px:0,screen_ink_px:0,row_ink_px:0,cursor:cur({prompt:false,nonempty:false})}),after:typed(),marker:mk({row_ink_before:0})};
  const D={name:'D_reopen',tab_bound:true,new_pty_channels:0,channel:{in_bytes:200},frame_token:'f1',channel_id:'4',settled:view(),after:typed(),marker:mk()};
  const k=(r,opt)=>classify(r,Object.assign({marker:M},opt));
  const with_=(r,o)=>Object.assign({},r,o);
  const got={
    A:k(A,{expectNew:true}),B:k(B,{expectNew:true,immediate:true}),D:k(D,{same:A}),
    B_not_immediate:k(B,{expectNew:true}),
    A_marker_short:k(with_(A,{marker:mk({input_bytes:2})}),{expectNew:true}),
    A_marker_long:k(with_(A,{marker:mk({input_bytes:4})}),{expectNew:true}),
    A_no_input:k(with_(A,{marker:mk({input_bytes:0})}),{expectNew:true}),
    D_channel:k(with_(D,{channel_id:'5'}),{same:A}),D_frame:k(with_(D,{frame_token:'f9'}),{same:A}),D_new_pty:k(with_(D,{new_pty_channels:1}),{same:A}),
    A_page_focus:k(with_(A,{after:typed({page_focus:'body'})}),{expectNew:true}),
    D_xterm_focus:k(with_(D,{after:typed({frame_focus:'textarea'})}),{same:A}),
    A_scrolled_before:k(with_(A,{settled:view({cursor:cur({on_screen:false,row_in_view:false,prompt:false})})}),{expectNew:true}),
    A_marker_not_after_prompt:k(with_(A,{after:typed({cursor:cur({prompt:false,marker:true,marker_after_prompt:false})})}),{expectNew:true}),
  };
  assert.deepEqual(got,{A:'ok',B:'ok',D:'ok',B_not_immediate:'prompt_not_visible',A_marker_short:'input_not_exact',A_marker_long:'input_not_exact',
    A_no_input:'input_not_received',D_channel:'identity_changed',D_frame:'identity_changed',D_new_pty:'identity_changed',
    A_page_focus:'focus_missing',D_xterm_focus:'focus_missing',A_scrolled_before:'prompt_not_visible',A_marker_not_after_prompt:'marker_not_in_prompt_line'});
  assert.deepEqual([promptVisible(B.settled),promptVisible(A.settled)],[false,true]);
  return Object.keys(got).length;
}
async function main(){
  // 5. classify as a pure function
  const classified=classifyCases();
  // 2. protocol parsing
  const w=cockpitWire();const fake={handlers:{},on(k,f){this.handlers[k]=f;}};w.attach(fake);
  fake.handlers.framesent({payload:'\n'+JSON.stringify({command:'open',channel:'4',payload:'stream',pty:true,spawn:['/bin/bash']})});
  fake.handlers.framereceived({payload:'\n'+JSON.stringify({command:'ready',channel:'4'})});
  fake.handlers.framereceived({payload:'4\nsecret-looking-output'});
  fake.handlers.framesent({payload:'4\nab'});
  fake.handlers.framesent({payload:'4\n'+String.fromCharCode(27)+'[?1;2c'});
  fake.handlers.framesent({payload:'\n'+JSON.stringify({command:'options',channel:'4',window:{rows:29,cols:97}})});
  fake.handlers.framereceived({payload:'9\nnot a pty channel'});
  const c=w.st.channels.get('4');
  assert.equal(c.pty,true);assert.ok(c.openAt&&c.readyAt&&c.firstDataAt);
  assert.equal(c.inBytes,21);assert.equal(c.outBytes,9);assert.equal(c.inFrames,1);assert.equal(c.outFrames,2);assert.deepEqual(c.outSizes,[2,7]);assert.equal(c.outInputBytes,2);assert.equal(c.outInputFrames,1);assert.equal(c.outCtrlFrames,1);assert.equal(c.outCtrlBytes,7);assert.ok(c.firstOutAt);assert.deepEqual(c.sizes.map(z=>[z.rows,z.cols]),[[29,97]]);
  assert.ok(!JSON.stringify([...w.st.channels.values()]).includes('secret'),'no content kept');

  // servers: owner on localhost, terminal on 127.0.0.1 (different site -> out-of-process frame)
  const term=http.createServer((q,r)=>{r.setHeader('content-type','text/html');r.end(
    '<script>const NL=String.fromCharCode(10),s=new WebSocket("ws://127.0.0.1:"+location.port+"/socket");s.onopen=()=>s.send(NL+JSON.stringify({command:"open",channel:"7",payload:"stream",pty:true}));'+
    's.onmessage=e=>{if(e.data.startsWith("7"+NL))document.title="got";};window.typeIn=t=>s.send("7"+NL+t);</script>');});
  wsServer(term,Object.assign(send=>{setTimeout(()=>{send('\n'+JSON.stringify({command:'ready',channel:'7'}));send('7\nprompt$ ');},50);},{}));
  await new Promise(r=>term.listen(0,'127.0.0.1',r));
  const tp=term.address().port;
  const owner=http.createServer((q,r)=>{r.setHeader('content-type','text/html');r.end(
    '<div id="box" style="position:fixed;left:10px;top:10px;width:50px;height:20px;background:#102030"></div><iframe src="http://127.0.0.1:'+tp+'/" style="position:fixed;top:100px;left:0;width:300px;height:100px;border:0"></iframe>');});
  await new Promise(r=>owner.listen(0,'localhost',r));
  const op=owner.address().port;
  const b=await chromium.launch({channel:'chrome'});
  try{
    const p=await (await b.newContext({viewport:{width:400,height:300},deviceScaleFactor:1})).newPage();
    const wire=cockpitWire();let sockets=0;p.on('websocket',ws=>{sockets++;wire.attach(ws);});
    await p.goto('http://localhost:'+op+'/');
    // 1. PNG ink: 50x20 box on a white page
    const ink=inkOfPng(await p.screenshot({clip:{x:0,y:0,width:80,height:40},type:'png'}));
    assert.equal(ink.width,80);assert.equal(ink.height,40);assert.equal(ink.ink,1000);
    // 3. websocket of the cross-origin frame
    const f=p.frames().find(x=>x.url().startsWith('http://127.0.0.1:'+tp));assert.ok(f,'frame');
    await f.waitForFunction(()=>document.title==='got',null,{timeout:5000});
    await f.evaluate(()=>window.typeIn('nxqa'));
    await p.waitForTimeout(200);
    assert.equal(sockets,1,'websocket of the cross-origin frame reaches the page');
    const ch=wire.st.channels.get('7');
    assert.ok(ch&&ch.pty&&ch.openAt&&ch.readyAt&&ch.firstDataAt,'open/ready/data seen');
    assert.equal(ch.inBytes,8);assert.equal(ch.outBytes,4);
    const cockpit=await cockpitProbe(b);
    console.log('PASS measure_terminal_first_open self-test: classify '+classified+' synthetic cases; Cockpit 314 probe: '+cockpit+'; PNG ink exact (1000 px), Cockpit protocol keeps only ids/sizes/byte counts, websocket of a cross-origin frame observed (open, ready, first data 8 B, input 4 B)');
  }finally{await b.close();owner.close();term.close();}
}
main().catch(e=>{console.error('FAIL',e.message);process.exit(1);});
