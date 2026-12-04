// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B2b-1: the handbook and "Ako spravovať ekosystém" open from the right strip in the terminal's panel type,
// one at a time; their long content must stay reachable by wheel and keyboard there.
// Run with the same Playwright and installed Chrome as test_browser_owner_pair.cjs.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const origin='https://nexus.invalid';
const draft='Syntetický rozpracovaný koncept.';
const text='Kroky syntetickej kapitoly na overenie rozloženia. '.repeat(24)+'Koniec.';
const topics=Array.from({length:16},(_,i)=>({title:'Kapitola '+(i+1),guidance:text,kind:'rule',topic_revision:1}));
const message=Array.from({length:36},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:''}],l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics},'/onboarding':{guide_revision:1,guide:['Príručka manažéra',...Array(8).fill(text)].join('\n\n'),attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2'};
async function point(locator,tail=false){
 return locator.evaluate((el,tail)=>{
  let rect=el.getBoundingClientRect();
  if(tail){
   const text=el.lastChild,range=document.createRange();
   range.setStart(text,text.length-2);range.setEnd(text,text.length);
   rect=range.getBoundingClientRect();
  }
  const left=Math.max(0,rect.left),right=Math.min(innerWidth,rect.right);
  for(const frac of [.5,.2,.05,.8,.95]){
   const x=left+(right-left)*frac;
   for(const y of [rect.top+Math.min(12,rect.height/2),(rect.top+rect.bottom)/2,rect.bottom-4]){
    if(x>0 && x<innerWidth && y>0 && y<innerHeight && el.contains(document.elementFromPoint(x,y)))return {x,y};
   }
  }
  return null;
 },tail);
}
async function diagnose(el){
 return el.evaluate(node=>{
  const r=node.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
  const scroll=[];
  for(let p=node;p;p=p.parentElement){
   if(['auto','scroll','hidden'].includes(getComputedStyle(p).overflowY)){
    const b=p.getBoundingClientRect();scroll.push([p.className,Math.round(b.top),Math.round(b.bottom),p.clientHeight,p.scrollTop]);
   }
  }
  return {x,y,under:document.elementFromPoint(x,y)?.outerHTML?.slice(0,120),scroll};
 });
}
async function wheelTo(page,target,tail=false){
 for(let attempt=0;attempt<42;attempt++){
  const hit=await point(target,tail);if(hit)return hit;
  const control=await target.evaluate((el,tail)=>{
   const box=el.getBoundingClientRect(),targetY=tail?box.bottom-8:box.top+8;
   for(let p=el.parentElement;p;p=p.parentElement){
    if(!['auto','scroll'].includes(getComputedStyle(p).overflowY)||p.scrollHeight<=p.clientHeight)continue;
    const rect=p.getBoundingClientRect();
    const top=Math.max(0,rect.top),bottom=Math.min(innerHeight,rect.bottom);
    const x=(Math.max(0,rect.left)+Math.min(innerWidth,rect.right))/2;
    const dy=Math.max(-720,Math.min(720,targetY-(top+bottom)/2));
    if((dy<0 && p.scrollTop<1)||(dy>0 && p.scrollTop+p.clientHeight>=p.scrollHeight-1))continue;
    for(const fraction of [.45,.65,.25,.8]){
     const y=top+(bottom-top)*fraction;
     const under=document.elementFromPoint(x,y);
     if(under&&p.contains(under))return {x,y,dy};
    }
   }
   return null;
  },tail);
  if(!control)return null;
  await page.mouse.move(control.x,control.y);await page.mouse.wheel(0,control.dy);
  // Chrome animates a wheel scroll; probe only once every scroll container around the target is at rest
  // (no scrollTop change for three frames), otherwise the probe sees a mid-animation position.
  await target.evaluate(el=>new Promise(done=>{
   const boxes=[];for(let p=el.parentElement;p;p=p.parentElement)boxes.push(p);
   let last='',still=0,frames=0;
   const tick=()=>{
    const now=boxes.map(p=>p.scrollTop).join();
    still=now===last?still+1:0;last=now;
    if(still>=3 || ++frames>300)return done();
    requestAnimationFrame(tick);
   };
   requestAnimationFrame(tick);
  }));
 }
 return null;
}
async function run(browser,width,height){
 const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
 try{
  const page=await ctx.newPage();
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  await ctx.route('**/*',async r=>{
   const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
   if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
   const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
   if(/^[\w.-]+$/.test(name)){
    try{return await r.fulfill({body:await fs.readFile(path.join(assets,name)),contentType:mime[path.extname(name)]||'application/octet-stream'});}catch{}
   }
   return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(s=>{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');},session);
  await page.goto(origin);
  const chat=page.locator('.first-conversation'), guides=page.locator('body > #nx-book, body > #nx-guide');
  const first=page.locator('body > [aria-controls=nx-book]'),second=page.locator('body > [aria-controls=nx-guide]');
  const shown=locator=>locator.evaluate(e=>!e.hidden && e.getBoundingClientRect().width>0);
  const log=chat.locator('.first-log'),field=chat.locator('.first-composer textarea');
  await log.locator('article').first().waitFor();
  if(width<900)await page.locator('.nx-box-switch button[data-nx-box=chat]').click();
  await first.waitFor();
  const inChat=await chat.locator('details.first-handbook').count();
  await field.fill(draft);
  // Give the browser focus through the control, then test genuine pointer and key gestures.
  await first.focus();await page.keyboard.press('Enter');
  const firstOpened=await shown(guides.nth(0));
  const firstTail=Boolean(await wheelTo(page,guides.nth(0).locator('p').last(),true));
  const firstDetail=firstTail?null:await diagnose(guides.nth(0).locator('p').last());
  // One panel at a time: the guide replaces the handbook.
  await second.focus();await page.keyboard.press('Enter');
  const nested=guides.nth(1).locator('details');
  await nested.last().waitFor({state:'attached'});
  assert.equal(await nested.count(),topics.length);
  const oneOpen=!await shown(guides.nth(0)) && await shown(guides.nth(1));
  const middle=nested.nth(7).locator(':scope > summary');
  await middle.focus();await page.keyboard.press('Enter');
  const middleTail=Boolean(await wheelTo(page,nested.nth(7).locator('p'),true));
  const last=nested.last().locator(':scope > summary');
  // Tab through EVERY chapter exactly as a keyboard user would.
  await second.focus();
  for(let i=0;i<topics.length;i++)await page.keyboard.press('Tab');
  const tabLast=await last.evaluate(e=>document.activeElement===e);
  await page.waitForTimeout(150);
  const keyboardVisible=Boolean(await point(last));
  await page.keyboard.press('Space');
  const expanded=await nested.last().evaluate(e=>e.open);
  const keyboardDetail=keyboardVisible?null:await diagnose(last);
  const sizes=await chat.evaluate(el=>{
   const f=el.querySelector('form.first-composer'),round=e=>Math.round(e.getBoundingClientRect().height);
   return {chat:round(el),title:round(el.querySelector('h2')),log:round(el.querySelector('.first-log')),
     form:round(f),rows:[...f.children].filter(e=>round(e)>0).map(e=>[e.className||e.tagName,round(e)]),
     feed:round(el.querySelector('.first-feed-status')),outer:round(el.closest('.nx-scroll'))};
  });
  const rect=await last.boundingBox();
  const aperture=await chat.boundingBox();
  // Scroll with a pointer over the guide, not with DOM scrollIntoView (which can
  // otherwise scroll overflow:hidden and conceal an inaccessible chapter).
  await second.focus();
  const lastTail=Boolean(await wheelTo(page,nested.last().locator('p'),true));
  const lastDetail=lastTail?null:await diagnose(nested.last().locator('p'));
  const hit=await wheelTo(page,last);
  const pointerDetail=hit?null:await diagnose(last);
  let pointer=false;
  if(hit){
   const before=await nested.last().evaluate(e=>e.open);
   await page.mouse.click(hit.x,hit.y);
   pointer=await nested.last().evaluate(e=>e.open)!==before;
  }
  const logSize=await log.evaluate(e=>({height:e.clientHeight,line:parseFloat(getComputedStyle(e).lineHeight)}));
  // Focus the disclosure normally, then close it and recover the original draft.
  await second.focus();await page.keyboard.press('Enter');
  const closed=!await shown(guides.nth(1));
  await log.focus();await page.keyboard.press('Home');await page.waitForTimeout(200);
  const top=await log.evaluate(e=>e.scrollTop);
  await page.keyboard.press('End');await page.waitForTimeout(300);
  const bottom=await log.evaluate(e=>e.scrollTop);
  await field.focus();await page.keyboard.press('End');await page.keyboard.type(' OK');
  const preserved=await field.inputValue()===draft+' OK';
  const pageWidth=await page.evaluate(()=>document.documentElement.scrollWidth);
  const result={width,height,inChat,firstOpened,oneOpen,closed,middleTail,firstTail,firstDetail,lastTail,logSize,tabLast,keyboardVisible,expanded,pointer,historyDelta:Math.round(bottom-top),preserved,pageWidth,lastTop:Math.round(rect.y),chatHeight:Math.round(aperture.height),sizes,keyboardDetail,pointerDetail,lastDetail,errors};
  result.pass=Boolean(inChat===0&&firstOpened&&oneOpen&&closed&&middleTail&&firstTail&&lastTail&&logSize.height>=logSize.line&&tabLast&&keyboardVisible&&expanded&&pointer&&bottom>top&&preserved&&pageWidth<=width&&!errors.length);
  return result;
 }finally{await ctx.close();}
}
(async()=>{
 const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
 try{
  const rows=[];
  for(const [w,h] of [[1532,800],[1024,600],[390,640],[320,480],[1024,430]].filter(([w])=>!process.env.NEXUS_WIDTH||w===Number(process.env.NEXUS_WIDTH)))rows.push(await run(browser,w,h));
  console.log(JSON.stringify(rows));
  if(rows.some(r=>!r.pass))process.exitCode=1;
 }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
