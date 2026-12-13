// SPDX-License-Identifier: AGPL-3.0-only
// 2001341: the readiness reason api_not_allowed (agent_readiness.py) has words on the agent card and in the readiness
// overview, and each console catalogue translates both (texts approved by the psychological review, 13. 12. 2026).
// Usage: node tools/test_api_not_allowed_text.cjs [foundation-dir] [--mutants]
'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const dir=path.resolve(process.argv[2] && !process.argv[2].startsWith('--') ? process.argv[2] : path.join(__dirname,'..','foundation'));
const CARD='Agent nemá povolenie na prácu cez API.',LABEL='Práca cez API nepovolená';
const WANT={cs:['Agent nemá oprávnění pracovat přes API.','Práce přes API nepovolena'],
  en:['The agent is not permitted to work via the API.','Work via API not permitted']};
function check(read){
  const card=read('agent-card.js'),ready=read('agent-readiness.js');
  assert.ok(card.includes("api_not_allowed:'"+CARD+"'"),'agent card names api_not_allowed');
  assert.ok(ready.includes("api_not_allowed:'"+LABEL+"'"),'readiness overview names api_not_allowed');
  const langs=fs.readdirSync(dir).map(f=>/^console-([a-z]{2})\.json$/.exec(f)?.[1]).filter(Boolean);
  assert.ok(langs.length>=11,'console catalogues found: '+langs.length);
  for(const lang of langs){
    const cat=JSON.parse(read('console-'+lang+'.json'));
    for(const [i,sk] of [CARD,LABEL].entries()){
      assert.equal(typeof cat[sk],'string',lang+' translates '+sk);
      assert.ok(cat[sk].trim(),lang+' non-empty '+sk);
      assert.equal(cat[sk],(WANT[lang] || WANT.en)[i],lang+' approved wording of '+sk);
    }
  }
  return langs.length;
}
const real=f=>fs.readFileSync(path.join(dir,f),'utf8');
const n=check(real);
let line='PASS api_not_allowed: card sentence and overview label in SK, '+n+' console catalogues with the approved CS/EN wording';
if(process.argv.includes('--mutants')){
  const mutants=[
    ['card without the reason','agent-card.js',s=>s.replace("  api_not_allowed:'"+CARD+"',\n",'')],
    ['overview without the reason','agent-readiness.js',s=>s.replace(",api_not_allowed:'"+LABEL+"'",'')],
    ['a catalogue without the label','console-de.json',s=>s.replace(',\n  '+JSON.stringify(LABEL)+': "Work via API not permitted"','')],
    ['another Czech wording','console-cs.json',s=>s.replace('Agent nemá oprávnění pracovat přes API.','Agent nemá oprávnění používat API.')]];
  let caught=0;
  for(const [name,file,mut] of mutants){
    const src=real(file),changed=mut(src);
    if(changed===src){console.error('mutant anchor missing: '+name);process.exitCode=1;continue;}
    try{check(f=>f===file ? changed : real(f));console.error('mutant not caught: '+name);process.exitCode=1;}
    catch(err){if(err.name==='AssertionError')caught++;else{console.error('mutant ended by an error: '+name);process.exitCode=1;}}
  }
  line+=', mutants caught '+caught+'/'+mutants.length;
}
console.log(line);
