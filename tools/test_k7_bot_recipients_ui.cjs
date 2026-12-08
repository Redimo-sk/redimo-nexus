// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
// Run with Playwright and local Chrome. All requests are fulfilled from fixtures.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const root=path.resolve(__dirname,'../foundation');
const origin='https://owner.invalid';
const first=17, trial=18;
const legacy=[{provider_key:'claude',display_name:'Claude'},{provider_key:'codex',display_name:'Codex'}];
const account=(name,n)=>({
  agent_id:'idt_'+n.repeat(16),connection_id:'con_'+n.repeat(16),provider:'grokbot',display_name:name,selectable:true
});
const iris=account('QA A','a'), eunomia=account('QA B','b');
const target=({agent_id,connection_id})=>({agent_id,connection_id});
const state={
  mode:'owner-mariadb',first,onboarding:false,ai_manager_messages:true,
  kind:[{code:'chat',label:'Rozhovory'}],item:[
    {id:first,kind:'chat',name:'Kontrolný rozhovor',recipients:legacy},
    {id:trial,kind:'chat',name:'Skúšobný rozhovor K7',bot_gateway:true,recipients:[iris,eunomia]}
  ],message:[],link:[],subscription:[],l0_providers:legacy,
};

(async()=>{
  const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL || 'chrome'});
  try{
    const page=await browser.newPage({viewport:{width:375,height:820}});
    const posts=[],errors=[];
    page.on('pageerror',err=>errors.push(err.message));
    await page.addInitScript(()=>sessionStorage.setItem('access',crypto.randomUUID()));
    // The local fixture's transport accepts requests independently of session contents.
    await page.route('**/*',async route=>{
      const req=route.request(),url=new URL(req.url());
      if(url.origin!==origin)return route.abort();
      if(url.pathname==='/change'){
        const data=req.postDataJSON();
        posts.push(data);
        const mid=100+posts.length;
        const recipients=data.recipients.map(r=>typeof r==='string'?r:
          {...state.item[1].recipients.find(entry=>entry.agent_id===r.agent_id),state:'saved'});
        state.message.push({id:mid,thread:data.thread,at:'2026-12-08T11:00:00Z',body:data.body,recipients});
        return route.fulfill({json:{id:data.thread,message_id:mid,recipients:data.recipients,
                                   delivery_state:'local_receipt',agent_received:false}});
      }
      const fixtures={
        '/state':state,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
        '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},
        '/terminal/status':{available:false},'/vault/status':{state:'ready'},'/handbook':{topics:[]},
      };
      if(Object.hasOwn(fixtures,url.pathname))return route.fulfill({json:fixtures[url.pathname]});
      const name=url.pathname.slice(1)||'index.html';
      if(/^[a-z0-9._-]+$/i.test(name)){
        const types={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
        try{return await route.fulfill({contentType:types[name.split('.').at(-1)],body:await fs.readFile(path.join(root,name))});}catch{}
      }
      return route.fulfill({status:404,json:{}});
    });
    await page.goto(origin+'/#/nexus/rozhovory/'+trial);
    const showChat=async()=>{
      const tab=page.locator('.nx-box-switch [data-nx-box=chat]');
      if(await tab.isVisible() && await tab.getAttribute('aria-pressed')!=='true')await tab.click();
    };
    await showChat();
    const form=page.locator('form.nx-composer');
    const a=form.getByRole('checkbox',{name:'QA A',exact:true});
    const b=form.getByRole('checkbox',{name:'QA B',exact:true});
    await a.click({trial:true});
    await a.focus();
    await page.keyboard.press('Space');
    await page.keyboard.press('Tab');
    assert.equal(await b.evaluate(node=>document.activeElement===node),true);
    await page.keyboard.press('Space');
    await form.getByRole('textbox',{name:'Správa'}).fill('Synthetic two recipients');
    await form.locator('button[type=submit]').click();
    await page.waitForFunction(()=>document.querySelector('.first-owner-text')?.textContent==='Synthetic two recipients');
    assert.deepEqual(posts[0].recipients,[target(iris),target(eunomia)]);

    iris.selectable=false;
    state.message.push({id:120,thread:trial,at:'2026-12-08T11:00:01Z',body:'Synthetic answer A',
                        recipients:[],origin:{...iris,reply_to_message_id:101}});
    await a.waitFor();
    await page.waitForFunction(()=>[...document.querySelectorAll('form.nx-composer input[type=checkbox]')]
      .some(input=>input.disabled && input.value.startsWith('idt_aaaaaaaaaaaaaaaa')));
    assert.equal(await b.isEnabled(),true);
    assert.equal(await page.getByText('QA A · grokbot',{exact:true}).count(),1);
    await form.getByRole('textbox',{name:'Správa'}).fill('Synthetic stale draft');
    await form.locator('button[type=submit]').click();
    assert.equal(posts.length,1);
    await form.getByRole('button',{name:'Použiť dostupný výber'}).click();
    await form.locator('button[type=submit]').click();
    await page.waitForFunction(()=>[...document.querySelectorAll('.first-owner-text')].some(e=>e.textContent==='Synthetic stale draft'));
    assert.deepEqual(posts[1].recipients,[target(eunomia)]);

    // Keep the existing provider-only wire shape for the general composer.
    state.first=0; // the fixture selects the general composer without first-conversation manager nominations
    await page.goto(origin+'/#/nexus/rozhovory/'+first);
    await page.reload();
    await showChat();
    await form.getByRole('checkbox',{name:'Claude',exact:true}).check();
    await form.getByRole('checkbox',{name:'Codex',exact:true}).check();
    await form.getByRole('textbox',{name:'Správa'}).fill('Synthetic legacy recipients');
    await form.locator('button[type=submit]').click();
    await page.waitForFunction(()=>[...document.querySelectorAll('.first-owner-text')].some(e=>e.textContent==='Synthetic legacy recipients'));
    assert.deepEqual(posts[2].recipients,['claude','codex']);
    assert.deepEqual(errors,[]);
    console.log('PASS K7 Chrome: two named identity controls, identity payload, stale draft and legacy providers.');
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
