// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// OAuth return address wizard in "Pripojiť bota" (2001291) against a fake /bot-connect that follows the console API
// of bot_connect.py (redirect {entries:[{uri,source}],revision}; POST action redirect; 409 bot_redirect_missing).
// Checks at 1440 and 375 CSS px: no address -> the Grok Bot hint is tied to Pripojiť and create gives the catalog
// sentence with focus on the address field while the bot list stays; an exact https address is saved only with
// test 'passed' and shown with its source; http is refused at the field without a request; a non-canonical address
// (bare host, upper-case host, :443) goes to the gateway as typed and is never rewritten: the gateway's navrh is
// offered and goes into the field only on 'Vložiť túto adresu', then it is sent unchanged; a failed test keeps
// the list; the node configuration's address has no remove button; removal asks twice; stale revision, a lost
// answer (504) and a success without the test are said and the list is read again; 403 hides the wizard; the AX
// tree names the field and buttons; every new sentence is in the cs and en catalogs; dark and forced colours
// >= 4.5:1. 2001344: the gateway's navrh of a refused address is only offered (and only a valid address other than
// the sent one), without it the general sentence; a failed test names the position; a repeated address is refused
// before sending; a stale revision keeps the field; another definitive refusal says nothing changed.
// Mutants: http accepted, non-canonical sent, silent rewrite, saved without the test, 409 hiding the bots, remove
// without confirmation, navrh ignored, navrh unchecked, repeated address sent, test position missing, refusal unnamed.
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');
const H=require('./check_bot_connect_ui.cjs');
const assets=path.resolve(process.env.NEXUS_SRC || path.join(__dirname,'../foundation'));
const GOOD='https://bot.example.net/oauth/callback';
const ENV='https://www.cursor.com/agents/mcp/oauth/callback';
const clone=v=>JSON.parse(JSON.stringify(v));
const T={missing:'Bot sa zatiaľ nemôže prihlásiť. Najprv nastav adresu návratu, ktorú ti dal poskytovateľ bota.',
  invalid:'Túto adresu brána neprijme. Adresa musí začínať https:// a nesmie obsahovať meno a heslo, znaky # a *, ani medzery. Oprav ju a skús znova.',
  failed:'Skúška prihlásenia s 2. adresou neprešla, nič sa neuložilo. Skontroluj túto adresu, najlepšie podľa aplikácie bota, a skús znova.',
  duplicate:'Adresa 2. je v zozname dvakrát. Jeden výskyt odstráň a ulož znova.',
  nexus:'Adresy sa nepodarilo uložiť pre chybu v Nexuse. Nič sa nezmenilo. Skús uložiť znova. Ak sa chyba opakuje, skopíruj si adresy a až potom obnov stránku.',
  passed:'Adresa návratu je uložená a brána na ňu presmeruje presne. Brána však nevie overiť, či na nej klient bota funguje. Ukáže sa to pri prvom pripojení bota.',
  owner:'Adresa návratu sa zatiaľ nedá uložiť, lebo brána botov ešte nemá zapísaný tvoj účet vlastníka. Doterajšie adresy a pripojení boti fungujú ďalej bez zmeny. Vlastníka doplní najbližšia inštalácia alebo aktualizácia brány; požiadaj správcu Nexusu, aby ju spustil.',
  removed:'Adresa návratu je odstránená.',stale:'Adresy návratu medzitým zmenil niekto iný, preto sa tvoja úprava neuložila. Nižšie je aktuálny zoznam a tvoja úprava ostala v poli. Porovnaj ich a ulož znova.',
  unknown:'Nevieme, či sa zmena uložila. Zoznam adries sa načíta znova.',
  canonical:'Brána si adresu ukladá v jednotnom zápise, napríklad s lomkou na konci. Bot sa prihlási, len ak pošle adresu presne takto. Ak je to tá istá adresa, akú ti dal poskytovateľ bota, môžeš ju vložiť v tomto tvare:'};

