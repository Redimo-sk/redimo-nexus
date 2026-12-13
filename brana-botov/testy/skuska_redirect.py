# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001161: adresy navratu OAuth (env ∪ sprievodca) a vlastnicke operacie brany. Brana ako modul, jadro nahradene
(povolenie list zapina/vypina skuska), ulozisko brany skutocne (SQLite). Spustenie ako root: python skuska_redirect.py

Body: zjednotenie a zdroje, revizia, vstupy, zastarana revizia (pred skuskou aj v transakcii), skuska pred zapisom (presny
dotaz, TokenHandler SDK), navrh kanonickeho tvaru, presna zhoda povodnych hodnot pred SDK, autorizacia (variant A s poistkou,
typ uid), jeden parser zoznamu UID (brana = instalator), audit bez celych adries, bot_redirect_missing (aj v transakcii),
prazdne spojenie od uid brany (aj v zozname vlastnika), kontrola env pri starte (povodne polozky).
R7 kolo 2: H1 (zdroj parametrov ako SDK: typ obsahu, viac hlaviciek, metoda; rozdielova skuska so Starlette), O2 (audit pri
prazdnom zozname), M1 (zachovanie dotazu aj pre env), M4 (uid brany vzdy nepovolene-uid), O1 (zneplatnenie vydanych kodov)."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

BALIK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BALIK)
ENV = "https://env.skuska.test/cb"
W1 = "https://w1.skuska.test/oauth/callback"
W2 = "https://w2.skuska.test/cb?tenant=a"
VLASTNIK, KONZOLA, INY = 4242, 65534, 4243
POCTY = {"OK": 0, "ZLE": 0}


def bod(kod, popis, ok, detail=""):
    POCTY["OK" if ok else "ZLE"] += 1
    print("%s %s %s%s" % ("OK  " if ok else "ZLE ", kod, popis, "" if ok else "  <- %r" % (detail,)), flush=True)


def prostredie(tmp, redirect):
    return dict(os.environ, NEXUS_BRANA_URL="https://brana.skuska.test", NEXUS_BRANA_STAV=os.path.join(tmp, "stav"),
                NEXUS_BRANA_MOST="http://127.0.0.1:9", NEXUS_BRANA_REDIRECT=redirect,
                NEXUS_BRANA_VLASTNIK_UID=str(VLASTNIK), NEXUS_BRANA_KONZOLA_UID=str(KONZOLA),
                NEXUS_BRANA_VLASTNIK_SOCK=os.path.join(tmp, "riadenie", "vlastnik.sock"))


def env_kontrola(tmp):
    """Kontrola NEXUS_BRANA_REDIRECT pri starte: 6 adries alebo neplatna zastavi branu (dovod bez hodnot), 5 platnych prejde."""
    def start(hodnota):
        r = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, %r); import brana_boti" % BALIK],
                           env=prostredie(tmp, hodnota), capture_output=True, text=True, timeout=60)
        return r.returncode, r.stderr
    sest = ",".join("https://e%d.skuska.test/cb" % i for i in range(6))
    rc, err = start(sest)
    bod("E1", "env so 6 adresami zastavi start, dovod v logu bez adries", rc != 0 and "NEXUS_BRANA_REDIRECT" in err and "e1.skuska" not in err, (rc, err[-200:]))
    for zla in ("http://e.skuska.test/cb", "https://e.skuska.test/cb#f", "https://u@e.skuska.test/cb", "https://E.skuska.test/cb"):
        rc, err = start(zla)
        bod("E2", "neplatna adresa v env zastavi start (%s)" % zla.split("//")[1][:14], rc != 0 and "e.skuska" not in err.lower().replace("nexus_brana", ""), rc)
    rc, err = start(",".join("https://e%d.skuska.test/cb" % i for i in range(5)))
    bod("E3", "env s 5 platnymi adresami brana prijme", rc == 0, err[-300:])
    for zla in ("https://e.skuska.test/cb, https://f.skuska.test/cb", "https://e.skuska.test/cb,", "https://e.skuska.test/cb,https://e.skuska.test/cb",
                ",".join("https://e%d.skuska.test/cb" % (i % 5) for i in range(6))):
        rc, err = start(zla)
        bod("E4", "env: medzera, prazdna polozka alebo duplicita zastavi start (bez orezania)", rc != 0 and "e.skuska" not in err.replace("NEXUS", ""), rc)
    rc, err = start("")
    bod("E5", "prazdne env brana prijme (ziadna predvolena adresa)", rc == 0, err[-300:])
    for zla in ("https://e.skuska.test/cb?c=", "https://e.skuska.test/cb?code=x"):
        rc, err = start(zla)
        bod("E7", "env s dotazom, ktory ostre presmerovanie SDK nezachova, zastavi start (%s)" % zla.split("?")[1], rc != 0
            and "NEXUS_BRANA_REDIRECT" in err and "e.skuska" not in err.replace("NEXUS", ""), (rc, err[-200:]))
    rc, err = start("https://e.skuska.test/cb?tenant=a&x=%2F")
    bod("E8", "env s dotazom, ktory presmerovanie zachova, brana prijme", rc == 0, err[-300:])
    for zle_uid in ("root", "0,x", "1 0"):
        r = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, %r); import brana_boti" % BALIK],
                           env=dict(prostredie(tmp, ""), NEXUS_BRANA_VLASTNIK_UID=zle_uid), capture_output=True, text=True, timeout=60)
        bod("E6", "zly NEXUS_BRANA_VLASTNIK_UID zastavi start (%r)" % zle_uid, r.returncode != 0 and "NEXUS_BRANA_VLASTNIK_UID" in r.stderr, r.returncode)


