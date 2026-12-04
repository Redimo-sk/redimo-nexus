// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The administrator's switch for messages to AI managers, in the message field. The server answers come from a
// capture of the real console code on a clean installation (tools/fixtures/adresat-closed-route.json, written by
// tools/test_adresat_closed_route.py): /state with the switch file absent, unreadable for the console account and
// set to off, and the refusal of the server. Checks for each case: the switched-off text at the field, the AI
// managers cannot be chosen, the permanent notice stays, and a refusal by the server stores nothing and claims no
// delivery. Run with Playwright and the installed Chrome, like tools/test_adresat_closed_route_ui.cjs; no external
// host is contacted.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const WARNING='Nepíšte sem údaje klientov: ceny, zmluvy, mená klientov a ich zamestnancov.';
const OFF='Správy AI manažérom sú zatiaľ vypnuté. Text sa neuloží ani neodovzdá. Zapnú sa po schválení ochrany údajov.';
const REMOVED=['Správy AI manažérom sú vypnuté. Uložiť tento text len do vlákna?','Uložiť len do vlákna'];
const CASES=['switch absent','switch unreadable for the console account','switch off'];
const CLAIMS=['Doručenie potvrdené','Doručené','Odoslané','Prevzaté','Prevzatie potvrdené','Text je schválený na prevzatie.',
  'Claude prevzal schválený text.','Agent odpovedal','Správa sa AI manažérom zatiaľ neodovzdá.'];

