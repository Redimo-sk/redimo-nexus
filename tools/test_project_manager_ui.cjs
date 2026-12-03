// SPDX-License-Identifier: AGPL-3.0-only
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path');
const assert=require('node:assert/strict');

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try{
    for(const width of [390,1280]){
      const page=await browser.newPage({viewport:{width,height:820}});
      let assigned=false,revision=0;
      const script=fs.readFileSync(path.join(__dirname,'../foundation/organization-register.js'),'utf8');
      await page.route('https://nexus.invalid/**',async route=>{
        const url=new URL(route.request().url());
        if(url.pathname==='/register.js')return route.fulfill({contentType:'text/javascript',body:script});
        if(url.pathname==='/organization')return route.fulfill({json:[
          {kind:'project',id:'1',parent:null,label:'Fixture project',thread_id:4},
          ...(assigned?[{kind:'member',id:'2',parent:'1',label:'Fixture manager'}]:[])
        ]});
        if(url.pathname==='/project-membership'){
          const data=route.request().postDataJSON(); assert.equal(data.project,1);
          if(data.action!=='list'){
            assert.equal(data.revision,revision);assert.equal(data.connection_id,'fixture');
            assigned=data.action==='add';if(assigned)revision++;
          }
          return route.fulfill({json:{managers:[{agent_name:'Fixture manager',connection_id:'fixture',revision,assigned}]}});
        }
        if(url.pathname!=='/') throw Error('unexpected network request');
        return route.fulfill({contentType:'text/html; charset=utf-8',body:`<main></main><script type=module>
          import {showOrganization} from '/register.js';
          function add(p,t,s){const e=document.createElement(t);if(s)e.textContent=s;p.append(e);return e}
          function button(p,s,f){const e=add(p,'button',s);e.onclick=f;return e}
          async function request(url,d){return (await fetch(url,d?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)}:{})).json()}
          showOrganization(document.querySelector('main'),{add,button,request,openItem(){},first:1});
          </script>`});
      });
      await page.goto('https://nexus.invalid/');
      await page.getByText('Fixture project').click();
      await page.getByRole('button',{name:'Spravovať manažérov projektu'}).click();
      await page.getByRole('button',{name:'Priradiť k projektu'}).press('Enter');
      await page.getByRole('listitem',{name:'',exact:true}).filter({hasText:'Fixture manager'}).waitFor();
      await page.getByRole('button',{name:'Odobrať z projektu'}).click();
      await page.getByText('Projekt zatiaľ nemá priradených agentov.').waitFor();
      assert.equal(assigned,false);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      await page.close();
      console.log('PASS Chrome project manager add/remove with keyboard and refreshed member list',width);
    }
  }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
