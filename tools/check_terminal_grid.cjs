// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Regression: the terminal panel was blank until a side panel was folded. Cockpit sizes the PTY
// only on a window resize event; a terminal that starts while its box has no size keeps a stale
// grid. Uses the unpacked Ubuntu cockpit-system 314-1 systemd directory (NEXUS_COCKPIT_SYSTEM_DIR).
// Checks: the grid is sent and fits the box once the panel opens, reopening an open terminal does
// not resize the PTY, and a mutant without the fix is caught.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),zlib=require('node:zlib');
const {chromium}=require('playwright');
const pkg=process.env.NEXUS_COCKPIT_SYSTEM_DIR;
if(!pkg)throw Error('Set NEXUS_COCKPIT_SYSTEM_DIR to unpacked Ubuntu cockpit-system 314-1 systemd directory.');
const root=path.resolve(__dirname,'../foundation');
const script=fs.readFileSync(path.join(root,'terminal-appearance.js'),'utf8');
const style=fs.readFileSync(path.join(root,'terminal-appearance.css'),'utf8');
const owner='http://localhost:33721',term='http://127.0.0.1:33722';
const account='/cockpit+nx0123456789abcdef/@localhost/system/terminal.html';
const wire='window.cockpit={gettext:(a,b)=>b||a,translate(){},user:async()=>({name:"demo",home:"/tmp",shell:"/bin/sh"}),dbus:()=>({call:async()=>[{v:"test"}],close(){}}),channel(){return {valid:true,addEventListener(k,f){if(k==="message")window.printTest=s=>f({},s)},removeEventListener(){},control(o){if(o.window)(window.sizes=window.sizes||[]).push(o.window)},close(){},send(){}}}}';
// The console keeps a closed panel off screen with the same width (first-chat.css).
const panel='<style>#p{position:fixed;top:0;height:600px;width:800px;left:0}#p[data-closed]{left:100%;visibility:hidden}#p iframe{width:100%;height:100%;border:0;display:block}</style>';
async function run(browser,source){
 const c=await browser.newContext({viewport:{width:1000,height:700}}),p=await c.newPage();
 try{
  await c.route('**/*',async r=>{
   const u=new URL(r.request().url()),send=(body,ct='text/html')=>r.fulfill({body,contentType:ct});
   if(u.origin===owner)return send(panel+'<div id="p" data-closed><iframe src="'+term+account+'"></iframe></div>');
   if(u.origin===term){
    // The box has no size while Cockpit starts, as in a panel that is still being laid out.
    if(u.pathname===account)return send(fs.readFileSync(path.join(pkg,'terminal.html'),'utf8').replace('</head>',
      '<style id="nx-unsized">#the-terminal{display:none}</style><meta name="nexus-parent-origin" content="'+owner+'"><link rel="stylesheet" href="/appearance.css"><script defer src="/appearance.js"></script></head>'));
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
  await f.waitForFunction(()=>typeof window.printTest==='function' && document.querySelector('#the-terminal .xterm'),null,{timeout:15000});
  await p.waitForTimeout(300);
  // Layout settles while the panel is still closed: no window resize reaches the terminal page.
  await f.evaluate(()=>document.getElementById('nx-unsized').remove());
  await f.evaluate(()=>window.printTest('To run a command as administrator, use sudo.\r\nowner@nexus:~$ '));
  await p.waitForTimeout(400);
  await p.evaluate(()=>document.getElementById('p').removeAttribute('data-closed'));
  await p.waitForTimeout(600);
  const opened=await f.evaluate(()=>{
   const box=document.getElementById('the-terminal'),screen=box.querySelector('.xterm-screen').getBoundingClientRect();
   return {sizes:window.sizes||[],box:{w:box.clientWidth,h:box.clientHeight},screen:{w:screen.width,h:screen.height}};
  });
  const last=opened.sizes.at(-1);
  const fits=Boolean(last) && last.rows>0 && last.cols>0 && opened.screen.h>0 && opened.screen.h<=opened.box.h+1 && opened.screen.w<=opened.box.w+1;
  // Reopening must not resize the running PTY.
  const before=opened.sizes.length;
  await p.evaluate(()=>document.getElementById('p').setAttribute('data-closed',''));
  await p.waitForTimeout(300);
  await p.evaluate(()=>document.getElementById('p').removeAttribute('data-closed'));
  await p.waitForTimeout(600);
  const after=await f.evaluate(()=>(window.sizes||[]).length);
  return {fits,last,reopenResized:after!==before,opened};
 }finally{await c.close();}
}
(async()=>{
 const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||'chrome',headless:true});
 try{
  const good=await run(browser,script);
  assert.ok(good.fits,'the PTY grid must be sent and fit the box once the panel opens: '+JSON.stringify(good.opened));
  assert.equal(good.reopenResized,false,'reopening the panel must not resize the running PTY');
  const call='    keepGridMeasured();\n';
  assert.equal(script.split(call).length,2,'mutant anchor');
  const mutant=await run(browser,script.replace(call,''));
  assert.equal(mutant.fits,false,'mutant without the grid fix must be caught');
  console.log('PASS Chrome '+browser.version()+': grid '+good.last.cols+'x'+good.last.rows+' sent on open, reopen keeps the PTY size, mutant without the fix caught.');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});