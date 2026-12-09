// SPDX-License-Identifier: AGPL-3.0-only
// Exercise the actual window selection function with two personal seats. No provider or browser login.
const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path');
const src=fs.readFileSync(path.join(__dirname,'../foundation/first-chat.js'),'utf8');
const fn=src.slice(src.indexOf('  function openManager('),src.indexOf('  function open(source)',src.indexOf('  function openManager(')));
async function check(persisted){
  let windows=[],pending,selected,opener,initialized=true,workspace=persisted,chat={isConnected:true},routeMissing=false,panel={hidden:false};
  const unlocked=()=>true,enqueue=f=>pending=f(),createWindow=(focus,purpose)=>{const w={purpose}; windows.push(w);selected=w;return w;};
  const addWindow=async p=>createWindow(true,p),choose=async w=>selected=w,selectWindow=w=>selected=w,enterWindow=()=>{},open=()=>{};
  const start=eval('('+fn.trim()+')');
  for(const p of ['claude_subscription','claude_subscription','claude_manager','claude_manager']){assert.equal(start({},p),true);await pending;}
  assert.deepEqual(windows.map(w=>w.purpose),['claude_subscription','claude_subscription','claude_manager']);
}
(async()=>{await check(true);await check(false); console.log('PASS distinct personal terminal windows, with and without saved workspace');})().catch(e=>{console.error(e);process.exitCode=1;});
