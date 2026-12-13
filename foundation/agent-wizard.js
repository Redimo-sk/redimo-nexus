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
const k9Errors={invalid_request:'Údaje nie sú úplné. Skontroluj polia.',unsupported_method:'Tento spôsob pripojenia kľúčom API Nexus zatiaľ nepodporuje.',
  consent_required:'Potvrď súhlas s použitím kľúča.',
  consent_stale:'Text súhlasu sa medzitým zmenil. Prečítaj si ho znova a kľúč vlož ešte raz.',label_invalid:'Označenie účtu musí mať 1 až 60 znakov.',
  not_found:'Účet sa nenašiel. Obnov zoznam.',conflict:'Nastavenie sa medzitým zmenilo. Obnov zoznam a skús znova.',
  busy:'Nexus práve mení tento účet. Skús to o chvíľu.',vault_locked:'Trezor je zamknutý. Odomkni ho a skús znova.',
  vault_unavailable:'Trezor nie je dostupný. Skús to neskôr.',
  k9_not_approved:'Pripojenie kľúčom API zatiaľ nie je povolené.',
  not_connected:'Účet ešte nie je pripojený, preto sa spojenie neoverovalo. Poskytovateľ nebol volaný. Najprv ho pripoj tlačidlom „Pripojiť“.',
  identity_confirm_required:'Pri kľúči xAI najprv zaškrtni potvrdenie pri tlačidle „Pripojiť“. Nič sa nezapísalo.',
  identity_confirm_stale:'Znenie potvrdenia sa medzitým zmenilo. Nič sa nezapísalo. Prečítaj si nové znenie, potvrď ho a účet pripoj znova.',
  instance_changed:'Tento účet bol pripojený v inom trezore Nexusu (napríklad pred obnovou zo zálohy), preto ho tu nemožno pripojiť. Nič sa nezapísalo. Pridaj kľúč ako nový účet.'};
// Require the model for work even when a provider can probe the key alone.
// The patterns are those of the adapters; where the adapter has a list of models the owner chooses from it.
const modelRules={
  // xAI (Codex 4bd0a774, taken over by Konzola): the pattern of the K9 xAI adapter (k9-adapter-xai_vault_api.py MODEL).
  xai_vault_api:{label:'Presné ID modelu Grok',re:/^grok-[A-Za-z0-9][A-Za-z0-9._-]{0,113}$/,
    hint:'Zadaj presné ID svojho modelu Grok a znovu vlož kľúč.'},
  gemini_vault_api:{label:'Presné ID modelu Gemini',re:/^gemini-[A-Za-z0-9][A-Za-z0-9._-]{0,110}$/,
    hint:'Zadaj presné ID svojho modelu Gemini a znovu vlož kľúč.'},
  meta_vault_api:{label:'Model pre tento účet',options:['muse-spark-1.1','muse-spark-1.2','muse-spark-1.3',
    'muse-wonder','muse-wonder-full','muse-ember'].map(id=>({id,label:id})),
    hint:'Vyber model Muse a znovu vlož kľúč.',verifyNote:'Meta môže overenie modelu účtovať na tento účet.'},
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
  const login=Boolean(installed && all.some(m=>nativeReady(m,slot)));
  const vault=Boolean(!needsGateway && s.accountsRead && all.some(m=>m.flow==='vault_worker_api'));
  const unsupported=vault && keyUnsupported(key);
  return {login,vault,unsupported,why:
    needsGateway?'Pripojenie vyžaduje pripravenú externú bránu.':
    !slot?'Pripojenie zatiaľ nemá zverejnenú metódu.':
    !installed?'Inštalátor zatiaľ nepotvrdil pripravenosť pripojenia.':'Spôsob pripojenia zatiaľ nie je dostupný.'};
}
function nativeReady(m,slot){
  return m.flow!=='vault_worker_api' && (m.app_installed ?? slot.app_installed)===true &&
    (m.flow==='official_terminal' || Boolean(m.nexus_mode && slot.modes?.includes(m.nexus_mode)));
}
function live(mine){return mine===run && dlg && dlg.open;}
// K9 says per vault method whether its adapter is installed (action methods, route contract 2). Only an explicit false
// makes a method inactive; true, null (K9 could not tell) and a broker without the action (400) leave it as it was, and
// the broker still refuses a method without its adapter with unsupported_method before the vault (second guard).
const UNSUPPORTED='Pripojenie kľúčom API pre tohto poskytovateľa Nexus zatiaľ nepodporuje.';
// Contract K3 (broker 6a60ddda, M-12 points 1-4): K9 names the model it runs for each account (effective_model, '' when
// it does not know one). A verify sends no model of its own, only expected_model = that model and the generation, so
// the owner confirms exactly the model the row shows; K9 refuses (409) when the account has changed in the meantime.
const NO_MODEL='Tento účet nemá zvolený model, preto sa spojenie nedá overiť. Model zvolíš v kroku „Zadať kľúč znova“, kde treba kľúč vložiť ešte raz.';
const MODEL_CHANGED='Model tohto účtu sa medzitým zmenil alebo ešte nebol potvrdený, preto sa spojenie neoverovalo. Poskytovateľ nebol volaný a nič sa neúčtovalo. Skontroluj model v riadku a spojenie over znova.';
// K9 interface V2 (2001358): a saved key works for an agent only through its own place, the binding K9 names by
// connection_id. An account without one offers "Pripojiť" (action connect); only an account with a binding is ever
// called connected, also when K9 says ready (K9 13. 12.: a non-xAI account can be ready without a binding).
const UNBOUND='Kľúč je uložený, ale účet ešte nie je pripojený k agentovi. Pripojíš ho tlačidlom „Pripojiť“, potom sa spojenie overí.';
const IDENTITY_UNREAD='Znenie potvrdenia sa nepodarilo načítať, preto sa účet xAI zatiaľ nedá pripojiť. Skús to o chvíľu.';
const CONNECT_CONSENT='K tomuto kľúču chýba platný záznam súhlasu z uloženia, preto sa účet nepripojil. Nič sa nezapísalo. Vlož kľúč znova cez „Zadať kľúč znova“.';
// K9 did not say whether it knows connect (identity_text did not arrive whole): "Pripojiť" stays inactive (R7 2001358).
const CONNECT_UNKNOWN='Nepodarilo sa zistiť, či Nexus vie tento účet pripojiť, preto je tlačidlo „Pripojiť“ zatiaľ neaktívne. Kľúč ostáva uložený v trezore. Zatvor sprievodcu a skús to o chvíľu.';
const CONNECT_UNSURE='Nepodarilo sa zistiť, či sa účet pripojil. Nič sa znova neodoslalo. Skús to o chvíľu a skontroluj stav účtu v zozname.';
const isXai=item=>item?.provider==='grok' && item?.access_method==='xai_vault_api';
const bound=item=>typeof item?.connection_id==='string' && item.connection_id!=='';
const isConnected=item=>item?.state==='ready' && bound(item);
// connect takes an account of this generation without a binding in key_saved, failed or ready (V2 point 1.3). s.connect
// (see loadAccounts): true = K9 knows it, false = a broker before V2 (no row offers it), 'unknown' = K9 did not answer
// whole, the row shows "Pripojiť" inactive with the reason.
const connectable=item=>s.connect!==false && s.connect!==undefined && !bound(item) && ['key_saved','failed','ready'].includes(item?.state);
// One write or check per account at a time (R7 2001358, finding 2): taken before the first await of connect or rotate and
// kept across every redraw, so no other connect, rotate or verify of the account starts until it is released.
const busy=new Set();
// A connect whose end K9 has not named yet: {rid,generation,sending}. It is recorded before the request goes out and
// lives outside the dialog, so closing or switching the wizard never loses it (R7 2001358 round 2, finding 2). While it
// is sent the row says "Pripája sa…"; after an unknown end only the receipt of the same request_id can end it, the row
// offers "Zistiť stav" for it, never a new connect with another id or a new key, even when K9's list shows a place:
// that place may come from another action (round 2, finding 1).
const pendingConnect=new Map();
// The receipt or answer of connect is this click's only when it names this account and generation (bound as a boolean).
const ownConnect=(body,id,generation)=>Boolean(body) && body.account_id===id && body.generation===generation &&
  typeof body.bound==='boolean';
