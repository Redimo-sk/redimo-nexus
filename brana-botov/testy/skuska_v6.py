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


def _videl(u, ja):
    """Ako handler mostu: po uspesnom over_kontext zapise lastSeen (v6 osobitne, v transakcii s overenim odvolania
    podla R7 k3; v5 to robi over_kontext sam)."""
    if hasattr(u, "zaznamenaj_ucastnika"):
        u.zaznamenaj_ucastnika(ja)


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
    _videl(u, ja)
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


def _pripojenie(B, kod):
    """Platne pripojenie v ulozisku brany (stav nove, platne hodinu)."""
    import hashlib
    pid = "con_" + hashlib.sha256(kod.encode()).hexdigest()[:16]
    t = time.time()
    with B.UL.transakcia() as db:
        db.execute("INSERT INTO pripojenia (id, kod_hash, identita, identita_id, uroven, uroven_id, stav, generacia, plati_do, zalozene, zalozil, "
                   "zdroj_hash) VALUES (?, ?, 'bot-n2', 'idt_0000000000000001', 'L1', 'lvl_0000000000000001', 'nove', 1, ?, ?, '{}', ?)",
                   (pid, hashlib.sha256(kod.encode()).hexdigest(), t + 3600, t, hashlib.sha256(B.kanon(kod).encode()).hexdigest()))
    return pid


