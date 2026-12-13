// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const pane = document.querySelector('#content'), statusBox = document.querySelector('#status');
// A fragment that starts with "/" is a menu address (#/nexus/...); any other fragment carries
// an access ticket or session and is removed from the address bar at once. The first route is
// read from the address only once the data are loaded (openWorkspace), so an address opened
// meanwhile with Back or Forward is kept.
const fragment=location.hash.slice(1);
const menuFragment=fragment.startsWith('/') ? fragment : '';
const credential=menuFragment ? '' : fragment;
let token=sessionStorage.getItem('access') || '';
const antigravityPendingKey='nx-antigravity-pending';
const antigravityLoginRequestsKey='nx-antigravity-login-requests';
function clearAntigravityPending(){
  try{sessionStorage.removeItem(antigravityPendingKey);}catch{}
}
function clearAntigravityRecovery(){
  clearAntigravityPending();
  try{sessionStorage.removeItem(antigravityLoginRequestsKey);}catch{}
}
const resumeThread=credential ? null : history.state?.managerThread;
history.replaceState(null, '', '/'+(menuFragment ? '#'+menuFragment : ''));
let db,agentProjection=null;
// Element.checkVisibility() is missing in older browsers (Safari before 17.4); a rendered element has client rects.
function rendered(node){return node.getClientRects().length>0;}
// For an action that must not run from a control the user cannot see (sign out): the native check where it
// exists; otherwise rendered and under no ancestor that hides its content (content-visibility: hidden), for
// which a browser may still compute geometry on request.
function shownToUser(node){
  if(typeof node.checkVisibility==='function')return node.checkVisibility();
  if(!rendered(node))return false;
  for(let up=node.parentElement;up;up=up.parentElement)if(getComputedStyle(up).contentVisibility==='hidden')return false;
  return true;
}
// Keep the newest answer for each source, including a failed readiness read.
let stateAsked=0,stateTaken=0,projectionTaken=0;
async function refreshState({opening=false}={}){
  const turn=++stateAsked,session=token;
  // Readiness supplies the organisation menu, not permission to enter the workspace.
  // Read both in parallel. Only the initial chat can render before readiness.
  const state=request('/state');
  const projection=request('/agent-readiness').then(result=>result?.agents,()=>null);
  const [next]=await Promise.allSettled([state]);
  const chat=opening && !location.hash.startsWith('#/') && next.status==='fulfilled' &&
    turn>stateTaken && next.value.item?.some(item=>item.id===(resumeThread ?? next.value.first) && item.kind==='chat');
  function accept(agents){
    if(session!==token || turn<=projectionTaken)return;
    projectionTaken=turn;
    agentProjection=Array.isArray(agents) ?
      agents.filter(agent=>typeof agent?.id==='string' && agent.id.trim() && typeof agent.name==='string') : null;
    if(chat && route?.l2==='organizacia')paintMenu();
  }
  if(chat)void projection.then(accept);else accept(await projection);
  if(next.status==='fulfilled' && turn>stateTaken){stateTaken=turn;db=next.value;}
  if(route?.l2==='organizacia')paintMenu();
  if(next.status==='rejected')throw next.reason;
  return turn===stateTaken;
}
function add(parent, tag, value='') {
  const node=document.createElement(tag); node.textContent=value; parent.append(node); return node;
}
function addStudioHeading(parent,tag,text) {
  const heading=add(parent,tag);heading.classList.add('rd-agenda-heading');
  add(heading,'span',text).className='rd-kristal';
  return heading;
}
function button(parent, text, action) {
  const node=add(parent,'button',text); node.type='button'; node.onclick=action; return node;
}
function field(form, label, name, options) {
  const wrapper=add(form,'label');
  add(wrapper,'span',label).className='nx-field-label';
  const node=add(wrapper,options?'select':name==='detail'||name==='body'?'textarea':'input');
  node.name=name;
  if(options) for(const [value,text] of options){const option=add(node,'option',text);option.value=value; if(value && (name==='parent'||name==='target'))option.dataset.userContent='';}
  return node;
}
async function ownerAccessError(response) {
  const reason=(await response.json().catch(()=>null))?.error;
  let message='Nexus tento úkon nepovolil. Over si oprávnenie u správcu Nexusu.';
  if(reason==='personal_owner_required')message='Nexus neoveril prístup vlastníka. Pri výzve sa prihlás v tejto karte.';
  if(reason==='risk_consent_required')message='V tejto karte si prečítaj upozornenie pred vstupom a vyber jednu možnosť.';
  return Object.assign(Error(message),{status:403,code:reason});
}

