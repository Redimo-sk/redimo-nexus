// SPDX-License-Identifier: AGPL-3.0-only
(() => {
  const parentOrigin = document.querySelector('meta[name="nexus-parent-origin"]')?.content;
  if (!parentOrigin) return;
  try {
    const url = new URL(parentOrigin);
    if (url.origin !== parentOrigin || !['https:', 'http:'].includes(url.protocol)) return;
  } catch { return; }

  // Stock Claude Code 2.1.331 constructs the personal authorization URL using
  // these public first-party settings. The destination never travels to Nexus.
  function personalLink(raw) {
    if(typeof raw!=='string' || raw.length>4096 || !/^https:\/\/claude\.com\/cai\/oauth\/authorize\?[^\s\\#]+$/.test(raw))return false;
    let u;try{u=new URL(raw);}catch{return false;}
    const q=u.searchParams, keys=[...q.keys()];
    if(u.href!==raw || new Set(keys).size!==keys.length || keys.some(k=>![
      'code','client_id','response_type','redirect_uri','scope','code_challenge','code_challenge_method','state',
      'orgUUID','login_hint','login_method'].includes(k)))return false;
    const redirect=q.get('redirect_uri')||'';
    const loopback=/^http:\/\/localhost:([1-9][0-9]{0,4})\/callback$/.exec(redirect);
    return q.get('client_id')==='9d1c250a-e61b-44d9-88ed-5944d1962f5e' &&
      q.get('response_type')==='code' && q.get('code')==='true' && q.get('code_challenge_method')==='S256' &&
      /^[A-Za-z0-9_-]{43}$/.test(q.get('code_challenge')||'') && /^[A-Za-z0-9_-]{32,128}$/.test(q.get('state')||'') &&
      Boolean(q.get('scope')) && (redirect==='https://platform.claude.com/oauth/code/callback' ||
      loopback && Number(loopback[1])<=65535);
  }

  if(parent===window){
    if(location.pathname!=='/terminal/claude-link' || !window.opener)return;
    const owner=window.opener;
    window.opener=null;
    if(window.opener!==null)return;
    const deadline=performance.now()+10000;
    function receive(event){
      if(event.origin!==parentOrigin || event.source!==owner || event.data?.type!=='nexus-terminal-claude-link-port' ||
         event.ports.length!==1 || performance.now()>deadline)return;
      window.removeEventListener('message',receive);
      const port=event.ports[0];
      port.onmessage=({data})=>{
        port.close();
        if(performance.now()<=deadline && personalLink(data))location.replace(data);
      };
      port.postMessage({type:'read-personal-link'});
      setTimeout(()=>port.close(),Math.max(0,deadline-performance.now()));
    }
    window.addEventListener('message',receive);
    owner.postMessage({type:'nexus-terminal-claude-link-ready'},parentOrigin);
    return;
  }

  const root = document.documentElement;
  const isTerminal = root.id === 'system-terminal-page';
  if(isTerminal && document.querySelector('meta[name="nexus-purpose"][content="claude_browser_login"]')){
    // The verified process is auth login only. Keep its original PTY input, paste and
    // Enter listeners. The presentation never reads input, clipboard, or the user's code.
    root.setAttribute('data-nx-claude-login','');
    const card=document.createElement('section');card.className='nx-claude-login';
    const note=document.createElement('p');note.setAttribute('role','status');
    note.textContent='Čaká sa na prihlasovací odkaz z Claude Code…';card.append(note);document.body.append(card);
    if(document.querySelector('meta[name="nexus-auth-action"]')?.content==='quota-view'){
      note.textContent='Čítajú sa dostupné limity z Claude Code.';return;
    }
    if(['disconnect','reconnect'].includes(document.querySelector('meta[name="nexus-auth-action"]')?.content)){
      note.textContent='Overuje sa stav vybraného pripojenia…';return;
    }
    let stopped=false;
    const surface=document.getElementById('terminal');if(!surface)return;
    surface.inert=true;
    function cleanup(){stopped=true;observer.disconnect();clearTimeout(timeout);}
    function check(){
      if(stopped)return;
      const rows=surface.querySelectorAll('.xterm-accessibility-tree > div');
      const input=surface.querySelector('textarea.xterm-helper-textarea');
      if(!input || !rows.length || rows.length>256)return;
      const lines=Array.from(rows,n=>n.textContent.trimEnd()).join('\n');
      // Stop observing before any customer input is enabled. No terminal output is logged.
      const normal=lines.replace(/\s+/g,' ');
      if(!normal.includes('Paste code here if prompted'))return;
      const match=lines.match(/https:\/\/[\s\S]{1,4100}?(?=\s*Paste\s+code\s+here\s+if\s+prompted)/);
      if(!match)return;
      const url=match[0].replace(/\s/g,'');
      // Stock pinned CLI offers an opaque HTTPS authorization URL or the documented PKCE shape.
      if(!/^https:\/\/claude\.ai\/oauth\/authorize\?[A-Za-z0-9_-]{16,512}$/.test(url) && !personalLink(url))return;
      cleanup();
      const a=document.createElement('a');a.textContent='Otvoriť prihlásenie Claude';a.href=url;
      a.target='_blank';a.rel='noopener noreferrer';a.referrerPolicy='no-referrer';
      const label=document.createElement('label');label.htmlFor='nx-claude-code';label.textContent='Jednorazový kód z Claude stránky';
      input.id=label.htmlFor;input.setAttribute('aria-label',label.textContent);input.autocomplete='off';input.spellcheck=false;
      input.enterKeyHint='go';input.tabIndex=0;input.readOnly=false;
      const help=document.createElement('p');help.id='nx-code-help';help.textContent='Ak stránka zobrazí kód, vlož ho sem a stlač Enter. Kód sa nezobrazuje.';
      input.setAttribute('aria-describedby',help.id);
      card.replaceChildren(a,label,input,help);
      // The exact native node retains xterm's keyboard & paste listeners. Never duplicate a pasted value.
      input.addEventListener('keydown',e=>{if(e.isTrusted && e.key==='Enter'){
        setTimeout(()=>{input.disabled=true;a.removeAttribute('href');help.textContent='Kód bol odovzdaný aplikácii Claude Code. Čaká sa na overenie účtu.';},0);
      }});
    }
    const observer=new MutationObserver(check);observer.observe(surface,{childList:true,subtree:true,characterData:true});
    const timeout=setTimeout(()=>{cleanup();note.textContent='Claude Code neposkytol očakávanú prihlasovaciu výzvu. Zavri prihlásenie a skús to znova.';},35000);
    window.addEventListener('pagehide',cleanup,{once:true});check();return;
  }
  const hex = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
  const themes = new Set(['light', 'dark', 'high-contrast']);
  let theme, surfaceFilter, titleNode, fallback = '', sent = '';
  let awaitingInput = false;
  // Keep the terminal mounted and laid out while the owner types a tab name.
  // Cockpit can call textarea.focus() independently after a component update.
  let nameEditing=false, restoreFocusability=false;
  window.addEventListener('message',event=>{
    if(event.source!==parent || event.origin!==parentOrigin ||
       event.data?.type!=='nexus-terminal-name-editing' || typeof event.data.active!=='boolean')return;
    if(nameEditing===event.data.active)return;
    nameEditing=event.data.active;
    if(nameEditing){
      restoreFocusability=!root.inert;
      root.inert=true;
      awaitingInput=false;
    }else if(restoreFocusability){
      root.inert=false;
    }
  });
  function focusInput() {
    if (nameEditing || !document.hasFocus()) return;
    if (!isTerminal && document.activeElement?.matches('input, button, select')) return;
    const input = isTerminal ? document.querySelector('.xterm-helper-textarea') :
      document.querySelector('#login-user-input:not([disabled]), #login-password-input:not([disabled])');
    if (input?.getClientRects().length) {
      input.focus({preventScroll:true});
      awaitingInput = false;
    } else {
      awaitingInput = isTerminal;
    }
  }
  window.addEventListener('message', event => {
    if (event.source === parent && event.origin === parentOrigin && event.data?.type === 'nexus-terminal-focus') {
      focusInput();
    }
  });

  // Cockpit 314 draws the actual cells into canvas. A CSS background behind that
  // canvas is invisible. Remap its native black/white endpoints in sRGB; the
  // intermediate levels retain distinct ANSI colors, including truecolor.
  function updateSurface() {
    const selector = document.querySelector('select[aria-labelledby~="theme-select"], select#theme-select');
    if (!selector || !theme) return;
    const light = theme === 'light';
    const native = light ? 'white-theme' : 'black-theme';
    if (selector.value !== native) {
      selector.value = native;
      selector.dispatchEvent(new Event('change', {bubbles:true}));
    }
    const rgb = (name, defaultValue) => {
      let value = root.style.getPropertyValue('--nx-terminal-' + name) || defaultValue;
      if (value.length === 4) value = '#' + [...value.slice(1)].map(c => c+c).join('');
      return [1,3,5].map(i => parseInt(value.slice(i,i+2),16) / 255);
    };
    const paper = rgb('paper', light ? '#ffffff' : '#000000');
    const ink = rgb('ink', light ? '#000000' : '#ffffff');
    if (!surfaceFilter) {
      const ns = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(ns,'svg');
      svg.setAttribute('class','nx-terminal-color-map');
      svg.setAttribute('aria-hidden','true');
      const filter = document.createElementNS(ns,'filter');
      filter.id = 'nx-terminal-palette';
      filter.setAttribute('color-interpolation-filters','sRGB');
      const transfer = document.createElementNS(ns,'feComponentTransfer');
      surfaceFilter = [...'RGB'].map(c => {
        const channel = document.createElementNS(ns,'feFunc'+c);
        channel.setAttribute('type','gamma');
        transfer.append(channel);
        return channel;
      });
      filter.append(transfer);
      svg.append(filter);
      document.body.append(svg);
    }
    surfaceFilter.forEach((channel,i) => {
      const zero = light ? ink[i] : paper[i];
      const one = light ? paper[i] : ink[i];
      channel.setAttribute('amplitude',String(one-zero));
      channel.setAttribute('exponent',light ? '1.65' : '0.72');
      channel.setAttribute('offset',String(zero));
    });
  }

  // tmux stores the payload of an APC string (ESC _ ... ESC \) as the pane title, the same title an OSC 0 or
  // OSC 2 sets, and set-titles passes it on. A Kitty graphics query (Claude Code sends "Gi=31,s=1,...;AAAA"
  // at start) would then name the tab. Such a payload is not a title: the tab keeps the user and host instead.
  const graphicsPayload = /^G[A-Za-z]=[^,;]*(?:,[A-Za-z]=[^,;]*)*(?:;|$)/;
  function publishTitle() {
    const native = titleNode?.textContent?.trim();
    const text = native && native !== 'Terminal' && !graphicsPayload.test(native) ? native : fallback;
    // The title is untrusted display metadata. Never inspect terminal rows or the PAM form.
    const title = Array.from(text.replace(/[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g,'').trim()).slice(0,100).join('');
    if (title && title !== sent) {
      sent = title;
      parent.postMessage({type:'nexus-terminal-title',title},parentOrigin);
    }
  }

  if (isTerminal) {
    // Cockpit's canvas uses xterm's selection rather than the browser DOM selection.
    // Ask its native copy handler only during a deliberate copy gesture.
    function selectedText() {
      const term = document.querySelector('#the-terminal .xterm');
      if (!term) return '';
      const transfer = new DataTransfer();
      term.dispatchEvent(new ClipboardEvent('copy', {clipboardData:transfer,cancelable:true}));
      return transfer.getData('text/plain');
    }
    function copySelection() {
      const value = selectedText();
      if (!value) return false;
      function write(event) {
        if (!event.isTrusted || !event.clipboardData) return;
        event.clipboardData.setData('text/plain',value);
        event.preventDefault();
        event.stopImmediatePropagation();
      }
      document.addEventListener('copy',write,true);
      try { return document.execCommand('copy'); }
      finally { document.removeEventListener('copy',write,true); }
    }
    // Cockpit enables xterm screen-reader mode. Inspect only the bounded URL
    // under a deliberate click. Leave canvas rendering and the native PTY alone.
    function clickedAddress(event) {
      const term=event.target.closest('.xterm');
      const screen=term.querySelector('.xterm-text-layer')?.getBoundingClientRect();
      const rows=term.querySelectorAll('.xterm-accessibility-tree > div');
      if(!screen || !rows.length || !screen.height)return '';
      const hit=Math.floor((event.clientY-screen.top)*rows.length/screen.height);
      if(hit<0 || hit>=rows.length)return '';
      const measure=term.querySelector('.xterm-char-measure-element');
      const char=measure && Math.floor(measure.offsetWidth/measure.textContent.length*devicePixelRatio)/devicePixelRatio;
      if(!(char>0))return '';
      const cols=Math.round(screen.width/char);
      if(cols<2)return '';
      const cell=Math.floor((event.clientX-screen.left)*cols/screen.width);
      for(let start=hit;start>=Math.max(0,hit-48);--start){
        const line=rows[start].textContent;
        const pos=line.indexOf('https://');
        if(pos<0)continue;
        if(!/^[\x20-\x7e]*$/.test(line.slice(0,pos)))return '';
        let value='',within=false;
        for(let i=start;i<rows.length && value.length<=4096;i++){
          const text=rows[i].textContent,begin=i===start?pos:0;
          const fragment=/^[!-~]+/.exec(text.slice(begin))?.[0]||'';
          if(i===hit)within=cell>=begin && cell<begin+fragment.length;
          value+=fragment;
          if(begin+fragment.length<cols || i===rows.length-1)
            return within && personalLink(value)?value:'';
        }
        return '';
      }
      return '';
    }
    function installSelectionControls() {
      const controls = document.createElement('div');
      controls.className='nx-terminal-actions';
      const copy=document.createElement('button');
      copy.type='button';
      copy.textContent='Kopírovať výber';
      copy.title='Kopírovať výber (Ctrl+Shift+C)';
      const status=document.createElement('span');
      status.setAttribute('role','status');
      controls.append(copy,status);
      if(document.querySelector('meta[name="nexus-purpose"][content="claude_manager"]')){
        const open=document.createElement('button');
        open.type='button';open.textContent='Otvoriť označený odkaz Claude';
        controls.insertBefore(open,status);
        let pending=false;
        function launch(value){
          if(!personalLink(value) || !navigator.userActivation.isActive || pending)return false;
          const channel=new MessageChannel();
          pending=true;
          const stop=()=>{pending=false;value='';channel.port1.close();};
          const timer=setTimeout(()=>{stop();status.textContent='Ak sa okno neotvorilo, označ a skopíruj odkaz.';},10000);
          channel.port1.onmessage=({data})=>{
            clearTimeout(timer);
            if(data?.type==='read-personal-link'){channel.port1.postMessage(value);status.textContent='';}
            else status.textContent='Okno sa neotvorilo. Skús znova alebo skopíruj odkaz.';
            stop();
          };
          parent.postMessage({type:'nexus-terminal-open-claude'},parentOrigin,[channel.port2]);
          return true;
        }
        open.addEventListener('mousedown',event=>event.preventDefault());
        open.addEventListener('click',event=>{
          if(event.isTrusted && !launch(selectedText().trim()))status.textContent='Označ celý prihlasovací odkaz Claude.';
        });
        document.addEventListener('click',event=>{
          if(!event.isTrusted || event.button!==0 || !event.target.closest('#the-terminal .xterm') ||
             event.shiftKey || event.altKey || selectedText())return;
          const url=clickedAddress(event);
          if(url && launch(url)){event.preventDefault();event.stopImmediatePropagation();}
        },true);
      }
      document.body.append(controls);
      copy.addEventListener('mousedown',event=>event.preventDefault());
      copy.addEventListener('click',event=>{
        if(event.isTrusted)status.textContent=copySelection()?'Skopírované.':'Označ text v termináli.';
      });
      document.addEventListener('keydown',event=>{
        if(event.isTrusted && event.ctrlKey && event.shiftKey && !event.altKey && !event.metaKey &&
           event.code==='KeyC' && event.target.closest('#the-terminal') && copySelection()){
          event.preventDefault();event.stopImmediatePropagation();
        }
      },true);
    }
    installSelectionControls();
    // Cockpit sizes the PTY from its cell grid only on a window resize event. A terminal that
    // starts while its panel is closed measures no cells (rows -1, cols -3) and keeps that grid,
    // so the panel stays blank until the owner folds a side panel. Ask Cockpit to measure again
    // when the terminal becomes visible or its box changes size. Equal dimensions are a no-op
    // in Cockpit, so a running PTY keeps its size and its session.
    function keepGridMeasured() {
      let frame = 0, screen = null;
      const remeasure = () => {
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(() => { frame = requestAnimationFrame(() => {
          frame = 0;
          window.dispatchEvent(new Event('resize'));
        }); });
      };
      const shown = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) remeasure();
      });
      const sized = new ResizeObserver(remeasure);
      function watch() {
        if (screen?.isConnected) return;
        const next = document.querySelector('#the-terminal .xterm-screen');
        const box = document.getElementById('the-terminal');
        if (!next || !box) return;
        shown.disconnect(); sized.disconnect();
        screen = next;
        shown.observe(screen); sized.observe(box);
      }
      new MutationObserver(watch).observe(document.getElementById('terminal') || document.body,
        {childList:true, subtree:true});
      watch();
    }
    keepGridMeasured();
    // First display (9. 12. 2026): an owner saw an empty terminal until the panel was folded and
    // opened again. Until the measurement decides between the two remaining causes, cover both:
    // xterm received the screen but did not paint it (cell size still 0, or a refresh missed while
    // hidden), or tmux draws nothing until the terminal answers its queries or the size changes.
    // While the terminal is shown and its text layer has not painted, measure the cell again and
    // repaint; if the buffer is still empty, resize by one row and back so tmux redraws (SIGWINCH;
    // no keys are sent). The console keeps "Terminál sa načítava…" until nexus-terminal-ready and
    // offers a retry after nexus-terminal-not-ready. Messages carry no terminal content.
    function watchFirstDisplay() {
      const LIMIT = 15000, REPAINT_AFTER = 1200, WINCH_AFTER = [3000, 8000], STOP_AFTER = 60000;
      let shown = false, elapsed = 0, last = 0, ready = false, late = false, repainted = false, winched = 0, timer = 0;
      function component() {
        const box = document.getElementById('the-terminal');
        if (!box) return null;
        for (const el of [box, ...box.querySelectorAll('*')].slice(0, 60)) {
          const key = Object.keys(el).find(k => k.startsWith('__reactFiber$'));
          for (let f = key ? el[key] : null; f; f = f.return) {
            const node = f.stateNode;
            if (node?.terminal?.buffer?.active && typeof node.resizeTerminal === 'function') return node;
          }
        }
        return null;
      }
      // Only the visible rows count: lines in the history (viewportY > 0) are not a screen.
      function lines(term) {
        if (!term) return null;
        const buffer = term.buffer.active;
        let count = 0;
        const top = buffer.viewportY;
        const end = Math.min(buffer.length, top + term.rows);
        for (let i = top; i < end && count === 0; i++) {
          if (buffer.getLine(i)?.translateToString(true).trim()) count++;
        }
        return count;
      }
      function painted() {
        const layer = document.querySelector('#the-terminal .xterm-screen canvas.xterm-text-layer');
        if (!layer) {
          const rows = document.querySelector('#the-terminal .xterm-rows');
          return Boolean(rows?.textContent.trim());
        }
        if (!layer.width || !layer.height) return false;
        const data = layer.getContext('2d', {willReadFrequently: true}).getImageData(0, 0, layer.width, layer.height).data;
        // The text layer also paints the cell background, so a glyph is a pixel that differs from
        // the most frequent colour of the layer, not merely an opaque one.
        const seen = new Map();
        let ground = 0, most = 0;
        for (let i = 0; i < data.length; i += 4 * 61) {
          const key = ((data[i] << 24) | (data[i + 1] << 16) | (data[i + 2] << 8) | data[i + 3]) >>> 0;
          const n = (seen.get(key) || 0) + 1;
          seen.set(key, n);
          if (n > most) { most = n; ground = key; }
        }
        const r = ground >>> 24, g = (ground >>> 16) & 255, b = (ground >>> 8) & 255, a = ground & 255;
        for (let i = 0; i < data.length; i += 4) {
          if (Math.abs(data[i] - r) > 24 || Math.abs(data[i + 1] - g) > 24 || Math.abs(data[i + 2] - b) > 24 ||
              Math.abs(data[i + 3] - a) > 24) return true;
        }
        return false;
      }
      function repaint(view) {
        const term = view?.terminal;
        try {
          term?._core?._charSizeService?.measure?.();
          term?.clearTextureAtlas?.();
          if (term) term.refresh(0, term.rows - 1);
        } catch {}
        window.dispatchEvent(new Event('resize'));
      }
      function redraw(view) {
        const rows = view.state?.rows, cols = view.state?.cols;
        if (!view.props?.channel?.valid || !(rows > 2) || !(cols > 0)) return;
        view.resizeTerminal(cols, rows - 1);
        setTimeout(() => {
          if (view.state?.rows === rows && view.state?.cols === cols && view.props?.channel?.valid) view.resizeTerminal(cols, rows);
        }, 300);
      }
      function tick() {
        timer = 0;
        const now = performance.now();
        if (shown && document.visibilityState === 'visible') elapsed += now - last;
        last = now;
        const view = component(), term = view?.terminal ?? null, count = lines(term);
        if (shown && (count === null || count > 0) && painted()) {
          ready = true;
          parent.postMessage({type: 'nexus-terminal-ready'}, parentOrigin);
          return;
        }
        if (view && view.props?.channel && !view.props.channel.valid) return;
        if (shown && elapsed >= REPAINT_AFTER && !repainted) { repainted = true; repaint(view); }
        if (shown && view && count === 0 && winched < WINCH_AFTER.length && (elapsed >= WINCH_AFTER[winched] || (winched === 0 && term.buffer.active.viewportY > 0 && term.buffer.active.viewportY === term.buffer.active.baseY))) {
          winched++; redraw(view);
        }
        if (shown && elapsed >= LIMIT && !late) {
          late = true;
          parent.postMessage({type: 'nexus-terminal-not-ready'}, parentOrigin);
        }
        if (elapsed < STOP_AFTER) timer = setTimeout(tick, 250);
      }
      const visible = new IntersectionObserver(entries => {
        shown = entries.some(entry => entry.isIntersecting);
        if (shown && !ready && !timer) { last = performance.now(); timer = setTimeout(tick, 100); }
      });
      const mount = () => {
        const screen = document.querySelector('#the-terminal .xterm-screen');
        if (!screen) return false;
        visible.observe(screen);
        return true;
      };
      if (!mount()) {
        const wait = new MutationObserver(() => { if (mount()) wait.disconnect(); });
        wait.observe(document.getElementById('terminal') || document.body, {childList: true, subtree: true});
      }
    }
    watchFirstDisplay();
    function attach() {
      titleNode = document.querySelector('.terminal-group > .terminal-title');
      if (!titleNode) return false;
      new MutationObserver(publishTitle).observe(titleNode,{childList:true,characterData:true,subtree:true});
      publishTitle();
      updateSurface();
      if (awaitingInput) focusInput();
      return true;
    }
    if (!attach()) {
      const mount = new MutationObserver(() => { if (attach()) mount.disconnect(); });
      mount.observe(document.getElementById('terminal'),{childList:true});
    }
    async function readIdentity() {
      const bus = window.cockpit.dbus('org.freedesktop.hostname1');
      try {
        const [user, values] = await Promise.all([window.cockpit.user(),bus.call(
          '/org/freedesktop/hostname1','org.freedesktop.DBus.Properties','Get',
          ['org.freedesktop.hostname1','Hostname'])]);
        const host = values[0]?.v;
        if (typeof host === 'string' && host) {
          fallback = user?.name ? user.name+'@'+host : host;
          publishTitle();
        }
        watchTransport();
      } finally { bus.close(); }
    }
    // A restart of the Nexus terminal service ends this Cockpit session, while the owner's
    // tmux session keeps running. Tell the console once, so it asks for a new ticket for the
    // same workspace window and attaches again. Only a loss of the transport counts: the
    // D-Bus client already answered, and a close without a problem is our own.
    let leaving = false, reported = false;
    window.addEventListener('pagehide', () => { leaving = true; });
    function watchTransport() {
      const link = window.cockpit.dbus('org.freedesktop.hostname1');
      link.addEventListener('close', (event, options) => {
        if (leaving || reported || !['disconnected','terminated','no-session','timeout'].includes(options?.problem)) return;
        reported = true;
        parent.postMessage({type:'nexus-terminal-disconnected'}, parentOrigin);
      });
    }
    readIdentity().catch(() => {});
  }

  window.addEventListener('message', event => {
    if (event.source !== parent || event.origin !== parentOrigin) return;
    const message = event.data;
    if (message?.type !== 'nexus-terminal-theme' || !themes.has(message.theme)) return;
    theme = message.theme;
    root.dataset.nexusTheme = theme;
    root.style.colorScheme = theme === 'light' ? 'light' : 'dark';
    for (const name of ['paper','ink','muted','link','line','focus']) {
      const color = message.colors?.[name];
      const property = '--nx-terminal-' + name;
      if (typeof color === 'string' && hex.test(color)) root.style.setProperty(property,color);
      else root.style.removeProperty(property);
    }
    if (isTerminal) updateSurface();
  });
})();
