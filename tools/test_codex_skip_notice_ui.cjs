// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
// 2000786: the owner sees the count of skipped Codex captures below the recipient choice. The approved texts
// (Konzola, psychological review round 2) are checked verbatim in Slovak, Czech and English as the console renders
// them: the Slovak source of composer.js, translated text node by text node by console-locale.js and its catalogs.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=path.resolve(__dirname,'../foundation');
const composer=fs.readFileSync(path.join(root,'composer.js'),'utf8');
const start=composer.indexOf('const codexSkipStamp='),end=composer.indexOf('\n// Keep only a per-chat refresh marker',start);
assert.ok(start>=0 && end>start,'codexSkipNotice is in composer.js');
const notice=vm.runInNewContext(composer.slice(start,end)+'\ncodexSkipNotice',{Date,Number});
const locale=fs.readFileSync(path.join(root,'console-locale.js'),'utf8');
const tStart=locale.indexOf('const templates = ['),tEnd=locale.indexOf('function update(',tStart);
assert.ok(tStart>=0 && tEnd>tStart);
function translator(code){
  const dictionary=code==='sk'?{}:JSON.parse(fs.readFileSync(path.join(root,'console-'+code+'.json'),'utf8'));
  const ctx={dictionary};
  vm.runInNewContext('let dictionary=this.dictionary;'+locale.slice(tStart,tEnd)+';this.translate=translate;',ctx);
  return text=>code==='sk'?text:ctx.translate(text);
}
// The DOM of paintSkip: prefix + ' ', <time>, '.', ' ' + rest + ' ', button.
function render(code,n,time){
  const shown=notice({skipped:n,last_skipped_at:'2026-12-13T10:18:00.000Z'},null);
  assert.ok(shown,'shown for '+n);
  const t=translator(code);
  return {sentence:(t(shown.prefix+' ')+time+'.'+t(' '+shown.rest+' ')).trim(),ack:t('Beriem na vedomie')};
}
const approved={
  sk:{1:'Spolu 1 správa pre Codexa sa k nemu nedostala, naposledy {čas}. V rozhovore ostala uložená. Ktorá to bola, konzola neukazuje. Ak ju má Codex dostať, pošli ju znova ako novú správu.',
      3:'Spolu {n} správy pre Codexa sa k nemu nedostali, naposledy {čas}. V rozhovore ostali uložené. Ktoré to boli, konzola neukazuje. Ak ich má Codex dostať, pošli ich znova ako nové správy.',
      12:'Spolu {n} správ pre Codexa sa k nemu nedostalo, naposledy {čas}. V rozhovore ostali uložené. Ktoré to boli, konzola neukazuje. Ak ich má Codex dostať, pošli ich znova ako nové správy.',
      ack:'Beriem na vedomie'},
  cs:{1:'Celkem 1 zpráva pro Codexe se k němu nedostala, naposledy {čas}. V konverzaci zůstala uložená. Která to byla, konzole neukazuje. Pokud ji má Codex dostat, pošli ji znovu jako novou zprávu.',
      3:'Celkem {n} zprávy pro Codexe se k němu nedostaly, naposledy {čas}. V konverzaci zůstaly uložené. Které to byly, konzole neukazuje. Pokud je má Codex dostat, pošli je znovu jako nové zprávy.',
      12:'Celkem {n} zpráv pro Codexe se k němu nedostalo, naposledy {čas}. V konverzaci zůstaly uložené. Které to byly, konzole neukazuje. Pokud je má Codex dostat, pošli je znovu jako nové zprávy.',
      ack:'Beru na vědomí'},
  en:{1:'In total, 1 message for Codex did not reach it, most recently {time}. It is still saved in the conversation. The console does not show which one. If Codex should get it, send it again as a new message.',
      3:'In total, {n} messages for Codex did not reach it, most recently {time}. They are still saved in the conversation. The console does not show which ones. If Codex should get them, send them again as new messages.',
      12:'In total, {n} messages for Codex did not reach it, most recently {time}. They are still saved in the conversation. The console does not show which ones. If Codex should get them, send them again as new messages.',
      ack:'Got it'}};
