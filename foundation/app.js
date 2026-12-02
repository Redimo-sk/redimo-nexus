// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const pane = document.querySelector('#content'), statusBox = document.querySelector('#status');
const fragment=location.hash.slice(1);
let token=sessionStorage.getItem('access') || '';
history.replaceState(null, '', '/');
let db;
function add(parent, tag, value='') {
  const node=document.createElement(tag); node.textContent=value; parent.append(node); return node;
}
function addStudioHeading(parent,tag,text) {
  const heading=add(parent,tag);
  add(heading,'span',text).className='rd-kristal';
  return heading;
}
function button(parent, text, action) {
  const node=add(parent,'button',text); node.type='button'; node.onclick=action; return node;
}
function field(form, label, name, options) {
  const wrapper=add(form,'label');
  add(wrapper,'span',label).className='nx-field-label';
  const node=add(wrapper,options?'select':name==='detail'||name==='body'?'textarea':'input');
  node.name=name;
  if(options) for(const [value,text] of options){const option=add(node,'option',text);option.value=value; if(value && (name==='parent'||name==='target'))option.dataset.userContent='';}
  return node;
}
async function request(path,data) {
  const response=await fetch(path,{method:data?'POST':'GET',headers:{'X-Nexus-Key':token,'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});
  if(response.status===503) throw Error('Databáza je dočasne nedostupná. Skús požiadavku neskôr.');
  if(response.status===409){
    const code=(await response.json().catch(()=>({}))).error;
    throw Object.assign(Error('Tento identifikátor už patrí požiadavke s iným obsahom.'),{status:409,code});
  }
  if(!response.ok) throw Error(response.status===403?'Otvor odkaz z aktuálneho spustenia.':'Zápis zlyhal. Skontroluj názov, hodnoty a väzby.');
  return response.json();
}
function formFor(action,extra,label) {
  const form=add(pane,'form');
  let requestId=crypto.randomUUID();
  form.oninput=()=>{requestId=crypto.randomUUID();};
  form.onsubmit=async event=>{
    event.preventDefault();
    try {
      const result=await request('/change',{...Object.fromEntries(new FormData(form)),...extra,action,request_id:requestId});
      db=await request('/state'); openItem(result.id); statusBox.textContent='';
    } catch(e){statusBox.textContent=e.message;}
  };
  return [form,()=>add(form,'button',label)];
}
function title(text){
  delete pane.dataset.itemId;
  pane.replaceChildren();
  queueMicrotask(()=>document.dispatchEvent(new Event('nexus:navigated')));
  return addStudioHeading(pane,'h1',text);
}
function itemLink(item){
  const link=button(pane,item.name,()=>openItem(item.id));
  if(item.id!==db.first)link.dataset.userContent='';
}
function list(kind){
  title(db.kind.find(k=>k.code===kind).label);
  const items=db.item.filter(x=>x.kind===kind || (kind==='project' && x.project));
  for(const item of items)itemLink(item);
  if(!items.length)add(pane,'p','Zatiaľ bez záznamov.');
  if(kind==='subscription') {
    addStudioHeading(pane,'h2','Kalendár platieb');
    for(const s of [...db.subscription].sort((a,b)=>a.due.localeCompare(b.due))) {
      const item=db.item.find(i=>i.id===s.item);
      button(pane,s.due+' · '+item.name+' · '+s.minor_units+' najmenších menových jednotiek '+s.currency,()=>openItem(item.id)).dataset.userContent='';
    }
  }
  if(db.mode==='owner-mariadb' && kind==='chat')return;
  addStudioHeading(pane,'h2','Pridať záznam');
  const [form,submit]=formFor('create',{kind},'Vytvoriť');
  const name=field(form,'Názov','name'); name.required=true; name.maxLength=160;
  if(db.mode==='owner-mariadb'){submit();return;}
  field(form,'Opis','detail');
  if(kind==='project')field(form,'Nadradený projekt','parent',[['','Hlavný projekt'],...items.map(i=>[i.id,i.name])]);
  if(kind==='subscription'){
    field(form,'Dátum platby','due').type='date';
    const amount=field(form,'Suma v najmenších menových jednotkách (napr. centoch)','minor_units'); amount.type='number';amount.min=0;
    field(form,'Mena (tri písmená)','currency').value='EUR';
  }
  submit();
}
function openItem(id){
  const item=db.item.find(x=>x.id===id);
  const heading=title(item.name), detail=add(pane,'p',item.detail);
  pane.dataset.itemId=String(id);
  if(id!==db.first){heading.dataset.userContent='';detail.dataset.userContent='';}
  const targets=new Set(db.link.filter(l=>l.a===id||l.b===id).map(l=>l.a===id?l.b:l.a));
  if(item.parent)targets.add(item.parent);
  for(const child of db.item.filter(x=>x.parent===id))targets.add(child.id);
  if(item.kind==='chat' && db.onboarding && id===db.first){
    renderFirstChat(item,heading,detail);
  } else if(item.kind==='chat'){
    addStudioHeading(pane,'h2','Rozhovor CEO');
    const history=add(pane,'div');
    function paintMessages(){
      history.replaceChildren();
      for(const msg of db.message.filter(m=>m.thread===id)){
        add(history,'p',msg.at+' UTC · CEO\n'+msg.body).dataset.userContent='';
        displayLocalRecipients(history,msg);displayChatFiles(history,msg);
      }
    }
    paintMessages();
    composeChat(add(pane,'form'),id,state=>{db=state;paintMessages();});
  }
  if(db.mode==='owner-mariadb')return;
  addStudioHeading(pane,'h2','Prepojenia');
  for(const target of targets)itemLink(db.item.find(x=>x.id===target));
  const options=db.item.filter(x=>x.id!==id&&!targets.has(x.id)).map(x=>[x.id,db.kind.find(k=>k.code===x.kind).label+' · '+x.name]);
  if(options.length){
    const [form,submit]=formFor('link',{id},'Prepojiť'); field(form,'Súvisiaci záznam','target',options);submit();
  }
}
async function start(){
  if(fragment.startsWith('ticket=')){
    const response=await fetch('/pair',{method:'POST',headers:{'X-Nexus-Key':fragment.slice(7)}});
    if(!response.ok)throw Error('Prístup vypršal. Otvor Nexus z NB/PC znova.');
    token=(await response.json()).session;
  } else if(/^[A-Za-z0-9_-]{43}$/.test(fragment))token=fragment;
  sessionStorage.setItem('access',token);
  db=await request('/state');
  for(const k of db.kind)button(document.querySelector('#nav'),k.label,()=>list(k.code));
  document.querySelector('#search').oninput=e=>{
    title('Výsledky hľadania');const q=e.target.value.toLocaleLowerCase();
    for(const i of db.item.filter(i=>(i.name+' '+i.detail).toLocaleLowerCase().includes(q)))itemLink(i);
  };
  openItem(db.first ?? 2);
}
start().catch(e=>statusBox.textContent=e.message);
