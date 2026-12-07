# -*- coding: utf-8 -*-
"""
most - most REDIMO Nexus pre branu cloudovych botov.

Mala HTTP sluzba (len 127.0.0.1), ktora navonok hovori presne tym tvarom API, ktory brana (brana_boti.py) vola:
spravy (inbox, vlakno, odoslanie, potvrdenie), stav (ucastnici, projekty) a ulohy. Tvar je opisany v TVAR-API.md.
Kazda poziadavka musi niest hlavicku X-Nexus-Most-Token (nahodny token, ktory most vygeneruje pri starte do suboru 0600)
X-Nexus-Identity (identita bota, za ktoru brana ruci) a X-Nexus-Uroven (manazerska uroven, pod ktorou bot bezi).
Opravnenie bota je opravnenie jeho urovne: vidi a pise len v projektoch svojej urovne, inak dostane kod mimo_urovne.

Ulozisko je vymenitelne rozhranie (trieda Ulozisko):
- UloziskoSqlite - plne funkcne, na skusky a ako vzor;
- UloziskoNexus  - kostra, napoji sa na rozhranie jadra Nexusu.

Pomocne prikazy (pracuju priamo so suborom sqlite z NEXUS_MOST_SQLITE):
  python most.py vloz --od <kto> --pre <identita> --projekt <p> --vlakno <v> --text <t>   -> vypise id spravy
  python most.py stav-spravy <id>                                                         -> tri stavy a text odpovede
  python most.py uroven --id <id> [--nadradena <id>] [--projekty <p1,p2>]                 -> zapise uroven do tabulky urovni
  python most.py urovne                                                                   -> vypise tabulku urovni
  python most.py                                                                          -> spusti sluzbu
"""
import argparse, hmac, json, os, re, secrets, sqlite3, sys, threading, uuid
from contextlib import closing
from datetime import datetime, timezone

PORT = int(os.environ.get("NEXUS_MOST_PORT", "8770"))
SQLITE = os.environ.get("NEXUS_MOST_SQLITE", "/var/lib/redimo-nexus-most/most.sqlite")
TOKEN_SUBOR = os.environ.get("NEXUS_MOST_TOKEN_SUBOR", "/run/redimo-nexus-brana-boti/most.token")
DALSIA_KONTROLA_S = int(os.environ.get("NEXUS_MOST_DALSIA_KONTROLA_S", "900"))
ULOZISKO = os.environ.get("NEXUS_MOST_ULOZISKO", "sqlite")
MAX_TELO = 1024 * 1024
IDENTITA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
UROVEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,39}$")
# akcia nad ulohou -> novy stav (None = stav sa nemeni, len zaznam v historii)
AKCIE = {"accept": "accepted", "start": "in-progress", "report": None, "note": None, "submit": "submitted-for-review",
         "return": "returned", "approve": "done", "cancel": "cancelled"}


def teraz():
    return datetime.now(timezone.utc).isoformat()


class Odmietnute(Exception):
    """Ulozisko odmietlo zapis. kod je STABILNY kratky kod dovodu (pole "code" v odpovedi, TVAR-API.md); brana ho vrati
    botovi a zapise do auditu. text je len pre cloveka a nesmie obsahovat obsah spravy."""

    def __init__(self, kod, text, http=400):
        super().__init__(text)
        self.kod, self.text, self.http = kod, text, http