// Fake console API with the wizard's state; srv.next forces one answer to the next redirect POST.
function fake(run,{env=[],wizard=[],failing=[]}={}){
  const state={env:[...env],wizard:[...wizard],rev:1,next:null,dupe:false};
  const redirect=()=>{const m=new Map(state.wizard.map(u=>[u,'wizard']));for(const u of state.env)m.set(u,'env');
    const entries=[...m].sort().map(([uri,source])=>({uri,source}));
    // dupe: a broken state with the first wizard address twice (the wizard must not send or drop it silently)
    if(state.dupe && entries.length)entries.push({...entries[0]});
    return {entries,revision:String(state.rev).padStart(16,'0')};};
  const base=clone(H.F.get_200);
  Object.defineProperty(run.srv,'get',{configurable:true,get:()=>({status:200,body:{...clone(base.body),redirect:redirect()}})});
  run.srv.post=(body)=>{
    if(body.action==='redirect'){
      if(state.next){const n=state.next;state.next=null;return n;}
      if(body.revision!==redirect().revision)return {status:409,body:{error:'stale_revision'}};
      // the gateway keeps only the canonical form and names it (zly-redirect with navrh, 2001161)
      const odd=body.uris.findIndex(u=>new URL(u).href!==u);
      if(odd>=0)return {status:400,body:{error:'invalid_redirect',index:odd,navrh:new URL(body.uris[odd]).href}};
      const fresh=body.uris.findIndex(u=>!state.wizard.includes(u) && failing.includes(u));
      if(fresh>=0)return {status:422,body:{error:'redirect_test_failed',index:fresh}};
      state.wizard=[...body.uris];state.rev++;
      return {status:200,body:{redirect:redirect(),test:'passed'}};
    }
    if(body.action==='create'){
      if(body.type==='grok-bot' && !redirect().entries.length)return {status:409,body:{error:'bot_redirect_missing'}};
      return clone(H.F.create_201);
    }
    return {status:422,body:{error:'invalid_type'}};
  };
  return state;
}
const posts=run=>run.srv.posts.filter(b=>b.action==='redirect');
const field=p=>p.getByRole('textbox',{name:'Nová adresa návratu'});
async function settle(page,ms=400){await page.clock.runFor(ms);await page.waitForTimeout(50);}
async function waitStatus(page,text){
  await H.panel(page).locator('.nx-wizard-status',{hasText:text}).waitFor({timeout:4000}).catch(()=>{});
  return (await H.statusText(page))===text;
}

