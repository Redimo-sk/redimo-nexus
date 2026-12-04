// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const pane = document.querySelector('#content'), statusBox = document.querySelector('#status');
const fragment=location.hash.slice(1);
let token=sessionStorage.getItem('access') || '';
const resumeThread=fragment ? null : history.state?.managerThread;
history.replaceState(null, '', '/');
let db;
function add(parent, tag, value='') {
  const node=document.createElement(tag); node.textContent=value; parent.append(node); return node;
}
function addStudioHeading(parent,tag,text) {
  const heading=add(parent,tag);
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

async function request(path,data) {
  const response=await fetch(path,{method:data?'POST':'GET',headers:{'X-Nexus-Key':token,'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});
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
  if(path==='/vector-documents' && response.status===422){
    const why=(await response.json()).error;
    throw Error(why==='section_too_long'?'Text prekračuje 128 tokenov. Prilož kratší úsek.':'Skontroluj projekt, dokument a kódovanie UTF-8.');
  }
  if(response.status===503){
    const closed=await response.clone().json().catch(()=>({}));
    if(closed.error==='schema_unverified' && closed.state!=='unavailable')
      throw Error('Databáza nie je overená pre toto vydanie Nexusu. Čítanie aj zápis sú zastavené, kým správca nedokončí aktualizáciu.');
    throw Error('Databáza je dočasne nedostupná. Skús požiadavku neskôr.');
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
    if(path==='/onboarding' || path==='/provider-requests')throw denied;
  }
  // A 404 may carry a code (e.g. ai_messages_disabled); any other 404 stays a plain failure.
  const failed=response.status===404?await response.clone().json().catch(()=>null):null;
  const code=failed && typeof failed==='object' && typeof failed.error==='string'?failed.error:undefined;
  if(!response.ok) throw Object.assign(Error(response.status===403?'Otvor odkaz z aktuálneho spustenia.':'Zápis zlyhal. Skontroluj názov, hodnoty a väzby.'),{status:response.status,code});
  return response.json();
}
function formFor(action,extra,label) {
  const form=add(pane,'form');
  let requestId=crypto.randomUUID();
  form.oninput=()=>{requestId=crypto.randomUUID();};
  form.onsubmit=async event=>{
    event.preventDefault();
    try {
      const result=await request('/change',{...Object.fromEntries(new FormData(form)),...extra,action,request_id:requestId});
      db=await request('/state'); openItem(result.id); statusBox.textContent='';
    } catch(e){statusBox.textContent=e.message;}
  };
  return [form,()=>add(form,'button',label)];
}
function title(text){
  if(history.state?.managerThread)history.replaceState(null,'','/');
  delete pane.dataset.itemId;
  pane.replaceChildren();
  queueMicrotask(()=>document.dispatchEvent(new Event('nexus:navigated')));
  return addStudioHeading(pane,'h1',text);
}
function itemLink(item){
  const link=button(pane,item.name,()=>openItem(item.id));
  if(item.id!==db.first)link.dataset.userContent='';
}
function list(kind){
  title(db.kind.find(k=>k.code===kind).label);
  const items=db.item.filter(x=>x.kind===kind || (kind==='project' && x.project));
  if(db.mode==='owner-mariadb' && kind==='project'){
    const summary=add(pane,'p');
    request('/vector-documents',{op:'summary'}).then(v=>{summary.textContent='Schválené zdroje pre lokálne vyhľadávanie: '+v.approved;}).catch(()=>{summary.textContent='Počet schválených zdrojov je nedostupný.';});
  }
  if(kind==='project'){
    const section=add(pane,'section');
    import('/project-import.js').then(({projectImport})=>{
      if(section.isConnected)projectImport(section,{add,request,refresh:async()=>{db=await request('/state');list(kind);}});
    }).catch(()=>{section.textContent='Import projektov sa nepodarilo otvoriť.';});
  }
  for(const item of items)itemLink(item);
  if(!items.length)add(pane,'p','Zatiaľ bez záznamov.');
  if(kind==='subscription') {
    addStudioHeading(pane,'h2','Kalendár platieb');
    for(const s of [...db.subscription].sort((a,b)=>a.due.localeCompare(b.due))) {
      const item=db.item.find(i=>i.id===s.item);
      button(pane,s.due+' · '+item.name+' · '+s.minor_units+' najmenších menových jednotiek '+s.currency,()=>openItem(item.id)).dataset.userContent='';
    }
  }
  if(db.mode==='owner-mariadb' && kind==='chat')return;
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
  if(item.archived===false)history.replaceState({managerThread:id},'','/');
  if(id!==db.first){heading.dataset.userContent='';detail.dataset.userContent='';}
  const targets=new Set(db.link.filter(l=>l.a===id||l.b===id).map(l=>l.a===id?l.b:l.a));
  if(item.parent)targets.add(item.parent);
  for(const child of db.item.filter(x=>x.parent===id))targets.add(child.id);
  if(item.kind==='chat' && db.onboarding && id===db.first){
    renderFirstChat(item,heading,detail);
  } else if(item.kind==='chat'){
    addStudioHeading(pane,'h2','Rozhovor CEO');
    const history=add(pane,'div');
    function paintMessages(){
      history.replaceChildren();
      for(const msg of db.message.filter(m=>m.thread===id)){
        add(history,'p',msg.at+' UTC · CEO\n'+msg.body).dataset.userContent='';
        displayLocalRecipients(history,msg);displayChatFiles(history,msg);
        managerMessageAction(history,db.item.find(i=>i.id===id),msg,state=>{db=state;paintMessages();});
      }
    }
    paintMessages();
    if(item.archived){add(pane,'p','Archív manažéra · iba na čítanie');return;}
    const composer=add(pane,'form');
    const refreshIndex=item.project && db.mode==='owner-mariadb' ? projectSearch(pane,id) : ()=>{};
    composeChat(composer,id,state=>{db=state;paintMessages();refreshIndex();});
  }
  if(db.mode==='owner-mariadb')return;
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
    const choice=button(boxSwitch,label,()=>{preferredBox=name;showBox();});
    choice.dataset.nxBox=name;choice.setAttribute('aria-pressed','false');
  }
  workspaceMain.querySelector(':scope > .sidebar').before(boxSwitch);
  document.querySelector('#nav').addEventListener('click',event=>{
    if(event.target.closest('button')){preferredBox='context';showBox();}
  });
  document.querySelector('#search').addEventListener('keydown',event=>{
    if(event.key==='Enter'){preferredBox='context';showBox();}
  });
  // The conversation shortcut inside the context box opens the conversation box first.
  document.addEventListener('click',event=>{
    if(event.target instanceof Element && event.target.closest('.first-jump')){preferredBox='chat';showBox();}
  },true);
  document.addEventListener('nexus:navigated',showBox);
  const root=document.documentElement;
  // Sign-out label (WCAG 1.4.13): Escape dismisses it without moving focus; it stays
  // dismissed until the pointer and focus have left and the control is reached again.
  const logoutItem=document.querySelector('.rd-header__toolbar-item--logout');
  const logoutButton=document.querySelector('#nx-logout');
  if(logoutItem && logoutButton){
    // A dismissed label takes no pointer input, so hover cannot tell whether the pointer left.
    // Track the pointer position instead: the dismissal ends only once the pointer is outside
    // the icon and the label area (with its bridge) and focus has left the button.
    const logoutTip=logoutItem.querySelector('.nx-logout-tip');
    let pointer=null;
    const within=(r,x,y)=>x>=r.left && x<=r.right && y>=r.top && y<=r.bottom;
    const pointed=()=>{
      if(!pointer)return false;
      const t=logoutTip ? logoutTip.getBoundingClientRect() : null;
      return within(logoutItem.getBoundingClientRect(),pointer.x,pointer.y) ||
        (!!t && t.width>0 && within({left:t.left,right:t.right,top:t.top-8,bottom:t.bottom},pointer.x,pointer.y));
    };
    const restore=()=>{
      if('tipDismissed' in logoutItem.dataset && document.activeElement!==logoutButton && !pointed())
        delete logoutItem.dataset.tipDismissed;
    };
    document.addEventListener('pointermove',event=>{pointer={x:event.clientX,y:event.clientY};restore();},{passive:true});
    document.addEventListener('pointerout',event=>{if(!event.relatedTarget){pointer=null;restore();}},{passive:true});
    // During blur the button is no longer document.activeElement, so restore can run at once.
    logoutButton.addEventListener('blur',restore);
    // Capture phase: an open composer panel stops Escape from bubbling, the label must still close.
    document.addEventListener('keydown',event=>{
      if(event.key==='Escape' && (logoutItem.matches(':hover') || logoutButton.matches(':focus-visible')))
        logoutItem.dataset.tipDismissed='';
    },true);
  }
  const measure=()=>{
    for(const [name,node] of [['--nx-header-h',document.querySelector('header.rd-header')],['--nx-footer-h',document.querySelector('footer.rd-footer')]])
      if(node)root.style.setProperty(name,Math.ceil(node.getBoundingClientRect().height)+'px');
  };
  new ResizeObserver(measure).observe(document.querySelector('header.rd-header'));
  new ResizeObserver(measure).observe(document.querySelector('footer.rd-footer'));
  measure();showBox();
}
// Element that received focus when a switch hid the focused control; when a later render
// replaces it, focus follows into the shown box again instead of falling to the page body.
let boxFocus=null;
function showBox(){
  const chat=Boolean(pane.querySelector('.first-conversation'));
  const shown=preferredBox==='chat' && !chat ? 'context' : preferredBox;
  workspaceMain.dataset.nxBox=shown;
  for(const choice of boxSwitch.querySelectorAll('button')){
    choice.setAttribute('aria-pressed',String(choice.dataset.nxBox===shown));
    if(choice.dataset.nxBox==='chat')choice.hidden=!chat;
  }
  // Only the one-box layout hides boxes; keep keyboard focus inside what is shown.
  if(!boxSwitch.checkVisibility())return;
  const active=document.activeElement;
  const lost=!active || active===document.body ? Boolean(boxFocus && !boxFocus.isConnected) : !active.checkVisibility();
  if(lost)focusBox(shown);
}
function focusBox(shown){
  const box=shown==='nav' ? workspaceMain.querySelector(':scope > .sidebar') :
    shown==='chat' ? pane.querySelector('.first-conversation') : pane;
  const heading=[...(box?.querySelectorAll('h1, h2, h3') || [])].find(node=>node.checkVisibility());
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
function clearLogin(){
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
  let usable=false, login=false;
  try{
    if(allowPairOrigin()){
      const res=await fetch('/browser/status',{cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'});
      const state=res.ok && await res.json();
      usable=state.available===true && state.transport==='https';
      login=usable && state.ubuntu_login===true && !verifyingAccess();
    }
    pairStatus.textContent=login ? 'Prihlás sa osobným účtom vlastníka tohto servera Ubuntu.' : usable ? (expired?'Prístup vypršal. Zadaj nový kód z konzoly svojho servera.':'Zadaj kód z konzoly svojho servera Nexus.') :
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
  try{
    const body=JSON.stringify({username:loginForm.elements.username.value,password:loginForm.elements.password.value});
    loginForm.elements.password.value='';
    const res=await fetch('/browser/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body,cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'});
    if(res.status===200){await finishBrowserPair((await res.json()).session);return;}
    if(res.status===429)pairStatus.textContent='Príliš veľa pokusov. Počkaj a skús znova.';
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
  if(verifyingAccess() && !fragment){await showBrowserPair();return;}
  if(fragment.startsWith('ticket=')){
    const response=await fetch('/pair',{method:'POST',headers:{'X-Nexus-Key':fragment.slice(7)}});
    if(!response.ok && !token){await showBrowserPair(true);return;}
    if(response.ok){token=(await response.json()).session;sessionStorage.removeItem('nx-browser-session');}
  } else if(/^[A-Za-z0-9_-]{43}$/.test(fragment)){token=fragment;sessionStorage.removeItem('nx-browser-session');}
  if(!token){await showBrowserPair();return;}
  sessionStorage.setItem('access',token);
  await verifyRisk();
}
async function openCalendar(agent=null){
  try{
    const {showCalendar}=await import('/subscription-calendar.js');
    await showCalendar({pane,title,add,button,request},agent);
  }catch{statusBox.textContent='Kalendár sa nepodarilo načítať.';}
}
async function showAgentReadiness(container) {
  try {
    const {renderReadiness}=await import('/agent-readiness.js');
    if(container.isConnected) renderReadiness(container,{add,button,request,openThread:async id=>{db=await request('/state');openItem(id);},calendar:openCalendar});
  } catch {
    if(container.isConnected) {
      container.replaceChildren();
      add(container,'p','Prehľad agentov sa nepodarilo načítať.');
      button(container,'Obnoviť stav',()=>showAgentReadiness(container));
    }
  }
}
async function openWorkspace(){
  db=await request('/state');
  workspaceBoxes();
  for(const k of db.kind)button(document.querySelector('#nav'),k.label,()=>list(k.code));
  if(db.mode==='owner-mariadb') button(document.querySelector('#nav'),'Kalendár platieb',()=>openCalendar());
  if(db.mode==='owner-mariadb') button(document.querySelector('#nav'),'Organizácia',async()=>{
    title('Organizácia');
    const panel=add(pane,'section');
    try{
      const {showOrganization}=await import('/organization-register.js');
      if(panel.isConnected)await showOrganization(panel,{add,button,request,first:db.first,openItem:async id=>{
        try{
          const latest=await request('/state');
          if(!panel.isConnected)return;
          if(!latest.item.some(item=>item.id===id))throw Error();
          db=latest;openItem(id);
        }catch{if(panel.isConnected)statusBox.textContent='Register sa nepodarilo načítať.';}
      }});
    }catch{if(panel.isConnected)add(panel,'p','Register sa nepodarilo načítať.');}
  });
  if(db.mode==='owner-mariadb')button(document.querySelector('#nav'),'Prehľad ekosystému',async()=>{
    const {overview}=await import('/owner-overview.js');
    overview({pane,title,add,button,request});
  });
  if(db.mode==='owner-mariadb') button(document.querySelector('#nav'),'Agenti',()=>{
    title('Agenti');
    showAgentReadiness(add(pane,'div'));
  });
  button(document.querySelector('#nav'),'Dizajnový katalóg',async()=>{
    try {
      const {showCatalog}=await import('/design-catalog.js');
      await showCatalog({pane,title,add,addStudioHeading,request});
    } catch {statusBox.textContent='Katalóg sa nepodarilo otvoriť.';}
  });
  document.querySelector('#search').oninput=e=>{
    title('Výsledky hľadania');const q=e.target.value.toLocaleLowerCase();
    for(const i of db.item.filter(i=>(i.name+' '+i.detail).toLocaleLowerCase().includes(q)))itemLink(i);
  };
  if(devicePair.hasGrant() || sessionStorage.getItem('nx-browser-session')==='1'){
    // Sign out lives at the end of the header toolbar; it disconnects this paired or signed-in browser.
    const logout=document.querySelector('#nx-logout');
    logout.hidden=false;
    logout.onclick=async()=>{
      // A hidden, disabled or consent-covered control must not act, even when activated by script.
      if(logout.hidden || logout.disabled || !logout.checkVisibility() || document.body.hasAttribute('data-risk-pending'))return;
      logout.disabled=true;
      try{
        const result=await fetch('/browser/logout',{method:'POST',headers:{'X-Nexus-Key':token},
          redirect:'error',cache:'no-store',referrerPolicy:'no-referrer'});
        if(!result.ok && result.status!==403)throw Error();
        sessionStorage.removeItem('access');sessionStorage.removeItem('nx-browser-session');
        location.replace('/');
      }catch{statusBox.textContent='Spojenie sa prerušilo. Skontroluj pripojenie a skús znova.';logout.disabled=false;}
    };
  }
  openItem(db.item.find(i=>i.id===resumeThread && i.archived===false)?.id ?? db.first ?? 2);
}
if(token || verifyingAccess()){
  publicRisk.hidden=true;publicChoices.hidden=true;
  start().catch(e=>lockScreen(e.message));
}else presentWarning(start);
