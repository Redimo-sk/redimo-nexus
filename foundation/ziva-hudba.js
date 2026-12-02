/* Živá hudba Redimo
   Hudbu skladá návštevník: pohyb myši alebo prsta hrá melódiu na klavíri, kliknutie pridá rozklad akordu na gitare,
   skrolovanie hrá stúpajúce a klesajúce tóny. Keď zastane, hudba mu jeho melódiu potichu zopakuje a upokojí sa.
   Základ je v štýle skladby „Tichá krajina“ (Arealis): mäkký klavír, teplé plochy, gitara, vietor a vtáky,
   64 úderov za minútu, D dur s lydickým nádychom.
   Plochy, vietor a vtáky sú vždy vypočítané. Klavír môže znieť z nahratých tónov (banka MP3) a gitara je na výber: počítaná, alebo nahratá harfa či strumstick
   (každá z vlastnej banky MP3; ak sa banka nenačíta, gitara ostane počítaná). Bez závislostí, bez AudioWorklet, bez eval.
   Ovládač (vytvor): start, stop, prepni, nastavHlasitost, nastavPrirodu, nastavFarbu, nastavGitaru, pripojVstupy, stav, pohyb, klik, motiv,
   naZmenu(f) (vráti funkciu na odhlásenie) a znic() (koniec ovládača: zastaví hru, odstráni obsluhy z okna a dokumentu, zruší časovač a zatvorí kontext). */
