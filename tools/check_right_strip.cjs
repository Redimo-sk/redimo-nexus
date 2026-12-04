// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B2 right strip check: the terminal button shows ❯_ and the Repository (Git) button stands above it as the
// same element (lensIcon/panelToggle, class nx-terminal-icon, same size, shape and right edge, no overlap).
// Click and Enter open the same panel type as the terminal (div.nx-terminal-panel, role region, no dialog)
// with what the page really knows about this version (here none, so "pripravuje sa") and the /source link;
// Escape closes it and returns focus; the terminal and the repository close each other; nothing scrolls
// sideways. Runs at 1440 and 375 px and in RTL (ar). Then two mutants of first-chat.js (another class,
// an own dialog) must fail the same checks.
// Run with the same Playwright and installed Chrome as check_layout_b1.cjs.
// Every request is answered by the fixture below; no external host is contacted.
// Screenshots are written only when NEXUS_SHOTS names a directory.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=process.env.NEXUS_SHOTS ? path.resolve(process.env.NEXUS_SHOTS) : null;
const origin='https://nexus.invalid';
const message=Array.from({length:6},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
const recipients=[{provider_key:'synthetic-1',display_name:'Syntetický adresát 1'}];
// The fixture's only real source of this version: /state carries no commit or release, /source is the archive.
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.',recipients}],l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const height=820;
const mutants={
  'inej triedy':[["repoTrigger.classList.add('nx-repo-tab');","repoTrigger.className='nx-repo-tab nx-own-button';"]],
  'vlastného dialógu':[["const repoPanel=add(host,'div');","const repoPanel=add(host,'dialog');"],
    ["repoPanel.className='nx-terminal-panel nx-repo-panel';","repoPanel.className='nx-repo-dialog';repoPanel.open=true;"]]
};

async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}
async function settle(page){
  await page.evaluate(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})))
    .then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))));
}
async function open(browser,width,lang,mutant){
  const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce'});
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      try{
        let body=await fs.readFile(path.join(assets,name));
        if(mutant && name==='first-chat.js'){
          let text=body.toString('utf8');
          for(const [from,to] of mutants[mutant]){
            if(!text.includes(from))throw Error(`mutant ${mutant}: "${from}" not found`);
            text=text.replace(from,to);
          }
          body=Buffer.from(text);
        }
        return await r.fulfill({body,contentType:mime[path.extname(name)]||'application/octet-stream'});
      }catch(error){if(/^mutant/.test(error.message))throw error;}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(([s,l])=>{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');
    localStorage.setItem('redimo-preferred-locale',l);},[session,lang]);
  const page=await ctx.newPage();
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  await page.goto(origin);
  await page.waitForFunction(()=>document.querySelector('.first-conversation .first-composer') &&
    document.querySelector('main[data-nx-box]') && document.fonts.status==='loaded');
  if(width<900)await page.locator('.nx-box-switch button[data-nx-box=chat]').click();
  await page.waitForFunction(()=>document.querySelector('body > .nx-terminal-tab:not([hidden])'));
  if(lang!=='sk')await page.waitForFunction(l=>document.documentElement.lang===l,lang);
  await settle(page);
  return {ctx,page,errors};
}

