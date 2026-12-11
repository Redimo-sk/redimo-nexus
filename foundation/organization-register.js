// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
export async function showOrganization(panel,{add,button,request,openItem,first}){
  button(panel,'Prejsť na rozhovor',()=>openItem(first));
  const result=add(panel,'div');
  try{
    const rows=await request('/organization');
    if(!panel.isConnected)return;
    const label=(el,tag,text)=>{const node=add(el,tag,text);node.dataset.userContent='';return node;};
    // The name of an agent opens its card over the register (NexusAgentCard.link); without a key it stays text.
    const agentName=(el,tag,text,detail)=>{
      if(!window.NexusAgentCard || !detail?.agent_id)return label(el,tag,text);
      const holder=add(el,tag);
      NexusAgentCard.link(holder,text,{...detail,name:text}).dataset.userContent='';
      return holder;
    };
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
      for(const manager of managers)agentName(list,'li',manager.label,{agent_id:'manager-slot:'+manager.id,provider:manager.id});
    }
    const units=rows.filter(r=>r.kind==='unit'), children=byParent(units);
    const projects=byParent(rows.filter(r=>r.kind==='project'));
    const members=byParent(rows.filter(r=>r.kind==='member'));
    function showProjects(box,id){
      for(const project of projects.get(id)||[]){
        const details=add(box,'details');
        label(details,'summary',project.label);
        if(project.thread_id)button(details,'Otvoriť projektový rozhovor',()=>openItem(project.thread_id));
        const manage=button(details,'Spravovať manažérov projektu',()=>loadMembers());
        const section=add(details,'div');
        section.setAttribute('aria-live','polite');
        async function loadMembers(change={action:'list'}){
          manage.disabled=true;
          for(const control of section.querySelectorAll('button'))control.disabled=true;
          try{
            const reply=await request('/project-membership',{project:Number(project.id),...change});
            if(!details.isConnected)return;
            if(change.action!=='list'){
              const fresh=await request('/organization');
              if(!details.isConnected)return;
              showTeam(fresh.filter(r=>r.kind==='member' && r.parent===project.id));
            }
            section.replaceChildren();
            add(section,'p','Členstvo umožní adresovať manažéra v projekte. Odoslanie obsahu vyžaduje samostatné schválenie vývozu a prípadnej platby.');
            if(!reply.managers.length)add(section,'p','Najprv pripoj manažéra v jeho oficiálnej aplikácii.');
            for(const manager of reply.managers){
              const row=add(section,'div');
              agentName(row,'span',manager.agent_name,manager.provider_key ? {agent_id:'manager-slot:'+manager.provider_key,provider:manager.provider_key} : null);
              if(manager.external_member && !manager.assigned){
                add(row,'span','Členstvo spravuje iný zdroj.');
              }else{
                button(row,manager.assigned?'Odobrať z projektu':'Priradiť k projektu',
                  ()=>loadMembers({action:manager.assigned?'remove':'add',connection_id:manager.connection_id,revision:manager.revision}));
              }
            }
          }catch{
            section.replaceChildren();
            add(section,'p','Členstvo sa nepodarilo overiť. Obnov zoznam manažérov.');
          }finally{manage.disabled=false;}
        }
        const teamBox=add(details,'div');
        function showTeam(team){
          teamBox.replaceChildren();
          if(team.length){
            add(teamBox,'p','Agenti');
            const list=add(teamBox,'ul');
            for(const agent of team)agentName(list,'li',agent.label,agent.agent_key ? {agent_id:agent.agent_key} : null);
          }else add(teamBox,'p','Projekt zatiaľ nemá priradených agentov.');
        }
        showTeam(members.get(project.id)||[]);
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