class Ulozisko:
    """Rozhranie uloziska mosta. Spravy a ulohy su slovniky v tvare z TVAR-API.md (kluce agentId, projectId, threadId, ...).

    Parameter projekty = mnozina projektov urovne, pod ktorou bot bezi. None = bez obmedzenia (prikazy vlastnika).
    Citanie sa na tieto projekty obmedzi; vyslovne vyziadany projekt mimo nich a kazdy zapis mimo nich = Odmietnute("mimo_urovne")."""

    def uroven(self, id_urovne):
        """Manazerska uroven: {"id", "parent", "ancestors": [nadradene od najblizsej], "projects": [...]}; None = neexistuje.
        Toto musi vediet jadro: ci uroven existuje, ktora je jej nadradena a ktore projekty jej patria."""
        raise NotImplementedError

    def neprecitane(self, identita, projekt=None, limit=500, projekty=None):
        """Nepotvrdene spravy pre identitu (najstarsie prve); vydanim sa pri kazdej zapise stav 'prevzate'."""
        raise NotImplementedError

    def vlakno(self, identita, vlakno, projekt=None, limit=30, projekty=None):
        """Spravy jedneho vlakna, ktore identita smie vidiet."""
        raise NotImplementedError

    def zapis_spravu(self, sprava, overuj=True, projekty=None):
        """Ulozi spravu a vrati jej id; ak ma replyToMessageId, zapise k povodnej sprave stav 'odpovedane' s id odpovede.
        overuj=True (zapis bota): pri odmietnuti vyhodi Odmietnute s kodom mimo_urovne, neznamy_projekt, neznamy_adresat,
        neznama_sprava (odpoved na spravu, ktora nie je pre odosielatela) alebo cudzie_vlakno.
        overuj=False = zapis vlastnika (zaklada projekt)."""
        raise NotImplementedError

    def potvrd(self, id_spravy, identita, projekty=None):
        """Zapise stav 'potvrdene' (ack). Vrati False, ak sprava neexistuje alebo nie je pre identitu."""
        raise NotImplementedError

    def stav(self, projekty=None, identita=None):
        """Ucastnici a projekty: {"agents": [...], "projects": [...]} - pri obmedzeni len projekty urovne a ich clenovia."""
        raise NotImplementedError

    def ulohy(self, vlastnik=None, projekt=None, limit=500, projekty=None):
        raise NotImplementedError

    def zapis_ulohu(self, uloha, projekty=None):
        """Ulozi ulohu a vrati jej id. Pri odmietnuti vyhodi Odmietnute (mimo_urovne, neznamy_projekt,
        neznamy_adresat = neznamy vlastnik ulohy)."""
        raise NotImplementedError

    def zmen_ulohu(self, id_ulohy, identita, akcia, poznamka, projekty=None):
        """Vykona akciu nad ulohou. Vrati ulohu; None = neexistuje; PermissionError = identita nie je vlastnik ani zadavatel;
        ValueError = neznama akcia; Odmietnute("mimo_urovne") = uloha je v projekte mimo urovne."""
        raise NotImplementedError


class UloziskoNexus(Ulozisko):
    """Kostra: napoji sa na rozhranie jadra Nexusu (doplni sa neskor).

    Kto ju bude doplnat, musi zachovat to, co brana od mosta caka (TVAR-API.md):
    - neprecitane() vracia len spravy adresovane identite, ktore este nepotvrdila, a zapisuje stav 'prevzate';
    - zapis_spravu() pri odpovedi (replyToMessageId) viaze odpoved na povodnu spravu a jej prijemcu;
    - potvrd() je idempotentne a nikdy nepotvrdi spravu inej identity;
    - odmietnuty zapis = vynimka Odmietnute so stabilnym kodom dovodu (zoznam kodov v TVAR-API.md), nikdy len holych 400;
    - uroven() vracia z jadra: ci uroven existuje, jej nadradene urovne a jej projekty; kazde citanie aj zapis bota sa
      obmedzi na projekty jeho urovne (parameter projekty), inak Odmietnute("mimo_urovne");
    - id sprav maju tvar msg_<uuid>, id uloh task_<uuid> (brana podla toho rozoznava skratene id a nemaskuje ich v audite).
    """

    def __init__(self, *a, **kw):
        raise NotImplementedError("UloziskoNexus sa napoji na rozhranie jadra Nexusu - zatial pouzi NEXUS_MOST_ULOZISKO=sqlite.")