const modelOk=(rule,value)=>typeof value==='string' && (rule.options ? rule.options.some(option=>option.id===value) : rule.re.test(value));
const modelOf=item=>typeof item?.effective_model?.id==='string' ? item.effective_model.id : '';
// An adapter with a model rule refuses an empty model: an account whose model K9 does not know is never verified.
const needsModel=item=>Boolean(modelRules[item?.access_method]) && !modelOf(item);
// One verify has an exact target: this account, this generation and this model (Codex, K3 repro 13. 12.). A ready of
// another generation, of another model or of a model K9 calls stale or unconfirmed is not the end of this verify.
// K9 a2cdf688: each account has a model revision. A verify sent with it ends on this target only when K9 still names the
// same revision, so a change A -> B -> A during the verify is not taken as this verify (a broker without it: no check).
const revisionOf=item=>Number.isInteger(item?.revision) && item.revision>=1 ? item.revision : null;
const sameTarget=(item,target)=>item?.generation===target.generation && modelOf(item)===target.model &&
  (target.revision===null || revisionOf(item)===target.revision);
const onTarget=(item,target)=>Boolean(item) && item.account_id===target.id && isConnected(item) && sameTarget(item,target) &&
  item.model_stale!==true && item.model_unconfirmed!==true;
function adapterOff(id){return s.adapters?.get(id)===false;}
// The catalogue has vault methods for the provider and K9 says none of them has its adapter.
function keyUnsupported(key){
  const slot=(typeof db==='undefined' ? [] : db?.l0_providers || []).find(x=>x.provider_key===key);
  const vault=(slot?.access?.methods || []).filter(m=>m?.flow==='vault_worker_api');
  return vault.length>0 && vault.every(m=>adapterOff(m.id));
}
function readAdapters(answer){
  const list=Array.isArray(answer?.body?.methods) ? answer.body.methods : null;
  if(!list)return null;
  const map=new Map();
  for(const m of list)if(typeof m?.id==='string' && [true,false,null].includes(m.adapter))map.set(m.id,m.adapter);
  return map;
}
// Each verify and each check of K9's list claims the account; an answer to an older claim changes nothing, so a late
// answer cannot overwrite a newer verify (R7 after R6c, finding 3). "Zistiť stav" runs once per account at a time.
const claims=new Map(),settling=new Map();
// The verify of each account whose end is not known yet: {id,generation,model,rid}. Only the receipt of that request_id
// (action result) together with K9's list on the same target can still say it ended ready.
const pendingVerify=new Map();
function claim(id){const token={};claims.set(id,token);return token;}
function current(id,token){return claims.get(id)===token;}
// A list is K9's word only as a whole: every row an object with its own non-empty account_id (no duplicates) and a
// state the wizard knows. Anything else is refused as a whole and changes no row (R7 after R6c2, round 1).
// When K9 adds a new account state, extend k9States too: until then the wizard refuses every list that has it.
function wholeList(list){
  if(!Array.isArray(list))return false;
  const ids=new Set();
  for(const item of list){
    if(!item || typeof item!=='object' || typeof item.account_id!=='string' || !item.account_id)return false;
    if(ids.has(item.account_id))return false;
    ids.add(item.account_id);
    if(typeof item.state!=='string' || !Object.hasOwn(k9States,item.state))return false;
  }
  return true;
}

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
  const [answer,methods,identity]=await Promise.all([k9({action:'list'}),k9({action:'methods'}),identityText()]);
  if(!live(mine))return;
  s.adapters=readAdapters(methods);
  // A broker before interface V2 does not know identity_text (400 or 404): it has no connect either, and no row offers
  // "Pripojiť". Only a sentence that arrived whole says K9 has connect (s.connect true); a broken answer, a network
  // failure or 5xx leaves it unknown and "Pripojiť" inactive with words (R7 2001358, finding 4).
  s.connect=identity.absent ? false : identity.why ? 'unknown' : true;
  s.identity=identity.why ? null : identity;
  s.k9=!answer.status || answer.status!==404;
  s.accountsRead=Array.isArray(answer.body?.accounts);
  s.accounts=Array.isArray(answer.body?.accounts) ? answer.body.accounts.filter(item=>item && typeof item==='object') : [];
  if(answer.error)s.notice=answer.error;
}
// After an answer that did not arrive (the request broke off), a refusal or a wait that ran out, K9's own list says
// what the account is. A list that does not arrive either changes no row: the row stays verifying, so no key goes out
// in a rotate the broker would refuse, says that its state is not known and offers "Zistiť stav" to ask K9 again.
// Only an answer of K9 that the account no longer verifies unlocks the row (R7 R6c1 round 2, finding 1).
// A refusal of K9 (refused=true) ends the verify for good: nothing was verified or billed, the list only shows the
// account as it is now, apart from the words of the refusal, and nothing here can say it is connected.
async function settle(id,host,mine,why,refused=false){
  const token=claim(id);settling.set(id,token);
  if(refused)pendingVerify.delete(id);
  const target=pendingVerify.get(id) || null;
  let answer,receipt=null;
  try{
    // The receipt of this very verify, never a new verify and never the result of a store (Codex 13. 12.).
    if(target)receipt=await k9({action:'result',request_id:target.rid});
    answer=await k9({action:'list'});
  }finally{if(settling.get(id)===token)settling.delete(id);}
  if(!live(mine) || !current(id,token))return;
  const ended=receipt?.body?.account_id===id && typeof receipt.body.state==='string' && receipt.body.state!=='verifying' ?
    receipt.body : null;
  if(ended && pendingVerify.get(id)===target)pendingVerify.delete(id);
  const list=Array.isArray(answer.body?.accounts) ? answer.body.accounts : null;
  // Only a whole list that names this account is K9's word on it. An empty list, a list without the account, a list
  // with a duplicate account, a broken row or a state the wizard does not know keeps the row locked (R7 after R6c,
  // finding 1; R7 after R6c2, round 1).
  const row=wholeList(list) ? list.find(item=>item.account_id===id) : undefined;
  const known=Boolean(row);
  if(known){s.k9=true;s.accountsRead=true;s.accounts=list;}
  const open=!known || row?.state==='verifying';
  if(open)update(id,{state:'verifying',unsure:true});
  keyFormRedraw(host);
  // Connected only when the receipt of this verify says ready for its model and K9's list shows the account ready on the
  // same target, also when the answer to verify or status did not arrive (R7 after R6c, finding 2). A list that says
  // ready without that receipt may be an earlier choice or generation (K3 repro 13. 12.): it is shown, never claimed.
  if(known && target && ended?.state==='ready' && (ended.model ?? '')===target.model &&
    (target.revision===null || ended.revision===target.revision) && onTarget(row,target)){
    s.connected=true;
    document.dispatchEvent(new CustomEvent('nx-agent-connected',{detail:{provider:s.provider}}));
    status(host,'Účet je pripojený.',false);return;
  }
  if(known && ended?.state==='ready' && !why)why=k9Errors.conflict;
  const words=!known ? 'Stav overenia sa nepodarilo zistiť. Kým sa nepotvrdí, kľúč sa nedá zadať znova. Skús „Zistiť stav“.' :
    open ? 'Spojenie sa ešte overuje. Skús „Zistiť stav“ o chvíľu.' : null;
  const text=[why,words].filter(Boolean).join(' ');
  status(host,text || (k9States[row?.state] || 'Stav neznámy')+'.',Boolean(why) || !known);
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
// The owner's confirmation that an xAI key is theirs (interface V2 point 2.1, k9-xai-identita-*): one sentence of its
// own from K9 (action identity_text), apart from the consent. It is shown whole next to "Pripojiť" with a checkbox; only
// a checked box sends {version, lang, sha256} of the sentence on the screen, and K9 compares it with its current one.
async function identityText(){
  const answer=await k9({action:'identity_text'});
  if(answer.uncertain || answer.status || answer.error!=null)
    return {why:IDENTITY_UNREAD,absent:answer.status===400 || answer.status===404};
  const b=answer.body;
  const whole=typeof b.text==='string' && b.text.trim() && /^[a-z0-9][a-z0-9.-]{0,39}$/.test(b.version || '') &&
    /^[a-z]{2,3}(-[A-Z]{2})?$/.test(b.lang || '') && /^[0-9a-f]{64}$/.test(b.sha256 || '');
  const sha=whole ? await sha256(b.text) : null;
  if(!sha || sha!==b.sha256)return {why:IDENTITY_UNREAD};
  return {text:b.text,version:b.version,lang:b.lang,sha256:sha};
}
// The checkbox with the identity sentence. confirm(): null when not checked, false when the sentence on the screen is
// not the one K9 gave, otherwise the confirmation to send.
function identityBox(parent){
  const wrap=add(parent,'label');wrap.className='nx-wizard-identity';
  const check=add(wrap,'input');check.type='checkbox';check.name='identity_confirm';
  const text=add(wrap,'span',s.identity.text);text.lang=s.identity.lang;
  const shown=s.identity;
  return {node:wrap,check,async confirm(){
    if(!check.checked)return null;
    const sha=await sha256(text.textContent);
    // The box is read again after the hash: unchecked or gone from the screen meanwhile is no confirmation, another text
    // is not the sentence K9 gave (R7 2001358, finding 3).
    if(!check.checked || !wrap.isConnected)return null;
    return sha && sha===shown.sha256 && text.textContent===shown.text ? {version:shown.version,lang:shown.lang,sha256:sha} : false;
  }};
}
// After identity_confirm_stale the sentence is read again, so the form shows the new one, unchecked.
async function identityAgain(){
  const ct=await identityText();
  s.identity=ct.why ? null : ct;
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
  terminalWatch?.disconnect();terminalWatch=null;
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
  terminalWatch?.disconnect();terminalWatch=null;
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
    if(!list.has(key))list.set(key,({antigravity:'Antigravity',grokbot:'GrokBot'})[key] || key);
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
      // A provider whose only vault methods lack their adapter stays open (its accounts are listed), with the sentence.
      add(text,'small',choice.disabled ? (s.entryWay==='key' && route.login ? 'Pripojenie kľúčom API nie je dostupné.' : route.why) :
        s.entryWay==='key' && route.unsupported ? UNSUPPORTED : 'Pripojiť');
    }else if(s.entryWay==='key' && keyUnsupported(key))add(text,'small',UNSUPPORTED);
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
  terminalWatch?.disconnect();terminalWatch=null;
  run++;
  try{hooks.park?.();}catch{}
  host.replaceChildren();
  if(s.way==='login'){
    if(typeof hooks.mount!=='function'){add(host,'p','Prihlásenie poskytovateľa sa v tomto zobrazení nedá otvoriť. Otvor Správu manažérov L0+.');return;}
    const place=add(host,'div');place.className='nx-wizard-login';
    hooks.mount(place,s.provider,false,inventory() ? nativeReady : null);
    if(s.provider!=='antigravity')watchTerminal();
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
  // xAI: the identity sentence stands above "Pripojiť". Without the box checked the key is saved without a place and
  // the row offers "Pripojiť" later (V2 point 1.1).
  let idBox=null,idNote=null;
  const identityFor=id=>{
    idBox?.node.remove();idNote?.remove();idBox=idNote=null;
    if(!(s.provider==='grok' && id==='xai_vault_api' && s.connect!==false && s.connect!==undefined))return;
    if(s.identity){idBox=identityBox(fields);consent.before(idBox.node);}
    else{idNote=add(fields,'p',IDENTITY_UNREAD);idNote.className='nx-wizard-reason';consent.before(idNote);}
  };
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
      // Without its adapter the method stays visible but inactive, with the sentence, and the form takes no key.
      if(adapterOff(methods[0].id)){
        only.setAttribute('aria-disabled','true');only.setAttribute('aria-describedby',why.id);why.textContent=UNSUPPORTED;return;
      }
      const hidden=add(methodsHost,'input');hidden.type='hidden';hidden.name='access_method';hidden.value=methods[0].id;
      modelFor(methods[0].id);identityFor(methods[0].id);
    }else{
      const wrap=add(methodsHost,'label');add(wrap,'span','Spôsob');
      const select=add(wrap,'select');select.name='access_method';select.className='rd-form-input';
      for(const method of methods){
        const off=adapterOff(method.id);
        const option=add(select,'option',(method.label_sk || method.id)+(off ? ' – Nexus zatiaľ nepodporuje' : ''));
        option.value=method.id;option.disabled=off;
      }
      if(methods.every(method=>adapterOff(method.id))){select.disabled=true;select.setAttribute('aria-describedby',why.id);why.textContent=UNSUPPORTED;return;}
      select.value=methods.find(method=>!adapterOff(method.id)).id;
      modelFor(select.value);identityFor(select.value);
      select.addEventListener('change',()=>{modelFor(select.value);identityFor(select.value);});
    }
    const ct=await consentText();
    if(!live(mine))return;
    if(ct.why){why.textContent=ct.why;return;}
    showConsent(consent,ct);
    why.textContent='';fields.disabled=false;
    // The cursor goes to the key unless the owner has already moved elsewhere in the form, or the focus already sits
    // on an account row or the status of this way (keepFocus after a connect or verify): the consent text arrives
    // later than that redraw and must not take the focus back (Integrátor, run without network 13. 12.).
    const at=document.activeElement;
    if(!form.contains(at) && !(host.contains(at) && at!==host))key.focus({preventScroll:false});
  });
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    if(submit.disabled)return;
    // One store per wizard at a time: a form drawn again while a store runs takes no second one (R7 2001358, finding 2).
    if(s.storing){note.setAttribute('role','status');note.textContent='Ukladá sa…';return;}
    s.storing=true;
    try{await storeSubmit();}finally{s.storing=false;}
  });
  async function storeSubmit(){
    // What is on the screen is what the owner agrees to: its hash goes with the store and K9 checks it.
    submit.disabled=true;
    const boxAtStart=idBox,methodAtStart=form.querySelector('[name=access_method]')?.value;
    const shown=await sha256(consent.textContent);
    let identity=boxAtStart ? await boxAtStart.confirm() : null;
    submit.disabled=false;
    if(!live(mine) || !form.isConnected)return;
    // Another method chosen while the hash ran: the box of the start is not this form's, so no confirmation goes.
    if(idBox!==boxAtStart || form.querySelector('[name=access_method]')?.value!==methodAtStart)identity=null;
    if(!shown || shown!==consent.dataset.sha){key.value='';note.setAttribute('role','alert');
      note.textContent='Text súhlasu sa nepodarilo overiť. Zatvor sprievodcu a skús to znova.';return;}
    if(identity===false){key.value='';note.setAttribute('role','alert');note.textContent=IDENTITY_UNREAD;return;}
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
    // A model the owner chose is pinned and confirmed with the store (contract K3 point 3): model and expected_model.
    const picked=field.value.trim();
    if(picked){data.model=picked;data.expected_model=picked;}
    if(identity)data.identity_confirm=identity;
    submit.disabled=true;note.setAttribute('role','status');note.textContent='Ukladá sa…';
    const answer=await k9(data);
    data.credential='';
    key.value='';
    submit.disabled=false;
    if(!live(mine))return;
    if(answer.uncertain){
      s.pending=requestId;
      note.textContent='Výsledok uloženia nie je istý. Kľúč neposielaj znova – over výsledok.';
      btn(form,'Overiť výsledok uloženia',()=>result(requestId,host,picked),'result');
      return;
    }
    // A changed catalogue text: the form is drawn again with the new text and the owner decides once more.
    if(answer.code==='consent_stale'){keyFormRedraw(host);status(host,answer.error,true);return;}
    if(answer.code==='identity_confirm_stale'){await identityAgain();if(!live(mine))return;keyFormRedraw(host);status(host,answer.error,true);return;}
    if(answer.error!=null || answer.status){note.setAttribute('role','alert');note.textContent=answer.error || 'Úkon sa nepodaril.';return;}
    labelField.value='';model.value='';if(choice)choice.value='';
    void stored(answer.body,host,picked);
  }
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
// The exact model ID of a method whose rule has a pattern (the text twin of modelChoice).
function modelText(parent,title){
  const field=input(parent,title,'model','text');field.required=true;field.autocomplete='off';field.spellcheck=false;
  return field;
}
function input(form,label,name,type){
  const wrap=add(form,'label');add(wrap,'span',label);
  // Catalogue element of the Studio form dialog (rd-form-input).
  const node=add(wrap,'input');node.type=type;node.name=name;node.className='rd-form-input';return node;
}
// The receipt of an uncertain store or rotate (never of a verify): the key is in the vault, then the model is checked
// and verified as after a direct answer.
async function result(requestId,host,picked){
  const mine=run;
  const answer=await k9({action:'result',request_id:requestId});
  if(!live(mine))return;
  if(answer.body?.account_id){s.pending=null;stored(answer.body,host,picked);return;}
  status(host,answer.body?.state==='unknown' ? 'Nexus o tomto uložení nevie. Kľúč môžeš vložiť znova.' :
    answer.error || 'Výsledok sa nepodarilo overiť. Skús to o chvíľu.',true);
}
// picked: the model the owner chose in this form ('' when none); it was pinned and confirmed with the key.
async function stored(item,host,picked=''){
  const mine=run;
  // A rotate answer carries only the new state and generation: the row keeps its label, provider and method.
  // The row is verifying from now on, so "Zadať kľúč znova" stays inactive until K9 answers.
  const old=(s.accounts || []).find(other=>other.account_id===item.account_id) || {};
  s.accounts=[...(s.accounts || []).filter(other=>other.account_id!==item.account_id),
    {...old,...item,provider:item.provider || old.provider || s.provider,state:'verifying'}];
  keyFormRedraw(host);
  status(host,'Kľúč je uložený v trezore. Overujem spojenie…',false);
  // Store and rotate answers name no model. K9's status of the account says which model it runs now (contract K3
  // point 8); only that model is verified, and only when it is still the model the owner chose here and the account
  // has the generation of the answer (the confirmed model can change without a new generation, Codex 13. 12.).
  const id=item.account_id,token=claim(id);
  const now=await k9({action:'status',account_id:id});
  if(!live(mine) || !current(id,token))return;
  if(now.uncertain || now.status || now.error!=null || !now.body || typeof now.body.state!=='string'){
    // The key is in the vault; without K9's word on the model nothing is verified. "Overiť spojenie" stays in the row.
    update(id,{state:item.state || 'key_saved'});keyFormRedraw(host);
    status(host,now.error || k9States.key_saved+'.',now.error!=null);return;
  }
  const fresh=now.body;
  if(fresh.generation!==item.generation || (picked && modelOf(fresh)!==picked)){
    update(id,{...fresh,state:fresh.state});keyFormRedraw(host);status(host,k9Errors.conflict,true);return;
  }
  // A key saved without its place (xAI without the identity box checked, or a place K9 refused) is not verified here:
  // the row offers "Pripojiť", and the verify follows the connect (V2 points 1.1 and 1.5).
  if(connectable(fresh)){update(id,{...fresh,state:fresh.state});keyFormRedraw(host);status(host,UNBOUND,false);return;}
  if(needsModel(fresh)){update(id,{...fresh,state:fresh.state});keyFormRedraw(host);status(host,NO_MODEL,true);return;}
  update(id,{...fresh,state:'verifying',reason:null});keyFormRedraw(host);
  await verify(id,item.generation,host,mine,modelOf(fresh));
}
function keyFormRedraw(host){host.replaceChildren();keyForm(host);}
// model: the model the row shows (effective_model of K9, '' when unknown). It goes as expected_model, never as model.
async function verify(id,generation,host,mine,model){
  // The revision of the row as K9 last named it goes as expected_revision; K9 refuses another (409 stale_revision).
  const revision=revisionOf((s.accounts || []).find(item=>item.account_id===id));
  const target={id,generation,model:model || '',revision,rid:crypto.randomUUID()};
  const data={action:'verify',account_id:id,expected_generation:generation,expected_model:target.model,request_id:target.rid};
  if(revision!==null)data.expected_revision=revision;
  const token=claim(id);
  pendingVerify.set(id,target);
  const start=await k9(data);
  if(!live(mine) || !current(id,token))return;
  // The row was shown as verifying from the click; K9's own list says what it is now.
  if(start.uncertain){await settle(id,host,mine,'Odpoveď na overenie neprišla.');return;}
  // A refusal is final for this verify (M-12 point 4): no second verify, no other model, nothing called connected.
  if(start.error!=null || start.status){
    // not_connected: an xAI account without its place; nothing was asked or billed and the row offers "Pripojiť".
    if(start.code==='not_connected'){pendingVerify.delete(id);await loadAccounts(mine);if(!live(mine) || !current(id,token))return;
      keyFormRedraw(host);status(host,start.error,true);return;}
    const words=['stale_model','model_unconfirmed','stale_revision'].includes(start.code) ? MODEL_CHANGED :
      start.error || 'Overenie sa nepodarilo spustiť.';
    await settle(id,host,mine,words,true);return;
  }
  let answer=start.body,wait=2000;
  for(let round=0;answer?.state==='verifying' && round<30;round++){
    await new Promise(r=>setTimeout(r,wait));
    if(!live(mine) || !current(id,token))return;
    const next=await k9({action:'status',account_id:id});
    if(!live(mine) || !current(id,token))return;
    // A sealed or unreachable vault (423, 424) or any other refusal ends the wait with words, not a silent loop.
    if(next.status || next.error!=null){await settle(id,host,mine,next.error || 'Stav overenia sa nepodarilo zistiť. Skús to o chvíľu.');return;}
    if(next.body){
      answer=next.body;
      // Another generation or another model while waiting: the account changed, this verify does not end ready.
      if(!sameTarget(answer,target)){await settle(id,host,mine,k9Errors.conflict,true);return;}
    }
    wait=Math.min(wait*1.5,8000);
  }
  // An answer without a state, or a wait that ran out (also on status answers that did not arrive), is not K9's word.
  if(typeof answer?.state!=='string' || answer.state==='verifying'){await settle(id,host,mine,null);return;}
  pendingVerify.delete(id);
  update(id,answer);
  keyFormRedraw(host);
  const state=answer?.state;
  if(state==='ready' && onTarget({...answer,account_id:id},target)){
    s.connected=true;
    document.dispatchEvent(new CustomEvent('nx-agent-connected',{detail:{provider:s.provider}}));
    status(host,'Účet je pripojený.',false);
  }else if(state==='ready' && !bound(answer) && sameTarget(answer,target))status(host,s.connect===true ? UNBOUND : k9States.key_saved+'.',false);
  else if(state==='ready')status(host,k9Errors.conflict,true);
  else status(host,(k9States[state] || 'Stav neznámy')+'. '+(k9Reasons[answer?.reason] || ''),state!=='verifying');
}
function update(id,patch){
  s.accounts=(s.accounts || []).map(item=>item.account_id===id ? {...item,...patch} : item);
}
function accountRow(list,item){
  const line=add(list,'li');line.dataset.account=item.account_id || '';
  add(line,'bdi',item.label || 'Bez označenia').dataset.userContent='';
  // "Pripojený" only with a place: a ready account without a binding has a saved key, nothing more (V2, K9 13. 12.).
  const named=item.state==='ready' && !bound(item) ? k9States.key_saved : k9States[item.state];
  const state=add(line,'span',named || 'Stav neznámy');state.className='nx-wizard-state';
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
  if(item.state==='verifying' && item.unsure){
    add(line,'span','Stav overenia nie je istý, odpoveď zatiaľ neprišla.').className='nx-wizard-reason';
    const ask=btn(line,'Zistiť stav',()=>{
      if(settling.has(item.account_id) || ask.disabled)return;ask.disabled=true;
      const host=line.closest('.nx-wizard-way'),mine=run;
      status(host,'Zisťujem stav…',false);
      void settle(item.account_id,host,mine,null);
    },'verify-settle');
    if(settling.has(item.account_id))ask.disabled=true;
  }
  // The model K9 runs for this account, as K9 names it; the verify confirms exactly this model (M-12 point 1).
  const shown=modelOf(item);
  if(shown){
    const fact=add(line,'span');fact.className='nx-wizard-fact nx-wizard-model';
    add(fact,'span','Model pre tento účet');fact.append(' ');add(fact,'bdi',shown).dataset.userContent='';
  }
  const id=item.account_id,locked=busy.has(id),wait=pendingConnect.get(id);
  if(wait?.sending)add(line,'p','Pripája sa…').className='nx-wizard-reason';
  else if(wait){
    // The end of a connect is not known: only its own receipt is asked (same request_id), nothing is sent again.
    add(line,'p',CONNECT_UNSURE).className='nx-wizard-reason';
    const ask=btn(line,'Zistiť stav',()=>{
      if(ask.disabled || busy.has(id))return;
      const host=line.closest('.nx-wizard-way'),mine=run;
      void connectSettle(id,host,mine);
    },'connect-settle');
    ask.className='rd-btn';
    if(locked)ask.disabled=true;
  }else if(item.state!=='verifying' && connectable(item))connectRow(line,item);
  else if(item.state!=='verifying'){
    const rule=modelRules[item.access_method];
    // Without a known model an adapter that needs one is not asked: no verify, the way to choose a model is named.
    if(needsModel(item))add(line,'p',NO_MODEL).className='nx-wizard-reason';
    else{
      // The provider may bill the call.
      if(rule?.verifyNote)add(line,'p',rule.verifyNote);
      const check=btn(line,item.state==='failed' ? 'Overiť znova' : 'Overiť spojenie',()=>{
        if(busy.has(item.account_id))return;
        const host=line.closest('.nx-wizard-way'),mine=run;
        // From the click the row is verifying: no second verify and no "Zadať kľúč znova" until K9 answers.
        update(item.account_id,{state:'verifying',reason:null});
        keyFormRedraw(host);
        status(host,'Overujem spojenie…',false);
        void verify(item.account_id,item.generation,host,mine,shown);
      },'verify');
      if(locked)check.disabled=true;
    }
  }
  const again=btn(line,'Zadať kľúč znova',()=>rotateForm(line,item),'rotate-open');
  // K9 answers busy while it verifies and a sealed or unreachable vault takes no key, so the button is inactive then.
  // While a connect or rotate of the account runs, or the end of a connect is not known, no new key goes in.
  if(item.state==='verifying' || vaultDown || locked || wait)again.disabled=true;
  // A method without its adapter takes no verify and no new key (unsupported_method): both stay visible, inactive, with words.
  if(adapterOff(item.access_method)){
    const reason=add(line,'span',UNSUPPORTED);reason.className='nx-wizard-reason';reason.id='nx-wizard-unsupported-'+(item.account_id || '').replace(/[^A-Za-z0-9_-]/g,'');
    for(const b of line.querySelectorAll('button[data-act=rotate-open], button[data-act=verify], button[data-act=connect]')){b.disabled=true;b.setAttribute('aria-describedby',reason.id);}
  }
}
// A saved key without its place: the sentence, for xAI the identity box, and "Pripojiť" (action connect, V2 point 1.3).
function connectRow(line,item){
  const id=item.account_id,safe=(id || '').replace(/[^A-Za-z0-9_-]/g,'');
  const why=add(line,'p',UNBOUND);why.className='nx-wizard-reason';
  let box=null,off=null;
  if(s.connect!==true){off=add(line,'p',isXai(item) ? IDENTITY_UNREAD : CONNECT_UNKNOWN);off.className='nx-wizard-reason';}
  else if(isXai(item)){
    if(s.identity)box=identityBox(line);
    else{off=add(line,'p',IDENTITY_UNREAD);off.className='nx-wizard-reason';}
  }
  const go=btn(line,'Pripojiť',async()=>{
    if(go.disabled || off || busy.has(id))return;
    const host=line.closest('.nx-wizard-way'),mine=run;
    // The account is taken before the first await and stays taken across redraws until connect ends (finding 2).
    busy.add(id);go.disabled=true;
    let sent=false;
    try{
      const confirm=box ? await box.confirm() : null;
      if(!live(mine))return;
      if(confirm===false){go.disabled=false;status(host,IDENTITY_UNREAD,true);return;}
      // Nothing goes out without the checked box: K9 would refuse it the same way (identity_confirm_required).
      if(box && !confirm){go.disabled=false;status(host,k9Errors.identity_confirm_required,true);if(box.check.isConnected)box.check.focus();return;}
      sent=true;
      await connect(item,host,mine,confirm);
    }finally{if(!sent)busy.delete(id);}
  },'connect');
  go.className='rd-btn';
  if(off){off.id='nx-wizard-connect-why-'+safe;go.disabled=true;go.setAttribute('aria-describedby',off.id);}
  if(busy.has(id))go.disabled=true;
}
// After a redraw the focus stays in the dialog: the first active control of the account's row, else the sentence that
// says what happened (finding 5).
function keepFocus(host,id){
  if(!dlg || (dlg.contains(document.activeElement) && document.activeElement!==document.body))return;
  const row=[...host.querySelectorAll('.nx-wizard-accounts li')].find(li=>li.dataset.account===id);
  const target=row?.querySelector('button:not(:disabled), input:not(:disabled)');
  if(target){target.focus();return;}
  const said=host.querySelector(':scope > .nx-wizard-status');
  if(said){said.tabIndex=-1;said.focus();}
}
// The receipt of a connect: K9's word only when it names this account and generation; state unknown = K9 has no such
// request (nothing was written); anything else leaves the end unknown.
async function connectReceipt(id,rid,generation){
  const receipt=await k9({action:'result',request_id:rid});
  if(ownConnect(receipt.body,id,generation))return {body:receipt.body};
  if(receipt.body?.state==='unknown' && !receipt.status)return {gone:true};
  return {uncertain:true};
}
// One connect per click, its own request_id. Only an answer or receipt of that request_id for this account and
// generation that says bound starts the verify of K3, once, with the generation and model K9's list shows; a refusal of
// that verify is final. An end that is not known is never taken from the list (another action may have placed the
// account): the row offers "Zistiť stav" for the same request_id (R7 2001358, finding 1). A refusal wrote nothing.
async function connect(item,host,mine,confirm){
  const id=item.account_id,rid=crypto.randomUUID(),token=claim(id),generation=item.generation;
  const data={action:'connect',account_id:id,expected_generation:generation,request_id:rid};
  if(confirm)data.identity_confirm=confirm;
  pendingConnect.set(id,{rid,generation,sending:true});
  keyFormRedraw(host);status(host,'Pripája sa…',false);keepFocus(host,id);
  // The request is followed to its end whatever the dialog does meanwhile; only the words wait for a live dialog.
  let answer;
  try{
    answer=await k9(data);
    // A direct answer that is not this request's (another account or generation) is no word on it either.
    if(answer.body && !ownConnect(answer.body,id,generation))answer={uncertain:true};
    // An answer that did not arrive: the receipt of this very request says what happened (a retry is never sent).
    if(answer.uncertain)answer=await connectReceipt(id,rid,generation);
  }catch{answer={uncertain:true};}
  await connectEnd(id,rid,generation,answer,host,mine,token);
}
// "Zistiť stav" of a connect whose end is not known: the receipt of the same request_id, never a new connect.
async function connectSettle(id,host,mine){
  const wait=pendingConnect.get(id);
  if(!wait || wait.sending || busy.has(id))return;
  busy.add(id);
  const token=claim(id);
  keyFormRedraw(host);status(host,'Zisťujem stav…',false);keepFocus(host,id);
  let answer;
  try{answer=await connectReceipt(id,wait.rid,wait.generation);}catch{answer={uncertain:true};}
  await connectEnd(id,wait.rid,wait.generation,answer,host,mine,token);
}
// The end of one connect request. Its record changes first, also when the dialog is closed or shows something else
// (then the key form shown now, if any, is drawn again from K9's list). The account stays taken until the words are
// said and, after a place, until the verify that follows ends (round 2, finding 3); the focus is kept after the last
// redraw (round 2, finding 4).
async function connectEnd(id,rid,generation,answer,host,mine,token){
  try{
    if(pendingConnect.get(id)?.rid===rid){
      if(answer.uncertain)pendingConnect.set(id,{rid,generation});else pendingConnect.delete(id);
    }
    if(!live(mine) || !current(id,token)){void redrawShown();return;}
    // The list read now also brings the current identity sentence (after identity_confirm_stale: the new one, unchecked).
    await loadAccounts(mine);
    if(!live(mine) || !current(id,token)){void redrawShown();return;}
    const fresh=(s.accounts || []).find(other=>other.account_id===id);
    if(answer.body?.bound===true){
      if(!s.accountsRead){busy.delete(id);keyFormRedraw(host);status(host,CONNECT_UNSURE,true);keepFocus(host,id);return;}
      // The place is K9's word only in its list, on the generation of this click.
      if(!fresh || !bound(fresh) || fresh.generation!==generation){busy.delete(id);keyFormRedraw(host);status(host,k9Errors.conflict,true);keepFocus(host,id);return;}
      if(needsModel(fresh)){busy.delete(id);keyFormRedraw(host);status(host,NO_MODEL,true);keepFocus(host,id);return;}
      update(id,{state:'verifying',reason:null});keyFormRedraw(host);
      status(host,'Overujem spojenie…',false);keepFocus(host,id);
      try{await verify(id,fresh.generation,host,mine,modelOf(fresh));}
      finally{busy.delete(id);}
      // The row is drawn again with the account free, the words of the verify kept and the focus in the row.
      if(live(mine)){
        const said=host.querySelector(':scope > .nx-wizard-status');
        const words=said?.textContent || '',alert=said?.getAttribute('role')==='alert';
        keyFormRedraw(host);if(words)status(host,words,alert);keepFocus(host,id);
      }
      return;
    }
    // The row is drawn with the account free: the end is said, nothing of it runs any more.
    busy.delete(id);keyFormRedraw(host);
    const words=answer.code==='consent_required' ? CONNECT_CONSENT : answer.uncertain ? CONNECT_UNSURE :
      answer.error || 'Úkon sa nepodaril. Skús to znova.';
    status(host,words,true);keepFocus(host,id);
  }finally{busy.delete(id);}
}
// K9's list read again for the wizard open now; its key form is drawn again only when nothing is being typed in it.
async function redrawShown(){
  const now=run;
  if(!live(now))return;
  await loadAccounts(now);
  const host=dlg?.querySelector('.nx-wizard-way');
  if(!live(now) || !host?.querySelector(':scope > .nx-wizard-k9') || dirty() || host.querySelector('.nx-wizard-rotate'))return;
  keyFormRedraw(host);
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
  // With a model rule the new key goes with the model the owner gives (K9 keeps it with the new key, see NO_MODEL).
  const rule=modelRules[item.access_method] || null;
  const model=rule ? (rule.options ? modelChoice(fields,rule.label,rule.options) : modelText(fields,rule.label)) : null;
  const key=input(fields,'Nový kľúč API','credential','password');key.autocomplete='off';key.spellcheck=false;
  const consent=add(fields,'p');consent.hidden=true;consent.className='nx-wizard-consent';consent.id='nx-wizard-k9-rotate-consent';
  // xAI: the new key gets its place only with the identity box checked, as a new account (V2 point 1.2).
  let idBox=null;
  if(isXai(item) && s.connect!==false && s.connect!==undefined){
    if(s.identity){idBox=identityBox(fields);consent.before(idBox.node);}
    else{const unread=add(fields,'p',IDENTITY_UNREAD);unread.className='nx-wizard-reason';consent.before(unread);}
  }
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
    // The account is taken before the first await (finding 2): no connect, verify or other rotate of it meanwhile.
    if(busy.has(item.account_id) || pendingConnect.has(item.account_id)){note.setAttribute('role','alert');note.textContent=k9Errors.busy || 'Úkon sa nepodaril. Skús to znova.';return;}
    busy.add(item.account_id);
    try{await rotateSubmit();}finally{busy.delete(item.account_id);}
  });
  async function rotateSubmit(){
    submit.disabled=true;
    const shown=await sha256(consent.textContent);
    const identity=idBox ? await idBox.confirm() : null;
    submit.disabled=false;
    // A form a redraw took away sends nothing.
    if(!live(mine) || !form.isConnected)return;
    if(!shown || shown!==consent.dataset.sha){key.value='';note.setAttribute('role','alert');
      note.textContent='Text súhlasu sa nepodarilo overiť. Zatvor sprievodcu a skús to znova.';return;}
    if(identity===false){key.value='';note.setAttribute('role','alert');note.textContent=IDENTITY_UNREAD;return;}
    let secret=key.value;key.value='';
    if(!secret.trim()){note.setAttribute('role','alert');note.textContent='Vlož kľúč API.';key.focus();return;}
    if(model && !modelOk(rule,model.value.trim())){secret='';note.setAttribute('role','alert');note.textContent=rule.hint;model.focus();return;}
    const rotateId=crypto.randomUUID();
    const data={action:'rotate',account_id:item.account_id,credential:secret,expected_generation:item.generation,api_consent:true,
      consent_version:consent.dataset.version,consent_lang:consent.lang,consent_sha256:shown,request_id:rotateId};
    // A chosen model goes with the new key and is confirmed with it (contract K3 point 3).
    const picked=model ? model.value.trim() : '';
    if(picked){data.model=picked;data.expected_model=picked;}
    if(identity)data.identity_confirm=identity;
    secret='';
    submit.disabled=true;note.setAttribute('role','status');note.textContent='Ukladá sa…';
    const answer=await k9(data);
    data.credential='';key.value='';submit.disabled=false;
    if(!live(mine))return;
    const unsure=answer.uncertain;
    if(unsure){
      s.pending=rotateId;
      note.textContent='Výsledok uloženia nie je istý. Kľúč neposielaj znova – over výsledok.';
      btn(form,'Overiť výsledok uloženia',()=>result(rotateId,host,picked),'result');
      return;
    }
    if(answer.code==='consent_stale'){keyFormRedraw(host);status(host,answer.error,true);return;}
    if(answer.code==='identity_confirm_stale'){await identityAgain();if(!live(mine))return;keyFormRedraw(host);status(host,answer.error,true);return;}
    // Another tab changed the account (stale generation) or removed it: the list is read again and said in words.
    if(answer.code==='conflict' || answer.code==='not_found'){
      await loadAccounts(mine);if(!live(mine))return;
      keyFormRedraw(host);status(host,answer.error,true);return;
    }
    if(answer.error!=null || answer.status){note.setAttribute('role','alert');note.textContent=answer.error || 'Úkon sa nepodaril.';return;}
    const fresh=answer.body;
    void stored(fresh,host,picked);
  }
}

