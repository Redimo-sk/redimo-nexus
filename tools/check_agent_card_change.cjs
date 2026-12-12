// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Buzz part 3, agent card: the model of one API-key account changes only through K9 model_preview and model_apply
// (contract v4, points 5 to 8; card design v3), against a stand-in K9 that holds revisions and request_ids the way
// the contract says. The stand-in is not the product: what the real broker does is measured by K9 (point 10).
// Cases on the side of the card:
//  R0  without the agent's connection_id, with a K9 list without "target" (before addendum D1), with target null or
//      without "operations" nothing is offered and nothing is sent (no POST at all without a connection_id);
//  C1  preview writes nothing, the difference shows only the model, approval sends the target of the K9 list item
//      found by the exact connection_id, the revision and the model of the preview, and the card reads the account again;
//  C2  a newer revision saved meanwhile: 409 stale_revision, no second apply, the choice stays, a new preview with a new
//      request_id, focus on the status;
//  C3  the account was replaced meanwhile: 409 stale_target, no write, no approval left, nothing offered for the other
//      account of the same provider and name;
//  C5  Escape and "Zrušiť" close the preview without a write, focus goes back to "Navrhnúť zmenu", the card stays;
//  M1  a lost answer: one apply, no automatic repeat, "Overiť výsledok" asks result with the same request_id; when
//      nothing was written, "Odoslať znova" sends the same request once more;
//  busy: "Skúsiť znova" repeats with the same request_id; 403: no value of the account is left in the card;
//  selectable: only models of "selectable" can be chosen; model_stale: confirmed and effective model and both ways.
// Every request is answered here; no external host is contacted.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const origin='https://nexus.invalid';
const csp="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const connA='11111111-1111-4111-8111-111111111111',connB='22222222-2222-4222-8222-222222222222';
const models=[{id:'synt-model-1',label:'Syntetický model jeden',source:'https://example.org/models',read_at:'2026-12-01'},
  {id:'synt-model-2',label:'Syntetický model dva',source:'https://example.org/models',read_at:'2026-12-01',default:true},
  {id:'synt-model-3',label:'Syntetický model tri',source:'https://example.org/models',read_at:'2026-12-01'}];
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const frames=page=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));

