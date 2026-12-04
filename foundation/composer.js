// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Draft text, audio and files belong to one mounted conversation.
const composerPaths={
  send:'M21 3 14 21l-4-7-7-4 18-7ZM10 14 21 3',
  clip:'m8 13 7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7l10-10M6 15l9-9',
  mic:'M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0V5ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3m-4 0h8'
};
function composerIcon(parent,kind,label,type='button'){
  const control=add(parent,'button');
  control.type=type;control.className='nx-composer-icon';
  control.title=label;control.setAttribute('aria-label',label);
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
  const path=document.createElementNS(ns,'path');path.setAttribute('d',composerPaths[kind]);
  svg.append(path);control.append(svg);
  return control;
}
function composerBase64(blob){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(',')[1]);
    reader.onerror=()=>reject(new Error('Súbor sa nepodarilo načítať.'));
    reader.readAsDataURL(blob);
  });
}
const ongoingFileInspections=new Map();
function inspectChatFile(id){
  if(!ongoingFileInspections.has(id)){
    const pending=request('/attachment/inspect',{id}).finally(()=>ongoingFileInspections.delete(id));
    ongoingFileInspections.set(id,pending);
  }
  return ongoingFileInspections.get(id);
}
function displayReader(parent,file){
  const area=add(parent,'section');
  area.className='nx-reader-result';
  const state=add(area,'p','Kontrolujem prílohu…');
  state.setAttribute('role','status');
  const detail=add(area,'div');
  const refresh=button(area,'Overiť znovu',()=>load());
  function present(result){
    const labels={
      readable:'Príloha je čitateľná.',reader_required:'Na čítanie treba doplniť čítačku.',
      identification_required:'Treba zistiť vhodnú čítačku.',isolation_unavailable:'Izolované čítanie je nedostupné.',
      unreadable:'Prílohu sa nepodarilo prečítať.',busy:'Čítačka je zaneprázdnená.',no_text:'Čítačka v spracovanej časti nenašla text.'
    };
    state.textContent=labels[result.status] || 'Stav čítačky sa nepodarilo určiť.';
    detail.replaceChildren();
    if(result.format)add(detail,'span',result.format).dataset.userContent='';
    if(typeof result.preview==='string'){
      const preview=add(detail,'details');
      add(preview,'summary','Náhľad obsahu');
      add(preview,'pre',result.preview).dataset.userContent='';
      if(result.truncated)add(preview,'p','Náhľad je skrátený.');
      if(result.page_limit)add(preview,'p','Limit strán náhľadu: '+result.page_limit);
    }
    const req=result.request;
    if(!req)return;
    const install=req.action==='install';
    add(detail,'p',install?'Žiadosť o inštaláciu čítačky':'Žiadosť o identifikáciu čítačky');
    const list=add(detail,'dl');
    for(const [key,label] of [['component','Komponent'],['source','Zdroj'],['version','Verzia'],['scope','Rozsah']]){
      if(req[key]){add(list,'dt',label);add(list,'dd',req[key]).dataset.userContent='';}
    }
    if(req.decision==='pending' && (install || req.action==='identify')){
      const actions=add(detail,'div');
      for(const [value,title] of [['approved',install?'Schváliť inštaláciu':'Schváliť identifikáciu'],['declined','Odmietnuť']]){
        const control=button(actions,title,async()=>{
          for(const node of actions.children)node.disabled=true;
          refresh.disabled=true;
          try{
            present(await request('/attachment/decision',{id:file.id,request_id:req.id,decision:value}));
            refresh.focus({preventScroll:true});
          }catch(error){
            if(error.status===409){await load();refresh.focus({preventScroll:true});}
            else {state.textContent=error.message;for(const node of actions.children)node.disabled=false;control.focus({preventScroll:true});}
          }finally{refresh.disabled=false;}
        });
        if(install && value==='approved')control.append(' '+req.component+' '+req.version);
      }
    }else if(req.decision==='declined')add(detail,'p','Vlastník žiadosť odmietol.');
    else if(req.decision==='approved')add(detail,'p',install?'Schválené, čaká na inštaláciu cez bránu.':'Schválené, čaká na identifikáciu dôveryhodnej čítačky.');
    if(result.change_plan)button(detail,'Stiahnuť plán zmeny',()=>{
      const url=URL.createObjectURL(new Blob([JSON.stringify(result.change_plan,null,2)],{type:'application/json'}));
      const link=document.createElement('a');link.href=url;link.download='nexus-reader-plan.json';link.click();
      setTimeout(()=>URL.revokeObjectURL(url),60000);
    });
  }
  async function load(){
    refresh.disabled=true;
    try{present(await inspectChatFile(file.id));}
    catch(error){state.textContent=error.message;detail.replaceChildren();}
    finally{refresh.disabled=false;}
  }
  load();
}
function displayChatFiles(parent,row){
  for(const file of row.attachments || []){
    const link=button(parent,file.name,async()=>{
      link.disabled=true;
      try{
        const response=await fetch('/attachment?id='+encodeURIComponent(file.id),{headers:{'X-Nexus-Key':token}});
        if(!response.ok)throw new Error('Prílohu sa nepodarilo stiahnuť.');
        const url=URL.createObjectURL(await response.blob());
        const a=document.createElement('a');a.href=url;a.download=file.name;a.click();
        setTimeout(()=>URL.revokeObjectURL(url),60000);
      }catch(e){statusBox.textContent=e.message;}finally{link.disabled=false;}
    });
    link.className='nx-chat-file';link.dataset.userContent='';link.title=file.name;link.dataset.uploadId=String(file.id);
    displayReader(parent,file);
  }
}
function displayLocalRecipients(parent,row){
  const keys=Array.isArray(row.recipients)?row.recipients:[];
  if(!keys.length)return;
  const line=add(parent,'p');line.className='nx-message-address';
  add(line,'span','Adresát');line.append(' · ');
  const names=new Map((db.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name]));
  add(line,'strong',keys.map(key=>names.get(key) || key).join(', ')).dataset.userContent='';
  if(keys.length>1){add(parent,'small','Správa zostáva uložená vo vlákne.');add(parent,'small','Správa sa AI manažérom zatiaľ neodovzdá.');return;}
  const delivery=row.manager_delivery;
  if(delivery?.state==='sent'){
    add(parent,'small','Doručenie potvrdené');
    if(typeof delivery.reply==='string' && delivery.reply){
      add(parent,'strong',names.get(keys[0]) || keys[0]).dataset.userContent='';
      add(parent,'p',delivery.reply).dataset.userContent='';
    }
  }else if(delivery?.state==='uncertain'){
    add(parent,'small','Doručenie je neisté. Správu neposielaj znova.');
  }else{
    add(parent,'small','Správa zostáva uložená vo vlákne.');
    add(parent,'small','Správa sa AI manažérom zatiaľ neodovzdá.');
  }
}
function managerMessageAction(parent,item,row,onRefresh){
  if(!item || item.archived || !Array.isArray(row.recipients))return;
  const scope={thread:item.id,message:row.id};
  if(row.recipients.length>1 || (item.id===db.first && row.recipients[0]==='claude')){
    teamMessageActions(parent,scope,row.recipients);
  }else if(onRefresh && item.archived===false && !row.manager_delivery && row.recipients.length===1 &&
    row.recipients[0]==='codex' && row.body && !row.attachments?.length &&
    item.recipients?.some(person=>person.provider_key==='codex')){
    managerReview(parent,scope,null,async area=>{
      const latest=await request('/state');
      if(area.isConnected)onRefresh(latest);
    });
  }
}

