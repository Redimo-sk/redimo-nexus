# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001161: adresy navratu OAuth (env ∪ sprievodca) a vlastnicke operacie brany. Brana ako modul, jadro nahradene
(povolenie list zapina/vypina skuska), ulozisko brany skutocne (SQLite). Spustenie ako root: python skuska_redirect.py

Body: zjednotenie a zdroje, revizia, vstupy, zastarana revizia, skuska pred zapisom, autorizacia (variant A s poistkou),
audit bez celych adries, bot_redirect_missing, prazdne spojenie od uid brany (6 pripadov), kontrola env pri starte."""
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
        try:
            return asyncio.run(B.riadenie_op(p, s))
        except Exception as e:   # dalej za kontrolami tejto skusky (jadro je nahradene): len trieda vynimky
            return {"vynimka": e.__class__.__name__}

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
            ("V5", dict(redirect=["https://x.skuska.test"]), {"ok": False, "chyba": "zly-redirect", "index": 0}),
            ("V6", dict(redirect="https://x.skuska.test/cb"), {"ok": False, "chyba": "zla-poziadavka"}),
            ("V7", dict(redirect=[W1], revizia="0" * 16), {"ok": False, "chyba": "zmena-medzitym"}),
            ("V8", dict(redirect=[W1], revizia=None), {"ok": False, "chyba": "zmena-medzitym"})):
        odp = op(dict({"op": "redirect_nastav", "za_uid": VLASTNIK, "revizia": rev}, **p))
        bod(kod, "vstup %s -> %s, ulozisko bez zmeny" % (kod, chyba["chyba"]), odp == chyba and sprievodca() == pred, odp)
    skutocna = B.redirect_skuska
    B.redirect_skuska = lambda a, povolene: a != "https://zle.skuska.test/cb"
    odp = op({"op": "redirect_nastav", "za_uid": VLASTNIK, "redirect": [W1, "https://zle.skuska.test/cb"], "revizia": rev})
    B.redirect_skuska = skutocna
    bod("V9", "skuska pred zapisom neprejde -> skuska-neprela s indexom, nic sa nezapise",
        odp == {"ok": False, "chyba": "skuska-neprela", "index": 1} and sprievodca() == pred, odp)
    bod("V10", "skuska (tie iste funkcie ako ostry tok): platna adresa s dotazom prejde, adresa mimo zoznamu nie",
        skutocna(W2, {W2}) and not skutocna(W2, {W1}) and not skutocna(W1 + "?code=x", {W1 + "?code=x"}))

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
    B.REDIRECT_ENV = [ENV]

    # ---- prazdne spojenie na riadiacom sockete ----
    asyncio.run(prazdne_spojenie(B, tmp, audity))
    env_kontrola(tmp)
    print("VYSLEDOK %d OK, %d ZLE" % (POCTY["OK"], POCTY["ZLE"]), flush=True)
    sys.exit(1 if POCTY["ZLE"] else 0)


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
    server.close()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--klient":
        klient(sys.argv[2], sys.argv[3])
    else:
        main()
