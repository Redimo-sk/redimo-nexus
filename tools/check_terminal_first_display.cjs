// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Regression (9. 12. 2026): the first terminal of a window stayed empty until the panel was folded
// and opened again. Uses the unpacked Ubuntu cockpit-system 314-1 systemd directory
// (NEXUS_COCKPIT_SYSTEM_DIR). Checks on the real Cockpit Terminal component:
//   prompt  - a painted prompt sends nexus-terminal-ready and no resize nudge; the first input
//             reaches the PTY as typed, and a new window (+) opened next to it reports ready too;
//   unsized - a prompt that arrived while the box had no size is painted and reported ready;
//   waits   - a tmux that draws only after a size change gets one row less and back, then ready;
//   never   - with no screen at all the console gets nexus-terminal-not-ready after 15 s;
//   h3      - the prompt arrived but its glyphs were not painted (a missed refresh): the cell is
//             measured again and repainted, then ready; a mutant without the repaint is caught;
//   history - lines only in the scrollback (viewportY > 0) and an empty visible screen count as
//             empty, so tmux gets the one-row nudge (review of 29ad88a7: the whole buffer was counted);
// and a mutant without the watcher is caught in the waits case.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),zlib=require('node:zlib');
const {chromium}=require('playwright');
const pkg=process.env.NEXUS_COCKPIT_SYSTEM_DIR;
if(!pkg)throw Error('Set NEXUS_COCKPIT_SYSTEM_DIR to unpacked Ubuntu cockpit-system 314-1 systemd directory.');
const root=path.resolve(__dirname,'../foundation');
const script=fs.readFileSync(path.join(root,'terminal-appearance.js'),'utf8');
const style=fs.readFileSync(path.join(root,'terminal-appearance.css'),'utf8');
const owner='http://localhost:33731',term='http://127.0.0.1:33732';
const account='/cockpit+nx0123456789abcdef/@localhost/system/terminal.html';
const CRLF=String.fromCharCode(13,10);
// The stub channel records window controls; once armed it "redraws" (prints a prompt) after the
// first size change, like tmux after SIGWINCH.
const wire='window.cockpit={gettext:(a,b)=>b||a,translate(){},user:async()=>({name:"demo",home:"/tmp",shell:"/bin/sh"}),dbus:()=>({call:async()=>[{v:"test"}],close(){},addEventListener(){}}),channel(){return {valid:true,addEventListener(k,f){if(k==="message")window.printTest=s=>f({},s)},removeEventListener(){},control(o){if(!o.window)return;(window.sizes=window.sizes||[]).push(o.window);if(window.armed&&!window.drawn&&window.base&&o.window.rows!==window.base.rows){window.drawn=true;setTimeout(()=>window.printTest("owner@nexus:~$ "),20)}},close(){},send(d){window.sent=(window.sent||"")+d}}}}';
const panel='<style>#p{position:fixed;top:0;height:600px;width:800px;left:0}#p[data-closed]{left:100%;visibility:hidden}#p iframe{width:100%;height:100%;border:0;display:block}</style>';
async function run(browser,source,mode){
 const c=await browser.newContext({viewport:{width:1000,height:700}}),p=await c.newPage();
 try{
  await c.route('**/*',async r=>{
   const u=new URL(r.request().url()),send=(body,ct='text/html')=>r.fulfill({body,contentType:ct});
   if(u.origin===owner)return send(panel+'<script>window.got=[];addEventListener("message",e=>{if(typeof e.data?.type==="string"&&e.data.type.startsWith("nexus-terminal-"))got.push({type:e.data.type,at:Math.round(performance.now()),frame:[...document.querySelectorAll("iframe")].findIndex(x=>x.contentWindow===e.source)})})</script><div id="p"'+(mode==='unsized'?' data-closed':'')+'><iframe src="'+term+account+'"></iframe></div>');
   if(u.origin===term){
    if(u.pathname===account)return send(fs.readFileSync(path.join(pkg,'terminal.html'),'utf8').replace('</head>',
      (mode==='unsized'?'<style id="nx-unsized">#the-terminal{display:none}</style>':'')+'<meta name="nexus-parent-origin" content="'+owner+'"><link rel="stylesheet" href="/appearance.css"><script defer src="/appearance.js"></script></head>'));
    if(u.pathname.endsWith('/terminal.css')||u.pathname.endsWith('/terminal.js'))return send(zlib.gunzipSync(fs.readFileSync(path.join(pkg,path.basename(u.pathname)+'.gz'))),u.pathname.endsWith('.css')?'text/css':'text/javascript');
    if(u.pathname.endsWith('/cockpit.js'))return send(wire,'text/javascript');
    if(u.pathname.endsWith('/po.js'))return send('','text/javascript');
    if(u.pathname==='/appearance.js')return send(source,'text/javascript');
    if(u.pathname==='/appearance.css')return send(style,'text/css');
   }
   return r.abort();
  });
  await p.goto(owner);
  const f=p.frames().find(x=>x.url().startsWith(term));assert.ok(f);
  await f.waitForFunction(()=>typeof window.printTest==='function'&&document.querySelector('#the-terminal .xterm'),null,{timeout:15000});
  const t0=await p.evaluate(()=>performance.now());
  if(mode==='prompt'){await p.waitForTimeout(400);await f.evaluate(s=>window.printTest(s),'welcome'+CRLF+'owner@nexus:~$ ');}
  if(mode==='unsized'){
   await p.waitForTimeout(300);
   await f.evaluate(()=>document.getElementById('nx-unsized').remove());
   await f.evaluate(s=>window.printTest(s),'welcome'+CRLF+'owner@nexus:~$ ');
   await p.waitForTimeout(400);
   await p.evaluate(()=>document.getElementById('p').removeAttribute('data-closed'));
  }
  if(mode==='h3'){
   // Glyph drawing on the text layer is suppressed while the prompt is written and allowed again
   // afterwards; xterm itself does not paint again, so only a repaint shows the prompt.
   await f.evaluate(()=>{
    window.blockGlyphs=true;
    for(const name of ['drawImage','fillText']){
     const own=CanvasRenderingContext2D.prototype[name];
     CanvasRenderingContext2D.prototype[name]=function(...a){if(window.blockGlyphs&&this.canvas.classList.contains('xterm-text-layer'))return;return own.apply(this,a);};
    }
   });
   await p.waitForTimeout(300);
   await f.evaluate(s=>window.printTest(s),'welcome'+CRLF+'owner@nexus:~$ ');
   await p.waitForTimeout(500);
   await f.evaluate(()=>{window.blockGlyphs=false;});
  }
  if(mode==='history'){
   // Content scrolled into the history and nothing on the visible rows, as after a delayed resize.
   // The stub is armed in the same step, so the redraw can only come from a size change after it.
   await p.waitForTimeout(600);
   await f.evaluate(([crlf])=>{
    window.base=(window.sizes||[]).at(-1)||{rows:-1};window.armed=true;
    let s='';for(let i=0;i<60;i++)s+='old '+i+crlf;for(let i=0;i<120;i++)s+=crlf;window.printTest(s);
   },[CRLF]);
  }
  if(mode==='waits'){await p.waitForTimeout(800);await f.evaluate(()=>{window.base=(window.sizes||[]).at(-1)||{rows:-1};window.armed=true;});}
  await p.waitForTimeout(mode==='never'?17000:(mode==='waits'||mode==='history'||mode==='h3')?5000:2500);
  let input=null,second=null;
  if(mode==='prompt'){
   // First input: the console focuses the frame; the keys must reach the PTY exactly.
   await f.focus('.xterm-helper-textarea');
   await p.keyboard.type('nxqa',{delay:30});
   await p.waitForTimeout(300);
   input=await f.evaluate(()=>window.sent||'');
   // New window (+): a second terminal frame in the same panel, as the console opens it.
   await p.evaluate(src=>{const n=document.createElement('iframe');n.src=src;n.style.cssText='position:fixed;left:0;top:0;width:800px;height:600px;border:0';document.getElementById('p').append(n);},term+account);
   await p.waitForFunction(()=>document.querySelectorAll('iframe').length===2);
   const frames=await p.$$('iframe'),g=await frames[1].contentFrame();
   await g.waitForFunction(()=>typeof window.printTest==='function'&&document.querySelector('#the-terminal .xterm'),null,{timeout:15000});
   await p.waitForTimeout(300);
   await g.evaluate(s=>window.printTest(s),'owner@nexus:~$ ');
   await p.waitForTimeout(1500);
   second=await p.evaluate(()=>window.got.filter(m=>m.frame===1&&m.type.includes("ready")).map(m=>m.type));
  }
  const got=await p.evaluate(()=>window.got);
  const sizes=await f.evaluate(()=>window.sizes||[]);
  const drawn=await f.evaluate(()=>Boolean(window.drawn));
  // Counts only: painted pixels of the text layer and the viewport position, for failure messages.
  const screen=await f.evaluate(()=>{
   const layer=document.querySelector('#the-terminal canvas.xterm-text-layer');let ink=0;
   if(layer&&layer.width){const d=layer.getContext('2d').getImageData(0,0,layer.width,layer.height).data;for(let i=3;i<d.length;i+=4)if(d[i])ink++;}
   return {ink,layers:[...document.querySelectorAll('#the-terminal canvas')].map(c=>c.className)};
  });
  const ready=got.find(m=>m.type==='nexus-terminal-ready'),late=got.find(m=>m.type==='nexus-terminal-not-ready');
  const rows=sizes.map(s=>s.rows),shrinks=rows.filter((r,i)=>i>0&&r===rows[i-1]-1).length;
  return {input,second,screen,ready:ready?Math.round(ready.at-t0):null,notReady:late?Math.round(late.at-t0):null,shrinks,drawn,last:sizes.at(-1)||null,count:got.length};
 }finally{await c.close();}
}
(async()=>{
 const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||'chrome',headless:true});
 try{
  const prompt=await run(browser,script,'prompt');
  assert.ok(prompt.ready!==null&&prompt.notReady===null&&prompt.shrinks===0,'prompt: '+JSON.stringify(prompt));
  assert.equal(prompt.input,'nxqa','first input reaches the PTY');
  assert.deepEqual(prompt.second,['nexus-terminal-ready'],'new window reports ready once');
  const unsized=await run(browser,script,'unsized');
  assert.ok(unsized.ready!==null&&unsized.notReady===null,'unsized: '+JSON.stringify(unsized));
  const waits=await run(browser,script,'waits');
  assert.ok(waits.drawn&&waits.shrinks>=1&&waits.ready!==null&&waits.notReady===null,'waits: '+JSON.stringify(waits));
  assert.ok(waits.last&&waits.last.rows>2,'waits: the original size is restored');
  const never=await run(browser,script,'never');
  assert.ok(never.ready===null&&never.notReady!==null&&never.notReady>=14500&&never.shrinks===2,'never: '+JSON.stringify(never));
  const h3=await run(browser,script,'h3');
  assert.ok(h3.ready!==null&&h3.ready>=1100&&h3.notReady===null&&h3.shrinks===0,'h3: '+JSON.stringify(h3));
  const repaintCall='        if (shown && elapsed >= REPAINT_AFTER && !repainted) { repainted = true; repaint(view); }';
  assert.equal(script.split(repaintCall).length,2,'repaint anchor');
  const noRepaint=await run(browser,script.replace(repaintCall,''),'h3');
  assert.ok(noRepaint.ready===null,'mutant without the repaint must be caught: '+JSON.stringify(noRepaint));
  const history=await run(browser,script,'history');
  assert.ok(history.drawn&&history.shrinks>=1&&history.ready!==null&&history.notReady===null,'history: '+JSON.stringify(history));
  const call='    watchFirstDisplay();\n';
  assert.equal(script.split(call).length,2,'mutant anchor');
  const mutant=await run(browser,script.replace(call,''),'waits');
  assert.ok(!mutant.drawn&&mutant.ready===null,'mutant without the watcher must be caught: '+JSON.stringify(mutant));
  // The first candidate (29ad88a7) counted the whole buffer, history included: it must fail here.
  const prior=process.env.NEXUS_FIRST_DISPLAY_PRIOR;
  let priorNote='';
  if(prior){
   const old=await run(browser,fs.readFileSync(prior,'utf8'),'history');
   // Its screen stays empty (no redraw); it even reports ready, as its pixel test took the painted
   // cell background for text.
   assert.ok(!old.drawn,'the whole-buffer candidate must be caught: '+JSON.stringify(old));
   priorNote=', whole-buffer candidate caught (no redraw'+(old.ready!==null?', false ready '+old.ready+' ms':'')+')';
  }
  console.log('PASS Chrome '+browser.version()+': missed paint -> repaint and ready '+h3.ready+' ms, mutant without repaint caught; history only -> nudge and ready '+history.ready+' ms'+priorNote+'; ready after prompt '+prompt.ready+' ms (first input exact, new window ready), after unsized start '+unsized.ready+' ms, after one-row nudge '+waits.ready+' ms; not-ready after '+never.notReady+' ms with 2 nudges; mutant caught.');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