// Only this reviewed native request format has a matching owner-facing explanation.
const grokEnvelopeVersion='grok-build-1.0.98-device-title-and-answer-v1';
function matchesGrokDisclosure(data,target){
  const env=data.native_envelope;
  const context=['native_system_instruction','os','shell','temporary_working_directory','date','native_rules','built_in_workflows'];
  const fields=['version','client','method','model','billing','operations','brief_in_both_requests','may_consume_allowance','additional_context'];
  return data.task_id===target.task_id && data.assignment_id===target.assignment_id &&
    data.mode==='subscription' && data.method==='grok_device' && data.billable===false &&
    typeof data.digest==='string' && data.requires_allowance_confirmation===true && env?.version===grokEnvelopeVersion &&
    Object.keys(env).length===fields.length && fields.every(key=>Object.hasOwn(env,key)) &&
    env.client==='Grok Build 1.0.98' && env.model==='grok-build' && env.method===data.method &&
    env.billing==='provider_plan' && env.brief_in_both_requests===true && env.may_consume_allowance===true &&
    Array.isArray(env.operations) && env.operations.length===2 && env.operations[0]==='session_title' && env.operations[1]==='answer' &&
    Array.isArray(env.additional_context) && env.additional_context.length===context.length && context.every(key=>env.additional_context.includes(key));
}

function grokAvailability(roster){
  const managers=Array.isArray(roster?.agents)?roster.agents.filter(agent=>agent?.provider==='grok' && agent.role==='L0+'):[];
  if(managers.length===1){
    const manager=managers[0];
    const quotas={quota_unknown:'Aktuálnu kvótu Groka sa nepodarilo overiť.',quota_stale:'Údaj o kvóte Groka už nie je aktuálny.',quota_exhausted:'Kvóta Groka je vyčerpaná.'};
    if(Object.hasOwn(quotas,manager.reason))return quotas[manager.reason];
    if(manager.state==='quota_exhausted')return quotas.quota_exhausted;
    if(manager.eligible===true && manager.state==='ready')return '';
  }
  return 'Potvrdenie pre tohto adresáta nie je dostupné.';
}

const pickupLeaseReason='public_pickup_project_lease_required';

function validCeoAssignment(scope,target){
  const positive=value=>Number.isSafeInteger(value) && value>0;
  return target.provider==='claude' && [scope.thread,scope.message,target.task_id].every(positive) &&
    typeof target.connection_id==='string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(target.connection_id);
}

function matchesCeoPickup(data,scope,target){
  return data?.provider==='claude' && data.thread===scope.thread && data.message===scope.message &&
    data.task_id===target.task_id && data.connection_id===target.connection_id &&
    Number.isSafeInteger(data.project) && data.project>0 && typeof data.policy_revision==='string' &&
    data.policy_revision.trim()!=='' && Array.from(data.policy_revision).length<=96;
}

function teamMessageActions(parent,scope,recipients){
  const singleClaude=recipients.length===1 && recipients[0]==='claude';
  const details=add(parent,'details');details.className='nx-team-review';
  const heading=add(details,'summary');
  if(singleClaude){
    add(heading,'span','Stav');heading.append(' · Claude');
  }else heading.textContent='Adresáti zadania';
  const body=add(details,'div');
  const names=new Map((db.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name]));
  let revision=0;
  async function readTargets(){
    const data=await request('/manager-message',{...scope,action:'team_targets'});
    if(data.thread!==scope.thread || data.message!==scope.message || !Array.isArray(data.targets))throw Error();
    const targets=new Map(recipients.map(provider=>[provider,[]]));
    for(const target of data.targets){
      if(!target || !targets.has(target.provider))throw Error();
      targets.get(target.provider).push(target);
    }
    const claude=targets.get('claude');
    if(claude && Array.isArray(data.blocked)){
      for(const row of data.blocked){
        if(row?.provider!=='claude' || row.reason!==pickupLeaseReason || !Number.isSafeInteger(row.task_id) ||
          row.task_id<=0 || typeof row.connection_id!=='string' || !row.connection_id)continue;
        const index=claude.findIndex(target=>target.task_id===row.task_id && target.connection_id===row.connection_id);
        const waiting={provider:'claude',task_id:row.task_id,connection_id:row.connection_id,reason:pickupLeaseReason};
        if(index<0)claude.push(waiting);
        else if(claude[index].state==='pickup')claude[index]=waiting;
      }
    }
    return targets;
  }
  async function load(){
    const seq=++revision;
    body.replaceChildren();add(body,'p','Načítava sa…');
    try{
      const targets=await readTargets();
      if(seq!==revision || !details.isConnected || !details.open)return;
      body.replaceChildren();
      const list=add(body,'ul');
      for(const [provider,entries] of targets)renderProvider(add(list,'li'),provider,entries);
    }catch{
      if(seq!==revision || !details.isConnected || !details.open)return;
      body.replaceChildren();
      add(body,'p','Náhľad sa nepodarilo overiť.');
      button(body,'Obnoviť stav',()=>{heading.focus();void load();});
    }
  }
  function renderProvider(row,provider,entries,restoreTarget=null){
    row.replaceChildren();
    const name=add(row,'strong',names.get(provider)||provider);
    name.dataset.userContent='';name.id='team-recipient-'+crypto.randomUUID();
    let readiness;
    if(provider==='grok' && (!entries.length || entries.some(target=>target.state==='review'))){
      readiness=request('/agent-readiness').then(grokAvailability,()=>grokAvailability(null));
    }
    if(!entries.length){
      const note=add(row,'p','Potvrdenie pre tohto adresáta nie je dostupné.');
      readiness?.then(reason=>{if(reason && note.isConnected)note.textContent=reason;});
    }
    let focusBox=null;
    for(const target of entries){
      const box=add(row,'div');
      if(restoreTarget && target.task_id===restoreTarget.task_id && target.connection_id===restoreTarget.connection_id)focusBox=box;
      box.setAttribute('role','group');
      const labels=[name.id];
      if(entries.length>1){
        const account=add(box,'code',[target.connection_id,target.task_id].filter(Boolean).join(' · '));
        account.dataset.userContent='';account.id='team-target-'+crypto.randomUUID();labels.push(account.id);
      }
      box.setAttribute('aria-labelledby',labels.join(' '));
      showTarget(box,target,readiness);
    }
    if(restoreTarget){
      const destination=focusBox?.querySelector('button') || name;
      if(destination===name)name.tabIndex=-1;
      destination.focus();
    }
    function showLeaseNotice(box,target,focus){
      box.replaceChildren();
      if(entries.length===1){
        const line=add(box,'p');add(line,'span','Úloha');line.append(' #'+target.task_id);
      }
      add(box,'p','Claude čaká na pracovné spojenie v pridelenom projekte. Keď bude pripravené, obnov stav.');
      const status=add(box,'span');status.setAttribute('role','status');
      const retry=button(box,'Obnoviť stav',async()=>{
        if(retry.getAttribute('aria-disabled')==='true')return;
        retry.setAttribute('aria-disabled','true');status.textContent='Načítava sa…';
        try{
          const targets=await readTargets();
          if(!retry.isConnected || !details.open)return;
          renderProvider(row,provider,targets.get(provider),document.activeElement===retry?target:null);
        }catch{
          if(retry.isConnected){status.textContent='Stav sa nepodarilo načítať.';retry.removeAttribute('aria-disabled');}
        }
      });
      if(focus)retry.focus();
    }
    async function showTarget(box,target,readiness){
      if(target.provider==='claude' && target.reason===pickupLeaseReason && !target.state){
        showLeaseNotice(box,target,false);return;
      }
      if(target.provider==='claude' && target.state==='answered'){
        if(!Number.isSafeInteger(target.task_id) || target.task_id<=0 || typeof target.connection_id!=='string' ||
          !target.connection_id.trim() || typeof target.reply!=='string' || !target.reply.trim()){
          add(box,'p','Náhľad sa nepodarilo overiť.');return;
        }
        add(box,'p','Agent odpovedal');
        const reply=add(box,'p',target.reply);
        reply.className='nx-manager-reply';reply.dataset.userContent='';
        return;
      }
      const ceo=['ceo_review','ceo_approved','ceo_picked_up'].includes(target.state);
      if(ceo){
        if(entries.length!==1 || !validCeoAssignment(scope,target)){
          add(box,'p','Platné pridelenie pre túto úlohu sa nepodarilo overiť.');return;
        }
        if(target.state!=='ceo_review'){
          add(box,'p',target.state==='ceo_approved'?'Text je schválený na prevzatie.':'Claude prevzal schválený text.');
          button(box,'Obnoviť stav',()=>{heading.focus();void load();});return;
        }
      }
      const labels={sent:'Doručenie potvrdené',uncertain:'Doručenie je neisté. Správu neposielaj znova.',
        approved_for_pickup:'Lokálne prevzatie podkladu povolené',picked_up:'Podklad prevzatý v Nexuse'};
      if(Object.hasOwn(labels,target.state)){
        add(box,'p',labels[target.state]);
        if(target.state==='sent' && typeof target.reply==='string' && target.reply)add(box,'p',target.reply).dataset.userContent='';
        if(singleClaude && ['approved_for_pickup','picked_up'].includes(target.state)){
          button(box,'Obnoviť stav',()=>{heading.focus();void load();});
        }
        return;
      }
      const codex=target.provider==='codex' && target.state==='review';
      const claude=target.provider==='claude' && target.state==='pickup' && Number.isSafeInteger(target.task_id) && target.task_id>0;
      const grok=target.provider==='grok' && target.state==='review';
      if(grok){
        if(!Number.isSafeInteger(target.assignment_id) || target.assignment_id<=0 || !Number.isSafeInteger(target.task_id) || target.task_id<=0){
          add(box,'p','Platné pridelenie pre túto úlohu sa nepodarilo overiť.');return;
        }
        const note=add(box,'p','Načítava sa…');
        const reason=await readiness;
        if(!box.isConnected || !details.open)return;
        if(reason){note.textContent=reason;return;}
        note.remove();
      }
      if((codex || claude || grok || ceo) && typeof target.connection_id==='string' && target.connection_id){
        managerReview(box,scope,target,async()=>{
          if(details.open && details.isConnected){heading.focus();await load();}
        },claude?focus=>showLeaseNotice(box,target,focus):null);
      }else add(box,'p','Potvrdenie pre tohto adresáta nie je dostupné.');
    }
  }
  details.ontoggle=()=>{
    if(details.open)void load();
    else {revision++;body.replaceChildren();}
  };
  if(singleClaude)details.open=true;
}

