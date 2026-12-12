// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../'+p,import.meta.url));
const {validateLimits,displayWindow,billingView,subscriptionPrice,signedInAgents,dateEnd,planObservation}=await import('data:text/javascript;base64,'+read('foundation/provider-limits-model.js').toString('base64'));
const fx=()=>JSON.parse(read('docs/limits/provider-limits-v3.example.json'));
const s0=f=>f.services[0],w0=f=>s0(f).windows[0];
function only(f,status){const w=w0(f);delete w.quantity;delete w.unit;delete w.value;delete w.resets_at;w.status=status;return w;}
function grant(f){const s=s0(f),w=w0(f);return (s.context={measured_at:w.measured_at,valid_until:w.valid_until,evidence_ref:'fixture',connection_id:s.connection_id,resets:{}}).resets;}
test('13 catalog IDs covered by distinct synthetic provider examples, including status-only services',()=>{
 const f=fx(),ids=Object.keys(JSON.parse(read('foundation/provider-bootstrap.json')).providers).sort();
 assert.deepEqual([...new Set(f.services.map(s=>s.provider_id))].sort(),ids);assert.equal(validateLimits(f),f);
 assert(f.services.some(s=>s.windows.every(w=>w.status==='unavailable')));
});
test('organization spending over 100 retains precise quantity with one documented authorized connection',()=>{const f=fx(),s=f.services.find(s=>s.provider_id==='mistral');assert.equal(validateLimits(f),f);assert.equal(s.windows[0].value,103.4);
 const v=structuredClone(f);v.version=2;assert.throws(()=>validateLimits(v));});
test('capacity has no observed consumption; retry is separately timed and expires at equality',()=>{let f=fx(),w=only(f,'capacity');Object.assign(w,{unit:'requests',value:100,precision:'approximate'});validateLimits(f);w.quantity='used';assert.throws(()=>validateLimits(f));
 f=fx();w=only(f,'retry_only');w.retry_at='2030-01-15T10:02:00Z';validateLimits(f);assert.equal(displayWindow(w,Date.parse(w.retry_at)).status,'stale');w.resets_at=w.retry_at;assert.throws(()=>validateLimits(f));});
test('an absent reset list, an empty list and an observed zero are independent',()=>{const f=fx(),r=grant(f);r.entries=[];validateLimits(f);assert.equal(r.available,undefined);r.available=2;validateLimits(f);delete r.entries;r.available=0;validateLimits(f);});
test('grant timestamp, kind and source state survive without assuming count',()=>{const f=fx(),r=grant(f);r.entries=[{id:'one',label:'One',type_label:'weekly',state_label:'eligible',granted_at:'2030-01-01T10:00:00Z',expires_on:'2030-02-01'}];validateLimits(f);assert.equal(r.available,undefined);r.entries[0].granted_at='2040-01-01T10:00:00Z';assert.throws(()=>validateLimits(f));});
for(const [name,mutate] of Object.entries({
 'remaining percent over 100':f=>Object.assign(w0(f),{value:101,quantity:'remaining'}),
 'future window start':f=>w0(f).starts_at='2031-02-01T10:00:00Z',
 'unbound organization':f=>f.services.find(s=>s.provider_id==='mistral').windows[0].scope.members[0].connection_id='foreign',
 'organization without members':f=>f.services.find(s=>s.provider_id==='mistral').windows[0].scope.members=[],
 'unknown precision':f=>w0(f).precision='inferred',
 'retry with money':f=>{const w=only(f,'retry_only');Object.assign(w,{value:0,retry_at:'2030-01-15T11:00:00Z'});},
 'capacity with quantity':f=>{const w=only(f,'capacity');Object.assign(w,{value:0,unit:'requests',quantity:'remaining'});},
 'empty grant list without new schema':f=>{f.services=[s0(f)];f.version=2;grant(f).entries=[];}
}))test(name,()=>{const f=fx();mutate(f);assert.throws(()=>validateLimits(f));});

const billed=(state,at,charge)=>{
 const facts=[];for(const [id,value] of [['status',state],['next_charge',at],['charge_status',charge]])
 if(value!==undefined)facts.push({id:'nexus.billing.'+id,label:'Fixture',value});
 return {measured_at:'2030-01-15T10:00:00Z',valid_until:'2030-03-01T10:00:00Z',facts};};
