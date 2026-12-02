// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
export async function showCatalog({pane, title, add, addStudioHeading, request}) {
  title('Dizajnový katalóg');
  const view=add(pane,'section');
  const message=add(view,'p','Načítava sa…');
  message.setAttribute('role','status');
  let state;
  try {state=await request('/design-catalog');}
  catch {message.textContent='Katalóg sa nepodarilo načítať.';return;}
  if (!view.isConnected) return;
  const active=state.versions.find(record=>record.pin===state.active);
  if(active){
    message.replaceChildren();
    add(message,'span','Aktívna verzia');
    add(message,'span',' '+active.version+' · ').dataset.userContent='';
    add(message,'span','Počet položiek');
    add(message,'span',' '+state.items.length).dataset.userContent='';
  }else message.textContent='Katalóg je vypnutý.';
  for(const project of state.projects){
    addStudioHeading(view,'h2',project.name).dataset.userContent='';
    const list=add(view,'ul');
    for(const entry of state.items.filter(row=>row.project===project.id))
      add(list,'li',entry.name).dataset.userContent='';
  }
  const form=add(view,'form');
  const group=add(form,'fieldset');
  add(group,'legend','Importovať schválený ZIP');
  function input(parent,labelText,type){
    const label=add(parent,'label');
    add(label,'span',labelText);
    const el=add(label,'input');el.type=type;el.required=true;return el;
  }
  const file=input(group,'Archív katalógu','file');file.accept='.zip';
  const version=input(group,'Schválená verzia','text');version.maxLength=80;
  const pin=input(group,'Schválený SHA-256 archívu','text');pin.pattern='[a-f0-9]{64}';pin.maxLength=64;
  const ok=input(group,'Súhlasím s uložením a aktiváciou tejto verzie v miestnej databáze.','checkbox');
  const submit=add(group,'button','Importovať a aktivovať');submit.type='submit';
  async function send(payload,controls){
    controls.disabled=true;
    try {
      await request('/design-catalog',{...payload,revision:state.revision,confirmed:true});
      if(view.isConnected)await showCatalog({pane,title,add,addStudioHeading,request});
    } catch(e) {
      message.textContent=e.status===409?'Katalóg sa medzičasom zmenil alebo už má túto verziu s iným odtlačkom.':'Operácia zlyhala. Skontroluj verziu, odtlačok a formát ZIP.';
    } finally {controls.disabled=false;}
  }
  form.onsubmit=async event=>{
    event.preventDefault();
    if(!ok.checked||!form.reportValidity())return;
    const zip=file.files[0];
    if(!zip||zip.size>2*1024*1024){message.textContent='Limit ZIP archívu je 2 MiB.';return;}
    try{
      const data=new Uint8Array(await zip.arrayBuffer());
      let raw='';
      for(let pos=0;pos<data.length;pos+=16384)raw+=String.fromCharCode(...data.subarray(pos,pos+16384));
      await send({op:'import',version:version.value,pin:pin.value,archive:btoa(raw)},group);
    }catch{message.textContent='Súbor sa nepodarilo prečítať.';}
  };
  if(state.versions.length){
    const switcher=add(view,'form');
    const choices=add(switcher,'fieldset');
    add(choices,'legend','Zmeniť aktívnu verziu');
    const label=add(choices,'label','Verzia katalógu');
    const select=add(label,'select');
    add(select,'option','Vypnuté').value='';
    for(const row of state.versions){const opt=add(select,'option',row.version);opt.value=row.pin;opt.dataset.userContent='';}
    select.value=state.active||'';
    const consent=input(choices,'Potvrdzujem zmenu aktívnej verzie.','checkbox');
    const apply=add(choices,'button','Použiť výber');apply.type='submit';
    switcher.onsubmit=e=>{e.preventDefault();if(consent.checked)send({op:'select',pin:select.value||null},choices);};
  }
}
