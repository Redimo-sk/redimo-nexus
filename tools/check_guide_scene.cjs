// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Usage: node tools/check_guide_scene.cjs /path/to/assembled/foundation
// Uses an isolated headless Chrome with software WebGL. No accounts or external network.
const {chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),http=require('node:http'),os=require('node:os');
const {pathToFileURL}=require('node:url');
const assert=require('node:assert/strict');
const root=path.resolve(process.argv[2]||path.join(__dirname,'../foundation'));
const server=http.createServer((req,res)=>{
  const url=new URL(req.url,'http://localhost');
  const file=url.pathname==='/start'?'START.html':url.pathname.slice(1);
  if(!/^[a-zA-Z0-9._-]+$/.test(file)){res.writeHead(404).end();return;}
  const loc=path.join(root,file);
  if(!fs.existsSync(loc)){res.writeHead(404).end();return;}
  const mime={'.html':'text/html','.js':'application/javascript','.css':'text/css','.json':'application/json','.webp':'image/webp','.svg':'image/svg+xml','.mp3':'audio/mpeg','.wav':'audio/wav','.woff2':'font/woff2'};
  res.setHeader('content-type',mime[path.extname(file)]||'application/octet-stream');
  res.setHeader('content-security-policy',"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; connect-src 'self'; font-src 'self'; base-uri 'none'");
  fs.createReadStream(loc).pipe(res);
});
(async()=>{
  await new Promise(ok=>server.listen(0,'127.0.0.1',ok));
  let browser,appContext,appProfile;
  try{
    browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--enable-unsafe-swiftshader','--use-angle=swiftshader']});
    for(const mode of ['file','http','sensor','app']){
      const options={viewport:{width:mode==='sensor'?420:1440,height:900},hasTouch:mode==='sensor',isMobile:mode==='sensor'};
      const origin='http://127.0.0.1:'+server.address().port;
      if(mode==='app'){
        appProfile=fs.mkdtempSync(path.join(os.tmpdir(),'nexus-guide-app-test-'));
        appContext=await chromium.launchPersistentContext(appProfile,{...options,channel:'chrome',headless:true,
          args:['--app=about:blank','--disable-background-networking','--enable-unsafe-swiftshader','--use-angle=swiftshader']});
      }
      const ctx=mode==='app'?appContext:await browser.newContext(options);
      const page=mode==='app'?(ctx.pages()[0]||await ctx.newPage()):await ctx.newPage();
      const outside=[],errors=[];
      await page.route('**/*',r=>{
        if(/^https?:/.test(r.request().url())&&new URL(r.request().url()).origin!==origin){
          outside.push(r.request().url());return r.abort();
        }
        return r.continue();
      });
      page.on('pageerror',e=>errors.push(String(e)));
      await page.addInitScript(()=>{
        window.sceneEvidence={audioFrames:0,decoded:[],sources:0,tilts:0};
        const d=AudioContext.prototype.decodeAudioData;
        AudioContext.prototype.decodeAudioData=function(bytes,...rest){
          const size=bytes.byteLength,p=d.call(this,bytes,...rest);
          p.then(b=>sceneEvidence.decoded.push([size,b.duration]),()=>{});return p;
        };
        const start=AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start=function(...args){sceneEvidence.sources++;return start.apply(this,args);};
        const connect=AudioNode.prototype.connect;
        AudioNode.prototype.connect=function(destination,...args){
          if(destination instanceof AudioDestinationNode){
            const analyser=this.context.createAnalyser();
            connect.call(this,analyser);
            const samples=new Float32Array(analyser.fftSize);
            const timer=setInterval(()=>{
              analyser.getFloatTimeDomainData(samples);
              if(samples.some(v=>Math.abs(v)>0.00001)){sceneEvidence.audioFrames++;clearInterval(timer);}
            },25);
          }
          return connect.call(this,destination,...args);
        };
        addEventListener('redimo:tilt',e=>{if(e.detail.x||e.detail.y)sceneEvidence.tilts++;});
      });
      await page.goto(['http','app'].includes(mode)?origin+'/start':pathToFileURL(path.join(root,'START.html')).href);
      await page.waitForFunction(()=>document.querySelector('redimo-optics')?.dataset.guideScene==='ready');
      assert.equal(await page.locator('redimo-optics').count(),1);
      if (mode === 'file' || mode === 'http') {
        const originalTheme = await page.locator('html').getAttribute('data-theme');
        await page.keyboard.press('Tab');
        for (const [theme, expected] of [['light','rgb(7, 88, 119)'], ['dark','rgb(120, 219, 244)'], ['hc','rgb(255, 255, 255)']]) {
          await page.evaluate(value => document.documentElement.dataset.theme = value, theme);
          for (const selector of ['header button', 'main a', 'footer a', '.nx-scene-rail button']) {
            const control = page.locator(selector + ':visible').first();
            await control.focus();
            const style = await control.evaluate(el => {
              const css = getComputedStyle(el);
              return [el.matches(':focus-visible'), css.outlineStyle, css.outlineColor];
            });
            assert.equal(style[0], true, selector);
            assert.notEqual(style[1], 'none', selector);
            assert.equal(style[2], expected, selector);
          }
        }
        await page.evaluate(original => {
          document.activeElement?.blur();
          if (original === null) document.documentElement.removeAttribute('data-theme');
          else document.documentElement.dataset.theme = original;
        }, originalTheme);
      }
      const rail=page.locator('.nx-scene-rail'),stage=page.locator('.nx-stage');
      const box=await rail.boundingBox(),stageBox=await stage.boundingBox();
      assert.ok(box&&stageBox&&box.x+box.width<=stageBox.x+stageBox.width+2&&box.y+box.height<=stageBox.y+stageBox.height+2);
      const motion=rail.locator('[data-rd-t-pause]');
      const musicBox=await rail.locator('[data-rd-hudba-tlacidlo]').boundingBox();
      const footer=await page.locator('footer').boundingBox();
      assert.ok(musicBox&&footer&&musicBox.y+musicBox.height<=footer.y+1);
      assert.ok(musicBox.y+musicBox.height>stageBox.y+stageBox.height-100);
      const scroller=page.locator('.nx-scroll');
      const layout=await scroller.evaluate(scroll=>{
        const rail=document.querySelector('.nx-scene-rail');
        const stage=document.querySelector('.nx-stage');
        const width=scroll.getBoundingClientRect().width;
        const oldDisplay=rail.style.display;
        rail.style.display='none';
        const withoutControls=scroll.getBoundingClientRect().width;
        rail.style.display=oldDisplay;
        return {width,withoutControls,stage:stage.getBoundingClientRect().width};
      });
      assert.equal(layout.width,layout.withoutControls,'Scene controls must float over the page');
      assert.ok(Math.abs(layout.stage-layout.width)<=1,'The page scrollport must use the full stage');
      const scroll=await scroller.evaluate(el=>{
        const before=el.scrollTop;el.scrollTop=500;return {before,after:el.scrollTop,height:el.scrollHeight,visible:el.clientHeight};
      });
      assert.ok(scroll.after>scroll.before);
      assert.deepEqual(await page.locator('footer').boundingBox(),footer);
      assert.deepEqual(await rail.locator('[data-rd-hudba-tlacidlo]').boundingBox(),musicBox);
      await scroller.evaluate(el=>{el.scrollTop=0;});
      await motion.click();assert.equal(await motion.getAttribute('aria-pressed'),'false');
      assert.equal(await page.locator('redimo-optics').evaluate(el=>el.enabled),false);
      await motion.click();assert.equal(await motion.getAttribute('aria-pressed'),'true');
      if(mode==='sensor'){
        const toggle=rail.locator('redimo-naklon button');
        await toggle.waitFor({state:'visible'});
        if(await toggle.getAttribute('aria-pressed')!=='true')await toggle.click();
        await page.evaluate(async()=>{
          for(const [beta,gamma] of [[5,5],[6,6],[12,17],[16,21],[20,24]]){
            dispatchEvent(new DeviceOrientationEvent('deviceorientation',{beta,gamma,alpha:0}));
            await new Promise(ok=>setTimeout(ok,80));
          }
        });
        await page.waitForFunction(()=>sceneEvidence.tilts>0);
      }else{
        await page.mouse.move(900,530);
        await page.waitForFunction(()=>{const e=document.querySelector('redimo-optics');return e.glass?.frames>0 && e.dataset.glass==='on';},{},{timeout:20000});
      }
      await page.mouse.move(260,340);
      await page.waitForFunction(()=>document.documentElement.dataset.rdLight==='on');
      const beforeLight=await page.locator('redimo-optics').evaluate(el=>[el.targetX,el.targetY]);
      await page.mouse.move(870,530);
      await page.waitForFunction(before=>{
        const el=document.querySelector('redimo-optics');return el.targetX!==before[0]||el.targetY!==before[1];
      },beforeLight);
      const music=rail.locator('[data-rd-hudba-tlacidlo]');
      if(await music.getAttribute('aria-pressed')!=='true')await music.click();
      await page.mouse.move(620,420);await page.mouse.down();await page.mouse.up();
      await page.waitForFunction(()=>sceneEvidence.decoded.length>=2&&sceneEvidence.audioFrames>0,{},{timeout:25000});
      const slider=rail.locator('[data-rd-hudba-posuvnik]');
      await music.hover();
      await slider.evaluate(el=>{el.value='28';el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));});
      assert.equal(await slider.inputValue(),'28');
      await page.waitForFunction(()=>JSON.parse(localStorage.getItem('redimo.hudba.v1'))?.hlasitost===28);
      const evidence=await page.evaluate(()=>({
        ...sceneEvidence, glass:document.querySelector('redimo-optics').dataset.glass,
        frames:document.querySelector('redimo-optics').glass?.frames,
        lighting:document.documentElement.dataset.rdLight==='on', motion:document.querySelector('redimo-optics').enabled,
        music:document.querySelector('[data-rd-hudba-tlacidlo]').getAttribute('aria-pressed')}));
      assert.equal(evidence.lighting,true);assert.equal(evidence.music,'true');assert.deepEqual(outside,[]);assert.deepEqual(errors,[]);
      assert.deepEqual(evidence.decoded.map(x=>x[0]).sort((a,b)=>a-b),[751431,935437]);
      if (mode === 'file' || mode === 'http') {
        // The handbook header no longer repeats the console's guide links; follow the article's own link.
        await page.locator('article#obsah a[href="KLUCE.html"]').first().click();
        await page.waitForURL(/KLUCE\.html/);
        assert.equal(ctx.pages().length, 1);
        await page.locator('a.rd-header__logo').focus();
        await page.keyboard.press('Enter');
        assert.equal(await page.locator('article h1').evaluate(h => document.activeElement === h), true);
        const outline = await page.locator('article h1').evaluate(h => ({
          heading:getComputedStyle(h).outlineStyle,
          text:getComputedStyle(h.querySelector('.rd-kristal')).outlineStyle,
          cue:getComputedStyle(h).textDecorationLine
        }));
        assert.deepEqual(outline, {heading:'none', text:'none', cue:'underline'});
        await page.locator('article p').first().click();
        assert.equal(await page.locator('article').evaluate(a => getComputedStyle(a).outlineStyle), 'none');
        await page.keyboard.press('Tab');
        assert.equal(await page.evaluate(() => document.activeElement.matches(':focus-visible') &&
          getComputedStyle(document.activeElement).outlineStyle !== 'none'), true);
        const original = page.url();
        const external = page.getByRole('link', {name:'Oficiálny postup pre 1Password', exact:true});
        const destination = await external.getAttribute('href');
        await ctx.route(destination, route => route.fulfill({contentType:'text/html', body:'<title>Reference</title>'}));
        const [opened] = await Promise.all([ctx.waitForEvent('page'), external.click()]);
        await opened.waitForURL(destination);
        assert.equal(await opened.evaluate(() => window.opener), null);
        assert.equal(page.url(), original);
        await opened.close();
      }
      console.log(JSON.stringify({mode,musicBox,stageBox,footer,scroll,evidence}));
      await ctx.close();
    }
  }finally{if(appContext)await appContext.close();if(browser)await browser.close();if(appProfile)fs.rmSync(appProfile,{recursive:true,force:true});await new Promise(ok=>server.close(ok));}
})().catch(err=>{console.error(err);process.exitCode=1;});
