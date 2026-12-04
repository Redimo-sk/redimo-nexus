// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
// The workspace keeps its document (and its in-memory device key) while reading.
(() => {
  const pages = new Set(['/START.html','/START-PC.html','/START-VM.html','/KLUCE.html','/VAULT.html','/VECTOR.html']);
  const tags = new Set('a blockquote br code details div em h1 h2 h3 li nav ol p pre span strong summary table tbody td th thead tr ul'.split(' '));
  const articles = new Map();
  let dialog, article, back, opener, current, generation = 0;
  const marker = crypto.randomUUID();
  const style=document.createElement('link');style.rel='stylesheet';style.href='/start-guide.css';
  document.head.append(style);

  // The compact header hides its text navigation. Keep the public guide
  // reachable from the existing footer in that layout.
  const sourceItem=document.querySelector('footer a[href="/source"]')?.closest('li');
  let compactGuide;
  if(sourceItem){
    const item=sourceItem.cloneNode(false);item.classList.add('nx-mobile-guide');
    compactGuide=sourceItem.querySelector('a').cloneNode(false);
    compactGuide.href='/START.html';compactGuide.textContent='Príručka Nexus';
    item.append(compactGuide);sourceItem.before(item);
  }

  function route(url) {
    if(url.origin!==location.origin || url.search || url.username || url.password)return;
    const path = url.pathname==='/start' ? '/START.html' : url.pathname;
    if(!pages.has(path))return;
    try{return {path,anchor:decodeURIComponent(url.hash.slice(1))};}catch{return;}
  }

  function build() {
    dialog=document.createElement('dialog');
    dialog.className='nx-workspace-guide nx-guide';
    dialog.setAttribute('aria-label','Príručka Nexus');
    const bar=document.createElement('div');bar.className='nx-guide-bar';dialog.append(bar);
    back=document.createElement('button');back.type='button';back.className='rd-btn';
    back.textContent='Späť do pracovného priestoru Nexus';back.onclick=leave;bar.append(back);
    article=document.createElement('article');article.className='nx-guide-article nx-reading';
    article.lang='sk';article.dataset.userContent='';article.tabIndex=-1;
    dialog.append(article);document.body.append(dialog);
    dialog.addEventListener('cancel',e=>{e.preventDefault();leave();});
  }

  function leave() {
    if(current)history.go(-current.depth);
  }

  // Parse only public release articles. Copy text and article markup, never
  // scripts, forms, handlers, workspace controls or a second copy of the shell.
  function copy(node, base) {
    if(node.nodeType===Node.TEXT_NODE)return document.createTextNode(node.data);
    if(node.nodeType!==Node.ELEMENT_NODE || !tags.has(node.localName))return;
    const el=document.createElement(node.localName);
    for(const attr of ['class','aria-label','scope','colspan','rowspan','open']){
      if(node.hasAttribute(attr))el.setAttribute(attr,node.getAttribute(attr));
    }
    if(node.id)el.dataset.guideAnchor=node.id;
    if(node.localName==='a' && node.hasAttribute('href')){
      const url=new URL(node.getAttribute('href'),base);
      if(route(url))el.href=url.href;
      else if(url.protocol==='https:' && url.origin!==location.origin){
        el.href=url.href;el.target='_blank';el.rel='noopener noreferrer';
      }
    }
    for(const child of node.childNodes){const next=copy(child,base);if(next)el.append(next);}
    return el;
  }

  async function load(path) {
    if(!articles.has(path)){
      const response=await fetch(path,{credentials:'omit',referrerPolicy:'no-referrer',redirect:'error'});
      if(!response.ok)throw Error();
      const template=document.createElement('template');template.innerHTML=await response.text();
      const source=template.content.querySelector('article#obsah');
      if(!source)throw Error();
      const result=document.createDocumentFragment(),base=new URL(path,location.origin);
      for(const child of source.childNodes){const n=copy(child,base);if(n)result.append(n);}
      articles.set(path,result);
    }
    return articles.get(path);
  }

  async function show(next) {
    if(!dialog)build();
    const id=++generation;
    const changed=current?.path!==next.path;
    current=next;
    if(!dialog.open){dialog.showModal();back.focus();}
    if(changed)article.replaceChildren();
    article.setAttribute('aria-busy','true');
    try{
      const body=await load(next.path);
      if(id!==generation)return;
      if(changed || !article.childElementCount)article.replaceChildren(body.cloneNode(true));
      const target=(next.anchor && Array.from(article.querySelectorAll('[data-guide-anchor]')).find(el=>el.dataset.guideAnchor===next.anchor)) ||
                   article.querySelector('h1') || article;
      for(let node=target.parentElement;node && node!==dialog;node=node.parentElement){
        if(node.tagName==='DETAILS')node.open=true;
      }
      target.tabIndex=-1;target.focus({preventScroll:true});
      article.scrollTop=next.anchor?article.scrollTop+target.getBoundingClientRect().top-article.getBoundingClientRect().top:0;
    }catch{
      if(id!==generation)return;
      article.textContent='Príručku sa nepodarilo načítať.';
      const retry=document.createElement('button');retry.type='button';retry.textContent='Overiť znovu';
      retry.onclick=()=>{current=null;show(next);};article.append(retry);retry.focus();
    }finally{if(id===generation)article.removeAttribute('aria-busy');}
  }

  document.addEventListener('click',event=>{
    if(event.defaultPrevented || event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey)return;
    const link=event.target.closest?.('a[href]');
    if(!link || link.hasAttribute('download'))return;
    const next=route(new URL(link.href));
    if(!next)return;
    event.preventDefault();
    if(!dialog?.open)opener=link;
    if(current?.path===next.path && current.anchor===next.anchor)return;
    const entry={...next,depth:(current?.depth || 0)+1,marker};
    history.pushState({...history.state,nexusGuide:entry},'');
    void show(entry);
  });

  window.addEventListener('popstate',()=>{
    const entry=history.state?.nexusGuide;
    if(entry?.marker===marker && pages.has(entry.path)){void show(entry);return;}
    if(dialog?.open){
      ++generation;current=null;dialog.close();article.replaceChildren();
      const fallback=[compactGuide,document.querySelector('#nav a[aria-current]')].find(el=>el?.getClientRects().length);
      const target=opener?.isConnected && opener.getClientRects().length ? opener : fallback;
      target?.focus({preventScroll:true});
    }
  });
})();
