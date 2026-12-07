// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
function terminalUnavailableText(reason) {
  if(reason==='terminal_origin_unavailable')return 'Terminál sa cez toto pripojenie zatiaľ nedá otvoriť, ostatné časti konzoly fungujú ďalej.';
  if(reason==='cockpit_unavailable')return 'Služba terminálu Cockpit na serveri nie je pripravená. Po jej sprevádzkovaní obnov stav.';
  return 'Terminál nie je dostupný. Obnov stav a skús znova.';
}

function renderFirstChat(item, heading, detail) {
  function block(parent, tag, className, value) {
    const node=add(parent,tag,value);
    node.className=className;
    return node;
  }
  const workspace=block(pane,'div','first-workspace');
  const left=block(workspace,'div','first-context');
  const identity=block(left,'div','first-identity');
  identity.append(heading,detail);
  const setupPanel=block(left,'div','first-setup first-glass');
  if(db.mode==='owner-mariadb') {
    const readiness=block(left,'details','first-glass nx-readiness-disclosure');
    add(readiness,'summary','Dostupnosť a limity agentov');
    const readinessBody=add(readiness,'div');
    readiness.addEventListener('toggle',()=>{
      if(readiness.open && !readinessBody.hasChildNodes()) showAgentReadiness(readinessBody);
    });
  }
  const goalPane=block(left,'div','first-goal first-glass');
  addStudioHeading(goalPane,'h2','Hlavný cieľ');
  const goalText=block(goalPane,'p','first-goal-text','Načítava sa…');
  const goalPhase=block(goalPane,'p','first-phase');
  goalPhase.setAttribute('role','status');
  const currentWork=add(goalPane,'p');
  currentWork.hidden=true;
  const question=add(goalPane,'details');
  add(question,'summary','Otázka agenta');
  const questionText=add(question,'p');
  questionText.dataset.userContent='';
  question.hidden=true;
  const editor=add(goalPane,'details');
  editor.hidden=true;
  add(editor,'summary','Upraviť cieľ');
  const goalForm=add(editor,'form');
  const goalInput=field(goalForm,'Smerovanie vlastníka','goal');
  goalInput.maxLength=240;
  goalInput.required=true;
  const goalActions=block(goalForm,'div','first-actions');
  const saveGoal=add(goalActions,'button','Uložiť cieľ');
  const resetGoal=button(goalActions,'Použiť cieľ zo zadania',()=>writeGoal(null));
  const goalFeedback=add(goalForm,'p');
  goalFeedback.setAttribute('role','status');

  const chat=block(workspace,'div','first-conversation first-glass');
  chat.setAttribute('role','region');
  const chatTitle=addStudioHeading(chat,'h2','Rozhovor CEO');
  chatTitle.id='first-chat-title';
  chatTitle.tabIndex=-1;
  const jump=block(identity,'a','first-jump','Prejsť na rozhovor');
  jump.href='#first-chat-title';
  jump.onclick=event=>{
    event.preventDefault();
    chatTitle.focus({preventScroll:true});
    chat.scrollIntoView({block:'start'});
  };
  chat.setAttribute('aria-labelledby',chatTitle.id);
  const log=block(chat,'div','first-log');
  log.tabIndex=0;
  log.setAttribute('role','region');
  log.setAttribute('aria-label','História rozhovoru');
  const handbook=block(log,'details','first-handbook');
  handbook.hidden=true;
  const handbookTitle=add(handbook,'summary','');
  const handbookContent=add(handbook,'div','');
  handbookTitle.dataset.userContent=handbookContent.dataset.userContent='';
  renderStartGuide(log);
  const transcript=block(log,'div','first-transcript');
  const feedStatus=block(chat,'p','first-feed-status');
  feedStatus.setAttribute('role','status');
  const composer=block(chat,'form','first-composer');
  const names=Object.fromEntries((db.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name]));
  const taskLabels={sending:'Odosielanie · čaká sa na odpoveď',answered:'Agent odpovedal',uncertain:'Výsledok nepotvrdený',not_sent:'Zadanie sa neodoslalo. Skontroluj dostupnosť agenta.'};
  const phaseLabels={direction:'Smerovanie vlastníka čaká na pridelenie.',sending:'Čaká sa na odpoveď agenta.',uncertain:'Výsledok nepotvrdený',not_sent:'Zadanie sa neodoslalo. Skontroluj dostupnosť agenta.',answered:'Agent odpovedal',awaiting_owner:'Agent čaká na odpoveď vlastníka.'};
  let goal=null, editRevision=0, pendingGoal=null, busyGoal=false;
  let latest=null, notesKey='', historyKey='', pendingSnapshot=null, pendingSync=null, timer;
  const noteEntries=new Map();
  const attemptEntries=[];
  let ownerMessages=db.message.filter(row=>row.thread===item.id);
  const alive=()=>workspace.isConnected;
  let goalKey='';
  function paintGoal(next) {
    const key=JSON.stringify(next);
    if(key===goalKey)return;
    goalKey=key;
    goal=next;
    const owner=goal.source==='owner';
    goalText.toggleAttribute('data-user-content',owner);
    goalText.textContent=goal.text || 'Zatiaľ bez zadaného cieľa.';
    const providers=[...new Set((goal.tasks || []).map(task=>names[task.provider] || task.provider))].join(', ');
    goalPhase.replaceChildren();
    if(providers && goal.phase!=='direction')add(goalPhase,'strong',providers+' · ');
    if(phaseLabels[goal.phase])add(goalPhase,'span',phaseLabels[goal.phase]);
    currentWork.hidden=!(owner && goal.phase==='direction' && goal.task_text);
    if(!currentWork.hidden){
      currentWork.replaceChildren();
      add(currentWork,'strong',(providers || 'Agent')+' · ');
      add(currentWork,'span',goal.task_text);
      if(phaseLabels[goal.work_phase]){
        add(currentWork,'br'); add(currentWork,'span',phaseLabels[goal.work_phase]);
      }
    }
    question.hidden=!goal.context?.text;
    questionText.textContent=goal.context?.text || '';
    editor.hidden=false;
    resetGoal.hidden=!owner;
    if(!editor.open)editRevision=goal.revision;
  }
  editor.addEventListener('toggle',()=>{
    if(!editor.open || !goal)return;
    editRevision=goal.revision;
    goalInput.value=goal.source==='owner' ? goal.text : '';
    pendingGoal=null;
    goalFeedback.textContent='';
  });
  async function writeGoal(text) {
    if(busyGoal || !goal)return;
    busyGoal=true;
    saveGoal.disabled=resetGoal.disabled=true;
    if(!pendingGoal || pendingGoal.expected_revision!==editRevision || pendingGoal.text!==text)
      pendingGoal={request_id:crypto.randomUUID(),expected_revision:editRevision,text};
    try {
      const updated=await request('/goal',pendingGoal);
      if(!alive())return;
      editor.open=false;
      pendingGoal=null;
      paintGoal(updated);
    } catch(e) {
      if(!alive())return;
      if(e.status===409){
        try {
          paintGoal(await request('/goal'));
          editRevision=goal.revision;
          pendingGoal=null;
          goalFeedback.textContent='Cieľ sa medzitým zmenil. Skontroluj aktuálny cieľ pred uložením.';
        } catch {goalFeedback.textContent=e.message;}
      } else goalFeedback.textContent=e.message;
    } finally {busyGoal=false;saveGoal.disabled=resetGoal.disabled=false;}
  }
  goalForm.onsubmit=event=>{event.preventDefault();const text=goalInput.value.trim();if(text)writeGoal(text);};

  function paintTranscript() {
    if(typeof latest?.guide==='string' && handbook.dataset.revision!==String(latest.guide_revision)){
      const [heading,...paragraphs]=latest.guide.split('\n\n');
      handbookTitle.textContent=heading;
      handbookContent.replaceChildren();
      for(const paragraph of paragraphs)add(handbookContent,'p',paragraph);
      handbook.dataset.revision=String(latest.guide_revision);
      handbook.hidden=false;
    }
    const attempts=latest?.attempts || [];
    const nextNotes=JSON.stringify(ownerMessages);
    const nextHistory=JSON.stringify([attempts,!ownerMessages.length && !attempts.length && !!latest]);
    if(nextNotes===notesKey && nextHistory===historyKey)return;
    const keepNotes=ownerMessages.length>0 && nextNotes===notesKey;
    const wasBottom=log.scrollHeight-log.scrollTop-log.clientHeight<24;
    const oldTop=log.scrollTop;
    const hadRows=transcript.querySelector('article')!==null;
    const focused=document.activeElement;
    const focusKey=transcript.contains(focused)?focused.closest('article')?.dataset.eventId:null;
    if(keepNotes){
      for(const entry of attemptEntries)entry.remove();
    }else noteEntries.clear();
    attemptEntries.length=0;
    notesKey=nextNotes;
    historyKey=nextHistory;
    const events=ownerMessages.map(row=>({at:row.at,key:'m'+row.id,row,kind:'note'}));
    for(const row of attempts){
      events.push({at:row.submitted_at,key:row.request_id+'-brief',row,kind:'brief'});
      events.push({at:row.answered_at || row.submitted_at,key:row.request_id,row,kind:'answer'});
    }
    events.sort((a,b)=>(chatTime(a.at).valueOf() || 0)-(chatTime(b.at).valueOf() || 0));
    const content=document.createDocumentFragment();
    const latestOwnerMessage=events.findLast(event=>event.kind==='note')?.row;
    for(const event of events) {
      const row=event.row;
      // Insert updated onboarding history around the mounted messages and their replies.
      if(keepNotes && event.kind==='note'){
        noteEntries.get(row.id).before(content);
        continue;
      }
      if(event.kind==='answer'){
        const slot=(db.l0_providers || []).find(item=>item.provider_key===row.provider);
        const method=slot?.access?.methods.find(item=>item.id===row.access_method);
        const answer=chatEntry(content,row.status==='not_sent'?'system':'agent',row.status==='not_sent'?'Nexus':(row.runtime_app || names[row.provider] || row.provider)+' · '+(method?.label_sk || (row.mode==='subscription'?(row.provider==='codex'?'ChatGPT':'Predplatné'):'API')),chatTime(row.answered_at));
        attemptEntries.push(answer);
        answer.dataset.eventId=event.key;
        if(row.reply && row.status!=='not_sent')chatAddress(answer,'CEO');
        if(Number.isSafeInteger(row.task_id) && row.task_id>0){
          const label=add(answer,'small');
          add(label,'span','Úloha');label.append(' #'+row.task_id);
        }
        if(row.reply)renderAgentMessage(add(answer,'div'),row.reply);
        else add(answer,'p',taskLabels[row.status] || 'Výsledok nepotvrdený');
      } else {
        const ownerEntry=chatEntry(content,'owner','CEO',chatTime(event.at));
        if(event.kind==='note')noteEntries.set(row.id,ownerEntry);
        else attemptEntries.push(ownerEntry);
        ownerEntry.dataset.eventId=event.key;
        block(ownerEntry,'p','first-owner-text',event.kind==='brief'?row.brief:row.body).dataset.userContent='';
        if(row.recipients?.length)showChatRecipients(ownerEntry,row);
        else if(event.kind==='brief' && row.provider)chatAddress(ownerEntry,names[row.provider] || row.provider);
        else if(row.draft_for){
          chatAddress(ownerEntry,names[row.draft_for] || row.draft_for);
          add(ownerEntry,'p','Koncept je uložený v tomto Nexuse. Agent ho zatiaľ nedostal.');
        }
        if(event.kind==='note'){
          displayChatFiles(ownerEntry,row);
          managerMessageAction(ownerEntry,item,row,null,row===latestOwnerMessage);
        }
      }
    }
    if(!events.length)add(content,'p',latest?'Zatiaľ bez správ.':'Načítava sa…');
    if(keepNotes)transcript.append(content);
    else transcript.replaceChildren(content);
    if(focusKey && !focused.isConnected){
      const previous=[...transcript.children].find(el=>el.dataset.eventId===focusKey);
      (previous?.querySelector('[tabindex]') || log).focus({preventScroll:true});
    }
    log.scrollTop=oldTop;
    if(hadRows && wasBottom){
      const last=transcript.lastElementChild;
      if(last)log.scrollTop=Math.min(log.scrollHeight-log.clientHeight, Math.max(oldTop,last.getBoundingClientRect().top-log.getBoundingClientRect().top+log.scrollTop));
    }
  }
  function snapshot() {
    if(!pendingSnapshot)pendingSnapshot=request('/onboarding').then(data=>{
      if(alive()){latest=data;paintTranscript();wizard.updateTeam(data);}
      return data;
    }).catch(error=>{
      if(alive())wizard.updateTeam(null);
      throw error;
    }).finally(()=>{pendingSnapshot=null;});
    return pendingSnapshot;
  }
  let stateRead=0,appliedState=0;
  async function readState(){
    const seq=++stateRead, state=await request('/state');
    if(alive() && seq>=appliedState){
      appliedState=seq;
      messageComposer.updateMembers(state);
      const updated=state.item?.find(row=>row.id===item.id);
      if(updated){
        const cached=db.item.find(row=>row.id===item.id);
        if(item.name!==updated.name)heading.firstElementChild.textContent=updated.name;
        if(item.detail!==updated.detail)detail.textContent=updated.detail;
        Object.assign(item,{name:updated.name,detail:updated.detail});
        if(cached && cached!==item)Object.assign(cached,{name:updated.name,detail:updated.detail});
      }
    }
    return state;
  }
  async function sync() {
    if(pendingSync || !alive())return pendingSync;
    clearTimeout(timer);
    const priorRevision=goal?.revision;
    wizard.reload();
    pendingSync=Promise.allSettled([snapshot(),request('/goal'),readState()]).then(([history,current,state])=>{
      if(!alive())return;
      if(current.status==='fulfilled'){
        if(!goal || current.value.revision>=goal.revision)paintGoal(current.value);
      } else if(!goal || goal.revision===priorRevision){
        goalKey='';
        if(!goal)goalText.textContent='Cieľ sa nepodarilo načítať.';
        goalPhase.textContent='Stav cieľa sa nepodarilo overiť.';
      }
      if(state.status==='fulfilled'){
        ownerMessages=state.value.message.filter(row=>row.thread===item.id);
        paintTranscript();
      }
      feedStatus.textContent=history.status==='rejected' || state.status==='rejected'?'Históriu sa nepodarilo obnoviť.':'';
    }).finally(()=>{
      pendingSync=null;
      if(alive())timer=setTimeout(sync,latest?.attempts.some(row=>row.status==='sending')?3000:15000);
    });
    return pendingSync;
  }
  const messageComposer=composeChat(composer,item.id,state=>{
    db.message=state.message;
    ownerMessages=db.message.filter(row=>row.thread===item.id);
    paintTranscript();
    log.scrollTop=log.scrollHeight;
  },key=>{
    // In the one-box layout the manager settings live in the context box: show it, then keep focus on the account.
    const opened=wizard.openManagerSettings(key);
    const box=document.querySelector('.nx-box-switch button[data-nx-box=context]');
    if(opened && box?.checkVisibility() && box.getAttribute('aria-pressed')!=='true'){
      box.click();setupPanel.querySelector('.manager-settings [name=manager_account]')?.focus();
    }
    return opened;
  });
  const events=new AbortController();
  const removed=new MutationObserver(()=>{
    if(alive())return;
    events.abort();clearTimeout(timer);removed.disconnect();
  });
  removed.observe(pane,{childList:true});
  window.addEventListener('focus',sync,{signal:events.signal});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)sync();},{signal:events.signal});
  const parking=add(setupPanel,'div');parking.hidden=true;
  const accounts=new Map();
  let active=null;
  function park(){
    if(!active)return;
    const credential=active.node.querySelector('input[name=credential]');
    if(credential)credential.value='';
    active.ui.migration(false);parking.append(active.node);active=null;
  }
  const wizard=showSetupFlow(setupPanel,{
    park,snapshot,messagePrepared:sync,nominations:keys=>messageComposer.nominations(keys),
    mount(parent,key,migration=false){
      park();
      let account=accounts.get(key);
      if(!account){
        const node=add(parent,'div');
        const ui=showOnboarding(node,{snapshot,openTerminal:()=>ownerTerminal?.open(document.activeElement),
          openClaudeManagerTerminal:source=>ownerTerminal?.openManager(source),terminalRoute:()=>ownerTerminal?.routeState() ?? 'unknown',noteTerminalStatus:state=>ownerTerminal?.noteRoute(state),connectionState:()=>wizard.reload(true),
          hasTeam:()=>wizard.hasTeam(),openTeam:()=>wizard.openTeam(),
          allowsProvider:provider=>wizard.allowsProvider(provider)},key);
        account={node,ui};accounts.set(key,account);
      }else parent.append(account.node);
      active=account;active.ui.migration(migration);return active.ui;
    },
    completed:readState,
    project(){list('project');pane.querySelector('input[name=name]')?.focus();}
  });
  paintTranscript();
  sync();
}