function fixture({connection=true}={}){
  const agent=(id,cid,device)=>({id,name:'Syntetický Groq',provider:'groq',role:null,device,state:'ready',reason:'ready',eligible:true,
    observed_at:'2026-12-04T10:00:00Z',limits:[],...(connection?{connection_id:cid}:{})});
  return {
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
    '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis.'}],l0_providers:[],message:[],link:[],subscription:[]},
    '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
    '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
    '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka',attempts:[]},
    '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/transcribe/status':{available:false},'/manager-thread':{threads:[]},
    '/agent-readiness':{agents:[agent('agent-groq-1',connA,'Syntetický uzol A'),agent('agent-groq-2',connB,'Syntetický uzol B')]},
    '/subscription-calendar':{plans:[],providers:[],totals:{},today:'2026-12-04',until:'2027-01-03'}};
}
// The stand-in K9: two accounts of the same provider and label; revisions, idempotent request_ids and result as in
// contract v4 point 5. "hook" changes the state right before an apply (another tab, a revocation); "mode" answers an
// apply with 403, busy (once), or loses the answer after or before the write.
function k9Server({oldList=false,nullTarget=false,bigTarget=false,operations=true,stale=false}={}){
  const s={calls:[],applies:[],writes:0,hook:null,mode:null,changes:new Map(),
    accounts:[{account_id:7,agent_id:41,connection_id:connA,generation:3,account_generation:5,model:'synt-model-1',revision:4},
      {account_id:8,agent_id:42,connection_id:connB,generation:9,account_generation:2,model:'synt-model-1',revision:1}]};
  const selectable=a=>models.map(m=>m.id).filter(id=>id!==a.model);
  const record=a=>{
    const out={account_id:a.account_id,provider:'groq',access_method:'groq_vault_api',label:'Syntetický účet',state:'ready',
      agent_id:a.agent_id,connection_id:a.connection_id,generation:a.generation,account_generation:a.account_generation,revision:a.revision,
      model:a.model,effective_model:{id:a.model,origin:a.model?'pinned':'default',listed:true},confirmed_model:a.model,confirmed_origin:'owner',
      model_stale:false,model_unconfirmed:false,catalog:{state:'valid',revision:'0123456789ab'}};
    if(stale && a.account_id===7)Object.assign(out,{model:null,effective_model:{id:'synt-model-2',origin:'default',listed:true},
      confirmed_model:'synt-model-1',confirmed_origin:'migrated',model_stale:true});
    if(oldList){delete out.account_generation;out.generation=a.account_generation;}
    return out;
  };
  // An item of "list" as in addendum D1: "generation" is the generation of the account, the connection is in "target".
  const item=a=>{
    const out=record(a);
    if(oldList)return out;
    delete out.agent_id;delete out.account_generation;out.generation=a.account_generation;
    out.target=nullTarget ? null : {agent_id:a.agent_id,connection_id:a.connection_id,generation:bigTarget ? 2**53+1 : a.generation};
    return out;
  };
  const find=d=>s.accounts.find(a=>a.connection_id===d.connection_id && a.agent_id===d.agent_id && a.generation===d.generation);
  s.handle=d=>{
    s.calls.push(d.action);
    if(d.action==='list')return [200,{accounts:s.accounts.map(item),...(operations?{operations:['model_preview','model_apply']}:{})}];
    if(d.action==='result'){const hit=s.changes.get(d.request_id);return [200,hit ? hit.response : {state:'unknown'}];}
    if(d.action==='model_preview'){
      const a=find(d);if(!a)return [409,{error:'stale_target'}];
      if(d.model!==undefined && !models.some(m=>m.id===d.model))return [400,{error:'model_unsupported'}];
      if(d.model!==undefined && !selectable(a).includes(d.model))return [400,{error:'no_change'}];
      return [200,{target:{agent_id:a.agent_id,connection_id:a.connection_id,generation:a.generation},record:record(a),revision:a.revision,
        models,selectable:selectable(a),model_change:true,changes:d.model!==undefined?[{field:'model',from:a.model,to:d.model}]:[]}];
    }
    if(d.action==='model_apply'){
      s.applies.push(d);
      const keys=Object.keys(d).sort().join(',');
      if(keys!=='action,agent_id,connection_id,expected_revision,generation,model,request_id')return [400,{error:'invalid_request'}];
      const print=JSON.stringify([d.agent_id,d.connection_id,d.generation,d.expected_revision,d.model]);
      const seen=s.changes.get(d.request_id);
      if(seen)return seen.print===print ? [200,seen.response] : [409,{error:'request_mismatch'}];
      const a=find(d);if(!a)return [409,{error:'stale_target'}];
      if(a.revision!==d.expected_revision)return [409,{error:'stale_revision',record:record(a),revision:a.revision,models,selectable:selectable(a)}];
      if(!selectable(a).includes(d.model))return [400,{error:'no_change'}];
      const from=a.model;a.model=d.model;a.revision++;s.writes++;
      const response={request_id:d.request_id,target:{agent_id:a.agent_id,connection_id:a.connection_id,generation:a.generation},
        record:record(a),revision:a.revision,changes:[{field:'model',from,to:d.model}]};
      s.changes.set(d.request_id,{print,response});
      return [200,response];
    }
    return [400,{error:'invalid_request'}];
  };
  return s;
}

