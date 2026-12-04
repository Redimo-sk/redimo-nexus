// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// The browser fixture intercepts every origin. It uses no external host or owner account.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(__dirname,'../foundation');
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.svg':'image/svg+xml','.webp':'image/webp','.woff2':'font/woff2'};
async function run(browser,origin,width,available=true,personal=false){
  const ctx=await browser.newContext({viewport:{width,height:820}});
  if(personal) await ctx.addInitScript(()=>Object.defineProperty(window,'indexedDB',{get(){throw Error('Persistent key storage is unavailable');}}));
  const tab=await ctx.newPage();
  let token=crypto.randomBytes(32).toString('base64url');
  const code=Array.from(crypto.randomBytes(26),b=>'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'[b%32]).join('');
  let accepted=false,authorized=true,pairError=0,pairs=0,tickets=0,stateReads=0;
  const instance=crypto.randomUUID(), certificate=crypto.randomBytes(32).toString('hex');
  let saved=null,claims=0,logouts=0;
  const challenges=new Map();
  try {
    await ctx.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url());
      if(url.origin!==origin)return r.abort();
      assert(!req.url().includes(code));
      const body=(status,object)=>r.fulfill({status,json:object});
      switch(url.pathname){
        case '/browser/status':return body(200,{available,transport:'https'});
        case '/browser/device/request': {
          const value=req.postDataJSON();
          if(!personal || !value.operation)return body(403,{});
          if(value.operation==='availability')return body(200,{instance,certificate});
          const request_id=crypto.randomUUID(), challenge=crypto.randomBytes(32).toString('base64url');
          challenges.set(request_id,{...value,challenge});
          return body(200,{instance,certificate,request_id,challenge});
        }
        case '/browser/device/claim': {
          const value=req.postDataJSON(), prior=challenges.get(value.request_id);
          if(!personal || !prior)return body(403,{});
          challenges.delete(value.request_id);
          const pub=crypto.createPublicKey({key:Buffer.from(prior.public_key,'base64url'),format:'der',type:'spki'});
          assert(crypto.verify('sha256',Buffer.from(prior.challenge,'base64url'),{key:pub,dsaEncoding:'ieee-p1363'},Buffer.from(value.signature,'base64url')));
          if(value.operation==='enroll'){assert.equal(value.code,code);saved=prior.public_key;}
          else assert.equal(prior.public_key,saved);
          claims++;
          if(value.operation==='forget'){saved=null;return body(200,{forgotten:true});}
          token=crypto.randomBytes(32).toString('base64url');authorized=true;
          return body(200,{session:token});
        }
        case '/browser/pair':
          pairs++;assert.deepEqual(req.postDataJSON(),{code});assert.equal(req.method(),'POST');
          return pairError?body(pairError,{error:'invalid_code'}):body(200,{session:token});
        case '/pair':tickets++;return body(200,{session:token});
        case '/browser/logout':logouts++;assert.equal(req.headers()['x-nexus-key'],token);return body(200,{});
        case '/consent':
          if(!authorized || req.headers()['x-nexus-key']!==token)return body(403,{error:'forbidden'});
          if(req.method()==='POST')accepted=req.postDataJSON().decision==='accept';
          return body(200,{accepted,version:'a'.repeat(64),sequence:1,text:'Synthetic fixture'});
        case '/state':
          assert(accepted);stateReads++;
          return body(200,{first:2,kind:[],item:[{id:2,name:'Fixture',detail:'',kind:'device'}],link:[],message:[]});
      }
      const filename=url.pathname==='/'?'index.html':url.pathname.slice(1);
      if(!/^[a-zA-Z0-9._-]+$/.test(filename))return body(404,{});
      try{return await r.fulfill({body:await fs.readFile(path.join(assets,filename)),contentType:mime[path.extname(filename)]||'application/octet-stream'});}
      catch{return body(404,{});}
    });
    await tab.goto(origin);await tab.locator('#public-risk-next').click();
    if(personal){
      const remember=tab.getByRole('checkbox',{name:/Povoliť návrat po reštarte/});
      await remember.waitFor();assert(!await remember.isChecked());
      const originStamp=await tab.evaluate(()=>performance.timeOrigin);
      await remember.check();await tab.locator('#pair-proof').fill(code);
      await tab.locator('#browser-pair-form button').click();
      await tab.locator('#risk-accept').waitFor();
      assert.equal(claims,1);
      const storage=await tab.evaluate(()=>[sessionStorage.getItem('access'),localStorage.getItem('access')]);
      assert.deepEqual(storage,[null,null]);
      await tab.locator('#risk-accept').click();await tab.locator('#content h1').waitFor();
      authorized=false;await tab.evaluate(()=>window.dispatchEvent(new Event('focus')));
      await tab.waitForFunction(()=>!document.body.hasAttribute('data-risk-pending'));
      await tab.waitForTimeout(300);
      assert.equal(claims,2);assert.equal(await tab.evaluate(()=>performance.timeOrigin),originStamp);
      assert.equal(await tab.locator('#browser-pair-form').isVisible(),false);
      await tab.reload();await tab.locator('#public-risk-next').click();await tab.locator('#browser-pair-form').waitFor();
      assert.equal(claims,2);assert(!await remember.isChecked());
      return;
    }
    const form=tab.locator('#browser-pair-form'),input=tab.locator('#pair-proof'),submit=form.locator('button');
    if(!available || (origin.startsWith('http:') && !origin.includes('127.0.0.1'))){
      await tab.locator('#pair-retry').waitFor();
      assert(!(await input.isVisible()));assert.equal(pairs,0);return;
    }
    await form.waitFor();await input.fill(code);await tab.reload();await tab.locator('#public-risk-next').click();await form.waitFor();assert.equal(await input.inputValue(),'');
    assert(await form.evaluate(f=>f.getBoundingClientRect().right<=innerWidth));
    if(width>1000){
      const picker=tab.locator('redimo-page-language');
      await picker.locator('summary').click();await picker.locator('a[data-page-language="en"]').click();
      await tab.getByRole('heading',{name:'Connect this browser'}).waitFor();
      await picker.locator('summary').click();await picker.locator('a[data-page-language="sk"]').click();
      await tab.getByRole('heading',{name:'Pripojiť tento prehliadač'}).waitFor();
    }
    for(const [status,label] of [[403,'Kód je neplatný'],[410,'Platnosť kódu'],[429,'Príliš veľa'],[503,'Spojenie sa prerušilo']]){
      pairError=status;await input.fill(code);await submit.click();
      await tab.waitForFunction(label=>document.querySelector('#pair-status').textContent.startsWith(label),label);
      assert.equal(await input.inputValue(),'');assert.equal(stateReads,0);
    }
    pairError=0;await input.fill(code);await submit.click();await tab.locator('#risk-accept').waitFor();
    await tab.reload();await tab.locator('#risk-accept').waitFor();assert.equal(stateReads,0);
    const storage=await tab.evaluate(()=>[JSON.stringify(localStorage),JSON.stringify(sessionStorage)]);
    assert(!storage.join('').includes(code));assert(!storage[0].includes(token));
    await tab.locator('#risk-accept').click();await tab.locator('#content h1').waitFor();assert.equal(stateReads,1);
    // Sign out is the last header control; the side panel no longer carries a disconnect button.
    assert.equal(await tab.locator('.sidebar').getByRole('button',{name:/Odpojiť prehliadač|Odhlásiť/}).count(),0);
    assert.equal(await tab.getByRole('button',{name:'Odpojiť prehliadač'}).count(),0);
    const signOut=tab.locator('header.rd-header').getByRole('button',{name:'Odhlásiť',exact:true});
    await signOut.waitFor();
    // Its visible name is the shared icon name (.nx-tip); no title, so no second, native tooltip.
    assert.equal(await signOut.getAttribute('title'),null);
    assert.equal(await tab.locator('.rd-header__toolbar-item--logout .nx-tip').textContent(),'Odhlásiť');
    assert(await signOut.evaluate(b=>b.closest('.rd-header__toolbar')?.lastElementChild?.contains(b)));
    const signOutBox=await signOut.boundingBox();
    assert(signOutBox && signOutBox.x+signOutBox.width<=width && signOutBox.width>=24 && signOutBox.height>=24);
    // A hidden, disabled or consent-covered sign out must not act even when activated by script.
    const before=logouts;
    for(const [hide,show] of [
      [()=>document.body.setAttribute('data-risk-pending',''),()=>document.body.removeAttribute('data-risk-pending')],
      [()=>{document.querySelector('#nx-logout').hidden=true;},()=>{document.querySelector('#nx-logout').hidden=false;}],
      [()=>{document.querySelector('#nx-logout').disabled=true;},()=>{document.querySelector('#nx-logout').disabled=false;}]
    ]){
      await tab.evaluate(hide);
      assert.equal(await tab.evaluate(()=>typeof document.querySelector('#nx-logout').onclick),'function');
      await tab.evaluate(()=>{document.querySelector('#nx-logout').click();});
      // Let any started request reach the fixture before counting.
      await tab.evaluate(()=>fetch('/state-probe').catch(()=>{}));
      assert.equal(logouts-before,0,'hidden sign out sent /browser/logout');
      await tab.evaluate(show);
    }
    assert.equal(await tab.locator('#content h1').isVisible(),true);
    await signOut.click();await tab.locator('#public-risk-next').click();await form.waitFor();
    assert.equal(logouts-before,1);
    assert.equal(await tab.locator('#nx-logout').isVisible(),false);
    await tab.goto(origin+'/#ticket=fixture');await tab.reload();await tab.locator('#public-risk-next').click();await tab.locator('#content h1').waitFor();await tab.reload();await tab.locator('#content h1').waitFor();
    assert.equal(tickets,1);assert.equal(pairs,5);
    authorized=false;await tab.reload();await tab.locator('#public-risk-next').click();await form.waitFor();assert.equal(await tab.evaluate(()=>sessionStorage.getItem('access')),null);
  } finally {await ctx.close();}
}
(async()=>{
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  try{
    await run(browser,'https://nexus.invalid',1280,true,true);
    await run(browser,'https://nexus.invalid',1280);
    await run(browser,'http://127.0.0.1:48231',360);
    await run(browser,'http://nexus.invalid',360);
    await run(browser,'http://127.0.0.1:48231',360,false);
    console.log('PASS RAM-only tab key with IndexedDB unavailable, same-document signed return and fresh authentication after reload; desktop HTTPS, mobile verified loopback, insecure origin refusal, expiry, consent, refresh, session, header sign-out and SSH ticket');
  } finally {await browser.close();}
})().catch(err=>{console.error(err.message);process.exitCode=1;});
