// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The message field with the AI managers' text route closed. The server answers come from a capture of the real
// console code on a clean installation (tools/fixtures/adresat-closed-route.json, written by
// tools/test_adresat_closed_route.py). Checks: the permanent notice at the field (also its translations), the clear
// state that nothing is handed to an AI manager after sending and under every stored message, the refused
// selection, and that no text anywhere claims a delivery. Run with Playwright and the installed Chrome, like
// tools/test_primary_recipient_ui.cjs; no external host is contacted.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const WARNING='Nepíšte sem údaje klientov: ceny, zmluvy, mená klientov a ich zamestnancov.';
const CLOSED='Správa sa AI manažérom zatiaľ neodovzdá.';
const CLAIMS=['Doručenie potvrdené','Doručené','Odoslané','Prevzaté','Prevzatie potvrdené','Text je schválený na prevzatie.',
  'Claude prevzal schválený text.','Agent odpovedal'];

async function check(browser,width,capture){
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=capture.first;
  const cases=new Map(capture.cases.map(c=>[JSON.stringify([...c.recipients].sort()),c]));
  const stored=capture.cases.find(c=>c.message && JSON.stringify(c.recipients)==='["claude"]');
  const item={...capture.cases.find(c=>c.item).item,archived:false};
  const data={first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[item],
    message:[stored.message],link:[],subscription:[],l0_providers:capture.cases.find(c=>c.l0_providers).l0_providers};
  const page=await browser.newPage({viewport:{width,height:900},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const posts=[],errors=[],unexpected=[];let failState=0;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary')return ok({thread,revision:0,preferred:null,state:'unset',choices:[]});
    if(url.pathname==='/change'){
      const q=req.postDataJSON();posts.push(q);
      const c=cases.get(JSON.stringify([...q.recipients].sort()));
      assert.ok(c,'selection captured: '+q.recipients);
      if(c.error)return r.fulfill({status:409,json:{error:'recipient_unavailable'}});
      data.message=[...data.message,{...c.message,body:q.body}];
      return ok(c.receipt);
    }
    if(url.pathname==='/manager-message'){
      const q=req.postDataJSON();
      const c=capture.cases.find(x=>x.message && x.message.id===q.message);
      return ok(c?.team_targets||{thread:q.thread,message:q.message,targets:[]});
    }
    // The owner's local attachment check (the pair message carries the synthetic attachment); not a manager path.
    if(url.pathname==='/attachment/inspect')return r.fulfill({status:404,json:{}});
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    if(url.pathname==='/state' && failState>0){failState--;return r.fulfill({status:503,json:{error:'unavailable'}});}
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
    const checkbox=name=>form.getByRole('checkbox',{name,exact:true});  // chips (B2 a) or the panel list
    async function open(){await checkbox('Codex').waitFor();}  // no disclosure (CEO, B2 a)
    // The permanent notice sits at the field and describes it.
    const warning=form.locator('.nx-compose-warning');
    assert.equal(await warning.textContent(),WARNING);
    assert.equal(await editor.getAttribute('aria-describedby'),await warning.getAttribute('id'));
    assert.ok(await warning.isVisible());
    // The permanent notice is visible next to the recipient list (condition of the RSaK). The CEO removed the
    // disclosure of Adresát (B2 a), so there is no closed or open state any more: the list is always shown.
    assert.ok(await form.locator('.nx-recipient-list').isVisible(),'recipient list shown');
    assert.ok(await toggle.isHidden(),'no disclosure toggle');
    assert.ok(await warning.isVisible(),'notice visible with the list');
    assert.equal(await warning.textContent(),WARNING);
    await checkbox('Codex').focus();
    assert.ok(await warning.isVisible(),'notice visible while the list has focus');
    // The stored message to Claude says that nothing is handed to the AI manager.
    await page.getByText(CLOSED,{exact:true}).first().waitFor();
    async function noClaim(){
      const text=await page.locator('body').innerText();
      for(const claim of CLAIMS)assert.ok(!text.includes(claim),'no delivery claim: '+claim);
    }
    await noClaim();
    for(const names of [['Codex'],['Grok'],['Codex','Grok']]){
      await open();
      for(const n of ['Claude','Codex','Grok']){const box=checkbox(n);if(await box.isChecked())await box.uncheck();}
      for(const n of names)await checkbox(n).check();
      await editor.fill('Synthetic UI note ('+names.join(' and ')+')');
      await send.click();
      await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
      await page.waitForFunction(t=>document.querySelector('.first-composer .nx-compose-feedback')?.textContent===t,CLOSED);
      await noClaim();
      assert.ok(await warning.isVisible(),'notice stays after sending');
    }
    // Each of the four stored AI messages shows the closed state in its own entry (not counting the form feedback).
    const bodies=data.message.map(m=>m.body.split('\n')[0]);  // the first line is unique per message
    assert.equal(bodies.length,4);
    const perMessage=await page.evaluate(([bodies,closed])=>bodies.map(body=>{
      const entries=[...document.querySelectorAll('.nx-message-address')].map(line=>line.parentElement)
        .filter(entry=>entry.textContent.includes(body));
      return entries.length===1 && [...entries[0].querySelectorAll('small')].some(s=>s.textContent===closed);
    }),[bodies,CLOSED]);
    assert.deepEqual(perMessage,[true,true,true,true],'closed state under every stored AI message: '+JSON.stringify(perMessage));
    // All three at once: the server refuses (Claude is the primary recipient only); nothing is stored or claimed.
    const before=data.message.length;
    await open();for(const n of ['Claude','Codex','Grok']){const box=checkbox(n);if(!(await box.isChecked()))await box.check();}
    await editor.fill('Synthetic UI note for all three');await send.click();
    await form.getByText('Výber adresátov sa zmenil. Skontroluj ho pred odoslaním.').first().waitFor();
    assert.equal(data.message.length,before);assert.equal(await editor.inputValue(),'Synthetic UI note for all three');
    assert.notEqual(await feedback.textContent(),CLOSED);
    await noClaim();
    // Stored, but the history refresh fails: the closed AI route is still stated next to the refresh error.
    await open();
    for(const n of ['Claude','Codex','Grok']){const box=checkbox(n);if(await box.isChecked())await box.uncheck();}
    await checkbox('Codex').check();
    await editor.fill('Synthetic UI note with the history refresh failing');
    failState=1;  // the next /state, the refresh after storing, fails (entering the list also reads /state)
    await send.click();
    await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
    await page.waitForFunction(()=>{
      const spans=[...document.querySelectorAll('.first-composer .nx-compose-feedback span')].map(s=>s.textContent);
      return spans.length===2 && spans[0]==='Správa je uložená. Históriu sa nepodarilo obnoviť.' && spans[1]==='Správa sa AI manažérom zatiaľ neodovzdá.';
    });
    assert.equal(failState,0,'the refresh after storing failed');
    await noClaim();
    // Translations: English and Czech say the same.
    for(const language of ['en','cs']){
      const dictionary=JSON.parse(await fs.readFile(path.join(root,'console-'+language+'.json'),'utf8'));
      assert.ok(dictionary[WARNING] && dictionary[CLOSED],'translated: '+language);
      await page.locator('[data-page-language='+language+']').evaluate(a=>a.click());
      await page.getByText(dictionary[WARNING],{exact:true}).waitFor();
      await page.getByText(dictionary[CLOSED],{exact:true}).first().waitFor();
    }
    await page.locator('[data-page-language=sk]').evaluate(a=>a.click());
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
    console.log('PASS',width,'notice at the field, closed state after sending and under each stored message, also when the history refresh fails, refused selection, no delivery claim, en/cs');
  }finally{await page.close();}
}
(async()=>{
  const capture=JSON.parse(await fs.readFile(path.join(__dirname,'fixtures','adresat-closed-route.json'),'utf8'));
  capture.cases=capture.cases.filter(c=>!c.project);  // the project-thread message is for the MCP path test only
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [320,1440])await check(browser,width,capture);}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
