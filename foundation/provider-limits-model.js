// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

const own = (o,k) => Object.hasOwn(o,k);
const idPattern = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const modes = ['subscription','api','other'];
const statesWithoutValues = ['unknown','stale','unavailable'];
const reasons = ['ambiguous_profile','not_reported','source_unavailable','expired','not_connected'];
const address = ['provider_id','connection_id','service_id','access_mode'];
const timePattern = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,3})?(?:Z|([+-])(\d{2}):(\d{2}))$/;

export const serviceKey = s => JSON.stringify(address.map(k=>s[k]));
const demand = ok => { if (!ok) throw new TypeError('Invalid provider limits snapshot'); };
function fields(obj, required, optional=[]) {
  demand(obj && typeof obj === 'object' && !Array.isArray(obj));
  demand(required.every(k=>own(obj,k)) && Object.keys(obj).every(k=>required.includes(k)||optional.includes(k)));
}
const id = x => demand(typeof x==='string' && idPattern.test(x) && !/\s/.test(x));
const label = x => demand(typeof x==='string' && x.trim() && Array.from(x).length<=128);
const amount = x => demand(Number.isFinite(x) && x>=0 && x<=Number.MAX_SAFE_INTEGER);
function time(s) {
  const m=typeof s==='string' && timePattern.exec(s);
  demand(m && m[0]===s);
  const [year,month,day,hour,min,sec]=m.slice(1,7).map(Number);
  const leap=year%4===0 && (year%100!==0 || year%400===0);
  demand(month>=1 && month<=12 && day>=1 && day<=[31,leap?29:28,31,30,31,30,31,31,30,31,30,31][month-1]);
  demand(hour<=23 && min<=59 && sec<=59 && (!m[7] || (+m[8]<=23 && +m[9]<=59)));
  const ms=Date.parse(s); demand(Number.isFinite(ms)); return ms;
}
function identity(s) {
  id(s.provider_id); id(s.connection_id); id(s.service_id); demand(modes.includes(s.access_mode));
}
function scopeOf(scope, service, pools,version) {
  if(scope?.kind==='connection') {
    fields(scope,['kind','connection_id','evidence_ref']); id(scope.evidence_ref);
    demand(scope.connection_id===service.connection_id);
  } else {
    fields(scope,['kind','pool_id','evidence_ref','members']);
    demand(scope.kind==='shared'||(version===3&&scope.kind==='organization')); id(scope.pool_id); id(scope.evidence_ref);
    demand(Array.isArray(scope.members) && scope.members.length>=(scope.kind==='organization'?1:2));
    const members=scope.members.map(m=>{fields(m,address); identity(m); return serviceKey(m);}).sort();
    demand(new Set(members).size===members.length && members.includes(serviceKey(service)));
    const signature=JSON.stringify([scope.kind,members]);
    demand(!pools.has(scope.pool_id) || pools.get(scope.pool_id)===signature);
    pools.set(scope.pool_id,signature);
  }
}
function windowOf(w, service, pools, samples, version) {
  const base=['window_id','label','status'];
  id(w?.window_id); label(w.label);
  if(statesWithoutValues.includes(w.status)) {
    fields(w,base,['reason','measured_at']);
    if(own(w,'reason')) demand(reasons.includes(w.reason));
    if(own(w,'measured_at')) time(w.measured_at);
    return;
  }
  demand((['measured','exhausted','non_numeric'].includes(w.status) || (version>=2 && w.status==='reset_only') || (version===3&&['capacity','retry_only'].includes(w.status))));
  const req=[...base,'scope','measured_at','valid_until'];
  const opt=w.status==='reset_only'?[]:['resets_at'];
  if(w.status==='reset_only')req.push('resets_at');
  if(version===3){
    if(w.status==='capacity'){req.push('value','unit');amount(w.value);id(w.unit);}
    if(w.status==='retry_only'){req.push('retry_at');opt.length=0;demand(time(w.retry_at)>time(w.measured_at));}
    if(['measured','capacity'].includes(w.status)){opt.push('precision','starts_at');if(own(w,'precision'))demand(['exact','approximate'].includes(w.precision));if(own(w,'starts_at'))demand(time(w.starts_at)<=time(w.measured_at));}
  }
  if(version>=2){opt.push('group_label');if(own(w,'group_label'))label(w.group_label);}
  if(w.status==='measured') {
    req.push('unit','value','quantity'); opt.push('total');
    id(w.unit); amount(w.value); demand(['remaining','used'].includes(w.quantity));
    if(w.unit==='percent') demand((w.value<=100 || (version===3 && w.quantity==='used')) && !own(w,'total'));
    if(own(w,'total')) { amount(w.total); demand(w.value<=w.total||(version===3&&w.quantity==='used')); }
  }
  fields(w,req,opt); scopeOf(w.scope,service,pools,version);
  const measured=time(w.measured_at);
  demand(time(w.valid_until)>measured);
  if(own(w,'resets_at')) demand(time(w.resets_at)>measured);
  if(w.scope.kind!=='connection') {
    const key=JSON.stringify([w.scope.pool_id,w.window_id,measured]);
    const value=JSON.stringify([w.status,w.quantity,w.unit,w.value,w.total,w.resets_at && time(w.resets_at),w.retry_at,w.precision,w.starts_at]);
    demand(!samples.has(key)||samples.get(key)===value); samples.set(key,value);
  }
}