async function runFlow(browser,width,failures,mutate=null){
  const label='flow '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await H.open(browser,width,{mutate});const {page}=run;
  try{
    const state=fake(run);
    await H.openPanel(run);
    const p=H.panel(page);
    const form=p.locator('form',{has:page.locator('#nx-bot-connect-redirect-title')});
    await form.waitFor({timeout:4000});
    check(await form.isVisible(),'wizard not shown');
    check(await p.getByText('Zatiaľ nie je nastavená žiadna adresa návratu.').isVisible(),'empty list not said');
    const ax=await p.ariaSnapshot();
    for(const want of ['heading "Adresa návratu OAuth"','textbox "Nová adresa návratu"','button "Vyskúšať a uložiť"'])
      check(ax.includes(want),'AX tree misses '+want);
    // No address: the Grok Bot hint is tied to Pripojiť; create gives the sentence, focus to the field, list stays.
    await run.click(p.getByRole('radio',{name:'Grok Bot',exact:true}));
    const hint=p.locator('#nx-bot-connect-redirect-hint');
    check(await hint.isVisible() && await hint.textContent()===T.missing,'Grok Bot hint not shown');
    check(((await p.getByRole('button',{name:'Pripojiť',exact:true}).getAttribute('aria-describedby'))||'').split(' ').includes('nx-bot-connect-redirect-hint'),
      'hint not tied to Pripojiť');
    await p.getByRole('textbox',{name:'Meno bota'}).fill('vonku');
    await run.click(p.getByRole('button',{name:'Pripojiť',exact:true}));
    check(await waitStatus(page,T.missing),'409 sentence not said: '+await H.statusText(page));
    check(await page.evaluate(()=>document.activeElement?.getAttribute('aria-label')===null && document.activeElement?.type==='url'),'focus not on the address field');
    check(!(await p.locator('section',{hasText:'Pripojenia botov'}).isHidden()),'409 bot_redirect_missing hid the bot list');
    // http refused at the field, no request.
    await field(p).fill('http://bot.example.net/oauth/callback');
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    await settle(page);
    check(posts(run).length===0,'http address sent to the server');
    check(await p.locator('#nx-bot-connect-redirect-error').textContent()===T.invalid,'http not refused at the field');
    check(await field(p).getAttribute('aria-invalid')==='true','field not marked invalid');
    // non-canonical addresses: sent as typed, the gateway's navrh offered, never rewritten by the wizard itself.
    const proposal=p.locator('#nx-bot-connect-redirect-proposal');
    const use=p.getByRole('button',{name:'Vložiť túto adresu'});
    for(const [typed,canon] of [['https://Bot.Example.NET/oauth/callback',GOOD],['https://bot.example.net:443/oauth/callback',GOOD],
                                ['https://bot.example.net','https://bot.example.net/']]){
      const before=posts(run).length;
      await field(p).fill(typed);
      await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
      await proposal.waitFor({timeout:4000}).catch(()=>{});
      await settle(page);
      check(posts(run).length===before+1 && posts(run).at(-1).uris.at(-1)===typed,'non-canonical address not sent as typed: '+typed);
      check(state.wizard.length===0,'non-canonical address saved: '+typed);
      check(await p.locator('#nx-bot-connect-redirect-error').textContent()===T.canonical,'canonical sentence not said for '+typed);
      check(await proposal.isVisible() && await proposal.textContent()===canon,'proposal for '+typed+': '+await proposal.textContent());
      check(await field(p).inputValue()===typed,'field rewritten without the owner: '+await field(p).inputValue());
      check(((await field(p).getAttribute('aria-describedby'))||'').split(' ').includes('nx-bot-connect-redirect-proposal'),'proposal not tied to the field');
      check(await page.evaluate(()=>document.activeElement?.textContent)==='Vložiť túto adresu','focus not on the proposal button');
    }
    await run.click(use);
    await settle(page);
    check(await field(p).inputValue()==='https://bot.example.net/','proposal not inserted on the click');
    check(posts(run).length===3,'insert sent the address');
    check(await proposal.isHidden() && await p.locator('#nx-bot-connect-redirect-error').textContent()==='','proposal kept after insert');
    // exact https saved with test passed and its source.
    await field(p).fill(GOOD);
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    check(await waitStatus(page,T.passed),'passed not said: '+await H.statusText(page));
    check(JSON.stringify(posts(run).at(-1))===JSON.stringify({action:'redirect',uris:[GOOD],revision:'0000000000000001',request_id:posts(run).at(-1).request_id}),
      'request '+JSON.stringify(posts(run).at(-1)));
    const items=await form.locator('li').evaluateAll(ls=>ls.map(l=>[l.querySelector('bdi')?.textContent,l.querySelector('span')?.textContent,!!l.querySelector('button')]));
    check(JSON.stringify(items)===JSON.stringify([[GOOD,'Nastavené v sprievodcovi',true]]),'list '+JSON.stringify(items));
    check(await field(p).inputValue()==='','field not cleared');
    check(await hint.isHidden(),'hint kept with an address');
    // a failed test keeps the list.
    const other='https://bot.example.net/oauth/callback/';
    state.next={status:422,body:{error:'redirect_test_failed',index:1}};
    await field(p).fill(other);
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    await p.locator('#nx-bot-connect-redirect-error',{hasText:T.failed}).waitFor({timeout:4000}).catch(()=>{});
    check(await p.locator('#nx-bot-connect-redirect-error').textContent()===T.failed,'failed test not said at the field');
    check(await form.locator('li').count()===1,'failed test changed the list');
    // a success without the test is not a success.
    state.next={status:200,body:{redirect:{entries:[{uri:GOOD,source:'wizard'},{uri:other,source:'wizard'}],revision:'0000000000000009'}}};
    const gets=run.srv.gets;
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    check(await waitStatus(page,T.unknown),'success without test accepted: '+await H.statusText(page));
    await settle(page,600);
    check(run.srv.gets>gets,'list not read again after an unknown result');
    check(await form.locator('li').count()===1,'list changed by a success without test');
    // lost answer (504).
    state.next={status:504,body:{}};
    await field(p).fill(other);
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    check(await waitStatus(page,T.unknown),'lost answer not said');
    // a gateway without its owner account: said in the status, the panel and the list stay.
    state.next={status:409,body:{error:'gateway_owner_missing'}};
    await field(p).fill(other);
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    check(await waitStatus(page,T.owner),'owner missing not said: '+await H.statusText(page));
    check(await form.isVisible() && await form.locator('li').count()===1,'owner missing hid the wizard or changed the list');
    // stale revision: the list is read again and the edit stays in the field.
    state.next={status:409,body:{error:'stale_revision'}};
    await field(p).fill(other);
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    check(await waitStatus(page,T.stale),'stale revision not said');
    check(await field(p).inputValue()===other,'stale revision dropped the edit: '+await field(p).inputValue());
    check(!(await p.locator('section',{hasText:'Pripojenia botov'}).isHidden()),'stale revision hid the bot list');
    // 2001344: the gateway refuses the address (zly-redirect, index 1 of [GOOD, other]).
    const errorText=()=>p.locator('#nx-bot-connect-redirect-error').textContent();
    const NAVRH='https://bot.example.net/oauth/callback/x';
    state.next={status:400,body:{error:'invalid_redirect',index:1,navrh:NAVRH}};
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    await proposal.waitFor({timeout:4000}).catch(()=>{});
    check(await errorText()===T.canonical,'gateway navrh: sentence '+await errorText());
    check(await proposal.isVisible() && await proposal.textContent()===NAVRH,'gateway navrh not offered: '+await proposal.textContent());
    check(await p.locator('#nx-bot-connect-redirect-proposal').evaluate(e=>e.tagName==='BDI' && e.hasAttribute('data-user-content') && e.getAttribute('translate')==='no'),
      'offer not marked as user content');
    check(await field(p).inputValue()===other,'gateway navrh rewrote the field');
    check(await page.evaluate(()=>document.activeElement?.textContent)==='Vložiť túto adresu','focus not on the offer');
    await run.click(use);
    await settle(page);
    check(await field(p).inputValue()===NAVRH && posts(run).at(-1).uris[1]===other,'offer not inserted only on click');
    // without navrh, with navrh equal to the sent address or with an invalid navrh: the general sentence, no offer.
    for(const body of [{error:'invalid_redirect',index:1},{error:'invalid_redirect',index:1,navrh:other},
                       {error:'invalid_redirect',index:1,navrh:'http://bot.example.net/'}]){
      state.next={status:400,body};
      await field(p).fill(other);
      await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
      await p.locator('#nx-bot-connect-redirect-error',{hasText:T.invalid}).waitFor({timeout:4000}).catch(()=>{});
      check(await errorText()===T.invalid,'no usable navrh '+JSON.stringify(body)+': '+await errorText());
      check(await proposal.isHidden(),'offer shown without a usable navrh '+JSON.stringify(body));
    }
    // another definitive refusal (zla-poziadavka -> 400 without a code): nothing changed, said in the status.
    state.next={status:400,body:{}};
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    check(await waitStatus(page,T.nexus),'definitive refusal not said: '+await H.statusText(page));
    check(await form.locator('li').count()===1,'definitive refusal changed the list');
    // removal asks twice.
    await settle(page,600);
    const remove=form.getByRole('button',{name:'Odstrániť'});
    await run.click(remove);
    await settle(page);
    check(posts(run).filter(b=>b.uris.length===0).length===0,'removed without confirmation');
    const warn=form.locator('#nx-bot-connect-redirect-warning');
    check(await warn.isVisible() && await warn.textContent()==='Bot sa potom cez túto adresu nebude môcť prihlásiť.','removal consequence not said');
    check(((await form.getByRole('button',{name:'Naozaj odstrániť'}).getAttribute('aria-describedby'))||'').split(' ').includes('nx-bot-connect-redirect-warning'),
      'consequence not tied to the button');
    await run.click(form.getByRole('button',{name:'Naozaj odstrániť'}));
    check(await waitStatus(page,T.removed),'removal not said');
    check(state.wizard.length===0,'address not removed');
    // a repeated address in the state: refused before sending, nothing dropped.
    state.wizard=[GOOD];state.dupe=true;state.rev++;
    await settle(page,5200);
    await form.locator('li').nth(1).waitFor({timeout:4000}).catch(()=>{});
    const sent=posts(run).length;
    await field(p).fill('https://bot.example.net/oauth/third');
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    await settle(page);
    check(posts(run).length===sent,'repeated address sent');
    check(await errorText()===T.duplicate,'repeated address not said: '+await errorText());
    check(state.wizard.length===1 && await form.locator('li').count()===2,'repeated address dropped');
    const overflow=await p.evaluate(d=>d.scrollWidth-d.clientWidth);check(overflow<=0,'horizontal overflow '+overflow);
    check(run.errors.length===0,'page errors '+run.errors.join('; '));
  }finally{await run.ctx.close();}
}

