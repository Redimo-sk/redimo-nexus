// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B2 (a), chips of candidate B: the first conversation shows a chip for every manager the owner nominated (setup), each
// with its own checkbox, instead of the former label "Tento rozhovor"; a message goes only to the checked managers;
// the chip's own menu offers Limity, Nastavenia manažéra, Obnoviť stav and Zavrieť and announces the universal agent
// card (event nexus-agent-card-open); while the AI managers' text route is closed the composer says so after sending
// and never shows a silent "sent". Checked with the owner's choice of three and of two managers, at 320 and 1440 px.
// Run with Playwright and the installed Chrome; no external host is contacted.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');
const MENU=['Limity','Nastavenia manažéra','Obnoviť stav','Zavrieť'];

const CLOSED='Správa sa AI manažérom zatiaľ neodovzdá.';
const CLAIMS=['Doručenie potvrdené','Doručené','Odoslané','Prevzaté'];

async function check(browser,width,roster){
  const page=await browser.newPage({viewport:{width,height:800},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const root=path.resolve(__dirname,'../foundation'),origin='https://owner.invalid',thread=17;
  const slots=roster.map(provider=>({provider_key:provider,display_name:provider[0].toUpperCase()+provider.slice(1),modes:[]}));
  const data={first:thread,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[{
    id:thread,kind:'chat',name:'Fixture',detail:'',recipients:slots}],message:[],link:[],subscription:[],l0_providers:slots};
  const state={thread,revision:0,preferred:null,state:'unset',choices:[]};
  const messages=[],errors=[],unexpected=[];let receiptId=0;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>{sessionStorage.setItem('access','fixture');
    window.__cards=[];document.addEventListener('nexus-agent-card-open',e=>window.__cards.push(e.detail));});
  const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url()),ok=json=>r.fulfill({json});
    if(url.origin!==origin){unexpected.push(url.origin);return r.abort();}
    if(url.pathname==='/thread-primary')return ok(state);
    if(url.pathname==='/change'){
      const q=req.postDataJSON();messages.push(q);
      return ok({id:thread,message_id:++receiptId,delivery_state:q.recipients.length?'local_receipt':'thread_local',
                 agent_received:false,recipients:q.recipients});
    }
    if(req.method()!=='GET'){unexpected.push(url.pathname);return r.abort();}
    const fixtures={'/state':data,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:roster.length,manager_providers:roster,ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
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
    const form=page.locator('.first-composer'),panel=form.locator('.nx-address-panel'),names=form.locator('.nx-manager-chips');
    const editor=form.locator('textarea'),send=form.locator('button[type=submit]'),feedback=form.locator('.nx-compose-feedback');
    const display=n=>n[0].toUpperCase()+n.slice(1);
    const box=n=>names.getByRole('checkbox',{name:display(n),exact:true});
    const link=n=>names.locator('.nx-manager-chip button',{hasText:display(n)});
    // A chip for every nominated manager, each with a checkbox, visible without opening anything; no "Tento rozhovor".
    await names.locator('.nx-manager-chip').first().waitFor();
    assert.ok(await panel.isHidden(),'the settings panel is closed');
    assert.equal(await names.locator('.nx-manager-chip').count(),roster.length,'one chip per nominated manager');
    assert.equal(await names.locator('input[type=checkbox]').count(),roster.length,'one checkbox per nominated manager');
    for(const n of roster){
      assert.ok(await box(n).isVisible(),display(n)+' checkbox visible');
      assert.ok(await link(n).isVisible(),display(n)+' name visible');
      assert.ok(!(await box(n).isChecked()),display(n)+' not checked at the start');
    }
    assert.ok(!(await form.innerText()).includes('Tento rozhovor'),'no "Tento rozhovor"');
    // The chip's own menu: the four actions, the agent card event, Zavrieť; the checkbox is left alone.
    await link(roster[1]).click();
    const context=form.locator('.nx-manager-context');await context.waitFor();
    for(const action of MENU)assert.ok(await context.getByRole('button',{name:action,exact:true}).isVisible(),'menu: '+action);
    assert.deepEqual(await page.evaluate(()=>window.__cards),[{agent_id:roster[1],provider:roster[1],thread}]);
    assert.equal(await link(roster[1]).getAttribute('aria-expanded'),'true');
    await context.getByRole('button',{name:'Zavrieť',exact:true}).click();await context.waitFor({state:'hidden'});
    assert.ok(!(await box(roster[1]).isChecked()),'the menu leaves the checkbox');
    // Only the checked managers receive the message.
    const sendTo=async(selection,text)=>{
      for(const n of roster){if(selection.includes(n)!==await box(n).isChecked())await box(n).click();}
      await editor.fill(text);await send.click();
      await page.waitForFunction(()=>document.querySelector('.first-composer textarea').value==='');
      assert.deepEqual([...messages.at(-1).recipients].sort(),[...selection].sort(),'delivered only to the checked: '+selection);
      if(selection.length){
        await page.waitForFunction(t=>document.querySelector('.first-composer .nx-compose-feedback')?.textContent===t,CLOSED);
      }
      const body=await page.locator('body').innerText();
      for(const claim of CLAIMS)assert.ok(!body.includes(claim),'no silent delivery claim: '+claim);
    };
    await sendTo([roster[0]],'Synthetic note for one manager');
    await sendTo(roster.slice(0,2),'Synthetic note for two managers');
    await sendTo([],'Synthetic note for the conversation only');
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width,'no horizontal overflow');
    assert.deepEqual(unexpected,[]);assert.deepEqual(errors,[]);
    console.log('PASS',width,roster.length,'nominated manager chips with checkboxes, delivery only to the checked, chip menu and card event, closed-route notice');
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{
    for(const width of [320,1440]){
      await check(browser,width,['codex','claude','grok']);
      await check(browser,width,['codex','claude']);
    }
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
