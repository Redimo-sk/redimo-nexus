// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Unit 0064 in the conversation: a Codex addressee with a connected work session is offered the reviewed text
// through preview_bridge and approve_bridge; its states (approved, taken, answered) come only from the server;
// without such a session the usual review follows, and a reply that does not name the route is not trusted.
// 2001373: a Codex chatgpt_device addressee without a work session is refused by the server
// (codex_work_session_required) at preview or at confirmation; the reviewed sentences E and F are shown.
// 2001373 part 2: a chat selection through K9 (transport k9_api) shows only reviewed words (contract 2001341 v5,
// Konzola V5): the label at the name and the sentence in the detail for every state and code, the fallback FD or F
// for an unknown code, never the raw code; the answer only with its connection; with route_conflict the other
// route keeps its own state.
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
// The sentences and labels reviewed by Konzola (V5, f40d2f07), word for word.
const k9Words={"U": "Nie je isté, či poskytovateľ správu spracoval. Volanie mohlo prebehnúť a mohlo byť účtované. Nexus ho sám neopakuje. Či správu pošleš znova, rozhodneš ty.", "D": "Povolenie pre tohto agenta sa medzitým odvolalo, preto sa odpoveď neuložila ani nezobrazila. Poskytovateľ však odpovedal, takže volanie prebehlo a môže byť účtované. Nexus správu sám neopakuje; či ju pošleš znova, rozhodneš ty.", "A": "Správa sa neodoslala, lebo chýba súhlas alebo povolenie na používanie kľúča API pre tohto agenta, alebo sa medzitým zmenilo. Poskytovateľ nebol volaný a nič sa neúčtovalo. Skontroluj súhlas na karte agenta a pošli správu znova.", "B": "Správa sa neodoslala, lebo účet alebo pripojenie agenta sa medzitým zmenilo alebo nie je aktívne. Poskytovateľ nebol volaný a nič sa neúčtovalo. Skontroluj pripojenie na karte agenta a pošli správu znova.", "C": "Správa sa neodoslala, lebo Nexus zvolený model alebo spôsob pripojenia zatiaľ nepodporuje. Poskytovateľ nebol volaný a nič sa neúčtovalo. Na karte agenta vyber iný model alebo pripojenie.", "P": "Poskytovateľ správu odmietol: neprijal kľúč API alebo zvolený model nie je dostupný. Odpoveď neprišla. O účtovaní tohto volania Nexus nevie; skontroluj to u poskytovateľa. Nexus správu sám neopakuje. Model skontroluj na karte agenta. Ak poskytovateľ neprijal kľúč, zadáš ho znova v sprievodcovi „Pridať agenta alebo účet“ tlačidlom „Zadať kľúč znova“.", "T": "Správa s prílohou sa cez kľúč API neposiela. Poskytovateľ nebol volaný a nič sa neúčtovalo. Pošli správu bez prílohy alebo ju pošli agentovi, ktorého pripojenie prílohy podporuje.", "F": "Správa sa neodoslala alebo ju poskytovateľ odmietol, Nexus to nevie rozlíšiť. Odpoveď neprišla. O účtovaní Nexus nevie; skontroluj to u poskytovateľa. Nexus správu sám neopakuje. Skontroluj pripojenie na karte agenta a podľa uváženia pošli správu znova.", "FD": "Správa sa neodoslala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore; skontroluj pripojenie na karte agenta a pošli ju znova.", "R": "Túto správu už agentovi doručuje iné pripojenie, preto sa cez kľúč API neposlala druhýkrát. Cez kľúč API sa poskytovateľ nevolal a nič sa tadiaľ neúčtovalo; o účtovaní druhého pripojenia táto správa nehovorí. Stav doručenia nájdeš pri tomto agentovi pri druhom pripojení. Nie je potrebné ju posielať znova.", "S": "Pri príprave odoslania nastala chyba v Nexuse, preto sa správa cez kľúč API neodoslala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore; skús ju poslať znova.", "V": "Správa sa neodoslala, lebo trezor Nexusu s kľúčom API je zamknutý alebo nedostupný. Poskytovateľ nebol volaný a nič sa neúčtovalo. Keď bude trezor znova dostupný, pošli správu znova.", "K": "Spojenie cez kľúč API je práve zaneprázdnené, preto sa správa neodoslala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Pošli správu o chvíľu znova.", "M": "Správa sa neodoslala, lebo zvolený model sa medzitým zmenil alebo ešte nie je potvrdený. Poskytovateľ nebol volaný a nič sa neúčtovalo. Potvrď model na karte agenta a pošli správu znova.", "BI": "Správa sa cez kľúč API neodoslala, lebo je prázdna, príliš dlhá alebo obsahuje nepovolený znak. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore; uprav ju a pošli znova.", "AA": "Správa sa neodoslala, lebo pre tohto poskytovateľa máš zapnutý chat cez kľúč API pri viacerých účtoch a Nexus nevie, ktorý použiť. Poskytovateľ nebol volaný a nič sa neúčtovalo. Na karte agenta nechaj chat cez kľúč API zapnutý len pri jednom účte a pošli správu znova."};
const k9Labels={"L1": "Neodoslané", "L2": "Poskytovateľ odmietol", "L3": "Bez odpovede", "L4": "Odpoveď sa nezobrazila", "L5": "Doručuje iné pripojenie"};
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
        if(mode==='k9')return ok({...scope,targets:Array.isArray(history)?history:[{provider:'grok',transport:'k9_api',...history}]});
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
      const label=async text=>{await page.waitForFunction(([node,words])=>node.querySelector('.rd-state-label')?.textContent===words,
        [await grok.elementHandle(),text]);};
      await team.getByText(expiredLine,{exact:true}).waitFor({state:'attached'});
      if(!await team.evaluate(d=>d.open))await grok.click();
      await team.getByText(expiredLine,{exact:true}).waitFor();
      await label(k9Labels.L1);
      const again=async(next,line,mark)=>{history=next;await grok.click();await grok.click();
        await team.getByText(line,{exact:true}).waitFor();if(mark)await label(mark);};
      const cases=[
        [{state:'unknown',code:'provider_invalid_output'},'U','Výsledok je neurčitý'],
        [{state:'discarded_after_revoke'},'D',k9Labels.L4],
        [{state:'denied',code:'consent_missing'},'A',k9Labels.L1],
        [{state:'denied',code:'api_not_allowed'},'A',k9Labels.L1],
        [{state:'denied',code:'slot_inactive'},'B',k9Labels.L1],
        [{state:'denied',code:'model_invalid'},'C',k9Labels.L1],
        [{state:'denied',code:'attachments_unsupported'},'T',k9Labels.L1],
        [{state:'denied',code:'route_conflict'},'R',k9Labels.L5],
        [{state:'denied',code:'select_failed'},'S',k9Labels.L1],
        [{state:'denied',code:'body_invalid'},'BI',k9Labels.L1],
        [{state:'denied',code:'account_ambiguous'},'AA',k9Labels.L1],
        [{state:'denied',code:'selection_expired'},'FD',k9Labels.L1],
        [{state:'denied',code:'constructor'},'FD',k9Labels.L1],
        [{state:'failed',code:'consent_stale'},'A',k9Labels.L1],
        [{state:'failed',code:'identity_confirm_stale'},'B',k9Labels.L1],
        [{state:'failed',code:'unsupported_method'},'C',k9Labels.L1],
        [{state:'failed',code:'model_unconfirmed'},'M',k9Labels.L1],
        [{state:'failed',code:'vault_locked'},'V',k9Labels.L1],
        [{state:'failed',code:'busy'},'K',k9Labels.L1],
        [{state:'failed',code:'provider_rejected_key'},'P',k9Labels.L2],
        [{state:'failed',code:'model_unavailable'},'P',k9Labels.L2],
        [{state:'failed',code:'x_novy_kod'},'F',k9Labels.L3],
        [{state:'failed',code:'__proto__'},'F',k9Labels.L3]];
      for(const [next,word,mark] of cases){
        await again({connection_id:grokLink,...next},k9Words[word],mark);
        // A raw code is never shown.
        if(next.code)assert.equal(await team.getByText(next.code).count(),0,next.code);
      }
      // Markers of round 9: L1 and L2 blocked, L3 and L4 the neutral question mark, L5 the working dots.
      for(const [next,mark,glyph] of [[{state:'denied',code:'busy_x'},k9Labels.L1,'blocked'],[{state:'failed',code:'model_unavailable'},k9Labels.L2,'blocked'],
        [{state:'failed',code:'x_novy_kod'},k9Labels.L3,null],[{state:'discarded_after_revoke'},k9Labels.L4,null],
        [{state:'denied',code:'route_conflict'},k9Labels.L5,'working']]){
        history={connection_id:grokLink,...next};await grok.click();await grok.click();await label(mark);
        assert.equal(await grok.getAttribute('data-rd-state'),glyph,mark);
      }
      // Reserved and taken have no sentence: the detail says the state in the words of the mark.
      await again({state:'reserved',connection_id:grokLink},'Schválené, čaká na prevzatie','Schválené, čaká na prevzatie');
      await again({state:'calling',connection_id:grokLink},'Prevzaté','Prevzaté');
      // With route_conflict the other route keeps its own state at the name; both are in the detail.
      await again([{provider:'grok',transport:'k9_api',state:'denied',code:'route_conflict'},
        {provider:'grok',transport:'registered_grok',state:'bridge_queued'}],k9Words.R,'Schválené, čaká na prevzatie');
      await again({state:'answered',connection_id:grokLink,reply:'Synthetic K9 reply.'},'Agent odpovedal','Agent odpovedal');
      await page.getByText('Synthetic K9 reply.',{exact:true}).waitFor();
      // Without the connection the answer is not trusted.
      await again({state:'answered',reply:'Unbound K9 reply.'},genericLine,'Prevzaté');
      assert.equal(await page.getByText('Unbound K9 reply.').count(),0);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets'),[]);
      return 'K9 selection: every reviewed label and sentence, fallbacks, no raw code, other route kept, answered with connection only';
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
