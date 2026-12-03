// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
export async function showOrganization(panel,{add,button,request,openItem,first}){
  button(panel,'Prejsť na rozhovor',()=>openItem(first));
  const result=add(panel,'div');
  try{
    const rows=await request('/organization');
    if(!panel.isConnected)return;
    const label=(el,tag,text)=>{const node=add(el,tag,text);node.dataset.userContent='';return node;};
    const byParent=(data)=>{
      const map=new Map();
      for(const row of data){if(!map.has(row.parent))map.set(row.parent,[]);map.get(row.parent).push(row);}
      return map;
    };
    const owners=rows.filter(r=>r.kind==='owner');
    for(const owner of owners)label(result,'h2',owner.label);
    const managers=rows.filter(r=>r.kind==='manager');
    if(managers.length){
      add(result,'h3','Zvolení manažéri');
      const list=add(result,'ul');
      for(const manager of managers)label(list,'li',manager.label);
    }
    const units=rows.filter(r=>r.kind==='unit'), children=byParent(units);
    const projects=byParent(rows.filter(r=>r.kind==='project'));
    const members=byParent(rows.filter(r=>r.kind==='member'));
    function showProjects(box,id){
      for(const project of projects.get(id)||[]){
        const details=add(box,'details');
        label(details,'summary',project.label);
        if(project.thread_id)button(details,'Otvoriť projektový rozhovor',()=>openItem(project.thread_id));
        const team=members.get(project.id)||[];
        if(team.length){
          add(details,'p','Agenti');
          const list=add(details,'ul');
          for(const agent of team)label(list,'li',agent.label);
        }else add(details,'p','Projekt zatiaľ nemá priradených agentov.');
      }
    }
    const seen=new Set();
    function showUnit(unit){
      const stack=[[unit,result]];
      while(stack.length){
        const [row,parent]=stack.pop();
        if(seen.has(row.id))continue;
        seen.add(row.id);
        const box=add(parent,'details');label(box,'summary',row.label);
        showProjects(box,row.id);
        for(const child of [...(children.get(row.id)||[])].reverse())stack.push([child,box]);
      }
    }
    add(result,'h2','Organizačné útvary');
    for(const root of children.get(null)||[])showUnit(root);
    for(const unit of units)if(!seen.has(unit.id))showUnit(unit);
    if(!units.length)add(result,'p','Zatiaľ bez záznamov.');
    if(projects.has(null)){
      add(result,'h2','Projekty bez útvaru');
      showProjects(result,null);
    }
  }catch{result.replaceChildren();add(result,'p','Register sa nepodarilo načítať.');}
}
