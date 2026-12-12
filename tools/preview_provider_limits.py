#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Generate a portable, synthetic preview from the exact ES modules, with no server."""
import argparse
import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
src = ROOT / 'foundation'
def uri(name):
    return 'data:text/javascript;base64,' + base64.b64encode((src/name).read_bytes()).decode('ascii')

def build():
    # Inline dependency URLs so relative imports work in a file without HTTP.
    # Only the two import specifiers in the entry module are rewritten.
    model = uri('provider-limits-model.js')
    messages = uri('provider-limits-messages.js')
    entry = (src/'provider-limits.js').read_text(encoding='utf-8')
    entry = entry.replace("'./provider-limits-model.js'", repr(model)).replace("'./provider-limits-messages.js'", repr(messages)).replace("'./provider-limits-guides.js'",repr(uri("provider-limits-guides.js")))
    encoded = base64.b64encode(entry.encode()).decode('ascii')
    sample = (ROOT/'docs/limits/provider-limits-v2.example.json').read_text(encoding='utf-8')
    portfolio = (ROOT/'docs/limits/provider-limits-v3.example.json').read_text(encoding='utf-8')
    return '''<!doctype html><html lang="sk"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' data:; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'">
<title>Limity služieb · Nexus Studio</title>
<style>:root{color-scheme:light dark;--studio-sheet:light-dark(#fff,#18262b);--studio-link:light-dark(#0d6070,#88d8dd);--studio-line:light-dark(#bdccd0,#385057);--studio-muted:light-dark(#425961,#b2c5ca);--studio-ink:light-dark(#132d34,#e5f0f2)}
body{margin:0;padding:clamp(10px,2.4vw,32px);font:15px/1.35 system-ui,sans-serif;background:light-dark(#f1f5f5,#101c20);color:var(--studio-ink)}main{max-width:84rem;margin:auto}
.demo-nav,.demo-controls{display:flex;align-items:center;justify-content:space-between;gap:.45rem;flex-wrap:wrap}
.demo-nav{font-size:.77rem;border-bottom:1px solid var(--studio-line);padding:0 0 .45rem;margin:0 0 .55rem}.demo-nav strong{letter-spacing:.085em}.demo-nav span,.demo-caption{color:var(--studio-muted)}
.demo-controls{justify-content:flex-start;margin:0 0 .65rem;font-size:.8rem;border:0;padding:0}
.demo-controls button{font:inherit;color:var(--studio-ink);padding:.26rem .55rem;border:1px solid var(--studio-line);border-radius:.35rem;background:var(--studio-sheet);cursor:pointer}
.demo-controls button[aria-pressed=true]{color:white;background:#115664;border-color:#115664}
.demo-controls button:focus-visible{outline:2px solid var(--studio-link);outline-offset:2px}
.demo-caption{font-size:.75rem;margin:.5rem 0 0}</style><style>
''' + (src/'provider-limits.css').read_text(encoding='utf-8') + '''</style>
<main><header class="demo-nav"><strong>NEXUS / STUDIO</strong><span>Lokálna ukážka · syntetické údaje</span></header>
<nav class="demo-controls" aria-label="Skúšobný scenár"><button value="all" aria-pressed="true">13 providerov</button> <button value="usage" aria-pressed="false">Claude · obnovy</button> <button value="base" aria-pressed="false">Dva účty a ručné resety</button>
<button value="plan" aria-pressed="false">Zmena plánu</button><button value="pool" aria-pressed="false">Spoločné predplatné</button>
<button value="expiry" aria-pressed="false">Po vypršaní</button></nav>
<div id="view"></div><p id="note" class="demo-caption"></p></main>
<script type="module">import {mountProviderLimits} from "data:text/javascript;base64,''' + encoded + '''";
const source=''' + sample + ''', portfolio=''' + portfolio + ''';
const before=Date.parse('2030-01-15T10:01:00Z'),after=Date.parse('2030-01-15T12:01:00Z');
const notes={base:'Rovnaká služba má na troch pripojeniach rozdielne okná. Na údaj o resete ukážte myšou alebo ho otvorte dotykom či klávesnicou.',
plan:'Iris má na tom istom pripojení nový mesačný plán. Vidno nové mesačné okno a doloženú zmenu ďalšej platby. Staré okná a resety zmizli.',
pool:'Iris a Eunomia používajú jedno overené predplatné na účte Demo tím. V rozkliku sa ukáže len spotreba doložená pre konkrétneho agenta.',
expiry:'Platnosť meraní uplynula. Staré percentá ani počty resetov sa nezobrazujú.',
usage:'Syntetická ukážka možností karty. Obnovy okien patria ku konkrétnemu oknu. Podrobnosti o ručnom pridelení sa zobrazia iba vtedy, keď ich potvrdí zdroj.',
all:'13 providerov, rozdielne služby. Čísla a termíny platieb sú syntetické. Potvrdená platba má vlastný dátum, nezistený termín sa neodhaduje. Pri službe s chýbajúcou hodnotou karta vysvetlí stav v Nexuse a pri známom postupe ukáže, kde sa údaj dá overiť. Ukážka nedokladá nasadenie ani stav skutočných účtov.'};
let now=before;
const widget=mountProviderLimits(document.getElementById('view'),null,{clock:()=>now});
const note=document.getElementById('note');
function publish(snapshot){
 const agents=[];
 for(const service of snapshot.services){
   if(!service.generation)continue;
   const {provider_id,connection_id,service_id,access_mode,generation,context}=service;
   const {measured_at,valid_until}=context;
   const member=snapshot.subscriptions?.flatMap(g=>g.members).find(m=>m.connection_id===connection_id && m.provider_id===provider_id && m.service_id===service_id && m.access_mode===access_mode);
   const label=member?.agent_label || (provider_id==='codex'?'Iris':'Eunomia');
   agents.push({provider_id,connection_id,service_id,access_mode,generation,measured_at,valid_until,
     agent_id:member?.agent_id || 'demo-'+label.toLowerCase(),agent_label:label});
 }
 if(!widget.update(snapshot,agents))throw Error('Invalid synthetic fixture');
}
publish(portfolio);note.textContent=notes.all;
document.querySelector('.demo-controls').addEventListener('click',e=>{
 if(e.target.tagName!=='BUTTON')return; const mode=e.target.value;
 for(const b of e.currentTarget.querySelectorAll('button'))b.setAttribute('aria-pressed',String(b===e.target));
 const f=structuredClone(source),[a,b,c]=f.services;now=mode==='expiry'?after:before;
 if(mode==='plan'){const win=structuredClone(c.windows[0]);win.scope={kind:'connection',connection_id:a.connection_id,evidence_ref:'fixture-changed-month'};a.windows=[win];a.context.plan={name:'Mesačný plán',changed_at:'2030-01-15',previous_name:'Plus',renews_at:'2030-02-15'};a.context.state='ok';a.context.facts=[{id:'nexus.billing.status',label:'Stav predplatného',value:'active'},{id:'nexus.billing.charge_status',label:'Ďalšia platba',value:'not_scheduled'}];delete a.context.resets;}
 if(mode==='pool'){f.version=3;a.generation=3;b.generation=4;const members=[a,b].map(s=>Object.fromEntries(['provider_id','connection_id','service_id','access_mode'].map(k=>[k,s[k]])));
 a.windows[1].scope={kind:'shared',pool_id:'demo-shared',evidence_ref:'fixture-pool',members};b.windows=[structuredClone(a.windows[1])];
 a.context.facts=[...(a.context.facts||[]),{id:'nexus.billing.status',label:'Stav predplatného',value:'active'},{id:'nexus.billing.next_charge',label:'Ďalšia platba',value:'2030-02-15'}];const reg={id:'demo-reg-team',label:'Demo tím'};a.context.registration_account=reg;b.context.registration_account=reg;a.context.plan.name='Team';a.context.facts.push({id:'nexus.billing.price',label:'Cena',value:36,unit:'EUR'},{id:'nexus.billing.period',label:'Obdobie',value:'P1M'});delete b.context.plan;delete b.context.resets;delete b.context.state;
 f.subscriptions.push({issuer_id:'codex',subscription_id:'demo-team',registration_account:reg,label:'Spoločný tím',evidence_ref:'fixture-entitlement',measured_at:a.context.measured_at,valid_until:a.context.valid_until,summary_from:members[0],summary_fields:['plan','state','resets','source_label','facts'],members:members.map((m,i)=>({...m,agent_id:'demo-agent-'+i,agent_label:i?'Eunomia':'Iris',usage:i?[]:[{metric_id:'today',label:'Dnes',value:15,unit:'requests',agent_id:'demo-agent-0',connection_id:m.connection_id,evidence_ref:'fixture-attribution',measured_at:a.context.measured_at,valid_until:a.context.valid_until}]}))});}
 if(mode==='usage'){const s=structuredClone(portfolio.services.find(s=>s.provider_id==='claude'));
 const fresh=structuredClone(s.windows[1]);fresh.window_id='model-week';fresh.label='7 dní';fresh.group_label='Model A';delete fresh.quantity;delete fresh.unit;delete fresh.value;fresh.status='reset_only';s.windows.push(fresh);
 s.context={...s.context,facts:s.context.facts,connection_id:s.connection_id,measured_at:fresh.measured_at,valid_until:fresh.valid_until,evidence_ref:'fixture-explicit-grant',source_label:'Syntetická vzorka',resets:{available:1,usable_now:1,entries:[{id:'sample-grant',label:'Reset 1',count:1,usable_now:true,expires_at:'2030-01-26T05:24:00Z',clears:['7 dní'],granted_at:'2030-01-12T10:00:00Z',state_label:'Dostupný'}]}};
 publish({version:3,services:[s]});}else publish(mode==='all'?portfolio:f);
 note.textContent=notes[mode];
});</script></html>'''


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.parse_args().output.write_text(build(), encoding='utf-8')
