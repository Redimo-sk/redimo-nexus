// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL(p,import.meta.url));
const {validateLimits,subscriptionView}=await import('data:text/javascript;base64,'+read('../foundation/provider-limits-model.js').toString('base64'));
const fx=()=>JSON.parse(read('../docs/limits/provider-limits-v2.example.json'));
const now=Date.parse('2030-01-15T10:01:00Z');
const group=f=>f.subscriptions[0],member=f=>group(f).members[0],grant=f=>f.services[0].context.resets;
const view=(f,n=now)=>subscriptionView(validateLimits(f),n).views;
const one=f=>view(f).find(v=>v.group);
test('one connection with two agents produces one central card and two distinct usage readings',()=>{
 const f=fx(),v=one(f);assert.equal(view(f).filter(v=>v.group).length,1);assert.equal(v.group.members.length,2);
 assert.deepEqual(v.group.members.map(i=>i.usage[0].value),[24,7]);assert.deepEqual(v.s.windows.map(i=>i.value),[62,77]);
 assert.equal(v.g,undefined);assert.equal(v.s.context.registration_account.label,'orion@example.test');
});
test('registration name or id and identical plan names alone cannot pool quotas',()=>{
 const f=fx();f.subscriptions=[];f.services[1].context.registration_account=f.services[0].context.registration_account;
 f.services[1].context.plan=f.services[0].context.plan;assert(!view(f).some(v=>v.group));assert.equal(view(f).length,6);
});
test('separate subscriptions on one registered account produce separate cards',()=>{
 const f=fx(),g=group(f),original=f.services[3],other=structuredClone(original);other.connection_id='other';other.context.connection_id='other';for(const w of other.windows)w.scope.connection_id='other';f.services.push(other);
 const g2=structuredClone(g);g2.subscription_id='another-plan';g2.summary_from.connection_id='other';
 for(const m of g2.members){m.connection_id='other';for(const u of m.usage)u.connection_id='other';}f.subscriptions.push(g2);
 const groups=view(f).filter(v=>v.group);assert.equal(groups.length,2);assert.notEqual(groups[0].key,groups[1].key);
});
test('two connections sharing one pool show common usage once, never apportion it to agents',()=>{
 const f=fx(),g=group(f),s=f.services[3],b=structuredClone(s);b.connection_id='another';b.context.connection_id='another';for(const w of b.windows)w.scope.connection_id='another';
 const keys=['provider_id','connection_id','service_id','access_mode'],address=x=>Object.fromEntries(keys.map(k=>[k,x[k]]));
 s.windows[0].scope={kind:'shared',pool_id:'org-allowance',evidence_ref:'fixture',members:[address(s),address(b)]};b.windows[0]=structuredClone(s.windows[0]);f.services.push(b);
 Object.assign(g.members[1],address(b),{usage:[]});delete g.summary_windows;const v=one(f);
 assert.deepEqual(v.s.windows.map(w=>w.value),[62]);assert.equal(v.group.members[1].usage.length,0);
 f.services.pop();const left=one(f);assert.equal(left.group.members.length,1);assert.equal(left.group.members[0].m.agent_label,'Atlas');
});
test('expiry removes group proof and independently expires agent readings',()=>{
 const f=fx(),g=group(f);member(f).usage[0].valid_until='2030-01-15T10:02:00Z';
 assert.equal(subscriptionView(validateLimits(f),Date.parse('2030-01-15T10:02:00Z')).views.find(v=>v.group).group.members[0].usage.length,0);
 assert(!view(f,Date.parse(g.valid_until)).some(v=>v.group));
});
test('subscription data never implies a plan field or connection figure is common',()=>{
 const f=fx();delete group(f).summary_from;delete group(f).summary_fields;delete group(f).summary_windows;
 assert.deepEqual(one(f).s.windows,[]);assert.equal(one(f).s.context.plan,undefined);
});
test('explicit zero agent use and reset count are valid',()=>{const f=fx();member(f).usage[0].value=0;assert.equal(one(f).group.members[0].usage[0].value,0);assert.equal(f.services[1].context.resets.available,0);});
for(const [name,mutate] of Object.entries({
 'duplicated entitlement':f=>f.subscriptions.push(group(f)),
 'cross-registration leak':f=>group(f).registration_account.id='foreign',
 'cross-agent amount':f=>member(f).usage[0].agent_id='foreign',
 'cross-connection amount':f=>member(f).usage[0].connection_id='foreign',
 'an API seat in a subscription':f=>member(f).access_mode='api',
 'unproven group':f=>delete group(f).evidence_ref,
 'unbound summary':f=>group(f).summary_from.connection_id='foreign',
 'ambiguous summary':f=>group(f).summary_fields=['arbitrary'],
 'duplicate metric':f=>member(f).usage.push(member(f).usage[0]),
 'duplicate member':f=>group(f).members.push(member(f)),
 'excess grant count':f=>grant(f).available=1,
 'excess available-now count':f=>grant(f).usable_now=3,
 'grant with ambiguous precision':f=>grant(f).entries[0].expires_on='2030-01-23',
 'grant with invalid date':f=>grant(f).entries[0].expires_at='2030-02-31T12:00:00Z',
 'agent data with no validity':f=>delete member(f).usage[0].valid_until,
 'v2 metadata in v1 envelope':f=>f.version=1,
})){test(name,()=>{const f=fx();mutate(f);assert.throws(()=>validateLimits(f));});}

test('a wider organizational pool never becomes the subscription quota',()=>{
 const f=fx(),g=group(f),s=f.services[3],w=s.windows[0];
 const addr=({provider_id,connection_id,service_id,access_mode})=>({provider_id,connection_id,service_id,access_mode});
 w.scope={kind:'shared',pool_id:'wider',evidence_ref:'fixture-org',members:[addr(s),{...addr(s),connection_id:'other-subscription'}]};
 assert.equal(one(f).s.windows.some(x=>x.window_id===w.window_id),false);
 assert.equal(one(f).group.promoted.has(w),false);
});
test('ended plan drops old direct quota and agent usage from a still-current membership',()=>{
 const f=fx(),s=f.services[3],end='2030-01-15T10:01:02Z';s.context.plan.ends_at=end;
 assert.equal(subscriptionView(validateLimits(f),now).next,Date.parse(end));
 const central=view(f,Date.parse(end)).find(x=>x.group);assert.equal(central.s.windows.length,0);
 assert(central.group.members.every(x=>!x.usage.length));assert.equal(central.s.context.plan,undefined);
});
test('a disconnected optional window cannot erase a measured connected service',()=>{
 const f=fx(),s=f.services[0];s.windows.push({window_id:'missing',label:'Optional',status:'unavailable',reason:'not_connected'});
 assert(view(f).some(v=>v.s.connection_id===s.connection_id));
});
