// REDIMO · Hudba.astro · local asset paths. See THEME-NOTICES.txt.
if (!window.__redimoHudbaBezi) {
  let pis = function(ulozisko, kluc, hodnota) {
    try {
      window[ulozisko].setItem(kluc, JSON.stringify(hodnota));
    } catch {
    }
  }, zmaz = function(ulozisko, kluc) {
    try {
      window[ulozisko].removeItem(kluc);
    } catch {
    }
  }, citajZaznam = function(ulozisko, kluc) {
    let t = null;
    try {
      t = window[ulozisko].getItem(kluc);
    } catch {
      return null;
    }
    if (t === null) return null;
    let o = null;
    try {
      o = JSON.parse(t);
    } catch {
      o = null;
    }
    if (!o || typeof o !== "object" || Array.isArray(o)) {
      zmaz(ulozisko, kluc);
      return null;
    }
    return o;
  }, nacitajVolbu = function() {
    const o = citajZaznam("localStorage", KLUC_VOLBA);
    if (!o) return null;
    const zapnutaOk = o.zapnuta === void 0 || typeof o.zapnuta === "boolean";
    const hlasOk = o.hlasitost === void 0 || typeof o.hlasitost === "number" && Number.isFinite(o.hlasitost) && o.hlasitost >= 0 && o.hlasitost <= 100;
    const v = { zapnuta: typeof o.zapnuta === "boolean" ? o.zapnuta : void 0, hlasitost: hlasOk && typeof o.hlasitost === "number" ? Math.round(o.hlasitost) : PREDVOLENA };
    if (!zapnutaOk || !hlasOk) pis("localStorage", KLUC_VOLBA, v.zapnuta === void 0 ? { hlasitost: v.hlasitost } : v);
    return v;
  }, nacitajRelaciu = function() {
    const r = citajZaznam("sessionStorage", KLUC_RELACIA);
    if (!r) return null;
    const teraz = Date.now();
    const platna = jeCele(r.semienko, 1, MAX_SEMIENKO) && jeCele(r.krok, 0, MAX_KROK) && typeof r.cas === "number" && Number.isFinite(r.cas) && r.cas <= teraz && teraz - r.cas <= OKNO_NADVIAZANIA_MS;
    if (!platna) {
      zmaz("sessionStorage", KLUC_RELACIA);
      return null;
    }
    return r;
  }, text = function(el, kluc) {
    return el?.dataset[kluc] || "";
  }, percento = function(h) {
    try {
      return new Intl.NumberFormat(document.documentElement.lang || "sk", { style: "percent", maximumFractionDigits: 0 }).format(h / 100);
    } catch {
      return h + " %";
    }
  }, vykresliPrvok = function(el) {
    const u = el._ui;
    if (!u) return;
    u.tlacidlo.setAttribute("aria-pressed", String(S.zapnute));
    const nazov = text(el, S.zapnute ? "rdTVypnut" : "rdTZapnut");
    if (nazov) {
      if (u.tlacidlo.getAttribute("aria-label") !== nazov) u.tlacidlo.setAttribute("aria-label", nazov);
      if (u.tlacidlo.title !== nazov) u.tlacidlo.title = nazov;
    }
    if (text(el, "rdTSkupina")) u.skupina.setAttribute("aria-label", text(el, "rdTSkupina"));
    if (text(el, "rdTHlasitost")) u.posuvnik.setAttribute("aria-label", text(el, "rdTHlasitost"));
    if (u.posuvnik.value !== String(S.hlasitost)) u.posuvnik.value = String(S.hlasitost);
    u.posuvnik.style.setProperty("--rd-podiel", S.hlasitost + "%");
    u.posuvnik.setAttribute("aria-valuetext", percento(S.hlasitost));
    const hlasenie = S.chyba ? text(el, "rdTChyba") : "";
    if (u.chyba.textContent !== hlasenie) u.chyba.textContent = hlasenie;
  }, vykresli = function() {
    for (const el of S.prvky) vykresliPrvok(el);
  }, stavStroja = function() {
    try {
      return S.hudba ? S.hudba.stav() : null;
    } catch {
      return null;
    }
  }, synchronizuj = function() {
    DIAG.synchronizacii++;
    const st = stavStroja();
    const bezi = beziStroj(st);
    if (bezi) S.startDo = 0;
    const spusta = S.chce && !S.chyba && !bezi && (!S.hudba || !!st && st.hra === true && Date.now() < S.startDo);
    S.zapnute = bezi || spusta;
    vykresli();
  }, zrusSledovanie = function() {
    clearInterval(S.kontrola);
    S.kontrola = 0;
    clearTimeout(S.dosledovanie);
    S.dosledovanie = 0;
  }, sledujStav = function() {
    if (S.kontrola) return;
    S.kontrola = setInterval(() => {
      synchronizuj();
      if (!S.chce) zrusSledovanie();
    }, KONTROLA_MS);
  }, dosleduj = function() {
    clearTimeout(S.dosledovanie);
    const krok = () => {
      S.dosledovanie = 0;
      synchronizuj();
      if (S.chce && Date.now() < S.startDo) S.dosledovanie = setTimeout(krok, DOSLEDOVANIE_MS);
    };
    S.dosledovanie = setTimeout(krok, DOSLEDOVANIE_MS);
  }, polozOkno = function(el) {
    const u = el._ui;
    if (!u || !u.st.otvorene) return;
    const tl = u.tlacidlo.getBoundingClientRect();
    const skupina = el.closest(".rx-motion-options, .rd-trace") || u.skupina.parentElement || u.skupina;
    let hore = tl.top, dole = tl.bottom;
    const stred = (tl.top + tl.bottom) / 2;
    for (const b of Array.from(skupina.querySelectorAll("button"))) {
      const r = b.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && Math.abs((r.top + r.bottom) / 2 - stred) < 60) {
        hore = Math.min(hore, r.top);
        dole = Math.max(dole, r.bottom);
      }
    }
    const sirka = u.okno.offsetWidth, vyska = u.okno.offsetHeight;
    const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
    const MEDZERA = 8, OKRAJ = 8, OKRAJ_VPRAVO = 16;
    if (el.closest("[data-rd-side-controls]") && tl.left >= sirka + MEDZERA + OKRAJ) {
      u.okno.style.left = Math.round(tl.left - MEDZERA - sirka) + "px";
      u.okno.style.top = Math.round(Math.max(OKRAJ, Math.min(stred - vyska / 2, vh - vyska - OKRAJ))) + "px";
      u.okno.dataset.strana = "vlavo";
      return;
    }
    const miestoDole = vh - dole - MEDZERA - OKRAJ, miestoHore = hore - MEDZERA - OKRAJ;
    let strana = el.closest(".rx-hero, footer") ? "hore" : "dole";
    if (strana === "hore" && miestoHore < vyska && miestoDole >= vyska) strana = "dole";
    else if (strana === "dole" && miestoDole < vyska && miestoHore >= vyska) strana = "hore";
    else if (miestoHore < vyska && miestoDole < vyska) strana = miestoHore > miestoDole ? "hore" : "dole";
    const top = strana === "hore" ? hore - MEDZERA - vyska : dole + MEDZERA;
    let left = tl.left + tl.width / 2 - sirka / 2;
    left = Math.max(OKRAJ, Math.min(left, vw - sirka - OKRAJ_VPRAVO));
    u.okno.style.left = Math.round(left) + "px";
    u.okno.style.top = Math.round(top) + "px";
    u.okno.dataset.strana = strana;
  }, ukazOkno = function(el) {
    const u = el._ui;
    if (!u) return;
    if (!u.st.otvorene) {
      u.st.otvorene = true;
      u.okno.setAttribute("data-otvorene", "");
      try {
        u.okno.showPopover?.();
      } catch {
      }
    }
    polozOkno(el);
  }, skryOkno = function(el) {
    const u = el._ui;
    if (!u || !u.st.otvorene) return;
    u.st.otvorene = false;
    try {
      u.okno.hidePopover?.();
    } catch {
    }
    u.okno.removeAttribute("data-otvorene");
  }, zosuladOkno = function(el) {
    const st = el._ui.st;
    if (!st.zrusene && (st.hover || st.fokus || st.pripnute)) ukazOkno(el);
    else skryOkno(el);
  }, obnovPripnutie = function(el) {
    const st = el._ui.st;
    if (!st.pripnute) return;
    clearTimeout(st.tPin);
    st.tPin = setTimeout(() => {
      st.pripnute = false;
      zosuladOkno(el);
    }, DOTYK_ZATVOR_MS);
  }, zavriOkno = function(el, ako) {
    const u = el._ui;
    if (!u) return;
    const st = u.st;
    clearTimeout(st.tOtvor);
    clearTimeout(st.tZatvor);
    clearTimeout(st.tPin);
    st.hover = false;
    st.pripnute = false;
    if (ako === "esc") st.zrusene = true;
    else st.fokus = false;
    zosuladOkno(el);
  }, polozOtvorene = function() {
    cancelAnimationFrame(polohaRaf);
    polohaRaf = requestAnimationFrame(() => {
      for (const el of S.prvky) polozOkno(el);
    });
  }, nacitajSkript = function() {
    if (window.ZivaHudba) return Promise.resolve();
    return new Promise((ok, zle) => {
      const s = document.createElement("script");
      s.src = adresa("ziva-hudba.js") + "?v=2";
      s.async = true;
      s.fetchPriority = "low";
      s.onload = () => window.ZivaHudba ? ok() : zle(new Error("stroj chýba"));
      s.onerror = () => {
        s.remove();
        zle(new Error("skript sa nenačítal"));
      };
      document.head.appendChild(s);
    });
  }, banka = function(nazov) {
    const meta = fetch(adresa(`${nazov}-banka-${VERZIA}.json`), NIZKA).then((r) => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
    const bajty = fetch(adresa(`${nazov}-banka-${VERZIA}.mp3`), NIZKA).then((r) => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.arrayBuffer();
    });
    bajty.catch(() => {
    });
    return meta.then((m) => ({ meta: m, bajty }), () => null);
  }, nacitaj = function() {
    if (S.nacitanie) return S.nacitanie;
    const gen = ++S.generacia;
    const p = (async () => {
      const [, kl, gi] = await Promise.all([nacitajSkript(), banka("klavir"), GITARA === "pocitana" ? null : banka(GITARA)]);
      const ZH = window.ZivaHudba;
      const h = ZH.vytvor({
        hlasitost: S.hlasitost / 100,
        priroda: true,
        gitara: GITARA,
        kontext: S.predKontext || void 0,
        banka: kl || void 0,
        gitaraBanky: gi ? { [GITARA]: gi } : void 0
      });
      h.pripojVstupy();
      h.naZmenu(() => synchronizuj());
      S.hudba = h;
    })();
    S.nacitanie = p;
    p.then(
      () => {
        if (gen === S.generacia) void poNacitaniStroja();
      },
      () => {
        if (S.nacitanie === p) S.nacitanie = null;
        if (gen === S.generacia) poChybe();
      }
      // po chybe sa dá skúsiť znova (ďalší výslovný úkon)
    );
    return p;
  }, nadviaz = function() {
    if (S.volba && S.volba.zapnuta === false) return null;
    const r = nacitajRelaciu();
    if (!r) return null;
    const s16 = window.ZivaHudba?.S16 || 60 / 64 / 4;
    const krok = Math.round(r.krok + (Date.now() - r.cas) / 1e3 / s16);
    if (!Number.isSafeInteger(krok) || krok < 0 || krok > MAX_KROK) {
      zmaz("sessionStorage", KLUC_RELACIA);
      return null;
    }
    return { krok, semienko: r.semienko };
  }, ulozRelaciu = function() {
    const st = stavStroja();
    if (st && st.hra === true && jeCele(st.semienko, 1, MAX_SEMIENKO) && jeCele(st.krok, 0, MAX_KROK)) pis("sessionStorage", KLUC_RELACIA, { semienko: st.semienko, cas: Date.now(), krok: st.krok });
  }, sledujRelaciu = function() {
    if (S.casovacRelacie) return;
    S.casovacRelacie = setInterval(() => {
      if (!document.hidden && S.zapnute) ulozRelaciu();
    }, ULOZENIE_RELACIE_MS);
  }, spustiStroj = function() {
    const h = S.hudba;
    if (!h || !S.chce) return false;
    const st = stavStroja();
    if (st && st.hra === true && (st.kontext === "running" || Date.now() < S.startDo)) {
      synchronizuj();
      return true;
    }
    const r = S.prvyStart ? nadviaz() : null;
    let ok = false;
    DIAG.starty++;
    S.startDo = Date.now() + STARTUJE_MS;
    try {
      ok = !!h.start(r ? { krokStart: Math.floor(r.krok), semienko: r.semienko } : void 0);
    } catch {
      ok = false;
    }
    if (!ok) {
      poChybe();
      return false;
    }
    S.prvyStart = false;
    S.chyba = false;
    sledujRelaciu();
    sledujStav();
    dosleduj();
    ulozRelaciu();
    synchronizuj();
    return true;
  }, poChybe = function() {
    S.chyba = true;
    S.chce = false;
    S.startDo = 0;
    zrusSledovanie();
    if (S.predKontext && !S.hudba) {
      try {
        S.predKontext.close().catch(() => {
        });
      } catch {
      }
      S.predKontext = null;
    }
    synchronizuj();
  }, zacni = function() {
    S.chyba = false;
    S.chce = true;
    if (S.hudba) {
      spustiStroj();
    } else {
      try {
        if (AC && !S.predKontext) {
          try {
            S.predKontext = new AC({ latencyHint: "interactive" });
          } catch {
            S.predKontext = new AC();
          }
        }
        if (S.predKontext) Promise.resolve(S.predKontext.resume()).catch(() => {
        });
      } catch {
        S.predKontext = null;
      }
      nacitaj();
    }
    sledujStav();
    synchronizuj();
  }, vypni = function() {
    S.chce = false;
    S.startDo = 0;
    zrusSledovanie();
    try {
      S.hudba?.stop();
    } catch {
    }
    if (!S.hudba && S.predKontext) {
      try {
        Promise.resolve(S.predKontext.suspend()).catch(() => {
        });
      } catch {
      }
    }
    zmaz("sessionStorage", KLUC_RELACIA);
    synchronizuj();
  }, uloz = function(zapnuta) {
    S.volba = { zapnuta: zapnuta === void 0 ? S.volba?.zapnuta : zapnuta, hlasitost: S.hlasitost };
    pis("localStorage", KLUC_VOLBA, S.volba.zapnuta === void 0 ? { hlasitost: S.volba.hlasitost } : S.volba);
  }, saveData = function() {
    try {
      return navigator.connection?.saveData === true;
    } catch {
      return false;
    }
  }, naUkon = function(e) {
    if (S.zapnute || S.volba && S.volba.zapnuta === false) return;
    if (saveData()) return;
    const t = e.target;
    if (vPrvku(t)) return;
    if (e.type === "pointerdown" && e.pointerType === "touch") return;
    if (e.type === "pointerup" && e.pointerType !== "touch") return;
    if (e.type === "touchend" && dotykPotiahol) return;
    if (e.type === "keydown") {
      const k = e.key;
      if (!k || k === "Tab" || k === "Escape" || k === "Shift" || k === "Control" || k === "Alt" || k === "Meta" || k === "CapsLock" || k === "AltGraph") return;
    }
    zacni();
  }, pripojUkony = function() {
    DIAG.ukony++;
    const o = { capture: true, passive: true };
    window.addEventListener("pointerdown", naUkon, o);
    window.addEventListener("pointerup", naUkon, o);
    window.addEventListener("keydown", naUkon, o);
    window.addEventListener("touchstart", (e) => {
      const t = e.touches[0];
      if (t) {
        dotykX = t.clientX;
        dotykY = t.clientY;
        dotykPotiahol = false;
      }
    }, o);
    window.addEventListener("touchmove", (e) => {
      const t = e.touches[0];
      if (t && Math.hypot(t.clientX - dotykX, t.clientY - dotykY) > 12) dotykPotiahol = true;
    }, o);
    window.addEventListener("touchend", naUkon, o);
    window.addEventListener("pointerdown", (e) => {
      const t = e.target;
      for (const el of S.prvky) if (el._ui?.st.otvorene && !el.contains(t)) zavriOkno(el, "mimo");
    }, { capture: true, passive: true });
    window.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      for (const el of S.prvky) {
        const u = el._ui;
        if (!u || !u.st.otvorene) continue;
        const vnutri = el.contains(document.activeElement);
        zavriOkno(el, "esc");
        if (vnutri && document.activeElement !== u.tlacidlo) u.tlacidlo.focus({ preventScroll: true });
      }
    }, true);
    window.addEventListener("resize", polozOtvorene, { passive: true });
    window.addEventListener("scroll", polozOtvorene, { capture: true, passive: true });
  }, priPripravenosti = function(f) {
    const spust = () => {
      const idle = window.requestIdleCallback;
      if (idle) idle(f, { timeout: 2e3 });
      else setTimeout(f, 1500);
    };
    const po = () => {
      let hotovo = false;
      const dalej = () => {
        if (hotovo) return;
        hotovo = true;
        spust();
      };
      try {
        new PerformanceObserver((l, o) => {
          if (l.getEntries().length) {
            o.disconnect();
            dalej();
          }
        }).observe({ type: "largest-contentful-paint", buffered: true });
      } catch {
        dalej();
        return;
      }
      setTimeout(dalej, LIMIT_PRIPRAVY_MS);
    };
    if (document.readyState === "complete") po();
    else window.addEventListener("load", po, { once: true });
  }, vytvorUi = function(el) {
    const q = (s) => el.querySelector(s);
    const u = el._ui = {
      skupina: q(".rd-hudba"),
      tlacidlo: q("[data-rd-hudba-tlacidlo]"),
      okno: q("[data-rd-hudba-okno]"),
      posuvnik: q("[data-rd-hudba-posuvnik]"),
      chyba: q("[data-rd-hudba-chyba]"),
      st: { hover: false, fokus: false, pripnute: false, zrusene: false, otvorene: false, tOtvor: 0, tZatvor: 0, tPin: 0 }
    };
    const st = u.st;
    u.tlacidlo.addEventListener("click", (e) => {
      if (S.zapnute) {
        vypni();
        uloz(false);
      } else {
        S.volba = { zapnuta: true, hlasitost: S.hlasitost };
        uloz(true);
        zacni();
      }
      st.zrusene = false;
      const druh = e.pointerType;
      if (druh === "touch" || druh !== "" && !matchMedia("(hover: hover)").matches) {
        st.pripnute = true;
        clearTimeout(st.tPin);
        obnovPripnutie(el);
      } else if (druh !== "") {
        clearTimeout(st.tOtvor);
        clearTimeout(st.tZatvor);
        st.hover = true;
      } else st.fokus = true;
      zosuladOkno(el);
    });
    u.posuvnik.addEventListener("input", () => {
      S.hlasitost = Math.min(100, Math.max(0, Number(u.posuvnik.value) || 0));
      try {
        S.hudba?.nastavHlasitost(S.hlasitost / 100);
      } catch {
      }
      if (S.hlasitost > 0 && !beziStroj(stavStroja()) && (!S.chce || S.hudba)) {
        uloz(true);
        zacni();
      }
      vykresli();
      obnovPripnutie(el);
    });
    u.posuvnik.addEventListener("change", () => {
      uloz(S.chce || S.zapnute ? true : void 0);
      obnovPripnutie(el);
    });
    u.okno.addEventListener("pointerdown", () => obnovPripnutie(el));
    u.skupina.addEventListener("pointerenter", (e) => {
      if (e.pointerType === "touch") return;
      clearTimeout(st.tZatvor);
      if (st.hover) return;
      clearTimeout(st.tOtvor);
      st.tOtvor = setTimeout(() => {
        st.hover = true;
        st.zrusene = false;
        zosuladOkno(el);
      }, HOVER_OTVOR_MS);
    });
    u.skupina.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "touch") return;
      clearTimeout(st.tOtvor);
      clearTimeout(st.tZatvor);
      st.tZatvor = setTimeout(() => {
        st.hover = false;
        zosuladOkno(el);
      }, HOVER_ZATVOR_MS);
    });
    el.addEventListener("focusin", (e) => {
      if (!el.contains(e.relatedTarget)) st.zrusene = false;
      let klavesnica = true;
      try {
        klavesnica = e.target.matches(":focus-visible");
      } catch {
      }
      if (klavesnica) {
        st.fokus = true;
        zosuladOkno(el);
      }
    });
    el.addEventListener("focusout", (e) => {
      const n = e.relatedTarget;
      if (n && el.contains(n)) return;
      st.fokus = false;
      zosuladOkno(el);
    });
  }, priViditelnosti = function() {
    if (document.hidden) {
      synchronizuj();
      return;
    }
    const st = stavStroja();
    if (S.chce && st && st.hra === true && st.kontext !== "running") {
      S.startDo = Date.now() + STARTUJE_MS;
      dosleduj();
    }
    synchronizuj();
  }, zaciatok = function() {
    if (zacal) return;
    zacal = true;
    pripojUkony();
    window.addEventListener("pagehide", ulozRelaciu);
    window.addEventListener("pageshow", (e) => {
      if (e.persisted) void navratZBfcache();
    });
    document.addEventListener("visibilitychange", priViditelnosti);
    if (S.volba && S.volba.zapnuta === false) return;
    DIAG.pripravy++;
    priPripravenosti(() => {
      if (S.volba && S.volba.zapnuta === false) return;
      if (saveData()) return;
      nacitaj();
    });
  };
  var pis2 = pis, zmaz2 = zmaz, citajZaznam2 = citajZaznam, nacitajVolbu2 = nacitajVolbu, nacitajRelaciu2 = nacitajRelaciu, text2 = text, percento2 = percento, vykresliPrvok2 = vykresliPrvok, vykresli2 = vykresli, stavStroja2 = stavStroja, synchronizuj2 = synchronizuj, zrusSledovanie2 = zrusSledovanie, sledujStav2 = sledujStav, dosleduj2 = dosleduj, polozOkno2 = polozOkno, ukazOkno2 = ukazOkno, skryOkno2 = skryOkno, zosuladOkno2 = zosuladOkno, obnovPripnutie2 = obnovPripnutie, zavriOkno2 = zavriOkno, polozOtvorene2 = polozOtvorene, nacitajSkript2 = nacitajSkript, banka2 = banka, nacitaj2 = nacitaj, nadviaz2 = nadviaz, ulozRelaciu2 = ulozRelaciu, sledujRelaciu2 = sledujRelaciu, spustiStroj2 = spustiStroj, poChybe2 = poChybe, zacni2 = zacni, vypni2 = vypni, uloz2 = uloz, saveData2 = saveData, naUkon2 = naUkon, pripojUkony2 = pripojUkony, priPripravenosti2 = priPripravenosti, vytvorUi2 = vytvorUi, priViditelnosti2 = priViditelnosti, zaciatok2 = zaciatok;
  window.__redimoHudbaBezi = true;
  const GITARA = "harfa";
  const VERZIA = "v1";
  const CESTA = "/";
  const KLUC_VOLBA = "redimo.hudba.v1";
  const KLUC_RELACIA = "redimo.hudba.relacia";
  const PREDVOLENA = 60;
  const OKNO_NADVIAZANIA_MS = 10 * 60 * 1e3;
  const ULOZENIE_RELACIE_MS = 4e3;
  const LIMIT_PRIPRAVY_MS = 3e3;
  const HOVER_OTVOR_MS = 120;
  const HOVER_ZATVOR_MS = 350;
  const DOTYK_ZATVOR_MS = 4e3;
  const STARTUJE_MS = 2e3;
  const KONTROLA_MS = 1e3;
  const DOSLEDOVANIE_MS = 120;
  const MAX_KROK = 1e6;
  const MAX_SEMIENKO = 2147483647;
  const AC = window.AudioContext || window.webkitAudioContext;
  const DIAG = window.__redimoHudbaDiag = { ukony: 0, pripravy: 0, pripojeni: 0, starty: 0, synchronizacii: 0 };
  Object.defineProperty(DIAG, "kontrolaBezi", { enumerable: true, get: () => !!S.kontrola });
  const jeCele = (x, min, max) => typeof x === "number" && Number.isInteger(x) && x >= min && x <= max;
  const S = {
    prvky: /* @__PURE__ */ new Set(),
    // pripojené prvky <redimo-hudba> (na stránke jeden; po mäkkej navigácii sa starý odpojí a nový pripojí)
    hudba: null,
    // rozhranie stroja (ZivaHudba.vytvor), kým sa nenačíta, je null
    nacitanie: null,
    generacia: 0,
    // číslo generácie načítania stroja; každá generácia má JEDINÚ dokončovaciu obsluhu (nová generácia vzniká len po neúspechu)
    predKontext: null,
    // kontext vytvorený a odblokovaný v úkone, kým sa stroj ešte nenačítal
    zapnute: false,
    // ZOBRAZENÝ stav ikony; určuje ho výlučne synchronizuj() zo skutočného stavu stroja (stav().hra a kontext) a z fázy „spúšťa sa“
    chce: false,
    // ZÁMER: návštevník (alebo rádio) žiada hranie; nemení sa, keď prehliadač kontext preruší
    startDo: 0,
    // do tohto času (ms) sa kontext po štarte alebo návrate „spúšťa“: nebežiaci kontext zatiaľ nie je prerušený
    prvyStart: true,
    // true, kým stroj nebol ani raz spustený (len prvý štart nadväzuje na uloženú polohu skladby)
    kontrola: 0,
    // 1-sekundová kontrola stavu (beží, kým trvá zámer „hrá“)
    dosledovanie: 0,
    // rýchlejšie potvrdenie behu kontextu po štarte
    chyba: false,
    volba: nacitajVolbu(),
    hlasitost: PREDVOLENA,
    casovacRelacie: 0
  };
  S.hlasitost = S.volba ? S.volba.hlasitost : PREDVOLENA;
  const vPrvku = (t) => {
    if (!t) return false;
    for (const el of S.prvky) if (el.contains(t)) return true;
    return false;
  };
  const beziStroj = (st) => !!st && st.hra === true && st.kontext === "running";
  let polohaRaf = 0;
  const NIZKA = { priority: "low" };
  const adresa = (n) => CESTA + n;
  async function poNacitaniStroja() {
    try {
      if (S.chce) {
        spustiStroj();
        return;
      }
      if (S.volba && S.volba.zapnuta === false) return;
      if (await smieAutomaticky() && !S.chce && !(S.volba && S.volba.zapnuta === false)) {
        S.chce = true;
        sledujStav();
        spustiStroj();
      }
    } catch {
    }
  }
  let dotykX = 0, dotykY = 0, dotykPotiahol = false;
  async function smieAutomaticky() {
    try {
      const p = navigator.getAutoplayPolicy;
      if (typeof p === "function") return p.call(navigator, "audiocontext") === "allowed";
    } catch {
    }
    try {
      const a = new Audio(adresa(`ticho-${VERZIA}.wav`));
      a.preload = "auto";
      await a.play();
      a.pause();
      a.removeAttribute("src");
      a.load();
      return true;
    } catch {
      return false;
    }
  }
  class RedimoHudba extends HTMLElement {
    _ui = null;
    connectedCallback() {
      if (!this._ui) vytvorUi(this);
      S.prvky.add(this);
      DIAG.pripojeni++;
      synchronizuj();
      zaciatok();
    }
    disconnectedCallback() {
      S.prvky.delete(this);
      zavriOkno(this, "odpojenie");
    }
  }
  async function navratZBfcache() {
    const st = stavStroja();
    const obnovit = S.chce && !!st && st.hra === true && st.kontext !== "running";
    if (obnovit) S.startDo = Date.now() + STARTUJE_MS;
    synchronizuj();
    let smie = false;
    if (obnovit) {
      try {
        smie = await smieAutomaticky();
      } catch {
        smie = false;
      }
    }
    S.startDo = 0;
    if (obnovit && smie && S.chce) spustiStroj();
    synchronizuj();
    ulozRelaciu();
  }
  let zacal = false;
  if (AC && !customElements.get("redimo-hudba")) customElements.define("redimo-hudba", RedimoHudba);
  if (!AC) {
    const skry = () => document.querySelectorAll("redimo-hudba").forEach((e) => e.hidden = true);
    skry();
    document.addEventListener("astro:after-swap", skry);
  }
}
