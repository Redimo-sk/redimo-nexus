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

async function check(browser,width,target,catalogue){
  const slots=Object.entries(catalogue).map(([key,access])=>({
    provider_key:key,display_name:key,selector_label:key,app_installed:false,
    modes:[],
    prepare_state:'available',access:{...access,methods:access.methods.map(m=>({...m,
      app_installed:false,prepare_state:'available'}))}
  }));
  const data={
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Fixture'},
    '/state':{mode:'owner-mariadb',first:17,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item:[{id:17,kind:'chat',name:'Prvý rozhovor',detail:''}],l0_providers:slots,message:[],link:[],subscription:[]},
    '/setup':{revision:1,manager_draft:null,managers_target:1,manager_providers:['codex'],
      nodes_target:target,path:'new',verified_nodes:null,ready_providers:[]},
    '/onboarding':{guide_revision:1,guide:'Fixture',attempts:[]},'/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
    '/handbook':{topics:[]},'/notifications':{totalCount:1,unreadCount:1,activeSeverity:'warning',notifications:[{id:'1',revision:'1',module:'nexus-topology',notificationType:'single-node',title:'Jeden uzol',href:'/start',severity:'warning',isRead:false}],nextCursor:null},
    '/vault/status':{state:'awaiting_owner'},'/transcribe/status':{available:false}
  };
  const ctx=await browser.newContext({viewport:{width,height:900},reducedMotion:'reduce',serviceWorkers:'block'});
  try{
    const page=await ctx.newPage(),mutations=[],errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await ctx.route('**/*',async r=>{
      const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
      if(r.request().method()!=='GET' && u.pathname!=='/provider')mutations.push(u.pathname);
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
    // Below 900 px one workspace box is visible at a time: the settings live in the context box.
    await page.locator('.first-conversation').waitFor({state:'attached'});
    const show=async box=>{const choice=page.locator('.nx-box-switch button[data-nx-box="'+box+'"]');if(await choice.isVisible())await choice.click();};
    await show('context');

    const cta='Pripraviť druhý uzol', link='/START-VM.html#priprava-druheho-uzla';
    const settings=page.locator('.manager-settings');
    await settings.locator('summary').first().click();
    await settings.getByText('Ako pripraviť ďalšie uzly',{exact:true}).click();
    assert.equal(await settings.getByRole('link',{name:cta}).getAttribute('href'),link);
    await page.locator('#nx-notification-bell').click();
    await page.locator('#nx-notification-panel').getByRole('link',{name:cta}).click();

    await page.locator('dialog[open] [data-guide-anchor=priprava-druheho-uzla]').waitFor();
    assert(await page.getByText('Test-NetConnection',{exact:false}).count());
    await page.getByRole('button',{name:'Späť do pracovného priestoru Nexus'}).click();
    await page.waitForFunction(()=>!document.querySelector('.nx-workspace-guide[open]'));
    assert(await settings.isVisible());
    assert.deepEqual(mutations,[]);
    assert.deepEqual(errors,[]);
    console.log(width,'target',target,'existing warning -> preparation chapter; no mutation');
  }finally{await ctx.close();}
}
(async()=>{
  const catalogue=JSON.parse(await fs.readFile(path.join(root,'provider-access.json'),'utf8')).providers;
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try { for(const target of [1,2,3])await check(browser,target===2?390:1440,target,catalogue); }
  finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
