// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
const states = {
  waiting: ['pending', 'Čaká na pripojenie'],
  connected: ['complete', 'Pripojený'],
  revoked: ['blocked', 'Odpojený'],
  expired: ['blocked', 'Platnosť vypršala'],
  error: ['blocked', 'Chyba pripojenia']
};
const errors = {
  stale_generation: 'Pripojenie sa medzitým zmenilo. Skontroluj aktuálny zoznam botov.',
  request_mismatch: 'Tento identifikátor už patrí požiadavke s iným obsahom.',
  invalid_name: 'Skontroluj meno bota.',
  invalid_level: 'Vyber platnú úroveň.',
  invalid_type: 'Vyber platný typ bota.',
  rate_limited: 'Nexus prijal priveľa požiadaviek. Skús to o chvíľu.',
  gateway_unavailable: 'Brána botov je dočasne nedostupná.'
};
// OAuth return addresses (2001291): the sentences of the wizard and of the 409 without an address.
const redirectTexts = {
  missing: 'Bot sa zatiaľ nemôže prihlásiť. Najprv nastav adresu návratu, ktorú ti dal poskytovateľ bota.',
  // R2, R4, R5, R8, R9, R10: sentences of the console thread after its psychological review (2001344).
  invalid: 'Túto adresu brána neprijme. Adresa musí začínať https:// a nesmie obsahovať meno a heslo, znaky # a *, ani medzery. Oprav ju a skús znova.',
  failed: 'Skúška prihlásenia s {index}. adresou neprešla, nič sa neuložilo. Skontroluj túto adresu, najlepšie podľa aplikácie bota, a skús znova.',
  duplicate: 'Adresa {index}. je v zozname dvakrát. Jeden výskyt odstráň a ulož znova.',
  passed: 'Adresa návratu je uložená a brána na ňu presmeruje presne. Brána však nevie overiť, či na nej klient bota funguje. Ukáže sa to pri prvom pripojení bota.',
  removed: 'Adresa návratu je odstránená.',
  tooMany: 'Uložiť sa dá najviac 5 adries návratu. Niektorú odstráň a ulož znova.',
  stale: 'Adresy návratu medzitým zmenil niekto iný, preto sa tvoja úprava neuložila. Nižšie je aktuálny zoznam a tvoja úprava ostala v poli. Porovnaj ich a ulož znova.',
  nexusError: 'Adresy sa nepodarilo uložiť pre chybu v Nexuse. Nič sa nezmenilo. Skús uložiť znova. Ak sa chyba opakuje, skopíruj si adresy a až potom obnov stránku.',
  unknown: 'Nevieme, či sa zmena uložila. Zoznam adries sa načíta znova.',
  ownerMissing: 'Adresa návratu sa zatiaľ nedá uložiť, lebo brána botov ešte nemá zapísaný tvoj účet vlastníka. Doterajšie adresy a pripojení boti fungujú ďalej bez zmeny. Vlastníka doplní najbližšia inštalácia alebo aktualizácia brány; požiadaj správcu Nexusu, aby ju spustil.',
  removeWarning: 'Bot sa potom cez túto adresu nebude môcť prihlásiť.',
  canonical: 'Brána si adresu ukladá v jednotnom zápise, napríklad s lomkou na konci. Bot sa prihlási, len ak pošle adresu presne takto. Ak je to tá istá adresa, akú ti dal poskytovateľ bota, môžeš ju vložiť v tomto tvare:',
  useCanonical: 'Vložiť túto adresu'
};
const redirectSources = {env: 'Nastavené v konfigurácii Nexusu. Tu sa nedá odstrániť.', wizard: 'Nastavené v sprievodcovi'};

// The gateway stores an address only in its canonical form (WHATWG serialisation, as the gateway's pydantic AnyUrl):
// lower-case host, no default port, "/" for an empty path. The wizard never rewrites the field by itself; it shows
// the canonical form and inserts it only when the owner chooses to (2001291, 2001161 deviation 2).
function redirectCanonical(uri) {
  try {
    return new URL(uri).href;
  } catch {
    return null;
  }
}

