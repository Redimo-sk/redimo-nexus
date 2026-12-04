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
  let latest=null, rowsKey='', pendingSnapshot=null, pendingSync=null, timer;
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

  function timestamp(value) {
    const utc=String(value || '').replace(' ','T');
    const date=new Date(/[Z+-]\d\d:\d\d$|Z$/i.test(utc)?utc:utc+'Z');
    return Number.isFinite(date.valueOf())?date:null;
  }
  function entry(parent,author,when,agent=null) {
    const box=block(parent,'article','first-entry');
    const meta=block(box,'div','first-entry-meta');
    const who=add(meta,'strong',agent && window.NexusAgentCard ? '' : author);
    // A manager's name opens its agent card; the rest of the line stays plain text.
    if(agent && window.NexusAgentCard){
      NexusAgentCard.link(who,agent.name,{agent_id:agent.key,provider:agent.key});
      if(author.length>agent.name.length)who.append(author.slice(agent.name.length));
    }
    const date=timestamp(when);
    if(date){
      const time=add(meta,'time',date.toLocaleString(document.documentElement.lang || 'sk',{dateStyle:'short',timeStyle:'short'}));
      time.dateTime=date.toISOString();
    }
    return box;
  }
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
    const key=JSON.stringify([latest?.brief,attempts,ownerMessages]);
    if(key===rowsKey)return;
    const wasBottom=log.scrollHeight-log.scrollTop-log.clientHeight<24;
    const oldTop=log.scrollTop;
    const hadRows=transcript.querySelector('article')!==null;
    const focusKey=transcript.contains(document.activeElement)?document.activeElement.closest('article')?.dataset.eventId:null;
    rowsKey=key;
    const events=ownerMessages.map(row=>({at:row.at,key:'m'+row.id,row,kind:'note'}));
    for(const row of attempts){
      events.push({at:row.submitted_at,key:row.request_id+'-brief',row,kind:'brief'});
      events.push({at:row.answered_at || row.submitted_at,key:row.request_id,row,kind:'answer'});
    }
    events.sort((a,b)=>(timestamp(a.at)?.valueOf() || 0)-(timestamp(b.at)?.valueOf() || 0));
    const content=document.createDocumentFragment();
    for(const event of events) {
      const row=event.row;
      if(event.kind==='answer'){
        const slot=(db.l0_providers || []).find(item=>item.provider_key===row.provider);
        const method=slot?.access?.methods.find(item=>item.id===row.access_method);
        const shown=row.status==='not_sent'?'Nexus':(row.runtime_app || names[row.provider] || row.provider);
        const answer=entry(content,row.status==='not_sent'?'Nexus':shown+' · '+(method?.label_sk || (row.mode==='subscription'?(row.provider==='codex'?'ChatGPT':'Predplatné'):'API')),row.answered_at,
          row.status!=='not_sent' && slot && shown ? {key:row.provider,name:shown} : null);
        answer.dataset.eventId=event.key;
        if(Number.isSafeInteger(row.task_id) && row.task_id>0){
          const label=add(answer,'small');
          add(label,'span','Úloha');label.append(' #'+row.task_id);
        }
        if(row.reply)renderAgentMessage(add(answer,'div'),row.reply);
        else add(answer,'p',taskLabels[row.status] || 'Výsledok nepotvrdený');
      } else {
        const ownerEntry=entry(content,'CEO',event.at);
        ownerEntry.dataset.eventId=event.key;
        block(ownerEntry,'p','first-owner-text',event.kind==='brief'?row.brief:row.body).dataset.userContent='';
        if(row.recipients?.length)displayLocalRecipients(ownerEntry,row);
        else if(row.draft_for){
          add(ownerEntry,'strong',names[row.draft_for] || row.draft_for);
          add(ownerEntry,'p','Koncept je uložený v tomto Nexuse. Agent ho zatiaľ nedostal.');
        }
        if(event.kind==='note'){
          displayChatFiles(ownerEntry,row);
          managerMessageAction(ownerEntry,item,row);
        }
      }
    }
    if(!events.length)add(content,'p',latest?'Zatiaľ bez správ.':'Načítava sa…');
    transcript.replaceChildren(content);
    if(focusKey){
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
  if(ownerTerminal?.matches(token)){ownerTerminal.sync();return;}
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
// The glyph is text or a catalogue icon (NexusMenu.icon).
function lensIcon(parent,glyph,label,fn){
  const b=button(parent,'',fn);
  b.className='nx-terminal-icon';b.setAttribute('aria-label',label);b.title=label;
  const face=add(b,'span',typeof glyph==='string'?glyph:'');face.setAttribute('aria-hidden','true');
  if(typeof glyph!=='string')face.append(glyph);
  return b;
}
// The one control that folds and unfolds a panel from its edge: the terminal, the repository and the left box.
// It starts folded; its owner keeps aria-expanded and the label current.
function panelToggle(parent,label,controls,fn,glyph='❯'){
  const b=lensIcon(parent,glyph,label,fn);
  b.setAttribute('aria-expanded','false');
  b.setAttribute('aria-controls',controls);
  return b;
}
function createOwnerTerminal(session){
  const host=document.body;
  const icon=lensIcon;
  // The repository stands above the terminal on the right edge: the same toggle and the same panel type.
  const repoGlyph=window.NexusMenu?.icon('branch') || '⑂';
  const repoTrigger=panelToggle(host,'Repozitár','nx-repo',()=>repoPanel.hidden?openRepo():hideRepo(true),repoGlyph);
  repoTrigger.classList.add('nx-repo-tab');repoTrigger.title='Repozitár (Git)';repoTrigger.hidden=true;
  const trigger=panelToggle(host,'Terminál Ubuntu','nx-terminal',()=>panel.hidden?open(trigger):hide(true),'❯_');
  trigger.classList.add('nx-terminal-tab');
  const panel=add(host,'div');
  panel.className='nx-terminal-panel'; panel.id='nx-terminal';panel.hidden=true;
  panel.setAttribute('role','region');panel.setAttribute('aria-label','Terminál Ubuntu');
  const repoPanel=add(host,'div');
  repoPanel.className='nx-terminal-panel nx-repo-panel';repoPanel.id='nx-repo';repoPanel.hidden=true;
  repoPanel.setAttribute('role','region');repoPanel.setAttribute('aria-label','Repozitár');
  // Only what the page knows from a real source. This release ships no commit or release record, so both
  // stay "pripravuje sa" until the release carries them; /source serves the source of this version.
  addStudioHeading(repoPanel,'h2','Zdroj tejto verzie');
  const facts=add(repoPanel,'dl');
  for(const name of ['Commit','Vydanie']){add(facts,'dt',name);add(facts,'dd','pripravuje sa');}
  const sourceLink=add(add(repoPanel,'p'),'a','Otvoriť zdroj tejto verzie');sourceLink.href='/source';
  add(repoPanel,'p','Repozitár na zariadení a GitHub sa pripravujú.');
  const toolbar=add(panel,'div');toolbar.className='nx-terminal-toolbar';
  const tabs=add(toolbar,'div');tabs.className='nx-terminal-tabs';
  tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Terminál Ubuntu');
  const plus=icon(toolbar,'+','Nové okno terminálu',()=>createWindow(true));
  const rename=icon(toolbar,'✎','Premenovať okno terminálu',()=>editName(selected));
  const minus=icon(toolbar,'×','Ukončiť vybrané okno terminálu',()=>closeWindow(selected));
  const life=new AbortController();
  const events={signal:life.signal};
  // Without a terminal route (no terminal origin on this connection) nothing offers the terminal.
  // One route state for the drawer and the onboarding buttons: unknown until the first status answer.
  let chat,threadId,opener,editing,scrollBefore,selected,number=0,issued=false,routeMissing=false,routeKnown=false;
  function noteRoute(state){
    const missing=state?.available!==true && state?.reason==='terminal_origin_unavailable';
    const changed=!routeKnown || missing!==routeMissing;
    const restored=routeMissing && !missing;
    routeKnown=true;routeMissing=missing;
    if(missing)hide(false);else if(restored)sync();
    if(changed)document.dispatchEvent(new CustomEvent('nexus:terminal-route'));
  }
  const windows=[];
  const valid=()=>!life.signal.aborted && token===session;
  const unlocked=()=>valid() && !host.hasAttribute('data-risk-pending');
  function revoke(windowId){
    return queueTerminal(()=>fetch('/terminal/close',{method:'POST',credentials:'same-origin',keepalive:true,
      redirect:'error',headers:{'X-Nexus-Key':session,'Content-Type':'application/json'},
      body:JSON.stringify(windowId?{window:windowId}:{})}));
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
  function finishName(save){
    if(!editing)return;
    const {w,input}=editing;editing=null;
    if(save)w.manual=safeTitle(input.value);
    input.remove();w.tab.hidden=false;paintNames();
  }
  function editName(w){
    if(!w)return;
    finishName(false);
    const input=document.createElement('input');input.type='text';input.maxLength=160;
    input.enterKeyHint='done';input.className='nx-terminal-name';input.setAttribute('aria-label','Premenovať okno terminálu');
    input.value=w.manual || w.osTitle || '';
    w.tab.before(input);w.tab.hidden=true;editing={w,input};
    input.onkeydown=e=>{
      if(e.key==='Enter'||e.key==='Escape'){
        e.preventDefault();e.stopPropagation();finishName(e.key==='Enter');w.tab.focus();
      }
    };
    input.onblur=()=>{if(editing?.input===input)finishName(true);};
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
      entry.view.hidden=!on;entry.tab.tabIndex=on?0:-1;
      entry.tab.setAttribute('aria-selected',String(on));
    }
    plus.disabled=windows.length>=6;minus.disabled=rename.disabled=!window;
    if(focus)(window?.tab || plus).focus({preventScroll:true});
    if(window)revealTab(window.tab);
  }
  async function closeWindow(window){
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
  function createWindow(focus=false,purpose=null){
    if(windows.length>=6 || !unlocked())return;
    const seq=++number;
    const tab=button(tabs,'',()=>selectWindow(window,true));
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
    const window={tab,view,status,retry,purpose,frame:null,id:null,pending:false,marker,label,fallback,manual:'',osTitle:''};
    windows.push(window);selectWindow(window,focus);
    tab.onkeydown=event=>{
      const i=windows.indexOf(window),n=windows.length;
      const next={ArrowLeft:(i+n-1)%n,ArrowRight:(i+1)%n,Home:0,End:n-1}[event.key];
      if(next!==undefined){event.preventDefault();selectWindow(windows[next],true);}
      if(event.key==='F2'){event.preventDefault();editName(window);}
      if(event.key==='Delete'){event.preventDefault();closeWindow(window);}
    };
    prepare(window);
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
  async function prepare(window){
    if(!window || window.frame || window.pending || !unlocked())return;
    window.pending=true;
    const live=()=>valid() && windows.includes(window);
    const status=window.status;
    window.retry.setAttribute('aria-disabled','true');
    status.textContent='Načítava sa…';
    try{
      const state=await request('/terminal/status');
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
        issued=true;
        return request('/terminal/open',window.purpose?{purpose:window.purpose}:{});
      });
      if(!result || !valid())return;
      if(typeof result.window!=='string' || !/^[0-9a-f]{16}$/.test(result.window))throw Error('terminal window');
      window.id=result.window;
      if(!live()){revoke(window.id).catch(()=>{});return;}
      if(result.entry!==terminal.origin+'/terminal/enter' || typeof result.proof!=='string' ||
         !/^[A-Za-z0-9_-]{43}$/.test(result.proof))throw Error('terminal entry');
      // Bind the ticket to this Nexus session: HMAC-SHA256 keyed with sha256(session key) over the
      // ticket. The session key itself never leaves this origin.
      const text=new TextEncoder();
      const digest=await crypto.subtle.digest('SHA-256',text.encode(session));
      const mac=await crypto.subtle.importKey('raw',digest,{name:'HMAC',hash:'SHA-256'},false,['sign']);
      const signed=new Uint8Array(await crypto.subtle.sign('HMAC',mac,text.encode(result.proof)));
      const bound=btoa(String.fromCharCode(...signed)).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
      if(!live()){revoke(window.id).catch(()=>{});return;}
      const frame=document.createElement('iframe');
      frame.name='nx-terminal-'+crypto.randomUUID();
      frame.title='Terminál Ubuntu';frame.referrerPolicy='no-referrer';
      frame.setAttribute('sandbox','allow-scripts allow-same-origin allow-forms');
      window.origin=terminal.origin;window.frame=frame;
      frame.addEventListener('load',()=>sendTheme(window));window.view.append(frame);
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
    // The repository button stands one button and a 4 px gap above the terminal button.
    const step=(trigger.offsetHeight || repoTrigger.offsetHeight || 44)+4;
    for(const node of [trigger,repoTrigger])for(const side of ['left','right','top'])node.style.removeProperty(side);
    const shown=!panel.hidden?panel:!repoPanel.hidden?repoPanel:null;
    if(shown){
      const left=mobile?0:chat.getBoundingClientRect().left;
      Object.assign(shown.style,{top:top+'px',left:left+'px',right:'0px',height:(bottom-top)+'px'});
      if(!mobile){
        const middle=(top+bottom)/2;
        for(const [node,y] of [[trigger,middle],[repoTrigger,middle-step]])
          Object.assign(node.style,{left:Math.max(0,left-44)+'px',right:'auto',top:y+'px'});
        return;
      }
    }
    if(trigger.hidden)return;
    const edge=trigger.getBoundingClientRect();
    const column=edge.top-(repoTrigger.hidden?0:step);
    const occupied=[...document.querySelectorAll('.nx-scene-rail button[aria-pressed]')]
      .map(node=>node.getBoundingClientRect())
      .filter(box=>box.width && box.height && box.right>edge.left && box.left<edge.right);
    // Without an inline top the terminal button sits at top:50% (fixed); read that, not a rect still in transition.
    let middle=innerHeight/2;
    if(occupied.some(box=>box.top<edge.bottom+3 && box.bottom>column-3)){
      const firstTop=Math.min(...occupied.map(box=>box.top));
      middle=Math.max(top+edge.height/2+(repoTrigger.hidden?0:step),firstTop-4-edge.height/2);
      trigger.style.top=middle+'px';
    }
    if(!repoTrigger.hidden)repoTrigger.style.top=(middle-step)+'px';
  }
  function hideRepo(restore){
    repoTrigger.hidden=trigger.hidden;
    if(!repoPanel.hidden){
      repoPanel.hidden=true;repoPanel.inert=true;
      if(chat && panel.hidden)chat.inert=false;
      if(restore && chat?.isConnected){
        repoTrigger.focus({preventScroll:true});
        if(scrollBefore!==undefined)chat.closest('.nx-scroll').scrollTop=scrollBefore;
      }
    }
    repoTrigger.setAttribute('aria-expanded','false');
    repoTrigger.setAttribute('aria-label','Repozitár');repoTrigger.title='Repozitár (Git)';
    position();
  }
  function openRepo(){
    if(!chat?.isConnected || !unlocked() || trigger.hidden)return;
    if(!repoPanel.hidden){repoTrigger.focus();return;}
    hide(false);
    scrollBefore=chat.closest('.nx-scroll').scrollTop;
    repoPanel.hidden=false;repoPanel.inert=false;repoTrigger.hidden=false;repoTrigger.setAttribute('aria-expanded','true');
    position();
    chat.inert=true;repoTrigger.setAttribute('aria-label','Skryť repozitár');repoTrigger.title='Skryť repozitár';
    sourceLink.focus({preventScroll:true});
  }
  function hide(restore){
    finishName(false);
    trigger.hidden=!chat?.isConnected || !unlocked() || routeMissing;
    repoTrigger.hidden=trigger.hidden;
    if(trigger.hidden && !repoPanel.hidden)hideRepo(false);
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
  function openManager(source){
    if(!chat?.isConnected || !unlocked() || routeMissing)return false;
    const existing=windows.find(window=>window.purpose==='claude_manager');
    if(!existing && windows.length>=6)return false;
    if(existing)selectWindow(existing,true);else createWindow(true,'claude_manager');
    if(panel.hidden)open(source);
    return true;
  }
  function open(source){
    if(!chat?.isConnected || !unlocked() || routeMissing)return;
    if(!panel.hidden){trigger.focus();return;}
    hideRepo(false);
    opener=source || trigger;
    scrollBefore=chat.closest('.nx-scroll').scrollTop;
    panel.hidden=false;panel.inert=false;trigger.hidden=false;trigger.setAttribute('aria-expanded','true');
    position();
    if(panel.hidden)return;
    chat.inert=true;trigger.setAttribute('aria-label','Skryť terminál');trigger.title='Skryť terminál';
    (selected?.tab || plus).focus({preventScroll:true});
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
      const reopen=(!panel.hidden || !repoPanel.hidden) && !!current && threadId===id;
      if(!reopen){hide(false);hideRepo(false);}
      if(chat)chat.inert=false;
      size.disconnect();chat=current;threadId=id;
      if(chat){chat.inert=reopen;size.observe(chat);size.observe(chat.closest('.nx-scroll'));}
    }
    trigger.hidden=!chat || routeMissing;
    repoTrigger.hidden=trigger.hidden;
    if(trigger.hidden && !repoPanel.hidden)hideRepo(false);
    position();
  }
  trigger.addEventListener('keydown',event=>{if(event.key==='Escape' && !panel.hidden)hide(true);});
  panel.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();hide(true);}
  });
  repoTrigger.addEventListener('keydown',event=>{if(event.key==='Escape' && !repoPanel.hidden)hideRepo(true);});
  repoPanel.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();hideRepo(true);}
  });
  document.addEventListener('nexus:navigated',sync,events);
  document.addEventListener('scroll',position,{capture:true,signal:life.signal});
  window.addEventListener('resize',position,events);
  window.addEventListener('pagehide',event=>{
    if(event.persisted){hide(false);return;}
    // A discarded document cannot retain a PTY iframe. Other tabs may still be signed in.
    ownerTerminal?.dispose(true);ownerTerminal=null;
  },events);
  const lock=new MutationObserver(sync);
  lock.observe(host,{attributes:true,attributeFilter:['data-risk-pending']});
  return {matches:key=>valid() && key===session,open,openManager,sync,prepare:createWindow,routeState:()=>routeKnown?(routeMissing?'missing':'ok'):'unknown',noteRoute,dispose(tabOnly=false){
    hide(false);life.abort();size.disconnect();lock.disconnect();themes.disconnect();panel.remove();trigger.remove();
    repoPanel.remove();repoTrigger.remove();
    if(tabOnly){
      for(const window of windows)if(window.id)revoke(window.id).catch(()=>{});
    }else if(issued)revoke().catch(()=>{});
  }};
}