async function runSources(browser,width,failures){
  const label='sources '+width;const check=(ok,msg)=>{if(!ok)failures.push(label+': '+msg);};
  const run=await H.open(browser,width);const {page}=run;
  try{
    fake(run,{env:[ENV],wizard:[GOOD]});
    await H.openPanel(run);
    const p=H.panel(page);
    const form=p.locator('form',{has:page.locator('#nx-bot-connect-redirect-title')});
    await form.locator('li').nth(1).waitFor({timeout:4000});
    const items=await form.locator('li').evaluateAll(ls=>ls.map(l=>[l.querySelector('bdi')?.textContent,l.querySelector('span')?.textContent,!!l.querySelector('button')]));
    check(JSON.stringify(items)===JSON.stringify([[GOOD,'Nastavené v sprievodcovi',true],[ENV,'Nastavené v konfigurácii Nexusu. Tu sa nedá odstrániť.',false]]),'sources '+JSON.stringify(items));
    // 403 hides the wizard.
    run.srv.post=()=>({status:403,body:{}});
    await field(p).fill('https://bot.example.net/x');
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    await form.waitFor({state:'hidden',timeout:4000}).catch(()=>{});
    check(await form.isHidden(),'403 kept the wizard');
  }finally{await run.ctx.close();}
}

