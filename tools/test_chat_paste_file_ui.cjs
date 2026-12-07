// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// A file pasted into the message field is attached through the same limits as the picker and the drop.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');

async function run(){
  const browser=await chromium.launch({channel:'chrome'});
  try{
    const page=await browser.newPage();
    await page.route('https://paste.example/',r=>r.fulfill({contentType:'text/html',body:'<html lang="sk"><main id="content"></main></html>'}));
    await page.goto('https://paste.example/');
    await page.addScriptTag({path:path.join(__dirname,'..','foundation','composer.js')});
    await page.evaluate(()=>{
      window.pane=document.querySelector('main');window.token='test';
      window.add=(p,t,v='')=>{const el=document.createElement(t);el.textContent=v;p.append(el);return el;};
      window.button=(p,t,event)=>{const b=add(p,'button',t);b.type='button';b.onclick=event;return b;};
      window.requests=[];
      window.request=async route=>{requests.push(route);throw Error('unexpected route');};
      window.db={item:[{id:1,recipients:[]}]};
      composeChat(add(pane,'form'),1,()=>{});
      // Returns true when the composer took the paste for itself.
      window.paste=(files,textValue)=>{
        const data=new DataTransfer();
        for(const [name,size] of files)data.items.add(new File([new Uint8Array(size)],name,{type:'image/png'}));
        if(textValue)data.setData('text/plain',textValue);
        const event=new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true});
        return !document.querySelector('textarea').dispatchEvent(event);
      };
    });
    const form=page.locator('form'),chips=form.locator('.nx-file-list li'),feedback=form.locator('.nx-compose-feedback');
    await form.locator('textarea').fill('koncept');

    assert.equal(await page.evaluate(()=>paste([['snimka.png',2048]])),true,'a pasted picture is taken as an attachment');
    assert.equal(await chips.count(),1);
    assert.equal(await chips.first().locator('span').textContent(),'snimka.png');
    assert.equal(await form.locator('.nx-file-list').isHidden(),false);
    assert.equal(await form.locator('textarea').inputValue(),'koncept');

    assert.equal(await page.evaluate(()=>paste([['tabulka.png',2048]],'bunka A1')),false,'a paste with text stays a text paste');
    assert.equal(await chips.count(),1);

    assert.equal(await page.evaluate(()=>paste([['b.png',10],['c.png',10],['d.png',10]])),true);
    assert.equal(await feedback.textContent(),'Najviac 3 prílohy, spolu 1 MiB.');
    assert.equal(await chips.count(),1,'a refused paste leaves the list as it was');

    assert.equal(await page.evaluate(()=>paste([['velka.png',1048576]])),true);
    assert.equal(await feedback.textContent(),'Najviac 3 prílohy, spolu 1 MiB.');
    assert.equal(await page.evaluate(()=>paste([['prazdna.png',0]])),true);
    assert.equal(await feedback.textContent(),'Prázdny súbor sa nedá priložiť.');

    assert.equal(await page.evaluate(()=>paste([['druha.png',4096]])),true);
    assert.equal(await chips.count(),2);
    assert.equal(await feedback.textContent(),'');
    await chips.first().getByRole('button',{name:'Odstrániť prílohu'}).click();
    assert.equal(await chips.count(),1);
    assert.equal(await chips.first().locator('span').textContent(),'druha.png');
    assert.deepEqual(await page.evaluate(()=>requests.filter(route=>route!=='/state')),[],'nothing is read or sent by a paste');
    console.log('PASS Chrome paste: a file from the clipboard is attached within the limits, text pastes stay text, nothing is sent before the message.');
  }finally{await browser.close();}
}
run().catch(e=>{console.error(e.message);process.exitCode=1;});