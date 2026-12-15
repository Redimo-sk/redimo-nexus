// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// B2 agent card check: the document event "nexus-agent-card-open" opens one card over the current
// content (role dialog, aria-modal) without changing the heading, the drawn content or the address;
// Escape, "Zavrieť" and the backdrop close it and focus returns to the control that opened it;
// Tab and Shift+Tab stay inside; the name in the Agenti agenda opens it by mouse and keyboard;
// a fixture with a real subscription and limit shows exactly those values, a fixture without them
// shows "Pripravuje sa" and no number, an unknown agent_id opens without an error; at 1440 and
// 375 CSS px the card has no horizontal scroll. Round 2: in Arabic (dir=rtl) at 1440 and 375 px the
// card is mirrored, does not overflow and keeps the focus order; the accessibility tree (aria snapshot
// and the Chrome AX tree) names a modal dialog after the agent with a reachable "Zavrieť"; the manager
// name in the first conversation, the "Karty manažérov" line and "Otvoriť nastavenie manažéra" work
// by mouse and keyboard; in the dark and high contrast themes every text of the card reaches 4.5:1.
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
// The same document policy the console sends when no terminal origin is configured (foundation/nexus.py console_csp).
const csp="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
const probe='Syntetický <b>text</b>';
const pending='Pripravuje sa';
const slot={provider_key:'claude',display_name:'Claude',selector_label:'Claude',console_url:null,app_installed:true,modes:['subscription'],access:{methods:[]}};
const message=[{id:1,thread:37,body:'Skúšobná správa',created_at:'2026-02-01 09:00:00',attachments:[]}];
const limit={window:'five_hour',used_percent:37.5,reset_at:'2026-12-04T15:00:00Z',source:'device_app',observed_at:'2026-12-04T10:00:00Z',freshness:'fresh'};
const plan={id:5,plan:'Syntetický plán Max',provider:'claude',provider_name:'Anthropic',price:'90.00',currency:'EUR',cadence:'monthly',
  due:'2026-12-18',basis:'renewal',upcoming:true,revision:'b'.repeat(64),agents:[{key:'claude',name:'Claude'}],last_charge:null,manual:false,source:'owner'};
function fixture(full){
  const recipients=full ? [{provider_key:'claude',display_name:'Claude'}] : undefined;
  const item=[{id:37,kind:'chat',name:'Prvý rozhovor',detail:'Syntetický opis rozhovoru. '+probe,...(recipients?{recipients}:{})},
    {id:38,kind:'chat',name:'Druhý rozhovor',detail:'Syntetické vlákno.',...(recipients?{recipients}:{})}];
  const data={
    '/consent':{accepted:true,version:'a'.repeat(64),sequence:1,text:'Syntetický súhlas'},
    '/state':{mode:'owner-mariadb',first:37,onboarding:true,kind:[{code:'chat',label:'Rozhovory'}],
      item,l0_providers:[slot],message,link:[],subscription:[]},
    '/goal':{text:'Syntetický cieľ',revision:1,phase:'direction',tasks:[]},
    // The full fixture has a saved roster of one manager and one answer of that manager in the first conversation.
    '/setup':full ? {revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',verified_nodes:1,
      ready_providers:['claude'],provider_states:{claude:'ready'}} :
      {revision:0,manager_draft:null,managers_target:null,manager_providers:null,nodes_target:null,path:null,verified_nodes:1,ready_providers:[]},
    '/handbook':{topics:[]},'/onboarding':{guide_revision:1,guide:'Príručka manažéra',attempts:full ? [{request_id:'r-1',provider:'claude',
      submitted_at:'2026-12-04 09:00:00',answered_at:'2026-12-04 09:05:00',status:'answered',mode:'subscription',brief:'Syntetické zadanie',reply:null}] : []},
    '/vault/status':{state:'awaiting_owner'},'/notifications':{totalCount:0,unreadCount:0,notifications:[],nextCursor:null},
    '/transcribe/status':{available:false},'/manager-thread':{threads:[{agent_key:'agent-claude-1',thread_id:38,epoch:1}]}
  };
  if(full)data['/agent-readiness']={agents:[{id:'agent-claude-1',name:'Claude',provider:'claude',role:'L0+',device:'Syntetický uzol',state:'ready',reason:'ready',
      eligible:true,observed_at:'2026-12-04T10:00:00Z',last_agent_reply_at:'2026-12-04T09:58:00Z',last_agent_ack_at:'2026-12-04T09:57:00Z',limits:[limit]},
      // Another agent of the same provider: never shown on the manager's card (A1).
      {id:'agent-claude-2',name:'Pracovník',provider:'claude',role:null,device:'Iný uzol',state:'offline',reason:'offline',eligible:false,limits:[]}]};
  if(full)data['/subscription-calendar']={plans:[plan],providers:[],totals:{},today:'2026-12-04',until:'2027-01-03'};
  return data;
}
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.woff2':'font/woff2','.mp3':'audio/mpeg','.wav':'audio/wav'};
const height=820;
async function shot(page,name){if(shots)await page.screenshot({path:path.join(shots,name)});}
const frames=page=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));

