// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The released workspace runs in a fresh Chrome context; all traffic is intercepted.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const root=path.resolve(__dirname,'../foundation');
let origin='https://nexus.invalid', terminalFixture;
async function terminalServer(){
  const https=require('node:https'), {execFileSync}=require('node:child_process');
  // Disposable in-memory key, trusted only by the isolated Chrome process via its SPKI pin.
  const pem=execFileSync(process.env.OPENSSL || 'openssl',['req','-x509','-newkey','rsa:2048',
    '-nodes','-keyout','-','-out','-','-days','1','-subj','/CN=localhost',
    '-addext','subjectAltName=DNS:localhost,IP:127.0.0.1'],{stdio:['ignore','pipe','ignore']}).toString();
  const pin=crypto.createHash('sha256').update(new crypto.X509Certificate(pem).publicKey.export({format:'der',type:'spki'})).digest('base64');
  const proofs=new Map(),receipts=[];  // ticket -> console session key it was issued to
  const appearance=await fs.readFile(path.join(root,'terminal-appearance.js'),'utf8');
  const server=https.createServer({key:pem,cert:pem},async(req,res)=>{
    if(req.url==='/' && req.headers.host.startsWith('127.0.0.1:')){
      res.writeHead(200,{'Content-Type':'text/html'}).end(await fs.readFile(path.join(root,'index.html')));return;
    }
    if(req.url==='/terminal/claude-link' && req.headers.host.startsWith('localhost:')){
      res.writeHead(200,{'Content-Type':'text/html','Referrer-Policy':'no-referrer'}).end(
        '<meta name="nexus-parent-origin" content="'+origin+'"><script>'+appearance+'</script>');
      return;
    }
    const chunks=[];for await(const chunk of req)chunks.push(chunk);
    const form=new URLSearchParams(Buffer.concat(chunks).toString());
    const ok=req.method==='POST' && req.url==='/terminal/enter' && req.headers.host.startsWith('localhost:') &&
      req.headers.origin===origin && !req.headers['x-nexus-key'] && Array.from(form.keys()).join()==='proof,session' && proofs.has(form.get('proof')) &&
      form.get('session')===crypto.createHmac('sha256',crypto.createHash('sha256').update(proofs.get(form.get('proof'))).digest())
        .update(form.get('proof')).digest('base64url') && proofs.delete(form.get('proof'));
    if(req.url==='/terminal/enter')receipts.push(ok);
    res.writeHead(ok?200:403,{'Content-Type':'text/html','Cache-Control':'no-store'}).end(ok?
      '<meta name="nexus-parent-origin" content="'+origin+'"><input id="login-user-input"><button>Fixture</button>'+
      '<script>sessionStorage.clear();localStorage.clear();addEventListener("message",e=>{if(e.data?.type==="nexus-terminal-theme")window.qaTheme=e.data})</script>'+
      '<script>'+appearance+'</script>'+
      '<script>document.querySelector("button").onclick=()=>{const c=new MessageChannel();'+
      'c.port1.onmessage=e=>{window.qaPopupResult=e.data.type;c.port1.close()};'+
      'parent.postMessage({type:"nexus-terminal-open-claude"},'+JSON.stringify(origin)+',[c.port2])}</script>':'Denied');
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const port=server.address().port;origin='https://127.0.0.1:'+port;
  return {pin,peer:'https://localhost:'+port,proofs,receipts,close:()=>server.close()};
}
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2'};

async function check(browser,width,installed,catalogue,deviceFlow=false,height=900){
  const slots=Object.entries(catalogue).map(([key,access])=>({
    provider_key:key,display_name:key,selector_label:key,app_installed:installed,
    modes:installed?[...new Set(access.methods.map(m=>m.nexus_mode).filter(Boolean))]:[],
    prepare_state:'available',access:{...access,methods:access.methods.map(m=>({...m,
      app_installed:installed,prepare_state:'available'}))}
  }));
  const defaultClaude=catalogue.claude.methods.some(m=>m.id==='claude_subscription')?'claude_subscription':'claude_manager_terminal';
  const retiredCheck=process.argv.includes('--retired-cleanup');
  const retiredGeneration=crypto.randomUUID();
  if(retiredCheck){
    slots.find(slot=>slot.provider_key==='claude').retired_connection={
      access_mode:'api',access_method:'anthropic_api',connection_id:retiredGeneration};
  }
  const official=process.argv.includes('--official-terminal');
  // Pokyn 3: --no-route = the connection has no terminal route (terminal_origin_unavailable).
  const noRoute=process.argv.includes('--no-route');
  // R7 K2 P2-1: --route-late holds the status answers until released, then reports no route.
  // R7 K2 P2-2: --route-restored starts without a route; the test restores it on the open page.
  const late=process.argv.includes('--route-late'),restored=process.argv.includes('--route-restored');
  let routeGone=noRoute || late || restored,releaseRoute=()=>{};
  const routeHold=late?new Promise(resolve=>{releaseRoute=resolve;}):null;
  let reported=false;
  if(official){
    const method=slots.find(slot=>slot.provider_key==='claude').access.methods.find(m=>m.id==='claude_manager_terminal');
    assert.equal(method.flow,'official_terminal');assert.equal(method.nexus_mode,null);
    Object.assign(method,{command:'untrusted-fixture-command',url:'https://example.invalid/never',code:'never-use-fixture-code'});
  }
  const data={
    '/consent':{accepted:!deviceFlow,version:'a'.repeat(64),sequence:1,text:'Fixture'},
    '/state':{mode:'owner-mariadb',first:17,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item:[{id:17,kind:'chat',name:'Prvý rozhovor',detail:''},{id:18,kind:'chat',name:'Fixture project',detail:'',project:23}],l0_providers:slots,message:[],link:[],subscription:[]},
    '/setup':{revision:1,manager_draft:{target:1,providers:[]},managers_target:null,manager_providers:null,
      nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
    '/onboarding':{guide_revision:1,guide:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
    '/handbook':{topics:[]},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/vault/status':{state:'awaiting_owner'},'/transcribe/status':{available:false}
  };
  const denied=process.argv.includes('--access-denied');
  const expand=process.argv.includes('--expand-managers'),legacy=process.argv.includes('--previous-manager-flow');
  const revisit=process.argv.includes('--revisit-manager');
  if(revisit){
    Object.assign(data['/setup'],{revision:8,manager_draft:{target:3,providers:['codex']},ready_providers:['codex']});
  }
  if(expand || legacy){
    Object.assign(data['/setup'],{revision:8,manager_providers:['codex'],managers_target:1,
      nodes_target:1,path:'migration',manager_draft:null,ready_providers:['codex']});
    data['/state'].message=Array.from({length:80},(_,i)=>({id:i+1,thread:17,body:'Fixture '+i,at:'12:00',recipients:[]}));
  }
  const ctx=await browser.newContext({viewport:{width,height},hasTouch:width===390,reducedMotion:'reduce',serviceWorkers:'block'});
  try{
    const page=await ctx.newPage(),mutations=[],errors=[];
    // Below 900 px the workspace shows one box at a time. After each concrete navigation the
    // scenario opens the box it drives; a missing workspace or switcher fails the check.
    const showBox=async box=>{
      await page.locator('.first-conversation').waitFor({state:'attached'});
      const choice=page.locator('.nx-box-switch button[data-nx-box="'+box+'"]');
      if(width>=900){assert.equal(await choice.isVisible(),false,'Box switcher must stay hidden at '+width+' px');return;}
      await choice.click();
      await page.waitForFunction(b=>document.querySelector('main')?.dataset.nxBox===b,box);
    };
    const revealContext=()=>showBox('context');
    const profileFlow=deviceFlow && process.argv.includes('--codex-profile');const previous='aaaaaaaa-bbbb-4ccc-8ddd-000000000002';
    // N1 2001326: a login state the console has no sentence for (a newer server, a renamed state).
    const unknownFlow=deviceFlow && process.argv.includes('--unknown-state');
    let selection=deviceFlow && !profileFlow?previous:null;
    let loginState=deviceFlow?(profileFlow?'personal_profile_required':unknownFlow?'state_without_sentence':'reconnect_required'):'idle', outage=false;
    const counts={login:0,confirmed:0,consent:0};
    const opened=[];
    let denial=null,denySnapshot=false;
    page.on('pageerror',e=>errors.push(e.message));
    let initialTerminal;
    const firstStatus=new Promise(resolve=>{initialTerminal=resolve;});
    await ctx.route('**/*',async r=>{
      const u=new URL(r.request().url());
      if(terminalFixture && ((u.origin===origin && u.pathname==='/') ||
        (u.origin===terminalFixture.peer && ['/terminal/enter','/terminal/claude-link'].includes(u.pathname))))return r.continue();
      if(u.origin!==origin)return r.abort();
      if(revisit && u.pathname==='/terminal/open'){
        const request=r.request().postDataJSON();opened.push(request);
        const proof=crypto.randomBytes(32).toString('base64url');terminalFixture.proofs.set(proof,r.request().headers()['x-nexus-key']);
        return r.fulfill({json:{entry:terminalFixture.peer+'/terminal/enter',
          window:opened.length.toString(16).padStart(16,'0'),proof}});
      }
      if(u.pathname==='/terminal/status'){if(routeHold)await routeHold;await r.fulfill({json:routeGone?{available:false,reason:'terminal_origin_unavailable'}:(official || revisit)?{available:true,origin:terminalFixture?.peer || 'https://terminal.fixture.invalid',purposes:['claude_manager'],claude_personal:{reported_at:reported?'2026-01-01T10:00:00Z':null,login_state:reported?'ready':'unknown',automatic_calls:false}}:{available:false}});initialTerminal();return;}
      if((deviceFlow || denied) && u.pathname==='/consent' && r.request().method()==='POST'){
        assert.equal(r.request().postDataJSON().decision,'accept');
        counts.consent++;data['/consent'].accepted=true;
      }
      if((expand || legacy || revisit) && u.pathname==='/setup' && r.request().method()==='POST'){
        const setup=data['/setup'],change=r.request().postDataJSON();mutations.push(change.step);
        assert.equal(change.expected_revision,setup.revision);
        if(legacy || revisit){
          if(change.step==='manager_count')setup.manager_draft={target:change.value,providers:[]};
          else if(change.step==='manager_slot'){
            setup.manager_draft.providers.push(change.provider);
            if(setup.manager_draft.providers.length===setup.manager_draft.target){
              setup.manager_providers=[...setup.manager_draft.providers];setup.managers_target=setup.manager_draft.target;setup.manager_draft=null;
            }
          }else throw Error(change.step);
        }else{
          assert.equal(change.step,'managers');
          assert.deepEqual(change.manager_providers.slice(0,-1),setup.manager_providers);
          assert.equal(change.value,setup.managers_target+1);
          setup.manager_providers=change.manager_providers;setup.managers_target=change.value;
        }
        setup.revision++;return r.fulfill({json:setup});
      }
      if(deviceFlow && u.pathname==='/setup' && r.request().method()==='POST'){
        const step=r.request().postDataJSON();
        assert.equal(step.step,'manager_slot');assert.equal(step.provider,'codex');
        counts.confirmed++;Object.assign(data['/setup'],{revision:2,managers_target:1,manager_providers:['codex'],manager_draft:null});
      }
      if(denied && denySnapshot && u.pathname==='/onboarding')return r.fulfill({status:403,json:denial});
      if(denied && ['/provider','/provider-requests'].includes(u.pathname)){
        if(r.request().method()==='POST' && denial!==null){
          if(u.pathname==='/provider')assert.equal(r.request().postDataJSON().action,'status');
          return r.fulfill(denial==='html'?{status:403,contentType:'text/html',body:'Forbidden'}:{status:403,json:denial});
        }
        if(u.pathname==='/provider-requests')return r.fulfill({json:{proposals:[]}});
      }
      if(u.pathname==='/provider'){
        const request=r.request().postDataJSON();if(request.action!=='status')mutations.push(request.action);
        if(retiredCheck && request.action==='disconnect'){
          assert.deepEqual(request,{action:'disconnect',provider:'claude',mode:'api',
            access_method:'anthropic_api',connection_id:retiredGeneration});
          delete slots.find(slot=>slot.provider_key==='claude').retired_connection;
          return r.fulfill({json:{provider:'claude',ready:false,removed:true}});
        }
        if(deviceFlow && request.provider==='codex'){
          assert.equal(counts.consent,1);assert.equal(request.mode,'subscription');assert.equal(request.access_method,'chatgpt_device');
          if(request.action==='disconnect'){
            assert.equal(loginState,'reconnect_required');assert.equal(request.connection_id,previous);
            selection=null;loginState='personal_profile_required';
            return r.fulfill({json:{ready:false,login_state:'idle'}});
          }
          // Server contract (onboarding.py, chatgpt_device): without a selection status names the missing
          // personal profile and the first login only selects it (its answer carries the connection_id).
          if(!selection){
            const profile={provider:'codex',mode:'subscription',ready:false,native_status:'unverified',
              login_state:'personal_profile_required',profile_endpoint:'/codex-profile'};
            if(request.action==='status')return r.fulfill({json:profile});
            assert.equal(request.action,'login');assert.equal(request.connection_id,null);counts.login++;
            selection='aaaaaaaa-bbbb-4ccc-8ddd-000000000001';loginState='idle';
            return r.fulfill({json:{...profile,connection_id:selection}});
          }
          if(request.action==='login'){
            assert.equal(request.connection_id,selection);assert.notEqual(selection,previous);
            counts.login++;loginState='pending';
            return r.fulfill({json:{connection_id:selection,url:'https://auth.openai.com/codex/device',code:'QA-SAMPLE'}});
          }
          assert.equal(request.action,'status');
          if(outage)return r.fulfill({status:503,json:{}});
          data['/setup'].ready_providers=loginState==='ready'?['codex']:[];
          const challenge=loginState==='pending'?{url:'https://auth.openai.com/codex/device',code:'QA-SAMPLE'}:{};
          return r.fulfill({json:{connection_id:selection,...challenge,ready:loginState==='ready',account_verified:loginState==='reconnect_required',login_state:loginState}});
        }
        return r.fulfill({json:{ready:false,login_state:'idle'}});
      }
      if(u.pathname in data)return r.fulfill({json:data[u.pathname]});
      const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
      if(/^[\w.-]+$/.test(name)){
        try{return await r.fulfill({body:await fs.readFile(path.join(root,name)),contentType:mime[path.extname(name)]||'application/octet-stream'});}catch{}
      }
      return r.fulfill({status:404,json:{}});
    });
    await ctx.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{
      writeText:async text=>{if(window.denyCopy)throw Error('denied');window.copiedCommand=text;}
    }}));
    await ctx.addInitScript(s=>sessionStorage.setItem('access',s),crypto.randomBytes(32).toString('base64url'));
    await page.goto(origin);
    if(process.argv.includes('--vault-api-choice')){
      await showBox('chat');
      const setup=page.locator('#first-setup'), editor=page.locator('.first-composer textarea');
      const sample='fixture';
      await editor.fill(sample);await revealContext();
      for(const [provider,key] of [['codex','openai_vault_api'],['claude','anthropic_vault_api']]){
        await setup.locator('[name=manager_provider]').selectOption(provider);
        const account=setup.locator('.first-provider:visible'), selector=account.locator('select[name=mode]');
        assert.notEqual(await selector.inputValue(),key);
        assert.equal(await selector.locator('optgroup[label="Pripojenie manažéra k Nexusu"] option[value="'+key+'"]').count(),1);
        await selector.selectOption(key);
        await account.getByRole('status').filter({hasText:'Služba na pripojenie účtu cez trezor'}).waitFor();
        assert.equal(await account.locator('input[type=password],input[name=credential]').count(),0);
        const index=mutations.length;
        await selector.focus();await page.keyboard.press('Tab');
        await page.waitForTimeout(100);
        assert.equal(mutations.length,index);assert.equal(await editor.inputValue(),sample);
      }
      assert.equal(mutations.filter(x=>['connect','login','prepare','assign','disconnect'].includes(x)).length,0);
      assert.deepEqual(errors,[]);
      console.log(width,'explicit vault API choices for both managers, no credential form or operation PASS');
      return;
    }
    if(denied){
      const setup=page.locator('#first-setup'),editor=page.locator('.first-composer textarea');
      const originalDocument=await page.locator('html').elementHandle();
      await setup.locator('[name=manager_provider]').selectOption('codex');
      const account=setup.locator('.first-provider:visible');
      const refresh=account.getByRole('button',{name:'Obnoviť stav',exact:true});
      await refresh.waitFor();
      await setup.getByText('Chýba poskytovateľ?',{exact:true}).click();
      const proposal=setup.locator('details').filter({has:page.locator('[name=suggested_provider]')});
      const name=proposal.locator('[name=suggested_provider]'),url=proposal.locator('[name=documentation_url]');
      await name.fill('Test návrhu');await url.fill('https://example.invalid/docs');
      const draft='Rozpísaná správa pred overením prístupu.';await editor.fill(draft);
      await editor.evaluate(e=>e.setSelectionRange(3,8));
      for(const [reply,message] of [
        [{},'Nexus tento úkon nepovolil. Over si oprávnenie u správcu Nexusu.'],
        [{error:'personal_owner_required'},'Nexus neoveril prístup vlastníka. Pri výzve sa prihlás v tejto karte.'],
        [{error:'risk_consent_required'},'V tejto karte si prečítaj upozornenie pred vstupom a vyber jednu možnosť.'],
        ['html','Nexus tento úkon nepovolil. Over si oprávnenie u správcu Nexusu.']
      ]){
        denial=reply;
        await refresh.click();await account.getByText(message,{exact:true}).first().waitFor();
        await proposal.getByRole('button',{name:'Navrhnúť poskytovateľa'}).click();
        await proposal.getByText(message,{exact:true}).waitFor();
        assert.equal(await editor.inputValue(),draft);
        assert.deepEqual(await editor.evaluate(e=>[e.selectionStart,e.selectionEnd]),[3,8]);
        assert.equal(await name.inputValue(),'Test návrhu');assert.equal(await url.inputValue(),'https://example.invalid/docs');
      }
      // The simultaneously fetched snapshot can supply the denial before provider status does.
      denySnapshot=true;denial={error:'risk_consent_required'};data['/consent'].accepted=false;
      await refresh.click();
      const decide=page.locator('#risk-accept');await decide.waitFor({state:'visible'});
      assert.equal(await editor.inputValue(),draft);
      denySnapshot=false;denial=null;
      await decide.click();await editor.waitFor({state:'visible'});
      assert.equal(counts.consent,1);assert.equal(await editor.inputValue(),draft);
      assert.equal(await name.inputValue(),'Test návrhu');assert.equal(await url.inputValue(),'https://example.invalid/docs');
      assert.equal(await originalDocument.evaluate(e=>e===document.documentElement),true);
      assert.equal(page.url(),origin+'/');assert.equal(ctx.pages().length,1);
      assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);
      console.log(width,'same HTTPS IP tab; provider status and proposal handled 4 denied responses and in-tab consent, draft, selection and form preserved');return;
    }
    if(revisit){
      await revealContext();
      const setup=page.locator('#first-setup'), b=(name)=>setup.getByRole('button',{name,exact:true});
      const provider=setup.locator('[name=manager_provider]');
      const step=n=>setup.getByRole('heading',{name:'Manažér '+n+' / 3',exact:true});
      const next=b('Pripojiť neskôr a pokračovať');
      await step(2).waitFor();
      assert.equal(await provider.inputValue(),'claude');
      await next.click();await step(3).waitFor();
      await provider.selectOption('grok');
      await page.reload();await revealContext();await step(3).waitFor();
      assert.equal(await provider.inputValue(),'grok');
      await showBox('chat');
      const draft=page.locator('.first-composer textarea');await draft.fill('Rozpísaná skúšobná správa');
      await showBox('context');
      const manage=b('Spravovať účet · claude');
      assert.equal(await manage.isVisible(),true,'Saved second manager must be reachable from the third slot');
      await manage.press('Enter');
      const back=b('Späť k nastaveniu · Manažér 3 / 3');
      assert.equal(await setup.locator('.first-provider:visible select[name=mode]').inputValue(),defaultClaude);
      const open=b('Otvoriť Claude Code');
      assert.equal(opened.some(request=>request.purpose),false);
      await open.click();
      await page.frameLocator('#nx-terminal [role=tabpanel]:visible iframe').getByRole('button',{name:'Fixture'}).waitFor({timeout:8000});
      assert.deepEqual(opened.filter(request=>request.purpose),[{purpose:'claude_manager'}]);
      if(process.argv.includes('--terminal-link')){
        const fixture=page.frameLocator('#nx-terminal [role=tabpanel]:visible iframe').getByRole('button',{name:'Fixture'});
        const [popup]=await Promise.all([ctx.waitForEvent('page'),fixture.click()]);
        await popup.waitForURL(terminalFixture.peer+'/terminal/claude-link');
        await popup.waitForFunction(()=>window.opener===null);
        const inner=await (await page.locator('#nx-terminal [role=tabpanel]:visible iframe').elementHandle()).contentFrame();
        await inner.waitForFunction(()=>window.qaPopupResult==='read-personal-link');
        await popup.close();
        console.log(width,'one terminal click, fixed launcher and private channel, opener detached PASS');
      }
      reported=true;
      await page.getByRole('button',{name:'Skryť terminál',exact:true}).click();
      assert.equal(await open.evaluate(e=>document.activeElement===e),true);
      await setup.locator('.first-provider:visible').getByRole('button',{name:'Obnoviť stav',exact:true}).click();
      await setup.getByText('Osobný profil Ubuntu hlási prihlásenie v Claude Code.',{exact:true}).waitFor();
      assert.deepEqual(mutations,['manager_slot']);
      await back.press('Enter');
      assert.equal(await provider.inputValue(),'grok');
      assert.equal(await provider.evaluate(e=>document.activeElement===e),true);
      assert.equal(await draft.inputValue(),'Rozpísaná skúšobná správa');
      await next.click();await setup.locator('[name=nodes]').waitFor();
      assert.deepEqual(data['/setup'].manager_providers,['codex','claude','grok']);
      assert.deepEqual(data['/setup'].ready_providers,['codex']);
      assert.deepEqual(mutations,['manager_slot','manager_slot']);
      assert.deepEqual(errors,[]);
      console.log(width,'skipped Claude accessible in one action, return to Grok in one, existing draft and roster retained');return;
    }
    if(expand || legacy){
      await revealContext();
      const b=name=>page.getByRole('button',{name,exact:true});
      const providers=()=>page.locator('#first-setup [name=manager_account]');
      if(legacy){
        await page.locator('.manager-settings > summary').click();await b('Zmeniť nastavenia').click();
        await page.locator('[name=manager_count]').selectOption('3');await b('Nastaviť manažérov').click();
        assert.equal(await page.locator('[name=manager_provider]').inputValue(),'codex');
        await b('Potvrdiť manažéra').click();
        for(const key of ['claude','qwen']){
          await page.locator('[name=manager_provider]').selectOption(key);await b('Pripojiť neskôr a pokračovať').click();
        }
        await page.locator('[name=nodes]').waitFor();await page.reload();await revealContext();
      }else{
        await b('Pridať manažéra').click();await b('Späť').click();assert.deepEqual(mutations,[]);
        for(const key of ['claude','qwen']){
          await b('Pridať manažéra').click();const select=page.locator('[name=additional_manager]');
          assert.equal(await select.locator('option[value=codex]').count(),0);
          await select.selectOption(key);await b('Potvrdiť manažéra').evaluate(b=>{b.click();b.click();});
          await page.waitForFunction(k=>document.querySelector('[name=manager_account]')?.value===k,key);
          await page.reload();await revealContext();
          if(key==='claude'){
            await b('Spravovať nepripojený účet').click();
            assert.equal(await providers().inputValue(),'claude');
            assert.equal(await page.locator('#first-setup .first-provider:visible select[name=mode]').inputValue(),defaultClaude);
            await b('Pridať manažéra').waitFor();
          }
        }
        assert.equal(await b('Pridať manažéra').count(),0);
        await b('Spravovať nepripojený účet').click();assert.equal(await providers().inputValue(),'claude');
        assert.deepEqual(mutations,['managers','managers']);
      }
      assert.deepEqual(data['/setup'].manager_providers,['codex','claude','qwen']);
      assert.deepEqual(data['/setup'].ready_providers,['codex']);assert.equal(data['/setup'].path,'migration');
      assert.equal(data['/setup'].nodes_target,1);assert.equal(data['/state'].message.length,80);
      assert.deepEqual(errors,[]);console.log(width,legacy?'previous wizard':'append manager',mutations.join(','),'PASS');return;
    }
    const provider=page.locator('select[name=manager_provider]');
    const account=page.locator('#first-setup .first-provider:visible');
    const mode=account.locator('select[name=mode]');
    if(retiredCheck){
      await revealContext();
      await provider.selectOption('claude');
      assert.equal(await mode.inputValue(),defaultClaude);
      assert.equal(await mode.locator('option[value=api]').count(),0);
      const revoke=account.getByRole('button',{name:'Odpojiť účet',exact:true});
      await revoke.click();
      await revoke.waitFor({state:'detached'});
      assert.deepEqual(mutations,['disconnect']);
      console.log(width,'retired seat: one local generation-specific cleanup, subscription still selected');return;
    }
    if(official){
      await revealContext();
      const requests=[];
      page.on('request',req=>{
        if(new URL(req.url()).pathname==='/provider')requests.push(req.postDataJSON());
      });
      await provider.selectOption('claude');
      assert.equal(await mode.inputValue(),defaultClaude);
      await mode.selectOption('claude_personal');
      if(late && installed){
        // Before the first status answer the route is unknown: no terminal control is offered yet.
        await account.getByRole('button',{name:'Použiť účet pre manažéra'}).waitFor();
        assert.equal(await page.getByRole('button',{name:'Otvoriť terminál Ubuntu'}).count(),0,'offered before the route is known');
        releaseRoute();
        await page.waitForFunction(()=>document.querySelector('body > .nx-terminal-tab')?.hidden===true);
        await page.waitForTimeout(300);
        assert.equal(await page.getByRole('button',{name:'Otvoriť terminál Ubuntu'}).count(),0,'dead button after no route');
        assert.equal(await page.locator('button:disabled').filter({hasText:/Claude Code|[Tt]ermin/}).count(),0);
        assert.deepEqual(errors,[]);
        console.log(width,'late status without a route: no terminal control at any time PASS');return;
      }
      await account.getByRole('button',{name:'Použiť účet pre manažéra'}).click();
      assert.equal(await mode.inputValue(),'claude_manager_terminal');
      const info=account.getByText('Pripojenie manažéra čaká na potvrdenú úlohu v jeho vlákne.',{exact:true});
      await info.waitFor();
      assert.equal(await account.locator('input,[data-challenge]').count(),0);
      assert(!/never-use-fixture-code|untrusted-fixture-command/.test(await account.innerText()));
      if(!installed){
        await account.getByText('Claude Code zatiaľ nie je pripravený.',{exact:true}).waitFor();
        await account.getByRole('button',{name:'Nainštalovať oficiálnu aplikáciu',exact:true}).waitFor();
        assert.equal(await account.getByRole('button',{name:'Otvoriť Claude Code'}).count(),0);
        assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);
        console.log(width,'absent Claude executable, install only PASS');return;
      }
      if(noRoute){
        // One plain sentence and no dead control: the button never appears, nothing opens.
        await account.getByText('Terminál sa cez toto pripojenie zatiaľ nedá otvoriť, ostatné časti konzoly fungujú ďalej.',{exact:true}).waitFor();
        await account.getByRole('button',{name:'Obnoviť stav',exact:true}).click();
        await account.getByText('Terminál sa cez toto pripojenie zatiaľ nedá otvoriť, ostatné časti konzoly fungujú ďalej.',{exact:true}).waitFor();
        assert.equal(await page.getByRole('button',{name:'Otvoriť Claude Code'}).count(),0);
        assert.equal(await page.locator('button:disabled').filter({hasText:/Claude Code|[Tt]ermin/}).count(),0);
        assert.equal(await page.locator('#nx-terminal').isVisible(),false);
        assert.deepEqual(opened,[]);assert.deepEqual(errors,[]);
        console.log(width,'no terminal route: one sentence, no terminal control PASS');return;
      }
      if(restored){
        // The route comes back while the page stays open: the offered button must really open the terminal.
        const gone='Terminál sa cez toto pripojenie zatiaľ nedá otvoriť, ostatné časti konzoly fungujú ďalej.';
        await account.getByText(gone,{exact:true}).waitFor();
        await page.waitForFunction(()=>document.querySelector('body > .nx-terminal-tab')?.hidden===true);
        routeGone=false;
        await account.getByRole('button',{name:'Obnoviť stav',exact:true}).click();
        const openCode=account.getByRole('button',{name:'Otvoriť Claude Code'});
        await openCode.waitFor();
        await openCode.click();
        await page.locator('#nx-terminal:visible').waitFor({timeout:8000});
        assert.equal(await page.locator('body > .nx-terminal-tab').isVisible(),true);
        assert.notEqual(await account.getByText('Pripojenie zatiaľ nie je dostupné.',{exact:true}).count(),1);
        assert.deepEqual(errors,[]);
        console.log(width,'route restored on the open page: the offered button opens the terminal PASS');return;
      }
      await account.getByRole('button',{name:'Otvoriť Claude Code'}).click();
      await page.locator('#nx-terminal:visible').waitFor();
      await page.locator('body > .nx-terminal-tab').click();
      assert.equal(await mode.inputValue(),'claude_manager_terminal');
      reported=true;
      await account.getByRole('button',{name:'Obnoviť stav',exact:true}).click();
      await account.getByText('Osobný profil Ubuntu hlási prihlásenie v Claude Code.',{exact:true}).waitFor();
      assert.equal(await account.getByRole('button',{name:/zadanie agentovi/}).count(),0);
      await page.locator('[data-page-language=en]').evaluate(a=>a.click());
      await account.getByText('The manager connection is awaiting a confirmed task in its conversation.',{exact:true}).waitFor();
      await account.getByText('Claude Code is installed.',{exact:true}).waitFor();
      assert(!requests.some(r=>['login','connect','plan','disconnect'].includes(r.action)));
      assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);
      console.log(width,'official terminal SK/EN, retained selection, no provider mutation PASS');return;
    }
    async function checkHelp(method){
      const common=['qwen_cloud_intl_standard','qwen_qianwen_cn_standard','qwen_cloud_intl_token'].includes(method.id);
      if(common)assert.equal(method.guide_url,method.console_url);
      if(method.id==='qwen_cloud_cn_standard'){
        assert.equal(method.guide_url,'https://docs.qwencloud.com/developer-guides/getting-started/regions');
        assert.equal(method.console_url,'https://home.qwencloud.com/api-keys');
        if(await account.locator('input[name=credential]').count()){
          const dest=account.getByRole('link',{name:'Otvoriť konzolu poskytovateľa',exact:true});
          assert.equal(await dest.count(),1);
          assert.equal(await dest.getAttribute('href'),method.console_url);
          assert.equal(await dest.getAttribute('target'),'_blank');
          assert.deepEqual(new Set((await dest.getAttribute('rel')).split(/\s+/)),new Set(['noopener','noreferrer']));
        }
      }
      const label=common
        ? (method.billing==='subscription'?'Návod k členskému plánu':'Návod k API kľúčom')
        : 'Oficiálny návod';
      const link=account.getByRole('link',{name:label,exact:true});
      await link.waitFor();
      assert.equal(await link.getAttribute('href'),method.guide_url);
      assert.equal(await link.getAttribute('target'),'_blank');
      assert.deepEqual(new Set((await link.getAttribute('rel')).split(/\s+/)),new Set(['noopener','noreferrer']));
      assert.equal(await account.locator('a').evaluateAll((links,url)=>links.filter(a=>a.href===url).length,method.guide_url),1);
      if(common)assert.equal(await account.getByRole('link',{name:'Otvoriť konzolu poskytovateľa'}).count(),0);
    }
    if(process.argv.includes('--prepare-login')){
      await revealContext();
      for(const [key,access] of Object.entries(catalogue))for(const route of access.methods.filter(method=>method.nexus_mode && method.flow!=='vault_worker_api')){
        const methodId=route.id;
        const slot=slots.find(row=>row.provider_key===key);
        let prepared=false,deviceState='idle',logins=0,installs=0;
        const method=slot.access.methods.find(m=>m.id===methodId);
        // Same rule as foundation/onboarding.js deviceMethod: a subscription login through the provider, never the
        // official Claude Code application (it is prepared here and signed in inside that application).
        const terminalMethod=method.flow==='official_terminal';
        const device=method.nexus_mode==='subscription' && method.flow!=='api_key' && !terminalMethod;
        const probe=async route=>{
          const req=route.request().postDataJSON();if(req.provider!==key)return route.fallback();
          assert(!req.credential && !req.api_consent && !req.send_brief);
          if(req.action==='status')return route.fulfill({json:{ready:deviceState==='ready',login_state:deviceState}});
          if(req.action==='login'){
            assert.equal(req.access_method,methodId);assert(prepared && device);logins++;deviceState='pending';
            return route.fulfill({json:{url:'https://example.invalid/fixture',code:'QA-TEST'}});
          }
          if(req.action==='prepare'){
            assert.equal(req.install_consent,true);assert.equal(req.access_method,methodId);installs++;
            method.prepare_state='pending';
          }else if(req.action==='access'){
            prepared=true;method.app_installed=true;method.prepare_state=null;slot.modes=[method.nexus_mode];
          }else throw Error('unexpected provider operation');
          return route.fulfill({json:slot});
        };
        await page.route('**/provider',probe);
        await provider.selectOption(key);
        await mode.selectOption({label:method.label_sk});
        const prepare=account.getByRole('button',{name:/Nainštalovať/});
        if(device)assert.match(await prepare.innerText(),/Prihlásiť/);
        else assert.doesNotMatch(await prepare.innerText(),/Prihlásiť/);
        await prepare.click();
        if(device){
          await account.getByRole('link',{name:'Otvoriť prihlásenie'}).waitFor();
          assert.equal(await account.getByRole('button',{name:/Prihlásiť/}).count(),0);
          deviceState='ready';
          await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
          await account.getByText('Relácia je pripravená.',{exact:true}).waitFor();
        }else if(terminalMethod){
          await account.getByText('Claude Code je pripravený.',{exact:true}).waitFor();
          assert.equal(await account.locator('input[name=credential]').count(),0);
          assert.equal(await account.getByRole('link',{name:'Otvoriť prihlásenie'}).count(),0);
        }else await account.locator('input[name=credential]').waitFor();
        assert.equal(installs,1);assert.equal(logins,device?1:0);
        await page.unroute('**/provider',probe);
        console.log('PASS',key,methodId,'prepare/login',installs,logins);
      }
      assert.deepEqual(errors,[]);return;
    }
    if(deviceFlow){
      await page.locator('#risk-accept').click();await revealContext();
      await provider.selectOption('codex');
      await mode.selectOption({label:'Účet ChatGPT'});
      const login=account.getByRole('button',{name:'Prihlásiť cez ChatGPT',exact:true});
      const method=catalogue.codex.methods.find(m=>m.id==='chatgpt_device');
      if(unknownFlow){
        const N1='Stav účtu momentálne nevieme zobraziť. Môžeš skúsiť tlačidlo „Obnoviť stav“.';
        const unknown=account.locator('[data-login-state="state_without_sentence"]');
        await unknown.waitFor();
        assert.equal(await unknown.innerText(),N1,'no empty status line');
        assert.equal(await account.getByRole('button',{name:'Obnoviť stav',exact:true}).isVisible(),true);
        assert.deepEqual(mutations,[]);
        for(const lang of ['en','cs','de','pl','hu','fr','es','it','ru','zh','ar']){
          const dict=JSON.parse(await fs.readFile(path.join(root,'console-'+lang+'.json'),'utf8'));
          assert.ok(dict[N1] && dict[N1].includes(dict['Obnoviť stav']),'catalogue '+lang+' names its own button');
          assert.equal(Object.keys(dict).includes('Stav účtu sa zatiaľ nepodarilo overiť.'),false,'old key gone in '+lang);
        }
        assert.deepEqual(errors,[]);
        console.log('PASS real Chrome '+width+' px: a login state without its own sentence shows the N1 sentence and Obnoviť stav, never an empty line; all catalogues name their button.');
        return;
      }
      if(profileFlow){
        const A=/Prvé kliknutie na Prihlásiť cez ChatGPT ho len pripraví a prihlásenie sa ešte nezačne\. Druhým kliknutím sa zobrazí kód na potvrdenie\./;
        const B=/Profil je pripravený, prihlásenie sa ešte nezačalo\. Klikni ešte raz na Prihlásiť cez ChatGPT\./;
        const profileState=account.locator('[data-login-state="personal_profile_required"]');
        await profileState.waitFor();
        assert.match(await profileState.innerText(),A);assert.equal(await login.count(),1);
        await login.click();
        await account.getByText(B).waitFor();
        assert.match(await profileState.innerText(),B);assert.equal(await login.count(),1);
        assert.equal(await account.getByRole('link',{name:'Otvoriť prihlásenie'}).count(),0);
        assert.equal(counts.login,1);assert.ok(selection);
        await login.click();
        await account.getByRole('link',{name:'Otvoriť prihlásenie'}).waitFor();
        await account.locator('[data-login-state="pending"]').waitFor();
        assert.equal(counts.login,2);assert.deepEqual(mutations,['login','login']);
        for(const lang of ['en','cs','de','pl','hu','fr','es','it','ru','zh','ar']){
          const dict=JSON.parse(await fs.readFile(path.join(root,'console-'+lang+'.json'),'utf8'));
          assert.equal(Object.keys(dict).filter(k=>A.test(k) || B.test(k)).length,2,'catalogue '+lang);
        }
        assert.deepEqual(errors,[]);
        console.log('PASS real Chrome '+width+' px: Codex without a personal profile says why before the first click and what to do after it; the second click starts the device login; both sentences in all catalogues.');
        return;
      }
      const reconnect=account.locator('[data-login-state="reconnect_required"]');
      await reconnect.waitFor();
      assert.match(await reconnect.innerText(),/odpoj účet.*znova prihlás cez ChatGPT/);
      assert.equal(await login.count(),0);
      assert.equal(await page.getByRole('button',{name:'Potvrdiť manažéra'}).count(),0);
      assert.equal(await account.getByRole('heading',{name:'Prihlásenie cez predplatné'}).count(),0);
      await checkHelp(method);
      assert.deepEqual(mutations,[]);
      await account.getByRole('button',{name:'Odpojiť účet'}).click();
      await account.locator('[data-login-state="personal_profile_required"]').waitFor();
      await login.click(); // A new selection cannot issue a code in the same request.
      await account.locator('[data-login-state="personal_profile_required"]').waitFor();
      assert.equal(counts.login,1);assert.ok(selection);assert.notEqual(selection,previous);
      assert.equal(await account.getByRole('link',{name:'Otvoriť prihlásenie'}).count(),0);
      assert.equal(await provider.inputValue(),'codex');
      assert.equal(await mode.locator('option:checked').innerText(),'Účet ChatGPT');
      for(const end of ['failed','expired','ready']){
        await login.click();
        await account.getByRole('link',{name:'Otvoriť prihlásenie'}).waitFor();
        await checkHelp(method);
        if(end==='ready'){
          outage=true;
          await page.reload();await revealContext();await provider.waitFor();
          assert.equal(await provider.inputValue(),'codex');
          assert.equal(await mode.locator('option:checked').innerText(),'Účet ChatGPT');
          // No manual refresh, focus event or second login to trigger recovery.
          await account.getByText('Overovanie prihlásenia bude pokračovať po obnovení spojenia.',{exact:true}).waitFor({timeout:8000});
          await checkHelp(method);
          outage=false;
        }
        loginState=end;
        await account.locator('[data-login-state="'+end+'"]').waitFor({timeout:13000});
        assert.equal(await provider.inputValue(),'codex');
        assert.equal(await mode.locator('option:checked').innerText(),'Účet ChatGPT');
        assert.equal(counts.confirmed,0);await checkHelp(method);
      }
      await page.getByRole('button',{name:'Potvrdiť manažéra'}).click();
      await page.getByRole('heading',{name:'Uzly mozgu'}).waitFor();
      assert.equal(counts.confirmed,1);assert.equal(counts.login,4);
      assert.deepEqual(mutations,['disconnect','login','login','login','login']);assert.deepEqual(errors,[]);
      console.log('PASS real Chrome: consent, Codex subscription device flow, failure/retry, expiration/retry, reload during outage, automatic success and explicit slot confirmation.');
      return;
    }
    if(process.argv.includes('--terminal')){
      await firstStatus;
      const hits=[],closed=[],opened=[],openedIds=[];
      let id=0;
      let available=false,wrong=false;
      let chosen=terminalFixture.peer,reason='terminal_origin_unavailable';
      const before=terminalFixture.receipts.length;
      let holdOpen,revoked=false;
      const access=await page.evaluate(()=>sessionStorage.getItem('access'));
      await page.route('**/terminal/*',async r=>{
        const requestURL=new URL(r.request().url());
        if(requestURL.origin===terminalFixture.peer)return r.fallback();
        const route=requestURL.pathname;
        assert(r.request().headers()['x-nexus-key']);
        hits.push(route);
        if(route.endsWith('/open') && holdOpen)await holdOpen;
        if(route.endsWith('/close'))closed.push(r.request().postDataJSON());
        const proof=crypto.randomBytes(32).toString('base64url');
        if(route.endsWith('/open')){openedIds.push((id+1).toString(16).padStart(16,'0'));opened.push(r.request().postDataJSON());terminalFixture.proofs.set(proof,r.request().headers()['x-nexus-key']);}
        await r.fulfill({json:route.endsWith('/status')?{available,reason,origin:chosen,purposes:['claude_manager']}:route.endsWith('/open')?
          {entry:(wrong?'https://other.invalid':chosen)+'/terminal/enter',proof,window:(++id).toString(16).padStart(16,'0')}:{}});
      });

      await page.route('**/consent',r=>revoked?r.fulfill({json:{accepted:false,text:'fixture',version:'a'.repeat(64),sequence:2}}):r.fallback());
      await page.reload();await revealContext();
      const tab=page.getByRole('button',{name:'Terminál Ubuntu',exact:true});
      const panel=page.locator('#nx-terminal');
      // Pokyn 3: without a terminal route nothing offers the terminal and nothing dead is clickable.
      await page.waitForFunction(()=>document.querySelector('body > .nx-terminal-tab')?.hidden===true);
      assert(hits.length>=1 && hits.every(h=>h==='/terminal/status'),String(hits));
      assert.equal(await tab.count(),0);
      assert.equal(await panel.isVisible(),false);
      for(const name of ['Otvoriť Claude Code','Otvoriť terminál Ubuntu','Nové okno terminálu'])
        assert.equal(await page.getByRole('button',{name}).count(),0,name);
      reason='cockpit_unavailable';hits.length=0;
      await page.reload();await revealContext();
      await tab.waitFor();
      await showBox('chat');
      const draft=page.locator('.first-composer textarea').first();
      await draft.fill('Draft 123');
      const log=page.locator('.first-log');
      const scrolled=await log.evaluate(n=>{n.scrollTop=80;return n.scrollTop;});
      assert.equal(await panel.locator('iframe').count(),0);
      // The drawer and the Claude onboarding notice each read status once.
      assert(hits.length>=1 && hits.length<=2 && hits.every(path=>path==='/terminal/status'));
      assert.equal(await panel.locator('[role=tab]').count(),1);
      const startupReads=hits.length;
      await tab.focus();await tab.press('Enter');
      await panel.getByText(/Služba terminálu Cockpit/).waitFor();
      reason='unknown';
      await panel.getByRole('button',{name:'Obnoviť stav'}).click();
      await panel.getByText(/Terminál nie je dostupný/).waitFor();
      await page.keyboard.press('Escape');
      assert(await tab.evaluate(n=>n===document.activeElement));
      assert.deepEqual(hits.slice(startupReads),Array(2).fill('/terminal/status'));
      available=true;
      for(const invalid of [origin,chosen+'/',chosen+'?q=1',chosen.replace('https:','http:'),
        chosen.replace('localhost','u@localhost'),'https://localhost:1']){
        chosen=invalid;
        await tab.click();
        await panel.getByText(/Terminál sa neotvoril/).waitFor();
        await page.keyboard.press('Escape');
        chosen=terminalFixture.peer;
      }
      assert.equal(hits.filter(h=>h.endsWith('/open')).length,0);
      wrong=true;
      await tab.click();
      await panel.getByText(/Terminál sa neotvoril/).waitFor();
      assert.equal(await panel.locator('iframe').count(),0);
      await page.keyboard.press('Escape');
      wrong=false;available=true;
      // A fresh consenting tab prepares the terminal before the drawer is visited.
      hits.length=0;
      let resume;
      holdOpen=new Promise(resolve=>{resume=resolve;});
      await page.reload();await revealContext();
      await tab.waitFor();
      await tab.click();
      const hide=page.getByRole('button',{name:'Skryť terminál'});
      await hide.click();
      resume();holdOpen=null;
      const frame=panel.locator('iframe');
      await frame.waitFor({state:'attached'});
      if(process.argv.includes('--purpose-tab')){
        const beforeOpens=opened.length;
        await page.evaluate(()=>ownerTerminal.openManager(document.activeElement));
        const appWindow=panel.locator('#nx-term-pane-2 iframe');
        await appWindow.waitFor();
        await page.evaluate(()=>ownerTerminal.openManager(document.activeElement));
        assert.deepEqual(opened.slice(beforeOpens),[{purpose:'claude_manager'}]);
        assert.equal(await panel.locator('iframe').count(),2);
        await panel.getByRole('button',{name:'Ukončiť vybrané okno terminálu'}).click();
        await page.waitForFunction(()=>document.querySelectorAll('#nx-terminal iframe').length===1);
        assert.equal(await panel.locator('#nx-term-pane-1 iframe').count(),1);
        console.log(width,'dedicated purpose tab, repeat selects same tab, main shell retained PASS');return;
      }
      assert(!await panel.isVisible());
      assert.equal(await page.getByRole('button',{name:'Overiť prihlásenie v termináli Ubuntu'}).count(),0);
      await showBox('chat');
      await draft.fill('Draft 123');
      const logBefore=await log.evaluate(n=>{n.scrollTop=80;return n.scrollTop;});
      const initial=await frame.elementHandle();
      await revealContext();
      await provider.selectOption('claude');await mode.selectOption('claude_personal');
      const opener=account.getByRole('button',{name:'Otvoriť terminál Ubuntu'});
      await opener.click();
      const fixture=page.frameLocator('#nx-terminal iframe').getByRole('button');
      await fixture.waitFor();
      const loginInput=page.frameLocator('#nx-terminal iframe').getByRole('textbox');
      await page.waitForFunction(()=>document.activeElement===document.querySelector('#nx-terminal iframe'));
      await page.keyboard.type('ac');
      await page.keyboard.press('ArrowLeft');
      await page.keyboard.type('b');
      assert.equal(await loginInput.inputValue(),'abc','The first keystrokes belong to the opened terminal');
      await fixture.evaluate(n=>{window.qaSession='same';window.qaTicks=0;setInterval(()=>window.qaTicks++,50);});
      async function rail(label){
        if(!process.argv.includes('--scene-rail'))return;
        const measurement=await page.evaluate(()=>{
          const stage=document.querySelector('.nx-stage').getBoundingClientRect();
          const scroller=document.querySelector('.nx-scroll').getBoundingClientRect();
          const controls=Array.from(document.querySelectorAll('.nx-scene-rail button[aria-pressed]')).map(b=>{
            const r=b.getBoundingClientRect(), hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
            return {name:b.getAttribute('aria-label')||b.title,w:r.width,h:r.height,hit:b===hit||b.contains(hit)};
          });
          return {stage:stage.width,scroll:scroller.width,controls};
        });
        console.log(width,height,label,JSON.stringify(measurement));
        assert(Math.abs(measurement.stage-measurement.scroll)<1);
        assert(measurement.controls.length>=2 && measurement.controls.every(c=>c.hit && c.w>=44 && c.h>=44));
      }
      await rail('open');
      const content=await page.locator('.first-conversation').boundingBox(),box=await panel.boundingBox();
      assert.equal(Math.round(box.x+box.width),width);
      if(width<=720){
        const glass=await frame.boundingBox(),handle=await hide.boundingBox();
        assert.equal(box.x,0);assert.equal(box.width,width);
        assert(glass.width>=width-2);assert.equal(Math.round(handle.x+handle.width),width);
        assert(await hide.evaluate(n=>{
          const r=n.getBoundingClientRect(),hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
          return hit===n || n.contains(hit);
        }));
        console.log('Mobile drawer/iframe/handle pixels',box.width,glass.width,handle.width);
      }
      const middle=await page.locator('.nx-scroll').boundingBox();
      assert.equal(Math.round(box.y+box.height),Math.round(middle.y+middle.height));
      assert.equal(await panel.locator('h3:visible,p:visible').count(),0);
      assert((await panel.evaluate(n=>parseFloat(getComputedStyle(n).transitionDuration)))<.001);
      await page.emulateMedia({reducedMotion:'no-preference'});
      assert((await panel.evaluate(n=>parseFloat(getComputedStyle(n).transitionDuration)))>=.1);
      await page.emulateMedia({reducedMotion:'reduce'});
      assert(box.width>250 && box.height>120);
      await fixture.press('Escape');
      assert(await frame.isVisible());
      await hide.click();
      await rail('hidden');
      assert(await opener.evaluate(n=>n===document.activeElement));
      assert.equal(await draft.inputValue(),'Draft 123');
      await showBox('chat');
      assert.equal(await log.evaluate(n=>n.scrollTop),logBefore);
      const tabBox=await tab.boundingBox();
      assert(tabBox.width>=44 && tabBox.height>=44);
      assert(Math.round(tabBox.y+tabBox.height/2)<=Math.round(height/2));
      assert.equal(Math.round(tabBox.x+tabBox.width),width);
      const overlaps=await tab.evaluate(n=>{
        const a=n.getBoundingClientRect();
        return Array.from(document.querySelectorAll('.nx-scene-rail button')).some(button=>{
          const b=button.getBoundingClientRect();
          return b.width && b.height && a.left<b.right && a.right>b.left && a.top<b.bottom && a.bottom>b.top;
        });
      });
      assert.equal(overlaps,false);
      await page.locator('.nx-scroll').evaluate(n=>{n.scrollTop=n.scrollHeight;});
      const afterScroll=await tab.boundingBox();
      assert.equal(Math.round(afterScroll.x+afterScroll.width),width);
      if(height>580)assert.equal(afterScroll.y,tabBox.y);
      if(width===390)await tab.tap();else await tab.click();
      await panel.waitFor({state:'visible'});
      await page.evaluate(()=>openItem(17));
      assert(await panel.isVisible());assert(await initial.evaluate(node=>node===document.querySelector('#nx-terminal iframe')));
      await page.evaluate(()=>list('chat'));
      await panel.waitFor({state:'hidden'});assert.equal(await tab.isVisible(),false);
      await page.evaluate(()=>openItem(18));await tab.click();
      assert(await initial.evaluate(node=>node===document.querySelector('#nx-terminal iframe')));
      await page.getByRole('button',{name:'Skryť terminál'}).click();
      await page.evaluate(()=>openItem(17));
      await tab.click();
      assert(await initial.evaluate(node=>node===document.querySelector('#nx-terminal iframe')));
      assert.equal(await fixture.evaluate(()=>window.qaSession),'same');
      assert((await fixture.evaluate(()=>window.qaTicks))>0);
      assert.equal(await page.evaluate(()=>sessionStorage.getItem('access')),access);
      assert.equal(hits.filter(path=>path==='/terminal/open').length,1);
      assert.equal(hits.filter(path=>path==='/terminal/close').length,0);
      assert.equal(await panel.locator('[role=tab]').count(),1);
      const addWindow=panel.getByRole('button',{name:'Nové okno terminálu'}), endWindow=panel.getByRole('button',{name:'Ukončiť vybrané okno terminálu'});
      await addWindow.click();
      const second=page.frameLocator('#nx-term-pane-2 iframe').getByRole('button');
      await second.waitFor();
      assert.equal(await second.evaluate(()=>window.qaSession),undefined);
      await page.evaluate(()=>document.documentElement.dataset.theme='hc');
      await page.waitForTimeout(100);
      const colors=await page.evaluate(()=>Object.fromEntries(['paper','ink','muted','line','link','focus'].map(
        k=>[k,getComputedStyle(document.documentElement).getPropertyValue('--studio-'+k).trim()])));
      assert.deepEqual(await second.evaluate(()=>window.qaTheme),{type:'nexus-terminal-theme',theme:'high-contrast',colors});
      assert.equal(colors.focus, '#ffffff', 'The embedded terminal must receive the high-contrast focus palette');
      await second.evaluate(()=>{window.qaSession='second';});
      const one=panel.getByRole('tab',{name:'Terminál 1'}),two=panel.getByRole('tab',{name:'Terminál 2'});
      for(const theme of ['light','hc']){
        await page.evaluate(theme=>document.documentElement.dataset.theme=theme,theme);
        for(const target of [hide,addWindow,endWindow,two]){
          const css=await target.evaluate(n=>{const s=getComputedStyle(n);return [s.borderTopStyle,s.borderTopWidth,s.color,s.backgroundColor];});
          assert.equal(css[0],'solid');assert(parseFloat(css[1])>=1);
          if(theme==='hc')assert.notEqual(css[2],css[3]);
          if(target!==two)assert.equal(await target.evaluate(n=>getComputedStyle(n).borderTopLeftRadius),'50%');
        }
        assert.notEqual(await two.evaluate(n=>getComputedStyle(n).boxShadow),await one.evaluate(n=>getComputedStyle(n).boxShadow));
      }
      const window2=page.locator('#nx-term-tab-2'), rename=panel.getByRole('button',{name:'Premenovať okno terminálu'});
      const editor=panel.getByRole('textbox',{name:'Premenovať okno terminálu'});
      const sendTitle=text=>second.evaluate((node,v)=>parent.postMessage({type:'nexus-terminal-title',title:v},'*'),text);
      await sendTitle('ubuntu\u202e\u0000: shell');
      await panel.getByRole('tab',{name:'ubuntu: shell',exact:true}).waitFor();
      await page.evaluate(peer=>{
        for(const [origin,source] of [[peer,window],['https://other.invalid',document.querySelector('#nx-term-pane-2 iframe').contentWindow]]){
          dispatchEvent(new MessageEvent('message',{origin,source,data:{type:'nexus-terminal-title',title:'spoof'}}));
        }
      },terminalFixture.peer);
      assert.equal(await panel.getByRole('tab',{name:'spoof',exact:true}).count(),0);
      await rename.click();await editor.fill('My shell');
      await sendTitle('new-title');
      if(width===390){assert.equal(await editor.getAttribute('enterkeyhint'),'done');await one.tap();await window2.tap();}
      else await editor.press('Enter');
      await panel.getByRole('tab',{name:'My shell',exact:true}).waitFor();
      await window2.press('F2');await editor.fill('discard');await editor.press('Escape');
      assert(await panel.getByRole('tab',{name:'My shell',exact:true}).isVisible());
      await rename.click();await editor.fill('');await editor.press('Enter');
      await panel.getByRole('tab',{name:'new-title',exact:true}).waitFor();
      await sendTitle('x'.repeat(120));await panel.getByRole('tab',{name:'x'.repeat(80),exact:true}).waitFor();
      await sendTitle('');await two.waitFor();
      await two.press('ArrowLeft');assert.equal(await one.getAttribute('aria-selected'),'true');
      assert.equal(await page.frameLocator('#nx-term-pane-1 iframe').getByRole('button').evaluate(()=>window.qaSession),'same');
      await one.press('ArrowRight');assert.equal(await two.getAttribute('aria-selected'),'true');
      await endWindow.click();
      await two.waitFor({state:'detached'});
      assert.equal(await one.getAttribute('aria-selected'),'true');
      assert.equal(await initial.evaluate(node=>node===document.querySelector('#nx-terminal iframe')),true);
      await one.press('Delete');
      await frame.waitFor({state:'detached'});
      await hide.click();await tab.click();
      assert.equal(await panel.locator('iframe').count(),0);
      assert.equal(await endWindow.isDisabled(),true);
      await addWindow.click();await frame.waitFor();
      await page.frameLocator('#nx-term-pane-3 iframe').getByRole('button').waitFor();
      const lastWindowEnd=closed.slice(-2);
      assert(lastWindowEnd.every(body=>/^[a-f0-9]{16}$/.test(body.window)));
      assert.notEqual(lastWindowEnd[0].window,lastWindowEnd[1].window);
      for(let n=4;n<=8;n++){
        await addWindow.click();
        await page.frameLocator('#nx-term-pane-'+n+' iframe').getByRole('button').waitFor();
      }
      assert.equal(await panel.locator('[role=tab]').count(),6);
      assert(await addWindow.isDisabled());
      const lastTab=panel.getByRole('tab',{name:'Terminál 8',exact:true});
      const scroll=await page.locator('.nx-scroll').evaluate(n=>n.scrollTop);
      const isExposed=target=>target.evaluate(n=>{
        const tab=n.getBoundingClientRect(),strip=n.parentElement.getBoundingClientRect();
        return tab.left>=strip.left-1 && tab.right<=strip.right+1;
      });
      assert(await isExposed(lastTab));
      await lastTab.press('Home');
      const first=panel.getByRole('tab',{name:'Terminál 3',exact:true});
      assert.equal(await first.getAttribute('aria-selected'),'true');
      assert(await isExposed(first));
      await first.press('End');
      assert.equal(await lastTab.getAttribute('aria-selected'),'true');
      await lastTab.press('F2');await editor.fill('A long terminal tab name to verify on a narrow phone');await editor.press('Enter');
      assert(await isExposed(page.locator('#nx-term-tab-8')));
      assert.equal(await page.locator('.nx-scroll').evaluate(n=>n.scrollTop),scroll);
      const endBox=await endWindow.boundingBox();
      assert(endBox.x>=0 && endBox.x+endBox.width<=width);
      const closeOffset=closed.length;
      const remainingIds=openedIds.filter(id=>!closed.some(record=>record.window===id));
      revoked=true;await page.evaluate(()=>verifyRisk());
      await frame.waitFor({state:'detached'});
      await page.waitForTimeout(100);
      assert.equal(remainingIds.length,6);
      for(let i=0;i<100 && closed.length-closeOffset<remainingIds.length;i++)await page.waitForTimeout(20);
      assert.deepEqual(closed.slice(closeOffset).map(record=>record.window).sort(),remainingIds.sort());
      assert.deepEqual(terminalFixture.receipts.slice(before),Array(8).fill(true));
      assert.deepEqual(errors,[]);
      console.log(width,'terminal PASS',hits);
      return;
    }
    // Below 900 px the provider setup lives in the context box.
    await revealContext();
    await provider.waitFor();
    const keys=await provider.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value));
    assert.deepEqual(new Set(keys),new Set(Object.keys(catalogue)));
    for(let i=0;i<keys.length;i++){
      await provider.focus();await provider.press(i?'ArrowDown':'Home');
      const key=keys[i];assert.equal(await provider.inputValue(),key);
      assert.equal(await mode.inputValue(),key==='claude'?defaultClaude:key==='codex'?'subscription':'');
      if(key==='claude' || key==='codex')await mode.selectOption('');
      assert(!/API má vlastnú fakturáciu|0,10 USD/.test(await account.innerText()));
      await provider.press('Tab');assert(await mode.evaluate(el=>document.activeElement===el));
      const methods=catalogue[key].methods;
      const forManager=m=>Boolean(m.nexus_mode) || (m.flow==='official_terminal' && m.id!=='antigravity_personal') || m.flow==='vault_worker_api';
      const ordered=[...methods.filter(forManager),...methods.filter(m=>!forManager(m))];
      const labels=await mode.locator('optgroup').evaluateAll(nodes=>nodes.map(n=>n.label));
      assert.equal(labels.includes('Pripojenie manažéra k Nexusu'),methods.some(forManager));
      assert.equal(labels.includes('Samostatné použitie u poskytovateľa'),methods.some(m=>!forManager(m)));
      for(const m of ordered){
        await mode.press('ArrowDown');
        assert.equal(await mode.evaluate(el=>el.selectedOptions[0].textContent),m.label_sk);
        if(key==='qwen'){
          const historical={qwen_account:'subscription',qwen_cloud_intl_standard:'api'};
          assert.equal(await mode.inputValue(),historical[m.id] || m.id);
        }
        if(key==='claude' && m.id==='claude_personal'){
          assert.equal(m.billing,'subscription');
          assert.equal(m.label_sk,'Osobný alebo pracovný účet Claude (Claude Code)');
          assert.equal(m.nexus_mode,null);
          const direct=account.getByRole('link',{name:'Otvoriť pripojené relácie Claude Code'});
          assert.equal(await direct.getAttribute('href'),'https://claude.ai/code');
          assert.equal(await direct.getAttribute('target'),'_blank');
          assert.equal(await direct.getAttribute('rel'),'noopener noreferrer');
          assert.equal(await account.locator('input[name=credential]').count(),0);
          assert.equal(await account.getByRole('button',{name:/Prihlásiť/}).count(),0);
          await account.getByText('bash /opt/redimo-nexus/current/claude-personal.sh',{exact:true}).waitFor();
        }
        if(m.flow==='official_terminal'){
          const managerNotice=account.getByText('Pripojenie manažéra čaká na potvrdenú úlohu v jeho vlákne.',{exact:true});
          if(m.id==='antigravity_personal'){
            assert.equal(await managerNotice.count(),0);assert.equal(m.nexus_mode,null);
          }else if(m.id==='claude_subscription'){
            assert.equal(await managerNotice.count(),0);
            assert.equal(await account.getByRole('button',{name:'Otvoriť Claude Code',exact:true}).count(),0);
          }else await managerNotice.waitFor();
          assert.equal(await account.locator('input[name=credential],[data-challenge]').count(),0);
        }else if(m.flow==='vault_worker_api'){
          await account.getByRole('status').filter({hasText:m.guide_sk}).waitFor();
          assert.equal(m.billing,'api');
          assert.equal(await account.locator('input[type=password],input[name=credential]').count(),0);
        }else if(!m.nexus_mode){
          await account.getByText('Tento spôsob nepripojí manažéra k úlohám v Nexuse.').waitFor();
          assert.equal(await account.locator('input[name=credential]').count(),0);
          if(['hosted_app','hosted_service'].includes(m.flow))
            assert.equal(await account.getByRole('button',{name:/Nainštalovať/}).count(),0);
        }else if(m.flow==='vault_worker_api'){
          await account.getByText('Kľúč vložíš v Konzole Nexusu. Tu sa kľúč nezadáva.',{exact:true}).waitFor();
          assert.equal(await account.locator('input[name=credential]').count(),0);
          assert.equal(await account.getByRole('button',{name:/Prihlásiť/}).count(),0);
        }else if(!installed){
          await account.getByRole('button',{name:/Nainštalovať/}).waitFor();
        }else if(m.flow==='api_key'){
          await account.locator('input[name=credential]').waitFor();
          if(m.billing==='subscription')assert(!/projekt s povolenou fakturáciou/.test(await account.innerText()));
        }else{
          const login=account.getByRole('button',{name:/Prihlásiť/});
          await login.waitFor();
          assert(m.guide_sk.includes(await login.innerText()));
          assert(m.guide_sk.includes('Otvoriť prihlásenie'));
          await account.getByText(m.guide_sk,{exact:true}).waitFor();
          assert(!m.command);
          assert(!/API má vlastnú fakturáciu/.test(await account.innerText()));
        }
        await checkHelp(m);
        if(key==='claude' && m.id==='claude_personal'){
          assert.equal(await account.getByRole('button',{name:/Anthropic Console API/}).count(),0);
          const copy=account.getByRole('button',{name:'Skopírovať príkaz',exact:true});
          await copy.click();
          await account.getByText('Príkaz je skopírovaný.').waitFor();
          assert.equal(await page.evaluate(()=>window.copiedCommand),m.command);
          await page.evaluate(()=>{window.denyCopy=true;});
          await copy.click();
          await account.getByText('Označený príkaz skopíruj ručne.').waitFor();
          assert.equal(await page.evaluate(()=>window.getSelection().toString()),m.command);
          assert.match(await account.innerText(),/Open-ClaudeCode\.vbs/);
          await mode.focus();
        }
      }
      assert(await mode.evaluate(el=>{const box=el.getBoundingClientRect();return box.left>=0 && box.right<=innerWidth+1;}));
    }
    await provider.selectOption('qwen');
    const docMethod=installed?'qwen_cloud_intl_token':'qwen_cloud_cn_standard';
    const docLabel=installed?'Návod k členskému plánu':'Oficiálny návod';
    await mode.selectOption(docMethod);
    const languages=JSON.parse(await fs.readFile(path.join(root,'console-locales.json'),'utf8'));
    for(const lang of [...languages.filter(code=>code!=='sk'),'sk']){
      await page.locator('redimo-page-language a[data-page-language="'+lang+'"]').evaluate(link=>link.click());
      await page.waitForFunction(code=>document.documentElement.lang===code ||
        document.documentElement.lang?.split('-')[0]===code,lang);
      const sk='Pripojenie manažéra k Nexusu';
      const expected=lang==='sk'?sk:JSON.parse(await fs.readFile(path.join(root,'console-'+lang+'.json'),'utf8'))[sk];
      assert.equal(await mode.locator('optgroup').first().getAttribute('label'),expected);
      const docName=lang==='sk'?docLabel:JSON.parse(await fs.readFile(path.join(root,'console-'+lang+'.json'),'utf8'))[docLabel];
      await account.getByRole('link',{name:docName,exact:true}).waitFor();
      if(lang==='ar')assert.equal(await page.locator('html').getAttribute('dir'),'rtl');
      await provider.selectOption('claude');
      await mode.selectOption('claude_personal');
      const dict=lang==='sk'?{}:JSON.parse(await fs.readFile(path.join(root,'console-'+lang+'.json'),'utf8'));
      const label='Otvoriť pripojené relácie Claude Code';
      await account.getByRole('link',{name:dict[label] || label,exact:true}).waitFor();
      const personal=catalogue.claude.methods.find(method=>method.id==='claude_personal');
      await account.getByText(dict[personal.guide_sk] || personal.guide_sk,{exact:true}).waitFor();
      await provider.selectOption('qwen');
      await mode.selectOption(docMethod);
    }
    assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);
    console.log(width,installed?'installed':'available for install',keys.length,'providers /',Object.values(catalogue).reduce((n,p)=>n+p.methods.length,0),'methods, keyboard PASS');
  }finally{await ctx.close();}
}
(async()=>{
  const catalogue=JSON.parse(await fs.readFile(path.join(root,'provider-access.json'),'utf8')).providers;
  if(process.argv.includes('--access-denied'))origin='https://192.0.2.1:8443';
  if(process.argv.includes('--terminal') || process.argv.includes('--revisit-manager'))terminalFixture=await terminalServer();
  const browser=await chromium.launch({channel:process.argv.includes('--edge')?'msedge':'chrome',headless:true,ignoreDefaultArgs:['--disable-popup-blocking'],args:['--disable-background-networking',...(terminalFixture?['--ignore-certificate-errors-spki-list='+terminalFixture.pin,'--host-resolver-rules=MAP localhost 127.0.0.1']:[])]});
  try {
    if(process.argv.includes('--vault-api-choice')){
      for(const width of [390,1440])await check(browser,width,true,catalogue);return;
    }
    if(process.argv.includes('--retired-cleanup')){
      for(const width of [390,1440])await check(browser,width,true,catalogue);return;
    }
    if(process.argv.includes('--access-denied')){
      for(const width of [390,1440])await check(browser,width,true,catalogue);return;
    }
    if(process.argv.includes('--official-terminal')){
      await check(browser,390,true,catalogue);await check(browser,1440,false,catalogue);return;
    }
    if(process.argv.includes('--revisit-manager')){
      for(const width of [320,1440])await check(browser,width,true,catalogue);return;
    }
    if(process.argv.includes('--expand-managers') || process.argv.includes('--previous-manager-flow')){
      for(const width of [390,1440])await check(browser,width,true,catalogue);return;
    }
    if (process.argv.includes('--prepare-login')) {
      await check(browser,390,false,catalogue);
      return;
    }
    if (process.argv.includes('--terminal')) {
      for (const [width,height] of [[320,700],[390,480],[390,900],[1440,900]]) {
        await check(browser,width,true,catalogue,false,height);
      }
      return;
    }
    if (process.argv.includes('--unknown-state')) {
      for(const width of [390,1440])await check(browser,width,true,catalogue,true);
      return;
    }
    if (process.argv.includes('--codex-profile')) {
      for(const width of [390,1440])await check(browser,width,true,catalogue,true);
      return;
    }
    if (process.argv.includes('--codex-flow')) {
      await check(browser,390,true,catalogue,true);
      return;
    }
    for (const width of [390,1440]) {
      for (const installed of [false,true]) await check(browser,width,installed,catalogue);
    }
  }
  finally{await browser.close();terminalFixture?.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
