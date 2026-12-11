// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
// The deterministic clock covers suspended tabs and admission hints that the browser smoke test cannot force.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.resolve(__dirname,'../foundation/composer.js'),'utf8');
const start=source.indexOf('async function retryTeamRead('),end=source.indexOf('\nconst seenWork=',start);
assert.ok(start>=0&&end>start);
const failure=(status,rest={})=>Object.assign(new Error('synthetic'),{status,...rest});
async function scenario(outcomes,opts={}){
  const events=[],delays=[],deadlines=[];let simulated=0,active=true;
  const controller=new AbortController();
  const clock={performance:{now:()=>simulated},Math:Object.assign(Object.create(Math),{random:()=>0.5}),DOMException,
    clearTimeout(){},setTimeout(fn,delay){
      // The 10 s bound of the whole read fires only when a read makes the simulated clock pass it (opts.late).
      // R7 R6c round 2: the bound is exactly 10 s, so a longer bound cannot pass unnoticed.
      if(delay>=10000){assert.equal(delay,10000);deadlines.push(fn);return 2;}
      delays.push(delay);
      queueMicrotask(()=>{simulated+=delay+(opts.stall||0);if(opts.leave)active=false;
        if(opts.abort)controller.abort();else fn();});
      return 1;
    }};
  const retry=vm.runInNewContext('('+source.slice(start,end).trim()+')',clock);
  try{
    const result=await retry(async signal=>{assert.equal(signal,controller.signal);events.push(simulated);
      if(opts.late){simulated+=11000;for(const fire of deadlines)fire();}
      const event=outcomes[events.length-1];if(event instanceof Error)throw event;return event;
    },controller,()=>active);
    return {events,delays,result};
  }catch(error){return {events,delays,error};}
}
(async()=>{
  let t=await scenario([failure(503),failure(503),failure(503),'answer']);
  assert.deepEqual(t.delays,[750,1500,3000]);assert.equal(t.result,'answer');
  t=await scenario(Array.from({length:6},()=>failure(503)));assert.equal(t.events.length,4);assert.equal(t.error.status,503);
  for(const status of [400,401,403,404,409,422,500]){
    t=await scenario([failure(status)]);assert.equal(t.events.length,1);assert.equal(t.error.status,status);
  }
  t=await scenario([failure(429,{retryAfterMs:950}),'ok']);assert.deepEqual(t.delays,[950]);assert.equal(t.result,'ok');
  t=await scenario([failure(429,{retryAfterMs:1500})]);assert.deepEqual(t.delays,[]);assert.equal(t.error.status,429);
  t=await scenario([failure(undefined,{teamReadNetworkFailure:true}),'ok']);assert.equal(t.result,'ok');
  t=await scenario([new TypeError('invalid data')]);assert.equal(t.events.length,1);assert.equal(t.error.name,'TypeError');
  t=await scenario([failure(503),'late'],{stall:10001});assert.equal(t.events.length,1);assert.equal(t.error.status,503);
  // R7 R6c: an answer that arrives after 10 s is not used; the read is cancelled with a TimeoutError.
  t=await scenario(['late answer'],{late:true});assert.equal(t.events.length,1);assert.equal(t.result,undefined);
  assert.equal(t.error.name,'TimeoutError');
  for(const opts of [{abort:true},{leave:true}]){
    t=await scenario([failure(503),'wrong view'],opts);assert.equal(t.events.length,1);assert.equal(t.error.name,'AbortError');
  }
  console.log('PASS team_targets retry limits, admission delay, non-retryable status, suspended tab, cancelled view and 10 s bound of a read in flight');
})().catch(err=>{console.error(err);process.exitCode=1;});
