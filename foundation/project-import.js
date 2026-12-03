// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
export function projectImport(section, {add, request, refresh}){
  const panel=add(section,'details');
  add(panel,'summary','Importovať strom projektov');
  const box=add(panel,'fieldset');
  add(box,'legend','Lokálny import projektov');
  const label=add(box,'label');
  add(label,'span','Súbor JSON s jedným projektom a jeho podprojektmi (najviac 64 KiB)');
  const file=add(label,'input');file.type='file';file.accept='.json,application/json';
  const example=add(box,'button','Použiť vymyslený príklad');
  const preview=add(box,'button','Skontrolovať bez uloženia');
  const output=add(box,'div');output.setAttribute('role','status');
  const consentLabel=add(box,'label');
  const consent=add(consentLabel,'input');consent.type='checkbox';
  add(consentLabel,'span','Potvrdzujem import zobrazených projektov do miestnej databázy.');
  const apply=add(box,'button','Importovať projekty');
  const show=add(box,'button','Otvoriť aktualizované projekty');
  const undo=add(box,'button','Vrátiť tento import');
  for(const button of [example,preview,apply,show,undo])button.type='button';
  let reviewed=null,accepted=null;
  function reset(){
    reviewed=null;consent.checked=false;consent.disabled=true;
    apply.disabled=true;show.hidden=true;undo.hidden=true;accepted=null;output.replaceChildren();
  }
  reset();file.onchange=reset;show.onclick=refresh;
  consent.onchange=()=>{apply.disabled=!consent.checked||!reviewed;};
  example.onclick=()=>{
    reset();
    const projects=[{id:'sample-garden',name:'Ukážková záhrada',parent:null},
      {id:'sample-orchard',name:'Ovocný sad',parent:'sample-garden'}];
    const transfer=new DataTransfer();
    transfer.items.add(new File([JSON.stringify({schema:1,projects},null,2)],'projekty.json',{type:'application/json'}));
    file.files=transfer.files;
  };
  preview.onclick=async()=>{
    reset();
    const selected=file.files[0];
    if(!selected||selected.size>65536){output.textContent='Vyber súbor JSON s veľkosťou najviac 64 KiB.';return;}
    box.disabled=true;
    try{
      const source=new TextDecoder('utf-8',{fatal:true}).decode(await selected.arrayBuffer());
      const plan=await request('/project-import',{op:'preview',document:source});
      reviewed={source,plan};consent.disabled=false;
      add(output,'p',plan.already_present?'Tento strom už je uložený.':'Náhľad bez zápisu');
      const list=add(output,'ul');
      for(const row of plan.document.projects){
        add(list,'li',row.parent?row.name+' ('+row.id+' → '+row.parent+')':row.name+' ('+row.id+')').dataset.userContent='';
      }
      add(output,'code',plan.sha256).dataset.userContent='';
    }catch(e){output.textContent=e.status===409?'Projekt už existuje s iným obsahom.':'Skontroluj formát JSON, názvy, ID a rodičov projektov.';}
    finally{box.disabled=false;}
  };
  apply.onclick=async()=>{
    if(!reviewed||!consent.checked)return;
    const {source,plan}=reviewed;
    box.disabled=true;
    try{
      const saved=await request('/project-import',{op:'import',document:source,confirmed:true,sha256:plan.sha256});
      if(!saved.verified_in_db||saved.sha256!==plan.sha256)throw Error();
      reset();add(output,'p','Obsah a väzby boli overené v databáze.');
      add(output,'code',saved.sha256).dataset.userContent='';show.hidden=false;
      accepted={run_id:saved.run_id,sha256:saved.sha256};undo.hidden=!saved.run_id;
    }catch{reset();output.textContent='Zopakuj náhľad a skontroluj aktuálny stav projektov.';}
    finally{box.disabled=false;}
  };
  // A refused revert keeps every project; the owner sees which ones block it and why.
  const why={missing:'chýba',renamed:'premenovaný',moved:'presunutý pod iný projekt',changed:'zmenený',
    new_subprojects:'má nové podprojekty',new_messages:'má nové správy vo vlákne',new_links:'má nové väzby'};
  function refused(details){
    output.replaceChildren();
    if(details.reason==='no_import_state'){
      add(output,'p','Tento starší import sa nedá vrátiť: chýba záznam o tom, čo import zapísal, takže zmeny nevieme bezpečne porovnať. Nič sa neodstránilo.');
      return;
    }
    if(details.reason!=='changed_after_import'){
      add(output,'p','Import sa nedá vrátiť: projekty z neho sa už používajú alebo ho medzitým niekto zmenil. Nič sa neodstránilo.');
      return;
    }
    add(output,'p','Import sa nedá vrátiť, lebo po ňom sa zmenilo '+details.changed+' z importovaných projektov. Nič sa neodstránilo, všetky projekty ostali.');
    const list=add(output,'ul');
    for(const row of details.projects||[]){
      add(list,'li',row.name+' ('+row.id+'): '+row.reasons.map(r=>why[r]||r).join(', ')).dataset.userContent='';
    }
    if(details.changed>(details.projects||[]).length)add(output,'p','Zobrazených je prvých '+details.projects.length+'.');
  }
  undo.onclick=async()=>{
    const run=accepted;
    if(!run||!confirm('Vrátiť tento import? Projekty z neho sa odstránia, ak ešte nie sú použité.'))return;
    box.disabled=true;
    try{
      const done=await request('/project-import',{op:'revert',confirmed:true,...run});
      reset();output.textContent=done.already_absent?'Tento import už bol vrátený.':'Import bol vrátený.';show.hidden=false;
    }catch(e){if(e.status===409)refused(e.details||{});else output.textContent='Vrátenie sa nepodarilo, skús to znova.';}
    finally{box.disabled=false;}
  };
}