class UloziskoSqlite(Ulozisko):
    """Plne funkcne ulozisko v jednom subore sqlite. Ku kazdej dvojici (sprava, prijemca) vedie tri stavy s casom:
    prevzate (most spravu vydal v inboxe), odpovedane (prisla odpoved s replyTo; uklada sa id odpovede), potvrdene (ack)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS spravy (id TEXT PRIMARY KEY, agentId TEXT NOT NULL, sessionId TEXT, projectId TEXT, threadId TEXT NOT NULL,
        type TEXT, subject TEXT, text TEXT NOT NULL, replyToMessageId TEXT, prijemcovia TEXT NOT NULL, createdAt TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS dorucenia (sprava_id TEXT NOT NULL, prijemca TEXT NOT NULL, prevzate TEXT, odpovedane TEXT, odpoved_id TEXT,
        potvrdene TEXT, PRIMARY KEY (sprava_id, prijemca));
    CREATE TABLE IF NOT EXISTS ulohy (id TEXT PRIMARY KEY, projectId TEXT, ownerAgentId TEXT, creatorAgentId TEXT, title TEXT NOT NULL,
        description TEXT, status TEXT NOT NULL, acceptedAt TEXT, createdAt TEXT NOT NULL, updatedAt TEXT NOT NULL, history TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ucastnici (id TEXT PRIMARY KEY, lastSeen TEXT NOT NULL, role TEXT);
    CREATE TABLE IF NOT EXISTS urovne (id TEXT PRIMARY KEY, nadradena TEXT, projekty TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS dorucenia_prijemca ON dorucenia (prijemca, potvrdene);
    CREATE INDEX IF NOT EXISTS spravy_vlakno ON spravy (threadId, createdAt);
    """

    def __init__(self, cesta):
        self.cesta = cesta
        self.zamok = threading.Lock()
        d = os.path.dirname(cesta)
        if d:
            os.makedirs(d, exist_ok=True)
        with closing(self._db()) as db, db:
            db.executescript(self.SCHEMA)

    def _db(self):
        db = sqlite3.connect(self.cesta, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        return db

    @staticmethod
    def _sprava(r):
        return {"id": r["id"], "agentId": r["agentId"], "sessionId": r["sessionId"], "projectId": r["projectId"], "threadId": r["threadId"],
                "type": r["type"], "subject": r["subject"], "text": r["text"], "replyToMessageId": r["replyToMessageId"],
                "to": json.loads(r["prijemcovia"]), "createdAt": r["createdAt"]}

    @staticmethod
    def _uloha(r):
        return {"id": r["id"], "projectId": r["projectId"], "ownerAgentId": r["ownerAgentId"], "creatorAgentId": r["creatorAgentId"],
                "title": r["title"], "description": r["description"], "status": r["status"], "acceptedAt": r["acceptedAt"],
                "createdAt": r["createdAt"], "updatedAt": r["updatedAt"], "history": json.loads(r["history"])}

    def uroven(self, id_urovne):
        with self.zamok, closing(self._db()) as db:
            r = db.execute("SELECT * FROM urovne WHERE id = ?", (id_urovne,)).fetchone()
            if not r:
                return None
            nadradene, x = [], r["nadradena"]
            while x and x not in nadradene and x != id_urovne and len(nadradene) < 50:   # retaz nadradenych (bez cyklu)
                nadradene.append(x)
                n = db.execute("SELECT nadradena FROM urovne WHERE id = ?", (x,)).fetchone()
                x = n["nadradena"] if n else None
            return {"id": r["id"], "parent": r["nadradena"], "ancestors": nadradene, "projects": json.loads(r["projekty"])}

    def zapis_uroven(self, id_urovne, nadradena, projekty):
        with self.zamok, closing(self._db()) as db, db:
            db.execute("INSERT INTO urovne (id, nadradena, projekty) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                       "nadradena = excluded.nadradena, projekty = excluded.projekty",
                       (id_urovne, nadradena or None, json.dumps(sorted(set(projekty)), ensure_ascii=False)))

    def urovne(self):
        with self.zamok, closing(self._db()) as db:
            return [{"id": r["id"], "parent": r["nadradena"], "projects": json.loads(r["projekty"])}
                    for r in db.execute("SELECT * FROM urovne ORDER BY id")]

    @staticmethod
    def _len_projekty(projekty, stlpec, vyziadany=None):
        """Obmedzenie citania na projekty urovne -> (cast SQL, parametre). Vyslovne vyziadany projekt mimo urovne = odmietnutie."""
        if projekty is None:
            return "", []
        if vyziadany and vyziadany not in projekty:
            raise Odmietnute("mimo_urovne", "projekt nepatri urovni bota", 403)
        if not projekty:
            return " AND 0", []
        return " AND %s IN (%s)" % (stlpec, ", ".join("?" * len(projekty))), sorted(projekty)

    def videny(self, identita, rola=None):
        with self.zamok, closing(self._db()) as db, db:
            db.execute("INSERT INTO ucastnici (id, lastSeen, role) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET lastSeen = excluded.lastSeen, "
                       "role = COALESCE(excluded.role, ucastnici.role)", (identita, teraz(), rola))

    def neprecitane(self, identita, projekt=None, limit=500, vsetky=False, projekty=None):
        len_sql, len_par = self._len_projekty(projekty, "s.projectId", projekt)
        q = ("SELECT s.* FROM spravy s JOIN dorucenia d ON d.sprava_id = s.id WHERE d.prijemca = ?"
             + ("" if vsetky else " AND d.potvrdene IS NULL") + (" AND s.projectId = ?" if projekt else "") + len_sql
             + " ORDER BY s.createdAt LIMIT ?")
        par = [identita] + ([projekt] if projekt else []) + len_par + [max(1, min(500, int(limit)))]
        with self.zamok, closing(self._db()) as db, db:
            ms = [self._sprava(r) for r in db.execute(q, par)]
            t = teraz()
            db.executemany("UPDATE dorucenia SET prevzate = ? WHERE sprava_id = ? AND prijemca = ? AND prevzate IS NULL",
                           [(t, m["id"], identita) for m in ms])
        return ms

    def vlakno(self, identita, vlakno, projekt=None, limit=30, projekty=None):
        len_sql, len_par = self._len_projekty(projekty, "s.projectId", projekt)
        # identita vidi vlakno len ak je jeho ucastnikom (nieco v nom poslala alebo dostala)
        q = ("SELECT s.* FROM spravy s WHERE s.threadId = ?" + (" AND s.projectId = ?" if projekt else "") + len_sql
             + " AND EXISTS (SELECT 1 FROM spravy x LEFT JOIN dorucenia d ON d.sprava_id = x.id WHERE x.threadId = s.threadId"
               " AND (x.agentId = ? OR d.prijemca = ?)) ORDER BY s.createdAt DESC LIMIT ?")
        par = [vlakno] + ([projekt] if projekt else []) + len_par + [identita, identita, max(1, min(200, int(limit)))]
        with self.zamok, closing(self._db()) as db:
            return [self._sprava(r) for r in db.execute(q, par)][::-1]

    @staticmethod
    def _projekt_znamy(db, projekt):
        """Projekt je znamy, ak v nom uz je sprava alebo uloha (zaklada ho vlastnik prvou spravou)."""
        return bool(projekt) and bool(db.execute("SELECT 1 FROM spravy WHERE projectId = ? UNION ALL SELECT 1 FROM ulohy WHERE projectId = ? LIMIT 1",
                                                 (projekt, projekt)).fetchone())

    def zapis_spravu(self, sprava, overuj=True, projekty=None):
        mid = "msg_" + str(uuid.uuid4())
        t = teraz()
        komu = [str(x) for x in sprava.get("to") or []]
        odpoved_na = sprava.get("replyToMessageId") or None
        vlakno = sprava.get("threadId") or "general"
        with self.zamok, closing(self._db()) as db, db:
            if overuj:
                if projekty is not None and sprava.get("projectId") not in projekty:
                    raise Odmietnute("mimo_urovne", "projekt nepatri urovni bota", 403)
                if not self._projekt_znamy(db, sprava.get("projectId")):
                    raise Odmietnute("neznamy_projekt", "projekt neexistuje")
                for k in sorted({k.split(":", 1)[0] for k in komu}):
                    if not db.execute("SELECT 1 FROM ucastnici WHERE id = ?", (k,)).fetchone():
                        raise Odmietnute("neznamy_adresat", "adresat neexistuje")
                if odpoved_na and not db.execute("SELECT 1 FROM dorucenia WHERE sprava_id = ? AND prijemca = ?", (odpoved_na, sprava["agentId"])).fetchone():
                    raise Odmietnute("neznama_sprava", "sprava, na ktoru sa odpoveda, neexistuje alebo nie je pre odosielatela")
                if (db.execute("SELECT 1 FROM spravy WHERE threadId = ? AND projectId = ? LIMIT 1", (vlakno, sprava.get("projectId"))).fetchone()
                        and not db.execute("SELECT 1 FROM spravy x LEFT JOIN dorucenia d ON d.sprava_id = x.id WHERE x.threadId = ? AND x.projectId = ? "
                                           "AND (x.agentId = ? OR d.prijemca = ?) LIMIT 1", (vlakno, sprava.get("projectId"), sprava["agentId"], sprava["agentId"])).fetchone()):
                    raise Odmietnute("cudzie_vlakno", "odosielatel nie je ucastnikom vlakna", 403)
            db.execute("INSERT INTO spravy (id, agentId, sessionId, projectId, threadId, type, subject, text, replyToMessageId, prijemcovia, createdAt) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (mid, sprava["agentId"], sprava.get("sessionId"), sprava.get("projectId"), vlakno,
                        sprava.get("type") or "update", sprava.get("subject"), sprava["text"], odpoved_na, json.dumps(komu, ensure_ascii=False), t))
            for p in sorted({k.split(":", 1)[0] for k in komu}):
                db.execute("INSERT OR IGNORE INTO dorucenia (sprava_id, prijemca) VALUES (?, ?)", (mid, p))
            if odpoved_na:
                # odpoved sa viaze na povodnu spravu A jej prijemcu = odosielatela odpovede (prva odpoved ostava)
                db.execute("UPDATE dorucenia SET odpovedane = ?, odpoved_id = ? WHERE sprava_id = ? AND prijemca = ? AND odpovedane IS NULL",
                           (t, mid, odpoved_na, sprava["agentId"]))
            db.execute("INSERT INTO ucastnici (id, lastSeen) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET lastSeen = excluded.lastSeen",
                       (sprava["agentId"], t))
        return mid

    def potvrd(self, id_spravy, identita, projekty=None):
        with self.zamok, closing(self._db()) as db, db:
            if not db.execute("SELECT 1 FROM dorucenia WHERE sprava_id = ? AND prijemca = ?", (id_spravy, identita)).fetchone():
                return False
            if projekty is not None:
                r = db.execute("SELECT projectId FROM spravy WHERE id = ?", (id_spravy,)).fetchone()
                if not r or r["projectId"] not in projekty:
                    raise Odmietnute("mimo_urovne", "projekt nepatri urovni bota", 403)
            db.execute("UPDATE dorucenia SET potvrdene = ? WHERE sprava_id = ? AND prijemca = ? AND potvrdene IS NULL", (teraz(), id_spravy, identita))
        return True

    def stav(self, projekty=None, identita=None):
        with self.zamok, closing(self._db()) as db:
            ag = [{"id": r["id"], "status": "active", "lastSeen": r["lastSeen"], "role": r["role"] or ""}
                  for r in db.execute("SELECT * FROM ucastnici ORDER BY id")]
            clenovia = {}
            for r in db.execute("SELECT s.projectId p, s.agentId a FROM spravy s WHERE s.projectId IS NOT NULL AND s.projectId <> '' "
                                "UNION SELECT s.projectId, d.prijemca FROM spravy s JOIN dorucenia d ON d.sprava_id = s.id "
                                "WHERE s.projectId IS NOT NULL AND s.projectId <> '' "
                                "UNION SELECT projectId, ownerAgentId FROM ulohy WHERE projectId IS NOT NULL AND projectId <> ''"):
                clenovia.setdefault(r["p"], set()).add(r["a"])
        if projekty is not None:   # bot vidi len projekty svojej urovne a ich clenov (a seba)
            clenovia = {p: c for p, c in clenovia.items() if p in projekty}
            viditelni = {x for c in clenovia.values() for x in c} | {identita}
            ag = [a for a in ag if a["id"] in viditelni]
        return {"agents": ag, "projects": [{"id": p, "name": p, "agents": sorted(x for x in c if x)} for p, c in sorted(clenovia.items())]}

    def ulohy(self, vlastnik=None, projekt=None, limit=500, projekty=None):
        len_sql, len_par = self._len_projekty(projekty, "projectId", projekt)
        q, par = "SELECT * FROM ulohy WHERE 1 = 1" + len_sql, list(len_par)
        if vlastnik:
            q, par = q + " AND ownerAgentId = ?", par + [vlastnik]
        if projekt:
            q, par = q + " AND projectId = ?", par + [projekt]
        with self.zamok, closing(self._db()) as db:
            return [self._uloha(r) for r in db.execute(q + " ORDER BY updatedAt DESC LIMIT ?", par + [max(1, min(1000, int(limit)))])]

    def zapis_ulohu(self, uloha, projekty=None):
        tid = "task_" + str(uuid.uuid4())
        t = teraz()
        hist = [{"ts": t, "agentId": uloha["agentId"], "action": "create", "note": ""}]
        with self.zamok, closing(self._db()) as db, db:
            if projekty is not None and uloha.get("projectId") not in projekty:
                raise Odmietnute("mimo_urovne", "projekt nepatri urovni bota", 403)
            if not self._projekt_znamy(db, uloha.get("projectId")):
                raise Odmietnute("neznamy_projekt", "projekt neexistuje")
            if not db.execute("SELECT 1 FROM ucastnici WHERE id = ?", (uloha.get("ownerAgentId") or uloha["agentId"],)).fetchone():
                raise Odmietnute("neznamy_adresat", "vlastnik ulohy neexistuje")
            db.execute("INSERT INTO ulohy (id, projectId, ownerAgentId, creatorAgentId, title, description, status, acceptedAt, createdAt, updatedAt, history) "
                       "VALUES (?, ?, ?, ?, ?, ?, 'open', NULL, ?, ?, ?)",
                       (tid, uloha.get("projectId"), uloha.get("ownerAgentId") or uloha["agentId"], uloha["agentId"], uloha["title"],
                        uloha.get("description") or "", t, t, json.dumps(hist, ensure_ascii=False)))
        return tid

    def zmen_ulohu(self, id_ulohy, identita, akcia, poznamka, projekty=None):
        if akcia not in AKCIE:
            raise ValueError("neznama akcia")
        with self.zamok, closing(self._db()) as db, db:
            r = db.execute("SELECT * FROM ulohy WHERE id = ?", (id_ulohy,)).fetchone()
            if not r:
                return None
            if projekty is not None and r["projectId"] not in projekty:
                raise Odmietnute("mimo_urovne", "projekt nepatri urovni bota", 403)
            if identita not in (r["ownerAgentId"], r["creatorAgentId"]):
                raise PermissionError("uloha patri inej identite")
            t = teraz()
            hist = json.loads(r["history"]) + [{"ts": t, "agentId": identita, "action": akcia, "note": poznamka or ""}]
            db.execute("UPDATE ulohy SET status = ?, acceptedAt = ?, updatedAt = ?, history = ? WHERE id = ?",
                       (AKCIE[akcia] or r["status"], r["acceptedAt"] or (t if akcia == "accept" else None), t, json.dumps(hist, ensure_ascii=False), id_ulohy))
            return self._uloha(db.execute("SELECT * FROM ulohy WHERE id = ?", (id_ulohy,)).fetchone())

    def stav_spravy(self, id_spravy):
        """Pre prikaz stav-spravy: sprava, a pre kazdeho prijemcu tri stavy s casom a text odpovede."""
        with self.zamok, closing(self._db()) as db:
            r = db.execute("SELECT * FROM spravy WHERE id = ?", (id_spravy,)).fetchone()
            if not r:
                return None
            vys = {"sprava": self._sprava(r), "dorucenia": []}
            for d in db.execute("SELECT d.*, o.text AS odpoved_text FROM dorucenia d LEFT JOIN spravy o ON o.id = d.odpoved_id "
                                "WHERE d.sprava_id = ? ORDER BY d.prijemca", (id_spravy,)):
                vys["dorucenia"].append({"prijemca": d["prijemca"], "prevzate": d["prevzate"], "odpovedane": d["odpovedane"],
                                         "potvrdene": d["potvrdene"], "odpoved_id": d["odpoved_id"], "odpoved_text": d["odpoved_text"]})
        return vys


