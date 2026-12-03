// SPDX-License-Identifier: AGPL-3.0-only
// Run via NEXUS_META_USAGE_UI=1 test_tab_browser_restart.cjs and the matching isolated tab service.
const assert=require('node:assert/strict');
module.exports=async function checkMeta(tab,call){
  const api=(path,data)=>tab.evaluate(([p,b])=>request(p,b),[path,data]);
  const rid=()=>require('node:crypto').randomUUID();
  const choice=(revision,step,value,extra={})=>api('/setup',{expected_revision:revision,step,value,request_id:rid(),...extra});
  await choice(0,'managers',1,{manager_providers:['meta']});
  await choice(1,'nodes',1);
  await choice(2,'path','migration');
  const route={provider:'meta',mode:'subscription',access_method:'meta_device'};
  await api('/provider',{...route,action:'login'});
  const {brief_digest}=await api('/onboarding');
  const assign=()=>api('/provider',{...route,action:'assign',request_id:rid(),brief_digest,send_brief:true});
  async function denied(){
    const response=tab.waitForResponse(r=>r.url().endsWith('/provider') && r.request().postDataJSON().action==='assign');
    await assert.rejects(assign);
    const res=await response;
    assert.equal(res.status(),409);
    assert.equal((await res.json()).error,'agent_readiness_required');
  }
  await tab.evaluate(()=>{location.hash='#/nexus/organizacia/agenti';});
  const read=async()=>{
    const fetched=tab.waitForResponse(r=>r.url().endsWith('/agent-readiness') && r.status()===200);
    await tab.getByRole('button',{name:'Obnoviť stav',exact:true}).click();
    return (await (await fetched).json()).agents.find(a=>a.provider==='meta');
  };
  const unknown=await read();
  assert.equal(unknown.eligible,false);assert.equal(unknown.reason,'quota_unknown');
  await denied();
  for(const [scenario,reason] of [[2,'quota_exhausted'],[4,'quota_stale'],[5,'quota_stale'],[3,'quota_unknown']]){
    assert.equal((await call({command:'meta_fixture',scenario})).calls,0);
    await denied();
    const row=await read();
    assert.equal(row.eligible,false);
    assert([reason,...(scenario===3?['quota_stale']:[])].includes(row.reason),row.reason);
  }
  assert.equal((await call({command:'meta_fixture',scenario:1})).calls,0);
  // A normal UI refresh waits for the server's 15-second native poll interval.
  await tab.waitForTimeout(15200);
  const measured=await read();
  assert.equal(measured.eligible,true);
  assert.deepEqual(measured.limits.map(w=>[w.window,w.used_percent,w.source]),[['five_hour',20,'device_app'],['weekly',65,'device_app']]);
  await tab.locator('#content article').getByText(/65\s*%/).first().waitFor();
  const accepted=await assign();
  let terminal;
  for(let n=0;n<100;n++){
    const row=(await api('/onboarding')).attempts.find(a=>a.request_id===accepted.request_id);
    if(row && row.status!=='sending'){terminal=row;break;}
    await new Promise(resolve=>setTimeout(resolve,100));
  }
  assert.equal(terminal?.provider,'meta');
  assert.equal(terminal?.status,'answered');
  assert.equal(terminal?.reply,'Synthetic public plan');
  assert.equal((await call({command:'meta_fixture',scenario:1})).calls,1);
  console.log('PASS Meta subscription: incomplete, over-quota and expired evidence denied; Chrome refresh displayed 20% / 65%; exactly one synthetic public assignment answered');
};
