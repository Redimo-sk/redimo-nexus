// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const origin='https://nexus.invalid', terminalOrigin='https://terminal.nexus.invalid';
const title='Osobný účet ChatGPT', claudeCommand='claude';
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const shellId='1'.repeat(32), windowId='2'.repeat(32);
const shell={id:shellId,purpose:null,title:''};
const launch={workspace_id:windowId,workspace:{revision:2,visible:true,active:windowId,
  windows:[shell,{id:windowId,purpose:'codex_account',title:''}]}};
const account={generation:'6f93e2ac-8511-4ba8-ae32-46b212345678',profile_id:'3a64fe65-d629-4d01-ba95-00ff09726421',
  enrollment:'enrolled',enrolled_at:'2026-12-08T08:00:00Z',native_status:'unverified'};
const withdrawn={...account,generation:'1f93e2ac-8511-4ba8-ae32-46b287654321',enrollment:'withdrawn'};
const command=operation=>`bash /opt/redimo-nexus/current/codex-personal.sh ${operation} ${account.generation} ${account.profile_id}`;
const slot=(key,name,modes,methods)=>({provider_key:key,display_name:name,selector_label:name,app_installed:true,modes,access:{methods}});
const slots=[slot('claude','Claude',[],[{id:'claude_personal',flow:'hosted_app',label_sk:'Osobné použitie Claude Code',
  command:claudeCommand,personal_app_url:'https://claude.example/code'}]),
  slot('codex','Codex',['subscription'],[{id:'codex_subscription',nexus_mode:'subscription',label_sk:'Predplatné ChatGPT'}])];
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp',
  '.svg':'image/svg+xml','.woff2':'font/woff2'};
const frames=page=>page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
async function expectText(locator,text){
  const match=locator.filter({hasText:text});
  await match.waitFor();
  assert.equal(await match.textContent(),text);
}

async function open(browser,{profile,drawer=false,missingTerminal=false}={}){
  const context=await browser.newContext({locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
  const posts=[],errors=[];
  const data={
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
    '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.'}],l0_providers:slots,
      message:[],link:[],subscription:[]},
    '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
    '/setup':{revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',
      verified_nodes:1,ready_providers:['claude'],provider_states:{claude:'ready'}},
    '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:[]},
    '/vault/status':{state:'ready'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/transcribe/status':{available:false},'/manager-thread':{threads:[]},'/agent-readiness':{agents:[]},
    '/subscription-calendar':{plans:[],providers:[],totals:{},today:'2026-12-04',until:'2027-01-03'},
    '/terminal/status':drawer?{available:true,origin:terminalOrigin,purposes:[],
      workspace:{revision:1,visible:false,active:shellId,windows:[shell]}}:{available:false,purposes:[]}
  };
  await context.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url()),name=url.pathname;
    if(url.origin===terminalOrigin && name==='/terminal/enter')return route.fulfill({body:'Súkromný terminál'});
    if(url.origin!==origin)return route.abort();
    if(request.method()==='POST'){
      const body=request.postDataJSON();
      posts.push({name,body});
      if(name==='/codex-profile'){
        const answer=await profile?.(body);
        return route.fulfill(answer || {status:404,json:{}});
      }
      if(name==='/provider'){
        if(body.action==='access')return route.fulfill({json:slots.find(entry=>entry.provider_key===body.provider)});
        if(body.action==='status')return route.fulfill({json:{ready:false,login_state:'idle'}});
      }
      if(name==='/terminal/open')return route.fulfill({json:{window:'3'.repeat(16),proof:'x'.repeat(43),entry:terminalOrigin+'/terminal/enter'}});
      return route.fulfill({status:404,json:{}});
    }
    if(Object.hasOwn(data,name))return route.fulfill({json:data[name]});
    const file=name==='/'?'index.html':name.slice(1);
    if(/^[\w.-]+$/.test(file)){
      let body;
      try{body=await fs.readFile(path.join(assets,file));}catch{}
      if(body){
        if(file==='onboarding.js')body+=`
          const mountForCheck=showOnboarding;
          showOnboarding=(parent,chat,provider)=>{
            const open=chat.openTerminal;
            chat.openTerminal=${missingTerminal}?undefined:(source,prepared)=>{
              window.terminalOpens.push(prepared || null);
              if(${drawer})return open(source,prepared);
            };
            if(provider==='claude' && !${drawer})chat.terminalRoute=()=> 'ok';
            return mountForCheck(parent,chat,provider);
          };`;
        return route.fulfill({body,contentType:mime[path.extname(file)] || 'application/octet-stream'});
      }
    }
    return route.fulfill({status:404,json:{}});
  });
  await context.addInitScript(()=>{
    sessionStorage.setItem('access','S'.repeat(43));
    sessionStorage.setItem('nx-browser-session','1');
    window.terminalOpens=[];window.copied=[];
    Object.defineProperty(navigator,'clipboard',{value:{async writeText(value){
      if(window.rejectClipboard)throw Error('clipboard unavailable');
      window.copied.push(value);
    }}});
  });
  const page=await context.newPage();
  page.setDefaultTimeout(5000);
  page.on('pageerror',error=>errors.push(error.message));
  await page.goto(origin+'/#/nexus/rozhovory/37');
  await page.waitForFunction(()=>window.nxAgentWizard && document.querySelector('#content h1') &&
    document.querySelector('main[data-nx-box]') && document.fonts.status==='loaded',null,{timeout:15000});
  async function mount(provider){
    await page.evaluate(()=>window.nxAgentWizard.open({}));
    await page.locator(`.nx-wizard-providers button[data-provider="${provider}"]`).click();
    await page.locator('.nx-wizard-ways input[value="login"]').check();
    const panel=page.locator('dialog .nx-wizard-login .first-provider');
    await panel.waitFor();
    return panel;
  }
  const calls=action=>posts.filter(post=>post.name==='/codex-profile' && (!action || post.body.action===action)).map(post=>post.body);
  return {context,page,posts,errors,mount,calls};
}