// console-locale.js translates the numbered sentences as templates (2001344).
async function runLocale(browser,failures){
  const check=(ok,msg)=>{if(!ok)failures.push('locale en: '+msg);};
  const run=await H.open(browser,1440);const {page}=run;
  try{
    const state=fake(run,{wizard:[GOOD]});
    await H.openPanel(run);
    const p=H.panel(page);
    const form=p.locator('form',{has:page.locator('#nx-bot-connect-redirect-title')});
    await form.locator('li').first().waitFor({timeout:4000});
    await page.evaluate(()=>document.querySelector('a[data-page-language="en"]').click());
    await p.getByRole('heading',{name:'OAuth return address'}).waitFor({timeout:4000}).catch(()=>{});
    const error=p.locator('#nx-bot-connect-redirect-error');
    const read=async want=>{await error.filter({hasText:want}).waitFor({timeout:4000}).catch(()=>{});return error.textContent();};
    state.next={status:422,body:{error:'redirect_test_failed',index:1}};
    await form.locator('input[type=url]').fill('https://bot.example.net/oauth/en');
    await form.evaluate(f=>f.requestSubmit());
    const r5="The sign-in test with address 2 did not pass and nothing was saved. Check this address, ideally against the bot's application, and try again.";
    check(await read(r5)===r5,'R5 not translated: '+await error.textContent());
    await error.evaluate(e=>{e.textContent='Adresa 3. je v zozname dvakrát. Jeden výskyt odstráň a ulož znova.';});
    const r8='Address 3 is in the list twice. Remove one occurrence and save again.';
    check(await read(r8)===r8,'R8 not translated: '+await error.textContent());
    check(run.errors.length===0,'page errors '+run.errors.join('; '));
  }finally{await run.ctx.close();}
}

