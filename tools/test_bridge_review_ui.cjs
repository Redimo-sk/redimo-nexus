// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Unit 0064 in the conversation: a Codex addressee with a connected work session is offered the reviewed text
// through preview_bridge and approve_bridge; its states (approved, taken, answered) come only from the server;
// without such a session the usual review follows, and a reply that does not name the route is not trusted.
// 2001373: a Codex chatgpt_device addressee without a work session is refused by the server
// (codex_work_session_required) at preview or at confirmation; the reviewed sentences E and F are shown.
// 2001373 part 2: a chat selection through K9 (transport k9_api) shows only reviewed sentences: selection_expired
// for failed, the answer with its connection, otherwise the generic line and never the raw code.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const root=process.env.BRIDGE_UI_FOUNDATION || path.resolve(__dirname,'../foundation');
const noSessionPreview='Správa sa neodoslala a ostáva uložená vo vlákne. K tomuto rozhovoru teraz nie je pripojená pracovná relácia Codexa. Ani pripojený účet Codex ešte neznamená pripojenú reláciu v tomto rozhovore. Správu pošli znova, keď bude pracovná relácia pripojená.';
const otherThreadPreview='Správa sa neodoslala a ostáva uložená vo vlákne. Pracovná relácia Codexa sa pripája len v koordinačnom vlákne projektu (pôvodne „Koordinácia“), v tomto rozhovore nebude pripojená. Tam mu napíš samostatnú správu určenú len jemu.';
const otherThreadSend='Správa sa neodoslala a nič sa nespustilo. Pri potvrdení sa ukázalo, že pracovná relácia Codexa sa pripája len v koordinačnom vlákne projektu (pôvodne „Koordinácia“), nie v tomto rozhovore. Správa ostáva uložená vo vlákne. Tam mu napíš samostatnú správu určenú len jemu.';
const noSessionSend='Správa sa neodoslala a nič sa nespustilo. Pri potvrdení sa ukázalo, že k tomuto rozhovoru nie je pripojená pracovná relácia Codexa. Ani pripojený účet Codex ešte neznamená pripojenú reláciu v tomto rozhovore. Správa ostáva uložená vo vlákne. Pošli ju znova, keď bude pracovná relácia pripojená.';
const expiredLine='Agent si správu do 15 minút neprevzal, preto sa mu neodovzdala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore. Ak ju má agent dostať, pošli ju znova.';
const genericLine='Potvrdenie pre tohto adresáta nie je dostupné.';
const origin='https://owner.invalid';
const scope={thread:17,message:29};
const codex='647edb5c-1d2c-4c36-ab08-10200cf2077b';
const grokLink='5b0f3d1e-8c2a-4f6e-9a71-2d4c6b8e0f13';
const text='Exact reviewed text for the work session.';
const token='c'.repeat(64),digest='a'.repeat(64);
const bridgeLine='Pripojená pracovná relácia si text prevezme sama. Nexus ju nespúšťa.';
const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml',webp:'image/webp',woff2:'font/woff2'};

