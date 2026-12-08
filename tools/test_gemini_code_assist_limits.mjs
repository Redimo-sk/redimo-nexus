// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import test from 'node:test';
import assert from 'node:assert/strict';
import {collectGeminiCodeAssistLimits as collect} from '../foundation/gemini-code-assist-limits.mjs';
const uid=n=>'00000000-0000-0000-0000-'+String(n).padStart(12,'0');
const A=uid(1),B=uid(2),at=Date.parse('2030-01-15T10:00:00Z'),clock=()=>at;
const def={modelId:'gemini-demo-a',tokenType:'REQUESTS',resetTime:'2030-01-15T11:00:00.123456Z'};
function session(c,buckets) {
  const generator={};let calls=0;
  const config={getContentGeneratorConfig:()=>({authType:'oauth-personal'}),getContentGenerator:()=>generator,
    modelConfigService:{getModelDefinition:()=>({tier:'pro'})},
    refreshUserQuota:async()=>{calls++;return {buckets};},
    getQuotaLimit:()=>assert.fail('derived total'),getQuotaRemaining:()=>assert.fail('cached count')};
  const h={connection_id:c,profile_id:uid(c===A?11:12),generation:uid(21),view_id:uid(31),
    method:'gemini_google_account',scope:{kind:'connection',connection_id:c,evidence_ref:'fixture-'+c},config};
  return {h,calls:()=>calls};
}
const run=(s,c=A,resolve=()=>s.h)=>collect(c,resolve,{clock});
const windows=s=>s.services[0].windows;
const scopeId=w=>w.scope.connection_id;
test('raw counts and ratios preserve confirmed zero and provider reset; never infer a total',async()=>{
  const s=session(A,[{...def,remainingAmount:'0',remainingFraction:0}]);
  const w=windows(await run(s));assert.equal(s.calls(),1);
  assert.deepEqual(w.map(x=>[x.unit,x.value]),[['requests',0],['percent',0]]);
  for(const x of w) {
    assert.equal(x.resets_at,'2030-01-15T11:00:00.123Z');assert.equal(x.valid_until,'2030-01-15T10:00:30.000Z');
    assert.equal(x.quantity,'remaining');assert.equal('total' in x,false);assert.equal(x.scope.connection_id,A);
  }
});
test('two model buckets in one display tier remain separate, missing amount or unit is not zero',async()=>{
  const s=session(A,[{...def,remainingFraction:.25},{...def,modelId:'gemini-demo-b',remainingAmount:'7'},
     {modelId:'gemini-demo-c',remainingAmount:'55',remainingFraction:.5}]);
  const w=windows(await run(s));assert.deepEqual(w.map(x=>[x.unit,x.value]),[['percent',25],['requests',7],['percent',50]]);
  assert.equal(new Set(w.map(x=>x.window_id)).size,3);
  assert.ok(w.every(x=>x.label.startsWith('pro ·')));assert.ok(w.every(x=>x.scope.kind==='connection'));
});
test('duplicate unknown and expired buckets give no numeric fallback',async()=>{
  const s=session(A,[{...def,remainingAmount:'1'},def,{...def,modelId:'gemini-demo-b',resetTime:'2030-01-15T10:00:00Z',remainingAmount:'5'},
    {...def,modelId:'gemini-demo-c',remainingAmount:'9999999999999999',remainingFraction:2}]);
  const w=windows(await run(s));assert.deepEqual(w.map(x=>x.status),['unknown','stale','unknown']);
  assert.ok(w.every(x=>!('value' in x)));
});
test('parallel sessions never exchange measurements',async()=>{
  const a=session(A,[{...def,remainingAmount:'0'}]),b=session(B,[{...def,remainingAmount:'8'}]);
  const resolve=c=>c===A?a.h:b.h;
  const [x,y]=await Promise.all([run(a,A,resolve),run(b,B,resolve)]);
  assert.deepEqual([x,y].map(s=>[scopeId(windows(s)[0]),windows(s)[0].value]),[[A,0],[B,8]]);
});
test('rebind, generator swap, logout or change of authorized view discards pending sample',async()=>{
  for(const change of [h=>{h.generation=uid(22)},h=>{h.view_id=uid(32)},h=>{h.profile_id=uid(13)},
                     h=>{h.config.getContentGenerator=()=>({})},h=>{h.method='gemini_vault_api'},h=>{h.scope=null}]) {
    const s=session(A,[]); s.h.config.refreshUserQuota=async()=>{change(s.h);return {buckets:[{...def,remainingAmount:'7'}]}};
    assert.deepEqual((await run(s)).services,[]);
  }
});
test('API key, Vertex, another connection, and missing generation cause no read',async()=>{
  for (const change of [h=>h.config.getContentGeneratorConfig=()=>({authType:'gemini-api-key'}),
    h=>h.config.getContentGeneratorConfig=()=>({authType:'vertex-ai'}),h=>h.connection_id=B,
    h=>h.generation=null,h=>h.method='gemini_vault_api']) {
    const s=session(A,[]);change(s.h);assert.deepEqual((await run(s)).services,[]);assert.equal(s.calls(),0);
  }
});
test('shared scope needs explicit membership evidence and never creates another connection row',async()=>{
  const s=session(A,[{...def,remainingAmount:'0'}]);
  const m=c=>({provider_id:'gemini',connection_id:c,service_id:'gemini-code-assist',access_mode:'subscription'});
  const p={kind:'shared',pool_id:'fixture-pool',evidence_ref:'fixture-members',members:[m(B),m(A)]};
  for(const scope of [null,{...p,members:[m(B)]},{...p,members:[m(A),m(A)]},{...p,evidence_ref:''}]) {
    s.h.scope=scope;assert.equal(windows(await run(s))[0].reason,'ambiguous_profile');
  }
  assert.equal(s.calls(),0);s.h.scope=p;
  const result=await run(s);assert.equal(result.services.length,1);assert.deepEqual(windows(result)[0].scope.members,[m(A),m(B)]);
});
test('missing source, timeout policy, invalid timestamp or no buckets never manufactures a reset or amount',async()=>{
  const s=session(A,[]);assert.equal(windows(await run(s))[0].reason,'not_reported');
  s.h.config.refreshUserQuota=async()=>undefined;assert.equal(windows(await run(s))[0].reason,'source_unavailable');
  s.h.config.refreshUserQuota=async()=>({buckets:[{...def,remainingAmount:'4',resetTime:'2030-02-31T12:00:00Z'}]});
  assert.equal(windows(await run(s))[0].status,'unknown');
  s.h.config.refreshUserQuota=async()=>({buckets:[{...def,remainingAmount:'0',remainingFraction:.5}]});
  assert.equal(windows(await run(s))[0].status,'unknown');
  s.h.config.refreshUserQuota=async()=>({buckets:[{...def,remainingAmount:'4'}]});let n=0;
  assert.equal(windows(await collect(A,()=>s.h,{clock:()=>at+30000*n++}))[0].status,'stale');
});
