// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const root=path.resolve(__dirname,'../foundation');
const origin='https://owner.invalid';
const scope={thread:17,message:29};
const codex='647edb5c-1d2c-4c36-ab08-10200cf2077b';
const claude='85bffc8c-cf63-489e-a10c-bb0783293eca';
const grok='ca8231af-76c1-4ead-b151-b8904624637f';
const envelope={version:'grok-build-1.0.98-device-title-and-answer-v1',client:'Grok Build 1.0.98',
  method:'grok_device',model:'grok-build',billing:'provider_plan',operations:['session_title','answer'],
  brief_in_both_requests:true,may_consume_allowance:true,additional_context:['native_system_instruction',
    'os','shell','temporary_working_directory','date','native_rules','built_in_workflows']};
const text='Exact reviewed text.\n<em>Owner review</em>   Two spaces.';
const grokText=text+'\n'+Array.from({length:18},(_,i)=>'Brief paragraph '+(i+1)+'.').join('\n');
const leaseReason='public_pickup_project_lease_required';
const leaseText='Claude čaká na pracovné spojenie v pridelenom projekte. Keď bude pripravené, obnov stav.';
const digest='a'.repeat(64),approval='b'.repeat(64);
const expectedDraft='A different, unfinished message.';
const mime={html:'text/html',js:'application/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml',webp:'image/webp',woff2:'font/woff2'};

