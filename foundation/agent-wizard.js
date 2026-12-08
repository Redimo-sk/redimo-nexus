// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Wizard "Pridať agenta alebo účet": one native modal dialog over the window, three steps
// (provider -> account and sign-in -> done). Opened by window.nxAgentWizard.open({origin}) or by the
// document event "nexus-agent-wizard-open". The setup flow connects the hooks it already owns:
// mount(parent,key) puts the existing provider panel (onboarding.js: sign-in by link, device code,
// official terminal, provider methods) into the wizard, park() takes it back, restore() redraws the
// setup flow, openManager(key) opens the manager settings. A new account with an API key goes only to
// the Nexus vault through POST /api-key-account (K9); the key is never kept in the page, the draft,
// the storage, the address or a message, and the field is emptied right after it is read.
// No condition on the kind of account, its holder or its use for training is asked or checked here.
(()=>{
'use strict';
const eventName='nexus-agent-wizard-open';
const steps=['Poskytovateľ','Účet a prihlásenie','Hotovo'];
const k9States={key_saved:'Kľúč je uložený v trezore',verifying:'Overuje sa spojenie',ready:'Pripojený',failed:'Overenie zlyhalo',
  vault_locked:'Trezor je zamknutý',vault_unavailable:'Trezor nie je dostupný'};
const k9Reasons={provider_rejected_key:'Poskytovateľ kľúč odmietol.',provider_unreachable:'Poskytovateľ nie je dostupný.',
  model_unavailable:'Zvolený model nie je dostupný.',vault_locked:'Trezor je zamknutý.',
  vault_unavailable:'Trezor nie je dostupný alebo v ňom nie je platný kľúč. Over spojenie znova; ak to nepomôže, zadaj kľúč znova.'};
// Each fact is shown only when K9 sent its time: the key in the vault, the explicit grant to a new connection, the verified connection.
const k9Facts=[['key_saved_at','Kľúč uložený'],['access_granted_at','Prístup povolený'],['verified_at','Spojenie overené']];
const k9Errors={invalid_request:'Údaje nie sú úplné. Skontroluj polia.',unsupported_method:'Tento spôsob poskytovateľ cez kľúč API nepodporuje.',
  consent_required:'Potvrď súhlas s použitím kľúča.',label_invalid:'Označenie účtu musí mať 1 až 60 znakov.',
  not_found:'Účet sa nenašiel. Obnov zoznam.',conflict:'Nastavenie sa medzitým zmenilo. Obnov zoznam a skús znova.',
  busy:'Nexus práve mení tento účet. Skús to o chvíľu.',vault_locked:'Trezor je zamknutý. Odomkni ho a skús znova.',
  vault_unavailable:'Trezor nie je dostupný. Skús to neskôr.',
  consent_stale:'Text súhlasu sa medzitým zmenil. Prečítaj si ho znova a kľúč vlož ešte raz.',
  k9_not_approved:'Pripojenie kľúčom API zatiaľ nie je povolené.'};
let hooks={},dlg=null,opener=null,run=0;
let s=null; // {step,provider,way,accounts,k9,pending,notice,connected}

function add(parent,tag,text){const node=document.createElement(tag);if(text!=null)node.textContent=text;parent.append(node);return node;}
function btn(parent,text,action,act){const node=add(parent,'button',text);node.type='button';if(act)node.dataset.act=act;node.addEventListener('click',action);return node;}
function names(){const data=typeof db!=='undefined' ? db : null;return new Map((data?.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name || slot.provider_key]));}
function live(mine){return mine===run && dlg && dlg.open;}

// K9 answers carry an error code in the body; the shared request() keeps it only for 404, so K9 has its own call.
async function k9(data){
  let response;
  try{
    response=await fetch('/api-key-account',{method:'POST',headers:{'X-Nexus-Key':typeof token!=='undefined' ? token : '','Content-Type':'application/json'},
      body:JSON.stringify(data)});
  }catch{return {uncertain:true};}
  if(response.status===403 && typeof ownerAccessError==='function')return {error:(await ownerAccessError(response)).message,status:403};
  const body=await response.json().catch(()=>null);
  if(response.ok)return {body:body && typeof body==='object' ? body : {}};
  const code=body && typeof body.error==='string' ? body.error : null;
  return {status:response.status,code,error:k9Errors[code] || (response.status===404 ? null : 'Úkon sa nepodaril. Skús to znova.')};
}
async function loadAccounts(mine){
  const answer=await k9({action:'list'});
  if(!live(mine))return;
  s.k9=!answer.status || answer.status!==404;
  s.accounts=Array.isArray(answer.body?.accounts) ? answer.body.accounts : [];
  if(answer.error)s.notice=answer.error;
}
// The consent sentence has one source: the K9 catalogue. The same version, language and text hash go into the
// consent record, so the page shows only a text whose hash matches what K9 sent; otherwise "Pripojiť" stays inactive.
async function sha256(text){
  if(!globalThis.crypto?.subtle)return null;
  const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map(byte=>byte.toString(16).padStart(2,'0')).join('');
}
async function consentText(){
  const answer=await k9({action:'consent_text'});
  if(answer.uncertain || answer.status || answer.error!=null)
    // Until K9 is approved and running the bridge answers 424 (or does not know the action); the form stays inactive.
    return {why:answer.code==='k9_not_approved' ? k9Errors.k9_not_approved+' Kľúč sa zatiaľ nedá uložiť.' :
      answer.code==='vault_unavailable' ? 'Pripojenie kľúčom API je teraz nedostupné, preto sa kľúč zatiaľ nedá uložiť.' :
      answer.code==='vault_locked' ? 'Trezor je zamknutý, preto sa kľúč zatiaľ nedá uložiť.' :
      'Text súhlasu sa nepodarilo načítať, preto sa kľúč zatiaľ nedá uložiť. Zatvor sprievodcu a skús to znova.'};
  const b=answer.body;
  // An empty text is a valid version (k9-pripojit-3, architect 8. 12.): nothing stands above "Pripojiť"; its hash is
  // still checked. Only spaces are not a text.
  const whole=typeof b.text==='string' && (b.text==='' || b.text.trim()) && /^[a-z0-9][a-z0-9.-]{0,39}$/.test(b.version || '') &&
    /^[a-z]{2,3}(-[A-Z]{2})?$/.test(b.lang || '') && /^[0-9a-f]{64}$/.test(b.sha256 || '');
  const sha=whole ? await sha256(b.text) : null;
  if(!sha || sha!==b.sha256)return {why:'Text súhlasu sa nepodarilo overiť, preto sa kľúč zatiaľ nedá uložiť. Zatvor sprievodcu a skús to znova.'};
  return {text:b.text,version:b.version,lang:b.lang,sha256:sha};
}
async function access(key){
  try{return await request('/provider',{action:'access',provider:key});}catch{return null;}
}

function close(){
  if(!dlg)return;
  run++;
  try{hooks.park?.();}catch{}
  const node=dlg;dlg=null;s=null;
  node.close();node.remove();
  try{hooks.restore?.();}catch{}
  const back=opener;opener=null;
  if(back?.isConnected)back.focus();
}
function dirty(){
  if(!dlg)return false;
  return [...dlg.querySelectorAll('.nx-wizard-k9 input[name=label], .nx-wizard-k9 input[name=credential], .nx-wizard-k9 input[name=model]')]
    .some(node=>node.value.trim() && node.value!==(node.dataset.default || ''));
}
function askClose(){
  if(!dirty()){close();return;}
  const bar=dlg.querySelector('.nx-wizard-leave');
  bar.hidden=false;bar.querySelector('button').focus();
}

function go(step){
  run++;
  try{hooks.park?.();}catch{}
  s.step=step;s.notice='';
  paint();
}
function paint(){
  const body=dlg.querySelector('.nx-wizard-body');
  body.replaceChildren();
  dlg.querySelectorAll('.nx-wizard-steps li').forEach((li,index)=>{
    if(index===s.step)li.setAttribute('aria-current','step');else li.removeAttribute('aria-current');
  });
  dlg.querySelector('.nx-wizard-leave').hidden=true;
  const heading=[provider,account,done][s.step](body);
  heading.tabIndex=-1;heading.focus({preventScroll:true});
}

// Step 1: every provider the catalogue of this installation returns, nothing added or hidden.
function provider(body){
  const heading=add(body,'h3','Koho chceš pripojiť?');
  const list=names();
  const set=add(body,'fieldset');set.className='nx-wizard-providers';
  add(set,'legend','Poskytovateľ');
  if(!list.size)add(body,'p','Katalóg tejto inštalácie zatiaľ neponúka žiadneho poskytovateľa.');
  // One click on a provider goes on to the next step (no separate "Pokračovať").
  for(const [key,label] of list){
    const choice=btn(set,'',()=>{s.provider=key;go(1);},'provider');
    choice.dataset.provider=key;
    if(s.provider===key)choice.setAttribute('aria-current','true');
    const text=add(choice,'span');add(text,'bdi',label).dataset.userContent='';
    const count=(s.accounts || []).filter(item=>item.provider===key).length;
    if(count)add(text,'small',count===1 ? '1 účet s kľúčom API' : count+' účty s kľúčom API');
  }
  return heading;
}
function status(parent,text,error){
  let node=parent.querySelector(':scope > .nx-wizard-status');
  if(!node){node=add(parent,'p');node.className='nx-wizard-status';}
  node.setAttribute('role',error ? 'alert' : 'status');
  node.textContent=text;
  return node;
}

// Step 2: the existing provider panel for sign-in, or a new account with an API key in the Nexus vault.
function account(body){
  const label=names().get(s.provider) || s.provider;
  const heading=add(body,'h3');heading.append('Ako sa má ');add(heading,'bdi',label).dataset.userContent='';heading.append(' prihlásiť?');
  const set=add(body,'fieldset');set.className='nx-wizard-ways';
  add(set,'legend','Spôsob');
  const ways=[['login','Prihlásenie u poskytovateľa','Predplatné (osobné alebo firemné) alebo spôsoby, ktoré ponúka poskytovateľ.'],
    ['key','Nový účet s kľúčom API','Kľúč sa uloží len do trezoru Nexusu.']];
  for(const [value,title,hint] of ways){
    const line=add(set,'label');
    const radio=add(line,'input');radio.type='radio';radio.name='nx-wizard-way';radio.value=value;radio.checked=s.way===value;
    const text=add(line,'span',title);add(text,'small',hint);
    radio.addEventListener('change',()=>{s.way=value;showWay(host);});
  }
  const host=add(body,'div');host.className='nx-wizard-way';
  if(s.way)showWay(host);
  const row=add(body,'div');row.className='nx-wizard-actions';
  btn(row,'Späť',()=>go(0),'back');
  btn(row,'Pokračovať',()=>go(2),'next');
  if(s.notice)status(body,s.notice,true);
  return heading;
}
function showWay(host){
  run++;
  try{hooks.park?.();}catch{}
  host.replaceChildren();
  if(s.way==='login'){
    if(typeof hooks.mount!=='function'){add(host,'p','Prihlásenie poskytovateľa sa v tomto zobrazení nedá otvoriť. Otvor Správu manažérov L0+.');return;}
    const place=add(host,'div');place.className='nx-wizard-login';
    hooks.mount(place,s.provider);
    watchTerminal();
  }else keyForm(host);
}
// The official terminal opens in the right strip, outside this modal dialog: the wizard closes so the terminal can be used.
let terminalWatch=null;
// The conversation view can rebuild the strip while the wizard is open, so the panel is looked up again on every change.
function watchTerminal(){
  terminalWatch?.disconnect();
  if(!document.getElementById('nx-terminal'))return;
  terminalWatch=new MutationObserver(()=>{
    if(!dlg){terminalWatch.disconnect();terminalWatch=null;return;}
    const panel=document.getElementById('nx-terminal');
    if(panel && !panel.hidden){terminalWatch.disconnect();terminalWatch=null;opener=null;close();
      panel.querySelector('button, [tabindex="0"], textarea')?.focus();}
  });
  terminalWatch.observe(document.body,{attributes:true,attributeFilter:['hidden'],subtree:true,childList:true});
}

function keyForm(host){
  const mine=run;
  const box=add(host,'div');box.className='nx-wizard-k9';
  const mineAccounts=s.k9===false ? [] : (s.accounts || []).filter(item=>item.provider===s.provider);
  if(mineAccounts.length){
    add(box,'h4','Účty s kľúčom API');
    const list=add(box,'ul');list.className='nx-wizard-accounts';
    for(const item of mineAccounts)accountRow(list,item);
  }
  add(box,'h4','Nový účet');
  const form=add(box,'form');form.noValidate=true;
  // The key field is offered for every provider, but it stays inactive with one sentence until K9 answers and the
  // catalogue has a vault method (flow vault_worker_api) for this provider. The retired api_key flow never takes a key.
  const why=add(form,'p');why.className='nx-wizard-k9-why';why.id='nx-wizard-k9-why';
  const fields=add(form,'fieldset');fields.disabled=true;fields.setAttribute('aria-describedby',why.id);
  const methodsHost=add(fields,'div');
  const labelField=input(fields,'Označenie účtu','label','text');labelField.maxLength=60;labelField.required=true;
  labelField.autocomplete='off';
  // A proposed label (provider and order); the owner may rewrite it.
  const providerName=names().get(s.provider) || s.provider;
  labelField.value=labelField.dataset.default=(providerName+' '+(mineAccounts.length+1)).slice(0,60);
  const model=input(fields,'Model (nepovinné)','model','text');model.autocomplete='off';
  const key=input(fields,'Kľúč API','credential','password');key.autocomplete='off';key.spellcheck=false;
  // The click on "Pripojiť" is the consent; the sentence stands right above the button and describes it.
  // Its text, version and language come from the K9 catalogue once the methods are known (see consentText).
  const consent=add(fields,'p');
  consent.className='nx-wizard-consent';consent.id='nx-wizard-k9-consent';
  const submit=add(fields,'button','Pripojiť');submit.type='submit';submit.className='rd-btn';submit.dataset.act='store';
  submit.setAttribute('aria-describedby',consent.id);
  const note=add(form,'p');note.className='nx-wizard-status';note.setAttribute('role','status');
  if(s.k9===false){why.textContent='Pripojenie kľúčom API bude dostupné po aktualizácii trezoru Nexusu.';return;}
  why.textContent='Načítavam spôsoby pripojenia…';
  access(s.provider).then(async slot=>{
    if(!live(mine))return;
    if(!slot){why.textContent='Spôsoby pripojenia sa nepodarilo načítať. Zatvor sprievodcu a skús to znova.';return;}
    const methods=(slot.access?.methods || []).filter(method=>method?.flow==='vault_worker_api' && typeof method.id==='string' && method.id);
    if(!methods.length){why.textContent='Pre tohto poskytovateľa Nexus pripojenie kľúčom API zatiaľ neponúka.';return;}
    if(methods.length===1){
      // The only vault method is taken without asking; it is named so the choice stays visible.
      const only=add(methodsHost,'p');only.className='nx-wizard-method';only.append('Spôsob: ');
      add(only,'bdi',methods[0].label_sk || methods[0].id).dataset.userContent='';
      const hidden=add(methodsHost,'input');hidden.type='hidden';hidden.name='access_method';hidden.value=methods[0].id;
    }else{
      const wrap=add(methodsHost,'label');add(wrap,'span','Spôsob');
      const select=add(wrap,'select');select.name='access_method';select.className='rd-form-input';
      for(const method of methods){const option=add(select,'option',method.label_sk || method.id);option.value=method.id;}
    }
    const ct=await consentText();
    if(!live(mine))return;
    if(ct.why){why.textContent=ct.why;return;}
    consent.textContent=ct.text;consent.hidden=!ct.text;
    consent.dataset.version=ct.version;consent.lang=ct.lang;consent.dataset.sha=ct.sha256;
    why.textContent='';fields.disabled=false;
    // The cursor goes to the key unless the owner has already moved elsewhere in the form.
    if(!form.contains(document.activeElement))key.focus({preventScroll:false});
  });
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    if(submit.disabled)return;
    // The sentence on the screen is what the owner agrees to: its hash goes with the store and K9 checks it against the catalogue.
    submit.disabled=true;
    const shown=await sha256(consent.textContent);
    submit.disabled=false;
    if(!live(mine))return;
    if(!shown || shown!==consent.dataset.sha){key.value='';note.setAttribute('role','alert');
      note.textContent='Text súhlasu sa nepodarilo overiť. Zatvor sprievodcu a skús to znova.';return;}
    // The key is read once and the field is emptied before anything else happens.
    let secret=key.value;key.value='';
    const name=labelField.value.trim();
    if(!name || name.length>60){secret='';note.setAttribute('role','alert');note.textContent=k9Errors.label_invalid;labelField.focus();return;}
    if(!secret.trim()){note.setAttribute('role','alert');note.textContent='Vlož kľúč API.';key.focus();return;}
    const chosen=fields.disabled ? '' : form.querySelector('[name=access_method]')?.value;
    if(!chosen){secret='';note.setAttribute('role','alert');note.textContent='Vyber spôsob pripojenia.';return;}
    const requestId=crypto.randomUUID();
    // The record of the consent names the wording the owner saw (version and language); the server adds owner and time.
    const data={action:'store',provider:s.provider,access_method:chosen,label:name,credential:secret,api_consent:true,
      consent_version:consent.dataset.version,consent_lang:consent.lang,consent_sha256:shown,request_id:requestId};
    secret='';
    if(model.value.trim())data.model=model.value.trim();
    submit.disabled=true;note.setAttribute('role','status');note.textContent='Ukladá sa…';
    const answer=await k9(data);
    data.credential='';
    key.value='';
    submit.disabled=false;
    if(!live(mine))return;
    if(answer.uncertain){
      s.pending=requestId;
      note.textContent='Výsledok uloženia nie je istý. Kľúč neposielaj znova – over výsledok.';
      btn(form,'Overiť výsledok uloženia',()=>result(requestId,host),'result');
      return;
    }
    // A changed catalogue text: the form is drawn again with the new sentence and the owner decides once more.
    if(answer.code==='consent_stale'){keyFormRedraw(host);status(host,answer.error,true);return;}
    if(answer.error!=null || answer.status){note.setAttribute('role','alert');note.textContent=answer.error || 'Úkon sa nepodaril.';return;}
    labelField.value='';model.value='';
    stored(answer.body,host);
  });
}
function input(form,label,name,type){
  const wrap=add(form,'label');add(wrap,'span',label);
  // Catalogue element of the Studio form dialog (rd-form-input, Codex r290).
  const node=add(wrap,'input');node.type=type;node.name=name;node.className='rd-form-input';return node;
}
async function result(requestId,host){
  const mine=run;
  const answer=await k9({action:'result',request_id:requestId});
  if(!live(mine))return;
  if(answer.body?.account_id){s.pending=null;stored(answer.body,host);return;}
  status(host,answer.body?.state==='unknown' ? 'Nexus o tomto uložení nevie. Kľúč môžeš vložiť znova.' :
    answer.error || 'Výsledok sa nepodarilo overiť. Skús to o chvíľu.',true);
}
async function stored(item,host){
  const mine=run;
  s.accounts=[...(s.accounts || []).filter(other=>other.account_id!==item.account_id),{...item,provider:item.provider || s.provider}];
  keyFormRedraw(host);
  status(host,'Kľúč je uložený v trezore. Overujem spojenie…',false);
  await verify(item.account_id,item.generation,host,mine);
}
function keyFormRedraw(host){host.replaceChildren();keyForm(host);}
async function verify(id,generation,host,mine){
  const start=await k9({action:'verify',account_id:id,expected_generation:generation,request_id:crypto.randomUUID()});
  if(!live(mine))return;
  if(start.error!=null || start.status){status(host,start.error || 'Overenie sa nepodarilo spustiť.',true);return;}
  let answer=start.body,wait=2000;
  for(let round=0;answer?.state==='verifying' && round<30;round++){
    await new Promise(r=>setTimeout(r,wait));
    if(!live(mine))return;
    const next=await k9({action:'status',account_id:id});
    if(!live(mine))return;
    // A sealed or unreachable vault (423, 424) or any other refusal ends the wait with words, not a silent loop.
    if(next.status || next.error!=null){
      keyFormRedraw(host);
      status(host,next.error || 'Stav overenia sa nepodarilo zistiť. Skús to o chvíľu.',true);
      return;
    }
    if(next.body)answer=next.body;
    wait=Math.min(wait*1.5,8000);
  }
  update(id,answer || {});
  keyFormRedraw(host);
  const state=answer?.state;
  if(state==='ready'){
    s.connected=true;
    document.dispatchEvent(new CustomEvent('nx-agent-connected',{detail:{provider:s.provider}}));
    status(host,'Účet je pripojený.',false);
  }else status(host,(k9States[state] || 'Stav neznámy')+'. '+(k9Reasons[answer?.reason] || ''),state!=='verifying');
}
function update(id,patch){
  s.accounts=(s.accounts || []).map(item=>item.account_id===id ? {...item,...patch} : item);
}
function accountRow(list,item){
  const line=add(list,'li');
  add(line,'bdi',item.label || 'Bez označenia').dataset.userContent='';
  const state=add(line,'span',k9States[item.state] || 'Stav neznámy');state.className='nx-wizard-state';
  for(const [field,title] of k9Facts){
    const when=typeof item[field]==='string' ? new Date(item[field]) : null;
    if(!when || Number.isNaN(when.getTime()))continue;
    const fact=add(line,'span',title+' ');fact.className='nx-wizard-fact';
    const time=add(fact,'time',when.toLocaleString(document.documentElement.lang || 'sk',{dateStyle:'short',timeStyle:'short'}));
    time.dateTime=item[field];
  }
  if(item.reason && k9Reasons[item.reason])add(line,'span',k9Reasons[item.reason]).className='nx-wizard-reason';
  const vaultDown=item.state==='vault_locked' || item.state==='vault_unavailable';
  if(vaultDown)add(line,'span','Keď bude trezor znova dostupný, over spojenie. Ak overenie zlyhá, zadaj kľúč znova.').className='nx-wizard-reason';
  if(item.state!=='verifying')btn(line,item.state==='failed' ? 'Overiť znova' : 'Overiť spojenie',()=>{
    const host=line.closest('.nx-wizard-way');
    status(host,'Overujem spojenie…',false);
    void verify(item.account_id,item.generation,host,run);
  });
  const again=btn(line,'Zadať kľúč znova',()=>rotateForm(line,item),'rotate-open');
  // K9 answers busy while it verifies and a sealed or unreachable vault takes no key, so the button is inactive then.
  if(item.state==='verifying' || vaultDown)again.disabled=true;
}
// "Zadať kľúč znova" replaces the key of this account (K9 rotate) under the same catalogue consent sentence and the
// same "Pripojiť" as a new account. Each submit by the owner has its own request_id; an uncertain answer is resolved by
// action result with that id and the key is never sent again by itself. The new key is verified with the generation
// from the rotate answer.
function rotateForm(line,item){
  const host=line.closest('.nx-wizard-way');
  const mine=run;
  host.querySelectorAll('.nx-wizard-rotate').forEach(other=>other.remove());
  const form=add(line,'form');form.className='nx-wizard-rotate';form.noValidate=true;
  const fields=add(form,'fieldset');fields.disabled=true;
  const key=input(fields,'Nový kľúč API','credential','password');key.autocomplete='off';key.spellcheck=false;
  const consent=add(fields,'p');consent.className='nx-wizard-consent';consent.id='nx-wizard-k9-rotate-consent';
  const submit=add(fields,'button','Pripojiť');submit.type='submit';submit.className='rd-btn';submit.dataset.act='rotate';
  submit.setAttribute('aria-describedby',consent.id);
  btn(fields,'Zrušiť',()=>{form.remove();line.querySelector('[data-act=rotate-open]')?.focus();},'rotate-cancel');
  const note=add(form,'p');note.className='nx-wizard-status';note.setAttribute('role','status');note.textContent='Načítavam text súhlasu…';
  consentText().then(ct=>{
    if(!live(mine) || !form.isConnected)return;
    if(ct.why){note.textContent=ct.why;return;}
    consent.textContent=ct.text;consent.hidden=!ct.text;
    consent.dataset.version=ct.version;consent.lang=ct.lang;consent.dataset.sha=ct.sha256;
    note.textContent='';fields.disabled=false;key.focus({preventScroll:false});
  });
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    if(submit.disabled || fields.disabled)return;
    submit.disabled=true;
    const shown=await sha256(consent.textContent);
    submit.disabled=false;
    if(!live(mine))return;
    if(!shown || shown!==consent.dataset.sha){key.value='';note.setAttribute('role','alert');
      note.textContent='Text súhlasu sa nepodarilo overiť. Zatvor sprievodcu a skús to znova.';return;}
    let secret=key.value;key.value='';
    if(!secret.trim()){note.setAttribute('role','alert');note.textContent='Vlož kľúč API.';key.focus();return;}
    const rotateId=crypto.randomUUID();
    const data={action:'rotate',account_id:item.account_id,credential:secret,expected_generation:item.generation,api_consent:true,
      consent_version:consent.dataset.version,consent_lang:consent.lang,consent_sha256:shown,request_id:rotateId};
    secret='';
    submit.disabled=true;note.setAttribute('role','status');note.textContent='Ukladá sa…';
    const answer=await k9(data);
    data.credential='';key.value='';submit.disabled=false;
    if(!live(mine))return;
    const unsure=answer.uncertain;
    if(unsure){
      s.pending=rotateId;
      note.textContent='Výsledok uloženia nie je istý. Kľúč neposielaj znova – over výsledok.';
      btn(form,'Overiť výsledok uloženia',()=>result(rotateId,host),'result');
      return;
    }
    if(answer.code==='consent_stale'){keyFormRedraw(host);status(host,answer.error,true);return;}
    // Another tab changed the account (stale generation) or removed it: the list is read again and said in words.
    if(answer.code==='conflict' || answer.code==='not_found'){
      await loadAccounts(mine);if(!live(mine))return;
      keyFormRedraw(host);status(host,answer.error,true);return;
    }
    if(answer.error!=null || answer.status){note.setAttribute('role','alert');note.textContent=answer.error || 'Úkon sa nepodaril.';return;}
    const fresh=answer.body;
    stored(fresh,host);
  });
}

