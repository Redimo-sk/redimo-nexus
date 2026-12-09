// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Self-test of measure_terminal_first_open.cjs without a live console:
// 1. inkOfPng counts exactly the pixels of a known box in a Chrome screenshot;
// 2. cockpitWire keeps only ids, sizes and byte counts of the Cockpit protocol;
// 4. with NEXUS_COCKPIT_SYSTEM_DIR (Ubuntu cockpit-system 314-1): frameProbe finds the xterm instance of
//    Cockpit's Terminal and counts its non-empty lines and painted pixels (numbers only).
// 3. a websocket opened inside a cross-origin iframe (site isolation, as the terminal on its own port)
//    reaches page.on('websocket'), and the PTY channel open, ready, first data and input bytes are seen.
'use strict';
const assert=require('node:assert/strict'),http=require('node:http'),crypto=require('node:crypto');
const {chromium}=require('playwright');
const {inkOfPng,cockpitWire,frameProbe}=require('./measure_terminal_first_open.cjs');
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
  // Everything scrolled into the history: no visible line and no glyph, although the layer is opaque.
  await f.evaluate(([cr,lf])=>{let s='';for(let i=0;i<120;i++)s+=cr+lf;window.printTest(s);},[CR,LF]);
  await p.waitForTimeout(600);
  const scrolled=await f.evaluate(frameProbe,'nxqa');
  assert.deepEqual([scrolled.nonempty_lines,scrolled.history_lines>=4,scrolled.painted_px],[0,true,0],JSON.stringify({l:scrolled.nonempty_lines,h:scrolled.history_lines,p:scrolled.painted_px}));
  await c.close();
  assert.equal(empty.xterm_instance,true,'xterm instance found');assert.equal(empty.nonempty_lines,0);assert.equal(empty.painted_px,0,'background is no glyph');
  assert.equal(full.nonempty_lines,3);assert.equal(full.cursor.prompt,false);assert.ok(full.painted_px>0,'painted');assert.equal(full.frame_token,empty.frame_token);
  return 'xterm instance found, 0 then 3 visible lines, glyph pixels 0 then '+(full.painted_px>0?'>0':'0')+', history only: 0 visible lines and 0 glyph pixels';
}
async function main(){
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
    console.log('PASS measure_terminal_first_open self-test: Cockpit 314 probe: '+cockpit+'; PNG ink exact (1000 px), Cockpit protocol keeps only ids/sizes/byte counts, websocket of a cross-origin frame observed (open, ready, first data 8 B, input 4 B)');
  }finally{await b.close();owner.close();term.close();}
}
main().catch(e=>{console.error('FAIL',e.message);process.exit(1);});
