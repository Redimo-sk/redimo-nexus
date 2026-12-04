// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const root=path.join(__dirname,'../foundation');
const origin='https://owner.invalid';
const mime={html:'text/html',js:'text/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
async function check(browser,width){
  const page=await browser.newPage({viewport:{width,height:800}});
  const member={provider_key:'codex',display_name:'Codex'};
  const data={first:1,kind:[{code:'chat',label:'Rozhovory'}],mode:'owner-mariadb',link:[],message:[],l0_providers:[member],
    item:[{id:1,name:'Group',recipients:[member]},{id:2,name:'Private',archived:false,recipients:[member]},
      {id:3,name:'Unknown',archived:false,recipients:[]}].map(i=>({...i,kind:'chat',detail:''}))};
  let outcome='sent',previews=0,sends=0;
  await page.route('**/*',async r=>{
    const url=new URL(r.request().url()),q=r.request().postDataJSON();
    if(url.origin!==origin)return r.abort();
    if(url.pathname==='/consent')return r.fulfill({json:{accepted:true,version:'a'.repeat(64),sequence:1,text:'Fixture'}});
    if(url.pathname==='/state')return r.fulfill({json:data});
    if(url.pathname==='/change'){
      const id=data.message.length+1;
      data.message.push({id,at:'12:00',thread:q.thread,body:q.body,recipients:q.recipients});
      return r.fulfill({json:{id:q.thread,message_id:id,delivery_state:'local_receipt',agent_received:false,recipients:q.recipients}});
    }
    if(url.pathname==='/manager-message'){
      const common={thread:q.thread,message:q.message};
      assert.equal(q.thread,2);
      if(q.action==='preview'){previews++;return r.fulfill({json:{...common,state:'needs_approval',preview:'Allowed synthetic excerpt',
        provider:'codex',mode:'api',method:'official',project:'Fixture',connection_id:'fixture-generation',digest:'a'.repeat(64),billable:true}});}
      sends++;
      assert.deepEqual(q,{...common,action:'send',connection_id:'fixture-generation',digest:'a'.repeat(64),confirm:true,accept_charges:true});
      const result={state:outcome,...(outcome==='sent'?{reply:'Synthetic reply'}:{})};
      data.message.find(x=>x.id===q.message).manager_delivery=result;
      return r.fulfill({json:{...common,...result}});
    }
    const filename=url.pathname==='/'?'index.html':url.pathname.slice(1);
    try{return await r.fulfill({contentType:mime[filename.split('.').pop()]||'application/octet-stream',body:await fs.readFile(path.join(root,filename))});}
    catch{return r.fulfill({status:404,json:{}});}
  });
  await page.addInitScript(()=>sessionStorage.setItem('access','synthetic'));
  await page.goto(origin);
  const b=name=>page.getByRole('button',{name,exact:true});
  // Below 900 px the workspace shows one box at a time; open the menu box before using the menu.
  async function show(box){const choice=page.locator('.nx-box-switch button[data-nx-box="'+box+'"]');if(await choice.isVisible())await choice.click();}
  // Level 3 of the menu lists the conversations themselves in the left box.
  async function nav(name){await page.evaluate(()=>{location.hash='#/nexus/rozhovory';});await show('nav');await page.locator('#nav').getByRole('link',{name,exact:true}).click();}
  await page.getByRole('heading',{name:'Group'}).waitFor();
  assert.equal(await page.locator('.nx-recipient-list input:checked').count(),0);
  await nav('Unknown');assert.equal(await page.locator('.nx-recipient-list input:checked').count(),0);
  await nav('Private');assert.equal(await page.locator('.nx-recipient-list input:checked').count(),1);
  // B2 (a), CEO: no disclosure; the conversation's own manager is the enabled entry of the list.
  const box=page.locator('.nx-recipient-list input:not([disabled])');
  await box.uncheck();await page.locator('textarea').fill('Personal note');
  await b('Uložiť správu').click();await page.getByText('12:00 UTC · CEO Personal note').waitFor();
  assert.equal(previews,0);assert.equal(sends,0);assert.equal(await box.isChecked(),false);
  await box.check();
  for(outcome of ['sent','uncertain']){
    await page.locator('textarea').fill('Synthetic '+outcome);
    await b('Uložiť správu').click();await b('Náhľad pre manažéra').click();
    await page.getByText('Allowed synthetic excerpt').waitFor();
    await b('Zrušiť').click();
    await b('Náhľad pre manažéra').click();await page.locator('textarea').fill('Next draft');
    await b('Schváliť odoslanie a poplatok').evaluate(el=>{el.click();el.click();});
    await page.getByText(outcome==='sent'?'Synthetic reply':'Doručenie je neisté. Správu neposielaj znova.',{exact:true}).waitFor();
    assert.equal(await page.locator('textarea').inputValue(),'Next draft');
    await page.reload();await page.getByRole('heading',{name:'Private'}).waitFor();
    assert.equal(await page.getByText('Synthetic reply',{exact:true}).count(),1);
  }
  assert.equal(previews,4);assert.equal(sends,2);assert.equal(data.message.length,3);
  assert.equal(await b('Náhľad pre manažéra').count(),0);
  await page.close();
  console.log(width+'px: persisted local + sent + uncertain, four previews, two approvals');
}
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [320,1280])await check(browser,width);}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