// Step 3: what is connected and where to go next; nothing is assigned here.
function done(body){
  const label=names().get(s.provider) || s.provider;
  const heading=add(body,'h3','Hotovo');
  const ready=(s.accounts || []).filter(item=>item.provider===s.provider && item.state==='ready');
  const p=add(body,'p');
  if(ready.length){p.append('Pripojené účty s kľúčom API pre ');add(p,'bdi',label).dataset.userContent='';p.append(': '+ready.length+'.');}
  else{p.append('Stav prihlásenia ');add(p,'bdi',label).dataset.userContent='';p.append(' nájdeš v karte agenta.');}
  add(body,'p','Do projektu a vlákna agenta zaradíš v Správe manažérov L0+ a v projekte.');
  if(!s.connected)document.dispatchEvent(new CustomEvent('nx-agent-connected',{detail:{provider:s.provider}}));
  s.connected=true;
  const row=add(body,'div');row.className='nx-wizard-actions';
  btn(row,'Pridať ďalší účet',()=>{s.provider=null;s.connected=false;go(0);});
  const key=s.provider;
  btn(row,'Otvoriť kartu agenta',()=>{opener=null;close();
    document.dispatchEvent(new CustomEvent('nexus-agent-card-open',{detail:{agent_id:key,provider:key}}));});
  if(typeof hooks.openManager==='function')btn(row,'Správa manažérov L0+',()=>{opener=null;close();hooks.openManager(key);});
  btn(row,'Zavrieť',close,'close');
  return heading;
}

