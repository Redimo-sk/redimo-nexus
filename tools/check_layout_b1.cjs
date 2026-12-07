// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B1 layout check: the composer row starts with "Adresát:" and, since B2 (a) of the CEO, the L0+ managers listed
// right after it (no disclosure, no "Tento rozhovor"; the list itself is checked in test_composer_recipient_list_ui.cjs),
// the editor is named "Správa" only for assistive technology; the left box folds to a strip
// of icons with the terminal's own round panel toggle (mouse and keyboard), the freed width goes to the context
// and conversation boxes, the choice survives a reload; below 900 px the box switcher stays
// and nothing overflows sideways; "Odpojiť prehliadač" is never in the left box.
// Run with the same Playwright and installed Chrome as check_layout_a1.cjs.
// Every request is answered by the fixture below; no external host is contacted.
// Screenshots are written only when NEXUS_SHOTS names a directory.
const fs=require('node:fs/promises');
const path=require('node:path');
const crypto=require('node:crypto');
const {chromium}=require('playwright');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const shots=process.env.NEXUS_SHOTS ? path.resolve(process.env.NEXUS_SHOTS) : null;
const origin='https://nexus.invalid';
const message=Array.from({length:12},(_,i)=>({id:i+1,thread:37,body:'Skúšobná správa '+(i+1),created_at:'2026-02-01 09:00:00',attachments:[]}));
const chats=Array.from({length:8},(_,i)=>({id:100+i,kind:'chat',name:'Syntetický rozhovor '+(i+1),detail:'Vlákno.',recipients:[]}));
const recipients=Array.from({length:3},(_,i)=>({provider_key:'synthetic-'+(i+1),display_name:'Syntetický adresát '+(i+1)}));
const data={
 '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
 '/state':{mode:'owner-mariadb',first:37,onboarding:true,
   kind:[{code:'chat',label:'Rozhovory'}],
   item:[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru.',recipients},...chats],l0_providers:[],message,link:[],subscription:[]},
 '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
 '/setup':{revision:0,manager_draft:null,managers_target:3,manager_providers:recipients.map(row=>row.provider_key),nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
 '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:[]},
 '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
 '/transcribe/status':{available:false}
};
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const height=820;
const forbidden='Odpojiť prehliadač';

async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}

async function open(browser,width,{forced=false,legacy=false}={}){
  const ctx=await browser.newContext({viewport:{width,height},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',
    forcedColors:forced?'active':'none'});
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
  // The fold choice in localStorage is left alone, so a reload shows what the browser remembered.
  await ctx.addInitScript(s=>{sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');},session);
  // A browser without Element.checkVisibility() (Safari before 17.4).
  if(legacy)await ctx.addInitScript(()=>{delete Element.prototype.checkVisibility;});
  const page=await ctx.newPage();
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  await load(page,()=>page.goto(origin));
  return {ctx,page,errors};
}
async function load(page,go){
  await go();
  await page.waitForFunction(()=>document.querySelector('.first-conversation .first-composer .nx-manager-chip input') &&
    document.querySelector('main[data-nx-box]') && document.querySelector('#nx-logout:not([hidden])') &&
    document.querySelector('#nav a') && document.documentElement.style.getPropertyValue('--nx-footer-h') && document.fonts.status==='loaded');
  await settle(page);
}
// The studio stylesheet gives every property a near-zero transition; read the layout once it ended.
async function settle(page){
  await page.evaluate(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})))
    .then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))));
}
const overlap=(a,b)=>a.left<b.right-.5 && b.left<a.right-.5 && a.top<b.bottom-.5 && b.top<a.bottom-.5;

