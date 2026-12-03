// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const {createInterface}=require('node:readline');
const {chromium}=require('playwright');

async function run(){
  const [command,...args]=process.argv.slice(2);
  assert(command,'Supply the disposable SQLite fixture command');
  const service=spawn(command,args,{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const done=once(service,'exit');
  let browser;
  try{
    const lines=createInterface({input:service.stdout});
    const [url]=await once(lines,'line');
    assert(/^http:\/\/127\.0\.0\.1:\d+\/#[-\w]+$/.test(url));
    browser=await chromium.launch({channel:'chrome'});
    const page=await browser.newPage({locale:'sk'});
    const origin=new URL(url).origin;
    for(let i=0;;i++){
      try{await page.request.get(origin,{timeout:1000});break;}
      catch(e){if(i>=9)throw e;await new Promise(resolve=>setTimeout(resolve,300));}
    }
    await page.goto(url,{waitUntil:'domcontentloaded'});
    await page.locator('#public-risk-next').click();
    await page.locator('#risk-accept').click();
    if(process.env.NEXUS_PROJECT_IMPORT_TEST==='1'){
      await page.getByRole('button',{name:'Projekty',exact:true}).click();
      await page.getByText('Importovať strom projektov',{exact:true}).click();
      const action=name=>page.getByRole('button',{name,exact:true});
      await action('Použiť vymyslený príklad').click();
      await action('Skontrolovať bez uloženia').click();
      await page.getByText('Náhľad bez zápisu',{exact:true}).waitFor();
      const code=await page.locator('#content details code').textContent();
      assert.match(code,/^[a-f0-9]{64}$/);
      assert(await action('Importovať projekty').isDisabled());
      await page.getByLabel('Potvrdzujem import zobrazených projektov').check();
      await action('Importovať projekty').click();
      await page.getByText('Obsah a väzby boli overené v databáze.',{exact:true}).waitFor();
      assert.equal(await page.locator('#content details code').textContent(),code);
      await action('Otvoriť aktualizované projekty').click();
      await action('Ovocný sad').click();
      await page.getByRole('heading',{name:'Ovocný sad',exact:true}).waitFor();
      await action('Ukážková záhrada').click();
      await page.getByRole('heading',{name:'Ukážková záhrada',exact:true}).waitFor();
      // Undo: the replayed import returns the same run, the owner confirms, both projects disappear.
      await page.getByRole('button',{name:'Projekty',exact:true}).click();
      await page.getByText('Importovať strom projektov',{exact:true}).click();
      await action('Použiť vymyslený príklad').click();
      await action('Skontrolovať bez uloženia').click();
      await page.getByText('Tento strom už je uložený.',{exact:true}).waitFor();
      await page.getByLabel('Potvrdzujem import zobrazených projektov').check();
      await action('Importovať projekty').click();
      await page.getByText('Obsah a väzby boli overené v databáze.',{exact:true}).waitFor();
      const asked=[];
      // A refused undo (409 with details, simulated here) names the blocking project and why, and keeps the button.
      await page.route('**/project-import',async route=>{
        if(JSON.parse(route.request().postData()||'{}').op!=='revert')return route.fallback();
        await route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'project_import_conflict',
          reason:'changed_after_import',changed:1,projects:[{id:'sample-orchard',name:'Premenovaný sad',reasons:['renamed','moved']}]})});
      });
      page.once('dialog',dialog=>{asked.push(dialog.message());dialog.accept();});
      await action('Vrátiť tento import').click();
      await page.getByText('Premenovaný sad (sample-orchard): premenovaný, presunutý pod iný projekt',{exact:true}).waitFor();
      await page.getByText('Import sa nedá vrátiť, lebo po ňom sa zmenilo 1 z importovaných projektov. Nič sa neodstránilo, všetky projekty ostali.',{exact:true}).waitFor();
      await page.unroute('**/project-import');
      page.once('dialog',dialog=>{asked.push(dialog.message());dialog.accept();});
      await action('Vrátiť tento import').click();
      await page.getByText('Import bol vrátený.',{exact:true}).waitFor();
      assert.equal(asked.length,2);
      await action('Otvoriť aktualizované projekty').click();
      await page.getByRole('button',{name:'Projekty',exact:true}).waitFor();
      assert.equal(await action('Ovocný sad').count(),0);
      assert.equal(await action('Ukážková záhrada').count(),0);
      console.log('PASS Chrome normal projects: preview, explicit approval, same stored digest, child detail and parent navigation, refused undo named, confirmed undo.');
      return;
    }
    await page.getByRole('button',{name:'Dizajnový katalóg',exact:true}).click();
    const button=name=>page.getByRole('button',{name,exact:true});
    const submit=button('Importovať a aktivovať');
    for(let i=0;i<2;i++){
      await button('Použiť vymyslený príklad').click();
      assert(await submit.isDisabled());
      await button('Skontrolovať bez uloženia').click();
      await page.getByText('Overené odkazy položiek',{exact:true}).waitFor();
      const consent=page.getByLabel('Súhlasím s uložením', {exact:false});
      assert(!await consent.isChecked());
      if(i===0)await page.getByText('Katalóg je vypnutý.',{exact:true}).waitFor();
      else await page.getByText('Táto verzia je už aktívna.',{exact:true}).waitFor();
      await consent.check();
      await submit.click();
      await page.getByRole('heading',{name:'Ukážkové štúdio'}).waitFor();
      await page.waitForFunction(()=>document.querySelector('#content fieldset input[type=file]')?.files.length===0);
      assert.equal(await page.getByText('Vzorová značka',{exact:true}).count(),1);
    }
    console.log('PASS Chrome: empty workspace, built-in example, preview, personal confirmation, stored readback and repeat without duplicates.');
  }finally{
    try{if(browser)await browser.close();}finally{service.stdin.end('\n');await done;}
  }
}
run().catch(e=>{console.error(e.message.replace(/#[\w-]{30,}/g,'#[redacted]'));process.exitCode=1;});