function dated(value) {
  if(typeof value==='string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) time(value+'T00:00:00Z');
  else time(value);
}
const count=n=>demand(Number.isSafeInteger(n) && n>=0);
function contextOf(c,s,version) {
  fields(c,['connection_id','evidence_ref','measured_at','valid_until'],['plan','resets','state','source_label','facts','registration_account']);
  if(own(c,'registration_account'))account(c.registration_account);
  demand(c.connection_id===s.connection_id);id(c.evidence_ref);const at=time(c.measured_at);demand(time(c.valid_until)>at);
  if(own(c,'source_label'))label(c.source_label);
  if(own(c,'state'))demand(['ok','near_limit','exhausted','reauthorize','limited'].includes(c.state));
  if(own(c,'plan')){
    const p=c.plan;fields(p,[],['name','renews_at','ends_at','started_at','changed_at','previous_name']);demand(Object.keys(p).length);
    for(const k of ['name','previous_name'])if(own(p,k))label(p[k]);
    for(const k of ['renews_at','ends_at','started_at','changed_at'])if(own(p,k))dated(p[k]);
    if(own(p,'previous_name'))demand(own(p,'name') && own(p,'changed_at'));
  }
  if(own(c,'resets')){
    const r=c.resets;fields(r,[],['available','usable_now','entries']);
    demand(own(r,'available') || own(r,'entries'));
    if(own(r,'available'))count(r.available);
    if(own(r,'usable_now')){count(r.usable_now);if(own(r,'available'))demand(r.usable_now<=r.available);}
    if(own(r,'entries')){
      demand(Array.isArray(r.entries) && (version===3||r.entries.length>0));
      let sum=0;const ids=new Set();
      for(const e of r.entries){
        fields(e,['id','label'],['count','expires_at','expires_on','usable_now','clears',...(version===3?['granted_at','type_label','state_label']:[])]);id(e.id);label(e.label);demand(!ids.has(e.id));ids.add(e.id);
        if(own(e,'count')){count(e.count);sum+=e.count;}
        if(version===3){for(const k of ['type_label','state_label'])if(own(e,k))label(e[k]);if(own(e,'granted_at'))demand(time(e.granted_at)<=at);}
        if(own(e,'expires_at')){time(e.expires_at);demand(!own(e,'expires_on'));}
        if(own(e,'expires_on')){demand(/^\d{4}-\d{2}-\d{2}$/.test(e.expires_on));dated(e.expires_on);}
        if(own(e,'usable_now'))demand(typeof e.usable_now==='boolean');
        if(own(e,'clears')){demand(Array.isArray(e.clears) && e.clears.length>0);e.clears.forEach(label);}
      }
      if(version!==3&&own(r,'available'))demand(sum<=r.available);
    }
  }
  if(own(c,'facts')){
    demand(Array.isArray(c.facts) && c.facts.length>0); const ids=new Set();
    for(const fact of c.facts){fields(fact,['id','label','value'],['unit','secondary']);id(fact.id);label(fact.label);
      demand(!ids.has(fact.id));ids.add(fact.id);
      if(typeof fact.value==='string')label(fact.value);else if(typeof fact.value!=='boolean')amount(fact.value);
      if(own(fact,'unit')){demand(typeof fact.value==='number');id(fact.unit);}
      if(own(fact,'secondary'))demand(typeof fact.secondary==='boolean');}
  }
}


function account(a){fields(a,['id','label']);id(a.id);label(a.label);}
const sharedFields=['plan','resets','state','facts','source_label'];
function validateSubscriptions(groups,services) {
  demand(Array.isArray(groups));const index=new Map(services.map(s=>[serviceKey(s),s])),groupKeys=new Set(),claims=new Map();
  for(const g of groups){
    fields(g,['issuer_id','subscription_id','registration_account','label','evidence_ref','measured_at','valid_until','members'],['summary_from','summary_fields','summary_windows']);
    id(g.issuer_id);id(g.subscription_id);account(g.registration_account);label(g.label);id(g.evidence_ref);demand(time(g.valid_until)>time(g.measured_at));
    const key=JSON.stringify([g.issuer_id,g.registration_account.id,g.subscription_id]);demand(!groupKeys.has(key));groupKeys.add(key);
    demand(Array.isArray(g.members) && g.members.length>0);const agents=new Set(),addresses=new Set();
    for(const m of g.members){
      fields(m,[...address,'agent_id','agent_label'],['usage']);identity(m);demand(m.access_mode==='subscription');id(m.agent_id);label(m.agent_label);
      const addr=serviceKey(m),s=index.get(addr);demand(!s?.context?.registration_account||s.context.registration_account.id===g.registration_account.id);
      demand(!claims.has(addr)||claims.get(addr)===key);claims.set(addr,key);addresses.add(addr);
      const member=JSON.stringify([addr,m.agent_id]);demand(!agents.has(member));agents.add(member);
      if(own(m,'usage')){demand(Array.isArray(m.usage));const ids=new Set();
        for(const u of m.usage){fields(u,['metric_id','label','value','unit','agent_id','connection_id','evidence_ref','measured_at','valid_until']);
          id(u.metric_id);label(u.label);amount(u.value);id(u.unit);id(u.evidence_ref);demand(u.agent_id===m.agent_id&&u.connection_id===m.connection_id);
          demand(time(u.valid_until)>time(u.measured_at));if(u.unit==='percent')demand(u.value<=100);demand(!ids.has(u.metric_id));ids.add(u.metric_id);}
      }
    }
    if(own(g,'summary_from')||own(g,'summary_fields')||own(g,'summary_windows')){
      fields(g.summary_from,address);identity(g.summary_from);demand(addresses.has(serviceKey(g.summary_from)));
      demand(own(g,'summary_fields')||own(g,'summary_windows'));
      if(own(g,'summary_windows')){demand(Array.isArray(g.summary_windows)&&g.summary_windows.length>0&&new Set(g.summary_windows).size===g.summary_windows.length);g.summary_windows.forEach(id);}
      if(own(g,'summary_fields'))demand(Array.isArray(g.summary_fields)&&g.summary_fields.length>0&&new Set(g.summary_fields).size===g.summary_fields.length&&g.summary_fields.every(k=>sharedFields.includes(k)));
    }
  }
}

const connected=s=>s && (s.connection_state?s.connection_state==='connected':!s.windows.every(w=>w.reason==='not_connected'));
// Preserve the precision of date-only observations through their local display day.
export function dateEnd(at) {
  if (!at) return Infinity;
  if (at.length !== 10) return Date.parse(at);
  const edge = new Date(at + 'T00:00:00');
  edge.setDate(edge.getDate() + 1);
  return edge.getTime();
}
const planEnd = s => dateEnd(s?.context?.plan?.ends_at);
export function planObservation(s,o,now) {const end=planEnd(s);return now<end||Date.parse(o.measured_at)>=end;}
const current=(o,now)=>o && Number.isFinite(now)&&Date.parse(o.measured_at)<=now&&now<Date.parse(o.valid_until);
export function subscriptionView(snapshot,now) {
  const services=snapshot?.services||[], index=new Map(services.map(s=>[serviceKey(s),s])), byAddress=new Map(), rendered=new Set(), views=[];
  let next=Infinity;
  for(const g of snapshot?.subscriptions||[]){
    if(!current(g,now))continue;
    next=Math.min(next,Date.parse(g.valid_until));const ms=g.members.filter(m=>connected(index.get(serviceKey(m))));
    if(!ms.length)continue;
    const cohort=new Set(g.members.map(serviceKey)),addresses=[...new Set(ms.map(serviceKey))],sg=addresses.map(k=>index.get(k)),common=new Map();
    const prefix=JSON.stringify(['subscription',g.issuer_id,g.registration_account.id,g.subscription_id]);
    const primary=g.summary_from && sg.find(s=>serviceKey(s)===serviceKey(g.summary_from));
    for(const s of sg)if(planEnd(s)>now)next=Math.min(next,planEnd(s));
    const ctx={connection_id:g.subscription_id,evidence_ref:g.evidence_ref,measured_at:g.measured_at,valid_until:g.valid_until,registration_account:g.registration_account};
    if(current(primary?.context,now)){
      next=Math.min(next,Date.parse(primary.context.valid_until));
      if(now<planEnd(primary))for(const k of g.summary_fields||[])if(own(primary.context,k))ctx[k]=primary.context[k];
    }
    const promoted=new Set();
    for(const s of sg)for(const w of s.windows){
      if(w.scope?.kind!=='shared'||w.scope.members.length!==cohort.size||!w.scope.members.every(m=>cohort.has(serviceKey(m)))||!planObservation(s,w,now))continue;
      promoted.add(w);
      const k=JSON.stringify([w.scope.pool_id,w.window_id]);const old=common.get(k);
      if(!old||Date.parse(w.measured_at)>Date.parse(old.measured_at))common.set(k,w);
    }
    if(primary)for(const w of primary.windows){if(g.summary_windows?.includes(w.window_id)&&w.scope?.kind==='connection'&&planObservation(primary,w,now)){common.set(JSON.stringify(['direct',serviceKey(primary),w.window_id]),w);promoted.add(w);}}
    const members=ms.map(m=>{const s=index.get(serviceKey(m));const usage=(m.usage||[]).filter(u=>current(u,now)&&planObservation(s,u,now));
      for(const u of usage)next=Math.min(next,Date.parse(u.valid_until));return {m,s,usage};});
    const group={key:prefix,g,members,common,promoted,services:sg};
    const svc={provider_id:g.issuer_id,connection_id:g.subscription_id,service_id:'subscription',service_label:g.issuer_id,
      access_mode:'subscription',connection_label:g.label,windows:[...common.values()],context:ctx};
    for(const k of addresses)byAddress.set(k,{s:svc,group,key:prefix});
  }
  for(const s of services){if(!connected(s))continue;const k=serviceKey(s),view=byAddress.get(k);
    if(!view){views.push({s,key:k});continue;}if(!rendered.has(view.key)){rendered.add(view.key);views.push(view);}}
  return {views,next};
}

// The producer supplies a complete snapshot of an already authorized view.
export function validateLimits(snapshot) {
  fields(snapshot,['version','services'],snapshot?.version>=2?['subscriptions']:[]);
  demand([1,2,3].includes(snapshot.version) && Array.isArray(snapshot.services));
  const keys=new Set(), pools=new Map(), samples=new Map();
  for(const s of snapshot.services) {
    const v=snapshot.version;
    fields(s,[...address,'service_label','connection_label','windows',...(v>=2?['connection_state']:[])],
      [...(v>=2?['context']:[]),...(v>=3?['generation']:[])]);
    if(own(s,'generation'))demand(Number.isSafeInteger(s.generation)&&s.generation>0);
    if(v>=2){demand(['connected','disconnected','unknown'].includes(s.connection_state));if(own(s,'context'))contextOf(s.context,s,v);}
    identity(s); label(s.service_label); label(s.connection_label);
    const key=serviceKey(s); demand(!keys.has(key)); keys.add(key);
    demand(Array.isArray(s.windows) && (v>=2 || s.windows.length>0));
    const windows=new Set();
    for(const w of s.windows) {
      windowOf(w,s,pools,samples,v); demand(!windows.has(w.window_id)); windows.add(w.window_id);
    }
  }
  if(own(snapshot,'subscriptions'))validateSubscriptions(snapshot.subscriptions,snapshot.services);
  return snapshot;
}
export function displayWindow(w, now=Date.now()) {
  if(statesWithoutValues.includes(w.status)) return {status:w.status};
  const until=Math.min(Date.parse(w.valid_until),w.resets_at?Date.parse(w.resets_at):Infinity,w.retry_at?Date.parse(w.retry_at):Infinity);
  if(!Number.isFinite(now) || Date.parse(w.measured_at)>now) return {status:'unknown'};
  if(now>=until) return {status:'stale'};
  return {status:w.status,until};
}

// Reserved v2/v3 facts keep billing backwards compatible with shipped schemas.
// Only an authorized, current positive assertion may determine a charge or no subscription.
const billingIds=new Set(['nexus.billing.status','nexus.billing.next_charge','nexus.billing.charge_status']);
const priceId = 'nexus.billing.price';
const periodId = 'nexus.billing.period';
const periods = new Set(['P1W', 'P1M', 'P3M', 'P6M', 'P1Y']);
const currencies = new Set(Intl.supportedValuesOf?.('currency') || []);
export const isBillingFact = f => billingIds.has(f.id) || f.id === priceId || f.id === periodId;

export function subscriptionPrice(context, now) {
  if (!current(context, now)) return null;
  const facts = context.facts || [];
  const status = facts.find(f => f.id === 'nexus.billing.status');
  if (status?.value !== 'active') return null;
  const price = facts.find(f => f.id === priceId);
  const period = facts.find(f => f.id === periodId)?.value;
  if (!price || !Number.isFinite(price.value) || price.value < 0 || !currencies.has(price.unit)) return null;
  return {amount: price.value, currency: price.unit, period: periods.has(period) ? period : null};
}

// Only a current, authenticated selection can name a signed-in agent.
// Membership in a subscription alone is insufficient.
export function signedInAgents(services, records, now) {
  const selected = new Map(services.map(service => [serviceKey(service), service]));
  const names = new Map(), schedules = [];
  let next = Infinity;
  for (const row of Array.isArray(records) ? records : []) {
    if (!row || typeof row !== 'object') continue;
    const service = selected.get(serviceKey(row));
    if (!service || !connected(service) || !Number.isSafeInteger(service.generation) || service.generation !== row.generation) continue;
    if (typeof row.agent_id !== 'string' || !idPattern.test(row.agent_id)) continue;
    if (typeof row.agent_label !== 'string' || !row.agent_label.trim() || row.agent_label.length > 128) continue;
    if (row.agent_label.includes('@')) continue;
    try {
      if (!(time(row.measured_at) <= now && now < time(row.valid_until))) continue;
    } catch { continue; }
    next = Math.min(next, Date.parse(row.valid_until));
    names.set(row.agent_id, row.agent_label);
    if (services.length !== 1 || service.access_mode !== 'subscription' || !row.calendar) continue;
    const {renews_at, amount, currency, period} = row.calendar;
    if (typeof renews_at !== 'string' || renews_at.length !== 10) continue;
    try { dated(renews_at); } catch { continue; }
    if (dateEnd(renews_at) <= now || planEnd(service) <= now) continue;
    const price = Number.isFinite(amount) && amount >= 0 && currencies.has(currency)
      ? {amount, currency, period: periods.has(period) ? period : null} : null;
    schedules.push({renews_at, price});
  }
  const calendar = schedules.length === 1 && names.size === 1 ? schedules[0] : null;
  if (calendar) next = Math.min(next, dateEnd(calendar.renews_at));
  return {names: [...names.values()], next, calendar};
}
export function billingView(context,now=Date.now()){
  const unknown={kind:'unknown'};
  if(!current(context,now))return unknown;
  const facts=(context.facts||[]).filter(f => billingIds.has(f.id));
  if(facts.some(f=>typeof f.value!=='string'||own(f,'unit')))return unknown;
  const by=Object.fromEntries(facts.map(f=>[f.id,f.value]));
  const state=by['nexus.billing.status'],at=by['nexus.billing.next_charge'],schedule=by['nexus.billing.charge_status'];
  if(state==='none' && at===undefined && schedule===undefined)return {kind:'none'};
  if(state!=='active')return unknown;
  if(schedule==='not_scheduled'&&at===undefined)return {kind:'not_scheduled'};
  if(schedule!==undefined)return unknown;
  if(at===undefined)return {kind:'active_unknown'};
  try{dated(at);}catch{return unknown;}
  // A date-only entry remains on screen through the named local display day.
  // This cutoff is not a debit time. A shorter source TTL always wins.
  const day=at.length===10, end=dateEnd(at);
  if(now>=end)return {kind:'active_unknown'};
  return {kind:'scheduled',at,day,end};
}
