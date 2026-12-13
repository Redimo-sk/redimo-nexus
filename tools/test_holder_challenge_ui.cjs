// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
// Discrete responses, no login, account or access to the network.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright');
const source=fs.readFileSync(process.argv[2] || path.join(__dirname,'../foundation/onboarding.js'));
const checks=[];
const html=String.raw`<!doctype html><meta charset="utf-8"><main></main><script>
const pane=document.querySelector('main'),token='synthetic';
const nameKey=location.pathname.slice(1);
const db={first:'qa',l0_providers:[{provider_key:nameKey,display_name:nameKey,application:nameKey,
  app_installed:true,modes:['subscription'],access:{methods:[{id:nameKey==='codex'?'chatgpt_device':'grok_device',
    nexus_mode:'subscription',label_sk:'Test',app_installed:true,flow:'device'}]}}]};
function add(p,tag,text){const n=document.createElement(tag);if(text)n.textContent=text;p.append(n);return n;}
function field(p,text){return add(add(p,'label',text),'select');}
function button(p,text,fn){const n=add(p,'button',text);n.addEventListener('click',fn);return n;}
const ownerAccessError=async response=>Object.assign(Error('no access'),{status:response.status});
const make=label=>({ready:false,login_state:'pending',connection_id:label,url:'https://mock.invalid/'+label,code:'QA-'+label});
const send=(d,s=200)=>new Response(JSON.stringify(d),{status:s});
const calls=[],queue=[],writes=[];
let current=make('A'),snapshot=null,resolveLate=null;
const chat={snapshot:()=>snapshot || Promise.resolve({attempts:[]}),connectionState:()=>{}};
window.fetch=async (url,options)=>{
  if(url!=='/provider')throw Error('invalid route');
  const data=JSON.parse(options.body);calls.push(data.action);
  if(data.provider!==nameKey || (data.action==='status' && 'connection_id' in data))throw Error('wrong shape');
  if(data.action!=='status')writes.push([data.action,data.connection_id]);
  return queue.length?queue.shift()():send(current);
};
const tick=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
const check=()=>window.dispatchEvent(new Event('focus'));
const timers=new Set();
let counter=0;
window.setTimeout=()=>{timers.add(++counter);return counter;};
window.clearTimeout=id=>timers.delete(id);
</script><script src="/onboarding.js"></script><script>window.ui=showOnboarding(pane,chat,nameKey)</script>`;
async function main(){
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const errors=[];
  try{
    for(const provider of ['codex','grok']){
      const ctx=await browser.newContext({serviceWorkers:'block'});
      await ctx.route('**/*',r=>{
        const url=new URL(r.request().url());
        if(url.origin==='https://nexus.invalid'){
          if(url.pathname==='/'+provider)return r.fulfill({contentType:'text/html',body:html});
          if(url.pathname==='/onboarding.js')return r.fulfill({contentType:'application/javascript',body:source});
        }
        errors.push('unexpected request');return r.abort();
      });
      const p=await ctx.newPage();
      p.setDefaultTimeout(5000);
      p.on('pageerror',()=>errors.push('page error'));
      const refresh=p.getByRole('button',{name:'Obnoviť stav'});
      const challenge=p.locator('[data-challenge]');
      const focusedState=()=>p.waitForFunction(()=>{
        const el=document.querySelector('[data-login-state]');
        return !!el && document.activeElement===el && el.tabIndex===-1;
      },null,{timeout:2000});
      const recover=async(label,expected)=>{
        const notice=p.locator('[role=status]').filter({hasText:'Vybraný účet sa medzitým zmenil'});
        await notice.waitFor();
        assert.equal(await notice.evaluate(el=>document.activeElement===el && el.nextElementSibling?.tagName==='BUTTON'),true);
        assert.equal(await notice.innerText(),'Vybraný účet sa medzitým zmenil, napríklad v inom okne. Nič sa neodpojilo ani nespustilo. Obnov stav a skontroluj, ktorý účet je teraz vybraný.');
        assert.equal(await p.locator('[data-challenge] a').count(),0);
        assert.equal(await p.evaluate(()=>calls.at(-1)),label);
        assert.equal(await p.evaluate(()=>timers.size),0);
        await p.keyboard.press('Tab');
        assert.ok(await refresh.evaluate(el=>el===document.activeElement));
        await p.keyboard.press('Enter');
        await p.evaluate(()=>tick());
        assert.equal(await notice.count(),0);
        await focusedState();
        assert.equal(await p.evaluate(()=>calls.at(-1)),'status');
        assert.deepEqual(await p.evaluate(()=>writes.at(-1)),[label,expected]);
        checks.push(provider+' '+label+' conflict focus and manual refresh');
      };
      const step=async(label,expected)=>{
        await p.evaluate(()=>tick());
        assert.equal(await challenge.count(),expected?1:0,provider+' '+label+' count');
        if(expected){
          assert.ok((await challenge.innerText()).includes('QA-'+expected),provider+' '+label+' content');
          assert.equal(await challenge.locator('a').getAttribute('href'),'https://mock.invalid/'+expected);
        }
        checks.push(provider+' '+label);
      };
      await p.goto('https://nexus.invalid/'+provider);
      if(provider==='grok')await p.locator('select').selectOption('subscription');
      await challenge.waitFor();
      await p.evaluate(()=>{current=make('B');});
      await refresh.click();
      await step('same method refresh','B');
      await p.evaluate(()=>{current={...make('C'),connection_id:'B'};check();});
      await step('same connection rotated code','C');
      await p.evaluate(()=>{current={...make('D'),connection_id:'B',url:undefined,code:undefined};check();});
      await step('other session has no code');
      await p.evaluate(()=>{current=make('D');check();});
      await step('code reappears for owner','D');
      await p.evaluate(()=>{snapshot=new Promise(r=>{resolveLate=r;});current=make('E');});
      const trigger=await refresh.elementHandle();
      await refresh.click();
      await step('pending snapshot');
      await trigger.evaluate(b=>{
        if(!b.isConnected || !b.disabled)throw Error('refresh not pending');
        const input=add(document.body,'input');
        input.id='outside-panel';input.focus();
        if(document.activeElement!==input)throw Error('outside input not focused');
        resolveLate({attempts:[]});snapshot=null;
      });
      // action() re-enables the old button in finally, after refreshHolder returns.
      await p.waitForFunction(b=>!b.isConnected && !b.disabled,trigger,{timeout:2000});
      await step('new snapshot','E');
      const outside=p.locator('#outside-panel');
      assert.ok(await outside.evaluate(el=>document.activeElement===el));
      checks.push(provider+' pending refresh keeps focus outside panel');
      await outside.evaluate(el=>el.remove());
      await trigger.dispose();
      for(const status of [409,503,401,403]){
        await p.evaluate(s=>{queue.push(()=>send({error:'agent_connection_changed'},s));check();},status);
        await step('remove on '+status);
        if(status===401 || status===403){
          assert.equal(await p.evaluate(()=>timers.size),0);
          const count=await p.evaluate(()=>calls.length);
          await p.evaluate(async()=>{check();await tick();});
          assert.equal(await p.evaluate(()=>calls.length),count);
        }
        await refresh.click();
        await step('manual recovery '+status,'E');
      }
      for(const status of [200,403,409]){
        await p.evaluate(async()=>{resolveLate=null;queue.push(()=>new Promise(r=>{resolveLate=r;}));check();await tick();});
        await p.evaluate(()=>{current=make('F');});
        await refresh.click();
        await p.evaluate(s=>resolveLate(send(s===200?make('A'):{error:'agent_connection_changed'},s)),status);
        await step('late status '+status,'F');
      }
      await p.evaluate(()=>{current={...make('A'),connection_id:' '};check();});
      await step('blank binding');
      await p.evaluate(()=>{current=make('G');snapshot=Promise.reject(Error('down'));snapshot.catch(()=>{});});
      await refresh.click();
      await step('snapshot failure');
      await p.evaluate(()=>{snapshot=null;check();});
      await step('recovery after failure','G');
      await p.evaluate(()=>{snapshot=Promise.reject(Error('unavailable'));snapshot.catch(()=>{});queue.push(()=>send({},403));});
      await refresh.click();
      await step('denial and snapshot failure');
      assert.equal(await p.evaluate(()=>timers.size),0);
      await p.waitForFunction(()=>{
        const el=document.activeElement;
        return el?.matches('[role="status"]') && el.textContent==='no access' && el.tabIndex===-1;
      },null,{timeout:2000});
      const login=p.getByRole('button',{name:provider==='codex'?'Prihlásiť cez ChatGPT':'Prihlásiť sa u poskytovateľa'});
      const setIdle=async()=>{
        await p.evaluate(()=>{snapshot=null;current={ready:false,login_state:'idle',connection_id:'X'};});
        await refresh.click();await login.waitFor();
      };
      await setIdle();
      await focusedState();
      await p.evaluate(()=>{queue.push(()=>send({...make('Z'),connection_id:null}));});
      await login.click();
      await step('login without connection');
      await setIdle();
      await p.evaluate(()=>{resolveLate=null;queue.push(()=>new Promise(r=>{resolveLate=r;}));});
      await login.click();
      await p.evaluate(()=>{current=make('H');});
      await refresh.click();
      await p.evaluate(()=>resolveLate(send({error:'agent_connection_changed'},409)));
      await step('late login conflict','H');
      assert.equal(await p.evaluate(()=>calls.filter(x=>x==='login').length),2);
      assert.equal(await p.evaluate(()=>calls.some(c=>c!=='status'&&c!=='login')),false);
      assert.deepEqual(await p.evaluate(()=>writes),[['login','X'],['login','X']]);
      await setIdle();
      await p.evaluate(()=>{current={...make('B'),ready:true};queue.push(()=>send({error:'agent_connection_changed'},409));});
      await login.click();
      await step('late login from X cannot start B');
      await recover('login','X');
      const disconnect=p.getByRole('button',{name:'Odpojiť účet'});
      await disconnect.waitFor();
      await p.evaluate(()=>{current={...make('C'),ready:true};queue.push(()=>send({error:'agent_connection_changed'},409));});
      await disconnect.click();
      await step('late disconnect of B cannot remove C');
      await recover('disconnect','B');
      const before=await p.evaluate(()=>writes.length);
      for(const status of [401,403]){
        await p.evaluate(s=>{queue.push(()=>send({},s));},status);
        await disconnect.click();
        const note=p.getByRole('status').filter({hasText:'no access'});
        await note.waitFor();
        assert.equal(await note.innerText(),'no access');
        assert.ok(await note.evaluate(el=>el===document.activeElement && el.tabIndex===-1));
        assert.equal(await disconnect.count(),0);
        assert.equal(await p.evaluate(()=>timers.size),0);
        await p.keyboard.press('Tab');
        assert.ok(await refresh.evaluate(el=>el===document.activeElement));
        await p.keyboard.press('Enter');
        await focusedState();
        assert.equal(await note.count(),0);
        checks.push(provider+' disconnect '+status+' visible notice, Tab and recovery focus');
      }
      assert.deepEqual(await p.evaluate(n=>writes.slice(n),before),[['disconnect','C'],['disconnect','C']]);
      await p.evaluate(()=>{current={ready:true};});
      await refresh.click();
      await focusedState();
      const count=await p.evaluate(()=>calls.length);
      await disconnect.click();
      await step('disconnect without connection warns');
      assert.equal(await p.evaluate(()=>calls.length),count);
      const missing=p.getByRole('status').filter({hasText:'Vybraný účet sa medzitým zmenil'});
      assert.ok(await missing.evaluate(el=>el===document.activeElement));
      await p.evaluate(()=>{current={...make('C'),ready:true};});
      await refresh.click();
      await focusedState();
      await p.evaluate(()=>{current={ready:false,login_state:'idle'};queue.push(()=>send({ready:false,removed:true}));});
      await disconnect.click();
      await step('disconnect exactly C');
      await p.evaluate(()=>{queue.push(()=>send({ready:false,connection_id:'D',login_state:'idle'}));});
      await login.click();
      await step('empty selection');
      await p.evaluate(()=>{queue.push(()=>send({...make('Z')}));});
      await login.click();
      await step('reject login answer for another connection');
      assert.deepEqual(await p.evaluate(()=>writes.slice(2)),[['login','X'],['disconnect','B'],
        ['disconnect','C'],['disconnect','C'],['disconnect','C'],['login',null],['login','D']]);
      await ctx.close();
    }
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({version:browser.version(),sha256:require('node:crypto').createHash('sha256').update(source).digest('hex'),
      count:checks.length,checks,errors,external_requests:0,live:false}));
  }finally{await browser.close();}
}
main().catch(e=>{console.error(e.message);process.exitCode=1;});