async function runContrast(browser,mode,failures){
  const run=await H.open(browser,1440,{theme:mode==='dark'?'dark':null,forced:mode==='forced'});
  try{
    fake(run,{env:[ENV],wizard:[GOOD]});
    await H.openPanel(run);
    const p=H.panel(run.page);
    await p.locator('#nx-bot-connect-redirect-title').scrollIntoViewIfNeeded();
    // the canonical proposal shows the error sentence, the address and its button at once
    await field(p).fill('https://X.example');
    await run.click(p.getByRole('button',{name:'Vyskúšať a uložiť'}));
    await p.locator('#nx-bot-connect-redirect-proposal').waitFor({timeout:4000});
    const low=(await run.page.evaluate(H.contrastProbe)).filter(r=>r.ratio<4.5);
    if(low.length)failures.push('contrast '+mode+': '+JSON.stringify(low.slice(0,4)));
  }finally{await run.ctx.close();}
}

async function catalog(failures){
  const js=await fs.readFile(path.join(assets,'bot-connect.js'),'utf8');
  const block=js.slice(js.indexOf('const redirectTexts'),js.indexOf('// The gateway\'s rule'));
  const extra=['Adresa návratu OAuth','Adresu návratu ti dá poskytovateľ bota. Bot typu Grok Bot sa bez nej neprihlási.',
    'Zatiaľ nie je nastavená žiadna adresa návratu.','Nová adresa návratu','Vyskúšať a uložiť','Odstrániť','Naozaj odstrániť','Nastavené v sprievodcovi',
    'Vložiť túto adresu'];
  const texts=[...block.matchAll(/'([^']{6,})'/g)].map(m=>m[1]).concat(extra);
  if(texts.length<16)failures.push('catalog: sentences not found in bot-connect.js '+texts.length);
  for(const lang of JSON.parse(await fs.readFile(path.join(assets,'console-locales.json'),'utf8')).filter(l=>l!=='sk')){
    const d=JSON.parse(await fs.readFile(path.join(assets,'console-'+lang+'.json'),'utf8'));
    const missing=texts.filter(t=>typeof d[t]!=='string' || !d[t].trim());
    if(missing.length)failures.push('catalog '+lang+': missing '+JSON.stringify(missing.slice(0,3)));
  }
}

