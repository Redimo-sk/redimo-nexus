// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The click on Send while the recipient panel is open must not be lost. Before the fix, moving focus from the panel to
// Send closed the panel during the click; a layout in which Send moves when the panel closes (the console of 839b86f
// at 320 px) then lost the click and nothing was sent. Checks: focus moving from a recipient checkbox to Send keeps
// the panel open (independent of the layout), and a real click on Send after choosing a recipient posts the message
// with that recipient (320 and 1440 px). Run with Playwright and the installed Chrome; no external host is contacted.
//
// The first conversation reads /state when the tab becomes visible. Verify each response in the rendered chips.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

async function until(cond,label,ms=7500){
  const end=Date.now()+ms;
  while(!(await cond())){
    if(Date.now()>end)throw new assert.AssertionError({message:'timeout: '+label});
    await new Promise(done=>setTimeout(done,25));
  }
}

async function check(browser,width,preferred){
  const page=await browser.newPage({viewport:{width,height:800},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=17;
  const slots=['codex','claude','grok'].map(provider=>({provider_key:provider,display_name:provider[0].toUpperCase()+provider.slice(1),modes:[]}));
  let revision=0,roster=['codex','claude','grok'];
  const stateAnswer=()=>({first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[{
    id:thread,kind:'chat',name:'Fixture',detail:'',recipients:slots.filter(s=>roster.includes(s.provider_key)).map(s=>
      s.provider_key==='codex' && revision ? {...s,display_name:'Codex r'+revision}:s)}],
    message:[],link:[],subscription:[],l0_providers:slots.map(s=>({...s,model:'fixture-'+revision}))});
  let stateReads=0,holdState=false,releaseState=null;
  const messages=[],errors=[],unexpected=[];let receiptId=0;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/change'){
      const q=req.postDataJSON();messages.push(q);
      return ok({id:thread,message_id:++receiptId,delivery_state:'local_receipt',agent_received:false,recipients:q.recipients});
    }
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    const fixtures={'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:slots.map(s=>s.provider_key),ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
      '/onboarding':{guide:'Fixture',guide_revision:1,brief:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
      '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},'/vault/status':{state:'ready'},'/handbook':{topics:[]}};
    if(url.pathname==='/state'){
      // The answer carries the members at the time of the request, also when it is delivered late.
      stateReads++;const answer=stateAnswer();
      if(holdState){holdState=false;await new Promise(done=>{releaseState=done;});}
      return ok(answer);
    }
    if(Object.hasOwn(fixtures,url.pathname))return ok(fixtures[url.pathname]);
    const name=url.pathname.slice(1)||'index.html';
    if(/^[a-z0-9._-]+$/i.test(name)){
      try{return await r.fulfill({contentType:mime[name.split('.').at(-1)]||'application/octet-stream',body:await fs.readFile(path.join(root,name))});}catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  try{
    await page.goto(origin);
    const form=page.locator('.first-composer');
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]');
    const checkbox=name=>form.getByRole('checkbox',name==='Codex'?{name:/^Codex(?: r[0-9]+)?$/}:{name,exact:true});
    async function open(){await checkbox('Codex').waitFor();}
    function changeServer(){return ++revision;}
    async function shown(expected){
      await until(async()=>await form.getByRole('checkbox',{name:'Codex r'+expected,exact:true}).count()===1,
        'the changed /state is rendered');
    }
    function refresh(){return page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));}
    async function reread(){
      const count=stateReads,expected=changeServer();
      await refresh();
      await until(()=>stateReads>count,'/state read again');await shown(expected);
    }
    async function sent(){await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');}
    const only=async picked=>{for(const n of ['Claude','Codex','Grok'])
      assert.equal(await checkbox(n).isChecked(),picked.includes(n),'choice kept: '+n);};
    if(preferred==='invariants'){
      // a) Unchecking the final available recipient chooses the complete available set.
      await open();
      await checkbox('Claude').uncheck();await checkbox('Grok').uncheck();await checkbox('Codex').press('Space');
      await editor.fill('Synthetic all available');
      await reread();
      await only(['Claude','Codex','Grok']);
      await send.click();await sent();
      assert.deepEqual(messages.at(-1).recipients,['claude','codex','grok']);assert.ok(!('primary_preference' in messages.at(-1)),'empty set: no binding');
      // b) A /state answer requested before the choice and delivered after it does not overwrite the choice.
      let expected=changeServer();
      const s=stateReads;await editor.focus();holdState=true;await refresh();
      await until(()=>releaseState!==null && stateReads>s,'a /state answer is pending while choosing');
      for(const n of ['Claude','Codex'])if(await checkbox(n).isChecked())await checkbox(n).uncheck();
      await checkbox('Grok').check();
      releaseState();releaseState=null;
      await shown(expected);
      await only(['Grok']);
      await editor.fill('Synthetic delayed state');await send.click();await sent();
      assert.deepEqual(messages.at(-1).recipients,['grok']);assert.ok(!('primary_preference' in messages.at(-1)));
      // Preserve both chosen recipients after processing a held /state response.
      await checkbox('Claude').check();await checkbox('Grok').check();await checkbox('Codex').uncheck();
      expected=changeServer();
      const s2=stateReads;await editor.focus();holdState=true;await refresh();
      await until(()=>releaseState!==null && stateReads>s2,'the /state answer is held after the choice');
      releaseState();releaseState=null;
      await shown(expected);
      await only(['Claude','Grok']);
      await editor.fill('Synthetic order check');await send.click();await sent();
      assert.deepEqual([...messages.at(-1).recipients].sort(),['claude','grok']);
      await checkbox('Grok').check();await editor.fill('Synthetic unavailable recipient');
      roster=roster.filter(k=>k!=='grok');await reread();
      const before=messages.length;
      assert.ok(await checkbox('Grok').isDisabled());
      await send.click();
      assert.equal(messages.length,before);
      assert.equal(await editor.inputValue(),'Synthetic unavailable recipient');
      roster=['codex'];await reread();
      assert.ok(await checkbox('Codex').isChecked(),'show the remaining recipient for explicit review');
      await send.click();assert.equal(messages.length,before);
      await form.getByRole('button',{name:'Použiť dostupný výber'}).click();
      await only(['Codex']);await send.click();await sent();
      assert.deepEqual(messages.at(-1).recipients,['codex']);
      assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'all/manual choices survive delayed /state; unavailable recipient blocks send and keeps draft');
      return;
    }
    if(preferred){
      // The visible tab refresh must preserve the owner's explicit selection.
      await open();
      await checkbox('Codex').check();await checkbox('Claude').uncheck();await checkbox('Grok').uncheck();
      await editor.fill('Synthetic manual choice');
      await reread();
      await only(['Codex']);
      await send.click();await sent();
      assert.equal(messages.length,1);assert.deepEqual(messages[0].recipients,['codex']);assert.ok(!('primary_preference' in messages.at(-1)));
      assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'a processed /state refresh preserves the manual choice; one click submits only to it');
      return;
    }
    // 1. Focus from a recipient checkbox to Send keeps the panel open (no layout change under the pointer).
    await editor.fill('Synthetic focus check');
    await open();await checkbox('Codex').focus();
    await send.focus();
    assert.ok(await form.locator('.nx-manager-chips').isVisible(),'panel stays open when focus moves to Send');
    // Without a disclosure (CEO, B2 a) the list stays visible when focus leaves it.
    await editor.focus();
    assert.ok(await form.locator('.nx-manager-chips').isVisible(),'the recipient list stays visible');
    // 2. A real click on Send right after choosing a recipient posts the message with it.
    await open();await checkbox('Codex').check();await checkbox('Claude').uncheck();await checkbox('Grok').uncheck();
    await send.click();await sent();
    assert.equal(messages.length,1,'the click on Send was not lost');
    assert.deepEqual(messages[0].recipients,['codex']);
    assert.ok(!('primary_preference' in messages[0]),'a manual choice carries no primary binding');
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
    console.log('PASS',width,'focus to Send keeps the recipient panel open; the click on Send after a choice is not lost');
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  let failed=0;
  try{
    for(const width of [320,1440])for(const scenario of [false,true,'invariants']){
      try{await check(browser,width,scenario);}
      catch(err){failed++;console.log('FAIL',width,scenario===false?'send click':scenario===true?'manual choice':'invariants',String(err.message||err).split('\n')[0]);}
    }
  }finally{await browser.close();}
  if(failed){console.error(failed+' scenario(s) failed');process.exitCode=1;}
})().catch(err=>{console.error(err);process.exitCode=1;});