function managerReview(parent,scope,target,refresh,onMissingLease){
  const pickup=target?.provider==='claude';
  const grok=target?.provider==='grok';
  const ceo=pickup && target.state==='ceo_review';
  const binding=target?{target_connection_id:target.connection_id}:{};
  const actionScope=pickup?{task:target.task_id,...binding}:{...scope,...binding};
  const area=add(parent,'div');area.className='nx-manager-review';
  const status=add(area,'div');status.setAttribute('aria-live','polite');
  const previewButton=button(area,ceo?'Skontrolovať text pre Claude':pickup?'Náhľad prevzatia podkladu':'Náhľad pre manažéra',preview);
  let busy=false;
  async function preview(){
    if(busy)return;
    busy=true;previewButton.disabled=true;status.replaceChildren();
    try{
      const data=await request('/manager-message',{...actionScope,action:ceo?'preview_ceo_pickup':pickup?'preview_pickup':'preview'});
      if(!area.isConnected)return;
      if(data.thread!==scope.thread || data.message!==scope.message ||
        (target && data.connection_id!==target.connection_id))throw Error();
      if(ceo && (data.state!=='needs_ceo_approval' || !matchesCeoPickup(data,scope,target)))throw Error();
      if(['sent','uncertain'].includes(data.state)){await refresh(area);return;}
      if(data.state==='saved_local'){
        status.textContent=grok?'Platné pridelenie pre túto úlohu sa nepodarilo overiť.':'Správa zostáva uložená vo vlákne.';return;
      }
      if(typeof data.preview!=='string' || !data.preview || data.provider!==(target?.provider || 'codex'))throw Error();
      let confirmation,label,allowance;
      if(ceo){
        if(!data.preview.trim() || Array.from(data.preview).length>12000 ||
          typeof data.approval!=='string' || !/^[0-9a-f]{64}$/i.test(data.approval))throw Error();
        confirmation={...actionScope,action:'approve_ceo_pickup',confirm:true,digest:data.approval};
        label='Sprístupniť tento text pre Claude';
      }else if(pickup){
        if(data.state!=='needs_pickup_approval' || data.task_id!==target.task_id || !/^[0-9a-f]{64}$/.test(data.approval))throw Error();
        confirmation={...actionScope,action:'approve_pickup',confirm:true,digest:data.approval};
        label='Povoliť lokálne prevzatie podkladu';
      }else{
        if(target?.assignment_id!=null && target.assignment_id!==data.assignment_id)throw Error();
        if(data.state!=='needs_approval' || !['api','subscription'].includes(data.mode) || typeof data.billable!=='boolean' ||
          !/^[0-9a-f]{64}$/.test(data.digest) || !data.connection_id || !data.method)throw Error();
        confirmation={...actionScope,action:'send',connection_id:data.connection_id,digest:data.digest,
          confirm:true,accept_charges:data.billable};
        if(data.assignment_id!=null){
          if(!Number.isSafeInteger(data.assignment_id) || data.assignment_id<=0)throw Error();
          confirmation.assignment_id=data.assignment_id;
        }
        if(grok){
          if(!matchesGrokDisclosure(data,target))throw Error();
          confirmation.accepted_envelope=data.native_envelope.version;
          label='Odoslať Grokovi';
        }else label=data.billable?'Schváliť odoslanie a poplatok':'Schváliť odoslanie';
      }
      previewButton.hidden=true;
      const title=add(status,(grok || ceo)?'h4':'strong',grok?'Grok':pickup?'Claude':'Codex');
      title.dataset.userContent='';
      if(grok || ceo)title.tabIndex=-1;
      if(ceo){
        for(const [label,value] of [['Projekt',data.project],['Úloha',data.task_id],['Aktuálne pripojenie',data.connection_id],['Verzia pravidiel',data.policy_revision]]){
          const line=add(status,'div');add(line,'span',label);line.append(' · ');
          add(line,'bdi',String(value)).dataset.userContent='';
        }
      }else{
        const route=[data.mode,data.method,data.project].filter(Boolean).join(' · ');
        if(route)add(status,'p',route).dataset.userContent='';
      }
      if(grok){
        const env=data.native_envelope;
        add(status,'p',[env.client,env.model].join(' · ')).dataset.userContent='';
        for(const [key,value] of [['Úloha',data.task_id],['Pridelenie',data.assignment_id],['Aktuálne pripojenie',data.connection_id]]){
          const line=add(status,'div');add(line,'span',key);line.append(' · ');
          add(line,'bdi',String(value)).dataset.userContent='';
        }
        add(status,'p','Grok dostane celé zadanie dvakrát. Najprv vytvorí názov relácie, potom odpoveď.');
        add(status,'p','Pri odpovedi klient pridá systémové pokyny, údaje o operačnom systéme a príkazovom prostredí, cestu k dočasnému pracovnému priečinku, dátum, vlastné pravidlá a opis vstavaných pracovných postupov.');
      }
      add(status,'pre',data.preview).dataset.userContent='';
      if(grok){
        const choice=add(status,'label');choice.className='nx-grok-allowance';
        allowance=add(choice,'input');allowance.type='checkbox';
        add(choice,'span','Súhlasím s čerpaním kvóty tohto predplatného pre obe požiadavky.');
      }
      if(!pickup && data.billable)add(status,'p','Odoslanie môže byť účtované.');
      const approve=button(status,label,async()=>{
        if(busy || (ceo && (!area.isConnected || !area.closest('details')?.open)) || (allowance && !allowance.checked))return;
        if(allowance)allowance.disabled=true;
        busy=true;approve.disabled=true;cancel.disabled=true;
        try{
          const result=await request('/manager-message',grok?{...confirmation,accept_charges:allowance.checked}:confirmation);
          if(!area.isConnected)return;
          if(ceo){
            if(result.state!=='ceo_approved' || !matchesCeoPickup(result,scope,target) ||
              result.project!==data.project || result.policy_revision!==data.policy_revision)throw Error();
          }else if(pickup){
            if(result.state!=='approved_for_pickup' || result.task!==target.task_id || result.connection_id!==target.connection_id)throw Error();
          }else if(!['sent','uncertain'].includes(result.state) || result.thread!==scope.thread || result.message!==scope.message ||
            (target && result.connection_id!==target.connection_id) || result.assignment_id!==confirmation.assignment_id ||
            (grok && result.accepted_envelope!==confirmation.accepted_envelope))throw Error();
          await refresh(area);
        }catch(error){
          if(!area.isConnected)return;
          if(onMissingLease && error.status===409 && error.code===pickupLeaseReason){onMissingLease(area.contains(document.activeElement) || document.activeElement===document.body);return;}
          status.replaceChildren();
          let message=pickup?'Stav povolenia treba overiť.':'Stav odoslania treba overiť.';
          if(grok && error.code==='grok_pilot_assignment_changed')message='Pridelenie sa zmenilo. Obnov stav a skontroluj nové zadanie.';
          if(grok && error.code==='agent_readiness_required')message='Over dostupnosť Groka a aktuálnu kvótu jeho účtu.';
          add(status,'p',message);
          const retry=button(status,'Obnoviť stav',async()=>{
            retry.disabled=true;try{await refresh(area);}catch{retry.disabled=false;}
          });
          retry.focus();
        }finally{busy=false;}
      });
      const cancel=button(status,'Zrušiť',()=>{status.replaceChildren();previewButton.hidden=false;previewButton.focus();});
      if(allowance){
        approve.disabled=true;
        allowance.onchange=()=>{approve.disabled=!allowance.checked;};
        title.focus();
      }else if(ceo)title.focus();
      else approve.focus();
    }catch(error){
      if(!area.isConnected)return;
      if(onMissingLease && error.status===409 && error.code===pickupLeaseReason)onMissingLease(area.contains(document.activeElement) || document.activeElement===document.body);
      else status.textContent='Náhľad sa nepodarilo overiť.';
    }
    finally{busy=false;previewButton.disabled=false;}
  }
}
function primaryRecipientControl(panel,thread,applyPreference){
  const label=add(panel,'label');label.className='nx-primary-choice';
  add(label,'span','Hlavný adresát');
  const select=add(label,'select');
  const save=button(panel,'Uložiť hlavného adresáta',saveChoice);
  const notice=add(panel,'p');notice.setAttribute('role','status');
  const again=button(panel,'Obnoviť stav',()=>refresh());again.hidden=true;
  const endpoint='/thread-primary';
  let latest=null,sequence=0,saving=false,editRevision=null;
  function key(choice){return choice?JSON.stringify([choice.provider,choice.connection_id]):'';}
  function valid(choice){return choice && typeof choice.provider==='string' && choice.provider &&
    typeof choice.connection_id==='string' && choice.connection_id.trim();}
  function show(data){
    if(data?.thread!==thread || !Number.isSafeInteger(data.revision) || data.revision<0 ||
      !Array.isArray(data.choices) || !data.choices.every(valid) ||
      (data.preferred!==null && !valid(data.preferred)))throw Error();
    const saved=key(data.preferred),choices=new Set(data.choices.map(key));
    if(choices.size!==data.choices.length || data.state!==(saved?(choices.has(saved)?'available':'unavailable'):'unset'))throw Error();
    const previous=select.value;
    if(data.revision!==editRevision || (previous && !choices.has(previous)))editRevision=null;
    latest=data;select.replaceChildren();
    const none=add(select,'option','Bez hlavného adresáta');none.value='';
    const names=new Map((db.l0_providers || []).map(p=>[p.provider_key,p.display_name]));
    for(const choice of [...data.choices,...(data.state==='unavailable'?[data.preferred]:[])]){
      const option=add(select,'option',(names.get(choice.provider)||choice.provider)+' · '+choice.connection_id);
      option.dataset.userContent='';option.value=key(choice);option.disabled=!choices.has(option.value);
    }
    select.value=editRevision!==null?previous:saved;
    notice.textContent=data.state==='unavailable'?'Uložené spojenie hlavného adresáta je nedostupné.':'';
    again.hidden=true;select.disabled=false;save.disabled=select.value===saved;
    applyPreference(data);
  }
  function failed(){
    latest=null;select.disabled=save.disabled=true;again.hidden=false;
    notice.textContent='Hlavného adresáta sa nepodarilo overiť.';
    applyPreference(null);
  }
  async function refresh(){
    if(saving)return;
    const seq=++sequence;
    try{
      const data=await request(endpoint+'?thread='+encodeURIComponent(thread));
      if(seq===sequence && panel.isConnected)show(data);
    }catch{if(seq===sequence && panel.isConnected)failed();}
  }
  async function saveChoice(){
    if(saving || !latest || select.value===key(latest.preferred))return;
    const choice=latest.choices.find(choice=>key(choice)===select.value);
    const next=choice?{provider:choice.provider,connection_id:choice.connection_id}:null;
    if(!next && select.value)return;
    const revision=latest.revision;
    ++sequence;saving=true;select.disabled=save.disabled=true;
    try{
      const data=await request(endpoint,{thread,expected_revision:revision,request_id:crypto.randomUUID(),confirm:true,preferred:next});
      if(!panel.isConnected)return;
      editRevision=null;show(data);
      if(key(data.preferred)!==key(next))throw Error();
      notice.textContent='Hlavný adresát je uložený.';
    }catch{
      saving=false;editRevision=null;await refresh();
      if(panel.isConnected && latest)notice.textContent='Uloženie hlavného adresáta sa nepotvrdilo. Skontroluj aktuálny výber.';
    }finally{saving=false;}
  }
  select.onchange=()=>{editRevision=latest?.revision??null;save.disabled=!latest || select.value===key(latest.preferred);};
  select.disabled=save.disabled=true;void refresh();
  return {refresh};
}
function composeChat(form,thread,onSent,openManager=null){
  // Chips replace the recipient list once at least one manager is nominated; until then the list stays.
  const chipCapable=typeof openManager==='function';let chipMode=false;
  form.classList.add('nx-composer');
  const head=add(form,'div');head.className='nx-compose-head';
  const uid=crypto.randomUUID();
  const label=add(head,'label','Správa');label.htmlFor='message-'+uid;
  if(chipCapable){label.className='nx-editor-name';head.classList.add('nx-chip-head');}
  const holder=add(head,'div');holder.className='nx-address';
  const addressLabel=add(holder,'span','Adresát');addressLabel.id='address-'+uid;
  const toggle=button(holder,'',()=>setOpen(panel.hidden,true));
  toggle.className='nx-address-toggle';toggle.setAttribute('aria-expanded','false');
  const value=add(toggle,'span');value.id='address-value-'+uid;
  const count=add(toggle,'strong');
  toggle.setAttribute('aria-labelledby',addressLabel.id+' '+value.id);
  const panel=add(form,'fieldset');panel.className='nx-address-panel';panel.hidden=true;
  panel.id='recipients-'+uid;toggle.setAttribute('aria-controls',panel.id);
  add(panel,'legend','Adresát');
  // The administrator's switch: while off, no AI manager can be chosen and nothing for one is stored.
  let aiOff=db.ai_manager_messages===false;
  const options=add(panel,'div');
  let nominated=[],lastMembers=null,activeChip=null,nominationsReady=false;
  const context=chipCapable?add(form,'section'):null;
  if(chipCapable){context.className='nx-manager-context';context.id='manager-actions-'+uid;context.hidden=true;}
  function placeOptions(){
    toggle.classList.toggle('rd-btn',chipMode);
    if(chipMode){
      options.className='nx-manager-chips';options.setAttribute('role','group');options.setAttribute('aria-labelledby',addressLabel.id);
      holder.insertBefore(options,toggle);toggle.setAttribute('aria-labelledby',value.id);
    }else{
      options.removeAttribute('class');options.removeAttribute('role');options.removeAttribute('aria-labelledby');
      panel.insertBefore(options,empty);toggle.setAttribute('aria-labelledby',addressLabel.id+' '+value.id);
    }
  }
  const empty=add(panel,'p','Toto vlákno nemá dostupných adresátov. Správa sa uloží do vlákna.');
  const unavailable=add(panel,'p','Zoznam adresátov sa nepodarilo overiť.');
  unavailable.hidden=true;unavailable.setAttribute('role','status');
  const reload=button(panel,'Obnoviť stav',()=>refreshMembers());reload.hidden=true;
  const staleNotice=add(panel,'p','Výber adresátov sa zmenil. Skontroluj ho pred odoslaním.');
  staleNotice.hidden=true;staleNotice.setAttribute('role','status');
  const reset=button(panel,'Použiť dostupný výber',()=>{
    if(hasPrimary && !manual && (!primaryMatches() || mustReview))chosen.clear();
    for(const key of chosen)if(!canAddress(key))chosen.delete(key);
    manual=true;mustReview=false;draftId=null;paintSelection();toggle.focus();
  });
  const row=add(form,'div');row.className='nx-compose-row';
  const text=add(row,'textarea');text.id=label.htmlFor;text.name='body';
  text.maxLength=12000;text.required=true;
  // Permanent notice at the message field; the AI managers' text route is closed in this release.
  const warning=add(form,'p','Nepíšte sem údaje klientov: ceny, zmluvy, mená klientov a ich zamestnancov.');warning.className='nx-compose-warning';warning.id='message-warning-'+uid;
  text.setAttribute('aria-describedby',warning.id);
  const switchedOff=add(form,'p','Správy AI manažérom sú zatiaľ vypnuté. Text sa neuloží ani neodovzdá. Zapnú sa po schválení ochrany údajov.');switchedOff.className='nx-address-off';switchedOff.id='message-off-'+uid;switchedOff.hidden=true;
  const actions=add(row,'div');actions.className='nx-compose-actions';
  const picker=add(form,'input');picker.type='file';picker.multiple=true;picker.hidden=true;
  const clip=composerIcon(actions,'clip','Priložiť súbor');
  const mic=composerIcon(actions,'mic','Hlasové zadávanie');
  mic.setAttribute('aria-pressed','false');
  const privateChat=db.item?.some(i=>i.id===thread && i.archived===false);
  const send=composerIcon(actions,'send',privateChat?'Uložiť správu':'Odoslať správu','submit');
  const chips=add(form,'ul');chips.className='nx-file-list';chips.hidden=true;
  const feedback=add(form,'div');feedback.className='nx-compose-feedback';feedback.setAttribute('role','status');
  let files=[],draftId=null,pendingId=null,sending=false;
  function showFiles(){
    chips.replaceChildren();chips.hidden=!files.length;text.required=!files.length;
    for(const file of files){
      const li=add(chips,'li');add(li,'span',file.name).dataset.userContent='';
      const remove=button(li,'×',()=>{files=files.filter(f=>f!==file);draftId=null;showFiles();clip.focus();});
      remove.setAttribute('aria-label','Odstrániť prílohu');remove.title=file.name;
    }
  }
  let members=new Map(), mustReview=false, lastRoster=null, refreshId=0, rosterUnknown=false;
  const chosen=new Set();
  const hasPrimary=thread===db.first && db.mode==='owner-mariadb' && db.onboarding===true;
  let primary=null,projection=null,bound=null,manual=false;
  function primaryMatches(){
    if(!hasPrimary || manual)return true;
    if(!projection || projection.state==='unavailable')return false;
    if(!bound)return projection.state==='unset';
    return projection.state==='available' && projection.revision===bound.revision &&
      projection.preferred.provider===bound.provider && projection.preferred.connection_id===bound.connection_id;
  }
  function usePreference(){
    chosen.clear();bound=null;
    if(projection?.preferred && !aiOff){
      const {provider,connection_id}=projection.preferred;
      chosen.add(provider);bound={provider,connection_id,revision:projection.revision};
    }
  }
  function readPreference(data){
    projection=data;
    if(data && !manual && !pendingId && !text.value && !files.length && !sending){
      usePreference();mustReview=false;
    }
    paintSelection();
  }
  function setOpen(value,opening=false){
    if(value && chipMode)closeChip(false);
    panel.hidden=!value;toggle.setAttribute('aria-expanded',String(value));
    if(value && opening){refreshMembers();primary?.refresh();}
  }
  function paintSelection(){
    const names=[...chosen].map(key=>members.get(key) || key).join(', ');
    toggle.classList.toggle('has-selection',!chipMode && chosen.size>0);
    toggle.classList.toggle('single-primary',hasPrimary && chosen.size===1);
    // With chips the names are on the chips; the toggle is only the sending settings (never "Tento rozhovor").
    if(chipMode){delete value.dataset.userContent;value.textContent='Nastavenia odosielania';}
    else if(chosen.size){value.dataset.userContent='';value.textContent=names;}
    else {delete value.dataset.userContent;value.textContent='Tento rozhovor';}
    count.textContent=chosen.size?chosen.size+' / '+members.size:'';
    count.setAttribute('aria-hidden','true');
    toggle.title=chipMode?'Nastavenia odosielania':chosen.size?'Vybrať adresátov':'Správa bez priameho adresáta';
    for(const box of options.querySelectorAll('input')){
      box.checked=chosen.has(box.value);
      box.disabled=aiOff || (chipMode && (sending || rosterUnknown || !members.has(box.value)));
    }
    switchedOff.hidden=!aiOff;text.setAttribute('aria-describedby',aiOff?warning.id+' '+switchedOff.id:warning.id);
    for(const control of panel.querySelectorAll('.nx-primary-choice'))control.hidden=aiOff;
    const stale=[...chosen].some(key=>!canAddress(key)) || !primaryMatches();
    reset.textContent=hasPrimary && !manual && (!primaryMatches() || mustReview)?'Zrušiť predvýber pre túto správu':'Použiť dostupný výber';
    unavailable.hidden=reload.hidden=!rosterUnknown;
    options.hidden=!chipMode && rosterUnknown;
    staleNotice.hidden=reset.hidden=rosterUnknown || !(mustReview || stale);
    empty.hidden=rosterUnknown || members.size>0 || chosen.size>0 || mustReview;
  }
  function canAddress(key){return members.has(key) && (!chipMode || nominated.includes(key));}
  function closeChip(focus){
    if(!activeChip)return;
    const source=activeChip;activeChip=null;source.setAttribute('aria-expanded','false');
    context.hidden=true;context.replaceChildren();if(focus)source.focus();
  }
  function openChip(source,key){
    if(activeChip===source){closeChip(true);return;}
    closeChip(false);setOpen(false);activeChip=source;source.setAttribute('aria-expanded','true');
    document.dispatchEvent(new CustomEvent('nexus-agent-card-open',{detail:{agent_id:key,provider:key,thread}}));
    context.hidden=false;context.setAttribute('aria-labelledby',source.id);
    const actions=add(context,'div');actions.className='first-actions';
    const facts=add(context,'div');
    const limits=button(actions,'Limity',async()=>{
      const output=add(document.createDocumentFragment(),'div');facts.replaceChildren(output);
      add(output,'p','Načítava sa…');
      try{
        const {renderManagerFacts}=await import('/agent-readiness.js');
        await renderManagerFacts(output,key,{add,request});
      }catch{if(output.isConnected)output.textContent='Údaj zatiaľ nie je napojený.';}
    });
    button(actions,'Nastavenia manažéra',()=>{
      if(openManager(key))closeChip(false);
      else facts.textContent='Stav nastavenia sa nepodarilo načítať.';
    });
    button(actions,'Obnoviť stav',()=>{refreshMembers();limits.click();});
    button(actions,'Zavrieť',()=>closeChip(true));
    limits.focus();
  }
  function updateMembers(state,fromServer=true){
    const chat=state.item?.find(i=>i.kind==='chat' && i.id===thread);
    const roster=Array.isArray(chat?.recipients)?chat.recipients:[];
    aiOff=state.ai_manager_messages===false;
    // The chosen recipients stay with the draft while off; they are only disabled (paintSelection).
    const next=new Map(roster.filter(m=>m && typeof m.provider_key==='string' && typeof m.display_name==='string')
      .map(m=>[m.provider_key,m.display_name]));
    lastMembers=state;
    const key=JSON.stringify([Array.from(next),nominated]);
    if(fromServer)rosterUnknown=false;
    if(key===lastRoster){paintSelection();return;}
    const focused=options.contains(document.activeElement)?document.activeElement:null;
    const focusedKey=focused?.value || focused?.dataset.manager;
    const hadContextFocus=chipCapable && context.contains(document.activeElement);
    const openKey=activeChip?.dataset.manager;
    closeChip(false);
    if(!hasPrimary && lastRoster===null && chat?.archived===false && roster.length===1 && next.size===1)
      chosen.add(next.keys().next().value);
    members=next;lastRoster=key;
    if((!chipCapable || nominationsReady) && [...chosen].some(k=>!canAddress(k)))mustReview=true;
    options.replaceChildren();
    if(chipMode!==(chipCapable && nominated.length>0)){chipMode=!chipMode;placeOptions();}
    for(const key of chipMode?nominated:members.keys()){
      const name=members.get(key) || db.l0_providers?.find(slot=>slot.provider_key===key)?.display_name || key;
      const chip=chipMode?add(options,'span'):options;
      const option=add(chip,'label'), box=add(option,'input');box.type='checkbox';box.value=key;
      add(option,'span',name).dataset.userContent='';
      if(chipMode){
        chip.className='nx-manager-chip';
        const more=button(chip,'',()=>openChip(more,key));more.dataset.manager=key;
        const title=add(more,'span','Možnosti manažéra');title.className='nx-editor-name';
        more.append(' ');add(more,'span',name).className='nx-editor-name';more.lastChild.dataset.userContent='';
        add(more,'span').setAttribute('aria-hidden','true');
        more.id='actions-'+uid+'-'+key;more.setAttribute('aria-controls',context.id);more.setAttribute('aria-expanded','false');
      }
      box.onchange=()=>{
        if(hasPrimary){
          if(!manual && (!primaryMatches() || mustReview))chosen.clear();
          manual=true;mustReview=false;
        }
        if(box.checked)chosen.add(key);else chosen.delete(key);
        draftId=null;paintSelection();
      };
    }
    paintSelection();
    if(focused || hadContextFocus){
      const list=options.querySelectorAll(focused?.tagName==='INPUT'?'input':'button');
      ([...list].find(n=>!n.disabled && (n.dataset.manager || n.value)===(focusedKey || openKey)) || toggle).focus({preventScroll:true});
    }
  }
  async function refreshMembers(){
    const seq=++refreshId;
    try{
      const state=await request('/state');
      if(form.isConnected && seq===refreshId)updateMembers(state);
    }catch{if(form.isConnected && seq===refreshId){rosterUnknown=true;paintSelection();}}
  }
  form.addEventListener('keydown',e=>{
    if(e.key==='Escape' && activeChip){
      e.preventDefault();e.stopPropagation();closeChip(true);return;
    }
    if(e.key==='Escape' && !panel.hidden){
      e.preventDefault();e.stopPropagation();setOpen(false);toggle.focus();
    }
  });
  form.addEventListener('focusout',e=>{
    if(activeChip && e.relatedTarget && !context.contains(e.relatedTarget) && e.relatedTarget!==activeChip)closeChip(false);
    // Focus moving to Send keeps the panel: closing it now would move Send under the pointer and lose the click.
    if(e.relatedTarget && e.relatedTarget!==send && !panel.contains(e.relatedTarget) && !holder.contains(e.relatedTarget))setOpen(false);
  });
  updateMembers(db);
  if(hasPrimary)primary=primaryRecipientControl(panel,thread,readPreference);
  clip.onclick=()=>picker.click();
  picker.onchange=()=>{
    const chosen=[...files,...picker.files];picker.value='';
    if(!chosen.length)return;
    const err=validateChatFiles(chosen);
    if(err){feedback.textContent=err;return;}
    feedback.textContent='';files=chosen;draftId=null;showFiles();
  };
  text.addEventListener('input',()=>{draftId=null;});
  const voice=bindComposerVoice(form,text,mic,feedback,send);
  form.onsubmit=async event=>{
    event.preventDefault();
    if(sending || voice.busy() || (!text.value.trim() && !files.length))return;
    // Off: the message field has no route at all; the text and the chosen recipients stay with the draft.
    if(aiOff){feedback.textContent='Správy AI manažérom sú zatiaľ vypnuté. Text sa neuloží ani neodovzdá. Zapnú sa po schválení ochrany údajov.';return;}
    const checkingPrior=pendingId!==null && pendingId===draftId;
    if(!checkingPrior && ((rosterUnknown && chosen.size) || mustReview || !primaryMatches() || [...chosen].some(key=>!canAddress(key)))){
      setOpen(true);(rosterUnknown?reload:reset).focus();return;
    }
    const targets=[...chosen].sort();
    const body=text.value,selected=files.slice(),id=draftId??=crypto.randomUUID();
    toggle.disabled=panel.disabled=true;
    sending=true;send.disabled=mic.disabled=clip.disabled=true;
    if(chipMode){closeChip(false);options.inert=true;paintSelection();}
    for(const b of chips.querySelectorAll('button'))b.disabled=true;
    feedback.textContent='';
    try{
      const payload={action:'message',thread,request_id:id,body,recipients:targets};
      if(hasPrimary && !manual && bound)payload.primary_preference={...bound};
      if(selected.length)payload.attachments=await Promise.all(selected.map(async file=>({name:file.name,data:await composerBase64(file)})));
      pendingId=id;
      const receipt=await request('/change',payload);
      if(targets.length && (!receipt.message_id || receipt.id!==thread ||
          receipt.delivery_state!=='local_receipt' || receipt.agent_received!==false ||
          !Array.isArray(receipt.recipients) || JSON.stringify([...receipt.recipients].sort())!==JSON.stringify(targets))){
        throw new Error('Zápis pre vybraných adresátov sa nepodarilo potvrdiť.');
      }
      if(!form.isConnected)return;
      if(body===text.value){
        text.value='';
        if(hasPrimary){manual=false;mustReview=false;usePreference();paintSelection();}
      }
      files=[];draftId=pendingId=null;showFiles();
      try{
        const state=await request('/state');
        if(form.isConnected){updateMembers(state);onSent(state);
          if(targets.length)feedback.textContent='Správa sa AI manažérom zatiaľ neodovzdá.';
        }
      }catch{
        // Stored, but the history could not be refreshed: the closed AI route must still be stated.
        feedback.replaceChildren();add(feedback,'span','Správa je uložená. Históriu sa nepodarilo obnoviť.');
        if(targets.length){feedback.append(' ');add(feedback,'span','Správa sa AI manažérom zatiaľ neodovzdá.');}
      }
    }catch(e){
      if(e.status===409)pendingId=null;
      if(form.isConnected && e.code==='ai_messages_disabled'){
        aiOff=true;paintSelection();feedback.textContent='Správy AI manažérom sú zatiaľ vypnuté. Text sa neuloží ani neodovzdá. Zapnú sa po schválení ochrany údajov.';
      }else if(form.isConnected && e.code==='recipient_unavailable'){
        mustReview=true;setOpen(true);await Promise.all([refreshMembers(),primary?.refresh()]);paintSelection();
        feedback.textContent='Výber adresátov sa zmenil. Skontroluj ho pred odoslaním.';
      }else if(form.isConnected)feedback.textContent=e.message;
    }
    finally{
      sending=false;send.disabled=mic.disabled=clip.disabled=false;
      toggle.disabled=panel.disabled=false;
      if(chipMode){options.inert=false;paintSelection();}
      for(const b of chips.querySelectorAll('button'))b.disabled=false;
    }
  };
  return {updateMembers(state){++refreshId;updateMembers(state);},nominations(keys){
    if(!chipCapable || !Array.isArray(keys) || keys.length>3 || new Set(keys).size!==keys.length ||
      !keys.every(key=>typeof key==='string' && key))return;
    nominationsReady=true;nominated=keys.slice();if(lastMembers)updateMembers(lastMembers,false);
  }};
}
function validateChatFiles(files){
  if(files.length>3 || files.reduce((total,file)=>total+file.size,0)>1048576)return 'Najviac 3 prílohy, spolu 1 MiB.';
  if(files.some(file=>!file.size))return 'Prázdny súbor sa nedá priložiť.';
  return '';
}

