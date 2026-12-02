// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
function showOnboarding(parent,chat) {
  const panel = add(parent,'section');
  panel.className='first-provider';
  showProviderRequests(panel);
  const slots = new Map((db.l0_providers || []).map(slot=>[slot.provider_key,slot]));
  if(!slots.size){
    add(panel,'p','Zatiaľ bez záznamov.');
    return {migration(){},open(){parent.open=true;},openAssignment(){parent.open=true;}};
  }
  const provider = field(panel,'Poskytovateľ','provider',
    [...slots].map(([key,slot])=>[key,slot.selector_label]));
  const mode=field(panel,'Spôsob pripojenia','mode',[]);
  function setModes() {
    mode.replaceChildren();
    const modes=slots.get(provider.value)?.modes || [];
    if(modes.includes('subscription')){
      const option=add(mode,'option','Predplatné ChatGPT');option.value='subscription';
    }
    if(modes.includes('api')){
      const option=add(mode,'option','API s vlastnou fakturáciou');option.value='api';
    }
    mode.disabled=modes.length<=1;

  }
  const controls = add(panel,'div'), results = add(panel,'div');
  let generation = 0;
  let taskView=false, migration=false, displayed=null;
  async function call(data) {
    const response = await fetch('/provider',{method:'POST',
      headers:{'X-Nexus-Key':token,'Content-Type':'application/json'},body:JSON.stringify(data)});
    if (!response.ok) throw Error(response.status===403?'Otvor konzolu novým tunelom.':
      response.status===503?'MariaDB je nedostupná. Obnov stav pred opakovaním.':
      'Úkon sa nepodaril. Skontroluj pripojenie, účet, prístup k modelu a dostupný limit. Potom obnov stav.');
    return response.json();
  }
  function action(box,label,fn) {
    const b = button(box,label,async()=>{
      b.disabled=true;
      try {statusBox.textContent=''; await fn();}
      catch(e){statusBox.textContent=e.message;}
      finally {b.disabled=false;}
    });
  }
  const names = Object.fromEntries([...slots].map(([key,slot])=>[key,slot.display_name]));
  let stopWatching=()=>{};
  let shownChoice='';
  const loginText={
    idle:'Poskytovateľ čaká na pripojenie.',
    pending:'Čaká sa na potvrdenie v OpenAI.',
    ready:'Relácia je pripravená.',
    failed:'Prihlásenie sa nepodarilo. Môžeš ho skúsiť znova.',
    expired:'Platnosť prihlásenia vypršala. Môžeš ho začať znova.'
  };
  function loginState(session) {
    return session.ready ? 'ready' : (session.login_state || 'idle');
  }
  function watchLogin(rev,selected,initialState,message) {
    stopWatching();
    const events=new AbortController();
    let timer, checking=false, delay=2500;
    const valid=()=>!events.signal.aborted && panel.isConnected && rev===generation;
    function stop() {
      events.abort();
      clearTimeout(timer);
      removed.disconnect();
    }
    const removed=new MutationObserver(()=>{if(!panel.isConnected)stop();});
    removed.observe(pane,{childList:true});
    stopWatching=stop;
    async function check() {
      if(!valid() || checking)return;
      clearTimeout(timer);
      checking=true;
      try {
        const session=await call({action:'status',...selected});
        if(!valid())return;
        if(loginState(session)!==initialState) {
          const snapshot=await chat.snapshot();
          if(valid())await refresh(session,snapshot);
          return;
        }
        message.textContent=loginText[initialState];
        delay=2500;
      } catch {
        if(valid())message.textContent='Overovanie prihlásenia bude pokračovať po obnovení spojenia.';
        delay=Math.min(delay*2,15000);
      } finally {
        checking=false;
        if(valid() && (initialState==='pending' || delay>2500))timer=setTimeout(check,delay);
      }
    }
    window.addEventListener('focus',check,{signal:events.signal});
    window.addEventListener('online',check,{signal:events.signal});
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)check();},{signal:events.signal});
    if(initialState==='pending')timer=setTimeout(check,delay);
  }
  async function refresh(knownSession=null,knownSnapshot=null) {
    const rev=++generation, name=provider.value, choice=mode.value;
    stopWatching();
    const slot=slots.get(name);
    if(!slot?.app_installed || !slot.modes?.length){
      controls.replaceChildren();results.replaceChildren();displayed=null;taskView=false;shownChoice='';
      add(controls,'p','Oficiálna aplikácia na tomto uzle nie je pripravená.');
      return;
    }
    const selected={provider:name,mode:choice};
    const sameChoice=shownChoice===name+'/'+choice;
    if(!sameChoice){controls.replaceChildren();results.replaceChildren();}
    let snapshot,session;
    try {
      [snapshot,session]=await Promise.all([knownSnapshot || chat.snapshot(),knownSession || call({action:'status',...selected})]);
    } catch(e) {
      if(rev!==generation || !panel.isConnected)return;
      const previous=controls.querySelector('[data-login-state]');
      if(choice==='subscription' && sameChoice && previous) {
        watchLogin(rev,selected,previous.dataset.loginState,previous);
      }
      throw e;
    }
    if (rev!==generation || !panel.isConnected) return;
    const state=loginState(session);
    const challenge=sameChoice && state==='pending' ? controls.querySelector('[data-challenge]') : null;
    shownChoice=name+'/'+choice;
    controls.replaceChildren();results.replaceChildren();
    add(controls,'p',slot.application).dataset.userContent='';

    chat.connectionState(session.ready);
    if(!session.ready)taskView=false;
    else if(snapshot.attempts.some(row=>row.provider===name))taskView=true;
    const message=add(controls,'p',loginText[state]);
    message.setAttribute('role','status');
    if(choice==='subscription')message.dataset.loginState=state;
    const actions = document.createElement('div');
    actions.className = 'nx-provider-actions';
    if (session.ready) {
      action(actions,'Odpojiť účet',async()=>{taskView=false;await call({action:'disconnect',...selected});await refresh();});
    } else if (choice==='subscription') {
      action(actions,'Prihlásiť cez ChatGPT',async()=>{
        stopWatching();
        let auth;
        try {
          auth=await call({action:'login',...selected});
        } catch(e) {
          if(rev!==generation || !panel.isConnected)return;
          await refresh();
          throw e;
        }
        if (rev!==generation || !panel.isConnected) return;
        message.dataset.loginState='pending';
        message.textContent=loginText.pending;
        showGuide('Potvrdenie zariadenia','Otvor stránku OpenAI, skontroluj účet a potvrď kód z tejto konzoly. Stav sa obnoví automaticky.');
        controls.querySelector('[data-challenge]')?.remove();
        const challenge=add(controls,'div');challenge.dataset.challenge='';
        const link=add(challenge,'a','Otvoriť prihlásenie OpenAI');
        link.href=auth.url;link.target='_blank';link.rel='noopener noreferrer';
        add(challenge,'p','Na stránke poskytovateľa potvrď kód '+auth.code+'.');
        watchLogin(rev,selected,'pending',message);
      });
    } else {
      const link=add(controls,'a','Otvoriť konzolu poskytovateľa');
      link.href=slots.get(name).console_url;link.target='_blank';link.rel='noopener noreferrer';
      const key=field(controls,'API kľúč','credential');key.type='password';key.autocomplete='off';
      const model=field(controls,'Presné ID modelu dostupného v účte','model');
      add(controls,'p','API má vlastnú fakturáciu. Overenie modelu a vypracovanie plánu môžu spotrebovať kredit. Po reštarte služby treba účet znovu pripojiť.');
      if(name==='claude')add(controls,'p','Claude Code má na overenie rozpočet 0,10 USD a na plán 0,75 USD.');
      action(actions,'Súhlasím s použitím API a pripájam účet',async()=>{
        const credential=key.value; key.value='';
        await call({action:'connect',api_consent:true,...selected,credential,model:model.value.trim()});
        await refresh();
      });
    }
    controls.append(actions);
    action(actions,'Obnoviť stav',()=>refresh());
    if(challenge)controls.append(challenge);
    if(choice==='subscription')watchLogin(rev,selected,state,message);
    displayed={snapshot,session,selected,rev,state,choice};
    present();
  }
  function present(){
    if(!displayed || displayed.rev!==generation || !panel.isConnected)return;
    const {snapshot,session,selected,rev,state,choice}=displayed;
    results.replaceChildren();
    if (session.ready && !migration) {
      return;
    } else if (taskView && migration) {
      renderAttempts(snapshot,session,selected,rev);
    } else if (session.ready) {
      showGuide('Účet je pripojený','Môžeš skontrolovať prvé zadanie. Pred odoslaním uvidíš celý text a zvolený spôsob pripojenia.');
      action(results,'Zobraziť prvé zadanie',()=>{taskView=true;renderAttempts(snapshot,session,selected,rev);});
    } else if (state==='pending') {
      showGuide('Potvrdenie zariadenia','Otvor stránku OpenAI, skontroluj účet a potvrď kód z tejto konzoly. Stav sa obnoví automaticky.');
    } else if (choice==='subscription') {
      showGuide('Prihlásenie cez predplatné','Vyber poskytovateľa a spôsob pripojenia. Tlačidlom Prihlásiť cez ChatGPT si vyžiadaš odkaz a jednorazový kód.');
    } else {
      showGuide('Pripojenie cez API','Otvor konzolu poskytovateľa a vyber projekt s povolenou fakturáciou. Zadaj jeho kľúč a ID modelu. Po potvrdení Nexus overí prístup.');
    }

  }
  function showGuide(title,text) {
    results.replaceChildren();add(results,'h3',title);add(results,'p',text);
  }
  function renderAttempts(snapshot,session,selected,rev) {
    if(!migration || rev!==generation || !panel.isConnected)return;
    const name=selected.provider;
    results.replaceChildren();
    if(!chat.allowsProvider(name)){
      add(results,'p','Pre zadanie vyber poskytovateľa zo svojej zostavy manažérov.');
      return;
    }
    const previous=snapshot.attempts.filter(x=>x.provider===name).at(-1);
    if(previous?.status==='answered'){
      add(results,'p','Agent odpovedal');
      const link=add(results,'a','Prejsť na rozhovor');
      link.href='#first-chat-title';
    }
    if(session.ready && (!previous || previous.status==='uncertain')) {
      add(results,'h3','Zadanie migrácie');
      add(results,'p',snapshot.brief).dataset.userContent='';
      const rid=crypto.randomUUID();
      action(results,previous?'Odoslať znova (môže spotrebovať ďalší kredit)':'Odoslať zobrazené zadanie agentovi '+names[name],async()=>{
        await call({action:'assign',...selected,send_brief:true,request_id:rid,retry_of:previous?.request_id});
        await refresh();
      });
    }
    if(snapshot.attempts.some(x=>x.status==='sending')) {
      setTimeout(async()=>{
        if(rev!==generation || !panel.isConnected) return;
        try {
          const next=await chat.snapshot();
          if(rev===generation && panel.isConnected) renderAttempts(next,session,selected,rev);
        } catch(e) {if(rev===generation && panel.isConnected) statusBox.textContent=e.message;}
      },5000);
    }
  }
  mode.onchange=()=>{taskView=false;refresh().catch(e=>statusBox.textContent=e.message);};
  provider.onchange=()=>{setModes();mode.onchange();};
  provider.onchange();
  return {
    migration(enabled){
      migration=enabled;taskView=false;present();
    },
    async openAssignment(readyProviders){
      this.open(null);
      if(!migration)return;
      const hasDraft=[...controls.querySelectorAll('input')].some(input=>input.value);
      if(hasDraft || !readyProviders.length)return;
      const initial=generation;
      const current=provider.value;
      const target=readyProviders.includes(current)?current:readyProviders[0];
      const modes=[...(slots.get(target)?.modes || [])];
      if(target===current && modes.includes(mode.value)){
        modes.splice(modes.indexOf(mode.value),1);modes.unshift(mode.value);
      }
      try{
        for(const candidate of modes){
          const session=await call({action:'status',provider:target,mode:candidate});
          if(!migration || initial!==generation || !panel.isConnected ||
             [...controls.querySelectorAll('input')].some(input=>input.value))return;
          if(!session.ready)continue;
          provider.value=target;setModes();mode.value=candidate;
          taskView=true;
          await refresh(session);
          return;
        }
      }catch(e){if(initial===generation)statusBox.textContent=e.message;}
    },
    open(preferred){
      parent.open=true;
      const editing=[...controls.querySelectorAll('input')].some(input=>input.value);
      if(preferred && provider.value!==preferred && !editing){
        provider.value=preferred;provider.onchange();
      }
      parent.scrollIntoView({block:'start'});
      provider.focus({preventScroll:true});
    }
  };
}

