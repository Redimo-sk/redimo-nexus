// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Pass the command for the private Linux fixture after this script. Only the test pipe carries synthetic credentials.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const readline=require('node:readline');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'..','foundation');
const origin='https://owner.example:8443';
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.svg':'image/svg+xml','.webp':'image/webp','.woff2':'font/woff2'};
async function test(){
  const cmd=process.argv.slice(2);
  assert(cmd.length,'Specify the disposable Ubuntu tab fixture command');
  const worker=spawn(cmd[0],cmd.slice(1),{stdio:['pipe','pipe','inherit'],windowsHide:true});
  worker.stdin.on('error',()=>{});
  const done=once(worker,'exit');
  const lines=readline.createInterface({input:worker.stdout})[Symbol.asyncIterator]();
  async function next(){
    for(;;){
      const {value,done}=await lines.next();
      if(done)throw Error('Fixture stopped');
      if(value.startsWith('{'))return JSON.parse(value);
    }
  }
  let pending=Promise.resolve(),browser;
  function call(body){
    const read=pending.then(()=>{worker.stdin.write(JSON.stringify(body)+'\n');return next();});
    pending=read.catch(()=>{});return read;
  }
  try{
    const fixture=await next();assert(fixture.ready);
    browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
    const ctx=await browser.newContext();
    await ctx.addInitScript(()=>Object.defineProperty(window,'indexedDB',{get(){throw Error('disabled');}}));
    const tab=await ctx.newPage();
    let enrolls=0,resumes=0;
    await ctx.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url());
      if(url.origin!==origin)return r.abort();
      const p=url.pathname;
      if(p.startsWith('/browser/') || ['/state','/consent','/setup','/onboarding'].includes(p)){
        const headers={};
        for(const n of ['content-type','x-nexus-key'])if(req.headers()[n])headers[n]=req.headers()[n];
        const res=await call({method:req.method(),path:p,body:req.postData(),headers});
        if(p==='/browser/device/claim' && res.status===200 && JSON.parse(res.data).session){
          if(req.postDataJSON().operation==='resume')resumes++;else enrolls++;
        }
        return r.fulfill({status:res.status,contentType:'application/json',body:res.data});
      }
      const filename=p==='/'?'index.html':p.substring(1);
      if(!/^[a-zA-Z0-9._-]+$/.test(filename))return r.fulfill({status:404,body:''});
      try{return await r.fulfill({body:await fs.readFile(path.join(root,filename)),contentType:mime[path.extname(filename)]||'application/octet-stream'});}
      catch{return r.fulfill({status:404,body:''});}
    });
    if(process.env.NEXUS_FIRST_CARD_TEST==='1'){
      await ctx.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{
        writeText:async text=>{window.testCopiedCard=text;}
      }}));
      const other=await ctx.newPage();
      await Promise.all([tab.goto(origin),other.goto(origin)]);
      async function card(page){
        await page.getByRole('button',{name:/Skop.*verejn/}).click();
        const value=await page.evaluate(()=>window.testCopiedCard);
        assert.match(value,/^NEXUS-CARD\/1 [0-9a-f-]{36} [0-9a-f]{64}$/);
        const [,rid,fp]=value.split(' ');
        assert((await page.locator('#device-pair').innerText()).includes(rid.slice(0,8)+' / '+fp.slice(-12)));
        return {rid,fp};
      }
      const selected=await card(tab),foreign=await card(other);
      assert.notEqual(selected.rid,foreign.rid);assert.notEqual(selected.fp,foreign.fp);
      assert.deepEqual(await call({command:'approve',rid:selected.rid,fp:foreign.fp}),{approved:false});
      assert.deepEqual(await call({command:'approve',...selected}),{approved:true});
      await tab.locator('#risk-accept').waitFor();
      assert.equal(await other.locator('#risk-accept').isVisible(),false);
      assert.deepEqual(await call({command:'approve',...foreign}),{approved:false});
      console.log('PASS two real browser cards + MariaDB: explicit copy, swapped public values denied, only the approved card claimed, separate personal consent');
      return;
    }
    await tab.goto(origin);
    const stamp=await tab.evaluate(()=>performance.timeOrigin);
    const remember=tab.getByRole('checkbox',{name:/Povoliť návrat po reštarte/});
    await remember.check();await tab.locator('#pair-proof').fill(fixture.code);
    await tab.locator('#browser-pair-form button').click();
    await tab.locator('#risk-accept').waitFor();
    assert.equal(enrolls,1);console.log('PASS synthetic personal pairing via real service');
    const pid=(await call({command:'restart'})).pid;
    assert(pid>0);
    const success=tab.waitForResponse(r=>r.url().endsWith('/browser/device/claim') && r.status()===200);
    await tab.evaluate(()=>window.dispatchEvent(new Event('focus')));await success;
    await tab.locator('#risk-accept').waitFor();assert.equal(resumes,1);
    assert.deepEqual(await tab.evaluate(()=>[performance.timeOrigin,sessionStorage.getItem('access')]),[stamp,null]);
    console.log('PASS first restart in the original document');
    await tab.locator('#risk-accept').click();await tab.waitForFunction(()=>!document.body.hasAttribute('data-risk-pending'));
    console.log('PASS effective consent and open workspace');
    assert.notEqual((await call({command:'restart'})).pid,pid);
    const second=tab.waitForResponse(r=>r.url().endsWith('/browser/device/claim') && r.status()===200);
    await tab.evaluate(()=>window.dispatchEvent(new Event('focus')));await second;
    await tab.waitForFunction(()=>!document.body.hasAttribute('data-risk-pending'));
    assert.equal(await tab.evaluate(()=>performance.timeOrigin),stamp);assert.equal(resumes,2);
    await call({command:'rotate'});
    await tab.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await tab.locator('#browser-pair-form').waitFor();
    assert.equal(resumes,2);
    await tab.reload();await tab.locator('#browser-pair-form').waitFor();assert(!await remember.isChecked());
    console.log('PASS real MariaDB + Nexus process restarts + Chrome same document, fresh signatures, consent before/after, TLS rotation requires new personal pairing');
  } finally{
    if(browser)await browser.close();
    if(worker.exitCode===null){worker.stdin.end('{"command":"stop"}\n');await done;}
  }
}
test().catch(error=>{console.error(error.message);process.exitCode=1;});
