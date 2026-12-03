// SPDX-License-Identifier: AGPL-3.0-only
// Windows only. Exercise the genuine loopback HttpListener in a separate Chrome profile.
const assert=require('node:assert/strict');
const path=require('node:path');
const {spawn}=require('node:child_process');
const readline=require('node:readline');
const {once}=require('node:events');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../foundation');
async function run(browser,native){
  const cmd=[
    "$ErrorActionPreference='Stop'",
    "Add-Type -Path (Join-Path $env:NX_FIXTURE_ROOT 'LanBrowserRelay.cs')",
    "$relay=[NexusLanRelay]::new($env:NX_FIXTURE_ROOT,0,$env:NX_FIXTURE_PROFILE)",
    "try { $relay.Start(); [Console]::WriteLine($relay.Origin); [Console]::ReadLine() | Out-Null } finally { $relay.Dispose() }"
  ].join(';');
  const service=spawn('powershell.exe',['-NoProfile','-NonInteractive','-Command',cmd],{
    env:{...process.env,NX_FIXTURE_ROOT:root,NX_FIXTURE_PROFILE:native?'https://10.0.0.1:8443/#sha256='+'0'.repeat(64):''}, // check-public: allow private-ip (synthetic RFC 1918 fixture); its POST is intercepted before reaching the relay.
    windowsHide:true,stdio:['pipe','pipe','inherit']});
  const done=once(service,'exit');
  let ctx;
  try{
    const lines=readline.createInterface({input:service.stdout});
    const [origin]=await Promise.race([once(lines,'line'),done.then(()=>{throw Error('Relay exited before startup');})]);
    assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
    ctx=await browser.newContext({viewport:{width:390,height:844}});
    let posts=0;
    await ctx.route('**/*',async r=>{
      const req=r.request();
      if(new URL(req.url()).origin!==origin)return r.abort();
      if(req.method()==='POST'){
        assert.equal(new URL(req.url()).pathname,native?'/_nexus/use-installed':'/connect');
        posts++;return r.fulfill({status:200,body:'Fixture receipt',contentType:'text/plain'});
      }
      return r.continue();
    });
    const page=await ctx.newPage();
    await page.goto(origin+(native?'/_nexus/installed':'/'));
    if(!native){
      const warning=page.getByText(/Prvý štart urob v oddelenom prostredí/);
      const field=page.getByLabel('Spojovací údaj zo servera');
      assert(await warning.isVisible());assert(await field.isHidden());assert.equal(posts,0);
      assert(await page.getByText(/Strata môže byť nevratná/).isVisible());
      const accessState=()=>[localStorage,sessionStorage].flatMap(store=>Object.keys(store)
        .filter(key=>key!=='redimo.hudba.relacia').map(key=>[key,store.getItem(key)]));
      const before=await page.evaluate(accessState);
      const next=page.locator('#lan-entry > summary');await next.focus();await next.press('Enter');
      await field.waitFor();assert(await page.getByText(/Heslo do tohto poľa nezadávaj/).isVisible());
      assert.equal(posts,0);assert.equal(await page.locator('input[type=password]').count(),0);
      assert.deepEqual(await page.evaluate(accessState),before);
      await page.reload();assert(await field.isHidden());assert(await warning.isVisible());
      await next.click();await field.fill('fixture-profile');await page.getByRole('button',{name:'Otvoriť Nexus'}).click();
    }
    await page.getByText('Fixture receipt').waitFor();
    assert.equal(posts,1);
  }finally{if(ctx)await ctx.close();service.stdin.end('\n');await done;}
}
(async()=>{const browser=await chromium.launch({channel:'chrome'});try{
  await run(browser,false);await run(browser,true);
  console.log('PASS Windows HttpListener and actual Chrome: warning first, keyboard continue, no password/storage, reload, explicit manual POST, automatic native-profile POST.');
}finally{await browser.close();}})().catch(e=>{console.error(e.message);process.exitCode=1;});