const billingNow=Date.parse('2030-01-15T10:01:00Z');
for(const [name,state,at,charge,expected] of [
 ['explicit absence','none',undefined,undefined,'none'],['active with no date','active',undefined,undefined,'active_unknown'],
 ['scheduled calendar day','active','2030-02-01',undefined,'scheduled'],['scheduled anchored instant','active','2030-02-01T15:40:00-05:00',undefined,'scheduled'],
 ['no next debit although membership continues','active',undefined,'not_scheduled','not_scheduled'],['missing status',undefined,'2030-02-01',undefined,'unknown'],
 ['charge contradicts absence','none','2030-02-01',undefined,'unknown'],['expired known charge','active','2030-01-14T11:00:00Z',undefined,'active_unknown'],
 ['two conflicting observations','active','2030-02-01','not_scheduled','unknown'],['invalid date','active','2030-02-31',undefined,'unknown'],
 ['unknown timezone','active','2030-01-30T12:15:00',undefined,'unknown']]){
 test('billing: '+name,()=>assert.equal(billingView(billed(state,at,charge),billingNow).kind,expected));}
test('plan renewal, mode and quota reset cannot prove a debit; expired evidence cannot prove absence',()=>{
 const c=billed(undefined);c.plan={renews_at:'2030-01-30'};assert.equal(billingView(c,billingNow).kind,'unknown');
 assert.equal(billingView(billed('none'),Date.parse('2030-05-01T10:00:00Z')).kind,'unknown');});

test('date-only charge does not survive the named local calendar day',()=>{
 const c=billed('active','2030-02-01');
 assert.equal(billingView(c,new Date('2030-02-01T23:59:59').getTime()).kind,'scheduled');
 assert.equal(billingView(c,new Date('2030-02-02T00:00:00').getTime()).kind,'active_unknown');
});

test('price has its own currency, cadence and source lifetime',()=>{
 const c=s0(fx()).context;
 assert.deepEqual(subscriptionPrice(c,billingNow),{amount:18.5,currency:'EUR',period:'P1M'});
 const price=c.facts.find(f=>f.id==='nexus.billing.price');
 const period=c.facts.find(f=>f.id==='nexus.billing.period');
 for(const unit of ['credits','usd','tokens','XYZ',undefined]){
   price.unit=unit;assert.equal(subscriptionPrice(c,billingNow),null);
   assert.equal(billingView(c,billingNow).kind,'scheduled');
 }
 price.unit='EUR';period.value='unknown';price.value=0;
 assert.deepEqual(subscriptionPrice(c,billingNow),{amount:0,currency:'EUR',period:null});
 assert.equal(subscriptionPrice(c,Date.parse(c.valid_until)),null);
 c.facts.find(f=>f.id==='nexus.billing.status').value='none';
 assert.equal(subscriptionPrice(c,billingNow),null);
});
test('sign-in requires fresh proof for the complete connected address and generation',()=>{
 const s=s0(fx()),{provider_id,connection_id,service_id,access_mode,generation}=s;
 const r={provider_id,connection_id,service_id,access_mode,generation,agent_id:'a',agent_label:'Iris',
   measured_at:s.context.measured_at,valid_until:s.context.valid_until};
 const view=(mod={},service=s)=>signedInAgents([service],[{...r,...mod}],billingNow).names;
 assert.deepEqual(view(),['Iris']);
 for(const mod of [{provider_id:'other'},{connection_id:'other'},{service_id:'other'},{access_mode:'api'},
    {generation:4},{generation:undefined},{measured_at:'2029-02-29T00:00:00Z'},{agent_label:'hidden@example.test'},
    {valid_until:r.measured_at},{measured_at:r.valid_until}])assert.deepEqual(view(mod),[]);
 assert.deepEqual(view({},{...s,connection_state:'disconnected'}),[]);
 assert.deepEqual(signedInAgents([s],[r,r],Date.parse(r.valid_until)).names,[]);
 assert.deepEqual(signedInAgents([s],[null,r,r],billingNow).names,['Iris']);
});
test('date-only expiry cuts off the former plan on the next local day',()=>{
 const s=s0(fx());s.context.plan.ends_at='2030-01-15';
 const edge=dateEnd('2030-01-15');
 assert.equal(edge,new Date('2030-01-16T00:00:00').getTime());
 assert.equal(planObservation(s,s.windows[0],edge-1),true);
 assert.equal(planObservation(s,s.windows[0],edge),false);
});
