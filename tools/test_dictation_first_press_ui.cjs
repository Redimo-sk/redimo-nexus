// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Dictation by the owner's path: one press records, also while the server is still checking the installed model.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');

async function run(){
  const browser=await chromium.launch({channel:'chrome',args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream']});
  try{
    const context=await browser.newContext();
    await context.grantPermissions(['microphone'],{origin:'https://dictation.example'});
    const page=await context.newPage();
    const posts=[];let answer={status:200,body:{text:'prvá veta',language:'sk'},delay:0};
    await page.route('https://dictation.example/',r=>r.fulfill({contentType:'text/html',body:'<html lang="sk"><main id="content"></main></html>'}));
    await page.route('https://dictation.example/transcribe',async r=>{
      const request=r.request();
      posts.push({type:request.headers()['content-type'],size:(request.postDataBuffer()||Buffer.alloc(0)).length,head:(request.postDataBuffer()||Buffer.alloc(0)).subarray(0,4).toString('latin1')});
      if(answer.delay)await new Promise(resolve=>setTimeout(resolve,answer.delay));
      await r.fulfill({status:answer.status,contentType:'application/json',body:JSON.stringify(answer.body)});
    });
    await page.goto('https://dictation.example/');
    await page.addScriptTag({path:path.join(__dirname,'..','foundation','composer.js')});
    await page.evaluate(()=>{
      window.pane=document.querySelector('main');window.token='test';
      window.add=(p,t,v='')=>{const el=document.createElement(t);el.textContent=v;p.append(el);return el;};
      window.button=(p,t,event)=>{const b=add(p,'button',t);b.type='button';b.onclick=event;return b;};
      window.counts={mic:0,status:0,native:0};window.phase='checking';window.refuse='';
      // The browser offers its own recognizer on this device; only the Nexus server is ever used.
      class Native{start(){counts.native++;}stop(){}abort(){}}
      Native.prototype.processLocally=false;
      Native.available=async()=>'available';
      window.SpeechRecognition=window.webkitSpeechRecognition=Native;
      const capture=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia=async options=>{
        counts.mic++;
        if(refuse)throw new DOMException('refused',refuse);
        return capture(options);
      };
      window.request=async route=>{
        if(route!=='/transcribe/status')throw Error('unexpected route');
        if(window.down)throw Error('unreachable');
        counts.status++;
        if(window.hang){counts.hung=(counts.hung || 0)+1;return new Promise(()=>{});}
        return {state:phase,available:phase==='ready',preparation:'installed',language:'sk',
          format:'wav-pcm16-mono-16000',max_seconds:30,max_bytes:964096};
      };
      window.db={item:[{id:1,recipients:[]}]};
      composeChat(add(pane,'form'),1,()=>{});
    });
    const form=page.locator('form');
    const text=form.locator('textarea');
    const start=form.getByRole('button',{name:'Hlasové zadávanie'});
    const stop=form.getByRole('button',{name:'Zastaviť diktovanie'});

    // 1. The model is still being checked: the first press records at once, nothing asks for a second press.
    await text.fill('koncept');
    await start.click();
    await form.getByText('Počúvam…').waitFor();
    assert.equal(await page.evaluate(()=>counts.mic),1,'the first press opens the microphone');
    assert.equal(await stop.getAttribute('aria-pressed'),'true');
    await page.waitForTimeout(1200);
    await stop.click();
    await form.getByText('Prepisujem…').waitFor();
    await page.waitForTimeout(2600);
    assert.equal(posts.length,0,'no transcript is asked for before the model is ready');
    await page.evaluate(()=>{phase='ready';});
    await page.waitForFunction(()=>document.querySelector('textarea').value==='koncept prvá veta');
    assert.equal(posts.length,1);
    assert.equal(posts[0].type,'audio/wav');assert.equal(posts[0].head,'RIFF');
    assert.equal(await page.evaluate(()=>counts.native),0,'the browser recognizer is not the default');
    assert(posts[0].size>44 && posts[0].size<=964096,'one PCM16 recording within the server limit');
    assert.equal(await form.locator('.nx-compose-feedback').textContent(),'');
    assert.equal(await start.getAttribute('aria-pressed'),'false');
    assert.equal(await form.getByRole('button',{name:/Odoslať správu|Uložiť správu/}).isDisabled(),false);
    // Owner's request of 8. 12.: the sound never leaves Nexus. Where the Nexus server cannot be reached, the browser's
    // own recognizer is not used either; the owner learns that the service is not reachable.
    await page.evaluate(()=>{window.down=true;});
    await start.click();
    await form.getByText('Služba prepisu v Nexuse nie je dostupná.').waitFor();
    assert.equal(await page.evaluate(()=>counts.native),0,'the browser recognizer is never used');
    await page.evaluate(()=>{window.down=false;});

    // 2. A ready model: one press, a slow transcript says where it runs, the text lands at the caret.
    answer={status:200,body:{text:'druhá veta',language:'sk'},delay:6000};
    await start.click();await form.getByText('Počúvam…').waitFor();
    await page.waitForTimeout(800);await stop.click();
    await form.getByText('Prepisujem… Prepis beží na serveri a môže trvať až minútu.').waitFor({timeout:9000});
    await page.waitForFunction(()=>document.querySelector('textarea').value==='koncept prvá veta druhá veta',null,{timeout:9000});
    assert.equal(posts.length,2);

    // 3. The recognizer is busy with another recording: said in words, the draft stays.
    answer={status:429,body:{error:'dictation_busy'},delay:0};
    await start.click();await form.getByText('Počúvam…').waitFor();
    await page.waitForTimeout(600);await stop.click();
    await form.getByText('Prepis práve spracúva inú nahrávku. Skús to o chvíľu.').waitFor();
    assert.equal(await text.inputValue(),'koncept prvá veta druhá veta');

    // 4. The model did not pass its check: the recording is not sent and the owner learns it.
    await page.evaluate(()=>{phase='checking';});
    await start.click();await form.getByText('Počúvam…').waitFor();
    await page.waitForTimeout(600);await stop.click();
    await form.getByText('Prepisujem…').waitFor();
    await page.evaluate(()=>{phase='unavailable';});
    await form.getByText('Prepis sa nepodaril. Skús to znova.').waitFor({timeout:6000});
    assert.equal(posts.length,3,'an unavailable model receives no recording');

    // 5. A refused or missing microphone is named with the way out.
    await page.evaluate(()=>{phase='ready';refuse='NotAllowedError';});
    await start.click();
    await form.getByText('Prístup k mikrofónu nebol povolený. Povoľ ho pre túto stránku v nastaveniach prehliadača a stlač mikrofón znova.').waitFor();
    await page.evaluate(()=>{refuse='NotFoundError';});
    await start.click();
    await form.getByText('Mikrofón sa nenašiel. Pripoj ho a stlač mikrofón znova.').waitFor();
    assert.equal(await start.isDisabled(),false);
    // 6. A check of the transcriber that never answers ends with the operation: sending and the draft come back.
    const send=form.getByRole('button',{name:/Odoslať správu|Uložiť správu/});
    const draft=await text.inputValue(), asked=posts.length;
    await page.evaluate(()=>{refuse='';phase='checking';});
    await page.clock.install();
    await start.click();await form.getByText('Počúvam…').waitFor();
    await page.evaluate(()=>{window.hang=true;});
    await page.waitForTimeout(800);await page.clock.runFor(800);await stop.click();
    await form.getByText(/^Prepisujem…/).waitFor();
    // The recording is handed over in real time, so the clock is stepped until the check is asked again.
    let stepped=0;
    for(;stepped<30000 && await page.evaluate(()=>counts.hung||0)<2;stepped+=1000){await page.waitForTimeout(50);await page.clock.runFor(1000);}
    assert.ok(await page.evaluate(()=>counts.hung)>=2,'an unanswered check is asked again');
    // Owner's request of 8. 12.: a pending transcript never blocks sending.
    assert.equal(await send.isDisabled(),false);
    // The model has 90 seconds to get ready, also when its checks stay unanswered.
    await page.clock.runFor(96000-stepped);
    await form.getByText('Prepis sa nepodaril. Skús to znova.').waitFor();
    assert.equal(posts.length,asked,'no transcript is asked for after the limit');
    assert.equal(await text.inputValue(),draft,'the draft stays');
    assert.equal(await send.isDisabled(),false);
    assert.equal(await start.getAttribute('aria-pressed'),'false');
    // 7. Leaving the conversation ends the same wait; nothing is asked for afterwards.
    await page.evaluate(()=>{window.hang=false;});
    await start.click();await form.getByText('Počúvam…').waitFor();
    await page.evaluate(()=>{window.hang=true;});
    await page.waitForTimeout(800);await page.clock.runFor(800);await stop.click();
    await form.getByText(/^Prepisujem…/).waitFor();
    const hung=await page.evaluate(()=>counts.hung);
    await form.evaluate(node=>node.remove());
    await page.clock.runFor(200000);
    assert.equal(await page.evaluate(()=>counts.hung)-hung<=1,true,'the checks stop after leaving');
    assert.equal(posts.length,asked);
    console.log('PASS Chrome dictation: first press records while the model is checked, transcript waits for readiness, slow and busy states in words, refused and missing microphone named, an unanswered check ends with the operation.');
  }finally{await browser.close();}
}
run().catch(e=>{console.error(e.message);process.exitCode=1;});