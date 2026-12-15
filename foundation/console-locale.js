// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
// Translate interface labels locally. Owner records and provider text stay as entered.
const root = document.documentElement;
const picker = document.querySelector('redimo-page-language');
const options = [...picker.querySelectorAll('[data-page-language]')];
const original = new WeakMap();
const attributes = ['aria-label', 'title', 'placeholder', 'data-rd-theme-label',
  ...new Set([...document.querySelectorAll('redimo-hudba,redimo-naklon,[data-rd-motion-icon]')].flatMap(el =>
    [...el.attributes].map(a=>a.name).filter(a=>a.startsWith('data-rd-t-')))),
  'data-rd-t-reduced','data-rd-t-pause','data-rd-t-play'];
let dictionary = {};
let language = 'sk';
let sequence = 0;
const templates = [
  [/^Manažér ([1-3])$/, 'Manažér {number}', ['number']],
  [/^Na stránke poskytovateľa potvrď kód ([A-Za-z0-9-]+)\.$/,
    'Na stránke poskytovateľa potvrď kód {code}.', ['code']],
  [/^Odoslať zobrazené zadanie agentovi ([A-Za-z0-9][A-Za-z0-9 .+_-]{0,80})$/,
    'Odoslať zobrazené zadanie agentovi {provider}', ['provider']],
  [/^([0-9T: .-]+) UTC · pokus (\d+)$/, '{time} UTC · pokus {number}', ['time','number']],
  // Agent card (R7 84026235, A10): whole sentences with their values, never pieces of a sentence.
  [/^a ďalšie \((\d+)\)$/, 'a ďalšie ({number})', ['number']],
  [/^Uložené\. Model je teraz (.+)\.$/, 'Uložené. Model je teraz {model}.', ['model']],
  [/^Potvrdený model: (.+)\. Účinný model: (.+)\. Potvrď ho overením účtu v sprievodcovi alebo vyber model tu\.$/,
    'Potvrdený model: {confirmed}. Účinný model: {effective}. Potvrď ho overením účtu v sprievodcovi alebo vyber model tu.',
    ['confirmed','effective']]
];
// A value inside a templated sentence: a known word is translated, and so is the word after an id ("gpt · pripnutý");
// anything else (an id, a number, a time) stays as it is.
function value(raw) {
  if(typeof dictionary[raw]==='string') return dictionary[raw];
  const pair=/^(.+) · ([^·]+)$/.exec(raw);
  return pair && typeof dictionary[pair[2]]==='string' ? pair[1]+' · '+dictionary[pair[2]] : raw;
}
function translate(text) {
  const key=text.trim();
  let label=dictionary[key];
  if(typeof label!=='string') {
    for(const [pattern,source,fields] of templates) {
      const match=pattern.exec(key);
      if(!match || typeof dictionary[source]!=='string') continue;
      label=dictionary[source].replace(/\{(\w+)\}/g,(token,name)=>{
        const i=fields.indexOf(name);
        return i<0?token:value(match[i+1]);
      });
      break;
    }
  }
  if(typeof label!=='string') {
    const status=/^((?:[A-Za-z0-9][A-Za-z0-9 .+_-]{0,80}) · (?:ChatGPT|API) · )(.+)$/.exec(key);
    if(status && typeof dictionary[status[2]]==='string') label=status[1]+dictionary[status[2]];
  }
  return typeof label==='string'?text.replace(key,()=>label):text;
}
function update(node,attribute,current,set) {
  let records=original.get(node);
  if(!records) {records=new Map();original.set(node,records);}
  const prior=records.get(attribute);
  const source=prior && prior.displayed===current ? prior.source:current;
  let displayed=language==='sk'?source:translate(source);
  if(language!=='sk' && displayed===source && node.nodeType===Node.TEXT_NODE && node.parentElement?.dataset.vendorEnglish)
    displayed=node.parentElement.dataset.vendorEnglish;
  if(source!==displayed || prior) records.set(attribute,{source,displayed});
  if(displayed!==current) set(displayed);
}
const excluded='[data-user-content],[translate="no"],script,style,svg,pre,code';
function localize(node) {
  if(node.nodeType===Node.TEXT_NODE) {
    if(node.parentElement && !node.parentElement.closest(excluded+",textarea,input")) update(node,'text',node.data,t=>{node.data=t;});
    return;
  }
  if(!(node instanceof Element) || node.closest(excluded)) return;
  if(node.tagName==='OPTGROUP')update(node,'label',node.label,value=>{node.label=value;});
  for(const name of attributes) if(node.hasAttribute(name))
    update(node,name,node.getAttribute(name),value=>node.setAttribute(name,value));
  if(node.matches("textarea,input")) return;
  for(const child of node.childNodes) localize(child);
}
const observer=new MutationObserver(changes=>{
  for(const change of changes) {
    if(change.type==='childList') for(const node of change.addedNodes) localize(node);
    else localize(change.target);
  }
});
observer.observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:attributes});
async function select(code,persist) {
  const option=options.find(a=>a.dataset.pageLanguage===code && !a.parentElement.hidden);
  if(!option) return;
  const ticket=++sequence;
  let next={};
  if(code!=='sk') {
    const response=await fetch('/console-'+code+'.json');
    if(!response.ok) throw Error('Language unavailable');
    next=await response.json();
    if(!next || Array.isArray(next) || typeof next!=='object') throw Error('Invalid language dictionary');
  }
  if(ticket!==sequence) return;
  language=code;dictionary=next;root.lang=option.lang || code;root.dir=option.dir || 'ltr';
  for(const a of options) {
    if(a===option)a.setAttribute('aria-current','true');
    else a.removeAttribute('aria-current');
  }
  for(const name of picker.querySelectorAll('[data-rd-locale-name]')) {
    name.lang=option.lang;name.textContent=option.textContent;
  }
  picker.querySelector('[data-rd-locale-code]').textContent=code.toUpperCase();
  localize(document.body);
  if(persist)try{localStorage.setItem('redimo-preferred-locale',code);}catch{}
}
async function initialize() {
  let locales=['sk'];
  try {
    const response=await fetch('/console-locales.json');
    if(response.ok) {
      const codes=await response.json();
      if(Array.isArray(codes))locales=[...new Set(['sk',...codes])];
    }
  } catch{}
  for(const option of options)option.parentElement.hidden=!locales.includes(option.dataset.pageLanguage);
  let preferred='sk';
  try{preferred=localStorage.getItem('redimo-preferred-locale')||'sk';}catch{}
  await select(locales.includes(preferred)?preferred:'sk',false).catch(()=>select('sk',false));
}
picker.addEventListener('click',async event=>{
  const option=event.target.closest('a[data-page-language]');
  if(!option) return;
  event.preventDefault();
  try{
    await select(option.dataset.pageLanguage,true);
    picker.querySelector('details').open=false;
    picker.querySelector('summary').focus();
  } catch {document.querySelector('#status').textContent=language==='en'?'Language unavailable.':'Jazyk sa nepodarilo načítať.';}
},true);
initialize();