async function check(browser,width,capture,label,flag){
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=capture.first;
  const item={...capture.cases.find(c=>c.item).item,archived:false};
  // flag false: the console reported the switch off at load; flag true: it was switched off after the page loaded.
  const data={first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[item],
    message:[],link:[],subscription:[],l0_providers:capture.cases.find(c=>c.l0_providers).l0_providers,
    ai_manager_messages:flag};
  const page=await browser.newPage({viewport:{width,height:900},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const posts=[],errors=[],unexpected=[],stored=[];
  const template={...capture.cases.find(c=>c.message).message,manager_delivery:null};
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary')return ok({thread,revision:0,preferred:null,state:'unset',choices:[]});
    if(url.pathname==='/change'){
      const q=req.postDataJSON();posts.push(q);
      // The simulated server with the switch off, as foundation/nexus.py answers: the message field has no route,
      // 404 with the code ai_messages_disabled, without any write (with or without a recipient).
      data.ai_manager_messages=false;
      return r.fulfill({status:404,json:{error:'ai_messages_disabled'}});
    }
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    const fixtures={'/state':data,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:['codex','claude','grok'],ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
      '/onboarding':{guide:'Fixture',guide_revision:1,brief:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
      '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},'/vault/status':{state:'ready'},'/handbook':{topics:[]}};
    if(Object.hasOwn(fixtures,url.pathname))return ok(fixtures[url.pathname]);
    const name=url.pathname.slice(1)||'index.html';
    if(/^[a-z0-9._-]+$/i.test(name)){
      try{return await r.fulfill({contentType:mime[name.split('.').at(-1)]||'application/octet-stream',body:await fs.readFile(path.join(root,name))});}catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  try{
    await page.goto(origin);
    const form=page.locator('.first-composer'),panel=form.locator('.nx-address-panel'),toggle=form.locator('.nx-address-toggle');
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]'),feedback=form.locator('.nx-compose-feedback');
    const off=form.locator('.nx-address-off'),warning=form.locator('.nx-compose-warning');
    const checkbox=name=>form.getByRole('checkbox',{name,exact:true});  // chips (B2 a) or the panel list
    async function open(){if(await panel.isHidden())await toggle.press('Enter');await checkbox('Codex').waitFor();}
    async function noClaim(){
      const text=await page.locator('body').innerText();
      for(const claim of CLAIMS)assert.ok(!text.includes(claim),'no delivery claim: '+claim);
    }
    assert.equal(await warning.textContent(),WARNING);
    if(flag){
      // The page loaded with the switch on; the administrator switched it off before sending.
      assert.ok(await off.isHidden());
      await open();await checkbox('Codex').check();
      await editor.fill('Synthetic UI note after the switch went off');await send.click();
      await page.waitForFunction(t=>document.querySelector('.first-composer .nx-compose-feedback')?.textContent===t,OFF);
      assert.equal(posts.length,1);assert.deepEqual(posts[0].recipients,['codex']);
      assert.equal(await editor.inputValue(),'Synthetic UI note after the switch went off','text stays only in the field');
    }
    await off.waitFor();
    assert.equal(await off.textContent(),OFF);
    assert.ok(await warning.isVisible(),'permanent notice stays');
    const described=(await editor.getAttribute('aria-describedby')).split(' ');
    assert.deepEqual(described,[await warning.getAttribute('id'),await off.getAttribute('id')]);
    await open();
    for(const n of ['Claude','Codex','Grok']){
      const box=checkbox(n);
      assert.ok(await box.isDisabled(),n+' cannot be chosen');
      // Switched off after a refusal: the chosen recipient stays with the draft (disabled), nothing else is chosen.
      assert.equal(await box.isChecked(),flag && n==='Codex',n+' keeps the draft selection');
    }
    assert.equal(stored.length,0,'nothing stored by the simulated server');
    await noClaim();
    if(!flag)assert.equal(posts.length,0,'nothing sent while the page shows the switch off');
    // Send while off (and, after a refusal, Send again with the kept text): no request at all, nothing stored, the
    // text and the selection stay with the draft, and no way to store it into the thread exists.
    const sentBefore=posts.length,kept=flag?'Synthetic UI note after the switch went off':'Synthetic UI note kept in the field';
    if(!flag)await editor.fill(kept);
    assert.equal(await editor.inputValue(),kept);
    if(await panel.isVisible())await toggle.press('Enter');  // the recipient panel closed, as before writing
    await panel.waitFor({state:'hidden'});
    for(const attempt of [1,2,3]){
      await send.click();
      await page.waitForFunction(t=>document.querySelector('.first-composer .nx-compose-feedback')?.textContent===t,OFF);
      await page.waitForTimeout(300);
      assert.equal(posts.length,sentBefore,'Send '+attempt+' while off sends no request');
      assert.equal(stored.length,0,'Send '+attempt+' while off stores nothing');
      assert.equal(await editor.inputValue(),kept,'the text stays in the field');
      assert.equal(await form.locator('.nx-thread-only').count(),0,'no thread-only element');
      const text=await page.locator('body').innerText();
      for(const removed of REMOVED)assert.ok(!text.includes(removed),'removed path not shown: '+removed);
      assert.equal(await page.getByRole('button',{name:'Uložiť len do vlákna'}).count(),0,'no button to store into the thread');
    }
    await noClaim();
    // Translations: English and Czech say the same.
    for(const language of ['en','cs']){
      const dictionary=JSON.parse(await fs.readFile(path.join(root,'console-'+language+'.json'),'utf8'));
      assert.ok(dictionary[OFF],'translated: '+language);
      await page.locator('[data-page-language='+language+']').evaluate(a=>a.click());
      await page.waitForFunction(([w,o])=>{
        const form=document.querySelector('.first-composer'),off=form?.querySelector('.nx-address-off');
        return form?.querySelector('.nx-compose-warning')?.textContent===w && off?.textContent===o && !off.hidden;
      },[dictionary[WARNING],dictionary[OFF]]);
    }
    await page.locator('[data-page-language=sk]').evaluate(a=>a.click());
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
    console.log('PASS',width,label+':','switched-off text at the field, AI managers cannot be chosen, notice stays, Send three times sends and stores nothing, no thread-only path, selection kept, no claim, en/cs');
  }finally{await page.close();}
}
// A 404 with another cause (no code) while the switch is on: a plain failure, not the switched-off state.
async function checkOther404(browser,width,capture){
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=capture.first;
  const item={...capture.cases.find(c=>c.item).item,archived:false};
  const data={first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[item],
    message:[],link:[],subscription:[],l0_providers:capture.cases.find(c=>c.l0_providers).l0_providers,ai_manager_messages:true};
  const page=await browser.newPage({viewport:{width,height:900},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const posts=[],errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin)return r.abort();
    if(url.pathname==='/thread-primary')return ok({thread,revision:0,preferred:null,state:'unset',choices:[]});
    if(url.pathname==='/change'){posts.push(req.postDataJSON());return r.fulfill({status:404,json:{}});}
    const fixtures={'/state':data,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:['codex','claude','grok'],ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
      '/onboarding':{guide:'Fixture',guide_revision:1,brief:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
      '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},'/vault/status':{state:'ready'},'/handbook':{topics:[]}};
    if(Object.hasOwn(fixtures,url.pathname))return ok(fixtures[url.pathname]);
    const name=url.pathname.slice(1)||'index.html';
    if(/^[a-z0-9._-]+$/i.test(name)){
      try{return await r.fulfill({contentType:mime[name.split('.').at(-1)]||'application/octet-stream',body:await fs.readFile(path.join(root,name))});}catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  try{
    await page.goto(origin);
    const form=page.locator('.first-composer'),panel=form.locator('.nx-address-panel'),toggle=form.locator('.nx-address-toggle');
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]'),feedback=form.locator('.nx-compose-feedback');
    const off=form.locator('.nx-address-off');
    const checkbox=name=>form.getByRole('checkbox',{name,exact:true});  // chips (B2 a) or the panel list
    if(await panel.isHidden())await toggle.press('Enter');await checkbox('Codex').waitFor();
    await checkbox('Codex').check();
    await toggle.press('Enter');await panel.waitFor({state:'hidden'});
    await editor.fill('Synthetic UI note with another 404');await send.click();
    await page.waitForFunction(()=>document.querySelector('.first-composer .nx-compose-feedback')?.textContent==='Zápis zlyhal. Skontroluj názov, hodnoty a väzby.');
    assert.equal(posts.length,1);
    assert.ok(await off.isHidden(),'another 404 is not the switched-off state');
    assert.notEqual(await feedback.textContent(),OFF);
    await toggle.press('Enter');await checkbox('Codex').waitFor();
    assert.ok(!(await checkbox('Codex').isDisabled()) && await checkbox('Codex').isChecked(),'selection stays usable');
    assert.equal(await editor.inputValue(),'Synthetic UI note with another 404');
    assert.deepEqual(errors,[]);
    console.log('PASS',width,'another 404 without the code: a plain failure, the switch stays on, selection usable');
  }finally{await page.close();}
}
(async()=>{
  const capture=JSON.parse(await fs.readFile(path.join(__dirname,'fixtures','adresat-closed-route.json'),'utf8'));
  for(const label of CASES)assert.equal(capture.switch_off_states[label],false,'captured off: '+label);
  assert.equal(capture.switch_refusal,'ai_messages_disabled');
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{
    for(const width of [320,1440]){
      for(const label of CASES)await check(browser,width,capture,label,capture.switch_off_states[label]);
      await check(browser,width,capture,'switched off after loading, refused by the server',true);
      await checkOther404(browser,width,capture);
    }
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