// The gateway's rule for a return address (exact match later, so nothing is normalised).
function redirectValid(uri) {
  if (typeof uri !== 'string' || !uri.length || uri.length > 2048 || /[\s*#\u0000-\u001f\u007f]/.test(uri) ||
      !uri.startsWith('https://')) return false;
  try {
    const url = new URL(uri);
    return url.protocol === 'https:' && Boolean(url.hostname) && !url.username && !url.password &&
      !uri.slice(8).split('/')[0].includes('@');
  } catch {
    return false;
  }
}

// The first position (0-based) whose address already occurs earlier in the list, or -1.
function redirectRepeated(uris) {
  return uris.findIndex((uri, index) => uris.indexOf(uri) !== index);
}

function redirectNumbered(text, index) {
  return text.replace('{index}', String(index + 1));
}

function add(parent, tag, text = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}

function button(parent, text, action) {
  const node = add(parent, 'button', text);
  node.type = 'button';
  node.className = 'rd-btn';
  if (action) node.addEventListener('click', action);
  return node;
}

// The bot gateway names types in Slovak, Czech or English; other console languages get English.
function apiLang() {
  const lang = (document.documentElement.lang || 'sk').slice(0, 2).toLowerCase();
  return ['sk', 'cs', 'en'].includes(lang) ? lang : 'en';
}

// B1 "Grok v Nexuse": labels of the bots' share and of a bot's instructions (Slovak, Czech, English).
const b1Labels = {
  sk: {share: 'Podiel botov na predplatnom Groka (%)', split: 'Delenie medzi botov', equal: 'Rovnomerne',
    weight: 'Podľa váhy', save: 'Uložiť podiel', saved: 'Podiel botov je uložený.', used: 'Využitie predplatného',
    limit: 'Limit', step: 'Ďalší krok', reset: 'Obnova', profile: 'Pokyny', role: 'Rola', instructions: 'Pokyny bota',
    saveProfile: 'Uložiť pokyny', profileSaved: 'Pokyny sú uložené ako nová verzia.', version: 'Verzia',
    staleVersion: 'Pokyny sa medzitým zmenili. Načítaj ich znova.', invalidProfile: 'Skontroluj rolu a pokyny (najviac 4000 znakov).',
    invalidLimit: 'Podiel botov musí byť 0 až 80 %.'},
  cs: {share: 'Podíl botů na předplatném Groku (%)', split: 'Dělení mezi boty', equal: 'Rovnoměrně',
    weight: 'Podle váhy', save: 'Uložit podíl', saved: 'Podíl botů je uložen.', used: 'Využití předplatného',
    limit: 'Limit', step: 'Další krok', reset: 'Obnova', profile: 'Pokyny', role: 'Role', instructions: 'Pokyny bota',
    saveProfile: 'Uložit pokyny', profileSaved: 'Pokyny jsou uloženy jako nová verze.', version: 'Verze',
    staleVersion: 'Pokyny se mezitím změnily. Načti je znovu.', invalidProfile: 'Zkontroluj roli a pokyny (nejvýše 4000 znaků).',
    invalidLimit: 'Podíl botů musí být 0 až 80 %.'},
  en: {share: "Bots' share of the Grok subscription (%)", split: 'Split between bots', equal: 'Equally',
    weight: 'By weight', save: 'Save share', saved: "The bots' share is saved.", used: 'Subscription usage',
    limit: 'Limit', step: 'Next step', reset: 'Reset', profile: 'Instructions', role: 'Role', instructions: 'Bot instructions',
    saveProfile: 'Save instructions', profileSaved: 'The instructions are saved as a new version.', version: 'Version',
    staleVersion: 'The instructions changed meanwhile. Load them again.', invalidProfile: 'Check the role and instructions (at most 4000 characters).',
    invalidLimit: "The bots' share must be 0 to 80 %."}
};

export function openBotConnect({opener, request}) {
  const dialog = add(document.body, 'dialog');
  dialog.className = 'nx-wizard nx-bot-connect';
  dialog.dataset.rdStudioForm = '';
  dialog.setAttribute('aria-labelledby', 'nx-bot-connect-title');

  const header = add(dialog, 'header');
  header.className = 'nx-wizard-head';
  add(header, 'h2', 'Pripojiť bota').id = 'nx-bot-connect-title';
  const closeButton = button(header, 'Zavrieť', close);
  closeButton.className = 'nx-wizard-close';
  closeButton.dataset.act = 'close-head';
  const body = add(dialog, 'div');
  body.className = 'nx-wizard-body';

  const form = add(body, 'form');
  form.className = 'nx-bot-connect-form';
  form.hidden = true;
  const fields = add(form, 'fieldset');
  const types = add(fields, 'fieldset');
  types.className = 'nx-wizard-ways';
  add(types, 'legend', 'Typ bota');
  const nameLabel = add(fields, 'label');
  add(nameLabel, 'span', 'Meno bota');
  const name = add(nameLabel, 'input');
  name.className = 'rd-form-input';
  name.name = 'name';
  name.required = true;
  name.autocomplete = 'off';
  const nameError = add(fields, 'p');
  nameError.id = 'nx-bot-connect-name-error';
  nameError.setAttribute('role', 'alert');

  const levelLabel = add(fields, 'label');
  add(levelLabel, 'span', 'Úroveň');
  const level = add(levelLabel, 'select');
  level.className = 'rd-form-input';
  level.name = 'level_id';

  const gatewayStep = add(fields, 'div');
  gatewayStep.hidden = true;
  add(gatewayStep, 'strong', 'Zapnúť verejnú adresu');
  const addressHint = add(gatewayStep, 'p', 'Bez verejnej adresy sa bot z cloudu nepripojí.');
  addressHint.id = 'nx-bot-connect-address';
  const addressError = add(gatewayStep, 'p');
  addressError.id = 'nx-bot-connect-address-error';
  addressError.setAttribute('role', 'alert');
  // A Grok Bot without any return address cannot sign in; said before Pripojiť, the server answers 409 too.
  const redirectHint = add(fields, 'p', redirectTexts.missing);
  redirectHint.id = 'nx-bot-connect-redirect-hint';
  redirectHint.hidden = true;
  const submit = button(fields, 'Pripojiť');
  submit.type = 'submit';

  const redirectForm = add(body, 'form');
  redirectForm.className = 'nx-bot-connect-form';
  redirectForm.hidden = true;
  redirectForm.setAttribute('aria-labelledby', 'nx-bot-connect-redirect-title');
  const redirectFields = add(redirectForm, 'fieldset');
  const redirectTitle = add(redirectFields, 'h3', 'Adresa návratu OAuth');
  redirectTitle.id = 'nx-bot-connect-redirect-title';
  redirectTitle.tabIndex = -1;
  add(redirectFields, 'p', 'Adresu návratu ti dá poskytovateľ bota. Bot typu Grok Bot sa bez nej neprihlási.');
  const redirectEmpty = add(redirectFields, 'p', 'Zatiaľ nie je nastavená žiadna adresa návratu.');
  const redirectList = add(redirectFields, 'ul');
  redirectList.className = 'nx-bot-connect-redirects';
  redirectList.setAttribute('aria-labelledby', 'nx-bot-connect-redirect-title');
  const redirectLabel = add(redirectFields, 'label');
  add(redirectLabel, 'span', 'Nová adresa návratu');
  const redirectInput = add(redirectLabel, 'input');
  redirectInput.className = 'rd-form-input';
  redirectInput.type = 'url';
  redirectInput.inputMode = 'url';
  redirectInput.autocomplete = 'off';
  redirectInput.spellcheck = false;
  redirectInput.maxLength = 2048;
  redirectInput.required = true;
  redirectInput.setAttribute('translate', 'no');
  const redirectError = add(redirectFields, 'p');
  redirectError.id = 'nx-bot-connect-redirect-error';
  redirectError.setAttribute('role', 'alert');
  const redirectProposal = add(redirectFields, 'div');
  redirectProposal.className = 'nx-bot-connect-proposal';
  redirectProposal.hidden = true;
  const redirectProposalUri = add(redirectProposal, 'bdi');
  redirectProposalUri.id = 'nx-bot-connect-redirect-proposal';
  redirectProposalUri.dataset.userContent = '';
  redirectProposalUri.setAttribute('translate', 'no');
  const redirectUse = button(redirectProposal, redirectTexts.useCanonical);
  redirectUse.setAttribute('aria-describedby', redirectError.id + ' ' + redirectProposalUri.id);
  const redirectSubmit = button(redirectFields, 'Vyskúšať a uložiť');
  redirectSubmit.type = 'submit';

  const status = add(body, 'p');
  status.className = 'nx-wizard-status';
  status.setAttribute('role', 'status');
  status.tabIndex = -1;
  status.textContent = 'Načítava sa…';

  const issueSection = add(body, 'section');
  issueSection.hidden = true;
  const issueHeading = add(issueSection, 'h3', 'Texty na pripojenie');
  issueHeading.tabIndex = -1;
  const expiry = add(issueSection, 'p');
  expiry.append('Zostávajúci čas', ' ');
  const countdown = add(expiry, 'span');
  countdown.setAttribute('role', 'timer');
  const expiryStatus = add(issueSection, 'p');
  expiryStatus.className = 'nx-bot-connect-announcement';
  expiryStatus.setAttribute('role', 'status');
  const texts = add(issueSection, 'dl');
  texts.className = 'nx-wizard-accounts';

  const t = b1Labels[apiLang()];
  // B1: the bots' share of the Grok subscription; shown only when a bot in Nexus exists.
  const shareForm = add(body, 'form');
  shareForm.className = 'nx-bot-connect-form';
  shareForm.hidden = true;
  const shareFields = add(shareForm, 'fieldset');
  const shareLabel = add(shareFields, 'label');
  add(shareLabel, 'span', t.share);
  const share = add(shareLabel, 'input');
  share.className = 'rd-form-input';
  share.type = 'number';
  share.min = '0';
  share.max = '80';
  share.step = '1';
  share.required = true;
  const splitLabel = add(shareFields, 'label');
  add(splitLabel, 'span', t.split);
  const split = add(splitLabel, 'select');
  split.className = 'rd-form-input';
  add(split, 'option', t.equal).value = 'equal';
  add(split, 'option', t.weight).value = 'weight';
  const usage = add(shareFields, 'p');
  const shareSubmit = button(shareFields, t.save);
  shareSubmit.type = 'submit';
  let shareEdited = false;
  share.addEventListener('input', () => { shareEdited = true; });
  split.addEventListener('change', () => { shareEdited = true; });
  shareForm.addEventListener('submit', event => {
    event.preventDefault();
    const value = Number(share.value);
    if (busy || !Number.isInteger(value) || value < 0 || value > 80) {
      announce(t.invalidLimit);
      return;
    }
    void act({action: 'limits', share_pct: value, split_mode: split.value}, shareSubmit);
  });

  const roster = add(body, 'section');
  roster.hidden = true;
  add(roster, 'h3', 'Pripojenia botov');
  const empty = add(roster, 'p', 'Zatiaľ tu nie sú žiadne pripojenia botov.');
  const list = add(roster, 'ul');
  list.className = 'nx-wizard-accounts';

  const controller = new AbortController();
  const requestIds = new Map();
  const rows = new Map();
  let nextRow = 0, bots = [], catalog = '', gatewayPublic = false, typeInfo = new Map();
  let busy = false, reading = false, denied = false, revision = 0;
  let issued = null, issueVersion = 0, expiryTimer, deadline = 0;
  let redirect = null, redirectSignature = '', redirectConfirm = null;
  let statusSource = 'poll';
  const live = () => dialog.open && !controller.signal.aborted && !denied;

  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    close();
  });
  dialog.addEventListener('close', close);
  window.addEventListener('pagehide', close);
  dialog.showModal();
  closeButton.focus();
  const pollTimer = setInterval(poll, 5000);
  void poll();

  function close() {
    if (controller.signal.aborted) return;
    controller.abort();
    clearInterval(pollTimer);
    clearTexts();
    window.removeEventListener('pagehide', close);
    if (dialog.open) dialog.close();
    dialog.remove();
    if (opener.isConnected) opener.focus();
  }

  function clearTexts() {
    clearTimeout(expiryTimer);
    issued = null;
    deadline = 0;
    issueVersion++;
    texts.replaceChildren();
    countdown.textContent = '';
    expiryStatus.textContent = '';
    issueSection.hidden = true;
  }

  function expireTexts() {
    const focusWasInside = issueSection.contains(document.activeElement);
    clearTexts();
    announce('Platnosť textov vypršala. Použi Obnoviť.');
    if (focusWasInside) status.focus();
  }

  function announce(message, source = 'action') {
    statusSource = source;
    status.textContent = message;
  }

  function showTexts(values, expiresAt) {
    const expires = Date.parse(expiresAt);
    if (!(expires > Date.now())) {
      expireTexts();
      return false;
    }
    issued = values;
    deadline = expires;
    values.forEach((text, index) => {
      const row = add(texts, 'div');
      const label = add(row, 'dt', text.label);
      label.dataset.userContent = '';
      label.id = 'nx-bot-connect-text-' + index;
      const controls = add(row, 'dd');
      const value = add(controls, 'pre', text.secret ? '••••' : text.value);
      value.id = label.id + '-value';
      const actions = add(controls, 'div');
      actions.className = 'nx-wizard-actions';
      if (text.secret) {
        const show = button(actions, 'Zobraziť');
        show.dataset.show = index;
        show.setAttribute('aria-controls', value.id);
        show.setAttribute('aria-expanded', 'false');
      }
      const copy = button(actions, 'Kopírovať');
      copy.dataset.copy = index;
      copy.setAttribute('aria-describedby', label.id);
    });
    issueSection.hidden = false;
    let lastAnnouncement = -Infinity;
    function tick() {
      const now = Date.now();
      const remaining = expires - now;
      const seconds = Math.ceil(remaining / 1000);
      if (seconds <= 0) {
        expireTexts();
        return;
      }
      const time = String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
      countdown.textContent = time;
      if (now - lastAnnouncement >= 60000) {
        expiryStatus.replaceChildren('Zostávajúci čas', ' ', time);
        lastAnnouncement = now;
      }
      expiryTimer = setTimeout(tick, remaining - (seconds - 1) * 1000);
    }
    tick();
    return true;
  }

  texts.addEventListener('click', async event => {
    if (!issued || busy) return;
    if (Date.now() >= deadline) {
      expireTexts();
      return;
    }
    const target = event.target.closest('button');
    if (!target) return;
    if (target.hasAttribute('data-show')) {
      const expanded = target.getAttribute('aria-expanded') === 'true';
      target.setAttribute('aria-expanded', String(!expanded));
      target.textContent = expanded ? 'Zobraziť' : 'Skryť';
      dialog.querySelector('#' + target.getAttribute('aria-controls')).textContent =
        expanded ? '••••' : issued[target.dataset.show].value;
      return;
    }
    const version = issueVersion;
    try {
      await navigator.clipboard.writeText(issued[target.dataset.copy].value);
      if (live() && version === issueVersion) announce('Text skopírovaný.');
    } catch {
      if (live() && version === issueVersion) announce('Text sa nepodarilo skopírovať.');
    }
  });

  // A bot in Nexus (needs_public_address false) needs no public address of the gateway.
  function addressReady() {
    const selected = types.querySelector('input:checked')?.value;
    return gatewayPublic || typeInfo.get(selected)?.needs_public_address === false;
  }

  function showGatewayError(text = '') {
    addressError.textContent = text;
    const ready = addressReady();
    gatewayStep.hidden = ready;
    if (ready) submit.removeAttribute('aria-describedby');
    else submit.setAttribute('aria-describedby', addressHint.id + (text ? ' ' + addressError.id : ''));
  }
  types.addEventListener('change', () => {
    showGatewayError();
    updateRedirectHint();
    updateButtons();
  });

  function wizardUris() {
    return (redirect?.entries ?? []).filter(entry => entry.source === 'wizard').map(entry => entry.uri);
  }

  function showRedirectError(text, proposal = '') {
    redirectError.textContent = text;
    redirectProposalUri.textContent = proposal;
    redirectProposal.hidden = !proposal;
    if (text) {
      redirectInput.setAttribute('aria-invalid', 'true');
      redirectInput.setAttribute('aria-describedby', proposal ? redirectError.id + ' ' + redirectProposalUri.id : redirectError.id);
    } else {
      redirectInput.removeAttribute('aria-invalid');
      redirectInput.removeAttribute('aria-describedby');
    }
  }
  redirectInput.addEventListener('input', () => showRedirectError(''));
  // Only the owner's click puts the canonical form into the field; saving stays on "Vyskúšať a uložiť".
  redirectUse.addEventListener('click', () => {
    redirectInput.value = redirectProposalUri.textContent;
    showRedirectError('');
    redirectInput.focus();
  });

  function updateRedirectHint() {
    const selected = types.querySelector('input:checked')?.value;
    redirectHint.hidden = !(redirect && selected === 'grok-bot' && !redirect.entries.length);
    const described = [addressReady() ? '' : submit.getAttribute('aria-describedby') ?? '', redirectHint.hidden ? '' : redirectHint.id]
      .join(' ').trim();
    if (described) submit.setAttribute('aria-describedby', described);
    else submit.removeAttribute('aria-describedby');
  }

  function renderRedirect(state) {
    redirect = state;
    redirectForm.hidden = !state;
    updateRedirectHint();
    if (!state) return;
    const signature = JSON.stringify(state);
    if (signature === redirectSignature) return;
    redirectSignature = signature;
    redirectConfirm = null;
    redirectList.replaceChildren();
    state.entries.forEach((entry, index) => {
      const line = add(redirectList, 'li');
      const uri = add(line, 'bdi', entry.uri);
      uri.id = 'nx-bot-connect-redirect-' + index;
      uri.dataset.userContent = '';
      uri.setAttribute('translate', 'no');
      add(line, 'span', redirectSources[entry.source] ?? '');
      if (entry.source !== 'wizard') return;
      const remove = button(line, 'Odstrániť');
      remove.dataset.redirectRemove = entry.uri;
      remove.setAttribute('aria-describedby', uri.id);
    });
    redirectEmpty.hidden = state.entries.length > 0;
    updateButtons();
  }

  redirectList.addEventListener('click', event => {
    const target = event.target.closest('button[data-redirect-remove]');
    if (!target || busy) return;
    const uri = target.dataset.redirectRemove;
    if (redirectConfirm !== uri) {
      // The second step says what removing means before it happens.
      redirectList.querySelector('#nx-bot-connect-redirect-warning')?.remove();
      for (const other of redirectList.querySelectorAll('button[data-redirect-remove]')) {
        other.textContent = other === target ? 'Naozaj odstrániť' : 'Odstrániť';
        other.setAttribute('aria-describedby', other.previousElementSibling.previousElementSibling.id);
      }
      const warning = add(target.parentElement, 'p', redirectTexts.removeWarning);
      warning.id = 'nx-bot-connect-redirect-warning';
      target.setAttribute('aria-describedby', target.getAttribute('aria-describedby') + ' ' + warning.id);
      redirectConfirm = uri;
      target.focus();
      return;
    }
    const rest = wizardUris().filter(item => item !== uri);
    if (redirectRepeated(rest) >= 0) {
      showRedirectError(redirectNumbered(redirectTexts.duplicate, redirectRepeated(rest)));
      return;
    }
    void act({action: 'redirect', uris: rest, revision: redirect.revision}, target);
  });

  redirectForm.addEventListener('submit', event => {
    event.preventDefault();
    if (busy || !redirect) return;
    const uri = redirectInput.value;
    if (!redirectValid(uri)) {
      showRedirectError(redirectTexts.invalid);
      redirectInput.focus();
      return;
    }
    const canonical = redirectCanonical(uri);
    if (canonical !== uri) {
      // The gateway would refuse it (zly-redirect): propose, never send or rewrite.
      showRedirectError(redirectTexts.canonical, canonical ?? '');
      redirectUse.focus();
      return;
    }
    const uris = wizardUris();
    if (redirect.entries.some(entry => entry.uri === uri)) {
      redirectInput.value = '';
      announce(redirectTexts.passed);
      return;
    }
    if (uris.length >= 5) {
      showRedirectError(redirectTexts.tooMany);
      redirectInput.focus();
      return;
    }
    // A repeated address is refused before sending; nothing is removed for the owner (2001344).
    if (redirectRepeated([...uris, uri]) >= 0) {
      showRedirectError(redirectNumbered(redirectTexts.duplicate, redirectRepeated([...uris, uri])));
      redirectInput.focus();
      return;
    }
    void act({action: 'redirect', uris: [...uris, uri], revision: redirect.revision}, redirectSubmit);
  });

  // A refused or lost redirect change: said at the field or in the status, the roster stays.
  function redirectFailed(error, payload) {
    const adding = payload.uris.length > wizardUris().length;
    const index = Number.isInteger(error.index) && error.index >= 0 && error.index < payload.uris.length ? error.index : -1;
    if (error.status === 400 && error.code === 'invalid_redirect') {
      // The gateway's own canonical form (field navrh, 2001161) is only offered; without it the general sentence.
      const proposal = index >= 0 && typeof error.navrh === 'string' && error.navrh !== payload.uris[index] &&
        redirectValid(error.navrh) ? error.navrh : '';
      if (index >= 0 && payload.uris.indexOf(payload.uris[index]) !== index)
        showRedirectError(redirectNumbered(redirectTexts.duplicate, index));
      else if (proposal) {
        showRedirectError(redirectTexts.canonical, proposal);
        redirectUse.focus();
        return;
      } else showRedirectError(redirectTexts.invalid);
    } else if (error.status === 400 && error.code === 'too_many_redirects') showRedirectError(redirectTexts.tooMany);
    else if (error.status === 422 && error.code === 'redirect_test_failed')
      showRedirectError(index >= 0 ? redirectNumbered(redirectTexts.failed, index) : redirectTexts.nexusError);
    else if (error.status === 409 && error.code === 'gateway_owner_missing') {
      // The gateway refuses changes until its installer records the owner account (409, not 403: a 403 would
      // close the whole panel as an unverified owner); nothing changed, nothing to read again.
      announce(redirectTexts.ownerMissing);
      return;
    } else if (error.status === 409 && error.code === 'stale_revision') {
      announce(redirectTexts.stale);
      redirectSignature = '';
      void poll();
      return;
    } else if (error.status === undefined || error.status >= 500) {
      announce(redirectTexts.unknown);
      redirectSignature = '';
      void poll();
      return;
    } else {
      // A definitive refusal the wizard cannot name (zla-poziadavka and others): nothing changed.
      announce(redirectTexts.nexusError);
      return;
    }
    if (adding) redirectInput.focus();
  }

  function updateButtons() {
    fields.disabled = busy || denied;
    redirectFields.disabled = busy || denied;
    shareFields.disabled = busy || denied;
    submit.disabled = busy || denied || !addressReady() || !types.querySelector('input:checked') || !level.value;
    for (const row of rows.values()) {
      row.refresh.disabled = busy || denied;
      row.disconnect.disabled = busy || denied;
      if (row.profileButton) row.profileButton.disabled = busy || denied;
    }
  }

  function updateCatalog(data) {
    typeInfo = new Map(data.types.map(item => [item.id, item]));
    const signature = JSON.stringify([data.types, data.levels]);
    if (signature !== catalog) {
      catalog = signature;
      const selectedType = types.querySelector('input:checked')?.value;
      const selectedLevel = level.value;
      const currentType = data.types.find(item => item.id === selectedType) ?? data.types[0];
      for (const choice of types.querySelectorAll('label')) choice.remove();
      for (const type of data.types) {
        const label = add(types, 'label');
        const input = add(label, 'input');
        input.type = 'radio';
        input.name = 'type';
        input.value = type.id;
        input.checked = type === currentType;
        add(label, 'span', type.label).dataset.userContent = '';
      }
      level.replaceChildren();
      for (const item of data.levels) {
        const option = add(level, 'option', item.name);
        option.value = item.level_id;
        option.dataset.userContent = '';
      }
      level.value = data.levels.find(item => item.level_id === selectedLevel)?.level_id ??
        data.levels.find(item => item.default === true)?.level_id ?? data.levels[0]?.level_id ?? '';
    }
    gatewayPublic = data.gateway.public === true;
    if (addressReady() || gatewayStep.hidden) showGatewayError();
    form.hidden = false;
    renderRedirect(data.redirect && Array.isArray(data.redirect.entries) && typeof data.redirect.revision === 'string'
      ? data.redirect : null);
    const b1 = data.b1;
    shareForm.hidden = !b1;
    if (b1) {
      if (!shareEdited && document.activeElement !== share && Number.isInteger(b1.share_pct)) share.value = String(b1.share_pct);
      if (!shareEdited && document.activeElement !== split && b1.split_mode) split.value = b1.split_mode;
      usage.textContent = typeof b1.used_pct === 'number' ? t.used + ': ' + b1.used_pct + ' %' : '';
    }
  }

  function addRow() {
    const line = add(list, 'li');
    const heading = add(line, 'span');
    heading.className = 'rd-recipient-state';
    const name = add(heading, 'bdi');
    name.dataset.userContent = '';
    name.id = 'nx-bot-connect-row-' + (++nextRow);
    const mark = add(heading, 'sup');
    mark.className = 'rd-state-marker';
    mark.setAttribute('aria-hidden', 'true');
    const state = add(line, 'span');
    const details = add(line, 'dl');
    const actions = add(line, 'div');
    actions.className = 'nx-wizard-actions';
    actions.setAttribute('role', 'group');
    actions.setAttribute('aria-labelledby', name.id);
    const row = {line, heading, name, state, details, actions, confirming: false};
    row.refresh = button(actions, 'Obnoviť', () => changeBot('refresh', row));
    row.disconnect = button(actions, 'Odpojiť', () => {
      if (row.confirming) void changeBot('disconnect', row);
      else {
        for (const other of rows.values()) setConfirmation(other, other === row);
      }
    });
    return row;
  }

  function setConfirmation(row, confirming) {
    if (row.confirming === confirming) return;
    row.confirming = confirming;
    row.disconnect.textContent = confirming ? 'Naozaj odpojiť' : 'Odpojiť';
  }

  function renderBots() {
    const ids = new Set(bots.map(bot => bot.connection_id));
    for (const [id, row] of rows) {
      if (ids.has(id)) continue;
      row.line.remove();
      rows.delete(id);
    }
    let position = list.firstElementChild;
    for (const bot of bots) {
      const row = rows.get(bot.connection_id) ?? addRow();
      rows.set(bot.connection_id, row);
      if (row.line !== position) list.insertBefore(row.line, position);
      position = row.line.nextElementSibling;
      const signature = JSON.stringify(bot);
      if (signature === row.signature) continue;
      if (row.bot?.generation !== bot.generation) setConfirmation(row, false);
      row.bot = bot;
      row.signature = signature;
      row.name.textContent = bot.name;
      const [marker, label] = Object.hasOwn(states, bot.state) ? states[bot.state] : ['blocked', 'Stav neznámy'];
      row.heading.dataset.rdState = marker;
      row.state.textContent = label;
      row.details.replaceChildren();
      if (bot.client) {
        add(row.details, 'dt', 'Klient');
        add(row.details, 'dd', bot.client).dataset.userContent = '';
      }
      if (bot.last_seen && Number.isFinite(Date.parse(bot.last_seen))) {
        add(row.details, 'dt', 'Naposledy videný');
        const time = add(add(row.details, 'dd'), 'time',
          new Date(bot.last_seen).toLocaleString(document.documentElement.lang || 'sk', {dateStyle: 'short', timeStyle: 'short'}));
        time.dateTime = bot.last_seen;
      }
      // B1: the limit sentence from the catalog (with its reset time) and one step; the profile version note.
      if (bot.limit?.message) {
        add(row.details, 'dt', t.limit);
        add(row.details, 'dd', bot.limit.message);
        if (bot.limit.step) {
          add(row.details, 'dt', t.step);
          add(row.details, 'dd', bot.limit.step);
        }
      }
      if (bot.profile?.message) {
        add(row.details, 'dt', t.profile);
        add(row.details, 'dd', bot.profile.message);
      }
      if (bot.type === 'grok-nexus' && !row.profileButton) {
        row.profileButton = button(row.actions, t.profile, () => void openProfile(row));
        row.profileButton.setAttribute('aria-expanded', 'false');
      }
      row.details.hidden = !row.details.hasChildNodes();
    }
    empty.hidden = bots.length > 0;
    updateButtons();
  }

  // B1: the owner edits a bot's role and instructions; each save is a new version in the core (never a file).
  async function openProfile(row) {
    if (busy || !live()) return;
    if (row.profile) {
      row.profile.remove();
      row.profile = null;
      row.profileButton.setAttribute('aria-expanded', 'false');
      return;
    }
    let data;
    try {
      data = await request('/bot-connect', {action: 'profile_read', request_id: crypto.randomUUID(), name: row.bot.name},
        {signal: controller.signal});
    } catch (error) {
      if (live()) handleError(error);
      return;
    }
    if (!live() || row.profile) return;
    const current = data.versions.find(item => item.current);
    if (!current) return;
    const editor = add(row.line, 'form');
    editor.className = 'nx-bot-connect-form';
    editor.id = 'nx-bot-connect-profile-' + nextRow + '-' + current.version;
    row.profileButton.setAttribute('aria-controls', editor.id);
    row.profileButton.setAttribute('aria-expanded', 'true');
    const group = add(editor, 'fieldset');
    add(group, 'legend', t.instructions + ' – ' + t.version + ' ' + current.version);
    const roleLabel = add(group, 'label');
    add(roleLabel, 'span', t.role);
    const role = add(roleLabel, 'input');
    role.className = 'rd-form-input';
    role.maxLength = 400;
    role.required = true;
    role.value = current.role;
    const textLabel = add(group, 'label');
    add(textLabel, 'span', t.instructions);
    const text = add(textLabel, 'textarea');
    text.className = 'rd-form-input';
    text.maxLength = 4000;
    text.rows = 6;
    text.value = current.instructions;
    const save = button(group, t.saveProfile);
    save.type = 'submit';
    editor.addEventListener('submit', async event => {
      event.preventDefault();
      if (busy) return;
      await act({action: 'profile', name: row.bot.name, version: current.version, role: role.value.trim(),
        instructions: text.value}, save);
      if (live() && row.profile === editor && statusSource === 'profile') {
        editor.remove();
        row.profile = null;
        row.profileButton.setAttribute('aria-expanded', 'false');
      }
    });
    row.profile = editor;
    role.focus();
  }

  function hideBots() {
    bots = [];
    renderBots();
    roster.hidden = true;
  }

  function handleError(error, source) {
    clearTexts();
    if (error.status === 403) {
      denied = true;
      clearInterval(pollTimer);
      form.hidden = true;
      renderRedirect(null);
      // B1: the share form shows the holder's subscription setting; 403 hides it like the other data.
      shareForm.hidden = true;
      hideBots();
      announce('Nexus neoveril prístup vlastníka.', source);
      if (!dialog.contains(document.activeElement)) status.focus();
      return;
    }
    if (error.status === 409 && error.code === 'bot_redirect_missing') {
      announce(redirectTexts.missing, source);
      if (!redirectForm.hidden) redirectInput.focus();
      return;
    }
    if (error.status === 409 || error.status === 503) hideBots();
    if (error.code === 'name_taken') {
      nameError.textContent = 'Toto meno bota sa už používa.';
      name.setAttribute('aria-invalid', 'true');
      name.setAttribute('aria-describedby', nameError.id);
      name.focus();
    } else if (error.code === 'stale_version') {
      announce(t.staleVersion, source);
    } else if (error.code === 'invalid_profile') {
      announce(t.invalidProfile, source);
    } else if (error.code === 'invalid_limit') {
      announce(t.invalidLimit, source);
    } else if (error.code === 'no_public_address') {
      gatewayPublic = false;
      showGatewayError('Brána nemá verejnú adresu.');
      updateButtons();
    } else {
      announce((Object.hasOwn(errors, error.code) && errors[error.code]) ||
        (error.status === 503 ? errors.gateway_unavailable : 'Pripojenia botov sa nepodarilo spracovať.'), source);
    }
  }

  async function poll() {
    if (!live() || busy || reading) return;
    reading = true;
    const at = revision;
    try {
      const data = await request('/bot-connect?lang=' + apiLang(), undefined, {signal: controller.signal});
      if (!live() || at !== revision) return;
      if (data?.version !== 1 || !Array.isArray(data.types) || !Array.isArray(data.levels) ||
          !Array.isArray(data.bots) || typeof data.gateway?.public !== 'boolean') throw Error();
      updateCatalog(data);
      bots = data.bots;
      renderBots();
      roster.hidden = false;
      if (statusSource === 'poll') announce('');
    } catch (error) {
      if (!live() || at !== revision && error.status !== 403) return;
      handleError(error, 'poll');
    } finally {
      reading = false;
    }
  }

  function clearNameError() {
    nameError.textContent = '';
    name.removeAttribute('aria-invalid');
    name.removeAttribute('aria-describedby');
  }
  name.addEventListener('input', clearNameError);
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (busy || submit.disabled) return;
    const values = new FormData(form);
    void act({action: 'create', type: values.get('type'), name: name.value.trim(), level_id: level.value, lang: apiLang()}, submit);
  });

  function changeBot(action, row) {
    const {connection_id, generation} = row.bot;
    return act(action === 'refresh' ? {action, connection_id, generation, lang: apiLang()} : {action, connection_id, generation}, action === 'refresh' ? row.refresh : row.disconnect);
  }

  function applyResult(data, payload) {
    const id = data.replaces ?? data.connection_id ?? payload.connection_id;
    const connection = data.connection_id ?? payload.connection_id;
    const previous = bots.find(bot => bot.connection_id === id);
    const bot = {
      ...previous,
      connection_id: connection,
      state: data.state
    };
    if (payload.action !== 'disconnect') {
      bot.generation = data.generation;
      bot.name = data.name;
      bot.type = data.type;
      bot.level_id = data.level_id ?? payload.level_id ?? previous?.level_id;
      bot.expires_at = data.expires_at;
    }
    if (data.replaces) {
      delete bot.last_seen;
      delete bot.client;
    }
    bots = previous ? bots.map(item => item === previous ? bot : item) : [...bots, bot];
    renderBots();
    roster.hidden = false;
  }

  async function act(payload, trigger) {
    if (busy || !live()) return;
    const key = JSON.stringify(payload);
    if (!requestIds.has(key)) requestIds.set(key, crypto.randomUUID());
    const hadFocus = document.activeElement === trigger || form.contains(document.activeElement) ||
      redirectForm.contains(document.activeElement);
    const redirecting = payload.action === 'redirect';
    busy = true;
    revision++;
    clearNameError();
    showRedirectError('');
    clearTexts();
    showGatewayError();
    for (const row of rows.values()) setConfirmation(row, false);
    updateButtons();
    announce('Pracuje sa…');
    let hasTexts = false;
    try {
      const data = await request('/bot-connect', {...payload, request_id: requestIds.get(key)}, {signal: controller.signal});
      if (!live()) return;
      announce('');
      if (payload.action === 'limits') {
        shareEdited = false;
        announce(t.saved);
        return;
      }
      if (payload.action === 'profile') {
        announce(t.profileSaved, 'profile');
        void poll();
        return;
      }
      if (redirecting) {
        const added = payload.uris.length > wizardUris().length;
        if (data?.test !== 'passed' || !Array.isArray(data.redirect?.entries)) throw Object.assign(Error(), {status: 503});
        renderRedirect(data.redirect);
        if (added) redirectInput.value = '';
        announce(added ? redirectTexts.passed : redirectTexts.removed);
        return;
      }
      applyResult(data, payload);
      if (data.texts_already_issued) announce('Texty už boli vydané. Ak ich nemáš, použi Obnoviť.');
      else if (Array.isArray(data.texts) && data.texts.length) hasTexts = showTexts(data.texts, data.expires_at);
      else if (payload.action === 'disconnect') announce(data.core === 'pending' ?
        'Odpojené v bráne, jadro ešte nepotvrdilo.' : 'Bot je odpojený.');
    } catch (error) {
      if (!live()) return;
      busy = false;
      updateButtons();
      announce('');
      if (redirecting && error.status !== 403) redirectFailed(error, payload);
      else handleError(error);
    } finally {
      if (live()) {
        busy = false;
        updateButtons();
        if (hadFocus && (document.activeElement === trigger || !dialog.contains(document.activeElement))) {
          if (hasTexts) issueHeading.focus();
          else if (trigger.isConnected && !trigger.disabled) trigger.focus();
          else status.focus();
        }
      }
    }
  }
}
