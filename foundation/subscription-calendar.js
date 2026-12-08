// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
export async function showCalendar({pane,title,add,button,request},agent=null){
  title('Kalendár platieb');
  const view=add(pane,'section');
  const feedback=add(view,'p','Načítava sa…');feedback.setAttribute('role','status');
  const reload=()=>showCalendar({pane,title,add,button,request},agent);
  let state;
  try{state=await request('/subscription-calendar');}
  catch{feedback.textContent='Kalendár sa nepodarilo načítať.';button(view,'Obnoviť stav',reload);return;}
  if(!view.isConnected)return;
  feedback.textContent='';
  const plain=(parent,tag,text)=>{const el=add(parent,tag,text);el.dataset.userContent='';return el;};
  // The name of an agent opens its card over the calendar (NexusAgentCard.link); without the card it is text.
  const agentName=(parent,agent)=>window.NexusAgentCard ?
    NexusAgentCard.link(parent,agent.name,{agent_id:agent.key,name:agent.name}).dataset.userContent='' : plain(parent,'span',agent.name);
  const userDate=value=>value?new Intl.DateTimeFormat(document.documentElement.lang||'sk',
    {dateStyle:'medium',timeZone:'UTC'}).format(new Date(value+'T00:00:00Z')):'—';
  const cadence={monthly:'Mesačne',annual:'Ročne',irregular:'Nepravidelne'};
  function form(parent,record){
    const details=add(parent,'details');add(details,'summary',record?'Upraviť plán':'Pridať predplatné');
    const f=add(details,'form'),group=add(f,'fieldset');add(group,'legend','Plán predplatného');
    function field(label,tag='input',type='text'){
      const l=add(group,'label');const caption=add(l,'span',label);
      caption.id='calendar-'+crypto.randomUUID();
      const el=add(l,tag);el.setAttribute('aria-labelledby',caption.id);if(tag==='input')el.type=type;el.required=true;return el;
    }
    const prov=field('Poskytovateľ','select');
    for(const row of state.providers)plain(prov,'option',row.display_name).value=row.provider_key;
    const plan=field('Názov plánu');plan.maxLength=120;
    const price=field('Cena za obdobie');price.inputMode='decimal';price.pattern='[0-9]{1,12}([,.][0-9]{1,2})?';
    const currency=field('Mena (tri písmená)');currency.maxLength=3;currency.pattern='[a-zA-Z]{3}';
    const cycle=field('Obdobie','select');for(const [v,k] of Object.entries(cadence))add(cycle,'option',k).value=v;
    const due=field('Ďalšia očakávaná platba','input','date');
    if(record){
      prov.value=record.provider;prov.disabled=true;
      plan.value=record.plan;price.value=record.price??'';currency.value=record.currency??'';
      cycle.value=record.cadence||'irregular';due.value=record.due||'';
    }else{currency.value='EUR';cycle.value='monthly';}
    const ok=field('Potvrdzujem uloženie platobného plánu.','input','checkbox');
    const submit=add(group,'button','Uložiť plán');submit.type='submit';
    const status=add(f,'p');status.setAttribute('role','status');
    let rid=crypto.randomUUID();
    f.oninput=e=>{if(e.target!==ok){rid=crypto.randomUUID();ok.checked=false;}};
    f.onsubmit=async e=>{
      e.preventDefault();if(group.disabled||!ok.checked||!f.reportValidity())return;
      const data={id:record?.id??null,revision:record?.revision??null,request_id:rid,provider:prov.value,
        plan:plan.value.trim(),price:price.value.replace(',','.'),currency:currency.value.toUpperCase(),
        cadence:cycle.value,due:due.value,confirmed:true};
      group.disabled=true;
      try{await request('/subscription-calendar',data);if(view.isConnected)await reload();}
      catch(error){
        status.textContent=error.status===409?'Plán sa zmenil alebo už existuje. Obnov kalendár.':'Plán sa nepodarilo uložiť. Skontroluj údaje a pripojenie.';
        if(error.status===409)button(status,'Obnoviť stav',reload);
      }finally{group.disabled=false;}
    };
  }
  const visible=state.plans.filter(p=>!agent||p.agents.some(a=>a.key===agent));
  if(!agent){
    add(view,'h2','Očakávané platby do 30 dní');
    plain(view,'p',userDate(state.today)+' – '+userDate(state.until));
    const totals=Object.entries(state.totals);
    if(!totals.length)add(view,'p','Na toto obdobie nie je evidovaná suma.');
    for(const [currency,amount] of totals)plain(view,'p',amount+' '+currency);
    for(const row of visible.filter(r=>r.upcoming))plain(view,'p',
      userDate(row.due)+' · '+row.plan+' · '+(row.price??'—')+' '+(row.currency??''));
    form(view,null);
  }else{
    const selected=visible.flatMap(p=>p.agents).find(a=>a.key===agent);
    if(selected)agentName(add(view,'h2'),selected);
    button(view,'Celý kalendár platieb',()=>showCalendar({pane,title,add,button,request}));
  }
  add(view,'h2','Predplatné');
  if(!visible.length)add(view,'p',agent?'Agent nemá priradené vlastné predplatné.':'Zatiaľ bez záznamov.');
  for(const row of visible){
    const card=add(view,'article');plain(card,'h3',row.plan);
    const dl=add(card,'dl');
    function pair(label,value){add(dl,'dt',label);return plain(dl,'dd',value);}
    pair('Poskytovateľ',row.provider_name);
    pair('Cena za obdobie',row.price==null?'—':row.price+' '+(row.currency??''));
    if(row.cadence){add(dl,'dt','Obdobie');add(dl,'dd',cadence[row.cadence]);}
    pair(row.basis==='period_end'?'Koniec obdobia':'Ďalšia očakávaná platba',userDate(row.due));
    if(row.agents.length){
      add(dl,'dt','Agenti');const names=add(dl,'dd');
      row.agents.forEach((a,i)=>{if(i)names.append(', ');agentName(names,a);});
    }
    pair('Zdroj evidencie',row.source);
    if(row.manual)add(card,'p','Zmena plánu bola zadaná vlastníkom.');
    const charge=row.last_charge;
    if(charge){
      pair(charge.confirmed?'Posledná overená úhrada':'Posledný záznam úhrady bez overenia',
        userDate(charge.date)+' · '+(charge.amount??'—')+' '+(charge.currency??''));
    }else add(card,'p','Úhrada nie je doložená.');
    form(card,row);
  }
}
