// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Server-side only. resolve() is the instance's authorized profile owner, never client input.
// It must issue a new generation on rebind, project/subject change, logout or loss of grant,
// and return only scopes proven for this view. No disk reads, terminal transcripts or second login.
const service = 'gemini-code-assist';
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const id = /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$/;
const modelId = /^gemini-[a-z0-9][a-z0-9.-]{0,79}$/;
const exact = (re,s) => typeof s === 'string' && re.exec(s)?.[0] === s;
const nil = () => ({version:1,services:[]});
const status = (reason,state='unavailable') => ({window_id:'service',label:'Gemini Code Assist',status:state,reason});
const member = c => ({provider_id:'gemini',connection_id:c,service_id:service,access_mode:'subscription'});
const row = (c,windows) => ({version:1,services:[{...member(c),connection_label:'Gemini '+c,
  service_label:'Gemini Code Assist',windows}]});

function proof(s,c) {
  if (!s || !exact(id,s.evidence_ref)) return null;
  if (s.kind==='connection' && s.connection_id===c)
    return {kind:'connection',connection_id:c,evidence_ref:s.evidence_ref};
  if (s.kind!=='shared' || !exact(id,s.pool_id) || !Array.isArray(s.members) || s.members.length<2 ||
      s.members.length>256) return null;
  // Only service keys attested by this resolver; never discover or expand the pool here.
  const keys=[];
  for (const m of s.members) {
    if (!m || m.provider_id!=='gemini' || m.service_id!==service || m.access_mode!=='subscription' ||
        !exact(uuid,m.connection_id)) return null;
    keys.push(m.connection_id);
  }
  if (!keys.includes(c) || new Set(keys).size!==keys.length) return null;
  return {kind:'shared',pool_id:s.pool_id,members:keys.sort().map(member),evidence_ref:s.evidence_ref};
}

function acquire(h,c) {
  if (!h || h.method!=='gemini_google_account' || h.connection_id!==c ||
      !exact(uuid,h.view_id) || !exact(uuid,h.profile_id) || !exact(uuid,h.generation) ||
      !h.config || h.config.getContentGeneratorConfig()?.authType!=='oauth-personal') return null;
  const generator=h.config.getContentGenerator();
  if (!generator) return null;
  const scope=proof(h.scope,c);
  return {config:h.config,generator,scope,
    fingerprint:JSON.stringify([h.view_id,h.profile_id,h.generation,c,scope])};
}

// Google protobuf timestamps are normally UTC. Keep at most millisecond precision for v1.
function resetTime(s) {
  if (s===undefined || s===null) return undefined;
  if (typeof s!=='string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z$/.test(s)) return null;
  const t=Date.parse(s);
  if (!Number.isFinite(t)) return null;
  const normalized=new Date(t).toISOString();
  return normalized.slice(0,19)===s.slice(0,19) ? normalized : null;
}

function windows(buckets,scope,at,until,now,config) {
  if (!Array.isArray(buckets) || !buckets.length || buckets.length>512) return [status('not_reported')];
  const groups=new Map();
  for (const b of buckets) {
    if (!b || !exact(modelId,b.modelId)) continue;
    const type=b.tokenType==null ? 'unspecified' : b.tokenType;
    // Unknown token types have no verified unit. Do not mix them with a REQUESTS bucket.
    if (!['REQUESTS','unspecified'].includes(type)) continue;
    const key=b.modelId+':'+type;
    groups.set(key,groups.has(key) ? null : b);
  }
  const out=[];
  for (const [key,b] of [...groups].sort(([a],[b])=>a.localeCompare(b))) {
    const [model]=key.split(':');
    let tier;
    try {tier=config.modelConfigService?.getModelDefinition?.(model)?.tier;} catch {}
    const label=(['pro','flash','flash-lite'].includes(tier) ? tier+' · ' : '')+model;
    const unknown=()=>out.push({window_id:key,label,status:'unknown',reason:'not_reported'});
    if (!b) {unknown();continue;}
    const reset=resetTime(b.resetTime);
    if (reset===null) {unknown();continue;}
    if (now>=until || (reset && now>=Date.parse(reset))) {
      out.push({window_id:key,label,status:'stale',reason:'expired'});continue;
    }
    const common={status:'measured',scope,measured_at:new Date(at).toISOString(),
      valid_until:new Date(until).toISOString(),...(reset ? {resets_at:reset}:{}),quantity:'remaining'};
    let found=false;
    if (b.tokenType==='REQUESTS' && exact(/^(?:0|[1-9]\d{0,15})$/,b.remainingAmount)) {
      const value=Number(b.remainingAmount);
      if (Number.isSafeInteger(value)) {
        if (value===0 && typeof b.remainingFraction==='number' && b.remainingFraction>0) {unknown();continue;}
        out.push({window_id:key+':amount',label:label+' · požiadavky',...common,unit:'requests',value});
        found=true;
      }
    }
    const fraction=b.remainingFraction;
    if (typeof fraction==='number' && Number.isFinite(fraction) && fraction>=0 && fraction<=1) {
      out.push({window_id:key+':fraction',label:label+' · zostávajúci podiel',...common,unit:'percent',value:fraction*100});
      found=true;
    }
    if (!found) unknown();
  }
  return out.length ? out : [status('not_reported')];
}

export async function collectGeminiCodeAssistLimits(connectionId,resolve,{clock=Date.now}={}) {
  if (!exact(uuid,connectionId) || typeof resolve!=='function') return nil();
  try {
    const before=acquire(await resolve(connectionId),connectionId);
    if (!before) return nil();
    if (!before.scope) return row(connectionId,[status('ambiguous_profile','unknown')]);
    // Use the very Config used by the running CLI. refreshUserQuota() is the /stats session
    // refresh; the getters behind /stats model can synthesize totals and read old cache.
    const start=clock();
    let raw;
    try {raw=await before.config.refreshUserQuota();} catch {raw=undefined;}
    const after=acquire(await resolve(connectionId),connectionId);
    if (!after || after.config!==before.config || after.generator!==before.generator ||
        after.fingerprint!==before.fingerprint) return nil();
    const now=clock();
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(now) || now<start) return row(connectionId,[status('source_unavailable')]);
    if (!raw) return row(connectionId,[status('source_unavailable')]);
    // Conservative local freshness limit, separate from the provider's reset time.
    return row(connectionId,windows(raw.buckets,after.scope,start,start+30000,now,after.config));
  } catch {return nil();}
}