async function composer(page,label,check){
  const m=await page.evaluate(()=>{
    const form=document.querySelector('.first-composer');
    const rect=n=>{const r=n.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
    const head=form.querySelector('.nx-compose-head');
    const tag=head.querySelector(':scope > span'),toggle=head.querySelector('.nx-address-toggle');
    const list=head.querySelector('.nx-manager-chips'),first=list?.querySelector('.nx-manager-chip');
    const visibleTexts=[...form.querySelectorAll('label, span, strong, p, legend')].filter(n=>n.checkVisibility() &&
      n.getBoundingClientRect().width>1 && n.textContent.trim()==='Správa');
    const shownText=t=>[...form.querySelectorAll('*')].some(n=>n.checkVisibility() && n.childElementCount===0 && n.textContent.trim()===t);
    return {head:rect(head),form:rect(form),tag:rect(tag),tagText:tag.textContent.trim(),tagVisible:tag.checkVisibility(),
      toggleShown:!!toggle?.checkVisibility(),thisConversation:shownText('Tento rozhovor'),
      list:list?rect(list):null,first:first?rect(first):null,listVisible:!!list?.checkVisibility(),
      entries:list?[...list.querySelectorAll('.nx-manager-chip')].filter(n=>n.checkVisibility()).length:0,
      visibleSprava:visibleTexts.length,labels:form.querySelectorAll('.nx-compose-head > label').length,
      icons:[...form.querySelectorAll('.nx-compose-actions .nx-composer-icon')].map(b=>({name:b.getAttribute('aria-label'),visible:b.checkVisibility(),...rect(b)})),
      textarea:rect(form.querySelector('textarea')),scroll:[form.scrollWidth,form.clientWidth]};
  });
  check(m.tagVisible && m.tagText==='Adresát:',`composer: label is "${m.tagText}"`);
  check(m.tag.left-m.head.left<=2,`composer: "Adresát:" is not first at the left (label ${m.tag.left}, row ${m.head.left})`);
  check(m.visibleSprava===0 && m.labels===0,`composer: a visible "Správa" label remains (${m.visibleSprava}/${m.labels})`);
  // B2 (a), CEO: no disclosure and no "Tento rozhovor"; the managers are listed right after "Adresát:".
  check(!m.toggleShown && !m.thisConversation,`composer: a disclosure or "Tento rozhovor" is shown (${m.toggleShown}/${m.thisConversation})`);
  check(m.listVisible && m.entries===3,`composer: recipient list shows ${m.entries} entries`);
  check(m.list && m.first && m.list.left>=m.tag.right-.5 && Math.abs((m.first.top+m.first.bottom)/2-(m.tag.top+m.tag.bottom)/2)<=6,
    `composer: recipients are not right after the label (${JSON.stringify([m.tag,m.list,m.first])})`);
  const named=await page.locator('.first-composer').getByRole('textbox',{name:'Správa',exact:true}).count();
  check(named===1,`composer: editor accessible name "Správa" found ${named}x`);
  check(m.icons.length===3 && m.icons.every(i=>i.visible && i.width>=24 && i.height>=24),`composer: icons ${JSON.stringify(m.icons.map(i=>[i.name,i.visible]))}`);
  const boxes=[...m.icons,m.textarea];
  for(let i=0;i<boxes.length;i++)for(let j=i+1;j<boxes.length;j++)
    check(!overlap(boxes[i],boxes[j]),`composer: ${boxes[i].name||'editor'} overlaps ${boxes[j].name||'editor'}`);
  check(m.scroll[0]<=m.scroll[1],`composer overflows ${m.scroll}`);
  // Mouse and keyboard change the same choice in the group "Adresát" (B2 a: there is nothing to open).
  const group=page.locator('.first-composer').getByRole('group',{name:'Adresát:',exact:true});
  check(await group.count()===1,'composer: no group named "Adresát"');
  const box=group.getByRole('checkbox',{name:'Syntetický adresát 1',exact:true});
  const before=await box.isChecked();
  await box.click();
  check(await box.isChecked()===!before,'composer: click did not change the choice');
  await shot(page,`b1-${label}-adresat.png`);
  await box.click();
  check(await box.isChecked()===before,'composer: second click did not change the choice back');
  await box.focus();await page.keyboard.press(' ');
  check(await box.isChecked()===!before,'composer: Space did not change the choice');
  await page.keyboard.press(' ');
  check(await box.isChecked()===before,'composer: Space did not change the choice back');
  const outline=await box.evaluate(b=>getComputedStyle(b).outlineStyle);
  check(outline!=='none',`composer: recipient focus is not visible (outline ${outline})`);
}

function widths(){
  const w=n=>n?.checkVisibility() ? n.getBoundingClientRect().width : 0;
  const grip=document.querySelector('#nx-sidebar-toggle');
  return {sidebar:w(document.querySelector('main > .sidebar')),context:w(document.querySelector('.first-context')),
    chat:w(document.querySelector('.first-conversation')),content:w(document.querySelector('main > #content')),
    expanded:grip?.getAttribute('aria-expanded'),gripLabel:grip?.getAttribute('aria-label'),gripVisible:!!grip?.checkVisibility(),
    controls:grip && document.getElementById(grip.getAttribute('aria-controls'))===document.querySelector('aside.sidebar'),
    stored:localStorage.getItem('nx-sidebar-collapsed'),active:document.activeElement===grip};
}
// CEO: the left box uses the terminal's toggle, not a new control. Same class, size, round lens,
// glyph and edge position (vertically centred on the box's right edge), and no square grip is left.
async function sameAsTerminal(page,check){
  const m=await page.evaluate(()=>{
    const left=document.querySelector('#nx-sidebar-toggle'),term=document.querySelector('body > .nx-terminal-tab');
    const look=n=>{const s=getComputedStyle(n);return {width:s.width,height:s.height,radius:[s.borderTopLeftRadius,s.borderTopRightRadius,s.borderBottomLeftRadius,s.borderBottomRightRadius],
      bg:s.backgroundImage,font:s.font,weight:s.fontWeight,lineHeight:s.lineHeight,spacing:s.letterSpacing,padding:s.padding,shadow:s.boxShadow,glyph:n.querySelector(':scope > span[aria-hidden=true]')?.textContent};};
    const mark=term?.querySelector(':scope > span[aria-hidden=true]')?.firstChild;
    const glyphRects=mark?.nodeType===Node.TEXT_NODE && mark.length===2 ? [0,1].map(i=>{
      const range=document.createRange();range.setStart(mark,i);range.setEnd(mark,i+1);
      const {top,height,width}=range.getBoundingClientRect();return {top,height,width};
    }) : [];
    const r=left?.getBoundingClientRect(),box=document.querySelector('main > .sidebar').getBoundingClientRect();
    return {glyphRects,left:left && {cls:[...left.classList],tag:left.tagName,...look(left)},term:term && {cls:[...term.classList],...look(term)},
      rect:r && {w:r.width,h:r.height,cx:(r.left+r.right)/2,cy:(r.top+r.bottom)/2},
      termRect:term && !term.hidden && (({width,height})=>({w:width,h:height}))(term.getBoundingClientRect()),box:{right:box.right,cy:(box.top+box.bottom)/2},
      grips:document.querySelectorAll('.nx-sidebar-grip, main > .sidebar > button:first-child').length};
  });
  check(m.term && m.left,`toggle: terminal ${!!m.term} / left ${!!m.left}`);
  if(!m.term || !m.left)return;
  check(m.left.tag==='BUTTON' && m.left.cls.includes('nx-terminal-icon') && m.left.cls.includes('rd-agenda-collapse') && m.term.cls.includes('nx-terminal-icon'),
    `toggle: class ${JSON.stringify([m.left.cls,m.term.cls])}`);
  for(const k of ['width','height','bg','font','padding','shadow','weight','lineHeight','spacing'])
    check(JSON.stringify(m.left[k])===JSON.stringify(m.term[k]),`toggle: ${k} differs ${JSON.stringify([m.left[k],m.term[k]])}`);
  // Studio uses a chevron for the left panel. The terminal keeps both characters on one line.
  check(m.left.glyph==='›' && m.term.glyph==='❯_',`toggle: glyphs ${JSON.stringify([m.left.glyph,m.term.glyph])}`);
  check(m.glyphRects.length===2 && m.glyphRects.every(r=>r.height>0 && r.width>0) &&
    Math.abs(m.glyphRects[0].top-m.glyphRects[1].top)<.5,`toggle: terminal glyph wraps or is empty ${JSON.stringify(m.glyphRects)}`);
  check(m.left.radius.every(v=>v==='50%') && JSON.stringify(m.left.radius)===JSON.stringify(m.term.radius),`toggle: shape ${JSON.stringify([m.left.radius,m.term.radius])}`);
  check(m.termRect && Math.abs(m.rect.w-44)<=.5 && Math.abs(m.rect.w-m.termRect.w)<=.5 && Math.abs(m.rect.h-m.termRect.h)<=.5,
    `toggle: rendered ${m.rect.w}x${m.rect.h}, terminal ${JSON.stringify(m.termRect)}`);
  check(Math.abs(m.rect.cx-m.box.right)<=2 && Math.abs(m.rect.cy-m.box.cy)<=2,`toggle: not centred on the box's right edge ${JSON.stringify([m.rect,m.box])}`);
  check(m.grips===0,`toggle: a square grip is left (${m.grips})`);
}
// Arrow as in the terminal: unfolded shows "fold" (points to the box edge), folded shows "unfold".
async function arrow(page){
  return page.evaluate(()=>getComputedStyle(document.querySelector('#nx-sidebar-toggle > span')).transform);
}
async function fold(page,label,check){
  await sameAsTerminal(page,check);
  const before=await page.evaluate(widths);
  const arrowOpen=await arrow(page);
  check(before.gripVisible && before.expanded==='true' && before.gripLabel==='Zbaliť panel' && before.controls,
    `fold: expanded grip ${JSON.stringify(before)}`);
  await page.locator('#nx-sidebar-toggle').click();await settle(page);
  const after=await page.evaluate(widths);
  const arrowFolded=await arrow(page);
  check(arrowOpen!=='none' && arrowFolded==='none',`fold: arrow does not turn (unfolded ${arrowOpen}, folded ${arrowFolded})`);
  await sameAsTerminal(page,check);
  const freed=before.sidebar-after.sidebar,grown=(after.context+after.chat)-(before.context+before.chat);
  check(after.expanded==='false' && after.gripLabel==='Rozbaliť panel',`fold: click ${JSON.stringify(after)}`);
  check(after.sidebar<=80 && freed>=60,`fold: strip ${after.sidebar} px (was ${before.sidebar})`);
  check(grown>=.8*freed,`fold: boxes grew ${grown} px of ${freed} px freed`);
  check(after.content-before.content>=.8*freed,`fold: content grew ${after.content-before.content} px of ${freed}`);
  // In the strip every item keeps its name (accessible name and title) and shows an icon or an initial.
  const items=await page.evaluate(()=>[...document.querySelectorAll('#nav a')].filter(a=>a.checkVisibility()).map(a=>{
    const r=a.getBoundingClientRect(),svg=a.querySelector('svg'),before=getComputedStyle(a,'::before');
    const span=a.querySelector(':scope > span');
    return {title:a.title,text:a.textContent.trim(),width:r.width,
      mark:!!(svg && svg.getBoundingClientRect().width>8) || (before.content!=='none' && before.content!=='""' && parseFloat(before.width)>8),
      spanShown:span ? span.getBoundingClientRect().width>1 : false};
  }));
  check(items.length>0 && items.every(i=>i.title && i.title===i.text && i.mark && !i.spanShown && i.width<=80),
    `fold: strip items ${JSON.stringify(items.filter(i=>!(i.title && i.title===i.text && i.mark && !i.spanShown && i.width<=80)).slice(0,3))}`);
  for(const {text} of items.slice(0,3)){
    const n=await page.locator('#nav').getByRole('link',{name:text,exact:true}).count();
    check(n>=1,`fold: no accessible name "${text}" in the strip`);
  }
  await shot(page,`b1-${label}-zbaleny.png`);
  // The choice survives a reload.
  await load(page,()=>page.reload());
  let s=await page.evaluate(widths);
  check(s.expanded==='false' && s.stored==='1' && s.sidebar<=80,`fold: after reload ${JSON.stringify(s)}`);
  // Keyboard: Tab reaches the grip, Enter and Space toggle it.
  await page.evaluate(()=>document.activeElement?.blur());
  let reached=false;
  for(let i=0;i<60 && !reached;i++){await page.keyboard.press('Tab');reached=await page.evaluate(()=>document.activeElement?.id==='nx-sidebar-toggle');}
  check(reached,'fold: Tab never reaches the toggle');
  const outline=await page.evaluate(()=>getComputedStyle(document.activeElement).outlineStyle);
  check(outline!=='none','fold: toggle focus is not visible');
  await page.keyboard.press('Enter');await settle(page);s=await page.evaluate(widths);
  check(s.expanded==='true' && s.sidebar>=before.sidebar-1 && s.active,`fold: Enter ${JSON.stringify(s)}`);
  await page.keyboard.press(' ');await settle(page);s=await page.evaluate(widths);
  check(s.expanded==='false' && s.sidebar<=80 && s.active,`fold: Space ${JSON.stringify(s)}`);
  await page.keyboard.press(' ');await settle(page);s=await page.evaluate(widths);
  check(s.expanded==='true' && s.stored==='0',`fold: Space back ${JSON.stringify(s)}`);
  // Focus inside the box is not lost when the box folds: it moves to the grip.
  await page.locator('#nav a').first().focus();
  await page.evaluate(()=>document.querySelector('#nx-sidebar-toggle').click());await settle(page);
  s=await page.evaluate(widths);
  check(s.expanded==='false' && s.active,`fold: focus from the left-box list went elsewhere ${JSON.stringify(s)}`);
  // The header search (field under the lens, B2b-2) opens a folded box when it filters the records.
  await page.locator('#nx-search-trigger').click();
  await page.keyboard.type('S');await settle(page);
  s=await page.evaluate(()=>({expanded:document.querySelector('#nx-sidebar-toggle').getAttribute('aria-expanded'),search:document.activeElement?.id}));
  check(s.expanded==='true' && s.search==='search',`fold: header search with folded box ${JSON.stringify(s)}`);
  await page.keyboard.press('Escape');
  await load(page,()=>page.reload());
  s=await page.evaluate(widths);
  check(s.expanded==='true' && Math.abs(s.sidebar-before.sidebar)<=1,`fold: expanded after reload ${JSON.stringify(s)}`);
}

async function noDisconnect(page,check,label){
  const slugs=await page.evaluate(()=>[...document.querySelectorAll('#nx-level2 a')].map(a=>a.getAttribute('href')));
  check(slugs.length>=5,`${label}: level 2 has ${slugs.length} items`);
  for(const hash of ['#/',...slugs]){
    await page.evaluate(h=>{location.hash=h;},hash);
    await page.waitForTimeout(150);
    await page.waitForFunction(()=>document.querySelector('#nav')?.children.length>0);
    const found=await page.evaluate(f=>{
      const box=document.querySelector('aside.sidebar');
      const attrs=[...box.querySelectorAll('*')].flatMap(n=>[...n.attributes].map(a=>a.value));
      return box.textContent.includes(f) || attrs.some(v=>v.includes(f));
    },forbidden);
    check(!found,`${label}: "${forbidden}" in the left box at ${hash}`);
  }
}

// B2b-1: nothing covers anything. elementFromPoint in the middle of the left box's toggle and of every visible
// menu item hits that element; no right-strip button covers a control of the page.
async function noOverlap(page,check,what){
  const found=await page.evaluate(()=>{
    const out=[];
    const box=n=>n.getBoundingClientRect();
    const seen=n=>{const r=box(n);return r.width>0 && r.height>0 && getComputedStyle(n).visibility!=='hidden';};
    const meet=(a,b)=>a.left<b.right-.5 && b.left<a.right-.5 && a.top<b.bottom-.5 && b.top<a.bottom-.5;
    const hit=n=>{const r=box(n),e=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);return !!e && (e===n || n.contains(e));};
    const name=n=>(n.getAttribute('aria-label') || n.textContent || n.id || n.tagName).trim().replace(/\s+/g,' ').slice(0,40);
    const grip=document.querySelector('#nx-sidebar-toggle'),side=document.querySelector('main > .sidebar');
    if(grip && seen(grip)){
      if(!hit(grip))out.push('toggle covered');
      const g=box(grip),s=box(side);
      // The box clips its list at its scrollport (inside the border), so every item with any visible part
      // is probed in the middle of that visible part; an item cut by the edge is still checked, not skipped.
      const portTop=Math.max(0,s.top+side.clientTop),portBottom=Math.min(innerHeight,s.top+side.clientTop+side.clientHeight);
      for(const item of side.querySelectorAll('a,button,input,select,summary')){
        if(!seen(item))continue;
        const r=box(item),top=Math.max(r.top,portTop),bottom=Math.min(r.bottom,portBottom);
        if(bottom-top<2)continue;
        const e=document.elementFromPoint((r.left+r.right)/2,(top+bottom)/2);
        if(!e || !(e===item || item.contains(e)))out.push('menu item covered: '+name(item));
        if(meet(r,g))out.push('menu item under the toggle: '+name(item));
      }
    }
    const controls=[...document.querySelectorAll('main :is(a,button,input,select,textarea,summary)')].filter(seen);
    for(const b of document.querySelectorAll('body > .nx-terminal-icon:not([hidden])')){
      if(!seen(b))continue;
      if(!hit(b))out.push('strip button covered: '+name(b));
      for(const c of controls)if(meet(box(c),box(b)))out.push('strip '+name(b)+' over '+name(c));
    }
    return out;
  });
  check(!found.length,`${what}: overlap ${JSON.stringify(found)}`);
}
async function run(browser,width,failures,options={}){
  const label=`${width}${options.forced?'-fc':''}`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const {ctx,page,errors}=await open(browser,width,options);
  try{
    const narrow=width<900;
    if(narrow){
      // Below 900 px the box switcher shows one box; the grip is hidden and the fold does not apply.
      const s=await page.evaluate(()=>({grip:document.querySelector('#nx-sidebar-toggle')?.checkVisibility() ?? false,
        switcher:document.querySelector('.nx-box-switch').checkVisibility(),
        boxes:[...document.querySelectorAll('.nx-box-switch button')].filter(b=>b.checkVisibility()).map(b=>b.dataset.nxBox)}));
      check(!s.grip && s.switcher && s.boxes.join()==='nav,context,chat',`narrow: switcher ${JSON.stringify(s)}`);
      await page.locator('.nx-box-switch button[data-nx-box=chat]').click();
    }
    await composer(page,label,check);
    await shot(page,`b1-${label}.png`);
    if(!narrow)await fold(page,label,check);
    await noOverlap(page,check,'after the fold test');
    if(!narrow){
      await page.locator('#nx-sidebar-toggle').click();await settle(page);
      await noOverlap(page,check,'toggled once more');
      await page.locator('#nx-sidebar-toggle').click();await settle(page);
    }
    const overflow=async what=>{
      const o=await page.evaluate(()=>{
        const doc=document.scrollingElement;
        return {doc:[doc.scrollWidth,doc.clientWidth],boxes:[...document.querySelectorAll('main > .sidebar, .first-context, .first-conversation, .first-composer')]
          .filter(b=>b.checkVisibility()).map(b=>[b.className.split(' ')[0],b.scrollWidth,b.clientWidth])};
      });
      check(o.doc[0]<=o.doc[1] && o.boxes.every(([,s,c])=>s<=c),`${what}: horizontal overflow ${JSON.stringify(o)}`);
    };
    await overflow('chat');
    if(narrow){
      await page.locator('.nx-box-switch button[data-nx-box=nav]').click();
      await overflow('menu');
      await shot(page,`b1-${label}-menu.png`);
      // A fold remembered on a wide screen does not hide the menu here.
      await page.evaluate(()=>localStorage.setItem('nx-sidebar-collapsed','1'));
      await load(page,()=>page.reload());
      await page.locator('.nx-box-switch button[data-nx-box=nav]').click();
      const s=await page.evaluate(()=>({search:!document.querySelector('aside.sidebar input[type=search]'),
        names:[...document.querySelectorAll('#nav a > span')].some(n=>n.getBoundingClientRect().width>20)}));
      check(s.search && s.names,`narrow: remembered fold hides the menu ${JSON.stringify(s)}`);
      await overflow('menu after reload');
      await page.locator('.nx-box-switch button[data-nx-box=nav]').click();
    }
    await noDisconnect(page,check,label);
    check(!errors.length,'page errors: '+errors.join(' | '));
    return label;
  }finally{await ctx.close();}
}
// R7 B1: with the left box folded, the header search (under the lens, B2b-2) focuses #search and, as it filters,
// opens the menu also in a browser
// without Element.checkVisibility(); at 375 px with empty storage the fold is on by default (grip hidden).
async function legacySearch(browser,width,failures){
  const label=`${width}-legacy`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const {ctx,page,errors}=await open(browser,width,{legacy:true});
  try{
    check(await page.evaluate(()=>!('checkVisibility' in Element.prototype)),'checkVisibility still present');
    if(width>=900 && !await page.evaluate(()=>document.querySelector('main').classList.contains('nx-folded'))){
      await page.locator('#nx-sidebar-toggle').click();await settle(page);
    }
    check(await page.evaluate(()=>document.querySelector('main').classList.contains('nx-folded')),'left box is not folded before the search click');
    await page.locator('#nx-search-trigger').click();
    await page.keyboard.type('S');
    await settle(page);
    const s=await page.evaluate(()=>{const search=document.querySelector('#search'),nav=document.querySelector('main > .sidebar');
      return {focus:document.activeElement===search,search:search.getClientRects().length>0,nav:nav.getClientRects().length>0 && nav.getBoundingClientRect().width>0,
        box:document.querySelector('main').dataset.nxBox,folded:document.querySelector('main').classList.contains('nx-folded')};});
    check(s.focus && s.search && s.nav,`search after the header click: ${JSON.stringify(s)}`);
    if(width>=900)check(!s.folded,`wide: the left box stayed folded ${JSON.stringify(s)}`);
    else check(s.box==='nav',`narrow: menu box not shown ${JSON.stringify(s)}`);
    check(!errors.length,'page errors: '+errors.join(' | '));
    await shot(page,`b1-${label}-search.png`);
    return label;
  }finally{await ctx.close();}
}
(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];const runs=[[1440],[1024],[900],[375],[1440,{forced:true}]];
  try{for(const [w,o] of runs)console.log('run '+await run(browser,w,failures,o));
    for(const w of [375,1440])console.log('run '+await legacySearch(browser,w,failures));}
  finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} B1 layout checks`);process.exitCode=1;}
  else console.log(`PASS B1 layout: composer row, recipients listed right after "Adresát:" (B2 a), fold by the terminal's round toggle (same class, size, shape, edge) by mouse and keyboard with reload, 375 px switcher without overflow, no "${forbidden}" in the left box, header search with the box folded and no checkVisibility at 375/1440; ${runs.length}+2 runs, screenshots ${shots?'in '+shots:'not written (NEXUS_SHOTS unset)'}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
