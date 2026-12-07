// SPDX-License-Identifier: AGPL-3.0-only
// Run with the installed Chrome and Playwright. The first conversation and its account settings use their normal entry points.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

async function check(browser,width){
  const origin='https://owner.invalid',thread=17,root=path.join(__dirname,'../foundation');
  const page=await browser.newPage({viewport:{width,height:800},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const slots=[['codex','Codex / OpenAI'],['claude','Claude'],['grok','Grok']].map(([provider_key,display_name])=>({provider_key,display_name,modes:[]}));
  Object.assign(slots[1],{selector_label:'Claude Code / Anthropic',model:'Fixture model'});
  const chat={kind:'chat',id:thread,name:'Fixture',detail:'',archived:false,recipients:slots.slice(0,2)};
  const state={first:thread,mode:'owner-mariadb',onboarding:true,ai_manager_messages:true,
    item:[chat],kind:[{code:'chat',label:'Rozhovory'}],message:[],link:[],subscription:[],l0_providers:slots};
  const setup={revision:1,manager_providers:slots.map(s=>s.provider_key),managers_target:3,ready_providers:['claude','codex'],nodes_target:1,verified_nodes:1,path:'new'};
  const fixtures={'/state':state,'/setup':setup,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
    '/onboarding':{guide:'Fixture',guide_revision:1,attempts:[],brief:'Fixture'},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
    '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},
    '/vault/status':{state:'ready'},'/handbook':{topics:[]},'/agent-readiness':{agents:[]},'/subscription-calendar':{items:[]}};
  const mime={html:'text/html',js:'text/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  const messages=[],errors=[],unexpected=[];
  const receipts=new Map();
  let primaryRequests=0,rejectNext=false,loseNextReceipt=false;
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  page.on('pageerror',err=>errors.push(err.message));
  await page.route('**/*',async r=>{
    const url=new URL(r.request().url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary'){
      primaryRequests++;
      return ok({thread,revision:9,state:'available',preferred:{provider:'claude',connection_id:'11111111-1111-4111-8111-111111111111'},choices:[]});
    }
    if(url.pathname==='/change'){
      const q=r.request().postDataJSON();messages.push(q);
      if(rejectNext){rejectNext=false;return r.fulfill({status:404,json:{error:'ai_messages_disabled'}});}
      if(!receipts.has(q.request_id)){
        receipts.set(q.request_id,{id:thread,message_id:receipts.size+1,delivery_state:'local_receipt',agent_received:false,recipients:q.recipients});
      }
      if(loseNextReceipt){loseNextReceipt=false;return r.abort('failed');}
      return ok(receipts.get(q.request_id));
    }
    if(r.request().method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    if(Object.hasOwn(fixtures,url.pathname))return ok(fixtures[url.pathname]);
    const file=url.pathname.slice(1)||'index.html';
    if(/^[\w.-]+$/.test(file)){
      try{return r.fulfill({body:await fs.readFile(path.join(root,file)),contentType:mime[file.split('.').at(-1)]||'application/octet-stream'});}catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  try{
    await page.goto(origin);
    const form=page.locator('.first-composer'),editor=form.locator('textarea'),send=form.getByRole('button',{name:/Odoslať správu|Uložiť správu/});
    const group=form.getByRole('group',{name:'Adresát:'});
    const checkbox=name=>group.getByRole('checkbox',{name,exact:true});
    const codex=checkbox('Codex / OpenAI'),claude=checkbox('Claude'),grok=checkbox('Grok');
    const chatTab=page.locator('.nx-box-switch [data-nx-box=chat]');
    const showChat=async()=>{if(await chatTab.isVisible())await chatTab.click();};
    await showChat();
    await grok.waitFor();assert.ok(await grok.isDisabled());
    const chip=key=>group.locator('.nx-manager-chip[data-provider="'+key+'"]');
    assert.equal(await group.getByRole('checkbox').count(),3);
    const reason=chip('grok').locator('.nx-recipient-state');
    assert.ok(await reason.isVisible());
    assert.equal(await reason.innerText(),'Nedostupný');
    assert.equal(await grok.getAttribute('aria-describedby'),await reason.getAttribute('id'));
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.doesNotMatch(await chip('claude').innerText(),/Anthropic|Fixture model/);
    assert.equal(await form.locator('select,legend,.nx-address-toggle,.nx-primary-choice,.nx-compose-warning').count(),0);
    assert.doesNotMatch(await form.innerText(),/Tento rozhovor|Hlavný adresát|Nepíšte sem údaje klientov/);
    assert.equal(await editor.getAttribute('aria-describedby'),null);
    assert.equal(await form.locator('input:checked').count(),2);
    assert.equal(await form.getByText('Adresát:',{exact:true}).count(),1);
    const positions=await group.locator('.nx-manager-chip').evaluateAll(nodes=>nodes.map(el=>{
      const check=el.querySelector('input').getBoundingClientRect(),name=el.querySelector('button').getBoundingClientRect();
      return {left:check.left,right:name.right,dy:Math.abs(check.top+check.height/2-name.top-name.height/2)};
    }));
    assert.ok(positions.every(p=>p.left>=0 && p.right<=width && p.dy<2),'each chip keeps its checkbox and name on one line');
    await editor.fill('Synthetic draft');
    const settings=group.getByRole('button',{name:'Claude',exact:true});
    assert.ok(await settings.evaluate(button=>button.closest('label')===null),'account action is outside the checkbox label');
    await codex.check();
    await settings.press('Enter');
    // With the agent card module (B2 b) the name opens the agent card; its "Otvoriť nastavenie manažéra"
    // leads on to the same manager settings. Without the module the name opens them directly.
    if(await page.evaluate(()=>Boolean(window.NexusAgentCard))){
      const card=page.locator('.nx-agent-card-layer');await card.waitFor();
      await card.getByRole('button',{name:'Otvoriť nastavenie manažéra',exact:true}).click();
      await card.waitFor({state:'detached'});
    }
    const account=page.locator('.manager-settings [name=manager_account]');
    await account.waitFor();assert.equal(await account.inputValue(),'claude');
    await showChat();
    assert.equal(await editor.inputValue(),'Synthetic draft');assert.ok(await codex.isChecked());
    await codex.uncheck();
    const sendTo=async(targets)=>{
      const n=messages.length;await editor.fill('Synthetic message '+n);await send.click();
      await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
      assert.equal(messages.length,n+1);assert.deepEqual(messages[n].recipients,targets);
      assert.equal(messages[n].thread,thread);assert.ok(!Object.hasOwn(messages[n],'primary_preference'));
      assert.equal(await form.locator('input:checked').count(),targets.length);
    };
    await claude.press('Space');await sendTo(['claude','codex']);
    await codex.uncheck();await sendTo(['claude']);
    await codex.check();await claude.check();await editor.fill('Retained selection');
    await settings.focus();
    Object.assign(slots[1],{display_name:'Claude QA',model:'Revised model'});
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    const current=checkbox('Claude QA');await current.waitFor();
    assert.equal(await current.inputValue(),'claude');assert.equal(await claude.count(),0);
    const renamedAccount=group.getByRole('button',{name:'Claude QA',exact:true});
    assert.ok(await renamedAccount.evaluate(button=>button===document.activeElement),'account name retains focus after the roster refresh');
    assert.ok(await codex.isChecked() && await current.isChecked());
    assert.doesNotMatch(await chip('claude').innerText(),/Anthropic|Revised model/);
    assert.equal(await editor.inputValue(),'Retained selection');
    await sendTo(['claude','codex']);
    chat.recipients=slots;
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await page.waitForFunction(()=>!document.querySelector('.first-composer input[value=grok]').disabled);
    assert.equal(await grok.isChecked(),false);
    await codex.check();await current.check();await grok.check();await sendTo(['claude','codex','grok']);
    // A lost local receipt is retried with the exact original selection and id.
    const writes=receipts.size,requests=messages.length;
    await current.check();await codex.uncheck();await grok.uncheck();await editor.fill('Local receipt lost in transit');loseNextReceipt=true;await send.click();
    await page.waitForFunction(()=>document.querySelector('.nx-compose-feedback').textContent && !document.querySelector('.first-composer button[type=submit]').disabled);
    assert.equal(await editor.inputValue(),'Local receipt lost in transit');assert.ok(await current.isChecked());
    await send.click();
    await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
    assert.equal(messages.length,requests+2);assert.equal(receipts.size,writes+1);
    assert.deepEqual(messages[requests+1],messages[requests]);assert.deepEqual(messages[requests].recipients,['claude']);
    await grok.check();chat.recipients=slots.slice(0,2);
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await page.waitForFunction(()=>document.querySelector('.first-composer input[value=grok]').disabled);
    await editor.fill('Review lost recipient');const before=messages.length;await send.click();
    assert.equal(messages.length,before);assert.equal(await editor.inputValue(),'Review lost recipient');
    await form.getByRole('button',{name:'Použiť dostupný výber'}).click();assert.ok(!(await grok.isChecked()));
    await current.check();rejectNext=true;await send.click();
    await form.getByText(/Správy AI manažérom sú zatiaľ vypnuté/).waitFor();
    assert.equal(await editor.inputValue(),'Review lost recipient');assert.ok(await current.isChecked() && await current.isDisabled());
    const refused=messages.length;await send.click();assert.equal(messages.length,refused);
    setup.manager_providers=['claude'];setup.managers_target=1;await page.reload();
    await showChat();await current.waitFor();
    assert.equal(await group.getByRole('checkbox').count(),1);
    assert.equal(await current.isChecked(),true,'the sole available selection survives reload');
    chat.recipients=[];
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await page.waitForFunction(()=>document.querySelector('.first-composer input[value=claude]').disabled);
    await editor.fill('No available recipients');const zeroCount=messages.length;
    await send.click();assert.equal(messages.length,zeroCount);assert.equal(await editor.inputValue(),'No available recipients');
    assert.equal(primaryRequests,0);assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
    console.log(width,'PASS remembered 1/2/3, one row, disabled nomination, current provider ID, account settings and keyboard, switch and draft, 0 preference requests');
  }finally{await page.close();}
}
(async()=>{const browser=await chromium.launch({channel:'chrome'});try{for(const width of [320,1440])await check(browser,width);}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
