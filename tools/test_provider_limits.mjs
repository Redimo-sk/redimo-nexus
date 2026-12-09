// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const esModule=p=>import('data:text/javascript;base64,'+readFileSync(new URL(p,import.meta.url)).toString('base64'));
const {validateLimits,displayWindow,serviceKey}=await esModule('../foundation/provider-limits-model.js');
const {messages}=await esModule('../foundation/provider-limits-messages.js');
const read=p=>JSON.parse(readFileSync(new URL(p,import.meta.url)));
const fixture=()=>read('../docs/limits/provider-limits-v1.example.json');
const stamp=Date.parse('2030-01-15T10:01:00Z');
const win=f=>f.services[0].windows[0];
function rejects(name,fn){test(name,()=>{const f=fixture();fn(f,win(f));assert.throws(()=>validateLimits(f));});}
test('example validates and yields four unambiguous addresses',()=>{
  const f=validateLimits(fixture());assert.equal(new Set(f.services.map(serviceKey)).size,4);
  assert.equal(win(f).value,42);assert.equal(f.services[1].windows[0].value,11);
  assert.equal(f.services[0].windows[1].value,0); assert.equal(f.services[1].windows[1].status,'unknown');
});
test('all catalog providers and an unknown future service use the same format',()=>{
  const keys=Object.keys(read('../foundation/provider-bootstrap.json').providers);assert.equal(keys.length,13);
  const x=fixture().services[0];
  const services=[...keys,'new-provider'].map(provider_id=>({...x,provider_id}));
  assert.equal(validateLimits({version:1,services}).services.length,14);
});
test('expiry is exclusive and uses the earliest documented deadline',()=>{
  const f=fixture(),w=win(f);w.resets_at='2030-01-15T10:02:00Z';
  const reset=Date.parse(w.resets_at);
  assert.equal(displayWindow(w,reset-1).status,'measured');assert.deepEqual(displayWindow(w,reset),{status:'stale'});
  delete w.resets_at;assert.equal(displayWindow(w,Date.parse(w.valid_until)).status,'stale');
  assert.equal(displayWindow(w,Date.parse(w.measured_at)-1).status,'unknown');
});
test('statement without numbers and scope-bound native exhaustion can both expire',()=>{
  for(const status of ['non_numeric','exhausted']){const f=fixture(),w=win(f);
    Object.assign(w,{status}); for(const k of ['quantity','value','unit'])delete w[k];
    validateLimits(f);assert.equal(displayWindow(w,stamp).status,status);assert.equal(displayWindow(w,Infinity).status,'unknown');
    assert.equal(displayWindow(w,Date.parse(w.valid_until)).status,'stale');}
});
test('different services and modes remain distinct even with identical labels',()=>{
  const f=fixture(),a=f.services[0],b=structuredClone(a);b.access_mode='api';f.services.push(b);
  validateLimits(f);assert.notEqual(serviceKey(a),serviceKey(b));a.connection_label='renamed';assert.notEqual(serviceKey(a),serviceKey(b));
});
const member=s=>Object.fromEntries(['provider_id','connection_id','service_id','access_mode'].map(k=>[k,s[k]]));
function shared(f){const [a,b]=f.services, scope={kind:'shared',pool_id:'demo-pool',evidence_ref:'demo-scope',members:[member(a),member(b)]};
  a.windows[0].scope=scope;b.windows[0]=structuredClone(a.windows[0]);return scope;}
test('verified shared pool with explicitly named members including cross-service',()=>{
 const f=fixture();f.services[1].provider_id='grokbot';shared(f);validateLimits(f);
});
test('catalog language keys identical to packaged offline strings',()=>{
 for(const [lang,entries] of Object.entries(messages)){const c=read('../console/i18n/'+lang+'.json');for(const [k,v] of Object.entries(entries))assert.equal(c['limits.v1.'+k]??c['limits.compact.'+k],v);}
});
for(const [name,fn] of Object.entries({
 'version':f=>f.version=3,'ambiguous service':f=>f.services.push(f.services[0]),
 'duplicate window':f=>f.services[0].windows.push(win(f)),'unexpected property':(f,w)=>w.extra=true,
 'missing validity':(f,w)=>delete w.valid_until,'missing timezone':(f,w)=>w.measured_at='2030-01-15T10:00:00',
 'impossible date':(f,w)=>w.measured_at='2029-02-29T10:00:00Z','out of sequence reset':(f,w)=>w.resets_at=w.measured_at,
 'mismatched connection':(f,w)=>w.scope.connection_id='demo-b','unproven scope':(f,w)=>delete w.scope.evidence_ref,
 'shared without member':f=>shared(f).members[0].connection_id='missing','shared duplicates':f=>{const s=shared(f);s.members[1]=s.members[0];},
 'inconsistent shared measurements':f=>{shared(f);win(f).value=0;},'inconsistent membership':f=>{shared(f);f.services[1].windows[0].scope.members.push(member(f.services[2]));},
 'guessed quantity':(f,w)=>delete w.quantity,'misleading percent':(f,w)=>w.value=101,'null':(f,w)=>w.value=null,'string zero':(f,w)=>w.value='0',
 'negative':(f,w)=>w.value=-1,'nonfinite':(f,w)=>w.value=Infinity,'empty windows':f=>f.services[0].windows=[],
 'stale with number':(f,w)=>w.status='stale','unknown with value':f=>f.services[1].windows[1].value=0,
 'total less than value':(f,w)=>{w.unit='requests';w.total=1;},'percent with total':(f,w)=>w.total=100,
 'unsafe numeric range':(f,w)=>{w.unit='tokens';w.value=Number.MAX_SAFE_INTEGER+1;},
}))rejects(name,fn);
