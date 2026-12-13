// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Wizard verify against broker K3 (contract K3, M-12 points 1-4), offline: node test_agent_wizard_k3_verify.cjs
// [path/to/agent-wizard.js] [--mutants]. The verify, settle and stored paths of the real file run in memory with a
// synthetic /api-key-account; no network, browser, account or K9. A verify sends expected_model (the model K9 names
// for the account) and its generation, never a model of its own. A refusal of K9 (409 conflict, stale_model,
// model_unconfirmed) is final: no second verify, nothing connected, even when the list afterwards says ready for an
// earlier generation or model. A status of another generation or model ends the wait without success. After a lost
// verify answer only the receipt of the same request_id (action result) with K9's list on the same target says ready.
// After store and rotate the model K9 runs is read first and verified only when it is the one the owner chose.
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const assert=require('node:assert/strict');
const file=process.argv.slice(2).find(a=>!a.startsWith('--')) || path.join(__dirname,'../foundation/agent-wizard.js');
const original=fs.readFileSync(file,'utf8');
const hook=[
  'window.k3={',
  ' model:item=>typeof modelOf==="function" ? modelOf(item) : (item.effective_model?.id || ""),',
  ' async verify(item,host){dlg={open:true};s={provider:item.provider,accounts:[item],connected:false};keyFormRedraw=()=>{};',
  '  update(item.account_id,{state:"verifying",reason:null});await verify(item.account_id,item.generation,host,run,this.model(item));return s.connected;},',
  ' async settle(id,host){await settle(id,host,run,null);return s.connected;},',
  ' async stored(item,host,picked){dlg={open:true};s={provider:item.provider,accounts:[],connected:false};keyFormRedraw=()=>{};',
  '  await stored(item,host,picked);return s.connected;}',
  '};'
].join('\n');
const model='openai/gpt-oss-120b',other='llama-3.3-70b-versatile';
const account_id='00000000-0000-4000-8000-000000000001';
const MODEL_CHANGED=/^Model tohto účtu sa medzitým zmenil/;
const CHANGED=/^Nastavenie sa medzitým zmenilo/;
const NO_MODEL=/^Tento účet nemá zvolený model/;
// A bound account (K9 V2: connected only with its place, connection_id).
const initial={provider:'groq',access_method:'groq_vault_api',account_id,connection_id:'00000000-0000-4000-8000-0000000000c1',generation:8,label:'Test',state:'ready',model,
  effective_model:{id:model,origin:'pinned',listed:true},confirmed_model:model,model_stale:false,model_unconfirmed:false};