// The local recognizer accepts at most thirty seconds of mono PCM16 at 16 kHz.
async function dictationWav(blob,seconds){
  const rate=16000;
  const decoder=new OfflineAudioContext(1,1,rate);
  const buffer=await decoder.decodeAudioData(await blob.arrayBuffer());
  const frames=Math.min(Math.floor(seconds*rate),buffer.length);
  if(!frames)throw new Error('Empty audio');
  const render=new OfflineAudioContext(1,frames,rate);
  const source=render.createBufferSource();source.buffer=buffer;
  source.connect(render.destination);source.start();
  const audio=(await render.startRendering()).getChannelData(0);
  const bytes=new ArrayBuffer(44+frames*2),view=new DataView(bytes);
  const tag=(i,name)=>{for(const ch of name)view.setUint8(i++,ch.charCodeAt(0));};
  tag(0,'RIFF');view.setUint32(4,bytes.byteLength-8,true);tag(8,'WAVE');tag(12,'fmt ');
  view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);
  view.setUint32(24,rate,true);view.setUint32(28,rate*2,true);
  view.setUint16(32,2,true);view.setUint16(34,16,true);
  tag(36,'data');view.setUint32(40,frames*2,true);
  for(let i=0;i<frames;i++){
    const value=Math.max(-1,Math.min(1,audio[i]));
    view.setInt16(44+i*2,Math.round(value*(value<0?32768:32767)),true);
  }
  return new Blob([bytes],{type:'audio/wav'});
}