function showProviderRequests(parent){
  const details=add(parent,'details');
  add(details,'summary','Chýba poskytovateľ?');
  const form=add(details,'form');
  const name=field(form,'Názov poskytovateľa','suggested_provider');
  name.required=true;name.maxLength=100;
  const url=field(form,'Oficiálna dokumentácia (nepovinné)','documentation_url');
  url.type='url';url.maxLength=512;url.placeholder='https://';
  const send=add(form,'button','Navrhnúť poskytovateľa');
  const status=add(details,'p');
  status.setAttribute('role','status');
  const list=add(details,'ul');
  let generation=0;
  function paint(result){
    list.replaceChildren();
    for(const entry of result.proposals){
      const li=add(list,'li');
      add(li,'strong',entry.name).dataset.userContent='';
      add(li,'p','Nepripojený · čaká na overenie konektora');
      if(entry.documentation_url)add(li,'small',entry.documentation_url).dataset.userContent='';
    }
  }
  details.addEventListener('toggle',async()=>{
    if(!details.open || send.disabled)return;
    const run=++generation;
    try{const result=await request('/provider-requests');if(run===generation)paint(result);}
    catch(e){if(run===generation)status.textContent=e.message;}
  });
  form.onsubmit=async event=>{
    event.preventDefault();
    if(send.disabled)return;
    ++generation;send.disabled=true;
    try{
      const payload={name:name.value.trim(),documentation_url:url.value.trim()};
      const response=await fetch('/provider-requests',{method:'POST',
        headers:{'X-Nexus-Key':token,'Content-Type':'application/json'},body:JSON.stringify(payload)});
      if(response.status===422){
        const errors={excluded:'Tohto poskytovateľa nemožno zaradiť do L0+.',supported:'Poskytovateľ už je v zozname.',
          invalid:'Skontroluj názov a odkaz HTTPS bez prihlasovacích údajov alebo parametrov.'};
        status.textContent=errors[(await response.json()).error] || errors.invalid;return;
      }
      if(!response.ok)throw Error(response.status===403?'Otvor konzolu novým tunelom.':'Návrh sa nepodarilo uložiť.');
      paint(await response.json());form.reset();status.textContent='Návrh je zaevidovaný.';
    }catch(e){status.textContent=e.message;}
    finally{send.disabled=false;}
  };
}
