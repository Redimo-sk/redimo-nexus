// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Start speed (CEO 9. 12.: Nexus opens slowly after sign-in): the first conversation takes the /state answer
// app.js has just loaded (window.nexusFirstState) instead of asking /state a second time. Opens the real
// console (index.html, app.js, first-chat.js from NEXUS_SRC) against a synthetic fixture and counts GET
// /state until the first conversation shows its history: exactly one. NEXUS_BASE_FIRST_CHAT names a
// first-chat.js without the change; with it the count must be two (the check catches the old behaviour).
const fs=require('node:fs/promises');
const path=require('node:path');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const base=process.env.NEXUS_BASE_FIRST_CHAT || null;
const origin='https://nexus.invalid';
const policy="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
const message=Array.from({length:3},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis.',recipients:[]}],l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics:[]},'/project-repository':{projects:[],release:{source:'/source'}},
 '/onboarding':{guide_revision:1,guide:'Príručka',attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false},'/terminal/status':{available:false,purposes:[]}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.svg':'image/svg+xml','.woff2':'font/woff2','.webp':'image/webp'};
async function count(browser,firstChat){
  const ctx=await browser.newContext({viewport:{width:1440,height:820},locale:'sk-SK',serviceWorkers:'block'});
  let reads=0;
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin!==origin)return r.abort();
    if(u.pathname==='/state' && r.request().method()==='GET')reads++;
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(!/^[\w.-]+$/.test(name))return r.fulfill({status:404,body:''});
    try{
      const body=name==='first-chat.js' && firstChat?await fs.readFile(firstChat):await fs.readFile(path.join(assets,name));
      return r.fulfill({status:200,body,contentType:mime[path.extname(name)]||'application/octet-stream',
        headers:name==='index.html'?{'Content-Security-Policy':policy}:undefined});
    }catch{return r.fulfill({status:404,body:''});}
  });
  // A signed-in owner session, as in check_right_strip.cjs.
  await ctx.addInitScript(s=>{try{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');}catch{}},
    require('node:crypto').randomBytes(32).toString('base64url'));
  const page=await ctx.newPage();
  await page.goto(origin+'/');
  await page.getByText('Skúšobná správa 3').first().waitFor({timeout:30000});
  // The periodic refresh comes after 15 s; anything before is part of opening.
  await page.waitForTimeout(1500);
  const offered=await page.evaluate(()=>'nexusFirstState' in window);
  await ctx.close();
  return {reads,offered};
}
(async()=>{
  const browser=await chromium.launch(process.env.CHROME_CHANNEL?{channel:process.env.CHROME_CHANNEL}:{});
  try{
    const now=await count(browser,null);
    assert.equal(now.offered,false,'the first state must not stay offered after the first route');
    assert.equal(now.reads,1,`opening read /state ${now.reads}×`);
    let caught='';
    if(base){
      const old=await count(browser,base);
      assert.equal(old.reads,2,`without the change opening read /state ${old.reads}×`);
      caught=', old first-chat.js caught (2×)';
    }
    console.log(`PASS ${browser.version()}: opening reads /state once, offer removed after the first route${caught}.`);
  }finally{await browser.close();}
})().catch(e=>{console.error('FAIL',e.message);process.exit(1);});
