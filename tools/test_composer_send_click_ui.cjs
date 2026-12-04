// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The click on Send while the recipient panel is open must not be lost. Before the fix, moving focus from the panel to
// Send closed the panel during the click; a layout in which Send moves when the panel closes (the console of 839b86f
// at 320 px) then lost the click and nothing was sent. Checks: focus moving from a recipient checkbox to Send keeps
// the panel open (independent of the layout), and a real click on Send after choosing a recipient posts the message
// with that recipient (320 and 1440 px). Run with Playwright and the installed Chrome; no external host is contacted.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

async function check(browser,width,preferred){
  const page=await browser.newPage({viewport:{width,height:800},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=17;
  const slots=['codex','claude','grok'].map(provider=>({provider_key:provider,display_name:provider[0].toUpperCase()+provider.slice(1),modes:[]}));
  const choices=slots.map(({provider_key},i)=>({provider:provider_key,connection_id:'00000000-0000-4000-8000-00000000000'+(i+1)}));
  const data={first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[{
    id:thread,kind:'chat',name:'Fixture',detail:'',recipients:slots}],message:[],link:[],subscription:[],l0_providers:slots};
  const state=preferred?{thread,revision:1,preferred:choices[1],state:'available',choices}:{thread,revision:0,preferred:null,state:'unset',choices};
  let refreshes=0,holdState=false,releaseState=null;const primaryPosts=[];
  const messages=[],errors=[],unexpected=[];let receiptId=0;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary'){
      refreshes++;
      if(req.method()==='POST'){const q=req.postDataJSON();primaryPosts.push(q);
        Object.assign(state,{revision:state.revision+1,preferred:q.preferred,state:q.preferred?'available':'unset'});}
      return ok(state);
    }
    if(url.pathname==='/change'){
      const q=req.postDataJSON();messages.push(q);
      return ok({id:thread,message_id:++receiptId,delivery_state:'local_receipt',agent_received:false,recipients:q.recipients});
    }
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    const fixtures={'/state':data,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:slots.map(s=>s.provider_key),ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
      '/onboarding':{guide:'Fixture',guide_revision:1,brief:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
      '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},'/vault/status':{state:'ready'},'/handbook':{topics:[]}};
    if(url.pathname==='/state'){refreshes++;if(holdState){holdState=false;await new Promise(done=>{releaseState=done;});}}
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
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]');
    const checkbox=name=>form.getByRole('checkbox',{name,exact:true});  // chips (B2 a) or the panel list
    async function open(){if(await panel.isHidden())await toggle.press('Enter');await checkbox('Codex').waitFor();}
    if(preferred==='invariants'){
      // Invariants of the choice (Codex, X-Hub 08:57Z), with Claude stored as the primary recipient (revision 1).
      const pick=panel.getByRole('combobox',{name:'Hlavný adresát'});
      const key=c=>JSON.stringify([c.provider,c.connection_id]);
      // a) An intentionally empty set stays empty after a refresh and is sent without recipients and without binding.
      await open();
      await page.waitForFunction(()=>document.querySelector('.first-composer input[value=claude]')?.checked===true);
      await checkbox('Claude').uncheck();
      await editor.fill('Synthetic empty choice');
      if(await panel.isVisible()){await toggle.press('Enter');await panel.waitFor({state:'hidden'});}
      await toggle.press('Enter');await checkbox('Codex').waitFor();await page.waitForTimeout(400);
      for(const n of ['Claude','Codex','Grok'])assert.ok(!(await checkbox(n).isChecked()),'empty choice kept: '+n);
      await send.click();await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
      assert.deepEqual(messages.at(-1).recipients,[]);assert.ok(!('primary_preference' in messages.at(-1)),'empty set: no binding');
      // b) A delayed /state between the choice and Send does not overwrite the choice.
      if(await panel.isVisible()){await toggle.press('Enter');await panel.waitFor({state:'hidden'});}
      holdState=true;await toggle.press('Enter');await checkbox('Grok').waitFor();
      await page.waitForFunction(()=>true);
      for(const n of ['Claude','Codex'])if(await checkbox(n).isChecked())await checkbox(n).uncheck();
      await checkbox('Grok').check();
      assert.ok(releaseState,'a /state answer is pending while choosing');releaseState();await page.waitForTimeout(400);
      assert.ok(await checkbox('Grok').isChecked() && !(await checkbox('Claude').isChecked()) && !(await checkbox('Codex').isChecked()),
        'the delayed /state kept the choice');
      await editor.fill('Synthetic delayed state');await send.click();
      await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
      assert.deepEqual(messages.at(-1).recipients,['grok']);assert.ok(!('primary_preference' in messages.at(-1)));
      // c) A manual change of the primary recipient (not yet saved) stays at the same revision; the save sends the
      // revision read from /thread-primary.
      if(await panel.isHidden())await toggle.press('Enter');await pick.waitFor();
      const revision=state.revision;
      await pick.selectOption(key(choices[0]));
      await toggle.press('Enter');await panel.waitFor({state:'hidden'});await toggle.press('Enter');await pick.waitFor();await page.waitForTimeout(400);
      assert.equal(state.revision,revision);assert.equal(await pick.inputValue(),key(choices[0]),'manual primary choice kept at the same revision');
      await panel.getByRole('button',{name:'Uložiť hlavného adresáta'}).press('Enter');
      await panel.getByText('Hlavný adresát je uložený.').waitFor();
      assert.equal(primaryPosts.at(-1).expected_revision,revision,'expected_revision from /thread-primary');
      assert.deepEqual(primaryPosts.at(-1).preferred,choices[0]);
      assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'choice invariants: empty set kept, delayed /state does not overwrite, primary choice kept at its revision');
      return;
    }
    if(preferred){
      // 3. The server's state never overwrites the manual choice in an open composer (CEO rule): Claude is the stored
      // primary recipient; the owner chooses Codex instead; /state and /thread-primary are read again (panel reopened).
      await open();
      await page.waitForFunction(()=>document.querySelector('.first-composer input[value=claude]')?.checked===true);
      await checkbox('Claude').uncheck();await checkbox('Codex').check();
      await editor.fill('Synthetic manual choice');
      const seen=refreshes;
      // Writing moved the focus out of the panel (closed); opening it again reads /state and the primary recipient.
      if(await panel.isVisible()){await toggle.press('Enter');await panel.waitFor({state:'hidden'});}
      await toggle.press('Enter');await checkbox('Codex').waitFor();await page.waitForTimeout(500);
      assert.ok(refreshes>=seen+2,'state and primary recipient were read again');
      assert.ok(await checkbox('Codex').isChecked() && !(await checkbox('Claude').isChecked()),'manual choice kept after the refresh');
      await send.click();
      await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
      assert.deepEqual(messages.at(-1).recipients,['codex']);assert.ok(!('primary_preference' in messages.at(-1)));
      assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'a refresh of /state and the primary recipient keeps the manual choice; sent only to it');
      return;
    }
    // 1. Focus from a recipient checkbox to Send keeps the panel open (no layout change under the pointer).
    await editor.fill('Synthetic focus check');
    await open();await checkbox('Codex').focus();
    await send.focus();
    assert.ok(await panel.isVisible(),'panel stays open when focus moves to Send');
    // Focus elsewhere outside the panel still closes it, as before.
    await editor.focus();
    await panel.waitFor({state:'hidden'});
    // 2. A real click on Send right after choosing a recipient posts the message with it.
    await open();await checkbox('Codex').check();
    await send.click();
    await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
    assert.equal(messages.length,1,'the click on Send was not lost');
    assert.deepEqual(messages[0].recipients,['codex']);
    assert.ok(!('primary_preference' in messages[0]),'a manual choice carries no primary binding');
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
    console.log('PASS',width,'focus to Send keeps the recipient panel open; the click on Send after a choice is not lost');
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [320,1440]){await check(browser,width,false);await check(browser,width,true);await check(browser,width,'invariants');}}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
