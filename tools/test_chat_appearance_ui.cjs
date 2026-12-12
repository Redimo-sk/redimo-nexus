// SPDX-License-Identifier: AGPL-3.0-only
// Chrome uses the release UI and synthetic saved conversation data. No provider is contacted.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

const root=process.env.CHAT_UI_FOUNDATION || path.resolve(__dirname,'../foundation');
const baseline=process.argv.includes('--before');
const output=process.env.CHAT_UI_EVIDENCE;
const origin='https://owner.invalid';
const b=(value)=>Math.round(value*10)/10;
// N4 2001330: every wait ends on a state of the page (a condition in the DOM, polled frame by frame). The ceiling only
// bounds a page that never gets there, so a busy machine (load 20-28 in skusky-01) slows the run instead of failing it.
const STATE_MS=30000;
const slots=['Codex','Claude','Grok'].map(name=>({provider_key:name.toLowerCase(),display_name:name,modes:[]}));
const conversation=id=>({id,kind:'chat',name:id===17?'Prvý rozhovor':'Projektový rozhovor',detail:'',archived:false,recipients:slots.slice(0,2)});
const teamText='Podklad je skontrolovaný.';
const teamMessage={id:3,thread:17,at:'2026-12-04 10:03:00',body:'Skontroluj podklad.',recipients:['claude']};
const dualMessage={...teamMessage,id:4,body:'Skontroluj doplnenie.',manager_delivery:{state:'sent',reply:'Doplnenie je potvrdené.'}};
const trioText='Postup je zosúladený.';
const trioMessage={...teamMessage,id:5,at:'2026-12-04 10:02:00',body:'Zosúlaďte postup.',recipients:['codex','claude','grok']};
// A later plain message keeps the message for three addressees from being the latest one, which opens by itself.
const lastMessage={id:6,thread:17,at:'2026-12-04 10:20:00',body:'Ďakujem.',recipients:['codex']};
// Time of the owner's message in the fixture (stored at 2026-12-04 10:10:00 UTC).
const OWNER_AT='2026-12-04T10:10:00.000Z';
const stored=id=>({id,thread:id===1?17:18,at:id===1?'2026-12-04 10:10:00':'2026-12-04T11:10:00+01:00',body:'Porovnaj prosím návrhy.',recipients:['codex'],
  manager_delivery:{state:'sent',reply:'Oba návrhy sú pripravené na porovnanie.'}});