def vytvor_ulozisko():
    if ULOZISKO == "sqlite":
        return UloziskoSqlite(SQLITE)
    if ULOZISKO == "nexus":
        return UloziskoNexus()
    sys.exit("NEXUS_MOST_ULOZISKO: neznama hodnota (sqlite | nexus).")


def zapis_token(cesta):
    """Nahodny token mosta do suboru 0600 (nikdy sa nevypisuje ani neloguje). Brana ho cita pri kazdom volani."""
    token = secrets.token_urlsafe(32)
    d = os.path.dirname(cesta)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = cesta + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, cesta)
    return token


# ---------- HTTP sluzba ----------
def aplikacia(ulozisko, token):
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def chyba(http, kod, text):
        """Chyba v tvare z TVAR-API.md: "code" je stabilny kod dovodu (pre branu a audit), "error" text pre cloveka."""
        return JSONResponse({"ok": False, "code": kod, "error": text}, status_code=http)

    def over_token(request):
        dany = request.headers.get("x-nexus-most-token", "")
        if not dany or not hmac.compare_digest(dany.encode("utf-8"), token.encode("utf-8")):
            return chyba(401, "zly_token", "chyba alebo zly token mosta")
        return None

    def over(request):
        """Vrati (identita, projekty urovne, None) alebo (None, None, odpoved s chybou)."""
        zle = over_token(request)
        if zle:
            return None, None, zle
        identita = request.headers.get("x-nexus-identity", "")
        if not IDENTITA_RE.match(identita):
            return None, None, chyba(403, "zla_identita", "chyba alebo zla identita")
        ur = request.headers.get("x-nexus-uroven", "")
        if not UROVEN_RE.match(ur):
            return None, None, chyba(403, "zla_uroven", "chyba alebo zla uroven")
        u = ulozisko.uroven(ur)
        if not u:
            return None, None, chyba(403, "neznama_uroven", "uroven neexistuje")
        if hasattr(ulozisko, "videny"):
            ulozisko.videny(identita)
        return identita, set(u.get("projects") or []), None

    def odmietnute(e):
        return chyba(e.http, e.kod, e.text)

    async def telo(request):
        b = await request.body()
        if len(b) > MAX_TELO:
            raise ValueError("telo je privelke")
        d = json.loads(b.decode("utf-8")) if b else {}
        if not isinstance(d, dict):
            raise ValueError("telo musi byt objekt JSON")
        return d

    def cislo(request, meno, predvolene):
        try:
            return int(request.query_params.get(meno, predvolene))
        except ValueError:
            return predvolene

    async def inbox(request):
        identita, projekty, zle = over(request)
        if zle:
            return zle
        if request.path_params["id"] != identita:
            return chyba(403, "cudzi_inbox", "inbox inej identity")
        vsetky = request.query_params.get("unread", "true").lower() != "true"
        par = dict(projekt=request.query_params.get("project") or None, limit=cislo(request, "limit", 500), projekty=projekty)
        try:
            ms = ulozisko.neprecitane(identita, vsetky=True, **par) if vsetky and isinstance(ulozisko, UloziskoSqlite) else ulozisko.neprecitane(identita, **par)
        except Odmietnute as e:
            return odmietnute(e)
        return JSONResponse({"messages": ms, "nextCheckSeconds": DALSIA_KONTROLA_S})

    async def spravy(request):
        identita, projekty, zle = over(request)
        if zle:
            return zle
        if request.method == "GET":
            vlakno = request.query_params.get("thread") or ""
            if not vlakno:
                return chyba(400, "chyba_vlakno", "chyba parameter thread")
            try:
                return JSONResponse({"messages": ulozisko.vlakno(identita, vlakno, request.query_params.get("project") or None,
                                                                 cislo(request, "limit", 30), projekty=projekty)})
            except Odmietnute as e:
                return odmietnute(e)
        try:
            d = await telo(request)
        except Exception as e:
            return chyba(400, "zle_telo", str(e)[:200])
        if d.get("agentId") != identita:
            return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
        text = d.get("text") if isinstance(d.get("text"), str) else d.get("body")
        komu = d.get("to")
        if not isinstance(text, str) or not text.strip():
            return chyba(400, "prazdny_text", "chyba text spravy")
        if not isinstance(komu, list) or not komu or not all(isinstance(x, str) and x.strip() for x in komu):
            return chyba(400, "chyba_adresat", "chyba adresat (to)")
        try:
            mid = ulozisko.zapis_spravu({"agentId": identita, "sessionId": d.get("sessionId"), "projectId": d.get("projectId"),
                                         "threadId": d.get("threadId") or d.get("thread") or "general", "type": d.get("type") or "update",
                                         "subject": d.get("subject"), "text": text, "to": [x.strip() for x in komu],
                                         "replyToMessageId": d.get("replyToMessageId") or d.get("replyTo") or None}, projekty=projekty)
        except Odmietnute as e:
            return chyba(e.http, e.kod, e.text)
        return JSONResponse({"ok": True, "messageId": mid, "id": mid})

    async def potvrd(request):
        identita, projekty, zle = over(request)
        if zle:
            return zle
        try:
            d = await telo(request)
        except Exception as e:
            return chyba(400, "zle_telo", str(e)[:200])
        if d.get("agentId") not in (None, identita):
            return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
        try:
            if not ulozisko.potvrd(request.path_params["id"], identita, projekty=projekty):
                return chyba(404, "neznama_sprava", "sprava neexistuje alebo nie je pre tuto identitu")
        except Odmietnute as e:
            return odmietnute(e)
        return JSONResponse({"ok": True})

    async def stav(request):
        identita, projekty, zle = over(request)
        if zle:
            return zle
        return JSONResponse(ulozisko.stav(projekty=projekty, identita=identita))

    async def ulohy(request):
        identita, projekty, zle = over(request)
        if zle:
            return zle
        if request.method == "GET":
            try:
                return JSONResponse({"tasks": ulozisko.ulohy(request.query_params.get("owner") or None, request.query_params.get("project") or None,
                                                             cislo(request, "limit", 500), projekty=projekty)})
            except Odmietnute as e:
                return odmietnute(e)
        try:
            d = await telo(request)
        except Exception as e:
            return chyba(400, "zle_telo", str(e)[:200])
        if d.get("agentId") != identita:
            return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
        if not isinstance(d.get("title"), str) or not d["title"].strip():
            return chyba(400, "chyba_nazov", "chyba nazov ulohy (title)")
        try:
            tid = ulozisko.zapis_ulohu({"agentId": identita, "projectId": d.get("projectId"), "ownerAgentId": d.get("ownerAgentId") or identita,
                                        "title": d["title"], "description": d.get("description") or ""}, projekty=projekty)
        except Odmietnute as e:
            return chyba(e.http, e.kod, e.text)
        return JSONResponse({"ok": True, "taskId": tid})

    async def uloha(request):
        identita, projekty, zle = over(request)
        if zle:
            return zle
        try:
            d = await telo(request)
        except Exception as e:
            return chyba(400, "zle_telo", str(e)[:200])
        if d.get("agentId") != identita:
            return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
        try:
            t = ulozisko.zmen_ulohu(request.path_params["id"], identita, str(d.get("action") or ""), str(d.get("note") or ""),
                                    projekty=projekty)
        except Odmietnute as e:
            return odmietnute(e)
        except PermissionError as e:
            return chyba(403, "cudzia_uloha", str(e))
        except ValueError as e:
            return chyba(400, "neznama_akcia", str(e))
        if not t:
            return chyba(404, "neznama_uloha", "uloha neexistuje")
        return JSONResponse({"ok": True, "task": t})

    async def uroven_info(request):
        """Pre branu (riadiaci socket): existuje uroven, ktore su jej nadradene, ktore projekty jej patria. Staci token mosta."""
        zle = over_token(request)
        if zle:
            return zle
        u = ulozisko.uroven(request.path_params["id"]) if UROVEN_RE.match(request.path_params["id"]) else None
        if not u:
            return chyba(404, "neznama_uroven", "uroven neexistuje")
        return JSONResponse({"ok": True, "level": u})

    async def zdravie(request):
        return JSONResponse({"ok": True, "most": "nexus-most"})

    return Starlette(routes=[
        Route("/zdravie", zdravie, methods=["GET"]),
        Route("/api/agents/{id}/inbox", inbox, methods=["GET"]),
        Route("/api/messages", spravy, methods=["GET", "POST"]),
        Route("/api/messages/{id}/ack", potvrd, methods=["POST"]),
        Route("/api/state", stav, methods=["GET"]),
        Route("/api/tasks", ulohy, methods=["GET", "POST"]),
        Route("/api/tasks/{id}", uloha, methods=["PATCH"]),
        Route("/api/levels/{id}", uroven_info, methods=["GET"]),
    ])