async function open(browser,k9,data=fixture()){
  const ctx=await browser.newContext({viewport:{width:1440,height:900},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
  const foreign=[],posts=[];
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin!==origin){foreign.push(u.origin+u.pathname);return r.abort();}
    if(r.request().method()!=='GET'){
      posts.push(u.pathname);
      if(u.pathname!=='/api-key-account')return r.fulfill({status:404,json:{}});
      const body=r.request().postDataJSON();
      if(body?.action==='model_apply'){
        const hook=k9.hook;k9.hook=null;if(hook)hook(k9);
        const mode=k9.mode;
        if(mode==='403'){k9.applies.push(body);return r.fulfill({status:403,json:{}});}
        if(mode==='busy'){k9.mode=null;k9.applies.push(body);return r.fulfill({status:409,json:{error:'busy'}});}
        if(mode==='lose-before'){k9.mode=null;k9.applies.push(body);return r.abort('failed');}
        if(mode==='lose-after'){k9.mode=null;k9.handle(body);return r.abort('failed');}
      }
      const [status,json]=k9.handle(body||{});
      return r.fulfill({status,json});
    }
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      try{
        const headers=name==='index.html'?{'Content-Security-Policy':csp}:undefined;
        return await r.fulfill({body:await fs.readFile(path.join(assets,name)),contentType:mime[path.extname(name)]||'application/octet-stream',headers});
      }catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(s=>{
    window.__csp=[];document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.violatedDirective));
    sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');},session);
  const page=await ctx.newPage();
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  await page.goto(origin+'/#/nexus/rozhovory/37');
  await page.waitForFunction(()=>document.querySelector('#content h1') && window.NexusAgentCard,null,{timeout:10000});
  await frames(page);
  return {ctx,page,errors,foreign,posts};
}
async function openCard(page,agent='agent-groq-1'){
  await page.evaluate(id=>{const o=document.querySelector('#nx-search-trigger');o.focus();
    document.dispatchEvent(new CustomEvent('nexus-agent-card-open',{detail:{agent_id:id}}));},agent);
  await page.waitForFunction(()=>document.querySelector('.nx-agent-card:not([aria-busy])'),null,{timeout:5000});
  await frames(page);
}
const cardText=page=>page.evaluate(()=>document.querySelector('.nx-agent-card')?.textContent.replace(/\s+/g,' ') || '');
const note=page=>page.evaluate(()=>{const n=document.querySelector('.nx-agent-card-model-note');return {text:n?.textContent.trim() || '',focused:document.activeElement===n,role:n?.getAttribute('role')};});
const pair=(page,label)=>page.evaluate(l=>{for(const line of document.querySelectorAll('.nx-agent-card dl > div'))if(line.querySelector('dt').textContent.trim()===l)return line.querySelector('dd').textContent.trim();return null;},label);
async function propose(page,model){
  await page.getByRole('button',{name:'Navrhnúť zmenu'}).click();
  await page.waitForSelector('[name=nx_agent_card_model]',{timeout:5000});
  if(model){
    await page.locator(`[name=nx_agent_card_model][value="${model}"]`).check();
    await page.getByRole('button',{name:'Schváliť zmenu'}).waitFor({timeout:5000});
  }
  await frames(page);
}
const settle=ms=>new Promise(r=>setTimeout(r,ms));

async function scenario(browser,name,failures,opts,body){
  const k9=k9Server(opts?.k9);
  const env=await open(browser,k9,opts?.data);
  const check=(ok,what)=>{if(!ok)failures.push(`${name}: ${what}`);};
  try{
    await body(env.page,k9,check,env);
    const csp=await env.page.evaluate(()=>window.__csp);
    check(!env.errors.length,'page errors '+env.errors.join(' | '));
    check(!csp.length && !env.foreign.length,`CSP ${csp} foreign ${env.foreign}`);
  }finally{await env.ctx.close();}
  console.log('run '+name);
}

(async()=>{
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  const steps=[
    ['R0 no connection_id',{data:fixture({connection:false})},async(page,k9,check,env)=>{
      await openCard(page);
      check(!env.posts.includes('/api-key-account'),'K9 asked without a connection_id: '+env.posts);
      check(!(await page.getByRole('button',{name:'Navrhnúť zmenu'}).count()),'change offered');
      check(await pair(page,'Model')==='Neoverené','model is not "Neoverené"');
    }],
    ['R0 old list',{k9:{oldList:true}},async(page,k9,check)=>{
      await openCard(page);
      check(!(await page.getByRole('button',{name:'Navrhnúť zmenu'}).count()),'change offered over a list without target');
      check(!k9.calls.includes('model_preview'),'preview sent');
    }],
    ['R0 target null',{k9:{nullTarget:true}},async(page,k9,check)=>{
      await openCard(page);
      check(!(await page.getByRole('button',{name:'Navrhnúť zmenu'}).count()),'change offered with target null');
      check(!k9.calls.includes('model_preview'),'preview sent');
      check(await pair(page,'Model')==='Neoverené','a value of the hidden account is shown');
    }],
    ['R0 unsafe generation',{k9:{bigTarget:true}},async(page,k9,check)=>{
      await openCard(page);
      check(!(await page.getByRole('button',{name:'Navrhnúť zmenu'}).count()),'change offered over a generation beyond 2^53');
      check(!k9.calls.includes('model_preview'),'preview sent');
    }],
    ['R0 no operations',{k9:{operations:false}},async(page,k9,check)=>{
      await openCard(page);
      check(!(await page.getByRole('button',{name:'Navrhnúť zmenu'}).count()),'change offered without operations');
      check(await pair(page,'Model')==='synt-model-1 · pripnutý',`model row ${await pair(page,'Model')}`);
    }],
    ['C1 change',{},async(page,k9,check)=>{
      await openCard(page);
      check(await pair(page,'Model')==='synt-model-1 · pripnutý',`model row ${await pair(page,'Model')}`);
      await propose(page,null);
      const disabled=await page.locator('[name=nx_agent_card_model][value="synt-model-1"]').isDisabled();
      check(disabled,'the effective model can be chosen');
      await page.locator('[name=nx_agent_card_model][value="synt-model-2"]').check();
      await page.getByRole('button',{name:'Schváliť zmenu'}).waitFor({timeout:5000});
      check(k9.applies.length===0 && k9.writes===0,'write before approval');
      check(await pair(page,'Teraz')==='Syntetický model jeden' && await pair(page,'Po zmene')==='Syntetický model dva',
        `difference ${await pair(page,'Teraz')} -> ${await pair(page,'Po zmene')}`);
      check(await page.locator('.nx-agent-card-model-diff > div').count()===2,'difference shows more than the model');
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.waitForFunction(()=>/Uložené/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      const sent=k9.applies[0]||{};
      check(k9.applies.length===1 && k9.writes===1,`applies ${k9.applies.length} writes ${k9.writes}`);
      check(sent.agent_id===41 && sent.connection_id===connA && sent.generation===3 && sent.expected_revision===4 && sent.model==='synt-model-2' && uuid.test(sent.request_id),
        'apply body '+JSON.stringify(sent));
      check(k9.calls.filter(c=>c==='list').length===2,'account not read again after the change');
      check(await pair(page,'Model')==='synt-model-2 · pripnutý',`model after ${await pair(page,'Model')}`);
      check((await note(page)).text==='Uložené. Model je teraz Syntetický model dva.',`note ${(await note(page)).text}`);
      check(k9.accounts[1].model==='synt-model-1' && k9.accounts[1].revision===1,'account B changed');
    }],
    ['C2 stale revision',{},async(page,k9,check)=>{
      await openCard(page);await propose(page,'synt-model-2');
      k9.hook=s=>{s.accounts[0].model='synt-model-3';s.accounts[0].revision=5;};
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.waitForFunction(()=>/Medzitým/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      await page.getByRole('button',{name:'Schváliť zmenu'}).waitFor({timeout:5000});await settle(600);
      check(k9.applies.length===1 && k9.writes===0,`applies ${k9.applies.length} writes ${k9.writes}`);
      check(k9.accounts[0].model==='synt-model-3','newer model lost');
      check(await page.locator('[name=nx_agent_card_model][value="synt-model-2"]').isChecked(),'choice not kept');
      check(await pair(page,'Teraz')==='Syntetický model tri','difference not against the current state');
      check((await note(page)).focused,'focus not on the status');
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.waitForFunction(()=>/Uložené/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      check(k9.applies.length===2 && k9.applies[1].expected_revision===5 && k9.applies[1].request_id!==k9.applies[0].request_id,
        'second apply not a new request on the new revision');
      check(k9.accounts[1].revision===1,'account B changed');
    }],
    ['C3 stale target',{},async(page,k9,check)=>{
      await openCard(page);await propose(page,'synt-model-2');
      k9.hook=s=>{s.accounts[0].generation=4;s.accounts[0].connection_id='33333333-3333-4333-8333-333333333333';};
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.waitForFunction(()=>/už nie je pripojený/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      await settle(600);
      check(k9.applies.length===1 && k9.writes===0,`applies ${k9.applies.length} writes ${k9.writes}`);
      const at=k9.calls.lastIndexOf('model_apply');
      check(k9.calls.indexOf('list',at)>at,'the K9 list is not read again after stale_target');
      check(!(await page.getByRole('button',{name:/Schváliť zmenu|Skúsiť znova|Odoslať znova|Navrhnúť zmenu/}).count()),'an approval or a change is still offered');
      check(!/uzol B|agent-groq-2/.test(await cardText(page)),'the other account is offered');
      check((await note(page)).focused,'focus not on the status');
    }],
    ['C5 escape and cancel',{},async(page,k9,check)=>{
      await openCard(page);await propose(page,'synt-model-2');
      await page.locator('[name=nx_agent_card_model][value="synt-model-2"]').focus();
      await page.keyboard.press('Escape');await frames(page);
      const after=await page.evaluate(()=>({card:!!document.querySelector('.nx-agent-card'),draft:!!document.getElementById('nx-agent-card-model-draft'),
        focus:document.activeElement?.classList.contains('nx-agent-card-model-open'),expanded:document.querySelector('.nx-agent-card-model-open')?.getAttribute('aria-expanded')}));
      check(after.card && !after.draft && after.focus && after.expanded==='false','Escape '+JSON.stringify(after));
      await propose(page,'synt-model-3');
      await page.getByRole('button',{name:'Zrušiť'}).click();await frames(page);
      const cancel=await page.evaluate(()=>({draft:!!document.getElementById('nx-agent-card-model-draft'),focus:document.activeElement?.classList.contains('nx-agent-card-model-open')}));
      check(!cancel.draft && cancel.focus,'Zrušiť '+JSON.stringify(cancel));
      check(k9.applies.length===0 && k9.writes===0,'write without approval');
      await page.keyboard.press('Escape');await frames(page);
      check(!(await page.evaluate(()=>!!document.querySelector('.nx-agent-card'))),'second Escape does not close the card');
    }],
    ['M1 lost answer after the write',{},async(page,k9,check)=>{
      await openCard(page);await propose(page,'synt-model-2');
      k9.mode='lose-after';
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.getByRole('button',{name:'Overiť výsledok'}).waitFor({timeout:5000});await settle(800);
      check((await note(page)).text==='Nevieme, či sa zmena uložila. Over výsledok.',`note ${(await note(page)).text}`);
      check(k9.writes===1 && k9.calls.filter(c=>c==='model_apply').length===1,'apply repeated by itself');
      await page.getByRole('button',{name:'Overiť výsledok'}).click();
      await page.waitForFunction(()=>/Uložené/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      check(k9.calls.includes('result') && k9.writes===1,'result not asked or second write');
    }],
    ['M1 lost answer before the write',{},async(page,k9,check)=>{
      await openCard(page);await propose(page,'synt-model-2');
      k9.mode='lose-before';
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.getByRole('button',{name:'Overiť výsledok'}).click();
      await page.getByRole('button',{name:'Odoslať znova'}).waitFor({timeout:5000});
      check(k9.writes===0,'written before the owner sent again');
      await page.getByRole('button',{name:'Odoslať znova'}).click();
      await page.waitForFunction(()=>/Uložené/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      check(k9.applies.length===2 && k9.applies[0].request_id===k9.applies[1].request_id && k9.writes===1,
        `same request_id ${k9.applies.map(a=>a.request_id).join(' ')} writes ${k9.writes}`);
    }],
    ['busy',{},async(page,k9,check)=>{
      await openCard(page);await propose(page,'synt-model-2');
      k9.mode='busy';
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.getByRole('button',{name:'Skúsiť znova'}).waitFor({timeout:5000});await settle(600);
      check(k9.applies.length===1,'repeated by itself');
      await page.getByRole('button',{name:'Skúsiť znova'}).click();
      await page.waitForFunction(()=>/Uložené/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      check(k9.applies.length===2 && k9.applies[0].request_id===k9.applies[1].request_id && k9.writes===1,'busy repeat not the same request');
    }],
    ['403',{},async(page,k9,check)=>{
      await openCard(page);await propose(page,'synt-model-2');
      k9.mode='403';
      await page.getByRole('button',{name:'Schváliť zmenu'}).click();
      await page.waitForFunction(()=>/oprávnenie/.test(document.querySelector('.nx-agent-card-model-note')?.textContent||''),null,{timeout:5000});
      const text=await cardText(page);
      check(!/synt-model|Syntetický model/.test(text),'a value of the account is left in the card');
      check(!(await page.getByRole('button',{name:/Navrhnúť zmenu|Schváliť zmenu/}).count()),'change still offered');
      check(k9.writes===0,'written');
    }],
    ['model_stale',{k9:{stale:true}},async(page,k9,check)=>{
      await openCard(page);
      const text=await cardText(page);
      check(text.includes('Potvrdený model: synt-model-1. Účinný model: synt-model-2 · predvolený. Potvrď ho overením účtu v sprievodcovi alebo vyber model tu.'),
        'stale model words missing');
    }]];
  try{
    for(const [name,opts,body] of steps){
      try{await scenario(browser,name,failures,opts,body);}catch(err){failures.push(`${name}: ${String(err.message||err).split('\n')[0]}`);}
    }
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} agent card change checks`);process.exitCode=1;}
  else console.log(`PASS Buzz part 3 agent card: R0 (no connection_id, list without target, target null, generation beyond 2^53, no operations), C3 with a new read of the list, C1, C2, C3, C5, lost answer after and before the write, busy, 403, selectable, model_stale; ${steps.length} runs`);
})().catch(err=>{console.error(err);process.exitCode=1;});
