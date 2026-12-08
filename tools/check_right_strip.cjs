// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B2/B2b-1 right strip check. Top to bottom: the terminal ❯_, Repozitár, the handbook (Príručka prvého manažéra
// L0+, named by its title from /state) and "Ako spravovať ekosystém" (Studio compass). All four are the same
// element (lensIcon/panelToggle, class nx-terminal-icon, 44 px, same right edge, no overlap) and open the same
// panel type as the terminal (div.nx-terminal-panel, role region, no dialog); one panel at a time; click and
// Enter open, Escape closes and returns focus. The handbook and the guide moved out of the CEO conversation.
// The repository shows no placeholder: without a commit or release in /state it has only the /source link and
// the plan note. Checks the accessibility tree, 1440/375 px, RTL (ar) 320 px, forced colours and a browser
// without Element.checkVisibility (Safari before 17.4). Mutants of first-chat.js (another class, an own dialog,
// a copy instead of a move) must fail the same checks.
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
// The same document policy the console sends (foundation/nexus.py console_csp). A configured terminal
// origin adds frame-src and form-action for that origin only.
function consoleCsp(terminalOrigin){
  const framing=terminalOrigin?`frame-src ${terminalOrigin}; form-action ${terminalOrigin}`:"form-action 'none'";
  return "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "+framing;
}
const probe='Značka <b>nie je</b> prvok.';
const message=Array.from({length:6},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
const recipients=[{provider_key:'synthetic-1',display_name:'Syntetický adresát 1'}];
// The fixture's only real source of this version: /state carries no commit or release, /source is the archive.
const bookTitle='Príručka prvého manažéra L0+ · revízia 1';
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.',recipients}],l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics:[{title:'Syntetická kapitola',guidance:'Syntetický návod.',kind:'rule',topic_revision:1}]},
 '/onboarding':{guide_revision:1,guide:bookTitle+'\n\nSyntetický odsek príručky.\n\n'+probe,attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false},
 // The terminal of this line asks for its state before it opens; without an answer the panel stays closed.
 '/terminal/status':{available:false,purposes:[]}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const height=820;
const ids=['nx-terminal','nx-repo','nx-book','nx-guide','nx-checklist-box'];
const railSelector='body > :is(.nx-terminal-tab,.nx-repo-tab,#nx-checklist-trigger), .nx-scene-rail .rd-trace button';
const shortCases=[[320,480],[390,570]];
const mutants={
  // Only the open drawer's toggle moves to the folding edge.
  'stĺpec bez presunu':[["if(open && !mobile && !rtl)open.style.setProperty('--nx-shift'","if(false)open.style.setProperty('--nx-shift'"]],
  'celý stĺpec k boxu':[["open.style.setProperty('--nx-shift',(left-open.offsetLeft)+'px');",
    "agendas.forEach(control=>control.style.setProperty('--nx-shift',(left-control.offsetLeft)+'px'));"]],
  'inej triedy':[["s.trigger.classList.add('nx-repo-tab');","s.trigger.className='nx-repo-tab nx-own-button';"]],
  'vlastného dialógu':[["s.panel=add(host,'div');","s.panel=add(host,'dialog');"],
    ["s.panel.className='nx-terminal-panel nx-repo-panel';","s.panel.className='nx-repo-dialog';s.panel.open=true;"]],
  // Small screens: the column must leave the rail its place (own lane) and follow the rail when it changes.
  'bez pruhu':[["rail.style.right=sceneRight+'px';","rail.style.right='0px';"]],
  'bez sledovania lišty':[["    railSizeObserver.observe(rail);\n    railChanges.observe(rail,{subtree:true,attributes:true,attributeFilter:['hidden']});",""]],
  'bez zalomenia':[["if(height<=maxBottom-minTop){","if(true){"]],
  'stĺpec nad otvoreným menu':[["const menuOpen=narrow && main?.dataset.nxBox==='nav';","const menuOpen=false;"]],
  'kópie namiesto presunu':[["  const transcript=block(log,'div','first-transcript');",
    "  {const copy=add(log,'details');copy.className='first-handbook';add(copy,'summary','Ako spravovať ekosystém');}\n  const transcript=block(log,'div','first-transcript');"]]
};

async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}
async function settle(page){
  await page.evaluate(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})))
    .then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))));
}
async function open(browser,width,lang,mutant,options={}){
  const terminal=options.terminal||null;
  const policy=consoleCsp(terminal?.origin);
  const ctx=await browser.newContext({viewport:{width,height:options.height || height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',
    forcedColors:options.forced?'active':'none'});
  const foreign=[];
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin!==origin){
      if(terminal && u.origin===terminal.origin){
        return r.fulfill({status:200,contentType:'text/html',body:'<!doctype html><title>Terminál</title><p>Syntetický terminál</p>',
          headers:{'Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'"}});
      }
      foreign.push(u.origin+u.pathname);return r.abort();
    }
    if(terminal && u.pathname==='/terminal/status')return r.fulfill({json:terminal.status});
    if(terminal && u.pathname==='/terminal/open')return r.fulfill({json:terminal.open});
    if(terminal && (u.pathname==='/terminal/close' || u.pathname==='/terminal/workspace'))return r.fulfill({json:terminal.workspace||{}});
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
        const headers=name==='index.html'?{'Content-Security-Policy':policy}:undefined;
        return await r.fulfill({body,contentType:mime[path.extname(name)]||'application/octet-stream',headers});
      }catch(error){if(/^mutant/.test(error.message))throw error;}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  if(options.legacy)await ctx.addInitScript(()=>{delete Element.prototype.checkVisibility;});
  await ctx.addInitScript(([s,l])=>{
    window.__cspViolations=[];
    document.addEventListener('securitypolicyviolation',e=>{window.__cspViolations.push(e.violatedDirective+' '+(e.blockedURI||''));});
    // The terminal frame is another origin. Its storage can be denied; the console document is the one that signs in.
    try{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');localStorage.setItem('redimo-preferred-locale',l);}catch{}
  },[session,lang]);
  const page=await ctx.newPage();
  page.__foreign=foreign;
  const errors=[];page.on('pageerror',err=>errors.push(err.stack ? err.stack.split('\n').slice(0,4).join(' | ') : err.message));
  page.on('request',req=>{try{const u=new URL(req.url());if(u.origin!==origin && u.origin!==terminal?.origin)foreign.push(u.origin+u.pathname);}catch{}});
  await page.goto(origin);
  await page.waitForFunction(()=>document.querySelector('.first-conversation .first-composer') &&
    document.querySelector('main[data-nx-box]') && document.fonts.status==='loaded');
  if(width<900)await page.locator('.nx-box-switch button[data-nx-box=chat]').click();
  await page.waitForFunction(()=>document.querySelector('body > .nx-terminal-tab:not([hidden])'));
  if(lang!=='sk')await page.waitForFunction(l=>document.documentElement.lang===l,lang);
  await settle(page);
  return {ctx,page,errors};
}
async function noteSecurity(page,errors){
  const violations=await page.evaluate(()=>window.__cspViolations||[]);
  for(const item of violations)if(!errors.includes('CSP '+item))errors.push('CSP '+item);
  for(const item of page.__foreign||[])if(!errors.includes('foreign '+item))errors.push('foreign '+item);
}
// Visible controls, including the focused one, stay under the pointer and on the keyboard.
function reachability(){
  const box=n=>{const r=n.getClientRects()[0] || n.getBoundingClientRect();return {x:(r.left+r.right)/2,y:(r.top+r.bottom)/2,w:r.width,h:r.height};};
  const shown=n=>{
    if(!n || n.hidden || n.closest('[hidden], [inert]') || n.getAttribute('aria-hidden')==='true' || n.disabled)return false;
    const s=getComputedStyle(n);
    if(s.display==='none' || s.visibility==='hidden' || s.pointerEvents==='none')return false;
    const b=box(n);
    if(b.w<8 || b.h<8 || b.x<1 || b.y<1 || b.x>innerWidth-1 || b.y>innerHeight-1)return false;
    return true;
  };
  const roots=[document.querySelector('main'),...document.querySelectorAll('body > .nx-terminal-panel')].filter(Boolean);
  const nodes=[...new Set(roots.flatMap(root=>[...root.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea')]))]
    .filter(shown);
  for(const b of document.querySelectorAll('body > button[aria-controls]'))if(shown(b) && !nodes.includes(b))nodes.push(b);
  const active=document.activeElement;
  if(active && active!==document.body && shown(active) && !nodes.includes(active))nodes.push(active);
  // An open drawer covers the page under it on purpose. A control inside the drawer, a strip button
  // and the focused control still have to be reached: the strip must not sit on top of them.
  const drawers=[...document.querySelectorAll('body > .nx-terminal-panel')].filter(p=>shown(p));
  const underDrawer=(n,b)=>!drawers.some(p=>p===n || p.contains(n)) && drawers.some(p=>{
    const r=p.getBoundingClientRect();return b.x>=r.left && b.x<=r.right && b.y>=r.top && b.y<=r.bottom;});
  const blocked=[];
  for(const n of nodes){
    const b=box(n);
    if(underDrawer(n,b))continue;
    const hit=document.elementFromPoint(b.x,b.y);
    const pointer=!!(hit && (hit===n || n.contains(hit)));
    const key=n===active || (n.tabIndex>=0 && !n.closest('[inert]'));
    const label=node=>(node?.getAttribute?.('aria-label')||node?.id||(typeof node?.className==='string'?node.className:'')||node?.tagName||'');
    if(!pointer || !key)blocked.push({name:String(label(n)||n.textContent||n.tagName).trim().replace(/\s+/g,' ').slice(0,48),
      pointer,key,hit:String(label(hit)).replace(/\s+/g,' ').slice(0,40)});
  }
  return blocked.slice(0,8);
}

function measure(ids){
  const rect=n=>{const r=n.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
  const look=n=>{const s=getComputedStyle(n);return {width:s.width,height:s.height,bg:s.backgroundImage,font:s.font,padding:s.padding,
    radius:[s.borderTopLeftRadius,s.borderTopRightRadius,s.borderBottomLeftRadius,s.borderBottomRightRadius],position:s.position};};
  const shown=n=>!!n && !n.hidden && n.getClientRects().length>0 && n.getBoundingClientRect().width>0;
  const doc=document.scrollingElement;
  const strip=[...document.querySelectorAll('body > :is(.nx-terminal-tab,.nx-repo-tab)')];
  const face=b=>b.querySelector(':scope > span[aria-hidden=true]');
  // The icon is painted: text, an SVG or the compass mask in a colour that differs from the button's background.
  const painted=b=>{const f=face(b);if(!f)return false;if(f.textContent.trim())return true;
    const icon=f.querySelector('svg, .nx-compass');if(!icon)return false;
    if(icon.matches('svg'))return icon.getBoundingClientRect().width>0;
    const s=getComputedStyle(icon);return icon.getBoundingClientRect().width>0 && /compass\.svg/.test(s.maskImage || s.webkitMaskImage) &&
      s.backgroundColor!=='rgba(0, 0, 0, 0)' && s.backgroundColor!==getComputedStyle(b).backgroundColor;};
  const chat=document.querySelector('.first-conversation');
  return {dir:document.documentElement.dir,
    order:strip.filter(shown).map(b=>b.getAttribute('aria-controls')),
    buttons:Object.fromEntries(ids.map(id=>{const b=document.querySelector(`body > [aria-controls=${id}]`);return [id,b && {tag:b.tagName,
      cls:[...b.classList].filter(c=>!['nx-repo-tab','nx-terminal-tab'].includes(c)),label:b.getAttribute('aria-label'),title:b.querySelector('.nx-tip')?.textContent,
      expanded:b.getAttribute('aria-expanded'),shown:shown(b),icon:painted(b),...look(b),rect:rect(b)}];})),
    panels:Object.fromEntries(ids.map(id=>{const p=document.getElementById(id);return [id,p && {tag:p.tagName,cls:[...p.classList],
      role:p.getAttribute('role'),label:p.getAttribute('aria-label'),shown:shown(p),text:p.innerText,dd:p.querySelectorAll('dt,dd').length,
      chapters:p.querySelectorAll('details > summary').length,
      links:[...p.querySelectorAll('a')].map(a=>({href:a.getAttribute('href'),text:a.textContent.trim()}))}];})),
    chat:{handbooks:chat?chat.querySelectorAll('details.first-handbook, details:not(.nx-manager-notice,.nx-team-review) > summary').length:-1,text:chat?chat.innerText:''},
    open:ids.filter(id=>shown(document.getElementById(id))),
    dialogs:document.querySelectorAll('dialog[open], [role=dialog]:not([hidden]), [aria-modal=true]').length,
    active:document.activeElement?.getAttribute('aria-controls') || null,
    scroll:[doc.scrollWidth,doc.clientWidth]};
}

async function mobileMenu(page,check){
  const rail=page.locator(railSelector);
  const tabStops=await rail.evaluateAll(nodes=>nodes.filter(n=>!n.disabled && n.getClientRects().length)
    .map(n=>n.getAttribute('aria-controls') || n.getAttribute('aria-label')));
  check(tabStops.slice(0,5).join(' ')===ids.join(' ') && tabStops.length>5,
    `agenda and scene DOM order ${JSON.stringify(tabStops)}`);
  await page.locator('.nx-terminal-tab').focus();
  for(const name of tabStops.slice(1)){
    await page.keyboard.press('Tab');
    const active=await page.evaluate(()=>document.activeElement.getAttribute('aria-controls') || document.activeElement.getAttribute('aria-label'));
    check(active===name,`Tab reached ${active}, expected ${name}`);
  }
  await page.keyboard.press('Escape');
  const menu=page.locator('.nx-box-switch [data-nx-box=nav]');
  await menu.click();
  await settle(page);
  check(await menu.getAttribute('aria-pressed')==='true','mobile menu did not open');
  check(await rail.evaluateAll(nodes=>nodes.every(n=>n.closest('[hidden]') ||
    (n.closest('[inert]') && getComputedStyle(n).visibility==='hidden'))),'rail still visible or focusable over the menu');
  const links=page.locator('#nx-level2 a[href], #nav a[href]');
  check(await page.locator('#nav a[href]').count()>0,'left menu has no links');
  for(const link of await links.all()){
    await link.scrollIntoViewIfNeeded();
    const {x,y,name}=await link.evaluate(n=>{
      const {left,top,width,height}=n.getBoundingClientRect();
      document.addEventListener('click',event=>{
        window.__menuCenterHit=n.contains(event.target);
        event.preventDefault();event.stopImmediatePropagation();
      },{capture:true,once:true});
      window.__menuCenterHit=false;
      return {x:left+width/2,y:top+height/2,name:n.getAttribute('aria-label') || n.textContent.trim()};
    });
    await page.mouse.click(x,y);
    check(await page.evaluate(()=>window.__menuCenterHit),`${name}: centre click missed the menu link`);
  }
  await page.locator('#nav a[href]').first().focus();
  await page.keyboard.press('Escape');
  await settle(page);
  check(await menu.evaluate(n=>n.getAttribute('aria-pressed')==='false' && document.activeElement===n),
    'Escape did not close the menu and restore focus to its opener');
  const restored=await rail.evaluateAll(nodes=>nodes.filter(n=>!n.disabled && !n.closest('[hidden], [inert]') &&
    getComputedStyle(n).visibility==='visible').map(n=>n.getAttribute('aria-controls') || n.getAttribute('aria-label')));
  check(JSON.stringify(restored)===JSON.stringify(tabStops),'the previous rail controls did not return after closing the menu');
}

// Measure the centre and four inset points of every rail button, including a late Checklist.
async function runHits(browser,width,h,forced,mutant=null){
  const label=`hits ${width}x${h}${forced?'-fc':''}${mutant?'-mutant':''}`;const failures=[];const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const {ctx,page,errors}=await open(browser,width,'sk',mutant,{height:h,forced});
  try{
    await page.waitForFunction(()=>document.querySelector('#nx-checklist-trigger:not([hidden])'),null,{timeout:5000})
      .catch(()=>check(false,'the Checklist button is not shown in the conversation'));
    await settle(page);
    // The Checklist may show only after the column was placed (a conversation opens later): hide it, let the
    // column settle, then show it again, as the checklist panel does.
    // The scene rail grows too (a switch shows later at its top, where the Checklist stood): the column must
    // follow the rail itself.
    await page.evaluate(()=>{document.getElementById('nx-checklist-trigger').hidden=true;
      const rail=document.querySelector('.nx-scene-rail'),like=rail?.querySelector('button[aria-pressed]');
      if(like){const late=like.cloneNode(true);late.removeAttribute('id');late.dataset.late='';late.hidden=true;
        (rail.querySelector('.rd-trace') || rail).prepend(late);}});
    await settle(page);
    // A layout change while it is hidden places the column without it (as on first load).
    await page.setViewportSize({width,height:h+24});await settle(page);
    await page.setViewportSize({width,height:h});await settle(page);await page.waitForTimeout(150);
    await page.evaluate(()=>{document.getElementById('nx-checklist-trigger').hidden=false;});
    await settle(page);await page.waitForTimeout(150);
    // Only then the rail grows: nothing but the rail itself tells the column.
    await page.evaluate(()=>{const late=document.querySelector('.nx-scene-rail button[data-late]');if(late)late.hidden=false;});
    await settle(page);
    const take=()=>page.evaluate(selector=>{
      const shown=n=>!n.hidden && !n.closest('[hidden]') && n.getClientRects().length>0 && getComputedStyle(n).visibility!=='hidden';
      const targets=[...document.querySelectorAll(selector)].filter(shown);
      const name=b=>b.getAttribute('aria-label') || b.id || b.textContent.trim().slice(0,24);
      const bottom=document.querySelector('.nx-scroll').getBoundingClientRect().bottom;
      return targets.map(b=>{const r=b.getBoundingClientRect();
        const points=[[.5,.5],[.25,.25],[.75,.25],[.25,.75],[.75,.75]].map(([fx,fy])=>{
          const x=r.left+r.width*fx,y=r.top+r.height*fy,hit=document.elementFromPoint(x,y);
          return hit && (hit===b || b.contains(hit)) ? null : `${Math.round(x)},${Math.round(y)}→${hit ? name(hit.closest('button') || hit) : 'nothing'}`;}).filter(Boolean);
        return {name:name(b),scene:!!b.closest('.rd-trace'),w:Math.round(r.width),h:Math.round(r.height),
          inView:r.left>=0 && r.top>=0 && r.right<=document.documentElement.clientWidth+.5 && r.bottom<=Math.min(bottom,innerHeight)+.5,
          rect:[r.left,r.top,r.right,r.bottom],missed:points};});
    },railSelector);
    // Measure a layout that holds (the rail and the column may settle after the conversation opens).
    let m=await take();
    for(let i=0;i<20;i++){await page.waitForTimeout(100);await settle(page);const n=await take();if(JSON.stringify(n)===JSON.stringify(m))break;m=n;}
    check(m.length>=5,`fewer targets than expected ${JSON.stringify(m.map(t=>t.name))}`);
    for(const t of m){
      check(t.w>=44 && t.h>=44,`${t.name}: target ${t.w}x${t.h} below 44x44`);
      check(t.inView,`${t.name}: outside the viewport ${JSON.stringify(t.rect)}`);
      check(!t.missed.length,`${t.name}: points hit another target ${JSON.stringify(t.missed)}`);
    }
    for(const [index,a] of m.entries()){
      const [left,top,right,bottom]=a.rect;
      for(const b of m.slice(index+1)){
        const [l,t,r,d]=b.rect;
        check(!(left<r-.5 && l<right-.5 && top<d-.5 && t<bottom-.5),`${a.name} overlaps ${b.name}`);
      }
    }
    const agendas=m.filter(t=>!t.scene), scene=m.find(t=>t.scene);
    check(agendas.length===5 && !!scene,'expected five agendas and the scene group');
    if(agendas.length && scene){
      const first=agendas[0].rect, last=agendas.at(-1).rect, sceneRect=scene.rect;
      if(Math.abs(sceneRect[0]-last[0])<.5){
        check(Math.abs(sceneRect[1]-last[3]-4)<.5,'scene does not follow the last agenda with a 4 px gap');
      }else{
        check(Math.abs(sceneRect[2]-first[0])<.5 && Math.abs(sceneRect[1]-first[1])<.5,
          'scene is outside the adjacent column');
      }
    }
    if(shortCases.some(([w,h0])=>w===width && h0===h))await mobileMenu(page,check);
    await noteSecurity(page,failures);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }catch(error){failures.push(`${label}: ${error.message.split('\n')[0]}`);}
  finally{await ctx.close();}
  return {label,failures};
}

async function run(browser,width,lang,dict,mutant=null,options={}){
  const label=`${width}-${lang}${options.forced?'-fc':''}${options.legacy?'-legacy':''}${mutant?'-mutant':''}`;
  const failures=[];
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const t=k=>lang==='sk'?k:(dict[k] ?? k);
  const {ctx,page,errors}=await open(browser,width,lang,mutant,options);
  const overlap=(a,b)=>a.left<b.right-.5 && b.left<a.right-.5 && a.top<b.bottom-.5 && b.top<a.bottom-.5;
  const names={'nx-terminal':t('Terminál Ubuntu'),'nx-repo':t('Repozitár'),'nx-book':bookTitle,'nx-guide':t('Ako spravovať ekosystém'),'nx-checklist-box':t('Kontrolné zoznamy')};
  const get=()=>page.evaluate(measure,ids);
  const strip=(m,what)=>{
    check(JSON.stringify(m.order)===JSON.stringify(ids),`${what}: order ${JSON.stringify(m.order)}`);
    const term=m.buttons['nx-terminal'];
    if(!term)return;
    for(const id of ids.slice(1)){
      const b=m.buttons[id];
      if(!b){check(false,`${what}: ${id} button missing`);continue;}
      check(b.tag==='BUTTON' && b.shown && b.cls.includes('nx-terminal-icon') && JSON.stringify(b.cls)===JSON.stringify(term.cls),
        `${what}: ${id} element ${JSON.stringify([b.tag,b.shown,b.cls,term.cls])}`);
      for(const k of ['width','height','bg','font','padding','radius','position'])
        check(JSON.stringify(b[k])===JSON.stringify(term[k]),`${what}: ${id} ${k} differs ${JSON.stringify([b[k],term[k]])}`);
      check(Math.abs(b.rect.width-44)<=.5 && Math.abs(b.rect.height-term.rect.height)<=.5,`${what}: ${id} size ${b.rect.width}x${b.rect.height}`);
      check(Math.abs(b.rect.right-term.rect.right)<=.5,`${what}: ${id} right edge ${b.rect.right} / ${term.rect.right}`);
      check(b.icon,`${what}: ${id} icon not painted`);
    }
    const column=ids.map(id=>m.buttons[id]).filter(Boolean);
    for(let i=1;i<column.length;i++)
      check(column[i].rect.top>=column[i-1].rect.bottom-.5 && !overlap(column[i].rect,column[i-1].rect),`${what}: ${ids[i]} not below ${ids[i-1]}`);
    check(column.every(b=>b.rect.top>=0 && b.rect.bottom<=height),`${what}: a button outside the viewport`);
    check(m.scroll[0]<=m.scroll[1],`${what}: horizontal overflow ${m.scroll}`);
  };
  try{
    let m=await get();
    if(lang==='ar')check(m.dir==='rtl',`dir ${m.dir}`);
    strip(m,'folded');
    if(width<=375){
      const blocked=await page.evaluate(reachability);
      check(!blocked.length,`folded: controls not reachable ${JSON.stringify(blocked)}`);
    }
    // The guide and the handbook are no longer in the CEO conversation.
    check(m.chat.handbooks===0 && !m.chat.text.includes(bookTitle) && !m.chat.text.includes(t('Ako spravovať ekosystém')),
      `conversation still holds the handbook or guide ${m.chat.handbooks}`);
    for(const id of ids){
      const b=m.buttons[id];if(!b)continue;
      check(b.label===names[id] && b.expanded==='false',`${id} name ${JSON.stringify([b.label,b.title,b.expanded])}`);
    }
    check(m.buttons['nx-book']?.title===bookTitle && m.buttons['nx-guide']?.title===names['nx-guide'],'titles of the new buttons');
    const term=m.buttons['nx-terminal'];
    if(term)check(Math.abs(term.rect.right-m.scroll[1])<=1,`terminal not on the right edge ${term.rect.right}/${m.scroll[1]}`);
    // Accessibility tree: four buttons with their names and the collapsed state.
    for(const id of ids){
      const n=await page.getByRole('button',{name:names[id],exact:true,expanded:false}).count();
      check(n===1,`AX tree: button ${JSON.stringify(names[id])} expanded=false found ${n}`);
    }
    await shot(page,`b2b1-${label}.png`);
    const press=async(id,how)=>{
      const b=page.locator(`body > [aria-controls=${id}]`);
      if(how==='click')await b.click();else{await b.focus();await page.keyboard.press('Enter');}
      await settle(page);return get();
    };
    for(const id of ids.slice(1)){
      for(const how of ['click','Enter']){
        m=await press(id,how);
        const p=m.panels[id],b=m.buttons[id];
        check(p && p.shown && p.tag==='DIV' && p.cls.includes('nx-terminal-panel') && p.role==='region' && m.dialogs===0,
          `${id} ${how}: not the terminal's panel type ${JSON.stringify(p && [p.tag,p.cls,p.role,p.shown,m.dialogs])}`);
        check(JSON.stringify(m.open)===JSON.stringify([id]),`${id} ${how}: open panels ${JSON.stringify(m.open)}`);
        check(b?.expanded==='true',`${id} ${how}: aria-expanded ${b?.expanded}`);
        check(await page.getByRole('button',{expanded:true}).evaluateAll((nodes,id)=>(n=>n.length===1 && n[0].getAttribute('aria-controls')===id)(nodes.filter(b=>b.parentElement===document.body)),id),
          `${id} ${how}: AX tree has not exactly this strip button expanded`);
        check(m.scroll[0]<=m.scroll[1],`${id} ${how}: horizontal overflow ${m.scroll}`);
        // Architect 12:07Z (WCAG 1.4.10, 2.4.11): with a panel open the button column covers nothing of the
        // left block, the left box or the open panel itself, at any width.
        const covered=await page.evaluate(id=>{
          const r=n=>n && n.getBoundingClientRect(),hit=(a,b)=>a.left<b.right-.5 && b.left<a.right-.5 && a.top<b.bottom-.5 && b.top<a.bottom-.5;
          const zones=[['left block',r(document.querySelector('.first-context'))],['left box',r(document.querySelector('main > .sidebar'))],['open panel',r(document.getElementById(id))]]
            .filter(([,b])=>b && b.width && b.height);
          const out=[];
          for(const b of document.querySelectorAll('body > button[aria-controls]')){
            if(b.hidden)continue;const a=b.getBoundingClientRect();
            for(const [name,z] of zones)if(hit(a,z))out.push(b.getAttribute('aria-controls')+' over '+name);
          }
          return out;
        },id);
        if(width>720)check(!covered.length,`${id} ${how}: button column covers content ${JSON.stringify(covered)}`);
        if(width<=375){
          const blocked=await page.evaluate(reachability);
          check(!blocked.length,`${id} ${how}: controls not reachable ${JSON.stringify(blocked)}`);
        }
        if(id==='nx-repo' && p){
          // No commit or release in /state: no placeholder, no fact list, nothing hash-like.
          check(p.dd===0 && !/pripravuje sa/i.test(p.text) && !p.text.split('\n').some(line=>line.trim()===t('pripravuje sa')) && !/\b[0-9a-f]{7,40}\b/.test(p.text),
            `repository placeholder ${JSON.stringify(p.text)}`);
          check(p.links.length===1 && p.links[0].href==='/source' && p.links[0].text===t('Otvoriť zdroj tejto verzie'),`repository links ${JSON.stringify(p.links)}`);
          check(p.text.includes(t('Repozitár na zariadení a GitHub sa pripravujú.')),'repository plan note missing');
        }
        if(id==='nx-book' && p){
          check(p.text.includes(bookTitle) && p.text.includes('Syntetický odsek príručky.') && p.text.includes(probe) && p.label===bookTitle,`handbook panel ${JSON.stringify([p.label,p.text])}`);
          const literal=await page.evaluate(probe=>{
            const panel=document.getElementById('nx-book');
            const node=[...panel.querySelectorAll('p')].find(n=>n.textContent.includes(probe));
            const link=document.querySelector('#nx-repo a[href]');
            return {text:!!node,tag:!!node?.querySelector('b'),href:link?.getAttribute('href')||'',linkTag:!!link?.querySelector('b')};
          },probe);
          check(literal.text && !literal.tag && literal.href==='/source' && !literal.linkTag,`handbook text or source link ${JSON.stringify(literal)}`);
        }
        if(id==='nx-guide' && p){
          await page.waitForFunction(()=>document.querySelector('#nx-guide details > summary'),null,{timeout:5000}).catch(()=>{});
          m=await get();
          check(m.panels[id].chapters===1 && m.panels[id].text.includes('Syntetická kapitola'),`guide topics ${JSON.stringify(m.panels[id].text)}`);
        }
        await shot(page,`b2b1-${label}-${id}.png`);
        await page.keyboard.press('Escape');await settle(page);m=await get();
        check(m.open.length===0 && m.buttons[id]?.expanded==='false' && m.active===id,`${id} Escape after ${how}: ${JSON.stringify([m.open,m.buttons[id]?.expanded,m.active])}`);
      }
    }
    // One panel at a time: each button closes the panel opened before it.
    let before=null;
    for(const id of [...ids,'nx-repo']){
      m=await press(id,'click');
      check(JSON.stringify(m.open)===JSON.stringify([id]) && (!before || m.buttons[before]?.expanded==='false'),`${id} after ${before}: open ${JSON.stringify(m.open)}`);
      before=id;
    }
    await page.keyboard.press('Escape');await settle(page);
    m=await get();
    if(!m.open.length)strip(m,'closed again');
    await noteSecurity(page,failures);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }catch(error){failures.push(`${label}: ${error.message.split('\n')[0]}`);}
  finally{await ctx.close();}
  return {label,failures};
}

// CEO 7. 12. on the installed console: the column stays on the right edge; only the open box's button moves to the box's left
// edge and shows ❯; the box ends before the column; box headings and texts keep WCAG AA contrast in every theme.
async function runCeo(browser,theme,mutant=null){
  const label=`ceo-${theme}${mutant?'-mutant':''}`;const failures=[];const check=(ok,msg)=>{if(!ok)failures.push(`${label}: ${msg}`);};
  const {ctx,page,errors}=await open(browser,1440,'sk',mutant);
  try{
    await page.evaluate(t=>localStorage.setItem('redimo-theme',t),theme);await page.reload();
    await page.waitForFunction(()=>document.querySelector('body > .nx-terminal-tab:not([hidden])') && document.fonts.status==='loaded');
    await settle(page);
    const where=()=>page.evaluate(()=>Object.fromEntries([...document.querySelectorAll('body > :is(.nx-terminal-tab,.nx-repo-tab):not([hidden])')]
      .map(b=>{const r=b.getBoundingClientRect();return [b.getAttribute('aria-controls'),{x:Math.round(r.left),right:Math.round(r.right),y:Math.round(r.top),
        glyph:getComputedStyle(b,'::before').content}];})));
    // Opening the terminal goes through its queue (asynchronous): wait until the button says its box is open or
    // folded, then until the move has ended, so the move is not measured before it has started.
    const toggle=async(id,state)=>{
      await page.locator(`body > [aria-controls="${id}"]`).click();
      await page.waitForFunction(([i,v])=>document.querySelector(`body > [aria-controls="${i}"]`)?.getAttribute('aria-expanded')===v,[id,state],{timeout:10000});
      await settle(page);
    };
    // The column may still move once after loading (the scene rail settles): measure only a position that holds.
    const steady=async()=>{let a=await where();
      for(let i=0;i<20;i++){await page.waitForTimeout(100);await settle(page);const b=await where();
        if(JSON.stringify(a)===JSON.stringify(b))return b;a=b;}
      return a;};
    const folded=await steady();
    for(const id of Object.keys(folded)){
      await toggle(id,'true');
      const now=await steady();
      const box=await page.evaluate(i=>{const p=document.getElementById(i);const r=p.getBoundingClientRect();
        const lum=c=>{const m=c.match(/[\d.]+/g).map(Number);const [r1,g,b]=m.slice(0,3).map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4;});return .2126*r1+.7152*g+.0722*b;};
        const bg=n=>{for(let e=n;e;e=e.parentElement){const c=getComputedStyle(e).backgroundColor;const a=c.match(/[\d.]+/g);if(a && (a.length<4 || +a[3]>.5))return c;}return 'rgb(255,255,255)';};
        const low=[...p.querySelectorAll('h1,h2,h3,h4,p,a,dt,dd,label,li')].filter(n=>n.checkVisibility() && n.textContent.trim())
          .map(n=>{const s=getComputedStyle(n);const f=s.webkitTextFillColor && !/rgba\(0, 0, 0, 0\)/.test(s.webkitTextFillColor)?s.webkitTextFillColor:s.color;
            const [x,y]=[lum(f),lum(bg(n))].sort((a,b)=>b-a);return [n.tagName+':'+n.textContent.trim().slice(0,24),+((x+.05)/(y+.05)).toFixed(2)];})
          .filter(([,r])=>r<4.5);
        return {left:Math.round(r.left),right:Math.round(r.right),low};},id);
      const others=Object.keys(folded).filter(o=>o!==id);
      check(others.every(o=>now[o].x===folded[o].x && now[o].y===folded[o].y),`${id}: the other buttons left the right edge ${JSON.stringify(now)}`);
      check(now[id].right<=box.left+1 && now[id].right>=box.left-8 && now[id].y===folded[id].y,`${id}: its button is not on the box's left edge ${JSON.stringify([now[id],box])}`);
      check(/❯/.test(now[id].glyph),`${id}: the open button does not show ❯ (${now[id].glyph})`);
      check(others.every(o=>box.right<=now[o].x),`${id}: the box reaches under the column ${JSON.stringify([box.right,now])}`);
      check(!box.low.length,`${id}: contrast below 4.5:1 ${JSON.stringify(box.low)}`);
      await toggle(id,'false');
      const back=await steady();
      check(back[id].x===folded[id].x && back[id].y===folded[id].y && !/❯/.test(back[id].glyph),`${id}: the button did not go back ${JSON.stringify(back[id])}`);
    }
    check(!errors.length,'page errors: '+errors.join(' | '));
  }catch(error){failures.push(`${label}: ${error.message.split('\n')[0]}`);}
  finally{await ctx.close();}
  return {label,failures};
}

// An available terminal: simulated /terminal answers, opened from the keyboard. The window keeps its
// identity after another panel opens and after the address changes.
async function runTerminal(browser,failures){
  const label='terminal';
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const terminalOrigin='https://nexus.invalid:8444';
  const terminal={origin:terminalOrigin,
    status:{available:true,origin:terminalOrigin,purposes:[]},
    open:{window:'0123456789abcdef',entry:terminalOrigin+'/terminal/enter',proof:'A'.repeat(43)}};
  const {ctx,page,errors}=await open(browser,1440,'sk',null,{terminal});
  try{
    const trigger=page.locator('body > [aria-controls=nx-terminal]');
    await trigger.focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(()=>{
      const panel=document.getElementById('nx-terminal');
      return !!(panel && !panel.hidden && panel.querySelector('[role=tab]'));
    },null,{timeout:5000});
    const opened=await page.evaluate(()=>{
      const panel=document.getElementById('nx-terminal');
      const tab=panel.querySelector('[role=tab]');
      window.__term={panel,tab};
      return {id:panel.id,role:panel.getAttribute('role'),label:panel.getAttribute('aria-label'),
        expanded:document.querySelector('body > [aria-controls=nx-terminal]').getAttribute('aria-expanded'),
        tabId:tab.id,frame:panel.querySelectorAll('iframe').length,same:panel.contains(tab)};
    });
    check(opened.id==='nx-terminal' && opened.role==='region' && opened.label==='Terminál Ubuntu' && opened.expanded==='true' && opened.same && opened.frame===1,
      `keyboard open ${JSON.stringify(opened)}`);
    await page.locator('body > [aria-controls=nx-repo]').focus();
    await page.keyboard.press('Enter');
    await settle(page);
    const switched=await page.evaluate(()=>{
      const panel=document.getElementById('nx-terminal');
      const tab=window.__term.tab;
      return {samePanel:panel===window.__term.panel,sameTab:!!(tab.isConnected && panel.contains(tab)),
        closed:panel.hidden===true,repo:document.getElementById('nx-repo').hidden===false,tabId:tab.id};
    });
    check(switched.samePanel && switched.sameTab && switched.closed && switched.repo && switched.tabId===opened.tabId,
      `window lost after switching panels ${JSON.stringify(switched)}`);
    await page.evaluate(()=>{location.hash='#/nexus/prehlad';});
    await page.waitForFunction(()=>location.hash.startsWith('#/nexus/prehlad') && !!document.querySelector('#content h1')?.textContent.trim(),null,{timeout:5000});
    await settle(page);
    const moved=await page.evaluate(()=>{
      const panel=document.getElementById('nx-terminal');
      const tab=window.__term.tab;
      return {hash:location.hash,heading:document.querySelector('#content h1')?.textContent.trim()||'',
        samePanel:panel===window.__term.panel,sameTab:!!(tab && tab.isConnected && panel && panel.contains(tab)),tabId:tab?.id||''};
    });
    check(moved.hash.startsWith('#/nexus/prehlad') && moved.samePanel && moved.sameTab && moved.tabId===opened.tabId,
      `window lost after navigation ${JSON.stringify(moved)}`);
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }catch(error){failures.push(`${label}: ${error.message.split('\n')[0]}`);}
  finally{await ctx.close();}
}

(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const dict={ar:JSON.parse(await fs.readFile(path.join(assets,'console-ar.json'),'utf8')),sk:{}};
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[],runs=[[1920,'sk'],[1440,'sk'],[375,'sk'],[1440,'ar'],[320,'ar'],[1440,'sk',{forced:true}],[1440,'sk',{legacy:true}],[375,'sk',{legacy:true}]];
  const caught=[];
  const hitMutants=[['bez pruhu',640,400],['bez sledovania lišty',320,640],
    ['bez zalomenia',320,480],['stĺpec nad otvoreným menu',320,480]];
  const drawerMutants=['stĺpec bez presunu','celý stĺpec k boxu'];
  try{
    for(const [w,l,o] of runs){const r=await run(browser,w,l,dict[l],null,o);failures.push(...r.failures);console.log('run '+r.label+(r.failures.length?' FAIL '+r.failures.length:''));}
    for(const [w,h,f] of [[320,640,false],[320,640,true],[640,400,false],[390,844,false],...shortCases]){
      const r=await runHits(browser,w,h,f);failures.push(...r.failures);console.log('run '+r.label+(r.failures.length?' FAIL '+r.failures.length:''));}
    for(const [name,w,h] of hitMutants){
      const r=await runHits(browser,w,h,false,name);
      if(r.failures.length){caught.push(name);console.log(`mutant ${name}: caught (${r.failures.length}, e.g. ${r.failures[0]})`);}
      else failures.push(`mutant ${name}: survived`);
    }
    for(const theme of ['light','dark','hc']){const r=await runCeo(browser,theme);failures.push(...r.failures);console.log('run '+r.label+(r.failures.length?' FAIL '+r.failures.length:''));}
    for(const name of drawerMutants){
      const r=await runCeo(browser,'dark',name);
      if(r.failures.length){caught.push(name);console.log(`mutant ${name}: caught (${r.failures.length}, e.g. ${r.failures[0]})`);}
      else failures.push(`mutant ${name}: survived`);
    }
    await runTerminal(browser,failures);console.log('checked available terminal');
    const hitMutantNames=hitMutants.map(([name])=>name);
    for(const name of Object.keys(mutants).filter(n=>!drawerMutants.includes(n) && !hitMutantNames.includes(n))){
      const r=await run(browser,1440,'sk',dict.sk,name);
      if(r.failures.length){caught.push(name);console.log(`mutant ${name}: caught (${r.failures.length}, e.g. ${r.failures[0]})`);}
      else failures.push(`mutant ${name}: survived`);
    }
  }finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} B2b-1 right strip checks`);process.exitCode=1;}
  else console.log(`PASS right strip (${runs.length} drawer runs, plus touch targets and mobile menus). Mutants caught ${caught.length}/${Object.keys(mutants).length}.`);
})().catch(err=>{console.error(err);process.exitCode=1;});
