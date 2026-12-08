# -*- coding: utf-8 -*-
"""
Skuska dvoch cielenych oprav R7 k3 (Codex, posudok-v6-303edfd.md ed175870). Na 303edfd zlyha, po oprave prejde.

K1 prevzatie po odvolani: odvolanie potvrdene medzi overenim hlaviciek a citanim schranky -> 403 pripojenie_odvolane,
   ziadne nove 'prevzate'.
K2 subeh: citanie schranky v slucke, pisatel pridava spravy, tretie vlakno odvola pripojenie; po potvrdeni odvolania
   nevznikne ziadne nove prevzatie (prevzate > cas potvrdenia = 0).
K3 zapis ucastnika (lastSeen) po odvolani -> odmietnute, lastSeen sa nezmeni.
I1 suchy beh odmietne identitu inej urovne rovnako ako zapis.
I2 import so zmenou roly a chybnym neskorsim riadkom: odtlacok vsetkych rol a vazieb sa nezmeni.
I3 import so zmenou roly, ked zlyha zapis druhej vazby (vlozena porucha): odtlacok sa nezmeni (jedna transakcia).
I4 dobry import so zmenou roly zapise rolu aj obe vazby naraz.

Spustenie: python testy/skuska_r7k3.py
"""
import hashlib, json, os, sys, tempfile, threading, time

BALIK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BALIK)
import most  # noqa: E402

POCTY = {"OK": 0, "ZLE": 0}


def bod(kod, popis, ok, detail=""):
    POCTY["OK" if ok else "ZLE"] += 1
    print("%s %s %s%s" % ("OK  " if ok else "ZLE ", kod, popis, "" if ok else "  <- %s" % (detail,)))


def skus(f):
    try:
        return f()
    except Exception as e:  # skuska ma hlasit chybu, nie spadnut
        return "%s: %s" % (e.__class__.__name__, getattr(e, "kod", "") or e)


def odtlacok(u):
    p = u.povolenia()
    roly = sorted((k, tuple(v)) for k, v in p["roly"].items())
    vazby = sorted((x["identita"], x["uroven"], x["rola"], x["projekt"], x["zdroj"]) for x in p["povolenia"])
    return hashlib.sha256(json.dumps([roly, vazby]).encode()).hexdigest()[:16]


def priprav(tmp, meno):
    u = most.UloziskoSqlite(os.path.join(tmp, meno + ".sqlite"))
    u.zapis_uroven("L0+", "", ["1", "2"], [4242])
    u.zapis_uroven("D0", "", ["3"], [4242])
    u.zapis_rolu("plna", list(most.KATALOG_OPERACII))
    u.zapis_rolu("dispecer", ["spravy.citat", "spravy.pisat", "pripojenie.connect"])
    return u


def ja_bota(u, meno, pid):
    st = u.urovne()
    lvl = {x["meno"]: x["id"] for x in st["urovne"]}["L0+"]
    idt = [i for i in st["identity"] if i["meno"] == meno][0]["id"]
    return u.over_kontext(meno, idt, "L0+", lvl, pid, "1")


def prevzate(cesta, meno):
    import sqlite3
    with sqlite3.connect(cesta) as c:
        return sorted(r[0] for r in c.execute("SELECT prevzate FROM dorucenia WHERE prijemca = ? AND prevzate IS NOT NULL", (meno,)))


def vloz(u, text, komu="bot-a"):
    most.UloziskoSqlite.zapis_spravu(u, None, {"agentId": "vlastnik", "projectId": "1", "threadId": "v1", "type": "question",
                                              "text": text, "to": [komu]}, overuj=False)


