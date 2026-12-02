/* SPDX-License-Identifier: AGPL-3.0-only
 * Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md */
function setupDevicePairing(onPaired) {
  const panel = document.querySelector('#device-pair');
  const message = panel.querySelector('[role=status]');
  const details = panel.querySelector('dl');
  const retry = panel.querySelector('button');
  let active;
  const encode = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
  const decode = value => Uint8Array.from(atob(value.replaceAll('-', '+').replaceAll('_', '/') + '='), c => c.charCodeAt(0));

  function cancel() {
    if (active) {
      active.controller.abort();
      clearTimeout(active.timer);
      active = undefined;
    }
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
      details.hidden = false;
      message.textContent = 'Poverenému správcovi alebo inštalačnému agentovi ukáž oba údaje. Porovná ich s konzolou servera a schváli túto konkrétnu žiadosť. Nechaj kartu otvorenú.';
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
  function show(available) {
    panel.hidden = !available || !window.isSecureContext || !window.crypto?.subtle;
    if (panel.hidden) cancel();
    else if (!active && retry.hidden) void begin();
  }
  return {show,hide(){cancel();panel.hidden=true;retry.hidden=true;}};
}
