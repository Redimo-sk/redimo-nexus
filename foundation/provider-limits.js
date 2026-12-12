// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

import {serviceKey, validateLimits, displayWindow, subscriptionView, planObservation, billingView, isBillingFact, subscriptionPrice, signedInAgents, dateEnd} from './provider-limits-model.js';
import {providerLimitGuide,readoutHelp,isReadoutFact} from './provider-limits-guides.js';
import {messages} from './provider-limits-messages.js';

const own=(o,k)=>Object.hasOwn(o,k);
let nextTip=0;

// Accept a complete, already authorized snapshot. No discovery, polling or storage.
export function mountProviderLimits(host, initial, {locale, clock=Date.now, subscribe}={}) {
  const doc=host.ownerDocument, win=doc.defaultView;
  const preferred=(locale||doc.documentElement.lang||'sk').split('-')[0];
  const lang=own(messages,preferred)?preferred:'sk', t=messages[lang];
  const fmt=new Intl.NumberFormat(lang,{maximumSignificantDigits:17});
  const date=new Intl.DateTimeFormat(lang,{day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',timeZoneName:'short'});
  const shortDate=new Intl.DateTimeFormat(lang,{day:'numeric',month:'short',year:'numeric'});
  const timeOfDay=new Intl.DateTimeFormat(lang,{hour:'2-digit',minute:'2-digit'});
  const dayOnly=new Intl.DateTimeFormat(lang,{year:'numeric',month:'short',day:'numeric',timeZone:'UTC'});
  const stamp=(raw,short=false)=>raw.length===10?dayOnly.format(new Date(raw+'T00:00:00Z')):(short?shortDate:date).format(new Date(raw));
  // Date-only evidence cannot supply an exact local hour. The producer's TTL may
  // be shorter. Once the named day is over in UTC-12, it is over everywhere.
  const grantEnd=e=>e.expires_at?Date.parse(e.expires_at):e.expires_on?Date.parse(e.expires_on+'T00:00:00Z')+36*3600000:Infinity;
  const rel=ms=>{const m=Math.max(1,Math.ceil(ms/60000)),h=Math.floor(m/60),d=Math.floor(h/24);
    return d?d+' d'+(h%24?' '+h%24+' h':''):h?h+' h'+(m%60?' '+m%60+' min':''):m+' min';};
  const node=(tag,cls='',text)=>{const e=doc.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
  const section=node('section','nx-limits'), head=node('header','nx-limits-head'),grid=node('div','nx-limits-grid');
  section.lang=lang;section.dataset.userContent='';section.setAttribute('aria-label',t.title);
  const title=node('h2','',t.title),count=node('span','nx-limits-count');
  head.append(title,count); const status=node('span','nx-limits-sr');status.setAttribute('role','status');
  const tip=node('div','nx-limits-tip');tip.id='nx-limits-tip-'+(++nextTip);tip.setAttribute('role','tooltip');tip.hidden=true;
  section.append(head,grid,status,tip);host.replaceChildren(section);
  let snapshot=null,agentRecords=[],timer,dead=false,anchor=null,pinned=false,restore=false,leaveTimer,lastPoint,dismissedPoint;
  const texts=new WeakMap();
  function place(){
    if(!anchor||tip.hidden)return;
    const r=anchor.getBoundingClientRect(),box=tip.getBoundingClientRect(),gap=6;
    tip.style.left=Math.max(gap,Math.min(r.left,doc.documentElement.clientWidth-box.width-gap))+'px';
    tip.style.top=Math.max(gap,r.bottom+gap+box.height<=win.innerHeight?r.bottom+gap:r.top-box.height-gap)+'px';
  }
  function hide(){win.clearTimeout(leaveTimer);if(anchor)anchor.removeAttribute('aria-describedby');anchor=null;pinned=false;tip.hidden=true;tip.replaceChildren();}
  function show(button){
    win.clearTimeout(leaveTimer);
    if(anchor!==button)hide();
    anchor=button;tip.replaceChildren();
    for(const [i,line] of texts.get(button).entries())tip.append(node(i===0?'strong':'span','',line));
    anchor.setAttribute('aria-describedby',tip.id);tip.hidden=false;place();
  }
  function inspect(key,cls,caption,lines){
    const b=node('button','nx-limits-inspect '+cls,caption);b.type='button';b.dataset.inspectKey=key;
    texts.set(b,lines);b.setAttribute('aria-label',lines[0]+' · '+caption);
    const pointerShow=e=>{
      if(e.pointerType==='touch')return;
      const point=e.clientX+','+e.clientY;lastPoint=point;if(dismissedPoint===point)return;dismissedPoint=null;
      if(!pinned&&anchor!==b)show(b);
    };
    b.addEventListener('pointerenter',pointerShow);b.addEventListener('pointermove',pointerShow);
    b.addEventListener('pointerleave',e=>{if(anchor===b&&!pinned&&doc.activeElement!==b&&!tip.contains(e.relatedTarget))leaveTimer=win.setTimeout(()=>{if(anchor===b&&!pinned)hide();},160);});
    b.addEventListener('focus',()=>{if(!restore)show(b);});
    b.addEventListener('blur',e=>{if(anchor===b&&!restore&&!tip.contains(e.relatedTarget))leaveTimer=win.setTimeout(()=>{if(anchor===b&&!pinned)hide();},160);});
    b.addEventListener('click',()=>{if(pinned&&anchor===b)hide();else{show(b);pinned=true;}});
    return b;
  }
  tip.addEventListener('pointerenter',()=>win.clearTimeout(leaveTimer));
  tip.addEventListener('pointerleave',e=>{if(anchor&&!pinned&&anchor!==doc.activeElement&&e.relatedTarget!==anchor)hide();});
  const trackPoint=e=>{if(e.pointerType!=='touch'){lastPoint=e.clientX+','+e.clientY;if(lastPoint!==dismissedPoint)dismissedPoint=null;}};
  doc.addEventListener('pointermove',trackPoint,true);
  const outside=e=>{if(anchor && !anchor.contains(e.target) && !tip.contains(e.target))hide();};
  const escape=e=>{if(e.key==='Escape'&&anchor){dismissedPoint=lastPoint;hide();e.stopPropagation();}};
  doc.addEventListener('pointerdown',outside,true);doc.addEventListener('keydown',escape,true);
  win.addEventListener('resize',place);doc.addEventListener('scroll',place,true);
  const unitText=u=>u==='percent'?'%':['requests','tokens','credits'].includes(u)?t[u]:u;
  const factValue=f=>typeof f.value==='boolean'?(f.value?t.yes:t.no):typeof f.value==='number'?fmt.format(f.value)+(f.unit?' '+unitText(f.unit):''):f.value;
  const info=(list,label,value)=>{const e=node('span','nx-limits-fact');e.append(node('span','nx-limits-hint',label+' '),node('span','',value));list.append(e);};
  const printable=['measured','capacity','retry_only','reset_only','exhausted','non_numeric'];
  const amountText=w=>(w.precision==='approximate'?'≈ ':'')+fmt.format(w.value)+(own(w,'total')?' / '+fmt.format(w.total):'')+' '+unitText(w.unit);
  const windowText=w=>w.status==='measured'?t[w.quantity]+' '+amountText(w):w.status==='capacity'?t.capacity+' '+amountText(w):t[w.status];
  function render(announce){
    if(dead)return;win.clearTimeout(timer);
    const active=doc.activeElement,focusKey=grid.contains(active)?active.dataset.inspectKey:null;
    const openTip=anchor?.dataset.inspectKey, wasPinned=pinned;
    const opened=new Set(Array.from(grid.querySelectorAll('details[open]'),e=>e.dataset.detailKey));
    hide();restore=true;
    const fragment=doc.createDocumentFragment(), now=clock();const projected=subscriptionView(snapshot,now);let next=projected.next,num=0;const serviceIds=new Set(),providerIds=new Set();
    function addBilling(part,c,key,calendar){
      const b=billingView(c,now),row=node('div','nx-limits-billing');
      row.append(node('span','nx-limits-hint',t.nextCharge+' · '));
      if(b.kind==='scheduled'){
        next=Math.min(next,b.end);
        const short=b.day?stamp(b.at):stamp(b.at,true)+' '+timeOfDay.format(new Date(b.at));
        row.append(inspect(key,'nx-limits-date',short,[t.nextCharge,stamp(b.at),t.measured+' · '+stamp(c.measured_at)]));
      }else row.append(node('span','',t[({unknown:'billingUnknown',active_unknown:'billingDateUnknown',none:'noSubscription',not_scheduled:'noNextCharge'})[b.kind]]));
      const direct = subscriptionPrice(c, now);
      const price = direct || calendar?.price;
      if (price) {
        const money = new Intl.NumberFormat(lang, {
          style: 'currency', currency: price.currency, currencyDisplay: 'code',
          ...(price.amount > 0 && price.amount < 1e-10 ? {maximumSignificantDigits: 15} : {maximumFractionDigits: 12})
        }).format(price.amount);
        const duration = price.period ? ' / ' + t[price.period] : '';
        const item = node('span', 'nx-limits-price', money + duration);
        item.prepend(node('span', 'nx-limits-hint', (direct ? t.price : t.calendarPrice) + ' · '));
        part.append(item);
      } else if (['scheduled', 'not_scheduled', 'active_unknown'].includes(b.kind)) {
        part.append(node('span', 'nx-limits-price nx-limits-hint', t.price + ' · ' + t.billingUnknown));
      }
      part.append(row);
    }
    function addResets(facts,r,buttonKey){
        const es=r.entries||[], entries=es.filter(e=>grantEnd(e)>now);
        const currentTotal=entries.length===es.length && own(r,'available');
        // An elapsed grant invalidates the sampled total. Never invent a revised total.
        for(const e of entries)next=Math.min(next,grantEnd(e));
        const emptyList=Array.isArray(r.entries)&&es.length===0;
        if(currentTotal||entries.length||emptyList){
          const lines=[t.resetInfo];if(emptyList)lines.push(t.emptyGrants);
          if(currentTotal)lines.push(t.resetCount+' · '+fmt.format(r.available));
          if(own(r,'usable_now') && entries.length===es.length)lines.push(t.usableNow+' · '+fmt.format(r.usable_now));
          for(const e of entries){lines.push(e.label+(own(e,'count')?' × '+fmt.format(e.count):'')+' · '+(e.expires_at||e.expires_on?t.expires+' '+stamp(e.expires_at||e.expires_on):t.expiryUnknown));
            if(e.type_label)lines.push(t.grantType+' · '+e.type_label);if(e.state_label)lines.push(t.grantState+' · '+e.state_label);if(e.granted_at)lines.push(t.grantedOn+' · '+stamp(e.granted_at));
            if(own(e,'usable_now'))lines.push(t.usableNow+' · '+(e.usable_now?t.yes:t.no));
            if(e.clears)lines.push(t.appliesTo+' · '+e.clears.join(', '));}
          if(currentTotal&&!entries.length&&r.available>0)lines.push(t.expiryUnknown);
          facts.append(inspect(buttonKey,'nx-limits-grants',t.resetUnits+(currentTotal?' '+fmt.format(r.available):''),lines));
        }
      }
    for(const {s,key,group} of projected.views){
      if(s.connection_state && s.connection_state!=='connected')continue;
      for(const item of group?.services||[s]){serviceIds.add(serviceKey(item));providerIds.add(item.provider_id);}
      const sk=(...parts)=>JSON.stringify([key,...parts]);
      const endRaw=s.context?.plan?.ends_at;
      const planEnd=dateEnd(endRaw);
      const context=s.context;
      const observedAt=Date.parse(context?.measured_at), validUntil=Date.parse(context?.valid_until);
      const currentContext=now>=observedAt && now<validUntil ? context : null;
      if(currentContext)next=Math.min(next,validUntil);
      const registration=group?.g.registration_account ?? currentContext?.registration_account;
      const ctx=now<planEnd ? currentContext : null;
      if(ctx)next=Math.min(next,planEnd);
      const windows=[];
      for(const w of s.windows){
        if(now>=planEnd && Date.parse(w.measured_at)<planEnd)continue;
        const d=displayWindow(w,now);
        if(!printable.includes(d.status))continue;
        windows.push(w);next=Math.min(next,d.until);
      }
      const grants=ctx?.resets, allEntries=grants?.entries||[];
      const entries=allEntries.filter(e=>grantEnd(e)>now);
      const currentTotal=grants && entries.length===allEntries.length && own(grants,'available');
      const pending=!group && !windows.length && !(ctx && (ctx.plan||currentTotal||entries.length||(grants?.entries?.length===0)||ctx.facts||ctx.state||ctx.registration_account));
      num++;
      const card=node('article','nx-limits-card');card.dataset.serviceKey=key;if(pending)card.classList.add('nx-limits-awaiting');
      const header=node('header','nx-limits-card-head'), left=node('div','nx-limits-identity');
      left.append(node('h3','',s.connection_label));
      const names=[];
      const title=s.connection_label.toLowerCase(), service=s.service_label.toLowerCase();
      if(!title.includes(s.provider_id.toLowerCase())&&!service.includes(s.provider_id.toLowerCase()))
        names.push(s.provider_id[0].toUpperCase()+s.provider_id.slice(1));
      if(service!==title && !title.startsWith(service+' · '))names.push(s.service_label);
      if(!names.some(n=>n.toLowerCase()===t[s.access_mode].toLowerCase()))names.push(t[s.access_mode]);if(ctx?.plan?.name)names.push(ctx.plan.name);
      const byline=node('div','nx-limits-byline',names.join(' · '));header.append(left);
      if(ctx?.state){const badge=node('span','nx-limits-state',t[({ok:'healthy',near_limit:'nearLimit',exhausted:'exhaustedState',reauthorize:'reauthorize',limited:'limited'})[ctx.state]]);
        badge.dataset.state=ctx.state;header.append(badge);}
      const accountRow=node('div','nx-limits-account');
      accountRow.append(node('span','nx-limits-hint',t.regAccount+' · '),
        node('span',registration?'':'nx-limits-hint',registration?.label ?? t.registrationUnverified));
      card.append(header,accountRow);
      const online = signedInAgents(group?.services || [s], agentRecords, now);
      next = Math.min(next, online.next);
      const roster = node('div', 'nx-limits-agents');
      roster.append(node('span', 'nx-limits-hint', t.signedIn + ' · '),
        node('span', online.names.length ? '' : 'nx-limits-hint', online.names.join(', ') || t.unverifiedAgents));
      const access = node('div', 'nx-limits-access');
      access.append(byline, roster);
      card.append(access);
      if(group&&!windows.length)card.append(node('span','nx-limits-hint nx-limits-no-common',t.noCommon));
      if(windows.length){
        const list=node('ul','nx-limits-windows');
        for(const w of windows){
          const row=node('li','nx-limits-window');row.dataset.state=w.status;
          const name=[w.group_label,w.label].filter(Boolean).join(' · ');
          // Keep the exact minute duration in the accessible name and reset details.
          const duration=!w.group_label && /^(?:Hlavné|Vedľajšie) okno · ([1-9]\d*) min$/.exec(w.label);
          const minutes=duration && Number(duration[1]);
          const short=minutes && Number.isSafeInteger(minutes)
            ? minutes%1440===0 ? (minutes/1440)+' d' : minutes%60===0 ? (minutes/60)+' h' : minutes+' min'
            : name;
          const nameCell=node('span','nx-limits-window-name',short);
          if(short!==name){nameCell.title=name;row.setAttribute('aria-label',name);}
          row.append(nameCell);
          const cell=node('span','nx-limits-meter-cell');
          if(w.status==='measured'&&(w.unit==='percent'||w.total>0)){
            const meter=node('progress','nx-limits-meter');meter.max=w.unit==='percent'?100:w.total;meter.value=w.value;
            meter.setAttribute('aria-hidden','true');meter.dataset.quantity=w.quantity;
            const used=w.quantity==='used'?w.value/meter.max:1-w.value/meter.max;
            if(used>=.95)meter.dataset.band='critical';else if(used>=.8)meter.dataset.band='high';cell.append(meter);
          }
          row.append(cell);
          const val=windowText(w);
          if(!['reset_only','retry_only'].includes(w.status))row.append(node('strong','nx-limits-value',val));
          if(w.resets_at||w.retry_at){
            const at=w.resets_at||w.retry_at,what=w.retry_at?t.retry:t.nextReset,ms=Date.parse(at)-now;
            row.append(inspect(sk('window',w.scope?.pool_id||'',w.window_id),'nx-limits-window-reset',what+' '+rel(ms),[name+' · '+(w.retry_at?t.retry:t.resets),stamp(at),...(w.starts_at?[t.fromTime+' · '+stamp(w.starts_at)]:[]),t.measured+' · '+stamp(w.measured_at)]));
          }
          if(w.scope.kind!=='connection')row.append(node('span','nx-limits-shared',w.scope.kind==='organization'?t.organization:t.shared));
          list.append(row);
        }
        card.append(list);
      }
      const billingContext=group && ctx?.facts ? group.services.find(x=>serviceKey(x)===serviceKey(group.g.summary_from))?.context : ctx;
      if(!group && !windows.length){
        const messages=new Set(),help=readoutHelp(ctx);
        if(help.state)messages.add(t[help.state]);
        for(const w of s.windows){
          const state=displayWindow(w,now).status;
          if(w.reason==='not_connected')continue;
          if(state==='stale'||w.reason==='expired'||(now>=planEnd && Date.parse(w.measured_at)<planEnd))messages.add(t.expiredHere);
          else if(w.reason==='ambiguous_profile')messages.add(t.unboundHere);
          else if(w.reason==='source_unavailable')messages.add(t.unavailableHere);
        }
        if(!messages.size)messages.add(t.notReceived);
        card.append(node('p','nx-limits-readout-state',[...messages].join(' ')));
        const guide=providerLimitGuide(s);
        if(guide||help.location){const line=node('p','nx-limits-guide'),link=guide&&node('a','',guide.label);
          line.append(node('span','nx-limits-hint',t.sourceHere+' · '));if(help.location)line.append(node('span','',help.location));
          if(link){link.href=guide.href;link.target='_blank';link.rel='noopener noreferrer';link.referrerPolicy='no-referrer';link.dataset.inspectKey=sk('guide');if(help.location)line.append(doc.createTextNode(' · '));line.append(link);}
          if(help.role)line.append(node('span','nx-limits-hint',' · '+help.role));card.append(line);}
      }
      const calendar = !group && !billingContext?.facts?.some(f=>f.id==='nexus.billing.status' && f.value!=='active') ? online.calendar : null;
      addBilling(card,billingContext,sk('billing'),calendar);
      const facts=node('div','nx-limits-facts'),p=ctx?.plan;
      if(p)for(const [field,k] of [['renews_at','planRenew'],['ends_at','planEnd'],['started_at','planStart'],['changed_at','planChange']]){
        if(!p[field])continue;
        if(field==='renews_at'){
          if(now>=dateEnd(p[field]))continue;
          next=Math.min(next,dateEnd(p[field]));
        }
        const desc=field==='changed_at'&&p.previous_name?p.previous_name+' → '+p.name+' · ':'';
        facts.append(inspect(sk('plan',field),'nx-limits-date',t[k]+' '+desc+stamp(p[field],true),[t[k],desc+stamp(p[field])]));
      }
      if(calendar && !p?.renews_at)facts.append(inspect(sk('calendar'),'nx-limits-date',
        t.calendarRenew+' '+stamp(calendar.renews_at,true),[t.calendarRenew,stamp(calendar.renews_at)]));
      if(ctx?.resets)addResets(facts,ctx.resets,sk('grants'));
      for(const f of ctx?.facts||[])if(!f.secondary&&(!isBillingFact(f)&&!isReadoutFact(f)))info(facts,f.label,factValue(f));
      if(facts.childElementCount)card.append(facts);
      const footer=node('footer','nx-limits-footer');
      if(ctx?.source_label)footer.append(node('span','nx-limits-source',ctx.source_label));
      const measured=Array.from(new Set([...(ctx?[ctx.measured_at]:[]),...windows.map(w=>w.measured_at)])).sort((a,b)=>Date.parse(a)-Date.parse(b));
      const observations=windows.map(w=>(w.group_label?w.group_label+' · ':'')+w.label+' · '+stamp(w.measured_at)+(w.starts_at?' · '+t.fromTime+' '+stamp(w.starts_at):'')+(w.precision==='approximate'?' · '+t.approx:''));
      if(ctx)observations.unshift((ctx.source_label||s.service_label)+' · '+stamp(ctx.measured_at));
      if(measured.length){const a=timeOfDay.format(new Date(measured[0])),b=timeOfDay.format(new Date(measured.at(-1)));
        footer.append(inspect(sk('measurement'),'nx-limits-observed',t.measured+' '+(a===b?a:a+'–'+b),[t.asOf,...observations]));}
      const secondary=ctx?.facts?.filter(f=>f.secondary&&(!isBillingFact(f)&&!isReadoutFact(f)))||[];
      if(secondary.length){const detail=node('details','nx-limits-more');detail.dataset.detailKey=sk('more');detail.open=opened.has(detail.dataset.detailKey);
        const summary=node('summary','',t.more+' ('+secondary.length+')');summary.dataset.inspectKey=sk('extra');detail.append(summary);
        for(const f of secondary)info(detail,f.label,factValue(f));footer.append(detail);}
      if(footer.childElementCount)card.append(footer);

      if(group){
        const detail=node('details','nx-limits-members');detail.dataset.detailKey=sk('members');detail.open=opened.has(detail.dataset.detailKey);
        const agents=new Map();
        for(const entry of group.members){const id=entry.m.agent_id;if(!agents.has(id))agents.set(id,[]);agents.get(id).push(entry);}
        const memberNames = [...agents.values()].map(entries => entries[0].m.agent_label);
        const summary=node('summary','',t.agentUsage+' ('+agents.size+') · '+memberNames.join(', '));summary.dataset.inspectKey=sk('agents');detail.append(summary);
        for(const entries of agents.values()){
          const part=node('section','nx-limits-member');part.append(node('h4','',entries[0].m.agent_label));
          for(const {s:source,usage} of entries){
            if(entries.length>1)part.append(node('span','nx-limits-hint',source.service_label+' · '+source.connection_label));
            if(!usage.length)part.append(node('span','nx-limits-hint',t.noAgentUsage));
            for(const u of usage){const amt=node('span','nx-limits-personal-value',u.label+' · '+fmt.format(u.value)+' '+unitText(u.unit));
              part.append(amt,inspect(sk('agent',entries[0].m.agent_id,serviceKey(source),u.metric_id),'nx-limits-observed',timeOfDay.format(new Date(u.measured_at)),[t.agentUsage+' · '+entries[0].m.agent_label,stamp(u.measured_at)]));}
          }
          detail.append(part);
        }
        // Separate connection facts from consumption attributable to an agent.
        for(const source of group.services){
          const remaining=source.windows.filter(w=>!group.promoted.has(w) && planObservation(source,w,now) && printable.includes(displayWindow(w,now).status));
          const part=node('section','nx-limits-member');part.append(node('h4','',t.connectionLimits+' · '+source.connection_label));
          for(const w of remaining){next=Math.min(next,displayWindow(w,now).until);const line=node('div','nx-limits-local');
            line.append(node('span','',(w.group_label?w.group_label+' · ':'')+w.label+' · '+(w.status==='reset_only'?t.nextReset:w.status==='retry_only'?t.retry:windowText(w))));
            if(w.scope?.kind!=='connection')line.append(node('span','nx-limits-shared',w.scope.kind==='organization'?t.organization:t.shared));
            if(w.resets_at||w.retry_at){const at=w.resets_at||w.retry_at,what=w.retry_at?t.retry:t.nextReset;line.append(inspect(sk('local',serviceKey(source),w.window_id),'nx-limits-date',what+' '+rel(Date.parse(at)-now),[what,stamp(at)]));}
            part.append(line);}
          const src=source.context,copied=group.g.summary_from && serviceKey(group.g.summary_from)===serviceKey(source)?group.g.summary_fields||[]:[];
          const end=src?.plan?.ends_at,expiry=Math.min(src?Date.parse(src.valid_until):0,dateEnd(end));
          if(src && now>=Date.parse(src.measured_at) && now<expiry){
            next=Math.min(next,expiry);
            if(src.plan&&!copied.includes('plan')){
              if(src.plan.name)info(part,t.subscription,src.plan.name);
              for(const [k,c] of [['renews_at','planRenew'],['ends_at','planEnd'],['started_at','planStart'],['changed_at','planChange']])
                if(src.plan[k] && (k!=='renews_at'||now<dateEnd(src.plan[k]))){
                  if(k==='renews_at')next=Math.min(next,dateEnd(src.plan[k]));
                  info(part,t[c],stamp(src.plan[k]));
                }
            }
            if(src.state&&!copied.includes('state'))part.append(node('span','nx-limits-hint',t[({ok:'healthy',near_limit:'nearLimit',exhausted:'exhaustedState',reauthorize:'reauthorize',limited:'limited'})[src.state]]));
            if(src.resets&&!copied.includes('resets'))addResets(part,src.resets,sk('local-grant',serviceKey(source)));
            if(!copied.includes('facts')){if(src.facts?.some(isBillingFact))addBilling(part,src,sk('local-bill',serviceKey(source)));for(const fact of src.facts||[])if((!isBillingFact(fact)&&!isReadoutFact(fact)))info(part,fact.label,factValue(fact));}
            if(!copied.includes('source_label')&&src.source_label)info(part,t.fromSource,src.source_label);
          }
          if(part.childElementCount>1)detail.append(part);
        }
        card.append(detail);
      }

      fragment.append(card);
    }
    if(!num)fragment.append(node('p','nx-limits-empty',snapshot?t.emptyMeasured:t.invalid));
    grid.replaceChildren(fragment);count.textContent=t.providers+' '+providerIds.size+' · '+t.connectedCount+' '+serviceIds.size;count.hidden=!serviceIds.size;
    const buttons=Array.from(grid.querySelectorAll('[data-inspect-key]'));
    if(focusKey){const target=buttons.find(b=>b.dataset.inspectKey===focusKey);
      if(target)target.focus({preventScroll:true});else{section.tabIndex=-1;section.focus({preventScroll:true});}}
    const again=openTip&&buttons.find(b=>b.dataset.inspectKey===openTip);
    if(again&&texts.has(again)){show(again);pinned=wasPinned;}
    restore=false;
    if(announce)status.textContent=snapshot?t.updated:t.invalid;
    if(Number.isFinite(next)){next=Math.min(next,now+(60000-(now%60000)));
      timer=win.setTimeout(()=>render(false),Math.max(1,Math.min(2147483647,next-now)));}
  }
  function update(data, records = []){
    if(dead)return false;dismissedPoint=null;
    try {
      snapshot = validateLimits(structuredClone(data));
      agentRecords = structuredClone(records);
    } catch {
      snapshot = null;
      agentRecords = [];
    }
    render(true);
    return !!snapshot;
  }
  const visible=()=>{if(!doc.hidden)render(false);};
  doc.addEventListener('visibilitychange',visible);win.addEventListener('pageshow',visible);
  update(initial);
  let unsubscribe;
  if(subscribe){try{unsubscribe=subscribe(update);}catch{update(null);}}
  return {update,destroy(){if(dead)return;dead=true;win.clearTimeout(timer);doc.removeEventListener('visibilitychange',visible);
    win.removeEventListener('pageshow',visible);doc.removeEventListener('pointermove',trackPoint,true);doc.removeEventListener('pointerdown',outside,true);doc.removeEventListener('keydown',escape,true);
    win.removeEventListener('resize',place);doc.removeEventListener('scroll',place,true);hide();snapshot=null;section.remove();if(typeof unsubscribe==='function')unsubscribe();}};
}

// The host opens one handle per already authorized provider feed. Old handles cannot
// put data back after a connection generation or owner changes. Never reads a provider.
export function mountProviderLimitSources(host,options={}) {
  const {connectionState,...ui}=options;
  if(ui.subscribe)throw new TypeError('Use source handles for multi-source updates');
  const widget=mountProviderLimits(host,{version:3,services:[]},ui),feeds=new Map();
  let dead=false;
  const draw=()=>widget.update({version:3,services:[...feeds.values()].flatMap(x=>x.data?.services||[]),
    subscriptions:[...feeds.values()].flatMap(x=>x.data?.subscriptions||[])});
  function open(provider){
    if(dead||typeof provider!=='string'||!/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(provider))throw new TypeError('Invalid source');
    const feed={last:-1,data:null};feeds.set(provider,feed);draw();
    const active=()=>!dead&&feeds.get(provider)===feed;
    return {
      update(sequence,payload){
        if(!active()||!Number.isSafeInteger(sequence)||sequence<0||sequence<=feed.last)return false;
        feed.last=sequence;feed.data=null;
        try{
          const data=validateLimits(structuredClone(payload));
          for(const s of data.services){
            if(s.provider_id!==provider)throw new TypeError('Foreign provider');
            if(data.version===1)s.connection_state=connectionState?.(serviceKey(s))??'unknown';
          }
          for(const g of data.subscriptions||[])if(!g.members.every(m=>m.provider_id===provider))throw new TypeError('Foreign subscription members');
          feed.data=validateLimits({...data,version:3});if(!draw())throw new TypeError('Conflicting source');
          return true;
        }catch{feed.data=null;draw();return false;}
      },
      close(){if(active()){feeds.delete(provider);draw();}}
    };
  }
  return {open,clear(){if(!dead){feeds.clear();draw();}},destroy(){if(!dead){dead=true;feeds.clear();widget.destroy();}}};
}

// Mount in an existing authorized Studio surface. A delivery replaces the complete
// result of that surface; the element stores nothing after it is detached.
export function defineProviderLimitElement(registry=globalThis.customElements){
  if(registry.get('nexus-provider-limits'))return;
  registry.define('nexus-provider-limits',class extends HTMLElement{
    connectedCallback(){this.hidden=true;}
    disconnectedCallback(){this.clear();}
    clear(){this.widget?.destroy();this.widget=null;this.mode=null;this.handles=null;this.bound=null;this.connectionState=null;this.replaceChildren();this.hidden=true;}
    setResult(result,options={}){
      if(!this.isConnected||!result||typeof result!=='object'){this.clear();return false;}
      if(Object.hasOwn(result,'provider_limits')){
        if(this.mode!=='full'){this.clear();this.mode='full';this.widget=mountProviderLimits(this,null,options);}
        if(!this.widget.update(result.provider_limits, result.provider_agents)){this.clear();return false;}
      }else{
        const sources=Object.entries(result).flatMap(([k,data])=>{
          const m=/^([a-z0-9][a-z0-9-]*)_limits$/.exec(k);return m?[[m[1],data]]:[];});
        if(!sources.length){this.clear();return false;}
        if(this.mode!=='feeds'){
          this.clear();this.mode='feeds';this.handles=new Map();this.bound=new Set();this.seq=0;
          this.widget=mountProviderLimitSources(this,{...options,connectionState:key=>this.connectionState?.(key)??(this.bound.has(key)?'connected':'unknown')});
        }
        this.connectionState=options.connectionState;
        const ids=new Set(sources.map(([id])=>id));this.seq++;this.bound.clear();let ok=false;
        for(const [id,h] of this.handles)if(!ids.has(id)){h.close();this.handles.delete(id);}
        for(const [id,data] of sources){
          let handle=this.handles.get(id);if(!handle){handle=this.widget.open(id);this.handles.set(id,handle);}
          try{validateLimits(data);if(data.version===1)for(const s of data.services)
            if(s.provider_id===id&&s.windows.some(w=>w.scope)&&!s.windows.every(w=>w.reason==='not_connected'))this.bound.add(serviceKey(s));}catch{/* update clears previously visible values */}
          if(handle.update(this.seq,data))ok=true;
        }
        if(!ok){this.clear();return false;}
      }
      this.hidden=false;return true;
    }
  });
}
