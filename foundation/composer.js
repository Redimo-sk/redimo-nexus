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
  const delivery=row.manager_delivery;
  if(delivery?.state==='sent'){
    add(parent,'small','Doručenie potvrdené');
    if(typeof delivery.reply==='string' && delivery.reply){
      add(parent,'strong',names.get(keys[0]) || keys[0]).dataset.userContent='';
      add(parent,'p',delivery.reply).dataset.userContent='';
    }
  }else if(delivery?.state==='uncertain'){
    add(parent,'small','Doručenie je neisté. Správu neposielaj znova.');
  }else add(parent,'small','Uložené vo vlákne. Prevzatie agentmi zatiaľ nie je potvrdené.');
}
function managerMessageAction(parent,item,row,onRefresh){
  if(item.archived!==false || row.manager_delivery || row.recipients?.length!==1 ||
      row.recipients[0]!=='codex' || !row.body || row.attachments?.length ||
      !item.recipients?.some(person=>person.provider_key==='codex'))return;
  const area=add(parent,'div'), status=add(area,'div');
  status.setAttribute('aria-live','polite');
  const controls=add(area,'div');
  const previewButton=button(controls,'Náhľad pre manažéra',preview);
  const scope={thread:item.id,message:row.id};
  let busy=false;
  async function preview(){
    if(busy)return;
    busy=true;previewButton.disabled=true;status.replaceChildren();
    try{
      const data=await request('/manager-message',{...scope,action:'preview'});
      if(!area.isConnected)return;
      if(data.thread!==scope.thread || data.message!==scope.message)throw Error();
      if(['sent','uncertain'].includes(data.state)){await refresh();return;}
      if(data.state==='saved_local'){status.textContent='Správa zostáva uložená vo vlákne.';return;}
      if(data.state!=='needs_approval' || data.provider!=='codex' ||
          !['api','subscription'].includes(data.mode) || typeof data.billable!=='boolean' ||
          !data.preview || typeof data.preview!=='string' || !/^[0-9a-f]{64}$/.test(data.digest) ||
          !data.connection_id || !data.method)throw Error();
      previewButton.hidden=true;
      add(status,'strong','Codex').dataset.userContent='';
      add(status,'p',[data.mode,data.method,data.project].filter(Boolean).join(' · ')).dataset.userContent='';
      add(status,'pre',data.preview).dataset.userContent='';
      if(data.billable)add(status,'p','Odoslanie môže byť účtované.');
      const approve=button(status,data.billable?'Schváliť odoslanie a poplatok':'Schváliť odoslanie',async()=>{
        if(busy)return;
        busy=true;approve.disabled=true;cancel.disabled=true;
        try{
          const result=await request('/manager-message',{...scope,action:'send',digest:data.digest,
            connection_id:data.connection_id,confirm:true,accept_charges:data.billable});
          if(!['sent','uncertain'].includes(result.state))throw Error();
          await refresh();
        }catch{await recover();}
        finally{busy=false;}
      });
      const cancel=button(status,'Zrušiť',()=>{status.replaceChildren();previewButton.hidden=false;previewButton.focus();});
      approve.focus();
    }catch{status.textContent='Náhľad sa nepodarilo overiť.';}
    finally{busy=false;previewButton.disabled=false;}
  }
  async function refresh(){
    const latest=await request('/state');
    if(!area.isConnected)return;
    onRefresh(latest);
  }
  async function recover(){
    if(!area.isConnected)return;
    status.replaceChildren();
    add(status,'p','Stav odoslania treba overiť.');
    button(status,'Obnoviť stav',()=>refresh().catch(()=>{}));
  }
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
    for(const key of chosen)if(!canAddress(key))chosen.delete(key);
    mustReview=false;draftId=null;paintSelection();toggle.focus();
  });
  const row=add(form,'div');row.className='nx-compose-row';
  const text=add(row,'textarea');text.id=label.htmlFor;text.name='body';
  text.maxLength=12000;text.required=true;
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
  function setOpen(value,opening=false){
    if(value && chipMode)closeChip(false);
    panel.hidden=!value;toggle.setAttribute('aria-expanded',String(value));
    if(value && opening)refreshMembers();
  }
  function paintSelection(){
    const names=[...chosen].map(key=>members.get(key) || key).join(', ');
    toggle.classList.toggle('has-selection',!chipMode && chosen.size>0);
    if(chosen.size && !chipMode){value.dataset.userContent='';value.textContent=names;}
    else {delete value.dataset.userContent;value.textContent='Tento rozhovor';}
    count.textContent=chosen.size?chosen.size+' / '+members.size:'';
    count.setAttribute('aria-hidden','true');
    toggle.title=chipMode?'Nastavenia odosielania':chosen.size?'Vybrať adresátov':'Správa bez priameho adresáta';
    for(const box of options.querySelectorAll('input')){
      box.checked=chosen.has(box.value);
      if(chipMode)box.disabled=sending || rosterUnknown || !members.has(box.value);
    }
    const stale=[...chosen].some(key=>!canAddress(key));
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
    if(lastRoster===null && chat?.archived===false && roster.length===1 && next.size===1)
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
    if(e.relatedTarget && !panel.contains(e.relatedTarget) && !holder.contains(e.relatedTarget))setOpen(false);
  });
  updateMembers(db);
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
    const checkingPrior=pendingId!==null && pendingId===draftId;
    if(!checkingPrior && ((rosterUnknown && chosen.size) || mustReview || [...chosen].some(key=>!canAddress(key)))){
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
      if(selected.length)payload.attachments=await Promise.all(selected.map(async file=>({name:file.name,data:await composerBase64(file)})));
      pendingId=id;
      const receipt=await request('/change',payload);
      if(targets.length && (!receipt.message_id || receipt.id!==thread ||
          receipt.delivery_state!=='local_receipt' || receipt.agent_received!==false ||
          !Array.isArray(receipt.recipients) || JSON.stringify([...receipt.recipients].sort())!==JSON.stringify(targets))){
        throw new Error('Zápis pre vybraných adresátov sa nepodarilo potvrdiť.');
      }
      if(!form.isConnected)return;
      if(body===text.value)text.value='';
      files=[];draftId=pendingId=null;showFiles();
      try{
        const state=await request('/state');
        if(form.isConnected){updateMembers(state);onSent(state);
          if(targets.length)feedback.textContent='Uložené vo vlákne. Prevzatie agentmi zatiaľ nie je potvrdené.';
        }
      }catch{feedback.textContent='Správa je uložená. Históriu sa nepodarilo obnoviť.';}
    }catch(e){
      if(e.status===409)pendingId=null;
      if(form.isConnected && e.code==='recipient_unavailable'){
        mustReview=true;setOpen(true);await refreshMembers();paintSelection();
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
