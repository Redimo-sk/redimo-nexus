// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The click on Send while the recipient panel is open must not be lost. Before the fix, moving focus from the panel to
// Send closed the panel during the click; a layout in which Send moves when the panel closes (the console of 839b86f
// at 320 px) then lost the click and nothing was sent. Checks: focus moving from a recipient checkbox to Send keeps
// the panel open (independent of the layout), and a real click on Send after choosing a recipient posts the message
// with that recipient (320 and 1440 px). Run with Playwright and the installed Chrome; no external host is contacted.
//
// Refreshes (R7 K5): every refresh changes what the server answers, and the test waits until the change is visible.
// /state changes the members of the conversation (Mistral joins or leaves); /thread-primary adds or removes a choice
// of the primary recipient at the same revision. /state and /thread-primary are counted separately. No fixed waits.
// Every scenario runs on its own; a failure is reported and the next scenario still runs (exit code 1 at the end).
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
  const slots=['codex','claude','grok','mistral'].map(provider=>({provider_key:provider,display_name:provider[0].toUpperCase()+provider.slice(1),modes:[]}));
  const connection=i=>'00000000-0000-4000-8000-00000000000'+(i+1);
  const choices=slots.map(({provider_key},i)=>({provider:provider_key,connection_id:connection(i)}));
  // Members of the conversation: Mistral is an L0+ manager outside it until a refresh changes that.
  let roster=['codex','claude','grok'];
  const base=choices.slice(0,3);
  const state=preferred?{thread,revision:1,preferred:choices[1],state:'available',choices:[...base]}
    :{thread,revision:0,preferred:null,state:'unset',choices:[...base]};
  const stateAnswer=()=>({first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[{
    id:thread,kind:'chat',name:'Fixture',detail:'',recipients:slots.filter(s=>roster.includes(s.provider_key))}],
    message:[],link:[],subscription:[],l0_providers:slots});
  let stateReads=0,primaryReads=0,holdState=false,releaseState=null;const primaryPosts=[];
  const messages=[],errors=[],unexpected=[];let receiptId=0;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary'){
      if(req.method()==='POST'){const q=req.postDataJSON();primaryPosts.push(q);
        Object.assign(state,{revision:state.revision+1,preferred:q.preferred,state:q.preferred?'available':'unset'});}
      else primaryReads++;
      return ok(JSON.parse(JSON.stringify(state)));
    }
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
    const form=page.locator('.first-composer'),panel=form.locator('.nx-address-panel');
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]');
    const checkbox=name=>form.getByRole('checkbox',{name,exact:true});
    const pick=panel.getByRole('combobox',{name:'Hlavný adresát'});
    const key=c=>JSON.stringify([c.provider,c.connection_id]);
    async function open(){await checkbox('Codex').waitFor();}
    // The next refresh answers with different members (Mistral joins or leaves) and with one more or one less
    // choice of the primary recipient at the same revision. Returns the expected visible state.
    function changeServer(){
      const joined=!roster.includes('mistral');
      roster=joined?[...roster,'mistral']:roster.filter(k=>k!=='mistral');
      state.choices=joined?[...base,choices[3]]:[...base];
      return {joined,options:state.choices.length+1};
    }
    // /state processed: Mistral is (un)available as the server said; /thread-primary processed: the choices shown.
    async function shown({joined,options}){
      await until(async()=>(await checkbox('Mistral').isDisabled())===!joined &&
        (await form.locator('.nx-recipient[data-unavailable] input[value=mistral]').count())===(joined?0:1),
        'members from /state shown (Mistral '+(joined?'joined':'left')+')');
      await until(async()=>(await pick.locator('option').count())===options,'choices from /thread-primary shown');
    }
    // Entering the list from the editor reads /state and /thread-primary again (B2 a: there is no disclosure).
    async function reread(){
      const s=stateReads,p=primaryReads,expected=changeServer();
      await editor.focus();await checkbox('Codex').focus();
      await until(()=>stateReads>s,'/state read again');await until(()=>primaryReads>p,'/thread-primary read again');
      await shown(expected);
    }
    async function sent(){await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');}
    const only=async picked=>{for(const n of ['Claude','Codex','Grok','Mistral'])
      assert.equal(await checkbox(n).isChecked(),picked.includes(n),'choice kept: '+n);};
    if(preferred==='invariants'){
      // Invariants of the choice (Codex, X-Hub 08:57Z), with Claude stored as the primary recipient (revision 1).
      // a) An intentionally empty set stays empty after a processed refresh and is sent without recipients and binding.
      await open();
      await page.waitForFunction(()=>document.querySelector('.first-composer input[value=claude]')?.checked===true);
      await checkbox('Claude').uncheck();
      await editor.fill('Synthetic empty choice');
      await reread();
      await only([]);
      await send.click();await sent();
      assert.deepEqual(messages.at(-1).recipients,[]);assert.ok(!('primary_preference' in messages.at(-1)),'empty set: no binding');
      // b) A /state answer requested before the choice and delivered after it does not overwrite the choice.
      let expected=changeServer();
      const s=stateReads;await editor.focus();holdState=true;await checkbox('Grok').focus();
      await until(()=>releaseState!==null && stateReads>s,'a /state answer is pending while choosing');
      for(const n of ['Claude','Codex'])if(await checkbox(n).isChecked())await checkbox(n).uncheck();
      await checkbox('Grok').check();
      releaseState();releaseState=null;
      await shown(expected);
      await only(['Grok']);
      await editor.fill('Synthetic delayed state');await send.click();await sent();
      assert.deepEqual(messages.at(-1).recipients,['grok']);assert.ok(!('primary_preference' in messages.at(-1)));
      // c) A manual change of the primary recipient (not yet saved) survives a processed refresh at the same
      // revision; the save sends the revision read from /thread-primary.
      await pick.waitFor();
      let revision=state.revision;
      await pick.selectOption(key(choices[0]));
      await reread();
      assert.equal(state.revision,revision);assert.equal(await pick.inputValue(),key(choices[0]),'manual primary choice kept at the same revision');
      await panel.getByRole('button',{name:'Uložiť hlavného adresáta'}).press('Enter');
      await panel.getByText('Hlavný adresát je uložený.').waitFor();
      assert.equal(primaryPosts.at(-1).expected_revision,revision,'expected_revision from /thread-primary');
      assert.deepEqual(primaryPosts.at(-1).preferred,choices[0]);
      // d) Order: choice -> delayed /state -> save of the primary recipient. The recipients and the primary recipient
      // are chosen first; a refresh starts, its /state answer arrives late and is processed; only then the primary
      // recipient is saved. Both choices are kept and the save carries the revision read before.
      revision=state.revision;
      for(const n of ['Claude','Codex','Grok','Mistral'])if(await checkbox(n).isChecked())await checkbox(n).uncheck();
      await checkbox('Claude').check();await checkbox('Grok').check();
      await pick.selectOption(key(choices[2]));
      expected=changeServer();
      const s2=stateReads,p2=primaryReads;await editor.focus();holdState=true;await checkbox('Codex').focus();
      await until(()=>releaseState!==null && stateReads>s2,'the /state answer is held after the choice');
      await until(()=>primaryReads>p2,'/thread-primary read again');
      await until(async()=>(await pick.locator('option').count())===expected.options,'choices from /thread-primary shown');
      releaseState();releaseState=null;
      await shown(expected);
      await only(['Claude','Grok']);
      assert.equal(state.revision,revision);assert.equal(await pick.inputValue(),key(choices[2]),'primary choice kept after the delayed /state');
      const posts=primaryPosts.length;
      await panel.getByRole('button',{name:'Uložiť hlavného adresáta'}).press('Enter');
      await panel.getByText('Hlavný adresát je uložený.').waitFor();
      assert.equal(primaryPosts.length,posts+1,'one save');
      assert.equal(primaryPosts.at(-1).expected_revision,revision,'save after the delayed /state: expected_revision read before');
      assert.deepEqual(primaryPosts.at(-1).preferred,choices[2]);
      await only(['Claude','Grok']);
      await editor.fill('Synthetic order check');await send.click();await sent();
      assert.deepEqual([...messages.at(-1).recipients].sort(),['claude','grok']);
      assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'choice invariants: empty set kept, delayed /state does not overwrite, primary choice kept at its revision,',
        'choice -> delayed /state -> save keeps both choices');
      return;
    }
    if(preferred){
      // 3. The server's state never overwrites the manual choice in an open composer (CEO rule): Claude is the stored
      // primary recipient; the owner chooses Codex instead; /state and /thread-primary are read again and processed.
      await open();
      await page.waitForFunction(()=>document.querySelector('.first-composer input[value=claude]')?.checked===true);
      await checkbox('Claude').uncheck();await checkbox('Codex').check();
      await editor.fill('Synthetic manual choice');
      await reread();
      await only(['Codex']);
      await send.click();await sent();
      assert.deepEqual(messages.at(-1).recipients,['codex']);assert.ok(!('primary_preference' in messages.at(-1)));
      assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'a processed refresh of /state and the primary recipient keeps the manual choice; sent only to it');
      return;
    }
    // 1. Focus from a recipient checkbox to Send keeps the panel open (no layout change under the pointer).
    await editor.fill('Synthetic focus check');
    await open();await checkbox('Codex').focus();
    await send.focus();
    assert.ok(await panel.isVisible(),'panel stays open when focus moves to Send');
    // Without a disclosure (CEO, B2 a) the list stays visible when focus leaves it.
    await editor.focus();
    assert.ok(await form.locator('.nx-recipient-list').isVisible(),'the recipient list stays visible');
    // 2. A real click on Send right after choosing a recipient posts the message with it.
    await open();await checkbox('Codex').check();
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