const time='13. 12. 2026 11:18';
for(const [code,forms] of Object.entries(approved)){
  for(const n of [1,2,3,4,5,12,21,22]){
    const form=n===1?1:n<5?3:12;
    const want=forms[form].replace('{n}',n).replace('{čas}',time).replace('{time}',time);
    const got=render(code,n,time);
    assert.equal(got.sentence,want,code+' '+n);
    assert.equal(got.ack,forms.ack,code+' button');
  }
}
console.log('PASS 2000786: approved SK, CS and EN notice verbatim for 1, 2–4 and 5+ skips (also 21, 22) and the button');
// Other languages follow the English catalog (Konzola).
for(const code of JSON.parse(fs.readFileSync(path.join(root,'console-locales.json'),'utf8')).filter(c=>!['sk','cs','en'].includes(c)))
  assert.equal(render(code,3,time).sentence,render('en',3,time).sentence,code);
console.log('PASS 2000786: every other console language shows the English text');
// Nothing is shown without a skip, with a malformed count or time, or after the owner acknowledged that skip.
const at='2026-12-13T10:18:00.000Z';
for(const skips of [null,{},{skipped:0,last_skipped_at:at},{skipped:-1,last_skipped_at:at},{skipped:1.5,last_skipped_at:at},
  {skipped:'3',last_skipped_at:at},{skipped:3},{skipped:3,last_skipped_at:null},{skipped:3,last_skipped_at:'yesterday'},
  {skipped:3,last_skipped_at:'2026-12-13 10:18:00'},{skipped:3,last_skipped_at:'2026-13-45T10:18:00.000Z'},
  {skipped:3,last_skipped_at:'2026-02-30T10:18:00.000Z'},{skipped:3,last_skipped_at:'2026-12-13T24:00:00.000Z'},
  {skipped:3,last_skipped_at:'2026-12-13T10:60:00Z'}])
  assert.equal(notice(skips,null),null,JSON.stringify(skips));
assert.equal(notice({skipped:3,last_skipped_at:at},at),null,'acknowledged');
assert.equal(notice({skipped:3,last_skipped_at:at},'2026-12-13T10:19:00.000Z'),null,'acknowledged later');
assert.ok(notice({skipped:4,last_skipped_at:'2026-12-13T10:18:00.001Z'},at),'a newer skip shows it again');
assert.ok(notice({skipped:3,last_skipped_at:at},'garbage'),'an unreadable acknowledgement does not hide it');
for(const valid of ['2026-12-13T10:18:00Z','2026-12-13T10:18:00.5Z','2026-12-13T10:18:00.68Z','2028-02-29T23:59:59.999Z'])
  assert.ok(notice({skipped:3,last_skipped_at:valid},null),valid);
console.log('PASS 2000786: no notice without a skip or with an invalid count or time; the acknowledgement hides it until a newer skip');
// The composer wiring: separate status paragraph, only with Codex chosen, time element with UTC ISO, local key of the session.
for(const needle of ["skipNote=add(form,'p')","skipNote.setAttribute('role','status')","chosen.has('codex')",
  "time.dateTime=notice.at","{dateStyle:'short',timeStyle:'short'}","skipKey='nx-codex-skip-seen:'+scope",
  "codexSkips=state.codex_capture_skips ?? null","sessionStorage.setItem(skipKey,notice.at)","!botChat && db.mode!=='qa'"])
  assert.ok(composer.includes(needle),needle);
assert.ok(composer.indexOf("skipNote=add(form,'p')")>composer.indexOf("const reload=button(review,'Obnoviť stav'")
  && composer.indexOf("skipNote=add(form,'p')")<composer.indexOf("const row=add(form,'div')"),'right below the recipient note');
console.log('PASS 2000786: status paragraph below the recipient note, only with Codex chosen, <time datetime> and a local acknowledgement');