function renderStartGuide(chat){
  const startGuide=add(chat,'details');
  startGuide.className='first-handbook';
  startGuide.lang='sk';
  add(startGuide,'summary','Ako spravovať ekosystém');
  const topics=add(startGuide,'div');
  topics.lang='sk';
  topics.dataset.userContent='';
  let topicsState='idle';
  startGuide.ontoggle=async()=>{
    if(!startGuide.open || topicsState!=='idle')return;
    topicsState='loading';
    topics.textContent='Načítava sa…';
    try{
      const data=await request('/handbook');
      if(!Array.isArray(data.topics) || !data.topics.length)throw Error('empty handbook');
      topics.replaceChildren();
      const {renderTopics}=await import('/owner-overview.js');
      renderTopics(topics,data.topics,add);
      topicsState='loaded';
    }catch{
      topicsState='idle';
      topics.textContent='Príručka sa nenačítala. Zatvor ju a znova otvor.';
    }
  };
}

// Serialize opening and revoking the browser grant across remounts within this tab.
let terminalOperation=Promise.resolve();
function queueTerminal(operation){
  const next=terminalOperation.then(operation);
  terminalOperation=next.catch(()=>{});
  return next;
}
let ownerTerminal=null;
function authorizedTerminal(){
  if(!token || db?.mode!=='owner-mariadb')return;
  if(ownerTerminal?.matches(token)){ownerTerminal.sync();ownerTerminal.prepare();return;}
  endOwnerTerminal();
  ownerTerminal=createOwnerTerminal(token);
  ownerTerminal.sync();
  ownerTerminal.prepare();
}
function endOwnerTerminal(){
  ownerTerminal?.dispose();
  ownerTerminal=null;
}
// The round lens button (44 px). The terminal toolbar uses it for its icons.
function lensIcon(parent,glyph,label,fn){
  const b=button(parent,'',fn);
  b.className='nx-terminal-icon';b.setAttribute('aria-label',label);b.title=label;
  add(b,'span',glyph).setAttribute('aria-hidden','true');
  return b;
}
// The one control that folds and unfolds a panel from its edge: the terminal and the left box.
// It starts folded; its owner keeps aria-expanded and the label current.
function panelToggle(parent,label,controls,fn){
  const b=lensIcon(parent,'❯',label,fn);
  b.setAttribute('aria-expanded','false');
  b.setAttribute('aria-controls',controls);
  return b;
}
function createOwnerTerminal(session){
  const host=document.body;
  const icon=lensIcon;
  const trigger=panelToggle(host,'Terminál Ubuntu','nx-terminal',()=>panel.hidden?open(trigger):dismiss());
  trigger.classList.add('nx-terminal-tab');
  const panel=add(host,'div');
  // The console CSS (site-studio.css, @layer base) forces every [hidden] to display:none !important,
  // which beats an unlayered override and would collapse the terminal viewport to 0x0. The panel
  // therefore keeps its box while closed: closed = data-closed (visibility hidden, no pointer
  // events) + inert; panel.hidden reads and writes that state.
  Object.defineProperty(panel,'hidden',{configurable:true,
    get(){return panel.hasAttribute('data-closed');},set(value){panel.toggleAttribute('data-closed',!!value);}});
  panel.className='nx-terminal-panel'; panel.id='nx-terminal';panel.hidden=true;panel.inert=true;
  panel.setAttribute('role','region');panel.setAttribute('aria-label','Terminál Ubuntu');
  const toolbar=add(panel,'div');toolbar.className='nx-terminal-toolbar';
  const tabs=add(toolbar,'div');tabs.className='nx-terminal-tabs';
  tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Terminál Ubuntu');
  const plus=icon(toolbar,'+','Nové okno terminálu',()=>visitNew(null));
  const rename=icon(toolbar,'✎','Premenovať okno terminálu',()=>editName(selected));
  const minus=icon(toolbar,'×','Ukončiť vybrané okno terminálu',()=>closeWindow(selected));
  const life=new AbortController();
  const events={signal:life.signal};
  // Without a terminal route (no terminal origin on this connection) nothing offers the terminal.
  // One route state for the drawer and the onboarding buttons: unknown until the first status answer.
  let chat,threadId,opener,editing,scrollBefore,selected,number=0,routeMissing=false,routeKnown=false;
  function noteRoute(state){
    const missing=state?.available!==true && state?.reason==='terminal_origin_unavailable';
    const changed=!routeKnown || missing!==routeMissing;
    const restored=routeMissing && !missing;
    routeKnown=true;routeMissing=missing;
    if(missing)hide(false);else if(restored)sync();
    if(changed)document.dispatchEvent(new CustomEvent('nexus:terminal-route'));
  }
  const windows=[];
  let loginPopup=null;
  const valid=()=>!life.signal.aborted && token===session;
  const unlocked=()=>valid() && !host.hasAttribute('data-risk-pending');
  function cancelLoginPopup(){
    if(!loginPopup)return;
    clearTimeout(loginPopup.timer);
    loginPopup.port.postMessage({type:'nexus-terminal-popup-unavailable'});
    loginPopup.port.close();
    loginPopup=null;
  }
  life.signal.addEventListener('abort',cancelLoginPopup,{once:true});
  // The terminal keeps the authorization URL private. The console opens only its
  // fixed launcher page and puts the two terminal-origin documents in contact.
  window.addEventListener('message',event=>{
    if(!unlocked() || !selected?.frame || selected.purpose!=='claude_manager' ||
       event.origin!==selected.origin || panel.hidden)return;
    if(event.data?.type==='nexus-terminal-claude-link-ready'){
      const request=loginPopup;
      if(!request || event.source!==request.popup || selected!==request.owner)return;
      clearTimeout(request.timer);
      loginPopup=null;
      request.popup.postMessage({type:'nexus-terminal-claude-link-port'},selected.origin,[request.port]);
      return;
    }
    if(event.source!==selected.frame.contentWindow || event.data?.type!=='nexus-terminal-open-claude' ||
       event.ports.length!==1)return;
    const port=event.ports[0];
    const popup=navigator.userActivation.isActive && !loginPopup &&
      window.open(selected.origin+'/terminal/claude-link','_blank');
    if(!popup){
      port.postMessage({type:'nexus-terminal-popup-unavailable'});port.close();return;
    }
    loginPopup={popup,port,owner:selected,timer:setTimeout(cancelLoginPopup,10000)};
  },events);
  function revoke(windowId){
    if(!/^[a-f0-9]{16}$/.test(windowId))return Promise.resolve();
    return queueTerminal(()=>fetch('/terminal/close',{method:'POST',credentials:'same-origin',keepalive:true,
      redirect:'error',headers:{'X-Nexus-Key':session,'Content-Type':'application/json'},
      body:JSON.stringify({window:windowId})}));
  }
  function safeTitle(value){
    return [...value.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu,'').trim()].slice(0,80).join('');
  }
  function revealTab(node){
    if(panel.hidden || node.hidden)return;
    const strip=tabs.getBoundingClientRect(), rect=node.getBoundingClientRect();
    const delta=rect.left<strip.left?rect.left-strip.left:Math.max(0,rect.right-strip.right);
    if(delta)tabs.scrollBy({left:delta,behavior:'instant'});
  }
  function paintNames(){
    const titles=windows.map(w=>w.manual || w.osTitle);
    for(const [index,w] of windows.entries()){
      const title=titles[index];
      const duplicate=title && titles.some((other,i)=>i!==index && other===title);
      w.marker.hidden=!(duplicate || (!title && windows.length>1));
      w.label.hidden=!title;
      w.label.textContent=title;
      const name=title ? (duplicate ? w.marker.id+' '+w.label.id : w.label.id) : w.fallback.id;
      w.tab.setAttribute('aria-labelledby',name);
      w.tab.title=title || '';
    }
    if(selected && windows.includes(selected))revealTab(selected.tab);
  }
  function sendNameEditing(window,active){
    if(window.frame && window.origin)window.frame.contentWindow?.postMessage(
      {type:'nexus-terminal-name-editing',active},window.origin);
  }
  function finishName(save){
    if(!editing)return;
    const {w,input}=editing;editing=null;
    for(const entry of windows)sendNameEditing(entry,false);
    const title=safeTitle(input.value);
    if(save && workspace && title!==w.manual)enqueue(()=>change({action:'rename',id:w.stableId,title}));
    else if(save)w.manual=title;
    input.remove();w.tab.hidden=false;paintNames();
  }
  function editName(w){
    if(!w)return;
    finishName(false);
    const input=document.createElement('input');input.type='text';input.maxLength=160;
    input.enterKeyHint='done';input.className='nx-terminal-name';input.setAttribute('aria-label','Premenovať okno terminálu');
    input.value=w.manual || w.osTitle || '';
    w.tab.before(input);w.tab.hidden=true;editing={w,input};
    for(const entry of windows)sendNameEditing(entry,true);
    input.onkeydown=e=>{
      if(e.key==='Enter'||e.key==='Escape'){
        e.preventDefault();e.stopPropagation();finishName(e.key==='Enter');w.tab.focus();
      }
    };
    input.onblur=event=>{
      if(editing?.input!==input)return;
      if(event.relatedTarget && !windows.some(entry=>entry.frame===event.relatedTarget)){finishName(true);return;}
      // A child frame moving focus across origins reports no relatedTarget.
      setTimeout(()=>{
        if(editing?.input!==input || !document.hasFocus())return;
        if(windows.some(entry=>entry.frame===document.activeElement))input.focus({preventScroll:true});
        else if(document.activeElement!==input)finishName(true);
      },0);
    };
    input.focus({preventScroll:true});input.select();revealTab(input);
  }
  window.addEventListener('message',event=>{
    if(!valid() || event.data?.type!=='nexus-terminal-title' || typeof event.data.title!=='string')return;
    const w=windows.find(item=>item.origin===event.origin && item.frame && item.frame.contentWindow===event.source);
    if(w){w.osTitle=safeTitle(event.data.title.slice(0,1024));paintNames();}
  },events);
  function selectWindow(window,focus=false){
    finishName(false);selected=window;
    paintNames();
    for(const entry of windows){
      const on=entry===selected;
      // Background windows keep their viewport size too (same closed marker as the panel, no [hidden]).
      entry.view.toggleAttribute('data-closed',!on);entry.view.inert=!on;entry.tab.tabIndex=on?0:-1;
      entry.tab.setAttribute('aria-selected',String(on));
    }
    plus.disabled=windows.length>=6;minus.disabled=rename.disabled=!window;
    if(focus)(window?.tab || plus).focus({preventScroll:true});
    if(window)revealTab(window.tab);
  }
  // Only an explicit visit may move keyboard focus into the remote surface.
  // Background preparation, theme changes and toolbar navigation never request it.
  function enterWindow(w){
    if(panel.hidden || !w || selected!==w)return;
    if(!w.frame){
      w.tab.focus({preventScroll:true});
      w.focusWhenReady=true;
      return;
    }
    w.frame.focus({preventScroll:true});
    w.frame.contentWindow?.postMessage({type:'nexus-terminal-focus'},w.origin);
  }
  function focusSelection(target,enter){
    const from=document.activeElement,until=performance.now()+800;
    function focusVisible(){
      if(!unlocked() || panel.hidden || selected!==target || document.activeElement!==from)return;
      const control=target?.tab || plus;
      if(getComputedStyle(control).visibility!=='visible'){
        if(performance.now()<until)requestAnimationFrame(focusVisible);
        return;
      }
      control.focus({preventScroll:true});
      if(enter)enterWindow(target);
    }
    focusVisible();
  }
  async function closeWindow(window){
    if(workspace && window){
      return enqueue(async()=>{if(await change({action:'close',id:window.stableId}))(selected?.tab || plus).focus({preventScroll:true});});
    }
    if(!window || window.closing)return;
    if(!windows.includes(window))return;
    window.closing=true;
    if(window.id){
      try{
        const response=await revoke(window.id);
        if(!response.ok)throw Error('window closure');
      }catch{
        window.closing=false;
        window.status.textContent='Ukončenie okna sa nepodarilo overiť. Skús znova.';
        return;
      }
    }

    if(!valid())return;
    const i=windows.indexOf(window);
    windows.splice(i,1);window.tab.remove();window.view.remove();
    selectWindow(selected===window?windows[Math.min(i,windows.length-1)]:selected,true);
    sync();
  }
  function createWindow(focus=false,purpose=null,stableId=null,initialState){
    if(windows.length>=6 || !unlocked())return;
    const seq=++number;
    const tab=button(tabs,'',()=>{
      visitWindow(window,true);
    });
    const glyph=add(tab,'span','❯_');glyph.setAttribute('aria-hidden','true');
    const marker=add(tab,'span',String(seq));marker.id='nx-term-number-'+seq;
    const label=add(tab,'span');label.id='nx-term-label-'+seq;label.dataset.userContent='';
    const fallback=add(tab,'span');fallback.className='sr-only';fallback.id='nx-term-a11y-'+seq;
    add(fallback,'span','Terminál');fallback.append(document.createTextNode(' '+seq));
    tab.id='nx-term-tab-'+seq;tab.setAttribute('role','tab');
    const view=add(panel,'div');view.className='nx-terminal-view';
    view.id='nx-term-pane-'+seq;view.setAttribute('role','tabpanel');view.setAttribute('aria-labelledby',tab.id);
    tab.setAttribute('aria-controls',view.id);
    const status=add(view,'p');status.setAttribute('role','status');
    const retry=button(view,'Obnoviť stav',()=>prepare(window));
    retry.hidden=true;
    const window={tab,view,status,retry,purpose,stableId,frame:null,id:null,pending:false,marker,label,fallback,manual:'',osTitle:''};
    windows.push(window);if(!stableId)selectWindow(window,focus);
    if(focus)enterWindow(window);
    tab.onkeydown=event=>{
      const i=windows.indexOf(window),n=windows.length;
      const next={ArrowLeft:(i+n-1)%n,ArrowRight:(i+1)%n,Home:0,End:n-1}[event.key];
      if(next!==undefined){event.preventDefault();visitWindow(windows[next],false);}
      if(event.key==='F2'){event.preventDefault();editName(window);}
      if(event.key==='Delete'){event.preventDefault();closeWindow(window);}
    };
    if(!stableId)prepare(window,initialState);
    return window;
  }
  function sendTheme(window){
    if(!window.frame || !window.origin)return;
    const value=document.documentElement.dataset.theme;
    const theme=value==='hc'?'high-contrast':value==='dark'?'dark':'light';
    const style=getComputedStyle(document.documentElement);
    const colors=Object.fromEntries(['paper','ink','muted','line','link','focus'].map(
      name=>[name,style.getPropertyValue('--studio-'+name).trim()]));
    window.frame.contentWindow?.postMessage({type:'nexus-terminal-theme',theme,colors},window.origin);
  }
  const themes=new MutationObserver(()=>windows.forEach(sendTheme));
  themes.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  async function prepare(window,initialState){
    if(!window || window.frame || window.pending || !unlocked())return;
    window.pending=true;
    const live=()=>valid() && windows.includes(window);
    const status=window.status;
    window.retry.setAttribute('aria-disabled','true');
    status.textContent='Načítava sa…';
    try{
      const state=initialState || await request('/terminal/status');
      if(!live() || !unlocked())return;
      noteRoute(state);
      if(state.available!==true){
        status.textContent=terminalUnavailableText(state.reason);
        window.retry.hidden=false;
        return;
      }
      if(window.purpose && !state.purposes?.includes(window.purpose)){
        status.textContent='Pripojenie zatiaľ nie je dostupné.';window.retry.hidden=false;return;
      }
      const terminal=new URL(state.origin);
      if(terminal.protocol!=='https:' || terminal.origin!==state.origin || terminal.origin===location.origin ||
         location.protocol!=='https:' || (terminal.port!==location.port && terminal.hostname!==location.hostname))throw Error('terminal origin');
      const result=await queueTerminal(()=>{
        if(!live() || !unlocked())return null;
        return request('/terminal/open',window.stableId?{workspace:window.stableId}:window.purpose?{purpose:window.purpose}:{});
      });
      if(!result)return;
      if(typeof result.window!=='string' || !/^[0-9a-f]{16}$/.test(result.window))throw Error('terminal window');
      window.id=result.window;
      if(!live() || !unlocked()){revoke(window.id).catch(()=>{});window.id=null;return;}
      if(result.entry!==terminal.origin+'/terminal/enter' || typeof result.proof!=='string' ||
         !/^[A-Za-z0-9_-]{43}$/.test(result.proof))throw Error('terminal entry');
      // Bind the ticket to this Nexus session: HMAC-SHA256 keyed with sha256(session key) over the
      // ticket. The session key itself never leaves this origin.
      const text=new TextEncoder();
      const digest=await crypto.subtle.digest('SHA-256',text.encode(session));
      const mac=await crypto.subtle.importKey('raw',digest,{name:'HMAC',hash:'SHA-256'},false,['sign']);
      const signed=new Uint8Array(await crypto.subtle.sign('HMAC',mac,text.encode(result.proof)));
      const bound=btoa(String.fromCharCode(...signed)).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
      if(!live() || !unlocked()){revoke(window.id).catch(()=>{});window.id=null;return;}
      const frame=document.createElement('iframe');
      frame.name='nx-terminal-'+crypto.randomUUID();
      frame.title='Terminál Ubuntu';frame.referrerPolicy='no-referrer';
      // The terminal origin (8444) differs from the console origin: delegate the clipboard only to it
      // (Cockpit copies with clipboard.writeText, its paste menu uses clipboard.readText; Ctrl+V needs neither).
      // Cockpit opens a terminal link only after confirm(), in a new window with opener=null; the terminal
      // page sends Referrer-Policy: no-referrer. No top navigation of the console.
      frame.allow='clipboard-write '+terminal.origin+'; clipboard-read '+terminal.origin;
      frame.setAttribute('sandbox','allow-scripts allow-same-origin allow-forms allow-modals allow-popups allow-popups-to-escape-sandbox');
      window.origin=terminal.origin;window.frame=frame;
      frame.addEventListener('load',()=>{
        sendTheme(window);
        if(editing)sendNameEditing(window,true);
        if(selected===window && !panel.hidden &&
            (document.activeElement===frame || (window.focusWhenReady && document.activeElement===window.tab)))enterWindow(window);
        window.focusWhenReady=false;
      });
      window.view.append(frame);
      const handoff=document.createElement('form');
      handoff.hidden=true;handoff.method='post';handoff.action=result.entry;handoff.target=frame.name;
      const proof=document.createElement('input');
      proof.type='hidden';proof.name='proof';proof.value=result.proof;
      const owner=document.createElement('input');
      owner.type='hidden';owner.name='session';owner.value=bound;
      handoff.append(proof,owner);panel.append(handoff);
      try{handoff.submit();}finally{handoff.remove();}
      status.textContent='';
    }catch(error){
      if(live()){
        window.frame?.remove();window.frame=null;
        if(window.id){revoke(window.id).catch(()=>{});window.id=null;}
        status.textContent=error.status===429?'Počet otvorených terminálov dosiahol limit.':
          'Terminál sa neotvoril. Skry ho a skús znova.';
        window.retry.hidden=false;
      }
    }finally{
      window.pending=false;
      window.retry.removeAttribute('aria-disabled');
      if(window.frame){
        if(document.activeElement===window.retry)window.tab.focus({preventScroll:true});
        window.retry.hidden=true;
      }
      if(valid())sync();
    }
  }
  function position(){
    if(!chat?.isConnected)return;
    const mobile=innerWidth<=720;
    const view=chat.closest('.nx-scroll').getBoundingClientRect();
    const top=view.top,bottom=view.bottom;
    const left=mobile?0:chat.getBoundingClientRect().left;
    if(bottom>top && left<innerWidth){
      panel.style.setProperty('--nx-terminal-left',left+'px');
      Object.assign(panel.style,{top:top+'px',height:(bottom-top)+'px'});
    }
    if(!panel.hidden){
      if(!mobile){
        trigger.style.left=Math.max(0,left-44)+'px';
        trigger.style.top=((top+bottom)/2)+'px';
        return;
      }
    }
    trigger.style.removeProperty('left');trigger.style.removeProperty('top');
    if(trigger.hidden)return;
    const edge=trigger.getBoundingClientRect();
    const occupied=[...document.querySelectorAll('.nx-scene-rail :is(button[aria-pressed], #nx-checklist-trigger)')]
      .map(node=>node.getBoundingClientRect())
      .filter(box=>box.width && box.height && box.right>edge.left && box.left<edge.right);
    if(occupied.some(box=>box.top<edge.bottom+3 && box.bottom>edge.top-3)){
      const firstTop=Math.min(...occupied.map(box=>box.top));
      trigger.style.top=Math.max(top+edge.height/2,firstTop-4-edge.height/2)+'px';
    }
  }
  function hide(restore){
    finishName(false);
    trigger.hidden=!chat?.isConnected || !unlocked() || routeMissing;
    trigger.style.removeProperty('left');trigger.style.removeProperty('top');
    if(!panel.hidden){
      panel.hidden=true;panel.inert=true;
      if(chat)chat.inert=false;
      if(restore && chat?.isConnected){
        (opener?.isConnected?opener:trigger).focus({preventScroll:true});
        if(scrollBefore!==undefined)chat.closest('.nx-scroll').scrollTop=scrollBefore;
      }
    }
    trigger.setAttribute('aria-expanded','false');
    trigger.setAttribute('aria-label','Terminál Ubuntu');trigger.title='Terminál Ubuntu';
    position();
  }
  let workspace=null,initialized=false,initializing=null,actions=Promise.resolve();
  const notice=add(toolbar,'span');notice.setAttribute('role','status');
  function failed(){
    if(!valid())return;
    notice.textContent='Stav sa nepodarilo overiť';
    trigger.title=notice.textContent;
  }
  function enqueue(action){
    actions=actions.then(async()=>{
      if(!initialized && !await initialize())return;
      if(unlocked())await action();
    }).catch(failed);
    return actions;
  }
  function applyWorkspace(snapshot){
    if(!snapshot || !Number.isSafeInteger(snapshot.revision) || snapshot.revision<0 ||
       typeof snapshot.visible!=='boolean' || !Array.isArray(snapshot.windows) || snapshot.windows.length>6 ||
       snapshot.windows.some(w=>!w || !/^[0-9a-f]{32}$/.test(w.id) || typeof w.title!=='string' ||
         (w.purpose!==null && w.purpose!=='claude_manager')) ||
       new Set(snapshot.windows.map(w=>w.id)).size!==snapshot.windows.length ||
       (snapshot.active!==null && !snapshot.windows.some(w=>w.id===snapshot.active)))throw Error('terminal workspace');
    workspace=snapshot;
    for(const w of [...windows]){
      if(snapshot.windows.some(item=>item.id===w.stableId))continue;
      if(editing?.w===w)finishName(false);
      if(w.id)revoke(w.id).catch(()=>{});
      windows.splice(windows.indexOf(w),1);w.tab.remove();w.view.remove();
    }
    for(const item of snapshot.windows){
      const w=windows.find(w=>w.stableId===item.id) || createWindow(false,item.purpose,item.id);
      if(w)w.manual=safeTitle(item.title);
    }
    const target=windows.find(w=>w.stableId===snapshot.active);
    if(target!==selected)selectWindow(target);else paintNames();
    plus.disabled=windows.length>=6;minus.disabled=rename.disabled=!target;
    if(snapshot.visible && chat?.isConnected && !routeMissing){
      if(panel.hidden)showPanel(null,false);
      else if(target)prepare(target);
    }else hide(false);
  }
  async function initialize(){
    if(initialized)return true;
    if(!unlocked())return false;
    if(initializing)return initializing;
    initializing=(async()=>{
      try{
        const state=await request('/terminal/status');
        if(!unlocked())return false;
        noteRoute(state);
        if(Object.hasOwn(state,'workspace')){
          applyWorkspace(state.workspace);
          if(state.available && !workspace.revision && !windows.length){
            const w=await addWindow(null);if(w)prepare(w,state);
          }
        }else createWindow(false,null,null,state);
        initialized=true;return true;
      }catch{failed();return false;}
      finally{initializing=null;}
    })();
    return initializing;
  }
  async function change(action){
    if(!unlocked())return false;
    try{
      const answer=await request('/terminal/workspace',{...action,revision:workspace.revision});
      if(!unlocked())return false;
      applyWorkspace(answer.workspace);notice.textContent='';return true;
    }catch{
      if(!unlocked())return false;
      const state=await request('/terminal/status');
      if(unlocked()){noteRoute(state);applyWorkspace(state.workspace);failed();}
      return false;
    }
  }
  async function choose(w,enter){
    if(!w || !windows.includes(w))return;
    if(workspace && workspace.active!==w.stableId && !await change({action:'select',id:w.stableId}))return;
    if(workspace && !workspace.visible && !await change({action:'visibility',visible:true}))return;
    selectWindow(w);prepare(w);focusSelection(w,enter);
  }
  function visitWindow(w,enter){return enqueue(()=>choose(w,enter));}
  async function addWindow(purpose){
    if(!workspace)return createWindow(true,purpose);
    const id=crypto.randomUUID().replaceAll('-','');
    if(!await change({action:'create',id,purpose}))return;
    return windows.find(w=>w.stableId===id);
  }
  function visitNew(purpose){return enqueue(async()=>{const w=await addWindow(purpose);if(w)await choose(w,true);});}
  function dismiss(){
    if(workspace)return enqueue(async()=>{
      if(await change({action:'visibility',visible:false}) && panel.hidden && chat?.isConnected){
        (opener?.isConnected?opener:trigger).focus({preventScroll:true});
        if(scrollBefore!==undefined)chat.closest('.nx-scroll').scrollTop=scrollBefore;
      }
    });
    hide(true);
  }
  function openManager(source){
    if(!initialized || workspace){
      enqueue(async()=>{
        if(!workspace){openManager(source);return;}
        if(!chat?.isConnected || routeMissing)return;
        const w=windows.find(w=>w.purpose==='claude_manager') || await addWindow('claude_manager');
        if(w){opener=source;await choose(w,true);}
      });
      return true;
    }
    if(!chat?.isConnected || !unlocked() || routeMissing)return false;
    const existing=windows.find(window=>window.purpose==='claude_manager');
    if(!existing && windows.length>=6)return false;
    if(existing)selectWindow(existing,true);else createWindow(true,'claude_manager');
    if(panel.hidden)open(source);
    else enterWindow(selected);
    return true;
  }
  function open(source){
    if(!initialized || workspace){
      return enqueue(async()=>{
        if(!workspace){showPanel(source,true);return;}
        if(!chat?.isConnected || routeMissing)return;
        opener=source;
        const w=selected || windows[0] || await addWindow(null);
        if(w)await choose(w,true);
      });
    }
    showPanel(source,true);
  }
  function showPanel(source,focus){
    if(!chat?.isConnected || !unlocked() || routeMissing)return;
    if(!panel.hidden){if(focus)trigger.focus();return;}
    opener=source || opener || trigger;
    scrollBefore=chat.closest('.nx-scroll').scrollTop;
    panel.hidden=false;panel.inert=false;trigger.hidden=false;trigger.setAttribute('aria-expanded','true');
    position();
    if(panel.hidden)return;
    chat.inert=true;trigger.setAttribute('aria-label','Skryť terminál');trigger.title='Skryť terminál';
    if(focus)focusSelection(selected,true);
    if(selected)revealTab(selected.tab);
    prepare(selected);
  }
  const size=new ResizeObserver(position);
  function sync(){
    if(!unlocked()){hide(false);return;}
    const id=Number(pane.dataset.itemId || 0);
    const isChat=db.item.some(item=>item.id===id && item.kind==='chat');
    const current=isChat?(pane.querySelector('.first-conversation') || pane):null;
    if(current!==chat || threadId!==id){
      const reopen=!panel.hidden && !!current && threadId===id;
      if(!reopen)hide(false);
      if(chat)chat.inert=false;
      size.disconnect();chat=current;threadId=id;
      if(chat){chat.inert=reopen;size.observe(chat);size.observe(chat.closest('.nx-scroll'));
        if(workspace?.visible && panel.hidden && !routeMissing)showPanel(null,false);}
    }
    trigger.hidden=!chat || routeMissing;
    position();
  }
  trigger.addEventListener('keydown',event=>{if(event.key==='Escape' && !panel.hidden)dismiss();});
  panel.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();dismiss();}
  });
  document.addEventListener('nexus:navigated',sync,events);
  document.addEventListener('scroll',position,{capture:true,signal:life.signal});
  window.addEventListener('resize',position,events);
  window.addEventListener('pagehide',event=>{
    endOwnerTerminal();
    if(event.persisted)window.addEventListener('pageshow',()=>{
      if(token===session)authorizedTerminal();
    },{once:true});
  },events);
  const lock=new MutationObserver(()=>{sync();if(unlocked() && !initialized)initialize();});
  lock.observe(host,{attributes:true,attributeFilter:['data-risk-pending']});
  return {matches:key=>valid() && key===session,open,openManager,sync,prepare:initialize,routeState:()=>routeKnown?(routeMissing?'missing':'ok'):'unknown',noteRoute,dispose(){
    hide(false);life.abort();size.disconnect();lock.disconnect();themes.disconnect();panel.remove();trigger.remove();
    for(const window of windows)if(window.id)revoke(window.id).catch(()=>{});
  }};
}