// Step 3: what is connected and where to go next; nothing is assigned here.
function done(body){
  const label=names().get(s.provider) || s.provider;
  const personal=s.provider==='antigravity';
  const heading=add(body,'h3',personal || (inventory() && !s.connected) ? 'Prehľad pripojenia' : 'Hotovo');
  const ready=(s.accounts || []).filter(item=>item.provider===s.provider && isConnected(item));
  const p=add(body,'p');
  if(ready.length){p.append('Pripojené účty s kľúčom API pre ');add(p,'bdi',label).dataset.userContent='';p.append(': '+ready.length+'.');}
  else{p.append('Poskytovateľ', ' · ');add(p,'bdi',label).dataset.userContent='';}
  if(personal)add(body,'p','Prihlásenie je osobné a Nexus nevie overiť, ktorý účet Google je prihlásený. Stav profilu overíš v kroku Účet a prihlásenie tlačidlom Overiť stav profilu. Použitie v chate vyžaduje samostatné oprávnenie.');
  else add(body,'p','Do projektu a vlákna agenta zaradíš v Správe manažérov L0+ a v projekte.');
  if(!personal && !inventory()){
    if(!s.connected)document.dispatchEvent(new CustomEvent('nx-agent-connected',{detail:{provider:s.provider}}));
    s.connected=true;
  }
  const row=add(body,'div');row.className='nx-wizard-actions';
  btn(row,'Pridať ďalší účet',()=>{s.provider=null;s.connected=false;go(0);});
  const key=s.provider;
  // The account response has no authoritative agent_id. Keep the owner in the selected provider.
  btn(row,s.way==='key' ? 'Účty s kľúčom API' : 'Spôsob pripojenia',()=>go(1),'accounts');
  if(typeof hooks.openManager==='function')btn(row,'Správa manažérov L0+',()=>{opener=null;close();hooks.openManager(key);});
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
  const shut=btn(head,'Zavrieť',askClose,'close-head');shut.className='nx-wizard-close';
  window.NexusMenu?.decorateClose?.(shut);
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