def main():
    tmp = tempfile.mkdtemp(prefix="skuska-redirect-")
    os.chmod(tmp, 0o711)   # druhy ucet (iny uid) prejde k riadiacemu socketu
    os.environ.update(prostredie(tmp, ENV))
    import brana_boti as B
    from ulozisko_brany import Ulozisko
    os.makedirs(os.path.join(tmp, "stav"), mode=0o700, exist_ok=True)
    B.UL = Ulozisko(os.path.join(tmp, "stav", "brana.sqlite"))
    jadro = {"allowed": True, "volania": []}

    async def falosne_jadro(subjekt, operacia, uroven="", identita="", pripojenie=None):
        jadro["volania"].append((subjekt.get("uid"), operacia, uroven))
        return {"allowed": jadro["allowed"], "code": None if jadro["allowed"] else "cudzia-uroven", "level": {"id": "-", "name": "-"}}
    B.jadro_autorizuj = falosne_jadro
    konzola = {"uid": VLASTNIK, "cez": "konzola", "sluzba_uid": KONZOLA, "gid": KONZOLA, "pid": 1}
    def op(p, s=konzola):
        # neocakavana vynimka operacie = to iste, co vrati riadiaci socket (vlastnik_spojenie): vnutorna-chyba; kontrola
        # bodu ju porovna s ocakavanou odpovedou (R7 kolo 2, O5: vynimka nie je zachytenie mutacie)
        try:
            return asyncio.run(B.riadenie_op(p, s))
        except Exception:
            return {"ok": False, "chyba": "vnutorna-chyba"}

    def sprievodca():
        with B.UL.citaj() as db:
            return sorted(r[0] for r in db.execute("SELECT adresa FROM redirect_sprievodca"))

    def audity():
        with B.UL.citaj() as db:
            return [json.loads(r["zaznam"]) for r in db.execute("SELECT zaznam FROM audit ORDER BY id")]

    # ---- zjednotenie, zdroje, revizia ----
    s = op({"op": "redirect_stav"})
    bod("U1", "redirect_stav: len env, zdroj env, revizia 16 malych hex",
        s.get("ok") is True and s["redirect"] == [{"adresa": ENV, "zdroj": "env"}] and len(s["revizia"]) == 16
        and s["revizia"] == s["revizia"].lower() and all(c in "0123456789abcdef" for c in s["revizia"]), s)
    r0 = s["revizia"]
    n = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, ENV, W2], "revizia": r0})
    bod("U2", "redirect_nastav: zjednotenie zoradene, adresa v oboch zdrojoch raz so zdrojom env, skuska ok",
        n.get("ok") is True and n["redirect"] == [{"adresa": ENV, "zdroj": "env"}, {"adresa": W1, "zdroj": "sprievodca"},
                                                  {"adresa": W2, "zdroj": "sprievodca"}] and n["skuska"] == "ok", n)
    bod("U3", "cast env sa nezmenila, v ulozisku je cast sprievodcu (aj adresa z env)", B.REDIRECT_ENV == [ENV] and sprievodca() == sorted([W1, ENV, W2]), sprievodca())
    s2 = op({"op": "redirect_stav"})
    bod("U4", "redirect_stav po zmene = odpoved redirect_nastav, nova revizia", s2["redirect"] == n["redirect"] and s2["revizia"] == n["revizia"] != r0, s2)
    stara_env = B.REDIRECT_ENV
    B.REDIRECT_ENV = []
    s3 = op({"op": "redirect_stav"})
    B.REDIRECT_ENV = stara_env
    bod("U5", "zmena env (po restarte) zmeni reviziu a zdroj adresy na sprievodca",
        s3["revizia"] != s2["revizia"] and {"adresa": ENV, "zdroj": "sprievodca"} in s3["redirect"], s3)
    bod("U6", "povolene pre /register a /authorize = zjednotenie", B.redirect_povolene() == {ENV, W1, W2})

    # ---- vstupy a zastarana revizia: nic sa nezapise ----
    pred = sprievodca()
    rev = s2["revizia"]
    for kod, p, chyba in (
            ("V1", dict(redirect=["https://a%d.skuska.test/cb" % i for i in range(6)]), {"ok": False, "chyba": "vela-redirect"}),
            ("V2", dict(redirect=[W1, "http://x.skuska.test/cb"]), {"ok": False, "chyba": "zly-redirect", "index": 1}),
            ("V3", dict(redirect=["https://x.skuska.test/cb#f"]), {"ok": False, "chyba": "zly-redirect", "index": 0}),
            ("V4", dict(redirect=[W1, W1]), {"ok": False, "chyba": "zly-redirect", "index": 1}),
            ("V5", dict(redirect=["https://x.skuska.test"]), {"ok": False, "chyba": "zly-redirect", "index": 0, "navrh": "https://x.skuska.test/"}),
            ("V6", dict(redirect="https://x.skuska.test/cb"), {"ok": False, "chyba": "zla-poziadavka"}),
            ("V7", dict(redirect=[W1], revizia="0" * 16), {"ok": False, "chyba": "zmena-medzitym"}),
            ("V8", dict(redirect=[W1], revizia=None), {"ok": False, "chyba": "zmena-medzitym"})):
        odp = op(dict({"op": "redirect_nastav", "za_uid": VLASTNIK, "revizia": rev}, **p))
        bod(kod, "vstup %s -> %s, ulozisko bez zmeny" % (kod, chyba["chyba"]), odp == chyba and sprievodca() == pred, odp)
    skutocna = B.redirect_skuska

    async def skuska_bez_zle(a, povolene):
        return a != "https://zle.skuska.test/cb"
    B.redirect_skuska = skuska_bez_zle
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, "https://zle.skuska.test/cb"], "revizia": rev})
    odp_stara = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, "https://zle.skuska.test/cb"], "revizia": "0" * 16})
    B.redirect_skuska = skutocna
    bod("V9", "skuska pred zapisom neprejde -> skuska-neprela s indexom, nic sa nezapise",
        odp == {"ok": False, "chyba": "skuska-neprela", "index": 1} and sprievodca() == pred, odp)
    bod("V9b", "stara revizia s adresou, ktora by skusku nepresla -> zmena-medzitym (revizia pred skuskou)",
        odp_stara == {"ok": False, "chyba": "zmena-medzitym"} and sprievodca() == pred, odp_stara)
    a_neuspech = [x for x in audity() if x.get("kod") == "skuska-neprela"][-1:]
    bod("V9c", "audit neuspesnej skusky nesie stary_sha a novy_sha", a_neuspech and len(a_neuspech[0].get("stary_sha", "")) == 64
        and len(a_neuspech[0].get("novy_sha", "")) == 64, a_neuspech)

    async def skuska_so_zmenou(a, povolene):
        # sobezna zmena sprievodcu pocas skusky: transakcia ju musi rozpoznat podla revizie
        with B.UL.transakcia() as db:
            db.execute("INSERT INTO redirect_sprievodca (adresa, zalozene) VALUES (?, ?)", ("https://sobezne.skuska.test/cb", time.time()))
        return True
    B.redirect_skuska = skuska_so_zmenou
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, "https://nova.skuska.test/cb"], "revizia": rev})
    B.redirect_skuska = skutocna
    bod("V9d", "sobezna zmena pocas skusky -> zmena-medzitym, nic z poziadavky sa nezapise",
        odp == {"ok": False, "chyba": "zmena-medzitym"} and sprievodca() == sorted(pred + ["https://sobezne.skuska.test/cb"]), (odp, sprievodca()))
    with B.UL.transakcia() as db:
        db.execute("DELETE FROM redirect_sprievodca WHERE adresa = ?", ("https://sobezne.skuska.test/cb",))
    sk = lambda a, p: asyncio.run(skutocna(a, p))
    bod("V10", "skuska (tie iste funkcie ako ostry tok): platna adresa s dotazom prejde, adresa mimo zoznamu nie",
        sk(W2, {W2}) and not sk(W2, {W1}) and not sk(W1 + "?code=x", {W1 + "?code=x"}), (sk(W2, {W2}), sk(W2, {W1})))
    zvlastny = "https://w3.skuska.test/cb?a=%2F&b=x+y&c="
    bod("V11", "skuska: povodny dotaz s kodovanim a prazdnou hodnotou sa musi zachovat presne", sk(zvlastny, {zvlastny})
        == (B.construct_redirect_uri(zvlastny, code="k", state="s").startswith(zvlastny + "&")), sk(zvlastny, {zvlastny}))
    zachovane = [B.construct_redirect_uri(a, code="kk", state="ss") == a + ("&" if "?" in a else "?") + "code=kk&state=ss"
                 for a in (W1, W2, "https://w4.skuska.test/cb?a=%2F&b=x+y")]
    bod("V14", "ostre presmerovanie (construct_redirect_uri ako authorize brany) zachova dotaz prijatych adries; "
        "prijatie = zachovanie", all(zachovane) and all(B.redirect_dotaz_zachovany(a) for a in (W1, W2))
        and not B.redirect_dotaz_zachovany(zvlastny), zachovane)
    st, telo = asyncio.run(B._skuska_token(*skuska_token_vstup(B, "zly")))
    bod("V12", "ostry TokenHandler SDK v skuske: zly verifier -> 400 invalid_grant", (st, telo.get("error")) == (400, "invalid_grant"), (st, telo))
    st, telo = asyncio.run(B._skuska_token(*skuska_token_vstup(B, "dobry")))
    bod("V13", "ostry TokenHandler SDK v skuske: spravny verifier -> 200", st == 200, (st, telo))
    for kod, zla, navrh in (("N1", "https://W1.skuska.test/oauth/callback", W1), ("N2", "https://w1.skuska.test:443/oauth/callback", W1),
                            ("N3", "http://w1.skuska.test/cb", None)):
        odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [zla], "revizia": rev})
        bod(kod, "zly-redirect s navrhom kanonickeho tvaru len ak ho sam prijme (%s)" % zla.split("//")[1][:16],
            odp == dict({"ok": False, "chyba": "zly-redirect", "index": 0}, **({"navrh": navrh} if navrh else {})), odp)
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, W1.replace("w1", "W1")], "revizia": rev})
    bod("N4", "navrh sa nevracia pri duplicite a nikdy nie je v audite", "navrh" not in op({"op": "redirect_nastav", "za_uid": VLASTNIK,
        "redirect": [W1, W1], "revizia": rev}) and "navrh" not in json.dumps(audity()) and W1.replace("w1", "W1") not in json.dumps(audity()), odp)

    # ---- presna zhoda povodnych hodnot pred SDK (/register, /authorize) ----
    pov = {W1, W2}
    for kod, args, cak in (
            ("R1", ("/authorize", "GET", b"redirect_uri=" + W1.encode(), {}, b""), None),
            ("R2", ("/authorize", "GET", b"redirect_uri=https%3A%2F%2FW1.skuska.test%2Foauth%2Fcallback", {}, b""), "redirect_presna_zhoda"),
            ("R3", ("/authorize", "GET", b"redirect_uri=https://w1.skuska.test:443/oauth/callback", {}, b""), "redirect_presna_zhoda"),
            ("R4", ("/authorize", "GET", b"redirect_uri=%s&redirect_uri=%s" % (W1.encode(), W1.encode()), {}, b""), "redirect_duplicitny"),
            ("R5", ("/authorize", "POST", b"", {"content-type": "application/x-www-form-urlencoded"},
                    b"redirect_uri=https://w1.skuska.test/oauth/callback/"), "redirect_presna_zhoda"),
            ("R6", ("/authorize", "GET", b"client_id=x", {}, b""), None),
            ("R7", ("/register", "POST", b"", {}, json.dumps({"redirect_uris": [W1]}).encode()), None),
            ("R8", ("/register", "POST", b"", {}, json.dumps({"redirect_uris": ["https://W1.skuska.test/oauth/callback"]}).encode()),
             "redirect_presna_zhoda"),
            ("R9", ("/register", "POST", b"", {}, b'{"redirect_uris": ["%s"], "redirect_uris": ["https://x.test/cb"]}' % W1.encode()),
             "redirect_tvar")):
        vys = B.surove_redirect(*args, pov)
        bod(kod, "presna zhoda pred SDK: %s -> %s" % (args[0], cak), vys == cak, vys)
    mp = (b'--b\r\nContent-Disposition: form-data; name="redirect_uri"\r\n\r\nhttps://zle.skuska.test/cb\r\n--b--\r\n')
    ue = "application/x-www-form-urlencoded"
    for kod, args, typy, cak in (
            ("R10", ("/authorize", "POST", b"redirect_uri=" + W1.encode(), {"content-type": "multipart/form-data; boundary=b"}, mp),
             ["multipart/form-data; boundary=b"], "redirect_typ_obsahu"),
            ("R11", ("/authorize", "POST", b"", {"content-type": ue}, mp), ["multipart/form-data; boundary=b", ue], "redirect_typ_obsahu"),
            ("R12", ("/authorize", "HEAD", b"redirect_uri=" + W1.encode(), {"content-type": ue}, b"redirect_uri=https://zle.skuska.test/cb"),
             [ue], "redirect_metoda"),
            ("R13", ("/authorize", "POST", b"", {}, b"redirect_uri=" + W1.encode()), [], "redirect_typ_obsahu"),
            ("R14", ("/authorize", "POST", b"", {"content-type": "text/plain"}, b"redirect_uri=" + W1.encode()), ["text/plain"],
             "redirect_typ_obsahu"),
            ("R15", ("/authorize", "POST", b"redirect_uri=https://zle.skuska.test/cb", {"content-type": "Application/X-WWW-Form-Urlencoded ; charset=utf-8"},
                     b"redirect_uri=" + W1.encode()), ["Application/X-WWW-Form-Urlencoded ; charset=utf-8"], None),
            ("R16", ("/authorize", "GET", b"redirect_uri=" + W1.encode(), {}, b""), [], "redirect_nenastaveny"),
            ("R17", ("/register", "POST", b"", {}, json.dumps({"redirect_uris": [W1]}).encode()), [], "redirect_nenastaveny")):
        vys = B.surove_redirect(*args, set() if kod in ("R16", "R17") else pov, typy)
        bod(kod, "zdroj ako SDK / prazdny zoznam: %s %s -> %s" % (args[1], (typy or ["-"])[0][:22], cak), vys == cak, vys)
    # rozdielova skuska: pri prijatom POST urlencoded brana vidi presne tie redirect_uri ako SDK (Request.form() Starlette)
    tela = [b"redirect_uri=" + W1.encode(), b"a=1;redirect_uri=https://zle.skuska.test/cb", b"redirect_uri=" + W1.encode() + b";x=1",
            b"redirect_uri=https%3A%2F%2Fw1.skuska.test%2Foauth%2Fcallback", b"redirect_uri=" + W1.encode() + b"&redirect_uri=" + W1.encode(),
            b"redirect%5Furi=https://zle.skuska.test/cb", b"redirect_uri=https://zle.skuska.test/cb", b"+redirect_uri=x",
            b"redirect_uri=" + W1.encode() + b"%00", b"&&redirect_uri=" + W1.encode() + b"&", b"redirect_uri", b"redirect_uri=",
            b"redirect_uri=" + W1.encode().replace(b"/", b"%2f")]
    rozdiel = []
    for telo in tela:
        sdk = [v for k, v in asyncio.run(starlette_formular(telo, [ue.encode()])) if k == "redirect_uri"]
        cak = "redirect_duplicitny" if len(sdk) > 1 else ("redirect_presna_zhoda" if sdk and sdk[0] not in pov else None)
        vys = B.surove_redirect("/authorize", "POST", b"", {"content-type": ue}, telo, pov, [ue])
        if vys != cak:
            rozdiel.append((telo, vys, cak))
    bod("R18", "rozdielova skuska %d tiel: verdikt brany = verdikt z hodnot, ktore vidi SDK (Starlette form)" % len(tela), not rozdiel, rozdiel)

    # ---- autorizacia: len konzola, poistka vlastnika, jadro ----
    priamo = {"uid": 0, "gid": 0, "pid": 1}
    # priamy socket aj s uid vlastnika z NEXUS_BRANA_VLASTNIK_UID (na VM 119 je tam aj 0): menit smie len konzola
    priamo_vlastnik = {"uid": VLASTNIK, "gid": 0, "pid": 1}
    bod("A1", "priamy socket (aj uid vlastnika) -> nepovolene-uid", op({"op": "redirect_nastav", "redirect": [], "revizia": rev},
        priamo_vlastnik) == {"ok": False, "chyba": "nepovolene-uid"} and sprievodca() == pred)
    bod("A2", "priamy socket smie redirect_stav", op({"op": "redirect_stav"}, priamo).get("ok") is True)
    iny = dict(konzola, uid=INY)
    bod("A3", "konzola za inu osobu (uid mimo NEXUS_BRANA_VLASTNIK_UID) -> nepovolene-uid, jadro sa nepyta",
        op({"op": "redirect_nastav", "za_uid": INY, "redirect": [], "revizia": rev}, iny) == {"ok": False, "chyba": "nepovolene-uid"}
        and all(v[0] != INY for v in jadro["volania"]), jadro["volania"][-3:])
    vyslovne = B.VLASTNIK_UID_VYSLOVNE
    B.VLASTNIK_UID_VYSLOVNE = set()
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [], "revizia": rev})
    stav_bez = op({"op": "redirect_stav"})
    B.VLASTNIK_UID_VYSLOVNE = vyslovne
    bod("A4", "NEXUS_BRANA_VLASTNIK_UID nenastavene -> vlastnik-nenastaveny (predvolene {uid brany, 0} neplati)",
        odp == {"ok": False, "chyba": "vlastnik-nenastaveny"} and sprievodca() == pred, odp)
    bod("A5", "redirect_stav nikdy nevrati vlastnik-nenastaveny", stav_bez.get("ok") is True)
    jadro["allowed"] = False
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [], "revizia": rev})
    jadro["allowed"] = True
    bod("A6", "jadro odmietne (list bez urovne, vlastnik konzoly) -> cudzia-uroven", odp == {"ok": False, "chyba": "cudzia-uroven"}
        and jadro["volania"][-1] == (VLASTNIK, "list", "") and sprievodca() == pred, (odp, jadro["volania"][-1:]))

    # ---- audit: uid vlastnika a sluzby konzoly, sha zoznamov, vysledok skusky, ziadne cele adresy ----
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1], "revizia": rev})
    a = [x for x in audity() if x.get("operacia") == "redirect_nastav" and x.get("ok") is True][-1]
    bod("D1", "audit uspechu: uid vlastnika a sluzby konzoly, stary a novy sha, skuska ok",
        odp.get("ok") and a["subjekt"]["uid"] == VLASTNIK and a["subjekt"]["sluzba_uid"] == KONZOLA and len(a["stary_sha"]) == 64
        and len(a["novy_sha"]) == 64 and a["stary_sha"] != a["novy_sha"] and a["skuska"] == "ok", a)
    vsetko = json.dumps(audity())
    bod("D2", "ziadny zaznam auditu nenesie celu adresu", not any(x in vsetko for x in (W1, W2, ENV, "/oauth/callback")))
    chyby = {x.get("kod") for x in audity() if x.get("operacia") == "redirect_nastav" and x.get("ok") is False}
    bod("D3", "audit odmietnuti: vela, zly, zmena, skuska, uid, vlastnik, jadro",
        {"vela-redirect", "zly-redirect", "zmena-medzitym", "skuska-neprela", "nepovolene-uid", "vlastnik-nenastaveny", "cudzia-uroven"} <= chyby, chyby)

    # ---- O1: odobratie adresy zneplatni vydany nevymeneny kod; vratenie adresy ho neobnovi ----
    rev = op({"op": "redirect_stav"})["revizia"]
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, W2], "revizia": rev})
    with B.UL.transakcia() as db:
        for h, adresa in (("o1-w2", W2), ("o1-w1", W1), ("o1-env", ENV)):
            db.execute("INSERT INTO kody (hash, pripojenie, generacia, client_id, data, exp) VALUES (?, ?, 1, ?, ?, ?)",
                       (h, "con_" + "2" * 16, "nxc_o1", json.dumps({"redirect_uri": adresa, "scopes": ["mcp"], "code_challenge": "x",
                                                                   "explicit": True}), time.time() + 300))
    def kody():
        with B.UL.citaj() as db:
            return sorted(r[0] for r in db.execute("SELECT hash FROM kody WHERE hash LIKE 'o1-%'"))
    odp1 = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1], "revizia": odp["revizia"]})
    po_odobrati = kody()
    odp2 = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, W2], "revizia": odp1["revizia"]})
    a_o1 = [x for x in audity() if x.get("operacia") == "redirect_nastav" and x.get("ok") is True][-2:]
    bod("O1", "odobratie W2 zneplatni kod na W2 (W1 a env ostanu), vratenie W2 ho neobnovi, v audite len pocet",
        odp1.get("ok") and odp2.get("ok") and po_odobrati == ["o1-env", "o1-w1"] and kody() == ["o1-env", "o1-w1"]
        and [x.get("zneplatnene_kody") for x in a_o1] == [1, 0], (po_odobrati, kody(), [x.get("zneplatnene_kody") for x in a_o1]))
    with B.UL.transakcia() as db:
        db.execute("DELETE FROM kody WHERE hash LIKE 'o1-%'")
    rev = op({"op": "redirect_stav"})["revizia"]
    op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1], "revizia": rev})

    # ---- prazdne zjednotenie: bot zvonku nepripoji, B1 ano; /register 400 ----
    rev = op({"op": "redirect_stav"})["revizia"]
    B.REDIRECT_ENV = []
    rev = op({"op": "redirect_stav"})["revizia"]
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [], "revizia": rev})
    bod("P1", "prazdne zjednotenie: redirect_stav []", odp.get("ok") and op({"op": "redirect_stav"})["redirect"] == [], odp)
    pr = op({"op": "pripoj", "uroven": "K7-skuska", "identita": "nova", "verejny_klient": True}, priamo)
    bod("P2", "pripoj bota zvonku (verejny_klient) bez adresy -> bot_redirect_missing", pr == {"ok": False, "chyba": "bot_redirect_missing"}, pr)
    za = op({"op": "zaloz", "za_uid": VLASTNIK, "poziadavka": "11111111-1111-4111-8111-111111111111", "meno": "nova",
             "typ": "grok-bot", "uroven_id": "lvl_0000000000000000", "verejny_klient": True})
    bod("P3", "zaloz Grok Bota z konzoly bez adresy -> bot_redirect_missing (pred zalozenim bota v jadre)",
        za == {"ok": False, "chyba": "bot_redirect_missing"}, za)
    b1 = op({"op": "pripoj", "uroven": "K7-skuska", "identita": "nova", "typ": "grok-nexus"}, priamo)
    bod("P4", "bot B1 (grok-nexus) adresu nepotrebuje", b1.get("chyba") != "bot_redirect_missing", b1)
    from mcp.shared.auth import OAuthClientMetadata
    from mcp.server.auth.provider import RegistrationError
    B.PRIPOJENIE.set({"id": "con_" + "0" * 16, "ip": "127.0.0.1"})
    try:
        asyncio.run(B.BranaOAuth().register_client(B.OAuthClientInformationFull(
            client_id="nxc_t", redirect_uris=[W1], token_endpoint_auth_method="none")))
        reg = "prijate"
    except RegistrationError as e:
        reg = e.error
    posledny = [x for x in audity() if x.get("udalost") == "oauth-registracia"][-1:]
    bod("P5", "/register na prazdnom zozname -> invalid_redirect_uri, audit redirect_nenastaveny",
        reg == "invalid_redirect_uri" and posledny and posledny[0].get("kod") == "redirect_nenastaveny", (reg, posledny))
    # zavazna kontrola v zapisovej transakcii: verejny klient sa bez adresy nezalozi (ani obnovou, ani mimo rychlej kontroly)
    with B.UL.transakcia() as db:
        pocet_pred = db.execute("SELECT COUNT(*) FROM klienti").fetchone()[0] if tabulka(db, "klienti") else None
    try:
        with B.UL.transakcia() as db:
            B._verejny_klient(db, "con_" + "1" * 16)
        vk = "zalozene"
    except B.ChybaBrany as e:
        vk = e.kod
    with B.UL.citaj() as db:
        pocet_po = db.execute("SELECT COUNT(*) FROM klienti").fetchone()[0] if tabulka(db, "klienti") else None
    bod("P6", "verejny klient bez adresy v transakcii -> bot_redirect_missing a ROLLBACK", vk == "bot_redirect_missing"
        and pocet_pred == pocet_po, (vk, pocet_pred, pocet_po))
    B.REDIRECT_ENV = [ENV]

    # ---- zoznam UID: jeden parser brany aj instalatora ----
    sys.path.insert(0, os.path.join(os.path.dirname(BALIK), "foundation"))
    import install_grokbot as G
    pripady = ["", "0", "0,1000", " 0 , 1000 ", "0,,1000", "1000,0,1000", "\t7", "root", "1-2", "0x10", "١٢", "2147483648", "-1", "1 0"]
    zhoda = []
    for x in pripady:
        vb = vg = None
        try:
            vb = B.uid_zoznam(x)
        except ValueError:
            vb = "chyba"
        try:
            vg = G.uid_zoznam(x)
        except ValueError:
            vg = "chyba"
        zhoda.append(vb == vg)
    bod("Z1", "uid_zoznam: brana a instalator rovnako pre %d pripadov (aj chybne tvary)" % len(pripady), all(zhoda), list(zip(pripady, zhoda)))
    bod("Z2", "uid_zoznam: odmietne nie-ASCII cislice, viac ako 2^31-1 a medzeru v cisle",
        all(_chyba(B.uid_zoznam, x) for x in ("١٢", "2147483648", "1 0", "-1")) and B.uid_zoznam(" 0 , 1000 ") == {0, 1000})
    for kod, sub, nepov in (("Z3", {"uid": True}, True), ("Z4", {"uid": "4242"}, True), ("Z5", {"uid": 0}, True)):
        B.VLASTNIK_UID_VYSLOVNE = {0, 1, VLASTNIK}
        odp = op({"op": "redirect_nastav", "za_uid": sub["uid"], "redirect": [], "revizia": rev}, dict(konzola, uid=sub["uid"]))
        B.VLASTNIK_UID_VYSLOVNE = vyslovne
        bod(kod, "uid vlastnika musi byt kladne int (nie bool, text ani 0): %r" % (sub["uid"],), odp == {"ok": False, "chyba": "nepovolene-uid"}, odp)

    # ---- prazdne spojenie na riadiacom sockete ----
    asyncio.run(prazdne_spojenie(B, tmp, audity))
    env_kontrola(tmp)
    print("VYSLEDOK %d OK, %d ZLE" % (POCTY["OK"], POCTY["ZLE"]), flush=True)
    sys.exit(1 if POCTY["ZLE"] else 0)


