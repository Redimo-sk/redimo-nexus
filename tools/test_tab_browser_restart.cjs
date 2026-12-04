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
    const legacy=process.env.NEXUS_C06_FRONTEND==='1';
    let serveLegacy=legacy;
    const gitShow=require('node:util').promisify(require('node:child_process').execFile);
    let enrolls=0,resumes=0;
    await ctx.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url());
      if(url.origin!==origin)return r.abort();
      const p=url.pathname;
      if(process.env.NEXUS_CALENDAR_UI==='1' && ['/agent-readiness','/subscription-calendar'].includes(p)){
        const res=await call({method:req.method(),path:p,body:req.postData(),headers:{
          'content-type':'application/json','x-nexus-key':req.headers()['x-nexus-key']}});
        return r.fulfill({status:res.status,contentType:'application/json',body:res.data});
      }
      if(['/START.html','/START-VM.html','/VAULT.html'].includes(p) && req.resourceType()==='fetch'){
        assert.equal(req.headers()['x-nexus-key'],undefined);
        assert.equal(req.headers().cookie,undefined);
        assert.equal(req.headers().referer,undefined);
      }
      if((legacy && p==='/change') || (process.env.NEXUS_META_USAGE_UI==='1' && ['/agent-readiness','/provider'].includes(p)) || p.startsWith('/browser/') || ['/state','/consent','/setup','/onboarding','/organization','/handbook','/owner-overview'].includes(p)){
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
      try{
        const body=serveLegacy?(await gitShow('git',['show','c06b8885bf819fee1d4576ecfbf295890de3912f:foundation/'+filename],
            {cwd:root,encoding:'buffer',maxBuffer:12*1024*1024,windowsHide:true})).stdout:await fs.readFile(path.join(root,filename));
        return await r.fulfill({body,contentType:mime[path.extname(filename)]||'application/octet-stream'});}
      catch{return r.fulfill({status:404,body:''});}
    });
    if(process.env.NEXUS_FIRST_CARD_TEST==='1'){
      await ctx.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{
        writeText:async text=>{window.testCopiedCard=text;}
      }}));
      const other=await ctx.newPage();
      await Promise.all([tab.goto(origin),other.goto(origin)]);
      await Promise.all([tab,other].map(page=>page.locator('#public-risk-next').click()));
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
    if(!serveLegacy)await tab.locator('#public-risk-next').click();
    const stamp=await tab.evaluate(()=>performance.timeOrigin);
    if(legacy){
      assert(fixture.legacy_service,"provide verified c06 release archive to the isolated Ubuntu fixture");
      const pair=async code=>{
        await tab.locator('#pair-proof').fill(code);
        await tab.locator('#browser-pair-form button').click();
      };
      await pair(fixture.code);
      await tab.locator('#risk-accept').click();
      await tab.waitForFunction(()=>!document.body.hasAttribute('data-risk-pending'));
      const readConsent=()=>tab.evaluate(async()=>{const r=await request('/consent');return [r.version,r.sequence,r.accepted];});
      const consent=await readConsent();
      const draft=tab.locator('#content textarea').first();
      const saved='Synthetic persisted before cutover';
      await draft.fill(saved);
      const ack=tab.waitForResponse(r=>r.url().endsWith('/change') && r.status()===200);
      await draft.locator('xpath=ancestor::form').getByRole('button',{name:'Odoslať správu'}).click();await ack;
      await tab.locator('#content').getByText(saved,{exact:true}).first().waitFor();
      await draft.fill('Synthetic unsent before cutover');
      serveLegacy=false;
      const nextOwner=await call({command:'cutover-with-synthetic-owner-code'});
      assert.equal((await call({method:'GET',path:'/state',headers:{},body:null})).status,403);
      await tab.evaluate(()=>window.dispatchEvent(new Event('focus')));
      await tab.locator('#public-risk-next').click();await tab.locator('#browser-pair-form').waitFor();
      assert.notEqual(await tab.evaluate(()=>performance.timeOrigin),stamp);
      await pair(fixture.code);
      await tab.getByText('Kód je neplatný alebo už použitý. Zadaj nový kód.',{exact:true}).waitFor();
      await pair(nextOwner.code);
      await tab.waitForFunction(()=>!document.body.hasAttribute('data-risk-pending'));
      assert.deepEqual(await readConsent(),consent);
      await tab.locator('#content').getByText(saved,{exact:true}).first().waitFor();
      assert.equal(await draft.inputValue(),'');
      console.log('PASS c06 loaded document to candidate in same Chrome tab: new document, old code and anonymous denied, '+
        'fresh personal pairing, original consent sequence and committed chat preserved, unsent draft not recoverable.');
      return;
    }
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
    if(process.env.NEXUS_META_USAGE_UI==='1'){
      await require('./check_meta_usage.cjs')(tab,call);
      return;
    }
    if(process.env.NEXUS_ORGANIZATION_UI==='1'){
      for(const width of [390,1440]){
        await tab.setViewportSize({width,height:800});
        const action=name=>tab.getByRole('button',{name,exact:true});
        const organization=()=>tab.evaluate(()=>{location.hash='#/nexus/organizacia/organizacia';});
        const showContext=async()=>{const c=tab.locator('.nx-box-switch button[data-nx-box="context"]');if(await c.isVisible())await c.click();};
        await organization();await showContext();
        for(const label of ['Fixture main','Fixture child','Fixture project']){
          const summary=tab.locator('#content summary').filter({hasText:label});
          await summary.focus();await summary.press('Enter');
        }
        await tab.getByText('Fixture agent',{exact:true}).waitFor();
        assert.equal(await tab.locator('#content').getByText(/Invisible/).count(),0);
        assert(await tab.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        await action('Otvoriť projektový rozhovor').click();
        await tab.getByRole('heading',{name:'Fixture chat',exact:true}).waitFor();
        await organization();await showContext();
        await action('Prejsť na rozhovor').click();
        await tab.locator('#first-setup').waitFor();
      }
      console.log('PASS real Chrome and MariaDB: 390px/1440px, keyboard tree, project agent, project conversation, return to first conversation.');
      return;
    }
    if(process.env.NEXUS_OVERVIEW_UI==='1'){
      await tab.evaluate(()=>{location.hash='#/nexus/prehlad';});
      const scope=tab.locator('#content');
      await scope.getByRole('heading',{name:'Kontrola podkladov indexu'}).waitFor();
      const search=scope.getByRole('searchbox');
      const first=scope.locator('details summary').first();
      await first.waitFor();
      const name=await first.innerText();
      await search.fill('synthetic-no-topic-257');
      assert.equal(await scope.locator('details').count(),0);
      await search.fill(name);
      await first.click();
      assert(await scope.locator('details[open] p').first().isVisible());
      await scope.getByRole('button',{name:'Obnoviť stav'}).click();
      await first.waitFor();
      console.log('PASS real Chrome: authorized operations and handbook search, absence, expansion and refresh');
      return;
    }
    if(process.env.NEXUS_CALENDAR_UI==='1'){
      await tab.evaluate(()=>{location.hash='#/nexus/organizacia/agenti';});
      const worker=tab.locator('#content article').filter({has:tab.getByRole('heading',{name:'Fixture worker'})});
      await worker.getByRole('button',{name:'Predplatné agenta'}).click();
      const card=tab.locator('#content article').filter({has:tab.getByRole('heading',{name:'Fixture plan'})});
      await card.locator('summary').click();
      await card.getByLabel('Cena za obdobie').fill('17,95');
      await card.getByLabel('Ďalšia očakávaná platba').fill(new Date(Date.now()+4*86400000).toISOString().slice(0,10));
      await card.getByLabel('Obdobie',{exact:true}).selectOption('annual');
      await card.getByLabel('Potvrdzujem uloženie platobného plánu.').check();
      await card.getByRole('button',{name:'Uložiť plán'}).click();
      await card.getByText('17.95 EUR',{exact:true}).waitFor();
      await card.getByText('Posledná overená úhrada',{exact:true}).waitFor();
      await tab.getByRole('button',{name:'Celý kalendár platieb'}).click();
      await tab.getByRole('heading',{name:'Očakávané platby do 30 dní'}).waitFor();
      await tab.locator('#content >section >p').filter({hasText:'17.95 EUR'}).first().waitFor();
      console.log('PASS real Chrome+MariaDB: agent card, own seat subscription, approval, persisted price, separate historical charge and calendar totals.');
      return;
    }

    // Read the shipped manual while a real owner grant exists only in this tab.
    await tab.setViewportSize({width:320,height:680});
    const draft=tab.locator('#content textarea').first();
    await draft.fill('Synthetic unsent draft');
    await draft.evaluate(el=>window.originalComposer=el);
    const header=tab.locator('footer .nx-mobile-guide a');
    await header.focus();await tab.keyboard.press('Enter');
    const reader=tab.getByRole('dialog',{name:'Príručka Nexus'});
    await reader.getByRole('heading',{level:1}).waitFor();
    assert(await reader.evaluate(el=>el.getBoundingClientRect().right<=innerWidth &&
      el.querySelector('article').scrollWidth<=el.querySelector('article').clientWidth+1));
    await reader.locator('a[href$="START-VM.html"]').first().click();
    await reader.locator('details.guide-toc summary').click();
    await reader.locator('details.guide-toc a').first().click();
    assert(await reader.evaluate(el=>el.contains(document.activeElement)));
    const outbound=reader.locator('a[target="_blank"]').first();
    assert((await outbound.getAttribute('rel')).includes('noreferrer'));
    await ctx.route(await outbound.getAttribute('href'),r=>r.fulfill({contentType:'text/html',body:'Public help fixture'}));
    const popup=tab.waitForEvent('popup');await outbound.click();
    const external=await popup;await external.waitForLoadState('domcontentloaded');
    assert(await external.evaluate(()=>window.opener===null));await external.close();
    await tab.goBack();
    await reader.getByRole('heading',{level:1}).waitFor();
    await tab.keyboard.press('Escape');
    await reader.waitFor({state:'hidden'});
    assert(await header.evaluate(el=>el===document.activeElement));
    assert.deepEqual(await draft.evaluate(el=>[el===window.originalComposer,el.value,performance.timeOrigin]),
      [true,'Synthetic unsent draft',stamp]);
    assert.equal(await tab.evaluate(()=>sessionStorage.getItem('access')),null);
    await tab.setViewportSize({width:1280,height:800});
    await tab.locator('header a[href="/START.html"]').click();
    await reader.locator('a[href$="START-VM.html"]').first().click();
    await reader.locator('a[href$="VAULT.html"]').first().click();
    await reader.getByRole('heading',{level:1}).waitFor();
    await reader.getByRole('button',{name:'Späť do pracovného priestoru Nexus'}).click();
    await reader.waitFor({state:'hidden'});
    assert.equal(await draft.inputValue(),'Synthetic unsent draft');
    const offline=await browser.newContext();
    const standalone=await offline.newPage();
    await standalone.goto(require('node:url').pathToFileURL(path.join(root,'START.html')).href);
    const offlineStamp=await standalone.evaluate(()=>performance.timeOrigin);
    await standalone.locator('article a[href="START-VM.html"]').first().click();
    await standalone.waitForFunction(()=>location.hash.includes('START-VM.html'));
    assert.equal(await standalone.evaluate(()=>performance.timeOrigin),offlineStamp);
    await standalone.goBack();
    assert.equal(await standalone.locator('dialog.nx-workspace-guide').count(),0);
    await offline.close();
    console.log('PASS same tab-only owner grant, 320px, Enter/Escape/history, article links, focus and unsent DOM preserved');

    assert.notEqual((await call({command:'restart'})).pid,pid);
    const second=tab.waitForResponse(r=>r.url().endsWith('/browser/device/claim') && r.status()===200);
    await tab.evaluate(()=>window.dispatchEvent(new Event('focus')));await second;
    await tab.waitForFunction(()=>!document.body.hasAttribute('data-risk-pending'));
    assert.equal(await tab.evaluate(()=>performance.timeOrigin),stamp);assert.equal(resumes,2);
    if(process.env.NEXUS_CHECK_REAL_LEAVE==='1'){
      // A departing document's keepalive may outlive Playwright's page events.
      // Observe the actual cleanup and require ordinary pairing after returning.
      await tab.evaluate(()=>window.addEventListener('pagehide',()=>{
        sessionStorage.setItem('fixture-departure',String(abandonedTab && !devicePair.hasGrant()));
      },{once:true}));
      await tab.goto(origin+'/START.html');
      assert.notEqual(await tab.evaluate(()=>performance.timeOrigin),stamp);
      assert.equal(await tab.evaluate(()=>sessionStorage.getItem('fixture-departure')),'true');
      await tab.goto(origin);
      await tab.locator('#public-risk-next').click();
      await tab.locator('#browser-pair-form').waitFor();
      console.log('PASS real document departure discarded the tab grant and returning requires pairing.');
      return;
    }
    await call({command:'rotate'});
    await tab.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await tab.locator('#public-risk-next').click();await tab.locator('#browser-pair-form').waitFor();
    assert.equal(resumes,2);
    await tab.reload();await tab.locator('#public-risk-next').click();await tab.locator('#browser-pair-form').waitFor();assert(!await remember.isChecked());
    console.log('PASS real MariaDB + Nexus process restarts + Chrome same document, fresh signatures, consent before/after, TLS rotation requires new personal pairing');
  } finally{
    if(browser)await browser.close();
    if(worker.exitCode===null){worker.stdin.end('{"command":"stop"}\n');await done;}
  }
}
test().catch(error=>{console.error(error.message);process.exitCode=1;});
