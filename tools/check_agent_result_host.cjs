// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms are in foundation/ADDITIONAL-TERMS.md.
// Exercise the real card controls with a synthetic readiness projection.
// NEXUS_MUTATE=agent-name substitutes the display name for the card identity and must fail.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const {chromium}=require('playwright');
const {open,data,origin,noteSecurity}=require('./check_header_search.cjs');

const name='Rovnaké skúšobné meno';
const agents=['a','b'].map(key=>({id:'test-agent-'+key,name,provider:'test-provider',
  role:null,state:'ready',device:'test-device-'+key,limits:[]}));
const slot={id:'manager-slot:test-slot',name:'test-slot',provider:'test-slot',
  role:'L0+',state:'unbound',device:null,limits:[]};
data['/state'].l0_providers=[{provider_key:slot.provider,display_name:slot.name}];
data['/subscription-calendar']={entries:[]};

async function openField(page,touch){
  const field=page.locator('#search'),lens=page.locator('#nx-search-trigger');
  if(!await field.isVisible()){
    if(touch)await lens.tap();
    else await lens.press('Enter');
  }
  await field.waitFor({state:'visible'});
  return field;
}

async function settleCard(page){
  const card=page.locator('.nx-agent-card');
  await page.locator('.nx-agent-card:not([aria-busy])').waitFor();
  assert.equal(await card.count(),1);
  return card;
}

async function run(browser,width){
  const touch=width===320;
  data['/agent-readiness']={agents:[...agents,slot]};
  const {ctx,page,errors}=await open(browser,width,{touch});
  try{
    let writes=0,reads=0;
    page.on('request',r=>{
      if(!['GET','HEAD'].includes(r.method()))writes++;
      if(new URL(r.url()).pathname==='/agent-readiness')reads++;
    });
    await page.goto(origin+'/#/nexus/organizacia');
    const group=page.locator('#nav section.nx-level3-group').filter({has:page.locator('h2 a[data-nx-level3="agenti"]')});
    const heading=group.locator('h2 a');
    await heading.waitFor({state:'attached'});
    assert.equal(await heading.getAttribute('href'),'#/nexus/organizacia/agenti');
    const results=group.locator('button.nx-agent-card-open[data-nx-level3="agenti"][data-nx-record]');
    const ids=()=>results.evaluateAll(buttons=>buttons.map(button=>button.dataset.nxRecord));
    const byId=id=>group.locator(`button[data-nx-record="${id}"]`);
    const openerDetails=()=>page.evaluate(()=>window.testAgentOpens);
    await page.evaluate(()=>{
      window.testAgentOpens=[];
      document.addEventListener('nexus-agent-card-open',event=>window.testAgentOpens.push(event.detail));
    });
    const field=await openField(page,touch);
    assert.deepEqual(await ids(),[...agents,slot].map(agent=>agent.id));
    assert.match(await byId(slot.id).innerText(),/L0\+/);
    await field.fill(agents[1].device.toUpperCase());
    assert.deepEqual(await ids(),[agents[1].id]);
    await field.fill(name);
    assert.deepEqual(await ids(),agents.map(agent=>agent.id));
    assert.equal(reads,0,'typing requests the projection again');

    await field.dispatchEvent('keydown',{key:'Enter',isComposing:true,bubbles:true});
    assert.deepEqual(await openerDetails(),[]);
    const url=page.url();
    async function checkCard(agent,index){
      const card=await settleCard(page);
      assert.deepEqual((await openerDetails())[index],
        {agent_id:agent.id,provider:agent.provider,name:agent.name},'card gets the exact projection identity');
      assert.equal(await card.getByText(agent.device,{exact:true}).count(),1);
      assert.equal(page.url(),url);
      await page.keyboard.press('Escape');
      assert.equal(await card.count(),0);
      assert.equal(await page.locator('main').getAttribute('data-nx-box'),'nav');
      assert(await byId(agent.id).evaluate(button=>button===document.activeElement));
      assert.equal(await field.inputValue(),name);
    }

    await field.press('Enter');
    await checkCard(agents[0],0);
    if(touch)await byId(agents[1].id).tap();else await byId(agents[1].id).click();
    await checkCard(agents[1],1);

    // The first row moves to the end. On touch, exercise the insertBefore fallback.
    const first=byId(agents[0].id);
    await first.focus();
    const focused=await first.elementHandle();
    if(touch)await focused.evaluate(button=>{button.closest('ul').moveBefore=undefined;});
    data['/agent-readiness']={agents:[agents[1],agents[0],slot]};
    const beforeRefresh=reads;
    await page.evaluate(()=>refreshState());
    assert.equal(reads,beforeRefresh+1);
    assert.deepEqual(await ids(),[agents[1].id,agents[0].id]);
    assert(await focused.evaluate(button=>button.isConnected && button===document.activeElement));

    const replacement={...agents[1],id:'test-agent-rebound'};
    data['/agent-readiness']={agents:[replacement,slot]};
    await page.evaluate(()=>refreshState());
    assert.deepEqual(await ids(),[replacement.id]);
    assert.equal(await byId(agents[0].id).count(),0);
    assert.equal(await byId(agents[1].id).count(),0);
    await page.evaluate(()=>document.dispatchEvent(new CustomEvent('nexus-agent-card-open',{detail:window.testAgentOpens[0]})));
    const stale=await settleCard(page);
    assert.equal(await stale.getByText('Tento agent už nie je v zozname agentov. Karta je nedostupná.').count(),1);
    await page.keyboard.press('Escape');

    await page.route('**/agent-readiness',route=>route.fulfill({status:503,json:{error:'readiness_unavailable'}}));
    await page.route('**/state',route=>route.fulfill({status:503,json:{error:'database_unavailable'}}));
    assert.equal(await page.evaluate(()=>refreshState().then(()=>false,()=>true)),true);
    assert.equal(await group.count(),0);
    await noteSecurity(page,errors);
    assert.deepEqual(errors,[]);
    assert.equal(writes,0);
    return {width,touch,duplicateDisplayName:true,firstAgentFromSearch:agents[0].id,secondAgentFromClick:agents[1].id,
      focusReturned:true,focusKeptOnReorder:true,replacedId:true,staleCardUnavailable:true,groupHiddenOnFailure:true,writes};
  }finally{await ctx.close();}
}

(async()=>{
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  try{
    const rows=[];
    for(const width of [1440,320])rows.push(await run(browser,width));
    if(process.env.NEXUS_AGENT_PROOF)await fs.writeFile(process.env.NEXUS_AGENT_PROOF,JSON.stringify({chrome:browser.version(),rows},null,2));
    console.log(JSON.stringify(rows));
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
