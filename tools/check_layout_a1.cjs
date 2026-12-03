// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// A1 layout check: minimal window edges, three independently scrolling boxes,
// one box at a time below 900 px and sign out at the end of the header toolbar.
// Run with the same Playwright and installed Chrome as test_browser_owner_pair.cjs.
// Every request is answered by the fixture below; no external host is contacted.
// Screenshots go to NEXUS_SHOTS (default: ../snimky-a1 next to the repository).
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=path.resolve(process.env.NEXUS_SHOTS || path.join(__dirname,'../../snimky-a1'));
const origin='https://nexus.invalid';
const text='Syntetický odsek na overenie posúvania boxu. '.repeat(18)+'Koniec.';
const topics=Array.from({length:12},(_,i)=>({title:'Kapitola '+(i+1),guidance:text,kind:'rule',topic_revision:1}));
const message=Array.from({length:30},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
const kinds=['Projekty','Úlohy','Dokumenty','Kontakty','Zmluvy','Faktúry','Predplatné','Zariadenia','Poznámky','Udalosti','Rozhodnutia','Riziká'];
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,
   kind:[{code:'chat',label:'Rozhovory'},...kinds.map((label,i)=>({code:'k'+i,label}))],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.'}],l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics},'/onboarding':{guide_revision:1,guide:['Príručka manažéra',...Array(6).fill(text)].join('\n\n'),attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const themes=[['svetly','light','light'],['tmavy','dark','light'],['systemovy',null,'dark'],['kontrast','hc','light']];
const widths=[1440,1024,390];
const height=820;

// Measures the boxes in the page. Box selectors: menu, context, conversation.
function measure(){
  const boxes=[...document.querySelectorAll('main > .sidebar, .first-context, .first-conversation')];
  const footer=document.querySelector('footer.rd-footer').getBoundingClientRect();
  const header=document.querySelector('header.rd-header');
  const signOut=document.querySelector('#nx-logout');
  const visible=boxes.filter(b=>b.checkVisibility() && b.getBoundingClientRect().height>0);
  return {
    scrollHeight:document.scrollingElement.scrollHeight,innerHeight,innerWidth,
    footerTop:footer.top,
    boxes:boxes.map(b=>{
      const r=b.getBoundingClientRect(),s=getComputedStyle(b);
      return {name:b.className||b.tagName,left:r.left,right:r.right,top:r.top,bottom:r.bottom,
        overflowY:s.overflowY,visible:visible.includes(b),scrollable:b.scrollHeight>b.clientHeight};
    }),
    visibleCount:visible.length,
    headerRight:header.querySelector('.rd-header__inner').getBoundingClientRect().right,
    signOut:signOut?{inHeader:header.contains(signOut),last:signOut.closest('.rd-header__toolbar')?.lastElementChild?.contains(signOut)===true,
      label:signOut.getAttribute('aria-label'),title:signOut.title,visible:signOut.checkVisibility(),
      right:signOut.getBoundingClientRect().right}:null,
    switcher:[...document.querySelectorAll('.nx-box-switch button')].filter(b=>b.checkVisibility()).map(b=>[b.dataset.nxBox,b.getAttribute('aria-pressed')])
  };
}
async function run(browser,[themeName,stored,scheme],width,failures){
  const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',colorScheme:scheme});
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
    await ctx.addInitScript(([s,theme])=>{
      sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');
      if(theme)localStorage.setItem('redimo-theme',theme);else localStorage.removeItem('redimo-theme');
    },[session,stored]);
    await page.goto(origin);
    await page.locator('.first-conversation .first-log article').first().waitFor({state:'attached'});
    await page.locator('#nx-logout').waitFor({state:'attached'});
    await page.waitForTimeout(400);
    const label=`${themeName} ${width}`;
    const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
    let m=await page.evaluate(measure);
    if(width>=900){
      check(m.scrollHeight<=m.innerHeight,`page scrolls (${m.scrollHeight} > ${m.innerHeight})`);
      check(m.visibleCount===3,`expected 3 visible boxes, got ${m.visibleCount}`);
      for(const b of m.boxes){
        check(['auto','scroll'].includes(b.overflowY),`${b.name} overflow-y is ${b.overflowY}`);
        check(b.bottom<=m.footerTop+.5,`${b.name} bottom ${b.bottom} below footer ${m.footerTop}`);
      }
      check(m.boxes[0].left<=12,`first box starts ${m.boxes[0].left}px from the edge`);
      check(m.innerWidth-Math.max(...m.boxes.map(b=>b.right))<=12,'last box ends far from the right edge');
      // Each box scrolls on its own: scrolling one leaves the others in place.
      const moved=await page.evaluate(()=>{
        const boxes=[...document.querySelectorAll('main > .sidebar, .first-context, .first-conversation')];
        return boxes.map(b=>{const others=boxes.filter(o=>o!==b).map(o=>o.scrollTop);b.scrollTop=40;
          const result=[b.scrollTop,boxes.filter(o=>o!==b).map(o=>o.scrollTop).every((v,i)=>v===others[i])];b.scrollTop=0;return result;});
      });
      check(moved.every(([,still])=>still),'scrolling one box moved another');
    }else{
      check(m.visibleCount===1,`expected 1 visible box, got ${m.visibleCount}`);
      check(m.switcher.length===3,`switcher shows ${m.switcher.length} buttons`);
      const shown=m.boxes.find(b=>b.visible);
      check(shown && ['auto','scroll'].includes(shown.overflowY),'visible box does not scroll');
      check(shown && shown.bottom<=m.footerTop+.5,'visible box ends below footer');
      check(shown && shown.left<=12,'visible box starts far from the edge');
      for(const box of ['nav','context','chat']){
        await page.locator(`.nx-box-switch button[data-nx-box="${box}"]`).click();
        const s=await page.evaluate(measure);
        check(s.visibleCount===1,`${box}: ${s.visibleCount} boxes visible`);
        check(s.switcher.filter(([,p])=>p==='true').map(([n])=>n).join()===box,`${box}: aria-pressed ${JSON.stringify(s.switcher)}`);
        const want={nav:'sidebar',context:'first-context',chat:'first-conversation'}[box];
        check(s.boxes.some(b=>b.visible && b.name.includes(want)),`${box}: ${want} not visible`);
        check(s.scrollHeight<=s.innerHeight,`${box}: page scrolls`);
        await page.screenshot({path:path.join(shots,`a1-${themeName}-${width}-${box}.png`)});
      }
      await page.locator('.nx-box-switch button[data-nx-box="chat"]').click();
      m=await page.evaluate(measure);
    }
    const so=m.signOut;
    check(so && so.inHeader && so.last,'sign out is not the last header control');
    check(so && so.visible,'sign out is not visible');
    check(so && so.label==='Odhlásiť' && so.title==='Odhlásiť','sign out has no accessible name');
    check(so && so.right<=width,'sign out is outside the window');
    check(m.innerWidth-m.headerRight<=1 && so && width-so.right<=14,'header does not reach the right edge');
    check(await page.locator('.sidebar').getByRole('button',{name:/Odpojiť prehliadač/}).count()===0,'side panel still has Odpojiť prehliadač');
    const signOut=page.getByRole('button',{name:'Odhlásiť',exact:true});
    check(await signOut.count()===1,'sign out is not exposed by role and name');
    // Reach the control with the keyboard so :focus-visible applies as for a real user.
    await page.locator('[data-rd-theme-trigger]').focus();await page.keyboard.press('Tab');
    check(await signOut.evaluate(b=>document.activeElement===b),'Tab after the theme control does not reach sign out');
    if(width>768){
      await page.waitForTimeout(250);
      const tip=await page.locator("#nx-logout .nx-logout-tip").evaluate(t=>{const s=getComputedStyle(t),r=t.getBoundingClientRect();return {o:s.opacity,right:r.right,fv:t.parentElement.matches(":focus-visible"),tr:s.transitionDuration,active:document.activeElement?.id};});
      check(tip.o==='1' && tip.right<=width,`sign out label not shown on focus ${JSON.stringify(tip)}`);
    }
    const outline=await signOut.evaluate(b=>getComputedStyle(b).outlineStyle);
    check(outline!=='none',`sign out has no focus outline (${outline})`);
    await page.screenshot({path:path.join(shots,`a1-${themeName}-${width}.png`)});
    check(!errors.length,'page errors: '+errors.join(' | '));
    return {label,boxes:m.boxes.map(b=>[b.name.split(' ')[0],Math.round(b.left),Math.round(b.right),Math.round(b.top),Math.round(b.bottom),b.overflowY]),footerTop:Math.round(m.footerTop)};
  }finally{await ctx.close();}
}
(async()=>{
  await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  try{
    for(const theme of themes)for(const width of widths)console.log(JSON.stringify(await run(browser,theme,width,failures)));
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} layout checks`);process.exitCode=1;}
  else console.log(`PASS A1 layout: ${themes.length} themes x ${widths.join('/')} px, screenshots in ${shots}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