def sluzba():
    import uvicorn
    ulozisko = vytvor_ulozisko()
    token = zapis_token(TOKEN_SUBOR)
    uvicorn.run(aplikacia(ulozisko, token), host="127.0.0.1", port=PORT, log_level="warning")


def hlavna(argv=None):
    p = argparse.ArgumentParser(description="Most REDIMO Nexus pre branu cloudovych botov.")
    sub = p.add_subparsers(dest="prikaz")
    sub.add_parser("sluzba", help="spusti sluzbu (predvolene)")
    v = sub.add_parser("vloz", help="vlozi do sqlite skusobnu spravu a vypise jej id")
    v.add_argument("--od", required=True)
    v.add_argument("--pre", required=True)
    v.add_argument("--projekt", required=True)
    v.add_argument("--vlakno", required=True)
    v.add_argument("--text", required=True)
    s = sub.add_parser("stav-spravy", help="vypise tri stavy spravy a text odpovede")
    s.add_argument("id")
    r = sub.add_parser("uroven", help="zapise manazersku uroven do tabulky urovni (id, nadradena, projekty)")
    r.add_argument("--id", required=True)
    r.add_argument("--nadradena", default="")
    r.add_argument("--projekty", default="", help="zoznam projektov oddeleny ciarkou")
    sub.add_parser("urovne", help="vypise tabulku urovni")
    a = p.parse_args(argv)
    if a.prikaz in (None, "sluzba"):
        return sluzba()
    u = UloziskoSqlite(SQLITE)
    if a.prikaz == "vloz":
        print(u.zapis_spravu({"agentId": a.od, "projectId": a.projekt, "threadId": a.vlakno, "type": "question", "text": a.text, "to": [a.pre]},
                             overuj=False))
        return 0
    if a.prikaz == "uroven":
        if not UROVEN_RE.match(a.id) or (a.nadradena and not UROVEN_RE.match(a.nadradena)):
            print("zle id urovne", file=sys.stderr)
            return 1
        u.zapis_uroven(a.id, a.nadradena, [x.strip() for x in a.projekty.split(",") if x.strip()])
        print(json.dumps(u.uroven(a.id), ensure_ascii=False))
        return 0
    if a.prikaz == "urovne":
        print(json.dumps(u.urovne(), ensure_ascii=False, indent=1))
        return 0
    st = u.stav_spravy(a.id)
    if not st:
        print("sprava neexistuje", file=sys.stderr)
        return 1
    print(json.dumps(st, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(hlavna())
