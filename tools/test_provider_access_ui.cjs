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

async function check(browser,width,installed,catalogue){
  const slots=Object.entries(catalogue).map(([key,access])=>({
    provider_key:key,display_name:key,selector_label:key,app_installed:installed,
    modes:installed?[...new Set(access.methods.map(m=>m.nexus_mode).filter(Boolean))]:[],
    prepare_state:'available',access:{...access,methods:access.methods.map(m=>({...m,
      app_installed:installed,prepare_state:'available'}))}
  }));
  const data={
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Fixture'},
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
    page.on('pageerror',e=>errors.push(e.message));
    await ctx.route('**/*',async r=>{
      const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
      if(u.pathname==='/provider'){
        const request=r.request().postDataJSON();if(request.action!=='status')mutations.push(request.action);
        return r.fulfill({json:{ready:false,login_state:'idle'}});
      }
      if(u.pathname in data)return r.fulfill({json:data[u.pathname]});
      const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
      if(/^[\w.-]+$/.test(name)){
        try{return await r.fulfill({body:await fs.readFile(path.join(root,name)),contentType:mime[path.extname(name)]||'application/octet-stream'});}catch{}
      }
      return r.fulfill({status:404,json:{}});
    });
    await ctx.addInitScript(s=>sessionStorage.setItem('access',s),crypto.randomBytes(32).toString('base64url'));
    await page.goto(origin);
    const provider=page.locator('select[name=manager_provider]');
    const account=page.locator('#first-setup .first-provider:visible');
    const mode=account.locator('select[name=mode]');
    await provider.waitFor();
    const keys=await provider.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value));
    assert.deepEqual(new Set(keys),new Set(Object.keys(catalogue)));
    for(let i=0;i<keys.length;i++){
      await provider.focus();await provider.press(i?'ArrowDown':'Home');
      const key=keys[i];assert.equal(await provider.inputValue(),key);
      assert.equal(await mode.inputValue(),'');
      assert(!/API má vlastnú fakturáciu|0,10 USD/.test(await account.innerText()));
      await provider.press('Tab');assert(await mode.evaluate(el=>document.activeElement===el));
      const methods=catalogue[key].methods;
      const ordered=[...methods.filter(m=>m.nexus_mode),...methods.filter(m=>!m.nexus_mode)];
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
          await account.getByRole('button',{name:/Prihlásiť/}).waitFor();
          assert(!/API má vlastnú fakturáciu/.test(await account.innerText()));
        }
      }
      assert(await mode.evaluate(el=>{const box=el.getBoundingClientRect();return box.left>=0 && box.right<=innerWidth+1;}));
    }
    const languages=JSON.parse(await fs.readFile(path.join(root,'console-locales.json'),'utf8'));
    for(const lang of [...languages.filter(code=>code!=='sk'),'sk']){
      await page.locator('redimo-page-language a[data-page-language="'+lang+'"]').evaluate(link=>link.click());
      await page.waitForFunction(code=>document.documentElement.lang===code ||
        document.documentElement.lang?.split('-')[0]===code,lang);
      const sk='Pripojenie manažéra k Nexusu';
      const expected=lang==='sk'?sk:JSON.parse(await fs.readFile(path.join(root,'console-'+lang+'.json'),'utf8'))[sk];
      assert.equal(await mode.locator('optgroup').first().getAttribute('label'),expected);
      if(lang==='ar')assert.equal(await page.locator('html').getAttribute('dir'),'rtl');
    }
    assert.deepEqual(mutations,[]);assert.deepEqual(errors,[]);
    console.log(width,installed?'installed':'available for install',keys.length,'providers /',Object.values(catalogue).reduce((n,p)=>n+p.methods.length,0),'methods, keyboard PASS');
  }finally{await ctx.close();}
}
(async()=>{
  const catalogue=JSON.parse(await fs.readFile(path.join(root,'provider-access.json'),'utf8')).providers;
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
  try{for(const width of [390,1440])for(const installed of [false,true])await check(browser,width,installed,catalogue);}
  finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
