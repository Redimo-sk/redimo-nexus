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
  let refreshes=0;
  const messages=[],errors=[],unexpected=[];let receiptId=0;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary'){refreshes++;return ok(state);}
    if(url.pathname==='/change'){
      const q=req.postDataJSON();messages.push(q);
      return ok({id:thread,message_id:++receiptId,delivery_state:'local_receipt',agent_received:false,recipients:q.recipients});
    }
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    const fixtures={'/state':data,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:slots.map(s=>s.provider_key),ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
      '/onboarding':{guide:'Fixture',guide_revision:1,brief:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
      '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},'/vault/status':{state:'ready'},'/handbook':{topics:[]}};
    if(url.pathname==='/state')refreshes++;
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
    const checkbox=name=>panel.getByRole('checkbox',{name,exact:true});
    async function open(){if(await panel.isHidden())await toggle.press('Enter');await checkbox('Codex').waitFor();}
    if(preferred){
      // 3. The server's state never overwrites the manual choice in an open composer (CEO rule): Claude is the stored
      // primary recipient; the owner chooses Codex instead; /state and /thread-primary are read again (panel reopened).
      await open();
      await page.waitForFunction(()=>document.querySelector('.first-composer .nx-address-panel input[value=claude]')?.checked===true);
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
  try{for(const width of [320,1440]){await check(browser,width,false);await check(browser,width,true);}}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
