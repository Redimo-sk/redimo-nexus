// SPDX-License-Identifier: AGPL-3.0-only
// Pass the output of check_meta_limits_portable.py. All browser routes are synthetic.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright');
const fx=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
assert.equal(fx.synthetic,true);
const provider=path.resolve(__dirname,'../foundation');
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try {
  const page=await browser.newPage({locale:'sk-SK',serviceWorkers:'block'}), errors=[], denied=[];
  page.on('pageerror',err=>errors.push(err.message));
  const allow=new Set(['owner-overview.js','provider-limits.js','provider-limits-guides.js','provider-limits-model.js','provider-limits-messages.js','provider-limits.css']);
  await page.route('**/*',route=>{
    const url=new URL(route.request().url()), name=url.pathname.slice(1);
    if(url.origin!=='https://limits.test'||(name&&!allow.has(name))){denied.push(name);return route.abort();}
    return route.fulfill({contentType:name.endsWith('js')?'text/javascript':name?'text/css':'text/html',body:name?fs.readFileSync(path.join(provider,name)):'<!doctype html><html lang="sk"><meta charset="utf-8"><main id="root"></main></html>'});
  });
  await page.clock.install({time:new Date(fx.at+5000)});
  await page.goto('https://limits.test/');
  await page.evaluate(async data=>{
    window.report={documents:{},notifications:{},provider_limits:data};
    window.calls=[];
    const add=(p,k,t)=>{const e=document.createElement(k);if(t!=null)e.textContent=t;p.append(e);return e;};
    const button=(p,t,fn)=>{const e=add(p,'button',t);e.onclick=fn;return e;};
    const request=async url=>{calls.push(url);if(url==='/owner-overview')return report;if(url==='/handbook')return {topics:[]};throw Error(url);};
    (await import('/owner-overview.js')).overview({pane:document.querySelector('#root'),title:()=>{},add,button,request});
  },fx.both);
  const cards=page.locator('nexus-provider-limits article');
  const row=s=>cards.filter({hasText:'Muse '+s.connection_id});
  const [a,b]=fx.both.services;
  await row(a).waitFor();
  assert.equal(await cards.count(),2);
  assert.deepEqual(await row(a).locator('.nx-limits-value').allTextContents(),['Využité 135 %','Využité 0 %']);
  assert.deepEqual(await row(b).locator('.nx-limits-value').allTextContents(),['Využité 17 %','Využité 0 %']);
  await page.evaluate(v=>{report.provider_limits=v;},fx.after);
  const refresh=page.getByRole('button',{name:'Obnoviť stav'});
  await refresh.click();
  await row(a).waitFor({state:'detached'});
  assert.equal(await cards.count(),1);
  assert.deepEqual(await row(b).locator('.nx-limits-value').allTextContents(),['Využité 17 %','Využité 0 %']);
  assert.equal((await page.evaluate(()=>calls)).includes('/terminal/status'),false);
  assert.deepEqual(denied,[]);assert.deepEqual(errors,[]);
  console.log(JSON.stringify({synthetic:true,chrome:browser.version(),rendered_connections:2,remaining_after_removal:1,external_requests:0,model_calls:0,backend:'fixture'}));
 } finally {await browser.close();}
})().catch(err=>{console.error(err.message);process.exitCode=1;});
