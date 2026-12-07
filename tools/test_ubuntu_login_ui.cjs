// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The renderer and web assets are the release sources. All HTTP responses are isolated fixtures.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const {randomBytes}=require('node:crypto');
const fs=require('node:fs/promises');
const path=require('node:path');
const sources=path.join(__dirname,'..','foundation');
async function scenario(browser,origin,capability,alternate=false,bootstrap=null,combined=false){
  const ctx=await browser.newContext({locale:'sk'});
  let login=0,devices=0,consent=0,verified=false,closed=false,finishes=0;
  const ordinary=randomBytes(32).toString('base64url');
  const code='A'.repeat(26);
  const offer={text:'Terms shown on this form.',version:'a'.repeat(64),challenge:randomBytes(32).toString('base64url')};
  let serverStatus=401;
  const secret=randomBytes(24).toString('hex'),session=randomBytes(32).toString('base64url');
  try{
    const protectedCalls=[];
    await ctx.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url()),p=url.pathname;
      if(url.origin!==origin)return r.abort();
      if(p.startsWith('/browser/') || ['/state','/pair','/consent','/setup'].includes(p))protectedCalls.push(p);
      const json=(status,obj)=>r.fulfill({status,contentType:'application/json',body:JSON.stringify(obj)});
      assert(!req.url().includes(secret));
      if(p==='/browser/status')return json(200,{available:true,transport:'https',ubuntu_login:capability,first_consent:combined?offer:null});
      if(p==='/browser/login'){
        assert.equal(req.method(),'POST');
        assert.deepEqual(req.postDataJSON(),{username:'fixture',password:secret,...(combined && [200,409].includes(serverStatus)?{first_consent:{decision:'accept',version:offer.version,challenge:offer.challenge}}:{})});
        login++;return json(serverStatus,serverStatus===200?{session}:{});
      }
      if(p.startsWith('/browser/device/')){
        if(req.postDataJSON().operation!=='availability')devices++;
        return json(403,{});
      }
      if(bootstrap){
        if(p==='/browser/pair'){
          assert.deepEqual(req.postDataJSON(),{code});verified=true;return json(200,{session:ordinary});
        }
        if(p==='/browser/logout')return json(200,{});
        if(p==='/bootstrap-access'){
          if(bootstrap==='old')return json(404,{});
          if(req.method()==='POST'){
            assert.equal(req.headers()['x-nexus-key'],ordinary);
            assert.deepEqual(req.postDataJSON(),{confirm:true});assert(verified);closed=true;finishes++;
          }
          return json(200,{open:!closed,verified_device:verified});
        }
        if(p==='/setup'){
          assert.equal(req.method(),'GET');
          return json(200,{revision:3,manager_providers:['codex'],ready_providers:[],provider_states:{},
            managers_target:1,nodes_target:1,path:'new',verified_nodes:1});
        }
        if(p==='/state')return json(200,{mode:'owner-mariadb',kind:[],item:[{id:1,kind:'chat',name:'Fixture',detail:'',recipients:[]}],
          first:1,link:[],message:[],onboarding:true,l0_providers:[{provider_key:'codex',display_name:'Codex'}]});
        if(p==='/goal')return json(200,{revision:0});
        if(p==='/onboarding')return json(200,{});
      }
      if(p==='/consent'){
        assert.equal(req.method(),'GET');assert.equal(req.headers()['x-nexus-key'],verified?ordinary:session);
        consent++;return json(200,{accepted:!!bootstrap,text:'Fixture notice',version:'1',sequence:1});
      }
      const filename=p==='/'?'index.html':p.slice(1);
      if(!/^[a-zA-Z0-9._-]+$/.test(filename))return json(404,{});
      const ext=path.extname(filename);
      try{return await r.fulfill({body:await fs.readFile(path.join(sources,filename)),contentType:{
        '.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp',
        '.woff2':'font/woff2'}[ext]||'application/octet-stream'});}
      catch{return json(404,{});}
    });
    const page=await ctx.newPage();await page.goto(origin);
    const first=page.locator('#public-risk-next');
    const md=await fs.readFile(path.join(sources,'START.md'),'utf8');
    const expected=md.split(/\r?\n/).filter(line=>line.startsWith('>')).map(line=>line.replace(/^> ?/,'').replaceAll('**','')).join('\n').trim().split(/\n\s*\n/);
    assert.deepEqual(await page.locator('#public-risk p').allTextContents(),expected);
    assert(await page.locator('#public-risk').getByText(/Prvý štart urob v oddelenom prostredí/).isVisible());
    assert(await page.locator('#ubuntu-login-form').isHidden());
    await page.locator('#public-risk-exit').click();
    assert.equal(protectedCalls.length,0);
    assert(await page.locator('#public-risk-actions').isHidden());
    assert(await page.locator('#ubuntu-login-form').isHidden());
    await page.reload();await first.click();
    const form=page.locator('#ubuntu-login-form');
    if(origin==='http://nexus.example'){
      await page.locator('#pair-retry').waitFor();
      assert(await form.isHidden());assert.equal(login,0);assert.equal(devices,0);return;
    }
    if(!capability){
      await page.locator('#browser-pair-form').waitFor();assert(await form.isHidden());assert.equal(login,0);return;
    }
    await form.waitFor();assert.equal(devices,0);
    const username=form.locator('[autocomplete=username]'),password=form.locator('[autocomplete=current-password]');
    assert.equal(await password.getAttribute('type'),'password');
    await username.fill('fixture');
    if(combined){assert.equal(await page.locator("#ubuntu-first-terms").innerText(),offer.text);assert.equal(await page.locator("#ubuntu-first-accept").isChecked(),false);}
    for(const code of [401,403,429,503,...(combined?[409]:[]),...(alternate?[]:[200])]){
      serverStatus=code;await password.fill(secret);
      if(combined && [200,409].includes(code)){assert.equal(await page.locator("#ubuntu-first-accept").isChecked(),false);await page.locator("#ubuntu-first-accept").check();}
      const done=page.waitForResponse(r=>r.url()===origin+'/browser/login');
      await password.press('Enter');await done;
      await page.waitForFunction(()=>!document.querySelector('#ubuntu-login-form button').disabled);
      assert.equal(await password.inputValue(),'');assert.equal(devices,0);
      if(code!==200)assert(await form.isVisible());
    }
    if(alternate){
      await page.locator('#pair-alternative').click();
      await page.locator('#browser-pair-form').waitFor();
      assert(await form.isHidden());assert.equal(consent,0);
    }else{
      if(bootstrap){
        const action=name=>page.getByRole('button',{name,exact:true});
        await action('Vytvoriť nový projekt').waitFor();
        if(bootstrap==='old'){
          assert.equal(await action('Overiť bežný vstup').count(),0);return;
        }
        await action('Overiť bežný vstup').click();
        await page.locator('#browser-pair-form').waitFor();
        await action('Vrátiť sa k nastaveniu').click();await action('Overiť bežný vstup').waitFor();
        await action('Overiť bežný vstup').click();await page.locator('#pair-proof').fill(code);
        await page.locator('#browser-pair-form button').click();
        await action('Dokončiť nastavenie prístupu').waitFor();assert.equal(finishes,0);
        await action('Dokončiť nastavenie prístupu').click();
        await page.getByText('Prvotné prihlásenie heslom je ukončené.',{exact:true}).waitFor();
        assert.equal(finishes,1);assert.equal(devices,0);await action('Vytvoriť nový projekt').waitFor();return;
      }
      await page.locator('#risk-accept').waitFor();assert.equal(consent,1);assert.equal(login,5);
      assert(!(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).includes(secret));
    }
  }finally{await ctx.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try{
    for(const origin of ['https://owner.example','http://127.0.0.1:49160'])await scenario(browser,origin,true);
    for(const origin of ['https://owner.example','http://127.0.0.1:49160'])await scenario(browser,origin,true,false,'new');
    await scenario(browser,'https://owner.example',true,false,'new',true);
    await scenario(browser,'https://owner.example',true,false,'old');
    await scenario(browser,'https://owner.example',true,true);
    await scenario(browser,'https://owner.example',false);
    await scenario(browser,'http://nexus.example',true);
    console.log('PASS Chrome: direct and loopback origin, credential autofill semantics, 401/403/429/503, fallback, untrusted HTTP; personal consent, same-tab verification and return, explicit closure, missing endpoint, zero automatic device enrollment.');
  }finally{await browser.close();}
})().catch(err=>{console.error(err.message);process.exitCode=1;});
