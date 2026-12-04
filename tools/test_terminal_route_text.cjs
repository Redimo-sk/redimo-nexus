// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Pokyn 3: a missing terminal route is one plain sentence for the owner, in every console language.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'..','foundation');
const source=fs.readFileSync(path.join(root,'first-chat.js'),'utf8');
const fn=source.match(/^function terminalUnavailableText\(reason\) \{\n[\s\S]*?\n\}\n/m);
assert(fn,'terminalUnavailableText');
const text=vm.runInNewContext(fn[0]+';terminalUnavailableText("terminal_origin_unavailable")');
// One sentence, no technical abbreviations, ports, addresses or reason codes.
assert.equal(text.split(/[.!?](\s|$)/).filter(part=>part&&part.trim()).length,1,text);
assert(/\.$/.test(text),text);
assert(!/\b(HTTPS?|VPN|TLS|SNI|URL|IP|DNS|PAM|PTY|origin|socket)\b|\d|_/i.test(text),text);
const locales=JSON.parse(fs.readFileSync(path.join(root,'console-locales.json'),'utf8'));
const langs=(Array.isArray(locales)?locales:Object.keys(locales.languages||locales)).map(l=>typeof l==='string'?l:l.code).filter(l=>l&&l!=='sk');
assert(langs.length>=11,String(langs));
for(const lang of langs){
  const dict=JSON.parse(fs.readFileSync(path.join(root,'console-'+lang+'.json'),'utf8'));
  const value=dict[text];
  assert.equal(typeof value,'string',lang);
  assert(!/\b(HTTPS?|VPN|TLS|SNI|URL|DNS|PAM)\b|\d|_/.test(value),lang+': '+value);
  assert(!Object.keys(dict).some(k=>/vlastnú HTTPS adresu/.test(k)),lang+': stale sentence');
}
// The console button exists only while the route works; a failed check removes it.
const onboarding=fs.readFileSync(path.join(root,'onboarding.js'),'utf8');
assert(!/open\.disabled/.test(onboarding),'no disabled dead button');
assert(/offer\(usable\)/.test(onboarding) && /offer\(false\)/.test(onboarding));
console.log('PASS terminal route text:',langs.length+1,'languages');
