// SPDX-License-Identifier: AGPL-3.0-only
// 2001373: the reviewed texts (Konzola 12. 12., psychological review round 2) for a Codex chatgpt_device first plan
// that was not sent because the selected holder has no plan route yet. Chrome uses the release UI and synthetic
// saved data; no provider is contacted. Checked in Chrome (sk): the chat entry of such an attempt, the generic sentence for any
// other not-sent attempt; the cs and en values in every catalogue; and a mutant (the condition removed).
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const root=process.env.CHAT_UI_FOUNDATION || path.resolve(__dirname,'../foundation');
const origin='https://owner.invalid';
const TEXT={sk:'Plán sa neodoslal. Nič sa nespustilo. Vybraný účet Codex ešte nie je pripravený prijímať plány. Dokonči jeho pripojenie a pošli plán znova.',
  cs:'Plán se neodeslal. Nic se nespustilo. Vybraný účet Codex zatím není připraven přijímat plány. Dokončete jeho připojení a pošlete plán znovu.',
  en:'The plan was not sent. Nothing was started. The selected Codex account is not ready to receive plans yet. Finish connecting it and send the plan again.'};
const GENERIC={sk:'Zadanie sa neodoslalo. Skontroluj dostupnosť agenta.',en:'The task was not sent. Check the agent’s availability.'};
const LABEL={sk:'Neodoslané – po pripojení Codexa pošli znova',cs:'Neodesláno – po připojení Codexu pošlete znovu',en:'Not sent – send again after Codex is connected'};
const slots=['Codex','Claude','Grok'].map(name=>({provider_key:name.toLowerCase(),display_name:name,modes:[]}));
const attempt=(provider,mode,method,id,at)=>({provider,runtime_app:null,mode,access_method:method,task_id:null,request_id:id,brief:'Skontroluj termín.',reply:null,
  status:'not_sent',submitted_at:at,answered_at:at});
const fixtures={
  '/state':{first:17,mode:'owner-mariadb',onboarding:true,ai_manager_messages:true,item:[{id:17,kind:'chat',name:'Prvý rozhovor',detail:'',archived:false,recipients:slots.slice(0,2)}],
    kind:[{code:'chat',label:'Rozhovory'}],message:[],link:[],subscription:[],l0_providers:slots},
  '/onboarding':{guide:'Príručka',guide_revision:1,brief:'',attempts:[
    attempt('codex','subscription','chatgpt_device','fixture-codex','2026-12-12 20:00:00'),
    attempt('claude','subscription','claude_subscription','fixture-claude','2026-12-12 20:05:00'),
    attempt('codex','api','fixture_api','fixture-codex-api','2026-12-12 20:10:00')]},
  '/setup':{revision:1,manager_providers:slots.map(s=>s.provider_key),managers_target:3,ready_providers:['claude','codex'],nodes_target:1,verified_nodes:1,path:'new'},
  '/goal':{revision:1,phase:'direction',text:'Porovnať návrhy.',tasks:[]},
  '/consent':{accepted:true,text:'Skúška',version:'a'.repeat(64),sequence:1},
  '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},
  '/vault/status':{state:'ready'},'/handbook':{topics:[]},'/subscription-calendar':{plans:[]},'/agent-readiness':{agents:[]}
};
const mime={html:'text/html',js:'text/javascript',json:'application/json',css:'text/css',woff2:'font/woff2',svg:'image/svg+xml',webp:'image/webp'};
async function entries(browser,locale,dir){
  const page=await browser.newPage({locale,serviceWorkers:'block'});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(30000);
  await page.addInitScript(lang=>{sessionStorage.setItem('access','fixture');if(lang)localStorage.setItem('nexus-locale',lang);},locale==='sk-SK'?null:locale.slice(0,2));
  await page.route('**/*',async r=>{
    const url=new URL(r.request().url());
    if(url.origin!==origin || r.request().method()!=='GET')return r.abort();
    if(Object.hasOwn(fixtures,url.pathname))return r.fulfill({json:fixtures[url.pathname]});
    const file=url.pathname.slice(1)||'index.html';
    if(/^[\w.-]+$/.test(file)){try{return await r.fulfill({body:await fs.readFile(path.join(dir,file)),contentType:mime[file.split('.').at(-1)]||'application/octet-stream'});}catch{}}
    return r.fulfill({status:404,json:{}});
  });
  try{
    await page.goto(origin+'/#/nexus/rozhovory/17');
    const tab=page.locator('.nx-box-switch [data-nx-box=chat]');if(await tab.isVisible())await tab.click();
    const ids=['fixture-codex','fixture-claude','fixture-codex-api'];
    for(const id of ids)await page.locator('[data-event-id$="'+id+'"]').first().waitFor();
    const out={};
    for(const id of ids)out[id]=(await page.locator('[data-event-id$="'+id+'"] p').last().innerText()).trim();
    assert.deepEqual(errors,[]);
    return out;
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome'});
  try{
    const sk=await entries(browser,'sk-SK',root);
    assert.equal(sk['fixture-codex'],TEXT.sk);
    assert.equal(sk['fixture-claude'],GENERIC.sk);
    assert.equal(sk['fixture-codex-api'],GENERIC.sk,'only chatgpt_device gets the route sentence');
    // Catalogues: every locale carries both keys; cs and en exactly as reviewed, the others in English until N2.
    for(const file of (await fs.readdir(root)).filter(f=>/^console-[a-z]{2}\.json$/.test(f))){
      const cat=JSON.parse(await fs.readFile(path.join(root,file),'utf8')),loc=file.slice(8,10);
      assert.equal(cat[TEXT.sk],loc==='cs'?TEXT.cs:TEXT.en,file);
      assert.equal(cat[LABEL.sk],loc==='cs'?LABEL.cs:LABEL.en,file);
    }
    const src=await fs.readFile(path.join(root,'onboarding.js'),'utf8');
    assert.ok(src.includes("code==='first_plan_route_unavailable') throw Error('"+TEXT.sk+"')"));
    assert.equal(src.split("'"+LABEL.sk+"'").length-1,2);
    // Mutant: without the condition the chat falls back to the generic sentence and the check must fail.
    const tmp=await fs.mkdtemp('/tmp/r2-fp-mut-');
    for(const f of await fs.readdir(root))await fs.copyFile(path.join(root,f),path.join(tmp,f)).catch(()=>{});
    const chatJs=path.join(tmp,'first-chat.js');
    const mutated=(await fs.readFile(chatJs,'utf8')).replace("row.access_method==='chatgpt_device')","false)");
    assert.notEqual(mutated,await fs.readFile(chatJs,'utf8'));
    await fs.writeFile(chatJs,mutated);
    const mut=await entries(browser,'sk-SK',tmp);
    assert.notEqual(mut['fixture-codex'],TEXT.sk,'MUTANT SURVIVED');
    console.log(JSON.stringify({ok:true,sk,mutant:'caught'}));
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