// teamRead (R7 R6c): only the team_targets status read gets the network mark, the 503 status and Retry-After;
// every other caller sees the errors exactly as before.
async function request(path,data,{signal,teamRead=false}={}) {
  const route=path.split("?")[0];
  const response=await fetch(path,{method:data?'POST':'GET',headers:{'X-Nexus-Key':token,'Content-Type':'application/json'},
    body:data?JSON.stringify(data):undefined,signal,cache:route==='/bot-connect'?'no-store':'default'}).catch(error=>{
    if(teamRead && error instanceof TypeError && !signal?.aborted)error.teamReadNetworkFailure=true;
    throw error;
  });
  // Only an explicitly cancellable status read consumes the server's admission pause.
  const retryAfter=()=>{
    const raw=response.headers.get('Retry-After');
    if(!raw)return 0;
    if(/^\d+$/.test(raw))return Number(raw)*1000;
    const date=Date.parse(raw);
    return Number.isFinite(date)?Math.max(0,date-Date.now()):0;
  };
  if(response.status===502 && response.headers.get('X-Nexus-Reconnect')==='1'
      && location.hostname==='127.0.0.1'){
    if(!document.getElementById('nx-reconnect')){
      const notice=document.createElement('p');
      notice.id='nx-reconnect';
      notice.setAttribute('role','alert');
      const link=add(notice,'a','Obnoviť stav');
      link.href='/_nexus/reconnect';
      link.target='_blank';
      link.rel='noopener';
      statusBox.before(notice);
    }
    throw Error('Spojenie sa prerušilo. Skontroluj pripojenie a skús znova.');
  }
  const repositoryRequest=path.split('?')[0]==='/project-repository';
  if(repositoryRequest && !response.ok && response.status!==403){
    const body=await response.json().catch(()=>({}));
    throw Object.assign(Error('Operácia s repozitárom sa nedokončila.'),{status:response.status,code:body?.error});
  }
  if(path==='/vector-documents' && response.status===422){
    const why=(await response.json()).error;
    throw Error(why==='section_too_long'?'Text prekračuje 128 tokenov. Prilož kratší úsek.':'Skontroluj projekt, dokument a kódovanie UTF-8.');
  }
  if(route==='/bot-connect' && !response.ok && response.status!==403){
    const body=await response.json().catch(()=>null);
    // index and navrh name the refused return address of the wizard (2001344); the wizard checks both.
    throw Object.assign(Error('Pripojenia botov sa nepodarilo spracovať.'),{status:response.status,code:body?.error,
      index:body?.index,navrh:body?.navrh});
  }
  if(response.status===503){
    // A body of JSON null (or any non-object) still ends in the message about the database.
    const body=await response.clone().json().catch(()=>null);
    const closed=body && typeof body==='object'?body:{};
    if(closed.error==='schema_unverified' && closed.state!=='unavailable')
      throw Error('Databáza nie je overená pre toto vydanie Nexusu. Čítanie aj zápis sú zastavené, kým správca nedokončí aktualizáciu.');
    throw Object.assign(Error('Databáza je dočasne nedostupná. Skús požiadavku neskôr.'),teamRead?{status:503,retryAfterMs:retryAfter()}:{});
  }
  if(response.status===409){
    const code=(await response.json().catch(()=>({}))).error;
    throw Object.assign(Error('Tento identifikátor už patrí požiadavke s iným obsahom.'),{status:409,code});
  }
  if(response.status===403){
    const denied=await ownerAccessError(response);
    if(denied.code==='personal_owner_required' && devicePair.hasGrant()){
      lockScreen('Overuje sa pripojenie tejto karty.'); queueMicrotask(verifyRisk);
    }
    if(denied.code==='risk_consent_required'){
      lockScreen('Upozornenie vyžaduje tvoje rozhodnutie.'); queueMicrotask(verifyRisk);
    }
    if(path==='/onboarding' || path==='/provider-requests' || repositoryRequest || route==='/bot-connect')throw denied;
  }
  // A 404 may carry a code (e.g. ai_messages_disabled); any other 404 stays a plain failure.
  const failed=response.status===404?await response.clone().json().catch(()=>null):null;
  const code=failed && typeof failed==='object' && typeof failed.error==='string'?failed.error:undefined;
  if(!response.ok) throw Object.assign(Error(response.status===403?'Otvor odkaz z aktuálneho spustenia.':'Zápis zlyhal. Skontroluj názov, hodnoty a väzby.'),teamRead?{status:response.status,code,retryAfterMs:retryAfter()}:{status:response.status,code});
  return response.json();
}
function formFor(action,extra,label) {
  const form=add(pane,'form');
  let requestId=crypto.randomUUID();
  form.oninput=()=>{requestId=crypto.randomUUID();};
  form.onsubmit=async event=>{
    event.preventDefault();
    // The route is read before the first wait: a late answer acts and reports only where it was asked for.
    const open=routeStillOpen();
    try {
      const result=await request('/change',{...Object.fromEntries(new FormData(form)),...extra,action,request_id:requestId});
      await refreshState(); if(!form.isConnected || !open())return; openItem(result.id); statusBox.textContent='';
    } catch(e){if(form.isConnected && open())statusBox.textContent=e.message;}
  };
  return [form,()=>add(form,'button',label)];
}
function title(text){
  if(history.state?.managerThread)history.replaceState(null,'');
  delete pane.dataset.itemId;
  pane.replaceChildren();pane.classList.add('rd-agenda-box');
  queueMicrotask(()=>document.dispatchEvent(new Event('nexus:navigated')));
  return addStudioHeading(pane,'h1',text);
}
function itemLink(item){
  const link=button(pane,item.name,()=>openItem(item.id));
  if(item.id!==db.first)link.dataset.userContent='';
}
function list(kind){
  title(db.kind.find(k=>k.code===kind).label);
  const items=kindItems(kind);
  if(db.mode==='owner-mariadb' && kind==='project'){
    const summary=add(pane,'p');
    request('/vector-documents',{op:'summary'}).then(v=>{summary.textContent='Schválené zdroje pre lokálne vyhľadávanie: '+v.approved;}).catch(()=>{summary.textContent='Počet schválených zdrojov je nedostupný.';});
  }
  if(kind==='project'){
    const section=add(pane,'section'),open=routeStillOpen();
    import('/project-import.js').then(({projectImport})=>{
      if(section.isConnected && open())projectImport(section,{add,request,refresh:async()=>{await refreshState();if(section.isConnected && open())list(kind);}});
    }).catch(()=>{if(section.isConnected && open())section.textContent='Import projektov sa nepodarilo otvoriť.';});
  }
  // The records themselves are level 3 of the menu, in the left box; this box keeps import and the form.
  if(menuGroups && route)paintMenu();
  add(pane,'p',items.length ? 'Záznam otvoríš v zozname vľavo.' : 'Zatiaľ bez záznamov.');
  if(kind==='subscription') {
    addStudioHeading(pane,'h2','Kalendár platieb');
    for(const s of [...db.subscription].sort((a,b)=>a.due.localeCompare(b.due))) {
      const item=db.item.find(i=>i.id===s.item);
      button(pane,s.due+' · '+item.name+' · '+s.minor_units+' najmenších menových jednotiek '+s.currency,()=>openItem(item.id)).dataset.userContent='';
    }
  }
  if((db.mode==='owner-mariadb' || db.mode==='qa') && kind==='chat')return;
  addStudioHeading(pane,'h2','Pridať záznam');
  const [form,submit]=formFor('create',{kind},'Vytvoriť');
  const name=field(form,'Názov','name'); name.required=true; name.maxLength=160;
  if(db.mode==='owner-mariadb'){submit();return;}
  field(form,'Opis','detail');
  if(kind==='project')field(form,'Nadradený projekt','parent',[['','Hlavný projekt'],...items.map(i=>[i.id,i.name])]);
  if(kind==='subscription'){
    field(form,'Dátum platby','due').type='date';
    const amount=field(form,'Suma v najmenších menových jednotkách (napr. centoch)','minor_units'); amount.type='number';amount.min=0;
    field(form,'Mena (tri písmená)','currency').value='EUR';
  }
  submit();
}
function projectSearch(container, thread) {
  const panel=add(container,'details');
  add(panel,'summary','Lokálne vyhľadávanie v dokumentoch projektu');
  const docs=add(panel,'div'), results=add(panel,'div');
  results.setAttribute('aria-live','polite');
  const labels={unapproved:'Bez súhlasu',approved:'Povolené, čaká na indexovanie',indexed:'Zaindexované',
    changed:'Obsah sa zmenil',revoked_cleanup_pending:'Prístup odobratý, čaká na odstránenie vektora'};
  const search=add(panel,'form'), query=field(search,'Hľadať v povolených dokumentoch','query');
  add(search,'button','Vyhľadať').type='submit';
  const ask=(op,extra={})=>request('/vector-documents',{op,thread,...extra});
  async function load(){
    const snapshot=await ask('status');
    docs.replaceChildren();
    if(!snapshot.documents.length)add(docs,'p','Projekt zatiaľ nemá krátke textové prílohy TXT alebo MD.');
    for(const doc of snapshot.documents){
      const row=add(docs,'p');
      add(row,'span',doc.name).dataset.userContent='';
      add(row,'span',' · '+labels[doc.state]+' ');
      const action=(op,label)=>button(row,label,async()=>{
        try{await ask(op,{doc:doc.id}); results.replaceChildren(); await load();}
        catch(e){results.textContent=e.message;}
      });
      if(['unapproved','changed','revoked_cleanup_pending'].includes(doc.state))action('grant','Povoliť lokálne indexovanie');
      if(['approved','indexed'].includes(doc.state))action('index','Indexovať schválený obsah');
      if(doc.state!=='unapproved')action('revoke','Odobrať prístup a odstrániť vektor');
    }
  }
  panel.ontoggle=()=>{if(panel.open)load().catch(e=>{results.textContent=e.message;});};
  search.onsubmit=async e=>{
    e.preventDefault();results.replaceChildren();
    try{
      const answer=await ask('search',{text:query.value});
      if(!answer.hits.length)add(results,'p','Žiadne dostupné výsledky.');
      for(const hit of answer.hits){
        const link=button(results,hit.name,()=>{
          const attachment=pane.querySelector('[data-upload-id="'+Number(hit.doc)+'"]');
          if(attachment){attachment.scrollIntoView({block:'center'});attachment.focus();}
        });
        link.dataset.userContent='';
      }
    }catch(error){results.textContent=error.message;}
  };
  return ()=>{if(panel.open)load().catch(e=>{results.textContent=e.message;});};
}
function openItem(id){
  const item=db.item.find(x=>x.id===id);
  const heading=title(item.name), detail=add(pane,'p',item.detail);
  pane.dataset.itemId=String(id);
  routeItem(item);
  if(id!==db.first){heading.dataset.userContent='';detail.dataset.userContent='';}
  const targets=new Set(db.link.filter(l=>l.a===id||l.b===id).map(l=>l.a===id?l.b:l.a));
  if(item.parent)targets.add(item.parent);
  for(const child of db.item.filter(x=>x.parent===id))targets.add(child.id);
  if(item.kind==='chat' && db.onboarding && id===db.first){
    renderFirstChat(item,heading,detail);
  } else if(item.kind==='chat'){
    addStudioHeading(pane,'h2',db.mode==='qa'?'Testovací rozhovor':'Rozhovor CEO');
    const history=add(pane,'div');
    function paintMessages(){
      history.replaceChildren();
      const messages=db.message.filter(m=>m.thread===id);
      const latest=messages.reduce((max,row)=>Math.max(max,row.id),0);
      for(const msg of messages){
        if(msg.origin){
          const agent=chatEntry(history,'agent',(typeof msg.origin.display_name==='string'&&msg.origin.display_name||'Neznámy bot')+(typeof msg.origin.provider==='string'&&msg.origin.provider?' · '+msg.origin.provider:''),chatTime(msg.at));
          agent.dataset.eventId='message-'+msg.id;
          chatAddress(agent,'CEO');
          renderAgentMessage(agent,msg.body);
          continue;
        }
        const owner=chatEntry(history,'owner',db.mode==='qa'?'Testovací účet':'CEO',chatTime(msg.at));
        const body=add(owner,'p',msg.body);body.className='first-owner-text';body.dataset.userContent='';
        showChatRecipients(owner,msg);displayChatFiles(owner,msg);
        managerMessageAction(owner,db.item.find(i=>i.id===id),msg,state=>{db=state;paintMessages();},msg.id===latest);
      }
    }
    paintMessages();
    if(item.archived){add(pane,'p','Archív manažéra · iba na čítanie');return;}
    const composer=add(pane,'form');
    const refreshIndex=item.project && db.mode==='owner-mariadb' ? projectSearch(pane,id) : ()=>{};
    composeChat(composer,id,state=>{db=state;paintMessages();refreshIndex();});
  }
  if(db.mode==='owner-mariadb' || db.mode==='qa')return;
  addStudioHeading(pane,'h2','Prepojenia');
  for(const target of targets)itemLink(db.item.find(x=>x.id===target));
  const options=db.item.filter(x=>x.id!==id&&!targets.has(x.id)).map(x=>[x.id,db.kind.find(k=>k.code===x.kind).label+' · '+x.name]);
  if(options.length){
    const [form,submit]=formFor('link',{id},'Prepojiť'); field(form,'Súvisiaci záznam','target',options);submit();
  }
  // In the three-box workspace the links belong to the context box, not below both boxes.
  const context=pane.querySelector(':scope > .first-workspace > .first-context');
  if(context){
    const card=add(context,'div');card.className='first-glass';
    card.append(...[...pane.children].filter(node=>!node.classList.contains('first-workspace')));
  }
}
// Workspace layout: menu, context and conversation are three boxes that scroll on their own.
// Below 900 px one box is shown at a time; the switcher chooses it. Header and footer
// heights are measured so the boxes end exactly above the footer.
const workspaceMain=document.querySelector('main');
const boxSwitch=document.createElement('div');
let preferredBox='chat';
function workspaceBoxes(){
  if(boxSwitch.isConnected)return;
  document.body.classList.add('nx-workspace');
  boxSwitch.className='nx-box-switch';
  boxSwitch.setAttribute('role','group');
  boxSwitch.setAttribute('aria-label','Zobrazená časť');
  for(const [name,label] of [['nav','Menu'],['context','Obsah'],['chat','Rozhovor']]){
    const choice=button(boxSwitch,label,()=>{
      preferredBox=name;showBox();
      // From Prehľad (tiles first) the one tap on Menu also moves focus into its list.
      if(name==='nav' && route?.l2==='prehlad' && rendered(boxSwitch))
        (document.querySelector('#nav a[aria-current]') || document.querySelector('#nav a'))?.focus();
    });
    choice.dataset.nxBox=name;choice.setAttribute('aria-pressed','false');
  }
  workspaceMain.querySelector(':scope > .sidebar').before(boxSwitch);
  sidebarCollapse();
  document.querySelector('#nav').addEventListener('click',event=>{
    // A card overlays the menu. Leave its originating result visible when the card closes.
    if(event.target.closest('button.nx-agent-card-open'))return;
    if(event.target.closest('a,button')){preferredBox='context';showBox();}
  });
  // Enter in the record search opens the first record it left in the menu (level 3).
  document.querySelector('#search').addEventListener('keydown',event=>{
    if(event.key!=='Enter' || event.isComposing || event.defaultPrevented)return;
    const first=document.querySelector('#nav :is(a[href],button.nx-agent-card-open:enabled)[data-nx-record]');
    if(first){event.preventDefault();if(first.tagName==='A')searchJump=true;first.click();}
  });
  // The conversation shortcut inside the context box opens the conversation box first.
  document.addEventListener('click',event=>{
    if(event.target instanceof Element && event.target.closest('.first-jump')){preferredBox='chat';showBox();}
  },true);
  document.addEventListener('nexus:navigated',showBox);
  const level2=window.NexusMenu?.buildLevel2();
  if(level2)level2.hidden=false;
  const root=document.documentElement;
  const measured=[['--nx-header-h',document.querySelector('header.rd-header')],['--nx-level2-h',level2],['--nx-footer-h',document.querySelector('footer.rd-footer')]];
  const measure=()=>{
    for(const [name,node] of measured)
      if(node)root.style.setProperty(name,Math.ceil(node.getBoundingClientRect().height)+'px');
  };
  // The border box: a change of padding or border (not only of content) changes the room for the boxes.
  for(const [,node] of measured)if(node)new ResizeObserver(measure).observe(node,{box:'border-box'});
  measure();showBox();
}
// The left box folds to a strip of icons from 900 px up (below that the switcher shows one box at a time).
// Its toggle is the terminal's panel toggle (panelToggle in first-chat.js), at the box's right edge;
// the choice stays in this browser.
const sidebarKey='nx-sidebar-collapsed';
let sidebarToggle=null;
function sidebarCollapsed(){return workspaceMain.classList.contains('nx-folded');}
function sidebarRemembered(){
  try{const value=localStorage.getItem(sidebarKey);return value==='1' ? true : value==='0' ? false : null;}catch{return null;}
}
function sidebarTitles(){
  const on=sidebarCollapsed();
  for(const link of document.querySelectorAll('#nav a')){
    if(on)link.title=link.textContent.trim();else link.removeAttribute('title');
  }
}
function setSidebar(collapsed,remember){
  const box=workspaceMain.querySelector(':scope > .sidebar');
  const focused=collapsed && box.contains(document.activeElement);
  workspaceMain.classList.toggle('nx-folded',collapsed);
  const label=collapsed ? 'Rozbaliť panel' : 'Zbaliť panel';
  sidebarToggle.setAttribute('aria-expanded',String(!collapsed));
  sidebarToggle.setAttribute('aria-label',label);sidebarToggle.title=label;
  sidebarTitles();
  if(remember){try{localStorage.setItem(sidebarKey,collapsed ? '1' : '0');}catch{}}
  // Focus never falls to the page: a control hidden by the fold hands it to the toggle.
  if(focused)sidebarToggle.focus();
}
function sidebarCollapse(){
  const box=workspaceMain.querySelector(':scope > .sidebar');
  // Before the box in the document, so Tab reaches it first, as it reaches the box's first control.
  sidebarToggle=panelToggle(workspaceMain,'Zbaliť panel',box.id,()=>setSidebar(!sidebarCollapsed(),true),'›');
  sidebarToggle.id='nx-sidebar-toggle';sidebarToggle.classList.add('rd-agenda-collapse');
  box.before(sidebarToggle);
  const remembered=sidebarRemembered();
  setSidebar(remembered ?? matchMedia('(max-width: 768px)').matches,false);
}
// Element that received focus when a switch hid the focused control; when a later render
// replaces it, focus follows into the shown box again instead of falling to the page body.
let boxFocus=null;
// Set by a click on Prehľad: once its tiles are shown, focus goes to their heading.
let overviewFocus=false;
// Set by Enter in the record search (under the header lens): in the one-box layout focus follows the record
// into the shown box, as it did when the field was in the menu box.
let searchJump=false;
function showBox(){
  const chat=Boolean(pane.querySelector('.first-conversation'));
  const shown=preferredBox==='chat' && !chat ? 'context' : preferredBox;
  workspaceMain.dataset.nxBox=shown;
  if(shown==='nav')revealMenuCurrent();
  for(const choice of boxSwitch.querySelectorAll('button')){
    choice.setAttribute('aria-pressed',String(choice.dataset.nxBox===shown));
    if(choice.dataset.nxBox==='chat')choice.hidden=!chat;
  }
  // Only the one-box layout hides boxes; keep keyboard focus inside what is shown.
  const toOverview=overviewFocus;overviewFocus=false;
  const fromSearch=searchJump;searchJump=false;
  if(!rendered(boxSwitch))return;
  if(fromSearch && shown!=='nav'){focusBox(shown);return;}
  if(toOverview && shown==='context' && pane.querySelector('.nx-tiles')){focusBox(shown);return;}
  const active=document.activeElement;
  const lost=!active || active===document.body ? Boolean(boxFocus && !boxFocus.isConnected) : !rendered(active);
  if(lost)focusBox(shown);
}
function focusBox(shown){
  const box=shown==='nav' ? workspaceMain.querySelector(':scope > .sidebar') :
    shown==='chat' ? pane.querySelector('.first-conversation') : pane;
  const heading=[...(box?.querySelectorAll('h1, h2, h3') || [])].find(node=>rendered(node));
  const target=heading || boxSwitch.querySelector(`button[data-nx-box="${shown}"]`);
  if(heading && !heading.hasAttribute('tabindex'))heading.tabIndex=-1;
  boxFocus=target;
  target.focus();
}
const pairScreen=document.querySelector('#browser-pair-screen');
const pairForm=document.querySelector('#browser-pair-form');
const pairProof=document.querySelector('#pair-proof');
const pairStatus=document.querySelector('#pair-status');
const pairRetry=document.querySelector('#pair-retry');
const loginForm=document.querySelector('#ubuntu-login-form');
const alternative=document.querySelector('#pair-alternative');
const returnSetup=document.querySelector('#bootstrap-return');
const verificationKey='nx-verify-ordinary-access';
function verifyingAccess(){return sessionStorage.getItem(verificationKey)==='1';}
function beginAccessVerification(){
  sessionStorage.setItem(verificationKey,'1');
  location.replace('/');
}
returnSetup.onclick=()=>{
  sessionStorage.removeItem(verificationKey);location.replace('/');
};
let checkingPair=false;
let firstConsent=null;
const loginConsent=document.querySelector('#ubuntu-first-consent');
const loginAccept=document.querySelector('#ubuntu-first-accept');
const loginTerms=document.querySelector('#ubuntu-first-terms');
function displayFirstConsent(offer){
  firstConsent=null;loginAccept.checked=false;loginConsent.hidden=true;loginTerms.textContent='';
  if(!offer || typeof offer.text!=='string' || !offer.text ||
     !/^[a-f0-9]{64}$/.test(offer.version) || !/^[A-Za-z0-9_-]{43}$/.test(offer.challenge))return;
  firstConsent={version:offer.version,challenge:offer.challenge};
  loginTerms.textContent=offer.text;loginConsent.hidden=false;
}
function clearLogin(){
  displayFirstConsent(null);
  loginForm.hidden=true;
  loginForm.elements.password.value='';
  alternative.hidden=true;
}

