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
  let nominated=['claude'],quotaFresh=true;
  const observed=new Date().toISOString(),resetAt=new Date(Date.now()+3600000).toISOString();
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
    if(url.pathname==='/provider' && req.method()==='POST' && req.postDataJSON().action==='status')return ok({state:'unavailable'});
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    const fixtures={'/state':data,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:nominated.length,manager_providers:nominated,ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
      '/agent-readiness':{agents:[{id:'local-claude',provider:'claude',role:'L0+',state:'ready',limits:[{
        window:'weekly',used_percent:37,reset_at:resetAt,observed_at:observed,source:'device_app',freshness:quotaFresh?'fresh':'stale'}]}]},
      '/subscription-calendar':{plans:[{provider:'claude',plan:'Verified plan',source:'portal',plan_verified:quotaFresh,agents:[{key:'local-claude'}]},
        {provider:'claude',plan:'Different owner',source:'portal',plan_verified:true,agents:[{key:'other'}]}]},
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
    const checkbox=name=>form.getByRole('checkbox',{name,exact:true});
    const key=c=>JSON.stringify([c.provider,c.connection_id]);
    async function open(){if(await panel.isHidden())await toggle.press('Enter');await pick.waitFor();}
    async function selection(name){await page.waitForFunction(n=>{
      const inputs=[...document.querySelectorAll('.first-composer .nx-manager-chips input')];
      return inputs.length && (inputs.filter(i=>i.checked).map(i=>i.labels[0].textContent).join(', ') || 'Tento rozhovor')===n;
    },name);}
    async function sent(){await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');}
    await checkbox('Claude').waitFor();
    assert.equal(await form.getByRole('checkbox').count(),1);
    nominated=['claude','codex'];await page.reload();await checkbox('Codex').waitFor();
    assert.equal(await form.getByRole('checkbox').count(),2);
    nominated=['claude','codex','grok'];data.item[0].recipients=slots.slice(0,2);await page.reload();
    await checkbox('Grok').waitFor();assert.equal(await checkbox('Grok').isDisabled(),true);
    data.item[0].recipients=slots;await page.reload();await checkbox('Grok').waitFor();
    assert.deepEqual(await form.locator('.nx-manager-chip label').allTextContents(),['Claude','Codex','Grok']);
    assert.equal(await toggle.textContent(),'Tento rozhovor');
    assert.equal(await editor.getAttribute('id'),await form.locator('label.nx-editor-name').getAttribute('for'));
    assert.equal(await form.getByRole('textbox',{name:'Správa',exact:true}).count(),1);
    const more=form.locator('button[data-manager=claude]'),context=form.locator('.nx-manager-context');
    await editor.fill('Read the limits');await more.focus();await more.press('Enter');
    const limits=context.getByRole('button',{name:'Limity',exact:true});
    assert.equal(await limits.evaluate(n=>n===document.activeElement),true);
    await limits.press('Enter');await context.getByText(/37\s*%/).waitFor();
    await context.getByText('Verified plan').waitFor();assert.equal(await context.getByText('Different owner').count(),0);
    quotaFresh=false;await context.getByRole('button',{name:'Obnoviť stav'}).press('Enter');
    await context.getByText('Údaj zatiaľ nie je napojený.').first().waitFor();
    assert.equal(await context.getByText('Verified plan').count(),0);assert.equal(await context.getByText(/37\s*%/).count(),0);
    await page.keyboard.press('Escape');assert.equal(await more.evaluate(n=>n===document.activeElement),true);
    await more.press('Enter');await context.getByRole('button',{name:'Nastavenia manažéra'}).press('Enter');
    const account=page.locator('select[name=manager_account]');await account.waitFor();assert.equal(await account.inputValue(),'claude');
    assert.equal(await editor.inputValue(),'Read the limits');
    const chatBox=page.locator('.nx-box-switch button[data-nx-box=chat]');
    if(await chatBox.isVisible())await chatBox.click();
    await editor.fill('');
    await checkbox('Claude').check();await selection('Claude');
    if(process.env.NEXUS_UI_EVIDENCE){
      await form.screenshot({path:path.join(process.env.NEXUS_UI_EVIDENCE,'composer-reduced-'+width+'.png')});
      await page.emulateMedia({reducedMotion:'no-preference'});
      await form.screenshot({path:path.join(process.env.NEXUS_UI_EVIDENCE,'composer-'+width+'.png')});
      await page.emulateMedia({reducedMotion:'reduce'});
    }
    const display=toggle.locator('span');
    assert.ok(await display.evaluate(el=>el.getBoundingClientRect().width>12 && getComputedStyle(el).clipPath==='none'));
    await editor.fill('Bound message');loseReceipt=true;await send.click();await form.getByText('Databáza je dočasne nedostupná. Skús požiadavku neskôr.').waitFor();
    assert.equal(await editor.inputValue(),'Bound message');
    await send.click();await sent();assert.equal(receipts.size,1);assert.deepEqual(messages[0],messages[1]);
    assert.deepEqual(messages[0].recipients,['claude']);assert.ok(!('primary_preference' in messages[0]));

    await checkbox('Claude').check();await checkbox('Codex').check();await checkbox('Grok').check();await editor.fill('Team');
    await send.click();await sent();
    assert.deepEqual(messages.at(-1).recipients,['claude','codex','grok']);
    await checkbox('Claude').uncheck();await checkbox('Codex').uncheck();await checkbox('Grok').uncheck();
    await selection('Tento rozhovor');await editor.fill('Explicit empty');await send.click();await sent();
    assert.deepEqual(messages.at(-1).recipients,[]);
    for(const lang of ['en','cs','de','es','fr','hu','it','pl','ru','zh','ar']){
      const dict=JSON.parse(await fs.readFile(path.join(root,'console-'+lang+'.json'),'utf8'));
      await page.locator('[data-page-language='+lang+']').evaluate(a=>a.click());
      await form.getByRole('button',{name:dict['Tento rozhovor'],exact:true}).waitFor();
      await more.press('Enter');
      await context.getByRole('button',{name:dict['Nastavenia manažéra'],exact:true}).waitFor();
      await page.keyboard.press('Escape');assert.equal(await more.evaluate(n=>n===document.activeElement),true);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    }
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);assert.equal(posts.length,0);
    console.log('PASS',width,'nominated chips, manager menu, keyboard, idempotent retry, chip and team recipients');
  }finally{await page.close();}
}
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [320,1440])await check(browser,width);}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
