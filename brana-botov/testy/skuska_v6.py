# -*- coding: utf-8 -*-
"""
Skusky opráv v6 po R7 k2 (kazda na v5 zlyha, na v6 prejde). Spustenie: python testy/skuska_v6.py

N1a  jadro: odvolanie potvrdene po overeni hlaviciek, ale pred zapisom, zapis zastavi (sprava, potvrdenie, uloha, akcia).
N1b  brana: odvolanie, ktore jadro nepotvrdilo, ostava v trvalom fronte, opakuje sa a zmaze sa az po potvrdeni.
"""
import asyncio, json, os, socket, subprocess, sys, tempfile, time

BALIK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BALIK)
POCTY = {"OK": 0, "ZLE": 0}


def bod(kod, popis, ok, detail=""):
    POCTY["OK" if ok else "ZLE"] += 1
    print("%s %s %s%s" % ("OK  " if ok else "ZLE ", kod, popis, "" if ok else "  <- %s" % (detail,)))


def skus(f):
    try:
        return f()
    except Exception as e:
        return "%s:%s" % (e.__class__.__name__, getattr(e, "kod", e))


def volny_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def n1a(tmp):
    import most
    u = most.UloziskoSqlite(os.path.join(tmp, "n1a.sqlite"))
    u.zapis_uroven("L1", "", ["p1"], [1])
    if hasattr(u, "zapis_povolenie"):
        u.zapis_rolu("plna", list(most.KATALOG_OPERACII))
        u.zapis_povolenie("bot-a", "L1", "plna", ["p1"])
    else:  # v5: identitu zalozi connect
        u.autorizuj({"uid": 1}, "connect", "L1", "bot-a", None)
    st = u.urovne()
    lvl = st["urovne"][0]["id"]
    idt = [i for i in st["identity"] if i["meno"] == "bot-a"][0]["id"]
    most.UloziskoSqlite.zapis_spravu(u, None, {"agentId": "vlastnik", "projectId": "p1", "threadId": "v1", "type": "question",
                                              "text": "otazka", "to": ["bot-a"]}, overuj=False)
    pid = "con_" + "c" * 16
    ja = u.over_kontext("bot-a", idt, "L1", lvl, pid, "1")          # hlavicky su v poriadku ...
    msg = u.neprecitane(ja, 5)[0][0]["id"]
    t_ok = skus(lambda: u.zapis_ulohu(ja, {"agentId": "bot-a", "projectId": "p1", "ownerAgentId": "bot-a", "title": "pred", "description": ""}))
    u.odvolaj_pripojenie(pid, 1)                                      # ... potom pride odvolanie, az potom zapis
    vys = [skus(lambda: u.zapis_spravu(ja, {"agentId": "bot-a", "projectId": "p1", "threadId": "v1", "type": "update", "text": "po",
                                            "to": ["vlastnik"], "replyToMessageId": msg})),
           skus(lambda: u.potvrd(ja, msg)),
           skus(lambda: u.zapis_ulohu(ja, {"agentId": "bot-a", "projectId": "p1", "ownerAgentId": "bot-a", "title": "po", "description": ""})),
           skus(lambda: u.zmen_ulohu(ja, t_ok[0] if isinstance(t_ok, tuple) else "task_x", "start", "x"))]
    bod("N1a", "[N1] odvolanie medzi overenim hlaviciek a zapisom: sprava, potvrdenie, uloha aj akcia odmietnute (pripojenie_odvolane)",
        isinstance(t_ok, tuple) and all(str(v).endswith("pripojenie_odvolane") for v in vys), [t_ok] + vys)


def n1b(tmp):
    # most a brana ako moduly; most bezi ako proces az v druhej faze
    p_most = volny_port()
    stav, token = os.path.join(tmp, "stav"), os.path.join(tmp, "most.token")
    os.environ.update(NEXUS_BRANA_URL="https://brana.skuska.test", NEXUS_BRANA_MOST="http://127.0.0.1:%d" % p_most,
                      NEXUS_BRANA_STAV=stav, NEXUS_BRANA_MOST_TOKEN_SUBOR=token)
    import brana_boti as B
    from ulozisko_brany import Ulozisko
    B.UL = Ulozisko(os.path.join(stav, "brana.sqlite"))
    if not hasattr(B, "dorucuj_odvolania"):
        bod("N1b", "[N1] trvaly front oznameni odvolani jadru (opakovanie, mazanie az po potvrdeni)", False, "v brane chyba front odvolani")
        return
    open(token, "w").write("t" * 40)
    pid = "con_" + "d" * 16
    with B.UL.transakcia() as db:
        db.execute("INSERT INTO cakajuce_odvolania (pripojenie, generacia, zalozene) VALUES (?, 3, ?)", (pid, time.time()))
    v1 = asyncio.run(B.dorucuj_odvolania())                            # jadro nebezi
    with B.UL.citaj() as db:
        r1 = dict(db.execute("SELECT * FROM cakajuce_odvolania WHERE pripojenie = ?", (pid,)).fetchone() or {})
    env = dict(os.environ, NEXUS_MOST_PORT=str(p_most), NEXUS_MOST_SQLITE=os.path.join(tmp, "most.sqlite"), NEXUS_MOST_TOKEN_SUBOR=token)
    p = subprocess.Popen([sys.executable, os.path.join(BALIK, "most.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", p_most), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        time.sleep(0.5)
        B.token_mosta = lambda: open(token).read().strip()            # most zapise vlastny token pri starte
        v2 = asyncio.run(B.dorucuj_odvolania())
    finally:
        p.terminate()
        p.wait(10)
    with B.UL.citaj() as db:
        r2 = db.execute("SELECT COUNT(*) FROM cakajuce_odvolania").fetchone()[0]
        aud = [json.loads(x["zaznam"]) for x in db.execute("SELECT zaznam FROM audit WHERE udalost = 'odvolanie-jadru' ORDER BY id")]
    import sqlite3
    with sqlite3.connect(os.path.join(tmp, "most.sqlite")) as m:
        g = m.execute("SELECT generacia FROM odvolania WHERE pripojenie = ?", (pid,)).fetchone()
    bod("N1b", "[N1] jadro nedostupne: odvolanie ostava vo fronte (pokus 1); jadro bezi: oznamene, z fronty zmazane, jadro ma generaciu",
        v1 == {pid: "neoznamene"} and r1.get("pokusov") == 1 and v2 == {pid: "oznamene"} and r2 == 0 and g == (3,)
        and [a["ok"] for a in aud] == [False, True], [v1, r1, v2, r2, g, aud])


def main():
    tmp = tempfile.mkdtemp(prefix="nexus-v6-")
    for f in (n1a, n1b):
        try:
            f(tmp)
        except Exception as e:
            bod(f.__name__.upper(), "skuska spadla", False, "%s: %s" % (e.__class__.__name__, e))
    print("SPOLU: OK %d, ZLE %d" % (POCTY["OK"], POCTY["ZLE"]))
    return 1 if POCTY["ZLE"] else 0


if __name__ == "__main__":
    sys.exit(main())
