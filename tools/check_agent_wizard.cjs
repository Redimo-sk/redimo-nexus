// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Wizard "Pridať agenta alebo účet" check: the wizard opens as a native modal dialog (from the setup
// summary button, window.nxAgentWizard.open and the document event), lists exactly the providers of
// the catalogue, mounts the existing provider panel for sign-in and gives it back, stores a new API
// key account through POST /api-key-account and then verifies it. The key is read once: the field is
// empty right after sending, the key is never in the DOM, the storage, the address or any other
// request; an uncertain store is resolved through action "result" with the same request_id and the
// key is not sent again; error codes are said in words; without K9 (404) the key form is not shown.
// Escape and "Zavrieť" close it (with a question when something is typed) and focus returns to the
// opener; at 375 and 1440 CSS px and in Arabic it has no horizontal overflow.
// Two clicks for an API key: from "Pripojiť kľúčom API" one click on the provider puts the cursor in the
// key field (label proposed, the only vault method taken by itself), the paste and one click on
// "Pripojiť" store and verify. The click on "Pripojiť" is the consent, said in a sentence tied to it.
// Mutants of each of these steps must be caught.
// The consent sentence has one source, the K9 catalogue (action consent_text): the page shows exactly that text,
// sends its version, language and SHA-256 with the store, and without a text whose hash matches "Pripojiť" stays
// inactive (K9 not approved, no answer, wrong hash); a changed text (409 consent_stale) redraws the form.
// "Zadať kľúč znova" (K9 rotate): under the same catalogue sentence and "Pripojiť", with the generation of the row,
// a new request_id for each submit, the new key verified with the generation of the rotate answer, a refusal said in
// words and never resent, an uncertain answer resolved by action result; inactive while verifying or the vault is down.
// Every request is answered by the fixture below; no external host is contacted.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=process.env.NEXUS_SHOTS ? path.resolve(process.env.NEXUS_SHOTS) : null;
const origin='https://nexus.invalid';
const KEY='sk-SYNTETICKY-'+crypto.randomBytes(12).toString('hex');
const shaOf=text=>crypto.createHash('sha256').update(text,'utf8').digest('hex');
const consentEntry=(version,lang,text)=>({version,lang,text,sha256:shaOf(text)});
// A synthetic catalogue entry with a sentence, so the view checks have a text to place; it is not a live version.
// The live catalogue (k9-pripojit-3, an empty text) is checked against the real broker in run k9-contract.
// The identity sentence of a V2 broker for the fixtures outside --connect (synthetic text, xAI identity, 2001358).
const LEGACY_IDENT=consentEntry('k9-skuska-identita','sk','Syntetická veta potvrdenia identity pre skúšky sprievodcu.');
const CONSENT=consentEntry('k9-skuska-veta','sk','Kliknutím na Pripojiť súhlasíš, aby Nexus týmto kľúčom volal poskytovateľa. Volania vrátane overenia môže poskytovateľ účtovať na tvoj účet. Kľúč sa uloží do trezoru a spojenie sa hneď overí.');
const slot=(key,name,methods)=>({provider_key:key,display_name:name,selector_label:name,console_url:null,app_installed:true,modes:['subscription'],access:{methods}});
// Only a vault method (flow vault_worker_api) takes a key; the retired api_key flow must never be used.
const legacyApi={id:'api_key',flow:'api_key',nexus_mode:'api',label_sk:'Kľúč API'};
// Generic two-click tests use a synthetic method without a model requirement. Test the real Gemini method under --model-rules.
const vaultApi={id:'fixture_vault_api',flow:'vault_worker_api',nexus_mode:null,label_sk:'Gemini API cez trezor'};
const slots=[slot('claude','Claude',[]),slot('codex','Codex',[legacyApi]),slot('gemini','Gemini',[legacyApi,vaultApi])];
function fixture(){
  const item=[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.'}];
  return {
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
    '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item,l0_providers:slots,
      message:[],link:[],subscription:[]},
    '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
    '/setup':{revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',verified_nodes:1,
      ready_providers:['claude'],provider_states:{claude:'ready'}},
    '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:[]},
    '/vault/status':{state:'ready'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/transcribe/status':{available:false},'/manager-thread':{threads:[]},'/terminal/status':{available:false,purposes:[]},
    '/agent-readiness':{agents:[]},'/subscription-calendar':{plans:[],providers:[],totals:{},today:'2026-12-04',until:'2027-01-03'}
  };
}
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const frames=page=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}

