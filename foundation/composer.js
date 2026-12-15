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
// Owner's request of 7. 12.: the state of delivery is shown at the name of each addressee in the heading of the
// message. The mark is the catalogue element recipient-state (agenda-controls.css); every state has its own glyph,
// so it is told apart without colour, and the words of the state are its accessible name.
const recipientMarks={
  saved:['Uložené lokálne','stored'],
  approval:['Pripravené na schválenie','ready_for_approval'],
  waiting:['Čaká na pracovné spojenie','pending'],
  approved:['Schválené, čaká na prevzatie','pending'],
  delivered:['Doručenie potvrdené','received'],
  taken:['Prevzaté','bridge_ack'],
  answered:['Agent odpovedal','bridge_reply'],
  // A chat selection through K9 that ended without a reply (contract 2001341 v5, labels L1 to L5 reviewed by
  // Konzola, V5 of 15. 12.): not sent, refused by the provider, no reply, reply not shown, another connection.
  k9_not_sent:['Neodoslané','blocked'],
  k9_refused:['Poskytovateľ odmietol','blocked'],
  // Markers reviewed in round 9 (15. 12.) until the Studio catalogue has a warning and an information glyph (target
  // of round 8): L3 and L4 the neutral question mark, L5 the working dots, which mean only "in progress" here.
  k9_no_reply:['Bez odpovede',null],
  k9_not_shown:['Odpoveď sa nezobrazila',null],
  k9_other_route:['Doručuje iné pripojenie','working'],
  uncertain:['Výsledok je neurčitý',null],
  unknown:['Stav sa nepodarilo overiť',null]
};
// Contract 2001341 v5 ("Volajúce miesta"): a chat selection through K9 (transport k9_api) is told by its state and,
// with denied, failed and unknown, by its code. The words and the mapping are the ones Konzola had reviewed (V5,
// psychological review of 15. 12., eight rounds, sha256 f40d2f07); X is the sentence for selection_expired reviewed on
// 13. 12. (me 421386). A code without a sentence of its own takes the fallback of its state (FD for denied, F for
// failed); a raw code is never shown. A changed word or mapping needs a new review.
const k9Words={
  U:'Nie je isté, či poskytovateľ správu spracoval. Volanie mohlo prebehnúť a mohlo byť účtované. Nexus ho sám neopakuje. Či správu pošleš znova, rozhodneš ty.',
  D:'Povolenie pre tohto agenta sa medzitým odvolalo, preto sa odpoveď neuložila ani nezobrazila. Poskytovateľ však odpovedal, takže volanie prebehlo a môže byť účtované. Nexus správu sám neopakuje; či ju pošleš znova, rozhodneš ty.',
  A:'Správa sa neodoslala, lebo chýba súhlas alebo povolenie na používanie kľúča API pre tohto agenta, alebo sa medzitým zmenilo. Poskytovateľ nebol volaný a nič sa neúčtovalo. Skontroluj súhlas na karte agenta a pošli správu znova.',
  B:'Správa sa neodoslala, lebo účet alebo pripojenie agenta sa medzitým zmenilo alebo nie je aktívne. Poskytovateľ nebol volaný a nič sa neúčtovalo. Skontroluj pripojenie na karte agenta a pošli správu znova.',
  C:'Správa sa neodoslala, lebo Nexus zvolený model alebo spôsob pripojenia zatiaľ nepodporuje. Poskytovateľ nebol volaný a nič sa neúčtovalo. Na karte agenta vyber iný model alebo pripojenie.',
  P:'Poskytovateľ správu odmietol: neprijal kľúč API alebo zvolený model nie je dostupný. Odpoveď neprišla. O účtovaní tohto volania Nexus nevie; skontroluj to u poskytovateľa. Nexus správu sám neopakuje. Model skontroluj na karte agenta. Ak poskytovateľ neprijal kľúč, zadáš ho znova v sprievodcovi „Pridať agenta alebo účet“ tlačidlom „Zadať kľúč znova“.',
  T:'Správa s prílohou sa cez kľúč API neposiela. Poskytovateľ nebol volaný a nič sa neúčtovalo. Pošli správu bez prílohy alebo ju pošli agentovi, ktorého pripojenie prílohy podporuje.',
  F:'Správa sa neodoslala alebo ju poskytovateľ odmietol, Nexus to nevie rozlíšiť. Odpoveď neprišla. O účtovaní Nexus nevie; skontroluj to u poskytovateľa. Nexus správu sám neopakuje. Skontroluj pripojenie na karte agenta a podľa uváženia pošli správu znova.',
  FD:'Správa sa neodoslala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore; skontroluj pripojenie na karte agenta a pošli ju znova.',
  R:'Túto správu už agentovi doručuje iné pripojenie, preto sa cez kľúč API neposlala druhýkrát. Cez kľúč API sa poskytovateľ nevolal a nič sa tadiaľ neúčtovalo; o účtovaní druhého pripojenia táto správa nehovorí. Stav doručenia nájdeš pri tomto agentovi pri druhom pripojení. Nie je potrebné ju posielať znova.',
  S:'Pri príprave odoslania nastala chyba v Nexuse, preto sa správa cez kľúč API neodoslala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore; skús ju poslať znova.',
  V:'Správa sa neodoslala, lebo trezor Nexusu s kľúčom API je zamknutý alebo nedostupný. Poskytovateľ nebol volaný a nič sa neúčtovalo. Keď bude trezor znova dostupný, pošli správu znova.',
  K:'Spojenie cez kľúč API je práve zaneprázdnené, preto sa správa neodoslala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Pošli správu o chvíľu znova.',
  M:'Správa sa neodoslala, lebo zvolený model sa medzitým zmenil alebo ešte nie je potvrdený. Poskytovateľ nebol volaný a nič sa neúčtovalo. Potvrď model na karte agenta a pošli správu znova.',
  BI:'Správa sa cez kľúč API neodoslala, lebo je prázdna, príliš dlhá alebo obsahuje nepovolený znak. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore; uprav ju a pošli znova.',
  AA:'Správa sa neodoslala, lebo pre tohto poskytovateľa máš zapnutý chat cez kľúč API pri viacerých účtoch a Nexus nevie, ktorý použiť. Poskytovateľ nebol volaný a nič sa neúčtovalo. Na karte agenta nechaj chat cez kľúč API zapnutý len pri jednom účte a pošli správu znova.',
  X:'Agent si správu do 15 minút neprevzal, preto sa mu neodovzdala. Poskytovateľ nebol volaný a nič sa neúčtovalo. Správa ostala v rozhovore. Ak ju má agent dostať, pošli ju znova.'
};
const k9Denied={consent_missing:'A',api_not_allowed:'A',identity_mismatch:'B',generation_changed:'B',slot_inactive:'B',
  xai_target_missing:'B',attachments_unsupported:'T',route_conflict:'R',select_failed:'S',method_unsupported:'C',model_invalid:'C',
  body_invalid:'BI',account_ambiguous:'AA'};
const k9Failed={selection_expired:'X',api_not_allowed:'A',consent_required:'A',consent_stale:'A',not_connected:'B',
  instance_changed:'B',identity_confirm_required:'B',identity_confirm_stale:'B',method_unsupported:'C',model_invalid:'C',
  unsupported_method:'C',stale_model:'M',model_unconfirmed:'M',vault_locked:'V',vault_unavailable:'V',busy:'K',
  provider_rejected_key:'P',model_unavailable:'P'};
