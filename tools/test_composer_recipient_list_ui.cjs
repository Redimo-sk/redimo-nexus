// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B2 (a), CEO: the recipients of the first conversation are listed directly after "Adresát:", without a disclosure,
// without "Tento rozhovor" and without a framed panel. Every L0+ manager is one compact entry: checkbox, name (a link
// to the universal agent card, event nexus-agent-card-open), provider and model. The list wraps over the full width.
// The author chooses each recipient explicitly. A manager not available in the conversation is grey,
// disabled and says so. Accessible: a group named "Adresát", named checkboxes and links, keyboard; no overflow at 320,
// 375 and 1440 px and in RTL. A message goes only to the checked managers, with the local-save notice and never a
// silent "sent". Run with Playwright and the installed Chrome; no external host is contacted.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const SAVED_LOCAL='Správa zostáva uložená vo vlákne.';
const CLAIMS=['Doručenie potvrdené','Doručené','Odoslané','Prevzaté'];

async function check(browser,width,rtl){
  const page=await browser.newPage({viewport:{width,height:800},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=17;
  const slots=[{provider_key:'codex',display_name:'Codex',selector_label:'Codex / OpenAI',modes:[]},
    {provider_key:'claude',display_name:'Claude',selector_label:'Claude Code / Anthropic',model:'Opus 5.5',modes:[]},
    {provider_key:'grok',display_name:'Grok',selector_label:'Grok / xAI',modes:[]}];
  const roster=slots.slice(0,2).map(({provider_key,display_name})=>({provider_key,display_name}));  // Grok not in it
  const choices=slots.map(({provider_key},i)=>({provider:provider_key,connection_id:'00000000-0000-4000-8000-00000000000'+(i+1)}));
  const data={first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[{
    id:thread,kind:'chat',name:'Fixture',detail:'',recipients:roster}],message:[],link:[],subscription:[],l0_providers:slots};
  const state={thread,revision:1,preferred:choices[1],state:'available',choices};
  const messages=[],errors=[],unexpected=[];let receiptId=0;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>{sessionStorage.setItem('access','fixture');
    window.__cards=[];document.addEventListener('nexus-agent-card-open',e=>window.__cards.push(e.detail));});
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary'){unexpected.push(url.pathname);return ok(state);}
    if(url.pathname==='/change'){
      const q=req.postDataJSON();messages.push(q);
      return ok({id:thread,message_id:++receiptId,delivery_state:q.recipients.length?'local_receipt':'thread_local',
                 agent_received:false,recipients:q.recipients});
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
    if(rtl)await page.evaluate(()=>{document.documentElement.dir='rtl';});
    const chatTab=page.locator('.nx-box-switch [data-nx-box=chat]');
    const showChat=async()=>{if(await chatTab.isVisible() && await chatTab.getAttribute('aria-pressed')!=='true')await chatTab.click();};
    await showChat();
    const form=page.locator('.first-composer');
    const group=form.getByRole('group',{name:'Adresát:',exact:true});
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]');
    const box=n=>group.getByRole('checkbox',{name:n,exact:true});
    const link=n=>group.getByRole('button',{name:n,exact:true});
    // With the agent card module present the name opens a modal card over the content (B2(b)); the user
    // closes it (Escape) before going on, and focus returns to the name. Without the module nothing opens.
    const closeCard=async()=>{
      const layer=page.locator('.nx-agent-card-layer');
      if(!(await layer.count()))return;
      await page.keyboard.press('Escape');
      await layer.waitFor({state:'detached',timeout:5000});
      assert.equal(await page.evaluate(()=>document.activeElement?.textContent),'Codex','focus returns to the name after the card closes');
    };
    await group.waitFor();
    // 1. No disclosure, no "Tento rozhovor", no framed panel with the heading "Adresát".
    assert.ok(await form.locator('.nx-address-toggle').isHidden(),'no disclosure');
    assert.ok(!(await form.innerText()).includes('Tento rozhovor'),'no "Tento rozhovor"');
    assert.equal(await form.locator('fieldset legend').count(),0,'no framed panel with a heading');
    // 2.–3. "Adresát:" followed by every L0+ manager: checkbox, name and state indicators in a single chip.
    assert.equal((await form.locator('.nx-compose-head > span').innerText()).replace(/\s+/g,' ').trim().slice(0,8),'Adresát:');
    assert.equal(await group.locator('.nx-manager-chip').count(),3,'all three L0+ managers');
    const entry=n=>group.locator('.nx-manager-chip').filter({has:page.getByRole('checkbox',{name:n,exact:true})});
    assert.doesNotMatch(await entry('Claude').innerText(),/Anthropic|Opus 5\.5/);
    assert.doesNotMatch(await entry('Codex').innerText(),/OpenAI/);
    for(const n of ['Codex','Claude']){
      const [a,b]=[await box(n).boundingBox(),await link(n).boundingBox()];
      const container=await entry(n).boundingBox();
      assert.ok([a,b].every(rect=>rect.x>=container.x-1 && rect.x+rect.width<=container.x+container.width+1),n+': checkbox and name share one chip');
    }
    // A previous preference in the server fixture must never select a recipient for this message.
    assert.ok(await box('Claude').isChecked(),'both available recipients are selected independently of the primary');
    assert.ok(await box('Codex').isChecked(),'Codex available by default');
    assert.ok(await box('Grok').isDisabled(),'Grok unavailable');
    assert.equal(await entry('Grok').getAttribute('data-unavailable'),'');
    assert.ok((await entry('Grok').innerText()).includes('Nedostupný'),'Grok says why');
    // 4. The name opens the agent card and leaves the checkbox.
    await link('Codex').click();await closeCard();await showChat();
    // With the card module the composer hands the card the shown name too (f19f1a3); without it the fallback does not.
    const named=await page.evaluate(()=>Boolean(window.NexusAgentCard));
    assert.deepEqual(await page.evaluate(()=>window.__cards),[{agent_id:'codex',provider:'codex',thread,...(named?{name:'Codex'}:{})}]);
    assert.ok(await box('Codex').isChecked(),'the name leaves the checkbox');
    // 7. Keyboard: Space checks, Tab reaches the name link, Enter opens the card.
    await box('Codex').uncheck();await box('Codex').focus();await page.keyboard.press('Space');
    assert.ok(await box('Codex').isChecked(),'Space checks');
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(()=>document.activeElement?.textContent),'Codex');
    await page.keyboard.press('Enter');await closeCard();await showChat();
    assert.equal(await page.evaluate(()=>window.__cards.length),2,'Enter on the name opens the card');
    // 5. Wraps over the full width without overflow (also RTL).
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width,'no horizontal overflow');
    const list=await group.boundingBox(),composer=await form.boundingBox();
    assert.ok(list.x>=composer.x-1 && list.x+list.width<=composer.x+composer.width+1,'list within the composer');
    // Only the manager chosen by keyboard receives a local receipt.
    await box('Claude').uncheck();await editor.fill('Synthetic note for the checked managers');await send.click();
    await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
    assert.deepEqual(messages.at(-1).recipients,['codex']);
    assert.ok(!Object.hasOwn(messages.at(-1),'primary_preference'));
    await page.waitForFunction(t=>document.querySelector('.first-composer .nx-compose-feedback')?.textContent===t,SAVED_LOCAL);
    // Enter sends, Shift+Enter starts a new line (owner's request of 7. 12.).
    const sentBefore=messages.length;
    await editor.fill('Prvý riadok');await editor.press('Shift+Enter');await editor.pressSequentially('druhý');
    assert.equal(messages.length,sentBefore,'Shift+Enter does not send');
    assert.equal(await editor.inputValue(),'Prvý riadok\ndruhý','Shift+Enter adds a line');
    await editor.press('Enter');
    await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
    assert.equal(messages.length,sentBefore+1,'Enter sends once');
    // A file dropped on the conversation is attached through the same limits as the picker; nothing is sent by the drop.
    const drop=(name,size)=>page.evaluate(([n,s])=>{
      const data=new DataTransfer();data.items.add(new File([new Uint8Array(s)],n));
      const area=document.querySelector('.first-composer').closest('.first-conversation') || document.querySelector('.first-composer');
      for(const type of ['dragover','drop'])area.dispatchEvent(new DragEvent(type,{bubbles:true,cancelable:true,dataTransfer:data}));
      return area.hasAttribute('data-nx-drop');
    },[name,size]);
    assert.equal(await drop('poznamka.txt',12),false,'the drop mark is cleared');
    assert.ok((await form.innerText()).includes('poznamka.txt'),'the dropped file is listed');
    await drop('velky.bin',1048577);
    assert.equal(await page.locator('.first-composer .nx-compose-feedback').textContent(),'Najviac 3 prílohy, spolu 1 MiB.');
    assert.ok(!(await form.innerText()).includes('velky.bin'),'a file over the limit is not attached');
    assert.equal(messages.length,sentBefore+1,'a drop sends nothing');
    const body=await page.locator('body').innerText();
    for(const claim of CLAIMS)assert.ok(!body.includes(claim),'no silent delivery claim: '+claim);
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
    console.log('PASS',width,rtl?'rtl':'ltr','Adresát: all L0+ managers listed directly, compact names, card link, explicit recipients, unavailable grey, keyboard, no overflow');
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [320,375,1440])for(const rtl of [false,true])await check(browser,width,rtl);}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
