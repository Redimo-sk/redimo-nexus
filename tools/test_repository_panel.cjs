// SPDX-License-Identifier: AGPL-3.0-only
// Browser contract for the product panel, using isolated projects and no external network.
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs/promises');
const {chromium} = require('playwright');
const assets=path.resolve(__dirname,'../foundation');
// Build a small real bundle. Chrome downloads the bytes and the test checks them against Git's output.
const {execFileSync}=require('node:child_process'), {createHash}=require('node:crypto'), os=require('node:os');
const {mkdtempSync,rmSync}=require('node:fs');
function sampleBundle(){
  const root=mkdtempSync(path.join(os.tmpdir(),'nexus-panel-bundle-'));
  const call=(...args)=>execFileSync('git',['-c','core.hooksPath='+path.join(root,'no-hooks'),'-c','user.name=Nexus QA',
    '-c','user.email=qa@example.invalid','-c','commit.gpgSign=false',...args],{cwd:root,env:{...process.env,GIT_CONFIG_NOSYSTEM:'1',
    GIT_CONFIG_GLOBAL:process.platform==='win32'?'NUL':'/dev/null',GIT_AUTHOR_DATE:'2026-01-02T03:04:05Z',GIT_COMMITTER_DATE:'2026-01-02T03:04:05Z'}});
  try{
    call('init','-q','-b','uprava','--template=');
    call('commit','-qm','Syntetický commit','--allow-empty');
    const head=call('rev-parse','HEAD').toString('ascii').trim();
    const bytes=call('bundle','create','-','refs/heads/uprava');
    return {head,branch:'uprava',size:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex'),content_base64:bytes.toString('base64')};
  }finally{if(path.dirname(path.resolve(root))===path.resolve(os.tmpdir()) && path.basename(root).startsWith('nexus-panel-bundle-'))rmSync(root,{recursive:true,force:true});}
}
const bundle=sampleBundle(),head=bundle.head;
const gh={connected:true,state:'public',repository:'example/portal',url:'https://github.com/example/portal',
  pulls_url:'https://github.com/example/portal/pulls',compare_url:'https://github.com/example/portal/compare/feature',
  default_branch:'main',ahead:1,behind:0,pull_requests:[{number:17,title:'Spresniť vyhľadávanie',url:'https://github.com/example/portal/pull/17',draft:true}],
  capabilities:{fetch:true,pull:true,push:true,draft_pr:true}};
const git={initialized:true,head_state:'branch',diff_stats:{added:24,deleted:7,complete:true,binary_files:0},branch:'feature',head,revision:'initial',branches:[{name:'main',head},{name:'feature',head}],
  changes:[{path:'src/zobrazenie.js',index:' ',worktree:'M'},{path:'docs/navrh.md',index:'A',worktree:' '},
    {path:'novy-subor.txt',index:'?',worktree:'?'}],
  commits:[{hash:head,subject:'Pridať vyhľadávanie podľa názvu',date:'2026-12-08'}]};

async function setup(page,width) {
  await page.setViewportSize({width,height:width===390?800:840});
  await page.route('https://nexus.invalid/',route=>route.fulfill({contentType:'text/html',body:'<!doctype html>'}));
  await page.goto('https://nexus.invalid/');
  await page.setContent('<!doctype html><meta charset="utf-8"><html lang="sk"><body class="nexus-console"><div id="nx-repo" class="nx-terminal-panel nx-repo-panel"><h2>Repozitár projektu</h2><div id="workspace"></div></div></body></html>');
  await page.evaluate(()=>document.documentElement.dataset.theme='dark');
  await page.addStyleTag({path:path.join(assets,'style.css')});
  await page.addStyleTag({path:path.join(assets,'first-chat.css')});
  await page.addStyleTag({path:path.join(assets,'repository-panel.css')});
  await page.addStyleTag({content:'#nx-repo{inset:0; width:auto;}'});
  await page.addScriptTag({path:path.join(assets,'nexus-menu.js')});
  await page.addScriptTag({path:path.join(assets,'repository-panel.js')});
  await page.evaluate(async ({local,remote,bundle})=>{
    const projects=[{id:1,name:'Portál Nexus',threads:[21]},{id:2,name:'Príručka',threads:[]}];
    window.calls=[];
    async function request(url, payload) {
      if(url==='/project-repository' && !payload)return {projects,release:{source:'/source'}};
      const id=payload?.project??Number(new URL(url,'https://nexus.invalid').searchParams.get('project'));
      const project=projects.find(p=>p.id===id);
      if(!project)throw Error('Chybná väzba projektu');
      if(payload) {
        window.calls.push(payload);
        if(window.failOnce){window.failOnce=false;throw Object.assign(Error('stale'),{code:'stale_repository',status:409});}
        if(window.failCode){const code=window.failCode;window.failCode=null;throw Object.assign(Error('rejected'),{code,status:409});}
        if(payload.action==='export_bundle'){
          if(window.delayExport)await new Promise(resolve=>window.finishExport=resolve);
          return {project,git:{...bundle,...window.badBundle}};
        }
        if(payload.action==='diff'){
          if(window.delayDiff)await new Promise(resolve=>window.finishDiff=resolve);
          return {project,git:{path:payload.path,staged:payload.staged,diff:'- pôvodný riadok\n+ nový riadok\n'+'+'.repeat(1200)}};
        }
        if(payload.action==='commit_detail')return {project,git:{hash:payload.hash,files:[{path:'src/zobrazenie.js',status:'M'}],diff:'+ kontrola commitu'}};
        if(payload.action==='stage'){const row=local.changes.find(r=>r.path===payload.path);row.index='M';row.worktree=' ';}
        if(payload.action==='commit'){local.changes=local.changes.filter(r=>r.index!=='A' && r.index!=='M');local.commits.unshift({hash:local.head,subject:payload.message,date:'2026-12-08'});}
        if(payload.action==='branch_create')local.branches.push({name:payload.branch,head:local.head});
        if(payload.action==='branch_switch')local.branch=payload.branch;
        if(payload.action==='add_file')local.changes.push({path:payload.path,index:'?',worktree:'?'});
        if(payload.action==='update_file')local.changes.push({path:payload.path,index:' ',worktree:'M'});
        if(payload.action==='github_draft_pr')remote.pull_requests.push({number:18,title:payload.title,url:'https://github.com/example/portal/pull/18',draft:true});
        local.revision='rev'+window.calls.length;
      }
      if(id===2) return {project,git:{initialized:false,branch:null,revision:'new'},github:{connected:false}};
      return {project,git:{...local,...window.localOverride},github:window.overrideRemote?window.remoteOverride:remote};
    }
    window.view=createRepositoryPanel(document.getElementById('workspace'),request,()=>true,()=>{});
    await window.view.open(21);
  },{local:git,remote:gh,bundle});
}
async function exercise(browser,width) {
  const page=await browser.newPage();
  const errors=[];page.on('pageerror',err=>errors.push(err.message));
  try{
    await setup(page,width);
    const ui=page.locator('#nx-repo');
    const btn=name=>ui.getByRole('button',{name,exact:true});
    const calls=()=>page.evaluate(()=>window.calls);
    assert.equal(await ui.getByLabel('Projekt',{exact:true}).inputValue(),'1');
    const image=async area=>{if(process.env.NEXUS_SHOTS){
      await fs.mkdir(process.env.NEXUS_SHOTS,{recursive:true});
      await ui.screenshot({path:path.join(process.env.NEXUS_SHOTS,'git-'+area+'-sk-'+width+'.png')});
    }};
    const safeWidth=async()=>assert(await ui.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && document.documentElement.scrollWidth<=innerWidth+1));
    const metric=ui.locator('.repo-metric');
    assert(await ui.getByRole('heading',{name:'Repozitár projektu'}).isVisible());
    assert(await btn('Lokálny Git').evaluate(e=>e.querySelector('svg').isEqualNode(window.NexusMenu.icon('branch'))));
    assert(await btn('GitHub').evaluate(e=>e.querySelector('svg').isEqualNode(window.NexusMenu.icon('globe'))));
    const sync=async()=>{await btn('Obnoviť').click();await btn('Lokálny Git').waitFor();};
    const setState=async(local,hasRemote=false,remote=null)=>{
      await page.evaluate(([local,r,val])=>{window.localOverride=local;window.overrideRemote=r;window.remoteOverride=val;},[local,hasRemote,remote]);await sync();
    };
    assert.match(await ui.locator('.repo-summary').textContent(),/feature/);assert.match(await metric.textContent(),/Pridané riadky 24, odstránené riadky 7/);
    assert(await ui.getByRole('heading',{name:'Lokálny Git',exact:true}).isVisible());
    assert.equal(await btn('Odoslať vetvu na GitHub').count(),0);
    await safeWidth();await image('local');
    for(const theme of ['light','dark','hc']){
      await page.evaluate(t=>{document.documentElement.dataset.theme=t;},theme);
      const contrasts=await metric.locator('.repo-added,.repo-deleted').evaluateAll(nodes=>nodes.map(el=>{
        const luminance=color=>color.match(/[\d.]+/g).slice(0,3).map(Number).map(v=>{
          v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4;
        }).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
        const style=getComputedStyle(el),f=luminance(style.color),b=luminance(style.backgroundColor);
        return (Math.max(f,b)+.05)/(Math.min(f,b)+.05);
      }));
      assert(contrasts.length===2 && contrasts.every(v=>v>=4.5),theme+' text contrast '+contrasts);
    }
    await page.emulateMedia({forcedColors:'active'});await safeWidth();
    await page.emulateMedia({forcedColors:'none'});await page.evaluate(()=>document.documentElement.dataset.theme='dark');
    await btn('GitHub').click();assert.equal(await btn('Zmeny').count(),0);
    assert(await ui.getByRole('heading',{name:'GitHub',exact:true}).isVisible());
    await safeWidth();await image('github');
    const sectionPr=ui.locator('section.repo-card').filter({has:page.getByRole('heading',{name:'Pull requesty',exact:true})});
    const privateGrant={...gh,state:'private',created_pr:{number:91,url:'https://github.com/example/portal/pull/91'},
      capabilities:{...gh.capabilities,list_pr:false,push:true,draft_pr:false}};
    await setState({},true,privateGrant);
    assert(await sectionPr.getByText('Projekt nemá oprávnenie na čítanie pull requestov v tomto súkromnom repozitári.').isVisible());
    assert.equal(await sectionPr.getByText('Žiadne otvorené pull requesty.').count(),0);
    assert.equal(await sectionPr.getByRole('link').count(),0);
    assert.equal(await sectionPr.getByText(/Spresniť vyhľadávanie|#91|Koncept/).count(),0);
    assert(await ui.getByRole('link',{name:'Otvoriť na GitHube',exact:true}).isVisible());
    assert(await btn('Odoslať vetvu na GitHub').isEnabled());
    await btn('Odoslať vetvu na GitHub').click();await btn('Zrušiť').click();
    assert.equal(await btn('Vytvoriť koncept na GitHube').count(),0);
    assert.equal(await ui.getByLabel('Názov pull requestu').count(),0);await safeWidth();
    await image('github-bez-pr');
    await setState({},true,{...privateGrant,capabilities:{...privateGrant.capabilities,draft_pr:true}});
    assert.equal(await ui.getByLabel('Názov pull requestu').count(),0);
    await setState({},true,{...privateGrant,capabilities:{...privateGrant.capabilities,list_pr:true,draft_pr:true}});
    assert(await ui.getByLabel('Názov pull requestu').isVisible());assert.match(await sectionPr.textContent(),/Spresniť vyhľadávanie/);
    for(const [code,reason] of [['github_remote_forbidden','GitHub odmietol načítanie'],['github_rate_limited','obmedzil počet požiadaviek'],
      ['github_remote_unavailable','momentálne nedá načítať']]){
      for(const rows of [[],gh.pull_requests]){
        await setState({},true,{...privateGrant,capabilities:{...privateGrant.capabilities,list_pr:true,draft_pr:true},
          pull_requests:rows,pull_requests_error:code});
        assert(await sectionPr.getByText(reason,{exact:false}).isVisible());
        assert.equal(await sectionPr.getByText(/Žiadne otvorené|Spresniť vyhľadávanie|#91|Koncept/).count(),0);
        assert.equal(await sectionPr.getByRole('link').count(),0);assert.equal(await ui.getByLabel('Názov pull requestu').count(),0);
        assert(await ui.getByRole('link',{name:'Otvoriť na GitHube',exact:true}).isVisible());
        assert(await btn('Odoslať vetvu na GitHub').isEnabled());
      }
      await btn('Odoslať vetvu na GitHub').click();await btn('Zrušiť').click();
    }
    await setState({},true,{...privateGrant,capabilities:{...privateGrant.capabilities,list_pr:true},pull_requests:[],created_pr:null});
    assert(await sectionPr.getByText('Žiadne otvorené pull requesty.').isVisible());
    assert.equal(await ui.getByLabel('Názov pull requestu').count(),0);
    await setState({},true,{...privateGrant,capabilities:{...privateGrant.capabilities,list_pr:true},pull_requests:null});
    assert(await sectionPr.getByText('Zoznam pull requestov nie je dostupný.').isVisible());
    assert.equal(await sectionPr.getByRole('link').count(),0);
    await setState({},true,{...privateGrant,state:'unavailable',capabilities:{...privateGrant.capabilities,list_pr:true,push:false}});
    assert(await sectionPr.getByText('Zoznam pull requestov nie je dostupný.').isVisible());
    assert.equal(await sectionPr.getByRole('link').count(),0);
    await setState({});

    await ui.getByRole('button',{name:/Otvoriť lokálne vetvy/}).click();
    assert.equal(await btn('Vetvy').getAttribute('aria-pressed'),'true');assert(await btn('Vetvy').evaluate(e=>e===document.activeElement));
    await btn('Zmeny').click();
    await setState({head_state:'detached',branch:null,diff_stats:{added:900,deleted:10,complete:false,binary_files:2}},true,
      {state:'unavailable',connected:null,error:'github_binding_unavailable',capabilities:{}});
    assert.match(await ui.locator('.repo-summary').textContent(),/Mimo vetvy/);assert.equal(await metric.locator('.repo-added').count(),0);
    assert.match(await metric.textContent(),/binárne súbory 2/);assert(await btn('Zmeny').isVisible());
    await btn('GitHub').click();assert.match(await ui.locator('.repo-body').textContent(),/sa nedá načítať/);
    assert.equal(await btn('Pripojiť GitHub').count(),0);assert.equal(await btn('Odpojiť').count(),0);
    await btn('Lokálny Git').click();
    await setState({head_state:'unborn',head:null,diff_stats:null},true,{connected:false,state:'disconnected'});
    assert.match(await ui.locator('.repo-summary').textContent(),/Bez prvého commitu/);assert.equal(await metric.locator('.repo-added').count(),0);
    await btn('GitHub').click();assert(await btn('Pripojiť GitHub').isVisible());
    await setState({head_state:'uninitialized',initialized:false,branch:null,head:null},true,{connected:false,state:'local_repo_required'});
    assert(await btn('Vytvoriť lokálny repozitár').isVisible());
    await btn('Lokálny Git').click();assert(await btn('Vytvoriť lokálny repozitár').isVisible());
    await setState({diff_stats:{added:0,deleted:0,complete:true,binary_files:0}},true,null);
    assert.match(await metric.textContent(),/Pridané riadky 0, odstránené riadky 0/);
    await btn('GitHub').click();assert.equal(await btn('Pripojiť GitHub').count(),0);
    await setState({},true,{...gh,state:'unavailable',capabilities:{}});assert(await btn('Obnoviť z GitHubu').isVisible());assert.equal(await btn('Odoslať vetvu na GitHub').count(),0);
    await btn('Lokálny Git').click();await setState({});
    const commitDraft=ui.getByLabel('Správa commitu');await commitDraft.fill('Zachovaný lokálny koncept');
    await btn('GitHub').click();await ui.getByLabel('Názov pull requestu').fill('Zachovaný návrh PR');
    await btn('Lokálny Git').click();assert.equal(await commitDraft.inputValue(),'Zachovaný lokálny koncept');
    await btn('GitHub').click();assert.equal(await ui.getByLabel('Názov pull requestu').inputValue(),'Zachovaný návrh PR');
    await btn('Lokálny Git').click();
    const working=ui.locator('li').filter({hasText:'src/zobrazenie.js'});
    await working.getByRole('button',{name:'Rozdiel'}).click();
    assert.match(await ui.locator('pre').textContent(),/nový riadok/);
    assert(await ui.evaluate(el=>el.contains(document.activeElement)));
    assert(await ui.evaluate(el=>el.scrollWidth <= el.clientWidth+1 && document.documentElement.scrollWidth <= innerWidth+1));
    await working.getByRole('button',{name:'Pripraviť',exact:true}).click();
    await ui.getByLabel('Správa commitu').fill('Kontrola nového rozhrania');
    await page.evaluate(()=>window.failOnce=true);
    await btn('Vytvoriť commit').click();
    assert.match(await ui.getByRole('status').textContent(),/Obnov údaje/);
    assert.equal(await ui.getByLabel('Správa commitu').inputValue(),'Kontrola nového rozhrania');
    const attempts=(await calls()).length;
    await btn('Obnoviť').click();
    assert.equal((await calls()).length,attempts);
    await btn('Vytvoriť commit').click();
    await btn('História').click();
    assert.match(await ui.locator('ol').textContent(),/Kontrola nového rozhrania/);
    await btn('Zobraziť zmeny').first().click();assert.match(await ui.locator('pre').first().textContent(),/kontrola commitu/);
    await btn('Vetvy').click();await ui.getByLabel('Názov novej vetvy').fill('uprava');
    await btn('Vytvoriť vetvu').click();
    await ui.locator('li').filter({hasText:'uprava'}).getByRole('button',{name:'Prepnúť'}).click();
    assert.match(await ui.locator('.repo-summary').textContent(),/uprava/);
    const exportBtn=btn('Stiahnuť Git bundle');let downloads=0;page.on('download',()=>downloads++);
    await exportBtn.click();await btn('Zrušiť').click();assert(!(await calls()).some(p=>p.action==='export_bundle'));
    await exportBtn.click();
    const [download]=await Promise.all([page.waitForEvent('download'),btn('Potvrdiť').click()]);
    assert.equal(download.suggestedFilename(),'nexus-projekt-1-'+head+'.bundle');
    const downloaded=await fs.readFile(await download.path());
    assert.deepEqual(downloaded,Buffer.from(bundle.content_base64,'base64'));
    assert.equal(createHash('sha256').update(downloaded).digest('hex'),bundle.sha256);
    assert.deepEqual(Object.keys((await calls()).at(-1)).sort(),['action','project','revision']);
    assert.match(await ui.getByRole('status').textContent(),new RegExp(bundle.sha256));
    const another=Buffer.from(bundle.content_base64,'base64');
    another.write('inyref',another.indexOf('refs/heads/uprava')+'refs/heads/'.length,'ascii');
    for(const bad of [{sha256:'0'.repeat(64)},{head:'0'.repeat(40)},{size:16777217},
      {content_base64:another.toString('base64'),sha256:createHash('sha256').update(another).digest('hex')}]){

      await page.evaluate(b=>window.badBundle=b,bad);
      await exportBtn.click();await btn('Potvrdiť').click();
      await ui.getByRole('status').filter({hasText:'Súbor nebol stiahnutý.'}).waitFor();assert.equal(downloads,1);
    }
    await page.evaluate(()=>{window.badBundle=null;window.delayExport=true;});
    await exportBtn.click();await btn('Potvrdiť').click();
    await ui.getByLabel('Projekt',{exact:true}).selectOption('2');
    await page.evaluate(async()=>{window.finishExport();await new Promise(resolve=>setTimeout(resolve,25));});
    assert.equal(downloads,1);assert.equal(await exportBtn.count(),0);
    await ui.getByLabel('Projekt',{exact:true}).selectOption('1');await btn('GitHub').click();
    await btn('Odoslať vetvu na GitHub').click();await btn('Zrušiť').click();
    assert(!(await calls()).some(p=>p.action==='github_push'));
    await page.evaluate(()=>window.failCode='github_commit_not_approved');
    await btn('Odoslať vetvu na GitHub').click();await btn('Potvrdiť').click();
    assert.match(await ui.getByRole('status').textContent(),/brána zatiaľ neschválila tento commit/);
    assert.equal((await calls()).filter(p=>p.action==='github_push').length,1);
    await ui.getByLabel('Názov pull requestu').fill('Zlepšiť ovládanie');
    await btn('Vytvoriť koncept na GitHube').click();await btn('Potvrdiť').click();
    const pr=(await calls()).at(-1);assert.equal(pr.action,'github_draft_pr');assert.equal(pr.expected_head,head);
    assert.equal(pr.expected_branch,'uprava');assert.equal(pr.expected_repository,'example/portal');
    assert.match(await ui.getByRole('link',{name:/#18/}).getAttribute('href'),/github\.com\/example/);
    await btn('Lokálny Git').click();await btn('Zmeny').click();
    await ui.locator('input[type=file]').setInputFiles({name:'postup.txt',mimeType:'text/plain',buffer:Buffer.from('QA')});
    await btn('GitHub').click();await btn('Lokálny Git').click();
    assert.match(await ui.locator('.repo-selected-file').textContent(),/postup.txt/);
    await btn('Uložiť súbor').click();
    await ui.getByText('Súbor je v pracovnom strome.',{exact:true}).waitFor();
    const upload=(await calls()).at(-1);assert.equal(upload.content_base64,'UUE=');assert.equal(upload.path,'postup.txt');
    await ui.getByLabel('Spôsob uloženia').selectOption('update_file');
    await ui.locator('input[type=file]').setInputFiles({name:'aktualne.txt',mimeType:'text/plain',buffer:Buffer.from('updated')});
    await ui.getByLabel('Cesta v repozitári').fill('tracked.txt');
    await btn('Uložiť súbor').click();await btn('Potvrdiť').click();
    assert.equal((await calls()).at(-1).action,'update_file');
    assert.equal((await calls()).at(-1).path,'tracked.txt');
    assert(await ui.evaluate(el=>el.scrollWidth <= el.clientWidth+1));
    await page.evaluate(()=>{window.delayDiff=true;});
    await ui.locator('li').filter({hasText:'postup.txt'}).getByRole('button',{name:'Rozdiel'}).click();
    await ui.getByLabel('Projekt',{exact:true}).selectOption('2');
    await page.evaluate(()=>window.finishDiff());
    assert.equal(await btn('Vytvoriť lokálny repozitár').count(),1);
    assert.equal(await ui.locator('pre').count(),0);
    assert.equal(await ui.locator('li').filter({hasText:'postup.txt'}).count(),0);
    await page.evaluate(async()=>{window.view.close();await window.view.open(999);});
    assert.equal(await ui.getByLabel('Projekt',{exact:true}).inputValue(),'');
    assert.equal(await ui.locator('.repo-detail h3').count(),0);
    assert.deepEqual(errors,[]);
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  try{for(const width of [320,390,1280])await exercise(browser,width);}
  finally{await browser.close();}
  console.log('PASS Chrome 320/390/1280: private push without PR access, empty vs unavailable PR list, explicit forbidden/rate-limit/outage for PRs without blocking push or exposing stale data, separate local and remote areas, detached/unborn/uninitialized, complete/incomplete stats, unavailable GitHub, retained form and file drafts, local revisions, file create/update, commit details, long diff, branches, verified Git bundle download and cancellation, remote confirmation, draft PR, stale response isolation.');
})().catch(err=>{console.error(err);process.exitCode=1;});
