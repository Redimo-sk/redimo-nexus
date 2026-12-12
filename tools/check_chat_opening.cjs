// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md
'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function setup(){
  const file=fs.readFileSync(require('node:path').resolve(__dirname,'../foundation/app.js'),'utf8');
  const queue=new Map();
  const start=file.indexOf('let stateAsked='),end=file.indexOf('function add(parent,',start);
  assert.ok(start>0&&end>start);
  const ctx=vm.createContext({token:'test-only',resumeThread:null,location:{hash:''},route:null,db:null,agentProjection:null,paints:0,
    request(path){return new Promise((ok,fail)=>{const entry={ok,fail},l=queue.get(path)||[];l.push(entry);queue.set(path,l)})}});
  vm.runInContext('function paintMenu(){paints++;}\n'+file.slice(start,end),ctx);
  return {ctx,ready:(i=0)=>queue.get('/agent-readiness')[i],state:(i=0)=>queue.get('/state')[i]};
}
const chat={first:37,item:[{id:37,kind:'chat'}]},list=id=>({agents:[{id,name:'synthetic'}]});
async function gate(candidate,opening,record,hash='',expected=false) {
 const {ctx,state,ready}=setup(candidate);ctx.location.hash=hash;
 let done=false;
 const p=ctx.refreshState({opening}).then(()=>{done=true});state().ok(record);await tick();
 assert.equal(done,expected);
 ready().ok(list('A'));await p;await tick();assert.equal(ctx.agentProjection[0].id,'A');
}
(async()=>{

 await gate(true,true,chat,'',true);
 await gate(true,false,chat);
 await gate(true,true,chat,'#/nexus/organizacia');
 await gate(true,true,{first:37,item:[{id:37,kind:'project'}]});
 {
  const {ctx,state,ready}=setup();const p=ctx.refreshState({opening:true});
  state().ok(chat);await p;ctx.token='other';ready().ok(list('A'));await tick();
  assert.equal(ctx.agentProjection,null);
 }
 {
  const {ctx,state,ready}=setup();const p=ctx.refreshState({opening:true});
  state().ok(chat);await p;ctx.route={l2:'organizacia'};ready().ok(list('A'));await tick();
  assert.equal(ctx.paints,1);assert.equal(ctx.agentProjection[0].id,'A');
 }
 for(const fail of [true,false]){
  const {ctx,state,ready}=setup();const p=ctx.refreshState({opening:true});
  state().ok(chat);await p;const p2=ctx.refreshState();state(1).ok(chat);
  if(fail)ready(1).fail(Error('denied'));else ready(1).ok(list('B'));
  await p2;ready().ok(list('A'));await tick();assert.equal(ctx.agentProjection?.[0]?.id,fail?undefined:'B');
 }
 {
  const {ctx,state,ready}=setup();const p=ctx.refreshState({opening:true});
  state().fail(Error('no state'));ready().ok(list('A'));await assert.rejects(p,/no state/);assert.equal(ctx.db,null);
 }
 console.log('9/9 first chat gate, normal loads, explicit route, non-chat, session switch, late projection, stale success, stale failure and rejected state');
})().catch(err=>{console.error(err.message);process.exitCode=1;});