def _chyba(f, x):
    try:
        f(x)
    except ValueError:
        return True
    return False


def tabulka(db, meno):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (meno,)).fetchone() is not None


def skuska_token_vstup(B, druh):
    """Poskytovatel a formular pre _skuska_token (ten isty TokenHandler SDK ako /token)."""
    import secrets as _s
    verifier = _s.token_urlsafe(48)
    info = B.OAuthClientInformationFull(client_id="nxc_skuska", redirect_uris=[W1], token_endpoint_auth_method="none",
                                        grant_types=["authorization_code"], response_types=["code"])
    kod = B.AuthorizationCode(code="k" * 40, scopes=["mcp"], expires_at=time.time() + 60, client_id="nxc_skuska",
                              code_challenge=B.pkce_s256(verifier), redirect_uri=W1, redirect_uri_provided_explicitly=True,
                              resource=B.ZDROJ)
    form = {"grant_type": "authorization_code", "code": "k" * 40, "redirect_uri": W1, "client_id": "nxc_skuska",
            "code_verifier": verifier if druh == "dobry" else verifier + "x"}
    return B._SkuskaPoskytovatel(info, kod), form


async def starlette_formular(telo, typy):
    """Hodnoty formulara presne tak, ako ich vidi SDK pri POST /authorize: Request.form() Starlette nad tymi istymi bajtmi."""
    from starlette.requests import Request
    poslane = False

    async def prijmi():
        nonlocal poslane
        if poslane:
            return {"type": "http.disconnect"}
        poslane = True
        return {"type": "http.request", "body": telo, "more_body": False}
    r = Request({"type": "http", "method": "POST", "path": "/authorize", "query_string": b"",
                 "headers": [(b"content-type", t) for t in typy]}, prijmi)
    return list((await r.form()).multi_items())