const legacy={...initial,model:null,confirmed_model:null,model_unconfirmed:true,effective_model:{...initial.effective_model,origin:'default'}};
const swapped={...initial,model:other,confirmed_model:other,effective_model:{...initial.effective_model,id:other}};
const rotated={...initial,generation:9};
const stale={...initial,model:null,confirmed_model:other,model_stale:true,effective_model:{...initial.effective_model,origin:'default'}};
const receipt=(m=model,state='ready')=>({account_id,state,model:m,model_origin:'pinned'});
// plan: per action an answer {status,body} or 'abort', or an array of them used in turn.
function load(src){
  const at=src.lastIndexOf('})();');assert(at>0);
  return src.slice(0,at)+hook+src.slice(at);
}
async function trial(src,{name,run='verify',start=initial,picked='',plan}){
  const calls=[],events=[],notice={setAttribute(k,v){this[k]=v;}};
  const take=action=>{const p=plan[action];if(Array.isArray(p))return p.length>1 ? p.shift() : p[0];return p;};
  const ctx={window:{},setTimeout:cb=>cb(),crypto:{randomUUID:()=> '00000000-0000-4000-8000-0000000000'+String(calls.length).padStart(2,'0')},
    document:{addEventListener(){},dispatchEvent(e){events.push(e.type);}},CustomEvent:class{constructor(type){this.type=type;}},
    fetch:async(url,init)=>{
      assert.equal(url,'/api-key-account');const data=JSON.parse(init.body);calls.push(data);
      const answer=take(data.action);
      if(answer===undefined)throw Error(name+': unexpected action '+data.action);
      if(answer==='abort')throw new TypeError('Failed to fetch');
      const status=answer.status || 200;
      return {ok:status===200,status,json:async()=>answer.body};
    }};
  vm.runInNewContext(load(src),ctx);
  const host={querySelector(){return notice;}};
  const connected=run==='verify' ? await ctx.window.k3.verify(structuredClone(start),host) :
    await ctx.window.k3.stored(structuredClone(start),host,picked);
  return {name,actions:calls.map(c=>c.action),calls,connected,events,message:notice.textContent,role:notice.role};
}
const cases=[
  // K3 repro of Codex (21e8f13b): three refusals and a status of another generation must not end connected.
  {name:'verify 409 conflict, list ready of a new generation',plan:{verify:{status:409,body:{error:'conflict'}},list:{body:{accounts:[rotated]}}},
    expect:r=>{assert.equal(r.connected,false);assert.deepEqual(r.actions,['verify','list']);assert.match(r.message,CHANGED);assert.equal(r.role,'alert');}},
  {name:'verify 409 conflict, list ready of another model',plan:{verify:{status:409,body:{error:'conflict'}},list:{body:{accounts:[swapped]}}},
    expect:r=>{assert.equal(r.connected,false);assert.deepEqual(r.actions,['verify','list']);}},
  {name:'verify 409 model_unconfirmed of an older account',start:legacy,
    plan:{verify:{status:409,body:{error:'model_unconfirmed',record:{...legacy,account_generation:8,revision:0}}},list:{body:{accounts:[legacy]}}},
    expect:r=>{assert.equal(r.connected,false);assert.deepEqual(r.actions,['verify','list']);assert.match(r.message,MODEL_CHANGED);
      assert.equal(r.calls[0].expected_model,model);}},
  {name:'verify 409 stale_model',plan:{verify:{status:409,body:{error:'stale_model'}},list:{body:{accounts:[initial]}}},
    expect:r=>{assert.equal(r.connected,false);assert.match(r.message,MODEL_CHANGED);}},
  {name:'status ready of another generation while waiting',plan:{verify:{body:{account_id,state:'verifying'}},status:{body:rotated},list:{body:{accounts:[rotated]}}},
    expect:r=>{assert.equal(r.connected,false);assert.deepEqual(r.actions,['verify','status','list']);assert.match(r.message,CHANGED);}},
  {name:'status ready of another model in the same generation',plan:{verify:{body:{account_id,state:'verifying'}},status:{body:swapped},list:{body:{accounts:[swapped]}}},
    expect:r=>{assert.equal(r.connected,false);assert.match(r.message,CHANGED);}},
  {name:'status ready with a stale model',plan:{verify:{body:{account_id,state:'verifying'}},status:{body:{...stale,effective_model:{id:model,origin:'default'}}}},
    expect:r=>{assert.equal(r.connected,false);assert.equal(r.events.length,0);}},
  {name:'control: refusal, list key_saved',plan:{verify:{status:409,body:{error:'conflict'}},list:{body:{accounts:[{...rotated,state:'key_saved'}]}}},
    expect:r=>{assert.equal(r.connected,false);}},
  {name:'control: the same target ends ready',plan:{verify:{body:{account_id,state:'verifying'}},status:[{body:{...initial,state:'verifying'}},{body:initial}]},
    expect:r=>{assert.equal(r.connected,true);assert.deepEqual(r.actions,['verify','status','status']);assert.deepEqual(r.events,['nx-agent-connected']);
      assert.equal(r.message,'Účet je pripojený.');}},
  // A lost verify answer: the receipt of the same request_id and the list on the same target.
  {name:'lost answer, receipt ready, list on target',plan:{verify:'abort',result:{body:receipt()},list:{body:{accounts:[initial]}}},
    expect:r=>{assert.equal(r.connected,true);assert.deepEqual(r.actions,['verify','result','list']);
      assert.equal(r.calls[1].request_id,r.calls[0].request_id);}},
  {name:'lost answer, receipt unknown, list ready of an earlier verify',plan:{verify:'abort',result:{body:{state:'unknown'}},list:{body:{accounts:[initial]}}},
    expect:r=>{assert.equal(r.connected,false);assert.equal(r.actions.filter(a=>a==='verify').length,1);}},
  {name:'lost answer, receipt ready, list of a new generation',plan:{verify:'abort',result:{body:receipt()},list:{body:{accounts:[rotated]}}},
    expect:r=>{assert.equal(r.connected,false);assert.match(r.message,/neprišla/);}},
  {name:'lost answer, receipt ready for another model',plan:{verify:'abort',result:{body:receipt(other)},list:{body:{accounts:[initial]}}},
    expect:r=>{assert.equal(r.connected,false);}},
  // Store and rotate: the model K9 runs is read first.
  {name:'store without a chosen model verifies the model K9 names',run:'stored',start:{account_id,state:'key_saved',generation:1},
    plan:{status:[{body:{...initial,generation:1,state:'key_saved',access_method:'fixture_vault_api'}},{body:{...initial,generation:1,access_method:'fixture_vault_api'}}],
      verify:{body:{account_id,state:'verifying'}}},
    expect:r=>{assert.equal(r.connected,true);assert.deepEqual(r.actions,['status','verify','status']);
      assert.equal(r.calls[1].expected_model,model);assert.equal(r.calls[1].expected_generation,1);assert.equal('model' in r.calls[1],false);}},
  {name:'store with a chosen model that K9 does not run',run:'stored',picked:other,start:{account_id,state:'key_saved',generation:1},
    plan:{status:{body:{...initial,generation:1,state:'key_saved'}}},
    expect:r=>{assert.equal(r.connected,false);assert.deepEqual(r.actions,['status']);assert.match(r.message,CHANGED);}},
  {name:'rotate answer of a generation K9 no longer has',run:'stored',start:{account_id,state:'key_saved',generation:9},
    plan:{status:{body:{...initial,generation:10,state:'key_saved'}}},
    expect:r=>{assert.equal(r.connected,false);assert.deepEqual(r.actions,['status']);}},
  {name:'store of a method that needs a model K9 does not know',run:'stored',start:{account_id,state:'key_saved',generation:1},
    plan:{status:{body:{...initial,access_method:'gemini_vault_api',generation:1,state:'key_saved',model:null,effective_model:{id:null,origin:'adapter',listed:null}}}},
    expect:r=>{assert.equal(r.connected,false);assert.deepEqual(r.actions,['status']);assert.match(r.message,NO_MODEL);}},
];
const verifyShape={name:'verify body: expected_model and generation, no model',plan:{verify:{status:409,body:{error:'conflict'}},list:{body:{accounts:[initial]}}},
  expect:r=>{const v=r.calls[0];assert.equal(v.expected_model,model);assert.equal(v.expected_generation,8);assert.equal('model' in v,false);
    assert.match(v.request_id,/^[0-9a-f-]{36}$/);}};