function allowPairOrigin(){
  return window.isSecureContext && (location.protocol==='https:' ||
    (location.protocol==='http:' && location.hostname==='127.0.0.1'));
}
const devicePair = setupDevicePairing(finishBrowserPair);
let abandonedTab=false;
window.addEventListener('pagehide',()=>{
  const personal=devicePair.hasGrant() || devicePair.waiting();
  devicePair.forgetTab();
  if(!personal)return;
  abandonedTab=true;
  clearAntigravityRecovery();
  if(token)void fetch('/browser/logout',{method:'POST',headers:{'X-Nexus-Key':token},keepalive:true,
    redirect:'error',cache:'no-store',referrerPolicy:'no-referrer'}).catch(()=>{});
  token='';
});
window.addEventListener('pageshow',event=>{if(event.persisted && abandonedTab)location.replace('/');});

async function finishBrowserPair(session,tabOnly=false) {
  if(typeof session!=='string' || !/^[A-Za-z0-9_-]{43}$/.test(session)) throw Error();
  if(verifyingAccess()){
    sessionStorage.removeItem(verificationKey);
    returnSetup.hidden=true;
    if(token && token!==session)void fetch('/browser/logout',{method:'POST',headers:{'X-Nexus-Key':token},
      redirect:'error',cache:'no-store',referrerPolicy:'no-referrer'}).catch(()=>{});
  }
  clearLogin();
  devicePair.hide();
  if(token!==session)clearAntigravityRecovery();
  token=session;
  if(tabOnly){
    sessionStorage.removeItem('access');sessionStorage.removeItem('nx-browser-session');
  }else{
    devicePair.forgetTab();
    sessionStorage.setItem('access',token);sessionStorage.setItem('nx-browser-session','1');
  }
  pairScreen.hidden=true;document.querySelector('#risk-screen').hidden=false;
  checkingPair=false;
  await verifyRisk();
}
const publicRisk=document.querySelector('#public-risk');
const publicChoices=document.querySelector('#public-risk-actions');
let readWarning=false;
function presentWarning(next){
  riskText.replaceChildren();
  lockScreen('');
  pairScreen.hidden=true;document.querySelector('#risk-screen').hidden=false;
  publicRisk.hidden=false;publicChoices.hidden=false;
  const proceed=document.querySelector('#public-risk-next'),exit=document.querySelector('#public-risk-exit');
  proceed.disabled=false;exit.disabled=false;
  function dismiss(){
    publicRisk.hidden=true;publicChoices.hidden=true;proceed.disabled=true;exit.disabled=true;
    proceed.onclick=null;exit.onclick=null;
  }
  proceed.onclick=()=>{
    dismiss();readWarning=true;
    next().catch(error=>lockScreen(error.message));
  };
  exit.onclick=()=>{
    dismiss();leftRisk=true;
    lockScreen('Odišiel si bez súhlasu. Ak sa budeš chcieť vrátiť, otvor konzolu znova cez svoj spúšťač.');
  };
}
async function showBrowserPair(expired=false){
  if(!readWarning && !verifyingAccess()){presentWarning(()=>showBrowserPair(expired));return;}
  if(checkingPair)return;
  checkingPair=true;
  const opening=pairScreen.hidden;
  document.body.setAttribute('data-risk-pending','');
  document.querySelector('#risk-screen').hidden=true;
  pairScreen.hidden=false;
  document.querySelectorAll('body > .skip, header a.rd-header__logo').forEach(a=>a.setAttribute('href','#pair-title'));
  if(opening)document.querySelector('#pair-title').focus();
  pairForm.hidden=true;pairProof.value='';pairRetry.hidden=true;
  pairStatus.textContent='Overuje sa pripojenie…';
  clearLogin();devicePair.hide();
  returnSetup.hidden=!verifyingAccess();
  let usable=false, login=false, qaLogin=false;
  try{
    if(allowPairOrigin()){
      const res=await fetch('/browser/status',{cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'});
      const state=res.ok && await res.json();
      usable=state.available===true && state.transport==='https';
      qaLogin=state.qa_login===true;
      login=usable && state.ubuntu_login===true && !verifyingAccess();
      if(login)displayFirstConsent(state.first_consent);
    }
    pairStatus.textContent=login ? (qaLogin?'Prihlás sa účtom Ubuntu zaregistrovaným pre túto inštaláciu.':'Prihlás sa osobným účtom vlastníka tohto servera Ubuntu.') : usable ? (expired?'Prístup vypršal. Zadaj nový kód z konzoly svojho servera.':'Zadaj kód z konzoly svojho servera Nexus.') :
      'Otvor overenú adresu Nexusu alebo použi spúšťač SSH.';
  }catch{pairStatus.textContent='Spojenie sa prerušilo. Skontroluj pripojenie a skús znova.';}
  finally{
    checkingPair=false;loginForm.hidden=!login;alternative.hidden=!login;
    pairForm.hidden=!usable || login;pairRetry.hidden=usable;
    if(usable && !login)devicePair.show(true,!verifyingAccess());else devicePair.hide();
  }
}
alternative.onclick=()=>{
  if(checkingPair || pairScreen.hidden || alternative.hidden || !allowPairOrigin())return;
  clearLogin();pairForm.hidden=false;pairRetry.hidden=false;
  pairStatus.textContent='Zadaj kód z konzoly svojho servera Nexus.';
  devicePair.show(true);pairProof.focus();
};
loginForm.addEventListener('submit',async event=>{
  event.preventDefault();
  if(checkingPair || pairScreen.hidden || loginForm.hidden || !allowPairOrigin())return;
  checkingPair=true;
  loginForm.querySelector('button').disabled=true;alternative.disabled=true;
  const choice=loginAccept.checked && firstConsent ? {...firstConsent,decision:'accept'} : null;
  try{
    const body=JSON.stringify({username:loginForm.elements.username.value,password:loginForm.elements.password.value,
      ...(choice?{first_consent:choice}:{})});
    loginForm.elements.password.value='';
    const res=await fetch('/browser/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body,cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'});
    if(res.status===200){await finishBrowserPair((await res.json()).session);return;}
    if(choice){
      displayFirstConsent(null);
      try{
        const fresh=await fetch('/browser/status',{cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'});
        if(fresh.ok)displayFirstConsent((await fresh.json()).first_consent);
      }catch{}
    }
    if(res.status===409)pairStatus.textContent='Platnosť potvrdenia vypršala. Skontroluj aktuálne upozornenie a prihlás sa znova.';
    else if(res.status===429)pairStatus.textContent='Príliš veľa pokusov. Počkaj a skús znova.';
    else if(res.status===401 || res.status===403)pairStatus.textContent='Prihlásenie sa nepodarilo. Skontroluj meno a heslo alebo použi párovanie.';
    else pairStatus.textContent='Prihlásenie heslom je dočasne nedostupné. Skús znova alebo použi párovanie.';
  }catch{pairStatus.textContent='Spojenie sa prerušilo. Skontroluj pripojenie a skús znova.';}
  finally{
    checkingPair=false;loginForm.querySelector('button').disabled=false;alternative.disabled=false;
    if(!pairScreen.hidden && !loginForm.hidden)loginForm.elements.password.focus();
  }
});
pairRetry.onclick=()=>showBrowserPair();
pairForm.addEventListener('submit',async event=>{
  event.preventDefault();
  if(checkingPair || pairForm.hidden || !allowPairOrigin())return;
  const proof=pairProof.value.trim().toUpperCase();
  if(!proof){pairProof.focus();return;}
  const remembering=devicePair.rememberSelected();
  if(!remembering)devicePair.hide();
  checkingPair=true;pairProof.value='';pairForm.querySelector('button').disabled=true;
  try{
    if(remembering){await devicePair.enroll(proof);return;}
    const response=await fetch('/browser/pair',{method:'POST',headers:{'Content-Type':'application/json'},
      cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',body:JSON.stringify({code:proof})});
    if(!response.ok){
      const error=(await response.json().catch(()=>({}))).error;
      if(response.status===410)pairStatus.textContent='Platnosť kódu vypršala. Vytvor nový kód na serveri.';
      else if(response.status===429)pairStatus.textContent='Príliš veľa pokusov. Počkaj a skús znova.';
      else if(response.status===403 && error==='untrusted_transport'){
        pairStatus.textContent='Otvor overenú adresu Nexusu alebo použi spúšťač SSH.';
        pairForm.hidden=true;pairRetry.hidden=false;
      }else if(response.status===403)pairStatus.textContent='Kód je neplatný alebo už použitý. Zadaj nový kód.';
      else pairStatus.textContent='Spojenie sa prerušilo. Skontroluj pripojenie a skús znova.';
      return;
    }
    const result=await response.json();
    await finishBrowserPair(result.session);
  }catch{pairStatus.textContent='Spojenie sa prerušilo. Skontroluj pripojenie a skús znova.';}
  finally{checkingPair=false;pairForm.querySelector('button').disabled=false;if(!pairScreen.hidden && !pairForm.hidden){pairProof.focus();devicePair.show(true,!verifyingAccess());}}
});
async function start(){
  const previousSession=token;
  if(verifyingAccess() && !credential){await showBrowserPair();return;}
  if(credential.startsWith('ticket=')){
    const response=await fetch('/pair',{method:'POST',headers:{'X-Nexus-Key':credential.slice(7)}});
    if(!response.ok && !token){await showBrowserPair(true);return;}
    if(response.ok){token=(await response.json()).session;sessionStorage.removeItem('nx-browser-session');}
  } else if(/^[A-Za-z0-9_-]{43}$/.test(credential)){token=credential;sessionStorage.removeItem('nx-browser-session');}
  if(token!==previousSession)clearAntigravityRecovery();
  if(!token){await showBrowserPair();return;}
  sessionStorage.setItem('access',token);
  await verifyRisk();
}
// An entry that loads its module first draws only if its address is still the open one: a later
// click, Back or Forward has already drawn its own content, which a late module must not replace.
// The address is compared too: it may already have changed (a new history entry) while its hashchange
// is still waiting. A failure is reported only while the entry is still open.
function routeStillOpen(){const at=route,hash=location.hash;return ()=>route===at && location.hash===hash;}
async function openCalendar(agent=null){
  const open=routeStillOpen();
  try{
    const {showCalendar}=await import('/subscription-calendar.js');
    if(!open())return;
    await showCalendar({pane,title,add,button,request},agent);
  }catch{if(open())statusBox.textContent='Kalendár sa nepodarilo načítať.';}
}
async function showAgentReadiness(container) {
  try {
    const {renderReadiness}=await import('/agent-readiness.js');
    if(container.isConnected) renderReadiness(container,{add,button,request,addBotConnectEntry,openThread:async id=>{const open=routeStillOpen();await refreshState();if(container.isConnected && open())openItem(id);},calendar:openCalendar,
      openCard:window.NexusAgentCard ? detail=>document.dispatchEvent(new CustomEvent('nexus-agent-card-open',{detail})) : null});
  } catch {
    if(container.isConnected) {
      container.replaceChildren();
      add(container,'p','Prehľad agentov sa nepodarilo načítať.');
      button(container,'Obnoviť stav',()=>showAgentReadiness(container));
    }
  }
}
let botConnectProbe;
async function addBotConnectEntry(parent) {
  botConnectProbe ??= request('/bot-connect').then(data=>data?.version===1,()=>false)
    .finally(()=>{botConnectProbe=undefined;});
  if(!await botConnectProbe || !parent.isConnected)return;
  const entry=button(parent,'Pripojiť bota',async()=>{
    entry.disabled=true;
    try {
      const {openBotConnect}=await import('/bot-connect.js');
      entry.disabled=false;
      if(entry.isConnected)openBotConnect({opener:entry,request});
    } catch {
      entry.disabled=false;
      feedback.textContent='Panel pripojenia botov sa nepodarilo otvoriť.';
      entry.focus();
    }
  });
  entry.className='nx-bot-connect-entry';
  entry.setAttribute('aria-haspopup','dialog');
  const feedback=add(parent,'span');
  feedback.setAttribute('role','status');
}
async function openOverview(){
  const open=routeStillOpen();
  try{
    const {overview}=await import('/owner-overview.js');
    if(!open())return;
    const viewOwner=token;
    await overview({pane,title,add,button,request,sameOwner:()=>Boolean(viewOwner)&&viewOwner===token});
  }catch{if(open())statusBox.textContent='Prehľad ekosystému sa nepodarilo načítať.';}
}
async function openOrganization(){
  const open=routeStillOpen();
  title('Organizácia');
  const panel=add(pane,'section');
  try{
    const {showOrganization}=await import('/organization-register.js');
    if(panel.isConnected && open())await showOrganization(panel,{add,button,request,first:db.first,openItem:async id=>{
      const still=routeStillOpen();
      try{
        await refreshState();
        if(!panel.isConnected || !still())return;
        if(!db.item.some(item=>item.id===id))throw Error();
        openItem(id);
      }catch{if(panel.isConnected && still())statusBox.textContent='Register sa nepodarilo načítať.';}
    }});
  }catch{if(panel.isConnected && open())add(panel,'p','Register sa nepodarilo načítať.');}
}
function openAgents(){
  title('Agenti');
  showAgentReadiness(add(pane,'div'));
}
async function openDesignCatalog(){
  const open=routeStillOpen();
  try {
    const {showCatalog}=await import('/design-catalog.js');
    if(open())await showCatalog({pane,title,add,addStudioHeading,request});
  } catch {if(open())statusBox.textContent='Katalóg sa nepodarilo otvoriť.';}
}
// A public guide page: the link opens it inside the workspace (workspace-guide.js).
function openGuide(label,about,href,action){
  title(label);
  add(pane,'p',about);
  const link=add(add(pane,'p'),'a',action);
  link.href=href;
}
function openDeviceAccess(){
  title('Prístup z tohto zariadenia');
  const section=add(pane,'section');
  if(typeof showBootstrapAccess!=='function'){add(section,'p','Stav prístupu sa nepodarilo overiť.');return;}
  void showBootstrapAccess(section,{heading:false,report:text=>{statusBox.textContent=text;},
    missing:()=>{section.hidden=false;section.replaceChildren();add(section,'p','Prvotné prihlásenie heslom sa na tomto serveri nepoužíva.');}});
}

// Menu levels 2 and 3. Level 2 is the fixed band of NexusMenu.level2; level 3 is the left box:
// the records of the open level-2 item (conversations, tasks, projects and other kinds of kindPlace)
// and its entries that are not a kind of record (Prehľad ekosystému, Agenti, Inštalácia ...).
// With several kinds each is a group heading with its records under it; a heading is not a
// further level: nothing expands. Each entry and record has its own address:
//   #/nexus/<level 2>            the only entry of a level-2 item, or its first entry
//   #/nexus/<level 2>/<entry>    an entry; for a kind, its import and "Pridať záznam" form
//   #/nexus/<level 2>/<id>       a record of a kind listed there
// #/ (Domov) and #/nexus/prehlad open the same dashboard of the agenda, each keeping its own address
// and its own aria-current (Domov in level 1, Prehľad in level 2). #/nexus opens the start of the
// workspace. The earlier start without an address (the first or last open conversation) stays the landing page.
// A kind of record has a place [level 2, entry, icon]; a kind the backend sends without one stays under Prehľad.
const kindPlace={chat:['rozhovory','rozhovory','message'],task:['rozhovory','ulohy','listclock'],
  project:['projekty','projekty','folder'],org:['organizacia','organizacia','users'],agent:['organizacia','agenti','user'],
  device:['zariadenia','zariadenia','monitor'],skill:['schopnosti','schopnosti','zap'],
  subscription:['limity','predplatne','wallet'],limit:['limity','limity','sliders'],
  guide:['pamat','navody','book'],source:['pamat','zdroje','database'],rule:['zasady','pravidla','scale'],
  quality:['kvalita','kvalita','clipcheck'],security:['bezpecnost','bezpecnost','lock'],ops:['prevadzka','prevadzka','gear']};
const menuLevel2=window.NexusMenu?.level2 || [];
let menuGroups=null,route=null,pushRoute=true,paintedKey=null,paintedDb=null,menuQuery='',routing=false;
let paintedAgents=null;
function buildMenuGroups(){
  const owner=db.mode==='owner-mariadb';
  const groups=Object.fromEntries(menuLevel2.map(item=>[item.slug,[]]));
  const place=(l2,entry)=>{
    let slug=entry.slug.toLowerCase().replace(/[^a-z0-9-]/g,'') || 'zoznam',n=1;
    if(/^\d+$/.test(slug))slug='k'+slug;
    const base=slug;
    while(groups[l2].some(other=>other.slug===slug))slug=base+'-'+(++n);
    groups[l2].push({...entry,slug});
  };
  // The dashboard is the first entry of Prehľad; its address is the level-2 address itself (bare).
  if(db.mode==='qa'){
    place('rozhovory',{slug:'rozhovory',label:'Rozhovory',icon:'message',kind:'chat',open:()=>list('chat')});
    return groups;
  }
  place('prehlad',{slug:'agenda',label:'Prehľad agendy',icon:'apps',open:openDashboard,bare:true});
  if(owner)place('prehlad',{slug:'ekosystem',label:'Prehľad ekosystému',icon:'home',open:openOverview});
  if(owner){
    place('organizacia',{slug:'organizacia',label:'Organizácia',icon:'users',open:openOrganization});
    place('organizacia',{slug:'agenti',label:'Agenti',icon:'user',open:openAgents});
  }
  place('zariadenia',{slug:'kluce',label:'Kľúče a párovanie',icon:'userkey',open:()=>openGuide('Kľúče a párovanie',
    'Vlastný kľúč notebooku a jeho spárovanie s Nexusom.','/KLUCE.html','Otvoriť príručku')});
  place('zariadenia',{slug:'pristup',label:'Prístup z tohto zariadenia',icon:'shield',open:openDeviceAccess});
  if(owner)place('limity',{slug:'kalendar',label:'Kalendár platieb',icon:'listclock',open:()=>openCalendar()});
  place('prevadzka',{slug:'instalacia',label:'Inštalácia',icon:'document',open:()=>openGuide('Inštalácia',
    'Postup inštalácie Nexusu na PC, notebook alebo virtuálny server.','/START.html','Otvoriť príručku')});
  place('prevadzka',{slug:'katalog',label:'Dizajnový katalóg',icon:'sunmoon',open:openDesignCatalog});
  place('prevadzka',{slug:'zdroj',label:'Zdroj tejto verzie',icon:'branch',open:()=>openGuide('Zdroj tejto verzie',
    'Zdrojové súbory a kontrolné súčty tejto verzie.','/source','Otvoriť zdroj tejto verzie')});
  for(const k of db.kind){
    const [l2,slug,icon]=kindPlace[k.code] || ['prehlad',String(k.code),'document'];
    if(groups[l2])place(l2,{slug,label:k.label,icon,kind:k.code,open:()=>list(k.code)});
  }
  return groups;
}
function entryFor(l2,item){
  return menuGroups[l2]?.find(entry=>entry.kind===item.kind || (entry.kind==='project' && item.project));
}
function itemHome(item){
  if(item.project && entryFor('projekty',item))return 'projekty';
  return menuLevel2.map(l=>l.slug).find(l2=>entryFor(l2,item)) || 'rozhovory';
}
function landingRoute(){
  const id=db.item.find(i=>i.id===resumeThread && i.archived===false)?.id ?? db.first ?? 2;
  const item=db.item.find(i=>i.id===id);
  return item ? {l2:itemHome(item),id} : {l2:'prehlad'};
}
function parseRoute(hash){
  if(!hash.startsWith('#/'))return null;
  let parts;
  try{parts=hash.slice(2).split('/').filter(Boolean).map(decodeURIComponent);}catch{return null;}
  if(!parts.length)return {l2:'prehlad',home:true};
  if(parts[0]!=='nexus' || parts.length<2 || !Object.hasOwn(menuGroups,parts[1]))return null;
  const [,l2,part]=parts;
  if(part===undefined)return {l2};
  if(/^\d+$/.test(part)){
    const item=db.item.find(i=>i.id===Number(part));
    return item ? {l2:entryFor(l2,item) ? l2 : itemHome(item),id:item.id} : {l2};
  }
  return menuGroups[l2].some(entry=>entry.slug===part) ? {l2,l3:part} : {l2};
}
function resolveRoute(next){
  const group=menuGroups[next.l2];
  if(next.id!=null){
    const item=db.item.find(i=>i.id===next.id);
    return {l2:next.l2,id:next.id,l3:item && entryFor(next.l2,item)?.slug};
  }
  if(next.home)return {l2:next.l2,l3:group[0]?.slug,home:true};
  return {l2:next.l2,l3:group.some(entry=>entry.slug===next.l3) ? next.l3 : group[0]?.slug};
}
// The canonical address of a route: the one the address bar shows once it is open.
function routeHash(r){
  if(r.home)return '#/';
  const base='#/nexus/'+r.l2,group=menuGroups[r.l2];
  if(r.id!=null)return base+'/'+r.id;
  if(!r.l3 || (group.length===1 && group[0].slug===r.l3) || group.find(entry=>entry.slug===r.l3)?.bare)return base;
  return base+'/'+encodeURIComponent(r.l3);
}
function commitRoute(next,state=null){
  route=next;paintMenu();
  const hash=routeHash(next);
  if(pushRoute && location.hash!==hash)history.pushState(state,'',hash);
  else history.replaceState(state,'',hash);
}
// openItem records where the record belongs: the open level-2 item if it lists the record, else its home.
function routeItem(item){
  if(!menuGroups)return;
  const l2=route && entryFor(route.l2,item) ? route.l2 : itemHome(item);
  commitRoute({l2,id:item.id,l3:entryFor(l2,item)?.slug},item.archived===false ? {managerThread:item.id} : null);
}
// Opens a route that came from the address (first load, link, Back or Forward): the address is replaced, not added.
function go(next){
  next=resolveRoute(next);
  pushRoute=false;
  try{
    if(next.id!=null){route=next;openItem(next.id);return;}
    commitRoute(next);
    const entry=menuGroups[next.l2].find(e=>e.slug===next.l3);
    if(entry)entry.open();
    else{title(menuLevel2.find(l=>l.slug===next.l2).label);add(pane,'p','Zatiaľ bez obsahu.');}
  }finally{pushRoute=true;}
}
// Prehľad: one tile per level-2 item with its icon, name and count, linking to that item. An item
// with kinds of record counts their records (the loaded state lists them all); an item with entries
// only counts its entries; an item with neither shows no number, so no unknown zero is claimed.
function openDashboard(){
  title('Prehľad');
  const tiles=newList(pane);tiles.className='nx-tiles';
  for(const l of menuLevel2){
    if(l.slug==='prehlad')continue;
    const entries=menuGroups[l.slug] || [],kinds=entries.filter(e=>e.kind);
    const link=add(add(tiles,'li'),'a');
    link.className='nx-tile';link.href='#/nexus/'+l.slug;link.dataset.nxTile=l.slug;
    if(window.NexusMenu)link.append(NexusMenu.icon(l.icon));
    add(link,'span',l.label).className='nx-tile-name';
    const [what,count]=kinds.length ? ['Počet záznamov',new Set(kinds.flatMap(e=>kindItems(e.kind).map(i=>i.id))).size]
      : entries.length ? ['Počet položiek',entries.length] : [];
    if(!what)continue;
    const line=add(link,'span');line.className='nx-tile-count';
    add(line,'span',what);line.append(' ');add(line,'strong',String(count)).dataset.nxCount='';
  }
}
function kindItems(kind){return db.item.filter(x=>x.kind===kind || (kind==='project' && x.project));}
function menuLink(list,href,slug,icon,label){
  const link=add(add(list,'li'),'a');
  link.href=href;link.dataset.nxLevel3=slug;
  if(window.NexusMenu)link.append(NexusMenu.icon(icon));
  add(link,'span',label);
  return link;
}
function newList(parent){const list=document.createElement('ul');list.setAttribute('role','list');parent?.append(list);return list;}
function menuGroup(entry){
  const group=document.createElement('section');group.className='nx-level3-group';
  const open=add(add(group,'h2'),'a',entry.label);
  // In the folded strip a group without an icon shows its first letter in a circle.
  open.dataset.nxInitial=[...entry.label.trim()][0]?.toLocaleUpperCase() || '';
  open.href=routeHash({l2:route.l2,l3:entry.slug});open.dataset.nxLevel3=entry.slug;
  return group;
}
// The moveBefore function below is licensed under 0BSD.
// moveBefore is from Idiomorph v0.8.0, src/idiomorph.js, revision 02908a2a.
// https://github.com/bigskysoftware/idiomorph/blob/02908a2a2addaaf1cba7688f391c3b7bcb2af9ae/src/idiomorph.js#L609-L622
// See NOTICE for attribution.
function placeExistingResult(parent, row, before) {
  if (row.parentNode !== parent || (before != null && before.parentNode !== parent))
    throw new TypeError("Expected existing siblings");
  if (row === before || row.nextSibling === before) return;
  const doc = parent.ownerDocument, previous = doc.activeElement;
  const wasFocused = previous && row.contains(previous);
  moveBefore(parent, row, before);
  if (wasFocused && previous.isConnected && row.contains(previous) && doc.activeElement === doc.body)
    previous.focus({preventScroll:true});
}

    function moveBefore(parentNode, element, after) {
      // @ts-ignore - use proposed moveBefore feature
      if (parentNode.moveBefore) {
        try {
          // @ts-ignore - use proposed moveBefore feature
          parentNode.moveBefore(element, after);
        } catch (e) {
          // moveBefore throws unless both nodes share a root, e.g. when morphing a detached subtree
          parentNode.insertBefore(element, after);
        }
      } else {
        parentNode.insertBefore(element, after);
      }
    }

const agentResultDetails=new WeakMap();
function paintAgentResults(entry,group){
  if(!group){
    group=menuGroup(entry);group.dataset.nxAgentResults='';
    newList(group);
  }
  const list=group.lastElementChild,rows=new Map();
  for(const row of [...list.children]){
    const result=row.firstElementChild;
    if(agentResultDetails.has(result))rows.set(result.dataset.nxRecord,row);
    else row.remove();
  }
  const shown=menuQuery ? agentProjection.filter(agent=>
    (agent.name+' '+(agent.device||'')).toLocaleLowerCase().includes(menuQuery)) : agentProjection;
  const ordered=[];
  for(const agent of shown){
    const detail={agent_id:agent.id,provider:agent.provider,name:agent.name};
    const name=agent.id.startsWith('manager-slot:') ? agent.name+' (miesto L0+)' : agent.name;
    let row=rows.get(agent.id);
    if(row){
      rows.delete(agent.id);
      const result=row.firstElementChild;
      Object.assign(agentResultDetails.get(result),detail);
      if(result.textContent!==name)result.textContent=name;
    }else{
      row=document.createElement('li');
      const result=NexusAgentCard.link(row,name,detail);
      result.dataset.nxRecord=agent.id;result.dataset.nxLevel3=entry.slug;result.dataset.userContent='';
      agentResultDetails.set(result,detail);
    }
    ordered.push(row);
  }
  for(const row of rows.values())row.remove();
  let before=null;
  for(const row of ordered.reverse()){
    if(row.parentNode===list)placeExistingResult(list,row,before);
    else list.insertBefore(row,before);
    before=row;
  }
  if(!shown.length)add(add(list,'li'),'p',agentProjection.length ? 'Hľadaniu nezodpovedá žiadny záznam.' : 'Zatiaľ bez záznamov.');
  return group;
}
// Level 3 in the left box. It is rebuilt only when the level-2 item, the search or the data change,
// so a link that has focus keeps it; a rebuilt list returns focus to the same entry or record.
function paintMenu(){
  if(!route)return;
  // Domov is level 1: it marks neither Prehľad in level 2 nor an entry in level 3.
  window.NexusMenu?.paintLevel1(route.home ? 'domov' : 'nexus');
  window.NexusMenu?.paintLevel2(route.home ? null : route.l2);
  const nav=document.querySelector('#nav');
  const key=route.l2+'\n'+menuQuery;
  const agents=route.l2==='organizacia' ? agentProjection : null;
  if(paintedKey!==key || paintedDb!==db || paintedAgents!==agents){
    const active=nav.contains(document.activeElement) ? document.activeElement : null;
    paintedKey=key;paintedDb=db;paintedAgents=agents;
    nav.setAttribute('aria-label',menuLevel2.find(l=>l.slug===route.l2).label);
    const entries=menuGroups[route.l2];
    const agentEntry=agents && window.NexusAgentCard && entries.find(entry=>entry.open===openAgents);
    // Legacy agent items remain browsable in their registry outside record search.
    const kinds=entries.filter(entry=>entry.kind && (entry.kind!=='agent' || (!agentEntry && !menuQuery)));
    const plain=entries.filter(entry=>!entry.kind && entry!==agentEntry);
    const parts=[];
    if(plain.length){
      const list=newList();
      for(const entry of plain)menuLink(list,routeHash({l2:route.l2,l3:entry.slug}),entry.slug,entry.icon,entry.label);
      parts.push(list);
    }
    for(const entry of kinds){
      const group=menuGroup(entry);
      const all=kindItems(entry.kind);
      const shown=menuQuery ? all.filter(i=>(i.name+' '+(i.detail||'')).toLocaleLowerCase().includes(menuQuery)) : all;
      const list=newList(group);
      for(const item of shown){
        const link=menuLink(list,'#/nexus/'+route.l2+'/'+item.id,entry.slug,entry.icon,item.name);
        link.dataset.nxRecord=String(item.id);
        if(item.id!==db.first)link.lastChild.dataset.userContent='';
      }
      if(!shown.length)add(add(list,'li'),'p',all.length ? 'Hľadaniu nezodpovedá žiadny záznam.' : 'Zatiaľ bez záznamov.');
      parts.push(group);
    }
    const previousGroup=nav.querySelector(':scope > [data-nx-agent-results]');
    const agentGroup=agentEntry ? paintAgentResults(agentEntry,previousGroup) : null;
    if(agentGroup && agentGroup===previousGroup){
      // Keep the result list connected while replacing the surrounding menu groups.
      for(const part of [...nav.children])if(part!==agentGroup)part.remove();
      agentGroup.before(...parts);
    }else{
      if(agentGroup)parts.push(agentGroup);
    if(!parts.length){const list=newList();add(add(list,'li'),'p','Zatiaľ bez obsahu.');parts.push(list);}
    nav.replaceChildren(...parts);
    }
    if(active && !active.isConnected){
      const same=[...nav.querySelectorAll(':is(a,button.nx-agent-card-open:enabled)[data-nx-level3]')].find(a=>a.dataset.nxLevel3===active.dataset.nxLevel3 && a.dataset.nxRecord===active.dataset.nxRecord);
      // The record search lives under the header lens; a list left empty hands focus to a shown control.
      (same || nav.querySelector('a') || (rendered(sidebarToggle) ? sidebarToggle : document.querySelector('#nx-search-trigger'))).focus();
    }
  }
  for(const link of nav.querySelectorAll('a[data-nx-level3]')){
    const on=!route.home && link.dataset.nxLevel3===route.l3 && (route.id!=null ? link.dataset.nxRecord===String(route.id) : !link.dataset.nxRecord);
    if(on)link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  sidebarTitles();
  revealMenuCurrent();
}
// A long list scrolls in the left box only; the open entry or record is brought into its view
// (also when the one-box layout shows the menu again).
function revealMenuCurrent(){
  const box=workspaceMain.querySelector(':scope > .sidebar'),current=box?.querySelector('#nav a[aria-current]');
  if(!current || !rendered(box))return;
  const r=current.getBoundingClientRect(),b=box.getBoundingClientRect();
  if(r.top<b.top)box.scrollTop-=b.top-r.top+8;
  else if(r.bottom>b.bottom)box.scrollTop+=r.bottom-b.bottom+8;
}
// A menu link is resolved to its canonical address first (the router may rewrite it, e.g. #/nexus/rozhovory
// to #/nexus/rozhovory/rozhovory). One history entry is added only when that address differs from the
// open one; the address already open reloads its content without a new entry (one click, at most one Back).
document.addEventListener('click',event=>{
  const link=event.target instanceof Element && event.target.closest('#nav a[href^="#/"], #nx-level2 a, .nx-level1 a');
  if(!link || !menuGroups || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)return;
  const level2=link.dataset.nxLevel2;
  // Below 900 px a level-2 item with records or several entries shows its list (level 3) first.
  // Prehľad shows its tiles first: they lead to every item, and the list stays one tap away (Menu).
  if(level2==='prehlad'){preferredBox='context';overviewFocus=true;}
  else if(level2 && Object.hasOwn(menuGroups,level2))
    preferredBox=menuGroups[level2].length>1 || menuGroups[level2].some(e=>e.kind) ? 'nav' : 'context';
  const next=resolveRoute(parseRoute(link.getAttribute('href')) || landingRoute());
  const hash=routeHash(next);
  event.preventDefault();
  if(hash!==location.hash)history.pushState(null,'',hash);
  go(next);
});
// The agent card reads the loaded state and existing GET endpoints only; it opens a manager's
// settings in the first conversation and a conversation the card was opened from.
let pendingReveal=null;
function cancelReveal(){const stop=pendingReveal;pendingReveal=null;stop?.();}
function connectAgentCard(){
  window.NexusAgentCard?.connect({request:path=>request(path),state:()=>db,
    // A change the setup flow can already write: the same attempt (setupAttempt) and the same POST /setup.
    setupAttempt:typeof setupAttempt==='function' ? setupAttempt : null,saveSetup:attempt=>request('/setup',attempt),
    adoptSetup:data=>{const flow=window.nxSetupFlow;if(flow?.connected())flow.adopt(data);},
    // A message being written in the view under the card would be lost if a link redrew that view.
    draftAtRisk:()=>[...pane.querySelectorAll('textarea')].some(node=>node.value.trim()!==''),
    settingsHere:()=>!!pane.querySelector('details.manager-settings'),
    openThread:id=>{if(db.item.some(item=>item.id===id))openItem(id);},
    openSettings:key=>{
      cancelReveal();
      // Success only when the settings of exactly this manager are open (setup flow openManagerSettings).
      const reveal=()=>{
        const flow=window.nxSetupFlow;
        if(!flow?.connected())return false;
        if(!flow.openManagerSettings(key))return false;
        // At a narrow width the settings live in the context box: show it so the card's link leads there.
        const toContext=document.querySelector('.nx-box-switch [data-nx-box=context]');
        if(toContext && toContext.offsetParent && toContext.getAttribute('aria-pressed')!=='true')toContext.click();
        return true;
      };
      if(reveal())return;
      if(db.first==null || !db.item.some(item=>item.id===db.first)){statusBox.textContent='Nastavenie manažéra sa nepodarilo otvoriť.';return;}
      openItem(db.first);
      if(reveal())return;
      // The wait belongs to this one route: leaving it, or a new request, ends it without touching another view.
      const route=location.hash,events=new AbortController();
      const watch=new MutationObserver(()=>{if(location.hash!==route){cancelReveal();return;}if(reveal())cancelReveal();});
      const stop=setTimeout(()=>{const shown=location.hash===route && reveal();cancelReveal();
        if(!shown && location.hash===route)statusBox.textContent='Nastavenie manažéra sa nepodarilo otvoriť.';},5000);
      window.addEventListener('hashchange',()=>cancelReveal(),{signal:events.signal});
      pendingReveal=()=>{watch.disconnect();clearTimeout(stop);events.abort();};
      watch.observe(pane,{childList:true,subtree:true});
    }});
}
// CEO 7. 12.: a real mouse movement over the lens puts the cursor into the record search, so typing can start at
// once; leaving without typing or clicking gives focus back and the element closes. The catalogue element itself
// (Studio header-search) is locked; this only moves focus, which its own focus rules then follow.
function hoverSearch(){
  const host=document.querySelector('rd-header-search');
  const field=host?.querySelector('input[type="search"]');
  if(!field || host.dataset.nxHoverFocus!=null)return;
  host.dataset.nxHoverFocus='';
  let before=null,entered=null,clicked=false;
  host.querySelector('button[aria-controls]')?.addEventListener('click',()=>{clicked=true;});
  host.addEventListener('pointermove',event=>{
    if(event.pointerType!=='mouse' || (!event.movementX && !event.movementY) || entered!==null)return;
    if(host.contains(document.activeElement))return;
    before=document.activeElement;entered=field.value;clicked=false;
    field.focus({preventScroll:true});
  });
  host.addEventListener('pointerleave',event=>{
    if(event.pointerType!=='mouse' || entered===null)return;
    const keep=clicked || field.value!==entered;
    const back=before;before=null;entered=null;
    if(keep || !host.contains(document.activeElement))return;
    if(back?.isConnected && back!==document.body)back.focus({preventScroll:true});else field.blur();
  });
}
async function openWorkspace(){
  await refreshState({opening:true});
  connectAgentCard();
  workspaceBoxes();
  menuGroups=buildMenuGroups();paintedKey=null;
  // The record search (under the header lens, rd-header-search) filters the records listed in the left box
  // (level 3); a folded box opens and the one-box layout shows the menu, so the filtered list is visible.
  hoverSearch();
  document.querySelector('#search').oninput=e=>{
    menuQuery=e.target.value.trim().toLocaleLowerCase();
    if(sidebarCollapsed() && rendered(sidebarToggle))setSidebar(false,true);
    preferredBox='nav';showBox();
    paintMenu();
  };
  if(devicePair.hasGrant() || sessionStorage.getItem('nx-browser-session')==='1'){
    // Sign out lives at the end of the header toolbar; it disconnects this paired or signed-in browser.
    const logout=document.querySelector('#nx-logout');
    logout.hidden=false;
    logout.onclick=async()=>{
      // A hidden, disabled or consent-covered control must not act, even when activated by script.
      if(logout.hidden || logout.disabled || !shownToUser(logout) || document.body.hasAttribute('data-risk-pending'))return;
      logout.disabled=true;
      try{
        const result=await fetch('/browser/logout',{method:'POST',headers:{'X-Nexus-Key':token},
          redirect:'error',cache:'no-store',referrerPolicy:'no-referrer'});
        if(!result.ok && result.status!==403)throw Error();
        clearAntigravityRecovery();
        sessionStorage.removeItem('access');sessionStorage.removeItem('nx-browser-session');
        location.replace('/');
      }catch{statusBox.textContent='Spojenie sa prerušilo. Skontroluj pripojenie a skús znova.';logout.disabled=false;}
    };
  }
  // The header lens and its search panel are the catalogue's rd-header-search (header-search.js): it opens
  // the panel on click, mouse hover or keyboard focus, keeps it while pointer or focus stay, closes it on Esc
  // and returns focus to the lens. The field keeps its text while the panel is closed.
  if(!routing)window.addEventListener('hashchange',()=>{
    if(!location.hash.startsWith('#/'))return;
    const next=resolveRoute(parseRoute(location.hash) || landingRoute());
    if(route && routeHash(next)===routeHash(route) && routeHash(next)===location.hash)return;
    go(next);
  });
  routing=true;
  // The first /state answer, just loaded, is offered once to the view drawn now (the first conversation
  // takes it instead of asking /state again). It exists only while the first route is drawn.
  window.nexusFirstState=Promise.resolve(db);
  try{
    // The address now open, not the one at load: Back or Forward may have changed it while /state loaded.
    go(location.hash.startsWith('#/') ? parseRoute(location.hash) || landingRoute() : landingRoute());
  }finally{delete window.nexusFirstState;}
}
if(token || verifyingAccess()){
  publicRisk.hidden=true;publicChoices.hidden=true;
  start().catch(e=>lockScreen(e.message));
}else presentWarning(start);