async function check(browser,width){
  const page=await browser.newPage({viewport:{width,height:width===320?640:900},reducedMotion:'reduce'});
  page.setDefaultTimeout(7500);
  try{
    const ceo=process.argv.includes('--ceo-pickup');
    const solo=ceo || process.argv.includes('--single-claude');
    const ceoTeam=ceo && process.argv.includes('--team');
    const savedPair=process.argv.includes('--saved-pair-readonly');
    const members=savedPair?['codex','grok']:solo && !ceoTeam?['claude']:['codex','claude','grok'];
    const slots=members.map(key=>({provider_key:key,display_name:key[0].toUpperCase()+key.slice(1),modes:[]}));
    const initial={first:17,mode:'owner-mariadb',onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item:[{id:17,name:'Team fixture',detail:'',kind:'chat',recipients:slots}],link:[],subscription:[],
      message:[{id:29,thread:17,at:'2026-01-03T08:00:00Z',body:'Local message only.',recipients:members}],l0_providers:slots};
    let assignedPublicTask=false;
    const otherReply='Reply to message 30 only.';
    const persistedReply='Jeden riadok.\n<em>Doslovný text</em>   '+('a'.repeat(160));
    if(solo)initial.message.push({...initial.message[0],id:30,body:'Second public brief.'});
    const states={codex:'review',claude:ceo?'ceo_review':'pickup'};
    const ceoRef={...scope,task_id:53,provider:'claude',connection_id:claude,project:7,policy_revision:'owner-1'};
    let previewPatch={},receiptPatch={},targetPatch={},ambiguous=false;
    const calls=[],writes=[],errors=[];
    let grokTarget=null,grokReason='unknown',assignment=81,previewOverride={},grokEffects=0;
    const leaseCheck=process.argv.includes('--blocked-lease');
    const checkInitialRead=!solo && !savedPair && !leaseCheck;
    let releaseHistory;
    const historyReady=new Promise(resolve=>{releaseHistory=resolve;});
    const attempt={request_id:'fixture-attempt',provider:'codex',status:'answered',
      submitted_at:'2026-01-03T07:59:00Z',answered_at:'2026-01-03T08:01:00Z',
      brief:'Earlier onboarding brief.',reply:'Later onboarding reply.'};
    let missingLease=leaseCheck,blockedReason=leaseReason,wrongMessage=false,singleReply=persistedReply;
    let crossed=!leaseCheck && !solo,codexReassigned=!leaseCheck,failRead=false;
    if(leaseCheck)grokTarget={provider:'grok',connection_id:grok,task_id:72,assignment_id:81,state:'sent'};
    page.on('pageerror',err=>errors.push(err.message));
    await page.addInitScript(()=>sessionStorage.setItem('access','synthetic'));
    await page.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url());
      if(url.origin!==origin)return r.abort();
      function ok(value){return r.fulfill({json:value});}
      if(url.pathname==='/manager-message'){
        const q=req.postDataJSON();
        // No work session is connected in these fixtures: the bridge route is refused and the usual review follows.
        if(q.action==='preview_bridge')return r.fulfill({status:409,json:{error:'manual_bridge_unavailable'}});
        calls.push(q);
        if(savedPair){
          assert.ok(['team_targets','preview'].includes(q.action));
          if(q.action==='team_targets')return ok({...scope,targets:assignedPublicTask?[{provider:'codex',connection_id:codex,state:'review',assignment_id:46}]:[]});
          return ok({...scope,provider:'codex',state:'needs_approval',mode:'subscription',method:'chatgpt_device',connection_id:codex,assignment_id:46,billable:false,preview:text,digest});
        }
        if(q.action==='team_targets'){
          if(failRead){failRead=false;return r.fulfill({status:503,json:{}});}
          const target={provider:'claude',connection_id:claude,task_id:53};
          if(solo){
            assert.equal(q.thread,scope.thread);assert.ok([scope.message,30].includes(q.message));
            const first=q.message===scope.message;
            const state=first?states.claude:'answered';
            const item={...target,task_id:first?53:54,state,...(state==='answered'?{reply:first?singleReply:otherReply}:{})};
            if(ceo && first)Object.assign(item,targetPatch);
            return ok({thread:q.thread,message:first && wrongMessage?30:q.message,targets:ceo && first && ambiguous?[item,{...item,task_id:55}]:[item]});
          }
          return ok({...scope,targets:[{provider:'codex',connection_id:codex,state:states.codex,assignment_id:46,...(states.codex==='sent'?{reply:'Synthetic Codex reply'}:{})},
            ...(missingLease?[]:[{...target,state:states.claude,...(states.claude==='answered'?{reply:'Synthetic Claude reply'}:{})}]),...(grokTarget?[grokTarget]:[])],
            ...(missingLease?{blocked:[{...target,reason:blockedReason}]}:{})});
        }
        if(ceo && q.action==='preview_ceo_pickup'){
          assert.deepEqual(q,{action:'preview_ceo_pickup',task:53,target_connection_id:claude});
          return ok({...ceoRef,state:'needs_ceo_approval',preview:text,approval,...previewPatch});
        }
        if(ceo && q.action==='approve_ceo_pickup'){
          assert.deepEqual(q,{action:'approve_ceo_pickup',task:53,target_connection_id:claude,confirm:true,digest:approval});
          if(!Object.keys(receiptPatch).length)states.claude='ceo_approved';
          return ok({...ceoRef,state:'ceo_approved',...receiptPatch});
        }
        if(q.target_connection_id===grok){
          if(q.action==='preview')return ok({...scope,provider:'grok',state:'needs_approval',mode:'subscription',
            method:'grok_device',task_id:72,assignment_id:assignment,connection_id:grok,preview:grokText,digest,
            requires_allowance_confirmation:true,native_envelope:envelope,billable:false,...previewOverride});
          if(q.action==='send'){
            if(q.assignment_id!==assignment)return r.fulfill({status:409,json:{error:'grok_pilot_assignment_changed'}});
            assert.equal(q.accepted_envelope,envelope.version);assert.equal(q.accept_charges,true);
            grokEffects++;grokTarget.state=width===320?'uncertain':'sent';
            if(grokTarget.state==='sent')grokTarget.reply='Synthetic Grok reply';
            return ok({...scope,state:grokTarget.state,accepted_envelope:envelope.version,assignment_id:assignment,connection_id:grok});
          }
        }
        if(q.action==='preview')return ok({...scope,provider:'codex',state:'needs_approval',mode:'api',
          method:'fixture',project:'Test',connection_id:codex,assignment_id:codexReassigned?47:46,billable:true,preview:text,digest});
        if(q.action==='send'){states.codex='sent';return ok({...scope,state:'sent',connection_id:codex,assignment_id:q.assignment_id});}
        if(missingLease && ['preview_pickup','approve_pickup'].includes(q.action)){
          assert.equal(q.task,53);assert.equal(q.target_connection_id,claude);
          return r.fulfill({status:409,json:{error:leaseReason}});
        }
        if(q.action==='preview_pickup')return ok({...scope,provider:'claude',state:'needs_pickup_approval',
          connection_id:claude,task_id:crossed?54:53,preview:text,approval});
        if(q.action==='approve_pickup'){
          states.claude='approved_for_pickup';
          return width===320 && !solo?r.fulfill({status:503,json:{}}):ok({task:53,connection_id:claude,state:'approved_for_pickup'});
        }
      }
      if(req.method()!=='GET'){writes.push(url.pathname);return r.fulfill({status:403,json:{}});}
      if(url.pathname==='/agent-readiness'){
        return ok({agents:[{provider:'grok',role:'L0+',reason:grokReason,state:grokReason?'unknown':'ready',eligible:!grokReason}]});
      }
      if(checkInitialRead && url.pathname==='/onboarding')await historyReady;
      const fixture={'/state':initial,'/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
        '/setup':{revision:1,manager_draft:null,managers_target:3,manager_providers:members,ready_providers:[],nodes_target:1,verified_nodes:1,path:'migration'},
        '/onboarding':{guide:'Fixture',guide_revision:1,brief:'Fixture brief',attempts:checkInitialRead?[attempt]:[]},
        '/goal':{revision:1,phase:'direction',text:'Fixture goal',tasks:[]},
        '/vault/status':{state:'ready'},'/terminal/status':{available:false},
        '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/handbook':{topics:[]}};
      if(Object.hasOwn(fixture,url.pathname))return ok(fixture[url.pathname]);
      const name=url.pathname.slice(1)||'index.html';
      if(/^[a-z0-9._-]+$/i.test(name)){
        try{return await r.fulfill({contentType:mime[name.split('.').at(-1)]||'application/octet-stream',
          body:await fs.readFile(path.join(root,name))});}catch{}
      }
      return r.fulfill({status:404,json:{}});
    });
    await page.goto(origin);
    const team=page.locator('.first-transcript .nx-team-review'), editor=page.locator('.first-composer textarea');
    await editor.fill(expectedDraft);
    if(checkInitialRead){
      await team.locator('li').first().waitFor();
      const mounted=await team.elementHandle();
      assert.deepEqual(calls,[{...scope,action:'team_targets'}]);
      releaseHistory();
      await page.getByText(attempt.reply,{exact:true}).waitFor();
      assert.equal(await mounted.evaluate(el=>el.isConnected),true);
      assert.deepEqual(await page.locator('.first-transcript > [data-event-id]').evaluateAll(entries=>
        entries.map(el=>el.dataset.eventId)),['fixture-attempt-brief','m29','fixture-attempt']);
      assert.equal(await editor.inputValue(),expectedDraft);
    }
    if(solo){
      const first=page.locator('[data-event-id="m29"] .nx-team-review');
      const second=page.locator('[data-event-id="m30"] .nx-team-review');
      // The name of the addressee with its mark of state opens the steps; the list has no heading of its own.
      const heading=page.locator('[data-event-id="m29"] button.nx-recipient').first(),reply=page.locator('[data-replies-to="29"] .nx-manager-reply');
      const secondReply=page.locator('[data-replies-to="30"] .nx-manager-reply');
      async function reopen(){
        await heading.press('Enter');await first.locator('li').first().waitFor({state:'detached'});
        await heading.press('Enter');
      }
      if(ceo){
        const preview=first.getByRole('button',{name:'Skontrolovať text pre Claude',exact:true});
        const confirm=first.getByRole('button',{name:'Sprístupniť tento text pre Claude',exact:true});
        const problem=first.getByText('Náhľad sa nepodarilo overiť.',{exact:true});
        const approved=first.getByText('Text je schválený na prevzatie.',{exact:true});
        const received=first.getByText('Claude prevzal schválený text.',{exact:true});
        const approvals=()=>calls.filter(q=>q.action==='approve_ceo_pickup').length;
        async function openReview(box){
          if(!await box.evaluate(el=>el.open))await box.locator('xpath=..').locator('button.nx-recipient').first().press('Enter');
        }
        await openReview(first);
        await preview.waitFor();
        assert.ok(calls.every(q=>q.action==='team_targets'));
        for(const patch of [{connection_id:'invalid'},{task_id:0}]){
          targetPatch=patch;await reopen();await first.getByText('Platné pridelenie pre túto úlohu sa nepodarilo overiť.').waitFor();
          assert.equal(await preview.count(),0);
        }
        targetPatch={};ambiguous=true;await page.reload();await openReview(first);
        await first.getByText('Platné pridelenie pre túto úlohu sa nepodarilo overiť.').first().waitFor();
        assert.equal(await preview.count(),0);ambiguous=false;await reopen();
        for(const patch of [{thread:18},{message:30},{task_id:54},{provider:'codex'},{connection_id:codex},{project:0},
          {policy_revision:' '},{policy_revision:'a'.repeat(97)},{preview:'a'.repeat(12001)},{approval:[approval]},{state:'needs_pickup_approval'}]){
          previewPatch=patch;
          await preview.press('Enter');await problem.waitFor();
          assert.equal(await confirm.count(),0);assert.equal(await first.locator('pre').count(),0);
        }
        previewPatch={connection_id:codex};await page.reload();await openReview(first);await editor.fill(expectedDraft);
        await preview.press('Enter');await problem.waitFor();assert.equal(await confirm.count(),0);
        previewPatch={};
        await preview.press('Enter');await confirm.waitFor();
        assert.equal(await first.locator('pre').textContent(),text);
        assert.equal(await first.locator('pre *').count(),0);
        assert.equal(await first.locator('h4').evaluate(el=>el===document.activeElement),true);
        assert.equal(await first.getByText(claude,{exact:true}).isVisible(),true);
        assert.equal(await first.getByText('owner-1',{exact:true}).isVisible(),true);
        assert.ok(await first.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await first.getByRole('button',{name:'Zrušiť'}).press('Enter');
        assert.equal(await preview.evaluate(el=>el===document.activeElement),true);assert.equal(approvals(),0);
        for(const patch of [{policy_revision:'owner-2'},{project:8},{task_id:54},{state:'ceo_picked_up'}]){
          receiptPatch=patch;
          await preview.press('Enter');await confirm.press('Enter');
          await first.getByText('Stav povolenia treba overiť.').waitFor();
          assert.equal(await approved.count(),0);assert.equal(await received.count(),0);
          const count=approvals();await first.getByRole('button',{name:'Obnoviť stav'}).press('Enter');
          await preview.waitFor();assert.equal(approvals(),count);
        }
        receiptPatch={};await preview.press('Enter');await confirm.press('Enter');await approved.waitFor();
        const count=approvals();assert.equal(await received.count(),0);
        assert.equal(await editor.inputValue(),expectedDraft);
        await page.reload();await openReview(first);await approved.waitFor();assert.equal(approvals(),count);
        states.claude='ceo_picked_up';await first.getByRole('button',{name:'Obnoviť stav'}).press('Enter');
        await received.waitFor();assert.equal(await approved.count(),0);assert.equal(approvals(),count);
        await openReview(second);await secondReply.waitFor();assert.equal(await secondReply.textContent(),otherReply);assert.equal(await second.getByText(text).count(),0);
        assert.ok(calls.every(q=>['team_targets','preview_ceo_pickup','approve_ceo_pickup'].includes(q.action)));
        assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
        console.log('PASS',width,'scoped Claude export, mismatches, literal text, keyboard, separate approval, pickup and reload');return;
      }
      const refresh=first.getByRole('button',{name:'Obnoviť stav'});
      const preview=first.getByRole('button',{name:'Náhľad prevzatia podkladu'});
      await preview.waitFor();
      assert.ok(calls.every(q=>q.action==='team_targets'));
      await preview.press('Enter');assert.equal(await first.locator('pre').textContent(),text);
      await first.getByRole('button',{name:'Povoliť lokálne prevzatie podkladu'}).press('Enter');
      await first.getByText('Lokálne prevzatie podkladu povolené').waitFor();
      states.claude='picked_up';await refresh.press('Enter');await first.getByText('Podklad prevzatý v Nexuse').waitFor();
      await secondReply.waitFor();assert.equal(await secondReply.textContent(),otherReply);assert.equal(await reply.count(),0);
      states.claude='answered';wrongMessage=true;
      await first.getByRole('button',{name:'Obnoviť stav'}).press('Enter');
      await first.getByText('Náhľad sa nepodarilo overiť.').waitFor();assert.equal(await reply.count(),0);
      wrongMessage=false;singleReply='   ';
      await first.getByRole('button',{name:'Obnoviť stav'}).press('Enter');
      await first.getByText('Náhľad sa nepodarilo overiť.').waitFor();assert.equal(await reply.count(),0);
      singleReply=persistedReply;
      await reopen();await reply.waitFor();
      assert.equal(await heading.evaluate(el=>document.activeElement===el),true);
      assert.equal(await editor.inputValue(),expectedDraft);
      await page.reload();await reply.waitFor();await secondReply.waitFor();
      assert.equal(await reply.count(),1);assert.equal(await reply.textContent(),persistedReply);
      assert.equal(await secondReply.textContent(),otherReply);
      assert.equal(await reply.locator('*').count(),0);
      assert.equal(await reply.evaluate(el=>el.hasAttribute('data-user-content') &&
        getComputedStyle(el).whiteSpace==='pre-wrap' && el.scrollWidth<=el.clientWidth+1),true);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
      assert.deepEqual(calls.filter(q=>q.action!=='team_targets'),[
        {task:53,target_connection_id:claude,action:'preview_pickup'},
        {task:53,target_connection_id:claude,action:'approve_pickup',confirm:true,digest:approval}]);
      assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'single Claude, two distinct replies after reload, keyboard refresh, scoped receipt and literal wrapped text');return;
    }
    const summary=page.locator('.first-transcript .first-entry:has(> .nx-team-review) button.nx-recipient').first();
    await team.locator('ul').first().waitFor({state:'attached'});
    assert.equal(await team.evaluate(el=>el.open),true);
    if(savedPair){
      const codexRow=team.locator('li').filter({has:page.getByText('Codex',{exact:true})});
      const grokRow=team.locator('li').filter({has:page.getByText('Grok',{exact:true})});
      // Owner's request of 8. 12.: no line under the message for an addressee without an approved delivery.
      assert.equal(await team.locator('li').count(),0);assert.equal(await team.locator('ul').isHidden(),true);
      assert.equal(await page.getByText('Pre túto správu Nexus nemá schválené odoslanie tomuto adresátovi.').count(),0);
      assert.equal(await page.getByText(/migračné zadanie/).count(),0);
      assert.equal(await team.getByRole('button').count(),0);
      assert.ok(calls.every(q=>q.action==='team_targets'));
      assignedPublicTask=true;
      initial.message[0].body=text;
      await page.reload();
      await codexRow.getByRole('button',{name:'Náhľad pre manažéra'}).click();
      await codexRow.getByRole('button',{name:'Schváliť odoslanie',exact:true}).waitFor();
      await page.reload();
      await team.locator('li').first().waitFor();
      assert.equal(await team.evaluate(el=>el.open),true);
      assert.ok(calls.every(q=>['team_targets','preview'].includes(q.action)));
      assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
      console.log('PASS',width,'existing Codex/Grok message after reload, eligible preview, unavailable recipient, zero sends and local writes');return;
    }
    const target=key=>team.getByRole('listitem').filter({has:page.getByText(key,{exact:true})});
    const btn=(p,label)=>p.getByRole('button',{name:label,exact:true});
    if(leaseCheck){
      const cl=target('Claude'),cx=target('Codex'),gr=target('Grok');
      const retry=btn(cl,'Obnoviť stav'),preview=btn(cl,'Náhľad prevzatia podkladu');
      const approve=btn(cl,'Povoliť lokálne prevzatie podkladu');
      await cl.getByText(leaseText,{exact:true}).waitFor();
      await cl.getByText('Úloha #53',{exact:true}).waitFor();
      assert.equal(await cl.getByRole('button').count(),1);
      await btn(cx,'Náhľad pre manažéra').click();
      await gr.getByText('Doručenie potvrdené').waitFor();
      const language=width===320?'ar':'en';
      const dictionary=JSON.parse(await fs.readFile(path.join(root,'console-'+language+'.json'),'utf8'));
      await page.locator('[data-page-language='+language+']').evaluate(a=>a.click());
      await cl.getByText(dictionary[leaseText],{exact:true}).waitFor();
      assert.equal(await page.locator('html').getAttribute('dir'),language==='ar'?'rtl':'ltr');
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
      assert.equal(await editor.inputValue(),expectedDraft);
      await page.locator('[data-page-language=sk]').evaluate(a=>a.click());await cl.getByText(leaseText).waitFor();
      // One temporary 503 of the status read is read again by itself (Buzz read-retry); the notice comes back unchanged.
      const pressed=await retry.elementHandle();
      const readsBeforeRetry=calls.filter(q=>q.action==='team_targets').length;
      failRead=true;await retry.press('Enter');
      await page.waitForFunction(node=>!node.isConnected,pressed);await cl.getByText(leaseText).waitFor();
      assert.equal(failRead,false);
      // R7 R6c: exactly the failed read and one read again, no duplicate.
      assert.equal(calls.filter(q=>q.action==='team_targets').length-readsBeforeRetry,2);assert.equal(await cl.getByText('Stav sa nepodarilo načítať.').count(),0);
      missingLease=false;
      await retry.press('Enter');await preview.waitFor();
      assert.equal(await preview.evaluate(e=>document.activeElement===e),true);
      assert.equal(await cx.locator('pre').textContent(),text);
      assert.equal(await editor.inputValue(),expectedDraft);
      assert.equal(calls.filter(q=>['approve_pickup','send'].includes(q.action)).length,0);
      missingLease=true;await preview.press('Enter');await cl.getByText(leaseText).waitFor();
      assert.equal(await approve.count(),0);
      missingLease=false;await retry.press('Enter');await preview.press('Enter');
      assert.equal(await cl.locator('pre').textContent(),text);
      missingLease=true;await approve.press('Enter');await cl.getByText(leaseText).waitFor();
      assert.equal(await cl.getByText('Podklad prevzatý v Nexuse').count(),0);
      assert.equal(await approve.count(),0);assert.equal(await cl.locator('pre').count(),0);
      assert.equal(await cx.locator('pre').textContent(),text);await gr.getByText('Doručenie potvrdené').waitFor();
      blockedReason='unknown_fixture_reason';await retry.press('Enter');
      await cl.waitFor({state:'detached'});assert.equal(await page.getByText('Pre túto správu Nexus nemá schválené odoslanie tomuto adresátovi.').count(),0);
      assert.equal(await cl.getByRole('button').count(),0);
      assert.equal(await cl.getByText(leaseText).count(),0);
      missingLease=false;states.claude='approved_for_pickup';await summary.press('Enter');await summary.press('Enter');
      await cl.getByText('Lokálne prevzatie podkladu povolené').waitFor();
      assert.equal(await cl.getByText('Podklad prevzatý v Nexuse').count(),0);
      states.claude='picked_up';await summary.press('Enter');await summary.press('Enter');
      await cl.getByText('Podklad prevzatý v Nexuse').waitFor();
      assert.equal(await editor.inputValue(),expectedDraft);
      assert.equal(calls.filter(q=>q.action==='approve_pickup').length,1);assert.equal(calls.filter(q=>q.action==='send').length,0);
      assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);
      console.log('PASS',width,'blocked Claude, refresh/retry, lease loss on preview and approval, sibling preview and draft intact');return;
    }
    await target('Claude').waitFor();assert.equal(await target('Grok').count(),0);
    assert.equal(await target('Grok').getByRole('button').count(),0);
    assert.deepEqual(calls,[{...scope,action:'team_targets'}]);
    const cx=target('Codex'),cl=target('Claude');
    await btn(cl,'Náhľad prevzatia podkladu').click();
    await cl.getByText('Náhľad sa nepodarilo overiť.').waitFor();
    assert.equal(await btn(cl,'Povoliť lokálne prevzatie podkladu').count(),0);
    crossed=false;
    await btn(cl,'Náhľad prevzatia podkladu').click();
    assert.equal(await cl.locator('pre').textContent(),text);
    await btn(cl,'Zrušiť').click();
    assert.equal(await btn(cl,'Náhľad prevzatia podkladu').evaluate(e=>e===document.activeElement),true);
    await btn(cx,'Náhľad pre manažéra').click();
    await cx.getByText('Náhľad sa nepodarilo overiť.').waitFor();
    assert.equal(await btn(cx,'Schváliť odoslanie a poplatok').count(),0);
    codexReassigned=false;
    await btn(cx,'Náhľad pre manažéra').click();
    assert.equal(await cx.locator('pre').textContent(),text);
    assert.equal(await cx.locator('pre em').count(),0);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    await cx.getByText('Odoslanie môže byť účtované.').waitFor();
    await btn(cx,'Schváliť odoslanie a poplatok').evaluate(e=>{e.click();e.click();});
    await cx.getByText('Doručenie potvrdené').waitFor();
    assert.equal(await editor.inputValue(),expectedDraft);
    await btn(cl,'Náhľad prevzatia podkladu').click();
    await btn(cl,'Povoliť lokálne prevzatie podkladu').press('Enter');
    if(width===320){await cl.getByText('Stav povolenia treba overiť.').waitFor();await btn(cl,'Obnoviť stav').click();}
    await cl.getByText('Lokálne prevzatie podkladu povolené').waitFor();
    assert.equal(await editor.inputValue(),expectedDraft);
    // One temporary 503 when the steps are opened again is read again by itself, without Obnoviť stav.
    const readsBeforeOpen=calls.filter(q=>q.action==='team_targets').length;
    failRead=true;await summary.click();await summary.click();
    await cx.getByText('Doručenie potvrdené').waitFor();
    assert.equal(failRead,false);
    // R7 R6c: exactly the failed read and one read again, no duplicate.
    assert.equal(calls.filter(q=>q.action==='team_targets').length-readsBeforeOpen,2);assert.equal(await team.getByText('Náhľad sa nepodarilo overiť.').count(),0);
    await page.reload();
    await cl.getByText('Lokálne prevzatie podkladu povolené').waitFor();
    assert.equal(await team.getByRole('button').count(),0);
    states.claude='picked_up';
    await summary.click();await summary.click();await cl.getByText('Podklad prevzatý v Nexuse').waitFor();
    assert.deepEqual(calls.filter(q=>q.action==='send'),[{...scope,target_connection_id:codex,action:'send',connection_id:codex,digest,confirm:true,accept_charges:true,assignment_id:46}]);
    assert.deepEqual(calls.filter(q=>q.action==='approve_pickup'),[{task:53,target_connection_id:claude,action:'approve_pickup',confirm:true,digest:approval}]);
    for(const q of calls.filter(q=>q.action==='preview_pickup'))assert.deepEqual(q,{task:53,target_connection_id:claude,action:'preview_pickup'});
    for(const q of calls.filter(q=>q.action==='preview'))assert.deepEqual(q,{...scope,target_connection_id:codex,action:'preview'});
    const gr=target('Grok');
    const review=btn(gr,'Náhľad pre manažéra'),send=btn(gr,'Odoslať Grokovi');
    async function reopen(){await summary.press('Enter');await summary.press('Enter');}
    grokReason='quota_unknown';
    // Owner's request of 8. 12.: Grok with nothing to approve gets no line under the message, whatever its quota.
    await reopen();await cl.getByText('Podklad prevzatý v Nexuse').waitFor();assert.equal(await gr.count(),0);
    assert.equal(await review.count(),0);
    grokTarget={provider:'grok',connection_id:grok,state:'review',task_id:72,assignment_id:assignment};
    for(const [reason,message] of [['quota_stale','Údaj o kvóte Groka už nie je aktuálny.'],['quota_exhausted','Kvóta Groka je vyčerpaná.']]){
      grokReason=reason;await reopen();await gr.getByText(message).waitFor();assert.equal(await review.count(),0);
    }
    grokReason=null;grokTarget.assignment_id=null;
    await reopen();await gr.getByText('Platné pridelenie pre túto úlohu sa nepodarilo overiť.').waitFor();
    assert.equal(await review.count(),0);
    grokTarget.assignment_id=assignment;await reopen();
    for(const bad of [{assignment_id:84},{task_id:77},{native_envelope:{...envelope,operations:['answer']}},
      {native_envelope:{...envelope,additional_context:[...envelope.additional_context,'other']}},
      {requires_allowance_confirmation:false},{digest:[digest]}]){
      previewOverride=bad;await review.press('Enter');
      await gr.getByText('Náhľad sa nepodarilo overiť.').waitFor();assert.equal(await send.count(),0);
    }
    previewOverride={};await editor.fill(expectedDraft);await review.press('Enter');
    const consent=gr.getByRole('checkbox');
    assert.equal(await gr.locator('pre').textContent(),grokText);
    assert.equal(await gr.locator('pre em').count(),0);
    await gr.getByText('Grok dostane celé zadanie dvakrát. Najprv vytvorí názov relácie, potom odpoveď.').waitFor();
    await gr.getByText(/opis vstavaných pracovných postupov/).waitFor();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.equal(await consent.isChecked(),false);assert.equal(await send.isDisabled(),true);
    const title=gr.getByRole('heading',{name:'Grok'});
    assert.equal(await title.evaluate(e=>{
      const r=e.getBoundingClientRect(),log=e.closest('.first-log').getBoundingClientRect();
      return document.activeElement===e && r.top>=Math.max(0,log.top) && r.bottom<=Math.min(innerHeight,log.bottom);
    }),true,'Keyboard review starts at the visible heading');
    await page.keyboard.press('Tab');
    assert.equal(await consent.evaluate(e=>{
      const r=e.getBoundingClientRect();
      return document.activeElement===e && document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===e;
    }),true,'Consent receives keyboard focus in view');
    await consent.press('Space');await btn(gr,'Zrušiť').press('Enter');
    await review.press('Enter');assert.equal(await consent.isChecked(),false);
    assert.equal(calls.filter(q=>q.target_connection_id===grok && q.action==='send').length,0);
    await consent.press('Space');await page.keyboard.press('Tab');
    assert.equal(await send.evaluate(e=>document.activeElement===e),true);
    assignment++;grokTarget.assignment_id=assignment;await page.keyboard.press('Enter');
    await gr.getByText('Pridelenie sa zmenilo. Obnov stav a skontroluj nové zadanie.').waitFor();
    assert.equal(grokEffects,0);
    await btn(gr,'Obnoviť stav').press('Enter');await review.press('Enter');
    assert.equal(await consent.isChecked(),false);
    await consent.press('Space');await page.keyboard.press('Tab');await page.keyboard.press('Enter');
    const stateLabel=width===320?'Doručenie je neisté. Správu neposielaj znova.':'Doručenie potvrdené';
    await gr.getByText(stateLabel).waitFor();assert.equal(await editor.inputValue(),expectedDraft);
    grokReason='quota_exhausted';
    // The toggle of the details comes after the key, so the read of the reopened steps is awaited before counting.
    const readsBeforeReopen=calls.length;
    await reopen();
    for(let i=0;i<200 && calls.length===readsBeforeReopen;i++)await page.waitForTimeout(25);
    await gr.getByText(stateLabel).waitFor();assert.equal(await review.count(),0);
    // The read of the reopened steps belongs to the page before the reload; it ends before the count is taken.
    await page.waitForFunction(()=>![...document.querySelectorAll('.nx-team-review')].some(d=>d.textContent.includes('Načítava sa…')));
    const readsBeforeReload=calls.length;
    await page.reload();await gr.getByText(stateLabel).waitFor();
    await page.getByText(attempt.reply,{exact:true}).waitFor();
    assert.deepEqual(calls.slice(readsBeforeReload),[{...scope,action:'team_targets'}]);
    // A later stored receipt resolves the previously uncertain narrow-screen delivery.
    Object.assign(grokTarget,{state:'sent',reply:'Synthetic Grok reply'});
    states.claude='answered';
    const readsBefore=calls.length;
    await page.reload();
    const replies=page.locator('.first-transcript [data-replies-to="29"] .nx-manager-reply');
    for(const provider of ['Codex','Claude','Grok'])
      await replies.filter({hasText:'Synthetic '+provider+' reply'}).waitFor();
    assert.deepEqual(await replies.allTextContents(),['Synthetic Codex reply','Synthetic Claude reply','Synthetic Grok reply']);
    await page.getByText(attempt.reply,{exact:true}).waitFor();
    assert.deepEqual(calls.slice(readsBefore),[{...scope,action:'team_targets'}]);
    const grokSends=calls.filter(q=>q.target_connection_id===grok && q.action==='send');
    assert.deepEqual(grokSends,[81,82].map(id=>({...scope,action:'send',target_connection_id:grok,connection_id:grok,
      confirm:true,accept_charges:true,digest,assignment_id:id,accepted_envelope:envelope.version})));
    for(const q of calls.filter(q=>q.target_connection_id===grok && q.action==='preview'))
      assert.deepEqual(q,{...scope,action:'preview',target_connection_id:grok});
    assert.equal(grokEffects,1);
    assert.deepEqual(writes,[]);assert.deepEqual(errors,[]);
    console.log('PASS',width,'first conversation, scoped exact previews, separate approvals, draft, reload and retry');
  }finally{await page.close();}
}
(async()=>{const browser=await chromium.launch({channel:'chrome',headless:true});
  try{for(const width of [320,1440])await check(browser,width);}finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
