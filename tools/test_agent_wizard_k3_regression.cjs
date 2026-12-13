// K3 regression of the fixed agent wizard (procedure K3-VERIFY-R6G-POSTUP, Codex 13. 12. 2026): the six scenarios of the
// 21e8f13b repro, synthetic answers only (no network, browser, account or paid call).
// node test_agent_wizard_k3_regression.cjs FILE --rev REV --git-sha SHA256_OF_git_show_REV:foundation/agent-wizard.js [--out result.json]
// Exit 0 only for 6/6 on the exact revision: the file loaded is the file of REV, every scenario sends one verify,
// connected is [false,false,false,false,false,true] and no success is said or dispatched in the first five.
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),crypto=require('node:crypto');
const args=process.argv.slice(2);
const opt=name=>{const i=args.indexOf(name);return i>=0 ? args[i+1] : null;};
const file=args.find((a,i)=>!a.startsWith('--') && !(i>0 && args[i-1].startsWith('--')));
const rev=opt('--rev'),gitSha=opt('--git-sha'),out=opt('--out');
if(!file || !rev || !/^[0-9a-f]{64}$/.test(gitSha || '')){console.error('usage: FILE --rev REV --git-sha SHA256 [--out result.json]');process.exit(2);}
const src=fs.readFileSync(file,'utf8');
const sha=t=>crypto.createHash('sha256').update(t).digest('hex');
const fileSha=sha(src),testSha=sha(fs.readFileSync(__filename));
const at=src.lastIndexOf('})();');
if(at<0){console.error('no closing })(); in '+file);process.exit(2);}
// The click on "Overiť spojenie" of the account row, as accountRow does it: the row verifying, "Overujem spojenie…", then
// verify of the model the row shows. loadAccounts is exposed only for the ordinary refresh of the list (step 2).
const hook=[
  'window.k3reg={click:async(item,host)=>{',
  'dlg={open:true};s={provider:item.provider,accounts:[item],connected:false,accountsRead:true};keyFormRedraw=()=>{};',
  'update(item.account_id,{state:"verifying",reason:null});status(host,"Overujem spojenie…",false);',
  // The 21e8f13b wizard has no modelOf; it gets the model of the row, so the same test shows its false successes.
  'await verify(item.account_id,item.generation,host,run,typeof modelOf==="function" ? modelOf(item) : (item.effective_model?.id || ""));',
  'return s.connected;},',
  'refresh:async()=>{await loadAccounts(run);return s.connected;},connected:()=>s.connected};'
].join('\n');

const model='openai/gpt-oss-120b',other='llama-3.3-70b-versatile';
const account_id='00000000-0000-4000-8000-000000000001';
// A bound account (K9 V2: connected only with its place, connection_id).
const initial={provider:'groq',access_method:'groq_vault_api',account_id,connection_id:'00000000-0000-4000-8000-0000000000c1',generation:8,label:'Test',
  state:'ready',model,effective_model:{id:model,origin:'pinned',listed:true},
  confirmed_model:model,model_stale:false,model_unconfirmed:false};
const legacy={...initial,model:null,confirmed_model:null,model_unconfirmed:true,
  effective_model:{...initial.effective_model,origin:'default'}};
const swapped={...initial,model:other,confirmed_model:other,effective_model:{...initial.effective_model,id:other}};
const rotated={...initial,generation:9};
const receiptReady={account_id,state:'ready',model,model_origin:'pinned'};
// [name, account at the click, verify answer, account after (list and status), receipt of this verify, expected]
const table=[
  ['generation_changed',initial,{status:409,body:{error:'conflict'}},rotated,null,false],
  ['model_changed_same_generation',initial,{status:409,body:{error:'conflict'}},swapped,null,false],
  ['legacy_model_unconfirmed',legacy,{status:409,body:{error:'model_unconfirmed',
    record:{...legacy,account_generation:8,generation:null,agent_id:null,connection_id:null,revision:0}}},legacy,null,false],
  // The account turns ready on generation 9 before the verify ends; the receipt says ready even so ("aj keby pôvodný
  // pokus uspel").
  ['status_after_rotation',initial,{status:200,body:{account_id,state:'verifying'}},rotated,receiptReady,false],
  ['control_refused_key_saved',initial,{status:409,body:{error:'conflict'}},{...rotated,state:'key_saved'},null,false],
  ['control_same_match',initial,{status:200,body:{account_id,state:'verifying'}},initial,receiptReady,true],
];
const later=ms=>new Promise(r=>setTimeout(r,ms));

