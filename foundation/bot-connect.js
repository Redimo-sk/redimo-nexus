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
  const submit = button(fields, 'Pripojiť');
  submit.type = 'submit';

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

  const roster = add(body, 'section');
  roster.hidden = true;
  add(roster, 'h3', 'Pripojenia botov');
  const empty = add(roster, 'p', 'Zatiaľ tu nie sú žiadne pripojenia botov.');
  const list = add(roster, 'ul');
  list.className = 'nx-wizard-accounts';

  const controller = new AbortController();
  const requestIds = new Map();
  const rows = new Map();
  let nextRow = 0, bots = [], catalog = '', gatewayPublic = false;
  let busy = false, reading = false, denied = false, revision = 0;
  let issued = null, issueVersion = 0, expiryTimer, deadline = 0;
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

  function showGatewayError(text = '') {
    addressError.textContent = text;
    gatewayStep.hidden = gatewayPublic;
    if (gatewayPublic) submit.removeAttribute('aria-describedby');
    else submit.setAttribute('aria-describedby', addressHint.id + (text ? ' ' + addressError.id : ''));
  }

  function updateButtons() {
    fields.disabled = busy || denied;
    submit.disabled = busy || denied || !gatewayPublic || !types.querySelector('input:checked') || !level.value;
    for (const row of rows.values()) {
      row.refresh.disabled = busy || denied;
      row.disconnect.disabled = busy || denied;
    }
  }

  function updateCatalog(data) {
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
    if (gatewayPublic || gatewayStep.hidden) showGatewayError();
    form.hidden = false;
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
    const row = {line, heading, name, state, details, confirming: false};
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
      row.details.hidden = !row.details.hasChildNodes();
    }
    empty.hidden = bots.length > 0;
    updateButtons();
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
      hideBots();
      announce('Nexus neoveril prístup vlastníka.', source);
      if (!dialog.contains(document.activeElement)) status.focus();
      return;
    }
    if (error.status === 409 || error.status === 503) hideBots();
    if (error.code === 'name_taken') {
      nameError.textContent = 'Toto meno bota sa už používa.';
      name.setAttribute('aria-invalid', 'true');
      name.setAttribute('aria-describedby', nameError.id);
      name.focus();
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
    const hadFocus = document.activeElement === trigger || form.contains(document.activeElement);
    busy = true;
    revision++;
    clearNameError();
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
      handleError(error);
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