async function hidden(browser){
  const {context,page,mount,calls,errors}=await open(browser,{profile:()=>({status:503,json:{error:'personal_enrollment_unavailable'}})});
  try{
    const reply=page.waitForResponse(response=>response.url()===origin+'/codex-profile');
    const panel=await mount('codex');
    await (await reply).finished();
    await frames(page);
    assert.deepEqual(calls(),[{action:'list'}]);
    assert.equal(await panel.getByText(title,{exact:true}).count(),0);
    assert.equal(await panel.getByRole('button',{name:'Pridať osobný účet'}).count(),0);
    assert.doesNotMatch(await panel.textContent(),/personal_enrollment_unavailable/);
    assert.deepEqual(errors,[]);
  }finally{await context.close();}
}

async function profiles(browser){
  let releaseLaunch,launchError,created,removed=false;
  const pendingLaunch=new Promise(resolve=>{releaseLaunch=resolve;});
  let launches=0;
  const {context,page,mount,calls,errors}=await open(browser,{profile:async body=>{
    switch(body.action){
      case 'list':return {json:{accounts:[{...account,enrollment:removed?'withdrawn':'enrolled'},withdrawn,...(created?[created]:[])]}};
      case 'enroll':created={...account,generation:body.request_id};return {json:created};
      case 'status':return {json:{...account,native_status:'signed_in'}};
      case 'launch_login':
        if(++launches===1)await pendingLaunch;
        if(launchError)return launchError;
        return {json:launch};
      case 'launch_logout':return {status:503,json:{error:'terminal_service_unavailable'}};
      case 'open_login':return {json:{...account,terminal_command:command('login')}};
      case 'open_logout':return {json:{...account,terminal_command:command('logout')}};
      case 'withdraw':removed=true;return {json:{...account,enrollment:'withdrawn'}};
    }
  }});
  try{
    const panel=await mount('codex');
    const section=panel.locator('section').filter({has:page.getByRole('heading',{name:title,exact:true})});
    const profileLabel='Profil '+account.generation.slice(-8);
    const row=section.getByText(profileLabel,{exact:true}).locator('..');
    const status=row.getByRole('status');
    await expectText(status,'Prihlásenie zatiaľ nie je overené.');
    assert.deepEqual(await section.locator('strong').allTextContents(),[profileLabel]);
    const html=await page.content();
    assert.ok(!html.includes(account.profile_id) && !html.includes(account.generation) && !html.includes(withdrawn.generation.slice(-8)));

    const refreshed=page.waitForResponse(response=>response.url()===origin+'/codex-profile' && response.request().postDataJSON().action==='list');
    await section.getByRole('button',{name:'Pridať osobný účet',exact:true}).click();
    await refreshed;
    const [enrollment]=calls('enroll');
    assert.match(enrollment.request_id,uuid);
    assert.deepEqual(enrollment,{action:'enroll',request_id:enrollment.request_id,confirm:true});
    await section.getByText('Profil '+enrollment.request_id.slice(-8),{exact:true}).waitFor();
    assert.deepEqual(calls().slice(0,3).map(call=>call.action),['list','enroll','list']);

    const login=row.getByRole('button',{name:'Prihlásiť v termináli',exact:true});
    const sent=page.waitForRequest(request=>request.url()===origin+'/codex-profile' && request.postDataJSON().action==='launch_login');
    await login.dblclick();
    await sent;
    assert.ok(await login.isDisabled());
    assert.equal(calls('launch_login').length,1);
    releaseLaunch();
    const continued='Prihlásenie pokračuje v súkromnom termináli. Potom zvoľ Overiť prihlásenie.';
    await expectText(status,continued);
    await login.click();
    await page.waitForFunction(()=>window.terminalOpens.length===2);
    assert.deepEqual(await page.evaluate(()=>window.terminalOpens),[launch,launch]);
    const requests=calls('launch_login');
    assert.equal(requests.length,2);
    for(const request of requests){
      assert.match(request.request_id,uuid);
      assert.deepEqual(request,{action:'launch_login',generation:account.generation,request_id:request.request_id,confirm:true});
    }
    assert.notEqual(requests[0].request_id,requests[1].request_id);

    launchError={status:429,json:{error:'window_capacity'}};
    await login.click();
    await expectText(status,'Je otvorených priveľa okien terminálu.');
    launchError={status:409,json:{error:'personal_profile_withdrawn'}};
    await login.click();
    await expectText(status,'Účet bol odobratý.');
    assert.deepEqual(calls('open_login'),[]);

    launchError={status:503,json:{error:'personal_terminal_unavailable'}};
    await login.click();
    await expectText(row.locator('code'),command('login'));
    await row.getByRole('button',{name:'Skopírovať príkaz',exact:true}).click();
    await expectText(status,'Príkaz je skopírovaný.');
    assert.deepEqual(await page.evaluate(()=>window.copied),[command('login')]);
    assert.deepEqual(calls('open_login'),[{action:'open_login',generation:account.generation,confirm:true}]);
    assert.equal((await page.evaluate(()=>window.terminalOpens)).length,2);

    await row.getByRole('button',{name:'Odhlásiť',exact:true}).click();
    await expectText(row.locator('code'),command('logout'));
    const [logout]=calls('launch_logout');
    assert.match(logout.request_id,uuid);
    assert.deepEqual(logout,{action:'launch_logout',generation:account.generation,request_id:logout.request_id,confirm:true});
    assert.deepEqual(calls('open_logout'),[{action:'open_logout',generation:account.generation,confirm:true}]);

    await row.getByRole('button',{name:'Overiť prihlásenie',exact:true}).click();
    await expectText(status,'Prihlásené v tomto profile, účet neoverený.');
    assert.deepEqual(calls('status'),[{action:'status',generation:account.generation}]);

    await row.getByRole('button',{name:'Odobrať účet',exact:true}).dblclick();
    const confirm=row.getByRole('button',{name:'Naozaj odobrať',exact:true});
    await confirm.waitFor();
    assert.deepEqual(calls('withdraw'),[]);
    await confirm.click();
    await row.waitFor({state:'detached'});
    assert.deepEqual(calls('withdraw'),[{action:'withdraw',generation:account.generation,confirm:true}]);
    assert.deepEqual(calls().slice(-2).map(call=>call.action),['withdraw','list']);
    assert.equal(await section.locator('strong').count(),1);
    assert.deepEqual(errors,[]);
  }finally{releaseLaunch();await context.close();}
}

