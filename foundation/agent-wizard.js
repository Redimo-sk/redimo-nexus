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
// Antigravity has no method in the access catalogue: its row comes from the installer inventory and leads to the
// personal profile of this server (POST /antigravity-profile). The one-time code from Google goes only into the
// private terminal window, never into this page; the wizard installs nothing.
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
  consent_required:'Potvrď súhlas s použitím kľúča.',
  consent_stale:'Text súhlasu sa medzitým zmenil. Prečítaj si ho znova a kľúč vlož ešte raz.',label_invalid:'Označenie účtu musí mať 1 až 60 znakov.',
  not_found:'Účet sa nenašiel. Obnov zoznam.',conflict:'Nastavenie sa medzitým zmenilo. Obnov zoznam a skús znova.',
  busy:'Nexus práve mení tento účet. Skús to o chvíľu.',vault_locked:'Trezor je zamknutý. Odomkni ho a skús znova.',
  vault_unavailable:'Trezor nie je dostupný. Skús to neskôr.',
  k9_not_approved:'Pripojenie kľúčom API zatiaľ nie je povolené.'};
// Adapters of this release refuse an empty model, so the wizard asks for the exact ID before the key is sent.
// The patterns are those of the adapters; where the adapter has a list of models the owner chooses from it.
const modelRules={
  qwen_vault_api:{label:'Presné ID modelu Qwen',re:/^qwen[a-z0-9._-]{1,100}$/,hint:'Zadaj presné ID svojho modelu Qwen a znovu vlož kľúč.'},
  cerebras_vault_api:{label:'Presné ID modelu Cerebras',re:/^[A-Za-z0-9][A-Za-z0-9\/._-]{0,119}$/,
    hint:'Zadaj presné ID svojho modelu Cerebras a znovu vlož kľúč.'},
  mistral_vault_api:{label:'Presné ID modelu Mistral',re:/^[A-Za-z0-9._:\/@-]{1,120}$/,hint:'Zadaj presné ID svojho modelu Mistral a znovu vlož kľúč.'},
  // Groq: the models of the K9 Groq adapter (MODELS); the owner chooses one, there is no default.
  groq_vault_api:{label:'Model pre tento účet',options:[{id:'openai/gpt-oss-120b',label:'GPT-OSS 120B (openai/gpt-oss-120b)'},
    {id:'llama-3.3-70b-versatile',label:'Llama 3.3 70B (zmluvný Enterprise)'}],hint:'Vyber model Groq a znovu vlož kľúč.',
    verifyNote:'Groq môže overenie modelu účtovať na tento účet.'}
};
let hooks={},dlg=null,opener=null,run=0;
let s=null; // {step,provider,way,accounts,k9,pending,notice,connected}

