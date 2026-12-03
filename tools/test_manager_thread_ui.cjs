// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const {chromium}=require('playwright');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const assert=require('node:assert/strict');

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    for(const width of [320,1280]){
      const page=await browser.newPage({viewport:{width,height:800}});
      await page.route('https://fixture.invalid/**',r=>{
        if(new URL(r.request().url()).pathname==='/agent-readiness.js')return r.fulfill({
          contentType:'text/javascript',body:readFileSync(join(__dirname,'../foundation/agent-readiness.js'))});
        return r.fulfill({contentType:'text/html',body:'<main></main>'});
      });
      await page.goto('https://fixture.invalid');
      await page.evaluate(async()=>{
        const {renderReadiness}=await import('/agent-readiness.js');
        function add(p,t,text){const e=document.createElement(t);if(text)e.textContent=text;p.append(e);return e;}
        function button(p,text,fn){const b=add(p,'button',text);b.onclick=fn;return b;}
        window.writes=[];window.opened=[];
        const request=async(path,payload)=>{
          if(path==='/agent-readiness')return {agents:['A','B'].map(id=>({id,name:id,provider:id,limits:[]}))};
          if(!payload)return {threads:[{agent_key:'B',thread_id:81,epoch:1}]};
          window.writes.push(payload);return {thread_id:82};
        };
        renderReadiness(document.querySelector('main'),{add,button,request,openThread:id=>window.opened.push(id)});
      });
      const reset=page.getByRole('button',{name:'Obnoviť vlákno',exact:true});
      await reset.waitFor();assert.equal(await reset.count(),1);
      await page.getByText('Otvoriť hlavné vlákno').click();
      page.once('dialog',d=>d.dismiss());await reset.click();
      assert.equal(await page.evaluate(()=>writes.length),0);
      page.once('dialog',d=>d.accept());await reset.click();
      const [writes,opened]=await page.evaluate(()=>[window.writes,window.opened]);
      assert.deepEqual(opened,[81,82]);assert.equal(writes.length,1);
      assert.equal(writes[0].agent,'B');assert.equal(writes[0].thread,81);assert.equal(writes[0].confirm,true);
      console.log(width+'px: only the bound identity can open or explicitly renew its conversation');
      await page.close();
    }
  } finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
