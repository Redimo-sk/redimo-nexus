// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {resolve}=require('node:path');
const src=resolve(__dirname,'../foundation');
const records=Array.from(['ready','busy','offline','stale','quota_exhausted','unknown','unbound','unavailable','new_code'],(state,i)=>({
  id:String(i+1),name:'Agent '+i,provider:'Provider '+i,device:null,role:'L0+',eligible:i===0?true:i===5?null:false,
  state,reason:null,observed_at:'2025-01-03T11:10:00Z',limits:[]
}));
records[0].name='Agent <sample>';
records[0].reason='raw-sensitive-test';
records[0].limits=[
  {window:'5h',used_percent:0,reset_at:'2025-01-03T12:20:00Z',source:'fixture',observed_at:null,freshness:'fresh'},
  {window:'weekly',remaining:'0.00',used_percent:100,reset_at:null,source:null,observed_at:null,freshness:'stale'}
];
const state={mode:'owner-mariadb',first:1,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
  item:[{id:1,kind:'chat',name:'First',detail:''}],message:[],link:[],subscription:[]};
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
  try {
    for(const width of [320,390,1440]){
      const page=await browser.newPage({viewport:{width,height:900}});
      const errors=[];page.on('pageerror',err=>errors.push(err.message));
      let agents=records,failure=0,reads=0;
      await page.route('**/*',async r=>{
        const url=new URL(r.request().url()),path=url.pathname;
        if(url.hostname!=='test.invalid')return r.abort();
        if(path==='/')return r.fulfill({contentType:'text/html',body:`<!doctype html><html lang="sk"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/first-chat.css"><body class="nexus-console"><main><aside class="sidebar"><nav id="nav"></nav><input id="search"></aside><section id="content"></section></main><p id="status"></p><script>
        function verifyRisk(){return openWorkspace()} function lockScreen(e){throw Error(e)}
        function showSetupFlow(){return {reload(){}}}
        function composeChat(form){const input=document.createElement('textarea');input.id='draft';form.append(input);return {updateMembers(){}}}
        </script><script src="/first-chat.js"></script><script src="/nexus-menu.js"></script><script src="/app.js"></script></body></html>`});
        if(['/app.js','/first-chat.js','/nexus-menu.js','/style.css','/first-chat.css','/agent-readiness.js'].includes(path))
          return r.fulfill({contentType:path.endsWith('css')?'text/css':'text/javascript',body:readFileSync(resolve(src,path.slice(1)))});
        if(path==='/state')return r.fulfill({json:state});
        if(path==='/goal')return r.fulfill({json:{tasks:[]}});
        if(path==='/onboarding')return r.fulfill({json:{attempts:[]}});
        if(path==='/manager-thread')return r.fulfill({json:{threads:[]}});
        if(path==='/agent-readiness'){
          reads++;assert.equal(r.request().method(),'GET');
          assert.equal(r.request().headers()['x-nexus-key'],'fixture');
          return failure?r.fulfill({status:failure,body:'{}'}):r.fulfill({json:{agents}});
        }
        return r.abort();
      });
      await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
      await page.goto('http://test.invalid/');
      const draft=page.locator('#draft');await draft.fill('synthetic draft');
      assert.equal(reads,0);
      const disclosure=page.locator('.nx-readiness-disclosure > summary');
      await disclosure.focus();await disclosure.press('Enter');
      await page.getByText('Agent <sample>').waitFor();
      assert.equal(await page.locator('.nx-agent-readiness article').count(),9);
      assert.equal(await page.locator('.nx-agent-window').count(),2);
      assert.equal(await page.getByText('raw-sensitive-test').count(),0);
      const card=page.locator('.nx-agent-readiness article').first();
      assert.match(await card.innerText(),/0\s*%/);assert.match(await card.innerText(),/100\s*%/);
      assert.match(await card.innerText(),/Zastarané/);
      await card.getByText('Zostatok').waitFor();await card.getByText('7 dní').waitFor();
      assert.equal(await page.locator('.nx-agent-readiness article').last().getByText('Stav neznámy').count(),1);
      const fits=await card.evaluate(el=>{
        const bounds=el.getBoundingClientRect();
        return el.scrollWidth<=el.clientWidth+1 && bounds.left>=-1 && bounds.right<=window.innerWidth+1;
      });
      assert.ok(fits,'card overflows at '+width);
      await disclosure.click();
      assert.equal(await draft.inputValue(),'synthetic draft');
      await page.evaluate(()=>{location.hash='#/nexus/organizacia/agenti';});
      await page.getByRole('heading',{name:'Agenti',exact:true}).waitFor();
      await page.getByText('Agent <sample>').waitFor();
      failure=503;
      const refresh=page.getByRole('button',{name:'Obnoviť stav',exact:true});
      await refresh.click();
      await page.getByText('Obnovenie zlyhalo. Zobrazujú sa posledné načítané údaje.').waitFor();
      assert.equal(await refresh.evaluate(el=>el===document.activeElement),true);
      failure=403;await refresh.click();
      await page.getByText('Otvor odkaz z aktuálneho spustenia.').waitFor();
      assert.equal(await page.locator('.nx-agent-readiness article').count(),0);
      failure=0;agents=[];await refresh.click();
      await page.getByText('Táto inštalácia zatiaľ neeviduje žiadnych agentov.').waitFor();
      assert.equal(await page.locator('.nx-agent-readiness article').count(),0);
      assert.deepEqual(errors,[]);
      console.log(width+'px: nav, chat draft, all states and two windows, refresh and empty state passed');
      await page.close();
    }
  } finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
