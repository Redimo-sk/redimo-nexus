// SPDX-License-Identifier: AGPL-3.0-only
// Real console, installed Chrome, synthetic owner state and delayed checklist responses.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {chromium} = require('playwright');

async function scenario(browser, width) {
  const page = await browser.newPage({viewport:{width,height:width === 320 ? 600 : 900}});
  page.setDefaultTimeout(7500);
  const root = path.join(__dirname, '../foundation');
  const origin = 'https://owner.invalid';
  const chat = id => ({id,kind:'chat',name:'Thread '+id,detail:'',archived:false,recipients:[],project:id===22});
  const fixtures = {
    '/state':{first:11,mode:'owner-mariadb',onboarding:true,item:[11,22,33].map(chat),kind:[{code:'chat',label:'Rozhovory'}],
      message:[],link:[],subscription:[],l0_providers:[]},
    '/consent':{accepted:true,text:'Fixture',version:'a'.repeat(64),sequence:1},
    '/setup':{revision:1,manager_providers:[],managers_target:1,ready_providers:[],nodes_target:1,verified_nodes:1,path:'new'},
    '/onboarding':{guide:'Fixture',guide_revision:1,attempts:[],brief:'Fixture'},
    '/goal':{revision:1,phase:'direction',text:'Fixture',tasks:[]},
    '/notifications':{notifications:[],unreadCount:0,totalCount:0,nextCursor:null},
    '/terminal/status':{available:false},'/vault/status':{state:'ready'},'/handbook':{topics:[]},
    '/agent-readiness':{agents:[]},'/subscription-calendar':{items:[]}
  };
  const mime = {html:'text/html',js:'text/javascript',json:'application/json',css:'text/css',svg:'image/svg+xml',webp:'image/webp'};
  const calls = [], errors = [], writes = [];
  let delay = false, release, fail = 0, wrongKey = false;
  await page.addInitScript(() => sessionStorage.setItem('access','fixture'));
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/checklists') {
      assert.equal(req.method(),'GET');
      assert.equal(req.headers()['x-nexus-key'],'fixture');
      assert.deepEqual([...url.searchParams.keys()].sort(),['scope','thread']);
      const thread = Number(url.searchParams.get('thread')), scope = url.searchParams.get('scope');
      calls.push([thread,scope]);
      const old = delay === true || delay === scope;
      if (old) {delay = false; await new Promise(resolve => { release = resolve; });}
      if (fail) {const status=fail;fail=0;return route.fulfill({status,json:{error:'fixture'}});}
      const id = scope === 'project' ? 'P' : thread;
      return route.fulfill({json:{thread,scope:thread===11?'system':scope,
        project_key:thread===22 ? (scope==='project' && wrongKey ? 'other':'project-22'):null,
        source_state:thread===33?'unconfigured':'available',
        checklists:thread===33 ? [] : thread===22 && scope==='thread' ? [] : [{key:'list',title:'List '+id,
          items:['pending','in_progress','done','blocked','skipped'].map((state,i)=>({id:String(i),title:old?'Obsolete':i===0?'<b>Literal '+id+'</b>':'Item '+i,state}))}]}});
    }
    if(req.method() !== 'GET') {writes.push(url.pathname);return route.fulfill({status:404,json:{}});}
    if (Object.hasOwn(fixtures,url.pathname)) return route.fulfill({json:fixtures[url.pathname]});
    const file = url.pathname.slice(1) || 'index.html';
    if (/^[\w.-]+$/.test(file)) {
      try { return await route.fulfill({body:await fs.readFile(path.join(root,file)),contentType:mime[file.split('.').at(-1)]||'application/octet-stream'}); }
      catch (error) {if(error.code!=='ENOENT') throw error;}
    }
    return route.fulfill({status:404,json:{}});
  });
  const button = page.locator('#nx-checklist-trigger'), panel = page.locator('#nx-checklist-box');
  const heading = name => panel.getByRole('heading',{name,exact:true});
  const changeThread = async id => {
    const link=page.locator('#nav a[data-nx-record="'+id+'"]').first();
    if (await link.isVisible()) return link.press('Enter');
    return page.evaluate(id=>{location.hash='/nexus/rozhovory/'+id;},id);
  };
  const settled = () => page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  try {
    await page.emulateMedia({reducedMotion:'reduce'});
    await page.goto(origin);
    await button.waitFor();
    assert.deepEqual(calls,[]);
    const editor = page.locator('.first-composer textarea');
    const chatTab = page.locator('.nx-box-switch [data-nx-box=chat]');
    if(await chatTab.isVisible()) await chatTab.click();
    await editor.fill('Synthetic draft');
    await editor.evaluate(el=>el.setSelectionRange(2,7));
    const box = await editor.boundingBox();
    await button.click();
    await heading('Systémový koordinačný zoznam').waitFor();
    await panel.getByText('<b>Literal 11</b>',{exact:true}).waitFor();
    assert.equal(await panel.locator('b,input,textarea,select').count(),0);
    assert.deepEqual(await panel.locator('small').allTextContents(),['Čaká','Prebieha','Dokončené','Zablokované','Preskočené']);
    assert.equal(await editor.inputValue(),'Synthetic draft');
    assert.deepEqual(await editor.boundingBox(),box);
    assert.equal(await button.getAttribute('aria-expanded'),'true');
    const terminal=page.locator('.nx-terminal-tab');
    await terminal.waitFor();
    assert.ok(await terminal.evaluate(el=>{
      const r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }),'the terminal tab remains reachable next to the open checklist');
    const railButton = await button.boundingBox(), panelBox = await panel.boundingBox();
    assert.ok(railButton.width>=44 && railButton.height>=44);
    assert.ok(panelBox.x>=0 && panelBox.x+panelBox.width<=width);
    // CEO 8. 12.: an agenda like the others, the same box type and the open button shows the fold sign, no own close.
    assert.equal(await panel.getAttribute('class'),'nx-terminal-panel nx-repo-panel');
    assert.equal(await panel.getAttribute('role'),'region');
    assert.equal(await button.evaluate(el=>getComputedStyle(el,'::before').content),'"\u276f"');
    assert.equal(await panel.getByRole('button',{name:'Zavrieť'}).count(),0);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    await page.keyboard.press('Escape');
    assert.deepEqual(await editor.evaluate(el=>[document.activeElement===el,el.selectionStart,el.selectionEnd]),[true,2,7]);
    await button.focus(); await page.keyboard.press('Enter');
    await panel.getByText('List 11').waitFor();
    await button.press('Enter');
    await panel.waitFor({state:'hidden'});
    assert.equal(await button.evaluate(el=>el===document.activeElement),true);

    const repository = page.getByRole('button',{name:'Repozitár',exact:true});
    await repository.click();
    await page.locator('#nx-repo').waitFor();
    // The repository opens in the very box the checklist used: the same place and the same size.
    assert.deepEqual(await page.locator('#nx-repo').boundingBox(),panelBox);
    await button.press('Enter');
    await heading('Systémový koordinačný zoznam').waitFor();
    assert.equal(await page.locator('#nx-repo').isVisible(),false);
    assert.equal(await repository.getAttribute('aria-expanded'),'false');
    assert.equal(await editor.evaluate(el=>Boolean(el.closest('[inert]'))),false);
    await page.keyboard.press('Escape');
    assert.equal(await editor.inputValue(),'Synthetic draft');

    delay = true;
    await button.press('Enter');
    await panel.getByText('Načítava sa…').waitFor();
    await changeThread(22);
    await heading('Kontrolný zoznam projektu').waitFor();
    await panel.getByText('Zatiaľ bez položiek.').waitFor();
    await panel.getByText('List P').waitFor();
    const oldThread = page.waitForResponse(response=>response.url().endsWith('thread=11&scope=thread'));
    release(); await oldThread; await settled();
    assert.doesNotMatch(await panel.innerText(),/List 11|Obsolete/);
    await changeThread(33);
    await panel.getByText('Zdroj kontrolného zoznamu ešte nie je nastavený.').waitFor();
    assert.equal(await heading('Kontrolný zoznam projektu').count(),0);
    assert.equal(calls.some(([id,scope])=>id!==22 && scope==='project'),false);
    fail=503; await changeThread(11);
    await panel.getByText('Kontrolný zoznam sa nepodarilo načítať.').waitFor();
    fail=403; await panel.getByRole('button',{name:'Skúsiť znova'}).press('Enter');
    await panel.getByText('Tento kontrolný zoznam nie je prístupný.').waitFor();
    await panel.getByRole('button',{name:'Skúsiť znova'}).press('Enter');
    await heading('Systémový koordinačný zoznam').waitFor();
    wrongKey=true;await changeThread(22);
    await panel.getByText('Kontrolný zoznam sa nepodarilo načítať.').waitFor();
    assert.equal(await panel.getByText('List P').count(),0);
    wrongKey=false;await panel.getByRole('button',{name:'Skúsiť znova'}).press('Enter');
    await panel.getByText('List P').waitFor();
    await changeThread(11);await heading('Systémový koordinačný zoznam').waitFor();
    delay = 'project';await changeThread(22);
    await heading('Kontrolný zoznam projektu').waitFor();
    await changeThread(33);await panel.getByText('Zdroj kontrolného zoznamu ešte nie je nastavený.').waitFor();
    await changeThread(22);await panel.getByText('List P').waitFor();
    const oldProject=page.waitForResponse(response=>response.url().endsWith('thread=22&scope=project'));
    release();await oldProject;await settled();
    assert.doesNotMatch(await panel.innerText(),/Obsolete/);
    const bell=page.locator('#nx-notification-bell');
    await bell.click();await panel.waitFor({state:'hidden'});
    await page.keyboard.press('Escape');
    await button.press('Enter');await panel.getByText('List P').waitFor();
    await bell.press('ArrowDown');await page.locator('#nx-notification-panel').waitFor();
    assert.equal(await panel.isVisible(),false,'opening notifications by keyboard dismisses the checklist');
    await page.keyboard.press('Escape');
    await page.locator('#nx-notification-panel').waitFor({state:'hidden'});
    await page.emulateMedia({forcedColors:'active'});
    await button.focus();await button.press('Enter');
    await panel.getByText('List P').waitFor();
    await button.focus();
    assert.ok(await button.evaluate(el=>el.matches(':focus-visible') && parseFloat(getComputedStyle(el).outlineWidth)>0));
    await page.evaluate(()=>document.documentElement.dir='rtl');
    await settled();assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    await button.press('Escape');
    delay=true;await button.press('Enter');
    await panel.getByText('Načítava sa…').waitFor();
    await page.evaluate(()=>document.body.setAttribute('data-risk-pending',''));
    await button.waitFor({state:'hidden'});
    const lockedResponse=page.waitForResponse(response=>response.url().endsWith('thread=22&scope=thread'));
    release();await lockedResponse;await settled();
    assert.equal(await panel.locator('.nx-checklist-body').innerText(),'');
    await page.evaluate(()=>localStorage.setItem('redimo-preferred-locale','ar'));
    await page.reload();await button.waitFor();
    await changeThread(22);
    await page.waitForFunction(()=>document.documentElement.lang==='ar');
    await button.press('Enter');await panel.getByRole('heading',{name:'قائمة تحقق المشروع'}).waitFor();
    assert.equal(await panel.getByText('<b>Literal P</b>',{exact:true}).innerText(),'<b>Literal P</b>');
    assert.equal(await page.evaluate(()=>document.documentElement.dir),'rtl');
    assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);
    console.log(width,'PASS system/thread/project; delayed navigation and lock; focus, draft and selection; read-only; notification, RTL and forced colors.');
  } finally { await page.close(); }
}
(async () => {
  const browser = await chromium.launch({channel:'chrome'});
  try { for(const width of [1440,320]) await scenario(browser,width); } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