// The mark of each sentence: L2 for P, L3 for F, L4 for D, L5 for R, the existing uncertain mark for U and L1 for the
// rest, also for selection_expired (V5).
const k9MarkOf={P:'k9_refused',F:'k9_no_reply',D:'k9_not_shown',R:'k9_other_route',U:'uncertain'};
function k9Outcome(target){
  const code=typeof target.code==='string'?target.code:'';
  const word=target.state==='unknown'?'U':target.state==='discarded_after_revoke'?'D':
    target.state==='denied'?(Object.hasOwn(k9Denied,code)?k9Denied[code]:'FD'):
    target.state==='failed'?(Object.hasOwn(k9Failed,code)?k9Failed[code]:'F'):null;
  return word?{mark:Object.hasOwn(k9MarkOf,word)?k9MarkOf[word]:'k9_not_sent',text:k9Words[word]}:null;
}
function recipientMark(chip,state){
  const [label,shown]=recipientMarks[Object.hasOwn(recipientMarks,state)?state:'unknown'];
  // Catalogue element recipient-list (Studio rc.16, index variant since rc.21): name, marker and the words of the state,
  // in this order. The words are the accessible name and are shown in the detail on hover, touch and focus.
  chip.classList.add('rd-recipient-state','rd-recipient-compact');
  const name=chip.querySelector(':scope > strong');name?.classList.add('rd-recipient-name');
  let mark=chip.querySelector(':scope > .rd-state-marker');
  if(!mark){mark=document.createElement('span');mark.className='rd-state-marker';mark.setAttribute('aria-hidden','true');chip.append(mark);}
  let words=chip.querySelector(':scope > .rd-state-label');
  if(!words){words=document.createElement('span');words.className='rd-state-label';chip.append(words);}
  // The accessible name is the visible name and the state words joined by the separator the detail shows
  // ("Codex · Uložené lokálne"). It is read from the chip's own text, so it follows every change of the state.
  if(name && !chip.hasAttribute('aria-labelledby') && !chip.querySelector(':scope > .nx-recipient-gap')){
    const gap=document.createElement('span');gap.className='nx-recipient-gap';gap.hidden=true;gap.textContent='·';
    chip.insertBefore(gap,words);
    for(const part of [name,gap,words])part.id||=('nx-recipient-'+crypto.randomUUID());
    chip.setAttribute('aria-labelledby',[name.id,gap.id,words.id].join(' '));
  }
  // A name that is not a button is still reached by Tab, so its whole name and state can be read in a narrow cell.
  if(chip.tagName!=='BUTTON'){chip.setAttribute('role','group');chip.tabIndex=0;}
  if(chip.dataset.state===state)return;
  chip.dataset.state=state;words.textContent=label;
  // A state the catalogue does not name keeps its question mark.
  if(shown)chip.dataset.rdState=shown; else delete chip.dataset.rdState;
}
// The states of one message are read once it is on the screen and are kept for the next drawing of the conversation.
const teamTargetCache=new Map();
// A read in flight is shared by every drawing of the same message, so a conversation drawn again asks once.
const teamTargetReads=new Map();
let teamReadOwner=null;
function syncTeamReadOwner(){
  if(teamReadOwner===token)return;
  for(const entry of teamTargetReads.values())entry.controller.abort();
  teamTargetReads.clear();teamTargetCache.clear();teamReadOwner=token;
}
// Adapted from block/buzz-app/read-retry.ts (Apache-2.0, Copyright 2026 Block, Inc.); see NOTICE.
// This wrapper is private to the read-only team_targets action. No mutation is accepted here.
async function retryTeamRead(read,controller,current){
  const signal=controller.signal,began=performance.now();
  const check=()=>{if(!current())controller.abort();signal.throwIfAborted();};
  // R7 (R6c): 10 s bound the whole read, so a request still in flight at the limit is cancelled, not used.
  const deadline=setTimeout(()=>controller.abort(new DOMException('Team read exceeded 10 s','TimeoutError')),10000);
  try{
  let last;
  for(let attempt=0;;attempt++){
    check();
    if(attempt && performance.now()-began>=10000)throw last;
    try{
      const value=await read(signal);
      check();return value;
    }catch(error){
      check();last=error;
      const ceiling=[1000,2000,4000][attempt] || 0;
      const hint=error?.retryAfterMs || 0;
      const delay=Math.max(ceiling*(0.5+Math.random()/2),hint);
      if(!ceiling || !(error?.teamReadNetworkFailure || [408,429,502,503,504].includes(error?.status)) ||
        hint>ceiling || performance.now()-began+delay>10000)throw error;
      await new Promise((resolve,reject)=>{
        const abort=()=>{clearTimeout(timer);reject(signal.reason);};
        const timer=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve();},delay);
        signal.addEventListener('abort',abort,{once:true});
      });
    }
  }
  }finally{clearTimeout(deadline);}
}
const seenWork=new WeakMap();
const seenWatch=typeof IntersectionObserver==='function'?new IntersectionObserver(entries=>{
  for(const entry of entries){
    if(!entry.isIntersecting)continue;
    const work=seenWork.get(entry.target);
    seenWatch.unobserve(entry.target);seenWork.delete(entry.target);
    if(work)work();
  }
}):null;
function whenSeen(node,work){
  if(!seenWatch){work();return;}
  seenWork.set(node,work);seenWatch.observe(node);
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
function botRecipient(row){
  return row && typeof row.agent_id==='string' && typeof row.connection_id==='string';
}
function recipientKey(row){
  if(typeof row==='string')return row;
  return botRecipient(row)?row.agent_id+':'+row.connection_id:row?.agent_id || row?.recipient_id || row?.provider_key;
}
// R6a-CX: the single addressee is a manager to whom this very message went over the holder's bridge (/state marks
// the message, R7 F7). Its real states and its answer come from the bridge history (team_targets), never from the old
// delivery receipt, and they stay readable when the thread later loses the bridge.
function bridgedAddressee(row){
  const keys=Array.isArray(row?.recipients)?row.recipients:[];
  return keys.length===1 && typeof keys[0]==='string' && row.bridge_delivery===keys[0];
}
function displayLocalRecipients(parent,row){
  const keys=Array.isArray(row.recipients)?row.recipients:[];
  if(!keys.length)return;
  const bridged=!row.manager_delivery && bridgedAddressee(row);
  const line=add(parent,'p');line.className='nx-message-address';
  add(line,'span','Adresát');line.append(' · ');
  const names=new Map((db.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name]));
  const delivery=row.manager_delivery;
  // Every addressee carries its own mark; with several of them the marks are told apart once their states are read.
  const mark=db.mode==='qa'?(row.qa_delivery?.state==='received'?'delivered':'saved'):
    keys.length>1?'saved':delivery?.state==='sent'?'delivered':delivery?.state==='uncertain'?'uncertain':'saved';
  // The addressees stand in one strip that scrolls on its own, so the heading of the message keeps one line.
  const list=add(line,'rd-recipient-list'),strip=add(list,'span');strip.dataset.rdRecipientStrip='';
  // Owner's request of 8. 12.: at rest only the name with a small index; the words come on request.
  list.dataset.rdVariant='index';
  keys.forEach(key=>{
    const chip=add(strip,'span');chip.className='nx-recipient';chip.dataset.provider=key.provider || key;
    add(chip,'strong',typeof key==='object'?(typeof key.display_name==='string'&&key.display_name||'Neznámy bot'):(names.get(key) || key)).dataset.userContent='';
    recipientMark(chip,botRecipient(key)?({answered:'answered',received:'delivered',acknowledged:'delivered',saved:'saved'}[key.state] || 'unknown'):mark);
  });
  if(keys.some(botRecipient))return;
  if(db.mode==='qa'){
    add(parent,'small',row.qa_delivery?.state==='received'?'Prevzatie potvrdené adresátom.':'Uložená. Čaká na potvrdenie adresáta.');
    return;
  }
  if(keys.length>1 || bridged){add(parent,'small','Správa zostáva uložená vo vlákne.');return;}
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
function managerMessageAction(parent,item,row,onRefresh,latest=false){
  if(db.mode==='qa')return;
  if(!item || item.archived || !Array.isArray(row.recipients) || row.recipients.some(botRecipient))return;
  const scope={thread:item.id,message:row.id};
  if(row.recipients.length>1 || (item.id===db.first && row.recipients[0]==='claude') ||
     (!row.manager_delivery && bridgedAddressee(row))){
    teamMessageActions(parent,scope,row.recipients,latest);
  }else if(onRefresh && item.archived===false && !row.manager_delivery && row.recipients.length===1 &&
    row.recipients[0]==='codex' && row.body && !row.attachments?.length &&
    item.recipients?.some(person=>person.provider_key==='codex')){
    managerReview(parent,scope,null,async area=>{
      const latest=await request('/state');
      if(area.isConnected)onRefresh(latest);
    });
    const chip=parent.querySelector(':scope > .first-entry-meta .nx-recipient');
    if(chip)recipientMark(chip,'approval');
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

function teamMessageActions(parent,scope,recipients,latest){
  const singleClaude=recipients.length===1 && recipients[0]==='claude';
  const details=add(parent,'details');details.className='nx-team-review';
  const heading=add(details,'summary');
  if(singleClaude){
    add(heading,'span','Stav');heading.append(' · Claude');
  }else heading.textContent='Stav doručenia';
  details.id='team-state-'+crypto.randomUUID();
  // Owner's request of 7. 12.: no heading over the addressees. The name of each addressee in the heading of the
  // message carries the mark of its state and opens these steps; the summary stays only where no name is shown.
  const chips=new Map();
  for(const provider of new Set(recipients)){
    const shown=[...parent.querySelectorAll(':scope > .first-entry-meta .nx-recipient')].find(node=>node.dataset.provider===provider);
    if(!shown)continue;
    const chip=document.createElement('button');chip.type='button';chip.className=shown.className;
    chip.dataset.provider=provider;if(shown.dataset.state)chip.dataset.state=shown.dataset.state;
    if(shown.dataset.rdState)chip.dataset.rdState=shown.dataset.rdState;
    chip.append(...shown.childNodes);shown.replaceWith(chip);
    // The moved name, separator and state words keep naming the control.
    if(shown.hasAttribute('aria-labelledby'))chip.setAttribute('aria-labelledby',shown.getAttribute('aria-labelledby'));
    chip.setAttribute('aria-expanded','false');chip.setAttribute('aria-controls',details.id);
    chip.addEventListener('click',()=>{details.open=!details.open;showOpen();});
    chips.set(provider,chip);
  }
  if(chips.size===new Set(recipients).size)details.dataset.marks='';
  function showOpen(){for(const chip of chips.values())chip.setAttribute('aria-expanded',String(details.open));}
  const home=()=>Object.hasOwn(details.dataset,'marks')?chips.values().next().value:heading;
  function stateOf(entries){
    const has=(...states)=>entries.some(target=>states.includes(target.state));
    const k9=(...states)=>entries.some(target=>target.transport==='k9_api' && states.includes(target.state));
    if(has('review','pickup','ceo_review'))return 'approval';
    if(has('uncertain'))return 'uncertain';
    if(entries.some(target=>target.reason===pickupLeaseReason && !target.state))return 'waiting';
    // Issued to an addressee whose receipt is not yet confirmed: approved, waiting to be taken.
    if(has('approved_for_pickup','ceo_approved','ceo_issued','bridge_queued') || k9('reserved'))return 'approved';
    // Answered only for a named addressee with a documented, non-empty reply; an answer without it stays taken.
    if(entries.some(target=>['answered','sent'].includes(target.state) && typeof target.connection_id==='string' &&
      target.connection_id && typeof target.reply==='string' && target.reply.trim()))return 'answered';
    if(has('answered'))return 'taken';
    if(has('picked_up','ceo_picked_up','bridge_received') || k9('calling'))return 'taken';
    if(has('sent'))return 'delivered';
    // A K9 selection that ended without a reply is named in its own words. Another route of the same addressee keeps
    // its state above: with route_conflict (L5) the state of the other route is shown on its own (V4).
    const ended=entries.map(target=>target.transport==='k9_api'?k9Outcome(target):null).find(Boolean);
    if(ended)return ended.mark;
    return entries.length?'unknown':'saved';
  }
  function paint(targets){
    for(const [provider,chip] of chips){
      const entries=targets?.get(provider);
      const state=entries?stateOf(entries):'unknown';
      if(provider==='grok' && state==='approval'){
        // Grok can be approved only while its allowance is verified; until then the message is only saved.
        recipientMark(chip,'saved');
        request('/agent-readiness').then(grokAvailability,()=>grokAvailability(null)).then(reason=>{
          if(chip.isConnected && !reason && chip.dataset.state==='saved')recipientMark(chip,'approval');
        });
      }else recipientMark(chip,state);
    }
  }
  syncTeamReadOwner();
  const owner=teamReadOwner,route=location.hash;
  function binding(){
    const message=db.message?.find(row=>row.id===scope.message && row.thread===scope.thread);
    if(!message || JSON.stringify(message.recipients)!==JSON.stringify(recipients))return null;
    const nominees=db.item?.find(item=>item.id===scope.thread)?.recipients || [];
    return JSON.stringify(nominees.filter(r=>recipients.includes(r.provider_key || r.provider || r)).map(r=>
      [r.provider_key || r.provider || r,r.agent_id || null,r.connection_id || null,r.generation ?? null]));
  }
  const expected=binding(),cacheKey=JSON.stringify([scope.thread,scope.message,recipients,expected]);
  const visibleRoute=()=>owner===token && route===location.hash && pane.dataset.itemId===String(scope.thread) &&
    !document.body.hasAttribute('data-risk-pending');
  const valid=()=>expected!==null && visibleRoute() && binding()===expected;
  const pending=teamTargetReads.get(cacheKey);
  if(pending && !pending.controller.signal.aborted)pending.views.add(details);
  // One read serves every mounted drawing of this exact message, including a redraw during a retry.
  function readTargets(){
    if(!details.isConnected || !valid())return Promise.reject(new DOMException('View changed','AbortError'));
    let entry=teamTargetReads.get(cacheKey);
    if(!entry || entry.controller.signal.aborted){
      const controller=new AbortController(),views=new Set([details]);
      entry={controller,views};teamTargetReads.set(cacheKey,entry);
      const mounted=()=>{for(const node of views)if(!node.isConnected)views.delete(node);return views.size>0 && visibleRoute();};
      const current=()=>mounted() && valid() && teamReadOwner===token;
      // Abort a pending fetch or delay as soon as the conversation is removed, the page locks, the binding or the
      // token changes (R7 R6c: the whole validity, not only the mount; a binding or token change without a redraw is
      // caught by the half-second check below).
      const observer=new MutationObserver(()=>{if(!current())controller.abort();});
      observer.observe(pane,{childList:true,subtree:true});observer.observe(document.body,{attributes:true,attributeFilter:['data-risk-pending']});
      const routeChanged=()=>{if(!current())controller.abort();},exit=()=>controller.abort();
      const watch=setInterval(routeChanged,500);
      window.addEventListener('hashchange',routeChanged);window.addEventListener('pagehide',exit);
      entry.promise=retryTeamRead(fetchTargets,controller,current).then(targets=>{
        if(!current())throw new DOMException('View changed','AbortError');
        teamTargetCache.delete(cacheKey);teamTargetCache.set(cacheKey,{at:Date.now(),targets});
        if(teamTargetCache.size>200)teamTargetCache.delete(teamTargetCache.keys().next().value);
        return targets;
      }).finally(()=>{
        observer.disconnect();clearInterval(watch);
        window.removeEventListener('hashchange',routeChanged);window.removeEventListener('pagehide',exit);
        if(teamTargetReads.get(cacheKey)===entry)teamTargetReads.delete(cacheKey);
      });
    }else entry.views.add(details);
    return entry.promise.then(targets=>{
      if(!details.isConnected || !valid())throw new DOMException('View changed','AbortError');
      paint(targets);return targets;
    });
  }
  const body=add(details,'div');
  const names=new Map((db.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name]));
  // Replies sit beside their outgoing message, independently of the disclosure and the composer.
  const replies=document.createElement('div');
  replies.dataset.repliesTo=String(scope.message);
  const seen=new Set();
  let matchedSaved=false;
  function showReply(target){
    const key=JSON.stringify([target.provider,target.connection_id,target.task_id ?? null,target.assignment_id ?? null]);
    if(seen.has(key))return;
    seen.add(key);
    const saved=savedChatReplies.get(parent);
    if(!matchedSaved && saved?.provider===target.provider && saved.text===target.reply){
      matchedSaved=true;
      return;
    }
    if(!replies.isConnected)parent.after(replies);
    chatReply(replies,names.get(target.provider) || target.provider,target.reply);
  }
  let revision=0;
  async function fetchTargets(signal){
    const data=await request('/manager-message',{...scope,action:'team_targets'},{signal,teamRead:true});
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
  async function load(cached){
    const seq=++revision;
    seen.clear();matchedSaved=false;replies.replaceChildren();
    body.replaceChildren();add(body,'p','Načítava sa…');
    try{
      const targets=cached ?? await readTargets();
      if(seq!==revision || !details.isConnected || !details.open)return;
      body.replaceChildren();
      const list=add(body,'ul');
      // Owner's request of 8. 12.: an addressee with nothing to approve gets no line under the message; the mark at its
      // name carries the state.
      for(const [provider,entries] of targets)renderProvider(add(list,'li'),provider,entries);
      // An earlier addressee without a line must not hide the lines of the next ones.
      list.hidden=!list.children.length;
    }catch(error){
      if(error?.name==='AbortError' || seq!==revision || !details.isConnected || !details.open || !valid())return;
      paint(null);
      body.replaceChildren();
      add(body,'p','Náhľad sa nepodarilo overiť.');
      button(body,'Obnoviť stav',()=>{home().focus();void load();});
    }
  }
  function renderProvider(row,provider,entries,restoreTarget=null){
    if(!entries.length){
      const list=row.parentElement;
      if(row.contains(document.activeElement))home()?.focus({preventScroll:true});
      row.remove();if(list && !list.children.length)list.hidden=true;
      return;
    }
    if(row.parentElement)row.parentElement.hidden=false;
    row.replaceChildren();
    const name=add(row,'strong',names.get(provider)||provider);
    name.dataset.userContent='';name.id='team-recipient-'+crypto.randomUUID();
    let readiness;
    if(provider==='grok' && entries.some(target=>target.state==='review')){
      readiness=request('/agent-readiness').then(grokAvailability,()=>grokAvailability(null));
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
    // 2001373 part 2 (contract 2001341 v3): a chat selection through K9. Sentences only from the reviewed catalogue;
    // a state or code without a reviewed sentence gets the generic one, never the raw code.
    function showK9(box,target){
      if(target.state==='answered' && typeof target.connection_id==='string' && target.connection_id.trim() &&
        typeof target.reply==='string' && target.reply.trim()){
        add(box,'p','Agent odpovedal');showReply(target);return;
      }
      const outcome=k9Outcome(target);
      if(outcome){add(box,'p',outcome.text);return;}
      // Reserved and taken have no sentence of their own (V4): the detail says the state in the words of its mark.
      const plain={reserved:'approved',calling:'taken'};
      add(box,'p',Object.hasOwn(plain,target.state)?recipientMarks[plain[target.state]][0]:'Potvrdenie pre tohto adresáta nie je dostupné.');
    }
    async function showTarget(box,target,readiness){
      if(target.provider==='claude' && target.reason===pickupLeaseReason && !target.state){
        showLeaseNotice(box,target,false);return;
      }
      if(target.transport==='k9_api'){showK9(box,target);return;}
      const manual=target.transport==='manual_work_session';
      const registeredGrok=target.provider==='grok' && target.transport==='registered_grok';
      if((target.provider==='claude' || manual || registeredGrok) && target.state==='answered'){
        if((!registeredGrok && (!Number.isSafeInteger(target.task_id) || target.task_id<=0)) || typeof target.connection_id!=='string' ||
          !target.connection_id.trim() || typeof target.reply!=='string' || !target.reply.trim()){
          add(box,'p','Náhľad sa nepodarilo overiť.');return;
        }
        add(box,'p','Agent odpovedal');
        showReply(target);
        return;
      }
      const ceo=['ceo_review','ceo_approved','ceo_issued','ceo_picked_up'].includes(target.state);
      if(ceo){
        if(entries.length!==1 || !validCeoAssignment(scope,target)){
          add(box,'p','Platné pridelenie pre túto úlohu sa nepodarilo overiť.');return;
        }
        if(target.state==='ceo_issued'){
          add(box,'p','Text bol vydaný. Čaká sa na potvrdenie prevzatia.');
          button(box,'Obnoviť stav',()=>{home().focus();void load();});return;
        }
        if(target.state!=='ceo_review'){
          add(box,'p',target.state==='ceo_approved'?'Text je schválený na prevzatie.':'Claude prevzal schválený text.');
          button(box,'Obnoviť stav',()=>{home().focus();void load();});return;
        }
      }
      const labels={sent:'Doručenie potvrdené',uncertain:'Doručenie je neisté. Správu neposielaj znova.',
        approved_for_pickup:'Lokálne prevzatie podkladu povolené',picked_up:'Podklad prevzatý v Nexuse',
        ...(manual || registeredGrok?{bridge_queued:'Schválené, čaká na prevzatie',bridge_received:'Prevzaté'}:{})};
      if(Object.hasOwn(labels,target.state)){
        add(box,'p',labels[target.state]);
        if(target.state==='sent' && typeof target.reply==='string' && target.reply.trim())showReply(target);
        if((singleClaude && ['approved_for_pickup','picked_up'].includes(target.state)) || manual){
          button(box,'Obnoviť stav',()=>{home().focus();void load();});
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
          if(details.open && details.isConnected){home().focus();await load();}
        },claude?focus=>showLeaseNotice(box,target,focus):null);
      }else add(box,'p','Potvrdenie pre tohto adresáta nie je dostupné.');
    }
  }
  // A message opened by itself when the conversation is drawn again uses a state read moments ago; opening it by
  // hand or Obnoviť stav reads it anew.
  let byItself=false;
  details.ontoggle=()=>{
    showOpen();
    const now=teamTargetCache.get(cacheKey),fresh=byItself && now && Date.now()-now.at<15000;byItself=false;
    if(details.open && valid())void load(fresh?now.targets:undefined);
    else {revision++;body.replaceChildren();}
  };
  const known=teamTargetCache.get(cacheKey);
  if(known && valid())paint(known.targets);
  if(singleClaude || latest){byItself=true;details.open=true;}
  else if(chips.size && !(known && Date.now()-known.at<15000)){
    whenSeen(parent,()=>{
      if(!parent.isConnected || details.open)return;
      // A state read moments ago by another drawing of this message is used as it is.
      const now=teamTargetCache.get(cacheKey);
      if(now && Date.now()-now.at<15000){if(valid())paint(now.targets);return;}
      readTargets().catch(error=>{if(error?.name!=='AbortError' && details.isConnected && valid())paint(null);});
    });
  }
}

function managerReview(parent,scope,target,refresh,onMissingLease){
  const pickup=target?.provider==='claude';
  const grok=target?.provider==='grok';
  const ceo=pickup && target.state==='ceo_review';
  const binding=target?{target_connection_id:target.connection_id}:{};
  // A Codex addressee may have a work session connected to this conversation (unit 0064): its text is offered
  // there for the session to take; without such a session the server says so and the usual review follows.
  const codexBridge=!pickup && !grok && target?.provider==='codex';
  const actionScope=pickup?{task:target.task_id,...binding}:{...scope,...binding};
  const area=add(parent,'div');area.className='nx-manager-review';
  const status=add(area,'div');status.setAttribute('aria-live','polite');
  const previewButton=button(area,ceo?'Skontrolovať text pre Claude':pickup?'Náhľad prevzatia podkladu':'Náhľad pre manažéra',preview);
  let busy=false;
  async function preview(){
    if(busy)return;
    busy=true;previewButton.disabled=true;status.replaceChildren();
    try{
      let data=null,bridge=false;
      if(codexBridge){
        try{data=await request('/manager-message',{...actionScope,action:'preview_bridge'});bridge=true;}
        catch(error){if(error.status!==409 || error.code!=='manual_bridge_unavailable')throw error;}
        if(!area.isConnected)return;
      }
      data??=await request('/manager-message',{...actionScope,action:ceo?'preview_ceo_pickup':pickup?'preview_pickup':'preview'});
      if(!area.isConnected)return;
      if(bridge && data.transport!=='manual_work_session')throw Error();
      if(data.thread!==scope.thread || data.message!==scope.message ||
        (target && data.connection_id!==target.connection_id))throw Error();
      if(ceo && (data.state!=='needs_ceo_approval' || !matchesCeoPickup(data,scope,target)))throw Error();
      if(['sent','uncertain'].includes(data.state) || (bridge && ['bridge_queued','bridge_received','answered'].includes(data.state))){
        await refresh(area);return;
      }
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
        if(bridge && (data.assignment_id!=null || !Number.isSafeInteger(data.task_id) || data.task_id<=0 ||
          data.connection_id!==target.connection_id))throw Error();
        confirmation={...actionScope,action:bridge?'approve_bridge':'send',connection_id:data.connection_id,digest:data.digest,
          confirm:true,accept_charges:data.billable};
        if(data.assignment_id!=null){
          if(!Number.isSafeInteger(data.assignment_id) || data.assignment_id<=0)throw Error();
          confirmation.assignment_id=data.assignment_id;
        }
        if(grok){
          if(!matchesGrokDisclosure(data,target))throw Error();
          confirmation.accepted_envelope=data.native_envelope.version;
          label='Odoslať Grokovi';
        }else label=data.billable?'Schváliť odoslanie a poplatok':bridge?'Schváliť odovzdanie':'Schváliť odoslanie';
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
        if(bridge){
          const line=add(status,'div');add(line,'span','Úloha');line.append(' · ');
          add(line,'bdi','#'+data.task_id).dataset.userContent='';
          add(status,'p','Pripojená pracovná relácia si text prevezme sama. Nexus ju nespúšťa.');
        }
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
          }else if(bridge){
            if(result.state!=='bridge_queued' || result.transport!=='manual_work_session' || result.thread!==scope.thread ||
              result.message!==scope.message || result.connection_id!==target.connection_id || result.task_id!==data.task_id)throw Error();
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
          // 2001373: no Codex work session at confirmation. Nothing was sent; a refresh would not change that, so
          // there is no "Obnoviť stav"; the preview stays available for a later attempt.
          if(error.status===409 && error.code==='codex_work_session_required'){
            const line=add(status,'p','Správa sa neodoslala a nič sa nespustilo. Pri potvrdení sa ukázalo, že k tomuto rozhovoru nie je pripojená pracovná relácia Codexa. Ani pripojený účet Codex ešte neznamená pripojenú reláciu v tomto rozhovore. Správa ostáva uložená vo vlákne. Pošli ju znova, keď bude pracovná relácia pripojená.');
            line.tabIndex=-1;previewButton.hidden=false;line.focus();
            return;
          }
          // Konzola 13. 12.: outside the canonical coordination thread the session will never connect here.
          if(error.status===409 && error.code==='codex_work_session_other_thread'){
            const line=add(status,'p','Správa sa neodoslala a nič sa nespustilo. Pri potvrdení sa ukázalo, že pracovná relácia Codexa sa pripája len v koordinačnom vlákne projektu (pôvodne „Koordinácia“), nie v tomto rozhovore. Správa ostáva uložená vo vlákne. Tam mu napíš samostatnú správu určenú len jemu.');
            line.tabIndex=-1;previewButton.hidden=false;line.focus();
            return;
          }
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
      else status.textContent=error?.status===409 && error.code==='codex_work_session_required'?
        'Správa sa neodoslala a ostáva uložená vo vlákne. K tomuto rozhovoru teraz nie je pripojená pracovná relácia Codexa. Ani pripojený účet Codex ešte neznamená pripojenú reláciu v tomto rozhovore. Správu pošli znova, keď bude pracovná relácia pripojená.':
        error?.status===409 && error.code==='codex_work_session_other_thread'?
        'Správa sa neodoslala a ostáva uložená vo vlákne. Pracovná relácia Codexa sa pripája len v koordinačnom vlákne projektu (pôvodne „Koordinácia“), v tomto rozhovore nebude pripojená. Tam mu napíš samostatnú správu určenú len jemu.':'Náhľad sa nepodarilo overiť.';
    }
    finally{busy=false;previewButton.disabled=false;}
  }
}
// 2000786: the notice about owner messages for Codex whose bridge capture was skipped (unit 0101). Texts approved by
// Konzola after the psychological review (2nd round); the count is a total, the messages themselves are not named.
const codexSkipStamp=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?Z$/;
function codexSkipNotice(skips,seen){
  const n=skips?.skipped,at=skips?.last_skipped_at;
  if(!Number.isSafeInteger(n) || n<1 || typeof at!=='string' || !codexSkipStamp.test(at))return null;
  const when=new Date(at);
  if(Number.isNaN(when.getTime()))return null;
  // R7 kolo 2: a nonexistent date (30 February, 24:00) would be shifted by Date; such a time shows nothing.
  const [whole,fraction='']=at.slice(0,-1).split('.');
  if(when.toISOString()!==whole+'.'+(fraction+'000').slice(0,3)+'Z')return null;
  if(typeof seen==='string' && codexSkipStamp.test(seen) && Date.parse(seen)>=when.getTime())return null;
  const prefix=n===1?'Spolu 1 správa pre Codexa sa k nemu nedostala, naposledy':
    n<5?'Spolu '+n+' správy pre Codexa sa k nemu nedostali, naposledy':
    'Spolu '+n+' správ pre Codexa sa k nemu nedostalo, naposledy';
  const rest=n===1?'V rozhovore ostala uložená. Ktorá to bola, konzola neukazuje. Ak ju má Codex dostať, pošli ju znova ako novú správu.':
    'V rozhovore ostali uložené. Ktoré to boli, konzola neukazuje. Ak ich má Codex dostať, pošli ich znova ako nové správy.';
  return {prefix,rest,at,when};
}
// Keep only a per-chat refresh marker while a confirmed save is absent from the view.
const savedChatRefreshes=new Map();
function composeChat(form,thread,onSent,openManager=null){
  const firstConversation=thread===db.first && db.mode!=='qa';
  form.classList.add('nx-composer');
  form.dataset.chatThread=String(thread);
  const head=add(form,'div');head.className='nx-compose-head';
  const uid=crypto.randomUUID();
  const addressLabel=add(head,'span','Adresát:');addressLabel.id='address-'+uid;
  const options=add(head,'div');options.className='nx-manager-chips';
  options.setAttribute('role','group');options.setAttribute('aria-labelledby',addressLabel.id);
  const review=add(form,'div');review.hidden=true;
  const note=add(review,'span');note.setAttribute('role','status');
  const reset=button(review,'Použiť dostupný výber',()=>{
    for(const key of chosen)if(!available(key))chosen.delete(key);
    if(!botChat)selectAvailableIfEmpty();
    mustReview=false;remember();draftId=null;paintSelection();text.focus();
  });
  const reload=button(review,'Obnoviť stav',refreshMembers);
  // 2000786: a separate paragraph right below the recipient note; status, so a screen reader does not interrupt typing.
  const skipNote=add(form,'p');skipNote.className='nx-codex-skip';skipNote.setAttribute('role','status');skipNote.hidden=true;
  let codexSkips=null,skipKey=null,skipSeen=null,skipShown='';
  const row=add(form,'div');row.className='nx-compose-row';
  const text=add(row,'textarea');text.id='message-'+uid;text.name='body';
  text.setAttribute('aria-label','Správa');
  text.maxLength=db.mode==='qa'?45:12000;text.required=true;
  const actions=add(row,'div');actions.className='nx-compose-actions';
  const picker=add(form,'input');picker.type='file';picker.multiple=true;picker.hidden=true;
  const clip=composerIcon(actions,'clip','Priložiť súbor');
  const mic=composerIcon(actions,'mic','Hlasové zadávanie');
  if(db.mode==='qa'){
    clip.hidden=true; mic.hidden=true;
    button(actions,'Vložiť skúšobnú správu',()=>{
      text.value='NEXUS-QA-'+crypto.randomUUID();
      text.dispatchEvent(new Event('input'));
      text.focus();
    });
  }
  mic.setAttribute('aria-pressed','false');
  const privateChat=db.item?.some(i=>i.id===thread && i.archived===false);
  const send=composerIcon(actions,'send',privateChat?'Uložiť správu':'Odoslať správu','submit');
  const chips=add(form,'ul');chips.className='nx-file-list';chips.hidden=true;
  const feedback=add(form,'div');feedback.className='nx-compose-feedback';feedback.setAttribute('role','status');
  let files=[],draftId=null,pendingId=null,pendingTargets=null,sending=false;
  function showFiles(){
    chips.replaceChildren();chips.hidden=!files.length;text.required=!files.length;
    for(const file of files){
      const li=add(chips,'li');add(li,'span',file.name).dataset.userContent='';
      const remove=button(li,'×',()=>{files=files.filter(f=>f!==file);draftId=null;showFiles();clip.focus();});
      remove.setAttribute('aria-label','Odstrániť prílohu');remove.title=file.name;
    }
  }
  let members=new Map(), slots=new Map(), nominations=[], rosterKey=null, botChat=false;
  let mustReview=false, rosterUnknown=false, refreshId=0, aiOff=false;
  const chosen=new Set();
  function available(key){
    const member=members.get(key);
    return member && member.selectable!==false &&
      (botRecipient(member) || !firstConversation || nominations.includes(key));
  }
  let historyId=0, historyRecipients=[], initialized=false, changedChoice=false, storageKey=null, storageReady=false;
  function selectAvailableIfEmpty(){
    if([...chosen].some(available))return;
    for(const key of members.keys())if(available(key)){
      chosen.add(key);
      if(db.mode==='qa')break;
    }
  }
  function storedChoice(){
    try{return storageKey ? sessionStorage.getItem(storageKey):null;}catch{return null;}
  }
  function remember(){
    if(!storageKey || !initialized)return;
    try{sessionStorage.setItem(storageKey,JSON.stringify({historyId,keys:[...chosen],review:mustReview}));}catch{}
  }
  function initializeChoice(){
    if(!storageReady || initialized || (!botChat && firstConversation && !nominations.length))return;
    let previous;
    try{previous=storageKey && JSON.parse(sessionStorage.getItem(storageKey));}catch{}
    if(previous?.historyId===historyId && Array.isArray(previous.keys) && (botChat || previous.keys.length) &&
       previous.keys.every(key=>typeof key==='string')){
      previous.keys.forEach(key=>chosen.add(key));
      mustReview=previous.review===true;
    }else{
      historyRecipients.forEach(key=>chosen.add(key));
      if(!botChat)selectAvailableIfEmpty();
    }
    if(chosen.size && ![...chosen].some(available))mustReview=true;
    if(!botChat)selectAvailableIfEmpty();
    initialized=chosen.size>0 || botChat;
    if([...chosen].some(key=>!available(key)))mustReview=true;
    remember();
  }
  // The key changes with the tab's authenticated session. Only recipient keys and a message id are stored.
  async function loadChoice(){
    try{
      const access=sessionStorage.getItem('access');
      if(access){
        const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode('redimo-nexus/chat-choice/v1\0'+access));
        const scope=Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,'0')).join('');
        storageKey='nx-chat-choice:'+scope+':'+thread;
        skipKey='nx-codex-skip-seen:'+scope;
      }
    }catch{}
    storageReady=true;
    initializeChoice();paintSelection();
  }
  function paintSelection(){
    for(const box of options.querySelectorAll('input')){
      box.checked=chosen.has(box.value);
      const missing=!available(box.value);
      box.disabled=sending || !storageReady || aiOff || rosterUnknown || missing;
      const chip=box.closest('.nx-manager-chip'),reason=chip.querySelector('.nx-recipient-state');
      chip.toggleAttribute('data-unavailable',missing);
      reason.hidden=!missing;
      if(botChat){
        const label=members.get(box.value)?.connection_id && missing?'Odpojený':'Nedostupný';
        reason.title=label;reason.firstElementChild.textContent=label;
      }
      if(missing)box.setAttribute('aria-describedby',reason.id);else box.removeAttribute('aria-describedby');
    }
    const stale=mustReview || [...chosen].some(key=>!available(key));
    review.hidden=!rosterUnknown && !stale;
    reload.hidden=!rosterUnknown;reset.hidden=rosterUnknown || !stale;
    note.textContent=rosterUnknown?'Zoznam adresátov sa nepodarilo overiť.':
      stale?'Výber adresátov sa zmenil. Skontroluj ho pred odoslaním.':'';
    paintSkip();
  }
  function seenSkip(){
    if(skipKey)try{const stored=sessionStorage.getItem(skipKey);if(stored)return stored;}catch{}
    return skipSeen;
  }
  // Shown only while Codex is among the chosen recipients; "Beriem na vedomie" hides it until a newer skip.
  function paintSkip(){
    const notice=!botChat && db.mode!=='qa' && chosen.has('codex')?codexSkipNotice(codexSkips,seenSkip()):null;
    const lang=document.documentElement.lang || 'sk';
    const signature=notice?[notice.prefix,notice.at,lang].join('\0'):'';
    if(signature===skipShown)return;
    skipShown=signature;
    if(!notice){skipNote.hidden=true;skipNote.replaceChildren();return;}
    const time=document.createElement('time');time.dateTime=notice.at;
    time.textContent=notice.when.toLocaleString(lang,{dateStyle:'short',timeStyle:'short'});
    skipNote.replaceChildren(notice.prefix+' ',time,'.',' '+notice.rest+' ');
    button(skipNote,'Beriem na vedomie',()=>{
      skipSeen=notice.at;
      if(skipKey)try{sessionStorage.setItem(skipKey,notice.at);}catch{}
      paintSkip();text.focus();
    });
    skipNote.hidden=false;
  }
  function renderRecipients(){
    const keys=firstConversation && !botChat?nominations:[...members.keys()];
    const entries=keys.map(key=>{
      const member=members.get(key);
      return {key,name:member?.display_name || slots.get(key)?.display_name || key,bot:botChat};
    });
    const signature=JSON.stringify(entries);
    if(signature!==rosterKey){
      rosterKey=signature;
      const active=options.contains(document.activeElement)?document.activeElement:null;
      const previous=active?.closest('.nx-manager-chip')?.dataset.provider;
      const fragment=document.createDocumentFragment();
      entries.forEach(({key,name,bot},index)=>{
        const chip=add(fragment,'span');chip.className='nx-manager-chip';chip.dataset.provider=key;
        const label=add(chip,'label');const box=add(label,'input');box.type='checkbox';box.value=key;
        let control;
        if(db.mode==='qa' || bot){
          control=add(chip,'span',name);
        }else if(window.NexusAgentCard){
          // manager-slot: names the L0+ role, so a regular agent whose id equals the provider key is never opened here.
          control=NexusAgentCard.link(chip,name,{agent_id:'manager-slot:'+key,provider:key,thread,name});
        }else{
          control=button(chip,name,()=>{
            const detail={agent_id:'manager-slot:'+key,provider:key,thread};
            const visit=new CustomEvent('nexus-agent-card-open',{detail,cancelable:true});
            if(document.dispatchEvent(visit))openManager?.(key);
          });
          if(openManager)control.title='Nastavenia manažéra';
        }
        control.classList.add('nx-manager-name');
        control.id='manager-'+uid+'-'+index;control.dataset.userContent='';
        box.setAttribute('aria-labelledby',control.id);
        const description=add(chip,'span');description.className='nx-chip-description';description.id=control.id+'-description';
        const facts=add(description,'span');facts.className='nx-recipient-facts';
        const reason=add(description,'span');reason.className='nx-recipient-state nx-chip-icon';
        reason.id=control.id+'-state';reason.title='Nedostupný';
        const status=add(reason,'span','Nedostupný');
        if(!bot){
          status.className='nx-chip-assist';
          reason.append(NexusMenu.icon('lock'));
        }
        control.setAttribute('aria-describedby',description.id);
        box.onchange=()=>{
          if(box.checked){
            if(db.mode==='qa' && !botChat)chosen.clear();
            chosen.add(key);
          }else chosen.delete(key);
          if(!botChat)selectAvailableIfEmpty();
          changedChoice=true;remember();draftId=null;paintSelection();
        };
      });
      options.replaceChildren(fragment);
      paintSelection();
      if(active){
        const replacement=[...options.children].find(chip=>chip.dataset.provider===previous);
        const focus=replacement?.querySelector(active.tagName==='BUTTON'?'button':'input:enabled');
        (focus || text).focus({preventScroll:true});
      }
    }else paintSelection();
    if(db.mode!=='qa' && !botChat && options.childElementCount)import('/agent-readiness.js').then(
      module=>module.refreshRecipientIndicators(options,request)
    ).catch(()=>{});
  }
  function updateMembers(state){
    const chat=state.item?.find(item=>item.kind==='chat' && item.id===thread);
    const roster=Array.isArray(chat?.recipients)?chat.recipients:[];
    const keyField=state.mode==='qa'?'recipient_id':'provider_key';
    botChat=chat?.bot_gateway===true || roster.some(botRecipient) ||
      (state.mode!=='qa' && roster.some(person=>typeof person?.recipient_id==='string'));
    clip.hidden=botChat || state.mode==='qa';
    slots=new Map((state.l0_providers || []).map(slot=>[slot[keyField],slot]));
    members=new Map(roster.filter(person=>typeof (botChat?recipientKey(person):person?.[keyField])==='string' &&
      typeof person.display_name==='string')
      .map(person=>[botChat?recipientKey(person):person[keyField],person]));
    aiOff=state.ai_manager_messages===false;rosterUnknown=false;
    codexSkips=state.codex_capture_skips ?? null;
    const latest=(state.message || []).reduce((last,row)=>row.thread===thread && Number.isSafeInteger(row.id)
      && row.id>(last?.id || 0) && Array.isArray(row.recipients) && row.recipients.length ? row:last,null);
    if(latest && latest.id>historyId){
      historyId=latest.id;historyRecipients=state.mode==='qa' && !botChat?[latest.qa_delivery.recipient_id]:latest.recipients.map(recipientKey);
      // A newer local receipt supersedes an old default. Keep an in-progress draft for explicit review.
      if(initialized && !sending && !pendingId){
        if(text.value || files.length || changedChoice){
          if(chosen.size!==historyRecipients.length || historyRecipients.some(key=>!chosen.has(key)))mustReview=true;
        }
        else{chosen.clear();historyRecipients.forEach(key=>chosen.add(key));mustReview=false;}
      }
    }
    initializeChoice();
    if([...chosen].some(key=>!available(key)))mustReview=true;
    if(initialized && !botChat)selectAvailableIfEmpty();
    remember();renderRecipients();
  }
  async function refreshMembers(){
    const sequence=++refreshId;
    try{
      const state=await request('/state');
      if(form.isConnected && sequence===refreshId)updateMembers(state);
    }catch{if(form.isConnected && sequence===refreshId){rosterUnknown=true;paintSelection();}}
  }
  updateMembers(db);loadChoice();
  if(botChat){
    async function refreshBotChat(){
      if(!form.isConnected)return;
      if(!sending && !document.hidden){
        const sequence=++refreshId;
        try{
          const state=await request('/state');
          if(form.isConnected && !sending && sequence===refreshId){
            const threadState=s=>JSON.stringify([s.item?.find(i=>i.id===thread)?.recipients,
                                                 s.message?.filter(m=>m.thread===thread),s.ai_manager_messages]);
            const changed=threadState(db)!==threadState(state);
            updateMembers(state);
            if(changed)onSent(state);
          }
        }catch{
          if(form.isConnected && sequence===refreshId){rosterUnknown=true;paintSelection();}
        }
      }
      if(form.isConnected)setTimeout(refreshBotChat,5000);
    }
    setTimeout(refreshBotChat,5000);
  }

  clip.onclick=()=>picker.click();
  // One way in for attachments, from the picker and from a drop: the same limits, the same list.
  function takeFiles(added){
    if(botChat)return;
    const chosen=[...files,...added];
    if(!added.length || !chosen.length)return;
    const err=validateChatFiles(chosen);
    if(err){feedback.textContent=err;return;}
    feedback.textContent='';files=chosen;draftId=null;showFiles();
  }
  picker.onchange=()=>{const added=[...picker.files];picker.value='';takeFiles(added);};
  // Files can be dropped anywhere on the conversation (owner's request of 7. 12.); nothing is read or sent
  // before the message is sent. Dragged text and links are left to the browser.
  const dropArea=form.closest('.first-conversation') || form;
  const carriesFiles=event=>[...(event.dataTransfer?.types || [])].includes('Files');
  dropArea.addEventListener('dragover',event=>{
    if(!form.isConnected || !carriesFiles(event))return;
    event.preventDefault();event.dataTransfer.dropEffect='copy';dropArea.dataset.nxDrop='';
  });
  dropArea.addEventListener('dragleave',event=>{if(!dropArea.contains(event.relatedTarget))delete dropArea.dataset.nxDrop;});
  dropArea.addEventListener('drop',event=>{
    delete dropArea.dataset.nxDrop;
    if(!form.isConnected || !carriesFiles(event))return;
    event.preventDefault();
    takeFiles([...event.dataTransfer.files]);
    text.focus({preventScroll:true});
  });
  // A file or a picture pasted from the clipboard goes the same way, without the system file window.
  // A paste that carries text (a copied table or paragraph) stays a text paste.
  text.addEventListener('paste',event=>{
    const pasted=[...(event.clipboardData?.files || [])];
    if(!pasted.length || [...event.clipboardData.types].includes('text/plain'))return;
    event.preventDefault();
    takeFiles(pasted);
  });
  // Enter sends the message, Shift+Enter starts a new line; a composition in progress (IME) keeps its Enter.
  text.addEventListener('keydown',event=>{
    if(event.key!=='Enter' || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || event.isComposing)return;
    event.preventDefault();
    if(!send.disabled)form.requestSubmit(send);
  });
  text.addEventListener('input',()=>{draftId=null;});
  const voice=bindComposerVoice(form,text,mic,feedback,send);
  const retryHistory=button(form,'Obnoviť stav',refreshSavedChat);
  feedback.id='compose-feedback-'+uid;
  retryHistory.setAttribute('aria-describedby',feedback.id);
  retryHistory.hidden=true;
  let readingChange=null;
  async function refreshSavedChat(){
    const change=savedChatRefreshes.get(thread);
    if(!change || readingChange===change)return;
    readingChange=change;
    try{
      const state=await request('/state');
      if(!form.isConnected || savedChatRefreshes.get(thread)!==change)return;
      updateMembers(state);onSent(state);
      savedChatRefreshes.delete(thread);
      if(!retryHistory.hidden){
        if(document.activeElement===retryHistory)text.focus({preventScroll:true});
        retryHistory.hidden=true;feedback.replaceChildren();
      }
      if(change.addressed)feedback.textContent=db.mode==='qa'?'Správa je uložená. Stav prevzatia nájdeš v histórii.':'Správa zostáva uložená vo vlákne.';
    }catch{
      if(!form.isConnected || savedChatRefreshes.get(thread)!==change)return;
      feedback.replaceChildren();add(feedback,'span','Správa je uložená. Históriu sa nepodarilo obnoviť.');
      if(change.addressed && db.mode!=='qa'){feedback.append(' ');add(feedback,'span','Správa sa AI manažérom zatiaľ neodovzdá.');}
      retryHistory.hidden=false;
    }finally{if(readingChange===change)readingChange=null;}
  }
  form.addEventListener('nexus:message-saved',refreshSavedChat);
  if(savedChatRefreshes.has(thread))queueMicrotask(refreshSavedChat);
  form.onsubmit=async event=>{
    event.preventDefault();
    if(sending || (!text.value.trim() && !files.length))return;
    // Off: the message field has no route at all; the text and the chosen recipients stay with the draft.
    if(aiOff){feedback.textContent='Správy AI manažérom sú zatiaľ vypnuté. Text sa neuloží ani neodovzdá. Zapnú sa po schválení ochrany údajov.';return;}
    if(botChat && storageReady && !chosen.size && [...members.keys()].some(available)){
      feedback.textContent='Vyber aspoň jedného adresáta.';options.querySelector('input:enabled')?.focus();return;
    }
    if(!storageReady || ![...members.keys()].some(available) || !chosen.size){
      feedback.replaceChildren();add(feedback,'span','Adresát:');feedback.append(' ');add(feedback,'span','Nedostupný');return;
    }
    const checkingPrior=pendingId!==null && pendingId===draftId;
    if(!checkingPrior && ((rosterUnknown && chosen.size) || mustReview || [...chosen].some(key=>!available(key)))){
      paintSelection();(rosterUnknown?reload:reset).focus();return;
    }
    const targets=checkingPrior?pendingTargets:[...chosen].sort().map(key=>{
      const member=members.get(key);
      return botRecipient(member)?{agent_id:member.agent_id,connection_id:member.connection_id}:key;
    });
    const storedBeforeSend=storedChoice();
    const body=text.value,selected=files.slice(),id=draftId??=crypto.randomUUID();
    ++refreshId;sending=true;paintSelection();send.disabled=clip.disabled=true;if(!voice.busy())mic.disabled=true;
    for(const b of chips.querySelectorAll('button'))b.disabled=true;
    if(!voice.busy())feedback.textContent='';
    try{
      const payload={action:'message',thread,request_id:id,body,recipients:targets};
      if(selected.length)payload.attachments=await Promise.all(selected.map(async file=>({name:file.name,data:await composerBase64(file)})));
      pendingId=id;pendingTargets=targets;
      const receipt=await request('/change',payload);
      if(targets.length && (!receipt.message_id || receipt.id!==thread ||
          receipt.delivery_state!=='local_receipt' || receipt.agent_received!==false ||
          (db.mode==='qa' && !botChat ? targets.length!==1 || receipt.recipient_id!==targets[0] :
           !Array.isArray(receipt.recipients) || JSON.stringify(receipt.recipients.map(recipientKey).sort())!==JSON.stringify(targets.map(recipientKey).sort())))){
        throw new Error('Zápis pre vybraných adresátov sa nepodarilo potvrdiť.');
      }
      if(Number.isSafeInteger(receipt.message_id) && receipt.message_id>historyId){
        historyId=receipt.message_id;historyRecipients=targets.map(recipientKey);
        // A later draft may already own the same thread in a newly mounted composer.
        if(form.isConnected || storedChoice()===storedBeforeSend)remember();
      }
      savedChatRefreshes.set(thread,{addressed:targets.length>0});
      if(!form.isConnected){
        const current=document.querySelector('form.nx-composer');
        if(current?.dataset.chatThread===String(thread))current.dispatchEvent(new Event('nexus:message-saved'));
        return;
      }
      if(body===text.value){
        text.value='';
        paintSelection();
      }else if(text.value.startsWith(body)){
        // A transcript that came while the message was being sent stays in the field without the sent words.
        text.value=text.value.slice(body.length).trimStart();
        paintSelection();
      }
      files=[];draftId=pendingId=null;showFiles();
      await refreshSavedChat();
    }catch(e){
      if(e.status===409)pendingId=null;
      if(form.isConnected && e.code==='ai_messages_disabled'){
        aiOff=true;paintSelection();feedback.textContent='Správy AI manažérom sú zatiaľ vypnuté. Text sa neuloží ani neodovzdá. Zapnú sa po schválení ochrany údajov.';
      }else if(form.isConnected && e.code==='recipient_unavailable'){
        mustReview=true;await refreshMembers();paintSelection();
        feedback.textContent='Výber adresátov sa zmenil. Skontroluj ho pred odoslaním.';
      }else if(form.isConnected)feedback.textContent=e.message;
    }
    finally{
      sending=false;send.disabled=clip.disabled=false;if(!voice.busy())mic.disabled=false;
      paintSelection();
      for(const b of chips.querySelectorAll('button'))b.disabled=false;
    }
  };
  return {
    updateMembers(state){++refreshId;updateMembers(state);},
    nominations(keys){
      if(!Array.isArray(keys) || keys.some(key=>typeof key!=='string' || !key))return;
      nominations=[...new Set(keys)];
      initializeChoice();
      if([...chosen].some(key=>!available(key)))mustReview=true;
      if(initialized && !botChat)selectAvailableIfEmpty();
      remember();renderRecipients();
    }
  };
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
    // Owner's request of 8. 12.: dictation never blocks sending; a transcript lands in the field when it comes.
    active=mode;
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
        stage==='low_memory'?'Server má teraz málo voľnej pamäte na prepis. Skús mikrofón o chvíľu znova alebo požiadaj správcu o viac pamäte.':'Požiadaj správcu o kontrolu miestneho modulu alebo o inštaláciu podľa príručky.');
      const guide=add(feedback,'a','Otvoriť návod na diktovanie');guide.href='/START-VM.html#diktovanie-a-prilohy-v-prvom-rozhovore';guide.target='_blank';guide.rel='noopener';
    }
  }
  // After each start the server first proves that it can load the model (about half a minute on a small
  // machine). The owner does not wait for that proof: the recording starts at the first press and the
  // transcript is asked for as soon as the model is ready.
  // A check of the transcriber never outlasts the operation it serves: it ends with that operation, and after eight
  // seconds at the latest even when the server leaves the request open.
  function transcriberState(signal){
    return new Promise((resolve,reject)=>{
      const end=()=>{clearTimeout(limit);signal?.removeEventListener('abort',stop);};
      const stop=()=>{end();reject(new DOMException('Too slow','AbortError'));};
      const limit=setTimeout(()=>{end();reject(new Error('Status unanswered'));},8000);
      if(signal?.aborted){stop();return;}
      signal?.addEventListener('abort',stop,{once:true});
      request('/transcribe/status').then(value=>{end();resolve(value);},error=>{end();reject(error);});
    });
  }
  async function whenReady(service,signal){
    const until=Date.now()+90000;
    while(service.available!==true){
      if(service.state!=='checking' || Date.now()>until)throw new Error('Dictation not ready');
      await new Promise(resolve=>{
        const wake=()=>{clearTimeout(pause);signal.removeEventListener('abort',wake);resolve();};
        const pause=setTimeout(wake,2000);signal.addEventListener('abort',wake,{once:true});
      });
      if(!alive || !form.isConnected)throw new Error('Composer closed');
      if(signal.aborted)throw new DOMException('Too slow','AbortError');
      // An unanswered check is asked again until the model is ready or the limits above end the wait.
      try{service=await transcriberState(signal);}
      catch(e){if(e?.message!=='Status unanswered')throw e;}
    }
  }
  async function serverDictation(service,warming=false){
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
        // The transcript runs on the server's processor. Say so once it takes longer, and never wait without an end.
        const abort=new AbortController();
        const slow=setTimeout(()=>{
          if(alive && form.isConnected && active==='transcribing')feedback.textContent='Prepisujem… Prepis beží na serveri a môže trvať až minútu.';
        },5000);
        const limit=setTimeout(()=>abort.abort(),150000);
        cancel=()=>abort.abort();
        try{
          const wav=await dictationWav(new Blob(chunks,{type:recorder.mimeType}),seconds);
          if(!alive || !form.isConnected)return;
          if(wav.size>service.max_bytes)throw new Error('Audio limit');
          if(warming)await whenReady(service,abort.signal);
          if(abort.signal.aborted)throw new DOMException('Too slow','AbortError');
          const response=await fetch('/transcribe',{method:'POST',headers:{'X-Nexus-Key':token,'Content-Type':'audio/wav'},body:wav,signal:abort.signal});
          if(response.status===429){finish('Prepis práve spracúva inú nahrávku. Skús to o chvíľu.');return;}
          if(response.status===503 && (await response.json().catch(()=>({}))).error==='dictation_low_memory'){
            finish('Server má teraz málo voľnej pamäte na prepis. Skús mikrofón o chvíľu znova alebo požiadaj správcu o viac pamäte.');return;}
          if(!response.ok)throw new Error('Transcription failed');
          const result=await response.json();
          insert(result.text);finish(result.text.trim()?'':'Nepodarilo sa rozpoznať reč.');
        }catch(e){
          finish(e?.name==='AbortError'?'Prepis trval príliš dlho. Skús kratšiu nahrávku.':'Prepis sa nepodaril. Skús to znova.');
        }finally{clearTimeout(slow);clearTimeout(limit);}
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
      // Owner's request of 8. 12.: the recognizer on the Nexus server is the only one; the sound never leaves Nexus.
      // The browser's own recognizer is never used, also where the Nexus server cannot be reached.
      let local=null, service=null, why='';
      if(navigator.mediaDevices?.getUserMedia && window.MediaRecorder){
        try{
          service=await transcriberState();
          why=service.state || '';
          if(service.available===true && service.language===lang.split('-')[0] &&
             service.format==='wav-pcm16-mono-16000' && service.max_seconds>0 && service.max_bytes>44)local=service;
          else if(service.available===true && service.language!==lang.split('-')[0])why='unsupported_language';
        }catch{why='unreachable';}
      }
      if(!alive)return;
      const warming=!local && service?.state==='checking' && service.preparation==='installed' &&
        service.language===lang.split('-')[0] && service.format==='wav-pcm16-mono-16000' &&
        service.max_seconds>0 && service.max_bytes>44;
      if(local || warming){await serverDictation(service,warming);return;}
      if(service?.preparation && service.language===lang.split('-')[0]){showPreparation(service,round,true);return;}
      if(!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder){
        finish('Tento prehliadač nepodporuje lokálne hlasové zadávanie.');
      }else if(why==='unreachable'){
        finish('Služba prepisu v Nexuse nie je dostupná.');
      }else if(why && why!=='unsupported_language'){
        finish('Lokálny prepis v Nexuse nie je pripravený.');
      }else{
        finish('Lokálne diktovanie pre tento jazyk nie je dostupné.');
      }
    }catch(e){
      finish(e.name==='NotAllowedError'?'Prístup k mikrofónu nebol povolený. Povoľ ho pre túto stránku v nastaveniach prehliadača a stlač mikrofón znova.':
        e.name==='NotFoundError'?'Mikrofón sa nenašiel. Pripoj ho a stlač mikrofón znova.':
        'Diktovanie sa nepodarilo. Skontroluj mikrofón.');
    }
  };
  return {busy:()=>!!active};
}