async function check(browser,width,mode){
  const page=await browser.newPage({viewport:{width,height:width===390?844:900},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  const calls=[],writes=[],errors=[];
  const slots=['codex','grok'].map(key=>({provider_key:key,display_name:key[0].toUpperCase()+key.slice(1),modes:[]}));
  const initial={first:17,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
    item:[{id:17,name:'Team fixture',detail:'',kind:'chat',recipients:slots}],link:[],subscription:[],
    message:[{id:29,thread:17,at:'2026-01-03T08:00:00Z',body:'Local message only.',recipients:['codex','grok']}],l0_providers:slots};
  let history=mode==='grok'?{state:'bridge_queued'}:mode==='k9'?{state:'failed',code:'selection_expired',connection_id:grokLink}:null;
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
        // An addressee with nothing to show comes first; the next one still has its line.
        if(mode==='order')return ok({...scope,targets:[{provider:'grok',connection_id:'grok-link',state:'sent'}]});
        // Unit 0075: Grok over its registered bridge has no task, only the connection and the documented reply.
        if(mode==='grok')return ok({...scope,targets:[{provider:'grok',transport:'registered_grok',...history}]});
        if(mode==='k9')return ok({...scope,targets:[{provider:'grok',transport:'k9_api',...history}]});
        return ok({...scope,targets:history?[{provider:'codex',connection_id:codex,task_id:91,transport:'manual_work_session',...history}]:
          [{provider:'codex',connection_id:codex,state:'review'}]});
      }
      if(q.action==='preview_bridge'){
        assert.deepEqual(q,{...scope,action:'preview_bridge',target_connection_id:codex});
        if(['native','nosession','nosession-send','otherthread','otherthread-send'].includes(mode))return r.fulfill({status:409,json:{error:'manual_bridge_unavailable'}});
        return ok({...scope,provider:'codex',state:'needs_approval',mode:'subscription',method:'chatgpt_device',
          connection_id:codex,billable:false,preview:text,digest:token,task_id:91,
          ...(mode==='unnamed'?{}:{transport:'manual_work_session'})});
      }
      if(q.action==='preview'){
        assert.ok(['native','nosession','nosession-send','otherthread','otherthread-send'].includes(mode));
        if(mode==='nosession')return r.fulfill({status:409,json:{error:'codex_work_session_required',code:'codex_work_session_required'}});
        if(mode==='otherthread')return r.fulfill({status:409,json:{error:'codex_work_session_other_thread',code:'codex_work_session_other_thread'}});
        // The usual review is the console's own Codex login (chatgpt); chatgpt_device goes only through the session.
        return ok({...scope,provider:'codex',state:'needs_approval',mode:'subscription',method:'chatgpt',
          connection_id:codex,billable:false,preview:text,digest});
      }
      if(q.action==='send' && ['nosession-send','otherthread-send'].includes(mode)){
        assert.deepEqual(q,{...scope,action:'send',target_connection_id:codex,connection_id:codex,digest,confirm:true,accept_charges:false});
        const code=mode==='nosession-send'?'codex_work_session_required':'codex_work_session_other_thread';
        return r.fulfill({status:409,json:{error:code,code}});
      }
      if(q.action==='approve_bridge'){
        assert.deepEqual(q,{...scope,action:'approve_bridge',target_connection_id:codex,connection_id:codex,digest:token,
          confirm:true,accept_charges:false});
        history={state:'bridge_queued'};
        return ok({...scope,state:'bridge_queued',connection_id:codex,task_id:91,provider:'codex',transport:'manual_work_session',digest:token});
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
    const team=page.locator('.first-transcript .nx-team-review');
    if(mode==='order'){
      const grok=page.locator('[data-event-id="m29"] .nx-message-address .nx-recipient[data-provider="grok"]');
      await team.getByText('Doručenie potvrdené',{exact:true}).waitFor({state:'attached'});
      if(!await team.evaluate(d=>d.open))await grok.click();
      await team.getByText('Doručenie potvrdené',{exact:true}).waitFor();
      return 'first addressee without a line hides no other';
    }
    const chip=page.locator('[data-event-id="m29"] .nx-message-address .nx-recipient[data-provider="codex"]');
    const mark=async()=>(await chip.locator('.rd-state-label').textContent())+' | '+(await chip.getAttribute('data-rd-state'));
    if(mode==='grok'){
      const grok=page.locator('[data-event-id="m29"] .nx-message-address .nx-recipient[data-provider="grok"]');
      const grokMark=async()=>(await grok.locator('.rd-state-label').textContent())+' | '+(await grok.getAttribute('data-rd-state'));
      // The states arrive from the server after the message is drawn; then the name opens the steps.
      await team.getByText('Schválené, čaká na prevzatie',{exact:true}).waitFor({state:'attached'});
      if(!await team.evaluate(d=>d.open))await grok.click();
      await team.getByText('Schválené, čaká na prevzatie',{exact:true}).waitFor();
      assert.equal(await grokMark(),'Schválené, čaká na prevzatie | pending');
      history={state:'bridge_received',connection_id:grokLink};
      await grok.click();await grok.click();
      await team.getByText('Prevzaté',{exact:true}).waitFor();
      history={state:'answered',connection_id:grokLink,reply:'Synthetic Grok reply.'};
      await grok.click();await grok.click();
      await page.getByText('Synthetic Grok reply.',{exact:true}).waitFor();
      assert.equal(await grokMark(),'Agent odpovedal | bridge_reply');
      // Without the connection the answer is not trusted, even over the registered bridge.
      history={state:'answered',reply:'Synthetic Grok reply.'};
      await grok.click();await grok.click();
      await team.getByText('Náhľad sa nepodarilo overiť.').waitFor();
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets'),[]);
      return 'Grok registered bridge: queued, taken, answered without a task, unconnected answer refused';
    }
    if(mode==='k9'){
      const grok=page.locator('[data-event-id="m29"] .nx-message-address .nx-recipient[data-provider="grok"]');
      await team.getByText(expiredLine,{exact:true}).waitFor({state:'attached'});
      if(!await team.evaluate(d=>d.open))await grok.click();
      await team.getByText(expiredLine,{exact:true}).waitFor();
      const again=async(next,line)=>{history=next;await grok.click();await grok.click();await team.getByText(line,{exact:true}).waitFor();};
      // A code without a reviewed sentence, and selection_expired outside failed, get the generic line; no raw code.
      await again({state:'failed',code:'x_novy_kod',connection_id:grokLink},genericLine);
      assert.equal(await team.getByText('x_novy_kod').count(),0);
      await again({state:'denied',code:'selection_expired',connection_id:grokLink},genericLine);
      assert.equal(await team.getByText(expiredLine,{exact:true}).count(),0);
      await again({state:'answered',connection_id:grokLink,reply:'Synthetic K9 reply.'},'Agent odpovedal');
      await page.getByText('Synthetic K9 reply.',{exact:true}).waitFor();
      // Without the connection the answer is not trusted.
      await again({state:'answered',reply:'Unbound K9 reply.'},genericLine);
      assert.equal(await page.getByText('Unbound K9 reply.').count(),0);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets'),[]);
      return 'K9 selection: expired sentence, unknown code generic, answered with connection only';
    }
    await team.getByRole('button',{name:'Náhľad pre manažéra'}).click();
    if(mode==='native'){
      // Without a connected work session the server refuses the route and the usual review follows.
      await team.getByRole('button',{name:'Schváliť odoslanie'}).waitFor();
      assert.equal(await team.getByText(bridgeLine).count(),0);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets').map(q=>q.action),['preview_bridge','preview']);
      return 'native review';
    }
    if(mode==='otherthread'){
      // Konzola 13. 12.: outside the canonical coordination thread, E for another conversation; never E itself.
      await team.getByText(otherThreadPreview,{exact:true}).waitFor();
      assert.equal(await team.getByText(noSessionPreview,{exact:true}).count(),0);
      assert.equal(await team.getByText('Náhľad sa nepodarilo overiť.').count(),0);
      assert.equal(await team.getByRole('button',{name:/Schváliť/}).count(),0);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets').map(q=>q.action),['preview_bridge','preview']);
      return 'other conversation: preview refused with E (other thread)';
    }
    if(mode==='otherthread-send'){
      const approve=team.getByRole('button',{name:'Schváliť odoslanie'});
      await approve.waitFor();await approve.click();
      const line=team.getByText(otherThreadSend,{exact:true});
      await line.waitFor();
      assert.equal(await line.evaluate(el=>document.activeElement===el),true,'focus moves to the sentence');
      assert.equal(await team.getByText(noSessionSend,{exact:true}).count(),0);
      assert.equal(await team.getByRole('button',{name:'Obnoviť stav'}).count(),0);
      assert.equal(await team.getByRole('button',{name:'Náhľad pre manažéra'}).isVisible(),true);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets').map(q=>q.action),['preview_bridge','preview','send']);
      return 'other conversation at confirmation: F (other thread), no refresh, preview offered again';
    }
    if(mode==='nosession'){
      await team.getByText(noSessionPreview,{exact:true}).waitFor();
      assert.equal(await team.getByText('Náhľad sa nepodarilo overiť.').count(),0);
      assert.equal(await team.getByRole('button',{name:/Schváliť/}).count(),0);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets').map(q=>q.action),['preview_bridge','preview']);
      return 'no work session: preview refused with E';
    }
    if(mode==='nosession-send'){
      const approve=team.getByRole('button',{name:'Schváliť odoslanie'});
      await approve.waitFor();await approve.click();
      const line=team.getByText(noSessionSend,{exact:true});
      await line.waitFor();
      assert.equal(await line.evaluate(el=>document.activeElement===el),true,'focus moves to the sentence');
      assert.equal(await team.getByRole('button',{name:'Obnoviť stav'}).count(),0);
      assert.equal(await team.getByText('Stav odoslania treba overiť.').count(),0);
      assert.equal(await team.getByRole('button',{name:'Náhľad pre manažéra'}).isVisible(),true);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets').map(q=>q.action),['preview_bridge','preview','send']);
      return 'no work session at confirmation: F, no refresh, preview offered again';
    }
    if(mode==='unnamed'){
      // A reply without the named route is not offered for approval.
      await team.getByText('Náhľad sa nepodarilo overiť.').waitFor();
      assert.equal(await team.getByRole('button',{name:/Schváliť/}).count(),0);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets').map(q=>q.action),['preview_bridge']);
      return 'unnamed route refused';
    }
    const approve=team.getByRole('button',{name:'Schváliť odovzdanie',exact:true});
    await approve.waitFor();
    await team.getByText(bridgeLine).waitFor();
    assert.equal(await team.locator('pre').innerText(),text);
    assert.match(await team.getByText('Úloha',{exact:true}).locator('xpath=..').innerText(),/Úloha · #91/);
    assert.equal(calls.some(q=>q.action==='preview'),false,'no direct preview when the route is offered');
    assert.equal(await approve.evaluate(el=>document.activeElement===el),true);
    await approve.press('Enter');
    // The state after approval is read back from the server, never assumed.
    await team.getByText('Schválené, čaká na prevzatie',{exact:true}).waitFor();
    assert.equal(await mark(),'Schválené, čaká na prevzatie | pending');
    history={state:'bridge_received'};
    await team.getByRole('button',{name:'Obnoviť stav'}).click();
    await team.getByText('Prevzaté',{exact:true}).waitFor();
    assert.equal(await mark(),'Prevzaté | bridge_ack');
    history={state:'answered',reply:'Synthetic bridge reply.'};
    await team.getByRole('button',{name:'Obnoviť stav'}).click();
    await team.getByText('Agent odpovedal',{exact:true}).waitFor();
    await page.getByText('Synthetic bridge reply.',{exact:true}).waitFor();
    assert.equal(await mark(),'Agent odpovedal | bridge_reply');
    assert.equal(calls.filter(q=>q.action==='approve_bridge').length,1);
    // An answer without a documented reply is never shown as answered; the last documented step stays.
    history={state:'answered',reply:'   '};
    await chip.click();await chip.click();
    await team.getByText('Náhľad sa nepodarilo overiť.').waitFor();
    assert.equal(await mark(),'Prevzaté | bridge_ack');
    assert.equal(await team.getByRole('button',{name:/Schváliť|Odoslať/}).count(),0);
    return 'bridge approved, taken and answered, empty answer stays taken';
  }finally{
    assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
    await page.close();
  }
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try{
    const rows=[];
    for(const width of [1440,390])rows.push(width+' '+await check(browser,width,'bridge'));
    rows.push('1440 '+await check(browser,1440,'native'));
    for(const width of [1440,390])rows.push(width+' '+await check(browser,width,'nosession'));
    for(const width of [1440,390])rows.push(width+' '+await check(browser,width,'nosession-send'));
    for(const width of [1440,390])rows.push(width+' '+await check(browser,width,'otherthread'));
    for(const width of [1440,390])rows.push(width+' '+await check(browser,width,'otherthread-send'));
    rows.push('1440 '+await check(browser,1440,'unnamed'));
    rows.push('1440 '+await check(browser,1440,'order'));
    rows.push('1440 '+await check(browser,1440,'grok'));
    for(const width of [1440,390])rows.push(width+' '+await check(browser,width,'k9'));
    console.log('PASS addressed message bridge in the conversation: '+rows.join('; '));
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