def n2a(tmp):
    """Na jednom pripojeni povolene SUBEZNE_PRIPOJENIE (2) pomalych poziadaviek; dalsia dostane 503 hned a jej telo sa necita."""
    import brana_boti as B
    kod = "K" * 43
    _pripojenie(B, kod)
    pustit = asyncio.Event()
    citane = {"n": 0}

    async def app(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    def poziadavka(i):
        odp = {}

        async def receive():
            citane["n"] += 1 if i == 3 else 0
            if i < 3:
                await pustit.wait()
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(m):
            if m["type"] == "http.response.start":
                odp["status"] = m["status"]
        scope = {"type": "http", "method": "POST", "path": "/p/%s/mcp" % kod, "raw_path": ("/p/%s/mcp" % kod).encode(),
                 "headers": [(b"host", b"brana.skuska.test"), (b"authorization", b"Bearer x"), (b"content-type", b"application/json")],
                 "client": ("198.51.100.%d" % (10 + i), 5000), "query_string": b""}
        return scope, receive, send, odp

    async def beh():
        s = B.Straz(app)
        ulohy, odp = [], []
        for i in (1, 2):
            sc, rc, sd, o = poziadavka(i)
            ulohy.append(asyncio.create_task(s(sc, rc, sd)))
            odp.append(o)
        await asyncio.sleep(0.2)
        sc, rc, sd, o3 = poziadavka(3)
        try:
            await asyncio.wait_for(s(sc, rc, sd), 2)
        except asyncio.TimeoutError:
            o3["status"] = "caka"
        pustit.set()
        await asyncio.wait_for(asyncio.gather(*ulohy, return_exceptions=True), 20)
        return o3.get("status"), citane["n"], getattr(s, "aktivne", None)
    st, n, akt = asyncio.run(beh())
    bod("N2a", "[N2] strop subeznosti na pripojeni pred citanim tela: 3. pomala poziadavka hned 503, telo neprecitane; po skonceni 0 aktivnych",
        st == 503 and n == 0 and akt == 0, [st, n, akt])


def n2b(tmp):
    """Okna su saturovane (pamat pod jednym klucom ohranicena) a pri plnej mape sa audit obmedzuje suhrnnym pocitadlom."""
    import brana_boti as B
    s = B.Straz(None)
    t = time.monotonic()
    for _ in range(20000):
        s.nezname.pridaj("203.0.113.1", t)
        s.zle.pridaj("p:con_x", t)
    dlzky = (len(s.nezname.d["203.0.113.1"]), len(s.zle.d["p:con_x"]))
    s2 = B.Straz(None)
    for i in range(s2.nezname.strop):
        s2.nezname.pridaj("k%d" % i, t)
    with B.UL.citaj() as db:
        pred = db.execute("SELECT COUNT(*) FROM audit WHERE udalost = 'straz'").fetchone()[0]

    async def odpoved(*a, **k):
        return None
    s2._odpoved = odpoved
    for i in range(50):
        asyncio.run(s2._mimo(None, True, "192.0.2.%d" % i, t))
    with B.UL.citaj() as db:
        po = db.execute("SELECT COUNT(*) FROM audit WHERE udalost = 'straz'").fetchone()[0]
    bod("N2b", "[N2] 20000 udalosti pod jednym klucom drzi najviac limit+1 casov; pri plnej mape najviac 5 auditov z 50 novych adries",
        dlzky[0] <= 6 and dlzky[1] <= max(B.ZLE_LIMIT, B.ZLE_PRIPOJENIE) + 1 and po - pred <= 5, [dlzky, po - pred])


def n2c(tmp):
    """Zdroj bez tokenu s vycerpanymi neuspechmi dostane 429 pred citanim tela (prijimaci limit pred telom)."""
    import brana_boti as B
    kod = "Z" * 43
    pid = _pripojenie(B, kod)
    citane = {"n": 0}
    odp = {}

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async def receive():
        citane["n"] += 1
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(m):
        if m["type"] == "http.response.start":
            odp["status"] = m["status"]
    s = B.Straz(app)
    t = time.monotonic()
    for _ in range(B.ZLE_LIMIT):
        s.zle.pridaj("pip:%s|198.51.100.99" % pid, t)
    scope = {"type": "http", "method": "POST", "path": "/p/%s/register" % kod, "raw_path": ("/p/%s/register" % kod).encode(),
             "headers": [(b"host", b"brana.skuska.test"), (b"content-type", b"application/json"), (b"content-length", b"2")],
             "client": ("198.51.100.99", 5000), "query_string": b""}
    asyncio.run(s(scope, receive, send))
    bod("N2c", "[N2] zdroj bez tokenu s vycerpanymi neuspechmi: 429 bez citania tela", odp.get("status") == 429 and citane["n"] == 0,
        [odp.get("status"), citane["n"]])


def n3(tmp):
    """/token: duplicitny resource, multipart a iny typ tela odmietne straz (400) skor, nez telo dostane SDK."""
    import brana_boti as B
    kod = "R" * 43
    _pripojenie(B, kod)
    volane = {"n": 0}

    async def app(scope, receive, send):
        volane["n"] += 1
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    def posli(telo, typ):
        odp = {}

        async def receive():
            return {"type": "http.request", "body": telo, "more_body": False}

        async def send(m):
            if m["type"] == "http.response.start":
                odp["status"] = m["status"]
        scope = {"type": "http", "method": "POST", "path": "/p/%s/token" % kod, "raw_path": ("/p/%s/token" % kod).encode(),
                 "headers": [(b"host", b"brana.skuska.test"), (b"content-type", typ), (b"content-length", str(len(telo)).encode())],
                 "client": ("198.51.100.77", 5000), "query_string": b""}
        asyncio.run(B.Straz(app)(scope, receive, send))
        return odp.get("status")
    spravny = B.kanon(kod)
    zle = [posli(("grant_type=refresh_token&refresh_token=x&resource=%s&resource=https://cudzi.test/mcp" % spravny).encode(),
                 b"application/x-www-form-urlencoded"),
           posli(b'--h\r\nContent-Disposition: form-data; name="grant_type"\r\n\r\nrefresh_token\r\n--h--\r\n', b"multipart/form-data; boundary=h"),
           posli(b'{"grant_type":"refresh_token"}', b"application/json"),
           posli(b"grant_type=refresh_token&client_id=a&client_id=b", b"application/x-www-form-urlencoded")]
    n_zle = volane["n"]
    dobre = posli(("grant_type=refresh_token&refresh_token=x&resource=%s" % spravny).encode(), b"application/x-www-form-urlencoded; charset=UTF-8")
    bod("N3", "[N3] /token: dvojity resource, multipart, JSON aj dvojity client_id -> 400 pred SDK; jednoznacny formular ide dalej",
        zle == [400] * 4 and n_zle == 0 and dobre == 200 and volane["n"] == 1, [zle, n_zle, dobre, volane["n"]])


def n4(tmp):
    """Spotrebovany RT: cudzi klient ho nenacita ani nim nezrusi seriu; revokacia spotrebovaneho RT vlastnym klientom
    zrusi zivu seriu; opakovanie tym istym klientom seriu zrusi (ocakavane)."""
    from types import SimpleNamespace
    from mcp.server.auth.provider import RefreshToken, TokenError
    import brana_boti as B
    kod = "N" * 43
    pid = _pripojenie(B, kod)
    with B.UL.transakcia() as db:
        db.execute("UPDATE pripojenia SET stav = 'spojene' WHERE id = ?", (pid,))
    zn = B.PRIPOJENIE.set({"id": pid, "kod": kod, "ip": "198.51.100.5", "kanon": B.kanon(kod)})
    A, Bk = SimpleNamespace(client_id="nxc_a"), SimpleNamespace(client_id="nxc_b")

    def vydaj():
        with B.UL.transakcia() as db:
            r = db.execute("SELECT * FROM pripojenia WHERE id = ?", (pid,)).fetchone()
            return B.OAUTH._vydaj(db, r, "nxc_a", ["mcp"])

    def seria_zije(s):
        with B.UL.citaj() as db:
            return db.execute("SELECT COUNT(*) FROM tokeny WHERE seria = ?", (s,)).fetchone()[0]

    def rotuj(rt):
        o = asyncio.run(B.OAUTH.load_refresh_token(A, rt))
        return asyncio.run(B.OAUTH.exchange_refresh_token(A, o, ["mcp"]))
    try:
        (t0, s0) = vydaj()
        rotuj(t0.refresh_token)                                   # t0 je spotrebovany, seria s0 zije s novymi tokenmi
        zije_pred = seria_zije(s0)
        cudzi_load = asyncio.run(B.OAUTH.load_refresh_token(Bk, t0.refresh_token))
        try:
            asyncio.run(B.OAUTH.exchange_refresh_token(Bk, RefreshToken(token=t0.refresh_token, client_id="nxc_b", scopes=["mcp"]), ["mcp"]))
            cudzi_ex = "prijate"
        except TokenError as e:
            cudzi_ex = e.error
        zije_po_cudzom = seria_zije(s0)
        (t1, s1) = vydaj()
        rotuj(t1.refresh_token)
        asyncio.run(B.OAUTH.revoke_token(RefreshToken(token=t1.refresh_token, client_id="nxc_a", scopes=["mcp"])))
        zije_po_revokacii = seria_zije(s1)
        try:
            rotuj(t0.refresh_token)
            vlastny = "prijate"
        except TokenError as e:
            vlastny = e.error
        zije_po_vlastnom = seria_zije(s0)
    finally:
        B.PRIPOJENIE.reset(zn)
    bod("N4", "[N4] spotrebovany RT: cudzi klient nenacita (None) ani nezrusi seriu; revokacia vlastnym klientom zrusi zivu seriu; "
        "opakovanie vlastnym klientom zrusi seriu",
        cudzi_load is None and cudzi_ex == "invalid_grant" and zije_pred > 0 and zije_po_cudzom == zije_pred and zije_po_revokacii == 0
        and vlastny == "invalid_grant" and zije_po_vlastnom == 0,
        ["nacitane" if cudzi_load is not None else None, cudzi_ex, zije_pred, zije_po_cudzom, zije_po_revokacii, vlastny, zije_po_vlastnom])


MSG_OK = {"id": "msg_11111111-1111-1111-1111-111111111111", "agentId": "vlastnik", "sessionId": None, "projectId": "p1", "threadId": "v1",
          "type": "question", "subject": None, "text": "x", "replyToMessageId": None, "to": ["bot-a"], "createdAt": "2026-12-07T22:00:00+00:00"}
TASK_OK = {"id": "task_22222222-2222-2222-2222-222222222222", "projectId": "p1", "ownerAgentId": "bot-a", "creatorAgentId": "bot-a", "title": "t",
           "description": "", "status": "accepted", "acceptedAt": None, "createdAt": "2026-12-07T22:00:00+00:00",
           "updatedAt": "2026-12-07T22:00:00+00:00", "history": []}


def _vysledok(volanie):
    try:
        asyncio.run(volanie())
        return "prijate"
    except Exception as e:
        return getattr(e, "kod", e.__class__.__name__)


def n6(tmp):
    """Odpovede mosta podla schem: chybajuci kurzor, zly typ pola, cas bez pasma a neplatny cas, replayed nie bool, chybajuce
    ok, ACK s ok false a uloha so zlym stavom su neplatna_odpoved; spravna odpoved prejde."""
    import brana_boti as B
    akt = {"f": None}

    async def hub(metoda, cesta, telo=None, idem=None):
        return json.loads(json.dumps(akt["f"](metoda, cesta)))
    stare = (B.hub, B.ja, B.boti, B.ciel_spravy)
    B.hub, B.ja, B.boti, B.ciel_spravy = hub, (lambda: "bot-a"), (lambda: {"dispecer": "", "boti": {"b1": {}}}), (lambda m: "")

    def pripad(f, volanie):
        akt["f"] = f
        return _vysledok(volanie)
    inbox = lambda: B.hub_inbox.__wrapped__(limit=20)
    send = lambda: B.hub_send.__wrapped__(bot="b1", to=["vlastnik"], project="p1", text="x", thread="v1")
    try:
        v = {
            "kontrola": pripad(lambda m, c: {"messages": [MSG_OK], "nextCursor": None, "nextCheckSeconds": 900}, inbox),
            "bez_kurzora": pripad(lambda m, c: {"messages": [MSG_OK], "nextCheckSeconds": 900}, inbox),
            "agentId_cislo": pripad(lambda m, c: {"messages": [dict(MSG_OK, agentId=5)], "nextCursor": None, "nextCheckSeconds": 900}, inbox),
            "cas_bez_pasma": pripad(lambda m, c: {"messages": [dict(MSG_OK, createdAt="2026-12-07T22:00:00")], "nextCursor": None,
                                                   "nextCheckSeconds": 900}, inbox),
            "cas_neplatny": pripad(lambda m, c: {"messages": [dict(MSG_OK, createdAt="vcera vecer")], "nextCursor": None,
                                                  "nextCheckSeconds": 900}, inbox),
            "replayed_text": pripad(lambda m, c: {"ok": True, "messageId": MSG_OK["id"], "replayed": "nie"}, send),
            "bez_ok": pripad(lambda m, c: {"messageId": MSG_OK["id"], "replayed": False}, send),
            "ack_ok_false": pripad(lambda m, c: {"message": MSG_OK} if m == "GET" else {"ok": False},
                                   lambda: B.hub_ack.__wrapped__(bot="b1", message_id=MSG_OK["id"])),
            "uloha_stav_cislo": pripad(lambda m, c: {"task": dict(TASK_OK, status=5)}, lambda: B.task_get.__wrapped__(task_id=TASK_OK["id"])),
        }
    finally:
        B.hub, B.ja, B.boti, B.ciel_spravy = stare
    bod("N6", "[N6/R15] odpovede mosta podla schem: spravna prejde; kurzor, typy, cas s pasmom, replayed, ok a uloha inak neplatna_odpoved",
        v["kontrola"] == "prijate" and all(x == "neplatna_odpoved" for k, x in v.items() if k != "kontrola"), v)


def _maly_server(odpovedaj):
    """HTTP server na sokete (jedno spojenie naraz): precita hlavicky a telo, odpovedaj(cesta, soket) zapise odpoved."""
    import threading
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    s.listen(8)

    def beh():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            try:
                data = b""
                while b"\r\n\r\n" not in data:
                    k = c.recv(65536)
                    if not k:
                        break
                    data += k
                hlava, _, telo = data.partition(b"\r\n\r\n")
                riadky = hlava.split(b"\r\n")
                dl = 0
                for h in riadky[1:]:
                    if h.lower().startswith(b"content-length:"):
                        dl = int(h.split(b":", 1)[1])
                while len(telo) < dl:
                    k = c.recv(65536)
                    if not k:
                        break
                    telo += k
                odpovedaj(riadky[0].decode().split(" ")[1], c)
            except OSError:
                pass
            finally:
                c.close()
    threading.Thread(target=beh, daemon=True).start()
    return s


def n7(tmp):
    """Brana: velka odpoved sa prestane citat hned po strope; 201 a kompresia su neplatna_odpoved; potvrdenie odvolania
    s ok false nie je oznamenie. Most: stranky inboxu, vlakna aj uloh obmedzene bajtmi s kurzorom, nic sa nestrati."""
    import gzip
    import brana_boti as B
    poslane = {"bajty": 0}
    VELKA = 64 * 1024 * 1024

    def odpovedaj(cesta, c):
        if cesta == "/velka":
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
            kus = b" " * 65536
            while poslane["bajty"] < VELKA:
                c.sendall(kus)
                poslane["bajty"] += len(kus)
            return
        if cesta == "/api/levels/authorize":
            st, telo, hl = 201, json.dumps({"allowed": True, "level": {"id": "lvl_1", "name": "L1"}, "identity": {"id": "idt_1", "name": "bot-a"}}).encode(), b""
        elif cesta == "/api/connections/revoke":
            st, telo, hl = 200, b'{"ok": false}', b""
        else:   # /gzip
            st, telo, hl = 200, gzip.compress(b'{"ok": true}'), b"Content-Encoding: gzip\r\n"
        c.sendall(b"HTTP/1.1 %d X\r\nContent-Type: application/json\r\nContent-Length: %d\r\n%sConnection: close\r\n\r\n" % (st, len(telo), hl) + telo)
    s = _maly_server(odpovedaj)
    stare = (B.HUB_URL, B.MAX_ODPOVED_MOSTA, B.token_mosta)
    B.HUB_URL, B.MAX_ODPOVED_MOSTA, B.token_mosta = "http://127.0.0.1:%d" % s.getsockname()[1], 256 * 1024, (lambda: "t" * 40)
    try:
        velka = _vysledok(lambda: B._poziadavka_mosta("GET", "/velka", {}))
        time.sleep(0.5)
        precitane = poslane["bajty"]
        a201 = _vysledok(lambda: B.jadro_autorizuj({"uid": 1}, "connect", "L1", "bot-a"))
        odv = asyncio.run(B.jadro_odvolanie("con_" + "e" * 16, 2))
        gz = _vysledok(lambda: B._poziadavka_mosta("GET", "/gzip", {}))
    finally:
        B.HUB_URL, B.MAX_ODPOVED_MOSTA, B.token_mosta = stare
        s.close()
    bod("N7a", "[N7/N6] brana: odpoved nad stropom prerusena pocas citania (most neposlal ani polovicu), 201 a kompresia neplatna_odpoved, "
        "odvolanie s ok false neoznamene",
        velka == "neplatna_odpoved" and precitane < VELKA // 2 and a201 == "neplatna_odpoved" and odv == "neoznamene" and gz == "neplatna_odpoved",
        [velka, precitane, a201, odv, gz])

    import most
    u = most.UloziskoSqlite(os.path.join(tmp, "n7.sqlite"))
    u.zapis_uroven("L1", "", ["p1"], [1])
    if hasattr(u, "zapis_povolenie"):
        u.zapis_rolu("plna", list(most.KATALOG_OPERACII))
        u.zapis_povolenie("bot-a", "L1", "plna", ["p1"])
    else:
        u.autorizuj({"uid": 1}, "connect", "L1", "bot-a", None)
    st = u.urovne()
    lvl = st["urovne"][0]["id"]
    idt = [i for i in st["identity"] if i["meno"] == "bot-a"][0]["id"]
    for i in range(6):
        most.UloziskoSqlite.zapis_spravu(u, None, {"agentId": "vlastnik", "projectId": "p1", "threadId": "v1", "type": "update",
                                                  "text": ("%d" % i) * (300 * 1024), "to": ["bot-a"]}, overuj=False)
    ja = u.over_kontext("bot-a", idt, "L1", lvl, "con_" + "f" * 16, "1")
    _videl(u, ja)
    for i in range(6):
        u.zapis_ulohu(ja, {"agentId": "bot-a", "projectId": "p1", "ownerAgentId": "bot-a", "title": "u%d" % i, "description": "d" * (300 * 1024)})
    most.MAX_STRANA = 1024 * 1024

    def strany(f):
        ids, kurzor, pocty = [], None, []
        for _ in range(5):
            r = f(kurzor)
            if not isinstance(r, tuple):
                return [len(r)], ids
            polozky, kurzor = r
            pocty.append(len(polozky))
            ids += [p["id"] for p in polozky]
            if not kurzor:
                break
        return pocty, ids
    try:
        p_in, i_in = strany(lambda k: u.neprecitane(ja, 20, k))
        p_vl, i_vl = strany(lambda k: u.vlakno(ja, "p1", "v1", 30, k) if k else u.vlakno(ja, "p1", "v1", 30))
        p_ul, i_ul = strany(lambda k: u.ulohy(ja, None, "p1", 500, k) if k else u.ulohy(ja, None, "p1", 500))
    finally:
        most.MAX_STRANA = 4 * 1024 * 1024
    bod("N7b", "[N7] most: inbox, vlakno aj ulohy po 3 objektoch po 300 KiB pri strope 1 MiB, kurzor dalej, 6 roznych bez straty",
        p_in == [3, 3] and p_vl == [3, 3] and p_ul == [3, 3] and len(set(i_in)) == len(set(i_vl)) == len(set(i_ul)) == 6,
        [p_in, p_vl, p_ul, len(set(i_in)), len(set(i_vl)), len(set(i_ul))])


def _beh(volanie):
    try:
        return asyncio.run(volanie())
    except Exception as e:
        return "%s:%s" % (e.__class__.__name__, getattr(e, "kod", e))


def r12(tmp):
    """Jadro zapise audit vysledku zapisu s id operacie brany v tej istej transakcii (aj opakovanie); brana neda tajny
    retazec zo smerovacieho pola do auditu, overene id a zname hodnoty ano."""
    import sqlite3, uuid
    import most
    import brana_boti as B
    u = most.UloziskoSqlite(os.path.join(tmp, "r12.sqlite"))
    u.zapis_uroven("L1", "", ["p1"], [1])
    if hasattr(u, "zapis_povolenie"):
        u.zapis_rolu("plna", list(most.KATALOG_OPERACII))
        u.zapis_povolenie("bot-a", "L1", "plna", ["p1"])
    else:
        u.autorizuj({"uid": 1}, "connect", "L1", "bot-a", None)
    st = u.urovne()
    lvl = st["urovne"][0]["id"]
    idt = [i for i in st["identity"] if i["meno"] == "bot-a"][0]["id"]
    most.UloziskoSqlite.zapis_spravu(u, None, {"agentId": "vlastnik", "projectId": "p1", "threadId": "v1", "type": "question",
                                              "text": "otazka", "to": ["bot-a"]}, overuj=False)
    op = str(uuid.uuid4())
    zapisy = "bez id operacie"
    try:
        ja = u.over_kontext("bot-a", idt, "L1", lvl, "con_" + "a" * 16, "1", op)
        _videl(u, ja)
    except TypeError:
        ja = None
    if ja:
        telo = {"agentId": "bot-a", "projectId": "p1", "threadId": "v1", "type": "update", "text": "r12", "to": ["vlastnik"]}
        mid, _ = u.zapis_spravu(ja, telo, "kluc-r12-0001")
        u.zapis_spravu(ja, telo, "kluc-r12-0001")
        zapisy = u.audit_operacie(op) == [("sprava", mid, False), ("sprava", mid, True)]
    tajne = "tajne_" + "Q" * 40
    a = json.dumps(B.args_audit({"project": tajne, "thread": tajne, "to": [tajne], "message_id": MSG_OK["id"], "type": "update", "action": "accept"}))
    bod("R12", "[R12/R3] jadro: audit vysledku zapisu s id operacie (zapis aj opakovanie); brana: tajny retazec v projekte, vlakne "
        "a adresatovi nejde do auditu, id spravy a zname hodnoty ano",
        zapisy is True and tajne not in a and MSG_OK["id"] in a and '"update"' in a and '"accept"' in a, [zapisy, a[:300]])


def r13(tmp):
    """Porucha zapisu auditu po uspesnom zapise: nastroj vrati uspech s audit = odlozeny, udalost sa neskor doplni."""
    import brana_boti as B

    async def hub(metoda, cesta, telo=None, idem=None):
        return {"ok": True, "messageId": MSG_OK["id"], "replayed": False}
    k = {"identita": "bot-a", "identita_id": "idt_0000000000000001", "uroven_id": "lvl_0000000000000001", "generacia": 1, "klient": "nxc_a"}
    stare = (B.hub, B.ja, B.boti, B.over_pripojenie)
    povodny = B.UL.audit
    pokazeny = {"n": 0}

    def audit(*a, **kw):
        if pokazeny["n"] < 1:
            pokazeny["n"] += 1
            raise OSError("disk plny")
        return povodny(*a, **kw)
    B.hub, B.ja, B.boti, B.over_pripojenie = hub, (lambda: "bot-a"), (lambda: {"dispecer": "", "boti": {"b1": {}}}), (lambda k_=None: k)
    B.UL.audit = audit
    try:
        r = _beh(lambda: B.hub_send(bot="b1", to=["vlastnik"], project="p1", text="x", thread="v1"))
        doplnene = B.dopln_audit() if hasattr(B, "dopln_audit") else 0
    finally:
        B.hub, B.ja, B.boti, B.over_pripojenie = stare
        del B.UL.audit
    with B.UL.citaj() as db:
        aud = [json.loads(x["zaznam"]) for x in db.execute("SELECT zaznam FROM audit WHERE udalost = 'nastroj' ORDER BY id DESC LIMIT 1")]
    bod("R13", "[R13] porucha auditu po uspesnom zapise: vysledok ostane (odoslane, audit = odlozeny), udalost sa doplni s odlozene_s",
        isinstance(r, dict) and r.get("odoslane") == MSG_OK["id"] and r.get("audit") == "odlozeny" and doplnene == 1
        and bool(aud) and aud[0].get("nastroj") == "hub_send" and aud[0].get("ok") is True and "odlozene_s" in aud[0], [r, doplnene, aud[:1]])


def r3(tmp):
    """Ziadny zaznam logu (vsetky loggery na urovniach, ktore brana naozaj vypisuje) neobsahuje tajny retazec z cesty
    k mostu (vlakno), z cesty brany (kod adresy), z hlavicky Authorization ani z query."""
    import logging
    import httpx
    import brana_boti as B
    tajne = "tajne_" + "R" * 40
    zachytene = []

    class Zachyt(logging.Handler):
        def emit(self, rec):
            try:
                zachytene.append("%s %s %s" % (rec.name, rec.getMessage(), rec.exc_text or ""))
            except Exception:
                zachytene.append("%s %s %s" % (rec.name, rec.msg, rec.args))
    h = Zachyt(level=logging.DEBUG)
    koren = logging.getLogger()
    koren.addHandler(h)

    def odpovedaj(cesta, c):
        telo = b'{"messages": [], "olderCursor": null}'
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(telo) + telo)
    s = _maly_server(odpovedaj)
    stare = (B.HUB_URL, B.token_mosta)
    B.HUB_URL, B.token_mosta = "http://127.0.0.1:%d" % s.getsockname()[1], (lambda: "t" * 40)

    async def brana():
        app = B.Straz(B.mcp.streamable_http_app())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5000)), base_url="https://brana.skuska.test") as c:
            await c.get("/p/%s/mcp" % ("T" * 43), headers={"authorization": "Bearer " + tajne})
            await c.post("/p/%s/token" % ("T" * 43), data={"code": tajne, "grant_type": "authorization_code"})
            await c.get("/p/%s/authorize?code=%s&state=%s" % ("T" * 43, tajne, tajne))
            await c.get("/%s?x=%s" % (tajne, tajne), headers={"cookie": "s=" + tajne})
    try:
        most = _vysledok(lambda: B._poziadavka_mosta("GET", "/api/messages?thread=%s&project=p1&limit=5" % tajne, {}))
        vstup = _vysledok(brana)
    finally:
        B.HUB_URL, B.token_mosta = stare
        koren.removeHandler(h)
        s.close()
    uniky = [z[:160] for z in zachytene if tajne in z or "T" * 43 in z]
    bod("R3", "[R3] cesta k mostu, kod adresy v ceste brany, Authorization, query aj cookie: v zaznamoch logu ani raz",
        most == "prijate" and vstup == "prijate" and not uniky, [most, vstup, len(zachytene), uniky[:3]])