(function (G) {
  'use strict';

  var TEMPO = 64;
  var S16 = 60 / TEMPO / 4;          // šestnástina v sekundách
  var PREDSTIH = 0.12;               // o koľko vopred sa plánuje
  var N = 13;                        // počet stupňov melódie (asi dve a pol oktávy)
  var UBYTOK = Math.exp(-S16 / 9);   // ako rýchlo vyprcháva „činnosť“ návštevníka
  var SKLZ_MAX = 30;                 // sklz času (s), nad ktorý sa zmeškané kroky už nedobiehajú po jednom, ale preskočí sa na aktuálny akord
  var KROK_MAX = 1000000;            // najvyšší krok, na ktorom smie skladba nadviazať (asi 65 hodín); viac = nová skladba
  var DENNIK_MAX = 500000;           // najviac záznamov v denníku tónov (potom sa už nepridáva)
  var VSTUPOV_MAX = 20000;           // najviac nespracovaných vstupov vo fronte (pri prekročení sa zahodí staršia polovica)

  // hlasitosti vrstiev (nastavené meraním)
  var KLAVIR_Z = 1.45, GITARA_Z = 0.56, HLAS_PLOCHA = 0.018, HLAS_BAS = 0.004, VIETOR = 0.028, VTAK = 0.013, HLAVNY = 1.05, DOZVUK_Z = 2.65;

  // Akordy: tóny akordu (triedy výšok), hlasy plôch, bas, stupnica melódie, tóny gitary.
  var AKORDY = {
    D:  { tony: [2, 6, 9],  plocha: [50, 57, 64, 66], bas: 38, stup: 'P',  gitara: [45, 50, 57, 62, 66, 69] },
    Dl: { tony: [4, 8, 11], plocha: [50, 59, 64, 68], bas: 38, stup: 'PL', gitara: [47, 52, 56, 59, 64, 68, 71] },
    A:  { tony: [9, 1, 4],  plocha: [49, 57, 64, 69], bas: 45, stup: 'PA', gitara: [45, 52, 57, 61, 64, 69] },
    Bm: { tony: [11, 2, 6], plocha: [47, 57, 62, 66], bas: 47, stup: 'P',  gitara: [47, 54, 59, 62, 66, 71] },
    Fm: { tony: [6, 9, 1],  plocha: [49, 57, 64, 66], bas: 42, stup: 'PA', gitara: [49, 54, 57, 61, 64, 69] }
  };
  // Päťtónové stupnice: v každom akorde znie každý tón melódie čisto (žiadny poltónový stret s plochami).
  var STUPNICE = {
    P:  [52, 54, 57, 59, 62, 64, 66, 69, 71, 74, 76, 78, 81],
    PL: [52, 54, 56, 59, 62, 64, 66, 68, 71, 74, 76, 78, 80],
    PA: [52, 54, 57, 59, 61, 64, 66, 69, 71, 73, 76, 78, 81]
  };
  // Sledy akordov podľa činnosti návštevníka: pokoj, stredná, živá. Každý sa vracia do D.
  var CYKLY = [
    [['D', 'Dl', 'D', 'Dl'], ['D', 'Dl', 'D', 'Bm']],
    [['D', 'Bm', 'Dl', 'D'], ['D', 'A', 'Bm', 'Dl']],
    [['D', 'Fm', 'Bm', 'Dl'], ['D', 'A', 'Bm', 'A']]
  ];
  var KLAVIR_TONY = [66, 64, 62, 69, 71, 59, 57, 74, 68, 61, 73, 56, 76, 54, 52, 78, 80, 81, 50, 45, 47];
  var GITARA_TONY = [57, 62, 66, 50, 59, 64, 69, 52, 54, 61, 56, 68, 71, 45, 47, 49];
  var GITARY = ['pocitana', 'harfa', 'strum'];      // sady gitary: počítaná (vždy k dispozícii), nahratá harfa a nahratý strumstick (z bánk)

  function nahoda(seed) {
    var a = seed >>> 0;
    return function () {
      a = (a + 0x6D2B79F5) >>> 0; var t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  function hz(m) { return 440 * Math.pow(2, (m - 69) / 12); }
  function medzi(x, a, b) { return x < a ? a : (x > b ? b : x); }
  function platnyKrok(k) { return Number.isInteger(k) && k >= 0 && k <= KROK_MAX ? k : 0; }          // krok nadviazania: celé nezáporné číslo s hornou hranicou, inak 0 = nová skladba
  function platneSemienko(x) { return Number.isInteger(x) && x >= 1 && x <= 0x7fffffff; }                    // semienko: celé číslo 1..2^31-1, inak sa použije predvolené
  function nechaj(p) { if (p && typeof p.then === 'function') p.then(null, function () {}); }                     // výsledok suspend/close nikdy nezostane ako nespracované odmietnutie
  function teraz() { return (G.performance && G.performance.now) ? G.performance.now() : Date.now(); }
  function hrb(f, f0, sirka) { var l = Math.log(f / f0) / Math.LN2; return Math.exp(-(l * l) / (sirka * sirka)); }
  function teloKlavira(f) { return (1 - Math.exp(-f / 80)) * (1 + 0.28 * hrb(f, 190, 0.9) + 0.18 * hrb(f, 520, 0.7)); }
  function teloGitary(f) { return (1 - Math.exp(-f / 70)) * (1 + 0.5 * hrb(f, 105, 0.35) + 0.4 * hrb(f, 210, 0.4) + 0.2 * hrb(f, 420, 0.5)); }

  // ---------------------------------------------------------------- výroba tónov
  // Jeden tón sa počíta po čiastkových tónoch, aby sa výroba dala rozložiť na krátke kroky a stránka sa nezasekla.
  function Vyroba(typ, midi, R, seed) {
    var kl = typ === 'klavir', f0 = hz(midi);
    this.typ = typ; this.midi = midi; this.R = R; this.klavir = kl; this.f0 = f0; this.rnd = nahoda(seed);
    this.t60 = kl ? medzi(9 * Math.pow(440 / f0, 0.42), 4, 14) : medzi(4.2 * Math.pow(196 / f0, 0.3), 2.2, 5);
    this.n = Math.floor(Math.min(kl ? 7 : 4.5, this.t60 * 0.8) * R);
    this.out = new Float32Array(this.n);
    this.k = 1; this.hotovo = false;
    this.fmax = Math.min(kl ? 6000 : 7000, R * 0.45);
    this.B = kl ? medzi(0.0002 * f0 / 261.6, 0.0001, 0.0012) : 0.00004;
  }
  Vyroba.prototype.krok = function () {
    if (this.hotovo) return true;
    var k = this.k, R = this.R, kl = this.klavir, fk = k * this.f0 * Math.sqrt(1 + this.B * k * k);
    if (k > 26 || fk > this.fmax) { this._dokonc(); return true; }
    this.k++;
    var amp = kl
      ? Math.pow(k, -1.05) * Math.exp(-fk / 1150) * Math.pow(Math.abs(Math.sin(Math.PI * k * 0.12)), 0.3) * teloKlavira(fk)
      : Math.abs(Math.sin(Math.PI * k * 0.22)) * Math.pow(k, -1.3) * Math.exp(-fk / 3000) * teloGitary(fk);
    if (amp < 2e-4) return false;
    var tk = this.t60 / Math.pow(k, kl ? 0.95 : 1.05);            // vyššie čiastkové tóny doznievajú rýchlejšie
    var tauB = tk / 6.91, tauA = tauB / (kl ? 2.5 : 2.2);
    var n = Math.min(this.n, Math.ceil(tk * 1.3 * R)), out = this.out;
    var dA = Math.exp(-1 / (tauA * R)), dB = Math.exp(-1 / (tauB * R));
    var eA = (kl ? 0.35 : 0.45) * amp, eB = (kl ? 0.65 : 0.55) * amp;
    var w = 2 * Math.PI * fk / R, cw = Math.cos(w), sw = Math.sin(w), re = 0, im = 1;
    var hb = kl ? 0.12 : 0.05, wb = 2 * Math.PI * (0.3 + 0.2 * k) * (0.8 + 0.4 * this.rnd()) / R;
    var cb = Math.cos(wb), sb = Math.sin(wb), fz = this.rnd() * 6.2832, bre = Math.cos(fz), bim = Math.sin(fz), nr;
    for (var i = 0; i < n; i++) {
      out[i] += (eA + eB) * (1 - hb + hb * bre) * re;
      nr = re * cw + im * sw; im = im * cw - re * sw; re = nr;
      nr = bre * cb - bim * sb; bim = bim * cb + bre * sb; bre = nr;
      eA *= dA; eB *= dB;
    }
    return false;
  };
  Vyroba.prototype._dokonc = function () {
    var out = this.out, n = this.n, R = this.R, rnd = this.rnd, i, sp = 0, a, tt;
    for (i = 0; i < n; i++) { a = Math.abs(out[i]); if (a > sp) sp = a; }
    if (sp < 1e-9) sp = 1;
    var nA = Math.max(8, Math.floor((this.klavir ? (0.006 + 0.008 * (1 - Math.min(1, this.f0 / 800))) : 0.0015) * R));
    for (i = 0; i < nA && i < n; i++) out[i] *= 0.5 - 0.5 * Math.cos(Math.PI * i / nA);
    if (this.klavir) {                       // tlmený úder kladivka cez plsť
      var lp = 0, lp2 = 0, a1 = Math.exp(-2 * Math.PI * 300 / R), nT = Math.min(n, Math.floor(0.1 * R));
      for (i = 0; i < nT; i++) {
        tt = i / R; lp = a1 * lp + (1 - a1) * (rnd() * 2 - 1); lp2 = a1 * lp2 + (1 - a1) * lp;
        out[i] += lp2 * sp * 0.4 * Math.exp(-tt / 0.02) * Math.min(1, tt / 0.002);
      }
    } else {                                 // krátky šum brnknutia
      var pred = 0, x, nB = Math.min(n, Math.floor(0.03 * R));
      for (i = 0; i < nB; i++) { tt = i / R; x = rnd() * 2 - 1; out[i] += (x - pred) * sp * 0.035 * Math.exp(-tt / 0.004); pred = x; }
    }
    var z = (this.klavir ? 0.8 : 0.7) * medzi(1 + 0.012 * (64 - this.midi), 0.72, 1.35) / sp;
    var nF = Math.min(n, Math.floor(0.06 * R));
    for (i = 0; i < n; i++) out[i] *= z;
    for (i = 0; i < nF; i++) out[n - 1 - i] *= i / nF;
    this.hotovo = true;
  };

  function vyrobDozvuk(ctx, sek, seed) {
    var R = ctx.sampleRate, n = Math.floor(sek * R), buf = ctx.createBuffer(2, n, R), rnd = nahoda(seed);
    for (var ch = 0; ch < 2; ch++) {
      var d = buf.getChannelData(ch), lp = 0;
      for (var i = 0; i < n; i++) {
        var t = i / R, fc = 8000 * Math.exp(-t / 0.8) + 1300;     // dozvuk rýchlo tmavne
        var a = Math.exp(-2 * Math.PI * fc / R);
        lp = a * lp + (1 - a) * (rnd() * 2 - 1);
        d[i] = lp * Math.exp(-6.91 * t / 3.0) * Math.min(1, t / 0.012);
      }
    }
    return buf;
  }
  function vyrobOdrazy(ctx, seed) {         // prvé odrazy malej miestnosti: priamy zvuk a niekoľko tichých odrazov, v každom kanáli iných
    var R = ctx.sampleRate, n = Math.floor(0.07 * R), buf = ctx.createBuffer(2, n, R), rnd = nahoda(seed);
    for (var ch = 0; ch < 2; ch++) {
      var d = buf.getChannelData(ch); d[0] = 1;
      for (var k = 0; k < 7; k++) {
        var t = 0.006 + 0.058 * (k + rnd()) / 7;
        d[Math.min(n - 1, Math.floor(t * R))] += 0.42 * Math.exp(-t / 0.03) * (rnd() < 0.5 ? -1 : 1);
      }
    }
    return buf;
  }
  function vyrobSum(ctx, sek, seed) {       // ružový šum, slučka bez počuteľného švu
    var R = ctx.sampleRate, n = Math.floor(sek * R), pr = Math.floor(0.5 * R), buf = ctx.createBuffer(2, n, R), rnd = nahoda(seed);
    for (var ch = 0; ch < 2; ch++) {
      var d = buf.getChannelData(ch), tmp = new Float32Array(n + pr), b0 = 0, b1 = 0, b2 = 0, i, w;
      for (i = 0; i < n + pr; i++) {
        w = rnd() * 2 - 1;
        b0 = 0.99765 * b0 + w * 0.0990460; b1 = 0.96300 * b1 + w * 0.2965164; b2 = 0.57000 * b2 + w * 1.0526913;
        tmp[i] = (b0 + b1 + b2 + w * 0.1848) * 0.11;
      }
      for (i = 0; i < n; i++) d[i] = i < pr ? tmp[i] * Math.sqrt(i / pr) + tmp[n + i] * Math.sqrt(1 - i / pr) : tmp[i];
    }
    return buf;
  }
  function vyrobVtaky(ctx, seed) {          // päť krátkych vtáčích hlasov zo sínusových cvrkov
    var R = ctx.sampleRate, rnd = nahoda(seed), vys = [];
    function hlas(dlzka, cvrky) {
      var n = Math.floor(dlzka * R), buf = ctx.createBuffer(1, n, R), d = buf.getChannelData(0);
      for (var c = 0; c < cvrky.length; c++) {
        var q = cvrky[c], i0 = Math.floor(q[0] * R), m = Math.floor(q[1] * R), faza = 0, vib = q[5] || 0, vh = q[6] || 0;
        for (var i = 0; i < m && i0 + i < n; i++) {
          var u = i / m, f = q[2] * Math.pow(q[3] / q[2], u) * (1 + vh * Math.sin(2 * Math.PI * vib * i / R));
          faza += 2 * Math.PI * f / R;
          var e = Math.sin(Math.PI * u); d[i0 + i] += Math.sin(faza) * e * e * q[4];
        }
      }
      return buf;
    }
    var j = function () { return 0.94 + 0.12 * rnd(); };
    vys.push(hlas(0.6, [[0.0, 0.09, 6880 * j(), 5280, 1], [0.16, 0.09, 6800 * j(), 5200, 0.9], [0.32, 0.1, 6720 * j(), 5040, 0.8]]));
    var tr = []; for (var k = 0; k < 7; k++) tr.push([k * 0.08, 0.045, 4800 * j(), 5920, 0.6 + 0.4 * Math.sin(Math.PI * k / 6)]);
    vys.push(hlas(0.7, tr));
    vys.push(hlas(0.6, [[0.0, 0.16, 7520, 7200, 1, 28, 0.02], [0.24, 0.2, 6080, 5760, 0.85, 24, 0.02]]));
    vys.push(hlas(0.8, [[0.0, 0.45, 5440, 6240, 0.9, 22, 0.06], [0.52, 0.12, 7040 * j(), 5600, 0.7]]));
    vys.push(hlas(0.4, [[0.0, 0.22, 8320 * j(), 4640, 1]]));
    return vys;
  }
  function vlna(ctx, moc, pocet) {
    var re = new Float32Array(pocet + 1), im = new Float32Array(pocet + 1);
    for (var k = 1; k <= pocet; k++) im[k] = 1 / Math.pow(k, moc);
    return ctx.createPeriodicWave(re, im);
  }
  function krivkaPoistky() {                 // nad polovicou rozsahu sa signál mäkko zaobľuje; bežne sa k nej hudba nedostane
    var n = 2049, k = new Float32Array(n);
    for (var i = 0; i < n; i++) {
      var x = i / (n - 1) * 2 - 1, a = Math.abs(x);
      k[i] = (a <= 0.5 ? a : 0.5 + 0.45 * Math.tanh((a - 0.5) / 0.45)) * (x < 0 ? -1 : 1);
    }
    return k;
  }

  // Overí tabuľku banky ešte pred dekódovaním: meta.rate (8000 až 192000 Hz), meta.zisk (0,01 až 100; chýbajúce = 1) a meta.tony = {midi: [začiatok, dĺžka, predstih]}
  // v celých nezáporných vzorkách (najviac 128 tónov, predstih nie je dlhší ako tón). Vráti text chyby, alebo null. Banka s chybou sa nepoužije (nástroj sa vypočíta).
  function skontrolujMeta(meta) {
    if (!meta || typeof meta !== 'object') return 'tabuľka banky chýba';
    if (!Number.isFinite(meta.rate) || meta.rate < 8000 || meta.rate > 192000) return 'neplatná vzorkovacia frekvencia banky';
    if (meta.zisk != null && !(Number.isFinite(meta.zisk) && meta.zisk >= 0.01 && meta.zisk <= 100)) return 'neplatné zosilnenie banky';
    var t = meta.tony, m, q, j, pocet = 0;
    if (!t || typeof t !== 'object') return 'tabuľka tónov banky chýba';
    for (m in t) {
      if (!Object.prototype.hasOwnProperty.call(t, m)) continue;
      if (!(String(+m) === m && +m >= 0 && +m <= 127)) return 'neplatný kľúč tónu banky: ' + m;
      q = t[m];
      if (!Array.isArray(q) || q.length < 3) return 'neplatný záznam tónu ' + m;
      for (j = 0; j < 3; j++) if (!(Number.isInteger(q[j]) && q[j] >= 0 && q[j] <= 0x7fffffff)) return 'neplatný záznam tónu ' + m;
      if (q[2] > q[1]) return 'neplatný záznam tónu ' + m;
      if (++pocet > 128) return 'banka má priveľa tónov';
    }
    return null;
  }

  // Rozreže dekódovanú banku (jeden súbor so všetkými tónmi) na samostatné tóny podľa tabuľky meta.tony = {midi: [začiatok, dĺžka, ticho pred nástupom]}
  // (vo vzorkách pri meta.rate). Tóny uloží do „tony“ a miesto nástupu každého z nich (v s) do „nabeh“. Vráti počet tónov.
  // Tón mimo dekódovanej nahrávky je chyba banky (výnimka, ktorú volajúci zachytí a nástroj sa vypočíta).
  function rozrezBanku(c, buf, meta, tony, nabeh) {
    var d = buf.getChannelData(0), f = buf.sampleRate / meta.rate, n = 0, m, q, z, dl, tol = Math.ceil(0.25 * buf.sampleRate), suma = 0;
    for (m in meta.tony) {            // najprv hranice všetkých záznamov voči dekódovanej dĺžke (tolerancia 0,25 s na orezanie dekodéra); nič sa zatiaľ nealokuje
      q = meta.tony[m]; z = Math.round(q[0] * f); dl = Math.round(q[1] * f);
      if (z >= d.length || z + dl > d.length + tol) throw new Error('tón ' + m + ' je mimo nahrávky banky');
      suma += dl;
    }
    if (suma > 2 * d.length + tol) throw new Error('tóny banky sa prekrývajú');
    for (m in meta.tony) {
      q = meta.tony[m]; z = Math.round(q[0] * f); dl = Math.min(Math.round(q[1] * f), d.length - z);
      if (dl < 1000) continue;
      var b = c.createBuffer(1, dl, buf.sampleRate), x = b.getChannelData(0);
      x.set(d.subarray(z, z + dl));
      var pk = 0, i, lim = Math.min(dl, Math.round(0.35 * buf.sampleRate));
      for (i = 0; i < lim; i++) { var a = Math.abs(x[i]); if (a > pk) pk = a; }
      for (i = 0; i < lim; i++) if (Math.abs(x[i]) > 0.02 * pk) break;           // nástup tónu
      tony[m] = b; nabeh[m] = i / buf.sampleRate; n++;
    }
    return n;
  }

  // ---------------------------------------------------------------- stroj
  function Stroj(ctx, v) {
    v = v || {};
    var c = this.ctx = ctx, z = v.zisky || {}, self = this;
    function zisk(n) { return z[n] == null ? 1 : z[n]; }
    this.zisky = { klavir: zisk('klavir'), gitara: zisk('gitara'), plochy: zisk('plochy'), vietor: zisk('vietor'), vtaky: zisk('vtaky'), dozvuk: zisk('dozvuk') };
    this.rnd = nahoda((platneSemienko(v.semienko) ? v.semienko : 20261130) >>> 0);
    this.jePriroda = v.priroda !== false;
    this.naTon = v.naTon || null;
    this.dennik = v.dennik ? [] : null;
    this.offline = !!v.offline;

    this.vystup = c.createGain(); this.vystup.gain.value = v.hlasitost == null ? 1 : v.hlasitost;
    this.poistka = c.createWaveShaper(); this.poistka.curve = krivkaPoistky();
    this.hudba = c.createGain(); this.hudba.gain.value = HLAVNY;
    this.prirodaBus = c.createGain(); this.prirodaBus.gain.value = this.jePriroda ? HLAVNY : 0;
    this.hudba.connect(this.poistka); this.prirodaBus.connect(this.poistka);
    this.poistka.connect(this.vystup); this.vystup.connect(v.ciel || c.destination);

    this.such = c.createGain(); this.such.connect(this.hudba);
    this.tonyBus = c.createGain();
    var odrazy = c.createConvolver(); odrazy.normalize = false; odrazy.buffer = vyrobOdrazy(c, 91);
    this.tonyBus.connect(odrazy); odrazy.connect(this.such);
    this.dozvukVstup = c.createGain();
    var onesk = c.createDelay(0.1); onesk.delayTime.value = 0.024;
    var dozvuk = c.createConvolver(); dozvuk.buffer = vyrobDozvuk(c, 3.0, 77);
    var dz = c.createGain(); dz.gain.value = DOZVUK_Z * this.zisky.dozvuk;
    this.dozvukVstup.connect(onesk); onesk.connect(dozvuk); dozvuk.connect(dz); dz.connect(this.hudba);

    // farba klavíra (mäkká … prirodzená): dva spoločné reťaze filtrov, jeden pre suchý signál a jeden pre posielanie do dozvuku
    this.klavirSuchy = c.createGain(); this.klavirSend = c.createGain();
    this.farbaCh = [this._farbaRet(this.klavirSuchy, this.tonyBus), this._farbaRet(this.klavirSend, this.dozvukVstup)];
    this.farba = v.farba == null ? 0.15 : v.farba;
    if (this.cakaBanku) this.nastavFarbu(this.farba, true); else this._farbaNastav(0, 0, true);

    // plochy
    this.vlnaPlocha = vlna(c, 1.7, 10); this.vlnaBas = vlna(c, 2.2, 5);
    this.plochaFiltr = c.createBiquadFilter(); this.plochaFiltr.type = 'lowpass'; this.plochaFiltr.frequency.value = 560; this.plochaFiltr.Q.value = 0.3;
    this.plochaFiltr2 = c.createBiquadFilter(); this.plochaFiltr2.type = 'lowpass'; this.plochaFiltr2.frequency.value = 840; this.plochaFiltr2.Q.value = 0.3;
    this.plochaZisk = c.createGain(); this.plochaZisk.gain.value = this.zisky.plochy;
    var ps = c.createGain(); ps.gain.value = 0.55;
    this.plochaFiltr.connect(this.plochaFiltr2); this.plochaFiltr2.connect(this.plochaZisk); this.plochaZisk.connect(this.such); this.plochaZisk.connect(ps); ps.connect(this.dozvukVstup);
    var lfo = c.createOscillator(); lfo.frequency.value = 0.083; var lg = c.createGain(); lg.gain.value = 60;
    lfo.connect(lg); lg.connect(this.plochaFiltr.frequency); lfo.start(0);
    this.hlasy = {};

    // príroda
    var vs = c.createBufferSource(); vs.buffer = vyrobSum(c, 5, 31); vs.loop = true;
    this.vietorF = c.createBiquadFilter(); this.vietorF.type = 'bandpass'; this.vietorF.frequency.value = 420; this.vietorF.Q.value = 0.9;
    this.vietorZ = c.createGain(); this.vietorZ.gain.value = VIETOR * 0.6 * this.zisky.vietor;
    var vh = c.createBiquadFilter(); vh.type = 'highpass'; vh.frequency.value = 2400;
    var vhz = c.createGain(); vhz.gain.value = VIETOR * 0.04 * this.zisky.vietor;
    var vd0 = c.createBiquadFilter(); vd0.type = 'highpass'; vd0.frequency.value = 150;      // vietor nesmie hučať v base
    vs.connect(vd0); vd0.connect(this.vietorF); this.vietorF.connect(this.vietorZ); this.vietorZ.connect(this.prirodaBus);
    vs.connect(vh); vh.connect(vhz); vhz.connect(this.prirodaBus); vs.start(0);
    this.vtaky = vyrobVtaky(c, 53);
    this.vtakFiltr = c.createBiquadFilter(); this.vtakFiltr.type = 'lowpass'; this.vtakFiltr.frequency.value = 10000;
    var vd = c.createGain(); vd.gain.value = 0.7;
    this.vtakFiltr.connect(this.prirodaBus); this.vtakFiltr.connect(vd); vd.connect(this.dozvukVstup);

    // tóny nástrojov
    // Gitara má tri sady: počítanú (tóny sa dopĺňajú z výroby), harfu a strumstick (z bánk). Každá má vlastné tóny, vlastné nástupy a vlastné zosilnenie.
    this.sady = {};
    for (var gi = 0; gi < GITARY.length; gi++) this.sady[GITARY[gi]] = { buf: {}, nabeh: {}, zisk: 1, stav: gi ? 'ziadna' : 'pocitana', chyba: null };
    this.gitara = GITARY.indexOf(v.gitara) >= 0 ? v.gitara : 'pocitana';          // zvolená sada
    this.buf = { klavir: {}, gitara: this.sady.pocitana.buf };                     // počítané tóny gitary sa ukladajú VŽDY do sady „pocitana“ (buf.gitara je jej odkaz)
    this.nabeh = {};                      // kde je v nahratom tóne nástup (s), aby zaznel presne v plánovanom čase
    this.bankaZisk = 1; this.bankaKlavir = false; this.cakaBanku = !!v.cakaBanku; this.bankaHotova = false; this.bankaChyba = null;
    this.vyroba = []; this.vyrobaKlavir = [];
    var R2 = c.sampleRate / 2, i, por = [], m = Math.max(KLAVIR_TONY.length, GITARA_TONY.length);
    for (i = 0; i < m; i++) {             // striedavo, aby boli oba nástroje pripravené čo najskôr
      if (i < KLAVIR_TONY.length) por.push(['klavir', KLAVIR_TONY[i]]);
      if (i >= 4 && i - 4 < GITARA_TONY.length) por.push(['gitara', GITARA_TONY[i - 4]]);
    }
    for (i = Math.max(0, m - 4); i < GITARA_TONY.length; i++) if (i >= m - 4) por.push(['gitara', GITARA_TONY[i]]);
    var uz = {}, vsetky = [];
    for (i = 0; i < por.length; i++) {
      var kluc = por[i][0] + por[i][1]; if (uz[kluc]) continue; uz[kluc] = 1;
      vsetky.push(new Vyroba(por[i][0], por[i][1], R2, (por[i][0] === 'klavir' ? 1000 : 2000) + por[i][1]));
    }
    this.vyrobaKlavir = vsetky.filter(function (q) { return q.typ === 'klavir'; });
    this.vyroba = this.cakaBanku ? vsetky.filter(function (q) { return q.typ !== 'klavir'; }) : vsetky;   // bez banky sa klavír počíta

    // stav skladania. krokStart (nadviazanie po obnove stránky): skladba začne na tomto kroku (s0), akord a jeho plochy sa postavia hneď
    // (potrebujeAkord) a nábeh plôch je ich vlastný (0,65 s), takže hudba nenaskočí naraz; od kroku 0 sa nič nemení.
    var tZ = Number.isFinite(v.t0) ? v.t0 : c.currentTime + 0.25, K = platnyKrok(v.krokStart);        // krokStart: len konečný nezáporný krok do KROK_MAX, inak 0 (nová skladba)
    this.s0 = K; this.t0 = tZ - K * S16; this.s = K; this.potrebujeAkord = K % 32 !== 0;
    this.vstupy = []; this.E = 0; this.Evyhl = 0;
    this.x = 0.5; this.y = 0.5; this.draha = 0; this.dx = 0; this.dy = 0; this.rol = 0; this.okno = 0; this.rychlost = 0;
    this.idx = 6; this.poslMel = -999; this.poslHlas = -999; this.fraza = []; this.motiv = v.motiv || null; this.zvoniace = [];
    this.akcenty = Object.create(null); this.poslednyUkon = Object.create(null); this.plan = {}; this.ozvenaId = 0; this.ozvenaDo = -999; this.rad = 0; this.opak = 0;
    this.akordNazov = 'D'; this.akord = AKORDY.D; this.cyklus = K ? CYKLY[0][((K / 128) | 0) % 2] : CYKLY[0][0];
    this.dalsiVtak = tZ + 5 + 6 * this.rnd();
    this.pocet = { pohyb: 0, rol: 0, klik: 0, ozvena: 0, pokoj: 0, klaves: 0, navigacia: 0 };
    this.cakaNavigacia = false;
    void self;
  }

  Stroj.prototype._farbaRet = function (vstup, vystup) {
    var c = this.ctx, hp = c.createBiquadFilter(), ls = c.createBiquadFilter(), hs = c.createBiquadFilter();
    hp.type = 'highpass'; hp.frequency.value = 55; hp.Q.value = 0.7;          // hukot pod hlbokým A klavíra nepatrí do hudby
    ls.type = 'lowshelf'; ls.frequency.value = 170;
    hs.type = 'highshelf'; hs.frequency.value = 700;
    vstup.connect(hp); hp.connect(ls); ls.connect(hs); hs.connect(vystup);
    return { hs: hs, ls: ls };
  };
  Stroj.prototype._farbaNastav = function (hs, ls, hned) {
    var t = this.ctx.currentTime;
    for (var i = 0; i < this.farbaCh.length; i++) {
      if (hned) { this.farbaCh[i].hs.gain.value = hs; this.farbaCh[i].ls.gain.value = ls; }
      else { this.farbaCh[i].hs.gain.setTargetAtTime(hs, t, 0.08); this.farbaCh[i].ls.gain.setTargetAtTime(ls, t, 0.08); }
    }
  };
  // x = 0 mäkký klavír (tlmené výšky, teplejší spodok) … 1 prirodzený (takmer ako nahrávka)
  Stroj.prototype.nastavFarbu = function (x, hned) {
    x = medzi(+x || 0, 0, 1); this.farba = x;
    this._farbaNastav(-13 + 11 * x, 4.5 - 3 * x, hned);
  };

  Stroj.prototype.pripravKrok = function (ms) {
    var q = this.vyroba; if (!q.length) return true;
    var zac = teraz();
    while (q.length) {
      var v = q[0];
      if (v.krok()) {
        var b = this.ctx.createBuffer(1, v.n, v.R); b.getChannelData(0).set(v.out);
        (v.typ === 'gitara' ? this.sady.pocitana.buf : this.buf[v.typ])[v.midi] = b; v.out = null; q.shift();
      }
      if (ms != null && teraz() - zac >= ms) break;
    }
    return !q.length;
  };
  Stroj.prototype.pripravVsetko = function () { this.pripravKrok(null); };

  // Ak banka nepríde alebo sa nedá prečítať, klavír sa vypočíta ako predtým (nikdy nezostane ticho).
  Stroj.prototype.bezBanky = function (e) {
    if (this.bankaHotova) return false;
    this.bankaHotova = true; this.cakaBanku = false; this.bankaChyba = String((e && e.message) || e || 'chyba');
    this.vyroba = this.vyroba.concat(this.vyrobaKlavir);
    this._farbaNastav(0, 0, false);                                      // počítaný klavír je už sám mäkký, farba sa nemení
    // kým sa čakalo na banku, skladba stála; časová základňa sa obnoví rovnako ako pri úspešnom načítaní (inak by sa celé čakanie dobiehalo naraz)
    if (this.s === this.s0 && !this.offline) this.t0 = this.ctx.currentTime + 0.25 - this.s0 * S16;
    return false;
  };
  // Nahratý klavír: jeden súbor MP3 so všetkými tónmi, rozrezaný podľa tabuľky meta.tony = {midi: [začiatok, dĺžka, ticho pred nástupom]} (vo vzorkách pri meta.rate).
  // Tóny sú vopred preladené na presnú výšku (A = 440 Hz), takže sa prehrávajú bez zmeny rýchlosti.
  Stroj.prototype.nacitajBanku = function (ab, meta) {
    var self = this, c = this.ctx;
    return new Promise(function (ok) {
      var hotovo = false;
      function koniecRaz(v) { if (hotovo) return; hotovo = true; ok(v); }
      function zle(e) { self.bezBanky(e); koniecRaz(false); }
      function spracuj(buf) {
        if (hotovo) return;
        try {
          var n = rozrezBanku(c, buf, meta, self.buf.klavir, self.nabeh);
          if (n < 8) throw new Error('banka má málo tónov (' + n + ')');
          self.bankaKlavir = true; self.bankaZisk = meta.zisk || 1; self.cakaBanku = false; self.bankaHotova = true; self.vyrobaKlavir = [];
          self.nastavFarbu(self.farba, true);
          if (self.s === self.s0 && !self.offline) self.t0 = c.currentTime + 0.25 - self.s0 * S16;
          koniecRaz(true);
        } catch (e) { zle(e); }
      }
      var chyba = skontrolujMeta(meta);                       // poškodená tabuľka: banka sa ani nedekóduje, klavír sa vypočíta
      if (chyba) { zle(new Error(chyba)); return; }
      try {
        var pr = c.decodeAudioData(ab, spracuj, zle);
        if (pr && pr.then) pr.then(null, zle);
      } catch (e) { zle(e); }
    });
  };

  // Nahratá gitara: banka MP3 sa spracuje rovnako ako banka klavíra, ale uloží sa do vlastnej sady („harfa“, „strum“) s vlastnými nástupmi a zosilnením.
  // Ak sa banka nedá dekódovať, sada ostane prázdna a gitara hrá ďalej počítaná (nič nespadne).
  Stroj.prototype.nacitajGitaru = function (nazov, ab, meta) {
    var self = this, c = this.ctx, sada = this.sady[nazov];
    return new Promise(function (ok) {
      var hotovo = false;
      function koniecRaz(x) { if (hotovo) return; hotovo = true; ok(x); }
      function zle(e) { self.gitaraBezBanky(nazov, e); koniecRaz(false); }
      if (!sada || nazov === 'pocitana') { koniecRaz(false); return; }
      sada.stav = 'nacitava';
      function spracuj(buf) {
        if (hotovo) return;
        try {
          var tony = {}, nabeh = {}, n = rozrezBanku(c, buf, meta, tony, nabeh);
          if (n < 8) throw new Error('banka má málo tónov (' + n + ')');
          sada.buf = tony; sada.nabeh = nabeh; sada.zisk = meta.zisk || 1; sada.chyba = null; sada.stav = 'nahrana';
          koniecRaz(true);
        } catch (e) { zle(e); }
      }
      var chyba = skontrolujMeta(meta);                       // poškodená tabuľka: sada ostane prázdna a gitara hrá počítaná
      if (chyba) { zle(new Error(chyba)); return; }
      try {
        var pr = c.decodeAudioData(ab, spracuj, zle);
        if (pr && pr.then) pr.then(null, zle);
      } catch (e) { zle(e); }
    });
  };
  Stroj.prototype.gitaraBezBanky = function (nazov, e) {
    var sada = this.sady[nazov];
    if (!sada || nazov === 'pocitana' || sada.stav === 'nahrana') return false;
    sada.stav = 'chyba'; sada.chyba = String((e && e.message) || e || 'chyba');
    return false;
  };
  // Prepnutie sady za behu: znejúce tóny sa nepreruší, ďalšie tóny gitary už zaznejú zo zvolenej sady (ak je načítaná, inak z počítanej).
  Stroj.prototype.nastavGitaru = function (nazov) {
    if (!this.sady[nazov]) return false;
    this.gitara = nazov;
    return true;
  };
  Stroj.prototype._sadaGitary = function () {
    var s = this.sady[this.gitara];
    return s && (s.stav === 'nahrana' || s.stav === 'pocitana') ? s : this.sady.pocitana;
  };

  Stroj.prototype._buf = function (nastroj, midi) {
    var vse = nastroj === 'gitara' ? this._sadaGitary().buf : this.buf[nastroj], b = vse[midi];
    if (b) return { buf: b, pomer: 1, kluc: midi };
    var naj = null, vzd = 99;                 // tón ešte nie je vyrobený: najbližší hotový, prehratý inou rýchlosťou
    for (var k in vse) { var d = Math.abs(k - midi); if (d < vzd) { vzd = d; naj = +k; } }
    if (naj == null || vzd > 7) return null;
    return { buf: vse[naj], pomer: Math.pow(2, (midi - naj) / 12), kluc: naj };
  };
  Stroj.prototype._pan = function (hodnota) {
    var c = this.ctx;
    if (c.createStereoPanner) { var p = c.createStereoPanner(); p.pan.value = medzi(hodnota, -1, 1); return p; }
    return c.createGain();
  };
  Stroj.prototype._ton = function (nastroj, midi, t, sila, pan, dozvuk, zdroj) {
    var b = this._buf(nastroj, midi); if (!b) return null;
    var c = this.ctx, s = c.createBufferSource(); s.buffer = b.buf; s.playbackRate.value = b.pomer;
    var sg = nastroj === 'gitara' ? this._sadaGitary() : null;                // sada gitary, z ktorej sa práve hrá
    var kz = nastroj === 'klavir' ? KLAVIR_Z * (this.bankaKlavir ? this.bankaZisk : 1) : GITARA_Z * sg.zisk;
    var g = c.createGain(); g.gain.value = sila * kz * this.zisky[nastroj];
    var p = this._pan(pan), d = c.createGain(); d.gain.value = dozvuk;
    var kl = nastroj === 'klavir';
    s.connect(g); g.connect(p); p.connect(kl ? this.klavirSuchy : this.tonyBus); p.connect(d); d.connect(kl ? this.klavirSend : this.dozvukVstup);
    s.onended = function () { try { p.disconnect(); d.disconnect(); g.disconnect(); } catch (e) {} };
    var lead = nastroj === 'klavir' && this.bankaKlavir ? (this.nabeh[midi] || 0) : (sg ? (sg.nabeh[b.kluc] || 0) / b.pomer : 0), tz = t - lead, off = 0, nyni = c.currentTime;
    if (tz < nyni) { off = Math.min(lead, nyni - tz); tz = nyni; }         // keď už je neskoro, preskočí sa len ticho pred nástupom
    s.start(Math.max(0, tz), off);
    if (this.dennik) this._zapis([Math.round(t * 1000) / 1000, nastroj.charAt(0), midi, Math.round(sila * 100) / 100, zdroj || '']);
    if (this.naTon) { try { this.naTon(nastroj, midi, t, zdroj || ''); } catch (e) {} }
    return { g: g, s: s, midi: midi };
  };
  Stroj.prototype._zapis = function (z) {                // denník tónov (len ak je zapnutý) má strop DENNIK_MAX záznamov, potom sa už nepridáva
    if (this.dennik && this.dennik.length < DENNIK_MAX) this.dennik.push(z);
  };
  Stroj.prototype._stlm = function (n, t, tau) {
    try { n.g.gain.setTargetAtTime(0, t, tau); n.s.stop(t + tau * 7); } catch (e) {}
  };
  Stroj.prototype._melTon = function (midi, t, sila, pan, dozvuk, zdroj) {
    var n = this._ton('klavir', midi, t, sila, pan, dozvuk, zdroj); if (!n) return;
    var z = this.zvoniace; z.push(n);
    while (z.length > 3) this._stlm(z.shift(), t + 0.05, 0.35);     // znejú najviac tri tóny melódie naraz
  };

  // plochy: hlasy sa pri zmene akordu prelínajú, spoločné tóny znejú ďalej
  Stroj.prototype._hlas = function (kluc, midi, t, sila, bas) {
    var c = this.ctx, g = c.createGain(), oscs = [], lad = bas ? [0] : [-6, 7], pany = bas ? [0] : [-0.9, 0.9];
    g.gain.setValueAtTime(0, t); g.gain.setTargetAtTime(sila, t, bas ? 0.9 : 0.65);
    for (var i = 0; i < lad.length; i++) {
      var o = c.createOscillator(); o.setPeriodicWave(bas ? this.vlnaBas : this.vlnaPlocha);
      o.frequency.value = hz(midi); o.detune.value = lad[i]; o._lad = lad[i];
      var p = this._pan(pany[i]); o.connect(p); p.connect(g); o.start(Math.max(0, t)); oscs.push(o);
    }
    g.connect(this.plochaFiltr);
    this.hlasy[kluc] = { g: g, oscs: oscs, sila: sila };
  };
  Stroj.prototype._pustHlas = function (kluc, t) {
    var h = this.hlasy[kluc]; if (!h) return; delete this.hlasy[kluc];
    h.g.gain.setTargetAtTime(0, t, 0.85);
    for (var i = 0; i < h.oscs.length; i++) h.oscs[i].stop(t + 6.5);
    var g = h.g; h.oscs[0].onended = function () { try { g.disconnect(); } catch (e) {} };
  };

  Stroj.prototype._stabilny = function (idx, maxVzd) {      // najbližší stupeň, ktorý je tónom akordu
    var st = STUPNICE[this.akord.stup], tony = this.akord.tony;
    for (var d = 0; d <= maxVzd; d++) {
      for (var z = -1; z <= 1; z += 2) {
        var j = idx + z * d;
        if (j >= 0 && j < N && tony.indexOf(st[j] % 12) >= 0) return j;
        if (d === 0) break;
      }
    }
    return idx;
  };
  Stroj.prototype._naplanuj = function (sCiel, p, s, t) {
    if (sCiel <= s) { this._zPlanu(p, s, t); return; }
    (this.plan[sCiel] = this.plan[sCiel] || []).push(p);
  };
  Stroj.prototype._zPlanu = function (p, s, t) {
    if (p.oz != null && p.oz !== this.ozvenaId) return;       // ozvenu zrušil návštevník tým, že začal hrať
    var midi = p.midi;
    if (p.gpoz != null) { var g = this.akord.gitara; midi = g[Math.min(g.length - 1, p.gpoz)]; }
    if (p.idx != null) {
      var ix = p.stabil ? this._stabilny(p.idx, 2) : p.idx;
      midi = STUPNICE[this.akord.stup][ix];
      if (p.n === 'gitara') { midi -= 12; if (midi < 47) midi += 12; }      // ozvena o oktávu nižšie, hlboké tóny ostávajú
      if (p.nastavIdx) this.idx = ix;
    }
    if (p.zdroj && this.pocet[p.zdroj] != null) this.pocet[p.zdroj]++;
    if (p.mel) this._melTon(midi, t, p.sila, p.pan, p.dozvuk, p.zdroj);
    else this._ton(p.n, midi, t, p.sila, p.pan, p.dozvuk, p.zdroj);
  };

  Stroj.prototype._spracujVstupy = function (doCasu) {
    var q = this.vstupy, i = 0, e;
    while (i < q.length && q[i].t <= doCasu) {
      e = q[i++];
      if (e.k === 'p') {
        this.draha += e.d; this.okno += e.d; this.dx += e.x - this.x; this.dy += e.y - this.y; this.x = e.x; this.y = e.y;
        this.E = Math.min(1, this.E + 0.9 * e.d);
      } else if (e.k === 'r') {
        this.rol += e.d; this.okno += Math.abs(e.d) * 0.5; this.E = Math.min(1, this.E + 0.45 * Math.abs(e.d));
      } else if (e.k === 'n') {
        this.cakaNavigacia = true;
      } else if (e.k === 'k' || e.k === 'z' || e.k === 'h' || e.k === 'o') {
        this._pridajAkcent(e);
      }
    }
    if (i) q.splice(0, i);
  };

  Stroj.prototype._novyAkord = function (s, t) {
    var por = (s / 32) | 0, vC = por % 4, i, k;
    if (vC === 0) {
      var tr = this.Evyhl < 0.18 ? 0 : (this.Evyhl < 0.5 ? 1 : 2), m = CYKLY[tr];
      this.cyklus = m[Math.floor(this.rnd() * m.length)];
    }
    var nazov = this.cyklus[vC], a = AKORDY[nazov];
    this.akordNazov = nazov; this.akord = a;
    var chc = {};
    for (i = 0; i < a.plocha.length; i++) chc['p' + a.plocha[i]] = [a.plocha[i], HLAS_PLOCHA * (i === 3 ? 0.8 : 1), false];
    chc['b' + a.bas] = [a.bas, HLAS_BAS, true];
    for (k in this.hlasy) if (!chc[k]) this._pustHlas(k, t);
    for (k in chc) if (!this.hlasy[k]) this._hlas(k, chc[k][0], t, chc[k][1], chc[k][2]);
    var st = STUPNICE[a.stup], z = this.zvoniace;                   // tóny melódie, ktoré do nového akordu nepatria, stíchnu
    for (i = z.length - 1; i >= 0; i--) if (st.indexOf(z[i].midi) < 0) { this._stlm(z[i], t, 0.3); z.splice(i, 1); }
    if (s > 0 && this.Evyhl > 0.16) this._ton('klavir', a.bas < 45 ? a.bas + 12 : a.bas, t + 0.004, 0.30, -0.12, 0.22, 'bas');   // bas len pri činnom návštevníkovi
  };

  Stroj.prototype._priroda = function (s, t) {
    if (s % 16 === 0) {
      this.vietorZ.gain.setTargetAtTime(VIETOR * (0.45 + 0.9 * this.rnd()) * this.zisky.vietor, t, 2.2);
      this.vietorF.frequency.setTargetAtTime(300 + 380 * this.rnd(), t, 2.5);
    }
    if (t >= this.dalsiVtak) {
      this.dalsiVtak = t + 6 + 13 * this.rnd() * (0.7 + 1.3 * this.Evyhl);   // v pokoji sa vtáky ozývajú častejšie
      if (!this.jePriroda) return;
      var c = this.ctx, src = c.createBufferSource(), g = c.createGain(), p = this._pan((this.rnd() - 0.5) * 1.6);
      src.buffer = this.vtaky[Math.floor(this.rnd() * this.vtaky.length)]; src.playbackRate.value = 0.9 + 0.22 * this.rnd();
      g.gain.value = VTAK * (0.5 + 0.6 * this.rnd()) * this.zisky.vtaky;
      src.connect(g); g.connect(p); p.connect(this.vtakFiltr);
      src.onended = function () { try { p.disconnect(); g.disconnect(); } catch (e) {} };
      src.start(Math.max(0, t + this.rnd() * 0.2));
      if (this.dennik) this._zapis([Math.round(t * 1000) / 1000, 'v', 0, 0, 'vtak']);
    }
  };

  // Within 55 ms the same instrument blends attacks into a single accent.
  // Normal typing keeps its timing. Bursts contribute pitch and articulation
  // without leaving a queue of notes after the user's hands have stopped.
  var OKNO_AKCENTU = .055;
  Stroj.prototype._pridajAkcent = function (e) {
    var k = e.k, a = this.akcenty[k];
    if (a && e.t - a.t >= OKNO_AKCENTU) this._zahrajAkcent(k);
    a = this.akcenty[k];
    if (!a) a = this.akcenty[k] = {t:e.t, pocet:0, farba:0, x:0, y:0};
    a.pocet++;
    a.farba = (a.farba + (e.farba || 0)) % 997;
    a.x += Number.isFinite(e.x) ? e.x : .5;
    a.y += Number.isFinite(e.y) ? e.y : .5;
    this.E = Math.min(1, this.E + (k === 'k' ? .12 : .035));
  };
  Stroj.prototype._zahrajAkcent = function (k) {
    var a = this.akcenty[k], pred = this.poslednyUkon[k];
    delete this.akcenty[k];
    if (!this.offline && this.ctx.currentTime - a.t > .45) return; // After suspension, never replay a burst of old attacks.
    this.poslednyUkon[k] = a.t;
    var tempo = pred == null ? 0 : medzi(1 - (a.t - pred) / .55, 0, 1);
    var t = Math.max(a.t + OKNO_AKCENTU, this.ctx.currentTime);
    var pan = (a.x / a.pocet - .5) * .85;
    var zhluk = Math.min(1, (a.pocet - 1) / 4);
    var sila = (1 - .18 * tempo) * (1 + .12 * zhluk);
    if (k === 'z') {
      var idx = 2 + (a.farba % 8) + Math.round(2 * tempo);
      this._zPlanu({n:'klavir', mel:true, idx:idx, sila:(.29 + .012 * (a.farba % 5)) * sila,
        pan:((a.farba % 11) - 5) * .045, dozvuk:.27 - .13 * tempo, zdroj:'klaves'}, this.s, t);
    } else {
      var g = this.akord.gitara;
      var poz = k === 'k' ? Math.round((1 - a.y / a.pocet) * (g.length - 3)) : 1;
      poz = (poz + a.farba % 3 + Math.round(tempo)) % g.length;
      var zdroj = k === 'k' ? 'klik' : k === 'h' ? 'prvok' : 'ponuka';
      this._zPlanu({n:'gitara', gpoz:poz, sila:(k === 'h' ? .20 : .39) * sila,
        pan:pan, dozvuk:.23 - .09 * tempo, zdroj:zdroj}, this.s, t);
      if (k === 'k' && tempo < .32) {
        this._zPlanu({n:'gitara', gpoz:(poz+1) % g.length, sila:.24, pan:pan, dozvuk:.25,
          zdroj:'rozklad'}, this.s, t + S16 / 2);
      }
    }
    this.poslHlas = this.s;
  };
  Stroj.prototype._dokoncAkcenty = function (t) {
    for (var k in this.akcenty) {
      if (t - this.akcenty[k].t >= OKNO_AKCENTU) this._zahrajAkcent(k);
    }
  };

  // pohyb a skrolovanie: melódia klavíra
  Stroj.prototype._melodia = function (s, t) {
    var od = s - this.poslMel, rychlo = this.rychlost > 0.45, zdroj = null;
    if (Math.abs(this.rol) >= 0.012) zdroj = 'rol'; else if (this.draha >= 0.007) zdroj = 'pohyb';
    if (!zdroj) return false;
    if (od < 16) {                                  // uprostred frázy: pomalý pohyb hrá na doby, rýchly aj na osminy
      if (od < (rychlo ? 1 : 2)) return false;
      if (!rychlo && s % 2 !== 0) return false;
      if (this.rad >= 6 && od === 2) { this.rad = 0; return false; }      // nádych po šiestich osminách za sebou
    }
    var krok;
    if (zdroj === 'rol') krok = (this.rol > 0 ? -1 : 1) * (Math.abs(this.rol) > 0.4 ? 2 : 1);
    else {
      var ciel = Math.round((1 - this.y) * (N - 1));                       // vyššie na obrazovke = vyšší tón
      krok = medzi(ciel - this.idx, -2, 2);                                // melódia ide po krokoch, neskáče
      if (krok === 0) { this.opak++; if (this.opak % 2 === 0) krok = this.dx >= 0 ? 1 : -1; } else this.opak = 0;
    }
    var idx = this.idx + krok;
    if (idx < 0) idx = -idx; if (idx > N - 1) idx = 2 * (N - 1) - idx;
    if (s % 8 === 0) idx = this._stabilny(idx, 1);                         // na ťažkej dobe sa melódia oprie o tón akordu
    this.idx = idx; this.ozvenaId++;                                       // návštevník má prednosť pred ozvenou
    var sila = 0.30 + 0.16 * Math.min(1, this.rychlost / 0.9) + (s % 8 === 0 ? 0.04 : 0) + (this.rnd() - 0.5) * 0.04;
    var pan = medzi((this.x - 0.5) * 1.1, -0.6, 0.6);
    this._melTon(STUPNICE[this.akord.stup][idx], t + (this.rnd() - 0.5) * 0.008, sila, pan, 0.34, zdroj);
    this.pocet[zdroj]++;
    this.fraza.push({ s: s, idx: idx, sila: sila, pan: pan });
    if (this.fraza.length > 12) this.fraza.shift();
    this.rad = od <= 2 ? this.rad + 1 : 0;
    this.poslMel = s; this.poslHlas = s; this.draha = 0; this.rol = 0; this.dx = 0; this.dy = 0;
    return true;
  };

  // koniec frázy návštevníka: hudba ju doriesi do tónu akordu a o chvíľu ju potichu zopakuje na gitare
  Stroj.prototype._koniecFrazy = function (s, t) {
    var f = this.fraza; if (!f.length) return;
    if (s - this.poslMel < 6 || s % 4 !== 0) return;
    this.fraza = []; this.draha = 0; this.rol = 0;
    var posl = f[f.length - 1], st = this._stabilny(posl.idx, 2), i;
    if (st !== posl.idx) {
      this.idx = st; this._melTon(STUPNICE[this.akord.stup][st], t, 0.26, posl.pan * 0.6, 0.38, 'doriesenie'); this.poslHlas = s;
    }
    if (f.length < 3) return;
    if (f.length > 8) f = f.slice(f.length - 8);
    var zac = f[0].s, mot = [];
    for (i = 0; i < f.length; i++) { var o = f[i].s - zac; if (o >= 32) break; mot.push({ o: o, idx: f[i].idx, sila: f[i].sila }); }
    if (mot.length < 3) return;
    this.motiv = mot;
    var sE = Math.ceil((s + 4) / 16) * 16, id = this.ozvenaId;
    for (i = 0; i < mot.length; i++) {
      this._naplanuj(sE + mot[i].o, { n: 'gitara', idx: mot[i].idx, stabil: i === mot.length - 1, sila: 0.30 * (0.8 + mot[i].sila), pan: -posl.pan * 0.7, dozvuk: 0.42, oz: id, zdroj: 'ozvena' }, s, t);
    }
    this.ozvenaDo = sE + mot[mot.length - 1].o;
  };

  // pokoj: riedke dlhé tóny klavíra, občas spomienka na melódiu návštevníka
  Stroj.prototype._pokoj = function (s, t) {
    if (s % 16 !== 0 || s < 16) return;
    if (s - this.poslMel < 24 || s <= this.ozvenaDo + 8 || s - this.poslHlas < 12) return;
    var por = (s / 32) | 0, i, m = this.motiv;
    if (m && m.length >= 3 && s % 32 === 0 && por % 3 === 2) {
      var kolko = Math.min(4, m.length);
      for (i = 0; i < kolko; i++) {
        this._naplanuj(s + m[i].o, { n: 'klavir', mel: true, idx: m[i].idx, stabil: i === 0 || i === kolko - 1, nastavIdx: true, sila: 0.27, pan: (this.rnd() - 0.5) * 0.3, dozvuk: 0.4, zdroj: 'spomienka' }, s, t);
      }
      this.poslHlas = s + m[kolko - 1].o; return;
    }
    var p = s === 16 ? 1 : (s % 32 === 0 ? 0.8 : 0.45);
    if (this.rnd() > p) return;
    var ix = this._stabilny(medzi(this.idx + Math.round((this.rnd() - 0.5) * 4), 2, 10), 2);
    this.idx = ix; this.pocet.pokoj++;
    this._melTon(STUPNICE[this.akord.stup][ix], t + 0.006, 0.28 + this.rnd() * 0.05, (this.rnd() - 0.5) * 0.4, 0.42, 'pokoj'); this.poslHlas = s;
    if (this.rnd() < 0.35) {
      this._naplanuj(s + 8, { n: 'klavir', mel: true, idx: medzi(ix + (this.rnd() < 0.5 ? 1 : -1), 0, N - 1), nastavIdx: true, sila: 0.25, pan: 0, dozvuk: 0.42, zdroj: 'pokoj' }, s, t);
      this.poslHlas = s + 8;
    }
  };

  Stroj.prototype._krok = function (s, t) {
    this._spracujVstupy(t - PREDSTIH);
    this.E *= UBYTOK; this.Evyhl += (this.E - this.Evyhl) * 0.06;
    if (s % 32 === 0 || this.potrebujeAkord) { this.potrebujeAkord = false; this._novyAkord(s, t); }
    if (s % 4 === 0) {                                             // činnosť plochy rozjasňuje
      var fp = 560 + 520 * this.Evyhl;
      this.plochaFiltr.frequency.setTargetAtTime(fp, t, 1.2); this.plochaFiltr2.frequency.setTargetAtTime(fp * 1.5, t, 1.2);
    }
    if (s % 16 === 8) {                                            // plochy žijú: ladenie a sila hlasov sa pomaly menia
      for (var kh in this.hlasy) {
        var h = this.hlasy[kh];
        h.g.gain.setTargetAtTime(h.sila * (0.72 + 0.56 * this.rnd()), t, 2.4);
        for (var io = 0; io < h.oscs.length; io++) h.oscs[io].detune.setTargetAtTime(h.oscs[io]._lad + (this.rnd() - 0.5) * 9, t, 1.6);
      }
    }
    this._priroda(s, t);
    this._dokoncAkcenty(t);
    if (this.cakaNavigacia) {
      this.cakaNavigacia = false;
      this._naplanuj(s, {n:'gitara', gpoz:1, sila:.38, pan:-.15, dozvuk:.3, zdroj:'navigacia'}, s, t);
      this._naplanuj(s+2, {n:'gitara', gpoz:3, sila:.30, pan:.15, dozvuk:.3, zdroj:'navigacia'}, s, t);
    }
    var p = this.plan[s];
    if (p) { delete this.plan[s]; for (var i = 0; i < p.length; i++) this._zPlanu(p[i], s, t); }
    if (s % 2 === 0) {
      this.rychlost = 0.5 * this.rychlost + 0.5 * (this.okno / (2 * S16)); this.okno = 0;
    }
    if (!this._melodia(s, t)) { this._koniecFrazy(s, t); this._pokoj(s, t); }
  };
  // Veľký sklz času (dlhé uspatie, prerušenie, zaseknutá karta): zmeškané kroky sa nedobiehajú po jednom (stovky tisíc priechodov a tisíce zmien akordu
  // s tvorbou uzlov). Skočí sa priamo na aktuálny krok zarovnaný na hranicu akordu (násobok 32), starý plán a kliky sa zahodia a postaví sa len aktuálny akord.
  Stroj.prototype._preskoc = function (cas) {
    var s = Math.floor((cas - this.t0) / S16), n;
    s -= s % 32;
    if (!(s > this.s)) return;
    n = s - this.s;
    this._spracujVstupy(this.t0 + s * S16);
    this.plan = {}; this.akcenty = Object.create(null); this.draha = 0; this.rol = 0; this.dx = 0; this.dy = 0; this.okno = 0;
    this.E *= Math.pow(UBYTOK, n); this.Evyhl *= Math.pow(0.94, n);        // činnosť návštevníka za ten čas vyprchala
    this.s = s; this.potrebujeAkord = true;
  };
  Stroj.prototype.posun = function (cas, skrytaKarta) {
    if (!Number.isFinite(cas) || cas > 1e9) return;                  // čas kontextu je konečný a rozumný (inak by cyklus nikdy neskončil)
    if (!this.offline && cas - (this.t0 + this.s * S16) > SKLZ_MAX) this._preskoc(cas);
    while (this.t0 + this.s * S16 < cas + (skrytaKarta ? 1.25 : PREDSTIH)) {
      var s = this.s, tS = this.t0 + s * S16;
      if (!this.offline && tS < cas - 0.3) {          // zmeškané kroky (uspatá karta) sa nedobiehajú zvukom
        this._spracujVstupy(tS); if (s % 32 === 0 || this.potrebujeAkord) { this.potrebujeAkord = false; this._novyAkord(s, cas); } delete this.plan[s];
        this.draha = 0; this.rol = 0; this.akcenty = Object.create(null);
      } else this._krok(s, tS);
      this.s++;
    }
  };
  // Vstupy návštevníka: neplatné hodnoty (NaN, Infinity, nečíslo) sa ignorujú, poloha sa ohraničí na 0 až 1, vzdialenosť na 0 až 1, skrolovanie na ±10 výšok okna.
  // Front vstupov je ohraničená (VSTUPOV_MAX): ak by sa nespracúvala, zahodí sa staršia polovica.
  Stroj.prototype._vstup = function (e) {
    var q = this.vstupy;
    if (q.length >= VSTUPOV_MAX) q.splice(0, q.length >> 1);
    q.push(e);
  };
  Stroj.prototype.pohyb = function (x, y, d, t) {
    if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(d) || !Number.isFinite(t)) return;
    this._vstup({ t: t, k: 'p', x: medzi(x, 0, 1), y: medzi(y, 0, 1), d: medzi(d, 0, 1) });
  };
  Stroj.prototype.klik = function (x, y, t) {
    if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(t)) return;
    this._vstup({ t: t, k: 'k', x: medzi(x, 0, 1), y: medzi(y, 0, 1) });
  };
  Stroj.prototype.rolovanie = function (d, t) {
    if (!Number.isFinite(d) || !Number.isFinite(t)) return;
    this._vstup({ t: t, k: 'r', d: medzi(d, -10, 10) });
  };
  Stroj.prototype.klaves = function (t) {
    if (!Number.isFinite(t)) return;
    this._vstup({ t: t, k: 'z' });
  };
  Stroj.prototype.nastavPrirodu = function (b) {
    this.jePriroda = !!b; this.prirodaBus.gain.setTargetAtTime(b ? HLAVNY : 0, this.ctx.currentTime, 0.4);
  };
  Stroj.prototype.rezim = function () {
    if (this.s - this.poslMel < 12) return 'navstevnik';
    if (this.s <= this.ozvenaDo + 2 && this.ozvenaDo > this.poslMel) return 'ozvena';
    return 'pokoj';
  };

  // ---------------------------------------------------------------- hlasitosť
  // Mapovanie posuvníka hlasitosti (0..1) na zosilnenie výstupu je v dB, nie lineárne (ucho vníma hlasitosť logaritmicky).
  // Zmerané na ukážkovom scenári „počítač“ (render.mjs --scenar=pocitac, 150 s, počítaná gitara): pri zosilnení 1 je integrovaná hlasitosť -22,1 LUFS.
  // Pri 100 % je výstup -20 LUFS (HL_100), každé percento nižšie ubudne 0,3 dB (celý posuvník 30 dB), takže poloha 40 % je o 6 dB tichšia ako 60 %.
  // Pod 3 % sa výstup lineárne stráca do ticha (bez skoku), 0 = ticho.
  var HL_100 = 1.2735, HL_ROZSAH_DB = 30, HL_TICHO = 0.03;
  function hlasitostNaZisk(h) {
    h = medzi(+h || 0, 0, 1);
    if (h <= 0) return 0;
    return HL_100 * Math.pow(10, -(1 - h) * HL_ROZSAH_DB / 20) * Math.min(1, h / HL_TICHO);
  }

  // ---------------------------------------------------------------- ovládanie na stránke
  function vytvor(v) {
    v = v || {};
    var AC = G.AudioContext || G.webkitAudioContext, ctx = null, stroj = null, casovac = null, hra = false;
    var hlas = v.hlasitost == null ? 0.4 : v.hlasitost, priroda = v.priroda !== false, posluchaci = [], pripojene = false, farba = v.farba == null ? 0.15 : v.farba;
    var px = null, py = null, bankaBajty = null, semienkoHry = null;
    var pozicieRolovania = new WeakMap(), poslednyPrechod = -Infinity;
    var chce = false, poradie = 0, znicene = false;   // chce: návštevník hudbu chce (od start() po stop()), aj keď kontext práve nehrá (iOS ho môže prerušiť); poradie: číslo posledného resume(); znicene: po znic()
    var gitara = GITARY.indexOf(v.gitara) >= 0 ? v.gitara : 'pocitana', gitaraBajty = {};     // zvolená sada gitary; bajty bánk gitary (načítajú sa až pri prvom použití)
    var krivka = hlasitostNaZisk;                // posuvník hlasitosti 0..1 → zosilnenie výstupu (v dB, pozri nižšie)
    function bajtyBanky(b) {                     // bajty banky: odovzdané (bajty: Promise alebo ArrayBuffer), z vloženého textu base64 alebo zo súboru
      return new Promise(function (ok, zle) {
        try {
          if (b.bajty) {
            Promise.resolve(b.bajty).then(ok, zle);
          } else if (b.b64) {
            var s = atob(b.b64), u = new Uint8Array(s.length);
            for (var i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
            ok(u.buffer);
          } else if (b.url && G.fetch) {
            G.fetch(b.url).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.arrayBuffer(); }).then(ok, zle);
          } else zle(new Error('banka nemá zdroj'));
        } catch (e) { zle(e); }
      });
    }
    function bankaZ() {                          // bajty banky klavíra; ak sa nedajú získať, klavír sa počíta
      if (!v.banka) return null;
      if (!bankaBajty) bankaBajty = bajtyBanky(v.banka);
      return bankaBajty;
    }
    if (v.banka) { try { bankaZ().then(null, function () {}); } catch (e) {} }
    // Nahratá gitara sa načíta až keď ju niekto zvolí (nie pri otvorení stránky). Ak banka chýba alebo sa nedá prečítať, gitara ostane počítaná.
    function zacniGitaru(n) {
      if (!stroj || znicene || n === 'pocitana') return;
      var sada = stroj.sady[n], b = v.gitaraBanky && v.gitaraBanky[n], st = stroj;
      if (!sada || !b || sada.stav !== 'ziadna') return;
      sada.stav = 'nacitava';
      var pr;
      try {
        if (!gitaraBajty[n]) gitaraBajty[n] = bajtyBanky(b);
        pr = gitaraBajty[n];
      } catch (e) { st.gitaraBezBanky(n, e); oznam(); return; }
      pr.then(function (ab) { return st.nacitajGitaru(n, ab.slice(0), b.meta); }, function (e) { st.gitaraBezBanky(n, e); }).then(oznam, oznam);
    }
    function stavGitary() {                      // stav banky zvolenej gitary: 'nahrana' | 'nacitava' | 'chyba' | 'ziadna' (počítaná alebo bez banky)
      var sada = stroj && gitara !== 'pocitana' ? stroj.sady[gitara] : null;
      return stroj ? (sada ? sada.stav : 'ziadna') : null;
    }
    function stav() {
      return { hra: hra, akord: stroj ? stroj.akordNazov : null, cinnost: stroj ? stroj.Evyhl : 0, rezim: stroj && hra ? stroj.rezim() : 'ticho',
        pripravene: stroj ? (!stroj.vyroba.length && !stroj.cakaBanku) : false, banka: stroj ? (stroj.bankaKlavir ? 'nahrana' : (stroj.cakaBanku ? 'nacitava' : (stroj.bankaChyba ? 'chyba' : 'ziadna'))) : null,
        gitara: gitara, gitaraBanka: stavGitary(), pocet: stroj ? stroj.pocet : null,
        krok: stroj ? stroj.s : 0, semienko: semienkoHry, kontext: ctx ? ctx.state : null };      // krok a semienko slúžia na nadviazanie po obnove stránky (pozri start)
    }
    function oznam() { var p = posluchaci.slice(); for (var i = 0; i < p.length; i++) { try { p[i](stav()); } catch (e) {} } }      // kópia: poslucháč sa smie počas oznámenia odhlásiť
    function tik() { if (!stroj || !hra) return; stroj.pripravKrok(5); if (stroj.cakaBanku) return; stroj._spracujVstupy(ctx.currentTime); stroj._dokoncAkcenty(ctx.currentTime); stroj.posun(ctx.currentTime, document.hidden); }
    function cas() { return ctx ? ctx.currentTime : 0; }
    // Obnoví kontext (resume) a sleduje výsledok; rozhoduje len posledné volanie. Zamietnutie alebo zatvorený kontext = nehrá (hra = false, chce = false).
    // Prerušený kontext (iOS: hovor, Siri) = nehrá, ale návštevník hudbu stále chce, takže sa pri návrate na kartu (visibilitychange) skúsi obnoviť znova.
    // Úspech = hrá. Po každom výsledku sa oznámi zmena. Promise nemusí byť (staršie prehliadače): vtedy rozhodne stav kontextu.
    function obnov() {
      var c = ctx, moje = ++poradie, pr = null;
      try { pr = c.resume(); } catch (e) { pr = null; }
      function hotovo(ok) {
        if (znicene || c !== ctx || moje !== poradie) return;
        var st = c.state;
        if (!ok || st === 'closed') { hra = false; chce = false; }
        else if (st === 'interrupted') hra = false;
        else if (chce) hra = true;
        oznam();
      }
      if (pr && typeof pr.then === 'function') pr.then(function () { hotovo(true); }, function () { hotovo(false); });
      else hotovo(true);
    }
    // start(o): prvé volanie vytvorí AudioContext (volať ho priamo v obsluhe úkonu návštevníka, kvôli iOS Safari; ak ho stránka vytvorila v úkone sama,
    // odovzdá sa ako v.kontext) a hneď zavolá resume(). o = { krokStart, semienko } platí len pri prvom štarte: skladba nadviaže na danom kroku
    // s daným semienkom (nábeh výstupu je vtedy 1,2 s namiesto 1,5 s).
    // Výsledok resume() sa sleduje (pozri obnov): hra sa nastaví na true hneď (kvôli prvému úkonu), pri zamietnutí, zatvorenom alebo prerušenom kontexte sa vráti
    // a pošle sa oznámenie (naZmenu). Zatvorený kontext sa nedá obnoviť: start() vráti false.
    function start(o) {
      if (!AC || znicene) return false;
      o = o || {};
      var nabeh = 0.5;
      if (!ctx) {
        var c0;
        if (v.kontext) c0 = v.kontext;
        else { try { c0 = new AC({ latencyHint: 'interactive' }); } catch (e) { c0 = new AC(); } }
        if (c0.state === 'closed') { hra = false; oznam(); return false; }
        ctx = c0;
        var bz = bankaZ(), st, kS = platnyKrok(o.krokStart != null ? o.krokStart : v.krokStart);
        semienkoHry = platneSemienko(o.semienko) ? o.semienko : (platneSemienko(v.semienko) ? v.semienko : ((Date.now() & 0x7fffffff) || 1));
        if (kS > 0) nabeh = 0.4;
        stroj = st = new Stroj(ctx, { semienko: semienkoHry, priroda: priroda, hlasitost: 0, naTon: v.naTon, motiv: v.motiv, cakaBanku: !!bz, farba: farba, gitara: gitara, krokStart: kS });
        if (bz) bz.then(function (ab) { return znicene ? false : st.nacitajBanku(ab.slice(0), v.banka.meta); }, function (e) { st.bezBanky(e); }).then(oznam, oznam);
        zacniGitaru(gitara);
      } else if (ctx.state === 'closed') { hra = false; chce = false; oznam(); return false; }
      hra = true; chce = true; px = py = null;
      obnov();
      var t = ctx.currentTime;
      stroj.vystup.gain.cancelScheduledValues(t); stroj.vystup.gain.setTargetAtTime(krivka(hlas), t, nabeh);
      if (!casovac) casovac = setInterval(tik, 40);
      tik(); oznam(); return true;
    }
    function stop() {
      chce = false;
      if (!ctx || !hra) return;
      hra = false; stroj.akcenty = Object.create(null); stroj.vstupy.length = 0; var t = ctx.currentTime;
      stroj.vystup.gain.cancelScheduledValues(t); stroj.vystup.gain.setTargetAtTime(0, t, 0.12);
      setTimeout(function () { if (!hra && ctx && !znicene) { try { nechaj(ctx.suspend()); } catch (e) {} } }, 700);
      oznam();
    }
    // Poloha udalosti 0..1 v okne alebo v prvku [data-ziva-plocha]; neplatná hodnota (NaN, nulový rozmer prvku, nekonečno) = null, udalosť sa ignoruje.
    function poloha(e) {
      if (!Number.isFinite(e.clientX) || !Number.isFinite(e.clientY)) return null;
      var w = G.innerWidth || 1, h = G.innerHeight || 1, x = e.clientX / w, y = e.clientY / h;
      var pl = e.target && e.target.closest ? e.target.closest('[data-ziva-plocha]') : null;
      if (pl) { var r = pl.getBoundingClientRect(); x = (e.clientX - r.left) / r.width; y = (e.clientY - r.top) / r.height; }
      return Number.isFinite(x) && Number.isFinite(y) ? { x: medzi(x, 0, 1), y: medzi(y, 0, 1), w: w, h: h } : null;
    }
    function naPohyb(e) {
      if (!stroj || !hra) { px = py = null; return; }
      var p = poloha(e);
      if (!p) return;
      if (px != null) {
        var d = Math.sqrt((e.clientX - px) * (e.clientX - px) + (e.clientY - py) * (e.clientY - py)) / Math.sqrt(p.w * p.w + p.h * p.h);
        if (d > 0) stroj.pohyb(p.x, p.y, Math.min(d, .5), cas());
      }
      px = e.clientX; py = e.clientY;
    }
    var cielPrvku = 'a[href],button,summary,select,[role="button"],[role="tab"],[role="menuitem"],[aria-expanded]';
    var tichePrvky = 'redimo-hudba,audio,[data-ziva-ticho],:disabled,[aria-disabled="true"]';
    // Only a musical bucket reaches the score. No typed strings are retained.
    function farbaZnaku(text) {
      var h = 0;
      for (var znak of text) h = (h * 31 + znak.codePointAt(0)) % 997;
      return h;
    }
    function farbaPrvku(el) {
      if (!el) return 0;
      var ix = 0, pred = el;
      while (ix < 12 && (pred = pred.previousElementSibling)) ix++;
      return farbaZnaku(el.localName + (el.getAttribute('role') || '')) + ix;
    }
    function naPrvok(e) {
      if (!stroj || !hra || e.pointerType === 'touch' || e.buttons) return;
      var prvok = e.target.closest && e.target.closest(cielPrvku);
      if (!prvok || prvok.closest(tichePrvky) || (e.relatedTarget instanceof Node && prvok.contains(e.relatedTarget))) return;
      var t = cas();
      stroj._vstup({t:t,k:'h',farba:farbaPrvku(prvok)});
    }
    function naPonuku(e) {
      if (!stroj || !hra || !e.target.matches || e.target.closest(tichePrvky)) return;
      if (e.type === 'toggle' && !e.target.matches('details')) return;
      if (e.type === 'change' && !e.target.matches('select')) return;
      if (e.type === 'click' && !e.target.closest('[aria-expanded]')) {
        // Keyboard/assistive activation has no pointerdown.
        if (e.detail === 0 && e.target.closest(cielPrvku) && !e.target.closest('summary,select'))
          stroj._vstup({t:cas(),k:'k',farba:farbaPrvku(e.target.closest(cielPrvku))});
        return;
      }
      var t = cas();
      stroj._vstup({t:t,k:'o',farba:farbaPrvku(e.target.closest(cielPrvku)) + (e.target.selectedIndex || 0) + (e.target.open ? 2 : 0)});
    }
    function naDole(e) {
      if (!stroj || !hra) return;
      if (e.target.closest && (e.target.closest(tichePrvky) || e.target.closest('summary,select,[aria-expanded]'))) return;
      var p = poloha(e);
      if (!p) return;
      px = e.clientX; py = e.clientY;
      stroj._vstup({k:'k', t:cas(), x:p.x, y:p.y, farba:farbaPrvku(e.target.closest && e.target.closest(cielPrvku))});
    }
    function naRol(e) {
      var element = e.target === document || e.target === G ? document.scrollingElement : e.target;
      if (!element || !Number.isFinite(element.scrollTop)) return;
      var y = element.scrollTop, x = element.scrollLeft || 0, posledne = pozicieRolovania.get(element);
      pozicieRolovania.set(element, {x:x, y:y});
      if (stroj && hra) {
        var dy = (y - (posledne ? posledne.y : 0)) / Math.max(1, element.clientHeight);
        var dx = (x - (posledne ? posledne.x : 0)) / Math.max(1, element.clientWidth);
        var d = Math.abs(dy) >= Math.abs(dx) ? dy : dx;
        if (d) stroj.rolovanie(medzi(d, -1, 1), cas());
      }
    }
    function naKoliesko(e) {
      if (!stroj || !hra || e.ctrlKey || !Number.isFinite(e.deltaY)) return;
      // When a scroll container can move, its actual scroll event supplies the note.
      for (var el=e.target; el && el.nodeType===1; el=el.parentElement) {
        if (el.scrollHeight>el.clientHeight+2 && (el===document.scrollingElement ||
            /^(auto|scroll|overlay)$/.test(G.getComputedStyle(el).overflowY))) return;
      }
      var vyska = Math.max(1, G.innerHeight);
      var d = e.deltaY * (e.deltaMode===1 ? 16 : e.deltaMode===2 ? vyska : 1) / vyska;
      if (d) stroj.rolovanie(medzi(d, -.5, .5), cas());
    }
    var editory = 'input,textarea,[contenteditable]:not([contenteditable="false"])';
    var sukromne = 'input[type=password],[autocomplete*="one-time-code"],[autocomplete*="cc-"],[data-ziva-sukromne]';
    function klavesovyAkcent(e, znak) {
      if (!stroj || !hra || e.target.closest && e.target.closest(tichePrvky)) return;
      var farba = e.target.closest && e.target.closest(sukromne) ? 4 : farbaZnaku(znak);
      stroj._vstup({t:cas(), k:'z', farba:farba});
    }
    var poslednyPrikaz = null;
    function naKlaves(e) {
      if (!stroj || !hra || e.isComposing || e.key === 'Process' || e.key === 'Dead') return;
      var editor = e.target.matches && (e.target.matches(editory) || e.target.isContentEditable);
      // Editable characters arrive through input, including virtual keyboards.
      if (editor && e.key.length === 1 && ((!e.metaKey && !e.ctrlKey) || e.getModifierState('AltGraph'))) return;
      if (editor && ['Backspace','Delete','Enter'].includes(e.key)) {
        poslednyPrikaz = {el:e.target, t:e.timeStamp, key:e.key};
      }
      klavesovyAkcent(e, e.key);
    }
    function naVstup(e) {
      if (!stroj || !hra || e.isComposing) return;
      if (e.inputType === 'insertCompositionText' || e.inputType === 'insertFromComposition') return;
      if (!e.inputType && e.target.type === 'range') {
        klavesovyAkcent(e, 'range');
        return;
      }
      if (!e.inputType) return;
      var prikaz = /^delete.*Backward$/i.test(e.inputType) ? 'Backspace' :
        /^delete.*Forward$/i.test(e.inputType) ? 'Delete' :
        ['insertLineBreak','insertParagraph'].includes(e.inputType) ? 'Enter' : null;
      var pred = poslednyPrikaz;
      poslednyPrikaz = null;
      if (prikaz && pred && pred.el === e.target && pred.key === prikaz && Math.abs(e.timeStamp - pred.t) < 70) return;
      if (e.target.closest && e.target.closest(sukromne)) { klavesovyAkcent(e, ''); return; }
      if (prikaz) { klavesovyAkcent(e, prikaz); return; }
      var znak = e.inputType === 'insertText' && e.data && e.data.length <= 8 ? e.data : e.inputType;
      klavesovyAkcent(e, znak);
    }
    function naKompoziciu(e) {
      if (e.data) klavesovyAkcent(e, e.data.length <= 8 ? e.data : 'composition');
    }
    function naPrechod() {
      if (!stroj || !hra) return;
      var t=cas();
      if (t-poslednyPrechod<.6) return;
      poslednyPrechod=t;
      stroj._vstup({t:t,k:'n'});
    }
    function naViditelnost() {
      if (!ctx || znicene || !chce) return;
      if (document.hidden) { if (hra && ctx.state==='running') tik(); }
      else if (ctx.state!=='running') obnov();
    }
    var obsluhy = [['pointerover', naPrvok], ['click', naPonuku], ['change', naPonuku], ['pointermove', naPohyb], ['pointerdown', naDole], ['wheel', naKoliesko], ['keydown', naKlaves], ['input', naVstup], ['compositionend', naKompoziciu]];
    function pripojVstupy() {
      if (pripojene || znicene) return; pripojene = true;
      for (var i = 0; i < obsluhy.length; i++) G.addEventListener(obsluhy[i][0], obsluhy[i][1], {passive:true});
      document.addEventListener('toggle',naPonuku,true);
      G.addEventListener('scroll',naRol,{capture:true,passive:true});
      document.addEventListener('visibilitychange',naViditelnost);
      document.addEventListener('nexus:navigated',naPrechod);
      if (G.navigation) G.navigation.addEventListener('currententrychange',naPrechod);
      else {
        document.addEventListener('astro:after-swap',naPrechod);
        G.addEventListener('popstate',naPrechod);
        G.addEventListener('hashchange',naPrechod);
      }
    }
    function odpojVstupy() {
      if (!pripojene) return; pripojene = false;
      for (var i = 0; i < obsluhy.length; i++) G.removeEventListener(obsluhy[i][0], obsluhy[i][1]);
      document.removeEventListener('toggle',naPonuku,true);
      G.removeEventListener('scroll',naRol,true);
      document.removeEventListener('visibilitychange',naViditelnost);
      document.removeEventListener('nexus:navigated',naPrechod);
      if (G.navigation) G.navigation.removeEventListener('currententrychange',naPrechod);
      else {
        document.removeEventListener('astro:after-swap',naPrechod);
        G.removeEventListener('popstate',naPrechod);
        G.removeEventListener('hashchange',naPrechod);
      }
    }
    // znic(): koniec ovládača. Zastaví hru, odstráni všetky obsluhy z okna a dokumentu, zruší časovač a zatvorí kontext. Po ňom je každé ďalšie volanie neškodné
    // (start() vráti false, ostatné nerobia nič); poslucháči sa naposledy upovedomia (hra = false) a potom sa zrušia.
    function znic() {
      if (znicene) return;
      znicene = true; chce = false; hra = false; px = py = null;
      odpojVstupy();
      if (casovac) { clearInterval(casovac); casovac = null; }
      if (ctx) { try { nechaj(ctx.close()); } catch (e) {} }
      oznam(); posluchaci.length = 0;
    }
    return {
      start: start, stop: stop,
      prepni: function () { if (hra) stop(); else start(); return hra; },
      nastavHlasitost: function (h) { hlas = medzi(+h || 0, 0, 1); if (stroj && hra && !znicene) stroj.vystup.gain.setTargetAtTime(krivka(hlas), ctx.currentTime, 0.08); },
      nastavPrirodu: function (b) { priroda = !!b; if (stroj && !znicene) stroj.nastavPrirodu(priroda); },
      nastavFarbu: function (x) { farba = medzi(+x || 0, 0, 1); if (stroj && stroj.bankaKlavir && !znicene) stroj.nastavFarbu(farba); },
      // Zvolí gitaru: 'pocitana' | 'harfa' | 'strum'. Za behu ju možno prepnúť kedykoľvek; znejúce tóny sa nerušia. Vráti false pri neznámom názve (aj po znic()).
      nastavGitaru: function (x) {
        if (znicene || GITARY.indexOf(x) < 0) return false;
        gitara = x;
        if (stroj) { stroj.nastavGitaru(x); zacniGitaru(x); }
        oznam(); return true;
      },
      pripojVstupy: pripojVstupy, stav: stav,
      // naZmenu(f): f(stav()) sa zavolá pri každej zmene stavu; vráti funkciu na odhlásenie (opakované volanie je neškodné). Po znic() sa nič nezaregistruje.
      naZmenu: function (f) {
        if (typeof f !== 'function' || znicene) return function () {};
        posluchaci.push(f);
        var zivy = true;
        return function () { if (!zivy) return; zivy = false; var i = posluchaci.indexOf(f); if (i >= 0) posluchaci.splice(i, 1); };
      },
      pohyb: function (x, y, d) { if (stroj && hra && Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(d)) stroj.pohyb(x, y, d, cas()); },
      klik: function (x, y) { if (stroj && hra && Number.isFinite(x) && Number.isFinite(y)) stroj.klik(x, y, cas()); },
      motiv: function () { return stroj ? stroj.motiv : null; },
      znic: znic,
      _stroj: function () { return stroj; }, _ctx: function () { return ctx; }
    };
  }

  // ---------------------------------------------------------------- nahrávka bez prehrávania (na meranie a ukážky)
  function vyrenderuj(v) {
    var R = v.rate || 44100, OAC = G.OfflineAudioContext || G.webkitOfflineAudioContext;
    var c = new OAC(2, Math.floor(v.sekundy * R), R);
    var s = new Stroj(c, { semienko: v.semienko, priroda: v.priroda, hlasitost: v.hlasitost == null ? 1 : v.hlasitost, t0: 0.1, zisky: v.zisky, dennik: true, offline: true, cakaBanku: !!v.banka, farba: v.farba, gitara: v.gitara });
    var priprava = v.banka ? s.nacitajBanku(v.banka.ab, v.banka.meta) : Promise.resolve(true);
    return priprava.then(function () {            // nahratá gitara: v.gitaraBanky = {harfa: {ab, meta}, strum: {ab, meta}}; načíta sa len zvolená sada
      var b = v.gitaraBanky && v.gitaraBanky[s.gitara];
      return b ? s.nacitajGitaru(s.gitara, b.ab, b.meta) : true;
    }).then(function () {
      s.pripravVsetko();
      s.vstupy = (v.udalosti || []).slice().sort(function (a, b) { return a.t - b.t; });
      s.posun(v.sekundy + 1);
      return c.startRendering().then(function (buf) {
        var sg = s.sady[s.gitara];
        return { buf: buf, dennik: s.dennik, pocet: s.pocet, banka: s.bankaKlavir, bankaChyba: s.bankaChyba, gitara: s.gitara, gitaraBanka: s.gitara === 'pocitana' ? 'ziadna' : sg.stav, gitaraChyba: sg.chyba };
      });
    });
  }

  G.ZivaHudba = { vytvor: vytvor, vyrenderuj: vyrenderuj, Stroj: Stroj, Vyroba: Vyroba, TEMPO: TEMPO, S16: S16, GITARY: GITARY, hlasitostNaZisk: hlasitostNaZisk };
})(typeof window !== 'undefined' ? window : this);
