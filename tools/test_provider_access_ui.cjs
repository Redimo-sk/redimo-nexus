// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The released workspace runs in a fresh Chrome context; all traffic is intercepted.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const root=path.resolve(__dirname,'../foundation');
const origin='https://nexus.invalid';
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2'};

async function check(browser,width,installed,catalogue,deviceFlow=false){
  const slots=Object.entries(catalogue).map(([key,access])=>({
    provider_key:key,display_name:key,selector_label:key,app_installed:installed,
    modes:installed?[...new Set(access.methods.map(m=>m.nexus_mode).filter(Boolean))]:[],
    prepare_state:'available',access:{...access,methods:access.methods.map(m=>({...m,
      app_installed:installed,prepare_state:'available'}))}
  }));
  const data={
    '/consent':{accepted:!deviceFlow,version:'a'.repeat(64),sequence:1,text:'Fixture'},
    '/state':{mode:'owner-mariadb',first:17,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item:[{id:17,kind:'chat',name:'Prvý rozhovor',detail:''}],l0_providers:slots,message:[],link:[],subscription:[]},
    '/setup':{revision:1,manager_draft:{target:1,providers:[]},managers_target:null,manager_providers:null,
      nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
    '/onboarding':{guide_revision:1,guide:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
    '/handbook':{topics:[]},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/vault/status':{state:'awaiting_owner'},'/transcribe/status':{available:false}
  };
  const ctx=await browser.newContext({viewport:{width,height:900},reducedMotion:'reduce',serviceWorkers:'block'});
  try{
    const page=await ctx.newPage(),mutations=[],errors=[];
    let loginState=deviceFlow?'reconnect_required':'idle', outage=false;
    const counts={login:0,confirmed:0,consent:0};
    page.on('pageerror',e=>errors.push(e.message));
    await ctx.route('**/*',async r=>{
      const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
      if(deviceFlow && u.pathname==='/consent' && r.request().method()==='POST'){
        assert.equal(r.request().postDataJSON().decision,'accept');
        counts.consent++;data['/consent'].accepted=true;
      }
      if(deviceFlow && u.pathname==='/setup' && r.request().method()==='POST'){
        const step=r.request().postDataJSON();
        assert.equal(step.step,'manager_slot');assert.equal(step.provider,'codex');
        counts.confirmed++;Object.assign(data['/setup'],{revision:2,managers_target:1,manager_providers:['codex'],manager_draft:null});
      }
      if(u.pathname==='/provider'){
        const request=r.request().postDataJSON();if(request.action!=='status')mutations.push(request.action);
        if(deviceFlow && request.provider==='codex'){
          assert.equal(counts.consent,1);assert.equal(request.mode,'subscription');assert.equal(request.access_method,'chatgpt_device');
          if(request.action==='disconnect'){
            assert.equal(loginState,'reconnect_required');loginState='idle';
            return r.fulfill({json:{ready:false,login_state:'idle'}});
          }
          if(request.action==='login'){
            counts.login++;loginState='pending';
            return r.fulfill({json:{url:'https://auth.openai.com/codex/device',code:'QA-SAMPLE'}});
          }
          assert.equal(request.action,'status');
          if(outage)return r.fulfill({status:503,json:{}});
          data['/setup'].ready_providers=loginState==='ready'?['codex']:[];
          return r.fulfill({json:{ready:loginState==='ready',account_verified:loginState==='reconnect_required',login_state:loginState}});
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
    const provider=page.locator('select[name=manager_provider]');
    const account=page.locator('#first-setup .first-provider:visible');
    const mode=account.locator('select[name=mode]');
    async function checkHelp(method){
      const label=method.id.startsWith('qwen_cloud_')
        ? (method.billing==='subscription'?'Návod k členskému plánu':'Návod k API kľúčom')
        : 'Oficiálny návod';
      const link=account.getByRole('link',{name:label,exact:true});
      await link.waitFor();
      assert.equal(await link.getAttribute('href'),method.guide_url);
      assert.equal(await link.getAttribute('target'),'_blank');
      assert.deepEqual(new Set((await link.getAttribute('rel')).split(/\s+/)),new Set(['noopener','noreferrer']));
      assert.equal(await account.locator('a').evaluateAll((links,url)=>links.filter(a=>a.href===url).length,method.guide_url),1);
      if(method.id.startsWith('qwen_cloud_'))assert.equal(await account.getByRole('link',{name:'Otvoriť konzolu poskytovateľa'}).count(),0);
    }
    if(deviceFlow){
      await page.locator('#risk-accept').click();
      await provider.selectOption('codex');
      await mode.selectOption({label:'Účet ChatGPT'});
      const login=account.getByRole('button',{name:'Prihlásiť cez ChatGPT',exact:true});
      const method=catalogue.codex.methods.find(m=>m.id==='chatgpt_device');
      const reconnect=account.locator('[data-login-state="reconnect_required"]');
      await reconnect.waitFor();
      assert.match(await reconnect.innerText(),/odpoj účet.*znova prihlás cez ChatGPT/);
      assert.equal(await login.count(),0);
      assert.equal(await page.getByRole('button',{name:'Potvrdiť manažéra'}).count(),0);
      assert.equal(await account.getByRole('heading',{name:'Prihlásenie cez predplatné'}).count(),0);
      await checkHelp(method);
      assert.deepEqual(mutations,[]);
      await account.getByRole('button',{name:'Odpojiť účet'}).click();
      await account.locator('[data-login-state="idle"]').waitFor();
      assert.equal(await provider.inputValue(),'codex');
      assert.equal(await mode.locator('option:checked').innerText(),'Účet ChatGPT');
      for(const end of ['failed','expired','ready']){
        await login.click();
        await account.getByRole('link',{name:'Otvoriť prihlásenie'}).waitFor();
        await checkHelp(method);
        if(end==='ready'){
          outage=true;
          await page.reload();await provider.waitFor();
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
      assert.equal(counts.confirmed,1);assert.equal(counts.login,3);
      assert.deepEqual(mutations,['disconnect','login','login','login']);assert.deepEqual(errors,[]);
      console.log('PASS real Chrome: consent, Codex subscription device flow, failure/retry, expiration/retry, reload during outage, automatic success and explicit slot confirmation.');
      return;
    }
    await provider.waitFor();
    const keys=await provider.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value));
    assert.deepEqual(new Set(keys),new Set(Object.keys(catalogue)));
    for(let i=0;i<keys.length;i++){
      await provider.focus();await provider.press(i?'ArrowDown':'Home');
      const key=keys[i];assert.equal(await provider.inputValue(),key);
      assert.equal(await mode.inputValue(),key==='claude'?'claude_personal':'');
      if(key==='claude')await mode.selectOption('');
      assert(!/API má vlastnú fakturáciu|0,10 USD/.test(await account.innerText()));
      await provider.press('Tab');assert(await mode.evaluate(el=>document.activeElement===el));
      const methods=catalogue[key].methods;
      const ordered=[...methods.filter(m=>m.id==='claude_personal'),...methods.filter(m=>m.nexus_mode),...methods.filter(m=>!m.nexus_mode && m.id!=='claude_personal')];
      const labels=await mode.locator('optgroup').evaluateAll(nodes=>nodes.map(n=>n.label));
      assert(labels.includes('Pripojenie manažéra k Nexusu'));
      assert.equal(labels.includes('Samostatné použitie u poskytovateľa'),methods.some(m=>!m.nexus_mode));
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
        if(!m.nexus_mode){
          await account.getByText('Tento spôsob nepripojí manažéra k úlohám v Nexuse.').waitFor();
          assert.equal(await account.locator('input[name=credential]').count(),0);
          if(['hosted_app','hosted_service'].includes(m.flow))
            assert.equal(await account.getByRole('button',{name:/Nainštalovať/}).count(),0);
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
    const docLabel=installed?'Návod k členskému plánu':'Návod k API kľúčom';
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
      const personal=catalogue.claude.methods[0];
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
  const browser=await chromium.launch({channel:process.argv.includes('--edge')?'msedge':'chrome',headless:true,args:['--disable-background-networking']});
  try{if(process.argv.includes('--codex-flow')){await check(browser,390,true,catalogue,true);return;}for(const width of [390,1440])for(const installed of [false,true])await check(browser,width,installed,catalogue);}
  finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
