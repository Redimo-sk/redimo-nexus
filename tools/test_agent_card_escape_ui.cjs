// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Agent card and Escape: a description, menu or disclosure open inside the card takes the first Escape itself,
// as it does in the header; the card closes on the next Escape and focus goes back to the control that opened it.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');

async function run(){
  const browser=await chromium.launch({channel:'chrome'});
  try{
    const page=await browser.newPage();
    await page.route('https://card.example/',r=>r.fulfill({contentType:'text/html',
      body:'<html lang="sk"><main id="content"><h1>Agenti</h1><div id="opener"></div></main></html>'}));
    await page.goto('https://card.example/');
    await page.addScriptTag({path:path.join(__dirname,'..','foundation','agent-card.js')});
    await page.evaluate(()=>{
      window.NexusAgentCard.connect({request:async()=>null,state:()=>null});
      window.NexusAgentCard.link(document.getElementById('opener'),'Claude',{agent_id:'claude'});
    });
    const opener=page.getByRole('button',{name:'Claude'});
    const card=page.locator('dialog.nx-agent-card-layer');
    // Each nested kind the catalogue uses: a description in a popover, a menu button, a disclosure.
    const kinds={
      popover:()=>{
        const tip=document.createElement('div');tip.setAttribute('popover','manual');tip.textContent='Podrobnosť';
        document.querySelector('.nx-agent-card').append(tip);tip.showPopover();
        // Like the catalogue strip: the description listens on the document and hides itself on Escape.
        document.addEventListener('keydown',e=>{if(e.key==='Escape' && tip.matches(':popover-open'))tip.hidePopover();});
      },
      menu:()=>{
        const b=document.createElement('button');b.textContent='Ponuka';b.setAttribute('aria-expanded','true');
        document.querySelector('.nx-agent-card').append(b);b.focus();
        b.addEventListener('keydown',e=>{if(e.key==='Escape')b.setAttribute('aria-expanded','false');});
      },
      disclosure:()=>{
        const d=document.createElement('details');d.open=true;d.innerHTML='<summary>Popis</summary><p>Text</p>';
        document.querySelector('.nx-agent-card').append(d);d.querySelector('summary').focus();
        d.addEventListener('keydown',e=>{if(e.key==='Escape')d.open=false;});
      }
    };
    for(const [kind,setup] of Object.entries(kinds)){
      await opener.click();await card.waitFor();
      await page.evaluate(`(${setup})()`);
      await page.keyboard.press('Escape');
      assert.equal(await card.count(),1,kind+': the first Escape closes only the nested '+kind);
      assert.equal(await card.evaluate(d=>d.open),true,kind+': the card stays open');
      assert.equal(await page.evaluate(()=>!!document.querySelector('.nx-agent-card :popover-open, .nx-agent-card [aria-expanded="true"], .nx-agent-card details[open]')),false,kind+': the nested '+kind+' is closed');
      await page.keyboard.press('Escape');
      await card.waitFor({state:'detached'});
      assert.equal(await page.evaluate(()=>document.activeElement?.textContent),'Claude',kind+': focus returns to the opener');
    }
    // Codex's reproduction with the catalogue strip of addressees (index variant): the mouse rests on A, Tab moves the
    // focus to B and opens its detail. The first Escape closes only the detail and keeps the focus on B.
    await page.addScriptTag({path:path.join(__dirname,'..','foundation','recipient-list.js')});
    await opener.click();await card.waitFor();
    await page.evaluate(()=>{
      const list=document.createElement('rd-recipient-list');list.dataset.rdVariant='index';
      const strip=document.createElement('span');strip.dataset.rdRecipientStrip='';list.append(strip);
      for(const name of ['A','B']){
        const chip=document.createElement('button');chip.type='button';chip.className='rd-recipient-state rd-recipient-compact';
        chip.dataset.rdState='stored';chip.setAttribute('aria-label',name+' · Uložené lokálne');
        const who=document.createElement('strong');who.className='rd-recipient-name';who.textContent=name;
        const mark=document.createElement('span');mark.className='rd-state-marker';mark.setAttribute('aria-hidden','true');
        const words=document.createElement('span');words.className='rd-state-label';words.textContent='Uložené lokálne';
        chip.append(who,mark,words);strip.append(chip);
      }
      document.querySelector('.nx-agent-card').append(list);
    });
    const chipA=card.getByRole('button',{name:'A · Uložené lokálne'}),chipB=card.getByRole('button',{name:'B · Uložené lokálne'});
    await chipA.hover();await chipA.focus();
    await page.keyboard.press('Tab');
    assert.equal(await chipB.evaluate(b=>b===document.activeElement),true,'Tab moves the focus to B');
    const tip=card.locator('rd-recipient-list > [data-rd-recipient-detail]');
    await page.waitForFunction(()=>document.querySelector('.nx-agent-card rd-recipient-list > [data-rd-recipient-detail]')?.matches(':popover-open'));
    await page.keyboard.press('Escape');
    assert.equal(await tip.evaluate(t=>t.matches(':popover-open')),false,'the first Escape closes the detail');
    assert.equal(await card.evaluate(d=>d.open),true,'the card stays open');
    assert.equal(await chipB.evaluate(b=>b===document.activeElement),true,'the focus stays on B');
    await page.keyboard.press('Escape');
    await card.waitFor({state:'detached'});
    assert.equal(await page.evaluate(()=>document.activeElement?.textContent),'Claude','focus returns to the opener');
    // Without anything nested open the first Escape closes the card, as before.
    await opener.click();await card.waitFor();
    await page.keyboard.press('Escape');
    await card.waitFor({state:'detached'});
    console.log('PASS agent card: a nested description, menu, disclosure or catalogue detail takes the first Escape, the card the next one');
  }finally{await browser.close();}
}
run().catch(error=>{console.error(error);process.exit(1);});
