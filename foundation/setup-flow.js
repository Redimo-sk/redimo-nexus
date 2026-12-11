// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Password sign-in used for the first access and its closing, for this browser tab. Shown in the
// setup flow and under Zariadenia. missing() runs when the server does not offer this access.
async function showBootstrapAccess(accessStep,{heading=true,report=()=>{},missing=()=>{}}={}){
  const again=()=>showBootstrapAccess(accessStep,{heading,report,missing});
  let state;
  try{state=await request('/bootstrap-access');}
  catch(error){
    if(!accessStep.isConnected)return;
    if([403,404].includes(error.status)){missing();return;}
    accessStep.hidden=false;accessStep.replaceChildren();
    add(accessStep,'p','Stav prístupu sa nepodarilo overiť.');
    button(accessStep,'Obnoviť stav',again);
    return;
  }
  if(!accessStep.isConnected || typeof state.open!=='boolean' || typeof state.verified_device!=='boolean')return;
  accessStep.hidden=false;accessStep.replaceChildren();
  if(heading)add(accessStep,'h3','Prístup z tohto zariadenia');
  if(!state.open){add(accessStep,'p','Prvotné prihlásenie heslom je ukončené.');return;}
  if(!state.verified_device){
    add(accessStep,'p','Pred ukončením prvotného prihlasovania over bežný vstup z tejto karty.');
    button(accessStep,'Overiť bežný vstup',beginAccessVerification);
    return;
  }
  add(accessStep,'p','Bežný vstup z tejto karty je overený. Dokončením vypneš prvotné prihlásenie heslom.');
  const finish=button(accessStep,'Dokončiť nastavenie prístupu',async()=>{
    finish.disabled=true;
    try{await request('/bootstrap-access',{confirm:true});}
    catch{if(accessStep.isConnected)report('Stav prístupu sa nepodarilo overiť.');}
    if(accessStep.isConnected)await again();
  });
}
// Store each owner decision separately. A target count never establishes membership.
// One change of the saved setup as POST /setup sends it. The previous attempt (its request_id) is
// kept while the revision, the step, the value and the provider stay the same, so a request whose
// answer was lost is repeated with the same request_id; any other change gets a new one. The setup
// flow and the agent card both build their change here.
function setupAttempt(previous,revision,operation,value,provider,roster){
  if(previous && previous.expected_revision===revision && previous.step===operation && previous.value===value &&
      (roster?previous.manager_providers?.at(-1):previous.provider)===provider)return previous;
  const next={request_id:crypto.randomUUID(),expected_revision:revision,step:operation,value};
  if(roster)next.manager_providers=[...roster,provider];
  else if(provider)next.provider=provider;
  return next;
}
function showSetupFlow(host, actions) {
  const title=add(host,'h2');
  const titleText=add(title,'span','Úvodné nastavenie');titleText.className='rd-kristal';
  const vaultPanel=add(host,'details');
  const vaultSummary=add(vaultPanel,'summary');
  add(vaultSummary,'span','Trezor poverení');
  vaultSummary.append(document.createTextNode(' · '));
  const vaultState=add(vaultSummary,'span','Načítava sa…');
  vaultState.setAttribute('aria-live','polite');
  const vaultHint=add(vaultPanel,'p');
  const vaultFile=add(vaultPanel,'code','Open-NexusVault.vbs');
  const vaultGuide=add(vaultPanel,'a','Návod pre vlastníka');
  vaultGuide.href='/VAULT.html';
  vaultGuide.target='_blank';
  vaultGuide.rel='noopener noreferrer';
  const vaultRefresh=add(vaultPanel,'button','Obnoviť stav');
  vaultRefresh.type='button';
  let healthRequest=null,lastHealth=0,paintedHealth=null;
  const vaultCopy={
    awaiting_owner:['Čaká na vlastníka','Na notebooku otvor tento súbor z rozbaleného inštalátora. Vytvoríš si vlastný obnovovací kľúč.'],
    sealed:['Zamknutý','Na notebooku otvor tento súbor a vyber existujúci priečinok obnovy.'],
    configure:['Čaká na dokončenie','Na notebooku otvor tento súbor a dokonči nastavenie s existujúcim kľúčom.'],
    ready:['Pripravený','Trezor je odomknutý. Účty poskytovateľov sa pripájajú samostatne.'],
    unavailable:['Služba nedostupná','Over na serveri, či beží služba trezoru. Potom obnov stav.'],
    unknown:['Stav sa nepodarilo overiť','Over pripojenie k Nexusu a obnov stav.']
  };
  function loadHealth(force=false){
    if(healthRequest || !host.isConnected || (!force && Date.now()-lastHealth<15000))return;
    lastHealth=Date.now();
    healthRequest=request('/vault/status').then(result=>
      Object.hasOwn(vaultCopy,result?.state)?result.state:'unknown'
    ).catch(()=>'unknown').then(state=>{
      if(!host.isConnected || paintedHealth===state)return;
      paintedHealth=state;
      const [label,hint]=vaultCopy[state];
      vaultState.textContent=label;vaultHint.textContent=hint;
      vaultFile.hidden=!['awaiting_owner','sealed','configure'].includes(state);
    }).finally(()=>{healthRequest=null;});
  }
  vaultFile.hidden=true;
  vaultRefresh.onclick=()=>loadHealth(true);
  vaultPanel.ontoggle=()=>{if(vaultPanel.open)loadHealth(true);};
  const body=add(host,'div');
  const notice=add(host,'p','Načítava sa…');
  notice.className='setup-notice';
  notice.setAttribute('role','status');
  host.id='first-setup';
  title.tabIndex=-1;
  const names=Object.fromEntries((db.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name]));
  const preferred=['claude','codex','qwen','grok'].filter(key=>Object.hasOwn(names,key));
  const candidates=[...new Set([...preferred,...Object.keys(names)])];
  function readyIn(members){return saved.ready_providers.filter(key=>members.includes(key));}
  const choices={
    managers:[[3,'Traja manažéri (odporúčané)'],[2,'Dvaja manažéri'],[1,'Jeden manažér']],
    nodes:[[3,'Tri nezávislé uzly (odporúčané)'],[2,'Dva uzly'],[1,'Jeden uzol']]
  };
  const risks={
    managers:{
      1:'Jediný manažér môže pracovať samostatne. Rozhodnutia vyžadujúce ďalšie hlasy musí riešiť CEO.',
      2:'Dvaja manažéri môžu spolupracovať. Rozhodnutia vyžadujúce všetky tri hlasy zostanú na CEO.',
      3:'Odporúčaná zostava je Claude, Codex a Qwen alebo Grok. Vyber si poskytovateľov podľa potreby.'
    },
    nodes:{
      1:'Pri výpadku jediného zariadenia sa práca zastaví. Upozornenie zostane aktívne.',
      2:'Pri rozdelení siete sa bez nezávislého svedka musia pozastaviť nové zápisy.',
      3:'Vyber tri nezávislé hostiteľské zariadenia. Viaceré VM na tom istom stroji zdieľajú riziko jeho výpadku.'
    }
  };
  let saved=null, step=null, busy=false, fetchPromise=null, retry=null, lastKey='', editRevision=0;
  let paintLive=null,lastLoad=0;
  let managing=false,managedKey=null,revisitKey=null;
  let teamPanel=null,updateTeam=null;
  function hasTeam(){return (saved?.managers_target || 0)>1;}
  const providerRequests=add(host,'div');
  providerRequests.hidden=true;
  const parking=add(host,'div');parking.hidden=true;parking.append(providerRequests);
  showProviderRequests(providerRequests);
  function showRequests(parent){parent.append(providerRequests);providerRequests.hidden=false;}
  function nextStep() {
    if(saved.manager_draft)return 'manager_slot';
    if(!saved.managers_target)return 'manager_count';
    if(!saved.nodes_target)return 'nodes';
    return saved.path?'summary':'path';
  }
  function goto(next,focus=true) {
    step=next;editRevision=saved.revision;
    render();
    if(focus)(next==='summary'?body.querySelector('summary'):title)?.focus({preventScroll:true});
  }
  function row(parent,label,value) {
    const line=add(parent,'p');add(line,'span',label);
    line.append(' ');add(line,'strong',String(value));
  }
  // The name of a manager opens its agent card over this view (NexusAgentCard.link); without the card it is text.
  function agentNames(parent,keys) {
    keys.forEach((key,i)=>{
      if(i)parent.append(', ');
      const name=names[key] || key;
      (window.NexusAgentCard ? NexusAgentCard.link(parent,name,{agent_id:'manager-slot:'+key,provider:key}) : add(parent,'span',name)).dataset.userContent='';
    });
  }
  function group(parent=body) {
    const group=add(parent,'div');group.className='first-actions setup-actions';return group;
  }
  function liveCounts(box) {
    box.replaceChildren();
    if(step==='summary'){
      const providers=saved.ready_providers.map(p=>names[p] || p);
      row(box,'Pripojení poskytovatelia',providers.length?providers.join(', '):'0');
      if(Object.values(saved.provider_states || {}).includes('unknown'))
        add(box,'p','Stav niektorých účtov sa nepodarilo overiť.');
    }
    if(step==='nodes' || step==='summary'){
      if(saved.verified_nodes===null)add(box,'p','Miestny uzol je dostupný. Počet nezávislých kópií zatiaľ nebol overený.');
      else row(box,'Počet uzlov pri poslednom overení',saved.verified_nodes);
    }
  }
  function nodeGuide(parent) {
    const details=add(parent,'details');
    add(details,'summary','Ako pripraviť ďalšie uzly');
    add(details,'p','Vyber nové zariadenie alebo existujúci uzol a over jeho samostatné napájanie, úložisko a súkromné spojenie. Každý uzol potrebuje vlastnú identitu a overenie obnovy.');
    add(details,'p','Táto verzia uloží požadovanú zostavu. Automatické pripojenie a prevzatie práce po výpadku sú vo vývoji.');
    const guide=add(details,'a','Pripraviť druhý uzol');
    guide.href='/START-VM.html#priprava-druheho-uzla';
  }
  function managerShortcut(){
    const roster=saved.manager_providers;
    if(saved.manager_draft || !Array.isArray(roster) || !roster.length)return;
    const available=candidates.filter(key=>!roster.includes(key));
    if(roster.length<3 && available.length){
      button(group(),'Pridať manažéra',()=>goto('append_manager'));
    }
    const waiting=roster.filter(key=>!saved.ready_providers.includes(key));
    if(step==='summary' && waiting.length)button(group(),'Spravovať nepripojený účet',()=>{
      managedKey=waiting[0];managing=true;goto('summary',false);
      body.querySelector('[name=manager_account]')?.focus();
    });
  }
  function appendManager(){
    const roster=saved.manager_providers;
    const available=candidates.filter(key=>!roster.includes(key));
    if(roster.length>=3 || saved.manager_draft || !available.length){goto(nextStep(),false);return;}
    add(body,'h3','Pridať manažéra');
    const current=add(body,'p');add(current,'span','Aktuálna zostava');current.append(' ');agentNames(add(current,'strong'),roster);
    const select=field(body,'Poskytovateľ','additional_manager',[['','—'],...available.map(key=>[key,names[key]])]);
    const buttons=group();
    const confirm=button(buttons,'Potvrdiť manažéra',()=>save(roster.length+1,select.value,roster));
    confirm.disabled=true;
    select.onchange=()=>{confirm.disabled=!available.includes(select.value);};
    button(buttons,'Späť',()=>goto(nextStep()));
  }
  function summary() {
    const details=add(body,'details');details.className='manager-settings';
    const heading=add(details,'summary');
    add(heading,'span','Správa manažérov L0+').className='rd-kristal';details.open=managing;
    const roster=saved.manager_providers || saved.ready_providers;
    const panel=add(details,'div');
    row(panel,'Plánovaný počet manažérov',saved.managers_target);
    row(panel,'Plánovaný počet uzlov',saved.nodes_target);
    const live=add(panel,'div');paintLive=()=>liveCounts(live);paintLive();
    if((saved.verified_nodes || 0)<Math.max(2,saved.nodes_target))nodeGuide(panel);
    if(!saved.manager_providers)add(panel,'p','Zostava ešte nebola vybraná.');
    // Each manager of the roster opens its agent card over this view.
    if(window.NexusAgentCard && roster.length){
      const cards=add(panel,'p');cards.className='nx-manager-cards';
      add(cards,'span','Karty manažérov');cards.append(' ');
      roster.forEach((key,i)=>{
        if(i)cards.append(', ');
        NexusAgentCard.link(cards,names[key] || key,{agent_id:'manager-slot:'+key,provider:key}).dataset.userContent='';
      });
    }
    const control=field(panel,'Spravovať účet','manager_account',roster.map(key=>[key,names[key] || key]));
    control.value=roster.includes(managedKey)?managedKey:readyIn(roster)[0] || roster[0] || '';
    control.closest('label').hidden=roster.length===0;
    const mount=add(panel,'div');
    let mountedKey=null,account=null;
    function openAccount(){
      if(!details.open || !control.value || mountedKey===control.value)return;
      managedKey=mountedKey=control.value;
      account=actions.mount(mount,mountedKey,saved.path==='migration');
    }
    details.ontoggle=()=>{
      if(!details.isConnected)return;
      managing=details.open;
      if(managing)openAccount();
      else {actions.park();mountedKey=null;account=null;}
    };
    control.onchange=openAccount;
    if(managing)openAccount();
    showRequests(panel);
    const changes=group(panel);
    button(changes,'Zmeniť nastavenia',()=>{managing=false;goto('manager_count');});
    if(window.nxAgentWizard)button(changes,'Pridať agenta alebo účet',event=>window.nxAgentWizard.open({origin:event.currentTarget}));
    if(window.nxAgentWizard)button(changes,'Pripojiť kľúčom API',event=>window.nxAgentWizard.open({origin:event.currentTarget,way:'key'}));
    const accessStep=add(body,'section');
    accessStep.hidden=true;
    const showAccess=()=>showBootstrapAccess(accessStep,{report:text=>{notice.textContent=text;}});
    void showAccess();
    const buttons=group();
    if(saved.path==='new')button(buttons,'Vytvoriť nový projekt',actions.project);
    else if(hasTeam()){
      const team=add(body,'details');
      teamPanel=team;
      add(team,'summary','Prvé spoločné zadanie');
      const content=add(team,'div','Načítava sa…');
      const memberState={ready:'Pripravený',unbound:'Čaká na pripojenie',disconnected:'Offline',
        stale:'Zastarané',busy:'Pracuje',quota_exhausted:'Limit vyčerpaný',unknown:'Stav neznámy'};
      const taskState={new:'Čaká na predchádzajúci krok',ready:'Čaká na prevzatie',assigned:'Čaká na prevzatie',notified:'Čaká na prevzatie',
        claimed:'Prevzaté',in_progress:'Pracuje',submitted:'Odovzdané',in_review:'Čaká na kontrolu',done:'Dokončené',
        waiting_limit:'Limit vyčerpaný',waiting_human:'Čaká na vlastníka',unknown_result:'Výsledok nepotvrdený',
        failed:'Zlyhalo',cancelled:'Zrušené'};
      let rendered=null,prepareKey=null,prepareRequest=null,preparing=false;
      updateTeam=data=>{
        if(!team.open || !team.isConnected)return;
        const plan=data?.first_assignment;
        const key=JSON.stringify([plan,data?.brief]);
        if(rendered===key)return;
        const focused=content.contains(document.activeElement)?document.activeElement:null;
        rendered=key;content.replaceChildren();
        if(!plan || !Array.isArray(plan.members)){
          add(content,'p','Stav spoločného zadania sa nepodarilo overiť.');
          const retry=button(content,'Obnoviť stav',readTeam);
          if(focused)retry.focus();
          return;
        }
        const prepared=plan.prepared_local;
        if(prepared){
          add(content,'p','Čiastkové úlohy sú pripravené v Nexuse.');
          if(notice.dataset.teamError){notice.textContent='';delete notice.dataset.teamError;}
        }
        const members=add(content,'ul');
        for(const member of plan.members){
          const item=add(members,'li');
          const name=add(item,'strong');agentNames(name,[member.provider]);
          name.dataset.userContent='';
          item.append(' · ');
          add(item,'span',member.eligible?'Pripravený':memberState[member.state] || 'Stav neznámy');
          const step=prepared?.ordered_steps?.find(s=>s.provider===member.provider);
          if(step){
            item.append(' · ');
            add(item,'span',taskState[step.task_state] || 'Stav neznámy');
          }
          if(!member.eligible && roster.includes(member.provider)){
            item.append(' ');
            const manage=button(item,'Spravovať účet',()=>{
              control.value=member.provider;details.open=true;managing=true;
              openAccount();control.focus();
            });
            manage.id='nx-team-manage-'+member.provider;
            name.id='nx-team-name-'+member.provider;
            manage.setAttribute('aria-labelledby',manage.id+' '+name.id);
          }
        }
        if(prepared){
          const result=add(content,'p');
          add(result,'strong','Spoločný výsledok');result.append(' · ');
          add(result,'span',taskState[prepared.result_state] || 'Stav neznámy');
        }
        if(plan.state==='coordination_unavailable')add(content,'p','Spoločné odovzdanie práce zatiaľ nie je dostupné.');
        else if(plan.state==='roster_incomplete' || plan.state==='setup_required')add(content,'p','Dokonči výber manažérov pre toto zadanie.');
        if(typeof data.brief==='string'){
          for(const paragraph of data.brief.split('\n\n'))add(content,'p',paragraph).dataset.userContent='';
        }
        const address=plan.can_address_local===true && !prepared?.addressed_message_id;
        if(plan.can_prepare_local===true && (!prepared || address) && Number.isInteger(plan.roster_revision) && data.brief_digest){
          const prepare=button(content,address?'Pripraviť úlohy a uložiť správu pre vybraných manažérov':'Pripraviť čiastkové úlohy v Nexuse',async()=>{
            if(preparing)return;
            preparing=true;prepare.disabled=true;
            const key=plan.roster_revision+'/'+data.brief_digest+'/'+address;
            if(prepareKey!==key){prepareKey=key;prepareRequest=crypto.randomUUID();}
            try{
              const receipt=await request('/first-assignment/prepare',{request_id:prepareRequest,
                expected_roster_revision:plan.roster_revision,brief_digest:data.brief_digest,...(address?{address_selected:true}:{})});
              if(receipt?.addressed_message_id)await actions.messagePrepared?.();
            }catch{
              if(team.isConnected && team.open){
                notice.dataset.teamError='true';notice.textContent='Prípravu úloh sa nepodarilo potvrdiť. Obnov stav zadania.';
              }
            }finally{
              preparing=false;rendered=null;
              if(team.isConnected && team.open)await readTeam();
            }
          });
          prepare.id='nx-team-prepare';
          prepare.disabled=preparing;
        }
        if(focused){
          const next=focused.id && document.getElementById(focused.id);
          (next && !next.disabled?next:team.querySelector('summary')).focus();
        }
      };
      async function readTeam(){
        try{const data=await actions.snapshot();if(team.isConnected && team.open)updateTeam?.(data);}
        catch{if(team.isConnected && team.open)updateTeam?.(null);}
      }
      team.ontoggle=()=>{if(team.open)void readTeam();};
    }
    else button(buttons,'Prejsť k zadaniu migrácie',()=>{
      const ready=readyIn(roster);
      if(ready.length && !ready.includes(control.value))control.value=ready[0];
      details.open=true;managing=true;openAccount();
      if(ready.includes(control.value))account?.openAssignment();
      if(roster.length)control.focus();else panel.querySelector('.setup-actions button')?.focus();
    });
  }
  function slotNumber(heading,slot,total){
    add(heading,'span','Manažér');heading.append(' '+slot+' / '+total);
  }
  function revisitAccount(){
    const draft=saved.manager_draft, index=draft?.providers.indexOf(revisitKey) ?? -1;
    if(index<0){goto(nextStep(),false);return;}
    const heading=add(body,'h3');heading.tabIndex=-1;
    slotNumber(heading,index+1,draft.target);
    heading.append(' · ');add(heading,'bdi',names[revisitKey] || revisitKey).dataset.userContent='';
    const back=button(group(),'',()=>{
      goto(nextStep(),false);
      body.querySelector('[name=manager_provider]')?.focus();
    });
    add(back,'span','Späť k nastaveniu');back.append(' · ');
    slotNumber(back,draft.providers.length+1,draft.target);
    actions.mount(add(body,'div'),revisitKey);
    heading.focus();
  }
  function draftKey(slot,revision=saved.revision){
    return 'nexus.manager-slot.'+db.first+'.'+revision+'.'+slot;
  }
  function render() {
    if(!saved)return;
    teamPanel=null;updateTeam=null;
    actions.park();parking.append(providerRequests);providerRequests.hidden=true;
    body.replaceChildren();paintLive=null;
    titleText.textContent=step==='summary'?'Správa manažérov L0+':'Úvodné nastavenie';
    title.hidden=step==='summary';
    if(step==='revisit_manager'){revisitAccount();return;}
    if(step==='append_manager'){appendManager();return;}
    if(['summary','nodes','path'].includes(step))managerShortcut();
    if(step==='summary'){summary();return;}
    const stage=add(body,'h3');
    const target=saved.manager_draft?.target || saved.managers_target || 3;
    if(step==='manager_count'){
      stage.textContent='Počet manažérov L0+';
      const count=field(body,'Koľko manažérov L0+ chceš zapojiť?','manager_count',choices.managers);
      count.value=String(target);
      const risk=add(body,'p');risk.className='setup-risk';
      const reconfirm=add(body,'p','Po zmene počtu znova potvrdíš jednotlivých manažérov.');
      count.onchange=()=>{
        risk.textContent=risks.managers[count.value];
        reconfirm.hidden=!saved.manager_draft?.providers.length || +count.value===saved.manager_draft.target;
      };count.onchange();
      button(group(),'Nastaviť manažérov',()=>save(+count.value));
    }else if(step==='manager_slot'){
      const draft=saved.manager_draft;
      if(!draft){goto(nextStep(),false);return;}
      const slot=draft.providers.length+1;
      slotNumber(stage,slot,draft.target);
      const earlier=group();
      const revisits=draft.providers.map(key=>{
        const link=button(earlier,'',()=>{revisitKey=key;goto('revisit_manager',false);});
        add(link,'span','Spravovať účet');link.append(' · ');
        add(link,'bdi',names[key] || key).dataset.userContent='';
        return [key,link];
      });
      const available=candidates.filter(key=>!draft.providers.includes(key));
      const control=field(body,'Poskytovateľ','manager_provider',available.map(key=>[key,names[key]]));
      let local;
      try{local=sessionStorage.getItem(draftKey(slot));}catch{}
      const existing=saved.manager_providers?.[slot-1] || (draft.target===1 && saved.ready_providers.length===1?saved.ready_providers[0]:null);
      control.value=available.includes(local)?local:available.includes(existing)?existing:available[0] || '';
      const accountHost=add(body,'div');
      const buttons=group();
      const proceed=button(buttons,'Potvrdiť manažéra',()=>save(slot,control.value));
      paintLive=()=>{
        for(const [key,link] of revisits)link.hidden=saved.ready_providers.includes(key);
        earlier.hidden=revisits.every(([,link])=>link.hidden);
        proceed.disabled=!control.value;
        proceed.textContent=saved.ready_providers.includes(control.value)?'Potvrdiť manažéra':'Pripojiť neskôr a pokračovať';
      };
      control.onchange=()=>{
        try{sessionStorage.setItem(draftKey(slot),control.value);}catch{}
        if(control.value)actions.mount(accountHost,control.value);
        paintLive();
      };
      control.onchange();
      showRequests(body);
      button(group(),'Zmeniť počet manažérov',()=>goto('manager_count'));
    }else if(step==='nodes'){
      stage.textContent='Uzly mozgu';
      const count=field(body,'Na koľkých uzloch má mozog bežať?','nodes',choices.nodes);
      count.value=String(saved.nodes_target || 3);
      const live=add(body,'div');paintLive=()=>liveCounts(live);paintLive();
      const risk=add(body,'p');risk.className='setup-risk';
      const guide=add(body,'div');
      count.onchange=()=>{
        risk.textContent=risks.nodes[count.value];guide.replaceChildren();
        if(+count.value>1)nodeGuide(guide);
      };count.onchange();
      button(group(),'Pokračovať k výberu štartu',()=>save(+count.value));
      button(group(),'Späť',()=>goto('manager_count'));
    }else if(step==='path'){
      stage.textContent='Spôsob štartu';
      add(body,'p','Chceš začať s prázdnym projektom alebo pripraviť presun existujúcich agend?');
      const buttons=group();
      button(buttons,'Začať s novým projektom',()=>save('new'));
      button(buttons,'Pripraviť migráciu',()=>save('migration'));
      button(group(),'Späť',()=>goto('nodes'));
    }
  }
  function accept(data,navigate=false) {
    if(saved && data.revision<saved.revision)return;
    const previous=saved, key=JSON.stringify([data.revision,data.ready_providers,data.provider_states,data.verified_nodes]);
    saved=data;actions.nominations?.(data.manager_providers || data.manager_draft?.providers || []);
    if(navigate || !previous)goto(nextStep(),navigate);
    else if(previous.revision!==data.revision){
      // Never replace a draft choice on a background read.
      if(step==='summary' || step==='revisit_manager')goto(nextStep(),false);
      else if(step==='nodes' && !data.managers_target || step==='path' && !data.nodes_target)goto(nextStep(),false);
      else paintLive?.();
    } else if(lastKey!==key){
      paintLive?.();
    }
    lastKey=key;
  }
  async function reload(force=false) {
    if(!host.isConnected || busy)return;
    loadHealth(force);
    if(fetchPromise)return fetchPromise;
    if(!force && Date.now()-lastLoad<5000)return;
    lastLoad=Date.now();
    fetchPromise=request('/setup').then(data=>{
      if(!host.isConnected || busy)return;
      if(!saved || notice.dataset.unavailable){notice.textContent='';delete notice.dataset.unavailable;}
      accept(data);
    }).catch(()=>{
      if(!host.isConnected)return;
      notice.dataset.unavailable='true';notice.replaceChildren();
      add(notice,'span','Stav nastavenia sa nepodarilo načítať.');
      button(notice,'Obnoviť stav',()=>reload(true));
    }).finally(()=>{fetchPromise=null;});
    return fetchPromise;
  }
  async function save(value,provider,roster) {
    if(busy || !saved)return;
    const from=step, revision=editRevision;
    if(from==='manager_count' && revision===saved.revision && saved.manager_draft?.target===value){
      goto('manager_slot');return;
    }
    busy=true;
    const controls=[...body.querySelectorAll('button,select')].filter(node=>!node.disabled);
    controls.forEach(node=>node.disabled=true);
    try {
      const operation=from==='append_manager'?'managers':from;
      retry=setupAttempt(retry,revision,operation,value,provider,roster);
      const next=await request('/setup',retry);
      if(!host.isConnected)return;
      if(from==='manager_slot'){try{sessionStorage.removeItem(draftKey(value));}catch{}}
      if(from==='manager_count' && saved.manager_draft){
        // Changing the count starts a new DB draft. Restore old choices as editable defaults.
        saved.manager_draft.providers.slice(0,value).forEach((key,index)=>{
          try{sessionStorage.setItem(draftKey(index+1,next.revision+index),key);}catch{}
        });
      }
      saved=next;retry=null;actions.nominations?.(next.manager_providers || next.manager_draft?.providers || []);
      if(from==='append_manager'){managedKey=provider;managing=true;}
      const dest=from==='append_manager'?nextStep():from==='manager_count'?'manager_slot':from==='manager_slot'?(next.manager_draft?'manager_slot':'nodes'):from==='nodes'?'path':'summary';
      notice.textContent='';delete notice.dataset.unavailable;goto(dest);
      if(dest==='summary')actions.completed().catch(()=>{});
      // The completed decision survives navigation, reloads and restarts.
    } catch(e){
      if(!host.isConnected)return;
      if(e.status===409){
        try {
          const latest=await request('/setup');
          if(!host.isConnected)return;
          retry=null;accept(latest,true);
          notice.textContent='Nastavenie sa medzitým zmenilo. Skontroluj uložené voľby.';
        } catch {notice.textContent=e.message;}
      } else notice.textContent=e.message;
    } finally {busy=false;controls.forEach(node=>node.disabled=false);}
  }
  const api={
    reload,hasTeam,
    openManagerSettings(key){
      if(!saved || busy)return false;
      if(saved.manager_draft?.providers.includes(key) && !saved.manager_providers?.includes(key)){
        revisitKey=key;goto('revisit_manager',false);return true;
      }
      if(!saved.manager_providers?.includes(key))return false;
      managedKey=key;managing=true;
      if(step!=='summary')goto('summary',false);
      const details=body.querySelector('.manager-settings'),control=details?.querySelector('[name=manager_account]');
      if(!control || ![...control.options].some(option=>option.value===key))return false;
      details.open=true;control.value=key;control.onchange();control.focus();return true;
    },
    openTeam(){if(teamPanel){teamPanel.open=true;teamPanel.querySelector('summary').focus();}},
    updateTeam(data){updateTeam?.(data);},
    allowsProvider(key){return !saved?.manager_providers || saved.manager_providers.includes(key);},
    // A roster saved elsewhere (the agent card) replaces the shown one like a background read; a draft stays.
    adopt(data){if(host.isConnected && data && typeof data==='object' && Number.isInteger(data.revision))accept(data);},
    connected:()=>host.isConnected
  };
  window.nxSetupFlow=api;
  // The wizard "Pridať agenta alebo účet" (agent-wizard.js) borrows the provider panel of this flow and gives it back.
  window.nxAgentWizard?.connect({mount:actions.mount,park:actions.park,
    restore(){if(host.isConnected && saved)render();},openManager:key=>api.openManagerSettings(key)});
  return api;
}