function add(parent,tag,text){const node=document.createElement(tag);if(text!=null)node.textContent=text;parent.append(node);return node;}
function btn(parent,text,action,act){const node=add(parent,'button',text);node.type='button';if(act)node.dataset.act=act;node.addEventListener('click',action);return node;}
function labelOf(key){return names().get(key) || ({antigravity:'Antigravity',grokbot:'GrokBot'})[key] || key;}
function names(){const data=typeof db!=='undefined' ? db : null;return new Map((data?.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name || slot.provider_key]));}
// The installer's inventory describes local components only. Only a published account method may start a connection.
function inventory(){
  const v=typeof db==='undefined' ? null : db?.provider_bootstrap;
  return v?.schema_version===1 && v.providers && typeof v.providers==='object' && !Array.isArray(v.providers) ? v.providers : null;
}
function offered(key){
  const inv=inventory(),slot=(typeof db==='undefined' ? [] : db?.l0_providers || []).find(x=>x.provider_key===key);
  const state=inv?.[key],all=slot?.access?.methods || [];
  const needsGateway=state?.reason==='external_gateway_required';
  const installed=!needsGateway && state && ['verified','partial'].includes(state.state);
  if(key==='antigravity' && !slot)return {login:Boolean(installed),vault:false,personal:true,why:
    needsGateway?'Pripojenie vyžaduje pripravenú externú bránu.':'Inštalátor zatiaľ nepotvrdil pripravenosť pripojenia.'};
  const login=Boolean(installed && all.some(m=>nativeReady(m,slot)));
  const vault=Boolean(!needsGateway && s.accountsRead && all.some(m=>m.flow==='vault_worker_api'));
  return {login,vault,why:
    needsGateway?'Pripojenie vyžaduje pripravenú externú bránu.':
    !slot?'Pripojenie zatiaľ nemá zverejnenú metódu.':
    !installed?'Inštalátor zatiaľ nepotvrdil pripravenosť pripojenia.':'Spôsob pripojenia zatiaľ nie je dostupný.'};
}
function nativeReady(m,slot){
  return m.flow!=='vault_worker_api' && (m.app_installed ?? slot.app_installed)===true &&
    (m.flow==='official_terminal' || Boolean(m.nexus_mode && slot.modes?.includes(m.nexus_mode)));
}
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
  s.accountsRead=Array.isArray(answer.body?.accounts);
  s.accounts=Array.isArray(answer.body?.accounts) ? answer.body.accounts : [];
  if(answer.error)s.notice=answer.error;
}
// The consent has one source: the K9 catalogue (action consent_text). Store and rotate send its version, language and
// the SHA-256 of the text on the screen; K9 compares them with its current entry. An empty text is a valid version
// (k9-pripojit-3): nothing stands above "Pripojiť" and the click itself is the consent. Only spaces are not a text.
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
  const whole=typeof b.text==='string' && (b.text==='' || b.text.trim()) && /^[a-z0-9][a-z0-9.-]{0,39}$/.test(b.version || '') &&
    /^[a-z]{2,3}(-[A-Z]{2})?$/.test(b.lang || '') && /^[0-9a-f]{64}$/.test(b.sha256 || '');
  const sha=whole ? await sha256(b.text) : null;
  if(!sha || sha!==b.sha256)return {why:'Text súhlasu sa nepodarilo overiť, preto sa kľúč zatiaľ nedá uložiť. Zatvor sprievodcu a skús to znova.'};
  return {text:b.text,version:b.version,lang:b.lang,sha256:sha};
}
function showConsent(consent,ct){
  consent.textContent=ct.text;consent.hidden=!ct.text;
  consent.dataset.version=ct.version;consent.lang=ct.lang;consent.dataset.sha=ct.sha256;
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
  return [...dlg.querySelectorAll('.nx-wizard-k9 input[name=label], .nx-wizard-k9 input[name=credential], .nx-wizard-k9 [name=model]')]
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
  const body=dlg.querySelector('.nx-wizard-step');
  body.replaceChildren();
  dlg.querySelector('.nx-wizard-bot-entry').hidden=s.step!==0;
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
  const list=names(),inv=inventory();
  if(inv)for(const key of Object.keys(inv)){
    if(!list.has(key))list.set(key,labelOf(key));
  }
  const set=add(body,'fieldset');set.className='nx-wizard-providers';
  add(set,'legend','Poskytovateľ');
  if(!list.size)add(body,'p','Katalóg tejto inštalácie zatiaľ neponúka žiadneho poskytovateľa.');
  // One click on a provider goes on to the next step (no separate "Pokračovať").
  for(const [key,label] of list){
    const route=inv ? offered(key) : null;
    const choice=btn(set,'',()=>{
      s.provider=key;
      if(route)s.way=s.entryWay==='key' ? 'key' : route.login && route.vault ? null : route.login ? 'login' : 'key';
      go(1);
    },'provider');
    choice.dataset.provider=key;
    if(s.provider===key)choice.setAttribute('aria-current','true');
    const text=add(choice,'span');add(text,'bdi',label).dataset.userContent='';
    if(route){
      choice.disabled=s.entryWay==='key' ? !route.vault : !route.login && !route.vault;
      add(text,'small',choice.disabled ? (s.entryWay==='key' && route.login ? 'Pripojenie kľúčom API nie je dostupné.' : route.why) : 'Pripojiť');
    }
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
  if(personalProvider())return personal(body);
  const label=names().get(s.provider) || s.provider;
  const heading=add(body,'h3');heading.append('Ako sa má ');add(heading,'bdi',label).dataset.userContent='';heading.append(' prihlásiť?');
  const set=add(body,'fieldset');set.className='nx-wizard-ways';
  add(set,'legend','Spôsob');
  const ways=[['login','Prihlásenie u poskytovateľa','Predplatné (osobné alebo firemné) alebo spôsoby, ktoré ponúka poskytovateľ.'],
    ['key','Nový účet s kľúčom API','Kľúč sa uloží len do trezoru Nexusu.']];
  const eligibility=inventory() ? offered(s.provider) : null;
  if(s.provider==='gemini')add(set,'p','Gemini Developer API používa bezplatnú alebo platenú úroveň zvoleného projektu Google. Predplatné Google AI Pro/Ultra tieto volania nekryje. Oprávnená firemná licencia má samostatné prihlásenie v Gemini CLI.');
  for(const [value,title,hint] of ways){
    if(eligibility && !(value==='login' ? eligibility.login : eligibility.vault))continue;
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
    hooks.mount(place,s.provider,false,inventory() ? nativeReady : null);
    watchTerminal();
  }else keyForm(host);
}
// The official terminal opens in the right strip, outside this modal dialog: the wizard closes so the terminal can be used.
let terminalWatch=null;
function watchTerminal(){
  terminalWatch?.disconnect();
  const panel=document.getElementById('nx-terminal');
  if(!panel)return;
  terminalWatch=new MutationObserver(()=>{
    if(!dlg){terminalWatch.disconnect();terminalWatch=null;return;}
    if(!panel.hidden){terminalWatch.disconnect();terminalWatch=null;opener=null;close();
      panel.querySelector('button, [tabindex="0"], textarea')?.focus();}
  });
  terminalWatch.observe(panel,{attributes:true,attributeFilter:['hidden']});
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
  const model=input(fields,'Model (nepovinné)','model','text');
  model.autocomplete='off';
  const modelName=model.previousElementSibling;
  let choice=null;
  // The model field follows the chosen method (modelRules): a text field with the adapter's pattern, or a required
  // choice where the adapter has a list. Only the field in use is enabled, so only its value is sent.
  const modelFor=id=>{
    const rule=modelRules[id] || null;
    choice?.parentNode.remove();choice=null;
    model.parentNode.hidden=model.disabled=Boolean(rule?.options);
    if(rule?.options){choice=modelChoice(model.parentNode,rule.label,rule.options,'after');return;}
    modelName.textContent=rule ? rule.label : 'Model (nepovinné)';
    model.required=Boolean(rule);
  };
  const key=input(fields,'Kľúč API','credential','password');key.autocomplete='off';key.spellcheck=false;
  // The click on "Pripojiť" is the consent. A sentence from the K9 catalogue, if it has one, stands right above the
  // button and describes it; its text, version and language come with the methods (see consentText).
  const consent=add(fields,'p');consent.hidden=true;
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
      modelFor(methods[0].id);
    }else{
      const wrap=add(methodsHost,'label');add(wrap,'span','Spôsob');
      const select=add(wrap,'select');select.name='access_method';select.className='rd-form-input';
      for(const method of methods){const option=add(select,'option',method.label_sk || method.id);option.value=method.id;}
      modelFor(select.value);select.addEventListener('change',()=>modelFor(select.value));
    }
    const ct=await consentText();
    if(!live(mine))return;
    if(ct.why){why.textContent=ct.why;return;}
    showConsent(consent,ct);
    why.textContent='';fields.disabled=false;
    // The cursor goes to the key unless the owner has already moved elsewhere in the form.
    if(!form.contains(document.activeElement))key.focus({preventScroll:false});
  });
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    if(submit.disabled)return;
    // What is on the screen is what the owner agrees to: its hash goes with the store and K9 checks it.
    submit.disabled=true;
    const shown=await sha256(consent.textContent);
    submit.disabled=false;
    if(!live(mine))return;
    if(!shown || shown!==consent.dataset.sha){key.value='';note.setAttribute('role','alert');
      note.textContent='Text súhlasu sa nepodarilo overiť. Zatvor sprievodcu a skús to znova.';return;}
    // The key is read once and the field is emptied before anything else happens.
    let secret=key.value;key.value='';
    const rule=fields.disabled ? null : modelRules[form.querySelector('[name=access_method]')?.value];
    const field=choice || model;
    if(rule && !(rule.options ? rule.options.some(option=>option.id===field.value) : rule.re.test(field.value))){
      secret='';note.setAttribute('role','alert');note.textContent=rule.hint;
      field.focus();return;
    }
    const name=labelField.value.trim();
    if(!name || name.length>60){secret='';note.setAttribute('role','alert');note.textContent=k9Errors.label_invalid;labelField.focus();return;}
    if(!secret.trim()){note.setAttribute('role','alert');note.textContent='Vlož kľúč API.';key.focus();return;}
    const chosen=fields.disabled ? '' : form.querySelector('[name=access_method]')?.value;
    if(!chosen){secret='';note.setAttribute('role','alert');note.textContent='Vyber spôsob pripojenia.';return;}
    const requestId=crypto.randomUUID();
    // The record of the consent names the wording the owner saw (version, language, hash); the server adds owner and time.
    const data={action:'store',provider:s.provider,access_method:chosen,label:name,credential:secret,api_consent:true,
      consent_version:consent.dataset.version,consent_lang:consent.lang,consent_sha256:shown,request_id:requestId};
    secret='';
    if(field.value.trim())data.model=field.value.trim();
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
    // A changed catalogue text: the form is drawn again with the new text and the owner decides once more.
    if(answer.code==='consent_stale'){keyFormRedraw(host);status(host,answer.error,true);return;}
    if(answer.error!=null || answer.status){note.setAttribute('role','alert');note.textContent=answer.error || 'Úkon sa nepodaril.';return;}
    labelField.value='';model.value='';if(choice)choice.value='';
    stored(answer.body,host);
  });
}
// A required choice of model with an empty first entry, so nothing is chosen for the owner.
function modelChoice(parent,title,options,where){
  const label=document.createElement('label');add(label,'span',title);
  if(where==='after')parent.after(label);else parent.append(label);
  const select=add(label,'select');select.name='model';select.required=true;
  add(select,'option','Vyber model').value='';
  for(const option of options)add(select,'option',option.label).value=option.id;
  return select;
}
function input(form,label,name,type){
  const wrap=add(form,'label');add(wrap,'span',label);
  // Catalogue element of the Studio form dialog (rd-form-input).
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
async function verify(id,generation,host,mine,model){
  const data={action:'verify',account_id:id,expected_generation:generation,request_id:crypto.randomUUID()};
  if(model)data.model=model;
  const start=await k9(data);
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
  if(item.state!=='verifying'){
    // A method with a list of models verifies the model the owner chooses here; the provider may bill the call.
    const rule=modelRules[item.access_method];
    const model=rule?.options ? modelChoice(line,'Model na toto overenie',rule.options) : null;
    if(model && rule.verifyNote)add(line,'p',rule.verifyNote);
    const verifyButton=btn(line,item.state==='failed' ? 'Overiť znova' : 'Overiť spojenie',()=>{
      if(model && !model.value){model.focus();status(line.closest('.nx-wizard-way'),'Vyber model na overenie.',true);return;}
      const host=line.closest('.nx-wizard-way');
      status(host,'Overujem spojenie…',false);
      if(model)verifyButton.disabled=true;
      void verify(item.account_id,item.generation,host,run,model?.value)
        .finally(()=>{if(model && verifyButton.isConnected)verifyButton.disabled=false;});
    });
  }
  const again=btn(line,'Zadať kľúč znova',()=>rotateForm(line,item),'rotate-open');
  // K9 answers busy while it verifies and a sealed or unreachable vault takes no key, so the button is inactive then.
  if(item.state==='verifying' || vaultDown)again.disabled=true;
}
// "Zadať kľúč znova" replaces the key of this account (K9 rotate) under the same K9 consent and the same "Pripojiť"
// as a new account. Each submit by the owner has its own request_id; an uncertain answer is resolved by action result
// with that id and the key is never sent again by itself. The new key is verified with the generation from the answer.
function rotateForm(line,item){
  const host=line.closest('.nx-wizard-way');
  const mine=run;
  host.querySelectorAll('.nx-wizard-rotate').forEach(other=>other.remove());
  const form=add(line,'form');form.className='nx-wizard-rotate';form.noValidate=true;
  const fields=add(form,'fieldset');fields.disabled=true;
  const key=input(fields,'Nový kľúč API','credential','password');key.autocomplete='off';key.spellcheck=false;
  const consent=add(fields,'p');consent.hidden=true;consent.className='nx-wizard-consent';consent.id='nx-wizard-k9-rotate-consent';
  const submit=add(fields,'button','Pripojiť');submit.type='submit';submit.className='rd-btn';submit.dataset.act='rotate';
  submit.setAttribute('aria-describedby',consent.id);
  btn(fields,'Zrušiť',()=>{form.remove();line.querySelector('[data-act=rotate-open]')?.focus();},'rotate-cancel').className='rd-btn';
  const note=add(form,'p');note.className='nx-wizard-status';note.setAttribute('role','status');note.textContent='Načítavam text súhlasu…';
  consentText().then(ct=>{
    if(!live(mine) || !form.isConnected)return;
    if(ct.why){note.textContent=ct.why;return;}
    showConsent(consent,ct);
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
// Step 2 for Antigravity: personal profiles of this server. Each click sends a new request_id; the server decides the
// owner, the profile and the window. The sign-in runs in the private terminal window that the answer names.
function personalProvider(){return s.provider==='antigravity' && !names().has('antigravity') && Boolean(inventory());}
const agyErrors={personal_terminal_unavailable:'Osobný terminál na tomto serveri nie je pripravený. Prihlásenie sa preto nedá spustiť.',
  terminal_service_unavailable:'Osobný terminál na tomto serveri nie je pripravený. Prihlásenie sa preto nedá spustiť.',
  personal_runtime_unavailable:'Antigravity na tomto serveri teraz nie je dostupný.',
  personal_enrollment_unavailable:'Osobné profily Antigravity na tomto serveri zatiaľ nie sú zapnuté.',
  personal_owner_required:'Antigravity sa pripája len pod osobným účtom vlastníka.',
  personal_scope_required:'Nexus tento úkon nepovolil.',personal_scope_unavailable:'Nexus tento úkon nepovolil.',
  personal_profile_unknown:'Profil sa nenašiel. Zoznam sa načítal znova.',
  personal_profile_not_pending:'Profil je už prihlásený alebo odhlásený. Over prihlásenie.',
  personal_attempt_conflict:'Iný pokus o prihlásenie práve prebieha. Skús to znova.',
  window_capacity:'Je otvorených priveľa okien terminálu. Jedno zavri a skús to znova.'};
async function agy(data){
  let response;
  try{
    response=await fetch('/antigravity-profile',{method:'POST',headers:{'X-Nexus-Key':typeof token!=='undefined' ? token : '','Content-Type':'application/json'},
      body:JSON.stringify(data)});
  }catch{return {error:'Nexus neodpovedal. Over stav profilu.'};}
  if(response.status===403 && typeof ownerAccessError==='function'){
    const body=await response.clone().json().catch(()=>null);
    if(!body?.error)return {error:(await ownerAccessError(response)).message,status:403};
  }
  const body=await response.json().catch(()=>null);
  if(response.ok && body && typeof body==='object')return {body};
  const code=typeof body?.error==='string' ? body.error : '';
  if(response.status===404 && !code)return {error:'Táto verzia Nexusu osobné profily Antigravity nemá.',status:404,code};
  return {error:agyErrors[code] || 'Úkon sa nepodaril. Skús to znova.',status:response.status,code,body};
}
function agyState(item){
  if(item.connected===true && item.native_status==='signed_in_profile_unverified')return item.status_label || 'Prihlásené v tomto profile, účet neoverený';
  if(item.native_status==='signed_out')return 'Odhlásené';
  return 'Prihlásenie zatiaľ nie je overené';
}
function personal(body){
  const heading=add(body,'h3','Antigravity: osobný profil');
  add(body,'p','Prihlásiš sa vlastným účtom Google v súkromnom okne terminálu. Kód z prihlásenia zadáš len tam, nie na túto stránku. Nexus účet Google neoveruje a nevyberá ho za teba.');
  const host=add(body,'div');host.className='nx-wizard-way nx-wizard-personal';
  const list=add(host,'ul');list.className='nx-wizard-accounts';list.setAttribute('aria-label','Profily Antigravity');
  const tools=add(host,'div');tools.className='nx-wizard-actions';
  const create=btn(tools,'Nový profil',async()=>{
    if(create.disabled)return;
    create.disabled=true;
    const answer=await agy({action:'enroll',request_id:crypto.randomUUID(),confirm:true});
    create.disabled=false;
    if(!live(mine))return;
    if(answer.error){status(host,answer.error,true);return;}
    await reload('Profil je vytvorený. Prihlás sa v termináli.');
  },'agy-enroll');
  const row=add(body,'div');row.className='nx-wizard-actions';
  btn(row,'Späť',()=>go(0),'back');
  btn(row,'Pokračovať',()=>go(2),'next');
  const mine=run;
  async function reload(note){
    const answer=await agy({action:'list'});
    if(!live(mine))return;
    if(answer.error){create.disabled=answer.status===404;status(host,answer.error,true);return;}
    const items=(Array.isArray(answer.body.accounts) ? answer.body.accounts : [])
      .filter(item=>item && item.enrollment==='enrolled' && typeof item.generation==='string');
    list.replaceChildren();
    for(const item of items)profile(item);
    if(!items.length)add(list,'li','Zatiaľ tu nie je žiadny profil Antigravity.').className='nx-wizard-empty';
    status(host,note || (items.length ? 'Profily: '+items.length+'.' : ''),false);
  }
  function profile(item){
    const line=add(list,'li');line.dataset.generation=item.generation;
    add(line,'strong','Profil '+item.generation.slice(-8));
    const state=add(line,'span',agyState(item));state.className='nx-wizard-state';
    const note=add(line,'p');note.className='nx-wizard-note';note.setAttribute('role','status');
    const signedIn=item.connected===true;
    const act=(label,task,name)=>{
      const b=btn(line,label,async event=>{
        if(b.disabled)return;
        b.disabled=true;
        try{await task(event,b);}finally{if(b.isConnected)b.disabled=false;}
      },name);
      return b;
    };
    if(!signedIn)act('Prihlásiť v termináli',()=>terminal('launch_login',note,line),'agy-login');
    act('Overiť prihlásenie',async()=>{
      const answer=await agy({action:'status',generation:item.generation});
      if(!live(mine))return;
      if(answer.error){note.textContent=answer.error;if(answer.code==='personal_profile_unknown')await reload();return;}
      const fresh=answer.body;
      if(fresh.connected!==signedIn){await reload(agyState(fresh));return;}
      state.textContent=agyState(fresh);note.textContent='Stav je overený.';
    },'agy-status');
    if(signedIn)act('Odhlásiť',()=>terminal('launch_logout',note,line),'agy-logout');
    let armed=false;
    const remove=act('Odobrať profil',async event=>{
      if(event.detail>1)return;
      if(!armed){armed=true;remove.textContent='Naozaj odobrať';note.textContent='Odobratím zrušíš prístup tohto profilu a zatvoria sa jeho okná.';return;}
      armed=false;remove.textContent='Odobrať profil';
      const answer=await agy({action:'withdraw',generation:item.generation,confirm:true});
      if(!live(mine))return;
      if(answer.body?.cleanup_pending===true){
        note.textContent='Prístup je odobratý, ale čistenie sa nedokončilo. Zvoľ Odobrať profil znova.';
        state.textContent='Odobratý';return;
      }
      if(answer.error){note.textContent=answer.error;return;}
      await reload('Profil je odobratý.');
    },'agy-withdraw');
  }
  // The answer names the window the server prepared; the owner terminal shows it and the wizard gives way to it.
  async function terminal(action,note,line){
    const answer=await agy({action,generation:line.dataset.generation,request_id:crypto.randomUUID(),confirm:true});
    if(!live(mine))return;
    if(answer.error){note.textContent=answer.error;if(answer.code==='personal_profile_unknown')await reload();return;}
    const id=answer.body.workspace_id;
    if(typeof id!=='string' || !/^[0-9a-f]{32}$/.test(id)){note.textContent='Úkon sa nepodaril. Skús to znova.';return;}
    const owner=typeof ownerTerminal!=='undefined' ? ownerTerminal : null;
    const back=(action==='launch_login' ? 'Prihlásenie' : 'Odhlásenie')+' pokračuje v súkromnom okne terminálu. Potom sa vráť sem a zvoľ Overiť prihlásenie.';
    if(!owner?.adopt?.(id,opener)){note.textContent=back.replace('v súkromnom okne terminálu','v súkromnom okne terminálu prvej konverzácie');return;}
    opener=null;close();
  }
  void reload();
  return heading;
}
function done(body){
  const label=labelOf(s.provider);
  const heading=add(body,'h3',inventory() && !s.connected ? 'Prehľad pripojenia' : 'Hotovo');
  const ready=(s.accounts || []).filter(item=>item.provider===s.provider && item.state==='ready');
  const p=add(body,'p');
  if(ready.length){p.append('Pripojené účty s kľúčom API pre ');add(p,'bdi',label).dataset.userContent='';p.append(': '+ready.length+'.');}
  else{p.append('Poskytovateľ', ' · ');add(p,'bdi',label).dataset.userContent='';}
  add(body,'p','Do projektu a vlákna agenta zaradíš v Správe manažérov L0+ a v projekte.');
  if(!inventory()){
    if(!s.connected)document.dispatchEvent(new CustomEvent('nx-agent-connected',{detail:{provider:s.provider}}));
    s.connected=true;
  }
  const row=add(body,'div');row.className='nx-wizard-actions';
  btn(row,'Pridať ďalší účet',()=>{s.provider=null;s.connected=false;go(0);});
  const key=s.provider;
  // The account response has no authoritative agent_id. Keep the owner in the selected provider.
  btn(row,s.way==='key' ? 'Účty s kľúčom API' : 'Spôsob pripojenia',()=>go(1),'accounts');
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
  s={step:0,provider:preset,entryWay:options.way==='key' ? 'key' : null,way:options.way==='key' ? 'key' : null,accounts:[],k9:null,pending:null,notice:'',connected:false};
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
  add(body,'div').className='nx-wizard-step';
  const botEntry=add(body,'div');botEntry.className='nx-wizard-bot-entry';
  dlg.addEventListener('cancel',event=>{event.preventDefault();askClose();});
  document.body.append(dlg);
  dlg.showModal();
  paint();
  if(typeof addBotConnectEntry==='function')void addBotConnectEntry(botEntry);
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