// k9: null = no K9 route (404); otherwise a function (body,state) -> {status,json} or 'abort'.
// consent: the answer to action consent_text, {status,json} or a function (state) -> {status,json}.
function placed(json){
  const place=a=>{if(a && typeof a==='object' && typeof a.account_id==='string' && !('connection_id' in a))a.connection_id='conn-'+a.account_id;};
  if(Array.isArray(json?.accounts))json.accounts.forEach(place);
  else if(json && typeof json.state==='string' && json.state!=='unknown' && !('bound' in json))place(json);
}
async function open(browser,width,{k9=null,lang=null,mutate=null,height=820,scale=1,clean=null,consent={json:CONSENT}}={}){
  const data=fixture();
  if(clean){data["/state"].l0_providers=clean.providers;data["/state"].provider_bootstrap=clean.projection;}
  const ctx=await browser.newContext({viewport:{width,height},deviceScaleFactor:scale,locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
  const posts=[],urls=[];const k9state={accounts:[],verifyCalls:0};
  await ctx.route('**/*',async r=>{
    const req=r.request(),u=new URL(req.url());urls.push(req.url());
    if(u.origin!==origin)return r.abort();
    if(req.method()!=='GET'){
      const body=req.postData() || '';posts.push({path:u.pathname,body});
      if(u.pathname==='/api-key-account'){
        if(!k9)return r.fulfill({status:404,json:{}});
        const ask=JSON.parse(body);
        if(ask.action==='consent_text'){k9state.consentCalls=(k9state.consentCalls || 0)+1;
          const c=typeof consent==='function' ? consent(k9state) : consent;return r.fulfill({status:c.status || 200,json:c.json});}
        // The fixtures outside --connect stand for a broker V2 (2001358) in which every saved key has its place: they
        // answer identity_text as V2 and name the place (connection_id) in their answers. A broker before V2 never names
        // one; its faithful answers (identity_text 400, no connection_id) are the --connect fixtures (k9.v2, scenario old).
        if(ask.action==='identity_text' && !k9.v2)return r.fulfill({json:LEGACY_IDENT});
        const answer=await k9(ask,k9state);
        if(answer==='abort')return r.abort();
        if(!k9.v2)placed(answer.json);
        return r.fulfill({status:answer.status || 200,json:answer.json});
      }
      if(u.pathname==='/provider'){
        const ask=JSON.parse(body);
        const found=(clean?.providers || slots).find(item=>item.provider_key===ask.provider);
        if(ask.action==='access' && found)return r.fulfill({json:found});
        if(ask.action==='status')return r.fulfill({json:{ready:false,login_state:'idle'}});
        return r.fulfill({json:{}});
      }
      return r.fulfill({json:{}});
    }
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      let body=null;try{body=await fs.readFile(path.join(assets,name));}catch{}
      if(body){if(mutate && name==='agent-wizard.js')body=mutate(String(body));
        return r.fulfill({body,contentType:mime[path.extname(name)]||'application/octet-stream'});}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(([s,l])=>{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');
    if(l)localStorage.setItem('redimo-preferred-locale',l);},[session,lang]);
  const page=await ctx.newPage();
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  await page.goto(origin+'/#/nexus/rozhovory/37');
  await page.waitForFunction(l=>document.querySelector('#content h1') && document.querySelector('main[data-nx-box]') &&
    window.nxAgentWizard && document.fonts.status==='loaded' && (!l || document.documentElement.dir==='rtl'),lang,{timeout:15000});
  await frames(page);
  await page.evaluate(()=>{window.__connected=[];document.addEventListener('nx-agent-connected',e=>window.__connected.push(e.detail));
    const b=document.createElement('button');b.type='button';b.id='test-opener';b.textContent='Otvoriť sprievodcu';document.body.prepend(b);});
  return {ctx,page,errors,posts,urls,k9state};
}
const wizard=page=>page.evaluate(()=>{
  const d=document.querySelector('dialog.nx-wizard');
  return {open:!!d?.open,modal:!!document.querySelector('dialog.nx-wizard:modal'),
    steps:[...document.querySelectorAll('.nx-wizard-steps li')].map(li=>li.getAttribute('aria-current')),
    heading:document.querySelector('.nx-wizard-body h3')?.textContent || null,
    focusInside:!!d && d.contains(document.activeElement),
    overflow:d ? d.scrollWidth-d.clientWidth : null,bodyOverflow:document.querySelector('.nx-wizard-body')?.scrollWidth-document.querySelector('.nx-wizard-body')?.clientWidth,
    status:[...document.querySelectorAll('.nx-wizard-status')].map(n=>n.textContent).join(' | ')};
});
async function start(page,how='api'){
  await page.evaluate(h=>{const o=document.getElementById('test-opener');o.focus();
    if(h==='api')window.nxAgentWizard.open({origin:o});
    else document.dispatchEvent(new CustomEvent('nexus-agent-wizard-open',{detail:{}}));},how);
  await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
  await frames(page);
}
async function choose(page,provider){
  await page.locator(`.nx-wizard-providers button[data-provider="${provider}"]`).click();
  await page.waitForFunction(()=>[...document.querySelectorAll('.nx-wizard-steps li')].indexOf(document.querySelector('.nx-wizard-steps li[aria-current="step"]'))===1);
}
// The key form once the methods are loaded: proposed label, method, cursor and the consent sentence.
async function keyFormFacts(page){
  await page.waitForSelector('.nx-wizard-k9 input[name=credential]:not(:disabled)',{timeout:5000});
  await frames(page);
  return page.evaluate(()=>{const f=document.querySelector('.nx-wizard-k9 form');const b=f.querySelector('button[data-act=store]');
    return {label:f.querySelector('input[name=label]')?.value,method:f.querySelector('.nx-wizard-method bdi')?.textContent || null,
      select:!!f.querySelector('select[name=access_method]'),hidden:f.querySelector('input[type=hidden][name=access_method]')?.value || null,
      focus:document.activeElement?.name || null,checkbox:!!f.querySelector('input[type=checkbox]'),
      consent:/^Kliknutím na Pripojiť súhlasíš, aby Nexus týmto kľúčom volal poskytovateľa\. Volania vrátane overenia môže poskytovateľ účtovať na tvoj účet\./.test(document.getElementById('nx-wizard-k9-consent')?.textContent || ''),
      submit:b?.textContent,described:b?.getAttribute('aria-describedby')==='nx-wizard-k9-consent'};});
}
function formChecks(check,form,expectedSubmit='Pripojiť'){
  check(form.label==='Gemini 1','label not proposed '+JSON.stringify(form));
  check(form.method==='Gemini API cez trezor' && !form.select && form.hidden===vaultApi.id,'the only vault method not taken by itself '+JSON.stringify(form));
  check(form.focus==='credential','cursor not in the key field '+JSON.stringify(form));
  check(!form.checkbox && form.consent && form.submit===expectedSubmit && form.described,'consent is not the click on Pripojiť '+JSON.stringify(form));
}
const secretSeen=(page,key)=>page.evaluate(k=>{
  const all=[document.documentElement.outerHTML,[...document.querySelectorAll('input')].map(i=>i.value).join('|'),location.href,
    JSON.stringify({...localStorage}),JSON.stringify({...sessionStorage})].join('\n');
  return all.includes(k);
},key);
// The model fields of broker K3 (contract K3 point 8) for an account pinned to model, or without a model.
const modelFields=model=>({model:model || null,effective_model:{id:model || null,origin:model ? 'pinned' : 'adapter',listed:null},
  confirmed_model:model || null,model_stale:false,model_unconfirmed:false});
const modelOf=item=>item?.effective_model?.id || '';
const happy=(body,st)=>{
  if(body.action==='list')return {json:{accounts:st.accounts}};
  // Like broker K3: a chosen model is pinned and named in list and status (effective_model), never in the store answer.
  if(body.action==='store'){const a={account_id:crypto.randomUUID(),provider:body.provider,access_method:body.access_method,label:body.label,
    state:'key_saved',key_saved_at:'2026-12-07T19:00:00Z',generation:1};st.accounts.push(a);st.last=a;
    // Like broker K3 result(request_id): the done answer of that request, as it was sent; a verify still running or an
    // unknown request has no receipt that says ready.
    st.receipts=st.receipts || {};if(body.request_id)st.receipts[body.request_id]=structuredClone(a);
    st.models=st.models || new Map();st.models.set(a.account_id,modelFields(body.model));return {json:a};}
  if(body.action==='status' && st.models?.has(body.account_id)){const a=st.accounts.find(x=>x.account_id===body.account_id);a.state='ready';
    return {json:{...a,...st.models.get(body.account_id),verified_at:'2026-12-07T19:00:05Z'}};}
  // K3: expected_model equal to the model K9 runs confirms it (confirmed_model, no longer unconfirmed); another is refused.
  if(body.action==='verify'){st.verifyCalls++;
    const a=st.accounts.find(x=>x.account_id===body.account_id);
    if(a?.effective_model && 'expected_model' in body){
      if((a.effective_model.id || '')!==body.expected_model)return {status:409,json:{error:'stale_model'}};
      Object.assign(a,{confirmed_model:body.expected_model,model_unconfirmed:false,model_stale:false});
    }
    return {json:{account_id:body.account_id,state:'verifying'}};}
  if(body.action==='status'){const a=st.accounts.find(x=>x.account_id===body.account_id);a.state='ready';return {json:{...a,verified_at:'2026-12-07T19:00:05Z'}};}
  if(body.action==='result')return {json:st.receipts?.[body.request_id] || {state:'unknown'}};
  return {status:400,json:{error:'invalid_request'}};
};

async function runMain(browser,width,failures,lang=null){
  const label=`main ${width}${lang?' '+lang:''}`;const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const {ctx,page,errors,posts,urls}=await open(browser,width,{k9:happy,lang});
  try{
    const entry=lang ? 1 : await page.locator('button',{hasText:'Pridať agenta alebo účet'}).count();
    check(entry>=1,'setup summary has no "Pridať agenta alebo účet" button');
    await start(page);
    let w=await wizard(page);
    check(w.open && w.modal,'not a modal dialog '+JSON.stringify(w));
    check(w.steps[0]==='step' && w.focusInside,'step 1 not current or focus outside '+JSON.stringify(w));
    check(w.overflow<=0 && w.bodyOverflow<=0,'horizontal overflow '+JSON.stringify(w));
    const listed=await page.locator('.nx-wizard-providers button').evaluateAll(n=>n.map(i=>i.dataset.provider));
    check(JSON.stringify(listed)===JSON.stringify(['claude','codex','gemini']),'providers not as in the catalogue: '+listed);
    const inert=await page.evaluate(()=>{const o=document.getElementById('test-opener');o.focus();return document.activeElement!==o;});
    check(inert,'the page under the dialog can still take focus');
    await shot(page,`wizard-1-${width}${lang?'-'+lang:''}.png`);
    // Sign-in way: the existing provider panel is mounted in the dialog and given back on the way back.
    await choose(page,'claude');
    await page.locator('.nx-wizard-ways input[value="login"]').check();
    await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard .nx-wizard-login .first-provider'),null,{timeout:5000});
    await page.locator('.nx-wizard-actions button[data-act=back]').click();
    await frames(page);
    const parked=await page.evaluate(()=>!document.querySelector('dialog.nx-wizard .first-provider'));
    check(parked,'provider panel not given back after Späť');
    // API key way.
    await choose(page,'gemini');
    await page.locator('.nx-wizard-ways input[value="key"]').check();
    await page.waitForSelector('.nx-wizard-k9 input[name=credential]');
    const field=await page.locator('.nx-wizard-k9 input[name=credential]').evaluate(n=>({type:n.type,auto:n.autocomplete}));
    check(field.type==='password' && field.auto==='off','key field '+JSON.stringify(field));
    const expectedSubmit=lang ? JSON.parse(await fs.readFile(path.join(assets,'console-'+lang+'.json'),'utf8'))['Pripojiť'] : 'Pripojiť';
    formChecks(check,await keyFormFacts(page),expectedSubmit);
    await page.locator('.nx-wizard-k9 input[name=credential]').fill(KEY);
    await page.locator('.nx-wizard-k9 button[data-act=store]').click();
    const cleared=await page.locator('.nx-wizard-k9 input[name=credential]').first().inputValue().catch(()=>'');
    check(cleared==='','key field not empty right after sending');
    await page.waitForFunction(()=>!!document.querySelector('.nx-wizard-way .nx-wizard-status[role=status]') && (window.__connected||[]).length>0,null,{timeout:15000});
    w=await wizard(page);
    check(lang || /Pripojený/.test(await page.locator('.nx-wizard-accounts').textContent()),'account not listed as Pripojený');
    check(!(await secretSeen(page,KEY)),'the key is visible in the DOM, fields, address or storage');
    const withKey=posts.filter(p=>p.body.includes(KEY));
    check(withKey.length===1 && JSON.parse(withKey[0].body).action==='store','the key went into '+withKey.length+' requests');
    check(withKey.length===1 && JSON.parse(withKey[0].body).access_method===vaultApi.id,'store did not use the vault method');
    check(withKey.length===1 && JSON.parse(withKey[0].body).label==='Gemini 1','store did not send the proposed label');
    const facts=await page.locator('.nx-wizard-accounts').textContent();
    check(lang || (/Kľúč uložený/.test(facts) && /Spojenie overené/.test(facts) && !/Prístup povolený/.test(facts)),'account facts '+JSON.stringify(facts));
    check(!urls.some(u=>u.includes(KEY)),'the key is in a URL');
    const verify=posts.find(p=>p.path==='/api-key-account' && JSON.parse(p.body).action==='verify');
    check(verify && JSON.parse(verify.body).expected_generation===1,'verify without the generation from store');
    // Contract K3: the verify confirms the model K9 names (here none, ''), it never sends a model of its own.
    check(verify && JSON.parse(verify.body).expected_model==='' && !('model' in JSON.parse(verify.body)),'verify body is not K3 '+verify?.body);
    const order=posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body).action).filter(a=>a!=='list' && a!=='methods' && a!=='consent_text' && a!=='identity_text');
    check(order.slice(0,3).join()==='store,status,verify','the model is not read before the verify: '+order);
    check((await page.evaluate(()=>window.__connected.length))>=1,'nx-agent-connected not sent');
    await shot(page,`wizard-2-${width}${lang?'-'+lang:''}.png`);
    w=await wizard(page);check(w.overflow<=0 && w.bodyOverflow<=0,'horizontal overflow in step 2 '+JSON.stringify(w));
    // Done step and close: focus goes back to the opener.
    await page.locator('.nx-wizard-actions button[data-act=next]').click();
    await page.waitForFunction(()=>[...document.querySelectorAll('.nx-wizard-steps li')].indexOf(document.querySelector('.nx-wizard-steps li[aria-current="step"]'))===2);
    await page.locator('.nx-wizard-head button[data-act=close-head]').click();
    await frames(page);
    const back=await page.evaluate(()=>({gone:!document.querySelector('dialog.nx-wizard'),focus:document.activeElement?.id}));
    check(back.gone && back.focus==='test-opener','close did not return focus '+JSON.stringify(back));
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
async function runErrors(browser,failures){
  const label='errors';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  let mode='reject';
  const k9=(body,st)=>{
    if(body.action==='store' && mode==='reject')return {status:400,json:{error:'label_invalid'}};
    if(body.action==='store' && mode==='abort'){st.pending=body;return 'abort';}
    if(body.action==='result'){const a={account_id:crypto.randomUUID(),provider:st.pending.provider,label:st.pending.label,state:'key_saved',generation:1};
      st.accounts.push(a);st.resultId=body.request_id;return {json:a};}
    return happy(body,st);
  };
  const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9});
  try{
    await start(page,'event');
    await choose(page,'gemini');
    await page.locator('.nx-wizard-ways input[value="key"]').check();
    await page.waitForSelector('.nx-wizard-k9 input[name=credential]');
    const send=async()=>{
      await page.locator('.nx-wizard-k9 input[name=label]').fill('Syntetický účet 2');
      await page.locator('.nx-wizard-k9 input[name=credential]').fill(KEY);
      await page.locator('.nx-wizard-k9 button[data-act=store]').click();
    };
    await send();
    await page.waitForFunction(()=>/1 až 60 znakov/.test(document.querySelector('.nx-wizard-k9 form')?.textContent || ''),null,{timeout:5000});
    check(await page.locator('.nx-wizard-k9 [role=alert]').count()>=1,'error not announced as alert');
    check((await page.locator('.nx-wizard-k9 input[name=credential]').inputValue())==='','key field not empty after an error');
    mode='abort';
    await send();
    await page.waitForSelector('.nx-wizard-k9 button[data-act=result]',{timeout:5000});
    check((await page.locator('.nx-wizard-k9 input[name=credential]').inputValue())==='','key field not empty after an uncertain store');
    await page.locator('.nx-wizard-k9 button[data-act=result]').click();
    await page.waitForFunction(()=>/Pripojený|Účet je pripojený/.test(document.querySelector('.nx-wizard-way')?.textContent || ''),null,{timeout:15000});
    const stores=posts.filter(p=>p.path==='/api-key-account' && JSON.parse(p.body).action==='store');
    const lastStore=JSON.parse(stores.at(-1).body);
    check(k9state.resultId===lastStore.request_id,'result not asked with the request_id of the uncertain store');
    check(posts.filter(p=>p.body.includes(KEY)).length===2,'the key was sent again after an uncertain store');
    check(!(await secretSeen(page,KEY)),'the key is visible after the error paths');
    // Something typed: Escape asks first; "Zahodiť" closes.
    await page.locator('.nx-wizard-k9 input[name=label]').fill('Rozpísané');
    await page.keyboard.press('Escape');
    check(await page.locator('.nx-wizard-leave:not([hidden])').count()===1,'no question before closing with typed values');
    await page.locator('.nx-wizard-leave button[data-act=discard]').click();
    await frames(page);
    check(!(await page.locator('dialog.nx-wizard').count()),'not closed after Zahodiť');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
// A sealed (423 vault_locked) or unreachable (424 vault_unavailable) vault: every step says so in words, the key
// is in no field, storage or later request, and nothing is sent again with the key by itself.
async function runVault(browser,failures){
  const label='vault';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  let plan=[];
  const k9=(body,st)=>{
    const next=plan.find(step=>step.action===body.action && !step.used);
    if(next){next.used=true;if(next.pass)return happy(body,st);return {status:next.status,json:next.json};}
    if(body.action==='list')return {json:{accounts:st.accounts}};
    return happy(body,st);
  };
  const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9});
  k9state.accounts.push({account_id:'a-syntheticky',provider:'gemini',label:'Gemini starý',state:'vault_unavailable',generation:1});
  const say=()=>page.evaluate(()=>[...document.querySelectorAll('.nx-wizard-k9 [role=alert], .nx-wizard-way .nx-wizard-status, .nx-wizard-accounts')]
    .map(n=>n.textContent).join(' | '));
  const send=async()=>{
    await page.locator('.nx-wizard-k9 input[name=credential]').fill(KEY);
    await page.locator('.nx-wizard-k9 button[data-act=store]').click();
  };
  try{
    await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
    await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
    await page.locator('.nx-wizard-providers button[data-provider="gemini"]').click();
    await keyFormFacts(page);
    check(/Trezor nie je dostupný/.test(await say()),'an account in state vault_unavailable is not named '+JSON.stringify(await say()));
    // store refused: sealed, then unreachable.
    for(const [code,status,words] of [['vault_locked',423,/Trezor je zamknutý/],['vault_unavailable',424,/Trezor nie je dostupný/]]){
      plan=[{action:'store',status,json:{error:code}}];
      await send();
      await page.waitForFunction(w=>new RegExp(w).test(document.querySelector('.nx-wizard-k9 [role=alert]')?.textContent || ''),words.source,{timeout:5000})
        .catch(()=>check(false,`store ${status}: no message in words`));
      check((await page.locator('.nx-wizard-k9 input[name=credential]').inputValue())==='',`store ${status}: key field not empty`);
    }
    // verify refused, then the status during the wait refused (the first status after store, which reads the model of
    // the account, is answered; contract K3).
    for(const [action,status,code] of [['verify',424,'vault_unavailable'],['status',423,'vault_locked']]){
      plan=action==='verify' ? [{action:'verify',status,json:{error:code}}] :
        [{action:'verify',status:200,json:null},{action:'status',pass:true},{action:'status',status,json:{error:code}}];
      if(action==='status'){plan[0].used=true;}
      const before=posts.length;
      await send();
      const words=code==='vault_locked' ? 'Trezor je zamknutý' : 'Trezor nie je dostupný';
      const shown=await page.waitForFunction(w=>[...document.querySelectorAll('.nx-wizard-way .nx-wizard-status[role=alert]')]
        .some(node=>node.textContent.includes(w)),words,{timeout:9000}).then(()=>true).catch(()=>false);
      check(shown,`${action} ${status}: no message in words ${JSON.stringify(await say())}`);
      const asked=posts.slice(before).map(p=>JSON.parse(p.body).action);
      check(action!=='status' || asked.filter(a=>a==='status').length===2,`${action} ${status}: the wait went on after the refusal ${asked}`);
    }
    const withKey=posts.filter(p=>p.body.includes(KEY)).map(p=>JSON.parse(p.body).action);
    check(withKey.length===4 && withKey.every(a=>a==='store'),'the key went into other or repeated requests: '+withKey);
    check(!(await secretSeen(page,KEY)),'the key is kept in the DOM, a field, the address or storage');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
// Entry "Pripojiť kľúčom API": provider (click 1), cursor already in the key field, paste, "Pripojiť" (click 2).
async function runKeyEntry(browser,failures,mutate=null){
  const label=mutate ? 'key entry mutant' : 'key entry';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const {ctx,page,errors,posts}=await open(browser,1440,{k9:happy,mutate});
  try{
    const entry=page.locator('button',{hasText:'Pripojiť kľúčom API'});
    check(await entry.count()===1,'setup summary has no single "Pripojiť kľúčom API" button');
    // The entry sits in the folded setup summary; its own click handler opens the wizard (origin = the button).
    await entry.first().evaluate(b=>{b.focus();b.click();});
    await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
    let clicks=0;
    await page.locator('.nx-wizard-providers button[data-provider="gemini"]').click();clicks++;
    formChecks(check,await keyFormFacts(page));
    // Codex r290 (Studio rc.17): the fields and "Pripojiť" are the catalogue elements of the Studio form dialog.
    const look=await page.evaluate(()=>{const d=document.querySelector('dialog.nx-wizard');const s=n=>getComputedStyle(n);
      const fields=[...d.querySelectorAll('.nx-wizard-k9 input:not([type=hidden]):not([type=checkbox]), .nx-wizard-k9 select')];
      const go=d.querySelector('.nx-wizard-k9 button[data-act=store]');
      return {form:d.hasAttribute('data-rd-studio-form'),fields:fields.map(n=>[n.name,n.classList.contains('rd-form-input'),s(n).borderTopStyle,parseFloat(s(n).borderTopWidth)]),
        go:go && [go.classList.contains('rd-btn'),s(go).borderTopStyle,parseFloat(s(go).minHeight)]};});
    check(look.form && look.fields.length>=3 && look.fields.every(([,c,st,w])=>c && st==='solid' && w>=1) && look.go?.[0] && look.go[1]==='solid' && look.go[2]>=44,
      'fields or Pripojiť are not the catalogue elements '+JSON.stringify(look));
    const shownText=await page.evaluate(()=>document.getElementById('nx-wizard-k9-consent')?.textContent || '');
    await page.keyboard.insertText(KEY);
    await page.locator('.nx-wizard-k9 button[data-act=store]').click();clicks++;
    await page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:15000});
    const acts=posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body).action);
    check(acts.includes('store') && acts.indexOf('verify')>acts.indexOf('store'),'store and verify not one after the other: '+acts);
    check(clicks===2,'clicks '+clicks);
    const consented=posts.filter(p=>p.path==='/api-key-account' && 'api_consent' in JSON.parse(p.body));
    check(consented.length===1 && JSON.parse(consented[0].body).action==='store' && JSON.parse(consented[0].body).api_consent===true,
      'api_consent not sent only by the Pripojiť action: '+consented.map(p=>JSON.parse(p.body).action));
    const stored=consented.length===1 ? JSON.parse(consented[0].body) : {};
    check(stored.consent_version===CONSENT.version && stored.consent_lang==='sk' && !('actor' in stored),
      'store does not name the consent wording '+JSON.stringify({v:stored.consent_version,l:stored.consent_lang}));
    check(shownText===CONSENT.text && stored.consent_sha256===shaOf(shownText),'store hash is not the hash of the sentence shown '+stored.consent_sha256);
    check(!(await secretSeen(page,KEY)),'the key is visible after connecting');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
// The consent sentence stands right above "Pripojiť": when the button is reached, the whole sentence is in view
// too (320 CSS px, and 1280x800 at 200 % zoom = 640x400 CSS px), with no horizontal overflow.
async function runConsentView(browser,failures,width,height,scale){
  const label=`consent view ${width}x${height}@${scale}`;const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const {ctx,page,errors}=await open(browser,width,{k9:happy,height,scale});
  try{
    await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
    await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
    await page.locator('.nx-wizard-providers button[data-provider="gemini"]').click();
    await keyFormFacts(page);
    await page.locator('.nx-wizard-k9 button[data-act=store]').evaluate(b=>b.scrollIntoView({block:'end'}));
    await frames(page);
    const v=await page.evaluate(()=>{
      const body=document.querySelector('.nx-wizard-body').getBoundingClientRect();
      const c=document.getElementById('nx-wizard-k9-consent').getBoundingClientRect(),b=document.querySelector('.nx-wizard-k9 button[data-act=store]').getBoundingClientRect();
      const inside=r=>r.top>=Math.max(body.top,0)-1 && r.bottom<=Math.min(body.bottom,innerHeight)+1 && r.left>=-1 && r.right<=innerWidth+1;
      const d=document.querySelector('dialog.nx-wizard');
      return {sentence:inside(c),button:inside(b),above:c.bottom<=b.top+1 && b.top-c.bottom<48,overflow:d.scrollWidth-d.clientWidth,
        rects:[Math.round(c.top),Math.round(c.bottom),Math.round(b.top),Math.round(b.bottom),Math.round(body.top),Math.round(body.bottom)]};
    });
    check(v.sentence && v.button && v.above,'sentence and button not in view together '+JSON.stringify(v));
    check(v.overflow<=0,'horizontal overflow '+JSON.stringify(v));
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
const mutants=[
  ['provider click goes on',"      go(1);\n    },'provider');","    },'provider');"],
  ['entry opens the key way',"way:options.way==='key' ? 'key' : null","way:null"],
  ['cursor goes to the key',"if(!form.contains(at) && !(host.contains(at) && at!==host))key.focus({preventScroll:false});",""],
  ['only vault method taken by itself',"if(methods.length===1){","if(false){"],
  ['label proposed',"labelField.value=labelField.dataset.default=","labelField.dataset.default="],
];
// The wait for the verification must end on a refusal of the status (sealed or unreachable vault).
const vaultMutant=["    if(next.status || next.error!=null){","    if(false){"];
async function runVaultMutant(browser,seen){
  const keep=open;
  open=(b,w,o={})=>keep(b,w,{...o,mutate:text=>text.replace(vaultMutant[0],vaultMutant[1])});
  try{await runVault(browser,seen);}finally{open=keep;}
}
async function runMutants(browser,failures){
  const src=await fs.readFile(path.join(assets,'agent-wizard.js'),'utf8');let caught=0;
  for(const [name,from,to] of mutants){
    if(!src.includes(from)){failures.push(`mutant ${name}: anchor missing`);continue;}
    const seen=[];
    try{await runKeyEntry(browser,seen,text=>text.replace(from,to));}catch(err){seen.push(String(err.message || err).split('\n')[0]);}
    if(seen.length)caught++;else failures.push(`mutant not caught: ${name}`);
  }
  return `mutants caught ${caught}/${mutants.length}`;
}
// One source of the consent sentence: a catalogue text other than the built-in one is shown and named in the store;
// not approved, no answer or a wrong hash keep "Pripojiť" inactive with words; consent_stale redraws the form.
const EMPTY=consentEntry('k9-pripojit-3','sk','');
const OTHER=consentEntry('k9-skuska-9','sk','Syntetický text súhlasu na skúšku: kliknutím na Pripojiť súhlasíš, aby Nexus týmto kľúčom volal poskytovateľa.');
async function runConsentSource(browser,failures,mutate=null){
  const label=mutate ? 'consent source mutant' : 'consent source';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const enter=async page=>{
    await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
    await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
    await page.locator('.nx-wizard-providers button[data-provider="gemini"]').click();
  };
  const stores=posts=>posts.filter(p=>p.path==='/api-key-account' && JSON.parse(p.body).action==='store');
  {
    const {ctx,page,errors,posts}=await open(browser,1440,{k9:happy,mutate,consent:{json:OTHER}});
    try{
      await enter(page);
      await keyFormFacts(page);
      const shown=await page.evaluate(()=>{const c=document.getElementById('nx-wizard-k9-consent');return {text:c?.textContent,lang:c?.lang,version:c?.dataset.version};});
      check(shown.text===OTHER.text && shown.lang==='sk' && shown.version===OTHER.version,'the sentence is not the catalogue text '+JSON.stringify(shown));
      await page.keyboard.insertText(KEY);
      await page.locator('.nx-wizard-k9 button[data-act=store]').click();
      await page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:8000});
      const st=stores(posts).map(p=>JSON.parse(p.body));
      check(st.length===1 && st[0].consent_version===OTHER.version && st[0].consent_lang==='sk' && st[0].consent_sha256===OTHER.sha256,
        'store does not carry the catalogue version and hash '+JSON.stringify(st.map(x=>[x.consent_version,x.consent_sha256])));
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // k9-pripojit-3: an empty text is a valid version; nothing stands above "Pripojiť", the hash of "" goes with the store.
    const {ctx,page,errors,posts}=await open(browser,1440,{k9:happy,mutate,consent:{json:EMPTY}});
    try{
      await enter(page);
      await keyFormFacts(page);
      const shown=await page.evaluate(()=>{const c=document.getElementById('nx-wizard-k9-consent');const f=document.querySelector('.nx-wizard-k9 form');
        return {text:c?.textContent,visible:!!c && c.checkVisibility(),open:!f.querySelector('fieldset').disabled};});
      check(shown.text==='' && !shown.visible && shown.open,'empty consent text: '+JSON.stringify(shown));
      await page.keyboard.insertText(KEY);
      await page.locator('.nx-wizard-k9 button[data-act=store]').click();
      await page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:8000});
      const st=stores(posts).map(p=>JSON.parse(p.body));
      check(st.length===1 && st[0].consent_version===EMPTY.version && st[0].consent_sha256===EMPTY.sha256,
        'empty consent: store does not carry its version and hash '+JSON.stringify(st.map(x=>[x.consent_version,x.consent_sha256])));
      check(!errors.length,'empty consent: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  for(const [name,consent,words] of [['only spaces',{json:consentEntry('k9-skuska-8','sk','   ')},/nepodarilo overiť/],['not approved',{status:503,json:{error:'k9_not_approved'}},/nie je povolené/],
    ['no answer',{status:500,json:{}},/nepodarilo načítať/],['K9 not running',{status:424,json:{error:'vault_unavailable'}},/teraz nedostupné/],
    ['action unknown',{status:400,json:{error:'invalid_request'}},/nepodarilo načítať/],['wrong hash',{json:{...OTHER,sha256:CONSENT.sha256}},/nepodarilo overiť/]]){
    const {ctx,page,errors,posts}=await open(browser,1440,{k9:happy,mutate,consent});
    try{
      await enter(page);
      await page.waitForFunction(()=>{const w=document.getElementById('nx-wizard-k9-why')?.textContent || '';return w && !/Načítavam/.test(w);},null,{timeout:5000}).catch(()=>{});
      await frames(page);
      const v=await page.evaluate(()=>{const f=document.querySelector('.nx-wizard-k9 form');
        return {why:document.getElementById('nx-wizard-k9-why')?.textContent || '',locked:f.querySelector('fieldset').disabled,
          key:f.querySelector('input[name=credential]').matches(':disabled'),sentence:document.getElementById('nx-wizard-k9-consent')?.textContent || ''};});
      check(v.locked && v.key && words.test(v.why) && !v.sentence,`${name}: Pripojiť not inactive with words `+JSON.stringify(v));
      await page.evaluate(k=>{const f=document.querySelector('.nx-wizard-k9 form');f.querySelector('input[name=credential]').value=k;f.requestSubmit();},KEY);
      await frames(page);
      check(!stores(posts).length,`${name}: a store went out without a matching consent text`);
      check(!errors.length,`${name}: page errors: `+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // The sentence changed on the page after it was loaded: what the owner sees is not the catalogue text, so nothing is stored.
    const {ctx,page,errors,posts}=await open(browser,1440,{k9:happy,mutate});
    try{
      await enter(page);
      await keyFormFacts(page);
      await page.evaluate(()=>{document.getElementById('nx-wizard-k9-consent').textContent='Kliknutím na Pripojiť nič nepovoľuješ.';});
      await page.keyboard.insertText(KEY);
      await page.locator('.nx-wizard-k9 button[data-act=store]').click();
      await page.waitForFunction(()=>/nepodarilo overiť/.test(document.querySelector('.nx-wizard-k9 .nx-wizard-status')?.textContent || ''),null,{timeout:3000}).catch(()=>{});
      const v=await page.evaluate(()=>({said:document.querySelector('.nx-wizard-k9 .nx-wizard-status')?.textContent || '',
        role:document.querySelector('.nx-wizard-k9 .nx-wizard-status')?.getAttribute('role'),key:document.querySelector('.nx-wizard-k9 input[name=credential]')?.value}));
      check(!stores(posts).length && /nepodarilo overiť/.test(v.said) && v.role==='alert' && !v.key,
        'a sentence changed on the page did not stop the store '+JSON.stringify({...v,key:!!v.key,stores:stores(posts).length}));
      check(!errors.length,'changed sentence: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    const stale=(body,st)=>{
      if(body.action==='store' && !st.staled){st.staled=true;return {status:409,json:{error:'consent_stale'}};}
      return happy(body,st);
    };
    let version=0;
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:stale,mutate,consent:()=>({json:version++ ? OTHER : CONSENT})});
    try{
      await enter(page);
      await keyFormFacts(page);
      await page.keyboard.insertText(KEY);
      await page.locator('.nx-wizard-k9 button[data-act=store]').click();
      await page.waitForFunction(t=>document.getElementById('nx-wizard-k9-consent')?.textContent===t,OTHER.text,{timeout:5000}).catch(()=>{});
      const v=await page.evaluate(()=>({sentence:document.getElementById('nx-wizard-k9-consent')?.textContent,
        said:[...document.querySelectorAll('.nx-wizard-status[role=alert], .nx-wizard [role=alert]')].map(n=>n.textContent).join(' | '),
        key:document.querySelector('.nx-wizard-k9 input[name=credential]')?.value}));
      check(v.sentence===OTHER.text && /zmenil/.test(v.said) && !v.key,'consent_stale did not redraw the form with the new text and words '+JSON.stringify({...v,key:!!v.key}));
      check(k9state.consentCalls===2 && stores(posts).length===1,'consent_stale: text calls '+k9state.consentCalls+', stores '+stores(posts).length);
      check(!(await secretSeen(page,KEY)),'the key is visible after consent_stale');
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  return label;
}
const consentMutants=[
  ['own sentence instead of the catalogue',"consent.textContent=ct.text;","consent.textContent='"+CONSENT.text+"';"],
  ['form opens without a consent text',"if(ct.why){why.textContent=ct.why;return;}",""],
  ['catalogue hash not checked',"if(!sha || sha!==b.sha256)return","if(false)return"],
  ['sentence on the screen not checked before the store',"if(!shown || shown!==consent.dataset.sha){","if(false){"],
];
async function runConsentMutants(browser,failures){
  const src=await fs.readFile(path.join(assets,'agent-wizard.js'),'utf8');let caught=0;
  for(const [name,from,to] of consentMutants){
    if(!src.includes(from)){failures.push(`consent mutant ${name}: anchor missing`);continue;}
    const seen=[];
    try{await runConsentSource(browser,seen,text=>text.replace(from,to));}catch(err){seen.push(String(err.message || err).split('\n')[0]);}
    if(seen.length)caught++;else failures.push(`consent mutant not caught: ${name}`);
  }
  return `consent mutants caught ${caught}/${consentMutants.length}`;
}
const ACC={account_id:'acc-syntheticky-1',provider:'gemini',access_method:vaultApi.id,label:'Gemini syntetický',
  state:'failed',reason:'vault_unavailable',generation:2,key_saved_at:'2026-12-07T19:00:00Z'};
function rotatingK9(start){
  return (body,st)=>{
    if(!st.init){st.init=true;st.accounts.push({...start});st.recorded={};st.verifyGen=[];}
    const a=st.accounts[0];
    if(body.action==='list'){st.lists=(st.lists || 0)+1;if(st.listAbort){st.listAbort--;return 'abort';}
      if(st.listQueue?.length)return st.listQueue.shift();return {json:{accounts:st.accounts}};}
    if(body.action==='rotate'){
      if(st.recorded[body.request_id])return {json:st.recorded[body.request_id]};
      if(st.failNext){const c=st.failNext;st.failNext=null;return c;}
      if(a.state==='verifying')return {status:409,json:{error:'busy'}};
      if(body.expected_generation!==a.generation)return {status:409,json:{error:'conflict'}};
      a.generation++;a.state='key_saved';delete a.reason;
      // A model with the new key pins it (contract K3); the rotate answer names no model, list and status do.
      if(body.model)Object.assign(a,modelFields(body.model));
      const answer={account_id:a.account_id,state:'key_saved',key_saved_at:'2026-12-08T06:00:00Z',generation:a.generation};
      st.recorded[body.request_id]=answer;
      if(st.abortNext){st.abortNext=false;return 'abort';}
      return {json:answer};
    }
    if(body.action==='result')return {json:st.recorded[body.request_id] || {state:'unknown'}};
    // Route contract 2: without st.methods the fixture is a broker of contract 1 (400 invalid_request).
    if(body.action==='methods')return st.methods ? {json:{methods:st.methods}} : {status:400,json:{error:'invalid_request'}};
    if(body.action==='verify'){st.verifyGen.push(body.expected_generation);st.verifyBodies=[...(st.verifyBodies || []),body];
      // receiptReady: K9 admitted and finished this verify, only its answer was lost; result names it by request_id.
      if(st.verifyAbort){st.verifyAbort=false;
        if(st.receiptReady)st.recorded[body.request_id]={account_id:a.account_id,state:'ready',model:modelOf(a) || null,model_origin:'adapter'};
        return 'abort';}
      if(body.expected_generation!==a.generation)return {status:409,json:{error:'conflict'}};
      a.state='verifying';const started={json:{account_id:a.account_id,state:'verifying'}};
      return st.holdVerify ? st.holdVerify.then(()=>started) : started;}
    // lean: like the broker, rotate and status answers name only the account, its state and generation.
    if(body.action==='status'){
      if(st.statusAbort)return 'abort';
      if(st.lean){a.state='failed';a.reason='provider_rejected_key';return {json:{account_id:a.account_id,state:a.state,reason:a.reason,generation:a.generation}};}
      a.state='ready';return {json:{...a,verified_at:'2026-12-08T06:00:05Z'}};}
    return {status:400,json:{error:'invalid_request'}};
  };
}
async function runRotate(browser,failures,mutate=null){
  const label=mutate ? 'rotate mutant' : 'rotate';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const rot=posts=>posts.filter(p=>p.path==='/api-key-account' && JSON.parse(p.body).action==='rotate').map(p=>JSON.parse(p.body));
  const enterRow=async page=>{
    await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
    await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
    await page.locator('.nx-wizard-providers button[data-provider="gemini"]').click();
    await page.waitForSelector('.nx-wizard-accounts li',{timeout:5000});
    await frames(page);
  };
  const openRotate=async page=>{
    await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').click();
    await page.waitForSelector('.nx-wizard-rotate input[name=credential]:not(:disabled)',{timeout:5000});
  };
  const send=async page=>{await page.keyboard.insertText(KEY);await page.locator('.nx-wizard-rotate button[data-act=rotate]').click();};
  const connected=page=>page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:15000});
  {
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      await enterRow(page);
      const row=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {text:li.textContent,buttons:[...li.querySelectorAll('button')].map(b=>[b.textContent,b.disabled])};});
      check(/nie je platný kľúč/.test(row.text) && row.buttons.some(([t,off])=>t==='Overiť znova' && !off) &&
        row.buttons.some(([t,off])=>t==='Zadať kľúč znova' && !off),'failed account row '+JSON.stringify(row));
      await openRotate(page);
      const f=await page.evaluate(()=>{const b=document.querySelector('.nx-wizard-rotate button[data-act=rotate]');
        return {sentence:document.getElementById('nx-wizard-k9-rotate-consent')?.textContent,submit:b?.textContent,
          described:b?.getAttribute('aria-describedby'),focus:document.activeElement?.name};});
      check(f.sentence===CONSENT.text && f.submit==='Pripojiť' && f.described==='nx-wizard-k9-rotate-consent' && f.focus==='credential',
        'rotate form '+JSON.stringify(f));
      await send(page);
      // R7 R6c1 finding 3: the rotate answer has no label or method; the row keeps them while it verifies.
      await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li .nx-wizard-state')?.textContent==='Overuje sa spojenie',null,{timeout:5000}).catch(()=>{});
      const kept=await page.evaluate(()=>document.querySelector('.nx-wizard-accounts li bdi')?.textContent);
      check(kept===ACC.label,'the row lost its label after rotate: '+JSON.stringify(kept));
      await connected(page);
      const r=rot(posts);
      check(r.length===1 && r[0].expected_generation===2 && r[0].api_consent===true && r[0].consent_version===CONSENT.version &&
        r[0].consent_lang==='sk' && r[0].consent_sha256===CONSENT.sha256 && /^[0-9a-f]{8}-[0-9a-f-]{27}$/.test(r[0].request_id) && !('actor' in r[0]),
        'rotate body '+JSON.stringify(r.map(x=>({...x,credential:x.credential===KEY}))));
      check(JSON.stringify(k9state.verifyGen)==='[3]','verify not with the generation of the rotate answer '+JSON.stringify(k9state.verifyGen));
      const withKey=posts.filter(p=>p.body.includes(KEY)).map(p=>JSON.parse(p.body).action);
      check(withKey.length===1 && withKey[0]==='rotate','the key went into '+withKey);
      check(!(await secretSeen(page,KEY)),'the key is visible after rotate');
      check(!errors.length,'page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      k9state.failNext={status:424,json:{error:'vault_unavailable'}};
      await enterRow(page);await openRotate(page);await send(page);
      await page.waitForFunction(()=>/Trezor nie je dostupný/.test(document.querySelector('.nx-wizard-rotate .nx-wizard-status')?.textContent || ''),null,{timeout:5000}).catch(()=>{});
      const said=await page.evaluate(()=>{const n=document.querySelector('.nx-wizard-rotate .nx-wizard-status');
        return {text:n?.textContent,role:n?.getAttribute('role'),key:document.querySelector('.nx-wizard-rotate input[name=credential]')?.value};});
      check(/Trezor nie je dostupný/.test(said.text || '') && said.role==='alert' && !said.key,'424 at rotate not said in words '+JSON.stringify({...said,key:!!said.key}));
      await page.waitForTimeout(1500);
      check(rot(posts).length===1,'the key was sent again by itself: '+rot(posts).length);
      await page.locator('.nx-wizard-rotate input[name=credential]').focus();
      await send(page);
      await connected(page);
      const r=rot(posts);
      check(r.length===2 && r[0].request_id!==r[1].request_id,'a new submit did not get its own request_id '+JSON.stringify(r.map(x=>x.request_id)));
      check(JSON.stringify(k9state.verifyGen)==='[3]','verify after a second rotate '+JSON.stringify(k9state.verifyGen));
      check(!errors.length,'refused rotate: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      k9state.abortNext=true;
      await enterRow(page);await openRotate(page);await send(page);
      await page.locator('.nx-wizard-rotate button[data-act=result]').click({timeout:5000});
      await connected(page);
      const r=rot(posts),asked=posts.filter(p=>p.path==='/api-key-account' && JSON.parse(p.body).action==='result').map(p=>JSON.parse(p.body));
      check(r.length===1 && asked.length===1 && asked[0].request_id===r[0].request_id && !('credential' in asked[0]),
        'uncertain rotate not resolved by result with the same request_id '+JSON.stringify({rotates:r.length,results:asked.length}));
      check(JSON.stringify(k9state.verifyGen)==='[3]','verify after an uncertain rotate '+JSON.stringify(k9state.verifyGen));
      check(!(await secretSeen(page,KEY)),'the key is visible after an uncertain rotate');
      check(!errors.length,'uncertain rotate: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // R7 R6c1 finding 1: from the click on "Overiť znova" the row is verifying until K9 answers: no second verify,
    // "Zadať kľúč znova" inactive, so no key can go out in a rotate the broker would refuse as busy.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      let release;k9state.holdVerify=new Promise(r=>{release=r;});
      await enterRow(page);
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click();
      await frames(page);
      const v=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {state:li?.querySelector('.nx-wizard-state')?.textContent,rotateOff:!!li?.querySelector('button[data-act=rotate-open]')?.disabled,
          verify:[...(li?.querySelectorAll('button') || [])].filter(b=>/^Overiť/.test(b.textContent) && !b.disabled).length};});
      check(v.state==='Overuje sa spojenie' && v.rotateOff && v.verify===0,'verify click: the row is not verifying '+JSON.stringify(v));
      await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').click({timeout:500}).catch(()=>{});
      release();
      await connected(page);
      const verifies=posts.filter(p=>p.path==='/api-key-account' && JSON.parse(p.body).action==='verify').length;
      check(rot(posts).length===0 && verifies===1,'during verify: rotates '+rot(posts).length+', verifies '+verifies);
      check(!errors.length,'verify lock: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // R7 R6c1 finding 3: after a rotate whose answers carry no metadata, the row keeps its label, its method and
    // so the model choice of that method.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9({...ACC,access_method:'groq_vault_api'}),mutate});
    try{
      k9state.lean=true;
      await enterRow(page);await openRotate(page);
      await page.locator('.nx-wizard-rotate select[name=model]').selectOption('openai/gpt-oss-120b');
      await page.locator('.nx-wizard-rotate input[name=credential]').focus();await send(page);
      for(let i=0;i<100 && rot(posts).length<1;i++)await page.waitForTimeout(50);
      await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li .nx-wizard-state')?.textContent==='Overenie zlyhalo',null,{timeout:15000}).catch(()=>{});
      await page.waitForTimeout(300);
      // K9's status names no model (lean): the chosen model is not confirmed, so nothing is verified; the row keeps its
      // label and its method, whose model rule says that the model is not known.
      const row=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {state:li?.querySelector('.nx-wizard-state')?.textContent,label:li?.querySelector('bdi')?.textContent,text:li?.textContent || '',
          verify:!!li?.querySelector('button[data-act=verify]')};});
      check(row.state==='Overenie zlyhalo' && row.label===ACC.label && /nemá zvolený model/.test(row.text) && !row.verify,
        'after a lean rotate the row lost its metadata '+JSON.stringify(row));
      check(rot(posts)[0]?.model==='openai/gpt-oss-120b' && rot(posts)[0]?.expected_model==='openai/gpt-oss-120b','rotate with a chosen model is not K3 '+JSON.stringify(rot(posts).map(r=>({model:r.model,expected:r.expected_model}))));
      check(!(k9state.verifyBodies || []).length,'lean rotate: a verify went out without a confirmed model');
      check(!errors.length,'lean rotate: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // R7 R6c1 round 2, finding 1a: the verify request breaks off and so does the next list. The row keeps its label,
    // stays locked with words and "Zistiť stav"; only K9's list (failed) unlocks it. No rotate goes out.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      await enterRow(page);
      k9state.verifyAbort=true;k9state.listAbort=1;
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click();
      await page.waitForSelector('.nx-wizard-accounts li button[data-act=verify-settle]',{timeout:8000}).catch(()=>{});
      const v=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {label:li?.querySelector('bdi')?.textContent,state:li?.querySelector('.nx-wizard-state')?.textContent,text:li?.textContent || '',
          rotateOff:!!li?.querySelector('button[data-act=rotate-open]')?.disabled,settle:!!li?.querySelector('button[data-act=verify-settle]')};});
      check(v.label===ACC.label && v.state==='Overuje sa spojenie' && v.rotateOff && v.settle && /nie je istý/.test(v.text),
        'broken verify and list: the row is not locked with words '+JSON.stringify(v));
      await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').click({timeout:500}).catch(()=>{});
      await page.locator('.nx-wizard-accounts li button[data-act=verify-settle]').click();
      await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li .nx-wizard-state')?.textContent==='Overenie zlyhalo',null,{timeout:8000}).catch(()=>{});
      const w=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {state:li?.querySelector('.nx-wizard-state')?.textContent,rotateOn:li?.querySelector('button[data-act=rotate-open]')?.disabled===false,
          again:[...(li?.querySelectorAll('button') || [])].some(b=>b.textContent==='Overiť znova'),settle:!!li?.querySelector('button[data-act=verify-settle]')};});
      check(w.state==='Overenie zlyhalo' && w.rotateOn && w.again && !w.settle,'Zistiť stav: K9 list did not unlock the row '+JSON.stringify(w));
      check(rot(posts).length===0,'broken verify: rotates '+rot(posts).length);
      check(!errors.length,'broken verify: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // R7 R6c1 round 2, finding 1b: every status answer breaks off until the wait runs out; K9's list says it still
    // verifies, so the row stays locked with "Zistiť stav"; once K9 lists it as failed the row unlocks.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      await enterRow(page);
      await page.clock.install();
      k9state.statusAbort=true;
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click();
      for(let i=0;i<45;i++){
        if(await page.locator('.nx-wizard-accounts li button[data-act=verify-settle]').count())break;
        await page.clock.runFor(9000);await page.waitForTimeout(40);
      }
      const v=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {state:li?.querySelector('.nx-wizard-state')?.textContent,rotateOff:!!li?.querySelector('button[data-act=rotate-open]')?.disabled,
          settle:!!li?.querySelector('button[data-act=verify-settle]'),status:[...document.querySelectorAll('.nx-wizard-status')].map(n=>n.textContent).join(' | ')};});
      check(v.state==='Overuje sa spojenie' && v.rotateOff && v.settle && /ešte overuje/.test(v.status),
        'status answers broke off: the row is not locked with "Zistiť stav" '+JSON.stringify(v));
      k9state.statusAbort=false;k9state.accounts[0].state='failed';k9state.accounts[0].reason='provider_rejected_key';
      await page.locator('.nx-wizard-accounts li button[data-act=verify-settle]').click();
      await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li .nx-wizard-state')?.textContent==='Overenie zlyhalo',null,{timeout:8000}).catch(()=>{});
      const w=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {state:li?.querySelector('.nx-wizard-state')?.textContent,rotateOn:li?.querySelector('button[data-act=rotate-open]')?.disabled===false};});
      check(w.state==='Overenie zlyhalo' && w.rotateOn,'Zistiť stav after the wait: '+JSON.stringify(w));
      check(rot(posts).length===0,'status broke off: rotates '+rot(posts).length);
      check(!errors.length,'status broke off: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  const rowView=page=>page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
    return {label:li?.querySelector('bdi')?.textContent,state:li?.querySelector('.nx-wizard-state')?.textContent,
      rotateOff:!!li?.querySelector('button[data-act=rotate-open]')?.disabled,settle:!!li?.querySelector('button[data-act=verify-settle]'),
      status:[...document.querySelectorAll('.nx-wizard-status')].map(n=>n.textContent).join(' | ')};});
  const until=async(page,f)=>{for(let i=0;i<160 && !f();i++)await page.waitForTimeout(50);};
  {
    // R7 after R6c, finding 1: after a verify answer that did not arrive, a list that does arrive but is empty, lacks the
    // account or names a state the wizard does not know is not K9's word on the account: the row stays locked.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      await enterRow(page);
      const other={...ACC,account_id:'acc-syntheticky-2',label:'Iný účet'};
      k9state.verifyAbort=true;
      k9state.listQueue=[{json:{accounts:[]}},{json:{accounts:[other]}},{json:{accounts:[{...ACC,state:'neznamy'}]}},{json:{accounts:[{...ACC,state:undefined}]}},
        {json:{accounts:[{...ACC,state:'ready'},{...ACC,state:'verifying'}]}},{json:{accounts:[{...ACC,state:'failed'},null]}}];
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click();
      const base=k9state.lists || 0;
      for(const [i,name] of [[0,'empty list'],[1,'list without the account'],[2,'unknown state'],[3,'no state'],[4,'duplicate account ready and verifying'],[5,'broken neighbour row']]){
        if(i>0)await page.locator('.nx-wizard-accounts li button[data-act=verify-settle]').click({timeout:3000}).catch(()=>{});
        await until(page,()=>(k9state.lists || 0)>=base+i+1);
        await page.waitForTimeout(200);
        const v=await rowView(page);
        check(v.label===ACC.label && v.state==='Overuje sa spojenie' && v.rotateOff && v.settle && /nepodarilo zistiť/.test(v.status),
          `incomplete list (${name}): the row is not kept locked `+JSON.stringify(v));
      }
      const early=await page.evaluate(()=>(window.__connected || []).length);
      check(early===0,'incomplete list: nx-agent-connected sent '+early);
      k9state.accounts[0].state='failed';k9state.accounts[0].reason='provider_rejected_key';
      await page.locator('.nx-wizard-accounts li button[data-act=verify-settle]').click();
      await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li .nx-wizard-state')?.textContent==='Overenie zlyhalo',null,{timeout:8000}).catch(()=>{});
      const w=await rowView(page);
      check(w.state==='Overenie zlyhalo' && !w.rotateOff && !w.settle,'incomplete list: a whole list did not unlock the row '+JSON.stringify(w));
      check(rot(posts).length===0,'incomplete list: rotates '+rot(posts).length);
      check(!errors.length,'incomplete list: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // R7 after R6c, finding 2: K9 makes the account ready but the answer to verify does not arrive; the receipt of that
    // request_id says ready and the list shows the account ready on the same target, so the wizard is connected and says
    // so, without the transport words.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      await enterRow(page);
      k9state.verifyAbort=true;k9state.receiptReady=true;k9state.accounts[0].state='ready';delete k9state.accounts[0].reason;
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click();
      const ok=await connected(page).then(()=>true,()=>false);
      const v=await rowView(page);
      check(ok && v.state==='Pripojený' && /Účet je pripojený/.test(v.status) && !/neprišla/.test(v.status),
        'lost verify answer, receipt and list ready: not connected '+JSON.stringify({ok,...v}));
      const asked=posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body));
      const sent=asked.find(p=>p.action==='verify'),receipt=asked.find(p=>p.action==='result');
      check(sent && receipt && receipt.request_id===sent.request_id && asked.filter(p=>p.action==='verify').length===1,
        'lost verify answer: the receipt is not asked with the request_id of the verify '+JSON.stringify(asked.map(p=>p.action)));
      check(!errors.length,'lost verify answer, list ready: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // K3 repro (Codex 13. 12.): the answer to verify does not arrive and K9 has no receipt of it; a list that says ready
    // (an earlier verification) is shown, never taken as this verify: not connected, no second verify.
    const {ctx,page,errors,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      await enterRow(page);
      k9state.verifyAbort=true;k9state.accounts[0].state='ready';delete k9state.accounts[0].reason;
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click();
      await page.waitForFunction(()=>/neprišla/.test([...document.querySelectorAll('.nx-wizard-status')].map(n=>n.textContent).join(' ')),null,{timeout:8000}).catch(()=>{});
      const ok=await page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:1500}).then(()=>true,()=>false);
      const v=await rowView(page);
      check(!ok && v.state==='Pripojený' && /neprišla/.test(v.status) && !/Účet je pripojený/.test(v.status),
        'lost verify answer without a receipt, list ready: connected '+JSON.stringify({ok,...v}));
      check(k9state.verifyGen.length===1,'lost verify answer without a receipt: verifies '+k9state.verifyGen.length);
      check(!errors.length,'lost verify answer without a receipt: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // M-12 point 4: a refusal (409 stale_model) is final. The list may still say ready from before; the words of the
    // refusal stay, nothing is connected and no second verify goes out.
    const {ctx,page,errors,k9state}=await open(browser,1440,{k9:(body,st)=>body.action==='verify' ?
      (st.verifyGen=[...(st.verifyGen || []),body.expected_generation],{status:409,json:{error:'stale_model'}}) : rotatingK9({...ACC,state:'ready',reason:undefined})(body,st),mutate});
    try{
      await enterRow(page);
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť spojenie'}).click();
      await page.waitForFunction(()=>/Model tohto účtu sa medzitým zmenil/.test([...document.querySelectorAll('.nx-wizard-status')].map(n=>n.textContent).join(' ')),null,{timeout:8000}).catch(()=>{});
      const ok=await page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:1500}).then(()=>true,()=>false);
      const v=await rowView(page);
      check(!ok && /Model tohto účtu sa medzitým zmenil/.test(v.status) && k9state.verifyGen.length===1,
        'stale_model: not said, connected or verified again '+JSON.stringify({ok,...v,verifies:k9state.verifyGen.length}));
      check(!errors.length,'stale_model: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // R7 after R6c, finding 3: a double click on "Zistiť stav" sends one list; its late answer is the only one applied
    // and no second verify goes out.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      await enterRow(page);
      k9state.verifyAbort=true;k9state.listAbort=1;
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click();
      await page.waitForSelector('.nx-wizard-accounts li button[data-act=verify-settle]',{timeout:8000});
      let release;const held=new Promise(r=>{release=r;});
      k9state.accounts[0].state='verifying';
      k9state.listQueue=[held.then(()=>({json:{accounts:[{...ACC,state:'failed',reason:'provider_rejected_key'}]}})),
        {json:{accounts:[{...ACC,state:'verifying'}]}}];
      const lists=k9state.lists,verifies=k9state.verifyGen.length;
      await page.locator('.nx-wizard-accounts li button[data-act=verify-settle]').dblclick();
      await page.waitForTimeout(300);
      const off=await page.evaluate(()=>!!document.querySelector('.nx-wizard-accounts li button[data-act=verify-settle]')?.disabled);
      release();
      await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li .nx-wizard-state')?.textContent==='Overenie zlyhalo',null,{timeout:8000}).catch(()=>{});
      await page.waitForTimeout(300);
      const v=await rowView(page);
      check(off,'Zistiť stav stays active while K9 is asked');
      check(k9state.lists-lists===1,'double click on Zistiť stav: lists sent '+(k9state.lists-lists));
      check(k9state.verifyGen.length===verifies,'double click on Zistiť stav: a second verify went out');
      check(v.state==='Overenie zlyhalo','double click on Zistiť stav: the answer was not applied '+JSON.stringify(v));
      check(!errors.length,'double click on Zistiť stav: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // 2000938: K9 says the gemini method has no adapter. The provider stays open with the sentence, its account row keeps
    // "Overiť znova" and "Zadať kľúč znova" visible but inactive with words, the new-account form names the method,
    // inactive, with the sentence; no verify, store or rotate goes out.
    const {ctx,page,errors,posts,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      k9state.methods=[{id:vaultApi.id,adapter:false},{id:'groq_vault_api',adapter:true}];
      await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
      await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-providers button[data-provider="gemini"]'),null,{timeout:5000});
      await page.waitForTimeout(200);
      const p=await page.evaluate(()=>{const b=document.querySelector('.nx-wizard-providers button[data-provider="gemini"]');
        return {off:b.disabled,text:b.textContent};});
      check(!p.off && /Nexus zatiaľ nepodporuje/.test(p.text),'no adapter: the provider does not say it '+JSON.stringify(p));
      await page.locator('.nx-wizard-providers button[data-provider="gemini"]').click();
      await page.waitForSelector('.nx-wizard-accounts li',{timeout:5000});
      await page.waitForFunction(()=>/Nexus zatiaľ nepodporuje/.test(document.querySelector('.nx-wizard-k9-why')?.textContent || ''),null,{timeout:5000}).catch(()=>{});
      const v=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        const desc=b=>{const id=b?.getAttribute('aria-describedby');return id ? document.getElementById(id)?.textContent : null;};
        const again=li.querySelector('button[data-act=rotate-open]'),verify=[...li.querySelectorAll('button')].find(b=>b.textContent==='Overiť znova');
        const method=document.querySelector('.nx-wizard-k9 .nx-wizard-method');
        return {again:!!again?.disabled,againWhy:desc(again),verify:!!verify?.disabled,verifyWhy:desc(verify),
          method:method?.getAttribute('aria-disabled'),methodWhy:desc(method),fields:document.querySelector('.nx-wizard-k9 fieldset')?.disabled};});
      check(v.again && v.verify && /Nexus zatiaľ nepodporuje/.test(v.againWhy || '') && /Nexus zatiaľ nepodporuje/.test(v.verifyWhy || ''),
        'no adapter: the row actions are not inactive with words '+JSON.stringify(v));
      check(v.method==='true' && /Nexus zatiaľ nepodporuje/.test(v.methodWhy || '') && v.fields===true,
        'no adapter: the new-account form is not inactive with the sentence '+JSON.stringify(v));
      await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').click({timeout:500}).catch(()=>{});
      await page.locator('.nx-wizard-accounts li button',{hasText:'Overiť znova'}).click({timeout:500}).catch(()=>{});
      const writes=posts.filter(p=>p.path==='/api-key-account' && ['store','rotate','verify'].includes(JSON.parse(p.body).action)).length;
      check(writes===0,'no adapter: K9 writes '+writes);
      check(!errors.length,'no adapter: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  {
    // 2000938: adapter null (K9 could not tell) leaves the method usable; the broker stays the second guard.
    const {ctx,page,errors,k9state}=await open(browser,1440,{k9:rotatingK9(ACC),mutate});
    try{
      k9state.methods=[{id:vaultApi.id,adapter:null}];
      await enterRow(page);
      const v=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');
        return {again:li.querySelector('button[data-act=rotate-open]')?.disabled===false,text:document.querySelector('.nx-wizard')?.textContent || ''};});
      check(v.again && !/Nexus zatiaľ nepodporuje/.test(v.text),'adapter null: the method is not usable '+JSON.stringify({again:v.again}));
      check(!errors.length,'adapter null: page errors: '+errors.join(' | '));
    }finally{await ctx.close();}
  }
  for(const [state,words] of [['verifying',null],['vault_unavailable',/Keď bude trezor znova dostupný/],['vault_locked',/Keď bude trezor znova dostupný/]]){
    const {ctx,page,errors}=await open(browser,1440,{k9:rotatingK9({...ACC,state,reason:undefined}),mutate});
    try{
      await enterRow(page);
      const v=await page.evaluate(()=>{const li=document.querySelector('.nx-wizard-accounts li');const b=li.querySelector('button[data-act=rotate-open]');
        return {text:li.textContent,off:!!b?.disabled};});
      check(v.off && (!words || words.test(v.text)),`${state}: "Zadať kľúč znova" not inactive with words `+JSON.stringify(v));
      check(!errors.length,`${state}: page errors: `+errors.join(' | '));
    }finally{await ctx.close();}
  }
  return label;
}
const rotateMutants=[
  ['verify with the generation of the row',"const fresh=answer.body;","const fresh={...answer.body,generation:item.generation};"],
  ['one request_id for every submit',"const rotateId=crypto.randomUUID();","const rotateId=item.account_id+'-rotate';"],
  ['rotate open while verifying or with the vault down',"if(item.state==='verifying' || vaultDown || locked || wait)again.disabled=true;",""],
  ['uncertain rotate not resolved by result',"if(unsure){","if(false){"],
  ['verify click leaves the row as it was',"update(item.account_id,{state:'verifying',reason:null});",""],
  ['an unsure row is unlocked without K9',"if(open)update(id,{state:'verifying',unsure:true});",""],
  ['a list that did not arrive empties the rows',"if(known){s.k9=true;s.accountsRead=true;s.accounts=list;}","s.accounts=list || [];"],
  ['an incomplete list unlocks the row',"const row=wholeList(list) ? list.find(item=>item.account_id===id) : undefined;","const row=list?.find(item=>item?.account_id===id);"],
  ['a duplicate account in the list is taken',"    if(ids.has(item.account_id))return false;\n",""],
  ['the receipt of a lost verify is not taken',"if(known && target && ended?.state==='ready'","if(false && known && target && ended?.state==='ready'"],
  ['a list ready without the receipt is taken as this verify',"ended?.state==='ready' && (ended.model ?? '')===target.model &&\n    (target.revision===null || ended.revision===target.revision) && onTarget(row,target)","row?.state==='ready'"],
  ['a refusal of K9 is said without its model words',"['stale_model','model_unconfirmed','stale_revision'].includes(start.code) ? MODEL_CHANGED :",""],
  ['rotate sends the chosen model without expected_model',"if(picked){data.model=picked;data.expected_model=picked;}\n    if(identity)data.identity_confirm=identity;\n    secret='';","if(picked){data.model=picked;}\n    if(identity)data.identity_confirm=identity;\n    secret='';"],
  ['the model of a rotate is verified without K9 naming it',"(picked && modelOf(fresh)!==picked)","false"],
  ['a second Zistiť stav while one runs',"if(settling.has(item.account_id) || ask.disabled)return;ask.disabled=true;",""],
  ['K9 adapter false ignored',"function adapterOff(id){return s.adapters?.get(id)===false;}","function adapterOff(id){return false;}"],
  ['K9 adapter null taken as missing',"function adapterOff(id){return s.adapters?.get(id)===false;}","function adapterOff(id){return Boolean(s.adapters) && s.adapters.get(id)!==true;}"],
  ['row actions open without the adapter',"for(const b of line.querySelectorAll('button[data-act=rotate-open], button[data-act=verify], button[data-act=connect]')){b.disabled=true;","for(const b of []){"],
  ['a wait that ran out is taken as the state',"if(typeof answer?.state!=='string' || answer.state==='verifying'){await settle(id,host,mine,null);return;}",""],
  ['rotate answer replaces the row',"{...old,...item,provider:item.provider || old.provider || s.provider,state:'verifying'}","{...item,provider:item.provider || s.provider,state:'verifying'}"],
];
async function runRotateMutants(browser,failures){
  const src=await fs.readFile(path.join(assets,'agent-wizard.js'),'utf8');let caught=0;
  for(const [name,from,to] of rotateMutants){
    if(!src.includes(from)){failures.push(`rotate mutant ${name}: anchor missing`);continue;}
    const seen=[];
    try{await runRotate(browser,seen,text=>text.replace(from,to));}catch(err){seen.push(String(err.message || err).split('\n')[0]);}
    if(seen.length)caught++;else failures.push(`rotate mutant not caught: ${name}`);
  }
  return `rotate mutants caught ${caught}/${rotateMutants.length}`;
}
// K9 contract: the store payload of the wizard passes the real k9_broker.consent_of with the real CONSENT_TEXTS
// (consent_text of the broker itself, no fixture text), and the old built-in wording k9-pripojit-2 is 409 consent_stale.
const {spawnSync}=require('node:child_process');
const BROKER_PY=`import json,sys,hashlib
sys.path.insert(0,sys.argv[1])
import k9_broker as b, k9_protocol as wire, k9_console as c
q=json.load(sys.stdin)
if q['op']=='text':
    print(json.dumps(b.consent_text()));sys.exit()
if q['op']=='shape':
    # The verify of the wizard has exactly the fields the broker takes, with an expected_model it accepts.
    try:
        b.shape(dict(q['data']));b.expected_of(q['data']);print(json.dumps({'ok':True}))
    except wire.Refused as e:
        print(json.dumps({'code':e.code}))
    sys.exit()
if q['op']=='identity':
    print(json.dumps(b.identity_text()));sys.exit()
if q['op']=='connect':
    # The connect of the wizard as the console route passes it (actor added): the fields the broker takes and, for xAI,
    # an identity confirmation the broker accepts as its current sentence (interface V2 points 1.3 and 2.1).
    d=dict(q['data']);d['actor']='unix:1000:nexus-owner'
    try:
        b.shape(d)
        if 'identity_confirm' in d:
            b.identity_of(d,required=True)
        print(json.dumps({'ok':True}))
    except wire.Refused as e:
        print(json.dumps({'code':e.code}))
    sys.exit()
d=dict(q['data']);d['actor']='unix:1000:nexus-owner'
if q['op']=='old':
    lang,text=b.CONSENT_TEXTS['k9-pripojit-2']
    d.update(consent_version='k9-pripojit-2',consent_lang=lang,consent_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest())
try:
    b.consent_of(d,d['credential']);print(json.dumps({'ok':True}))
except wire.Refused as e:
    print(json.dumps({'code':e.code,'status':c.STATUS.get(e.code)}))
`;
function broker(q,dir=assets){
  const r=spawnSync(process.env.PYTHON || 'python3',['-I','-c',BROKER_PY,dir],{input:JSON.stringify(q),encoding:'utf8',timeout:30000});
  if(r.status!==0)throw Error('k9_broker did not answer: '+String(r.stderr || '').trim().split('\n').pop());
  return JSON.parse(r.stdout);
}
async function runK9Contract(browser,failures){
  const label='k9 contract';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const live=broker({op:'text'});
  const {ctx,page,errors,posts}=await open(browser,1440,{k9:happy,consent:{json:live}});
  try{
    await page.locator('button',{hasText:'Pripojiť kľúčom API'}).first().evaluate(b=>{b.focus();b.click();});
    await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
    await page.locator('.nx-wizard-providers button[data-provider="gemini"]').click();
    await page.waitForSelector('.nx-wizard-k9 input[name=credential]:not(:disabled)',{timeout:5000});
    const shown=await page.evaluate(()=>{const n=document.getElementById('nx-wizard-k9-consent');return {text:n?.textContent,hidden:n?.hidden};});
    check(shown.text===live.text && shown.hidden===!live.text,'the page does not show the broker text '+JSON.stringify({shown,version:live.version}));
    await page.keyboard.insertText(KEY);
    await page.locator('.nx-wizard-k9 button[data-act=store]').click();
    await page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:15000});
    const stores=posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action==='store');
    check(stores.length===1,'stores '+stores.length);
    if(stores.length===1){
      const sent=stores[0];
      check(sent.consent_version===live.version && sent.consent_lang===live.lang && sent.consent_sha256===live.sha256,
        'store does not send what the broker served '+JSON.stringify({v:sent.consent_version,l:sent.consent_lang}));
      const now=broker({op:'check',data:sent});
      check(now.ok===true,'k9_broker.consent_of refuses the store of the wizard '+JSON.stringify(now));
      const old=broker({op:'old',data:sent});
      check(old.code==='consent_stale' && old.status===409,'the old wording k9-pripojit-2 is not 409 consent_stale '+JSON.stringify(old));
    }
    const verifies=posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action==='verify');
    check(verifies.length===1 && broker({op:'shape',data:verifies[0]}).ok===true,'k9_broker.shape refuses the verify of the wizard '+JSON.stringify(verifies));
    check(!(await secretSeen(page,KEY)),'the key is visible after connecting');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label+' '+live.version;
}
// K9 is there, but the catalogue has no vault method for the provider (none, or only the retired api_key flow).
async function runNoMethod(browser,failures){
  const label='no vault method';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const {ctx,page,errors,posts}=await open(browser,1440,{k9:happy});
  try{
    await start(page);
    await choose(page,'codex');
    await page.locator('.nx-wizard-ways input[value="key"]').check();
    await page.waitForFunction(()=>/zatiaľ neponúka/.test(document.querySelector('.nx-wizard-k9')?.textContent || ''),null,{timeout:5000});
    const f=await page.locator('.nx-wizard-k9 input[name=credential]').evaluate(n=>n.matches(':disabled'));
    check(f,'key field active without a vault method');
    check(!posts.some(p=>p.path==='/api-key-account' && !['list','methods','identity_text'].includes(JSON.parse(p.body).action)),'a K9 write without a vault method');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
async function runNoK9(browser,failures){
  const label='no K9';const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const {ctx,page,errors,posts}=await open(browser,375,{k9:null});
  try{
    await start(page);
    await choose(page,'gemini');
    await page.locator('.nx-wizard-ways input[value="key"]').check();
    await page.waitForFunction(()=>/po aktualizácii trezoru/.test(document.querySelector('.nx-wizard-k9')?.textContent || ''),null,{timeout:5000});
    const f=await page.locator('.nx-wizard-k9 input[name=credential]').evaluate(n=>({disabled:n.matches(':disabled'),why:n.closest('fieldset')?.getAttribute('aria-describedby')}));
    check(f.disabled && f.why==='nx-wizard-k9-why','key field not shown inactive without K9 '+JSON.stringify(f));
    check(!posts.some(p=>p.path==='/api-key-account' && !['list','methods','identity_text'].includes(JSON.parse(p.body).action)),'a K9 write without K9');
    await page.keyboard.press('Escape');await frames(page);
    const back=await page.evaluate(()=>({gone:!document.querySelector('dialog.nx-wizard'),focus:document.activeElement?.id}));
    check(back.gone && back.focus==='test-opener','Escape did not close cleanly '+JSON.stringify(back));
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
async function runCleanInventory(browser,width){
  const access=JSON.parse(await fs.readFile(path.join(assets,'provider-access.json'),'utf8')).providers;
  const native=Object.entries(access).map(([key,v])=>({provider_key:key,display_name:key,selector_label:key,
    app_installed:key==='codex',modes:key==='codex'?['subscription']:[],access:{...v,methods:v.methods.map(m=>({...m,
      app_installed:key==='codex' && m.id==='chatgpt_device'}))}}));
  const providers=Object.fromEntries([...native.map(s=>s.provider_key),'antigravity','grokbot'].map(k=>[k,{
    state:k==='codex'?'verified':'not_prepared',observed_at:null,reason:k==='grokbot'?'external_gateway_required':null,components:{}}]));
  const projection={schema_version:1,observed_at:null,providers};
  const rows=['A','B'].map((k,i)=>({account_id:'fixture-'+k,provider:'gemini',label:'QA '+k,state:'key_saved',generation:i+1}));
  const k9=(q,st)=>{if(q.action==='list')st.accounts=structuredClone(rows);return happy(q,st);};
  const {ctx,page,posts,errors}=await open(browser,width,{k9,clean:{providers:native,projection}});
  const eq=require('node:assert/strict');
  try{
    await start(page);
    const choice=k=>page.locator('dialog [data-provider="'+k+'"]');
    await page.waitForFunction(()=>document.querySelector('dialog [data-provider=gemini]')?.textContent.includes('2 účty'));
    eq.equal(await page.locator('dialog [data-act="provider"]').count(),13);
    for(const k of ['antigravity','grokbot'])eq.equal(await choice(k).isDisabled(),true);
    eq.match(await choice('grokbot').textContent(),/externú bránu/);
    eq.match(await choice('codex').textContent(),/Pripojiť/);
    await choice('codex').click();
    await page.locator('dialog input[value=login]').check();
    const select=page.locator('dialog [name=mode]');
    await select.waitFor();
    eq.equal(await select.locator('option:not([value=""])').count(),1);
    eq.equal(await page.locator('dialog button').filter({hasText:/Nainštalovať|Pripraviť aplikáciu/}).count(),0);
    await page.locator('dialog [data-act=next]').click();
    eq.equal(await page.locator('dialog h3').textContent(),'Prehľad pripojenia');
    eq.equal(await page.evaluate(()=>window.__connected.length),0);
    await page.getByRole('button',{name:'Pridať ďalší účet'}).click();
    await choice('gemini').click();
    const accounts=page.locator('dialog .nx-wizard-accounts li');
    await accounts.nth(1).waitFor();
    eq.deepEqual(await accounts.locator('bdi').allTextContents(),['QA A','QA B']);
    await accounts.nth(1).getByRole('button',{name:'Overiť spojenie'}).click();
    await page.waitForFunction(()=>document.querySelector('dialog .nx-wizard-accounts li:nth-child(2) .nx-wizard-state')?.textContent==='Pripojený');
    // K9 supplies an account UUID and a provider key. Neither identifies a K7 agent.
    await page.evaluate(()=>{window.__openedAgents=[];document.addEventListener('nexus-agent-card-open',e=>window.__openedAgents.push(e.detail));});
    await page.locator('dialog [data-act=next]').click();
    const wrong=page.getByRole('button',{name:'Otvoriť kartu agenta'});
    if(await wrong.count())await wrong.click();
    eq.deepEqual(await page.evaluate(()=>window.__openedAgents),[],'a provider key was used as agent_id');
    await page.locator('dialog [data-act=accounts]').click();
    eq.deepEqual(await accounts.locator('bdi').allTextContents(),['QA A','QA B']);
    eq.equal(await accounts.nth(1).locator('.nx-wizard-state').textContent(),'Pripojený');
    eq.equal(await accounts.nth(0).locator('.nx-wizard-state').textContent(),'Kľúč je uložený v trezore');
    const actions=posts.map(p=>({path:p.path,...JSON.parse(p.body)}));
    eq.deepEqual(actions.filter(x=>x.action==='verify').map(x=>[x.account_id,x.expected_generation]),[['fixture-B',2]]);
    eq.equal(actions.some(x=>['prepare','install','login','store','send'].includes(x.action)),false);
    eq.equal(errors.length,0);
    if(shots)await shot(page,'cisty-instalator-'+width+'.png');
    console.log(JSON.stringify({width,catalogRows:13,realCatalogSpecs:native.length,missingSlotsDisabled:2,localMethodCount:1,
      separateAccounts:2,verifiedExactlySecond:1,accountReturn:2,inventedAgentEvents:0,installOrLoginCalls:0,jsErrors:errors.length}));
  }finally{await ctx.close();}
  if(process.env.NEXUS_BOOTSTRAP_EMPTY){
    const receipt=JSON.parse(await fs.readFile(process.env.NEXUS_BOOTSTRAP_EMPTY,'utf8'));
    eqForReceipt(receipt);
    const run=await open(browser,width,{clean:{providers:native,projection:receipt}});
    try{
      await start(run.page);
      const all=run.page.locator('dialog [data-act=provider]');
      require('node:assert/strict').equal(await all.count(),13);
      require('node:assert/strict').equal(await run.page.locator('dialog [data-act=provider]:disabled').count(),13);
      require('node:assert/strict').equal(run.posts.filter(x=>['store','login','prepare'].includes(JSON.parse(x.body).action)).length,0);
      if(shots)await shot(run.page,'cisty-instalator-bez-dokladu-'+width+'.png');
      console.log(JSON.stringify({width,source:'external_preflight_status',observed_at:receipt.observed_at,rows:13,enabledWithoutVerifiedRoute:0}));
    }finally{await run.ctx.close();}
  }
  function eqForReceipt(r){
    const assert=require('node:assert/strict');
    assert.equal(r.schema_version,1);assert.equal(r.observed_at,null);assert.equal(Object.keys(r.providers).length,13);
    assert.ok(Object.values(r.providers).every(x=>!['verified','partial'].includes(x.state)));
  }

}
// The models the K9 Groq adapter of the tree under test accepts: MODELS, with constant names resolved to their strings.
async function groqAdapterModels(){
  const src=await fs.readFile(path.join(assets,'k9-adapter-groq_vault_api.py'),'utf8');
  const list=src.match(/^MODELS = \(([^)]*)\)$/m)?.[1];
  if(!list)throw Error('Groq adapter has no MODELS tuple');
  return list.split(',').map(x=>x.trim()).filter(Boolean).map(item=>{
    const quoted=item.match(/^"([^"]+)"$/);if(quoted)return quoted[1];
    const named=src.match(new RegExp('^'+item+' = "([^"]+)"$','m'));if(named)return named[1];
    throw Error('Groq adapter model not resolved: '+item);
  }).sort();
}
const choiceIds=locator=>locator.evaluate(s=>[...s.options].map(o=>o.value).filter(Boolean).sort());
(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  if(process.argv.includes('--codex-steps')){
    const assert=require('node:assert/strict');
    try{
      const catalogue=JSON.parse(await fs.readFile(path.join(assets,'provider-access.json'),'utf8'));
      const cx=slots.find(p=>p.provider_key==='codex');
      cx.access=catalogue.providers.codex;cx.application=cx.access.application;
      cx.access.methods.forEach(m=>{m.app_installed=m.id==='chatgpt_device';});
      for(const available of [false,true]){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:happy});
        try{
          let logins=0;
          const id='00000000-0000-4000-8000-000000000001';
          const initial={provider:'codex',mode:'subscription',ready:false,native_status:'unverified',
            login_state:'personal_profile_required',profile_endpoint:'/codex-profile'};
          await page.route('**/provider',route=>{
            const body=route.request().postDataJSON();
            if(body.provider!=='codex' || !['login','status'].includes(body.action))return route.fallback();
            if(body.access_method!=='chatgpt_device' || body.mode!=='subscription'){
              errors.push('wrong Codex method');return route.abort();
            }
            if(body.action==='status')return route.fulfill({json:logins ? {...initial,login_state:'idle',connection_id:id} : initial});
            if(++logins===1)return route.fulfill({json:{...initial,connection_id:id}});
            if(!available)return route.fulfill({status:502,json:{error:'provider_unavailable'}});
            return route.fulfill({json:{...initial,connection_id:id,url:'https://auth.openai.com/codex/device',
              code:'TEST-ONLY',seconds:600,login_state:'pending'}});
          });
          await start(page);await choose(page,'codex');
          await page.locator('.nx-wizard-ways input[value="login"]').check();
          const panel=page.locator('.nx-wizard-login');
          const login=panel.getByRole('button',{name:'Prihlásiť cez ChatGPT',exact:true});
          const state=panel.locator('[data-login-state]');
          const challenge=panel.locator('[data-challenge]');
          await login.waitFor({timeout:10000});
          assert.match(await state.innerText(),/Prvé kliknutie na Prihlásiť cez ChatGPT ho len pripraví a prihlásenie sa ešte nezačne\. Druhým kliknutím sa zobrazí kód na potvrdenie\./);
          assert.equal(logins,0);
          await login.click();
          await state.filter({hasText:'Profil je pripravený, prihlásenie sa ešte nezačalo.'}).waitFor({timeout:10000});
          assert.match(await state.innerText(),/Klikni ešte raz na Prihlásiť cez ChatGPT\. Zobrazí sa kód, ktorý potvrdíš na stránke poskytovateľa\./);
          assert.equal(logins,1);assert.equal(await challenge.count(),0);
          // A focus change re-reads status only. The selected profile is now idle.
          await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
          await panel.locator('[data-login-state="idle"]').filter({hasText:'Profil je pripravený'}).waitFor({timeout:10000});
          assert.equal(logins,1);assert.equal(await challenge.count(),0);
          await login.click();
          if(available){
            await challenge.waitFor({timeout:10000});
            assert.equal(await login.count(),0);
            assert.equal(await challenge.locator('a').getAttribute('href'),'https://auth.openai.com/codex/device');
          }else{
            await panel.getByText(/Nevieme, či sa prihlásenie do Codexu začalo.*Najprv obnov stav, aby sa nespustil druhý pokus\./).waitFor({timeout:10000});
            assert.equal(await challenge.count(),0);
            assert.doesNotMatch(await panel.innerText(),/dostupný limit/);
          }
          assert.equal(logins,2);assert.equal(errors.length,0);assert.ok(!(await panel.innerText()).includes(id));
          assert.equal(posts.some(p=>p.path==='/codex-profile'),false);
          // All three sentences are in every console catalogue (the console translates by the Slovak text).
          for(const lang of ['en','cs','de','pl','hu','fr','es','it','ru','zh','ar']){
            const dict=JSON.parse(await fs.readFile(path.join(assets,'console-'+lang+'.json'),'utf8'));
            for(const re of [/^Codex ešte nemá v Nexuse pripravený tvoj profil\./,/^Profil je pripravený, prihlásenie sa ešte nezačalo\./,/^Nevieme, či sa prihlásenie do Codexu začalo/])
              assert.equal(Object.keys(dict).filter(k=>re.test(k) && dict[k]).length,1,'catalogue '+lang);
          }
          console.log('PASS Codex steps',browser.version(),available?'challenge':'HTTP 502',logins,'explicit login requests');
        }finally{await ctx.close();}
      }
    }finally{await browser.close();}
    return;
  }
  if(process.argv.includes('--groq')){
    const assert=require('node:assert/strict');
    const catalogue=JSON.parse(await fs.readFile(path.join(assets,'provider-access.json'),'utf8'));
    const method=catalogue.providers.groq.methods.find(m=>m.id==='groq_vault_api');
    slots.push(slot('groq','Groq',[method]));
    // Contract K3: an account whose model K9 does not know (Fixture 0) is not verified and names the way to a model; an
    // account whose model K9 names (Fixture 1, default of the list) shows it and the verify confirms exactly that model.
    const rows=[[3,null,'adapter'],[8,'openai/gpt-oss-120b','default']].map(([generation,id,origin],i)=>({provider:'groq',access_method:method.id,
      account_id:crypto.randomUUID(),generation,label:'Fixture '+i,state:'ready',model:null,effective_model:{id,origin,listed:id ? true : null},
      confirmed_model:null,model_stale:false,model_unconfirmed:true}));
    const k9=(request,state)=>{
      if(request.action==='list' && state.accounts.length===0)state.accounts=structuredClone(rows);
      return happy(request,state);
    };
    try{
      const {ctx,page,posts,errors}=await open(browser,1440,{k9});
      try{
        await start(page);await choose(page,'groq');
        await page.locator('.nx-wizard-ways input[value="key"]').check();
        const calls=action=>posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action===action);
        const unknown=page.locator('.nx-wizard-accounts li').filter({hasText:rows[0].label});
        await unknown.waitFor();
        assert.match(await unknown.textContent(),/Tento účet nemá zvolený model, preto sa spojenie nedá overiť\./);
        assert.equal(await unknown.locator('button[data-act=verify]').count(),0);
        assert.equal(await unknown.locator('select, input[name=model]').count(),0);
        const row=page.locator('.nx-wizard-accounts li').filter({hasText:rows[1].label});
        assert.equal(await row.locator('.nx-wizard-model bdi').textContent(),'openai/gpt-oss-120b');
        assert.equal(await row.locator('select, input[name=model]').count(),0);
        assert.match(await row.textContent(),/Groq môže overenie modelu účtovať na tento účet\./);
        await row.getByRole('button',{name:'Overiť spojenie'}).click();
        await page.waitForFunction(()=>window.__connected?.length===1);
        const [checked]=calls('verify');
        assert.deepEqual([checked.account_id,checked.expected_generation,checked.expected_model,'model' in checked],
          [rows[1].account_id,8,'openai/gpt-oss-120b',false]);
        assert.equal(calls('verify').length,1);assert.equal(calls('store').length,0);
        const form=page.locator('.nx-wizard-k9 form');
        const key=form.locator('input[name=credential]:not(:disabled)');
        await key.fill(KEY);await form.locator('[data-act=store]').click();
        assert.equal(await key.inputValue(),'');assert.equal(calls('store').length,0);
        assert.deepEqual(await choiceIds(form.getByRole('combobox')),await groqAdapterModels(),'wizard and Groq adapter models differ');
        await form.getByRole('combobox').selectOption(method.model_example);
        await key.fill(KEY);await form.locator('[data-act=store]').click();
        await page.waitForFunction(()=>window.__connected?.length===2);
        const [created]=calls('store');
        assert.equal(calls('store').length,1);assert.equal(created.api_consent,true);
        assert.deepEqual([created.provider,created.access_method,created.model,created.expected_model],['groq',method.id,method.model_example,method.model_example]);
        const second=calls('verify')[1];
        assert.deepEqual([second.expected_model,'model' in second],[method.model_example,false]);
        assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
        console.log('PASS Groq wizard (K3): unknown model not verified with the way named, known model shown and confirmed by expected_model with generation 8, empty selection blocked, chosen model stored, confirmed and verified.');
      }finally{await ctx.close();}
    }finally{await browser.close();}
    return;
  }
  if(process.argv.includes("--clean-inventory")){try{for(const width of [320,1440])await runCleanInventory(browser,width);}finally{await browser.close();}return;}
  if(process.argv.includes('--model-rules')){
    // Cerebras and Mistral refuse an empty model: the exact ID is asked before the key goes out. Groq takes one ID,
    // filled in read-only; another method of the same provider gets the optional field back.
    const assert=require('node:assert/strict');
    const catalogue=JSON.parse(await fs.readFile(path.join(assets,'provider-access.json'),'utf8'));
    const of=(p,id)=>catalogue.providers[p].methods.find(m=>m.id===id);
    slots.find(p=>p.provider_key==='gemini').access.methods=[of('gemini','gemini_vault_api')];
    slots.push(slot('meta','Meta',[of('meta','meta_vault_api')]));
    slots.push(slot('grok','Grok',[of('grok','xai_vault_api')]));
    const other={id:'test_vault_api',flow:'vault_worker_api',nexus_mode:null,label_sk:'Skúšobný spôsob'};
    slots.push(slot('cerebras','Cerebras',[of('cerebras','cerebras_vault_api')]),slot('mistral','Mistral',[of('mistral','mistral_vault_api')]),
      slot('groq','Groq',[of('groq','groq_vault_api'),other]));
    const cases=[['grok','xai_vault_api','Presné ID modelu Grok',['','grok-','grok-.bad','groq-test','grok-qa/b','grok-qa b','grok-'+'x'.repeat(115)],'grok-'+'x'.repeat(114)],
      ['gemini','gemini_vault_api','Presné ID modelu Gemini',['','gemini-','models/gemini-test','gemini-a b','gemini-'+'a'.repeat(112)],'gemini-test'],
      ['cerebras','cerebras_vault_api','Presné ID modelu Cerebras',['','-x','a b'],'llama3.1-8b'],
      ['mistral','mistral_vault_api','Presné ID modelu Mistral',['','a b'],'mistral-small-latest']];
    try{
      for(const [provider,method,label,invalid,good] of cases){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:happy});
        try{
          await start(page);await choose(page,provider);
          await page.locator('.nx-wizard-ways input[value="key"]').check();
          const key=page.locator('.nx-wizard-k9 input[name=credential]:not(:disabled)');
          const model=page.locator('.nx-wizard-k9 input[name=model]');
          const submit=page.locator('.nx-wizard-k9 button[data-act=store]');
          const stores=()=>posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action==='store');
          await key.waitFor();
          assert.equal(await model.evaluate(m=>m.previousElementSibling.textContent),label);
          assert.equal(await model.evaluate(m=>m.required && !m.readOnly),true);
          for(const bad of invalid){
            await key.fill(KEY);await model.fill(bad);await submit.click();
            assert.equal(await key.inputValue(),'');assert.equal(stores().length,0,provider+' sent with model '+JSON.stringify(bad));
            assert.equal(await model.evaluate(m=>m===document.activeElement),true);
            assert.match(await page.locator('.nx-wizard-k9 .nx-wizard-status').textContent(),/presné ID/);
          }
          await model.fill(good);await key.fill(KEY);await submit.click();
          await page.waitForFunction(()=>(window.__connected || []).length>0);
          const sent=stores();
          assert.equal(sent.length,1);assert.equal(sent[0].access_method,method);assert.equal(sent[0].model,good);
          assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      }
      {
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:happy});
        try{
          await start(page);await choose(page,'meta');
          await page.locator('.nx-wizard-ways input[value="key"]').check();
          const form=page.locator('.nx-wizard-k9 form');
          const key=form.locator('input[name=credential]:not(:disabled)');
          const options=form.locator('select[name=model]');
          const submit=form.locator('[data-act=store]');
          const stores=()=>posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action==='store');
          await key.waitFor();
          const src=await fs.readFile(path.join(assets,'meta_api_native.py'),'utf8');
          const list=src.match(/^STANDARD_TEXT_MODELS = \{([^}]+)\}/m)?.[1];
          assert.ok(list);
          const models=JSON.parse('['+list+']').sort();
          assert.deepEqual(await choiceIds(options),models);
          assert.equal(await options.inputValue(),'');
          await key.fill(KEY);await submit.click();
          assert.equal(await key.inputValue(),'');assert.equal(stores().length,0);
          assert.equal(await options.evaluate(m=>m===document.activeElement),true);
          const wanted=models.at(-1);
          await options.selectOption(wanted);await key.fill(KEY);await submit.click();
          await page.waitForFunction(()=>(window.__connected || []).length>0);
          const sent=stores();
          assert.equal(sent.length,1);assert.equal(sent[0].access_method,'meta_vault_api');
          assert.equal(sent[0].model,wanted);assert.equal(sent[0].api_consent,true);
          assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
          console.log('PASS Gemini exact ID and Meta adapter model list, empty choice blocked, explicit selection stored.');
        }finally{await ctx.close();}
      }
      for(const [method,provider,bad,good] of [['xai_vault_api','grok','grok-/bad','grok-4.1-Qa_2'],
        ['gemini_vault_api','gemini','models/gemini-x','gemini-test'],['meta_vault_api','meta',null,'muse-ember']]){
        // An older account of a method with a model rule whose model K9 does not know (contract K3, M-12 point 2): it is
        // not verified and the row names "Zadať kľúč znova"; the new key needs the model given explicitly, nothing goes
        // out without it, the key field is emptied, and the chosen model goes as model and expected_model.
        const start={account_id:'acc-syntheticky-'+provider,provider,access_method:method,label:'Starší účet',state:'ready',generation:2,
          key_saved_at:'2026-12-07T19:00:00Z'};
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:rotatingK9(start)});
        try{
          const sent=action=>posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action===action);
          const until=async ok=>{for(let i=0;i<150 && !ok();i++)await page.waitForTimeout(100);assert.ok(ok());};
          const give=async(field,value)=>{if(await field.evaluate(f=>f.tagName)==='SELECT')await field.selectOption(value);else await field.fill(value);};
          await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
          await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
          await page.locator('.nx-wizard-providers button[data-provider="'+provider+'"]').click();
          const row=page.locator('.nx-wizard-accounts li').first();await row.waitFor();
          assert.match(await row.textContent(),/Tento účet nemá zvolený model, preto sa spojenie nedá overiť\. Model zvolíš v kroku „Zadať kľúč znova“, kde treba kľúč vložiť ešte raz\./);
          assert.equal(await row.locator('button[data-act=verify]').count(),0);assert.equal(await row.locator('[name=model]').count(),0);
          assert.equal(sent('verify').length,0);
          await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li button[data-act=rotate-open]')?.disabled===false,null,{timeout:15000});
          await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').first().click();
          const form=page.locator('form.nx-wizard-rotate');
          const key=form.locator('input[name=credential]:not(:disabled)');await key.waitFor();
          const rotateModel=form.locator('[name=model]');
          await key.fill(KEY);await form.locator('[data-act=rotate]').click();
          assert.equal(sent('rotate').length,0);assert.equal(await key.inputValue(),'');
          assert.equal(await rotateModel.evaluate(m=>m===document.activeElement),true);
          if(bad){await rotateModel.fill(bad);await key.fill(KEY);await form.locator('[data-act=rotate]').click();assert.equal(sent('rotate').length,0);}
          await give(rotateModel,good);await key.fill(KEY);await form.locator('[data-act=rotate]').click();
          await until(()=>sent('rotate').length===1);assert.equal(sent('rotate')[0].model,good);assert.equal(sent('rotate')[0].expected_model,good);
          // K9 names the pinned model after the rotate: exactly that model is verified with the new generation.
          await until(()=>sent('verify').length===1);
          assert.deepEqual([sent('verify')[0].expected_model,sent('verify')[0].expected_generation,'model' in sent('verify')[0]],[good,3,false]);
          await page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:15000});
          assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
          console.log('PASS older '+provider+' account without a known model (K3): not verified, the way named; the new key needs the explicit model, sent as model and expected_model, then verified with it.');
        }finally{await ctx.close();}
      }
      const {ctx,page,posts,errors}=await open(browser,1440,{k9:happy});
      try{
        await start(page);await choose(page,'groq');
        await page.locator('.nx-wizard-ways input[value="key"]').check();
        const key=page.locator('.nx-wizard-k9 input[name=credential]:not(:disabled)');
        const model=page.locator('.nx-wizard-k9 input[name=model]');
        const select=page.locator('.nx-wizard-k9 select[name=access_method]');
        const choice=page.locator('.nx-wizard-k9 form select[name=model]');
        const facts=async()=>({text:await model.isVisible(),textEnabled:await model.isEnabled(),choice:await choice.count(),
          label:await model.evaluate(m=>m.previousElementSibling.textContent)});
        // The choice offers exactly the models of the K9 Groq adapter, nothing is chosen for the owner.
        await key.waitFor();
        assert.equal(await choice.count(),1);
        assert.deepEqual(await choiceIds(choice),await groqAdapterModels());
        assert.equal(await choice.inputValue(),'');
        assert.equal(await model.isVisible(),false);
        await select.selectOption('test_vault_api');
        assert.deepEqual(await facts(),{text:true,textEnabled:true,choice:0,label:'Model (nepovinné)'});
        await select.selectOption('groq_vault_api');
        assert.equal(await choice.count(),1);assert.equal(await model.isVisible(),false);
        await key.fill(KEY);await page.locator('.nx-wizard-k9 button[data-act=store]').click();
        const stores=()=>posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action==='store');
        assert.equal(stores().length,0);assert.equal(await key.inputValue(),'');
        assert.equal(await choice.evaluate(m=>m===document.activeElement),true);
        await choice.selectOption('openai/gpt-oss-120b');
        await key.fill(KEY);await page.locator('.nx-wizard-k9 button[data-act=store]').click();
        await page.waitForFunction(()=>(window.__connected || []).length>0);
        const sent=stores();
        assert.equal(sent.length,1);assert.equal(sent[0].access_method,'groq_vault_api');assert.equal(sent[0].model,'openai/gpt-oss-120b');
        assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
      }finally{await ctx.close();}
      {
        // A consent wording older than the broker's is said in words and the form is drawn again with the current text.
        const stale=(body,st)=>body.action==='store' ? {status:409,json:{error:'consent_stale'}} : happy(body,st);
        const {ctx,page,errors}=await open(browser,1440,{k9:stale});
        try{
          await start(page);await choose(page,'mistral');
          await page.locator('.nx-wizard-ways input[value="key"]').check();
          const key=page.locator('.nx-wizard-k9 input[name=credential]:not(:disabled)');
          await key.waitFor();
          await page.locator('.nx-wizard-k9 input[name=model]').fill('mistral-small-latest');
          await key.fill(KEY);await page.locator('.nx-wizard-k9 button[data-act=store]').click();
          await page.waitForFunction(()=>/Text súhlasu sa medzitým zmenil/.test(document.querySelector('.nx-wizard-way [role=alert]')?.textContent || ''),null,{timeout:5000});
          assert.equal(await key.inputValue(),'');assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      }
      console.log('PASS model rules: Cerebras and Mistral stop locally without a valid exact ID (key cleared, nothing sent) and send the typed ID; Groq offers exactly the K9 adapter models with nothing chosen, blocks an empty choice, gives the optional field back for another method and sends the chosen ID; consent_stale is said in words');
    }finally{await browser.close();}
    return;
  }
  if(process.argv.includes('--connect')){
    // K9 interface V2 (2001358): a saved key without its place offers "Pripojiť" (action connect); for xAI with the
    // owner's identity confirmation, which goes only as the sentence K9 gave and only with the box checked. After a
    // connect the verify of K3 follows once; "connected" only with connection_id; refusals in words, nothing resent.
    const assert=require('node:assert/strict');
    const xai={id:'xai_vault_api',flow:'vault_worker_api',nexus_mode:null,label_sk:'xAI API cez trezor'};
    slots.push(slot('grok','Grok',[xai]));
    const IDENT=consentEntry('k9-xai-identita-2','sk','Potvrdzujem, že tento kľúč xAI smiem používať (je môj alebo mi ho na to poskytla firma, za ktorú konám). Nexus z neho vytvorí softvérového agenta Grok API, ktorý bude konať len na môj pokyn a pod mojou správou. Kľúč nikomu inému nedávam k dispozícii. Volania s týmto kľúčom účtuje xAI na účet, ku ktorému kľúč patrí, a kľúč používam len v rozsahu, v akom ho smiem používať.');
    const NEXT=consentEntry('k9-xai-identita-3','sk','Syntetické nové znenie potvrdenia identity pre skúšku.');
    const W={unbound:'Kľúč je uložený, ale účet ešte nie je pripojený k agentovi. Pripojíš ho tlačidlom „Pripojiť“, potom sa spojenie overí.',
      notConnected:'Účet ešte nie je pripojený, preto sa spojenie neoverovalo. Poskytovateľ nebol volaný. Najprv ho pripoj tlačidlom „Pripojiť“.',
      missing:'Pri kľúči xAI najprv zaškrtni potvrdenie pri tlačidle „Pripojiť“. Nič sa nezapísalo.',
      stale:'Znenie potvrdenia sa medzitým zmenilo. Nič sa nezapísalo. Prečítaj si nové znenie, potvrď ho a účet pripoj znova.',
      instance:'Tento účet bol pripojený v inom trezore Nexusu (napríklad pred obnovou zo zálohy), preto ho tu nemožno pripojiť. Nič sa nezapísalo. Pridaj kľúč ako nový účet.',
      consent:'K tomuto kľúču chýba platný záznam súhlasu z uloženia, preto sa účet nepripojil. Nič sa nezapísalo. Vlož kľúč znova cez „Zadať kľúč znova“.',
      unsure:'Nepodarilo sa zistiť, či sa účet pripojil. Nič sa znova neodoslalo. Skús to o chvíľu a skontroluj stav účtu v zozname.',
      unread:'Znenie potvrdenia sa nepodarilo načítať, preto sa účet xAI zatiaľ nedá pripojiť. Skús to o chvíľu.',
      unknown:'Nepodarilo sa zistiť, či Nexus vie tento účet pripojiť, preto je tlačidlo „Pripojiť“ zatiaľ neaktívne. Kľúč ostáva uložený v trezore. Zatvor sprievodcu a skús to o chvíľu.'};
    const acc=(provider,extra={})=>({account_id:'acc-syntheticky-'+provider,provider,access_method:provider==='grok' ? 'xai_vault_api' : vaultApi.id,
      label:'Syntetický '+provider,state:'key_saved',key_saved_at:'2026-12-13T09:00:00Z',generation:4,model:null,
      effective_model:{id:'model-x',origin:'adapter',listed:null},confirmed_model:'model-x',model_stale:false,model_unconfirmed:false,...extra});
    const isX=a=>a?.provider==='grok';
    // A broker of interface V2 in the console route: identity_text, connect, result, list, status, verify and store.
    const v2=(start,o={})=>Object.assign(async(body,st)=>{
      st.receipts=st.receipts || {};
      if(!st.seeded){st.seeded=true;if(start)for(const one of [].concat(start))st.accounts.push(structuredClone(one));}
      const a=st.accounts.find(x=>x.account_id===body.account_id);const ident=st.ident || o.ident || IDENT;
      if(body.action==='list')return {json:{accounts:st.hidePlace ? st.accounts.map(({connection_id,...x})=>x) : st.accounts}};
      if(body.action==='identity_text' && o.identErr)return {status:503,json:{error:'unavailable'}};
      if(body.action==='identity_text')return o.old ? {status:400,json:{error:'invalid_request'}} : {json:ident};
      if(body.action==='result'){st.results=(st.results || 0)+1;
        if(o.receipt){const r=o.receipt(st,st.receipts[body.request_id],body);if(r!==undefined)return r;}
        return {json:st.receipts[body.request_id] || {state:'unknown'}};}
      if(body.action==='connect'){
        st.connects=(st.connects || 0)+1;
        if(o.connectDelay)await new Promise(r=>setTimeout(r,o.connectDelay));
        if(o.hidePlace)st.hidePlace=true;
        if(o.staleOnce && st.connects===1){st.ident=NEXT;return {status:409,json:{error:'identity_confirm_stale'}};}
        if(o.refuse)return {status:o.refuse[0],json:{error:o.refuse[1]}};
        if(!a || a.connection_id || a.generation!==body.expected_generation)return {status:409,json:{error:'conflict'}};
        if(isX(a)){
          if(!body.identity_confirm)return {status:400,json:{error:'identity_confirm_required'}};
          const c=body.identity_confirm;
          if(c.version!==ident.version || c.lang!==ident.lang || c.sha256!==ident.sha256)return {status:409,json:{error:'identity_confirm_stale'}};
        }else if('identity_confirm' in body)return {status:400,json:{error:'invalid_request'}};
        a.connection_id='conn-'+a.account_id;
        const answer={account_id:a.account_id,generation:a.generation,state:a.state,bound:true};
        st.receipts[body.request_id]=answer;
        if(o.abortConnect && st.connects===1)return 'abort';
        return {json:answer};
      }
      if(body.action==='store'){
        const n={...acc(body.provider),account_id:crypto.randomUUID(),access_method:body.access_method,label:body.label,generation:1};
        if(body.model)Object.assign(n,{model:body.model,effective_model:{id:body.model,origin:'pinned',listed:null},confirmed_model:body.model});
        if(isX(n) && body.identity_confirm){const c=body.identity_confirm;
          if(c.sha256!==ident.sha256)return {status:409,json:{error:'identity_confirm_stale'}};n.connection_id='conn-'+n.account_id;}
        st.accounts.push(n);
        const answer={account_id:n.account_id,provider:n.provider,access_method:n.access_method,label:n.label,state:'key_saved',
          key_saved_at:n.key_saved_at,generation:1};
        st.receipts[body.request_id]=answer;return {json:answer};
      }
      if(body.action==='rotate'){st.rotates=(st.rotates || 0)+1;
        if(o.rotateDelay)await new Promise(r=>setTimeout(r,o.rotateDelay));
        if(!a || a.generation!==body.expected_generation)return {status:409,json:{error:'conflict'}};
        a.generation++;a.state='key_saved';delete a.connection_id;
        const answer={account_id:a.account_id,state:'key_saved',generation:a.generation};st.receipts[body.request_id]=answer;return {json:answer};}
      if(body.action==='verify'){st.verifyCalls++;
        if(o.verifyDelay && !st.verifyDelayed){st.verifyDelayed=true;await new Promise(r=>setTimeout(r,o.verifyDelay));}
        if(o.verifyAbort){a.state='ready';st.receipts[body.request_id]={account_id:a.account_id,state:'ready',model:a.effective_model.id,model_origin:'adapter',revision:a.revision+1};return 'abort';}
        if(o.verifyRefuse)return {status:409,json:{error:o.verifyRefuse}};
        if(isX(a) && !a.connection_id)return {status:409,json:{error:'not_connected'}};
        if('expected_revision' in body && body.expected_revision!==a.revision)return {status:409,json:{error:'stale_revision',revision:a.revision}};
        // A -> B -> A while the probe runs: the same model again, a newer revision (K9 a2cdf688).
        if(o.bumpRevision)a.revision++;
        a.state='verifying';st.receipts[body.request_id]={account_id:a.account_id,state:'ready',model:a.effective_model.id,model_origin:'adapter',revision:body.expected_revision ?? null};
        return {json:{account_id:a.account_id,state:'verifying'}};}
      if(body.action==='status'){if(a.state==='verifying')a.state='ready';return {json:{...a,verified_at:'2026-12-13T09:00:05Z'}};}
      return {status:400,json:{error:'invalid_request'}};
    },{v2:true});
    const sentOf=posts=>action=>posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action===action);
    const said=page=>page.evaluate(()=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent || '');
    const openRow=async(page,provider)=>{
      await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
      await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
      await page.locator('.nx-wizard-providers button[data-provider="'+provider+'"]').click();
      const row=page.locator('.nx-wizard-accounts li').first();await row.waitFor();return row;
    };
    const connected=page=>page.waitForFunction(()=>(window.__connected || []).length>0,null,{timeout:15000});
    const scenarios={
      async plain(browser,mutate){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini')),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');
          assert.ok((await row.textContent()).includes(W.unbound));
          assert.equal(await row.locator('button[data-act=verify]').count(),0);
          assert.equal(await row.locator('input[type=checkbox]').count(),0);
          await row.locator('button[data-act=connect]').click();
          await connected(page);
          const c=sent('connect');assert.equal(c.length,1);
          assert.deepEqual(Object.keys(c[0]).sort(),['account_id','action','expected_generation','request_id']);
          assert.equal(c[0].expected_generation,4);
          const v=sent('verify');assert.equal(v.length,1);
          assert.deepEqual([v[0].expected_generation,v[0].expected_model,'model' in v[0]],[4,'model-x',false]);
          assert.equal(await said(page),'Účet je pripojený.');assert.equal(errors.length,0);
          // After the last redraw the focus is on the first active control of the account's row (round 2, finding 4).
          // Wait for it explicitly (up to 3 s): the status text can be shown a frame before the focus moves (Integrátor,
          // run without network 13. 12.); a focus that never arrives still fails below with the real target.
          await page.waitForFunction(()=>{const a=document.activeElement;
            return a?.dataset?.act==='verify' && a.closest('li')?.dataset.account==='acc-syntheticky-gemini';},null,{timeout:3000}).catch(()=>{});
          const focus=await page.evaluate(()=>{const a=document.activeElement;return [a?.dataset?.act || null,a?.closest('li')?.dataset.account || null,a?.tagName || null,a?.className || null];});
          assert.deepEqual(focus.slice(0,2),['verify','acc-syntheticky-gemini'],'focus '+JSON.stringify(focus));
        }finally{await ctx.close();}
      },
      async xai(browser,mutate){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('grok')),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'grok');
          const box=row.locator('label.nx-wizard-identity');
          assert.equal(await box.locator('span').textContent(),IDENT.text);
          assert.equal(await box.locator('input[type=checkbox]').isChecked(),false);
          await row.locator('button[data-act=connect]').click();
          await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,W.missing,{timeout:5000});
          assert.equal(sent('connect').length,0);
          await page.locator('.nx-wizard-accounts li label.nx-wizard-identity input').check();
          await page.locator('.nx-wizard-accounts li button[data-act=connect]').click();
          await connected(page);
          const c=sent('connect');assert.equal(c.length,1);
          assert.deepEqual(c[0].identity_confirm,{version:IDENT.version,lang:IDENT.lang,sha256:IDENT.sha256});
          assert.equal(sent('verify').length,1);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async stale(browser,mutate){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('grok'),{staleOnce:true}),mutate});const sent=sentOf(posts);
        try{
          await openRow(page,'grok');
          await page.locator('.nx-wizard-accounts li label.nx-wizard-identity input').check();
          await page.locator('.nx-wizard-accounts li button[data-act=connect]').click();
          await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,W.stale,{timeout:5000});
          const box=page.locator('.nx-wizard-accounts li label.nx-wizard-identity');
          await page.waitForFunction(t=>document.querySelector('.nx-wizard-accounts li label.nx-wizard-identity span')?.textContent===t,NEXT.text,{timeout:5000});
          assert.equal(await box.locator('input').isChecked(),false);assert.equal(sent('verify').length,0);
          await box.locator('input').check();
          await page.locator('.nx-wizard-accounts li button[data-act=connect]').click();
          await connected(page);
          const c=sent('connect');assert.equal(c.length,2);assert.equal(c[1].identity_confirm.sha256,NEXT.sha256);
          assert.notEqual(c[0].request_id,c[1].request_id);assert.equal(sent('verify').length,1);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async refusals(browser,mutate){
        for(const [code,words] of [['instance_changed',W.instance],['consent_required',W.consent]]){
          const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini'),{refuse:[code==='consent_required' ? 400 : 409,code]}),mutate});
          const sent=sentOf(posts);
          try{
            const row=await openRow(page,'gemini');await row.locator('button[data-act=connect]').click();
            await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,words,{timeout:5000});
            assert.equal(sent('connect').length,1);assert.equal(sent('verify').length,0);
            assert.equal(await page.evaluate(()=>(window.__connected || []).length),0);assert.equal(errors.length,0);
          }finally{await ctx.close();}
        }
      },
      async lost(browser,mutate){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini'),{abortConnect:true}),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');await row.locator('button[data-act=connect]').click();
          await connected(page);
          const c=sent('connect'),r=sent('result');
          assert.equal(c.length,1);assert.ok(r.some(x=>x.request_id===c[0].request_id));
          assert.equal(sent('verify').length,1);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async old(browser,mutate){
        // A broker before V2: no "Pripojiť"; a ready account without a place is never called connected.
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini',{state:'ready'}),{old:true}),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');
          assert.equal(await row.locator('button[data-act=connect]').count(),0);
          assert.equal(await row.locator('.nx-wizard-state').textContent(),'Kľúč je uložený v trezore');
          await row.locator('button[data-act=verify]').click();
          await page.waitForFunction(()=>document.querySelector('.nx-wizard-accounts li .nx-wizard-state')?.textContent!=='Overuje sa spojenie' &&
            !/Overujem/.test(document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent || ''),null,{timeout:15000});
          assert.equal(sent('verify').length,1);assert.equal(sent('connect').length,0);
          assert.equal(await page.evaluate(()=>(window.__connected || []).length),0);
          assert.notEqual(await said(page),'Účet je pripojený.');assert.equal(errors.length,0);
        }finally{await ctx.close();}
        // A new key with the broker before V2: its faithful answers name no place, the key is verified (K3) and the
        // account is never called connected.
        const {ctx:ctx2,page:page2,posts:posts2,errors:errors2}=await open(browser,1440,{k9:v2(null,{old:true}),mutate});const sent2=sentOf(posts2);
        try{
          await page2.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
          await page2.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
          await page2.locator('.nx-wizard-providers button[data-provider="gemini"]').click();
          const key=page2.locator('.nx-wizard-k9 input[name=credential]:not(:disabled)');await key.waitFor();
          await key.fill(KEY);await page2.locator('.nx-wizard-k9 button[data-act=store]').click();
          await page2.waitForFunction(()=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent==='Kľúč je uložený v trezore.',null,{timeout:15000});
          assert.equal(sent2('store').length,1);assert.equal(sent2('verify').length,1);assert.equal(sent2('connect').length,0);
          assert.equal(await page2.locator('.nx-wizard-accounts li button[data-act=connect]').count(),0);
          assert.equal(await page2.evaluate(()=>(window.__connected || []).length),0);
          assert.equal(await secretSeen(page2,KEY),false);assert.equal(errors2.length,0);
        }finally{await ctx2.close();}
      },
      async notConnected(browser,mutate){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('grok',{state:'ready',connection_id:'conn-x'}),{verifyRefuse:'not_connected'}),mutate});
        const sent=sentOf(posts);
        try{
          const row=await openRow(page,'grok');await row.locator('button[data-act=verify]').click();
          await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,W.notConnected,{timeout:5000});
          assert.equal(sent('verify').length,1);assert.equal(await page.evaluate(()=>(window.__connected || []).length),0);
          assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async revision(browser,mutate){
        // K9 a2cdf688: the verify carries the revision of the row; a newer one at the end (A -> B -> A) is not this verify.
        const start=acc('gemini',{state:'ready',connection_id:'conn-g',revision:3});
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(start,{bumpRevision:true}),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');await row.locator('button[data-act=verify]').click();
          await page.waitForFunction(()=>/^Nastavenie sa medzitým zmenilo/.test(document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent || ''),null,{timeout:15000});
          const v=sent('verify');assert.equal(v.length,1);assert.equal(v[0].expected_revision,3);
          assert.equal(await page.evaluate(()=>(window.__connected || []).length),0);assert.equal(errors.length,0);
        }finally{await ctx.close();}
        const {ctx:ctx2,page:page2,posts:posts2,errors:errors2}=await open(browser,1440,{k9:v2(start,{verifyRefuse:'stale_revision'}),mutate});
        try{
          const row=await openRow(page2,'gemini');await row.locator('button[data-act=verify]').click();
          await page2.waitForFunction(()=>/^Model tohto účtu sa medzitým zmenil/.test(document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent || ''),null,{timeout:15000});
          await page2.waitForTimeout(300);
          assert.equal(sentOf(posts2)('verify').length,1);assert.equal(await page2.evaluate(()=>(window.__connected || []).length),0);
          assert.equal(errors2.length,0);
        }finally{await ctx2.close();}
      },
      async store(browser,mutate){
        for(const confirm of [true,false]){
          const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(null),mutate});const sent=sentOf(posts);
          try{
            await page.evaluate(()=>window.nxAgentWizard.open({origin:document.getElementById('test-opener'),way:'key'}));
            await page.waitForFunction(()=>document.querySelector('dialog.nx-wizard[open] .nx-wizard-body h3'),null,{timeout:5000});
            await page.locator('.nx-wizard-providers button[data-provider="grok"]').click();
            const key=page.locator('.nx-wizard-k9 input[name=credential]:not(:disabled)');await key.waitFor();
            const box=page.locator('.nx-wizard-k9 form label.nx-wizard-identity');
            assert.equal(await box.locator('span').textContent(),IDENT.text);
            if(confirm)await box.locator('input').check();
            await page.locator('.nx-wizard-k9 input[name=model]').fill('grok-4');
            await key.fill(KEY);await page.locator('.nx-wizard-k9 button[data-act=store]').click();
            const s=()=>sent('store');
            for(let i=0;i<100 && !s().length;i++)await page.waitForTimeout(50);
            assert.equal(s().length,1);
            if(confirm){
              assert.deepEqual(s()[0].identity_confirm,{version:IDENT.version,lang:IDENT.lang,sha256:IDENT.sha256});
              await connected(page);assert.equal(sent('verify').length,1);
            }else{
              assert.equal('identity_confirm' in s()[0],false);
              await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,W.unbound,{timeout:5000});
              await page.locator('.nx-wizard-accounts li button[data-act=connect]').waitFor();
              assert.equal(sent('verify').length,0);
            }
            assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
          }finally{await ctx.close();}
        }
      },
      async foreign(browser,mutate){
        // An answer of connect that did not arrive and a receipt that is not this click's: another account, another
        // generation, or no receipt at all. The list shows the place (another action may have made it), yet nothing is
        // verified or called connected; the end stays unknown (R7 2001358, finding 1).
        const variants={account:(st,r)=>r ? {json:{...r,account_id:'acc-ine'}} : undefined,
          generation:(st,r)=>r ? {json:{...r,generation:r.generation+1}} : undefined,
          none:()=> 'abort'};
        for(const [kind,receipt] of Object.entries(variants)){
          const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini'),{abortConnect:true,receipt}),mutate});const sent=sentOf(posts);
          try{
            const row=await openRow(page,'gemini');await row.locator('button[data-act=connect]').click();
            await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,W.unsure,{timeout:5000});
            await page.waitForTimeout(400);
            // The list shows the place (another action may have made it): the row stays held, no verify, no new key.
            const line=page.locator('.nx-wizard-accounts li').first();
            assert.equal(await line.locator('button[data-act=connect-settle]').count(),1,kind);
            assert.equal(await line.locator('button[data-act=verify]').count(),0,kind);
            assert.equal(await line.locator('button[data-act=rotate-open]').isDisabled(),true,kind);
            const before=sent('result').length;
            await line.locator('button[data-act=connect-settle]').click();
            for(let i=0;i<80 && sent('result').length===before;i++)await page.waitForTimeout(25);
            await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,W.unsure,{timeout:5000});
            assert.equal(sent('result').length,before+1,kind);
            assert.equal(sent('connect').length,1,kind);assert.equal(sent('verify').length,0,kind);
            assert.ok(sent('result').every(x=>x.request_id===sent('connect')[0].request_id),kind);
            assert.equal(await page.evaluate(()=>(window.__connected || []).length),0,kind);assert.equal(errors.length,0,kind);
          }finally{await ctx.close();}
        }
      },
      async settle(browser,mutate){
        // The end of a connect is not known and the list shows no place: the row offers "Zistiť stav", which asks the
        // receipt of the same request_id and never sends a second connect; the receipt then starts the one verify.
        const receipt=(st,r)=>{if(st.results===1)return 'abort';st.hidePlace=false;return undefined;};
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini'),{abortConnect:true,hidePlace:true,receipt}),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');await row.locator('button[data-act=connect]').click();
          const ask=page.locator('.nx-wizard-accounts li button[data-act=connect-settle]');await ask.waitFor({timeout:5000});
          assert.equal(await page.locator('.nx-wizard-accounts li button[data-act=connect]').count(),0);
          assert.equal(await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').isDisabled(),true);
          assert.equal(await said(page),W.unsure);assert.equal(sent('verify').length,0);
          await ask.click();await connected(page);
          const c=sent('connect'),r=sent('result');assert.equal(c.length,1);assert.equal(r.length,2);
          assert.ok(r.every(x=>x.request_id===c[0].request_id));assert.equal(sent('verify').length,1);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async receiptRevision(browser,mutate){
        // The answer to verify did not arrive; its receipt names another revision than the row (A -> B -> A): the list
        // shows ready on the same model and generation, yet it is not this verify.
        const start=acc('gemini',{state:'ready',connection_id:'conn-g',revision:3});
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(start,{verifyAbort:true}),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');await row.locator('button[data-act=verify]').click();
          await page.waitForFunction(()=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent==='Odpoveď na overenie neprišla.',null,{timeout:15000});
          assert.equal(sent('verify').length,1);assert.equal(sent('verify')[0].expected_revision,3);
          assert.equal(await page.evaluate(()=>(window.__connected || []).length),0);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async overlap(browser,mutate){
        // A rotate in flight takes the account: "Pripojiť" sends nothing until it ends (R7 2001358, finding 2).
        {const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini'),{rotateDelay:1500}),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');await row.locator('button[data-act=rotate-open]').click();
          const key=row.locator('form.nx-wizard-rotate input[name=credential]:not(:disabled)');await key.waitFor();
          await key.fill(KEY);await row.locator('form.nx-wizard-rotate button[data-act=rotate]').click();
          for(let i=0;i<40 && !sent('rotate').length;i++)await page.waitForTimeout(25);
          assert.equal(sent('rotate').length,1);
          await page.locator('.nx-wizard-accounts li button[data-act=connect]').first().click({force:true,timeout:1000}).catch(()=>{});
          await page.waitForTimeout(1800);
          assert.equal(sent('connect').length,0);assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
        }finally{await ctx.close();}}
        // A connect in flight takes the account across its redraws: no new key goes in meanwhile.
        {const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini'),{connectDelay:1500}),mutate});const sent=sentOf(posts);
        try{
          const row=await openRow(page,'gemini');await row.locator('button[data-act=connect]').click();
          await page.waitForFunction(()=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent==='Pripája sa…',null,{timeout:5000});
          assert.equal(await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').isDisabled(),true);
          assert.equal(await page.locator('.nx-wizard-accounts li button[data-act=connect]').count(),0);
          assert.ok((await page.locator('.nx-wizard-accounts li').first().textContent()).includes('Pripája sa…'));
          // No active control in the row: the focus is on the sentence that says what happens (round 2, finding 4).
          assert.equal(await page.evaluate(()=>document.activeElement===document.querySelector('.nx-wizard-way > .nx-wizard-status')),true);
          await connected(page);assert.equal(sent('connect').length,1);assert.equal(sent('rotate').length,0);assert.equal(errors.length,0);
        }finally{await ctx.close();}}
      },
      async closed(browser,mutate){
        // The wizard closed while connect is out (round 2, finding 2): the request is followed to its end. Opened again
        // meanwhile, the row says "Pripája sa…" and offers no connect and no new key; then it shows K9's end: a place
        // (verify offered, nothing sent by itself) or an end not known ("Zistiť stav" for the same request_id).
        for(const kind of ['answered','unknown']){
          const o=kind==='answered' ? {connectDelay:1500} : {connectDelay:1500,abortConnect:true,receipt:()=> 'abort'};
          const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('gemini'),o),mutate});const sent=sentOf(posts);
          try{
            const row=await openRow(page,'gemini');await row.locator('button[data-act=connect]').click();
            await page.waitForFunction(()=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent==='Pripája sa…',null,{timeout:5000});
            await page.evaluate(()=>window.nxAgentWizard.close());
            const again=await openRow(page,'gemini');
            assert.equal(await again.locator('button[data-act=connect]').count(),0,kind);
            assert.equal(await again.locator('button[data-act=rotate-open]').isDisabled(),true,kind);
            assert.ok((await again.textContent()).includes('Pripája sa…'),kind);
            if(kind==='answered'){
              const check=page.locator('.nx-wizard-accounts li button[data-act=verify]');await check.waitFor({timeout:5000});
              assert.equal(await check.isDisabled(),false);
              assert.equal(await page.locator('.nx-wizard-accounts li button[data-act=rotate-open]').isDisabled(),false);
              assert.equal(sent('verify').length,0);
            }else{
              const ask=page.locator('.nx-wizard-accounts li button[data-act=connect-settle]');await ask.waitFor({timeout:5000});
              assert.ok((await page.locator('.nx-wizard-accounts li').first().textContent()).includes(W.unsure));
              const before=sent('result').length;await ask.click();
              for(let i=0;i<80 && sent('result').length===before;i++)await page.waitForTimeout(25);
              assert.equal(sent('result').length,before+1);
              assert.ok(sent('result').every(x=>x.request_id===sent('connect')[0].request_id));assert.equal(sent('verify').length,0);
            }
            assert.equal(sent('connect').length,1,kind);assert.equal(errors.length,0,kind);
          }finally{await ctx.close();}
        }
      },
      async verifyHold(browser,mutate){
        // After a place the account stays taken until its verify ends (round 2, finding 3): K9's list read for another
        // account meanwhile draws the row from the list, yet no verify and no new key of it can start.
        const one=acc('gemini'),two=acc('gemini',{account_id:'acc-syntheticky-gemini-2',label:'Syntetický gemini 2'});
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2([one,two],{verifyDelay:1500}),mutate});const sent=sentOf(posts);
        try{
          await openRow(page,'gemini');
          const rowOf=id=>page.locator('.nx-wizard-accounts li[data-account="'+id+'"]');
          await rowOf(one.account_id).locator('button[data-act=connect]').click();
          for(let i=0;i<80 && !sent('verify').length;i++)await page.waitForTimeout(25);
          assert.equal(sent('verify').length,1);
          await rowOf(two.account_id).locator('button[data-act=connect]').click();
          const first=rowOf(one.account_id);
          await first.locator('button[data-act=verify]').waitFor({timeout:1200});
          assert.equal(await first.locator('button[data-act=verify]').isDisabled(),true);
          assert.equal(await first.locator('button[data-act=rotate-open]').isDisabled(),true);
          await page.waitForFunction(()=>(window.__connected || []).length>=2,null,{timeout:15000});
          assert.equal(sent('connect').length,2);assert.equal(sent('verify').length,2);
          assert.equal(sent('verify').filter(v=>v.account_id===one.account_id).length,1);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async uncheck(browser,mutate){
        // The box unchecked while the hash of the sentence runs: no confirmation goes, nothing is sent (finding 3).
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc('grok')),mutate});const sent=sentOf(posts);
        try{
          await openRow(page,'grok');
          await page.evaluate(()=>{const d=crypto.subtle.digest.bind(crypto.subtle);
            crypto.subtle.digest=(...a)=>new Promise(r=>setTimeout(()=>r(d(...a)),700));});
          const box=page.locator('.nx-wizard-accounts li label.nx-wizard-identity input');await box.check();
          await page.locator('.nx-wizard-accounts li button[data-act=connect]').click();
          await box.uncheck();
          await page.waitForFunction(w=>document.querySelector('.nx-wizard-way > .nx-wizard-status')?.textContent===w,W.missing,{timeout:5000});
          assert.equal(sent('connect').length,0);assert.equal(errors.length,0);
        }finally{await ctx.close();}
      },
      async identityDown(browser,mutate){
        // identity_text answered 503: K9 did not say it knows connect, "Pripojiť" stays inactive with its reason.
        for(const provider of ['gemini','grok']){
          const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc(provider),{identErr:true}),mutate});const sent=sentOf(posts);
          try{
            const row=await openRow(page,provider);const go=row.locator('button[data-act=connect]');
            assert.equal(await go.isDisabled(),true,provider);
            const why=await go.getAttribute('aria-describedby');assert.ok(why,provider);
            assert.equal(await page.evaluate(id=>document.getElementById(id)?.textContent,why),provider==='grok' ? W.unread : W.unknown);
            await go.click({force:true,timeout:1000}).catch(()=>{});await page.waitForTimeout(200);
            assert.equal(sent('connect').length,0,provider);assert.equal(sent('verify').length,0,provider);assert.equal(errors.length,0,provider);
          }finally{await ctx.close();}
        }
      }
    };
    // K9_V2_SRC: the foundation directory of a K9 V2 broker (k9_broker.identity_text, shape, identity_of); the wizard then
    // shows the broker's own sentence and each connect it sends is checked by the broker.
    if(process.env.K9_V2_SRC)scenarios.contract=async(browser)=>{
      const dir=process.env.K9_V2_SRC,live=broker({op:'identity'},dir);
      for(const provider of ['grok','gemini']){
        const {ctx,page,posts,errors}=await open(browser,1440,{k9:v2(acc(provider),{ident:live})});const sent=sentOf(posts);
        try{
          const row=await openRow(page,provider);
          if(provider==='grok'){assert.equal(await row.locator('label.nx-wizard-identity span').textContent(),live.text);
            await row.locator('label.nx-wizard-identity input').check();}
          await row.locator('button[data-act=connect]').click();await connected(page);
          const c=sent('connect');assert.equal(c.length,1);
          assert.deepEqual(broker({op:'connect',data:c[0]},dir),{ok:true});
          if(provider==='grok')assert.equal(c[0].identity_confirm.version,live.version);
          assert.equal(errors.length,0);
        }finally{await ctx.close();}
      }
      console.log('connect contract with broker identity '+live.version);
    };
    const mutants=[
      ['the local identity guard',"if(box && !confirm){","if(false){",'xai'],
      ['connected without a place',"const isConnected=item=>item?.state==='ready' && bound(item);","const isConnected=item=>item?.state==='ready';",'old'],
      ['identity not sent with connect',"if(confirm)data.identity_confirm=confirm;","",'xai'],
      ['Pripojiť without K9 V2',"const connectable=item=>s.connect!==false && s.connect!==undefined && !bound(item)","const connectable=item=>!bound(item)",'old'],
      ['a key without a place verified after the store',"if(connectable(fresh)){","if(false){",'store'],
      ['the revision not compared at the end',"  (target.revision===null || revisionOf(item)===target.revision);","  true;",'revision'],
      ['expected_revision not sent',"if(revision!==null)data.expected_revision=revision;","",'revision'],
      ['the identity sentence not read again',"s.identity=identity.why ? null : identity;","s.identity=s.identity || (identity.why ? null : identity);",'stale'],
      ['a receipt of another account or generation taken',"if(ownConnect(receipt.body,id,generation))return {body:receipt.body};","if(receipt.body?.account_id)return {body:{...receipt.body,account_id:id,generation}};",'foreign'],
      ['an unknown end taken from the list',"if(answer.body?.bound===true){\n      if(!s.accountsRead)","if(answer.body?.bound===true || (answer.uncertain && bound(fresh))){\n      if(!s.accountsRead)",'foreign'],
      ['an unknown end offers a new connect',"  else if(wait){\n","  else if(false){\n",'settle'],
      ['a place in the list ends the wait',"const id=item.account_id,locked=busy.has(id),wait=pendingConnect.get(id);","const id=item.account_id,locked=busy.has(id),wait=bound(item) ? undefined : pendingConnect.get(id);",'foreign'],
      ['connect recorded only after its answer',"  pendingConnect.set(id,{rid,generation,sending:true});\n","",'closed'],
      ['the end of a closed wizard dropped',"    if(pendingConnect.get(id)?.rid===rid){","    if(live(mine) && pendingConnect.get(id)?.rid===rid){",'closed'],
      ['the account free before its verify ends',"      try{await verify(id,fresh.generation,host,mine,modelOf(fresh));}","      busy.delete(id);try{await verify(id,fresh.generation,host,mine,modelOf(fresh));}",'verifyHold'],
      ['the focus not kept after the verify',"keyFormRedraw(host);if(words)status(host,words,alert);keepFocus(host,id);","keyFormRedraw(host);if(words)status(host,words,alert);",'plain'],
      ['the late consent text takes the focus back to the key',"if(!form.contains(at) && !(host.contains(at) && at!==host))key.focus","if(!form.contains(at))key.focus",'plain'],
      ['the receipt revision not compared',"(target.revision===null || ended.revision===target.revision) && onTarget(row,target)","onTarget(row,target)",'receiptRevision'],
      ['connect while a rotate runs',"if(go.disabled || off || busy.has(id))return;","if(go.disabled || off)return;",'overlap'],
      ['rotate open while connect runs',"if(item.state==='verifying' || vaultDown || locked || wait)again.disabled=true;","if(item.state==='verifying' || vaultDown)again.disabled=true;",'overlap'],
      ['the box not read again after the hash',"if(!check.checked || !wrap.isConnected)return null;","",'uncheck'],
      ['Pripojiť on an unknown K9',"s.connect=identity.absent ? false : identity.why ? 'unknown' : true;","s.connect=!identity.absent;",'identityDown']];
    const failures=[];
    try{
      for(const [name,run] of Object.entries(scenarios)){
        try{await run(browser,null);console.log('PASS connect '+name);}catch(err){failures.push(name+': '+String(err.message || err).split('\n')[0]);}
      }
      const src=await fs.readFile(path.join(assets,'agent-wizard.js'),'utf8');let caught=0;
      for(const [name,from,to,scenario] of mutants){
        if(src.split(from).length!==2){failures.push('mutant anchor missing: '+name);continue;}
        try{new (require('node:vm').Script)(src.replace(from,to));}catch{failures.push('mutant does not compile: '+name);continue;}
        try{await scenarios[scenario](browser,code=>code.replace(from,to));failures.push('mutant not caught: '+name);}
        // Caught only by a check of the scenario (an assertion or a wait that ran out), never by any other error.
        catch(err){if(err?.name==='AssertionError' || /Timeout/.test(err?.name || '') || /Timeout \d+ms exceeded/.test(String(err?.message)))caught++;
          else failures.push('mutant ended by an error, not a check: '+name+': '+String(err?.message || err).split('\n')[0]);}
      }
      console.log('connect mutants caught '+caught+'/'+mutants.length);
    }finally{await browser.close();}
    if(failures.length){console.error(failures.join('\n'));console.error('FAIL connect');process.exitCode=1;}
    else console.log('PASS connect (K9 V2 2001358): Pripojiť only for a saved key without a place and only with K9 V2, xAI only with the checked identity sentence sent as {version, lang, sha256}, stale sentence read again and unchecked, refusals in words with nothing verified, a lost connect answer taken from its receipt, one K3 verify after connect, connected only with connection_id, store with and without the identity box');
    return;
  }
  if(process.argv.includes('--qwen')){
    const assert=require('node:assert/strict');
    const catalogue=JSON.parse(await fs.readFile(path.join(assets,'provider-access.json'),'utf8'));
    const method=catalogue.providers.qwen.methods.find(m=>m.id==='qwen_vault_api');
    slots.push(slot('qwen','Qwen',[method]));
    try{
      const {ctx,page,posts,errors}=await open(browser,1440,{k9:happy});
      try{
        await start(page);await choose(page,'qwen');
        await page.locator('.nx-wizard-ways input[value="key"]').check();
        const key=page.locator('.nx-wizard-k9 input[name=credential]:not(:disabled)');
        const model=page.locator('.nx-wizard-k9 input[name=model]');
        const submit=page.locator('.nx-wizard-k9 button[data-act=store]');
        const stores=()=>posts.filter(p=>p.path==='/api-key-account').map(p=>JSON.parse(p.body)).filter(p=>p.action==='store');
        for(const invalid of ['', 'other-model']){
          await key.fill(KEY);await model.fill(invalid);await submit.click();
          assert.equal(await key.inputValue(),'');assert.equal(stores().length,0);
          assert.equal(await model.evaluate(m=>m===document.activeElement),true);
        }
        await model.fill('qwen-plus');await key.fill(KEY);await submit.click();
        await page.waitForFunction(()=>(window.__connected || []).length>0);
        const sent=stores();
        assert.equal(sent.length,1);assert.equal(sent[0].access_method,'qwen_vault_api');
        assert.equal(sent[0].model,'qwen-plus');assert.equal(sent[0].api_consent,true);
        assert.equal(await secretSeen(page,KEY),false);assert.equal(errors.length,0);
        console.log('PASS Qwen wizard: missing or invalid model stops locally, key cleared, one explicit model and consent stored and verified in a simulated console');
      }finally{await ctx.close();}
    }finally{await browser.close();}
    return;
  }
  const failures=[];
  const steps=[()=>runMain(browser,1440,failures),()=>runMain(browser,375,failures),()=>runMain(browser,375,failures,'ar'),
    ()=>runErrors(browser,failures),()=>runNoK9(browser,failures),()=>runNoMethod(browser,failures),
    ()=>runKeyEntry(browser,failures),()=>runConsentView(browser,failures,320,568,1),()=>runConsentView(browser,failures,640,400,2),
    ()=>runVault(browser,failures),()=>runConsentSource(browser,failures),()=>runConsentMutants(browser,failures),
    ()=>runRotate(browser,failures),()=>runRotateMutants(browser,failures),()=>runK9Contract(browser,failures),
    async()=>{const src=await fs.readFile(path.join(assets,'agent-wizard.js'),'utf8');
      if(!src.includes(vaultMutant[0]))throw Error('vault mutant anchor missing');
      const seen=[];
      try{await runVaultMutant(browser,seen);}catch(err){seen.push(String(err.message || err));}
      if(!seen.length)failures.push('mutant not caught: wait ends on a refused status');
      return 'vault mutant caught '+(seen.length?1:0)+'/1';},
    ()=>runMutants(browser,failures)];
  // Targeted runs: WIZARD_RUNS=rotate,rotate-mutants runs only the named parts (the changed part and its direct
  // dependencies); without it the whole check runs.
  const names=['main-1440','main-375','main-rtl','errors','no-k9','no-method','key-entry','consent-view-320','consent-view-640',
    'vault','consent-source','consent-mutants','rotate','rotate-mutants','k9-contract','vault-mutant','key-entry-mutants'];
  const only=(process.env.WIZARD_RUNS || '').split(',').map(x=>x.trim()).filter(Boolean);
  try{
    if(names.length!==steps.length)throw Error('run names do not match the runs');
    const unknown=only.filter(x=>!names.includes(x));
    if(unknown.length)throw Error('unknown WIZARD_RUNS: '+unknown.join(', ')+' (known: '+names.join(', ')+')');
    for(const [i,step] of steps.entries()){if(only.length && !only.includes(names[i]))continue;try{console.log('run '+await step());}catch(err){failures.push(`run ${i+1}: ${String(err.message||err).split('\n')[0]}`);}}
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} wizard checks`);process.exitCode=1;}
  else if(only.length)console.log('PASS wizard, targeted runs only: '+only.join(', '));
  else console.log('PASS wizard "Pridať agenta alebo účet": modal dialog, catalogue providers, provider panel mounted and given back, API key stored and verified through K9, key never kept or resent, errors in words, only vault methods take a key, three facts only from K9 times, without K9 or a vault method the key field is inactive with one sentence, close with question and focus return, 375/1440/RTL without overflow; API key in 2 clicks + paste (cursor in the key, proposed label, the only vault method, consent by Pripojiť, api_consent only from Pripojiť, sentence in view with the button at 320 px and 200 % zoom), sealed or unreachable vault said in words at store, verify, status and in the list, key kept nowhere and never resent, mutants caught 5/5 + 1');
})().catch(err=>{console.error(err);process.exitCode=1;});
