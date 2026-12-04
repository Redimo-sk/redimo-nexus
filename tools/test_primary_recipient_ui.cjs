// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

async function check(browser,width){
  const page=await browser.newPage({viewport:{width,height:800},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=17;
  const slots=['codex','claude','grok'].map(provider=>({provider_key:provider,display_name:provider[0].toUpperCase()+provider.slice(1),modes:[]}));
  const choices=slots.map(({provider_key},i)=>({provider:provider_key,connection_id:'00000000-0000-4000-8000-00000000000'+(i+1)}));
  const claude=choices[1],code=choices[0];
  const data={first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[{
    id:thread,kind:'chat',name:'Fixture',detail:'',recipients:slots}],message:[],link:[],subscription:[],l0_providers:slots};
  let state={thread,revision:0,preferred:null,state:'unset',choices};
  let readError=0,loseReceipt=false,conflictOnSave=false,receiptId=0;
  const receipts=new Map(),posts=[],messages=[],unexpected=[],errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary'){
      if(req.method()==='GET'){
        assert.equal(url.search,'?thread='+thread);
        return readError?r.fulfill({status:readError,json:{}}):ok(state);
      }
      const q=req.postDataJSON();posts.push(q);
      assert.deepEqual(Object.keys(q).sort(),['confirm','expected_revision','preferred','request_id','thread']);
      assert.equal(q.thread,thread);assert.equal(q.confirm,true);assert.match(q.request_id,/^[0-9a-f-]{36}$/);
      if(conflictOnSave){state={...state,revision:state.revision+1};conflictOnSave=false;}
      if(q.expected_revision!==state.revision)return r.fulfill({status:409,json:{error:'revision_conflict'}});
      assert.ok(q.preferred===null || state.choices.some(c=>c.provider===q.preferred.provider && c.connection_id===q.preferred.connection_id));
      state={...state,revision:state.revision+1,preferred:q.preferred,state:q.preferred?'available':'unset'};
      return ok(state);
    }
    if(url.pathname==='/change'){
      const q=req.postDataJSON();messages.push(q);assert.equal(q.action,'message');assert.equal(q.thread,thread);
      const old=receipts.get(q.request_id);
      if(old){assert.deepEqual(q,old.q);return ok(old.receipt);}
      if(q.primary_preference && (state.state!=='available' || q.primary_preference.connection_id!==state.preferred.connection_id ||
        q.primary_preference.revision!==state.revision))return r.fulfill({status:409,json:{error:'recipient_unavailable'}});
      const receipt={id:thread,message_id:++receiptId,delivery_state:'local_receipt',agent_received:false,recipients:q.recipients};
      receipts.set(q.request_id,{q,receipt});
      if(loseReceipt){loseReceipt=false;return r.fulfill({status:503,json:{}});}
      return ok(receipt);
    }
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    const fixtures={'/state':data,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:slots.map(s=>s.provider_key),ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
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
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]');
    const pick=panel.getByRole('combobox',{name:'Hlavný adresát'}),save=panel.getByRole('button',{name:'Uložiť hlavného adresáta'});
    const checkbox=name=>form.getByRole('checkbox',{name,exact:true});  // chips (B2 a) or the panel list
    const key=c=>JSON.stringify([c.provider,c.connection_id]);
    // B2 (a), CEO: no disclosure; the list and the primary recipient's setting are always shown. reread() is what
    // opening the former panel did: entering the recipient list reads /state and /thread-primary again.
    async function open(){await pick.waitFor();}
    async function reread(){await editor.focus();await checkbox('Codex').focus();}
    // The selection: the checked managers (chips of B2 a, or the panel list); '' is no direct recipient (formerly 'Tento rozhovor').
    async function selection(name){await page.waitForFunction(n=>[...document.querySelectorAll('.first-composer input[type=checkbox]:checked')].map(b=>b.getAttribute('aria-label')).join(', ')===n,name);}
    async function sent(){await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');}
    await open();await pick.selectOption(key(claude));await save.press('Enter');await selection('Claude');
    await page.reload();await selection('Claude');
    // The former toggle label is gone (CEO); the chosen manager is visible in the list itself.
    const display=form.locator('.nx-recipient-list');
    assert.ok(await display.evaluate(el=>el.getBoundingClientRect().width>12 && getComputedStyle(el).clipPath==='none'));
    await editor.fill('Bound message');loseReceipt=true;await send.click();await form.getByText('Databáza je dočasne nedostupná. Skús požiadavku neskôr.').waitFor();
    assert.equal(await editor.inputValue(),'Bound message');
    await send.click();await sent();assert.equal(receipts.size,1);assert.deepEqual(messages[0],messages[1]);
    assert.deepEqual(messages[0].primary_preference,{...claude,revision:1});

    await open();await checkbox('Claude').uncheck();await editor.fill('Explicit empty');
    await open();await pick.selectOption(key(code));await save.press('Enter');
    await panel.getByText('Hlavný adresát je uložený.').waitFor();await selection('');
    assert.equal(await editor.inputValue(),'Explicit empty');await send.click();await sent();await selection('Codex');
    assert.deepEqual(messages.at(-1).recipients,[]);assert.ok(!('primary_preference' in messages.at(-1)));

    await open();await checkbox('Claude').check();await checkbox('Grok').check();await editor.fill('Team');
    await send.click();await sent();await selection('Codex');
    assert.deepEqual(messages.at(-1).recipients,['claude','codex','grok']);assert.ok(!('primary_preference' in messages.at(-1)));
    assert.deepEqual(data.item[0].recipients.map(x=>x.provider_key),['codex','claude','grok']);

    await editor.fill('Keep this draft');
    const replacement={provider:code.provider,connection_id:'00000000-0000-4000-8000-000000000004'};
    state={...state,revision:3,state:'unavailable',choices:[replacement,claude,choices[2]]};
    await send.click();await panel.getByText('Uložené spojenie hlavného adresáta je nedostupné.').waitFor();
    assert.equal(await editor.inputValue(),'Keep this draft');assert.equal(await pick.inputValue(),key(code));
    assert.equal(await pick.evaluate(el=>el.selectedOptions[0].disabled),true,await pick.evaluate(el=>JSON.stringify([...el.options].map(o=>[o.value,o.selected,o.disabled]))));
    assert.equal(await pick.locator('option').allTextContents().then(names=>names.some(n=>n.includes(replacement.connection_id))),true);
    const attempts=messages.length;await send.click();assert.equal(messages.length,attempts);
    await open();await checkbox('Claude').check();await selection('Claude');await send.click();await sent();
    assert.deepEqual(messages.at(-1).recipients,['claude']);assert.ok(!('primary_preference' in messages.at(-1)));

    await open();await pick.selectOption('');conflictOnSave=true;await save.press('Enter');
    await panel.getByText('Uloženie hlavného adresáta sa nepotvrdilo. Skontroluj aktuálny výber.').waitFor();
    assert.equal(await pick.inputValue(),key(code));
    await pick.selectOption('');await save.press('Enter');await selection('');assert.equal(state.preferred,null);
    await editor.focus();
    readError=403;await reread();await panel.getByText('Hlavného adresáta sa nepodarilo overiť.').waitFor();
    assert.equal(await save.isDisabled(),true);
    readError=503;await panel.getByRole('button',{name:'Obnoviť stav',exact:true}).press('Enter');
    await panel.getByText('Hlavného adresáta sa nepodarilo overiť.').waitFor();
    readError=0;await panel.getByRole('button',{name:'Obnoviť stav',exact:true}).press('Enter');
    await page.waitForFunction(()=>!document.querySelector('.nx-primary-choice select').disabled);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);assert.equal(posts.length,4);
    console.log('PASS',width,'stored exact connection, keyboard, reload, idempotent retry, local/team override, stale generation and draft preservation');
  }finally{await page.close();}
}
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [320,1440])await check(browser,width);}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