const fixtures={
  '/state':{first:17,mode:'owner-mariadb',onboarding:true,ai_manager_messages:true,item:[conversation(17),conversation(18)],kind:[{code:'chat',label:'Rozhovory'}],message:[stored(1),stored(2),trioMessage,teamMessage,dualMessage,lastMessage],link:[],subscription:[],l0_providers:slots},
  '/onboarding':{guide:'Príručka',guide_revision:1,brief:'',attempts:[{provider:'claude',runtime_app:'Claude',mode:'subscription',task_id:3,
    request_id:'fixture-attempt',brief:'Skontroluj termín.',reply:'Termín je potvrdený.',status:'answered',submitted_at:'2026-12-04 10:00:00',answered_at:'2026-12-04 10:01:00'}]},
  '/setup':{revision:1,manager_providers:slots.map(s=>s.provider_key),managers_target:3,ready_providers:['claude','codex'],nodes_target:1,verified_nodes:1,path:'new'},
  '/goal':{revision:1,phase:'direction',text:'Porovnať návrhy.',tasks:[]},
  '/consent':{accepted:true,text:'Skúška',version:'a'.repeat(64),sequence:1},
  '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},'/terminal/status':{available:false},
  '/vault/status':{state:'ready'},'/handbook':{topics:[]},'/subscription-calendar':{plans:[]},
  '/agent-readiness':{agents:['codex','claude'].map((provider,i)=>({id:provider,role:'L0+',provider,state:'ready',limits:[{
    window:'five_hour',used_percent:30,source:'provider_portal',freshness:i?'stale':'fresh',observed_at:new Date().toISOString()}]}))}
};
const mime={html:'text/html',js:'text/javascript',json:'application/json',css:'text/css',woff2:'font/woff2',svg:'image/svg+xml',webp:'image/webp'};
async function check(browser,width,forced){
  const page=await browser.newPage({viewport:{width,height:width===320?740:width===390?844:900},locale:'sk-SK',reducedMotion:forced?'reduce':'no-preference',
    colorScheme:width===390?'light':'dark',forcedColors:forced?'active':'none',serviceWorkers:'block'});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(STATE_MS);
  // Reads a value until it is accepted, one animation frame apart (no fixed pause); fails with the last value read.
  async function until(read,ok,message){
    const deadline=Date.now()+STATE_MS;
    for(;;){
      const value=await read();
      if(ok(value))return value;
      if(Date.now()>deadline)assert.fail(message+': '+JSON.stringify(value));
      await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>done())));
    }
  }
  const holds=(locator,check,message,arg)=>until(()=>locator.evaluate(check,arg),value=>value===true,message);
  await page.addInitScript(()=>sessionStorage.setItem('access','fixture'));
  await page.route('**/*',async r=>{
    const url=new URL(r.request().url());
    if(url.origin!==origin)return r.abort();
    if(url.pathname==='/manager-message' && r.request().method()==='POST'){
      const {thread,message,action}=r.request().postDataJSON();
      if(action==='team_targets' && thread===17 && message===5)return r.fulfill({json:{thread,message,targets:[
        {state:'review',provider:'codex',connection_id:'22222222-2222-4222-8222-222222222222'},
        {state:'answered',provider:'claude',task_id:25,connection_id:'11111111-1111-4111-8111-111111111111',reply:trioText}]}});
      if(action==='team_targets' && thread===17 && [3,4].includes(message)){
        const target={state:'answered',provider:'claude',task_id:message+20,connection_id:'11111111-1111-4111-8111-111111111111',
          reply:message===3?teamText:dualMessage.manager_delivery.reply};
        return r.fulfill({json:{thread,message,targets:[target]}});
      }
    }
    if(r.request().method()!=='GET')return r.abort();
    if(Object.hasOwn(fixtures,url.pathname))return r.fulfill({json:fixtures[url.pathname]});
    const file=url.pathname.slice(1)||'index.html';
    if(/^[\w.-]+$/.test(file)){
      try{return await r.fulfill({body:await fs.readFile(path.join(root,file)),contentType:mime[file.split('.').at(-1)]||'application/octet-stream'});}catch{}
    }
    return r.fulfill({status:404,json:{}});
  });
  async function chat(){
    const tab=page.locator('.nx-box-switch [data-nx-box=chat]');
    if(await tab.isVisible())await tab.click();
    await page.locator('.first-transcript [data-event-id="m1"]').waitFor();
    await page.locator('.nx-manager-chip[data-provider=grok]').waitFor();
    await page.evaluate(()=>document.fonts.ready);
  }
  async function capture(label){
    if(output)await page.screenshot({path:path.join(output,[baseline?'before':'after',width,forced?'hc':'theme',label].join('-')+'.png')});
  }
  const metrics={width,forced,baseline};
  try{
    await page.goto(origin+'/#/nexus/rozhovory/17');
    await chat();
    const nav=page.locator('#nx-level2 a').first();
    await nav.scrollIntoViewIfNeeded();
    metrics.menuGap=b(await nav.evaluate(el=>el.getBoundingClientRect().top-document.querySelector('header').getBoundingClientRect().bottom));
    metrics.menuHit=b((await nav.boundingBox()).height);
    assert.ok(metrics.menuHit>=44);
    if(!baseline)assert.ok(metrics.menuGap>=6 && metrics.menuGap<=8);
    await nav.hover();
    const tip=nav.locator('.nx-tip');
    await holds(tip,el=>{const r=el.getBoundingClientRect();return getComputedStyle(el).opacity==='1' && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));},
      'menu tip not shown on hover');
    if(!baseline)await capture('menu-hover');
    await page.keyboard.press('Escape');
    await page.mouse.move(0,0);
    if(!baseline){
      await nav.focus();await nav.press('End');
      const focused=page.locator('#nx-level2 a:focus-visible');
      await holds(focused.locator('.nx-tip'),el=>{
        const r=el.getBoundingClientRect();
        return getComputedStyle(el).opacity==='1' && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      },'menu tip not shown on focus');
      await until(async()=>b(await nav.evaluate(el=>el.getBoundingClientRect().top-document.querySelector('header').getBoundingClientRect().bottom)),
        gap=>gap===metrics.menuGap,'menu gap changed on focus (expected '+metrics.menuGap+')');
      await capture('menu-focus');await focused.press('Escape');
    }
    if(baseline){await capture('chat');return metrics;}
    const getChip=key=>page.locator('.nx-manager-chip[data-provider='+key+']');
    const limit=getChip('codex').locator('[data-verified-limit]');
    await limit.waitFor();assert.match(await limit.innerText(),/30\s*%/);
    assert.equal(await getChip('claude').locator('[data-verified-limit]').count(),0);
    assert.ok(await getChip('grok').getByRole('checkbox').isDisabled());
    assert.match(await getChip('grok').getByRole('button').getAttribute('aria-describedby'),/description/);
    metrics.maxChipOffset=b(await page.locator('.nx-manager-chip').evaluateAll(chips=>Math.max(...chips.map(ch=>{
      const mid=e=>{const r=e.getBoundingClientRect();return r.top+r.height/2};
      const controls=[ch.querySelector('input'),ch.querySelector('button'),...[...ch.querySelectorAll('svg')].filter(s=>s.checkVisibility())];
      return Math.max(...controls.map(mid))-Math.min(...controls.map(mid));
    }))));
    assert.ok(metrics.maxChipOffset<=2);
    // Every call names the time the message must show (ISO) or null for a message with no recorded time, so a missing
    // or empty time, author or text fails instead of skipping the geometry checks.
    async function sides(group,when){
      assert.ok(when===null || typeof when==='string','sides() needs the expected time of the message or null');
      const coords=await group.evaluate(el=>{
        const bubble=el.getBoundingClientRect(), track=el.parentElement.getBoundingClientRect();
        const sender=el.querySelector('.nx-chat-sender').getBoundingClientRect(),address=el.querySelector('.nx-message-address').getBoundingClientRect();
        const meta=el.querySelector('.first-entry-meta'),time=meta.querySelector('time')?.getBoundingClientRect(),own=el.querySelector('.first-owner-text');
        const mid=r=>r.y+r.height/2;
        return {who:el.dataset.speaker,left:bubble.left-track.left,right:track.right-bubble.right,
          cells:[...meta.children].map(c=>c.matches('.nx-message-address')?'to':c.matches('time')?'when':'from'),
          ordered:getComputedStyle(meta).direction==='rtl'?
            (time?address.left>=time.right && time.left>=sender.right:address.left>=sender.right):
            (time?address.right<=time.left && time.right<=sender.left:address.right<=sender.left),
          maxOffset:Math.max(...[sender,address,...(time?[time]:[])].map(r=>Math.abs(mid(r)-mid(sender)))),
          ownAlign:own?getComputedStyle(own).textAlign:null,
          time:(()=>{const t=meta.querySelector('time');if(!t)return null;const r=t.getBoundingClientRect();
            return {iso:t.getAttribute('datetime'),text:t.textContent.trim(),shown:r.width>=1 && r.height>=1 && t.checkVisibility()};})(),
          author:(()=>{const a=el.querySelector('.nx-chat-sender'),r=a.getBoundingClientRect();return {text:a.textContent.trim(),shown:r.width>=1 && r.height>=1 && a.checkVisibility()};})(),
          body:(()=>{const t=own || el.querySelector('.nx-manager-reply, .agent-message');if(!t)return null;
            const range=document.createRange();range.selectNodeContents(t);const r=range.getBoundingClientRect(),m=meta.getBoundingClientRect();
            const rtl=getComputedStyle(t).direction==='rtl';
            return {text:t.textContent.trim(),align:getComputedStyle(t).textAlign,shown:r.width>=1 && r.height>=1 && t.checkVisibility(),
              // Distance of the drawn text from the edge of its box it is aligned to: the end for the owner, the start for an agent.
              edge:(()=>{const box=t.getBoundingClientRect(),cs=getComputedStyle(t),px=v=>parseFloat(v)||0;
                const inLeft=box.left+px(cs.borderLeftWidth)+px(cs.paddingLeft),inRight=box.right-px(cs.borderRightWidth)-px(cs.paddingRight);
                return (own?!rtl:rtl)?Math.abs(inRight-r.right):Math.abs(r.left-inLeft);})()};})()};
      });
      // One row in reading order, including for agent replies with no recorded timestamp.
      assert.ok(Math.abs(coords.left-coords.right)<=1 && coords.left<=16,JSON.stringify(coords));
      assert.ok(coords.ordered && coords.maxOffset<=1,JSON.stringify(coords));
      assert.deepEqual(coords.cells,coords.cells.includes('when')?['to','when','from']:['to','from']);
      // A known time shows both the date and the time; a message without one shows no empty time element.
      if(when){
        assert.ok(coords.time && coords.time.shown,JSON.stringify(coords));
        assert.equal(coords.time.iso,when);
        assert.match(coords.time.text,/\b\d{1,2}\.\s?\d{1,2}\.\s?\d{4}\b/);
        assert.match(coords.time.text,/\b\d{1,2}:\d{2}\b/);
      }else assert.equal(coords.time,null,JSON.stringify(coords));
      assert.ok(coords.author.text && coords.author.shown,JSON.stringify(coords));
      // The text of the message is there and aligned: the owner's to the right, an agent's to the start.
      assert.ok(coords.body && coords.body.text && coords.body.shown,JSON.stringify(coords));
      if(coords.who==='owner')assert.equal(coords.body.align,'right'); else assert.ok(['start','left'].includes(coords.body.align),JSON.stringify(coords));
      assert.ok(coords.body.edge<=6,JSON.stringify(coords));
      return Object.fromEntries(Object.entries(coords).map(([k,v])=>[k,typeof v==='number'?b(v):v]));
    }
    const teamReply=page.locator('[data-replies-to="3"] .first-entry');
    await teamReply.waitFor();await sides(teamReply,null);
    assert.equal(await teamReply.locator('.nx-manager-reply').textContent(),teamText);
    await page.locator('[data-event-id="m4"] .nx-team-review').getByText('Agent odpovedal').waitFor();
    // Owner's request of 7. 12.: no heading over the addressees; the state of delivery is a mark above the name of
    // each addressee, one, two to three or all of them, each with its own state, read without opening anything.
    const trio=page.locator('[data-event-id="m5"]');
    // The state first: the message is re-rendered until its targets arrive, and only a settled element scrolls.
    await trio.locator('.nx-recipient[data-provider=codex][data-state=approval]').waitFor();
    await trio.scrollIntoViewIfNeeded();
    assert.equal(await page.getByText('Adresáti zadania').count(),0);
    assert.equal(await page.locator('.first-transcript .nx-team-review > summary:visible').count(),0);
    const marks=await page.locator('.first-transcript .first-entry[data-speaker=owner] .nx-recipient').evaluateAll(chips=>chips.map(chip=>{
      // Catalogue element recipient-list (Studio rc.16): name, marker and words of the state in one compact control.
      const mark=chip.querySelector(':scope > .rd-state-marker'),words=chip.querySelector(':scope > .rd-state-label'),name=chip.querySelector(':scope > .rd-recipient-name');
      const m=mark.getBoundingClientRect(),c=chip.getBoundingClientRect();
      const glyph=getComputedStyle(mark,'::before').content;
      return {id:chip.closest('[data-event-id]').dataset.eventId,who:chip.dataset.provider,state:chip.dataset.state,label:words?.textContent,
        catalog:chip.matches('rd-recipient-list > [data-rd-recipient-strip] > .rd-recipient-state.rd-recipient-compact'),rd:chip.dataset.rdState ?? null,glyph,own:chip.querySelectorAll('svg').length,
        hidden:mark.getAttribute('aria-hidden'),control:chip.tagName,
        order:Boolean(name && words && name.compareDocumentPosition(mark)&4 && mark.compareDocumentPosition(words)&4),
        // Owner's request of 8. 12.: the mark is a small index right after the name, in the same row, never above it;
        // at rest the words of the state are not shown (catalogue index variant), they stay the accessible name.
        row:Boolean(name) && m.left>=name.getBoundingClientRect().right-0.5 && m.bottom>name.getBoundingClientRect().top &&
          m.top<(name.getBoundingClientRect().top+name.getBoundingClientRect().bottom)/2,
        index:chip.closest('rd-recipient-list')?.dataset.rdVariant==='index',
        quiet:Boolean(words) && words.getBoundingClientRect().width<=1 && words.getBoundingClientRect().height<=1,
        whole:m.width>=10 && m.height>=10 && m.left>=c.left-0.5 && m.right<=c.right+0.5,
        // The accessible name joins the name and the state words by the separator of the detail, through
        // aria-labelledby and never a fixed aria-label, so it follows every change of the state.
        named:!chip.hasAttribute('aria-label') && (chip.tagName==='BUTTON' || (chip.getAttribute('role')==='group' && chip.tabIndex===0)) &&
          (chip.getAttribute('aria-labelledby') || '').split(' ').map(id=>document.getElementById(id)?.textContent.trim()).join(' ')===
          name.textContent+' · '+words.textContent};
    }));
    for(const mark of marks)assert.ok(mark.catalog && mark.order && mark.row && mark.index && mark.quiet && mark.whole && mark.named && mark.own===0 && mark.label && mark.hidden==='true' && mark.glyph && mark.glyph!=='none',JSON.stringify(mark));
    const markOf=(id,who)=>{const mark=marks.find(row=>row.id===id && row.who===who);assert.ok(mark,id+' '+who);return [mark.state,mark.rd,mark.label,mark.control];};
    assert.deepEqual(markOf('m1','codex'),['answered','bridge_reply','Agent odpovedal','SPAN']);
    assert.deepEqual(markOf('m3','claude'),['answered','bridge_reply','Agent odpovedal','BUTTON']);
    assert.deepEqual(markOf('m5','codex'),['approval','ready_for_approval','Pripravené na schválenie','BUTTON']);
    assert.deepEqual(markOf('m5','claude'),['answered','bridge_reply','Agent odpovedal','BUTTON']);
    assert.deepEqual(markOf('m5','grok'),['saved','stored','Uložené lokálne','BUTTON']);
    assert.deepEqual(markOf('m6','codex'),['saved','stored','Uložené lokálne','SPAN']);
    // Different states keep different glyphs, so they are told apart without colour.
    const glyphOf=rd=>marks.find(row=>row.rd===rd)?.glyph;
    assert.equal(new Set(['bridge_reply','ready_for_approval','stored'].map(glyphOf)).size,3,JSON.stringify(marks));
    assert.equal(glyphOf('ready_for_approval'),'"◇"',JSON.stringify(marks));
    // WCAG 1.4.1: without colour (forced colours) every state keeps its own glyph; since Studio rc.16 the delivery
    // (received) and the taking over (bridge_ack) differ in shape as well.
    await page.emulateMedia({forcedColors:'active'});
    const plain=await page.evaluate(()=>{
      const box=document.createElement('div');document.body.append(box);
      const out={};
      for(const rd of ['stored','pending','received','bridge_ack','bridge_reply',null]){
        const chip=document.createElement('span');chip.className='nx-recipient rd-recipient-state';if(rd)chip.dataset.rdState=rd;
        const mark=document.createElement('span');mark.className='rd-state-marker';chip.append(mark);box.append(chip);
        out[rd ?? 'none']={glyph:getComputedStyle(mark,'::before').content,forced:matchMedia('(forced-colors:active)').matches};
      }
      box.remove();return out;
    });
    await page.emulateMedia({forcedColors:'none'});
    assert.ok(Object.values(plain).every(row=>row.forced && row.glyph && row.glyph!=='none'),JSON.stringify(plain));
    assert.equal(new Set(Object.values(plain).map(row=>row.glyph)).size,6,JSON.stringify(plain));
    metrics.glyphs=Object.fromEntries(Object.entries(plain).map(([rd,row])=>[rd,row.glyph]));
    metrics.marks=marks.length;
    // The whole name and state are shown on focus in the catalogue detail; Escape hides it and keeps the focus.
    const single=page.locator('[data-event-id="m1"] .nx-recipient[data-provider=codex]'),detail=page.locator('[data-event-id="m1"] rd-recipient-list > [data-rd-recipient-detail]');
    await single.focus();
    await page.waitForFunction(()=>document.querySelector('[data-event-id="m1"] rd-recipient-list > [data-rd-recipient-detail]')?.matches(':popover-open'));
    const whole=await single.evaluate(chip=>chip.querySelector('.rd-recipient-name').textContent+' · '+chip.querySelector('.rd-state-label').textContent);
    assert.equal(await detail.textContent(),whole);
    await holds(detail,tip=>{const r=tip.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight;},
      'detail outside the window');
    await page.keyboard.press('Escape');
    await holds(detail,tip=>!tip.matches(':popover-open'),'detail kept open after Escape');
    assert.ok(await single.evaluate(chip=>chip===document.activeElement));
    // The mouse asks for the words the same way.
    await single.evaluate(chip=>chip.blur());
    await single.hover();
    await page.waitForFunction(()=>document.querySelector('[data-event-id="m1"] rd-recipient-list > [data-rd-recipient-detail]')?.matches(':popover-open'));
    assert.equal(await detail.textContent(),whole);
    await page.mouse.move(0,0);
    // Owner's request of 8. 12.: no notice above the composer.
    assert.equal(await page.locator('.nx-manager-notice').count(),0);
    assert.equal(await page.getByText(/nefiltrujú ani neanonymizujú/).count(),0);
    await capture('marks');
    // The name with its mark opens the same steps of approval as the heading did, by keyboard as well.
    const opener=trio.locator('button.nx-recipient[data-provider=codex]'), steps=trio.locator('.nx-team-review');
    assert.equal(await opener.getAttribute('aria-expanded'),'false');
    assert.equal(await opener.getAttribute('aria-controls'),await steps.getAttribute('id'));
    // On a narrow screen Tab brings the next address into view inside its own scrolling cell.
    await opener.focus();await opener.press('Tab');
    const next=trio.locator('button.nx-recipient[data-provider=claude]');
    await holds(next,button=>{
      const rect=button.getBoundingClientRect(),cell=button.closest('.nx-message-address').getBoundingClientRect();
      return document.activeElement===button && rect.left>=cell.left-1 && rect.right<=cell.right+1;
    },'Tab did not bring the next address into view');
    await opener.focus();await opener.press('Enter');
    await steps.getByRole('button',{name:'Náhľad pre manažéra'}).waitFor();
    await steps.getByText('Agent odpovedal').waitFor();
    await capture('steps');
    assert.equal(await page.locator('[data-replies-to="5"] .nx-manager-reply').textContent(),trioText);
    for(const who of ['codex','claude','grok'])assert.equal(await trio.locator('button.nx-recipient[data-provider='+who+']').getAttribute('aria-expanded'),'true');
    assert.ok(await opener.evaluate(node=>node===document.activeElement));
    await opener.press('Enter');
    await until(()=>opener.getAttribute('aria-expanded'),value=>value==='false','steps not closed');
    await until(()=>steps.getByRole('button').count(),count=>count===0,'buttons of closed steps still offered');
    assert.equal(await page.getByText(dualMessage.manager_delivery.reply,{exact:true}).count(),1);
    const saved=page.locator('[data-event-id="reply-1"]');
    metrics.owner=await sides(page.locator('[data-event-id="m1"]'),OWNER_AT);metrics.reply=await sides(saved,null);
    await sides(page.locator('[data-event-id="fixture-attempt"]'),'2026-12-04T10:01:00.000Z');
    assert.equal(await saved.locator('.nx-manager-reply').innerText(),stored(1).manager_delivery.reply);
    assert.equal(await saved.locator('.nx-message-address strong').innerText(),'CEO');
    await page.locator('[data-event-id="m1"]').evaluate(el=>{
      const log=el.closest('.first-log');log.scrollTop+=el.getBoundingClientRect().top-log.getBoundingClientRect().top-4;
    });
    if(width<=390){
      const first=page.locator('[data-event-id="m1"] .nx-message-address');
      assert.ok(await first.evaluate(cell=>{
        // Studio rc.16: a name too long for the cell ends with an ellipsis; the control and its marker stay whole.
        const [chip]=cell.querySelectorAll('.nx-recipient'),frame=cell.getBoundingClientRect(),name=chip.querySelector('.rd-recipient-name');
        const visible=r=>r.width>0 && r.left>=frame.left-1 && r.right<=frame.right+1;
        const fits=name.scrollWidth<=name.clientWidth || getComputedStyle(name).textOverflow==='ellipsis';
        return cell.querySelector('.nx-to-prefix')?.textContent.includes('Adresát') && fits && name.clientWidth>0 &&
          visible(chip.getBoundingClientRect()) && visible(chip.querySelector(':scope > .rd-state-marker').getBoundingClientRect());
      }),'first recipient name and status are visible together at initial position');
    }
    await capture('chat');
    if(width===320){
      // Narrow header regression. The composer has a separate responsive suite.
      await page.reload();await chat();await sides(page.locator('[data-event-id="m1"]'),OWNER_AT);await sides(saved,null);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      return metrics;
    }
    // Owner's request of 7. 12.: attachment, dictation and send stand above each other beside the message field,
    // in the order of the keyboard, and nothing of the right column of buttons lies over them.
    const stack=await page.evaluate(()=>{
      const rect=n=>{const r=n.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
      const form=document.querySelector('.first-composer');
      const icons=[...form.querySelectorAll('.nx-compose-actions .nx-composer-icon')];
      return {icons:icons.map(n=>{
          const r=rect(n),top=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
          return {...r,name:n.getAttribute('aria-label'),reachable:n.contains(top),by:n.contains(top)?null:[top?.tagName,top?.className?.baseVal ?? top?.className,top?.parentElement?.className].join(' | ')};
        }),
        tab:icons.map(n=>n.getAttribute('aria-label')),
        editor:rect(form.querySelector('textarea')),
        strip:[...document.querySelectorAll('body > button[aria-controls]')].filter(n=>n.checkVisibility()).map(rect),
        overflow:[form.scrollWidth,form.clientWidth]};
    });
    assert.deepEqual(stack.tab.slice(0,2),['Priložiť súbor','Hlasové zadávanie'],JSON.stringify(stack.tab));
    assert.match(stack.tab[2],/^(Odoslať|Uložiť) správu$/);assert.equal(stack.tab.length,3);
    for(const [i,icon] of stack.icons.entries()){
      assert.ok(icon.width>=44 && icon.height>=44 && icon.reachable,JSON.stringify(icon));
      assert.ok(Math.abs(icon.left-stack.icons[0].left)<=1,'one column: '+JSON.stringify(stack.icons));
      if(i)assert.ok(icon.top>=stack.icons[i-1].bottom,'above each other: '+JSON.stringify(stack.icons));
      assert.ok(icon.left>=stack.editor.right,'beside the message field: '+JSON.stringify([icon,stack.editor]));
      for(const side of stack.strip)assert.ok(icon.right<=side.left || icon.left>=side.right || icon.bottom<=side.top || icon.top>=side.bottom,
        'under a button of the right column: '+JSON.stringify([icon,side]));
    }
    assert.ok(stack.editor.height>=stack.icons.at(-1).bottom-stack.icons[0].top-1,'the field is as tall as the three targets');
    assert.ok(stack.overflow[0]<=stack.overflow[1],'composer overflows '+stack.overflow);
    metrics.stack=stack.icons.map(icon=>[icon.name,b(icon.left),b(icon.top)]);
    // Owner's request of 7. 12.: the conversation reaches under the column of buttons at the edge of the window,
    // and no text or control of a message lies under a button of that column.
    const underRail=()=>page.evaluate(()=>{
      const box=r=>({left:r.left,right:r.right,top:r.top,bottom:r.bottom});
      const strip=[...document.querySelectorAll('body > button[aria-controls]')].filter(n=>n.checkVisibility()).map(n=>box(n.getBoundingClientRect()));
      const log=document.querySelector('.first-conversation > .first-log');
      const over=r=>r.width>1.5 && r.height>1.5 && strip.some(s=>r.left<s.right-.5 && r.right>s.left+.5);
      // A raw Range includes glyphs beyond the scrollport of a long participant name.
      // Check its painted horizontal interval, at any vertical scroll position of the log.
      const painted=(rect,el)=>{
        let left=rect.left,right=rect.right;
        for(let container=el;container && container!==log;container=container.parentElement){
          if(!['auto','scroll','hidden','clip'].includes(getComputedStyle(container).overflowX))continue;
          const clip=container.getBoundingClientRect();
          left=Math.max(left,clip.left+container.clientLeft);
          right=Math.min(right,clip.left+container.clientLeft+container.clientWidth);
        }
        return {left,right,width:Math.max(0,right-left),height:rect.height};
      };
      const bad=[], walk=document.createTreeWalker(log,NodeFilter.SHOW_TEXT);
      for(let node;(node=walk.nextNode());){
        if(!node.data.trim() || !node.parentElement.checkVisibility({visibilityProperty:true}))continue;
        const range=document.createRange();range.selectNodeContents(node);
        if([...range.getClientRects()].some(r=>over(painted(r,node.parentElement))))bad.push(node.data.trim().slice(0,40));
      }
      for(const node of log.querySelectorAll('button,a[href],summary,input,select,textarea'))
        if(node.checkVisibility({visibilityProperty:true}) && over(painted(node.getBoundingClientRect(),node.parentElement)))bad.push('control '+(node.getAttribute('aria-label') || node.textContent.trim().slice(0,30)));
      const reach=[...log.querySelectorAll('.first-entry')].map(n=>n.getBoundingClientRect()).filter(r=>r.width>0)
        .map(r=>Math.min(...strip.map(s=>Math.min(r.right,s.right)-Math.max(r.left,s.left))));
      const edge=log.parentElement.getBoundingClientRect().right-log.getBoundingClientRect().right;
      return {edge,strip,bad,reach,composer:[...document.querySelectorAll('.first-composer :is(textarea,button)')].filter(n=>n.checkVisibility()).some(n=>over(n.getBoundingClientRect()))};
    });
    // Checked left to right only: right to left the column stays at the right edge while the box keeps its room at
    // the left one, on the base as well; that is the geometry of the right strip, not of the conversation.
    const rail=await underRail();
    assert.deepEqual(rail.bad,[],'under a button of the edge column: '+JSON.stringify(rail));
    assert.equal(rail.composer,false,'the composer lies under the edge column');
    assert.ok(rail.strip.length,'the edge column is shown');
    // The log ends at the edge of its box; a message ends at the scrollbar of the log, under the column.
    assert.ok(rail.edge<=2 && rail.reach.length && rail.reach.every(px=>px>=12),'a message does not reach under the edge column: '+JSON.stringify(rail));
    metrics.underRail=b(Math.min(...rail.reach));
    const editor=page.locator('.first-composer textarea');await editor.fill('Rozpísaná správa');
    const box=getChip('codex').getByRole('checkbox');await box.focus();await box.press('Space');await box.press('Tab');
    assert.ok(await box.isChecked());
    assert.ok(await getChip('codex').locator('button').evaluate(e=>e===document.activeElement && e.matches(':focus-visible')));
    assert.equal(await editor.inputValue(),'Rozpísaná správa');
    await page.reload();await chat();await sides(saved,null);await teamReply.waitFor();await sides(teamReply,null);
    assert.equal(await page.locator('[data-event-id="reply-1"]').count(),1);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.goto(origin+'/#/nexus/rozhovory/18');
    const generic=page.locator('#content .first-entry[data-speaker=agent]');
    await generic.waitFor();await sides(generic,null);
    assert.equal(await page.locator('#content .first-entry[data-speaker=owner] time').getAttribute('datetime'),'2026-12-04T10:10:00.000Z');
    assert.equal(await generic.locator('.nx-manager-reply').innerText(),stored(2).manager_delivery.reply);
    assert.deepEqual(errors,[]);
    return metrics;
  }finally{await page.close();}
}
(async()=>{
  if(output)await fs.mkdir(output,{recursive:true});
  const browser=await chromium.launch({channel:'chrome'});
  try{
    const rows=[];
    for(const width of [320,390,1440])for(const forced of baseline?[false]:[false,true])rows.push(await check(browser,width,forced));
    const report={chrome:browser.version(),synthetic:true,rows};
    if(output)await fs.writeFile(path.join(output,baseline?'before.json':'after.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify(report));
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
