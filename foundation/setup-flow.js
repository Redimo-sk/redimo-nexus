// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Store each owner decision separately. A target count never establishes membership.
function showSetupFlow(host, actions) {
  const title=add(host,'h2','Úvodné nastavenie');
  const body=add(host,'div');
  const notice=add(host,'p','Načítava sa…');
  notice.className='setup-notice';
  notice.setAttribute('role','status');
  host.id='first-setup';
  title.tabIndex=-1;
  const names=Object.fromEntries((db.l0_providers || []).map(slot=>[slot.provider_key,slot.display_name]));
  const installed=new Set((db.l0_providers || []).filter(slot=>slot.app_installed).map(slot=>slot.provider_key));
  const preferred=['claude','codex','qwen','grok'].filter(key=>Object.hasOwn(names,key));
  const candidates=[...new Set([...preferred,...Object.keys(names)])];
  let picks=[];
  function selected(){return picks.slice(0,Number(options?.value || 0));}
  function readyIn(members){return saved.ready_providers.filter(key=>members.includes(key));}
  const labels={managers:'Manažéri L0+',nodes:'Uzly mozgu',path:'Spôsob štartu'};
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
  let allowMigration=false, options=null, paintLive=null, lastLoad=0;
  function setMigration(allowed) {
    if(allowMigration===allowed)return;
    allowMigration=allowed; actions.migration(allowed);
  }
  function nextStep() {
    if(!saved.managers_target)return 'managers';
    if(!saved.nodes_target)return 'nodes';
    return saved.path?'summary':'path';
  }
  function goto(next,focus=true) {
    step=next;editRevision=saved.revision;
    render();
    if(focus)title.focus({preventScroll:true});
  }
  function row(parent,label,value) {
    const line=add(parent,'p');add(line,'span',label);
    line.append(' ');add(line,'strong',String(value));
  }
  function group(parent=body) {
    const group=add(parent,'div');group.className='first-actions setup-actions';return group;
  }
  function liveCounts(box) {
    box.replaceChildren();
    if(step==='managers' || step==='summary'){
      const providers=saved.ready_providers.map(p=>names[p] || p);
      row(box,'Pripojení poskytovatelia',providers.length?providers.join(', '):'0');
      if(Object.values(saved.provider_states || {}).includes('unknown'))
        add(box,'p','Stav niektorých účtov sa nepodarilo overiť.');
    }
    if(step==='nodes' || step==='summary'){
      if(saved.verified_nodes===null)add(box,'p','Miestny uzol je dostupný. Počet nezávislých kópií zatiaľ nebol overený.');
      else row(box,'Overené uzly',saved.verified_nodes);
    }
  }
  function nodeGuide(parent) {
    const details=add(parent,'details');
    add(details,'summary','Ako pripraviť ďalšie uzly');
    add(details,'p','Vyber nové zariadenie alebo existujúci uzol a over jeho samostatné napájanie, úložisko a súkromné spojenie. Každý uzol potrebuje vlastnú identitu a overenie obnovy.');
    add(details,'p','Táto verzia uloží požadovanú zostavu. Automatické pripojenie a prevzatie práce po výpadku sú vo vývoji.');
    const guide=add(details,'a','Návod pre vlastníka');
    guide.href='/start';guide.target='_blank';guide.rel='noopener';
  }
  function summary() {
    row(body,'Plánovaný počet manažérov',saved.managers_target);
    row(body,'Zvolení manažéri',saved.manager_providers?.map(key=>names[key] || key).join(', ') || 'Zostava ešte nebola vybraná.');
    row(body,'Plánovaný počet uzlov',saved.nodes_target);
    const live=add(body,'div');paintLive=()=>liveCounts(live);paintLive();
    if(saved.nodes_target>1 && (saved.verified_nodes || 0)<saved.nodes_target)nodeGuide(body);
    const count=saved.manager_providers?readyIn(saved.manager_providers).length:0;
    if(count===1 || count===2)add(body,'p',risks.managers[count]).className='setup-risk';
    if(saved.verified_nodes===1 || saved.verified_nodes===2)
      add(body,'p',risks.nodes[saved.verified_nodes]).className='setup-risk';
    const clean=saved.path==='new';
    add(body,'h3',clean?'Nový projekt':'Migrácia existujúceho ekosystému');
    const buttons=group();
    if(clean)button(buttons,'Vytvoriť nový projekt',actions.project);
    else button(buttons,'Prejsť k zadaniu migrácie',actions.assignment);
    button(buttons,'Zmeniť nastavenia',()=>goto('managers'));
  }
  function render() {
    if(!saved)return;
    if(!step){step=nextStep();editRevision=saved.revision;}
    setMigration(step==='summary' && saved.path==='migration');
    body.replaceChildren();paintLive=null;options=null;
    if(step==='summary'){summary();return;}
    const stage=add(body,'h3');
    add(stage,'span',({managers:'1',nodes:'2',path:'3'})[step]+' / 3 · ');
    add(stage,'span',labels[step]);
    if(step==='path'){
      add(body,'p','Chceš začať s prázdnym projektom alebo pripraviť presun existujúcich agend?');
      const buttons=group();
      button(buttons,'Začať s novým projektom',()=>save('new'));
      button(buttons,'Pripraviť migráciu',()=>save('migration'));
    } else {
      options=field(body,step==='managers'?'Koľko manažérov L0+ chceš zapojiť?':'Na koľkých uzloch má mozog bežať?',step,choices[step]);
      options.value=String(saved[step+'_target'] || 3);
      const rosterHost=step==='managers'?add(body,'div'):null;
      let connectControl=null;
      picks=[...new Set([...(saved.manager_providers || []),...candidates])];
      function refreshRoster(){
        if(!rosterHost)return;
        rosterHost.replaceChildren();
        const keys=Object.keys(names);
        const active=selected();
        for(let i=0;i<Number(options.value);i++){
          const control=field(rosterHost,'Manažér '+(i+1),'manager_'+i,keys.map(key=>[key,names[key]]));
          control.value=active[i] || '';
          if(!installed.has(control.value)){
            const hint=add(rosterHost,'small','Oficiálna aplikácia na tomto uzle nie je pripravená.');
            hint.id='manager-unavailable-'+i;control.setAttribute('aria-describedby',hint.id);
          }
          for(const opt of control.options)opt.disabled=active.includes(opt.value) && opt.value!==active[i];
          control.onchange=()=>{
            const other=picks.indexOf(control.value);
            if(other!==-1)[picks[i],picks[other]]=[picks[other],picks[i]];
            else picks[i]=control.value;
            refreshRoster();rosterHost.querySelectorAll('select')[i].focus();paintLive();
          };
        }
      }
      const live=add(body,'div');
      const risk=add(body,'p');risk.className='setup-risk';
      const currentRisk=add(body,'p');currentRisk.className='setup-risk';
      const invite=add(body,'p');
      paintLive=()=>{
        liveCounts(live);
        const actual=step==='managers'?readyIn(selected()).length:saved.verified_nodes;
        currentRisk.hidden=!(actual>0 && actual<Number(options.value));
        currentRisk.textContent=currentRisk.hidden?'':risks[step][actual];
        if(step==='managers'){
          const remaining=Number(options.value)-actual;
          const connectable=selected().some(key=>installed.has(key) && !saved.ready_providers.includes(key));
          if(connectControl)connectControl.disabled=remaining<=0 || !connectable;
          invite.textContent=remaining>0 && !connectable?'Oficiálna aplikácia na tomto uzle nie je pripravená.':actual===0?'Chceš teraz pripojiť prvého manažéra?':
            remaining===2?'Chceš teraz pripojiť ďalších dvoch manažérov?':
            remaining===1?'Chceš teraz pripojiť ďalšieho manažéra?':'Zvolený počet pripojení je dosiahnutý.';
        } else invite.hidden=true;
      };
      const guideHost=add(body,'div');
      function describe(){
        refreshRoster();paintLive();risk.textContent=risks[step][options.value];
        guideHost.replaceChildren();
        if(step==='nodes' && +options.value>1)nodeGuide(guideHost);
      }
      options.onchange=describe;describe();
      const buttons=group();
      if(step==='managers'){
        connectControl=button(buttons,'Pripojiť manažéra L0+',()=>{
          const key=selected().find(key=>installed.has(key) && !saved.ready_providers.includes(key));
          if(key)actions.connect(key);
        });
        if(saved.ready_providers.length===1){
          button(buttons,'Použiť jediného pripojeného manažéra',()=>{
            const key=saved.ready_providers[0];picks=[key,...candidates.filter(k=>k!==key)];
            options.value='1';describe();
          });
        }
        paintLive();
        button(buttons,'Pokračovať k uzlom',()=>save(+options.value));
        add(body,'small','Ďalšie účty môžeš pripojiť aj neskôr.');
      } else button(buttons,'Pokračovať k výberu štartu',()=>save(+options.value));
    }
    if(step!=='managers' || saved.path){
      const nav=group();
      if(step!=='managers')button(nav,'Späť',()=>goto(step==='nodes'?'managers':'nodes'));
      if(saved.path)button(nav,'Späť na prehľad',()=>goto('summary'));
    }
  }
  function accept(data,navigate=false) {
    if(saved && data.revision<saved.revision)return;
    const previous=saved, key=JSON.stringify([data.revision,data.ready_providers,data.provider_states,data.verified_nodes]);
    saved=data;
    if(navigate || !previous)goto(nextStep(),navigate);
    else if(previous.revision!==data.revision){
      // Never replace a draft choice on a background read.
      if(step==='summary')render();
      else if(step==='nodes' && !data.managers_target || step==='path' && !data.nodes_target)goto(nextStep(),false);
      else paintLive?.();
    } else if(lastKey!==key){
      if(step==='summary')render();else paintLive?.();
    }
    lastKey=key;
  }
  async function reload(force=false) {
    if(!host.isConnected || busy)return;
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
  async function save(value) {
    if(busy || !saved)return;
    const from=step, revision=editRevision;
    const roster=from==='managers'?selected():null;
    if(roster && (roster.length!==value || new Set(roster).size!==value)){
      notice.textContent='Vyber rôznych poskytovateľov pre všetky zvolené miesta.';return;
    }
    const dest=from==='managers'?'nodes':from==='nodes'?'path':'summary';
    busy=true;
    const controls=[...body.querySelectorAll('button,select')];
    controls.forEach(node=>node.disabled=true);
    try {
      if(!retry || retry.expected_revision!==revision || retry.step!==from || retry.value!==value ||
          JSON.stringify(retry.manager_providers || null)!==JSON.stringify(roster)){
        retry={request_id:crypto.randomUUID(),expected_revision:revision,step:from,value};
        if(roster)retry.manager_providers=roster;
      }
      const next=await request('/setup',retry);
      if(!host.isConnected)return;
      saved=next;retry=null;
      notice.textContent='';delete notice.dataset.unavailable;goto(dest);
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
  return {reload,
    allowsProvider(key){return !saved?.manager_providers || saved.manager_providers.includes(key);},
    get readyProviders(){return saved?.manager_providers?readyIn(saved.manager_providers):(saved?.ready_providers || []);}
  };
}
