// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
function showOnboarding(parent,chat,providerKey,filteredMount=false) {
  const panel = add(parent,'section');
  panel.className='first-provider';
  const slots = new Map((db.l0_providers || []).map(slot=>[slot.provider_key,slot]));
  if(!slots.has(providerKey)){
    add(panel,'p','Zatiaľ bez záznamov.');
    return {migration(){},openAssignment(){}};
  }
  let slot=slots.get(providerKey);
  function vendorText(parent,tag,source,key){
    const node=add(parent,tag,source[key+'_sk'] || '');
    if(source[key+'_en'])node.dataset.vendorEnglish=source[key+'_en'];
    // Run after assigning the fallback attribute, including the first render.
    return node;
  }
  const mode=field(panel,'Spôsob pripojenia','mode',[]);
  const modeLabel=mode.closest('label');
  const isSDK=()=>slot.access?.app_status==='official_sdk' || providerKey==='cerebras' && slot.access?.methods?.some(m=>m.id==='cerebras_sdk_api');
  const prepStates={pending:'Prebieha príprava aplikácie.',failed:'Príprava aplikácie zlyhala.'};
  let installTimer,installRevision=0,loginAfterInstall=null;
  const officialTerminal=method=>method?.flow==='official_terminal';
  const deviceMethod=method=>method?.nexus_mode==='subscription' && method.flow!=='api_key' && !officialTerminal(method);
  const loginLabel=()=>providerKey==='codex'?'Prihlásiť cez ChatGPT':'Prihlásiť sa u poskytovateľa';
  let methods,allowedMethod=null;
  function setModes(previous) {
    // Older servers only advertise methods they can execute.
    const all=slot.access?.methods || (slot.modes || []).map(key=>({
      id:key,nexus_mode:key,label_sk:key==='subscription'?'Predplatné ChatGPT':'API s vlastnou fakturáciou'
    }));
    const offered=allowedMethod ? all.filter(method=>allowedMethod(method,slot)) : all;
    methods=new Map(offered.map(method=>{
      const unique=method.nexus_mode && offered.filter(other=>other.nexus_mode===method.nexus_mode).length===1;
      // Previously these two Qwen routes were the sole options in their billing mode.
      const savedQwenChoice=providerKey==='qwen' && ['qwen_account','qwen_cloud_intl_standard'].includes(method.id);
      return [(unique && !officialTerminal(method)) || savedQwenChoice ? method.nexus_mode : method.id,method];
    }));
    mode.replaceChildren();
    const placeholder=add(mode,'option','Vyber spôsob pripojenia');
    placeholder.value='';
    const personal=providerKey==='claude'?methods.get('claude_personal'):null;
    const manager=providerKey==='claude'?methods.get('claude_manager_terminal'):null;
    const defaultMethod=(providerKey==='claude' && methods.get('claude_subscription')) || manager || personal;
    const forManager=method=>Boolean(method.nexus_mode) || (officialTerminal(method) && method.id!=='antigravity_personal') || method.flow==='vault_worker_api';
    for(const [connected,label] of [[true,'Pripojenie manažéra k Nexusu'],[false,'Samostatné použitie u poskytovateľa']]){
      const entries=[...methods].filter(([,method])=>forManager(method)===connected);
      if(!entries.length)continue;
      const group=document.createElement('optgroup');
      group.label=label;mode.append(group);
      for(const [id,method] of entries)vendorText(group,'option',method,'label').value=id;
    }
    modeLabel.hidden=!methods.size;
    mode.value=methods.has(previous)?previous:defaultMethod?.id || (providerKey==='codex' && methods.has('subscription')?'subscription':'');
  }
  const help = add(panel,'div');
  const controls = add(panel,'div'), results = add(panel,'div');
  const accountStatus=add(panel,'p');accountStatus.setAttribute('role','status');
  let generation = 0;
  let taskView=false, migration=false, displayed=null;
  const holderChallenges=new WeakMap();
  const holderCode=selected=>(selected.provider==='codex' && selected.access_method==='chatgpt_device') ||
    (selected.provider==='grok' && selected.access_method==='grok_device');
  const denied=error=>error?.status===401 || error?.status===403;
  const hasHolderCode=session=>typeof session.connection_id==='string' && Boolean(session.connection_id.trim() && session.url && session.code);
  function matchesHolderCode(node,session) {
    const saved=holderChallenges.get(node);
    return Boolean(hasHolderCode(session) && saved && saved.connection===session.connection_id
      && saved.url===session.url && saved.code===session.code);
  }
  async function call(data) {
    const response = await fetch('/provider',{method:'POST',
      headers:{'X-Nexus-Key':token,'Content-Type':'application/json'},body:JSON.stringify(data)});
    if(response.status===409){
      const {error:code,review_id:reviewId}=await response.json().catch(()=>({}));
      if(code==='brief_preview_changed'){
        taskView=false;
        await refresh();
        throw Error('Zadanie sa zmenilo. Otvor nový náhľad a skontroluj ho pred odoslaním.');
      }
      if(code==='agent_readiness_required' || code==='agent_busy') throw Error('Zadanie sa neodoslalo. Skontroluj dostupnosť agenta.');
      // 2001373: the selected Codex holder has no plan route yet; nothing was recorded or started.
      if(code==='first_plan_route_unavailable') throw Error('Plán sa neodoslal. Nič sa nespustilo. Vybraný účet Codex ešte nie je pripravený prijímať plány. Dokonči jeho pripojenie a pošli plán znova.');
      if(code==='agent_connection_changed') throw Object.assign(Error('Pripojenie agenta sa zmenilo. Pôvodný pokus nemožno opakovať cez iný účet.'),{code,reviewId});
    }
    if(response.status===403 || (response.status===401 && holderCode(data)))throw await ownerAccessError(response);
    if(response.status===502 && data.action==='login' && data.provider==='codex' && data.access_method==='chatgpt_device')
      throw Error('Nevieme, či sa prihlásenie do Codexu začalo, lebo Nexus nedostal odpoveď. Najprv obnov stav, aby sa nespustil druhý pokus. Karta ukáže, ako to dopadlo.');
    if (!response.ok) throw Error(response.status===503?'MariaDB je nedostupná. Obnov stav pred opakovaním.':
      'Úkon sa nepodaril. Skontroluj pripojenie, účet, prístup k modelu a dostupný limit. Potom obnov stav.');
    return response.json();
  }
  function selectionChanged(){
    holderNotice('Vybraný účet sa medzitým zmenil, napríklad v inom okne. Nič sa neodpojilo ani nespustilo. Obnov stav a skontroluj, ktorý účet je teraz vybraný.');
  }
  async function refreshHolder(){
    const rev=generation+1;
    await refresh();
    if(rev!==generation || !panel.isConnected || panel.closest('[hidden]'))return;
    const active=document.activeElement;
    if(active && active!==document.body && !panel.contains(active))return;
    const status=controls.querySelector('[data-login-state],p[role="status"]');
    if(status){status.tabIndex=-1;status.focus();}else mode.focus();
  }
  function holderNotice(text){
    stopWatching();
    ++generation;
    displayed=null;taskView=false;
    controls.replaceChildren();results.replaceChildren();accountStatus.textContent='';
    const notice=add(controls,'p',text);
    notice.setAttribute('role','status');
    notice.tabIndex=-1;
    action(controls,'Obnoviť stav',refreshHolder);
    if(!panel.closest('[hidden]'))notice.focus();
  }
  function action(box,label,fn) {
    const b = button(box,label,async()=>{
      b.disabled=true;
      try {accountStatus.textContent=''; await fn();}
      catch(e){accountStatus.textContent=e.message;}
      finally {b.disabled=false;}
    });
    return b;
  }
  const names = Object.fromEntries([...slots].map(([key,slot])=>[key,slot.display_name]));
  let stopWatching=()=>{};
  let shownChoice='';
  const loginText={
    idle:'Poskytovateľ čaká na pripojenie.',
    pending:'Čaká sa na potvrdenie u poskytovateľa.',
    ready:'Relácia je pripravená.',
    reconnect_required:"Codex má po reštarte stále prihlásený účet. Ak ho chceš používať v Nexuse, odpoj účet a potom sa znova prihlás cez ChatGPT.",
    failed:'Prihlásenie sa nepodarilo. Môžeš ho skúsiť znova.',
    unverified:'Účet je prihlásený. Oficiálna aplikácia zatiaľ nepotvrdila aktívne predplatné.',
    unknown:'Stav účtu momentálne nevieme zobraziť. Môžeš skúsiť tlačidlo „Obnoviť stav“.',
    expired:'Platnosť prihlásenia vypršala. Môžeš ho začať znova.'
  };
  function loginState(session) {
    return session.ready ? 'ready' : (session.login_state || 'idle');
  }
  function codexStep(selected,session,state) {
    if(selected.provider!=='codex' || selected.access_method!=='chatgpt_device' || session.holder_verified)return '';
    // The first click only selects the personal profile (the answer carries its connection_id); the second one
    // starts the device login. Both sentences come from the console catalogue (psychological review 12. 12.).
    if(session.connection_id && (state==='personal_profile_required' || state==='idle'))
      return 'Profil je pripravený, prihlásenie sa ešte nezačalo. Klikni ešte raz na Prihlásiť cez ChatGPT. Zobrazí sa kód, ktorý potvrdíš na stránke poskytovateľa.';
    return state==='personal_profile_required' ?
      'Codex ešte nemá v Nexuse pripravený tvoj profil. Prvé kliknutie na Prihlásiť cez ChatGPT ho len pripraví a prihlásenie sa ešte nezačne. Druhým kliknutím sa zobrazí kód na potvrdenie.' : '';
  }
  function watchLogin(rev,selected,initialState,message) {
    stopWatching();
    const events=new AbortController();
    const poll=initialState==='pending' || initialState===null;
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
      if(!valid() || checking || (!poll && panel.closest('[hidden]')))return;
      clearTimeout(timer);
      checking=true;
      try {
        const session=await call({action:'status',...selected});
        if(!valid())return;
        const currentCode=controls.querySelector('[data-challenge]');
        const holderCodeChanged=holderCode(selected) && (currentCode
          ? loginState(session)!=='pending' || !matchesHolderCode(currentCode,session)
          : loginState(session)==='pending' && hasHolderCode(session));
        if(holderCodeChanged)currentCode?.remove();
        if(loginState(session)!==initialState || holderCodeChanged) {
          const snapshot=await chat.snapshot();
          if(valid())await refresh(session,snapshot);
          return;
        }
        message.textContent=codexStep(selected,session,initialState) || loginText[initialState] || loginText.unknown;
        delay=2500;
      } catch(error) {
        if(valid() && holderCode(selected)){
          controls.querySelector('[data-challenge]')?.remove();
          if(denied(error)){
            message.textContent=error.message;
            results.replaceChildren();
            stop();
            return;
          }
        }
        if(valid())message.textContent=error.status===403?error.message:'Overovanie prihlásenia bude pokračovať po obnovení spojenia.';
        delay=Math.min(delay*2,15000);
      } finally {
        checking=false;
        if(valid() && (poll || delay>2500))timer=setTimeout(check,delay);
      }
    }
    window.addEventListener('focus',check,{signal:events.signal});
    window.addEventListener('online',check,{signal:events.signal});
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)check();},{signal:events.signal});
    if(poll)timer=setTimeout(check,delay);
  }
  function guideLink(parent,url,label) {
    if(!url)return;
    const link=add(parent,'a',label);
    link.href=url;link.target='_blank';link.rel='noopener noreferrer';
  }
  async function pollInstall(ticket){
    if(ticket!==installRevision || !panel.isConnected)return;
    try{
      const latest=await call({action:'access',provider:providerKey});
      if(ticket!==installRevision || !panel.isConnected)return;
      const previous=mode.value;
      slot=latest;
      setModes(previous);
      await refresh();
    }catch(error){
      if(ticket!==installRevision || !panel.isConnected)return;
      accountStatus.textContent=error.status===403?error.message:'Stav prípravy sa nepodarilo overiť.';
      installTimer=setTimeout(()=>pollInstall(ticket),5000);
    }
  }
  function showPreparation(box,method){
    if(allowedMethod){add(box,'p','Inštalátor zatiaľ nepotvrdil pripravenosť pripojenia.');return;}
    const status=method.prepare_state ?? slot.prepare_state;
    const installFlag=method.install_flag ?? slot.access?.install_flag;
    if(status==='failed' || status==='unavailable')loginAfterInstall=null;
    if(prepStates[status])add(box,'p',prepStates[status]).setAttribute('role','status');
    if(status==='pending'){
      const ticket=installRevision;
      installTimer=setTimeout(()=>pollInstall(ticket),2200);
    }else if(status==='available' || status==='failed'){
      const label=isSDK()?'Nainštalovať oficiálne SDK Cerebras':'Nainštalovať oficiálnu aplikáciu';
      const buttonLabel=method.application && ['groq','mistral'].includes(providerKey)
        ? label+' · '+method.application : label;
      const device=deviceMethod(method);
      if(device && providerKey==='kimi')add(box,'p','Kimi dostane názov zariadenia, verziu operačného systému a trvalý identifikátor tejto inštalácie.');
      const prepareButton=action(box,buttonLabel,async()=>{
        loginAfterInstall=device?method.id:null;
        const request={action:'prepare',provider:providerKey,install_consent:true};
        if(Object.hasOwn(method,'app_installed'))request.access_method=method.id;
        const revision=installRevision;
        let result;
        try{result=await call(request);}
        catch(error){loginAfterInstall=null;throw error;}
        if(revision!==installRevision || !panel.isConnected)return;
        const previous=mode.value;
        slot=result;
        setModes(previous);
        await refresh();
      });
      if(device){
        prepareButton.replaceChildren();
        add(prepareButton,'span',buttonLabel);
        prepareButton.append(document.createTextNode(' + '));
        add(prepareButton,'span',loginLabel());
      }
    }else if(installFlag){
      add(box,'p','Aplikáciu môže pripraviť správca uzla cez inštalátor.');
      add(box,'code','sudo bash setup-ubuntu.sh '+installFlag);
    }
  }
  function showMethod(method){
    controls.replaceChildren();results.replaceChildren();displayed=null;taskView=false;shownChoice='';
    const access=slot.access;
    if(!method){
      if(!methods.size)add(controls,'p','Pripojenie zatiaľ nie je dostupné.');
      return;
    }
    if(method.flow==='vault_worker_api'){
      vendorText(controls,'p',method,'guide').setAttribute('role','status');
      return;
    }
    if(!method.nexus_mode){
      add(controls,'strong',['verified_app','official_app'].includes(access?.app_status)?'Priame použitie u poskytovateľa':'Služba poskytovateľa');
      add(controls,'p','Tento spôsob nepripojí manažéra k úlohám v Nexuse.');
    }else{
      add(controls,'p',isSDK()?'Na uzle treba pripraviť oficiálne Python SDK Cerebras.':'Na pripojenie manažéra treba pripraviť oficiálnu aplikáciu na uzle.');
    }
    if(method.guide_sk)vendorText(controls,'p',method,'guide');
    if(providerKey==='claude' && method.id==='claude_personal' && method.command){
      if(methods.has('claude_manager_terminal')){
        button(controls,'Použiť účet pre manažéra',()=>{
          mode.value='claude_manager_terminal';
          mode.dispatchEvent(new Event('change'));
          mode.focus({preventScroll:true});
        });
      }
      if((method.app_installed ?? slot.app_installed) && chat.openTerminal){
        // Offered only once the terminal route is known to work; it follows later route changes.
        const place=add(controls,'div');
        let open=null;
        const render=()=>{
          if(!place.isConnected){document.removeEventListener('nexus:terminal-route',render);return;}
          const usable=chat.terminalRoute?.()==='ok';
          if(usable && !open)open=button(place,'Otvoriť terminál Ubuntu',()=>chat.openTerminal(open));
          else if(!usable && open){open.remove();open=null;}
        };
        render();
        document.addEventListener('nexus:terminal-route',render);
      }
      const code=add(controls,'code',method.command);
      code.tabIndex=-1;
      const feedback=add(controls,'p');
      feedback.setAttribute('role','status');
      button(controls,'Skopírovať príkaz',async()=>{
        try{
          await navigator.clipboard.writeText(code.textContent);
          feedback.textContent='Príkaz je skopírovaný.';
        }catch{
          code.focus();
          const range=document.createRange();
          range.selectNodeContents(code);
          const selection=window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
          feedback.textContent='Označený príkaz skopíruj ručne.';
        }
      });
      guideLink(controls,method.personal_app_url,'Otvoriť pripojené relácie Claude Code');
    }else{
      if(!method.nexus_mode && method.personal_app_url)guideLink(controls,method.personal_app_url,'Otvoriť osobnú aplikáciu');
      if(method.command)add(controls,'code',method.command);
    }
    if(!['hosted_app','hosted_service'].includes(method.flow) && method.prepare_allowed!==false && !(method.app_installed ?? slot.app_installed))showPreparation(add(controls,'div'),method);
  }
  function showClaudeSubscription(notice){
    const choices=add(controls,'div'), card=add(controls,'div');
    const limits=add(controls,'nexus-provider-limits');limits.hidden=true;
    let cancel=null, selected=null, operation='login', previous='', timer, checking=false, signature=null, latest=[], stopped=false;
    const live=()=>!stopped && notice.isConnected;
    const states={ready:'prihlásené',idle:'neprihlásené',expired:'prihlásenie vypršalo',unavailable:'neoverené',unverified:'neoverené'};
    const check=async()=>{
      if(!live() || checking)return;
      checking=true;clearTimeout(timer);
      try{
        const state=await request('/terminal/status');if(!live())return;
        const profiles=Array.isArray(state.claude_connections)?state.claude_connections:[];
        latest=profiles;
        const snapshot=state.claude_limits;
        const visible=new Set(profiles.map(row=>row.connection_id));
        // A missing producer, foreign seat or lost owner session clears the previous observation.
        if(state.available===true && snapshot?.version===2 && Array.isArray(snapshot.services) &&
            snapshot.services.length>0 && snapshot.services.every(s=>s?.provider_id==='claude' &&
              s.service_id==='claude-code' && s.access_mode==='subscription' && visible.has(s.connection_id))){
          try{
            const {defineProviderLimitElement}=await import('./provider-limits.js');if(!live())return;
            defineProviderLimitElement();limits.setResult({claude_limits:snapshot});
          }catch{limits.clear?.();if(!live())return;}
        }else limits.clear?.();
        let outcome=null;
        if(selected){
          const row=profiles.find(r=>r.connection_id===selected);
          if(operation==='disconnect' && row?.local_hold){
            cancel?.();outcome='Pripojenie '+row.label+' je v Nexuse odpojené.';
          }else if(!row || (operation!=='disconnect' && !row.can_connect) || state.available!==true){
            cancel?.();outcome='Pripojenie vybraného účtu už nie je dostupné. Iný účet sa nepoužil.';
          }else if(operation==='usage' && (row.local_hold || row.login_state!=='ready')){
            cancel?.();outcome='Vybrané pripojenie už nie je dostupné.';
          }else if(operation==='usage' && row.quota_panel_evidence && row.quota_panel_evidence!==previous){
            cancel?.();outcome='Limity pre '+row.label+' boli načítané.';
          }else if(operation!=='usage' && operation!=='disconnect' && !row.local_hold && row.login_state==='ready' && row.reported_at && (operation==='restore' || row.reported_at!==previous)){
            cancel?.();outcome='Claude Code potvrdil prihlásenie pre '+row.label+'.';
          }
        }
        const key=JSON.stringify([state.available,profiles.map(p=>[p.connection_id,p.label,p.login_state,p.can_connect,p.local_hold])]);
        if(key!==signature){
          signature=key;choices.replaceChildren();
          if(!profiles.length)notice.textContent=state.available===true?'Pre tvoje účty ešte nie sú pripravené profily v trezore tejto inštancie.':'Služba prihlásenia je nedostupná.';
          else if(!selected)notice.textContent='Vyber účet, ktorý chceš pripojiť.';
          for(const row of profiles){
            const line=add(choices,'div');add(line,'span',row.label+' · '+(row.local_hold?'odpojené':(states[row.login_state] || 'neoverené'))+' ');
            const act=row.local_hold?'restore':row.login_state==='ready'?'disconnect':'login';
            for(const op of act==='disconnect'?['disconnect','usage']:[act]){
              const verb=op==='usage'?'Načítať limity':op==='restore'?'Obnoviť':op==='disconnect'?'Odpojiť':'Pripojiť';
              const b=button(line,verb,()=>{
                if(selected || !live())return;
                selected=row.connection_id;operation=op;previous=(op==='usage'?latest.find(p=>p.connection_id===selected)?.quota_panel_evidence:row.reported_at) || '';
                choices.hidden=true;card.replaceChildren();
                add(card,'strong',row.label);
                const mount=add(card,'div');const back=button(card,op==='usage'?'Zavrieť odpočet':'Zavrieť prihlásenie',()=>cancel?.());
                notice.textContent=op==='usage'?'Čítajú sa limity vybraného účtu.':op==='disconnect'?'Odpája sa iba tento účet v Nexuse. Predplatné u Anthropic zostáva aktívne.':
                  op==='restore'?'Overuje sa pôvodný účet a jeho uložené pripojenie.':'Prihlasuješ sa do Claude Code vlastným predplatným.';
                const restore=message=>{
                  selected=null;cancel=null;card.replaceChildren();choices.hidden=false;notice.textContent=message || 'Vyber účet, ktorý chceš pripojiť.';
                  if(live() && b.isConnected)b.focus();
                };
                cancel=chat.openClaudeSignIn?.(mount,row.connection_id,state,restore,op);
                if(!cancel)restore(op==='usage'?'Odpočet limitov nie je dostupný.':'Prihlásenie je nedostupné. Obnov stav a skús znova.');
                else {back.focus();clearTimeout(timer);timer=setTimeout(check,800);}
              });
              b.setAttribute('aria-label',op==='usage'?verb+' pre '+row.label:verb+' účet '+row.label);
              b.disabled=state.available!==true || (op!=='disconnect' && row.can_connect!==true);
            }
          }
        }
        if(outcome)notice.textContent=outcome;
      }catch{if(live()){limits.clear?.();cancel?.();choices.replaceChildren();signature=null;notice.textContent='Dostupnosť účtov sa nepodarilo overiť.';}}
      finally{checking=false;if(live())timer=setTimeout(check,selected?2500:15000);}
    };
    stopWatching=()=>{stopped=true;clearTimeout(timer);limits.clear?.();cancel?.();};
    action(controls,'Obnoviť stav',check);void check();
  }
  // A personal terminal is always addressed by the workspace returned for this profile.
  // Leave credentials and the external account choice entirely in the official client.
  const agyAttempts=new Map();
  const agyLoginRequests=new Map();
  let agyLoginScope,agyLoginSession;
  function showAntigravity(method){
    vendorText(controls,'p',method,'guide');
    if((method.app_installed ?? slot.app_installed)!==true || !chat.openAntigravityTerminal){
      add(controls,'p','Osobný terminál Antigravity zatiaľ nie je pripravený.');
      return;
    }
    const rev=generation,session=token;
    let stopped=false,busy=false,loaded=false,scope=null,pending=null;
    const live=()=>!stopped && rev===generation && session===token && panel.isConnected &&
      !panel.closest('[hidden]') && (!panel.closest('dialog') || panel.closest('dialog').open);
    stopWatching=()=>{stopped=true;};
    const valid=id=>typeof id==='string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id);
    const message='Stav profilu sa nepodarilo overiť. Stlač Obnoviť zoznam profilov.';
    async function send(data){
      if(!live())throw Error();
      const res=await fetch('/antigravity-profile',{method:'POST',cache:'no-store',
        headers:{'X-Nexus-Key':session,'Content-Type':'application/json'},body:JSON.stringify(data)});
      if(res.status===403){
        if(live()){
          setPending(null);
          agyLoginRequests.clear();
          clearAntigravityRecovery();
        }
        throw await ownerAccessError(res);
      }
      const row=await res.json();
      if(!live())throw Error();
      if(res.status===409 && data.action==='launch_login' &&
          ['personal_attempt_conflict','personal_profile_not_pending','window_id_used'].includes(row?.error)){
        return {loginConflict:true};
      }
      if(res.status===503 && row?.cleanup_pending===true && data.action==='withdraw' &&
          data.generation===row.generation && row.enrollment==='withdrawn')return row;
      if(!res.ok)throw Error();
      if(data.action==='readiness')return row?.ready===true;
      if(data.action==='list')return row;
      if(!valid(row.generation) || !valid(row.connection_id) ||
          (data.generation && row.generation!==data.generation))throw Error();
      return row;
    }
    const box=add(controls,'fieldset');
    add(box,'legend','Osobné profily Antigravity');
    const profiles=add(box,'div');
    const lifetime=15*60*1000;
    let expiryTimer;
    function syncPending(){
      resume.hidden=!pending;
      create.disabled=!loaded || Boolean(pending);
    }
    function setPending(value){
      pending=value;
      clearTimeout(expiryTimer);
      if(!value)clearAntigravityPending();
      else{
        if(scope){
          try{sessionStorage.setItem(antigravityPendingKey,JSON.stringify({...value,scope}));}catch{}
        }
        expiryTimer=setTimeout(()=>{
          if(live() && pending===value){setPending(null);return;}
          try{
            const saved=JSON.parse(sessionStorage.getItem(antigravityPendingKey));
            if(saved?.scope===scope && saved.request===value.request && saved.until<=Date.now())clearAntigravityPending();
          }catch{}
        },Math.max(0,value.until-Date.now()));
      }
      syncPending();
    }
    function saveLoginRequests(){
      try{
        if(scope && agyLoginRequests.size){
          sessionStorage.setItem(antigravityLoginRequestsKey,JSON.stringify({scope,requests:[...agyLoginRequests.values()]}));
        }else sessionStorage.removeItem(antigravityLoginRequestsKey);
      }catch{}
    }
    function restoreLoginRequests(){
      if(agyLoginSession===session && agyLoginScope===scope)return;
      agyLoginSession=session;
      agyLoginScope=scope;
      agyLoginRequests.clear();
      try{
        const saved=JSON.parse(sessionStorage.getItem(antigravityLoginRequestsKey));
        if(scope && saved?.scope===scope && Array.isArray(saved.requests)){
          for(const row of saved.requests){
            if(row && Object.keys(row).sort().join(',')==='connection,generation,request' &&
                valid(row.connection) && valid(row.generation) && valid(row.request) && !agyLoginRequests.has(row.generation)){
              agyLoginRequests.set(row.generation,row);
            }
          }
        }
      }catch{}
      saveLoginRequests();
    }
    function forgetLogin(row){
      if(agyLoginRequests.get(row.generation)?.connection!==row.connection_id)return;
      agyLoginRequests.delete(row.generation);
      saveLoginRequests();
    }
    function restore(resumeScope){
      const nextScope=typeof resumeScope==='string' && /^[a-f0-9]{64}$/.test(resumeScope)?resumeScope:null;
      if(loaded && nextScope===scope){
        if(pending && pending.until<=Date.now())setPending(null);
        return;
      }
      scope=nextScope;
      restoreLoginRequests();
      let saved;
      try{saved=JSON.parse(sessionStorage.getItem(antigravityPendingKey));}catch{}
      const until=saved?.until;
      const keys=saved && Object.keys(saved).sort().join(',');
      const enrolling=saved?.action==='enroll' && keys==='action,request,scope,until';
      const login=saved?.action==='launch_login' && keys==='action,connection,generation,request,scope,until'
        && valid(saved.generation) && valid(saved.connection);
      if(scope && scope===saved?.scope && valid(saved.request) && Number.isSafeInteger(until)
          && until>Date.now() && until<=Date.now()+lifetime && (enrolling || login)){
        const {scope: _scope,...operation}=saved;
        setPending(operation);
      }else setPending(null);
    }
    async function task(fn){
      if(!live() || busy)return;
      busy=true;box.disabled=true;accountStatus.textContent='';
      try{await fn();}
      catch{if(live()){profiles.replaceChildren();accountStatus.textContent=message;}}
      finally{busy=false;box.disabled=false;}
    }
    function attempt(key){
      if(!agyAttempts.has(key))agyAttempts.set(key,crypto.randomUUID());
      return agyAttempts.get(key);
    }
    async function launch(source,row,action,requestId){
      const key=action+row.generation;
      const result=await send({action,generation:row.generation,request_id:requestId??attempt(key),confirm:true});
      if(result.loginConflict){
        if(pending?.request===requestId)setPending(null);
        accountStatus.textContent='Prihlásenie tohto profilu sa nedá znovu otvoriť. Stlač Overiť stav profilu. Ak ukáže, že profil nie je prihlásený, môžeš ho odpojiť tlačidlom Odpojiť profil a pripojiť nový profil Google.';
        return;
      }
      if(!live() || result.enrollment!=='enrolled' || result.connection_id!==row.connection_id ||
          typeof result.workspace_id!=='string' || !/^[a-f0-9]{32}$/.test(result.workspace_id))throw Error();
      const modal=source.closest('dialog.nx-wizard');
      if(!await chat.openAntigravityTerminal(source,result.workspace_id)){
        if(live())accountStatus.textContent='Súkromné okno sa neotvorilo. Stlač Overiť stav profilu a skús to znova.';
        return;
      }
      if(live()){
        if(action==='launch_login' && pending?.request===requestId)setPending(null);
        if(modal?.open)window.nxAgentWizard.close();
      }
    }
    function paint(node,row){
      node.replaceChildren();
      const ref=row.generation;
      const name='Profil · '+row.connection_id.slice(-8);
      node.setAttribute('role','group');node.setAttribute('aria-label',name);
      add(node,'strong',name);
      if(row.enrollment==='withdrawn' && !row.cleanup_pending){
        add(node,'p','Profil je odpojený. Okná sú zatvorené a miestne prihlásenie je odstránené.');return;
      }
      const signed=row.connected===true && row.native_status==='signed_in_profile_unverified'
        && row.external_account_verified===false && row.account_verified===false;
      const state=add(node,'p',row.cleanup_pending?'Odpojené, ale čistenie ešte nie je dokončené. Stlač Dokončiť odpojenie.':
        signed?'Prihlásené v tomto profile. Účet Google je neoverený.':row.native_status==='signed_out'?
          'Odhlásené v tomto profile.':'Prihlásenie zatiaľ nie je potvrdené. Stlač Otvoriť prihlásenie, dokonči ho v súkromnom termináli a potom stlač Overiť stav profilu.');
      state.setAttribute('role','status');
      if(!row.cleanup_pending){
        const open=button(node,signed?'Otvoriť odhlásenie':'Otvoriť prihlásenie',()=>
          task(()=>signed?launch(open,row,'launch_logout'):startLogin(open,row)));
        button(node,'Overiť stav profilu',()=>task(async()=>{
          const next=await send({action:'status',generation:ref});
          if(next.connection_id!==row.connection_id)throw Error();
          if(next.connected===true || next.enrollment==='withdrawn'){
            if(pending?.generation===ref)setPending(null);
            forgetLogin(next);
          }
          if(next.native_status==='signed_out')agyAttempts.delete('launch_logout'+ref);
          paint(node,next);node.querySelector('button')?.focus();
        }));
      }
      const remove=button(node,row.cleanup_pending?'Dokončiť odpojenie':'Odpojiť profil',()=>{
        remove.hidden=true;
        const ask=add(node,'div');
        // Separate text nodes so the console catalogue translates the fixed parts; the name stays as it is.
        const question=add(ask,'p');question.append('Zavrieť okná a odstrániť miestne prihlásenie len pre ');
        add(question,'bdi',name).dataset.userContent='';question.append('? ','Tvoj účet Google sa nemení.');
        button(ask,'Zrušiť',()=>{ask.remove();remove.hidden=false;remove.focus();}).focus();
        button(ask,'Potvrdiť odpojenie',()=>task(async()=>{
          const result=await send({action:'withdraw',generation:ref,confirm:true});
          if(result.enrollment!=='withdrawn' || result.connection_id!==row.connection_id)throw Error();
          if(pending?.generation===ref)setPending(null);
          forgetLogin(result);
          agyAttempts.delete('launch_logout'+ref);
          paint(node,result);
        }));
      });
    }
    async function list(){
      profiles.replaceChildren();
      const {accounts:rows,resume_scope}=await send({action:'list'});
      if(!Array.isArray(rows) || rows.some(r=>!valid(r?.generation) || !valid(r?.connection_id)) ||
          ['generation','connection_id'].some(k=>new Set(rows.map(r=>r[k])).size!==rows.length))throw Error();
      restore(resume_scope);
      loaded=true;
      const byGeneration=new Map(rows.filter(r=>r.enrollment==='enrolled' && r.connected!==true)
        .map(row=>[row.generation,row.connection_id]));
      let pruned=false;
      for(const [id,operation] of agyLoginRequests){
        if(byGeneration.get(id)!==operation.connection){
          agyLoginRequests.delete(id);
          pruned=true;
        }
      }
      if(pruned)saveLoginRequests();
      if(pending?.action==='launch_login'){
        const remembered=agyLoginRequests.get(pending.generation);
        if(byGeneration.get(pending.generation)!==pending.connection ||
            (remembered && remembered.request!==pending.request))setPending(null);
        else if(!remembered)rememberLogin(pending);
      }
      syncPending();
      for(const row of rows)if(row.enrollment==='enrolled')paint(add(profiles,'div'),row);
      if(!profiles.childElementCount)add(profiles,'p','Zatiaľ nemáš osobný profil Antigravity. Stlač Pripojiť nový profil Google.');
      return rows;
    }
    button(box,'Obnoviť zoznam profilov',()=>task(list));
    const resume=button(box,'Pokračovať v rozpracovanom pripojení',()=>task(()=>resumePending(resume)));
    resume.hidden=true;
    const matches=(row,operation)=>row.generation===operation.generation && row.connection_id===operation.connection
      && row.enrollment==='enrolled' && row.connected!==true;
    function rememberLogin({generation,connection,request}){
      agyLoginRequests.set(generation,{generation,connection,request});
      saveLoginRequests();
    }
    function loginOperation(row,until=Date.now()+lifetime){
      const remembered=agyLoginRequests.get(row.generation);
      const request=remembered?.connection===row.connection_id?remembered.request:crypto.randomUUID();
      const operation={action:'launch_login',request,until,generation:row.generation,connection:row.connection_id};
      rememberLogin(operation);
      return operation;
    }
    async function startLogin(source,row){
      if(pending){
        if(matches(row,pending))await resumePending(resume);
        else accountStatus.textContent='Iné pripojenie ešte nie je dokončené. Dokonči ho tlačidlom Pokračovať v rozpracovanom pripojení, alebo počkaj, kým vyprší (najviac 15 minút).';
        return;
      }
      const operation=loginOperation(row);
      setPending(operation);
      await launch(source,row,'launch_login',operation.request);
    }
    async function ready(){
      accountStatus.textContent='Overujem pripravenosť súkromného terminálu.';
      const available=await send({action:'readiness'});
      accountStatus.textContent=available?'':'Osobný terminál Antigravity zatiaľ nie je pripravený, preto sa profil nevytvoril.';
      return available;
    }
    async function enroll(source,operation){
      if(pending!==operation || operation.until<=Date.now())return;
      const row=await send({action:'enroll',request_id:operation.request,confirm:true});
      if(row.enrollment!=='enrolled')throw Error();
      if(pending!==operation || operation.until<=Date.now())return;
      const next=loginOperation(row,operation.until);
      setPending(next);
      const fresh=(await list()).find(r=>matches(r,next));
      if(!fresh || pending!==next)throw Error();
      await launch(source,fresh,'launch_login',next.request);
    }
    async function resumePending(source){
      const previous=pending;
      const rows=await list();
      if(!previous || previous!==pending || previous.until<=Date.now())return;
      if(previous.action==='enroll'){
        if(await ready())await enroll(source,previous);
      }
      else await launch(source,rows.find(r=>matches(r,previous)),'launch_login',previous.request);
    }
    const create=button(box,'Pripojiť nový profil Google',()=>task(async()=>{
      if(!loaded || pending)return;
      if(!await ready())return;
      const operation={action:'enroll',request:crypto.randomUUID(),until:Date.now()+lifetime};
      setPending(operation);
      await enroll(resume,operation);
    }));
    syncPending();
    queueMicrotask(()=>task(list));
  }

  function showOfficialTerminal(method){
    controls.replaceChildren();results.replaceChildren();displayed=null;taskView=false;shownChoice='';
    if(providerKey==='antigravity' && method.id==='antigravity_personal'){showAntigravity(method);return;}
    if(providerKey!=='claude'){
      add(controls,'p','Pripojenie zatiaľ nie je dostupné.');
      return;
    }
    const installed=method.app_installed ?? slot.app_installed;
    const binaryState=installed===true?'Claude Code je pripravený.':
      installed===false?'Claude Code zatiaľ nie je pripravený.':'Príprava Claude Code zatiaľ nie je overená.';
    add(controls,'p',binaryState);
    const notice=add(controls,'p','Osobné prihlásenie v Claude Code zatiaľ nie je overené.');
    notice.setAttribute('role','status');
    const purpose=method.id==='claude_manager_terminal'?'claude_manager':method.id;
    if(purpose!=='claude_subscription')add(controls,'p','Pripojenie manažéra čaká na potvrdenú úlohu v jeho vlákne.');
    if(installed!==true){
      if(method.prepare_allowed!==false)showPreparation(add(controls,'div'),method);
      return;
    }
    if(purpose==='claude_subscription'){showClaudeSubscription(notice);return;}
    add(controls,'p','Prihlás sa v oficiálnej aplikácii Claude Code. Ak si vyžiada kód, vlož ho priamo do aplikácie.');
    if(!chat.openClaudeManagerTerminal)return;
    // The button exists only while the terminal route works: nothing that fails is clickable.
    const place=add(controls,'div');
    let open=null;
    const offer=usable=>{
      if(usable && !open){
        open=button(place,'Otvoriť Claude Code',()=>{
          if(!chat.openClaudeManagerTerminal(open,purpose))accountStatus.textContent='Pripojenie zatiaľ nie je dostupné.';
        });
      }else if(!usable && open){
        open.remove();open=null;
      }
    };
    const limits=add(controls,'nexus-provider-limits');limits.hidden=true;
    const rev=generation;
    let timer,checking=false;
    const active=()=>rev===generation && notice.isConnected;
    const check=async()=>{
      if(checking || !active())return;
      clearTimeout(timer);checking=true;
      try{
        const state=await request('/terminal/status');
        if(!active())return;
        // The drawer shares this answer, so a restored route also lets the terminal open.
        chat.noteTerminalStatus?.(state);
        if(Object.keys(state).some(k=>k.endsWith('_limits'))){
          const {defineProviderLimitElement}=await import('./provider-limits.js');if(!active())return;
          defineProviderLimitElement();limits.setResult(state);
        }else limits.clear?.();
        const usable=state.available===true && state.purposes?.includes(purpose)===true && chat.terminalRoute?.()!=='missing';
        offer(usable);
        const report=state.claude_personal;
        notice.textContent=report?.reported_at && report.login_state==='ready'?
          'Osobný profil Ubuntu hlási prihlásenie v Claude Code.':
          report?.reported_at && report.login_state==='expired'?'Platnosť prihlásenia vypršala. Môžeš ho začať znova.':
          report?.reported_at && report.login_state==='idle'?'Claude Code hlási odhlásený profil.':
          'Osobné prihlásenie v Claude Code zatiaľ nie je overené.';
        accountStatus.textContent=state.available!==true?terminalUnavailableText(state.reason):
          !usable?'Príprava Claude Code zatiaľ nie je overená.':'';
      }catch{limits.clear?.();
        if(active()){
          offer(false);accountStatus.textContent='';notice.textContent='Stav účtu momentálne nevieme zobraziť. Môžeš skúsiť tlačidlo „Obnoviť stav“.';
        }
      }finally{
        checking=false;
        if(active())timer=setTimeout(check,15000);
      }
    };
    // A route change seen by the drawer updates this screen at once.
    const follow=()=>{
      if(!active()){document.removeEventListener('nexus:terminal-route',follow);return;}
      if(chat.terminalRoute?.()==='missing'){
        offer(false);accountStatus.textContent=terminalUnavailableText('terminal_origin_unavailable');
      }else void check();
    };
    document.addEventListener('nexus:terminal-route',follow);
    stopWatching=()=>{clearTimeout(timer);document.removeEventListener('nexus:terminal-route',follow);};
    action(controls,'Obnoviť stav',check);
    void check();

  }
  async function refresh(knownSession=null,knownSnapshot=null) {
    const rev=++generation, name=providerKey, choice=mode.value;
    stopWatching();accountStatus.textContent='';
    clearTimeout(installTimer);++installRevision;
    const method=methods.get(choice);
    const consoleUrl=method?.console_url || slot.console_url;
    const guideIsConsole=Boolean(method?.guide_url && method.guide_url===consoleUrl);
    const helpLabel=guideIsConsole && method.flow==='api_key'
      ? (method.billing==='subscription'?'Návod k členskému plánu':'Návod k API kľúčom')
      : 'Oficiálny návod';
    // Keep method help independent of credentials, pending requests and results.
    if(help.dataset.choice!==choice || help.firstElementChild?.getAttribute('href')!==(method?.guide_url || null)){
      help.replaceChildren();
      guideLink(help,method?.guide_url,helpLabel);
      help.dataset.choice=choice;
    }
    if(officialTerminal(method)){
      showOfficialTerminal(method);
      return;
    }
    // A vault method only says where the key goes, whatever its billing mode and the app state.
    if(method?.flow==='vault_worker_api' || !method?.nexus_mode || !(method.app_installed ?? slot.app_installed) || !slot.modes?.includes(method.nexus_mode)){
      showMethod(method);
      return;
    }
    const selected={provider:name,mode:method.nexus_mode,access_method:method.id};
    const device=deviceMethod(method);
    const sameChoice=shownChoice===name+'/'+choice;
    if(!sameChoice){controls.replaceChildren();results.replaceChildren();}
    // Never leave an old link active while the status and the chat snapshot are in flight.
    const holder=holderCode(selected);
    if(holder)controls.querySelector('[data-challenge]')?.remove();
    let snapshot,session;
    try {
      const reads=[knownSnapshot || chat.snapshot(),knownSession || call({action:'status',...selected})];
      if(holder){
        // A transient failure of one read must not mask a denial of the other.
        const responses=await Promise.allSettled(reads);
        const failed=responses.filter(r=>r.status==='rejected');
        if(failed.length)throw (failed.find(r=>denied(r.reason)) || failed[0]).reason;
        [snapshot,session]=responses.map(r=>r.value);
      }else [snapshot,session]=await Promise.all(reads);
    } catch(e) {
      if(rev!==generation || !panel.isConnected)return;
      const previous=controls.querySelector('[data-login-state]');
      if(device){
        // A reloaded tab has no previous status node. Recover its selected
        // device flow by reading status, without starting another login.
        const waiting=(sameChoice && previous) || add(controls,'p');
        waiting.textContent=denied(e)?e.message:'Overovanie prihlásenia bude pokračovať po obnovení spojenia.';
        waiting.setAttribute('role','status');
        if(holder)waiting.tabIndex=-1;
        if(holder && denied(e)){
          controls.replaceChildren(waiting);
          results.replaceChildren();
          action(controls,'Obnoviť stav',refreshHolder);
          return;
        }
        watchLogin(rev,selected,null,waiting);
        return;
      }
      throw e;
    }
    if (rev!==generation || !panel.isConnected) return;
    const state=loginState(session);
    let challenge=sameChoice && state==='pending' ? controls.querySelector('[data-challenge]') : null;
    shownChoice=name+'/'+choice;
    controls.replaceChildren();results.replaceChildren();
    // R6a.3: a reloaded tab gets the pending code of its own owner session back from status.
    if(!challenge && device && state==='pending' && session.url && session.code && (!holder || hasHolderCode(session)))challenge=challengeBlock(session);
    add(controls,'p',method.application || slot.application).dataset.userContent='';

    chat.connectionState(session.ready);
    if(!session.ready)taskView=false;
    else if(snapshot.attempts.some(row=>row.provider===name))taskView=true;
    const step=codexStep(selected,session,state);
    const message=add(controls,'p',step || loginText[state] || loginText.unknown);
    message.setAttribute('role','status');
    if(device)message.dataset.loginState=state;
    if(holder)message.tabIndex=-1;
    const actions = document.createElement('div');
    actions.className = 'nx-provider-actions';
    if(name==='kimi' && !session.ready)add(controls,'p','Kimi dostane názov zariadenia, verziu operačného systému a trvalý identifikátor tejto inštalácie.');
    if(device && !step && state!=='reconnect_required' && method.guide_sk)vendorText(controls,'p',method,'guide');
    let continueLogin;
    if (session.ready || session.account_verified || (method.id!=='chatgpt_device' && (device && state==='pending' && !challenge && method.id!=='grok_device'))) {
      action(actions,'Odpojiť účet',async()=>{
        if(rev!==generation || !panel.isConnected)return;
        taskView=false;
        if(!holder){await call({action:'disconnect',...selected});await refresh();return;}
        if(typeof session.connection_id!=='string' || !session.connection_id.trim()){selectionChanged();return;}
        stopWatching();
        let problem;
        try {
          await call({action:'disconnect',...selected,connection_id:session.connection_id});
        } catch(e) {problem=e;}
        if(rev!==generation || !panel.isConnected)return;
        if(problem && denied(problem)){
          holderNotice(problem.message);
          return;
        }
        if(problem?.code==='agent_connection_changed'){selectionChanged();return;}
        await refresh();
        if(problem)throw problem;
      });
    } else if (device && state!=='pending' && !session.holder_verified) {
      // R6a.2: a verified holder profile (OVERENE) never offers a second login.
      continueLogin=action(actions,loginLabel(),async()=>{
        if(rev!==generation || !panel.isConnected)return;
        stopWatching();
        let auth;
        try {
          // Only a first choice is unaddressed. Never infer the account from another tab.
          auth=await call({action:'login',...selected,...(holder?{connection_id:session.connection_id ?? null}:{})});
        } catch(e) {
          if(rev!==generation || !panel.isConnected)return;
          if(holder && denied(e))throw e;
          if(holder && e.code==='agent_connection_changed'){selectionChanged();return;}
          await refresh();
          throw e;
        }
        if (rev!==generation || !panel.isConnected) return;
        if(holder && ((session.connection_id && auth.connection_id!==session.connection_id) ||
            (!session.connection_id && (auth.url || auth.code)))){await refresh();return;}
        // R6a.3: a just created selection (or a verified profile) has no code; show its state and the login again.
        if (!auth.url || !auth.code) { await refresh(auth); return; }
        if(holder && !hasHolderCode(auth)){await refresh();return;}
        continueLogin.remove();
        message.dataset.loginState='pending';
        message.textContent=loginText.pending;
        showGuide('Potvrdenie zariadenia','Na stránke poskytovateľa skontroluj účet a potvrď kód z tejto konzoly. Stav sa obnoví automaticky.');
        controls.querySelector('[data-challenge]')?.remove();
        controls.append(challengeBlock(auth));
        watchLogin(rev,selected,'pending',message);
      });
    } else if (!device) {
      if(!guideIsConsole)guideLink(controls,consoleUrl,'Otvoriť konzolu poskytovateľa');
      const key=field(controls,'API kľúč','credential');key.type='password';key.autocomplete='off';
      const model=field(controls,'Presné ID modelu dostupného v účte','model');
      if(method.model_example)model.placeholder=method.model_example;
      if(method.guide_sk)vendorText(controls,'p',method,'guide');
      add(controls,'p',method.billing==='subscription'?'Kľúč používa členský plán. Overenie modelu a vypracovanie plánu môžu čerpať jeho limit.':'API má vlastnú fakturáciu. Overenie modelu a vypracovanie plánu môžu spotrebovať kredit. Po reštarte služby treba účet znovu pripojiť.');
      action(actions,method.billing==='subscription'?'Pripojiť členský kľúč a overiť model':'Súhlasím s použitím API a pripájam účet',async()=>{
        const credential=key.value; key.value='';
        await call({action:'connect',api_consent:true,...selected,credential,model:model.value.trim()});
        await refresh();
      });
    }
    controls.append(actions);
    action(actions,'Obnoviť stav',holder?refreshHolder:()=>refresh());
    if(challenge)controls.append(challenge);
    if(device)watchLogin(rev,selected,state,message);
    displayed={snapshot,session,selected,rev,state,choice,device};
    present();
    if(loginAfterInstall===method.id){
      loginAfterInstall=null;
      if(continueLogin && state==='idle' && !panel.closest('[hidden]'))continueLogin.click();
    }
  }
  function challengeBlock(auth) {
    const challenge=document.createElement('div');challenge.dataset.challenge='';
    if(auth.connection_id)holderChallenges.set(challenge,{connection:auth.connection_id,url:auth.url,code:auth.code});
    const link=add(challenge,'a','Otvoriť prihlásenie');
    link.dataset.rdNavigation='managed';link.href=auth.url;link.target='_blank';link.rel='noopener noreferrer';
    add(challenge,'p','Na stránke poskytovateľa potvrď kód '+auth.code+'.');
    return challenge;
  }
  function present(){
    if(!displayed || displayed.rev!==generation || !panel.isConnected)return;
    const {snapshot,session,selected,rev,state,device}=displayed;
    results.replaceChildren();
    if (state==='reconnect_required' || (session.ready && !migration)) {
      return;
    } else if (session.ready && chat.hasTeam?.()) {
      add(results,'h3','Účet je pripojený');
      action(results,'Zobraziť prvé zadanie',chat.openTeam);
    } else if (taskView && migration) {
      renderAttempts(snapshot,session,selected,rev);
    } else if (session.ready) {
      showGuide('Účet je pripojený','Môžeš skontrolovať prvé zadanie. Pred odoslaním uvidíš celý text a zvolený spôsob pripojenia.');
      action(results,'Zobraziť prvé zadanie',()=>{taskView=true;renderAttempts(snapshot,session,selected,rev);});
    } else if (state==='pending') {
      showGuide('Potvrdenie zariadenia','Na stránke poskytovateľa skontroluj účet a potvrď kód z tejto konzoly. Stav sa obnoví automaticky.');
    } else if (device) {
      showGuide('Prihlásenie cez predplatné','Vyžiadaj si odkaz a jednorazový kód. Prihlásenie potom potvrď na stránke poskytovateľa.');
    } else if (selected.mode==='api') {
      showGuide('Pripojenie cez API','Otvor konzolu poskytovateľa a vyber projekt s povolenou fakturáciou. Zadaj jeho kľúč a ID modelu. Po potvrdení Nexus overí prístup.');
    }

  }
  function showGuide(title,text) {
    results.replaceChildren();add(results,'h3',title);add(results,'p',text);
  }
  function renderAttempts(snapshot,session,selected,rev) {
    if(!migration || rev!==generation || !panel.isConnected)return;
    if(chat.hasTeam?.()){taskView=false;present();return;}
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
    // 2001373: a Codex chatgpt_device attempt ends as not sent while its holder has no plan route.
    const unrouted=previous?.status==='not_sent' && previous.provider==='codex' && previous.mode==='subscription' && previous.access_method==='chatgpt_device';
    if(previous?.status==='not_sent') add(results,'p',unrouted?'Neodoslané – po pripojení Codexa pošli znova':'Zadanie sa neodoslalo. Skontroluj dostupnosť agenta.');
    if(session.ready && (!previous || ['uncertain','not_sent'].includes(previous.status))) {
      add(results,'h3','Zadanie migrácie');
      for(const paragraph of snapshot.brief.split('\n\n'))add(results,'p',paragraph).dataset.userContent='';
      const rid=crypto.randomUUID();
      const payload={action:'assign',...selected,send_brief:true,brief_digest:snapshot.brief_digest,request_id:rid,retry_of:previous?.request_id};
      const controls=add(results,'div');
      action(controls,previous?'Odoslať znova (môže spotrebovať ďalší kredit)':'Odoslať zobrazené zadanie agentovi '+names[name],async()=>{
        try { await call(payload); }
        catch(error) {
          if(!error.reviewId || !previous || rev!==generation || !controls.isConnected)throw error;
          controls.replaceChildren();
          add(controls,'h3','Posúdiť nové zadanie');
          add(controls,'p',unrouted?'Neodoslané – po pripojení Codexa pošli znova':previous.status==='not_sent'?'Zadanie sa neodoslalo. Skontroluj dostupnosť agenta.':
            'Predchádzajúci pokus mohol byť doručený. Pred ďalším odoslaním over jeho výsledok.');
          const summary=add(controls,'dl');
          add(summary,'dt','Aktuálne pripojenie');
          const method=slots.get(name)?.access?.methods.find(entry=>entry.id===selected.access_method);
          add(summary,'dd',names[name]+' · '+(method?.label_sk || selected.access_method)).dataset.userContent='';
          add(summary,'dt','Pôvodný pokus');
          add(summary,'dd',previous.request_id).dataset.userContent='';
          const label=add(controls,'label');
          const approval=add(label,'input');approval.type='checkbox';
          add(label,'span','Skontroloval som pôvodný pokus a schvaľujem nové zadanie cez aktuálne pripojenie. Môže spotrebovať ďalší kredit.');
          const send=action(controls,'Odoslať ako nové zadanie',async()=>{
            if(!approval.checked || rev!==generation)return;
            try { await call({...payload,approve_new_assignment:true,review_id:error.reviewId}); }
            catch(failure) {
              if(failure.reviewId) await refresh();
              throw failure;
            }
            await refresh();
          });
          send.disabled=true;
          approval.onchange=()=>{send.disabled=!approval.checked;};
          approval.focus();
          return;
        }
        await refresh();
      });
    }
    if(snapshot.attempts.some(x=>x.status==='sending')) {
      setTimeout(async()=>{
        if(rev!==generation || !panel.isConnected) return;
        try {
          const next=await chat.snapshot();
          if(rev===generation && panel.isConnected) renderAttempts(next,session,selected,rev);
        } catch(e) {if(rev===generation && panel.isConnected) accountStatus.textContent=e.message;}
      },5000);
    }
  }
  const modeKey='nexus.manager-mode.'+db.first+'.'+providerKey;
  function refreshMode(){taskView=false;refresh().catch(e=>accountStatus.textContent=e.message);}
  mode.onchange=()=>{
    loginAfterInstall=null;
    try{sessionStorage.setItem(modeKey,mode.value);}catch{}
    refreshMode();
  };
  const retired=slot.retired_connection;
  if(retired){
    const oldAccount=add(panel,'div');
    add(oldAccount,'strong',slot.display_name+' · API');
    vendorText(oldAccount,'p',{label_sk:'Odpojenie zruší starú väzbu v Nexuse. Samotný API kľúč môžeš odvolať u poskytovateľa.',
      label_en:'Disconnecting removes the old connection from Nexus. You can revoke the API key with the provider.'},'label');
    action(oldAccount,'Odpojiť účet',async()=>{
      await call({action:'disconnect',provider:providerKey,mode:retired.access_mode,
        access_method:retired.access_method,connection_id:retired.connection_id});
      oldAccount.remove();
    });
  }
  setModes();
  try{
    const previous=sessionStorage.getItem(modeKey);
    if(previous && methods.has(previous))mode.value=previous;
  }catch{}
  const selectedHolder=()=>holderCode({provider:providerKey,access_method:methods.get(mode.value)?.id});
  let holderParked=false;
  // A filtered mount calls migration synchronously. Read the selected holder only once.
  if(!filteredMount || !selectedHolder())refreshMode();
  return {
    migration(enabled,filter=null,parking=false){
      if(parking && selectedHolder()){
        holderParked=true;
        ++generation;stopWatching();
        clearTimeout(installTimer);++installRevision;loginAfterInstall=null;
        migration=false;taskView=false;displayed=null;
        controls.replaceChildren();results.replaceChildren();accountStatus.textContent='';
        return;
      }
      if(holderParked || allowedMethod!==filter){
        holderParked=false;
        allowedMethod=filter;
        setModes(mode.value);
        if(allowedMethod && !mode.value && methods.size===1)mode.value=methods.keys().next().value;
        refreshMode();
      }
      if(!enabled && panel.closest('[hidden]'))loginAfterInstall=null;
      if(migration===enabled)return;
      migration=enabled;taskView=false;present();
    },
    async openAssignment(){
      if(!migration || [...controls.querySelectorAll('input')].some(input=>input.value))return;
      const initial=generation;
      const method=methods.get(mode.value);
      const selected=method?.nexus_mode;
      if(officialTerminal(method) || !selected || !slot.modes?.includes(selected))return;
      try {
        const session=await call({action:'status',provider:providerKey,mode:selected,access_method:method.id});
        if(!migration || initial!==generation || !panel.isConnected || !session.ready ||
            [...controls.querySelectorAll('input')].some(input=>input.value))return;
        taskView=true;await refresh(session);
      } catch(e){if(initial===generation)accountStatus.textContent=e.message;}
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
        const errors={supported:'Poskytovateľ už je v zozname.',
          invalid:'Skontroluj názov a odkaz HTTPS bez prihlasovacích údajov alebo parametrov.'};
        status.textContent=errors[(await response.json()).error] || errors.invalid;return;
      }
      if(response.status===403)throw await ownerAccessError(response);
      if(!response.ok)throw Error('Návrh sa nepodarilo uložiť.');
      paint(await response.json());form.reset();status.textContent='Návrh je zaevidovaný.';
    }catch(e){status.textContent=e.message;}
    finally{send.disabled=false;}
  };
}