async function suite(src){
  const failed=[];
  for(const c of [verifyShape,...cases]){
    try{c.expect(await trial(src,c));}catch(err){failed.push(c.name+': '+String(err.message || err).split('\n')[0]);}
  }
  return failed;
}
const mutants=[
  ['the wait takes a status of another target',"      if(!sameTarget(answer,target)){await settle(id,host,mine,k9Errors.conflict,true);return;}\n",''],
  ['a list ready without the receipt is taken',"ended?.state==='ready' && (ended.model ?? '')===target.model &&\n    (target.revision===null || ended.revision===target.revision) && onTarget(row,target)","row?.state==='ready'"],
  ['the receipt model is not compared',"(ended.model ?? '')===target.model &&\n    ",''],
  ['a stale model counts as ready',"item.model_stale!==true && ",''],
  ['verify sends no expected_model',"expected_model:target.model,",''],
  ['store verifies without reading the model',"  const now=await k9({action:'status',account_id:id});","  const now={body:{...item,state:'key_saved'}};"],
  ['a chosen model is not compared after store',"(picked && modelOf(fresh)!==picked)",'false'],
  ['a method that needs a model is verified without one',"  if(needsModel(fresh)){","  if(false){"],
];
(async()=>{
  const failed=await suite(original);
  if(failed.length){console.error(failed.join('\n'));console.error('FAIL '+failed.length+' of '+(cases.length+1)+' K3 verify checks');process.exitCode=1;return;}
  let line='PASS K3 verify: '+(cases.length+1)+' checks (refusals final, no second verify, target generation and model, receipt of the same request_id, model read after store)';
  if(process.argv.includes('--mutants')){
    let caught=0;const missed=[];
    for(const [name,from,to] of mutants){
      if(!original.includes(from)){missed.push(name+' (anchor missing)');continue;}
      if((await suite(original.replace(from,to))).length)caught++;else missed.push(name);
    }
    if(missed.length){console.error('mutants not caught: '+missed.join('; '));process.exitCode=1;}
    line+=', mutants caught '+caught+'/'+mutants.length;
  }
  console.log(line);
})().catch(err=>{console.error(err);process.exitCode=1;});
