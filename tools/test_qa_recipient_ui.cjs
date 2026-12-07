// SPDX-License-Identifier: AGPL-3.0-only
// Browser regression for the QA workspace; delivery is simulated in this test.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const {chromium} = require('playwright');

async function check(page) {
  const origin = 'https://qa.invalid';
  const registration = randomUUID();
  const firstRecipient = randomUUID();
  const nextRecipient = randomUUID();
  let activeRecipient = firstRecipient;
  let message = null;
  let writes = 0;
  const errors = [];
  const root = path.join(__dirname, '../foundation');
  const mime = {html:'text/html', js:'text/javascript', css:'text/css', svg:'image/svg+xml', json:'application/json'};
  function state() {
    const people = [{recipient_id:activeRecipient,provider_key:'codex',display_name:'QA recipient'}];
    return {mode:'qa',principal:{role:'qa',enrollment:registration},first:1,kind:[{code:'chat',label:'Rozhovory'}],
      item:[1,2].map(id=>({id,kind:'chat',name:'QA '+id,detail:'',archived:false,recipients:people})),
      ai_manager_messages:true,message:message?[message]:[],link:[],subscription:[],l0_providers:people};
  }
  page.on('pageerror', err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  await page.route('**/*',async route=>{
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/change' && req.method() === 'POST') {
      writes++;
      const body = req.postDataJSON();
      if (body.recipients[0] !== activeRecipient) return route.fulfill({status:409,json:{error:'recipient_unavailable'}});
      assert.deepEqual(body.recipients,[nextRecipient]);
      message = {id:7,thread:body.thread,body:body.body,request_id:body.request_id,at:'2026-01-01 10:00:00',
        recipients:['codex'],attachments:[],qa_delivery:{state:'saved',recipient_id:activeRecipient,receipt_id:null}};
      return route.fulfill({json:{id:body.thread,message_id:7,request_id:body.request_id,
        recipients:['codex'],recipient_id:activeRecipient,delivery_state:'local_receipt',agent_received:false}});
    }
    if (req.method() !== 'GET') return route.abort();
    if (url.pathname === '/state') return route.fulfill({json:state()});
    if (url.pathname === '/consent') return route.fulfill({json:{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1}});
    const file = url.pathname.slice(1) || 'index.html';
    if (/^[A-Za-z0-9._-]+$/.test(file)) {
      try { return await route.fulfill({contentType:mime[path.extname(file).slice(1)] || 'application/octet-stream',
        body:await fs.readFile(path.join(root,file))}); }
      catch (err) { if (err.code !== 'ENOENT') throw err; }
    }
    return route.fulfill({status:403,json:{}});
  });
  const form = page.locator('#content form.nx-composer');
  const marker = 'NEXUS-QA-'+randomUUID();
  async function visit(id) {
    await page.goto(origin+'/#/nexus/rozhovory/'+id);
    await page.locator('#content[data-item-id="'+id+'"] textarea').waitFor();
  }
  await visit(1);
  const target = form.getByRole('checkbox',{name:'QA recipient',exact:true});
  await target.check();
  assert.equal(await target.inputValue(),firstRecipient);
  await form.locator('textarea').fill(marker);
  activeRecipient = nextRecipient;
  await form.locator('button[type=submit]').click();
  const review = form.getByRole('button',{name:'Použiť dostupný výber'});
  await review.waitFor();
  assert.equal(await form.locator('textarea').inputValue(),marker);
  await form.locator('button[type=submit]').click();
  assert.equal(writes,1);
  await review.click();
  await target.check();
  assert.equal(await target.inputValue(),nextRecipient);
  await form.locator('button[type=submit]').click();
  await page.getByText(marker,{exact:true}).waitFor();
  await visit(2);
  assert.equal(await page.getByText(marker,{exact:true}).count(),0);
  await visit(1);
  await page.reload();
  await page.getByText(marker,{exact:true}).waitFor();
  assert.equal(await page.getByText(marker,{exact:true}).count(),1);
  assert.equal(writes,2);
  assert.deepEqual(errors,[]);
}
(async()=>{
  const browser = await chromium.launch({channel:'chrome',headless:true});
  try {
    const page = await browser.newPage({serviceWorkers:'block'});
    page.setDefaultTimeout(7500);
    await check(page);
    console.log('PASS QA browser: changed recipient needs review, draft survives, one save in original history after navigation and reload');
  } finally { await browser.close(); }
})().catch(err=>{console.error(err);process.exitCode=1;});