def n5(tmp):
    """Dve nezavisle instancie uloziska (ako dva procesy mosta) zapisu sucasne s tym istym klucom idempotencie: obe
    vratia to iste id, prave jedna ako opakovanie, ziadna chyba (BEGIN IMMEDIATE pred citanim idempotencie)."""
    import threading
    import most
    cesta = os.path.join(tmp, "n5.sqlite")
    a = most.UloziskoSqlite(cesta)
    a.zapis_uroven("L1", "", ["p1"], [1])
    if hasattr(a, "zapis_povolenie"):
        a.zapis_rolu("plna", list(most.KATALOG_OPERACII))
        a.zapis_povolenie("bot-n5", "L1", "plna", ["p1"])
    else:
        a.autorizuj({"uid": 1}, "connect", "L1", "bot-n5", None)
    most.UloziskoSqlite.zapis_spravu(a, None, {"agentId": "vlastnik", "projectId": "p1", "threadId": "v5", "type": "question",
                                              "text": "zaciatok", "to": ["bot-n5"]}, overuj=False)
    b = most.UloziskoSqlite(cesta)
    st = a.urovne()
    lvl, idt = st["urovne"][0]["id"], [i for i in st["identity"] if i["meno"] == "bot-n5"][0]["id"]
    povodne = most.UloziskoSqlite._idem

    def pomaly(self, db, ja, idem, druh, telo):
        v = povodne(self, db, ja, idem, druh, telo)
        time.sleep(0.4)          # okno medzi citanim idempotencie a zapisom
        return v
    most.UloziskoSqlite._idem = pomaly
    vys, bariera = [None, None], threading.Barrier(2)

    def zapis(i, u):
        ja = u.over_kontext("bot-n5", idt, "L1", lvl, "con_" + "e" * 16, "1")
        _videl(u, ja)
        bariera.wait()
        try:
            vys[i] = u.zapis_spravu(ja, {"agentId": "bot-n5", "projectId": "p1", "threadId": "v5", "type": "update", "text": "rovnaky",
                                         "to": ["vlastnik"]}, "kluc-n5-0001")
        except Exception as e:
            vys[i] = "%s:%s" % (e.__class__.__name__, getattr(e, "kod", e))
    try:
        vl = [threading.Thread(target=zapis, args=(0, a)), threading.Thread(target=zapis, args=(1, b))]
        [x.start() for x in vl]
        [x.join(30) for x in vl]
    finally:
        most.UloziskoSqlite._idem = povodne
    ok = all(isinstance(v, tuple) for v in vys) and vys[0][0] == vys[1][0] and sorted(v[1] for v in vys) == [False, True]
    bod("N5", "[N5] dve instancie uloziska, ten isty kluc sucasne: rovnake id, prave jedno opakovanie, bez chyby", ok, vys)


def main():
    tmp = tempfile.mkdtemp(prefix="nexus-v6-")
    # nastavenie brany pred prvym importom brana_boti (moduly citaju prostredie pri importe)
    os.environ.update(NEXUS_BRANA_MAX_KLUCOV="100", NEXUS_BRANA_SUBEZNE_PRIPOJENIE="2", NEXUS_BRANA_SUBEZNE="50")
    for f in (n1a, n1b, n2a, n2b, n2c, n3, n4, n5, n6, n7, r12, r13, r3):
        try:
            f(tmp)
        except Exception as e:
            bod(f.__name__.upper(), "skuska spadla", False, "%s: %s" % (e.__class__.__name__, e))
    print("SPOLU: OK %d, ZLE %d" % (POCTY["OK"], POCTY["ZLE"]))
    return 1 if POCTY["ZLE"] else 0


if __name__ == "__main__":
    sys.exit(main())
