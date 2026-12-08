// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {randomBytes}=require('node:crypto');
const {chromium}=require('playwright');

const root=path.resolve(process.env.NEXUS_TEST_FOUNDATION || path.join(__dirname,'../foundation'));
const origin='https://team-fixture.invalid';
const brief='Skontroluj syntetický zoznam projektov.';
const draft='Rozpísaná skúšobná správa';
const labels={codex:'Codex',claude:'Claude',grok:'Grok'};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2'};

async function scenario(browser,catalog,individual,width){
  let addressed=null;
  const roster=individual?['grok']:['codex','claude','grok'];
  const slots=roster.map(key=>({
    provider_key:key,display_name:labels[key],selector_label:labels[key],app_installed:true,
    modes:[...new Set(catalog[key].methods.map(m=>m.nexus_mode).filter(Boolean))],access:catalog[key]
  }));
  let missing=individual?[]:['claude'],offline=false;
  const posts=[],errors=[];
  const ctx=await browser.newContext({viewport:{width,height:900},reducedMotion:'reduce',serviceWorkers:'block'});
  try{
    await ctx.addInitScript(s=>sessionStorage.setItem('access',s),randomBytes(32).toString('base64url'));
    await ctx.route('**/*',async r=>{
      const req=r.request(),url=new URL(req.url()),p=url.pathname;
      if(url.origin!==origin)return r.abort();
      if(req.method()!=='GET'){
        const data=req.postDataJSON();posts.push([p,data?.action]);
        if(p==='/first-assignment/prepare'){
          assert.equal(missing.length,0);
          assert.deepEqual(Object.keys(data).sort(),['address_selected','brief_digest','expected_roster_revision','request_id']);
          assert.equal(data.address_selected,true);
          assert.equal(data.expected_roster_revision,7);
          assert.equal(data.brief_digest,'b'.repeat(64));
          assert.match(data.request_id,/^[0-9a-f-]{36}$/);
          addressed={state:'prepared_local',addressed_message_id:123,result_state:'new',ordered_steps:[]};
          return r.fulfill({json:addressed});
        }
        if(p==='/provider' && data.action==='status'){
          const ready=roster.includes(data.provider) && !missing.includes(data.provider);
          return r.fulfill({json:{ready,login_state:ready?'ready':'idle'}});
        }
        return r.fulfill({status:403,json:{}});
      }
      if(p==='/onboarding' && offline)return r.fulfill({status:503,json:{}});
      const json={
        '/state':{mode:'owner-mariadb',first:17,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
          item:[{id:17,kind:'chat',name:'Prvý rozhovor',detail:''}],l0_providers:slots,message:[],link:[],subscription:[]},
        '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Fixture'},
        '/setup':{revision:7,manager_draft:null,managers_target:roster.length,manager_providers:roster,verified_nodes:1,
          nodes_target:1,path:'migration',ready_providers:roster.filter(k=>!missing.includes(k))},
        '/onboarding':{guide_revision:1,guide:'Fixture',brief,brief_digest:'b'.repeat(64),attempts:[],first_assignment:{
          state:individual?'individual':missing.length?'waiting_for_managers':'coordination_unavailable',
          missing,coordinated:false,roster_revision:7,can_prepare_local:!individual && !missing.length,can_address_local:!individual && !missing.length,prepared_local:addressed,members:roster.map(provider=>({provider,state:missing.includes(provider)?'unknown':'ready',eligible:!missing.includes(provider)}))}},
        '/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},'/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},
        '/handbook':{topics:[]},'/vault/status':{state:'awaiting_owner'},'/transcribe/status':{available:false},'/terminal/status':{available:false}
      };
      if(Object.hasOwn(json,p))return r.fulfill({json:json[p]});
      const name=p==='/'?'index.html':p.slice(1);
      if(/^[\w.-]+$/.test(name)){
        try{return await r.fulfill({body:await fs.readFile(path.join(root,name)),contentType:mime[path.extname(name)]||'application/octet-stream'});}catch{}
      }
      return r.fulfill({status:404,json:{}});
    });
    const page=await ctx.newPage();page.setDefaultTimeout(7500);
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto(origin);
    const setup=page.locator('#first-setup'),summary=setup.locator('summary',{hasText:'Prvé spoločné zadanie'});
    const manager=setup.locator('[name=manager_account]'),mode=setup.locator('.first-provider:visible [name=mode]');
    const editor=page.locator('textarea[name=body]:visible');
    await editor.fill(draft);
    // Below 900 px one workspace box is visible at a time: setup lives in the context box.
    const show=async box=>{const choice=page.locator('.nx-box-switch button[data-nx-box="'+box+'"]');if(await choice.isVisible())await choice.click();};
    await show('context');
    const button=(scope,name)=>scope.getByRole('button',{name,exact:true});
    const direct=page.getByRole('button',{name:/Odoslať zobrazené zadanie agentovi/});
    if(individual){
      assert.equal(await summary.count(),0);
      await button(setup,'Prejsť k zadaniu migrácie').click();
      await mode.selectOption('subscription');
      await button(setup,'Zobraziť prvé zadanie').click();
      await direct.waitFor();
      assert.equal(await direct.innerText(),'Odoslať zobrazené zadanie agentovi Grok');
    }else{
      const team=summary.locator('..');
      await summary.click();
      await team.getByText(brief,{exact:true}).waitFor();
      assert.deepEqual(await team.locator('li strong').allTextContents(),roster.map(k=>labels[k]));
      assert.deepEqual(await team.locator('li span').allTextContents(),['Pripravený','Stav neznámy','Pripravený']);
      const manage=button(team,'Spravovať účet Claude');
      await manage.focus();await manage.press('Enter');
      assert.equal(await manager.evaluate(n=>n===document.activeElement),true);
      await manager.waitFor();assert.equal(await manager.inputValue(),'claude');
      assert.deepEqual(await manager.locator('option').evaluateAll(ns=>ns.map(n=>n.value)),roster);
      await manager.selectOption('grok');await mode.selectOption('subscription');
      if(await team.evaluate(d=>d.open))await summary.click();
      await button(setup,'Zobraziť prvé zadanie').click();await team.getByText(brief,{exact:true}).waitFor();
      assert.equal(await setup.locator('details[open] > summary',{hasText:'Prvé spoločné zadanie'}).count(),1);
      assert.equal(await manager.inputValue(),'grok');
      assert.equal(await direct.count(),0);
      await summary.click();offline=true;await summary.click();
      await team.getByText('Stav spoločného zadania sa nepodarilo overiť.',{exact:true}).waitFor();
      assert.equal(await team.getByText(brief,{exact:true}).count(),0);
      assert.equal(await direct.count(),0);
      offline=false;missing=[];
      await button(team,'Obnoviť stav').press('Enter');
      await team.getByText('Spoločné odovzdanie práce zatiaľ nie je dostupné.',{exact:true}).waitFor();
      assert.equal(await summary.evaluate(n=>n===document.activeElement),true);
      assert.deepEqual(await team.locator('li span').allTextContents(),roster.map(()=>'Pripravený'));
      assert.equal(await team.getByRole('button',{name:/^Spravovať účet/}).count(),0);
      assert.equal(await direct.count(),0);
      await button(team,'Pripraviť úlohy a uložiť správu pre vybraných manažérov').click();
      await team.getByText('Čiastkové úlohy sú pripravené v Nexuse.').waitFor();
      // Only the managers' names stay controls: each opens its agent card (NexusAgentCard.link).
      assert.equal(await team.locator('button:not(.nx-agent-card-open)').count(),0);
      assert.equal(await team.locator('li strong > button.nx-agent-card-open[aria-haspopup=dialog]').count(),roster.length);
    }
    await show('chat');
    assert.equal(await editor.inputValue(),draft);
    assert.deepEqual(posts.filter(([p,a])=>p!=='/provider' || a!=='status'),individual?[]:[['/first-assignment/prepare',undefined]]);
    assert.deepEqual(errors,[]);
    console.log('PASS',width,individual?'individual Grok preview':'team order, manage, CTA, outage and retry','draft retained; no provider dispatch');
  }finally{await ctx.close();}
}
(async()=>{
  const catalog=JSON.parse(await fs.readFile(path.join(root,'provider-access.json'),'utf8')).providers;
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
  try{for(const width of [390,1440])await scenario(browser,catalog,false,width);await scenario(browser,catalog,true,390);}
  finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