async function open(browser,width,full,{forced=false,lang=null,theme=null,tall=height,mutate=null,post=null,init=null,delay=null}={}){
  const data=fixture(full);
  if(mutate)mutate(data);
  const ctx=await browser.newContext({viewport:{width,height:tall},locale:'sk-SK',serviceWorkers:'block',reducedMotion:'reduce',
    forcedColors:forced?'active':'none'});
  const writes=[];
  const foreign=[];
  await ctx.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin!==origin){foreign.push(u.origin+u.pathname);return r.abort();}
    if(delay && delay[u.pathname])await new Promise(done=>setTimeout(done,delay[u.pathname]));
    if(r.request().method()!=='GET'){writes.push(u.pathname);if(post)return post(r,u,data);}
    if(Object.hasOwn(data,u.pathname))return r.fulfill({json:data[u.pathname]});
    const name=u.pathname==='/'?'index.html':u.pathname.slice(1);
    if(/^[\w.-]+$/.test(name)){
      try{
        const headers=name==='index.html'?{'Content-Security-Policy':csp}:undefined;
        return await r.fulfill({body:await fs.readFile(path.join(assets,name)),contentType:mime[path.extname(name)]||'application/octet-stream',headers});
      }catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  const session=crypto.randomBytes(32).toString('base64url');
  await ctx.addInitScript(([s,l,t])=>{
    window.__cspViolations=[];
    document.addEventListener('securitypolicyviolation',e=>{window.__cspViolations.push(e.violatedDirective+' '+(e.blockedURI||''));});
    sessionStorage.setItem('access',s);sessionStorage.setItem('nx-browser-session','1');
    if(l)localStorage.setItem('redimo-preferred-locale',l);if(t)localStorage.setItem('redimo-theme',t);},[session,lang,theme]);
  if(init)await ctx.addInitScript(init);
  const page=await ctx.newPage();
  page.__foreign=foreign;
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  page.on('request',req=>{try{const u=new URL(req.url());if(u.origin!==origin)foreign.push(u.origin+u.pathname);}catch{}});
  await page.goto(origin+'/#/nexus/rozhovory/37');
  await page.waitForFunction(([l,t])=>document.querySelector('#content h1') && document.querySelector('main[data-nx-box]') &&
    document.querySelector('#nav a') && window.NexusAgentCard && document.fonts.status==='loaded' &&
    (!l || document.documentElement.dir==='rtl') && (!t || document.documentElement.dataset.theme===t),[lang,theme],{timeout:10000});
  await frames(page);
  const surface=await page.evaluate(probe=>{
    const node=[...document.querySelectorAll('p, dd, span, a, button')].find(n=>n.textContent.includes(probe) && n.textContent.length<500);
    const links=[...document.querySelectorAll('#nav a[data-nx-record]')].map(a=>({href:a.getAttribute('href'),tag:!!a.querySelector('b')}));
    return {literal:!!node && !node.querySelector('b'),links};
  },probe);
  if(!surface.literal)errors.push('synthetic text was interpreted as markup');
  for(const link of surface.links)if(link.tag || !/^#\/nexus\/[\w-]+\/\d+$/.test(link.href||''))errors.push('record link '+JSON.stringify(link));
  return {ctx,page,errors,writes};
}
async function noteSecurity(page,errors){
  const violations=await page.evaluate(()=>window.__cspViolations||[]);
  for(const item of violations)if(!errors.includes('CSP '+item))errors.push('CSP '+item);
  for(const item of page.__foreign||[])if(!errors.includes('foreign '+item))errors.push('foreign '+item);
}
// Opens the card from a control that has focus, as a click or a key on it would.
async function openCard(page,detail,from='#nx-search-trigger'){
  await page.evaluate(([d,f])=>{
    const opener=document.querySelector(f);opener.focus();window.__opener=opener;
    window.__h1=document.querySelector('#content h1');window.__hash=location.hash;window.__length=history.length;
    document.dispatchEvent(new CustomEvent('nexus-agent-card-open',{detail:d}));
  },[detail,from]);
  await ready(page);
}
async function ready(page){
  await page.waitForFunction(()=>document.querySelector('.nx-agent-card:not([aria-busy])'),null,{timeout:5000});
  await frames(page);
}
const cardState=page=>page.evaluate(()=>{
  const card=document.querySelector('.nx-agent-card'),layer=document.querySelector('.nx-agent-card-layer');
  const pairs={};
  for(const line of card?.querySelectorAll('dl > div') || [])pairs[line.querySelector('dt').textContent.trim()+'@'+(line.closest('section')?.querySelector('h3')?.textContent.trim()||'')]=line.querySelector('dd').textContent.trim();
  const r=card?.getBoundingClientRect();
  return {open:!!card,modal:layer?.matches(':modal') ? 'true' : null,label:document.getElementById(layer?.getAttribute('aria-labelledby'))?.textContent.trim(),
    name:card?.querySelector('h2')?.textContent.trim(),role:card?.querySelector('.nx-agent-card-role')?.textContent.trim(),
    headingFocused:document.activeElement===card?.querySelector('h2'),pairs,
    sections:[...card?.querySelectorAll('section') || []].map(s=>[s.querySelector('h3').textContent.trim(),
      [...s.children].filter(n=>n.tagName!=='H3').map(n=>n.textContent.replace(/\s+/g,' ').trim()).join(' ')]),
    values:[...card?.querySelectorAll('dd, section > p, section .nx-agent-card-actions > p') || []].map(n=>n.textContent.trim()),
    h1Same:window.__h1?.isConnected && document.querySelector('#content h1')===window.__h1,hash:location.hash,hashSame:location.hash===window.__hash,
    historySame:history.length===window.__length,
    scroll:card ? [card.scrollWidth,card.clientWidth,layer.scrollWidth,layer.clientWidth,document.scrollingElement.scrollWidth,document.scrollingElement.clientWidth] : [],
    rect:r ? [r.left,r.right,innerWidth] : []};
});
const closed=page=>page.evaluate(()=>({gone:!document.querySelector('.nx-agent-card'),focus:document.activeElement===window.__opener}));

async function run(browser,width,failures,options={}){
  const label=`${width}${options.forced?'-fc':''}`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  // 1. Real subscription and limit: open, values, focus trap, three ways to close.
  let {ctx,page,errors,writes}=await open(browser,width,true,options);
  try{
    await openCard(page,{agent_id:'claude'});
    let s=await cardState(page);
    check(s.open && s.modal==='true' && s.label==='Claude' && s.headingFocused,`open: ${JSON.stringify([s.open,s.modal,s.label,s.headingFocused])}`);
    check(s.h1Same && s.hashSame && s.historySame,`content or address changed: h1 ${s.h1Same}, hash ${s.hash}, history ${s.historySame}`);
    check(s.role==='Manažér L0+',`role "${s.role}"`);
    const expected=await page.evaluate(([l,p])=>({
      percent:new Intl.NumberFormat('sk',{style:'percent',maximumFractionDigits:2}).format(l.used_percent/100),
      reset:new Intl.DateTimeFormat('sk',{day:'numeric',month:'numeric',year:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'short'}).format(new Date(l.reset_at)),
      due:new Intl.DateTimeFormat('sk',{dateStyle:'medium',timeZone:'UTC'}).format(new Date(p.due+'T00:00:00Z'))}),[limit,plan]);
    const want={'Pripojenie@Stav pripojenia':'Pripojený','Využitie@Limity a ich obnova':expected.percent,
      'Obnovenie limitu@Limity a ich obnova':expected.reset,'Plán@Predplatné':plan.plan,'Platba@Predplatné':'Neoverené','Termín splatnosti@Predplatné':'Ešte neuplynul','Overenie plánu@Predplatné':'Neoverené',
      'Rozhovory s agentom@Informácie':'2','Zariadenie@Informácie':'Syntetický uzol','Model@Poskytovateľ a účet':'Neoverené','Účet@Poskytovateľ a účet':'Neoverené',
      'Možno mu zadať prácu@Stav pripojenia':'Áno'};
    for(const [k,v] of Object.entries(want))check(s.pairs[k]===v,`value ${k}: "${s.pairs[k]}" expected "${v}"`);
    // Card v1: what the base does not confirm is "Neoverené"; nothing of the full fixture is left pending.
    const open=Object.entries(s.pairs).filter(([,v])=>v===pending).map(([k])=>k).sort().join('|');
    check(open==='',`full fixture shows "${pending}" at: ${open}`);
    check(!/90\.00|EUR|2026-12-18|18\. 12\./.test(s.values.join(' ')),`the card shows an amount or a charge date: ${JSON.stringify(s.values)}`);
    const work=await page.evaluate(()=>[...document.querySelectorAll('.nx-agent-card-work li button')].map(b=>b.textContent.trim()).join('|'));
    check(work==='Prvý rozhovor|Druhý rozhovor',`conversations of the agent: "${work}"`);
    check(s.scroll[0]<=s.scroll[1] && s.scroll[2]<=s.scroll[3] && s.scroll[4]<=s.scroll[5],`horizontal scroll ${s.scroll}`);
    check(s.rect[0]>=-.5 && s.rect[1]<=s.rect[2]+.5,`card outside the window ${s.rect}`);
    await shot(page,`b2-karta-${label}.png`);
    // 4. Focus stays inside: Shift+Tab from the heading goes to the last control, Tab from it to the first.
    const inside=()=>page.evaluate(()=>!!document.activeElement?.closest('.nx-agent-card'));
    const controls=await page.evaluate(()=>[...document.querySelectorAll('.nx-agent-card button')].filter(b=>b.checkVisibility()).map(b=>b.textContent.trim()));
    await page.keyboard.press('Shift+Tab');
    let at=await page.evaluate(()=>document.activeElement?.textContent.trim());
    check(at===controls.at(-1),`Shift+Tab from the heading: "${at}", last is "${controls.at(-1)}"`);
    await page.keyboard.press('Tab');
    at=await page.evaluate(()=>document.activeElement?.textContent.trim());
    check(at===controls[0],`Tab from the last control: "${at}", first is "${controls[0]}"`);
    for(let i=0;i<controls.length+2;i++){await page.keyboard.press('Tab');if(!await inside()){check(false,`Tab ${i+1} left the card`);break;}}
    for(let i=0;i<controls.length+2;i++){await page.keyboard.press('Shift+Tab');if(!await inside()){check(false,`Shift+Tab ${i+1} left the card`);break;}}
    // Escape, the "Zavrieť" button and the backdrop close it; focus returns.
    await page.keyboard.press('Escape');
    let c=await closed(page);check(c.gone && c.focus,`Escape: ${JSON.stringify(c)}`);
    await openCard(page,{agent_id:'claude'});
    await page.getByRole('button',{name:'Zavrieť',exact:true}).click();
    c=await closed(page);check(c.gone && c.focus,`Zavrieť: ${JSON.stringify(c)}`);
    // At narrow widths "Zavrieť" lies under the header's theme control, whose list opens on hover and would
    // cover the box switch: the pointer leaves the header as a user's does before going on.
    await page.mouse.move(2,height-2);
    if(width>480){
      await openCard(page,{agent_id:'claude'});
      await page.mouse.click(3,height-3);
      c=await closed(page);check(c.gone && c.focus,`backdrop: ${JSON.stringify(c)}`);
    }
    s=await cardState(page);check(s.h1Same && s.hashSame,`after closing: content or address changed (${s.hash})`);
    // Unknown agent_id: the name from the event, the rest in preparation, no error.
    await openCard(page,{agent_id:'neznamy-agent'});
    s=await cardState(page);
    check(s.open && s.name==='neznamy-agent' && s.role===pending,`unknown agent: ${JSON.stringify([s.name,s.role])}`);
    check(s.values.length && s.values.filter(v=>!['neznamy-agent','Stav neznámy','Základ o tomto agentovi neposiela stav pripojenia.','Neoverené'].includes(v)).every(v=>v===pending),`unknown agent values ${JSON.stringify(s.values)}`);
    await page.keyboard.press('Escape');
    // 2. The name in the Agenti agenda: mouse, then Enter and Space.
    await page.evaluate(()=>{location.hash='#/nexus/organizacia/agenti';});
    if(width<900)await page.locator('.nx-box-switch button[data-nx-box=context]').click();
    const name=page.locator('.nx-agent-readiness button.nx-agent-card-open').first();
    await name.waitFor({timeout:5000});
    await page.evaluate(()=>{window.__h1=document.querySelector('#content h1');window.__hash=location.hash;window.__opener=document.querySelector('.nx-agent-readiness button.nx-agent-card-open');});
    await name.click();await ready(page);
    s=await cardState(page);check(s.open && s.name==='Claude' && s.h1Same && s.hashSame,`Agenti click: ${JSON.stringify([s.open,s.name,s.h1Same,s.hash])}`);
    check(s.pairs['Pripojenie@Stav pripojenia']==='Pripojený',`Agenti click: connection ${s.pairs['Pripojenie@Stav pripojenia']}`);
    check(await page.getByRole('button',{name:'Otvoriť rozhovor',exact:true}).count()===1,'Agenti: no way back to the manager thread');
    await page.keyboard.press('Escape');
    c=await closed(page);check(c.gone && c.focus,`Agenti Escape: ${JSON.stringify(c)}`);
    for(const key of ['Enter',' ']){
      await name.focus();await page.keyboard.press(key);await ready(page);
      s=await cardState(page);check(s.open && s.headingFocused,`Agenti key "${key}": ${JSON.stringify([s.open,s.headingFocused])}`);
      await page.keyboard.press('Escape');
      c=await closed(page);check(c.gone && c.focus,`Agenti key "${key}" close: ${JSON.stringify(c)}`);
    }
    check(!writes.length,'the card wrote: '+writes.join());
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // 3. Without subscription, limit, connection state and recipients: "Pripravuje sa", no number.
  ({ctx,page,errors,writes}=await open(browser,width,false,options));
  try{
    await openCard(page,{agent_id:'claude'});
    const s=await cardState(page);
    check(s.open && s.name==='Claude',`empty fixture: ${s.name}`);
    for(const section of ['Limity a ich obnova','Predplatné']){
      const text=s.sections.find(([h])=>h===section)?.[1] || '';
      check(text===pending,`empty fixture ${section}: "${text}"`);
    }
    // The state is said in words with its reason, never left empty (CEO 7. 12.).
    check(s.pairs['Pripojenie@Stav pripojenia']==='Stav neznámy',`empty fixture connection "${s.pairs['Pripojenie@Stav pripojenia']}"`);
    check(s.pairs['Dôvod@Stav pripojenia']==='Základ o tomto agentovi neposiela stav pripojenia.',`empty fixture reason "${s.pairs['Dôvod@Stav pripojenia']}"`);
    check(s.pairs['Rozhovory s agentom@Informácie']===pending,`empty fixture threads "${s.pairs['Rozhovory s agentom@Informácie']}"`);
    const numbers=s.values.filter(v=>/\d/.test(v));
    check(!numbers.length && s.values.includes(pending),`empty fixture shows numbers ${JSON.stringify(numbers)}`);
    check(s.scroll[0]<=s.scroll[1] && s.scroll[2]<=s.scroll[3] && s.scroll[4]<=s.scroll[5],`empty fixture horizontal scroll ${s.scroll}`);
    await shot(page,`b2-karta-prazdna-${label}.png`);
    await page.keyboard.press('Escape');
    check(!writes.length,'the card wrote: '+writes.join());
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
// Round 2. The accessibility tree of the open card: aria snapshot for role, name and the close button,
// the Chrome AX tree for aria-modal, which the aria snapshot does not print.
async function axTree(page,label,check,name){
  const snap=await page.locator('.nx-agent-card-layer').ariaSnapshot();
  const first=snap.split('\n')[0].trim();
  check(first.startsWith(`- dialog "${name}"`),`AX: card is "${first}", expected dialog "${name}"`);
  check(/- button "Zavrieť"/.test(snap),`AX: no button "Zavrieť" in ${JSON.stringify(snap.slice(0,400))}`);
  const cdp=await page.context().newCDPSession(page);
  try{
    const {nodes}=await cdp.send('Accessibility.getFullAXTree');
    const dialogs=nodes.filter(n=>!n.ignored && ['dialog','alertdialog'].includes(n.role?.value));
    const prop=(n,p)=>n.properties?.find(x=>x.name===p)?.value?.value;
    check(dialogs.length===1 && dialogs[0].name?.value===name && prop(dialogs[0],'modal')===true,
      `AX tree: dialogs ${JSON.stringify(dialogs.map(d=>[d.role.value,d.name?.value,prop(d,'modal')]))}`);
    const close=nodes.filter(n=>!n.ignored && n.role?.value==='button' && n.name?.value==='Zavrieť' && prop(n,'focusable')===true);
    check(close.length===1,`AX tree: focusable "Zavrieť" found ${close.length}x`);
  }finally{await cdp.detach();}
}
// The left panel toggle (the terminal's element) in the AX tree: role button, name by the state, expanded by the state.
async function gripTree(page,check,collapsed){
  const want=collapsed ? 'Rozbaliť panel' : 'Zbaliť panel';
  const snap=await page.locator('main').ariaSnapshot();
  const line=snap.split('\n').find(l=>/- button "(Zbaliť|Rozbaliť) panel"/.test(l))?.trim();
  check(line===`- button "${want}"${collapsed?'':' [expanded]'}`,`AX grip: "${line}", expected button "${want}" ${collapsed?'not ':''}expanded`);
  const cdp=await page.context().newCDPSession(page);
  try{
    const {nodes}=await cdp.send('Accessibility.getFullAXTree');
    const grip=nodes.filter(n=>!n.ignored && n.role?.value==='button' && /^(Zbaliť|Rozbaliť) panel$/.test(n.name?.value||''));
    const expanded=grip[0]?.properties?.find(x=>x.name==='expanded')?.value?.value;
    check(grip.length===1 && grip[0].name.value===want && expanded===!collapsed,
      `AX tree grip: ${JSON.stringify(grip.map(g=>[g.name.value,g.properties?.find(x=>x.name==='expanded')?.value?.value]))}`);
  }finally{await cdp.detach();}
}
async function runTree(browser,failures){
  const label='1440-ax';
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const {ctx,page,errors}=await open(browser,1440,true);
  try{
    await openCard(page,{agent_id:'claude'});
    await axTree(page,label,check,'Claude');
    await page.keyboard.press('Escape');
    await openCard(page,{agent_id:'neznamy-agent'});
    await axTree(page,label,check,'neznamy-agent');
    await page.keyboard.press('Escape');
    await gripTree(page,check,false);
    await page.locator('#nx-sidebar-toggle').click();await frames(page);
    await gripTree(page,check,true);
    await page.locator('#nx-sidebar-toggle').click();await frames(page);
    await gripTree(page,check,false);
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}

// The card in Arabic: direction rtl, mirrored columns, heading and close button on the mirrored side,
// no overflow, focus order equal to the reading order and kept inside, Escape returns focus.
async function runRtl(browser,width,failures){
  const label=`${width}-rtl`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const {ctx,page,errors,writes}=await open(browser,width,true,{lang:'ar'});
  try{
    await openCard(page,{agent_id:'claude'});
    const m=await page.evaluate(()=>{
      const card=document.querySelector('.nx-agent-card'),r=n=>{const b=n.getBoundingClientRect();return {left:b.left,right:b.right,top:b.top,width:b.width};};
      const cs=getComputedStyle(card),box=n=>{const c=getComputedStyle(n),b=n.getBoundingClientRect();
        return {left:b.left+parseFloat(c.paddingLeft)+parseFloat(c.borderLeftWidth),right:b.right-parseFloat(c.paddingRight)-parseFloat(c.borderRightWidth)};};
      // Round 3: the head (name, "Zavrieť") and the scrolling body each have their own padding.
      const inner=box(card.querySelector('.nx-agent-card-head')),body=box(card.querySelector('.nx-agent-card-body'));
      const name=card.querySelector('h2 span'),line=card.querySelector('dl > div'),close=card.querySelector('.nx-agent-card-close');
      const layer=document.querySelector('.nx-agent-card-layer');
      return {dir:document.documentElement.dir,cardDir:cs.direction,inner,body,name:r(name),dt:r(line.querySelector('dt')),dd:r(line.querySelector('dd')),
        close:r(close),scroll:[card.scrollWidth,card.clientWidth,layer.scrollWidth,layer.clientWidth,document.scrollingElement.scrollWidth,document.scrollingElement.clientWidth],
        rect:[card.getBoundingClientRect().left,card.getBoundingClientRect().right,innerWidth],
        dom:[...card.querySelectorAll('button, a[href], input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter(n=>n.checkVisibility()).map(n=>n.textContent.trim())};
    });
    check(m.dir==='rtl' && m.cardDir==='rtl',`direction ${m.dir}/${m.cardDir}`);
    check(Math.abs(m.name.right-m.inner.right)<=2 && m.name.left>=m.inner.left-1,`name not at the right edge ${JSON.stringify([m.name,m.inner])}`);
    if(width>480)check(m.dt.left>m.dd.right-1 && Math.abs(m.dt.right-m.body.right)<=2,`label column not on the right ${JSON.stringify([m.dt,m.dd,m.body])}`);
    else check(Math.abs(m.dt.right-m.body.right)<=2 && Math.abs(m.dd.right-m.body.right)<=2 && m.dd.top>m.dt.top,`stacked row not aligned right ${JSON.stringify([m.dt,m.dd,m.body])}`);
    check(Math.abs(m.close.left-m.inner.left)<=2,`"Zavrieť" not at the left (end) edge ${JSON.stringify([m.close,m.inner])}`);
    check(m.scroll[0]<=m.scroll[1] && m.scroll[2]<=m.scroll[3] && m.scroll[4]<=m.scroll[5],`horizontal scroll ${m.scroll}`);
    check(m.rect[0]>=-.5 && m.rect[1]<=m.rect[2]+.5,`card outside the window ${m.rect}`);
    // A value keeps its own order in the mirrored card: the digits of "5 h" stay left of the letters.
    const orders=await page.evaluate(()=>[...document.querySelectorAll('.nx-agent-card dd, .nx-agent-card-window > strong')]
      .filter(n=>/^\d[\d.,]* [A-Za-z]+$/.test(n.textContent.trim())).map(n=>{
        const walker=document.createTreeWalker(n,NodeFilter.SHOW_TEXT),t=walker.nextNode(),at=i=>{const r=document.createRange();r.setStart(t,i);r.setEnd(t,i+1);return r.getBoundingClientRect().left;};
        const letter=t.data.search(/[A-Za-z]/);
        return {text:n.textContent.trim(),ok:at(0)<at(letter)};
      }));
    check(orders.length>=1 && orders.every(o=>o.ok),`bidi order of values ${JSON.stringify(orders)}`);
    await shot(page,`b2-karta-rtl-${width}.png`);
    const order=[];
    for(let i=0;i<m.dom.length+1;i++){
      await page.keyboard.press('Tab');
      order.push(await page.evaluate(()=>document.activeElement?.closest('.nx-agent-card') ? document.activeElement.textContent.trim() : null));
    }
    check(JSON.stringify(order)===JSON.stringify([...m.dom,m.dom[0]]),`Tab order ${JSON.stringify(order)}, reading order ${JSON.stringify(m.dom)}`);
    await page.keyboard.press('Escape');
    const c=await closed(page);check(c.gone && c.focus,`Escape: ${JSON.stringify(c)}`);
    check(!writes.length,'the card wrote: '+writes.join());
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}

// Contrast of a text colour against the painted background behind it (WCAG relative luminance).
function contrastProbe(){
  const canvas=document.createElement('canvas');canvas.width=canvas.height=1;
  const g=canvas.getContext('2d',{willReadFrequently:true});
  const rgba=c=>{g.clearRect(0,0,1,1);g.fillStyle='#000';g.fillStyle=c;g.fillRect(0,0,1,1);const d=g.getImageData(0,0,1,1).data;return [d[0],d[1],d[2],d[3]/255];};
  const over=(top,bottom)=>top.slice(0,3).map((v,i)=>v*top[3]+bottom[i]*(1-top[3])).concat(1);
  const background=node=>{
    const layers=[];
    for(let n=node;n;n=n.parentElement){const c=rgba(getComputedStyle(n).backgroundColor);if(c[3]>0)layers.push(c);if(c[3]>=1)break;}
    return layers.reverse().reduce((acc,c)=>over(c,acc),[255,255,255,1]);
  };
  const lum=c=>{const [r,g2,b]=c.slice(0,3).map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4;});return .2126*r+.7152*g2+.0722*b;};
  const out=[];
  // Every element that itself paints a text node, not only chosen tags (R7 84026235, B13).
  const painters=new Set();
  const walker=document.createTreeWalker(document.querySelector('.nx-agent-card'),NodeFilter.SHOW_TEXT);
  for(let node=walker.nextNode();node;node=walker.nextNode())if(node.data.trim())painters.add(node.parentElement);
  for(const n of painters){
    if(!n.checkVisibility() || n.closest('[aria-hidden="true"]'))continue;
    const bg=background(n),fg=over(rgba(getComputedStyle(n).color),bg);
    const a=lum(fg),b=lum(bg),ratio=(Math.max(a,b)+.05)/(Math.min(a,b)+.05);
    out.push({text:n.textContent.trim().slice(0,30),tag:n.tagName,ratio,shown:Math.round(ratio*100)/100,fg:getComputedStyle(n).color,bg:getComputedStyle(n).backgroundColor});
  }
  return out;
}
async function runTheme(browser,theme,failures){
  const label=`1440-${theme}`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const {ctx,page,errors}=await open(browser,1440,true,{theme});
  try{
    for(const id of ['claude','neznamy-agent']){
      await openCard(page,{agent_id:id});
      const texts=await page.evaluate(contrastProbe);
      const low=texts.filter(t=>t.ratio<4.5);
      check(texts.length>=10 && !low.length,`${id}: ${texts.length} texts, below 4.5:1 ${JSON.stringify(low.slice(0,4))}`);
      if(id==='claude'){await shot(page,`b2-karta-${theme}.png`);console.log(`${label} min contrast ${Math.min(...texts.map(t=>t.shown))} over ${texts.length} texts`);}
      await page.keyboard.press('Escape');
    }
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}

// Links to the card from other screens, by mouse and by keyboard, and the way into the manager settings.
// collide (R7 R6c1): a regular agent whose id equals the provider key; every manager link must still open the
// L0+ manager "Claude", never that agent.
const intruder={id:'claude',name:'Kolízny pracovník',provider:'claude',role:null,device:'Cudzí uzol',state:'offline',reason:'offline',eligible:false,limits:[]};
async function runLinks(browser,width,failures,collide=false){
  const label=`${width}-links${collide?'-collision':''}`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const {ctx,page,errors,writes}=await open(browser,width,true,collide?{mutate:d=>{d['/agent-readiness'].agents.push(intruder);}}:{});
  const narrow=width<900;
  const box=async b=>{if(narrow){await page.locator(`.nx-box-switch button[data-nx-box=${b}]`).click();await frames(page);}};
  const through=async(what,locator)=>{
    await locator.waitFor({timeout:5000});
    const text=(await locator.textContent()).trim();
    check(text==='Claude',`${what}: control text "${text}"`);
    await locator.click();await ready(page);
    let s=await cardState(page);check(s.open && s.name==='Claude' && s.label==='Claude' && s.role==='Manažér L0+',`${what} click: ${JSON.stringify([s.open,s.name,s.role])}`);
    await page.getByRole('button',{name:'Zavrieť',exact:true}).click();
    await page.mouse.move(2,height-2); // off the header: its theme list opens on hover
    let back=await locator.evaluate(n=>!document.querySelector('.nx-agent-card') && document.activeElement===n);
    check(back,`${what} click: focus did not return after "Zavrieť"`);
    for(const key of ['Enter',' ']){
      await locator.focus();await page.keyboard.press(key);await ready(page);
      s=await cardState(page);check(s.open && s.name==='Claude' && s.headingFocused,`${what} key "${key}": ${JSON.stringify([s.open,s.name,s.headingFocused])}`);
      await page.keyboard.press('Escape');
      back=await locator.evaluate(n=>!document.querySelector('.nx-agent-card') && document.activeElement===n);
      check(back,`${what} key "${key}": focus did not return after Escape`);
    }
  };
  try{
    // 1. The manager's name at its answer in the first conversation.
    await box('chat');
    await through('first chat answer',page.locator('.first-conversation .first-entry-meta button.nx-agent-card-open').first());
    const rest=await page.locator('.first-conversation .first-entry-meta strong:has(> button.nx-agent-card-open)').first().textContent();
    check(/^Claude · /.test(rest.trim()),`first chat: the rest of the author line "${rest}"`);
    await shot(page,`b2-preklik-chat-${width}.png`);
    // 1b. The manager's name among the recipients of the composer (R7 R6c1 round 2, finding 2).
    await through('composer recipient',page.locator('form.nx-composer .nx-manager-chip[data-provider="claude"] .nx-manager-name'));
    // 2. "Karty manažérov" in Správa manažérov L0+.
    await box('context');
    const settings=page.locator('details.manager-settings');
    await settings.waitFor({timeout:5000});
    if(!await settings.evaluate(d=>d.open))await settings.locator(':scope > summary').click();
    const line=page.locator('details.manager-settings .nx-manager-cards');
    check((await line.locator('span').first().textContent()).trim()==='Karty manažérov','no "Karty manažérov" line');
    await through('Karty manažérov',line.locator('button.nx-agent-card-open').first());
    await shot(page,`b2-preklik-karty-${width}.png`);
    // 3. "Otvoriť nastavenie manažéra" from the Agenti agenda: the first conversation with the managed account chosen.
    for(const how of ['click','Enter']){
      await page.evaluate(()=>{location.hash='#/nexus/organizacia/agenti';});
      await box('context');
      const name=page.locator('.nx-agent-readiness button.nx-agent-card-open').first();
      await name.waitFor({timeout:5000});await name.click();await ready(page);
      const open=page.getByRole('button',{name:'Otvoriť nastavenie manažéra',exact:true});
      if(how==='click')await open.click();else{await open.focus();await page.keyboard.press('Enter');}
      await page.waitForFunction(()=>document.querySelector('details.manager-settings[open]'),null,{timeout:6000}).catch(()=>{});
      const s=await page.evaluate(()=>{const d=document.querySelector('details.manager-settings');
        return {card:!!document.querySelector('.nx-agent-card'),hash:location.hash,open:!!d?.open,
          account:d?.querySelector('[name=manager_account]')?.value,summary:document.activeElement===d?.querySelector('[name=manager_account]'),
          title:d?.querySelector(':scope > summary')?.textContent.trim(),status:document.querySelector('#status, .status')?.textContent.trim()||''};});
      check(!s.card && /^#\/nexus\/rozhovory\/37$/.test(s.hash) && s.open && s.account==='claude' && s.summary && s.title==='Správa manažérov L0+',
        `Otvoriť nastavenie manažéra (${how}): ${JSON.stringify(s)}`);
      if(how==='click')await shot(page,`b2-preklik-nastavenie-${width}.png`);
    }
    check(!writes.length,'wrote: '+writes.join());
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
// Round 3. The whole window: a margin of at most 16 px from 900 px, none at 375 px; from 900 px the body
// is in columns and the usual content (a manager with a limit and a subscription) fits 1440 x 800
// without scrolling; with more content only the body scrolls and the head with "Zavrieť" stays visible.
const surface=page=>page.evaluate(()=>{
  const card=document.querySelector('.nx-agent-card'),head=card.querySelector('.nx-agent-card-head'),body=card.querySelector('.nx-agent-card-body');
  const close=card.querySelector('.nx-agent-card-close'),r=card.getBoundingClientRect(),c=close.getBoundingClientRect();
  const hit=document.elementFromPoint(c.left+c.width/2,c.top+c.height/2);
  return {rect:[r.left,r.top,r.right,r.bottom],win:[innerWidth,innerHeight],body:[body.scrollHeight,body.clientHeight,body.scrollWidth,body.clientWidth],
    card:[card.scrollHeight,card.clientHeight],head:head.getBoundingClientRect().top,closeVisible:hit===close || close.contains(hit),
    columns:new Set([...body.children].map(n=>Math.round(n.getBoundingClientRect().left))).size,
    page:[document.scrollingElement.scrollWidth,document.scrollingElement.clientWidth]};
});
async function runSurface(browser,width,failures){
  const tall=width>=900 ? 800 : height;
  const label=`${width}x${tall}-surface`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  let {ctx,page,errors}=await open(browser,width,true,{tall});
  try{
    await openCard(page,{agent_id:'claude',provider:'claude',thread:37});
    const m=await surface(page);
    const [w,h]=m.win;
    if(width>=900)check(m.rect[0]>=0 && m.rect[0]<=16.5 && m.rect[1]<=16.5 && w-m.rect[2]<=16.5 && h-m.rect[3]<=16.5,`margin over 16 px ${JSON.stringify(m)}`);
    else check(m.rect.every((v,i)=>Math.abs(v-[0,0,w,h][i])<=.5),`not the whole screen ${JSON.stringify(m)}`);
    if(width>=900){
      check(m.columns>=3,`body not in columns: ${m.columns}`);
      check(m.body[0]<=m.body[1],`the usual content scrolls at ${w}x${h}: ${m.body}`);
    }
    check(m.card[0]<=m.card[1] && m.body[2]<=m.body[3] && m.page[0]<=m.page[1],`the card itself scrolls or overflows ${JSON.stringify(m)}`);
    check(m.closeVisible,'"Zavrieť" is not visible');
    await shot(page,`b3-plocha-${width}.png`);
    await page.keyboard.press('Escape');
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // Long content: twelve limits. Only the body scrolls; the head and "Zavrieť" stay where they are.
  ({ctx,page,errors}=await open(browser,width,true,{tall,mutate:data=>{
    data['/agent-readiness'].agents[0].limits=Array.from({length:12},(_,i)=>({...limit,window:'okno-'+(i+1)}));}}));
  try{
    await openCard(page,{agent_id:'claude'});
    const before=await surface(page);
    check(before.body[0]>before.body[1],`long content does not scroll the body ${before.body}`);
    // The owner scrolls with the wheel over the body until it stops; the last limit must come into view (B13).
    const bodyBox=await page.locator('.nx-agent-card-body').boundingBox();
    await page.mouse.move(bodyBox.x+bodyBox.width/2,bodyBox.y+bodyBox.height/2);
    let last=-1;
    for(let i=0;i<40;i++){
      await page.mouse.wheel(0,400);await frames(page);
      const top=await page.evaluate(()=>document.querySelector('.nx-agent-card-body').scrollTop);
      if(top===last)break;last=top;
    }
    const reach=await page.evaluate(()=>{
      const b=document.querySelector('.nx-agent-card-body'),box=b.getBoundingClientRect();
      const item=[...b.querySelectorAll('*')].filter(n=>n.childElementCount===0 && n.textContent.trim()==='okno-12').pop();
      const r=item?.getBoundingClientRect();
      return {top:b.scrollTop,found:!!item,inside:!!r && r.top>=box.top-.5 && r.bottom<=box.bottom+.5};});
    check(reach.top>0 && reach.found && reach.inside,`the wheel did not bring the last limit into view ${JSON.stringify(reach)}`);
    const after=await surface(page);
    check(after.head===before.head && after.closeVisible && after.card[0]<=after.card[1],`head moved or hidden after scrolling ${JSON.stringify([before.head,after.head,after.closeVisible])}`);
    await shot(page,`b3-plocha-dlha-${width}.png`);
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}

// Round 3. Editing in the card and the way back to the composer. The fixture has two L0+ slots and a
// saved roster of one manager; Codex can be added to the roster with the setup flow's own attempt.
const codex={...slot,provider_key:'codex',display_name:'Codex',selector_label:'Codex'};
const saved={revision:3,manager_draft:null,managers_target:1,manager_providers:['claude'],nodes_target:1,path:'migration',verified_nodes:1,
  ready_providers:['claude'],provider_states:{claude:'ready',codex:'ready'}};
const draftText='Rozpísaná správa pre A1 a A2, ešte neodoslaná.';
const editRecipients=[
  {provider_key:'claude',display_name:'Claude'},
  {provider_key:'codex',display_name:'Codex'},
  {provider_key:'grok',display_name:'Grok'},
  {provider_key:'neznamy-agent',display_name:'Neznámy'}
];
function editFixture(data){
  data['/state'].l0_providers=[slot,codex];
  data['/setup']=structuredClone(saved);
  const second=data['/state'].item.find(item=>item.id===38);
  second.recipients=editRecipients.map(person=>({...person}));
}
// The draft is written in the conversation composer the console renders for chat 38.
async function armComposer(page,width){
  if(width<900){
    const chat=page.locator('.nx-box-switch button[data-nx-box=chat]');
    if(await chat.count() && (await chat.getAttribute('aria-pressed'))!=='true')await chat.click();
    await frames(page);
  }
  await page.evaluate(()=>{location.hash='#/nexus/rozhovory/38';});
  await page.waitForFunction(()=>location.hash.endsWith('/38') && document.querySelector('form.nx-composer textarea[name=body]'),null,{timeout:8000});
  await page.waitForFunction(()=>{
    const boxes=[...document.querySelectorAll('form.nx-composer .nx-manager-chip input[type=checkbox]')];
    return boxes.length===4 && boxes.every(box=>box.checked && !box.disabled);
  },null,{timeout:8000});
  await page.locator('form.nx-composer .nx-manager-chip[data-provider="grok"] input[type=checkbox]').click();
  await page.waitForFunction(()=>{
    const box=document.querySelector('form.nx-composer .nx-manager-chip[data-provider="grok"] input[type=checkbox]');
    return !!box && !box.checked && !box.disabled;
  },null,{timeout:3000});
  await page.evaluate(text=>{
    const area=document.querySelector('form.nx-composer textarea[name=body]');
    area.value=text;
    area.dispatchEvent(new Event('input',{bubbles:true}));
    area.focus();
    area.setSelectionRange(5,9);
    window.__composer={area,ticks:[...document.querySelectorAll('form.nx-composer .nx-manager-chip input[type=checkbox]')]};
    window.__h1=document.querySelector('#content h1');
    window.__hash=location.hash;
  },draftText);
}
async function markOpener(page,key){
  await page.evaluate(key=>{window.__opener=document.querySelector(`.nx-manager-chip[data-provider="${key}"] .nx-manager-name`);},key);
  return page.evaluate(()=>!!(window.__opener && window.__opener.isConnected && window.__opener.classList.contains('nx-manager-name')));
}
const cardShown=page=>page.evaluate(()=>{
  const card=document.querySelector('.nx-agent-card');
  if(!card)return {open:false};
  const r=card.getBoundingClientRect();
  return {open:true,visible:typeof card.checkVisibility==='function' && card.checkVisibility() && r.width>8 && r.height>8,
    w:Math.round(r.width),h:Math.round(r.height)};
});
const readSetup=page=>page.evaluate(async()=>(await fetch('/setup')).json());
const composerSame=(page,text)=>page.evaluate(t=>{
  const area=document.querySelector('form.nx-composer textarea[name=body]');
  const ticks=[...document.querySelectorAll('form.nx-composer .nx-manager-chip input[type=checkbox]')];
  const saved=window.__composer || {ticks:[]};
  const on=Object.fromEntries(ticks.map(n=>[n.value,n.checked]));
  return {node:!!area && area===saved.area && area.isConnected,text:area?.value===t,
    ticks:ticks.length===4 && ticks.every((n,i)=>n===saved.ticks[i]) &&
      on.claude===true && on.codex===true && on.grok===false && on['neznamy-agent']===true,
    selection:[area?.selectionStart ?? null,area?.selectionEnd ?? null],
    selectionOk:area?.selectionStart===5 && area?.selectionEnd===9};
},text);
function attemptShape(body){
  const expected={expected_revision:3,step:'managers',value:2,manager_providers:['claude','codex']};
  const bad=[];
  for(const [key,value] of Object.entries(expected))
    if(JSON.stringify(body?.[key])!==JSON.stringify(value))bad.push(`${key}=${JSON.stringify(body?.[key])}`);
  if(typeof body?.request_id!=='string' || body.request_id.length<16)bad.push('request_id');
  if(Object.keys(body||{}).sort().join()!=='expected_revision,manager_providers,request_id,step,value')bad.push('fields');
  return bad;
}
const settingsOf=page=>page.evaluate(()=>{
  const out={};
  for(const li of document.querySelectorAll('.nx-agent-card-settings li'))out[li.querySelector('strong').textContent.trim()]={
    value:li.querySelector('.nx-agent-card-value')?.textContent.trim() ?? null,way:li.querySelector('.nx-agent-card-way').textContent.trim(),
    box:li.querySelector('input[type=checkbox]') ? li.querySelector('input[type=checkbox]').checked : null};
  const save=document.querySelector('.nx-agent-card-save'),notice=document.querySelector('.nx-agent-card-notice');
  return {rows:out,save:save ? !save.disabled : null,notice:notice?.textContent.trim() || '',alert:notice?.getAttribute('role'),open:!!document.querySelector('.nx-agent-card')};
});
async function runEdit(browser,width,failures){
  const label=`${width}-edit`;
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  const posts=[];
  const store={writes:0,id:null,result:null};
  // The first POST commits (revision +1, later GET /setup returns it) and only then the answer is dropped.
  // The same request_id is answered from that commit and is not written again.
  const post=async(r,u,state)=>{
    let body=null;try{body=r.request().postDataJSON();}catch{}
    posts.push({path:u.pathname,body});
    if(u.pathname!=='/setup')return r.fulfill({status:404,json:{}});
    const id=typeof body?.request_id==='string'?body.request_id:'';
    if(store.result && id && id===store.id)return r.fulfill({json:store.result});
    const next=structuredClone(state['/setup']);
    next.revision+=1;next.managers_target=2;next.manager_providers=['claude','codex'];
    state['/setup']=next;store.writes+=1;store.id=id;store.result=next;
    return r.abort('connectionreset');
  };
  const {ctx,page,errors}=await open(browser,width,true,{post,mutate:editFixture});
  try{
    await armComposer(page,width);
    const name=page.locator('form.nx-composer .nx-manager-chip[data-provider="codex"] .nx-manager-name');
    // 1. Open by mouse from the real recipient button, close with Escape: focus, editor, text, selection, ticks.
    check(await markOpener(page,'codex'),'Codex recipient button was not rendered');
    await name.click();await ready(page);
    let shown=await cardShown(page);
    check(shown.open && shown.visible,`card not shown from the recipient button ${JSON.stringify(shown)}`);
    let s=await cardState(page);
    check(s.open && s.name==='Codex' && s.h1Same && s.hashSame,`open from Adresát: ${JSON.stringify([s.open,s.name,s.h1Same,s.hash])}`);
    let e=await settingsOf(page);
    const want={'Poskytovateľ':['codex','V nastavení manažéra'],'Model':[pending,'V nastavení manažéra, novým pripojením účtu'],
      'Zostava manažérov L0+':['Mimo zostavy','Priamo v karte'],'Stav':[null,'Úprava sa pripravuje'],'Limity':[null,'Úprava sa pripravuje']};
    for(const [k,[v,way]] of Object.entries(want))check(e.rows[k]?.value===v && e.rows[k]?.way===way,`setting ${k}: ${JSON.stringify(e.rows[k])}, expected ${JSON.stringify([v,way])}`);
    check(e.rows['Zostava manažérov L0+']?.box===false && e.save===false,`before a choice: box ${e.rows['Zostava manažérov L0+']?.box}, save enabled ${e.save}`);
    const fields=await page.evaluate(()=>[...document.querySelectorAll('.nx-agent-card input, .nx-agent-card select, .nx-agent-card textarea')].map(n=>n.name));
    check(JSON.stringify(fields)==='["nx_agent_card_roster"]',`fields in the card ${JSON.stringify(fields)}`);
    await page.keyboard.press('Escape');
    let c=await closed(page);check(c.gone && c.focus,`Adresát Escape: ${JSON.stringify(c)}`);
    let k=await composerSame(page,draftText);check(k.node && k.text && k.ticks && k.selectionOk,`composer after Escape ${JSON.stringify(k)}`);
    // 2. Open by keyboard. Nothing leaves before saving. The first answer is dropped after the server
    // has committed; the retry repeats request_id and does not write a second time.
    check(await markOpener(page,'codex'),'Codex recipient button was gone before the keyboard open');
    await name.focus();await page.keyboard.press('Enter');await ready(page);
    shown=await cardShown(page);check(shown.open && shown.visible,`card not shown from the keyboard ${JSON.stringify(shown)}`);
    await page.getByRole('checkbox',{name:'Zaradiť do zostavy manažérov'}).check();
    await page.waitForTimeout(300);
    check(!posts.length,`a request left before saving: ${JSON.stringify(posts)}`);
    await page.getByRole('button',{name:'Uložiť zmeny',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('.nx-agent-card-notice')?.getAttribute('role')==='alert',null,{timeout:5000}).catch(()=>{});
    e=await settingsOf(page);
    check(e.open && e.alert==='alert' && /nepodarilo uložiť/.test(e.notice) && e.rows['Zostava manažérov L0+']?.box===true && e.save===true,
      `lost answer: the error is not in the card or the choice is gone ${JSON.stringify(e)}`);
    const held=await readSetup(page);
    check(posts.length===1 && store.writes===1 && held.revision===4 && JSON.stringify(held.manager_providers)===JSON.stringify(['claude','codex']),
      `lost answer was not committed before the drop: writes ${store.writes} posts ${posts.length} setup ${JSON.stringify({revision:held.revision,manager_providers:held.manager_providers})}`);
    check(!attemptShape(posts[0]?.body).length,`lost request ${attemptShape(posts[0]?.body).join(', ')}`);
    await page.getByRole('button',{name:'Otvoriť rozhovor',exact:true}).click();
    e=await settingsOf(page);
    check(e.open && /rozpísanú správu/.test(e.notice),`Otvoriť rozhovor with a draft: ${JSON.stringify(e)}`);
    await page.getByRole('button',{name:'Uložiť zmeny',exact:true}).click();
    await page.waitForFunction(()=>/Uložené/.test(document.querySelector('.nx-agent-card-notice')?.textContent || ''),null,{timeout:5000}).catch(()=>{});
    check(posts.length===2 && posts.every(p=>p.path==='/setup'),`requests ${JSON.stringify(posts.map(p=>p.path))}`);
    check(!attemptShape(posts[1]?.body).length,`retry request ${attemptShape(posts[1]?.body).join(', ')}`);
    check(posts[0]?.body?.request_id===posts[1]?.body?.request_id,`request_id not repeated after a lost answer: ${JSON.stringify(posts.map(p=>p.body?.request_id))}`);
    check(store.writes===1,`retry wrote the change again (${store.writes})`);
    e=await settingsOf(page);
    check(/Uložené/.test(e.notice) && e.rows['Zostava manažérov L0+']?.value==='V zostave' && e.save===null,`after saving ${JSON.stringify(e)}`);
    await shot(page,`b3-ulozene-${width}.png`);
    await page.getByRole('button',{name:'Zavrieť',exact:true}).click();
    c=await closed(page);check(c.gone && c.focus,`after saving, Zavrieť: ${JSON.stringify(c)}`);
    k=await composerSame(page,draftText);check(k.node && k.text && k.ticks && k.selectionOk,`composer after save and Zavrieť ${JSON.stringify(k)}`);
    // 3. No write path: a manager already in the roster, and an agent the roster does not list.
    const before=posts.length;
    for(const [id,ways] of [['claude',{'Poskytovateľ':'V nastavení manažéra','Zostava manažérov L0+':'V nastavení manažéra','Stav':'Úprava sa pripravuje','Limity':'Úprava sa pripravuje'}],
      ['neznamy-agent',{'Poskytovateľ':'Úprava sa pripravuje','Model':'Úprava sa pripravuje','Stav':'Úprava sa pripravuje','Limity':'Úprava sa pripravuje'}]]){
      check(await markOpener(page,id),`${id} recipient button was not rendered`);
      await page.locator(`form.nx-composer .nx-manager-chip[data-provider="${id}"] .nx-manager-name`).click();await ready(page);
      shown=await cardShown(page);check(shown.open && shown.visible,`${id} card not shown ${JSON.stringify(shown)}`);
      e=await settingsOf(page);
      for(const [row,way] of Object.entries(ways))check(e.rows[row]?.way===way,`${id} ${row}: ${JSON.stringify(e.rows[row])}`);
      const inputs=await page.locator('.nx-agent-card input, .nx-agent-card select, .nx-agent-card textarea').count();
      check(e.save===null && !inputs,`${id}: an editable field without a write path (save ${e.save}, fields ${inputs})`);
      await page.keyboard.press('Escape');
      c=await closed(page);check(c.gone && c.focus,`${id} Escape: ${JSON.stringify(c)}`);
    }
    check(posts.length===before,`requests for items without a write path: ${JSON.stringify(posts.slice(before))}`);
    k=await composerSame(page,draftText);check(k.node && k.text && k.ticks && k.selectionOk,`composer at the end ${JSON.stringify(k)}`);
    s=await cardState(page);check(s.h1Same && s.hashSame,`content or address changed (${s.hash})`);
    await noteSecurity(page,errors);
    check(!errors.length,'page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // A 500 is a separate visit: the fixture starts again at revision 3 and the failed write does not change it.
  const failPosts=[];
  const failPost=async(r,u)=>{
    let body=null;try{body=r.request().postDataJSON();}catch{}
    failPosts.push({path:u.pathname,body});
    if(u.pathname==='/setup')return r.fulfill({status:500,json:{error:'synthetic'}});
    return r.fulfill({status:404,json:{}});
  };
  const failed=await open(browser,width,true,{post:failPost,mutate:editFixture});
  try{
    await armComposer(failed.page,width);
    check(await markOpener(failed.page,'codex'),'Codex recipient button was not rendered for the server error');
    await failed.page.locator('form.nx-composer .nx-manager-chip[data-provider="codex"] .nx-manager-name').click();
    await ready(failed.page);
    const failShown=await cardShown(failed.page);check(failShown.open && failShown.visible,`server error card not shown ${JSON.stringify(failShown)}`);
    await failed.page.getByRole('checkbox',{name:'Zaradiť do zostavy manažérov'}).check();
    await failed.page.getByRole('button',{name:'Uložiť zmeny',exact:true}).click();
    await failed.page.waitForFunction(()=>document.querySelector('.nx-agent-card-notice')?.getAttribute('role')==='alert',null,{timeout:5000}).catch(()=>{});
    const failSettings=await settingsOf(failed.page);
    const still=await readSetup(failed.page);
    check(failPosts.length===1 && failPosts[0].path==='/setup' && !attemptShape(failPosts[0].body).length && failSettings.open &&
      /nepodarilo uložiť/.test(failSettings.notice) && failSettings.rows['Zostava manažérov L0+']?.box===true && failSettings.save===true,
      `server error: ${JSON.stringify({posts:failPosts.length,shape:attemptShape(failPosts[0]?.body),e:failSettings})}`);
    check(still.revision===3 && JSON.stringify(still.manager_providers)===JSON.stringify(['claude']),
      `server error changed the saved setup ${JSON.stringify({revision:still.revision,manager_providers:still.manager_providers})}`);
    await shot(failed.page,`b3-chyba-${width}.png`);
    await failed.page.keyboard.press('Escape');
    const failClosed=await closed(failed.page);check(failClosed.gone && failClosed.focus,`after the server error, Escape: ${JSON.stringify(failClosed)}`);
    const failComposer=await composerSame(failed.page,draftText);
    check(failComposer.node && failComposer.text && failComposer.ticks && failComposer.selectionOk,`composer after the server error ${JSON.stringify(failComposer)}`);
    await noteSecurity(failed.page,failed.errors);
    check(!failed.errors.length,'page errors: '+failed.errors.join(' | '));
  }finally{await failed.ctx.close();}
  return label;
}

// R7 round 1 on the card: A1 one manager record, A3 settings of exactly that manager and only on its route,
// A4 a native modal dialog (inert page, no checkVisibility needed, focus kept when data arrives, focus back
// to the view when the opener is gone), A5 the setup flow gets the saved roster, A6 plans and payment.
async function runFindings(browser,failures){
  const label='r7';
  const check=(ok,what)=>{if(!ok)failures.push(`${label}: ${what}`);};
  let {ctx,page,errors}=await open(browser,1440,true);
  try{
    await openCard(page,{agent_id:'agent-claude-1',provider:'claude'});
    let s=await cardState(page);
    check(s.role==='Manažér L0+' && s.pairs['Zariadenie@Informácie']==='Syntetický uzol',`A1 record id of the manager: ${JSON.stringify([s.role,s.pairs['Zariadenie@Informácie']])}`);
    await page.keyboard.press('Escape');await frames(page);
    await openCard(page,{agent_id:'agent-claude-2',provider:'claude'});
    s=await cardState(page);
    check(s.role!=='Manažér L0+' && s.pairs['Zariadenie@Informácie']==='Iný uzol',`A1 another agent of the provider: ${JSON.stringify([s.role,s.pairs['Zariadenie@Informácie']])}`);
    await page.keyboard.press('Escape');await frames(page);
    await openCard(page,{agent_id:'claude'});
    s=await cardState(page);
    check(s.pairs['Zariadenie@Informácie']==='Syntetický uzol',`A1 provider key: ${s.pairs['Zariadenie@Informácie']}`);
    const inert=await page.evaluate(()=>{document.querySelector('#nx-search-trigger').focus();return document.querySelector('.nx-agent-card-layer').contains(document.activeElement);});
    check(inert,'A4 the page under the card took focus');
    await page.evaluate(()=>window.__opener.remove());
    await page.keyboard.press('Escape');await frames(page);
    check(await page.evaluate(()=>document.activeElement===document.querySelector('#content h1')),'A4 focus not on the view heading after the opener was removed');
    await noteSecurity(page,errors);
    check(!errors.length,'A1/A4 page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // A4: a browser without checkVisibility; the readiness answer arrives after the user moved to "Zavrieť".
  ({ctx,page,errors}=await open(browser,1440,true,{init:()=>{delete Element.prototype.checkVisibility;},delay:{'/agent-readiness':1500}}));
  try{
    await page.evaluate(()=>{document.querySelector('#nx-search-trigger').focus();
      document.dispatchEvent(new CustomEvent('nexus-agent-card-open',{detail:{agent_id:'claude'}}));});
    await page.waitForSelector('.nx-agent-card .nx-agent-card-close');
    await page.locator('.nx-agent-card .nx-agent-card-close').focus();
    await page.waitForFunction(()=>document.querySelector('.nx-agent-card:not([aria-busy])'),null,{timeout:8000});
    await frames(page);
    check(await page.evaluate(()=>document.activeElement?.classList.contains('nx-agent-card-close')),'A4 focus left "Zavrieť" when the data arrived');
    for(let i=0;i<25;i++)await page.keyboard.press('Tab');
    for(let i=0;i<25;i++)await page.keyboard.press('Shift+Tab');
    check(await page.evaluate(()=>document.querySelector('.nx-agent-card-layer').contains(document.activeElement)),'A4 without checkVisibility Tab left the card');
    await noteSecurity(page,errors);
    check(!errors.length,'A4 without checkVisibility: page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // A6: a plan named for another agent stays off this card; the payment comes from its own value.
  ({ctx,page,errors}=await open(browser,1440,true,{mutate:data=>{
    data['/subscription-calendar'].plans=[{...plan,payment_status:'overdue'},{...plan,id:6,plan:'Plán iného agenta',agents:[{key:'codex',name:'Codex'}]}];}}));
  try{
    await openCard(page,{agent_id:'claude'});
    const plans=await page.evaluate(()=>[...document.querySelectorAll('.nx-agent-card-plan')].map(n=>n.textContent));
    check(plans.length===1 && !plans[0].includes('Plán iného agenta'),`A6 plans on the card: ${JSON.stringify(plans)}`);
    const s=await cardState(page);
    check(s.pairs['Platba@Predplatné']==='Po splatnosti' && s.pairs['Termín splatnosti@Predplatné']==='Ešte neuplynul',
      `A6 payment and due term: ${JSON.stringify([s.pairs['Platba@Predplatné'],s.pairs['Termín splatnosti@Predplatné']])}`);
    await noteSecurity(page,errors);
    check(!errors.length,'A6 page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // A3: a manager outside the roster: no success is claimed and the settings of another manager do not take focus.
  const qwen={...slot,provider_key:'qwen',display_name:'Qwen',selector_label:'Qwen'};
  ({ctx,page,errors}=await open(browser,1440,true,{mutate:data=>{data['/state'].l0_providers=[slot,qwen];}}));
  try{
    await openCard(page,{agent_id:'qwen',provider:'qwen'});
    await page.getByRole('button',{name:'Otvoriť nastavenie manažéra'}).click();
    await page.waitForTimeout(5600);
    const r=await page.evaluate(()=>{const c=document.querySelector('details.manager-settings [name=manager_account]');
      return {focused:document.activeElement===c,value:c?.value,status:document.querySelector('#status, .status')?.textContent.trim()||''};});
    check(!r.focused && /nepodarilo otvoriť/.test(r.status),`A3 manager outside the roster: ${JSON.stringify(r)}`);
    await noteSecurity(page,errors);
    check(!errors.length,'A3 page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // A3: leaving the route while the settings load ends the wait; nothing is said or opened in the next view.
  ({ctx,page,errors}=await open(browser,1440,true,{delay:{'/setup':2500}}));
  try{
    await page.evaluate(()=>{location.hash='#/nexus/rozhovory/38';});
    await page.waitForFunction(()=>location.hash.endsWith('/38') && document.querySelector('#content h1'),null,{timeout:8000});
    await frames(page);
    await openCard(page,{agent_id:'claude'});
    await page.getByRole('button',{name:'Otvoriť nastavenie manažéra'}).click();
    await page.waitForFunction(()=>location.hash.endsWith('/37'),null,{timeout:5000});
    await page.evaluate(()=>{location.hash='#/nexus/rozhovory/38';});
    await page.waitForTimeout(6000);
    const r=await page.evaluate(()=>({hash:location.hash,status:document.querySelector('#status, .status')?.textContent.trim()||'',
      settings:!!document.querySelector('details.manager-settings[open]')}));
    check(r.hash.endsWith('/38') && !/nepodarilo otvoriť/.test(r.status) && !r.settings,`A3 after leaving the route: ${JSON.stringify(r)}`);
    await noteSecurity(page,errors);
    check(!errors.length,'A3 route page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  // A5: a roster saved in the card reaches the open setup flow (new manager listed, new revision used).
  const post=async(r)=>r.fulfill({json:{...saved,revision:4,managers_target:2,manager_providers:['claude','codex']}});
  ({ctx,page,errors}=await open(browser,1440,true,{post,mutate:data=>{data['/state'].l0_providers=[slot,codex];data['/setup']=structuredClone(saved);}}));
  try{
    await openCard(page,{agent_id:'codex',provider:'codex'});
    await page.getByRole('checkbox',{name:'Zaradiť do zostavy manažérov'}).check();
    await page.getByRole('button',{name:'Uložiť zmeny',exact:true}).click();
    await page.waitForFunction(()=>/Uložené/.test(document.querySelector('.nx-agent-card-notice')?.textContent || ''),null,{timeout:5000});
    await page.keyboard.press('Escape');await frames(page);
    const options=await page.evaluate(()=>[...document.querySelectorAll('details.manager-settings [name=manager_account] option')].map(o=>o.value));
    check(options.includes('codex') && options.includes('claude'),`A5 the setup flow still shows the old roster: ${JSON.stringify(options)}`);
    await noteSecurity(page,errors);
    check(!errors.length,'A5 page errors: '+errors.join(' | '));
  }finally{await ctx.close();}
  return label;
}
// Every fixed Slovak text of the card is in every console catalogue, and a sentence with a value is translated as one
// template of console-locale.js, never in pieces (R7 84026235, A10 and B14).
async function catalogueCoverage(failures){
  const card=await fs.readFile(path.join(assets,'agent-card.js'),'utf8');
  const locale=await fs.readFile(path.join(assets,'console-locale.js'),'utf8');
  const sources=[...locale.matchAll(/^\s*\[\/.*?\/,\s*\n?\s*'([^']+)'/gms)].map(m=>m[1]);
  // Pieces of the three sentences that agent-card.js joins with a value; each whole sentence is a template.
  const pieces=new Set(['Uložené. Model je teraz ','Potvrdený model: ','. Účinný model: ','. Potvrď ho overením účtu v sprievodcovi alebo vyber model tu.','a ďalšie (']);
  const texts=new Set();
  for(const m of card.matchAll(/'([^'\\\n]*[áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ][^'\\\n]*)'/g))if(!pieces.has(m[1]))texts.add(m[1]);
  for(const piece of pieces)if(!card.includes("'"+piece+"'"))failures.push('agent-card.js no longer has the piece '+JSON.stringify(piece)+'; update the template list');
  const wanted=[...texts,...sources.filter(s=>/a ďalšie|Model je teraz|Potvrdený model/.test(s))];
  const names=(await fs.readdir(assets)).filter(n=>/^console-[a-z]{2}\.json$/.test(n)).sort();
  for(const name of names){
    const catalogue=JSON.parse(await fs.readFile(path.join(assets,name),'utf8'));
    const absent=wanted.filter(k=>typeof catalogue[k]!=='string');
    const holes=wanted.filter(k=>typeof catalogue[k]==='string').filter(k=>(k.match(/\{\w+\}/g)||[]).some(p=>catalogue[k].split(p).length!==2));
    if(absent.length)failures.push(`${name}: agent card texts missing ${JSON.stringify(absent.slice(0,8))}${absent.length>8?' and '+(absent.length-8)+' more':''}`);
    if(holes.length)failures.push(`${name}: a template lost its value ${JSON.stringify(holes)}`);
  }
  return `catalogue coverage: ${wanted.length} card texts in ${names.length} catalogues`;
}
(async()=>{
  if(shots)await fs.mkdir(shots,{recursive:true});
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  console.log(await catalogueCoverage(failures));const runs=[[1440],[375],[375,{forced:true}]];
  const extra=[()=>runSurface(browser,1440,failures),()=>runSurface(browser,375,failures),()=>runEdit(browser,1440,failures),()=>runEdit(browser,375,failures),
    ()=>runRtl(browser,1440,failures),()=>runRtl(browser,375,failures),()=>runTree(browser,failures),
    ()=>runFindings(browser,failures),()=>runLinks(browser,1440,failures),()=>runLinks(browser,375,failures),()=>runLinks(browser,1440,failures,true),()=>runTheme(browser,'dark',failures),()=>runTheme(browser,'hc',failures)];
  try{
    // An exception in one run is one more failure; the checks collected before it are still printed.
    const guarded=async(name,step)=>{try{console.log('run '+await step());}catch(err){failures.push(`${name}: ${String(err.message||err).split('\n')[0]}`);}};
    for(const [w,o] of runs)await guarded(`${w}${o?.forced?'-fc':''}`,()=>run(browser,w,failures,o));
    for(const [i,step] of extra.entries())await guarded(`extra ${i+1}`,step);
  }
  finally{await browser.close();}
  if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} agent card checks`);process.exitCode=1;}
  else console.log(`PASS B2 agent card: opens over the content (heading, content and address unchanged), Escape/Zavrieť/backdrop close and return focus, focus trap, Agenti by mouse and keyboard, real values exactly, "${pending}" without numbers, unknown agent; RTL 1440/375, AX tree (dialog, modal, Zavrieť, grip), links from the first chat, Karty manažérov and Otvoriť nastavenie manažéra, dark/hc contrast >= 4.5:1; round 3: whole window (16 px margin, 375 px full screen, columns, 1440x800 without scrolling, only the body scrolls), roster change through the setup attempt (revision, request_id repeated after a lost answer, error kept in the card), "Úprava sa pripravuje" without requests, Adresát line: Escape/Zavrieť, focus on the name, the draft, ticks and editor node unchanged; ${runs.length+extra.length} runs, screenshots ${shots?'in '+shots:'not written (NEXUS_SHOTS unset)'}`);
})().catch(err=>{console.error(err);process.exitCode=1;});
