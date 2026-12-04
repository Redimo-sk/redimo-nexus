// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const unknown='Bez údaja';
const states={
  ready:'Pripravený',busy:'Pracuje',offline:'Offline',stale:'Zastarané',quota_exhausted:'Limit vyčerpaný',
  unknown:'Stav neznámy',unbound:'Bez overeného priradenia',unavailable:'Nedostupný'
};
const reasons={...states,identity_unverified:states.unbound,connection_changed:'Pripojenie sa zmenilo',
  authentication_unknown:'Prihlásenie neoverené',availability_unknown:states.unknown,not_measured:'Bez merania',
  quota_unknown:'Limit neoverený',quota_stale:'Zastarané'};
const windowNames={five_hour:'5 h',weekly:'7 dní',daily:'24 h',monthly:'Mesiac',credits:'Kredity'};
const freshness={fresh:'Aktuálne',stale:'Zastarané',unknown};

export function renderReadiness(container,{add,button,request,calendar,openThread,openCard}) {
  container.replaceChildren();
  container.classList.add('nx-agent-readiness');
  const controls=add(container,'div');
  controls.className='nx-readiness-controls';
  const refresh=button(controls,'Obnoviť stav',load);
  const feedback=add(controls,'p');
  feedback.setAttribute('role','status');
  const roster=add(container,'div');
  let loading=false;

  function value(parent,tag,text) {
    const node=add(parent,tag,text ?? unknown);
    if(text!=null) node.dataset.userContent='';
    return node;
  }
  function field(dl,label,text,localize=false) {
    const row=add(dl,'div');
    add(row,'dt',label);
    return localize ? add(row,'dd',text ?? unknown) : value(row,'dd',text);
  }
  function time(raw) {
    if(typeof raw!=='string' || !/(Z|[+-]\d\d:\d\d)$/i.test(raw)) return null;
    const date=new Date(raw);
    if(!Number.isFinite(date.getTime())) return null;
    return new Intl.DateTimeFormat(document.documentElement.lang||'sk',{
      day:'numeric',month:'numeric',year:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'short'
    }).format(date);
  }
  function card(parent,agent,thread){
    const article=add(parent,'article');
    const heading=add(article,'h3');
    // The name opens the agent card over this list; the list itself stays as it is.
    const holder=openCard && agent.id ? add(heading,'button') : heading;
    if(holder!==heading){
      holder.type='button';holder.className='nx-agent-card-open';holder.setAttribute('aria-haspopup','dialog');
      holder.onclick=()=>openCard({agent_id:agent.id,provider:agent.provider,name:agent.name,thread:thread?.thread_id});
    }
    value(holder,'span',agent.name).className='rd-kristal';
    if(calendar && agent.id && !agent.id.startsWith('manager-slot:'))button(article,'Predplatné agenta',()=>calendar(agent.id));
    if(thread && openThread){
      button(article,'Otvoriť hlavné vlákno',()=>openThread(thread.thread_id));
      const reset=button(article,'Obnoviť vlákno',()=>{
        if(!confirm('Začať nové prázdne vlákno tohto manažéra? Pôvodný rozhovor ostane v archíve.'))return;
        reset.disabled=true;
        const requestId=reset.dataset.requestId || (reset.dataset.requestId=crypto.randomUUID());
        request('/manager-thread',{agent:agent.id,provider:agent.provider,thread:thread.thread_id,
          request_id:requestId,confirm:true}).then(result=>openThread(result.thread_id)).catch(()=>{
          feedback.textContent='Obnovenie vlákna sa nepodarilo overiť. Obnov stav manažéra.';
          reset.disabled=false;
        });
      });
    }
    const dl=add(article,'dl');
    field(dl,'Stav',Object.hasOwn(states,agent.state) ? states[agent.state] : states.unknown,true);
    field(dl,'Dôvod',Object.hasOwn(reasons,agent.reason) ? reasons[agent.reason] : unknown,true);
    field(dl,'Možno prideliť úlohu',agent.eligible===true?'Áno':agent.eligible===false?'Nie':unknown,true);
    field(dl,'Poskytovateľ',agent.provider);
    field(dl,'Rola',agent.role);
    field(dl,'Zariadenie',agent.device);
    field(dl,'Posledná kontrola',time(agent.observed_at));
    const windows=add(article,'div');
    add(windows,'h4','Limity');
    if(!agent.limits.length) add(windows,'p','Pre tohto agenta nie sú dostupné údaje o limitoch.');
    for(const limit of agent.limits) {
      const group=add(windows,'div');
      group.className='nx-agent-window';
      if(Object.hasOwn(windowNames,limit.window)) add(group,'strong',windowNames[limit.window]);
      else value(group,'strong',limit.window);
      const stats=add(group,'dl');
      const pct=limit.used_percent;
      field(stats,'Využitie',Number.isFinite(pct) && pct>=0 && pct<=100 ? new Intl.NumberFormat(document.documentElement.lang||'sk',{style:'percent',maximumFractionDigits:2}).format(pct/100) : null);
      if(limit.remaining!=null) field(stats,'Zostatok',limit.remaining);
      field(stats,'Obnovenie limitu',time(limit.reset_at));
      field(stats,'Zdroj',limit.source);
      field(stats,'Čas merania',time(limit.observed_at));
      field(stats,'Čerstvosť',Object.hasOwn(freshness,limit.freshness) ? freshness[limit.freshness] : unknown,true);
    }
  }
  async function load(){
    if(loading) return;
    loading=true;
    refresh.setAttribute('aria-disabled','true');
    feedback.textContent='Načítava sa…';
    try {
      const result=await request('/agent-readiness');
      if(!Array.isArray(result.agents)) throw Error();
      const next=document.createDocumentFragment();
      const threads=openThread?(await request('/manager-thread')).threads:[];
      for(const agent of result.agents) card(next,agent,threads.find(row=>row.agent_key===agent.id));
      if(!result.agents.length) add(next,'p','Táto inštalácia zatiaľ neeviduje žiadnych agentov.');
      roster.replaceChildren(next);
      feedback.textContent='';
    } catch(error) {
      if(error.status===401 || error.status===403) {
        roster.replaceChildren();
        feedback.textContent='Otvor odkaz z aktuálneho spustenia.';
        return;
      }
      feedback.textContent=roster.hasChildNodes() ? 'Obnovenie zlyhalo. Zobrazujú sa posledné načítané údaje.' : 'Prehľad agentov sa nepodarilo načítať.';
    } finally {
      loading=false;
      refresh.removeAttribute('aria-disabled');
    }
  }
  load();
}
