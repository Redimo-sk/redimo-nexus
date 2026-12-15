// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Agent card: one card for every agent, opened over the current content of the window by the
// document event "nexus-agent-card-open" with detail {agent_id, provider?, thread?, name?}.
// An L0+ manager is named by agent_id "manager-slot:<provider key>"; a bare key names the agent with exactly that id
// and, only when no agent has it, the L0+ slot of that provider. The card reads the loaded state and the existing GET
// endpoints /setup, /agent-readiness and /subscription-calendar. It writes in two cases, each only after the owner's
// click: the roster of L0+ managers, a change the setup flow already makes (POST /setup through setupAttempt, after
// "Uložiť zmeny"), and the model of one API-key account (K9 model_apply, after "Schváliť zmenu"; see k9Account).
// It never changes the route or the address and never redraws the content under it.
// Every value comes from one of those sources; a value without a source is shown as "Pripravuje sa".
(()=>{
'use strict';
const pending='Pripravuje sa';
const eventName='nexus-agent-card-open';
const connection={ready:'Pripojený',disconnected:'Nepripojený',unavailable:'Nedostupný',unknown:'Stav neznámy'};
const readinessStates={ready:'Pripravený',busy:'Pracuje',offline:'Offline',stale:'Zastarané',quota_exhausted:'Limit vyčerpaný',
  unknown:'Stav neznámy',unbound:'Bez overeného priradenia',unavailable:'Nedostupný'};
// Why the state is what it is, in words (codes of /agent-readiness); no_source: nothing reports this agent.
const reasons={authentication_unknown:'Prihlásenie účtu nie je overené.',connection_changed:'Pripojenie sa zmenilo, čaká sa na nové overenie.',
  identity_unverified:'Totožnosť agenta nie je overená.',not_measured:'Stav ešte nebol zmeraný.',stale:'Posledné meranie je zastarané.',
  availability_unknown:'Dostupnosť sa nepodarilo zistiť.',quota_exhausted:'Limit je vyčerpaný.',quota_unknown:'Limit sa nepodarilo zistiť.',
  quota_stale:'Údaj o limite je zastaraný.',no_source:'Základ o tomto agentovi neposiela stav pripojenia.'};
// A value the base does not confirm today (account, sign-in method, model, client version, node, project binding):
// said in a word, never guessed from an old sign-in attempt or from the catalogue of possible methods.
const unverified='Neoverené';
const windowNames={five_hour:'5 h',weekly:'7 dní',daily:'24 h',monthly:'Mesiac',credits:'Kredity'};
// How the effective model of a K9 account came about (K9 contract v4, point 8).
const origins={pinned:'pripnutý',default:'predvolený',adapter:'neznámy'};
const k9Operations=['model_preview','model_apply'];
// Longer than the 60 s the K9 console waits for the broker, so a late answer is still the broker's own.
const k9Wait=70000;
let hooks={};
let layer=null,opener=null,sequence=0,escape=null,nestedEscape=false;

function add(parent,tag,text){
  const node=document.createElement(tag);
  if(text!=null)node.textContent=text;
  parent.append(node);return node;
}
// A value keeps its own reading order inside the mirrored card ("90.00 EUR", "5 h" in RTL): it is
// isolated in <bdi>, while the cell itself still follows the direction of the page.
function isolated(parent,tag,text){const node=add(parent,tag);add(node,'bdi',text);return node;}
// A value from a data source is not translated; the placeholder for a missing source is.
function value(parent,text){
  if(text==null || text===''){const node=add(parent,'dd',pending);node.dataset.nxPending='';return node;}
  const node=isolated(parent,'dd',String(text));node.dataset.userContent='';return node;
}
function row(dl,label,text){const line=add(dl,'div');add(line,'dt',label);return value(line,text);}
function unconfirmed(dl,label){const node=local(dl,label,unverified);node.dataset.nxUnverified='';return node;}
function local(dl,label,text){const line=add(dl,'div');add(line,'dt',label);return isolated(line,'dd',text);}
function time(raw){
  if(typeof raw!=='string' || !/(Z|[+-]\d\d:\d\d)$/i.test(raw))return null;
  const date=new Date(raw);
  if(!Number.isFinite(date.getTime()))return null;
  return new Intl.DateTimeFormat(document.documentElement.lang||'sk',{day:'numeric',month:'numeric',year:'numeric',
    hour:'2-digit',minute:'2-digit',timeZoneName:'short'}).format(date);
}
function day(raw){
  if(typeof raw!=='string' || !/^\d{4}-\d\d-\d\d$/.test(raw))return null;
  const date=new Date(raw+'T00:00:00Z');
  if(!Number.isFinite(date.getTime()))return null;
  return new Intl.DateTimeFormat(document.documentElement.lang||'sk',{dateStyle:'medium',timeZone:'UTC'}).format(date);
}
function percent(raw){
  const n=typeof raw==='string' && raw.trim()!=='' ? Number(raw) : raw;
  if(typeof n!=='number' || !Number.isFinite(n) || n<0 || n>100)return null;
  return new Intl.NumberFormat(document.documentElement.lang||'sk',{style:'percent',maximumFractionDigits:2}).format(n/100);
}
function text(raw){return typeof raw==='string' && raw.trim() ? raw.trim() : null;}
async function read(path){
  if(typeof hooks.request!=='function')return null;
  try{return await hooks.request(path);}catch{return null;}
}

// checkVisibility() is missing in some browsers (Safari before 17.4): the same answer from layout and style.
function visible(node){
  if(typeof node.checkVisibility==='function')return node.checkVisibility();
  if(!node.getClientRects().length)return false;
  for(let up=node;up;up=up.parentElement){const style=getComputedStyle(up);if(style.visibility==='hidden' || style.contentVisibility==='hidden')return false;}
  return true;
}
// The control under focus is found again after a redraw by its section, kind and text.
function focusKey(card){
  const active=document.activeElement;
  if(!card.contains(active) || active.id==='nx-agent-card-title')return null;
  const section=active.closest('section');
  return [section ? [...card.querySelectorAll('section')].indexOf(section) : -1,active.tagName,active.className,active.name || '',active.textContent.trim(),active.type==='radio' ? active.value : ''];
}
function refocus(card,key){
  if(!key)return false;
  const sections=[...card.querySelectorAll('section')];
  const scope=key[0]>=0 && sections[key[0]] ? sections[key[0]] : card;
  const match=[...scope.querySelectorAll(key[1])].find(node=>node.className===key[2] && (node.name || '')===key[3] && node.textContent.trim()===key[4] &&
    (node.type==='radio' ? node.value : '')===key[5]);
  if(!match || match.disabled)return false;
  match.focus();return true;
}
let nextOpener=null;
function focusables(){
  if(!layer)return [];
  return [...layer.querySelectorAll('button, a[href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
    .filter(node=>!node.disabled && visible(node));
}
// Tab and Shift+Tab stay inside the card; from the heading (focused on opening) Shift+Tab goes to the last control.
function trapFocus(event){
  if(event.key!=='Tab')return;
  const nodes=focusables();
  if(!nodes.length){event.preventDefault();return;}
  const first=nodes[0],last=nodes.at(-1),active=document.activeElement;
  const inside=layer.contains(active) && nodes.includes(active);
  if(event.shiftKey && (!inside || active===first)){event.preventDefault();last.focus();}
  else if(!event.shiftKey && (!inside || active===last)){event.preventDefault();first.focus();}
}
function close(){
  if(!layer)return;
  sequence++;
  if(layer.open)layer.close();
  layer.remove();layer=null;loaded=null;edit=null;
  document.removeEventListener('keydown',escape,true);escape=null;
  const back=opener;opener=null;
  if(back?.isConnected && visible(back)){back.focus();return;}
  // The control that opened the card is gone: focus goes to the heading of the view under it.
  const fallback=document.querySelector('#content h1');
  if(fallback){if(!fallback.hasAttribute('tabindex'))fallback.tabIndex=-1;fallback.focus({preventScroll:true});}
}

// A manager is the provider key of an L0+ slot. Its readiness record is the one record with role "L0+"
// of that provider (a bound agent, or "manager-slot:<key>" while unbound). The card opens with the key or
// with the record id and always finds the same pair; with no or several such records it shows none,
// and it never takes another agent of the same provider in its place.
const slotPrefix='manager-slot:';
function identify(detail,state,readiness){
  // A concrete account is named only by its exact agents[].id (a string). A number or any other type is never
  // replaced by the provider or a name. Without agent_id the provider names the role of its L0+ slot, as before.
  const given=detail.agent_id;
  const raw=given==null ? (text(detail.provider) || '') : typeof given==='string' ? given.trim() : '';
  const slots=Array.isArray(state?.l0_providers) ? state.l0_providers : [];
  const agents=Array.isArray(readiness?.agents) ? readiness.agents.filter(a=>a && typeof a==='object') : [];
  const direct=raw && !raw.startsWith(slotPrefix) ? agents.find(a=>a.id===raw) || null : null;
  const manager=a=>a?.role==='L0+' && text(a.provider);
  const id=raw.startsWith(slotPrefix) ? raw.slice(slotPrefix.length) : manager(direct) ? direct.provider.trim() : raw;
  // An exact account that is not a manager is never taken for the slot (or the conversations) of a provider with the same key.
  const role=!direct || manager(direct);
  const slot=role ? slots.find(s=>s && s.provider_key===id) || null : null;
  let agent=direct;
  // Only a reference to the role (manager-slot:<key> or a bare provider key) takes the single L0+ record of that provider;
  // an exact account stays that account.
  if(slot && !direct){
    const records=agents.filter(a=>manager(a) && a.provider.trim()===id);
    agent=records.length===1 ? records[0] : null;
  }
  let recipient=null,threads=0;const work=[];
  for(const item of Array.isArray(state?.item) ? state.item : []){
    const hit=role ? (Array.isArray(item?.recipients) ? item.recipients : []).find(r=>r && r.provider_key===id) : null;
    if(hit){recipient=recipient || hit;threads++;if(Number.isSafeInteger(item.id) && text(item.name))work.push({id:item.id,name:item.name.trim()});}
  }
  const listed=Array.isArray(state?.item) && state.item.some(item=>Array.isArray(item?.recipients));
  const name=text(slot?.display_name) || text(agent?.name) || text(recipient?.display_name) || text(detail.name) || id || pending;
    // A count is shown only for an agent some source knows; for an unknown one it is not claimed.
  const known=Boolean(slot || agent || recipient);
  // An agent_id the current list of agents no longer holds (changed or removed) is shown as unavailable.
  const missing=given!=null && Array.isArray(readiness?.agents) && !known;
  return {id,slot,agent,name,threads:listed && known ? threads : null,work,missing};
}

// What the card edits, and how: the roster of L0+ managers is written here with the same attempt and
// POST /setup as Správa manažérov L0+ (setupAttempt in setup-flow.js); provider and model are changed
// in the existing manager settings; state and limits have no write path yet.
const ways={here:'Priamo v karte',settings:'V nastavení manažéra',reconnect:'V nastavení manažéra, novým pripojením účtu',
  pendingEdit:'Úprava sa pripravuje'};
let loaded=null,edit=null;
function freshEdit(id){return {id,add:false,attempt:null,notice:'',error:false,busy:false,model:freshModel()};}
// The model draft: the preview shown, the model chosen (kept on 409), the request bound to the shown difference,
// what the owner may do next after an unsure answer, and the line in the status.
function freshModel(){return {open:false,preview:null,choice:null,request:null,next:null,dead:false,denied:false,busy:false,note:'',error:false};}
function canAppend(who,setup){
  const roster=setup?.manager_providers;
  return Boolean(who.slot && Number.isInteger(setup?.revision) && Array.isArray(roster) && roster.length>0 && roster.length<3 &&
    !setup.manager_draft && !roster.includes(who.id) && typeof hooks.setupAttempt==='function' && typeof hooks.saveSetup==='function');
}
// A value the card itself words (local) is translated like a label; a value from a data source is not (R7 84026235, A10).
function setting(list,label,shown,way,local=false){
  const item=add(list,'li');add(item,'strong',label);
  if(shown!==undefined){
    const current=add(item,'span');current.className='nx-agent-card-value';
    if(shown==null || shown===''){current.textContent=pending;current.dataset.nxPending='';}
    else if(typeof shown==='object')modelInto(current,shown);
    else {add(current,'bdi',String(shown));if(!local)current.dataset.userContent='';}
  }
  const how=add(item,'span',ways[way]);how.className='nx-agent-card-way';
  if(way==='pendingEdit')how.dataset.nxEditPending='';
  return item;
}
// A link that would redraw the view under the card is not followed while a message is being written there.
function leave(redraws,go){
  if(redraws && typeof hooks.draftAtRisk==='function' && hooks.draftAtRisk()){
    edit.notice='Prechod by zahodil rozpísanú správu. Najprv ju odošli, potom použi tento preklik.';edit.error=true;
    repaint('.nx-agent-card-notice');return;
  }
  close();go();
}
async function save(who){
  const setup=loaded?.setup;
  if(!edit || edit.busy || !edit.add || !canAppend(who,setup))return;
  const roster=setup.manager_providers;
  edit.attempt=hooks.setupAttempt(edit.attempt,setup.revision,'managers',roster.length+1,who.id,roster);
  edit.busy=true;edit.error=false;edit.notice='Ukladá sa…';
  repaint('.nx-agent-card-notice');
  const run=sequence,mine=edit;
  try{
    const next=await hooks.saveSetup(mine.attempt);
    if(run!==sequence || !layer || edit!==mine)return;
    if(next && typeof next==='object'){loaded.setup=next;hooks.adoptSetup?.(next);}
    mine.attempt=null;mine.add=false;mine.notice='Uložené. Zostava manažérov L0+ sa zmenila.';
  }catch(error){
    if(run!==sequence || !layer || edit!==mine)return;
    mine.error=true;
    if(error?.status===409){
      mine.attempt=null;
      mine.notice='Nastavenie sa medzitým zmenilo. Skontroluj stav a ulož znova.';
      const latest=await read('/setup');
      if(run!==sequence || !layer || edit!==mine)return;
      if(latest){loaded.setup=latest;hooks.adoptSetup?.(latest);}
    }else mine.notice='Zmenu sa nepodarilo uložiť. Voľba ostala v karte, ulož ju znova.';
  }finally{mine.busy=false;}
  repaint('.nx-agent-card-notice');
}
// Buzz part 3: the model of one API-key account (K9 contract v4, points 5 to 8; card design v3).
// The same call as the wizard: POST /api-key-account with the owner's key and no cache. The answer is {status, body};
// a lost answer (network error or no answer in time) throws, and the card then says it does not know the outcome.
async function k9(data){
  const stop=new AbortController(),timer=setTimeout(()=>stop.abort(),k9Wait);
  try{
    const response=await fetch('/api-key-account',{method:'POST',cache:'no-store',signal:stop.signal,
      headers:{'X-Nexus-Key':typeof token!=='undefined' ? token : '','Content-Type':'application/json'},body:JSON.stringify(data)});
    const body=await response.json().catch(()=>null);
    return {status:response.status,body:body && typeof body==='object' && !Array.isArray(body) ? body : {}};
  }finally{clearTimeout(timer);}
}
// The K9 account of an agent is the one item of the K9 list whose target.connection_id equals the agent's
// connection_id exactly (contract v4 with addendum D1). The target of a change (agent_id, connection_id, generation of
// the connection) is that item's "target" as it is, never a name, a provider or the item's own "generation" (that is
// the generation of the account). An item with target null or without target, no item, or more than one, is no account.
function k9Account(who){
  const list=loaded?.k9;
  const connection=typeof who.agent?.connection_id==='string' ? who.agent.connection_id : '';
  if(!connection || !Array.isArray(list?.accounts))return null;
  const hits=list.accounts.filter(item=>item && typeof item==='object' && item.target && typeof item.target==='object' &&
    item.target.connection_id===connection);
  const account=hits.length===1 ? hits[0] : null;
  return account && Number.isSafeInteger(account.target.agent_id) && Number.isSafeInteger(account.target.generation) ?
    account : null;
}
// The change is offered only while the K9 list names both operations (point 6) and the account is known.
function modelChangeable(who){
  const operations=loaded?.k9?.operations;
  return Boolean(k9Account(who) && Array.isArray(operations) && k9Operations.every(name=>operations.includes(name)) &&
    !edit?.model.denied);
}
// The model in parts: its id comes from the data source and stays as it is; the card's own words are translated.
function modelParts(account){
  const effective=account?.effective_model;
  if(!effective || typeof effective!=='object')return null;
  const id=text(effective.id);
  if(!id)return effective.origin==='adapter' ? {id:null,how:'Neznámy'} : null;
  return {id,how:effective.listed===false ? 'vyradený' : origins[effective.origin] || null};
}
function modelWords(account){
  const parts=modelParts(account);
  if(!parts)return null;
  return parts.id ? (parts.how ? parts.id+' · '+parts.how : parts.id) : parts.how;
}
// Draws the model into a value cell: the id isolated as data, the word after it translatable (R7 84026235, A10).
function modelInto(cell,parts){
  cell.replaceChildren();
  if(parts.id){const id=add(cell,'bdi',parts.id);id.dataset.userContent='';}
  if(parts.id && parts.how)cell.append(' · ');
  if(parts.how)add(cell,'span',parts.how);
  return cell;
}
// A model of the preview by its id: the label K9 gives it, or the id itself.
function modelLabel(preview,id){
  if(id==null)return 'Predvolený, nepripnutý';
  const item=(Array.isArray(preview?.models) ? preview.models : []).find(entry=>entry?.id===id);
  return text(item?.label) || String(id);
}
function target(account){return {agent_id:account.agent_id,connection_id:account.connection_id,generation:account.generation};}
// A preview that shows a difference binds a new request_id to exactly it: the target, the revision and the model K9
// returned in "changes". Approval sends that model, never the value of the form.
function adoptPreview(draft,body,model){
  draft.preview=body;
  const change=Array.isArray(body.changes) ? body.changes.find(entry=>entry?.field==='model') : null;
  draft.request=model && change && change.to===model && Number.isSafeInteger(body.revision) ?
    {id:crypto.randomUUID(),model:change.to,from:change.from ?? null,revision:body.revision,target:target(body.target || {})} : null;
}
// What the card says and does after an answer of K9. It never sends model_apply by itself: every further write is a
// click of the owner, with the same request_id.
const k9Words={
  stale_target:'Účet už nie je pripojený. Zmena sa neuložila.',
  busy:'Účet sa práve overuje. Zmena sa neuložila, skús ju o chvíľu znova.',
  request_mismatch:'Táto požiadavka sa už použila s iným obsahom. Zmena sa neuložila, navrhni ju znova.',
  no_change:'Tento model je už nastavený. Nič sa nemení.',
  model_unsupported:'Tento model účet nepodporuje. Zmena sa neuložila.',
  unsupported_method:'Zoznam modelov tohto spôsobu prístupu je porušený. Zmena modelu teraz nie je možná.',
  invalid_request:'Požiadavku sa nepodarilo spracovať. Zmena sa neuložila.'};
async function modelAnswer(who,answer,kind){
  const draft=edit.model;
  if(answer==null){
    if(kind==='preview'){draft.note='Náhľad sa nepodarilo načítať. Skús „Navrhnúť zmenu“ znova.';draft.error=true;return;}
    draft.next='unknown';draft.note='Nevieme, či sa zmena uložila. Over výsledok.';draft.error=true;return;
  }
  const {status,body}=answer;
  if(status===403){
    // Without the right to the account nothing of it stays on the screen: no difference, no current value, no draft.
    edit.model={...freshModel(),denied:true,note:'Na tento účet už nemáš oprávnenie. Zmena sa neuložila.',error:true};
    loaded.k9=null;return;
  }
  if(status===200 && kind==='preview'){adoptPreview(draft,body,draft.choice);draft.note='';draft.error=false;return;}
  if(status===200 && kind==='result' && body.state==='unknown'){
    draft.next='resend';draft.note='Zmena sa zatiaľ neuložila. Môžeš ju odoslať znova, tou istou požiadavkou.';draft.error=false;return;
  }
  if(status===200 && body.record && typeof body.record==='object'){
    const done=Array.isArray(body.changes) ? body.changes.find(entry=>entry?.field==='model') : null;
    const shown=done ? modelLabel(draft.preview,done.to) : null;
    edit.model={...freshModel(),note:shown ? 'Uložené. Model je teraz '+shown+'.' : 'Uložené.'};
    // The account is read again, so the card shows what K9 holds now.
    try{const again=await k9({action:'list'});loaded.k9=again.status===200 ? again.body : null;}catch{loaded.k9=null;}
    return;
  }
  const code=typeof body.error==='string' ? body.error : '';
  draft.next=code==='busy' ? 'retry' : null;
  if(code==='stale_revision'){
    // The concept stays; the difference is shown again against the current state, with a new request.
    draft.request=null;draft.note='Medzitým sa nastavenie zmenilo. Skontroluj nový rozdiel.';draft.error=true;
    const selectable=Array.isArray(body.selectable) ? body.selectable : [];
    if(draft.choice && selectable.includes(draft.choice))return 'repreview';
    draft.preview={...draft.preview,record:body.record,revision:body.revision,models:body.models,selectable,changes:[]};
    return;
  }
  if(code==='stale_target'){
    // The account is read again (no write follows by itself): the card offers a change only for an item of the new list.
    draft.dead=true;draft.request=null;
    try{const again=await k9({action:'list'});loaded.k9=again.status===200 ? again.body : null;}catch{loaded.k9=null;}
  }
  if(code==='request_mismatch')draft.request=null;
  draft.note=k9Words[code] || 'Zmenu sa nepodarilo uložiť. Nič sa neopakuje.';
  draft.error=code!=='no_change';
}
const modelNote='.nx-agent-card-model-note';
async function modelStep(who,kind,model){
  const draft=edit.model,account=k9Account(who);
  if(draft.busy || !account)return;
  let data;
  if(kind==='preview'){
    draft.choice=model ?? draft.choice;draft.request=null;draft.next=null;
    data={action:'model_preview',...target(account.target)};
    if(model)data.model=model;
  }else if(kind==='result')data={action:'result',request_id:draft.request?.id};
  else {
    if(!draft.request || draft.dead)return;
    data={action:'model_apply',...draft.request.target,expected_revision:draft.request.revision,model:draft.request.model,
      request_id:draft.request.id};
  }
  draft.busy=true;repaint(kind==='preview' ? null : modelNote);
  const run=sequence,mine=edit;
  let answer=null;
  try{answer=await k9(data);}catch{answer=null;}
  if(run!==sequence || !layer || edit!==mine || edit.model!==draft)return;
  draft.busy=false;
  const then=await modelAnswer(who,answer,kind);
  if(run!==sequence || !layer || edit!==mine)return;
  if(then==='repreview' && edit.model===draft){
    // A new preview against the current state; its answer, not the old one, decides what can be approved.
    draft.busy=true;repaint(modelNote);
    let fresh=null;
    try{fresh=await k9({action:'model_preview',...target((k9Account(who) || account).target),model:draft.choice});}catch{fresh=null;}
    if(run!==sequence || !layer || edit!==mine || edit.model!==draft)return;
    draft.busy=false;
    if(fresh?.status===200){adoptPreview(draft,fresh.body,draft.choice);draft.note='Medzitým sa nastavenie zmenilo. Skontroluj nový rozdiel.';draft.error=true;}
    else await modelAnswer(who,fresh,'preview');
  }
  repaint(kind==='preview' && !edit.model.error ? (edit.model.request ? '.nx-agent-card-model-approve' : null) : modelNote);
}
function modelCancel(){
  // Not while a request runs: its answer is the only word on whether the change was written.
  if(!edit?.model.open || edit.model.busy)return;
  edit.model={...freshModel()};
  repaint('.nx-agent-card-model-open');
}
// The model part of the settings: the effective model, the button that opens the preview, the models K9 offers
// (only the selectable ones can be chosen), the difference "Teraz" / "Po zmene" and the steps of the owner.
function modelDraft(item,who){
  const draft=edit.model,account=k9Account(who);
  const box=add(item,'div');box.className='nx-agent-card-model';
  const toggle=add(box,'button','Navrhnúť zmenu');toggle.type='button';toggle.className='nx-agent-card-model-open';
  toggle.setAttribute('aria-expanded',String(draft.open));toggle.setAttribute('aria-controls','nx-agent-card-model-draft');
  toggle.onclick=()=>{
    if(draft.open){modelCancel();return;}
    draft.open=true;void modelStep(who,'preview',null);
  };
  if(draft.open){
    const panel=add(box,'div');panel.id='nx-agent-card-model-draft';
    const preview=draft.preview;
    const models=Array.isArray(preview?.models) ? preview.models.filter(entry=>entry && typeof entry.id==='string') : [];
    const selectable=Array.isArray(preview?.selectable) ? preview.selectable : [];
    if(preview && preview.model_change===false && !draft.request)add(panel,'p','Model tohto účtu sa teraz meniť nedá.');
    if(models.length){
      const group=add(panel,'div');group.setAttribute('role','radiogroup');group.setAttribute('aria-label','Model');
      for(const entry of models){
        const choice=add(group,'label');choice.className='nx-agent-card-choice';
        const radio=add(choice,'input');radio.type='radio';radio.name='nx_agent_card_model';radio.value=entry.id;
        radio.checked=draft.choice===entry.id;
        // Only a selectable model can be chosen; the others (the effective one among them) are shown read-only.
        // A choice made while a request runs is ignored (modelStep) and the redraw shows the draft again.
        radio.disabled=draft.dead || Boolean(draft.next) || !selectable.includes(entry.id);
        add(choice,'bdi',text(entry.label) || entry.id);
        radio.onchange=()=>{if(radio.checked)void modelStep(who,'preview',entry.id);};
      }
    }
    if(draft.request){
      const dl=add(panel,'dl');dl.className='nx-agent-card-model-diff';
      local(dl,'Teraz',modelLabel(preview,draft.request.from));
      local(dl,'Po zmene',modelLabel(preview,draft.request.model));
    }
    const steps=add(panel,'div');steps.className='nx-agent-card-actions';
    const step=(label,cls,go)=>{const b=add(steps,'button',label);b.type='button';b.className=cls;b.disabled=draft.busy;b.onclick=go;return b;};
    if(draft.next==='unknown')step('Overiť výsledok','nx-agent-card-model-result',()=>{void modelStep(who,'result');});
    else if(draft.next==='resend')step('Odoslať znova','nx-agent-card-model-approve',()=>{void modelStep(who,'apply');});
    else if(draft.next==='retry')step('Skúsiť znova','nx-agent-card-model-approve',()=>{void modelStep(who,'apply');});
    else if(draft.request && !draft.dead)step('Schváliť zmenu','nx-agent-card-model-approve',()=>{void modelStep(who,'apply');});
    step('Zrušiť','nx-agent-card-model-cancel',modelCancel);
  }
  if(account && (account.model_stale===true || account.model_unconfirmed===true)){
    // The owner confirms the effective model either by verifying the account in the wizard or by choosing it here.
    const confirmed=account.model_unconfirmed===true ? 'nepotvrdený' : account.confirmed_model==='' ? 'neznámy' :
      String(account.confirmed_model);
    add(box,'p','Potvrdený model: '+confirmed+'. Účinný model: '+(modelWords(account) || unverified)+
      '. Potvrď ho overením účtu v sprievodcovi alebo vyber model tu.');
  }
  const note=add(box,'div',draft.note);note.className='nx-agent-card-model-note';note.tabIndex=-1;
  note.setAttribute('role',draft.error ? 'alert' : 'status');
  if(draft.error)note.dataset.error='';
}
function repaint(focus){
  if(!layer || !loaded)return;
  const card=layer.querySelector('.nx-agent-card');
  const kept=focusKey(card);
  const heading=paint(card);
  const target=focus && card.querySelector(focus);
  if(target){target.focus();return;}
  if(!refocus(card,kept))heading.focus();
}

function paint(card){
  const {detail,state,setup,readiness,calendar}=loaded;
  const who=identify(detail,state,readiness);
  if(!edit || edit.id!==who.id)edit=freshEdit(who.id);
  card.replaceChildren();
  // The head (name, role, "Zavrieť") stays in place; only the body scrolls when it has to.
  const head=add(card,'div');head.className='nx-agent-card-head';
  const titles=add(head,'div');titles.className='nx-agent-card-titles';
  const heading=add(titles,'h2');heading.id='nx-agent-card-title';heading.tabIndex=-1;
  const name=add(heading,'span',who.name);name.className='rd-kristal';
  if(who.name!==pending)name.dataset.userContent='';
  const role=add(titles,'p');role.className='nx-agent-card-role';
  if(who.slot)role.textContent='Manažér L0+';
  else if(text(who.agent?.role)){role.textContent=who.agent.role.trim();role.dataset.userContent='';}
  else {role.textContent=pending;role.dataset.nxPending='';}
  if(who.missing)add(titles,'p','Tento agent už nie je v zozname agentov. Karta je nedostupná.');
  const shut=add(head,'button','Zavrieť');shut.type='button';shut.className='nx-agent-card-close';
  window.NexusMenu?.decorateClose?.(shut);
  shut.onclick=close;
  const body=add(card,'div');body.className='nx-agent-card-body';

  const status=add(body,'section');add(status,'h3','Stav pripojenia');
  const statusList=add(status,'dl');
  const setupState=who.slot && setup?.provider_states && typeof setup.provider_states==='object' ? setup.provider_states[who.id] : undefined;
  let connected=null;
  if(Object.hasOwn(connection,setupState ?? ''))connected=connection[setupState];
  else if(who.agent && Object.hasOwn(readinessStates,who.agent.state ?? ''))connected=readinessStates[who.agent.state];
  // The state is always said in words: without a source it is "Stav neznámy" with the reason, never an empty cell.
  local(statusList,'Pripojenie',connected || connection.unknown);
  const why=connected ? (Object.hasOwn(reasons,who.agent?.reason ?? '') ? reasons[who.agent.reason] : null) : reasons.no_source;
  if(why)local(statusList,'Dôvod',why);
  if(who.agent)local(statusList,'Možno mu zadať prácu',who.agent.eligible===true ? 'Áno' : 'Nie');
  row(statusList,'Posledná kontrola',time(who.agent?.observed_at));
  row(statusList,'Posledné prevzatie',time(who.agent?.last_agent_ack_at));
  row(statusList,'Posledná odpoveď',time(who.agent?.last_agent_reply_at));

  const info=add(body,'section');add(info,'h3','Informácie');
  const infoList=add(info,'dl');
  const provider=text(who.agent?.provider) || text(detail.provider) || (who.slot ? who.id : null);
  row(infoList,'Identifikátor',who.id || null);
  row(infoList,'Rozhovory s agentom',who.threads==null ? null : who.threads);
  const account=add(body,'section');add(account,'h3','Poskytovateľ a účet');
  const accountList=add(account,'dl');
  row(accountList,'Poskytovateľ',provider);
  unconfirmed(accountList,'Spôsob prihlásenia');
  const modelShown=modelParts(k9Account(who));
  if(modelShown)modelInto(local(accountList,'Model',''),modelShown);else unconfirmed(accountList,'Model');
  unconfirmed(accountList,'Verzia nástroja');
  // The account is shown by a label only once the base confirms it; never an address, a key or a path.
  unconfirmed(accountList,'Účet');
  row(infoList,'Zariadenie',text(who.agent?.device));
  unconfirmed(infoList,'Uzol');
  unconfirmed(infoList,'Projekt a vlákno');

  // The agent's conversations and tasks: each opens the record (the view under the card is then redrawn).
  const jobs=add(body,'section');jobs.className='nx-agent-card-work';add(jobs,'h3','Rozhovory a úlohy agenta');
  if(who.threads==null){const p=add(jobs,'p',pending);p.dataset.nxPending='';}
  else if(!who.work.length)add(jobs,'p','Zatiaľ žiadne.');
  else {
    const items=add(jobs,'ul');
    for(const job of who.work.slice(0,12)){
      const item=add(items,'li');
      if(typeof hooks.openThread==='function'){
        const go=add(item,'button');go.type='button';add(go,'bdi',job.name);go.dataset.userContent='';
        go.onclick=()=>leave(true,()=>hooks.openThread(job.id));
      }else add(item,'bdi',job.name).dataset.userContent='';
    }
    // One sentence with its number, translated as a whole template (console-locale.js).
    if(who.work.length>12)add(jobs,'p','a ďalšie ('+(who.work.length-12)+')');
  }

  const manager=Boolean(who.slot);
  const settings=add(body,'section');settings.className='nx-agent-card-settings';add(settings,'h3',manager ? 'Nastavenia manažéra' : 'Nastavenia');
  const list=add(settings,'ul');
  setting(list,'Poskytovateľ',provider,manager ? 'settings' : 'pendingEdit');
  // The model of an API-key account comes from K9 (k9Account); for any other agent no read source names it, so it
  // is not shown.
  const changeModel=modelChangeable(who);
  const modelItem=setting(list,'Model',modelParts(k9Account(who)),changeModel ? 'here' : manager ? 'reconnect' : 'pendingEdit');
  if(changeModel)modelDraft(modelItem,who);
  else if(edit.model.note){
    const note=add(modelItem,'div',edit.model.note);note.className='nx-agent-card-model-note';note.tabIndex=-1;
    note.setAttribute('role',edit.model.error ? 'alert' : 'status');
    if(edit.model.error)note.dataset.error='';
  }
  const appendable=canAppend(who,setup);
  if(manager){
    const roster=Array.isArray(setup?.manager_providers) ? setup.manager_providers : null;
    const item=setting(list,'Zostava manažérov L0+',roster ? (roster.includes(who.id) ? 'V zostave' : 'Mimo zostavy') : null,appendable ? 'here' : 'settings',true);
    if(appendable){
      const choice=add(item,'label');choice.className='nx-agent-card-choice';
      const box=add(choice,'input');box.type='checkbox';box.name='nx_agent_card_roster';box.checked=edit.add;box.disabled=edit.busy;
      add(choice,'span','Zaradiť do zostavy manažérov');
      box.onchange=()=>{edit.add=box.checked;edit.notice='';edit.error=false;
        const saveButton=card.querySelector('.nx-agent-card-save');if(saveButton)saveButton.disabled=!edit.add || edit.busy;
        const notice=card.querySelector('.nx-agent-card-notice');if(notice)notice.textContent='';};
    }
  }
  setting(list,'Stav',undefined,'pendingEdit');
  setting(list,'Limity',undefined,'pendingEdit');
  const actions=add(settings,'div');actions.className='nx-agent-card-actions';
  if(appendable){
    const store=add(actions,'button','Uložiť zmeny');store.type='button';store.className='nx-agent-card-save';
    store.disabled=!edit.add || edit.busy;store.onclick=()=>{void save(who);};
  }
  const threadId=Number(detail.thread);
  const thread=Number.isSafeInteger(threadId) && (state?.item || []).some(item=>item?.id===threadId) ? threadId : null;
  if(manager && typeof hooks.openSettings==='function'){
    const open=add(actions,'button','Otvoriť nastavenie manažéra');open.type='button';
    open.onclick=()=>{const key=who.id;leave(!(typeof hooks.settingsHere==='function' && hooks.settingsHere()),()=>hooks.openSettings(key));};
  }
  if(thread!=null && typeof hooks.openThread==='function'){
    const open=add(actions,'button','Otvoriť rozhovor');open.type='button';
    open.onclick=()=>leave(true,()=>hooks.openThread(thread));
  }
  if(!actions.childElementCount){const p=add(actions,'p',pending);p.dataset.nxPending='';}
  const notice=add(settings,'div',edit.notice);notice.className='nx-agent-card-notice';notice.tabIndex=-1;
  notice.setAttribute('role',edit.error ? 'alert' : 'status');
  if(edit.error)notice.dataset.error='';
  const source=add(settings,'div');source.className='nx-agent-card-source';
  const writes=[];
  if(appendable || edit.notice)writes.push('Karta mení len zostavu manažérov L0+: rovnaká požiadavka POST /setup s revíziou a request_id ako v Správe manažérov L0+. Nič neodíde pred stlačením „Uložiť zmeny“.');
  if(changeModel)writes.push('Model tohto účtu mení karta cez K9: náhľad nič nezapisuje, zmena s revíziou a request_id odíde až po stlačení „Schváliť zmenu“.');
  if(!writes.length)writes.push('Karta sama nič nemení. Poskytovateľa a model meníš v nastavení manažéra; stav a limity sa zatiaľ meniť nedajú.');
  for(const line of writes)add(source,'p',line);
  add(source,'p',loaded.k9 ? 'Zdroj údajov: /setup, /agent-readiness, /subscription-calendar, stav pracoviska (/state) a účty K9 (/api-key-account).' :
    'Zdroj údajov: /setup, /agent-readiness, /subscription-calendar a stav pracoviska (/state).');

  const limits=add(body,'section');add(limits,'h3','Limity a ich obnova');
  const windows=Array.isArray(who.agent?.limits) ? who.agent.limits : [];
  if(!windows.length){const p=add(limits,'p',pending);p.dataset.nxPending='';}
  for(const limit of windows){
    const group=add(limits,'div');group.className='nx-agent-card-window';
    const label=add(group,'strong'),shown=add(label,'bdi');
    if(Object.hasOwn(windowNames,limit?.window ?? ''))shown.textContent=windowNames[limit.window];
    else {shown.textContent=text(limit?.window) || pending;if(text(limit?.window))label.dataset.userContent='';}
    const dl=add(group,'dl');
    row(dl,'Využitie',percent(limit?.used_percent));
    if(limit?.remaining!=null)row(dl,'Zostatok',limit.remaining);
    row(dl,'Obnovenie limitu',time(limit?.reset_at));
    // When the value was measured and by what: one line, so the usual card still fits without scrolling.
    const measured=[time(limit?.observed_at),text(limit?.source)].filter(Boolean).join(' · ');
    row(dl,'Údaj z',measured || null);
    if(limit?.freshness==='stale')local(dl,'Čerstvosť','Zastaraný údaj');
  }

  const plans=add(body,'section');add(plans,'h3','Predplatné');
  const own=(Array.isArray(calendar?.plans) ? calendar.plans : []).filter(plan=>{
    if(!plan)return false;
    // A plan assigned to named agents belongs only to them; the provider decides only for a plan without names.
    if(Array.isArray(plan.agents) && plan.agents.length)return plan.agents.some(a=>a?.key===who.id);
    return Boolean(who.slot) && plan.provider===who.id;
  });
  if(!own.length){const p=add(plans,'p',pending);p.dataset.nxPending='';}
  for(const plan of own){
    const dl=add(plans,'dl');dl.className='nx-agent-card-plan';
    row(dl,'Plán',text(plan.plan));
    local(dl,'Overenie plánu',plan.plan_verified===true ? 'Overený' : plan.manual===true ? 'Zadaný ručne' : unverified);
    // The date says only whether the due term has passed. The payment is said only as in order or overdue,
    // and only from a value that states it; no amount, no card, no date of the charge.
    const iso=/^\d{4}-\d\d-\d\d$/,today=text(calendar?.today);
    if(iso.test(plan.due ?? '') && iso.test(today ?? ''))local(dl,'Termín splatnosti',plan.due>=today ? 'Ešte neuplynul' : 'Uplynul');
    else row(dl,'Termín splatnosti',null);
    const paid={ok:'V poriadku',paid:'V poriadku',overdue:'Po splatnosti'}[plan.payment_status];
    if(paid)local(dl,'Platba',paid);else unconfirmed(dl,'Platba');
  }
  return heading;
}

async function open(detail){
  if(!detail || typeof detail!=='object')detail={};
  const first=!layer;
  if(first){
    const active=document.activeElement instanceof HTMLElement && document.activeElement!==document.body ? document.activeElement : null;
    opener=nextOpener?.isConnected ? nextOpener : active;nextOpener=null;
    // A native modal dialog named after the agent: the page under it is inert in every browser.
    layer=document.createElement('dialog');layer.className='nx-agent-card-layer';
    layer.setAttribute('aria-labelledby','nx-agent-card-title');
    // Escape reaches the dialog as "cancel" only when nothing inside took it; an Escape that a nested description
    // let through closes nothing. A dialog the browser closed on its own is still cleaned up.
    layer.addEventListener('cancel',event=>{event.preventDefault();if(nestedEscape){nestedEscape=false;return;}close();});
    layer.addEventListener('close',event=>{if(event.target===layer && !layer.open)close();});
    const card=add(layer,'section');card.className='nx-agent-card';
    // An open model draft takes the first Escape: it closes without a write and focus returns to "Navrhnúť zmenu"
    // (the button is aria-expanded, so the handler below leaves this Escape to the card).
    card.addEventListener('keydown',event=>{
      if(event.key==='Escape' && !event.isComposing && edit?.model.open){event.preventDefault();modelCancel();}
    });
    layer.addEventListener('keydown',trapFocus);
    layer.addEventListener('click',event=>{if(event.target===layer)close();});
    // A description, menu or disclosure open inside the card takes the first Escape itself, as in the header; the card
    // closes on the next one. The dialog's own close on Escape stays off in both cases, so it never closes twice.
    escape=event=>{
      if(event.key!=='Escape' || !layer || event.isComposing)return;
      // Left untouched, so the nested element (for example the catalogue strip of addressees) can take it.
      nestedEscape=Boolean(layer.querySelector(':popover-open, [aria-expanded="true"], details[open]'));
      if(nestedEscape)return;
      event.preventDefault();event.stopPropagation();close();
    };
    document.addEventListener('keydown',escape,true);
    document.body.append(layer);
    layer.showModal();
  }
  const card=layer.querySelector('.nx-agent-card');
  const run=++sequence;
  const state=typeof hooks.state==='function' ? hooks.state() : null;
  card.setAttribute('aria-busy','true');
  loaded={detail,state,setup:null,readiness:null,calendar:null,k9:null};
  paint(card).focus();
  const [setup,readiness,calendar]=await Promise.all(['/setup','/agent-readiness','/subscription-calendar'].map(read));
  if(run!==sequence || !layer)return;
  // The K9 list is read only for an agent that names its connection: it is the source of the model of an API-key
  // account and of its change. Any other answer than 200 leaves the model as it is today.
  let k9list=null;
  const connection=identify(detail,state,readiness).agent?.connection_id;
  if(typeof connection==='string' && connection){
    try{const answer=await k9({action:'list'});k9list=answer.status===200 ? answer.body : null;}catch{k9list=null;}
    if(run!==sequence || !layer)return;
  }
  const kept=focusKey(card);
  loaded={detail,state:typeof hooks.state==='function' ? hooks.state() : state,setup,readiness,calendar,k9:k9list};
  const heading=paint(card);
  card.removeAttribute('aria-busy');
  if(!refocus(card,kept))heading.focus();
}

document.addEventListener(eventName,event=>{void open(event.detail);});
window.NexusAgentCard={
  connect(next){hooks={...next};},
  // A control that opens the card of one agent; the content under it stays as it is.
  link(parent,label,detail){
    const node=add(parent,'button',label);node.type='button';node.className='nx-agent-card-open';
    node.setAttribute('aria-haspopup','dialog');
    node.addEventListener('click',()=>{nextOpener=node;document.dispatchEvent(new CustomEvent(eventName,{detail}));});
    return node;
  },
  close
};
})();
