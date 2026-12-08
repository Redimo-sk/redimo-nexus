// SPDX-License-Identifier: AGPL-3.0-only
// Chrome pixel and title-boundary regression with a synthetic Cockpit 314 DOM.
// Run with Playwright available and Python/Pillow for sampling screenshot pixels.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const {chromium} = require(process.env.PW_MOD || 'playwright');
const source = path.join(__dirname, '../foundation');
const owner = 'https://owner.test', term = 'https://terminal.test';
const head = '<meta name="nexus-parent-origin" content="'+owner+'"><link rel="stylesheet" href="/appearance.css"><script defer src="/appearance.js"></script>';
const body = '<div id="terminal"><div class="console-ct-container"><div class="terminal-group"><tt class="terminal-title">Terminal</tt><div id="theme-select">Theme</div><select aria-labelledby="theme-select"><option>black-theme</option><option>white-theme</option></select></div><div id="the-terminal"><div class="xterm"><canvas width="96" height="16"></canvas></div></div></div></div>';
function paintNativeTheme() {
  const control = document.querySelector('select');
  const ctx = document.querySelector('canvas').getContext('2d');
  function draw() {
    const light = control.value === 'white-theme';
    [light?'white':'black',light?'black':'white','#dd3838'].forEach((color,i)=>{
      ctx.fillStyle=color;
      ctx.fillRect(i*32,0,32,16);
    });
  }
  control.addEventListener('change',draw);
  draw();
}
const cockpit = '<script>window.cockpit={user:async()=>({name:"qa"}),dbus:()=>({call:async()=>[{v:"nexus-fixture"}],close(){}})};</script>';
(async()=>{
  const browser = await chromium.launch({channel:process.env.CHROME_CHANNEL || 'chrome'});
  try {
    const page = await browser.newPage({viewport:{width:320,height:480}});
    await page.route('**/*',async route=>{
      const url = new URL(route.request().url());
      if (url.origin === owner) return route.fulfill({contentType:'text/html',body:
        '<script>window.titles=[];onmessage=e=>{if(e.origin==="https://terminal.test" && e.source===frames[0])titles.push(e.data)}</script><iframe style="width:100%;border:0" src="'+term+'/term"></iframe>'});
      if (url.origin !== term) return route.abort();
      if (url.pathname === '/term') return route.fulfill({contentType:'text/html',body:
        '<html id="system-terminal-page"><head>'+head+cockpit+'</head><body>'+body+'<script>('+paintNativeTheme.toString()+')()</script></body></html>'});
      if (url.pathname === '/login') return route.fulfill({contentType:'text/html',body:
        '<html><head>'+head+'</head><body><form id="login"><input type=password></form></body></html>'});
      const ext = url.pathname.endsWith('.js') ? 'js' : 'css';
      return route.fulfill({contentType:ext==='js'?'text/javascript':'text/css',body:fs.readFileSync(path.join(source,'terminal-appearance.'+ext))});
    });
    await page.goto(owner);
    await page.waitForFunction(()=>titles.length===1);
    const frame = page.frames()[1];
    assert.deepEqual(await page.evaluate(()=>titles[0]),{type:'nexus-terminal-title',title:'qa@nexus-fixture'});
    await frame.locator('.terminal-title').evaluate(el=>el.textContent='build\u202etest');
    await page.waitForFunction(()=>titles.at(-1).title==='buildtest');
    // tmux turns the Kitty graphics query of Claude Code (APC ESC _ G ... ESC \) into the pane title:
    // it never names the tab, which falls back to the user and host; an OSC 2 title with diacritics passes.
    const kitty='Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA';
    await frame.locator('.terminal-title').evaluate((el,t)=>el.textContent=t,kitty);
    await page.waitForFunction(()=>titles.at(-1).title==='qa@nexus-fixture');
    await frame.locator('.terminal-title').evaluate(el=>el.textContent='Úloha – žltý kôň');
    await page.waitForFunction(()=>titles.at(-1).title==='Úloha – žltý kôň');
    await frame.locator('.terminal-title').evaluate((el,t)=>el.textContent=t,'Ga=q');
    await page.waitForFunction(()=>titles.at(-1).title==='qa@nexus-fixture');
    assert.ok(!(await page.evaluate(()=>titles.map(t=>t.title))).some(t=>/^G[A-Za-z]=/.test(t)),'a graphics payload named the tab');
    assert.equal(await frame.locator('select').isVisible(),false);
    for(const [theme,paper,ink] of [['light','#f0f2f5','#1c1e21'],['dark','#1a1d2e','#f4f6fb'],['high-contrast','#000000','#ffffff']]){
      await page.evaluate(({term,theme,paper,ink})=>frames[0].postMessage({type:'nexus-terminal-theme',theme,colors:{paper,ink}},term),{term,theme,paper,ink});
      await frame.waitForFunction(theme=>document.documentElement.dataset.nexusTheme===theme,theme);
      assert.equal(await frame.locator('select').inputValue(),theme==='light'?'white-theme':'black-theme');
      const png=await frame.locator('canvas').screenshot();
      const p=spawnSync(process.env.PYTHON || 'python',['-c',
        "import io,sys,json; from PIL import Image; im=Image.open(io.BytesIO(sys.stdin.buffer.read())).convert('RGB'); print(json.dumps(['#%02x%02x%02x'%im.getpixel((x,8)) for x in (8,40,72)]))"],{input:png});
      assert.equal(p.status,0,String(p.stderr));
      const [bg,fg,red]=JSON.parse(p.stdout);
      for (const [actual,expected] of [[bg,paper],[fg,ink]]) {
        for (const i of [1,3,5]) assert.ok(Math.abs(parseInt(actual.slice(i,i+2),16)-parseInt(expected.slice(i,i+2),16))<=1);
      }
      assert.ok(parseInt(red.slice(1,3),16)>parseInt(red.slice(3,5),16)+50);
      console.log(theme,bg,fg,red);
    }
    await frame.goto(term+'/login');
    assert.equal(await frame.locator('#login input').isVisible(),true);
    assert.equal(await page.evaluate(()=>titles.length),5);
    console.log('PASS 320px, fixed recipient, title sanitation (no APC graphics payload, OSC 2 with diacritics), three canvas palettes, PAM form');
  } finally { await browser.close(); }
})().catch(err=>{console.error(err);process.exitCode=1;});