const mutants=[
  ['bez vlastníka ako stratená odpoveď',s=>s.replace("error.code === 'gateway_owner_missing'","error.code === 'x-none'")],
  ['odstránenie bez dôsledku',s=>s.replace("const warning = add(target.parentElement, 'p', redirectTexts.removeWarning);","const warning = add(target.parentElement, 'span', '');")],
  ['vlastný výpočet v prehliadači',s=>s.replace('const uri = redirectInput.value;\n    if (!redirectValid(uri)) {','const uri = redirectInput.value;\n    if (new URL(uri).href !== uri) { showRedirectError(redirectTexts.canonical, new URL(uri).href); return; }\n    if (!redirectValid(uri)) {')],
  ['tichý prepis',s=>s.replace('showRedirectError(redirectTexts.canonical, proposal);','redirectInput.value = proposal;\n        showRedirectError(redirectTexts.canonical, proposal);')],
  ['http prijaté',s=>s.replace("!uri.startsWith('https://')) return false;","false) return false;").replace("url.protocol === 'https:' &&","")],
  ['uloženie bez skúšky',s=>s.replace("data?.test !== 'passed' || ","")],
  ['409 skryje botov',s=>s.replace("announce(redirectTexts.missing, source);\n      if (!redirectForm.hidden) redirectInput.focus();\n      return;","announce(redirectTexts.missing, source);\n      hideBots();\n      return;")],
  ['odstránenie bez potvrdenia',s=>s.replace('if (redirectConfirm !== uri) {','if (false) {')],
  ['navrh brány ignorovaný',s=>s.replace("typeof error.navrh === 'string' &&","false &&")],
  ['navrh brány bez kontroly',s=>s.replace("error.navrh !== payload.uris[index] &&\n        redirectValid(error.navrh)","typeof error.navrh === 'string'")],
  ['opakovaná adresa odoslaná',s=>s.replace('if (redirectRepeated([...uris, uri]) >= 0) {','if (false) {')],
  ['skúška bez poradia',s=>s.replace('redirectNumbered(redirectTexts.failed, index)','redirectTexts.failed')],
  ['definitívna chyba bez vety',s=>s.replace('announce(redirectTexts.nexusError);',"announce('Pripojenia botov sa nepodarilo spracovať.');")]
];

if(require.main===module)(async()=>{
  const browser=await chromium.launch(process.env.NEXUS_CHROME?{executablePath:process.env.NEXUS_CHROME}:{channel:'chrome'});
  const failures=[];
  try{
    const guard=async(name,fn)=>{try{await fn();}catch(e){failures.push(name+': '+String(e.message).split('\n')[0]);}};
    await guard('catalog',()=>catalog(failures));
    for(const width of [1440,375]){
      await guard('flow '+width,()=>runFlow(browser,width,failures));
      await guard('sources '+width,()=>runSources(browser,width,failures));
    }
    await guard('locale en',()=>runLocale(browser,failures));
    for(const mode of ['dark','forced'])await guard('contrast '+mode,()=>runContrast(browser,mode,failures));
    let caught=0;
    const src=await fs.readFile(path.join(assets,'bot-connect.js'),'utf8');
    for(const [name,change] of mutants){
      if(change(src)===src){failures.push('mutant '+name+': no change');continue;}
      const f=[];
      try{await runFlow(browser,1440,f,change);}catch(e){f.push(String(e.message));}
      if(f.length){caught++;console.log('mutant '+name+': caught ('+f[0].slice(0,120)+')');}
      else console.log('mutant '+name+': MISSED');
    }
    if(caught!==mutants.length)failures.push(`mutants caught ${caught}/${mutants.length}`);
    if(failures.length){console.error(failures.join('\n'));console.error(`FAIL ${failures.length} redirect wizard checks`);process.exitCode=1;}
    else console.log(`PASS redirect wizard: no address -> hint at Pripojiť and the 409 sentence with focus on the field, list kept; https saved only with test passed, source shown; http refused at the field without a request; non-canonical sent as typed, the gateway navrh offered and inserted only on click, never rewritten; failed test, success without test, lost answer and stale revision keep the list and are said; env address without remove; removal asks twice; 403 hides the wizard; catalog cs/en and others; dark and forced >= 4.5:1; 1440/375; mutants caught ${caught}/${mutants.length}`);
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
