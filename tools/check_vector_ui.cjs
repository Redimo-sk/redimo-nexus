// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Optional development check using installed Playwright and an isolated Edge profile.
const {chromium}=require('playwright');
const {readFileSync}=require('node:fs');
const {resolve}=require('node:path');
const assert=require('node:assert/strict');
const script=readFileSync(resolve(__dirname,'../foundation/app.js'));
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking']});
  try {
    for(const width of [390,1440]){
      const page=await browser.newPage({viewport:{width,height:900}});
      const state={
        first:1,mode:'owner-mariadb',kind:[{code:'chat',label:'Rozhovory'},{code:'project',label:'Projekty'}],
        item:[{id:1,name:'First',kind:'chat'},{id:2,name:'Project Alpha',kind:'chat',project:true}],
        message:[{thread:2,body:'test',at:'12:00'}],link:[],subscription:[]};
      let approval='unapproved';
      const ops=[];
      await page.route('**/*',async r=>{
        const url=new URL(r.request().url());
        if(url.hostname!=='test.invalid')return r.abort();
        if(url.pathname==='/')return r.fulfill({contentType:'text/html',body:`<meta charset="utf-8"><nav id="nav"></nav><main id="content"></main><p id="status"></p><input id="search"><script>
        function composeChat(){} function displayLocalRecipients(){}
        function displayChatFiles(node){const b=document.createElement('button');b.textContent='Original';b.dataset.uploadId='3';node.append(b);}
        </script><script src="/app.js"></script>`});
        if(url.pathname==='/app.js')return r.fulfill({contentType:'text/javascript; charset=utf-8',body:script});
        if(url.pathname==='/state')return r.fulfill({json:state});
        if(url.pathname!=='/vector-documents')return r.abort();
        const data=r.request().postDataJSON();ops.push(data.op);
        let result={};
        if(data.op==='summary')result={approved:0};
        if(data.op==='status')result={documents:[{id:3,name:'a.txt',state:approval}]};
        if(data.op==='grant')approval='approved';
        if(data.op==='index')approval='indexed';
        if(data.op==='revoke')approval='unapproved';
        if(data.op==='search')result={hits:approval==='indexed'?[{doc:3,name:'a.txt'}]:[]};
        return r.fulfill({json:result});
      });
      await page.goto('http://test.invalid/');
      await page.evaluate(()=>{location.hash='#/nexus/projekty';});
      await page.getByText('Schválené zdroje pre lokálne vyhľadávanie: 0').waitFor();
      await page.locator('#nav').getByRole('link',{name:'Project Alpha'}).click();
      await page.getByText('Lokálne vyhľadávanie v dokumentoch projektu').click();
      await page.getByText('Bez súhlasu',{exact:false}).waitFor();
      assert.equal(ops.includes('index'),false);
      await page.getByRole('button',{name:'Povoliť lokálne indexovanie'}).click();
      await page.getByRole('button',{name:'Indexovať schválený obsah'}).click();
      await page.getByText('Zaindexované',{exact:false}).waitFor();
      await page.getByLabel('Hľadať v povolených dokumentoch').fill('backup');
      await page.getByRole('button',{name:'Vyhľadať',exact:true}).click();
      await page.getByRole('button',{name:'a.txt'}).click();
      assert.equal(await page.evaluate(()=>document.activeElement.dataset.uploadId),'3');
      await page.getByRole('button',{name:'Odobrať prístup a odstrániť vektor'}).click();
      await page.getByText('Bez súhlasu',{exact:false}).waitFor();
      await page.getByRole('button',{name:'Vyhľadať',exact:true}).click();
      await page.getByText('Žiadne dostupné výsledky.').waitFor();
      await page.close();
      console.log(width+': zero, consent, index, search, source focus, revoke and empty results passed');
    }
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
