// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
window.createRepositoryPanel = function (host, request, visible, paintRelease) {
  const endpoint = '/project-repository';
  const views = {changes:'Zmeny', history:'História', branches:'Vetvy'};
  const statusLabels = {M:'Upravené', A:'Pridané', D:'Odstránené', R:'Premenované', C:'Skopírované',
    T:'Zmenený typ', U:'Konflikt', '?':'Nové'};
  let generation = 0, project = null, projects = [], git = null, github = null;
  let view = 'changes', loading = false, busy = false, readingDetail = false, diff = null, commitDetail = null, thread = null;
  let area='local', selectedFile=null, drafts = {}, confirmAction = null, catalogLoaded = false;
  const node = (parent, tag, text='', cls='') => {
    const el = document.createElement(tag); el.textContent = text;
    if (cls) el.className = cls;
    parent.append(el); return el;
  };
  const data = (parent, tag, text, cls='') => {
    const el = node(parent, tag, text, cls); el.dataset.userContent = ''; el.dir = 'auto'; return el;
  };
  function mark(parent,key) {
    const icon=window.NexusMenu?.icon(key);if(icon)parent.prepend(icon);
  }
  function button(parent, label, fn, cls='', key=label) {
    const b = node(parent, 'button', label, cls); b.type = 'button'; b.dataset.key = key;
    b.disabled = busy || loading;
    b.addEventListener('click', fn); return b;
  }
  function section(parent, title) {
    const el = node(parent,'section','','repo-card'); node(el,'h4',title); return el;
  }
  function field(parent, label, key, initial='', type='text') {
    const wrap = node(parent,'label','','repo-field');
    node(wrap,'span',label);
    const input = node(wrap,'input'); input.type=type; input.dataset.key=key;
    input.disabled=busy || loading; input.autocomplete='off';
    if (type !== 'file') {
      input.value=drafts[key]??initial;
      input.addEventListener('input',()=>{drafts[key]=input.value;});
    }
    return input;
  }
  function githubLink(parent, href, label, repository) {
    if (!href) return;
    let url; try { url = new URL(href); } catch { return; }
    const prefix = '/' + repository.toLowerCase();
    const path = url.pathname.toLowerCase();
    if (url.origin !== 'https://github.com' || url.username || url.password ||
        !(path === prefix || path.startsWith(prefix + '/'))) return;
    const a = node(parent,'a',label,'repo-link'); a.href=url.href;
    a.target='_blank'; a.rel='noopener noreferrer';
  }
  const controls = node(host,'div','','repo-projectbar');
  const pickerLabel=node(controls,'label','','repo-field');
  node(pickerLabel,'span','Projekt'); const picker=node(pickerLabel,'select');picker.setAttribute('aria-label','Projekt');
  controls.setAttribute('role','group');controls.setAttribute('aria-label','Pracovná kópia projektu');
  const summary=node(controls,'div','','repo-summary');summary.dir='auto';
  const refresh=button(controls,'Obnoviť',()=>open(thread,project),'repo-secondary');
  const notice=node(host,'p','','repo-notice'); notice.setAttribute('role','status');
  notice.setAttribute('aria-live','polite');notice.tabIndex=-1;
  const detail=node(host,'div','','repo-detail');
  function say(message, error=false) {
    notice.textContent=message;
    notice.classList.toggle('repo-error',error);
  }
  function fresh(id) { return id === generation && visible(); }
  function reset() { git=null; github=null; diff=null; commitDetail=null; busy=false; readingDetail=false; confirmAction=null; drafts={};selectedFile=null;area='local';view='changes'; }
  function pickOptions() {
    picker.replaceChildren();
    const prompt=node(picker,'option','Vyber projekt'); prompt.value='';
    for (const p of projects) { const opt=data(picker,'option',p.name); opt.value=String(p.id); }
    picker.value=project===null?'':String(project);
  }
  async function open(currentThread, keep=null) {
    const id=++generation;
    thread=currentThread;
    // Explicit refresh keeps the current project and its drafts. Opening a different chat
    // always resolves the catalog again and never inherits an ambiguous project's selection.
    if (keep===null) {reset();project=null;projects=[];pickOptions();}
    loading=true;catalogLoaded=false;say('Načítavam projekty…');render();
    try {
      const result=await request(endpoint);
      if (!fresh(id)) return;
      if (!Array.isArray(result.projects)) throw Error('Neplatný zoznam projektov.');
      paintRelease(result.release);
      projects=result.projects.filter(p=>Number.isSafeInteger(p.id) && p.id>0 && typeof p.name==='string');
      const bound=projects.filter(p=>Array.isArray(p.threads) && p.threads.includes(thread));
      const next=projects.find(p=>p.id===keep)?.id ?? (bound.length===1 ? bound[0].id : null);
      if (project!==next) reset();
      project=next;catalogLoaded=true;pickOptions();
      if (project!==null) await read(id);
      else {loading=false;say(projects.length?'Vyber projekt, ktorého súbory chceš verziovať.':'V Nexuse zatiaľ nie je dostupný projekt.');render();}
    } catch (err) {
      if (fresh(id)) {git=null;github=null;loading=false;say(errorText(err),true);render();}
    }
  }
  function accept(result) {
    if (result?.project?.id!==project || typeof result.git?.initialized!=='boolean') throw Error('Stav repozitára nezodpovedá vybranému projektu.');
    git=result.git;
    const remote=result.github;
    const known=remote?.connected===false || (remote?.connected===true && typeof remote.repository==='string' && remote.repository.length>0);
    const unreadable=remote?.connected===null && remote.state==='unavailable' && remote.error==='github_binding_unavailable';
    github=known || unreadable?remote:null;
  }
  async function read(id) {
    loading=true;say('Načítavam repozitár…');render();
    try {
      const result=await request(endpoint+'?project='+encodeURIComponent(project));
      if (!fresh(id)) return;
      accept(result);diff=null;commitDetail=null;say('');
    } catch (err) { if (fresh(id)) {git=null;github=null;say(errorText(err),true);} }
    finally {if(fresh(id)){loading=false;render();}}
  }
  picker.addEventListener('change',()=>{
    const id=++generation;reset();project=Number(picker.value)||null;
    if (project===null) {say('Vyber projekt.');render();return;}
    void read(id);
  });
  function errorText(err) {
    const errors = {
      first_commit_required:'Najprv vytvor prvý commit.',
      detached_head:'Pred exportom vyber pomenovanú lokálnu vetvu.',
      bundle_too_large:'Celá história vetvy prekračuje limit 16 MiB pre stiahnutie v portáli.',
      bundle_incomplete_history:'Repozitár neobsahuje úplnú pôvodnú históriu tejto vetvy. Pred exportom over jej úplnosť.',
      bundle_generation_failed:'Git nedokázal vytvoriť úplný balík v dostupných limitoch.',
      git_timeout:'Git nestihol dokončiť operáciu. Obnov údaje a skontroluj stav repozitára.',
      stale_repository:'Medzitým sa zmenila vetva alebo pripravené súbory. Obnov údaje a skontroluj zmeny.',
      github_local_state_changed:'Lokálna vetva sa medzitým zmenila. Obnov údaje pred synchronizáciou.',
      github_connection_changed:'Prepojenie projektu sa zmenilo. Obnov údaje a skontroluj repozitár.',
      working_tree_not_clean:'Pred prepnutím vetvy ulož rozpracované zmeny do commitu.',
      github_worktree_dirty:'Pred aktualizáciou vetvy ulož rozpracované zmeny do commitu.',
      github_not_fast_forward:'História vetiev sa rozišla. Aktualizácia bez zlúčenia nie je možná.',
      github_remote_branch_unavailable:'Zodpovedajúca vzdialená vetva nie je dostupná.',
      invalid_github_repository:'Zadaj vlastníka a názov repozitára v tvare organizácia/projekt.',
      github_publish_unconfirmed:'Výsledok zverejnenia nie je potvrdený. Pred ďalším pokusom over stav na GitHube.',
      github_write_authorization_required:'GitHub pre tento projekt nepovolil zápis.',
      github_read_authorization_required:'Projekt nemá oprávnenie na čítanie tohto repozitára GitHubu.',
      github_operation_not_granted:'Projekt nemá oprávnenie na túto operáciu. Správca môže skontrolovať priradenie GitHub App.',
      github_commit_not_approved:'Serverová brána zatiaľ neschválila tento commit. Over jeho presný odtlačok v existujúcom procese vydania.',
      github_approved_mirror_required:'Serverová brána nemá schválené zrkadlo pre tento projekt. Skontroluj priradenie repozitára.',
      github_broker_unavailable:'Pripojenie projektu k serverovej bráne GitHubu nie je dostupné. Skontroluj stav brány.',
      github_repository_size_limit:'Tento repozitár prekračuje limit 256 MiB na stiahnutie v portáli. Obsah môžeš prezerať na GitHube.',
      github_bounded_fetch_failed:'Prenos referencií sa nedokončil. Skontroluj spojenie a veľkosť prenášaných zmien.',
      github_pack_limit:'Prenášaný balík zmien prekračuje limit 16 MiB.',
      github_head_not_published:'Pred vytvorením návrhu zverejni príslušný commit projektovej vetvy na GitHube.',
      github_open_pr_conflict:'Pre túto vetvu už môže existovať otvorený pull request. Obnov zoznam na GitHube.',
      github_vault_lease_unavailable:'Brána nezískala dočasné oprávnenie na GitHub. Správca môže overiť priradenie projektu.',
      github_central_lease_expired:'Platnosť dočasného oprávnenia vypršala. Pred ďalším pokusom over stav na GitHube.',
      github_invalid_draft:'Skontroluj názov návrhu a vyber inú cieľovú vetvu ako zdrojovú.',
      invalid_file_size:'Súbor prekračuje povolenú veľkosť 512 KiB alebo neobsahuje platné údaje.',
      repository_request_too_large:'Táto požiadavka je príliš veľká. Pre nahratie súboru platí limit 512 KiB.',
      file_too_large_to_stage:'Súbor prekračuje limit pre prípravu commitu.',
      invalid_branch:'Git tento názov vetvy nepovoľuje.', branch_already_exists:'Takáto vetva už existuje.',
      file_already_exists:'Na tejto ceste už súbor existuje. Pre sledovaný súbor vyber aktualizáciu.',
      tracked_file_required:'Na tejto ceste sa nenašiel sledovaný súbor.',
      protected_repository_content:'Operácia bola zastavená pre chránený obsah.',
      protected_repository_path:'Táto cesta je chránená.',file_ignored:'Git tento súbor podľa pravidiel ignoruje.',
      repository_busy:'Repozitár práve spracúva inú operáciu. Obnov údaje o chvíľu.',
      git_unavailable:'Na tomto zariadení nie je dostupný Git.'
    };
    if(Object.hasOwn(errors,err?.code))return errors[err.code];
    if(err?.status===409) return 'Stav repozitára sa zmenil alebo operáciu blokuje konflikt. Obnov údaje a skontroluj zmeny.';
    if(err?.status===403 || err?.status===401) return 'K tomuto repozitáru alebo úkonu nemáš prístup.';
    return err?.message && !/fetch|json|unexpected|http|network|failed/i.test(err.message)
      ? err.message : 'Repozitár sa nepodarilo načítať. Skontroluj spojenie a obnov údaje.';
  }
  // Only a full, matching branch bundle is offered for local download. Nothing is published.
  async function downloadBundle(result, expected, id) {
    const item=result?.git;
    const invalid=()=>new Error('Export nezodpovedá vybranému projektu, vetve alebo commitu. Súbor nebol stiahnutý.');
    if(result?.project?.id!==expected.project || item?.branch!==expected.branch || item?.head!==expected.head ||
        !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(item.head) || !/^[0-9a-f]{64}$/.test(item.sha256) ||
        !Number.isSafeInteger(item.size) || item.size<1 || item.size>16*1024*1024 || typeof item.content_base64!=='string' ||
        item.content_base64.length!==4*Math.ceil(item.size/3)) throw invalid();
    if(!window.crypto?.subtle)throw Error('Overenie SHA-256 vyžaduje zabezpečené spojenie s portálom. Súbor nebol stiahnutý.');
    let raw;try{raw=atob(item.content_base64);}catch{throw invalid();}
    if(raw.length!==item.size)throw invalid();
    const bytes=new Uint8Array(raw.length);for(let n=0;n<raw.length;n++)bytes[n]=raw.charCodeAt(n);
    const digest=await crypto.subtle.digest('SHA-256',bytes);
    if(!fresh(id))return;
    const hex=Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,'0')).join('');
    if(hex!==item.sha256)throw Error('Kontrolný súčet SHA-256 sa nezhoduje. Súbor nebol stiahnutý.');
    // Read only the UTF-8 header. The binary pack never enters the DOM.
    const cap=Math.min(bytes.length,8192);
    let end=0;while(end+1<cap && !(bytes[end]===10 && bytes[end+1]===10))end++;
    if(end+1>=cap || bytes[end+2]!==80 || bytes[end+3]!==65 || bytes[end+4]!==67 || bytes[end+5]!==75)throw invalid();
    let lines;try{lines=new TextDecoder('utf-8',{fatal:true}).decode(bytes.subarray(0,end)).split('\n');}catch{throw invalid();}
    if(!/^# v[23] git bundle$/.test(lines.shift()))throw invalid();
    const refs=lines.filter(line=>!line.startsWith('@'));
    if(refs.length!==1 || refs[0]!==item.head+' refs/heads/'+item.branch)throw invalid();
    const url=URL.createObjectURL(new Blob([bytes],{type:'application/octet-stream'}));
    const a=document.createElement('a');a.download='nexus-projekt-'+expected.project+'-'+item.head+'.bundle';a.href=url;
    try{host.append(a);a.click();}finally{a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
    say('Súbor bol odovzdaný prehliadaču na stiahnutie. SHA-256 '+hex);
  }
  // Only the visible project can issue a write. The matching revision goes with the
  // user's selection and nothing is retried automatically on a stale or uncertain result.
  async function run(action, fields={}, success='', clearKey=null) {
    if (!git || !project || !visible() || loading || busy) return;
    const id=generation;
    const inside=host.contains(document.activeElement);
    const returnKey=confirmAction?.opener || document.activeElement?.dataset.key;
    const expected={project,branch:git.branch,head:git.head};
    const args={project,action,revision:git.revision,...fields};
    if(action.startsWith('github_')) {
      if(typeof github?.connected!=='boolean' || github.error==='github_binding_unavailable')return;
      args.expected_repository=github.repository??null;
      args.expected_branch=git.branch;args.expected_head=git.head;
    }
    busy=true;readingDetail=action==='diff' || action==='commit_detail' || action==='export_bundle';confirmAction=null;say('Spracúvam…');
    if(inside)notice.focus({preventScroll:true});
    render();
    try {
      const result=await request(endpoint,args);
      if (!fresh(id)) return;
      if(action==='export_bundle'){await downloadBundle(result,expected,id);return;}
      if (action==='diff') {
        const got=result.git;
        if(result.project?.id!==project || got?.path!==args.path || got.staged!==args.staged || typeof got.diff!=='string')
          throw Error('Porovnanie nezodpovedá vybranému súboru.');
        diff=got;
      } else if (action==='commit_detail') {
        const got=result.git;
        if(result.project?.id!==project || got?.hash!==args.hash || !Array.isArray(got.files) || typeof got.diff!=='string')
          throw Error('Detail nezodpovedá vybranému commitu.');
        commitDetail=got;
      } else {
        // The API may return only the changed side after a mutation.
        if(result.project?.id!==project) throw Error('Odpoveď patrí inému projektu.');
        if(action.startsWith('github_') ? typeof result.github?.connected!=='boolean' : typeof result.git?.initialized!=='boolean')
          throw Error('Chýba výsledok operácie.');
        if(typeof result.git?.initialized==='boolean') git=result.git;
        if(typeof result.github?.connected==='boolean') github=result.github;
        diff=null;commitDetail=null;if(clearKey)delete drafts[clearKey];
        if(clearKey==='uploadPath')selectedFile=null;
        // A branch switch changes GitHub capabilities. Fetch/pull may change local
        // HEAD. Read both projections after any write without ever repeating the write.
        if(typeof result.git?.initialized!=='boolean' || typeof result.github?.connected!=='boolean'){
          const created=github?.created_pr;
          try{
            const current=await request(endpoint+'?project='+encodeURIComponent(project));
            if(!fresh(id))return;
            accept(current);
            if(created && github?.connected===true)github={...github,created_pr:created};
          }catch{
            if(fresh(id)){if(action.startsWith('github_'))git=null;github=null;say((success || 'Úkon bol prijatý.')+' Nový stav sa nepodarilo overiť. Obnov údaje.',true);}
            return;
          }
        }
      }
      if(action==='github_refresh' && !['private','public'].includes(github?.state))
        say('GitHub nepotvrdil aktuálne údaje. Skontroluj stav pripojenia.',true);
      else if(action==='github_refresh' && pullListFailure(github))
        say('Repozitár sa obnovil. '+pullListFailure(github),true);
      else say(success);
    } catch (err) {if(fresh(id))say(errorText(err),true);}
    finally {if(fresh(id)){
      const restore=inside && (document.activeElement===notice || document.activeElement===document.body);
      busy=false;readingDetail=false;render();if(restore)restoreFocus(returnKey);
    }}
  }
  function ask(key, message, action) {
    confirmAction={key,message,action,opener:document.activeElement?.dataset.key};render();
    detail.querySelector('[data-key="cancel-confirm"]')?.focus();
  }
  function changes(card) {
    const changes=git.changes || [];
    const staged=changes.filter(row=>row.index && row.index!==' ' && row.index!=='?');
    const work=changes.filter(row=>row.worktree && row.worktree!==' ');
    for (const [label, rows, isStaged] of [['Pracovné zmeny',work,false],['Pripravené na commit',staged,true]]) {
      const block=section(card,label);
      if(!rows.length) node(block,'p',isStaged?'Žiadne pripravené súbory.':'Pracovný strom je čistý.','repo-muted');
      else {
        const list=node(block,'ul','','repo-list');
        for(const row of rows){
          const li=node(list,'li','','repo-entry');
          const identity=node(li,'div','','repo-file');
          data(identity,'code',row.path);
          const code=isStaged?row.index:row.worktree;
          const state=node(identity,'span',statusLabels[code]||'Zmenené','repo-state');
          state.dataset.status=code;
          const ops=node(li,'div','','repo-actions');
          const key=(isStaged?'i:':'w:')+row.path;
          if(row.protected) node(ops,'span','Chránený súbor','repo-muted');
          else {
            button(ops,'Rozdiel',()=>run('diff',{path:row.path,staged:isStaged}),'repo-quiet','diff:'+key);
            button(ops,isStaged?'Odobrať z prípravy':'Pripraviť',()=>run(isStaged?'unstage':'stage',
              {path:row.path},isStaged?'Súbor bol odobratý z prípravy.':'Súbor je pripravený na commit.'),'repo-secondary','stage:'+key);
          }
          if(diff?.path===row.path && diff.staged===isStaged) {
            const preview=node(li,'div','','repo-diff');
            const code=data(preview,'pre',diff.diff || 'Textový rozdiel nie je k dispozícii.');
            code.tabIndex=0;
            if(diff.truncated)node(preview,'p','Zobrazená je iba časť rozdielu.','repo-muted');
            button(preview,'Zavrieť rozdiel',()=>{diff=null;render();detail.querySelectorAll('[data-key]').forEach(el=>{
              if(el.dataset.key==='diff:'+key)el.focus();
            });},'repo-quiet');
          }
        }
      }
      if(isStaged && rows.length) {
        const form=node(block,'form','','repo-form');const input=field(form,'Správa commitu','commit');
        input.required=true;
        const send=node(form,'button','Vytvoriť commit','repo-primary');send.dataset.key='submit-commit';send.type='submit';send.disabled=busy;
        form.onsubmit=e=>{e.preventDefault();if(input.value.trim())void run('commit',{message:input.value.trim()},'Commit bol vytvorený.','commit');};
      }
    }
    const upload=section(card,'Súbor zo zariadenia');
    const form=node(upload,'form','','repo-form');
    const modeLabel=node(form,'label','','repo-field');node(modeLabel,'span','Spôsob uloženia');
    const mode=node(modeLabel,'select');mode.setAttribute('aria-label','Spôsob uloženia');mode.disabled=busy;
    node(mode,'option','Pridať nový súbor').value='add_file';
    node(mode,'option','Aktualizovať sledovaný súbor').value='update_file';
    mode.value=drafts.fileMode || 'add_file';mode.onchange=()=>{drafts.fileMode=mode.value;};
    const file=field(form,'Súbor zo zariadenia (do 512 KiB)','upload','','file');
    const path=field(form,'Cesta v repozitári','uploadPath');path.required=true;file.required=!selectedFile;
    const chosen=node(form,'span','','repo-selected-file repo-muted');
    function showFile(){chosen.replaceChildren();if(selectedFile){node(chosen,'span','Vybraný súbor ');data(chosen,'bdi',selectedFile.name);}}
    showFile();
    file.onchange=()=>{selectedFile=file.files[0]||null;file.required=!selectedFile;showFile();if(file.files[0] && !path.value){path.value=file.files[0].name;drafts.uploadPath=path.value;}};
    const submit=node(form,'button','Uložiť súbor','repo-secondary');submit.dataset.key='submit-file';submit.type='submit';submit.disabled=busy;
    form.onsubmit=async e=>{
      e.preventDefault(); const f=file.files[0] || selectedFile, name=path.value.trim(), id=generation;
      if(!f || !name || busy) return;
      if(f.size>524288){say('Súbor prekračuje limit 512 KiB.',true);return;}
      try {
        const bytes=new Uint8Array(await f.arrayBuffer());
        if(!fresh(id)||!form.isConnected)return;
        let binary='';
        for(let i=0;i<bytes.length;i+=8192) binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
        const content={path:name,content_base64:btoa(binary)};
        if(mode.value==='update_file')
          ask('update','Nahradiť obsah sledovaného súboru '+name+' v pracovnom strome?',
            ()=>run('update_file',content,'Obsah súboru bol aktualizovaný.','uploadPath'));
        else await run('add_file',content,'Súbor je v pracovnom strome.','uploadPath');
      } catch {if(fresh(id))say('Súbor sa nepodarilo prečítať.',true);}
    };
  }
  function history(card) {
    const block=section(card,'História aktuálnej vetvy');
    if(!git.commits?.length){node(block,'p','Vetva zatiaľ nemá commit.','repo-muted');return;}
    const list=node(block,'ol','','repo-timeline');
    for(const entry of git.commits) {
      const row=node(list,'li');
      data(row,'strong',entry.subject);
      const meta=node(row,'div','','repo-actions repo-meta');
      const hash=data(meta,'code',entry.hash.slice(0,12));hash.title=entry.hash;
      if(entry.date){const t=node(meta,'time',entry.date);t.dateTime=entry.date;}
      if(commitDetail?.hash!==entry.hash) {
        button(meta,'Zobraziť zmeny',()=>run('commit_detail',{hash:entry.hash}),'repo-quiet','commit:'+entry.hash);continue;
      }
      button(meta,'Skryť zmeny',()=>{commitDetail=null;render();},'repo-quiet','commit:'+entry.hash);
      const box=node(row,'div','','repo-diff');
      const files=node(box,'ul','','repo-list');
      for(const file of commitDetail.files){const li=node(files,'li');data(li,'code',file.path);node(li,'span',' · '+(statusLabels[file.status]||file.status));}
      if(commitDetail.redacted)node(box,'p','Rozdiel obsahuje chránené údaje.','repo-muted');
      else {const patch=data(box,'pre',commitDetail.diff || 'Tento commit nemá zobraziteľný textový rozdiel.');patch.tabIndex=0;}
      if(commitDetail.truncated)node(box,'p','Zobrazená je iba časť zmien.','repo-muted');
    }
  }
  function branches(card) {
    const block=section(card,'Lokálne vetvy');
    const list=node(block,'ul','','repo-list');
    for(const branch of git.branches || []) {
      const row=node(list,'li','','repo-entry');data(row,'code',branch.name);
      if(branch.name===git.branch)node(row,'span','Aktívna vetva','repo-chip');
      else button(row,'Prepnúť',()=>run('branch_switch',{branch:branch.name},'Vetva bola prepnutá.'),
        'repo-secondary','switch:'+branch.name);
    }
    if(!git.head){node(block,'p','Najprv vytvor prvý commit.','repo-muted');return;}
    const form=node(block,'form','','repo-form');
    const input=field(form,'Názov novej vetvy','branch');input.required=true;
    const send=node(form,'button','Vytvoriť vetvu','repo-secondary');send.dataset.key='submit-branch';send.type='submit';send.disabled=busy;
    form.onsubmit=e=>{e.preventDefault();if(input.value.trim())void run('branch_create',{branch:input.value.trim()},'Nová vetva bola vytvorená.','branch');};
    if(git.branch){
      const exportCard=section(card,'Git bundle pre serverovú bránu');
      node(exportCard,'p','Balík obsahuje celú históriu aktívnej vetvy vrátane údajov autorov a starších verzií vymazaných súborov. Pred zdieľaním skontroluj aj tieto údaje. Rozpracované zmeny ani súbory pripravené na commit sa nepribalia. Limit je 16 MiB.','repo-muted');
      button(exportCard,'Stiahnuť Git bundle',()=>ask('export','Stiahnuť históriu vetvy '+git.branch+' po commit '+git.head+' do tohto zariadenia?',
        ()=>run('export_bundle')),'repo-secondary');
    }
  }
  function pullListFailure(snapshot) {
    const code=snapshot?.pull_requests_error;
    if(typeof code!=='string' || !code.trim())return '';
    switch(code){
      case 'github_remote_forbidden':return 'GitHub odmietol načítanie pull requestov.';
      case 'github_rate_limited':return 'GitHub dočasne obmedzil počet požiadaviek. Zoznam pull requestov skús obnoviť neskôr.';
      default:return 'Zoznam pull requestov sa momentálne nedá načítať. Skús ho obnoviť neskôr.';
    }
  }
  function remote(card) {
    const block=section(card,'Pripojenie repozitára');
    if(!github || github.error==='github_binding_unavailable' || github.connected===null ||
       (github.connected===false && github.state==='unavailable')){
      node(block,'p','Uložené prepojenie s GitHubom sa nedá načítať. Lokálny Git je dostupný.','repo-muted');
      button(block,'Znova načítať prepojenie',()=>open(thread,project),'repo-secondary');return;
    }
    if(!github.connected) {
      if(!git.initialized){
        node(block,'p','Projekt zatiaľ nemá lokálny repozitár. Vytvor ho a potom môžeš pripojiť GitHub aj bez prvého commitu.','repo-muted');
        button(block,'Vytvoriť lokálny repozitár',()=>run('init',{},'Lokálny repozitár je pripravený.'),'repo-secondary');return;
      }
      node(block,'p','Zadaj repozitár, ktorý chceš prepojiť s týmto projektom. Prvý lokálny commit sa nevyžaduje.','repo-muted');
      const form=node(block,'form','','repo-form');
      const name=field(form,'Vlastník a názov repozitára','remote');name.placeholder='organizácia/projekt';name.required=true;
      const send=node(form,'button','Pripojiť GitHub','repo-primary');send.dataset.key='submit-connect';send.type='submit';send.disabled=busy;
      form.onsubmit=e=>{e.preventDefault();if(name.value.trim())void run('github_connect',{repository:name.value.trim()},'Pripojenie bolo uložené.','remote');};
      return;
    }
    data(block,'strong',github.repository,'repo-remote-name');
    const states={public:'Verejný repozitár',private:'Súkromný repozitár',private_or_missing:'Súkromný alebo nedostupný repozitár',
      unavailable:'GitHub je momentálne nedostupný.',rate_limited:'GitHub dočasne obmedzil požiadavky.',
      repository_changed:'Identita vzdialeného repozitára sa zmenila.'};
    node(block,'p',states[github.state] || 'Dostupnosť repozitára nie je overená.','repo-muted');
    if(github.updated_at){
      const observed=new Date(github.updated_at);
      if(Number.isFinite(observed.getTime())){
        const line=node(block,'p','Posledná kontrola ','repo-meta');
        const stamp=node(line,'time',observed.toLocaleString(document.documentElement.lang || 'sk'));
        stamp.dateTime=observed.toISOString();
      }
    }
    if(github.fetch_limited)node(block,'p','Repozitár prekračuje limit 256 MiB pre stiahnutie v portáli. Repozitár môžeš otvoriť na GitHube.','repo-muted');
    if(github.default_branch){const label=node(block,'p','Predvolená vetva na GitHube ','repo-meta');data(label,'code',github.default_branch,'repo-chip');}
    if(Number.isInteger(github.ahead) && Number.isInteger(github.behind))
      node(block,'p','Voči vzdialenej vetve: '+github.ahead+' vpredu · '+github.behind+' pozadu.','repo-meta');
    const links=node(block,'div','','repo-actions');
    githubLink(links,github.url,'Otvoriť na GitHube',github.repository);
    const sync=section(card,'Synchronizácia');
    const controls=node(sync,'div','','repo-actions');
    button(controls,'Obnoviť z GitHubu',()=>run('github_refresh',{},'Údaje z GitHubu boli načítané.'),'repo-secondary');
    if(github.capabilities?.fetch)
      button(controls,'Stiahnuť referencie',()=>run('github_fetch',{},'Referencie boli načítané.'),'repo-secondary');
    if(github.capabilities?.pull)
      button(controls,'Aktualizovať lokálnu vetvu',()=>ask('pull','Aktualizovať pracovný strom '+git.branch+' podľa '+github.repository+'?',
        ()=>run('github_pull',{},'Lokálna vetva bola aktualizovaná.')),'repo-secondary');
    const available=github.state==='public' || github.state==='private';
    const listGrant=github.capabilities?.list_pr;
    const mayList=available && (listGrant===true || (github.state==='public' && listGrant===undefined));
    const listFailure=pullListFailure(github);
    const canDraft=mayList && !listFailure && github.capabilities?.draft_pr===true;
    const publish=github.capabilities?.push || canDraft?section(card,'Publikovanie'):null;
    const publishControls=publish?node(publish,'div','','repo-actions'):null;
    if(github.capabilities?.push)
      button(publishControls,'Odoslať vetvu na GitHub',()=>ask('push','Odoslať vetvu '+git.branch+' do '+github.repository+'?',
        ()=>run('github_push',{},'Vetva bola odoslaná.')),'repo-primary');
    button(links,'Odpojiť',()=>ask('disconnect','Odpojiť '+github.repository+' od projektu?',
      ()=>run('github_disconnect',{},'GitHub bol odpojený.')),'repo-quiet');
    const prs=section(card,'Pull requesty');
    // Never render stale PR data after a grant change or outage.
    if(github.state==='private' && listGrant===false){
      node(prs,'p','Projekt nemá oprávnenie na čítanie pull requestov v tomto súkromnom repozitári.','repo-muted');
    }else if(listFailure){
      node(prs,'p',listFailure,'repo-muted');
    }else if(!mayList || !Array.isArray(github.pull_requests)){
      node(prs,'p','Zoznam pull requestov nie je dostupný.','repo-muted');
    }else{
      if(github.pull_requests.length){
        const ul=node(prs,'ul','','repo-list');
        for(const pr of github.pull_requests){
          const li=node(ul,'li','','repo-entry');
          githubLink(li,pr.url,'#'+pr.number+' '+pr.title,github.repository);
          if(pr.draft)node(li,'span','Koncept','repo-chip');
        }
      }else node(prs,'p','Žiadne otvorené pull requesty.','repo-muted');
      const prlinks=node(prs,'div','','repo-actions');
      if(github.created_pr?.url)githubLink(prlinks,github.created_pr.url,'Otvoriť nový pull request #'+github.created_pr.number,github.repository);
      githubLink(prlinks,github.pulls_url,'Pull requesty na GitHube',github.repository);
      githubLink(prlinks,github.compare_url,'Porovnať vetvy na GitHube',github.repository);
    }
    if(canDraft){
      const form=node(publish,'form','','repo-form');
      const title=field(form,'Názov pull requestu','prTitle');title.required=true;
      const base=field(form,'Cieľová vetva','prBase',github.default_branch || '');base.required=true;
      const desc=field(form,'Opis (voliteľné)','prBody');
      const send=node(form,'button','Vytvoriť koncept na GitHube','repo-primary');send.dataset.key='submit-pr';send.type='submit';send.disabled=busy;
      form.onsubmit=e=>{
        e.preventDefault();
        const values={title:title.value.trim(),base:base.value.trim(),body:desc.value.trim()};
        if(values.title && values.base) ask('pr','Vytvoriť koncept v '+github.repository+' z vetvy '+git.branch+' do '+values.base+'?',
          ()=>run('github_draft_pr',values,'Koncept pull requestu bol vytvorený.','prTitle'));
      };
    }
    if(!github.capabilities?.push && !canDraft)
      node(sync,'p','Publikovanie z aktuálnej lokálnej vetvy nie je dostupné.','repo-muted');
  }
  function restoreFocus(key) {
    const target=[...detail.querySelectorAll('[data-key]')].find(el=>key && el.dataset.key===key && !el.disabled);
    (target || detail.querySelector('.repo-nav [aria-pressed=true]:enabled,.repo-switch [aria-pressed=true]:enabled') || (!picker.disabled && picker) || refresh).focus({preventScroll:true});
  }
  function render() {
    const focusKey=detail.contains(document.activeElement)?document.activeElement.dataset.key:null;
    picker.disabled=(busy && !readingDetail) || loading || !projects.length; refresh.disabled=busy || loading;
    detail.replaceChildren(); detail.setAttribute('aria-busy',String(loading || busy));
    summary.replaceChildren();
    if(!catalogLoaded || !git)return;
    const state=git.head_state || (!git.initialized?'uninitialized':!git.head?'unborn':git.branch?'branch':'detached');
    const identity=node(summary,git.initialized?'button':'div','','repo-identity');
    if(git.initialized){
      identity.type='button';identity.disabled=busy||loading;
      const label=state==='detached'?'Mimo vetvy (odpojený HEAD)':git.branch || 'Bez prvého commitu';
      identity.setAttribute('aria-label','Otvoriť lokálne vetvy. '+label+(git.head?' · '+git.head.slice(0,8):''));
      identity.title='Otvoriť lokálne vetvy';
      identity.onclick=()=>{area='local';view='branches';confirmAction=null;say('');render();restoreFocus('view:branches');};
    }
    mark(identity,'branch');
    if(state==='detached')node(identity,'span','Mimo vetvy');
    else if(state==='uninitialized')node(identity,'span','Bez lokálneho repozitára');
    else{
      if(git.branch){node(identity,'span','Vetva','repo-sr');data(identity,'code',git.branch);}
      if(state==='unborn')node(identity,'small','Bez prvého commitu');
    }
    if(git.head){const short=data(identity,'code',git.head.slice(0,8),'repo-hash');short.title=git.head;}
    const stats=git.diff_stats, count=n=>Number.isSafeInteger(n) && n>=0;
    if(git.initialized){
      const metric=node(summary,'div','','repo-metric');
      if(stats?.complete===true && count(stats.added) && count(stats.deleted) && stats.binary_files===0){
        const spoken='Pridané riadky '+stats.added+', odstránené riadky '+stats.deleted+'.';
        node(metric,'span',spoken,'repo-sr');metric.title=spoken+' Sledované súbory oproti poslednému commitu, pred prvým commitom oproti prázdnemu stromu.';
        node(metric,'span','+'+stats.added,'repo-added').setAttribute('aria-hidden','true');
        node(metric,'span','−'+stats.deleted,'repo-deleted').setAttribute('aria-hidden','true');
        node(metric,'small','riadkov').setAttribute('aria-hidden','true');
      }else{
        const reason=stats?.complete===false && count(stats.binary_files) && stats.binary_files>0?
          'Zmenené binárne súbory '+stats.binary_files+'. Úplný počet riadkov nie je dostupný.':'Počet zmenených riadkov nie je dostupný.';
        const note=node(metric,'small',stats?.binary_files>0?'Binárne zmeny':'Riadky nezistené');
        note.title=reason;note.setAttribute('aria-hidden','true');node(metric,'span',reason,'repo-sr');
      }
    }
    const switcher=node(detail,'div','','repo-switch');switcher.setAttribute('role','group');switcher.setAttribute('aria-label','Výber pracovnej plochy');
    for(const [key,label,icon] of [['local','Lokálny Git','branch'],['github','GitHub','globe']]){
      const b=button(switcher,label,()=>{if(area!==key){area=key;confirmAction=null;say('');render();}},'','area:'+key);
      b.setAttribute('aria-pressed',String(area===key));mark(b,icon);
    }
    const sectionLabel=area==='local'?'Lokálny Git':'GitHub';
    const pane=node(detail,'section','','repo-area');pane.setAttribute('aria-label',sectionLabel);
    const heading=node(pane,'div','','repo-heading');node(heading,'h3',sectionLabel);
    node(heading,'p',area==='local'?'Zmeny, commity a vetvy v pracovnej kópii projektu.':'Vzdialený repozitár, synchronizácia a pull requesty.','repo-muted');
    if(area==='local' && git.initialized){
      const nav=node(pane,'div','','repo-nav');nav.setAttribute('role','group');nav.setAttribute('aria-label','Lokálne operácie');
      for(const [key,label] of Object.entries(views)){
        const b=button(nav,label,()=>{view=key;confirmAction=null;render();},'','view:'+key);
        b.setAttribute('aria-pressed',String(view===key));
      }
    }
    const body=node(pane,'div','','repo-body');
    body.dataset.view=area==='local'?view:'github';
    if(area==='github')remote(body);
    else if(!git.initialized){
      const initial=section(body,'Prvý repozitár projektu');
      node(initial,'p','V tomto projekte ešte nie je vytvorený repozitár Git.','repo-muted');
      button(initial,'Vytvoriť lokálny repozitár',()=>run('init',{},'Repozitár je pripravený.'),'repo-primary');
    } else ({changes,history,branches})[view](body);
    if(git.truncated && area==='local')node(body,'p','Zobrazená je iba časť výsledkov.','repo-muted');
    if(confirmAction) {
      const {message,action,opener}=confirmAction;
      const prompt=node(body,'div','','repo-confirm');prompt.setAttribute('role','group');prompt.setAttribute('aria-label','Potvrdenie');
      node(prompt,'p',message);button(prompt,'Potvrdiť',action,'repo-primary');
      button(prompt,'Zrušiť',()=>{confirmAction=null;render();restoreFocus(opener);},'repo-secondary','cancel-confirm');
    }
    if(focusKey && !busy && !loading){
      const target=[...detail.querySelectorAll('[data-key]')].find(el=>el.dataset.key===focusKey);
      (target || switcher.querySelector('[aria-pressed=true]'))?.focus({preventScroll:true});
    }
  }
  return {open,close(){++generation;reset();project=null;projects=[];catalogLoaded=false;loading=false;
    pickOptions();render();say('');}};
};