function measure(){
  const rect=n=>{const r=n.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
  const look=n=>{const s=getComputedStyle(n);return {width:s.width,height:s.height,bg:s.backgroundImage,font:s.font,padding:s.padding,
    radius:[s.borderTopLeftRadius,s.borderTopRightRadius,s.borderBottomLeftRadius,s.borderBottomRightRadius],position:s.position};};
  const repo=document.querySelector('body > [aria-controls=nx-repo]'),term=document.querySelector('body > .nx-terminal-tab');
  const panel=document.getElementById('nx-repo'),terminal=document.getElementById('nx-terminal');
  const shown=n=>!!n && !n.hidden && n.getClientRects().length>0 && n.getBoundingClientRect().width>0;
  const doc=document.scrollingElement;
  return {dir:document.documentElement.dir,
    repo:repo && {tag:repo.tagName,cls:[...repo.classList],label:repo.getAttribute('aria-label'),title:repo.title,
      expanded:repo.getAttribute('aria-expanded'),controls:repo.getAttribute('aria-controls'),shown:shown(repo),
      icon:!!repo.querySelector(':scope > span[aria-hidden=true] > svg, :scope > span[aria-hidden=true]:not(:empty)'),...look(repo),rect:rect(repo)},
    term:term && {cls:[...term.classList],glyph:term.querySelector(':scope > span[aria-hidden=true]')?.textContent,
      glyphDir:(n=>n && getComputedStyle(n).direction)(term.querySelector(':scope > span[aria-hidden=true]')),
      expanded:term.getAttribute('aria-expanded'),shown:shown(term),...look(term),rect:rect(term)},
    panel:panel && {tag:panel.tagName,cls:[...panel.classList],role:panel.getAttribute('role'),shown:shown(panel),
      text:panel.innerText,facts:[...panel.querySelectorAll('dd')].map(n=>n.textContent.trim()),
      links:[...panel.querySelectorAll('a')].map(a=>({href:a.getAttribute('href'),text:a.textContent.trim()}))},
    terminalShown:shown(terminal),dialogs:document.querySelectorAll('dialog[open], [role=dialog]:not([hidden]), [aria-modal=true]').length,
    activeIsRepo:document.activeElement===repo,
    scroll:[doc.scrollWidth,doc.clientWidth]};
}

async function run(browser,width,lang,dict,mutant=null){
  const label=`${width}-${lang}${mutant?'-mutant':''}`;
  const failures=[];
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const t=k=>lang==='sk'?k:dict[k];
  const {ctx,page,errors}=await open(browser,width,lang,mutant);
  const overlap=(a,b)=>a.left<b.right-.5 && b.left<a.right-.5 && a.top<b.bottom-.5 && b.top<a.bottom-.5;
  const strip=(m,what)=>{
    check(m.repo && m.term,`${what}: buttons repository ${!!m.repo} / terminal ${!!m.term}`);
    if(!m.repo || !m.term)return false;
    check(m.repo.tag==='BUTTON' && m.repo.shown && m.term.shown,`${what}: shown ${JSON.stringify([m.repo.shown,m.term.shown])}`);
    check(m.repo.cls.includes('nx-terminal-icon') && JSON.stringify(m.repo.cls.filter(c=>c!=='nx-repo-tab'))===JSON.stringify(m.term.cls.filter(c=>c!=='nx-terminal-tab')),
      `${what}: class ${JSON.stringify([m.repo.cls,m.term.cls])}`);
    for(const k of ['width','height','bg','font','padding','radius','position'])
      check(JSON.stringify(m.repo[k])===JSON.stringify(m.term[k]),`${what}: ${k} differs ${JSON.stringify([m.repo[k],m.term[k]])}`);
    check(m.repo.radius.every(v=>v==='50%'),`${what}: shape ${m.repo.radius}`);
    check(Math.abs(m.repo.rect.width-m.term.rect.width)<=.5 && Math.abs(m.repo.rect.height-m.term.rect.height)<=.5 && Math.abs(m.repo.rect.width-44)<=.5,
      `${what}: size ${JSON.stringify([m.repo.rect,m.term.rect])}`);
    check(Math.abs(m.repo.rect.right-m.term.rect.right)<=.5,`${what}: right edge ${m.repo.rect.right} / ${m.term.rect.right}`);
    check(m.repo.rect.bottom<=m.term.rect.top+.5 && !overlap(m.repo.rect,m.term.rect),`${what}: repository not above the terminal ${JSON.stringify([m.repo.rect,m.term.rect])}`);
    check(m.scroll[0]<=m.scroll[1],`${what}: horizontal overflow ${m.scroll}`);
    return true;
  };
  try{
    let m=await page.evaluate(measure);
    if(lang==='ar')check(m.dir==='rtl',`dir ${m.dir}`);
    if(strip(m,'folded')){
      check(m.term.glyph==='❯_' && m.term.glyphDir==='ltr',`terminal glyph "${m.term.glyph}" (${m.term.glyphDir}; RTL would mirror it)`);
      check(m.repo.icon,'repository has no glyph');
      check(m.repo.label===t('Repozitár') && m.repo.title===t('Repozitár (Git)'),`repository name ${JSON.stringify([m.repo.label,m.repo.title])}`);
      check(m.repo.expanded==='false' && m.repo.controls==='nx-repo',`repository aria ${JSON.stringify([m.repo.expanded,m.repo.controls])}`);
      // The right edge of the viewport (the physical right also in RTL, as the terminal).
      check(Math.abs(m.term.rect.right-m.scroll[1])<=1,`terminal not on the right edge ${m.term.rect.right}/${m.scroll[1]}`);
    }
    await shot(page,`b2-${label}.png`);
    const repo=page.locator('body > [aria-controls=nx-repo]'),term=page.locator('body > .nx-terminal-tab');
    const opened=async(what)=>{
      await settle(page);m=await page.evaluate(measure);
      check(m.panel && m.panel.shown,`${what}: repository panel not shown`);
      if(!m.panel)return;
      check(m.panel.tag==='DIV' && m.panel.cls.includes('nx-terminal-panel') && m.panel.role==='region' && m.dialogs===0,
        `${what}: not the terminal's panel type ${JSON.stringify([m.panel.tag,m.panel.cls,m.panel.role,m.dialogs])}`);
      check(m.repo?.expanded==='true',`${what}: aria-expanded ${m.repo?.expanded}`);
      // No real commit or release in the fixture: both say "pripravuje sa", nothing hash-like is invented.
      check(m.panel.facts.length===2 && m.panel.facts.every(f=>f===t('pripravuje sa')),`${what}: facts ${JSON.stringify(m.panel.facts)}`);
      check(!/\b[0-9a-f]{7,40}\b/.test(m.panel.text),`${what}: a commit-like value without a source`);
      check(m.panel.links.some(l=>l.href==='/source' && l.text===t('Otvoriť zdroj tejto verzie')),`${what}: links ${JSON.stringify(m.panel.links)}`);
      check(m.panel.text.includes(t('Repozitár na zariadení a GitHub sa pripravujú.')),`${what}: plan note missing`);
      check(!m.terminalShown,`${what}: terminal panel open too`);
      check(m.scroll[0]<=m.scroll[1],`${what}: horizontal overflow ${m.scroll}`);
      if(m.repo && m.term)check(!overlap(m.repo.rect,m.term.rect) && Math.abs(m.repo.rect.right-m.term.rect.right)<=.5,`${what}: buttons ${JSON.stringify([m.repo.rect,m.term.rect])}`);
    };
    const closed=async(what)=>{
      await settle(page);m=await page.evaluate(measure);
      check(m.panel && !m.panel.shown && m.repo?.expanded==='false' && m.activeIsRepo,`${what}: ${JSON.stringify([m.panel?.shown,m.repo?.expanded,m.activeIsRepo])}`);
    };
    await repo.click();await opened('click');
    await shot(page,`b2-${label}-repozitar.png`);
    await page.keyboard.press('Escape');await closed('Escape after click');
    await repo.focus();await page.keyboard.press('Enter');await opened('Enter');
    await page.keyboard.press('Escape');await closed('Escape after Enter');
    // The terminal and the repository close each other.
    await repo.click();await settle(page);
    await term.click();await settle(page);m=await page.evaluate(measure);
    check(m.terminalShown && m.term?.expanded==='true' && !m.panel?.shown && m.repo?.expanded==='false',
      `terminal over repository ${JSON.stringify([m.terminalShown,m.term?.expanded,m.panel?.shown,m.repo?.expanded])}`);
    check(m.scroll[0]<=m.scroll[1],`terminal open: horizontal overflow ${m.scroll}`);
    await shot(page,`b2-${label}-terminal.png`);
    await repo.click();await settle(page);m=await page.evaluate(measure);
    check(!m.terminalShown && m.term?.expanded==='false' && m.panel?.shown && m.repo?.expanded==='true',
      `repository over terminal ${JSON.stringify([m.terminalShown,m.term?.expanded,m.panel?.shown,m.repo?.expanded])}`);
    await page.keyboard.press('Escape');await settle(page);
    m=await page.evaluate(measure);
    if(m.repo && m.term && !m.panel?.shown)strip(m,'closed again');
    check(!errors.length,'page errors: '+errors.join(' | '));
  }catch(error){failures.push(`${label}: ${error.message.split('\n')[0]}`);}
  finally{await ctx.close();}
  return {label,failures};
}

(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const dict={ar:JSON.parse(await fs.readFile(path.join(assets,'console-ar.json'),'utf8')),sk:{}};
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[],runs=[[1440,'sk'],[375,'sk'],[1440,'ar'],[375,'ar']];
  const caught=[];
  try{
    for(const [w,l] of runs){const r=await run(browser,w,l,dict[l]);failures.push(...r.failures);console.log('run '+r.label);}
    for(const name of Object.keys(mutants)){
      const r=await run(browser,1440,'sk',dict.sk,name);
      if(r.failures.length){caught.push(name);console.log(`mutant ${name}: caught (${r.failures.length}, e.g. ${r.failures[0]})`);}
      else failures.push(`mutant ${name}: survived`);
    }
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} B2 right strip checks`);process.exitCode=1;}
  else console.log(`PASS B2 right strip: terminal ❯_, Repository above it as the same lens toggle (class, size, shape, right edge, no overlap), click and Enter open the terminal's panel type with "pripravuje sa" (no commit or release in the fixture) and /source, Escape returns focus, terminal and repository close each other, no horizontal overflow; ${runs.length} runs (1440/375, sk/ar RTL), mutants caught ${caught.length}/${Object.keys(mutants).length}, screenshots ${shots?'in '+shots:'not written (NEXUS_SHOTS unset)'}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