function bindComposerVoice(form,text,mic,feedback,send){
  let active=null,stop=null,cancel=null,alive=true,timer;
  const observer=new MutationObserver(()=>{if(!form.isConnected)dispose();});
  observer.observe(pane,{childList:true});
  window.addEventListener('pagehide',dispose,{once:true});
  function dispose(){
    alive=false;clearTimeout(timer);cancel?.();observer.disconnect();
    window.removeEventListener('pagehide',dispose);
  }
  function state(mode){
    active=mode;send.disabled=!!mode;
    mic.disabled=mode==='checking' || mode==='transcribing';
    const listening=mode==='listening';
    mic.setAttribute('aria-pressed',String(listening));
    mic.title=listening?'Zastaviť diktovanie':'Hlasové zadávanie';
    mic.setAttribute('aria-label',mic.title);
  }
  function finish(msg=''){
    clearTimeout(timer);stop=cancel=null;
    if(!alive || !form.isConnected)return;
    state(null);feedback.textContent=msg;
  }
  function insert(value){
    const words=value.trim();if(!alive || !words || !form.isConnected)return;
    const a=text.selectionStart,b=text.selectionEnd;
    const gap=a>0 && !/\s/.test(text.value[a-1])?' ':'';
    const suffix=b<text.value.length && !/\s/.test(text.value[b])?' ':'';
    const replacement=gap+words+suffix;
    if(text.value.length-(b-a)+replacement.length>text.maxLength){feedback.textContent='Text je príliš dlhý.';return;}
    text.setRangeText(replacement,a,b,'end');text.dispatchEvent(new Event('input',{bubbles:true}));
  }
  let preparationRound=0;
  function showPreparation(service,round,monitor=false){
    if(!alive || !form.isConnected || round!==preparationRound)return;
    const stage=service.preparation;
    finish();
    if(service.available===true){
      feedback.textContent='Slovenský prepis je pripravený. Keď chceš diktovať, stlač mikrofón.';
      return;
    }
    const checking=service.state==='checking'||stage==='pending';
    if(checking){
      feedback.textContent=service.state==='checking'?'Overujem, či server dokáže načítať model.':'Príprava čaká alebo prebieha. Môžeš ďalej písať.';
      if(monitor)setTimeout(async()=>{
        if(!alive||!form.isConnected||round!==preparationRound)return;
        try{showPreparation(await request('/transcribe/status'),round,true);}
        catch{if(alive&&round===preparationRound)finish('Spojenie sa prerušilo. Stlač mikrofón na opätovné overenie.');}
      },3500);
      return;
    }
    add(feedback,'span','Slovenský prepis beží na CPU servera. Stiahne približne 2 GB. Priprav aspoň 3 GiB voľného disku. Pri skúške prepis použil 2,13 GiB RAM navyše. Zvuk sa spracuje v pamäti servera.');
    if(stage==='available'||stage==='failed'){
      if(stage==='failed')add(feedback,'p','Príprava zlyhala. Skontroluj internetové pripojenie a miesto na disku. Potom ju môžeš zopakovať.');
      const approve=button(feedback,'Schvaľujem stiahnutie a prípravu prepisu',async()=>{
        approve.disabled=true;
        try{
          await request('/transcribe/prepare',{confirmed:true});
          showPreparation(await request('/transcribe/status'),round,true);
        }catch{
          if(round!==preparationRound||!form.isConnected)return;
          finish('Prípravu sa nepodarilo spustiť. Stlač mikrofón na opätovné overenie.');
        }
      });
    }else{
      add(feedback,'p',stage==='low_disk'?'Uvoľni na serveri aspoň 3 GiB a stlač mikrofón znova.':
        'Požiadaj správcu o kontrolu miestneho modulu alebo o inštaláciu podľa príručky.');
      const guide=add(feedback,'a','Otvoriť návod na diktovanie');guide.href='/START-VM.html#diktovanie-a-prilohy-v-prvom-rozhovore';guide.target='_blank';guide.rel='noopener';
    }
  }
  function nativeDictation(Recognition,lang){
    const engine=new Recognition();engine.lang=lang;engine.processLocally=true;
    engine.continuous=true;engine.interimResults=false;
    engine.onresult=event=>{
      for(let i=event.resultIndex;i<event.results.length;i++)if(event.results[i].isFinal)insert(event.results[i][0].transcript);
    };
    let problem='';
    engine.onerror=()=>{problem='Diktovanie sa nepodarilo. Skontroluj mikrofón.';};
    engine.onend=()=>finish(problem);
    stop=()=>engine.stop();cancel=()=>engine.abort();
    engine.start();state('listening');feedback.textContent='Počúvam…';
  }
  async function serverDictation(service){
    const seconds=Math.min(30,service.max_seconds);
    const stream=await navigator.mediaDevices.getUserMedia({audio:true});
    const release=()=>stream.getTracks().forEach(track=>track.stop());
    if(!alive || !form.isConnected){release();return;}
    try{
      const recorder=new MediaRecorder(stream);
      const chunks=[];let discarded=false;
      stop=()=>{if(recorder.state==='recording')recorder.stop();};
      cancel=()=>{discarded=true;stop?.();release();};
      recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
      recorder.onerror=()=>{discarded=true;release();finish('Diktovanie sa nepodarilo. Skontroluj mikrofón.');};
      recorder.onstop=async()=>{
        release();clearTimeout(timer);if(discarded || !alive || !form.isConnected)return;
        state('transcribing');feedback.textContent='Prepisujem…';
        try{
          const wav=await dictationWav(new Blob(chunks,{type:recorder.mimeType}),seconds);
          if(!alive || !form.isConnected)return;
          if(wav.size>service.max_bytes)throw new Error('Audio limit');
          const response=await fetch('/transcribe',{method:'POST',headers:{'X-Nexus-Key':token,'Content-Type':'audio/wav'},body:wav});
          if(!response.ok)throw new Error('Transcription failed');
          const result=await response.json();
          insert(result.text);finish(result.text.trim()?'':'Nepodarilo sa rozpoznať reč.');
        }catch{finish('Prepis sa nepodaril. Skús to znova.');}
      };
      recorder.start();state('listening');feedback.textContent='Počúvam…';timer=setTimeout(stop,seconds*1000);
    }catch(e){release();throw e;}
  }
  mic.onclick=async()=>{
    if(active==='listening'){stop?.();return;}
    if(active)return;
    const round=++preparationRound;
    state('checking');feedback.textContent='';
    const lang=document.documentElement.lang || 'sk';
    try{
      const Recognition=window.SpeechRecognition || window.webkitSpeechRecognition;
      const options={langs:[lang],processLocally:true};
      let availability;
      if(Recognition?.available && 'processLocally' in Recognition.prototype){
        try{availability=await Recognition.available(options);}catch{}
      }
      if(!alive)return;
      if(availability==='available'){nativeDictation(Recognition,lang);return;}
      let local=null, service=null, why='';
      if(navigator.mediaDevices?.getUserMedia && window.MediaRecorder){
        try{
          service=await request('/transcribe/status');
          why=service.state || '';
          if(service.available===true && service.language===lang.split('-')[0] &&
             service.format==='wav-pcm16-mono-16000' && service.max_seconds>0 && service.max_bytes>44)local=service;
          else if(service.available===true && service.language!==lang.split('-')[0])why='unsupported_language';
        }catch{why='unreachable';}
      }
      if(!alive)return;
      if(local){await serverDictation(local);return;}
      if(service?.preparation && service.language===lang.split('-')[0]){showPreparation(service,round,true);return;}
      if(availability==='downloadable' && Recognition.install){
        finish();
        const install=button(feedback,'Stiahnuť jazyk pre diktovanie',async()=>{
          install.disabled=true;
          try{const ok=await Recognition.install(options);finish(ok?'Jazyk je pripravený. Spusti diktovanie.':'Lokálne diktovanie pre tento jazyk nie je dostupné.');}
          catch{finish('Lokálne diktovanie pre tento jazyk nie je dostupné.');}
        });
        return;
      }
      if(!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder){
        finish('Tento prehliadač nepodporuje lokálne hlasové zadávanie.');
      }else if(why==='unreachable'){
        finish('Služba prepisu v Nexuse nie je dostupná.');
      }else if(why && why!=='unsupported_language'){
        finish('Lokálny prepis v Nexuse nie je pripravený.');
      }else{
        finish('Lokálne diktovanie pre tento jazyk nie je dostupné.');
      }
    }catch(e){finish(e.name==='NotAllowedError'?'Prístup k mikrofónu nebol povolený.':'Diktovanie sa nepodarilo. Skontroluj mikrofón.');}
  };
  return {busy:()=>!!active};
}