function open(options={}){
  if(dlg){dlg.querySelector('.nx-wizard-body h3')?.focus();return;}
  opener=options.origin instanceof HTMLElement ? options.origin :
    document.activeElement instanceof HTMLElement && document.activeElement!==document.body ? document.activeElement : null;
  const preset=options.provider && names().has(options.provider) ? options.provider : null;
  // way 'key': the entry "Pripojiť kľúčom API" goes straight to the key form after the provider is chosen.
  s={step:0,provider:preset,way:options.way==='key' ? 'key' : null,accounts:[],k9:null,pending:null,notice:'',connected:false};
  if(preset && s.way)s.step=1;
  // The native dialog takes part in the Studio form materials (data-rd-studio-form, dialog-form.css).
  dlg=document.createElement('dialog');dlg.className='nx-wizard';dlg.dataset.rdStudioForm='';
  dlg.setAttribute('aria-labelledby','nx-wizard-title');
  const head=add(dlg,'header');head.className='nx-wizard-head';
  const title=add(head,'h2','Pridať agenta alebo účet');title.id='nx-wizard-title';
  btn(head,'Zavrieť',askClose,'close-head').className='nx-wizard-close';
  const list=add(dlg,'ol');list.className='nx-wizard-steps';
  steps.forEach(name=>add(list,'li',name));
  const leave=add(dlg,'div');leave.className='nx-wizard-leave';leave.hidden=true;leave.setAttribute('role','alertdialog');
  leave.setAttribute('aria-label','Zahodiť rozpísané pripojenie?');
  add(leave,'p','Zahodiť rozpísané pripojenie?');
  btn(leave,'Pokračovať v sprievodcovi',()=>{leave.hidden=true;dlg.querySelector('.nx-wizard-body h3')?.focus();});
  btn(leave,'Zahodiť',close,'discard');
  const body=add(dlg,'div');body.className='nx-wizard-body';
  dlg.addEventListener('cancel',event=>{event.preventDefault();askClose();});
  document.body.append(dlg);
  dlg.showModal();
  paint();
  const mine=run;
  void loadAccounts(mine).then(()=>{if(live(mine) && s.step===0)paint();});
}

document.addEventListener(eventName,event=>open(event.detail || {}));
window.nxAgentWizard={
  connect(next){hooks={...next};},
  open,
  close
};
})();