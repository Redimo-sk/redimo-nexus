// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Agent card identity: identify() from foundation/agent-card.js, run on synthetic inputs. A concrete account is
// opened only by its exact agents[].id: an ordinary agent whose key equals a provider key stays that agent (no
// slot, no manager conversations); an exact L0+ account stays that account even when its provider has two;
// manager-slot:<key> and a bare provider key are the role of the slot; a number or another type never falls
// back to the provider; an agent_id the loaded list does not hold is marked missing, and nothing is claimed
// before the list is loaded. Synthetic data only.
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const src=fs.readFileSync(path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'),'agent-card.js'),'utf8');
const grab=(re,what)=>{const m=src.match(re);if(!m)throw Error('not found: '+what);return m[0];};
const fn=grab(/function identify\(detail,state,readiness\)\{[\s\S]*?\n\}\n/,'identify');
const code=[grab(/function text\(raw\)\{.*\}/,'text'),grab(/const slotPrefix=.*;/,'slotPrefix'),grab(/const pending=.*;/,'pending'),fn,'this.identify=identify;'].join('\n');
const box={};vm.runInNewContext(code,box);
const {identify}=box;
const slot=key=>({provider_key:key,display_name:'Slot '+key});
const L0=(id,provider,name='Manažér')=>({id,name,provider,role:'L0+',state:'ready'});
const worker=(id,provider,name='Pracovník')=>({id,name,provider,role:null,state:'ready'});
const thread={id:5,name:'Vlákno',recipients:[{provider_key:'p',display_name:'Slot p'}]};
const failures=[];
function expect(label,detail,state,readiness,want){
  let got;
  try{got=identify(detail,state,readiness);}catch(e){failures.push(label+': '+e.message);return;}
  const view={agent:got.agent?.id ?? null,slot:got.slot?.provider_key ?? null,id:got.id,name:got.name,threads:got.threads,missing:got.missing===true};
  for(const [k,v] of Object.entries(want))if(view[k]!==v)failures.push(`${label}: ${k} ${JSON.stringify(view[k])} != ${JSON.stringify(v)}`);
}
const st={l0_providers:[slot('p')],item:[thread]};
expect('ordinary agent with a provider key',{agent_id:'p'},st,{agents:[worker('p','q','Bežný'),L0('m-1','p')]},
  {agent:'p',slot:null,name:'Bežný',threads:0,missing:false});
expect('exact L0+ account',{agent_id:'m-2',provider:'p'},st,{agents:[L0('m-1','p','Prvý'),L0('m-2','p','Druhý')]},
  {agent:'m-2',slot:'p',id:'p',missing:false});
expect('exact single L0+ account',{agent_id:'m-1'},st,{agents:[L0('m-1','p')]},{agent:'m-1',slot:'p',threads:1,missing:false});
expect('role by manager-slot',{agent_id:'manager-slot:p'},st,{agents:[L0('m-1','p'),worker('w-1','p')]},{agent:'m-1',slot:'p',threads:1,missing:false});
expect('role by a bare provider key',{agent_id:'p',provider:'p'},st,{agents:[L0('m-1','p')]},{agent:'m-1',slot:'p',missing:false});
expect('role with two L0+ records names none',{agent_id:'manager-slot:p'},st,{agents:[L0('m-1','p'),L0('m-2','p')]},{agent:null,slot:'p',missing:false});
expect('a number never falls back to the provider',{agent_id:7,provider:'p'},st,{agents:[L0('m-1','p')]},{agent:null,slot:null,missing:true});
expect('a removed account is unavailable',{agent_id:'gone',name:'Starý'},st,{agents:[L0('m-1','p')]},{agent:null,slot:null,name:'Starý',missing:true});
expect('no claim before the list is loaded',{agent_id:'gone'},st,null,{agent:null,missing:false});
expect('without agent_id the provider is the role',{provider:'p'},st,{agents:[L0('m-1','p')]},{agent:'m-1',slot:'p',missing:false});
expect('the same name never wins over the id',{agent_id:'w-2'},st,{agents:[worker('w-1','q','Rovnaké'),worker('w-2','q','Rovnaké')]},{agent:'w-2',missing:false});
if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} agent card identity`);process.exit(1);}
console.log('PASS agent card identity: 11 synthetic cases (exact id, collision with a provider key, role references, number, removed account, unloaded list, same names)');