async function terminal(browser,missingTerminal){
  const {context,page,mount,calls,posts,errors}=await open(browser,{drawer:!missingTerminal,missingTerminal,profile:body=>{
    if(body.action==='list')return {json:{accounts:[account]}};
    if(body.action==='launch_login')return {json:launch};
    if(body.action==='open_login')return {json:{terminal_command:command('login')}};
  }});
  try{
    const panel=await mount('codex');
    await panel.getByRole('button',{name:'Prihlásiť v termináli',exact:true}).click();
    if(missingTerminal){
      await expectText(panel.locator('code'),command('login'));
      assert.deepEqual(calls().map(call=>call.action),['list','open_login']);
    }else{
      await page.locator('#nx-terminal').waitFor();
      await page.locator('dialog.nx-wizard').waitFor({state:'detached'});
      await page.locator('#nx-terminal iframe').waitFor({state:'attached'});
      assert.deepEqual(posts.filter(post=>post.name==='/terminal/open').map(post=>post.body),[{workspace:windowId}]);
      assert.deepEqual(await page.evaluate(()=>window.terminalOpens),[launch]);
    }
    assert.deepEqual(errors,[]);
  }finally{await context.close();}
}

async function claude(browser){
  const {context,page,mount,calls,errors}=await open(browser);
  try{
    const panel=await mount('claude');
    await expectText(panel.locator('code'),claudeCommand);
    assert.equal(await panel.getByText(title,{exact:true}).count(),0);
    assert.equal(await panel.getByRole('link',{name:'Otvoriť pripojené relácie Claude Code',exact:true}).getAttribute('href'),
      'https://claude.example/code');
    const copy=panel.getByRole('button',{name:'Skopírovať príkaz',exact:true});
    await copy.click();
    await expectText(panel.getByRole('status'),'Príkaz je skopírovaný.');
    assert.deepEqual(await page.evaluate(()=>window.copied),[claudeCommand]);
    await page.evaluate(()=>{window.rejectClipboard=true;});
    await copy.click();
    await expectText(panel.getByRole('status'),'Označený príkaz skopíruj ručne.');
    assert.deepEqual(await page.evaluate(()=>[document.activeElement.tagName,window.getSelection().toString()]),['CODE',claudeCommand]);
    await panel.getByRole('button',{name:'Otvoriť terminál Ubuntu',exact:true}).click();
    assert.deepEqual(await page.evaluate(()=>window.terminalOpens),[null]);
    assert.deepEqual(calls(),[]);
    assert.deepEqual(errors,[]);
  }finally{await context.close();}
}

(async()=>{
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  try{
    await hidden(browser);
    await profiles(browser);
    await terminal(browser,false);
    await terminal(browser,true);
    await claude(browser);
    console.log('PASS osobné profily Codex v sprievodcovi, súkromný terminál, kopírovanie a Claude');
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
