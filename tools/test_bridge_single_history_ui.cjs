// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// R6a-CX: a message to a single manager over the holder bridge (Grok in its project thread, Codex in the
// canonical thread) shows the bridge's real states and answer from team_targets. "Not handed over" stays only for
// an addressee without the bridge, whose history the server does not keep.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const root=path.resolve(__dirname,'../foundation');
const origin='https://owner.invalid';
const scope={thread:17,message:29};
const codex='647edb5c-1d2c-4c36-ab08-10200cf2077b';
const grokLink='5b0f3d1e-8c2a-4f6e-9a71-2d4c6b8e0f13';
const text='Exact reviewed text for the work session.';
const token='c'.repeat(64),digest='a'.repeat(64);
const bridgeLine='Pripojená pracovná relácia si text prevezme sama. Nexus ju nespúšťa.';
const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml',webp:'image/webp',woff2:'font/woff2'};

// bridge: the message went over the holder bridge (its own delivery mark); member: the thread lists the bridge today.
async function check(browser,width,provider,bridge,member=bridge){
  const page=await browser.newPage({viewport:{width,height:width===390?844:900},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const calls=[],writes=[],errors=[];
  const name=provider[0].toUpperCase()+provider.slice(1);
  const slots=[{provider_key:provider,display_name:name,modes:[]}];
  const person={provider_key:provider,display_name:name,...(member?{bridge:true}:{})};
  const initial={first:17,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
    item:[{id:17,name:'Fixture',detail:'',kind:'chat',recipients:[person]}],link:[],subscription:[],
    message:[{id:29,thread:17,at:'2026-01-03T08:00:00Z',body:'Local message only.',recipients:[provider],
      ...(bridge?{bridge_delivery:provider}:{})}],l0_providers:slots};
  const link=provider==='grok'?grokLink:codex;
  const transport=provider==='grok'?{transport:'registered_grok'}:{transport:'manual_work_session',task_id:91};
  let history=null;
  page.on('pageerror',err=>errors.push(err.message));
  await page.addInitScript(()=>sessionStorage.setItem('access','synthetic'));
  await page.route('**/*',async r=>{
    const req=r.request(),url=new URL(req.url());
    if(url.origin!==origin)return r.abort();
    const ok=value=>r.fulfill({json:value});
    if(url.pathname==='/manager-message'){
      const q=req.postDataJSON();calls.push(q);
      if(q.action==='team_targets'){
        assert.deepEqual(q,{...scope,action:'team_targets'});
        return ok({...scope,targets:history?[{provider,connection_id:link,...transport,...history}]:[]});
      }
      writes.push(q.action);return r.fulfill({status:409,json:{error:'unexpected'}});
    }
    if(req.method()!=='GET'){writes.push(url.pathname);return r.fulfill({status:403,json:{}});}
    if(url.pathname==='/agent-readiness')return ok({agents:[{provider:'grok',role:'L0+',reason:'unknown',state:'unknown',eligible:false}]});
    const fixture={'/state':initial,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
      '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:['codex','grok'],ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
      '/onboarding':{guide:'Fixture',guide_revision:1,brief:'Fixture brief',attempts:[]},
      '/goal':{revision:1,phase:'direction',text:'Fixture goal',tasks:[]},
      '/vault/status':{state:'ready'},'/terminal/status':{available:false},
      '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/handbook':{topics:[]}};
    if(Object.hasOwn(fixture,url.pathname))return ok(fixture[url.pathname]);
    const name=url.pathname.slice(1)||'index.html';
    if(/^[a-z0-9._-]+$/i.test(name)){
      try{return await r.fulfill({contentType:mime[name.split('.').at(-1)]||'application/octet-stream',body:await fs.readFile(path.join(root,name))});}catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  try{
    await page.goto(origin);
    const entry=page.locator('[data-event-id="m29"]');
    const chip=entry.locator('.nx-message-address .nx-recipient[data-provider="'+provider+'"]');
    await chip.waitFor();
    const mark=async()=>(await chip.locator('.rd-state-label').textContent())+' | '+(await chip.getAttribute('data-rd-state'));
    if(!bridge){
      // Without the bridge the old receipt stays, and so does its line; nothing reads the bridge history.
      await entry.getByText('Správa sa AI manažérom zatiaľ neodovzdá.',{exact:true}).waitFor();
      if(provider==='grok')assert.equal(calls.length,0);
      return provider+' without bridge'+(member?' (thread has the bridge today)':'')+' keeps the old line';
    }
    const team=page.locator('.first-transcript .nx-team-review');
    await entry.getByText('Správa zostáva uložená vo vlákne.',{exact:true}).waitFor();
    assert.equal(await entry.getByText('Správa sa AI manažérom zatiaľ neodovzdá.').count(),0,'no false "not handed over"');
    await team.waitFor({state:'attached'});
    assert.ok(calls.some(q=>q.action==='team_targets'),'the bridge history is read');
    assert.equal(await mark(),'Uložené lokálne | stored');
    const reload=async()=>{await chip.click();await chip.click();};
    history={state:'bridge_queued'};
    await reload();
    await team.getByText('Schválené, čaká na prevzatie',{exact:true}).waitFor({state:'attached'});
    assert.equal(await mark(),'Schválené, čaká na prevzatie | pending');
    history={state:'bridge_received'};
    await reload();
    await team.getByText('Prevzaté',{exact:true}).waitFor({state:'attached'});
    assert.equal(await mark(),'Prevzaté | bridge_ack');
    history={state:'answered',reply:'Synthetic '+name+' answer.'};
    await reload();
    await page.getByText('Synthetic '+name+' answer.',{exact:true}).waitFor();
    assert.equal(await mark(),'Agent odpovedal | bridge_reply');
    assert.equal(await entry.getByText('Správa sa AI manažérom zatiaľ neodovzdá.').count(),0);
    assert.deepEqual(calls.filter(q=>q.action!=='team_targets'),[],'reading the history sends nothing');
    return provider+' over the bridge'+(member?'':' (thread lost the bridge)')+': saved, approved, taken, answered with the reply';
  }finally{
    assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
    await page.close();
  }
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try{
    const rows=[];
    for(const width of [1440,390])rows.push(width+' '+await check(browser,width,'grok',true));
    rows.push('1440 '+await check(browser,1440,'codex',true));
    rows.push('1440 '+await check(browser,1440,'grok',false));
    // R7 F7: the history is bound to the message's delivery, not to the thread's bridge of today.
    rows.push('1440 '+await check(browser,1440,'grok',true,false));
    rows.push('1440 '+await check(browser,1440,'codex',true,false));
    rows.push('1440 '+await check(browser,1440,'grok',false,true));
    console.log('PASS single manager over the holder bridge: '+rows.join('; '));
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
