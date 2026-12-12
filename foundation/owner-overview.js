// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
import {defineProviderLimitElement} from './provider-limits.js';
export function renderTopics(parent,rows,add){
  const labels={rule:'Pravidlo',available:'V základe',partial:'Čiastočne dostupné',planned:'Plánované'};
  for(const row of rows){
    const chapter=add(parent,'details');
    add(chapter,'summary',row.title);
    add(chapter,'small',labels[row.kind]+' · revízia '+row.topic_revision);
    add(chapter,'p',row.guidance);
  }
}

export function overview({pane,title,add,button,request,sameOwner}){
  title('Prehľad ekosystému');
  const box=add(pane,'section');
  const freshness=add(box,'p');freshness.setAttribute('role','status');
  const refresh=button(box,'Obnoviť stav',load);
  defineProviderLimitElement();
  const limits=add(box,'nexus-provider-limits');
  const measures=add(box,'div');
  const handbook=add(box,'section');
  add(handbook,'h2','Návody a znalosti');
  const label=add(handbook,'label');
  add(label,'span','Hľadať v pravidlách a návodoch');
  const search=add(label,'input');search.type='search';
  const matches=add(handbook,'div');
  matches.lang='sk';matches.dataset.userContent='';
  const empty=add(handbook,'p','Zatiaľ bez záznamov.');empty.hidden=true;
  const guideStatus=add(handbook,'p');guideStatus.setAttribute('role','status');
  let topics=null;
  function filter(){
    matches.replaceChildren();
    if(!topics)return;
    const term=search.value.trim().toLocaleLowerCase('sk');
    const found=topics.filter(row=>(row.title+' '+row.guidance).toLocaleLowerCase('sk').includes(term));
    renderTopics(matches,found,add);empty.hidden=found.length!==0;
  }
  search.oninput=filter;
  function metric(parent,name,value){
    const pair=add(parent,'div');add(pair,'dt',name);
    add(pair,'dd',String(value)).dataset.userContent='';
  }
  function paint(data){
    measures.replaceChildren();
    add(measures,'h2','Prevádzka');
    const notices=add(measures,'dl');
    const levels={info:'Informácie',warning:'Upozornenia',critical:'Kritické upozornenia'};
    for(const [key,name] of Object.entries(levels))metric(notices,name,data.notifications[key]);
    add(measures,'h3','Aktualizácie jadra');
    const state=data.release;
    const releaseLabels={never:'Kontrola vydania ešte neprebehla.',unconfigured:'Oficiálny zdroj aktualizácií ešte nie je nastavený.',
      unavailable:'Zdroj vydaní je momentálne nedostupný.',invalid:'Posledná kontrola vydania neprešla overením.',
      verified:state?.update_available?'Je dostupná nová verzia jadra.':'Novšia overená verzia nie je dostupná.'};
    add(measures,'p',releaseLabels[state?.check_state] || 'Bez údaja');
    const times=add(measures,'dl');
    if(state?.checked_at)metric(times,'Posledná kontrola',new Date(state.checked_at).toLocaleString(document.documentElement.lang || 'sk'));
    if(state?.verified_at)metric(times,'Posledné overenie',new Date(state.verified_at).toLocaleString(document.documentElement.lang || 'sk'));
    add(measures,'h2','Kontrola podkladov indexu');
    add(measures,'p','Projektové prílohy TXT a MD od 1 do 8 192 bajtov.');
    const docs=add(measures,'dl');
    const labels={indexed:'Zhoda so schválenou verziou',approved:'Schválené, čakajú na index',changed:'Zmenené po schválení',
      unapproved:'Bez schválenia',revoked_cleanup_pending:'Čakajú na odstránenie z indexu'};
    if(!Object.keys(data.documents).length)add(measures,'p','Zatiaľ bez záznamov.');
    else for(const [key,name] of Object.entries(labels))metric(docs,name,data.documents[key] || 0);
    metric(times,'Čas merania',new Date(data.measured).toLocaleString(document.documentElement.lang || 'sk'));
  }
  // The private selection is rechecked without contacting any provider.
  let epoch=0, expiry, check, privateView=false, hasPrivate=false;
  function forget(){
    epoch++;
    clearTimeout(expiry);clearTimeout(check);
    if(privateView)limits.clear();
    privateView=false;
  }
  function watch(revision,id,deadline){
    check=setTimeout(async()=>{
      if(id!==epoch)return;
      if(!box.isConnected||!sameOwner()){forget();return;}
      try{
        const lease=await request('/owner-limits/scope');
        if(id!==epoch)return;
        if(!box.isConnected||!sameOwner()||lease.revision!==revision||!(lease.ttl_ms>0)){
          forget();return;
        }
        const left=deadline-performance.now();
        if(left<16000 && lease.ttl_ms>left+5000 && !document.hidden){
          await privateCards();
        }else watch(revision,id,deadline);
      }catch{if(id===epoch)forget();}
    },12000);
  }
  async function privateCards(){
    forget();limits.clear();
    if(!sameOwner?.()||document.hidden)return;
    privateView=true;
    const id=epoch, start=performance.now();
    try{
      const data=await request('/owner-limits');
      if(id!==epoch)return;
      const ttl=data?.lease?.ttl_ms,revision=data?.lease?.revision;
      const delay=ttl-(performance.now()-start);
      if(!box.isConnected||!sameOwner()||typeof revision!=='string'||!revision||
          !Number.isInteger(ttl)||ttl>120000||delay<=0||!data?.provider_limits){
        forget();return;
      }
      if(!limits.setResult(data)){forget();return;}
      expiry=setTimeout(()=>{if(id===epoch){forget();freshness.textContent='Platnosť overenia vypršala. Obnovte stav.';}},delay);
      watch(revision,id,start+ttl);
    }catch{if(id===epoch){forget();freshness.textContent='Súkromný prehľad sa nepodarilo overiť.';}}
  }
  function onHide(){
    if(document.hidden)forget();
    else if(hasPrivate && sameOwner?.() && box.isConnected && !refresh.disabled)privateCards();
  }
  const removal=new MutationObserver(()=>{
    if(box.isConnected)return;
    removal.disconnect();document.removeEventListener('visibilitychange',onHide);
    window.removeEventListener('pagehide',forget);forget();
  });
  removal.observe(document.body,{subtree:true,childList:true});
  document.addEventListener('visibilitychange',onHide);
  window.addEventListener('pagehide',forget);
  async function load(){
    if(refresh.disabled)return;
    forget();hasPrivate=false;refresh.disabled=true;
    freshness.textContent=guideStatus.textContent='Načítava sa…';
    measures.replaceChildren();topics=null;matches.replaceChildren();empty.hidden=true;search.disabled=true;
    await Promise.all([
      request('/owner-overview').then(async data=>{
        const current=()=>box.isConnected&&(!sameOwner||sameOwner());
        if(!current()){limits.clear();return;}
        paint(data);freshness.textContent='';
        hasPrivate=data.private_cards===true;
        if(hasPrivate){await privateCards();return;}
        // A complete owner projection is authoritative, including an explicit empty one.
        if(Object.hasOwn(data,'provider_limits')){limits.setResult(data);return;}
        const named=out=>Object.fromEntries(Object.entries(out||{}).filter(([k])=>
          k!=='provider_limits' && /^[a-z0-9][a-z0-9-]*_limits$/.test(k)));
        const owner=named(data),partial=Object.keys(owner).length>0;
        if(partial){
          limits.setResult(owner);
          // Combining two endpoints requires continuity of this authorized Studio view.
          if(!sameOwner)return;
        }else limits.clear();
        try{
          const state=await request('/terminal/status');
          if(!current()){limits.clear();return;}
          if(!partial){limits.setResult(state);return;}
          // The owner wins for its named provider, even if its answer is empty or invalid.
          // An aggregate from another surface cannot be partitioned safely here.
          if(!Object.hasOwn(state||{},'provider_limits'))limits.setResult({...named(state),...owner});
        }catch(error){
          if(!current()||!partial||[401,403].includes(error?.status))limits.clear();
          // On transport failure only the fresh owner's named feeds remain.
        }
      })
        .catch(()=>{limits.clear();freshness.textContent='Stav sa nepodarilo načítať.';}),
      request('/handbook').then(data=>{if(box.isConnected){topics=data.topics;search.disabled=false;filter();guideStatus.textContent='';}})
        .catch(()=>{guideStatus.textContent='Stav sa nepodarilo načítať.';})
    ]);
    refresh.disabled=false;
  }
  load();
}
