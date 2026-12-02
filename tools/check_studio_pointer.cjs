// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Offline parity checks for the native Studio pointer artwork and detached light bead.
const assert=require('node:assert/strict'), crypto=require('node:crypto'),fs=require('node:fs'),
      http=require('node:http'),path=require('node:path');
const {chromium}=require('playwright'),{pathToFileURL}=require('node:url');
const root=path.resolve(process.argv[2]||path.join(__dirname,'../foundation'));
// Reference: redimo-web fd07ee5f88f25cfb12d457746d988a1cbbb5a25e,
// src/styles/opticke-prechody.css, src/components/redimo/Osvetlenie.astro,
// public/obraz/redimo-vyvoj/kurzor-sklo{,-akcia}.svg. Compared to the
// public redimo.sk export /_astro/Footer.DducE98D.css on 2026-12-02.
// Normalize only the mount-relative asset prefix.
for(const filename of ['site-studio.css','guide-studio.css']){
  const css=fs.readFileSync(path.join(root,filename),'utf8');
  const start=css.indexOf('@media(hover:hover)and (pointer:fine)and (forced-colors:none){html:not([data-theme=hc]) body.redimo-studio{--rd-pointer:');
  assert.ok(start>=0,filename);
  const end='cursor:not-allowed}}',finish=css.indexOf(end,start);
  assert.ok(finish>start);
  const rules=css.slice(start,finish+end.length).replaceAll('url(/','url(');
  assert.equal(crypto.createHash('sha256').update(rules).digest('hex'),
    '465e8d3285ea3e60ec437f6765ddfa03c05cc070eecce67ed219156767711082');
}
const art={'kurzor-sklo.svg':'330e9c6497a5691107a7204f296bb46a7c04cf0bf2c6ed65a2ad826e61f3a0e3',
           'kurzor-sklo-akcia.svg':'3e7319b466d68e6aabb3df9932b89d34aa0ae106374115a0a5fde6b9ff393630'};
for(const [name,sha] of Object.entries(art))assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path.join(root,name))).digest('hex'),sha);
const server=http.createServer((req,res)=>{
  const name=({'/':'index.html','/start':'START.html'})[req.url]||new URL(req.url,'http://localhost').pathname.slice(1);
  if(!/^[a-zA-Z0-9._-]+$/.test(name)||!fs.existsSync(path.join(root,name)))return res.writeHead(404).end();
  const types={'.html':'text/html','.css':'text/css','.js':'application/javascript','.svg':'image/svg+xml','.json':'application/json','.webp':'image/webp','.woff2':'font/woff2'};
  res.setHeader('content-type',types[path.extname(name)]||'application/octet-stream');
  res.setHeader('content-security-policy',"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; connect-src 'self'; font-src 'self'; base-uri 'none'");
  fs.createReadStream(path.join(root,name)).pipe(res);
});
(async()=>{
  let browser;
  try{
    await new Promise(ok=>server.listen(0,'127.0.0.1',ok));
    const origin='http://127.0.0.1:'+server.address().port;
    browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
    for(const url of [origin+'/',origin+'/start',pathToFileURL(path.join(root,'START.html')).href]){
      for(const touch of [false,true]){
        const ctx=await browser.newContext({hasTouch:touch,isMobile:touch,viewport:{width:touch?420:1280,height:800}});
        try{
          const page=await ctx.newPage(), requests=new Set();
          await page.route('**/*',r=>/^https?:/.test(r.request().url())&&new URL(r.request().url()).origin!==origin?r.abort():r.continue());
          page.on('requestfinished',r=>requests.add(new URL(r.url()).pathname.split('/').pop()));
          async function until(fn){
            for(let attempt=0;attempt<100;attempt++){
              if(await page.evaluate(fn))return;
              await new Promise(ok=>setTimeout(ok,35));
            }
            throw Error('Timed out: '+fn);
          }
          await page.goto(url);
          await until(()=>!!customElements.get('redimo-svetlo'));
          // Non-interactive background, action, editable text and disabled UI in
          // this page's real cascade. Inject only the probes missing in the guide.
          await page.evaluate(()=>{
            const node=document.createElement('div');node.id='pointer-check';
            node.innerHTML='<a href="#target">Link</a><input type="text"><button disabled>Disabled</button><button>Action</button><p>Paragraph</p>';
            document.querySelector('main').append(node);
          });
          async function metrics(){
            return page.evaluate(()=>{
              const cursor=el=>getComputedStyle(el).cursor;
              const el=document.querySelector('#pointer-check'),light=document.querySelector('redimo-svetlo'),
                    bead=light.querySelector('.rd-svetielko');
              return {body:cursor(document.body),link:cursor(el.children[0]),input:cursor(el.children[1]),
                disabled:cursor(el.children[2]),button:cursor(el.children[3]),text:cursor(el.children[4]),
                dot:getComputedStyle(bead).opacity,held:light.hasAttribute('data-held'),transform:bead.style.transform,
                lightActive:document.documentElement.dataset.rdLight==='on',beads:document.querySelectorAll('redimo-svetlo .rd-svetielko').length};
            });
          }
          if(touch){
            await page.touchscreen.tap(200,280);
            await until(()=>!document.querySelector('redimo-svetlo').hasAttribute('data-held'));
          }else{
            await page.mouse.move(220,280);await page.mouse.move(450,340,{steps:8});
          }
          if(!touch)await until(()=>document.querySelector('redimo-svetlo').hasAttribute('data-held'));
          let current=await metrics();
          console.log(url.replace(origin,'HTTP').split('/').pop()||'workspace',touch?'touch':'mouse',JSON.stringify(current));
          if(!touch){
            assert.match(current.body,/kurzor-sklo[.]svg"\) 3 2, auto$/);
            assert.match(current.link,/kurzor-sklo-akcia[.]svg"\) 14 3, pointer$/);
            assert.equal(current.link,current.button);assert.equal(current.disabled,'not-allowed');
            assert.equal(current.input,'auto');assert.equal(current.text,'auto');
            assert.equal(current.beads,1);assert.ok(current.held&&current.lightActive&&current.transform);
            assert.ok(Object.keys(art).every(name=>requests.has(name)));
            await page.emulateMedia({reducedMotion:'reduce'});
            await until(()=>!document.documentElement.dataset.rdLight);
            await until(()=>Number(getComputedStyle(document.querySelector('.rd-svetielko')).opacity)===0);
            current=await metrics();assert.match(current.body,/kurzor-sklo[.]svg/);assert.equal(current.held,false);
            await page.emulateMedia({forcedColors:'active'});assert.doesNotMatch((await metrics()).body,/kurzor-sklo/);
          }else assert.doesNotMatch(current.body,/kurzor-sklo/);
        }finally{await ctx.close();}
      }
    }
  }finally{if(browser)await browser.close();await new Promise(ok=>server.close(ok));}
})().catch(err=>{console.error(err);process.exitCode=1;});
