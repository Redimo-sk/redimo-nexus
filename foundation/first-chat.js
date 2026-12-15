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
  pane.classList.remove('rd-agenda-box');
  const workspace=block(pane,'div','first-workspace');
  const left=block(workspace,'div','first-context rd-agenda-box');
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

  const chat=block(workspace,'div','first-conversation first-glass rd-agenda-box');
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
    const taskKeys=[...new Set((goal.tasks || []).map(task=>task.provider))];
    const providers=taskKeys.map(key=>names[key] || key).join(', ');
    // The names of the agents at work open their cards (NexusAgentCard.link); without the card they are text.
    const workers=parent=>{
      const who=add(parent,'strong');
      if(!taskKeys.length)who.append('Agent');
      taskKeys.forEach((key,i)=>{
        if(i)who.append(', ');
        if(window.NexusAgentCard)NexusAgentCard.link(who,names[key] || key,{agent_id:'manager-slot:'+key,provider:key}).dataset.userContent='';
        else who.append(names[key] || key);
      });
      who.append(' · ');
    };
    goalPhase.replaceChildren();
    if(providers && goal.phase!=='direction')workers(goalPhase);
    if(phaseLabels[goal.phase])add(goalPhase,'span',phaseLabels[goal.phase]);
    currentWork.hidden=!(owner && goal.phase==='direction' && goal.task_text);
    if(!currentWork.hidden){
      currentWork.replaceChildren();
      workers(currentWork);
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

  // A manager's name opens its agent card; the rest of the sender line stays plain text.
  function cardName(sender,name,key){
    if(!sender || !window.NexusAgentCard || !name || !sender.textContent.startsWith(name))return;
    const rest=sender.textContent.slice(name.length);
    sender.textContent='';
    NexusAgentCard.link(sender,name,{agent_id:'manager-slot:'+key,provider:key});
    if(rest)sender.append(rest);
  }
  function paintTranscript() {
    // The handbook from /state opens in the right strip's panel (Príručka), not in the conversation.
    if(typeof latest?.guide==='string' && guideBook?.revision!==String(latest.guide_revision)){
      guideBook={text:latest.guide,revision:String(latest.guide_revision)};
      ownerTerminal?.sync();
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
        if(row.status!=='not_sent' && slot)cardName(answer.querySelector('.nx-chat-sender'),row.runtime_app || names[row.provider] || row.provider,row.provider);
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
    // The first read takes the /state answer app.js has just loaded (window.nexusFirstState, offered
    // only while the first route is drawn) instead of asking /state a second time.
    const seq=++stateRead, first=window.nexusFirstState;
    if(first)delete window.nexusFirstState;
    const state=await (first || request('/state'));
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
    mount(parent,key,migration=false,methods=null){
      park();
      let account=accounts.get(key);
      if(!account){
        const node=add(parent,'div');
        const ui=showOnboarding(node,{snapshot,openTerminal:()=>ownerTerminal?.open(document.activeElement),
          openAntigravityTerminal:async(source,id)=>ownerTerminal?.openAntigravityTerminal(source,id) ?? false,
          openClaudeSignIn:(...args)=>ownerTerminal?.openClaudeSignIn(...args),openClaudeManagerTerminal:(source,purpose)=>ownerTerminal?.openManager(source,purpose),terminalRoute:()=>ownerTerminal?.routeState() ?? 'unknown',noteTerminalStatus:state=>ownerTerminal?.noteRoute(state),connectionState:()=>wizard.reload(true),
          hasTeam:()=>wizard.hasTeam(),openTeam:()=>wizard.openTeam(),
          allowsProvider:provider=>wizard.allowsProvider(provider)},key);
        account={node,ui};accounts.set(key,account);
      }else parent.append(account.node);
      active=account;active.ui.migration(migration,methods);return active.ui;
    },
    completed:readState,
    project(){list('project');pane.querySelector('input[name=name]')?.focus();}
  });
  paintTranscript();
  sync();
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
// "Ako spravovať ekosystém": the topics load when its right-strip panel first opens (again after a failure).
function renderStartGuide(parent){
  const topics=add(parent,'div');
  topics.lang='sk';
  topics.dataset.userContent='';
  let topicsState='idle';
  return async()=>{
    if(topicsState!=='idle')return;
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
// The latest handbook text from /state ({text,revision}); the right strip's Príručka panel shows it.
let guideBook=null;
// The right strip lives in the terminal section, which is loaded on its own in the drawer tests: it uses the
// console's section heading (app.js) where that is loaded and a plain heading otherwise.
function stripHeading(parent,tag,text){
  return typeof addStudioHeading==='function'?addStudioHeading(parent,tag,text):add(parent,tag,text);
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
// Right-side panels share one visible slot. Each panel keeps its own state when folded.
function announceRailPanel(id){
  document.dispatchEvent(new CustomEvent('nexus:rail-opening',{detail:id}));
}
// Agendas kept by their own script (the checklist) join the same right column and the same box (CEO 8. 12.):
// {trigger,panel} registered here are placed by the column exactly like the repository and the handbook.
const railAgendas=[];
function joinRailColumn(agenda){
  railAgendas.push(agenda);
  // Showing, hiding, opening or folding the agenda places the column again, whoever changes it.
  new MutationObserver(placeRailColumn).observe(agenda.trigger,{attributes:true,attributeFilter:['hidden','aria-expanded']});
  placeRailColumn();
}
function placeRailColumn(){ownerTerminal?.place?.();}
function createOwnerTerminal(session){
  const host=document.body;
  const icon=lensIcon;
  // The right strip, top to bottom: the terminal, the repository, the handbook and "Ako spravovať ekosystém".
  // All four are the same toggle (panelToggle) and open the same panel type; only one panel is open at a time.
  const trigger=panelToggle(host,'Terminál Ubuntu','nx-terminal',()=>panel.hidden?open(trigger):dismiss(),'❯_');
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
  const sides=[];
  function side(id,label,title,glyph,openLabel){
    const s={label,title,openLabel,focus:null,load:null,when:null};
    s.trigger=panelToggle(host,label,id,()=>s.panel.hidden?openSide(s):hideSide(s,true),glyph);
    s.trigger.classList.add('nx-repo-tab');s.trigger.title=title;s.trigger.hidden=true;
    s.panel=add(host,'div');
    s.panel.className='nx-terminal-panel nx-repo-panel';s.panel.id=id;s.panel.hidden=true;
    s.panel.setAttribute('role','region');s.panel.setAttribute('aria-label',label);
    sides.push(s);return s;
  }
  const repo=side('nx-repo','Repozitár','Repozitár · lokálny Git a GitHub',window.NexusMenu?.icon('branch') || '⑂','Skryť repozitár');
  const repoPanel=repo.panel;
  const repoTitle=stripHeading(repoPanel,'h2','Repozitár projektu');
  repoTitle.tabIndex=-1;
  repo.focus=repoTitle;
  const repoContent=add(repoPanel,'div');
  const releaseInfo=add(repoPanel,'footer');releaseInfo.className='repo-release';
  add(releaseInfo,'strong','Vydanie Nexusu');
  const releaseFacts=add(releaseInfo,'span');releaseFacts.dataset.userContent='';
  const sourceLink=add(releaseInfo,'a','Otvoriť zdroj tejto verzie');sourceLink.href='/source';
  // A3: the history link comes from this installation's verified release provenance (history_url), never a fixed
  // address; a clean installation without a named public repository shows only its own source.
  const publicHistory=document.createElement('a');publicHistory.textContent='História Nexusu na GitHube';
  publicHistory.target='_blank';publicHistory.rel='noopener noreferrer';
  const releaseGit=document.createElement('a');releaseGit.textContent='Commit vydania na GitHube';
  releaseGit.target='_blank';releaseGit.rel='noopener noreferrer';
  let repositoryView=null;
  function paintRelease(release){
    const data=release || db?.release || {};
    const commit=typeof data.commit==='string' && /^[a-f0-9]{7,64}$/i.test(data.commit)?data.commit:'';
    const manifest=typeof data.manifest==='string' && /^[a-f0-9]{64}$/i.test(data.manifest)?data.manifest:'';
    releaseFacts.textContent=[data.version,commit && 'Git '+commit.slice(0,12),manifest && 'Manifest '+manifest.slice(0,12)]
      .filter(value=>typeof value==='string' && value.trim()).join(' · ');
    releaseFacts.title=[commit,manifest].filter(Boolean).join(' · ');
    releaseFacts.hidden=!releaseFacts.textContent;
    publicHistory.remove();publicHistory.removeAttribute('href');
    releaseGit.remove();releaseGit.removeAttribute('href');
    if(commit && typeof data.history_url==='string'){
      try{
        const url=new URL(data.history_url);
        if(url.origin==='https://github.com' && !url.username && !url.password && !url.search && !url.hash &&
           /^\/[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}\/commits$/.test(url.pathname)){
          publicHistory.href=url.href;releaseInfo.append(publicHistory);
        }
      }catch{}
    }
    if(commit && typeof data.github_url==='string'){
      try{
        const url=new URL(data.github_url);
        if(url.origin==='https://github.com' && !url.username && !url.password && url.pathname.endsWith('/commit/'+commit)){
          releaseGit.href=url.href;releaseInfo.append(releaseGit);
        }
      }catch{}
    }
  }
  repo.load=()=>{
    if(typeof window.createRepositoryPanel!=='function'){
      repoContent.textContent='Správu verzií sa nepodarilo načítať.';return;
    }
    repositoryView??=window.createRepositoryPanel(repoContent,request,()=>!repoPanel.hidden && unlocked(),paintRelease);
    repositoryView.open(threadId);
  };
  const book=side('nx-book','Príručka prvého manažéra L0+','Príručka prvého manažéra L0+',window.NexusMenu?.icon('book') || '▤');
  book.when=()=>!!guideBook;
  const bookTitle=stripHeading(book.panel,'h2','');bookTitle.tabIndex=-1;
  const bookBody=add(book.panel,'div');
  bookTitle.dataset.userContent=bookBody.dataset.userContent='';
  book.focus=bookTitle;
  function paintBook(){
    if(!guideBook || book.panel.dataset.revision===guideBook.revision)return;
    const [heading,...paragraphs]=guideBook.text.split('\n\n');
    bookTitle.textContent=heading;
    bookBody.replaceChildren();
    for(const paragraph of paragraphs)add(bookBody,'p',paragraph);
    book.panel.dataset.revision=guideBook.revision;
    // The handbook's own title (with its revision) names the button and the panel.
    if(heading.trim()){
      book.label=book.title=heading.trim();
      book.trigger.setAttribute('aria-label',book.label);book.trigger.title=book.title;
      book.panel.setAttribute('aria-label',book.label);
    }
  }
  const compass=document.createElement('span');compass.className='nx-compass';
  const guide=side('nx-guide','Ako spravovať ekosystém','Ako spravovať ekosystém',compass);
  const guideTitle=stripHeading(guide.panel,'h2','Ako spravovať ekosystém');guideTitle.tabIndex=-1;
  guide.load=renderStartGuide(guide.panel);
  guide.focus=guideTitle;
  // Registered agendas follow in the column and in the reading and Tab order.
  const all=()=>[...sides,...railAgendas];
  for(const agenda of railAgendas)host.append(agenda.trigger,agenda.panel);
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
  function notReady(w){
    if(w.ready || !w.frame)return;
    // Only texts the release already has (architect 9. 12., variant b): the general unavailable text and the
    // same "Obnoviť stav" button; new wording waits for the catalog.
    w.status.textContent=terminalUnavailableText('');w.retry.hidden=false;
  }
  function armReady(w,frame){
    clearTimeout(w.readyTimer);
    // Fallback when the page reports nothing (it failed before its script ran). It counts only
    // while this window is shown, as the page does, so a hidden window is never marked failed.
    const check=()=>{
      if(!valid() || !windows.includes(w) || w.frame!==frame || w.ready)return;
      if(panel.hidden || selected!==w){w.readyTimer=setTimeout(check,5000);return;}
      notReady(w);
    };
    w.readyTimer=setTimeout(check,30000);
  }
  window.addEventListener('message',event=>{
    const type=event.data?.type;
    if(!valid() || (type!=='nexus-terminal-ready' && type!=='nexus-terminal-not-ready'))return;
    const w=windows.find(item=>item.origin===event.origin && item.frame && item.frame.contentWindow===event.source);
    if(!w)return;
    if(type==='nexus-terminal-not-ready'){notReady(w);return;}
    // A late ready after not-ready hides the error again.
    w.ready=true;clearTimeout(w.readyTimer);w.status.textContent='';
    if(document.activeElement===w.retry)w.tab.focus({preventScroll:true});
    w.retry.hidden=true;
  },events);
  // The terminal page reports a lost Cockpit transport (service restart). The tmux session
  // survives, so drop only the dead frame and its ticket and attach the same workspace window
  // again; a hidden window attaches when it is chosen. A few spaced attempts while the service starts.
  window.addEventListener('message',event=>{
    if(!valid() || !unlocked() || event.data?.type!=='nexus-terminal-disconnected')return;
    const w=windows.find(item=>item.origin===event.origin && item.frame && item.frame.contentWindow===event.source);
    if(w)reattach(w);
  },events);
  async function reattach(w){
    if(w.pending || !windows.includes(w))return;
    w.frame?.remove();w.frame=null;
    if(w.id){revoke(w.id).catch(()=>{});w.id=null;}
    w.status.textContent='Spojenie sa obnovuje…';
    for(const pause of [1000,3000,6000,12000]){
      await new Promise(done=>setTimeout(done,pause));
      if(!valid() || !windows.includes(w) || w.frame || w.pending)return;
      if(panel.hidden || selected!==w)return;
      await prepare(w);
      if(w.frame)return;
    }
  }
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
    const retry=button(view,'Obnoviť stav',()=>{
      // A frame that never showed the terminal is dropped with its ticket before a new attempt.
      if(window.frame && !window.ready){
        clearTimeout(window.readyTimer);window.frame.remove();window.frame=null;
        if(window.id){revoke(window.id).catch(()=>{});window.id=null;}
      }
      prepare(window);
    });
    retry.hidden=true;
    const window={tab,view,status,retry,purpose,stableId,frame:null,id:null,pending:false,ready:false,readyTimer:0,marker,label,fallback,manual:'',osTitle:''};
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
  async function personalEntrySignature(proof){
      const text=new TextEncoder();
      const digest=await crypto.subtle.digest('SHA-256',text.encode(session));
      const mac=await crypto.subtle.importKey('raw',digest,{name:'HMAC',hash:'SHA-256'},false,['sign']);
      const signed=new Uint8Array(await crypto.subtle.sign('HMAC',mac,text.encode(proof)));
      return btoa(String.fromCharCode(...signed)).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
  }
  function openClaudeSignIn(mount,cid,state,onClose,operation='login'){
    const purpose={login:'claude_browser_login',disconnect:'claude_browser_disconnect',restore:'claude_browser_restore',usage:'claude_browser_usage'}[operation];
    if(!purpose || !unlocked() || !mount.isConnected || !state.claude_connections?.some(c=>c.connection_id===cid && (operation==='disconnect' || c.can_connect===true)))return null;
    const frame=document.createElement('iframe'), note=add(mount,'p',operation==='usage'?'Načítavajú sa limity…':'Pripravuje sa prihlásenie…');
    frame.name='nx-auth-'+crypto.randomUUID();frame.title=operation==='usage'?'Limity vybraného pripojenia':'Prihlásenie osobného účtu v Claude Code';
    frame.referrerPolicy='no-referrer';frame.style.cssText='width:100%;height:15rem;border:0';
    frame.setAttribute('sandbox',operation==='usage'?'allow-scripts allow-same-origin':'allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox');
    let closed=false,id=null;
    const live=()=>!closed && mount.isConnected && unlocked();
    const timeout=setTimeout(()=>end(operation==='usage'?'Claude Code nevrátil čerstvý odpočet limitov.':'Čas na prihlásenie vypršal. Skús to znova.'),operation==='usage'?60000:300000);
    const aborted=()=>end('');
    const detached=new MutationObserver(()=>{if(!live())end('');});
    detached.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['data-risk-pending']});
    function end(message){
      if(closed)return;
      closed=true;clearTimeout(timeout);detached.disconnect();life.signal.removeEventListener('abort',aborted);
      if(id)void revoke(id).catch(()=>{});frame.remove();note.remove();onClose(message);
    }
    life.signal.addEventListener('abort',aborted,{once:true});
    (async()=>{
      try{
        const origin=new URL(state.origin);
        if(origin.protocol!=='https:' || origin.origin!==state.origin || location.protocol!=='https:' ||
           origin.hostname!==location.hostname || origin.origin===location.origin)throw Error();
        const result=await queueTerminal(()=>live()?request('/terminal/open',{purpose,connection_id:cid}):null);
        if(!result)return end('');
        if(!/^[a-f0-9]{16}$/.test(result.window))throw Error();
        id=result.window;
        if(!live()){void revoke(id).catch(()=>{});return;}
        if(result.entry!==origin.origin+'/terminal/enter' || !/^[A-Za-z0-9_-]{43}$/.test(result.proof))throw Error();
        const signature=await personalEntrySignature(result.proof);
        if(!live())return end('');
        mount.append(frame);
        const form=document.createElement('form');form.method='post';form.target=frame.name;form.action=result.entry;form.hidden=true;
        for(const [name,value] of [['proof',result.proof],['session',signature]]){
          const field=document.createElement('input');field.type='hidden';field.name=name;field.value=value;form.append(field);
        }
        // The parent submits its own form; the private frame has no form, clipboard or navigation permission.
        mount.append(form);try{form.submit();}finally{form.remove();}note.remove();
      }catch{end(operation==='usage'?'Odpočet limitov nie je dostupný.':'Prihlásenie pre tento účet sa nedá otvoriť. Obnov stav a skús znova.');}
    })();
    return ()=>end('');
  }
  // These purposes can only be created by a server-side enrollment, never by
  // the terminal's generic create action or the Claude launcher allowlist.
  const personalPurpose=p=>p==='agy_account' || p==='codex_account';
  const workspaceId=id=>typeof id==='string' && /^[0-9a-f]{32}$/.test(id);
  function assigned(snapshot,id,purpose){
    if(!workspaceId(id) || snapshot?.active!==id || snapshot.visible!==true ||
       !Number.isSafeInteger(snapshot.revision) || snapshot.revision<(workspace?.revision ?? 0) ||
       !Array.isArray(snapshot.windows))return false;
    const matches=snapshot.windows.filter(w=>w?.id===id);
    return matches.length===1 && matches[0].purpose===purpose;
  }
  async function prepare(window,initialState,continueVisit=()=>true){
    if(!window || window.frame || window.pending || !unlocked())return;
    window.pending=true;
    const live=()=>valid() && windows.includes(window) && continueVisit();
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
      if(personalPurpose(window.purpose) ? !assigned(state.workspace,window.stableId,window.purpose) :
         window.purpose && !state.purposes?.includes(window.purpose)){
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
      const bound=await personalEntrySignature(result.proof);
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
      window.ready=false;
      try{handoff.submit();}finally{handoff.remove();}
      // The terminal page reports a drawn prompt (nexus-terminal-ready) or a blank screen
      // (nexus-terminal-not-ready). Until then the owner sees that it is loading, never an empty pane.
      status.textContent='Načítava sa…';
      armReady(window,frame);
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
    // The button column stands at the conversation's own edge and every panel starts right of it: the gap
    // between the boxes is narrower than a button, so the column must not reach into the left block.
    // The terminal keeps this box while closed (Z7: same width off screen, the PTY is not resized).
    const gutter=mobile?0:(trigger.offsetWidth || 44)+4;
    const rtl=getComputedStyle(document.documentElement).direction==='rtl';
    if(bottom>top && left<innerWidth){
      for(const node of [panel,...all().map(s=>s.panel)]){
        node.style.setProperty('--nx-terminal-left',(left+gutter)+'px');
        // The box ends before the button column, which stays on the right edge (CEO 7. 12.).
        node.style.setProperty('--nx-terminal-right',(rtl?0:gutter)+'px');
        Object.assign(node.style,{top:top+'px',height:(bottom-top)+'px'});
      }
    }
    // The other buttons stand below the terminal button, one button and a 4 px gap apart.
    const step=(trigger.offsetHeight || 44)+4;
    const below=all().map(s=>s.trigger).filter(node=>!node.hidden);
    for(const node of [trigger,...all().map(s=>s.trigger)])for(const edge of ['left','right','top'])node.style.removeProperty(edge);
    // CEO 7. 12.: the column stays on the right edge. Only the button of the open box moves, animated, to the
    // box's left edge and shows ❯ (fold); folding moves it back to its own place in the column.
    // The button that says its box is open (aria-expanded, which also draws ❯) is the one that moves.
    const open=[trigger,...all().map(s=>s.trigger)].find(node=>!node.hidden && node.getAttribute('aria-expanded')==='true');
    for(const node of [trigger,...all().map(s=>s.trigger)])node.style.removeProperty('--nx-shift');
    // Right to left keeps the earlier column at the box's edge until the RTL layout is redone (with the full card).
    if(open && !mobile && rtl){
      const middle=(top+bottom)/2-below.length*step/2;
      for(const [i,node] of [trigger,...below].entries())
        Object.assign(node.style,{left:left+'px',right:'auto',top:(middle+i*step)+'px'});
      return;
    }
    if(trigger.hidden && !below.length)return;
    // The column's own place (right:0, top:50 %) from the viewport, not from a rect that may still be moving
    // back from a lane or a shift.
    const viewWidth=document.documentElement.clientWidth || innerWidth;
    const own={width:trigger.offsetWidth || 44,height:trigger.offsetHeight || 44};
    const edge={left:viewWidth-own.width,right:viewWidth,top:innerHeight/2-own.height/2,bottom:innerHeight/2+own.height/2,height:own.height};
    const column=edge.bottom+below.length*step;
    const occupied=[...document.querySelectorAll('.nx-scene-rail button[aria-pressed]')]
      .map(node=>node.getBoundingClientRect())
      .filter(box=>box.width && box.height && box.right>edge.left && box.left<edge.right);
    // Without an inline top the terminal button sits at top:50% (fixed); read that, not a rect still in transition.
    let middle=innerHeight/2;
    if(occupied.some(box=>box.top<column+3 && box.bottom>edge.top-3)){
      const firstTop=Math.min(...occupied.map(box=>box.top));
      middle=Math.max(top+edge.height/2,firstTop-4-edge.height/2-below.length*step);
      trigger.style.top=middle+'px';
      // Too little height above the rail (a short window, 200 % zoom): the column takes its own lane left of the
      // rail, still at the right edge, so no button covers another and every touch target keeps its 44 px.
      if(middle+edge.height/2+below.length*step>firstTop-4){
        const lane=viewWidth-Math.min(...occupied.map(box=>box.left))+4;
        for(const node of [trigger,...below])node.style.right=lane+'px';
      }
    }
    for(const [i,node] of below.entries())node.style.top=(middle+(i+1)*step)+'px';
    if(open && !mobile)open.style.setProperty('--nx-shift',(left-open.offsetLeft)+'px');
  }
  function showSides(){
    for(const s of sides)s.trigger.hidden=(s===repo?!chat?.isConnected || !unlocked():trigger.hidden) || (s.when?!s.when():false);
    for(const s of sides)if(s.trigger.hidden && !s.panel.hidden)hideSide(s,false);
  }
  function hideSide(s,restore){
    if(!s.panel.hidden){
      if(s===repo)repositoryView?.close();
      s.panel.hidden=true;s.panel.inert=true;
      if(chat && panel.hidden && sides.every(o=>o.panel.hidden))chat.inert=false;
      if(restore && chat?.isConnected){
        s.trigger.focus({preventScroll:true});
        if(scrollBefore!==undefined)chat.closest('.nx-scroll').scrollTop=scrollBefore;
      }
    }
    s.trigger.setAttribute('aria-expanded','false');
    s.trigger.setAttribute('aria-label',s.label);s.trigger.title=s.title;
    position();
  }
  function openSide(s){
    if(!chat?.isConnected || !unlocked() || s.trigger.hidden)return;
    if(!s.panel.hidden){s.trigger.focus();return;}
    announceRailPanel(s.panel.id);
    scrollBefore=chat.closest('.nx-scroll').scrollTop;
    s.panel.hidden=false;s.panel.inert=false;s.trigger.setAttribute('aria-expanded','true');
    position();
    chat.inert=true;
    if(s.openLabel){s.trigger.setAttribute('aria-label',s.openLabel);s.trigger.title=s.openLabel;}
    s.load?.();
    s.focus.focus({preventScroll:true});
  }
  function hide(restore){
    finishName(false);
    trigger.hidden=!chat?.isConnected || !unlocked() || routeMissing;
    showSides();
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
  function applyWorkspace(snapshot,display=true){
    if(!snapshot || !Number.isSafeInteger(snapshot.revision) || snapshot.revision<0 ||
       typeof snapshot.visible!=='boolean' || !Array.isArray(snapshot.windows) || snapshot.windows.length>6 ||
       snapshot.windows.some(w=>!w || !workspaceId(w.id) || typeof w.title!=='string' ||
         (w.purpose!==null && !personalPurpose(w.purpose) && !['claude_manager','claude_subscription'].includes(w.purpose)) ||
         windows.some(local=>local.stableId===w.id && local.purpose!==w.purpose)) ||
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
    // Keep an existing pane selected until the specific ticket has been issued.
    if(!display){selectWindow(windows.includes(selected)?selected:null);return;}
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
    if(!windows.includes(w) || (workspace && workspace.active!==w.stableId))return;
    selectWindow(w);
    // The server can already mark a window visible after a cancelled wizard handoff.
    if(workspace?.visible && panel.hidden)showPanel(null,false);
    prepare(w);focusSelection(w,enter);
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
  async function openAntigravityTerminal(source,id){
    if(!workspaceId(id) || !unlocked() || !chat?.isConnected || !source?.isConnected)return false;
    const view=chat,dialog=source.closest('dialog');
    // A later click, dismissal, route change or closed wizard cancels this visit.
    // Never initialize a shell or select a different tab on a missing assignment.
    const current=()=>actions===visit && unlocked() && chat===view && view.isConnected &&
      source.isConnected && (!dialog || (dialog.open && dialog.contains(source)));
    const visit=actions.then(async()=>{
      if(initializing)await initializing;
      if(!current())return false;
      const state=await request('/terminal/status'),snapshot=state.workspace;
      if(!current() || state.available!==true || !assigned(snapshot,id,'agy_account'))return false;
      noteRoute(state);
      applyWorkspace(snapshot,false);
      initialized=true;
      const w=windows.find(entry=>entry.stableId===id && entry.purpose==='agy_account');
      if(!w || w.pending)return false;
      if(!w.frame)await prepare(w,state,current);
      if(!current() || !w.frame || w.origin!==state.origin)return false;
      selectWindow(w);
      opener=dialog?trigger:source;
      if(panel.hidden)showPanel(opener,false);
      if(panel.hidden)return false;
      // The caller closes the native modal after the handoff. Focus only the
      // selected terminal, once it is no longer inert behind the dialog.
      requestAnimationFrame(()=>{
        if(actions===visit && chat===view && !dialog?.open && !document.querySelector('dialog[open]'))
          focusSelection(w,true);
      });
      return true;
    }).catch(()=>false);
    actions=visit;
    return visit;
  }
  function openManager(source,purpose='claude_manager'){
    if(purpose!=='claude_manager' && purpose!=='claude_subscription')return false;
    if(!initialized || workspace){
      enqueue(async()=>{
        if(!workspace){openManager(source,purpose);return;}
        if(!chat?.isConnected || routeMissing)return;
        const w=(purpose!=='claude_subscription' && windows.find(w=>w.purpose===purpose)) || await addWindow(purpose);
        if(w){opener=source;await choose(w,true);}
      });
      return true;
    }
    if(!chat?.isConnected || !unlocked() || routeMissing)return false;
    const existing=purpose!=='claude_subscription' && windows.find(window=>window.purpose===purpose);
    if(!existing && windows.length>=6)return false;
    if(existing)selectWindow(existing,true);else createWindow(true,purpose);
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
    announceRailPanel(panel.id);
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
  // The scene rail (Checklist and the scene switches) can change after the column was placed: the Checklist
  // shows only once a conversation is open. Place the column again whenever the rail changes.
  const rail=document.querySelector('.nx-scene-rail');
  if(rail){
    new ResizeObserver(position).observe(rail);
    new MutationObserver(position).observe(rail,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden']});
  }
  function sync(){
    if(!unlocked()){hide(false);return;}
    const id=Number(pane.dataset.itemId || 0);
    const isChat=db.item.some(item=>item.id===id && item.kind==='chat');
    const current=isChat?(pane.querySelector('.first-conversation') || pane):null;
    if(current!==chat || threadId!==id){
      const reopen=(!panel.hidden || sides.some(s=>!s.panel.hidden)) && !!current && threadId===id;
      if(!reopen){hide(false);for(const s of sides)hideSide(s,false);}
      if(chat)chat.inert=false;
      size.disconnect();chat=current;threadId=id;
      if(chat){chat.inert=reopen;size.observe(chat);size.observe(chat.closest('.nx-scroll'));
        if(workspace?.visible && panel.hidden && !routeMissing)showPanel(null,false);}
    }
    trigger.hidden=!chat || routeMissing;
    if(!repositoryView)paintRelease();paintBook();showSides();
    position();
  }
  trigger.addEventListener('keydown',event=>{if(event.key==='Escape' && !panel.hidden)dismiss();});
  panel.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();dismiss();}
  });
  for(const s of sides){
    s.trigger.addEventListener('keydown',event=>{if(event.key==='Escape' && !s.panel.hidden)hideSide(s,true);});
    s.panel.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();hideSide(s,true);}
    });
  }
  document.addEventListener('nexus:rail-opening',event=>{
    if(event.detail!==panel.id){
      if(workspace?.visible)enqueue(()=>change({action:'visibility',visible:false}));
      hide(false);
    }
    for(const side of sides)if(side.panel.id!==event.detail && !side.panel.hidden)hideSide(side,false);
  },events);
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
  return {matches:key=>valid() && key===session,open,openManager,openClaudeSignIn,openAntigravityTerminal,sync,place:position,prepare:initialize,routeState:()=>routeKnown?(routeMissing?'missing':'ok'):'unknown',noteRoute,dispose(){
    hide(false);life.abort();size.disconnect();lock.disconnect();themes.disconnect();panel.remove();trigger.remove();
    for(const s of sides){s.panel.remove();s.trigger.remove();}
    for(const window of windows)if(window.id)revoke(window.id).catch(()=>{});
  }};
}
