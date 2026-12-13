// SPDX-License-Identifier: AGPL-3.0-only
// Every foundation/console-*.json catalogue has each key once, in every object. JSON.parse (and Python json) keep the
// last of two equal keys and silently drop the first, so a second "Zavrieť" (7. 12.) overrode the translated button
// text in nine languages; this check refuses any repeated key before such a catalogue is shipped.
// Usage: node tools/test_console_catalog_unique_keys.cjs [foundation-dir] [--mutants]
'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const dir=path.resolve(process.argv[2] && !process.argv[2].startsWith('--') ? process.argv[2] : path.join(__dirname,'..','foundation'));

// A strict JSON reader that keeps every key: returns the repeated keys as {key, path, line}.
function repeatedKeys(text){
  let i=0;const found=[];
  const line=at=>text.slice(0,at).split('\n').length;
  const ws=()=>{while(i<text.length && ' \t\r\n'.includes(text[i]))i++;};
  const fail=what=>{throw new SyntaxError(what+' at line '+line(i));};
  const str=()=>{
    if(text[i]!=='"')fail('string expected');
    const start=i++;
    while(i<text.length && text[i]!=='"'){if(text[i]==='\\')i++;i++;}
    if(text[i]!=='"')fail('unterminated string');
    i++;return JSON.parse(text.slice(start,i));
  };
  const value=where=>{
    ws();const c=text[i];
    if(c==='{'){
      i++;ws();const seen=new Map();
      if(text[i]==='}'){i++;return;}
      for(;;){
        ws();const at=i,key=str();
        if(seen.has(key))found.push({key,path:where,line:line(at),first:seen.get(key)});
        else seen.set(key,line(at));
        ws();if(text[i++]!==':')fail('colon expected');
        value(where+'/'+key);ws();
        if(text[i]===','){i++;continue;}
        if(text[i]==='}'){i++;return;}
        fail('comma or } expected');
      }
    }
    if(c==='['){
      i++;ws();if(text[i]===']'){i++;return;}
      for(let n=0;;n++){value(where+'['+n+']');ws();if(text[i]===','){i++;continue;}if(text[i]===']'){i++;return;}fail('comma or ] expected');}
    }
    if(c==='"'){str();return;}
    const m=/^(?:-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null)/.exec(text.slice(i));
    if(!m)fail('value expected');i+=m[0].length;
  };
  value('');ws();if(i!==text.length)fail('text after the value');
  JSON.parse(text);
  return found;
}
function check(read,files){
  for(const f of files){
    const dups=repeatedKeys(read(f));
    assert.deepEqual(dups.map(d=>f+': "'+d.key+'" on lines '+d.first+' and '+d.line),[],f+' has repeated keys');
  }
}
const files=fs.readdirSync(dir).filter(f=>/^console-.*\.json$/.test(f)).sort();
assert.ok(files.length>=12,'console catalogues found: '+files.length);
const real=f=>fs.readFileSync(path.join(dir,f),'utf8');
check(real,files);
let out='PASS console catalogues: '+files.length+' files, each key once in every object';
if(process.argv.includes('--mutants')){
  const lang=files.find(f=>/^console-[a-z]{2}\.json$/.test(f));
  const mutants=[
    ['a repeated key at the end',lang,s=>s.replace(/"\s*\}\s*$/,'",\n  "Zavrieť": "x"\n}\n')],
    ['a repeated key in a nested object',lang,s=>s.replace(/"\s*\}\s*$/,'",\n  "nested-test": {"a": "1", "a": "2"}\n}\n')],
    ['two keys equal after escapes',lang,s=>s.replace(/"\s*\}\s*$/,'",\n  "Zavrie\\u0165": "x"\n}\n')]];
  let caught=0;
  for(const [name,file,mut] of mutants){
    const src=real(file),changed=mut(src);
    if(changed===src){console.error('mutant anchor missing: '+name);process.exitCode=1;continue;}
    try{check(f=>f===file ? changed : real(f),[file]);console.error('mutant not caught: '+name);process.exitCode=1;}
    catch(err){if(err.name==='AssertionError')caught++;else{console.error('mutant ended by an error: '+name+' '+err.message);process.exitCode=1;}}
  }
  out+=', mutants caught '+caught+'/'+mutants.length;
}
console.log(out);