def main():
    tmp = tempfile.mkdtemp(prefix="nexus-r7k3-")

    # K1 odvolanie medzi overenim a citanim schranky
    u = priprav(tmp, "k1")
    u.zapis_povolenie("bot-a", "L0+", "plna", ["1"])
    vloz(u, "prva")
    pid = "con_" + "1" * 16
    ja = ja_bota(u, "bot-a", pid)
    u.odvolaj_pripojenie(pid, 1)
    r = skus(lambda: u.neprecitane(ja, 10))
    bod("K1", "citanie schranky po potvrdenom odvolani: pripojenie_odvolane, ziadne prevzatie",
        "pripojenie_odvolane" in str(r) and prevzate(os.path.join(tmp, "k1.sqlite"), "bot-a") == [], [r])

    # K2 subeh: citatel, pisatel a odvolanie
    u = priprav(tmp, "k2")
    u.zapis_povolenie("bot-a", "L0+", "plna", ["1"])
    pid = "con_" + "2" * 16
    ja = ja_bota(u, "bot-a", pid)
    stop, chyby, precitane = threading.Event(), [], [0]

    def citatel():
        while not stop.is_set():
            try:
                precitane[0] += len(u.neprecitane(ja, 5)[0])
            except most.Odmietnute as e:
                if e.kod != "pripojenie_odvolane":
                    chyby.append(e.kod)
            except Exception as e:  # noqa: BLE001
                chyby.append(repr(e))

    def pisatel():
        i = 0
        while not stop.is_set():
            vloz(u, "s%d" % i)
            i += 1
    vl = [threading.Thread(target=citatel), threading.Thread(target=citatel), threading.Thread(target=pisatel)]
    for t in vl:
        t.start()
    time.sleep(0.6)
    u.odvolaj_pripojenie(pid, 1)
    potvrdene = most.teraz()           # odvolanie je potvrdene (transakcia skoncila)
    time.sleep(0.6)
    stop.set()
    for t in vl:
        t.join()
    po = [x for x in prevzate(os.path.join(tmp, "k2.sqlite"), "bot-a") if x > potvrdene]
    bod("K2", "subeh citania, zapisu a odvolania: po potvrdeni odvolania ziadne nove prevzatie",
        not chyby and precitane[0] > 0 and po == [], [chyby[:3], precitane[0], len(po)])

    # K3 zapis ucastnika po odvolani
    u = priprav(tmp, "k3")
    u.zapis_povolenie("bot-a", "L0+", "plna", ["1"])
    pid = "con_" + "3" * 16
    ja = ja_bota(u, "bot-a", pid)
    u.odvolaj_pripojenie(pid, 1)
    r = skus(lambda: u.zaznamenaj_ucastnika(ja))
    import sqlite3
    with sqlite3.connect(os.path.join(tmp, "k3.sqlite")) as c:
        ls = c.execute("SELECT lastSeen FROM ucastnici WHERE id = 'bot-a'").fetchone()
    bod("K3", "zapis ucastnika (lastSeen) po odvolani: odmietnuty, nic nezapisane", "pripojenie_odvolane" in str(r) and ls is None, [r, ls])

    # I1 suchy beh: identita inej urovne
    u = priprav(tmp, "i1")
    u.zapis_povolenie("calliope", "D0", "dispecer", ["3"])
    sub = os.path.join(tmp, "i1.json")
    json.dump({"roly": {}, "povolenia": [{"identita": "calliope", "uroven": "L0+", "rola": "dispecer", "projekty": ["1"]}]},
              open(sub, "w", encoding="utf-8"))
    pred = odtlacok(u)
    s = skus(lambda: most.nacitaj_povolenia(u, sub, suchy=True, zname={"calliope"}))
    z = skus(lambda: most.nacitaj_povolenia(u, sub, zname={"calliope"}))
    bod("I1", "suchy beh aj zapis odmietnu identitu inej urovne, nic sa nezmeni",
        "inej urovni" in str(s) and "inej urovni" in str(z) and odtlacok(u) == pred, [s, z])

    # I2 zmena roly + chybny neskorsi riadok (rozpor v subore)
    u = priprav(tmp, "i2")
    u.zapis_povolenie("calliope", "L0+", "dispecer", ["1"])
    pred = odtlacok(u)
    sub = os.path.join(tmp, "i2.json")
    json.dump({"roly": {"dispecer": list(most.KATALOG_OPERACII)},
               "povolenia": [{"identita": "calliope", "uroven": "L0+", "rola": "dispecer", "projekty": ["1"]},
                             {"identita": "calliope", "uroven": "D0", "rola": "dispecer", "projekty": ["3"]}]},
              open(sub, "w", encoding="utf-8"))
    z = skus(lambda: most.nacitaj_povolenia(u, sub, zname={"calliope"}))
    bod("I2", "zmena roly a chybny neskorsi riadok: odtlacok rol aj vazieb sa nezmeni", "inej urovni" in str(z) and odtlacok(u) == pred,
        [z, pred, odtlacok(u)])

    # I3 zmena roly, porucha pri zapise druhej vazby
    u = priprav(tmp, "i3")
    u.zapis_povolenie("calliope", "L0+", "dispecer", ["1"])
    pred = odtlacok(u)
    sub = os.path.join(tmp, "i3.json")
    json.dump({"roly": {"dispecer": list(most.KATALOG_OPERACII)},
               "povolenia": [{"identita": "calliope", "uroven": "L0+", "rola": "dispecer", "projekty": ["1"]},
                             {"identita": "claude-code-vlastnik", "uroven": "L0+", "rola": "plna", "projekty": ["1"]}]},
              open(sub, "w", encoding="utf-8"))
    povodna, n = u._uloz_povolenie if hasattr(u, "_uloz_povolenie") else u.zapis_povolenie, [0]
    meno_metody = "_uloz_povolenie" if hasattr(u, "_uloz_povolenie") else "zapis_povolenie"

    def porucha(*a, **k):
        n[0] += 1
        if n[0] == 2:
            raise ValueError("vlozena porucha druhej vazby")
        return povodna(*a, **k)
    setattr(u, meno_metody, porucha)
    z = skus(lambda: most.nacitaj_povolenia(u, sub, zname={"calliope", "claude-code-vlastnik"}))
    setattr(u, meno_metody, povodna)
    bod("I3", "zmena roly, porucha pri druhej vazbe: cely import sa vrati, odtlacok sa nezmeni",
        "vlozena porucha" in str(z) and odtlacok(u) == pred, [z, pred, odtlacok(u)])

    # I4 dobry import zapise vsetko naraz
    z = skus(lambda: most.nacitaj_povolenia(u, sub, zname={"calliope", "claude-code-vlastnik"}))
    p = u.povolenia()
    bod("I4", "dobry import zapise zmenenu rolu aj obe vazby",
        z == 0 and p["roly"]["dispecer"] == sorted(most.KATALOG_OPERACII)
        and {x["identita"] for x in p["povolenia"]} == {"calliope", "claude-code-vlastnik"}, [z, p["roly"].get("dispecer")])

    print("SPOLU: OK %d, ZLE %d" % (POCTY["OK"], POCTY["ZLE"]))
    return 1 if POCTY["ZLE"] else 0


if __name__ == "__main__":
    sys.exit(main())
