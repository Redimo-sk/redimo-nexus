# -*- coding: utf-8 -*-
"""
Skuska zoznamu povoleni jadra (v6): identita -> id urovne -> rola -> operacie; neznama vazba = zamietnutie.
Na v5 zlyha (v5 zoznam povoleni nema: connect zalozi neznamu identitu a kazda identita smie vsetky operacie bota).

Spustenie: python testy/skuska_povolenia.py   (potrebuje starlette a httpx z requirements.txt)
"""
import json, os, sys, tempfile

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
        return "%s: %s" % (e.__class__.__name__, e)


def main():
    tmp = tempfile.mkdtemp(prefix="nexus-povolenia-")
    u = most.UloziskoSqlite(os.path.join(tmp, "most.sqlite"))
    ja_uid = 4242
    principal = {"uid": ja_uid}
    u.zapis_uroven("L0+", "", ["1", "2"], [ja_uid])
    u.zapis_uroven("D0", "", ["3"], [ja_uid])

    # P1 neznama identita sa pri connect nezaklada (v5 ju zalozila a povolila)
    r = u.autorizuj(principal, "connect", "L0+", "nikto-nezapisany", None)
    bod("P1", "connect neznamej identity -> neznama-identita (identita sa nezalozi)",
        r == {"allowed": False, "code": "neznama-identita"} and "nikto-nezapisany" not in json.dumps(u.urovne()), r)

    # P2 nazov urovne L0+ ani D0 nic nedava; identita bez vazby nesmie nic
    r2 = skus(lambda: u.zapis_rolu("dispecer", ["spravy.citat", "spravy.pisat", "spravy.potvrdit", "ulohy.citat", "ulohy.zalozit",
                                                "ulohy.accept", "ulohy.start", "ulohy.report", "ulohy.note", "ulohy.submit",
                                                "pripojenie.connect", "pripojenie.renew"]))
    r3 = skus(lambda: u.zapis_rolu("citatel", ["spravy.citat", "pripojenie.connect"]))
    bod("P2", "rola = vymenovane operacie z katalogu (dispecer, citatel)", isinstance(r2, list) and isinstance(r3, list), [r2, r3])

    r = skus(lambda: u.zapis_rolu("zla", ["spravy.citat", "vsetko"]))
    r_ = skus(lambda: u.zapis_rolu("prazdna", []))
    bod("P3", "rola s neznamou operaciou aj prazdna rola odmietnute", "nezname operacie" in str(r) and "bez operacii" in str(r_), [r, r_])

    # P4 vazba len na existujucu uroven, rolu a projekt urovne
    zle = [skus(lambda: u.zapis_povolenie("calliope", "L9", "dispecer", ["1"])),
           skus(lambda: u.zapis_povolenie("calliope", "L0+", "neexistuje", ["1"])),
           skus(lambda: u.zapis_povolenie("calliope", "L0+", "dispecer", ["3"])),
           skus(lambda: u.zapis_povolenie("calliope", "L0+", "dispecer", []))]
    bod("P4", "vazba na neznamu uroven, neznamu rolu, projekt mimo urovne alebo bez projektu odmietnuta",
        ["uroven neexistuje" in zle[0], "rola neexistuje" in zle[1], "mimo urovne" in zle[2], "chyba projekt" in zle[3]] == [True] * 4, zle)

    idc = skus(lambda: u.zapis_povolenie("calliope", "L0+", "dispecer", ["1"], "skuska"))
    idr = skus(lambda: u.zapis_povolenie("iba-cita", "L0+", "citatel", ["1"], "skuska"))
    idn = skus(lambda: u.zapis_povolenie("bez-pripojenia", "L0+", "citatel", ["1"], "skuska"))
    skus(lambda: u.zapis_rolu("bez-connect", ["spravy.citat"]))
    skus(lambda: u.odober_povolenie("bez-pripojenia", "L0+"))
    skus(lambda: u.zapis_povolenie("bez-pripojenia", "L0+", "bez-connect", ["1"], "skuska"))
    r = u.autorizuj(principal, "connect", "L0+", "calliope", None)
    rn = u.autorizuj(principal, "connect", "L0+", "bez-pripojenia", None)
    bod("P5", "connect: s pripojenie.connect povolene, bez neho nepovolena-operacia",
        r.get("allowed") is True and r["identity"]["id"] == idc and rn == {"allowed": False, "code": "nepovolena-operacia"}, [r, rn])

    # P6 identita inej urovne sa na tejto urovni nezapise ani nepripoji
    u.zapis_uroven("L1", "L0+", ["1"], [ja_uid])
    z = skus(lambda: u.zapis_povolenie("calliope", "L1", "dispecer", ["1"]))
    r = u.autorizuj(principal, "connect", "L1", "calliope", None)
    bod("P6", "identita urovne L0+ sa neviaze na L1 a nepripoji sa za L1", "inej urovni" in str(z) and r.get("code") == "identita-inej-urovne", [z, r])

    # P7 renew vyzaduje pripojenie.renew; revoke ostava bez roly
    con = {"id": "con_" + "a" * 16, "identity_id": idr, "level_id": u.urovne()["urovne"][0]["id"]}
    lvl = {x["meno"]: x["id"] for x in u.urovne()["urovne"]}
    con["level_id"] = lvl["L0+"]
    rr = u.autorizuj(principal, "renew", "L0+", "iba-cita", con)
    rv = u.autorizuj(principal, "revoke", "L0+", "iba-cita", con)
    con_c = dict(con, identity_id=idc)
    rc = u.autorizuj(principal, "renew", "L0+", "calliope", con_c)
    bod("P7", "renew bez pripojenie.renew odmietnuty, s nim povoleny; revoke povoleny vzdy (bezpecnost)",
        rr == {"allowed": False, "code": "nepovolena-operacia"} and rv.get("allowed") is True and rc.get("allowed") is True, [rr, rv, rc])

    # P8 operacie bota cez HTTP: kontext nesie len vyslovne povolene operacie a projekty
    from starlette.testclient import TestClient
    token = "t" * 40
    klient = TestClient(most.aplikacia(u, token))

    def hlavicky(meno, ident_id, gen="1"):
        return {"x-nexus-most-token": token, "x-nexus-identity": meno, "x-nexus-identity-id": ident_id, "x-nexus-uroven": "L0+",
                "x-nexus-uroven-id": lvl["L0+"], "x-nexus-pripojenie": "con_" + "b" * 16, "x-nexus-generacia": gen}

    hc, hr = hlavicky("calliope", idc), hlavicky("iba-cita", idr)
    most.UloziskoSqlite.zapis_spravu(u, None, {"agentId": "vlastnik", "projectId": "1", "threadId": "4", "type": "question",
                                              "text": "skuska", "to": ["calliope", "iba-cita"]}, overuj=False)
    most.UloziskoSqlite.zapis_spravu(u, None, {"agentId": "vlastnik", "projectId": "2", "threadId": "9", "type": "question",
                                              "text": "projekt 2", "to": ["calliope"]}, overuj=False)
    ib = klient.get("/api/agents/calliope/inbox", headers=hc)
    projekty = sorted({m.get("projectId") for m in ib.json().get("messages", [])}) if ib.status_code == 200 else ib.text
    bod("P8", "inbox dispecera len z projektov, kde ma spravy.citat (projekt 1 ano, projekt 2 urovne nie)",
        ib.status_code == 200 and projekty == ["1"], [ib.status_code, projekty])

    w = klient.post("/api/messages", headers=hr, json={"agentId": "iba-cita", "projectId": "1", "threadId": "4", "text": "x", "to": ["calliope"]})
    a = klient.post("/api/messages/x/ack", headers=hr, json={})
    t = klient.post("/api/tasks", headers=hr, json={"agentId": "iba-cita", "projectId": "1", "title": "x"})
    bod("P9", "citatel nesmie pisat, potvrdit ani zalozit ulohu: 403 nepovolena_operacia",
        [x.status_code for x in (w, a, t)] == [403] * 3 and all(x.json().get("code") == "nepovolena_operacia" for x in (w, a, t)),
        [(x.status_code, x.text[:80]) for x in (w, a, t)])

    t = klient.post("/api/tasks", headers=hc, json={"agentId": "calliope", "projectId": "1", "title": "uloha dispecera"})
    tid = t.json().get("taskId") if t.status_code == 200 else ""
    sub = klient.patch("/api/tasks/%s" % tid, headers=hc, json={"agentId": "calliope", "action": "submit", "note": "hotovo"})
    apr = klient.patch("/api/tasks/%s" % tid, headers=hc, json={"agentId": "calliope", "action": "approve", "note": "schvalujem"})
    bod("P10", "dispecer zalozi a odovzda ulohu, ale schvalit (approve) nesmie: 403 nepovolena_operacia",
        t.status_code == 200 and sub.status_code == 200 and apr.status_code == 403 and apr.json().get("code") == "nepovolena_operacia",
        [t.status_code, sub.status_code, apr.status_code, apr.text[:80]])

    # P11 odobratie vazby alebo roly = okamzite zamietnutie (nic sa necachuje mimo poziadavky)
    skus(lambda: u.odober_povolenie("calliope", "L0+"))
    ib2 = klient.get("/api/agents/calliope/inbox", headers=hc)
    r = u.autorizuj(principal, "connect", "L0+", "calliope", None)
    bod("P11", "po odobrati vazby: inbox 403 nepovolena_operacia, connect nepovolena-operacia",
        ib2.status_code == 403 and ib2.json().get("code") == "nepovolena_operacia" and r.get("code") == "nepovolena-operacia", [ib2.status_code, r])

    # P12 subor povoleni: suche overenie nic nezapise, zla vazba zastavi cele nacitanie
    sub_ok = os.path.join(tmp, "ok.json")
    json.dump({"roly": {"manazer-l0p": list(most.KATALOG_OPERACII)},
               "povolenia": [{"identita": "claude-code-vlastnik", "uroven": "L0+", "rola": "manazer-l0p", "projekty": ["1"]}]},
              open(sub_ok, "w", encoding="utf-8"))
    sub_zly = os.path.join(tmp, "zly.json")
    json.dump({"roly": {"manazer-l0p": list(most.KATALOG_OPERACII)},
               "povolenia": [{"identita": "claude-code-vlastnik", "uroven": "L0+", "rola": "manazer-l0p", "projekty": ["1"]},
                             {"identita": "x-bot", "uroven": "L0+", "rola": "manazer-l0p", "projekty": ["3"]}]},
              open(sub_zly, "w", encoding="utf-8"))
    zn = {"claude-code-vlastnik", "x-bot"}
    s1 = skus(lambda: most.nacitaj_povolenia(u, sub_ok, suchy=True, zname=zn))
    pred = u.povolenia()
    s2 = skus(lambda: most.nacitaj_povolenia(u, sub_zly, zname=zn))
    po_zlom = u.povolenia()
    s3 = skus(lambda: most.nacitaj_povolenia(u, sub_ok, zname=zn))
    r = u.autorizuj(principal, "connect", "L0+", "claude-code-vlastnik", None)
    bod("P12", "nacitaj-povolenia: --suchy nic nezapise, zly subor nezapise nic, dobry subor zapise a connect prejde",
        s1 == 0 and "manazer-l0p" not in pred["roly"] and "mimo urovne" in str(s2) and "manazer-l0p" not in po_zlom["roly"]
        and s3 == 0 and r.get("allowed") is True, [s1, s2, s3, r])

    # P13 neznama identita (nie je agent_key jadra) sa zamietne aj pri suchom behu a nezalozi sa; bez zoznamu sa nenacita nic
    import sqlite3
    def identity():
        with sqlite3.connect(os.path.join(tmp, "most.sqlite")) as c:
            return sorted(r[0] for r in c.execute("SELECT meno FROM identity"))
    sub_nez = os.path.join(tmp, "neznama.json")
    json.dump({"roly": {"manazer-l0p": list(most.KATALOG_OPERACII)},
               "povolenia": [{"identita": "neznamy-bot", "uroven": "L0+", "rola": "manazer-l0p", "projekty": ["1"]}]},
              open(sub_nez, "w", encoding="utf-8"))
    pred_id = identity()
    n1 = skus(lambda: most.nacitaj_povolenia(u, sub_nez, suchy=True, zname={"claude-code-vlastnik"}))
    n2 = skus(lambda: most.nacitaj_povolenia(u, sub_nez, zname={"claude-code-vlastnik"}))
    n3 = skus(lambda: most.nacitaj_povolenia(u, sub_ok))
    most.SQLITE = os.path.join(tmp, "most.sqlite")   # CLI nesmie siahnut na predvolene ulozisko
    n4 = skus(lambda: most.hlavna(["povolenie", "--identita", "neznamy-bot", "--uroven", "L0+", "--rola", "manazer-l0p",
                                   "--projekty", "1", "--zname-identity", "claude-code-vlastnik"]))
    po_id = identity()
    rn = u.autorizuj(principal, "connect", "L0+", "neznamy-bot", None)
    bod("P13", "neznama identita: suchy beh aj zapis ju zamietnu, bez zoznamu agent_key sa nenacita nic, identita sa nezalozi, connect neznama-identita",
        "neznama identita" in str(n1) and "neznama identita" in str(n2) and "chyba zoznam" in str(n3) and n4 == 1
        and pred_id == po_id and "neznamy-bot" not in po_id and rn == {"allowed": False, "code": "neznama-identita"},
        [str(n1)[:90], str(n2)[:60], str(n3)[:60], n4, po_id, rn])

    # P14 over_kontext je ciste citanie (lastSeen nezapise); zapis lastSeen robi handler az po uspesnom overeni
    def ucastnik(meno):
        with sqlite3.connect(os.path.join(tmp, "most.sqlite")) as c:
            r = c.execute("SELECT lastSeen FROM ucastnici WHERE id = ?", (meno,)).fetchone()
            return r[0] if r else None
    idv = skus(lambda: u.zapis_povolenie("claude-code-vlastnik", "L0+", "manazer-l0p", ["1"], "skuska"))
    pred_ls = ucastnik("claude-code-vlastnik")
    ja = skus(lambda: u.over_kontext("claude-code-vlastnik", idv, "L0+", lvl["L0+"], "con_" + "c" * 16, "1"))
    po_ov = ucastnik("claude-code-vlastnik")
    hz = dict(hlavicky("claude-code-vlastnik", idv), **{"x-nexus-identity-id": "idt_" + "0" * 16})
    zle = klient.get("/api/agents/claude-code-vlastnik/inbox", headers=hz)
    po_zlom_ls = ucastnik("claude-code-vlastnik")
    dob = klient.get("/api/agents/claude-code-vlastnik/inbox", headers=hlavicky("claude-code-vlastnik", idv))
    po_dob = ucastnik("claude-code-vlastnik")
    bod("P14", "over_kontext nic nezapise; odmietnuta poziadavka lastSeen nezapise; uspesna ho zapise handler",
        isinstance(ja, dict) and po_ov == pred_ls and zle.status_code == 403 and po_zlom_ls == pred_ls
        and dob.status_code == 200 and po_dob is not None and po_dob != pred_ls,
        [pred_ls, po_ov, zle.status_code, po_zlom_ls, dob.status_code, po_dob])

    print("SPOLU: OK %d, ZLE %d" % (POCTY["OK"], POCTY["ZLE"]))
    return 1 if POCTY["ZLE"] else 0


if __name__ == "__main__":
    sys.exit(main())
