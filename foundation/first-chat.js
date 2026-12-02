// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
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
  function entry(parent,author,when) {
    const box=block(parent,'article','first-entry');
    const meta=block(box,'div','first-entry-meta');
    add(meta,'strong',author);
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
        const answer=entry(content,row.status==='not_sent'?'Nexus':(row.runtime_app || names[row.provider] || row.provider)+' · '+(method?.label_sk || (row.mode==='subscription'?(row.provider==='codex'?'ChatGPT':'Predplatné'):'API')),row.answered_at);
        answer.dataset.eventId=event.key;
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
        if(event.kind==='note')displayChatFiles(ownerEntry,row);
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
      if(alive()){latest=data;paintTranscript();}
      return data;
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
    park,
    mount(parent,key,migration=false){
      park();
      let account=accounts.get(key);
      if(!account){
        const node=add(parent,'div');
        const ui=showOnboarding(node,{snapshot,connectionState:()=>wizard.reload(true),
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
  const labels={rule:'Pravidlo',available:'V základe',partial:'Čiastočne dostupné',planned:'Plánované'};
  let topicsState='idle';
  startGuide.ontoggle=async()=>{
    if(!startGuide.open || topicsState!=='idle')return;
    topicsState='loading';
    topics.textContent='Načítava sa…';
    try{
      const data=await request('/handbook');
      if(!Array.isArray(data.topics) || !data.topics.length)throw Error('empty handbook');
      topics.replaceChildren();
      for(const row of data.topics){
        const chapter=add(topics,'details');
        add(chapter,'summary',row.title);
        add(chapter,'small',labels[row.kind]+' · revízia '+row.topic_revision);
        add(chapter,'p',row.guidance);
      }
      topicsState='loaded';
    }catch{
      topicsState='idle';
      topics.textContent='Príručka sa nenačítala. Zatvor ju a znova otvor.';
    }
  };
}
