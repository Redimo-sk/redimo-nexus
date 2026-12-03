/* SPDX-License-Identifier: AGPL-3.0-only
 * Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md */
function setupDevicePairing(onPaired) {
  const panel = document.querySelector('#device-pair');
  const message = panel.querySelector('[role=status]');
  const details = panel.querySelector('dl');
  const retry = panel.querySelector('button');
  const copy=document.createElement('button'), manual=document.createElement('input'), mark=document.createElement('p');
  copy.type='button';copy.textContent='Skopírovať verejný údaj tejto karty';
  manual.readOnly=true;manual.setAttribute('aria-label','Verejný údaj tejto karty');
  copy.hidden=manual.hidden=mark.hidden=true;
  details.after(mark,copy,manual);
  copy.onclick=async()=>{
    const flow=active;
    if(!flow?.card || performance.now()>=flow.expires)return;
    try {
      await navigator.clipboard.writeText(flow.card);
      if(active===flow)message.textContent='Údaj je skopírovaný. Vráť sa do inštalátora, otvor Schváliť prvú kartu a vlož údaj.';
    } catch {
      if(active!==flow)return;
      manual.value=flow.card;manual.hidden=false;manual.focus();manual.select();
      message.textContent='Stlač Ctrl+C a vlož označený verejný údaj do inštalátora.';
    }
  };
  let active;
  const encode = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
  const decode = value => Uint8Array.from(atob(value.replaceAll('-', '+').replaceAll('_', '/') + '='), c => c.charCodeAt(0));

  // This grant belongs to this document. Never serialize its signing key or bearer.
  const ownerForm=document.querySelector('#browser-pair-form');
  const label=document.createElement('label'), remember=document.createElement('input');
  remember.type='checkbox'; label.hidden=true;
  label.append(remember,document.createTextNode(' Povoliť návrat po reštarte iba v tejto otvorenej karte'));
  ownerForm.after(label);
  let offered='', generation=0, tabGrant=null, resumePending=null, enrolling=false;
  async function personalOptions(available) {
    const current=++generation;
    offered=''; label.hidden=true; remember.checked=false;
    if (!available || location.protocol!=='https:' || !window.isSecureContext || !window.crypto?.subtle) return;
    try {
      const {data}=await send('request',{operation:'availability'});
      if (current!==generation || !/^[a-f0-9-]{36}$/.test(data.instance) ||
          !/^[a-f0-9]{64}$/.test(data.certificate)) return;
      offered=data.instance+':'+data.certificate; label.hidden=false;
    } catch { /* Single-use personal pairing remains available. */ }
  }
  async function signForTab(operation,code) {
    const current=generation;
    const grant=operation==='enroll' ? {scope:offered,keys:await crypto.subtle.generateKey(
      {name:'ECDSA',namedCurve:'P-256'},false,['sign','verify'])} : tabGrant;
    if (!grant || !grant.scope || current!==generation) throw Error('Over pripojenie znova.');
    const {keys,scope}=grant;
    const publicKey=encode(await crypto.subtle.exportKey('spki',keys.publicKey));
    const {data}=await send('request',{operation,public_key:publicKey});
    if (keys.privateKey.extractable || current!==generation || data.instance+':'+data.certificate!==scope ||
        !/^[A-Za-z0-9_-]{43}$/.test(data.challenge)) throw Error('Overené pripojenie sa zmenilo.');
    const signature=encode(await crypto.subtle.sign({name:'ECDSA',hash:'SHA-256'},keys.privateKey,decode(data.challenge)));
    const body={operation,request_id:data.request_id,signature};
    if(operation==='enroll') body.code=code;
    if(current!==generation) throw Error('Otvor pripojenie znova.');
    const {data:result}=await send('claim',body);
    if(current!==generation || !/^[A-Za-z0-9_-]{43}$/.test(result.session)) throw Error('Server nepotvrdil prístup.');
    tabGrant=grant;
    return result.session;
  }
  function forgetTab(){tabGrant=null;++generation;}
  function resumeTab(){
    if(!tabGrant)return Promise.resolve(null);
    if(!resumePending){
      resumePending=signForTab('resume').catch(()=>{forgetTab();return null;})
        .finally(()=>{resumePending=null;});
    }
    return resumePending;
  }
  function cancel() {
    if (active) {
      active.controller.abort();
      clearTimeout(active.timer);
      active = undefined;
    }
    copy.hidden=manual.hidden=mark.hidden=true;manual.value='';mark.textContent='';
    details.hidden = true;
    for (const field of details.querySelectorAll('dd')) field.textContent = '';
  }
  async function send(action, body, signal) {
    const response = await fetch('/browser/device/' + action, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
      redirect:'error', referrerPolicy:'no-referrer', cache:'no-store', signal
    });
    if (!response.ok) throw Error(response.status === 410 ? 'Platnosť žiadosti vypršala.' :
      'Žiadosť sa nepodarilo overiť. Skontroluj spojenie alebo použi jednorazový kód.');
    return {code:response.status, data:await response.json()};
  }
  async function begin() {
    cancel();
    const flow = {controller:new AbortController()};
    active = flow;
    const signal = flow.controller.signal;
    retry.hidden = true;
    message.textContent = 'Pripravuje sa verejná žiadosť tohto prehliadača…';
    function failed(error) {
      if (active !== flow) return;
      cancel();
      message.textContent = error.message || 'Párovanie sa nepodarilo.';
      retry.hidden = false;
    }
    try {
      const pair = await crypto.subtle.generateKey({name:'ECDSA',namedCurve:'P-256'},false,['sign','verify']);
      const spki = await crypto.subtle.exportKey('spki',pair.publicKey);
      const digest = new Uint8Array(await crypto.subtle.digest('SHA-256',spki));
      const fingerprint = Array.from(digest,byte=>byte.toString(16).padStart(2,'0')).join('');
      if (active !== flow) return;
      const {data} = await send('request',{public_key:encode(spki)},signal);
      if (active !== flow) return;
      if (data.fingerprint !== fingerprint || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(data.request_id) ||
          !/^[A-Za-z0-9_-]{43}$/.test(data.challenge) || !Number.isInteger(data.expires_in) ||
          data.expires_in<=0 || data.expires_in>300) throw Error('Údaje žiadosti zo servera nesúhlasia s kľúčom prehliadača.');
      const challenge=decode(data.challenge);
      if (challenge.length!==32 || encode(challenge)!==data.challenge) throw Error('Server poslal neplatnú výzvu.');
      const until = performance.now() + data.expires_in*1000;
      details.querySelector('[data-request]').textContent = data.request_id;
      details.querySelector('[data-fingerprint]').textContent = fingerprint;
      flow.card='NEXUS-CARD/1 '+data.request_id+' '+fingerprint;
      flow.expires=until;
      const markValue=document.createElement('bdi');
      markValue.dir='ltr';markValue.translate=false;
      markValue.textContent=data.request_id.slice(0,8)+' / '+fingerprint.slice(-12);
      mark.replaceChildren(document.createTextNode('Porovnávacia značka karty: '),markValue);
      copy.hidden=mark.hidden=false;
      details.hidden = false;
      message.textContent = 'V inštalátore môže poverený správca schváliť práve túto kartu. Skopíruj verejný údaj, porovnaj značku a nechaj kartu otvorenú.';
      async function poll() {
        if (active !== flow) return;
        try {
          if (performance.now()>=until) throw Error('Platnosť žiadosti vypršala.');
          const result = await send('claim',{request_id:data.request_id},signal);
          if (active !== flow) return;
          if (result.code===202 && result.data.state==='pending') {
            flow.timer=setTimeout(poll,3000);
            return;
          }
          if (result.code!==200 || result.data.state!=='approved') throw Error('Server nepotvrdil schválenie žiadosti.');
          const signature=await crypto.subtle.sign({name:'ECDSA',hash:'SHA-256'},pair.privateKey,challenge);
          if (active !== flow) return;
          const claimed=await send('claim',{request_id:data.request_id,signature:encode(signature)},signal);
          if (active !== flow) return;
          if (claimed.code!==200 || !/^[A-Za-z0-9_-]{43}$/.test(claimed.data.session)) throw Error('Server nepotvrdil reláciu.');
          await onPaired(claimed.data.session);
        } catch(error) { failed(error); }
      }
      flow.timer=setTimeout(poll,1500);
    } catch(error) { failed(error); }
  }
  retry.onclick=begin;
  function show(available,adminPairing=true) {
    void personalOptions(available);
    panel.hidden = !available || !adminPairing || !window.isSecureContext || !window.crypto?.subtle;
    if (panel.hidden) cancel();
    else if (!active && retry.hidden) void begin();
  }
  return {show,forgetTab,resumeTab,hasGrant(){return !!tabGrant;},waiting(){return enrolling;},rememberSelected(){return !!offered && !label.hidden && remember.checked;},
    async enroll(code){enrolling=true;try{await onPaired(await signForTab('enroll',code),true);}finally{enrolling=false;}},
    hide(){void personalOptions(false);cancel();panel.hidden=true;retry.hidden=true;}};
}
