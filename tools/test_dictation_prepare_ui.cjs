// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('playwright');

async function run(){
  const browser=await chromium.launch({channel:'chrome'});
  try{
    const page=await browser.newPage();
    await page.route('https://dictation.example/',r=>r.fulfill({contentType:'text/html',body:'<html lang="sk"><main id="content"></main></html>'}));
    await page.goto('https://dictation.example/');
    const dir=path.join(__dirname,'..','foundation');
    for(const name of ['app.js','first-chat.js'])assert((await fs.readFile(path.join(dir,name),'utf8')).includes('composeChat('));
    await page.addScriptTag({path:path.join(dir,'composer.js')});
    await page.evaluate(()=>{
      window.pane=document.querySelector('main');
      window.add=(p,t,v='')=>{const el=document.createElement(t);el.textContent=v;p.append(el);return el;};
      window.button=(p,t,event)=>{const b=add(p,'button',t);b.type='button';b.onclick=event;return b;};
      window.SpeechRecognition=window.webkitSpeechRecognition=undefined;
      window.counts={mic:0,requests:0};window.phase='available';
      navigator.mediaDevices.getUserMedia=async()=>{counts.mic++;throw Error('unexpected capture');};
      window.request=async(path,data)=>{
        if(path==='/transcribe/prepare'){
          if(data.confirmed!==true)throw Error();
          counts.requests++;phase='pending';return {preparation:phase};
        }
        if(path!=='/transcribe/status')throw Error('unexpected route');
        return {state:phase==='ready'?'ready':'absent',available:phase==='ready',preparation:phase,language:'sk'};
      };
      window.db={item:[{id:1,recipients:[]},{id:2,recipients:[]}]};
      composeChat(add(pane,'form'),1,()=>{});
      composeChat(add(pane,'form'),2,()=>{});
    });
    const first=page.locator('form').first(),project=page.locator('form').last();
    const mic=form=>form.getByRole('button',{name:'Hlasové zadávanie'});
    await first.locator('textarea').fill('modelový koncept');
    await mic(first).click();
    await first.getByText(/2,13 GiB/).waitFor();
    assert.deepEqual(await page.evaluate(()=>counts),{mic:0,requests:0});
    await first.getByRole('button',{name:/Schvaľujem/}).click();
    await first.getByText(/Príprava čaká/).waitFor();
    await page.evaluate(()=>phase='failed');
    await first.getByText(/Príprava zlyhala/).waitFor();
    await first.getByRole('button',{name:/Schvaľujem/}).click();
    await page.evaluate(()=>phase='ready');
    await first.getByText(/Slovenský prepis je pripravený/).waitFor();
    assert.equal(await first.locator('textarea').inputValue(),'modelový koncept');
    await page.evaluate(()=>phase='low_disk');
    await mic(project).click();await project.getByText(/Uvoľni na serveri/).waitFor();
    await project.getByRole('link',{name:/návod/}).waitFor();
    assert.deepEqual(await page.evaluate(()=>counts),{mic:0,requests:2});
    // P8 R6c (12. 12.): too little free memory on the server is said plainly, without a download offer.
    await page.evaluate(()=>phase='low_memory');
    await mic(first).click();await first.getByText(/málo voľnej pamäte na prepis/).waitFor();
    assert.equal(await first.getByRole('button',{name:/Schvaľujem/}).count(),0);
    assert.deepEqual(await page.evaluate(()=>counts),{mic:0,requests:2});
    console.log('PASS Chrome shared composers, resource notice, approval, pending/failure/retry, verified status, low memory, draft and microphone privacy.');
  }finally{await browser.close();}
}
run().catch(e=>{console.error(e.message);process.exitCode=1;});