def klient(cesta, rezim):
    """Druhy ucet (iny uid ako brana): spojenie bez dat."""
    s = socket.socket(socket.AF_UNIX)
    s.connect(cesta)
    if rezim == "data":
        s.sendall(b'{"op":"stav"}\n')
        s.recv(4096)
    s.close()


async def prazdne_spojenie(B, tmp, audity):
    """Uid brany (tu root) nie je v NEXUS_BRANA_VLASTNIK_UID ani konzola. 6 pripadov podla kontraktu."""
    assert os.getuid() not in B.VLASTNIK_UID and os.getuid() != B.KONZOLA_UID
    server = await B.vlastnik_server()
    os.chmod(os.path.dirname(B.VLASTNIK_SOCK), 0o711)
    os.chmod(B.VLASTNIK_SOCK, 0o666)
    pocet = lambda: sum(1 for x in audity() if x.get("kod") == "nepovolene-uid" and "operacia" not in x)

    async def spoj(data=None, cakaj=0.0):
        r, w = await asyncio.open_unix_connection(B.VLASTNIK_SOCK)
        if data:
            w.write(data)
            await w.drain()
        if cakaj:
            odp = await asyncio.wait_for(r.read(), cakaj)
        else:
            w.close()
            await w.wait_closed()
            odp = None
        if data or cakaj:
            w.close()
        return odp

    async def pockaj():
        await asyncio.sleep(0.5)
    n0 = pocet()
    await spoj()
    await pockaj()
    bod("S1", "uid brany, spojenie bez dat (overenie pocuvania z console-socket.py) -> ziadny zaznam", pocet() == n0, (n0, pocet()))
    odp = await spoj(b'{"op":"stav"}\n', 15)
    await pockaj()
    bod("S2", "uid brany s poziadavkou -> zaznam a odmietnutie nepovolene-uid", pocet() == n0 + 1 and b"nepovolene-uid" in odp, odp)
    t = time.monotonic()
    odp = await spoj(cakaj=20)
    await pockaj()
    bod("S3", "uid brany, otvorene bez dat do limitu 10 s -> zaznam a odmietnutie", pocet() == n0 + 2 and b"nepovolene-uid" in odp
        and time.monotonic() - t >= 9, (pocet(), odp))
    for rezim, kod, popis, rozdiel in (("prazdne", "S4", "iny uid bez dat -> zaznam (ako doteraz)", 1),
                                        ("data", "S5", "iny uid s poziadavkou -> zaznam", 1)):
        n = pocet()
        await asyncio.to_thread(subprocess.run, [sys.executable, "-B", __file__, "--klient", B.VLASTNIK_SOCK, rezim],
                                user=INY, group=65534, extra_groups=[], check=True, timeout=30)
        await pockaj()
        bod(kod, popis, pocet() == n + rozdiel, (n, pocet()))
    # uid brany v zozname vlastnika (predvolene pri nenastavenom NEXUS_BRANA_VLASTNIK_UID): prazdne spojenie stale bez auditu
    stare_vl = B.VLASTNIK_UID
    B.VLASTNIK_UID = stare_vl | {os.getuid()}
    vsetky = lambda: len(audity())
    n = vsetky()
    await spoj()
    await pockaj()
    bod("S6", "uid brany v zozname vlastnika, spojenie bez dat -> ziadny zaznam", vsetky() == n, (n, vsetky()))
    n = pocet()
    odp = await spoj(b'{"op":"redirect_stav"}\n', 15)
    await pockaj()
    bod("S7", "uid brany v zozname vlastnika s poziadavkou -> zaznam a odmietnutie nepovolene-uid (nikdy sa nespracuje)",
        pocet() == n + 1 and b"nepovolene-uid" in odp, (n, pocet(), odp))
    n = pocet()
    t = time.monotonic()
    odp = await spoj(cakaj=20)
    await pockaj()
    bod("S8", "uid brany v zozname vlastnika, otvorene bez dat do 10 s -> zaznam a nepovolene-uid (nie zla-poziadavka)",
        pocet() == n + 1 and b"nepovolene-uid" in odp and time.monotonic() - t >= 9, (n, pocet(), odp))
    B.VLASTNIK_UID = stare_vl
    # uid konzoly = uid brany (chybna konfiguracia): ani tak sa poziadavka od uid brany nespracuje
    stara_k = B.KONZOLA_UID
    B.KONZOLA_UID = os.getuid()
    n = pocet()
    odp = await spoj(b'{"op":"redirect_stav","za_uid":%d}\n' % VLASTNIK, 15)
    await pockaj()
    B.KONZOLA_UID = stara_k
    bod("S9", "uid brany zhodne s uid konzoly -> zaznam a nepovolene-uid", pocet() == n + 1 and b"nepovolene-uid" in odp, (n, pocet(), odp))
    server.close()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--klient":
        klient(sys.argv[2], sys.argv[3])
    else:
        main()