async function trial([name,start,verifyAnswer,now,receipt,expected]){
  const calls=[],events=[],said=[],simErrors=[],delivered={verify:false,now:false};
  let rid=null;
  const notice={attrs:{},setAttribute(k,v){this.attrs[k]=v;},get textContent(){return this.text;},
    set textContent(v){this.text=v;said.push({role:this.attrs.role,text:v});}};
  const host={querySelector(){return notice;}};
  const answer=(status,body)=>({ok:status>=200 && status<300,status,json:async()=>structuredClone(body)});
  const ctx={window:{},console,structuredClone,
    // Short real delays: the wait of verify runs, the answers come late, nothing is skipped.
    setTimeout:(cb,ms)=>setTimeout(cb,Math.min(ms || 0,5)),
    crypto:{randomUUID:()=>crypto.randomUUID()},
    document:{addEventListener(){},dispatchEvent(e){events.push(e.type);}},
    CustomEvent:class{constructor(type,init){this.type=type;this.detail=init?.detail;}},
    fetch:async(url,init)=>{
      await later(3);
      if(url!=='/api-key-account' || init?.method!=='POST'){simErrors.push('request '+url);throw new Error('simulation');}
      const data=JSON.parse(init.body);calls.push(data);
      switch(data.action){
        case 'verify':
          if(calls.filter(c=>c.action==='verify').length===1)rid=data.request_id;
          delivered.verify=true;return answer(verifyAnswer.status,verifyAnswer.body);
        case 'status':delivered.now=true;return answer(200,now);
        case 'list':delivered.now=true;return answer(200,{accounts:[now]});
        case 'methods':return answer(200,{methods:[]});
        // A broker before interface V2 (2001358): K3 alone, no connect.
        case 'identity_text':return answer(400,{error:'invalid_request'});
        case 'result':
          // Only the ID of this attempt has an answer; any other ID is a fault of the simulation.
          if(data.request_id!==rid){simErrors.push('result for another request_id '+data.request_id);return answer(404,{error:'unknown_request'});}
          return answer(200,receipt || {state:'unknown'});
        default:simErrors.push('unknown operation '+data.action);return answer(400,{error:'invalid_request'});
      }
    }};
  vm.runInNewContext(src.slice(0,at)+hook+src.slice(at),ctx);
  const returned=await ctx.window.k3reg.click(structuredClone(start),host);
  // Late answers: wait until no request is open any more, then read again.
  await later(60);
  let refreshed=false;
  if(verifyAnswer.status===409 && !calls.some(c=>c.action==='list' || c.action==='status')){
    refreshed=true;await ctx.window.k3reg.refresh();await later(30);
  }
  const connected=ctx.window.k3reg.connected();
  const verifies=calls.filter(c=>c.action==='verify');
  const successes=said.filter(x=>x.text==='Účet je pripojený.').length;
  const ok=[
    [connected===expected,'connected '+connected],
    [returned===connected,'connected changed after the verify returned'],
    [verifies.length===1,'verify sent '+verifies.length+' times'],
    [verifies[0]?.expected_generation===8,'expected_generation '+verifies[0]?.expected_generation],
    [verifies[0]?.expected_model===model,'expected_model '+JSON.stringify(verifies[0]?.expected_model)],
    [events.filter(e=>e==='nx-agent-connected').length===(expected ? 1 : 0),'events '+JSON.stringify(events)],
    [successes===(expected ? 1 : 0),'success notices '+successes],
    [expected || notice.attrs.role==='alert','last notice role '+notice.attrs.role+': '+notice.text],
    [delivered.verify && delivered.now,'prescribed answers not delivered '+JSON.stringify(delivered)],
    [!simErrors.length,'simulation: '+simErrors.join('; ')],
  ].filter(([pass])=>!pass).map(([,why])=>why);
  return {name,expected_connected:expected,connected,verify_calls:verifies.length,
    verify_sent:verifies[0] ? {expected_generation:verifies[0].expected_generation,expected_model:verifies[0].expected_model,
      model_present:Object.hasOwn(verifies[0],'model')} : null,
    verify_http:verifyAnswer.status,verify_error:verifyAnswer.body.error || null,
    after:{state:now.state,generation:now.generation,model:now.effective_model.id},
    actions:calls.map(c=>c.action),refreshed_list_by_hand:refreshed,
    events,success_notices:successes,last_notice:{role:notice.attrs.role,text:notice.text},pass:!ok.length,faults:ok};
}

(async()=>{
  const results=[];
  for(const row of table)results.push(await trial(row));
  const passed=results.filter(r=>r.pass).length;
  const revisionOk=fileSha===gitSha;
  const report={run_id:'k3-regression-'+new Date().toISOString().replace(/[-:]/g,'').replace(/\.\d+Z$/,'Z'),
    scope:'synthetic fetch in node:vm, no network, browser, account or paid call',
    revision:rev,file:path.basename(file),file_sha256:fileSha,git_show_sha256:gitSha,revision_match:revisionOk,
    test:path.basename(__filename),test_sha256:testSha,
    expected_connected:table.map(r=>r[5]),observed_connected:results.map(r=>r.connected),
    passed:`${passed}/${table.length}`,result:revisionOk && passed===table.length ? 'PASS' : 'FAIL',results};
  const json=JSON.stringify(report,null,2)+'\n';
  if(out)fs.writeFileSync(out,json);
  process.stdout.write(json);
  process.exitCode=report.result==='PASS' ? 0 : 1;
})().catch(err=>{process.exitCode=1;console.error(err);});
