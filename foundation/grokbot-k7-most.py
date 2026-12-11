# -*- coding: utf-8 -*-
"""
most - most REDIMO Nexus pre branu cloudovych botov (v6).

Mala HTTP sluzba (len 127.0.0.1), ktora navonok hovori presne tym tvarom API, ktory brana (brana_boti.py) vola. Tvar je
opisany v TVAR-API.md. Je to vzor rozhrania jadra a skusobny most: autorita urovni a identit (POST /api/levels/authorize),
register odvolanych pripojeni (POST /api/connections/revoke), spravy (inbox so strankovanim, sprava podla id, vlakno,
odoslanie s idempotenciou, potvrdenie), stav a ulohy.

Kazda poziadavka nesie X-Nexus-Most-Token (nahodny token, ktory most zapise pri starte do suboru 0600). Poziadavky bota
nesu navyse identitu a uroven (meno aj stabilne id), id a generaciu pripojenia. Most overi, ze identita patri urovni,
ze pripojenie nie je odvolane (generacia vacsia ako odvolana) a obmedzi citanie aj zapis na projekty urovne. Objekt,
ktory identita nesmie vidiet, vracia 404 s kodom nenajdene; skutocny dovod ide len do pola audit_reason (audit brany).

Zoznam povoleni (v6): kazda operacia identity plati len vtedy, ked ju vyslovne povoluje riadok identita -> id urovne ->
rola -> projekt a rola obsahuje tu operaciu. Neznama identita, rola alebo vazba = zamietnutie. Nic sa neodvodzuje
z mena urovne (ani L0+) ani z urovne doveryhodnosti D0-D4. Odvolanie pripojenia ostava pravom urovne (bezpecnost).

Ulozisko je vymenitelne rozhranie (trieda Ulozisko): UloziskoSqlite (plne funkcne, skusky a vzor), UloziskoNexus (MariaDB, skúšobný rozhovor K7).

Pomocne prikazy (subor sqlite z NEXUS_MOST_SQLITE):
  python most.py uroven --meno <L0> [--nadradena <meno>] [--projekty p1,p2] [--uid 1000,0]  -> zapise uroven, vypise jej id
  python most.py urovne                                                                    -> tabulka urovni a identit
  python most.py rola --meno <rola> --operacie op1,op2                                     -> zapise rolu (len operacie z katalogu)
  python most.py povolenie --identita <i> --uroven <L> --rola <r> --projekty p1 [--zdroj z] -> zapise vazbu identity
  python most.py odober-povolenie --identita <i> --uroven <L> [--rola <r>] [--projekt <p>] -> zmaze vazby
  python most.py povolenia                                                                 -> roly a vazby
  python most.py nacitaj-povolenia <subor.json> --zname-identity <agent_key,..|@subor> [--suchy]  -> roly a vazby zo suboru
  python most.py vloz --od <kto> --pre <identita> --projekt <p> --vlakno <v> --text <t>    -> vypise id spravy
  python most.py stav-spravy <id>                                                          -> tri stavy a text odpovede
  python most.py                                                                           -> spusti sluzbu
"""
import argparse, base64, hashlib, hmac, json, os, re, secrets, sqlite3, sys, threading, uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone

PORT = int(os.environ.get("NEXUS_MOST_PORT", "8770"))
SQLITE = os.environ.get("NEXUS_MOST_SQLITE", "/var/lib/redimo-nexus-most/most.sqlite")
TOKEN_SUBOR = os.environ.get("NEXUS_MOST_TOKEN_SUBOR", "/run/redimo-nexus-brana-boti/most.token")
DALSIA_KONTROLA_S = int(os.environ.get("NEXUS_MOST_DALSIA_KONTROLA_S", "900"))
ULOZISKO = os.environ.get("NEXUS_MOST_ULOZISKO", "sqlite")
MAX_TELO = 1024 * 1024
MAX_STRANA = 4 * 1024 * 1024   # strop serializovanej stranky (v6 N7); jeden objekt je najviac MAX_TELO, stranka ma vzdy aspon jeden
IDENTITA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
UROVEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,39}$")
STABILNE_ID_RE = re.compile(r"^(?:lvl|idt)_[0-9a-f]{16}$")
PRIPOJENIE_RE = re.compile(r"^con_[0-9a-f]{16}$")
IDEM_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,80}$")
OPERACIA_RE = re.compile(r"^(?:-|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
MSG_RE = re.compile(r"^msg_[0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?$")
TASK_RE = re.compile(r"^task_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
OPERACIE = ("list", "connect", "revoke", "renew")
# akcia nad ulohou -> novy stav (None = stav sa nemeni, len zaznam v historii)
AKCIE = {"accept": "accepted", "start": "in-progress", "report": None, "note": None, "submit": "submitted-for-review",
         "return": "returned", "approve": "done", "cancel": "cancelled"}
# katalog operacii zoznamu povoleni (rola smie obsahovat len tieto)
OPERACIE_BOTA = ("spravy.citat", "spravy.pisat", "spravy.potvrdit", "ulohy.citat", "ulohy.zalozit") + tuple("ulohy." + a for a in AKCIE)
OPERACIE_PRIPOJENIA = ("pripojenie.connect", "pripojenie.renew")
KATALOG_OPERACII = OPERACIE_BOTA + OPERACIE_PRIPOJENIA
ROLA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
PROJEKT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


def teraz():
    return datetime.now(timezone.utc).isoformat()


def v_bajtoch(polozky):
    """Kolko poloziek od zaciatku sa zmesti do MAX_STRANA bajtov serializovaneho JSON (vzdy aspon jedna) (v6 N7)."""
    spolu, n = 0, 0
    for p in polozky:
        spolu += len(json.dumps(p, ensure_ascii=False).encode("utf-8")) + 2
        if n and spolu > MAX_STRANA:
            break
        n += 1
    return n


def sha(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


class Odmietnute(Exception):
    """Ulozisko odmietlo poziadavku. kod = STABILNY kod (pole "code"); dovod = interny dovod len pre audit brany
    (pole "audit_reason"); text je len pre cloveka a nesmie obsahovat obsah spravy."""

    def __init__(self, kod, text, http=400, dovod=""):
        super().__init__(text)
        self.kod, self.text, self.http, self.dovod = kod, text, http, dovod


def obmedz(ja, operacia, projekt=None):
    """Kontext bota zuzeny na projekty, kde zoznam povoleni dava identite operaciu. Ziadny taky projekt = 403
    nepovolena_operacia. Projekt mimo urovne necha na ulozisko (navonok 404 nenajdene ako doteraz)."""
    smie = {p for p, ops in (ja.get("operacie") or {}).items() if operacia in ops and p in ja["projekty"]}
    if not smie or (isinstance(projekt, str) and projekt in ja["projekty"] and projekt not in smie):
        raise Odmietnute("nepovolena_operacia", "operacia nie je v zozname povoleni", 403, "zoznam_povoleni")
    return dict(ja, projekty=smie)


def nenajdene(dovod):
    """Objekt mimo dosahu identity: navonok vzdy rovnako (404 nenajdene), dovod len do auditu."""
    return Odmietnute("nenajdene", "nenajdene", 404, dovod)


class Ulozisko:
    """Rozhranie uloziska mosta (pre jadro Nexusu). Spravy a ulohy su slovniky v tvare z TVAR-API.md.

    Parameter ja = overeny kontext poziadavky bota: {"identita", "identita_id", "uroven_id", "projekty"} (projekty urovne).
    Citanie sa obmedzi na projekty urovne; objekt mimo nich alebo mimo ucasti identity = nenajdene (404)."""

    def autorizuj(self, principal, operacia, uroven, identita, pripojenie):
        """Autorita urovni: smie overeny principal (uid) konat za uroven? Vrati odpoved v tvare TVAR-API.md."""
        raise NotImplementedError

    def odvolaj_pripojenie(self, pripojenie, generacia):
        raise NotImplementedError

    def zaloz_bota(self, principal, poziadavka, meno, typ, uroven_id):
        """Bot vlastnika z konzoly (/bot-connect). Len ulozisko jadra Nexusu; skusobne ulozisko ho nepozna."""
        raise Odmietnute("nepodporovane", "zalozenie bota z konzoly vyzaduje jadro Nexusu", 404)

    def over_kontext(self, identita, identita_id, uroven, uroven_id, pripojenie, generacia, operacia="-"):
        """Overi hlavicky bota; vrati kontext ja (aj s id operacie brany na audit vysledku) alebo vyhodi Odmietnute.
        Ciste citanie: nic nezapisuje (lastSeen zapisuje zaznamenaj_ucastnika)."""
        raise NotImplementedError

    def zaznamenaj_ucastnika(self, ja):
        """Zapis lastSeen ucastnika; vola ho handler az po uspesnom over_kontext, v transakcii s overenim odvolania."""
        raise NotImplementedError

    def neprecitane(self, ja, limit=20, po=None, vsetky=False):
        raise NotImplementedError

    def sprava(self, ja, id_alebo_predpona):
        raise NotImplementedError

    def vlakno(self, ja, projekt, vlakno, limit=30, pred=None):
        """Vrati (spravy od najstarsej, kurzor starsich alebo None)."""
        raise NotImplementedError

    def zapis_spravu(self, ja, sprava, idem=None):
        raise NotImplementedError

    def potvrd(self, ja, id_spravy):
        raise NotImplementedError

    def stav(self, ja):
        raise NotImplementedError

    def ulohy(self, ja, vlastnik=None, projekt=None, limit=500, po=None):
        """Vrati (ulohy od naposledy zmenenej, kurzor dalsej strany alebo None)."""
        raise NotImplementedError

    def uloha(self, ja, id_ulohy):
        raise NotImplementedError

    def zapis_ulohu(self, ja, uloha, idem=None):
        raise NotImplementedError

    def zmen_ulohu(self, ja, id_ulohy, akcia, poznamka):
        raise NotImplementedError


class UloziskoNexus(Ulozisko):
    """K7 nad jadrom. Účet mosta má prístup len k procedúram skúšobného rozhovoru."""

    def __init__(self, socket=None, user="redimo-nexus-brana"):
        import pymysql
        self.driver = pymysql
        self.socket = socket or os.environ.get("NEXUS_MOST_MARIADB_SOCKET", "/run/mysqld/mysqld.sock")
        self.user = user

    @contextmanager
    def _db(self):
        try:
            with closing(self.driver.connect(
                unix_socket=self.socket, user=self.user, database="nexus", charset="utf8mb4",
                autocommit=False, cursorclass=self.driver.cursors.DictCursor,
                connect_timeout=3, read_timeout=8, write_timeout=8,
            )) as db, db.cursor() as cur:
                yield cur
                db.commit()
        except self.driver.MySQLError as err:
            # Niektoré chyby ovládača obsahujú hodnoty argumentov SQL.
            code = err.args[1] if len(err.args) > 1 and err.args[0] == 1644 else ""
            if code in {"zla_identita", "zle_pripojenie", "neznama_uroven", "pripojenie_odvolane",
                        "mimo_urovne", "cudzie_vlakno"}:
                raise Odmietnute(code, "poziadavka bota bola odmietnuta", 403) from None
            if code == "nepovolena_operacia":
                raise Odmietnute(code, "operacia nie je v zozname povoleni", 403, "zoznam_povoleni") from None
            if code in {"nenajdene", "neexistuje", "nie_je_prijemca", "nie_je_ucastnik", "odpoved_na_cudziu_spravu"}:
                raise nenajdene("nie_je_ucastnik" if code == "nenajdene" else code) from None
            if code in {"ine_vlakno", "neznamy_adresat", "zle_telo"}:
                raise Odmietnute(code, "neplatna sprava") from None
            if code == "konflikt_idempotencie":
                raise Odmietnute(code, "kluc uz bol pouzity pre inu poziadavku", 409) from None
            # zalozenie bota z konzoly (owner_create_bot)
            if code in {"request_conflict", "meno_obsadene"}:
                raise Odmietnute(code, "poziadavka koliduje s ulozenym stavom", 409) from None
            if code in {"zle_meno", "zly_typ"}:
                raise Odmietnute(code, "neplatna poziadavka", 422) from None
            if code == "nepovolene_uid":
                raise Odmietnute(code, "poziadavka bola odmietnuta", 403) from None
            raise Odmietnute("most_nedostupny", "ulozisko jadra je nedostupne", 503) from None

    @staticmethod
    def _call(cur, routine, *args):
        cur.callproc(routine, args)
        result = []
        while True:
            if cur.description:
                result.append(list(cur.fetchall()))
            if not cur.nextset():
                break
        return result

    @staticmethod
    def _json(data):
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def autorizuj(self, principal, operacia, uroven, identita, pripojenie):
        def nie(kod):
            return {"allowed": False, "code": kod}

        uid = principal.get("uid") if isinstance(principal, dict) else None
        if type(uid) is not int or not 0 <= uid < 2**32:
            return nie("nepovolene-uid")
        if operacia not in OPERACIE:
            return nie("neznama-operacia")
        # Konzola: brana prijala poziadavku od sluzby konzoly s UID vlastnika, ktore konzola overila z relacie.
        # Jadro ho znova overi voci vlastnikovi viazanemu na konzolu tejto instalacie (k7_bot_console_authority).
        procedura = "k7_bot_console_authority" if principal.get("cez") == "konzola" else "k7_bot_authority"
        with self._db() as cur:
            levels, identities = self._call(cur, procedura, uid)
        if not levels or not levels[0]["allowed"]:
            return nie("nepovolene-uid")
        row = levels[0]
        level = {"id": row["level_id"], "name": row["level_name"]}
        if operacia == "list" and not uroven:
            return {"allowed": True, "level": None, "visible_level_ids": [level["id"]]}
        if uroven != level["name"]:
            return nie("neznama-uroven")
        if operacia == "list":
            return {"allowed": True, "level": level, "visible_level_ids": [level["id"]]}
        entry = next((i for i in identities if i["agent_key"] == identita), None)
        if operacia == "connect" and not entry:
            return nie("neznama-identita")
        if operacia in ("revoke", "renew"):
            c = pripojenie if isinstance(pripojenie, dict) else {}
            if (not entry or entry["agent_id"] != c.get("identity_id")
                or not PRIPOJENIE_RE.fullmatch(str(c.get("id") or ""))
                or type(c.get("generation")) is not int or not 1 <= c["generation"] <= 999999999):
                return nie("nezname-pripojenie")
            if c.get("level_id") != level["id"]:
                return nie("cudzia-uroven")
        if operacia != "revoke" and "pripojenie." + operacia not in json.loads(entry["operations"] or "[]"):
            return nie("nepovolena-operacia")
        return {"allowed": True, "level": level, "identity": {"id": entry["agent_id"], "name": entry["agent_key"]}}

    def odvolaj_pripojenie(self, pripojenie, generacia):
        with self._db() as cur:
            # Larger revocations cover every generation representable in the v6 headers.
            self._call(cur, "k7_bot_revoke", pripojenie, min(generacia, 999999999))

    def zaloz_bota(self, principal, poziadavka, meno, typ, uroven_id):
        """owner_create_bot: len z konzoly (principal cez=konzola, uid vlastnika). Vsetky kontroly su v procedure
        (vlastnik konzoly, uroven rozhovoru botov, meno, typ, idempotencia podla id poziadavky)."""
        p = principal if isinstance(principal, dict) else {}
        uid = p.get("uid")
        if p.get("cez") != "konzola" or type(uid) is not int or not 0 <= uid < 2**32:
            raise Odmietnute("nepovolene_uid", "poziadavka bola odmietnuta", 403)
        if not (isinstance(poziadavka, str) and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", poziadavka)):
            raise Odmietnute("zle_telo", "zle id poziadavky")
        if not (isinstance(meno, str) and IDENTITA_RE.fullmatch(meno)):
            raise Odmietnute("zle_meno", "neplatna poziadavka", 422)
        if typ not in ("grok-bot", "mcp", "grok-nexus"):
            raise Odmietnute("zly_typ", "neplatna poziadavka", 422)
        if not (isinstance(uroven_id, str) and STABILNE_ID_RE.fullmatch(uroven_id) and uroven_id.startswith("lvl_")):
            raise Odmietnute("neznama_uroven", "neznama uroven", 403)
        with self._db() as cur:
            rows, = self._call(cur, "owner_create_bot", uid, poziadavka, meno, typ, uroven_id)
        r = rows[0]
        return {"ok": True, "identity": {"id": r["identity_id"], "name": r["agent_key"]},
                "level": {"id": r["level_id"], "name": r["level_name"]}, "replayed": bool(r["replayed"])}

    def over_kontext(self, identita, identita_id, uroven, uroven_id, pripojenie, generacia, operacia="-"):
        if not (IDENTITA_RE.fullmatch(identita) and STABILNE_ID_RE.fullmatch(identita_id)
                and UROVEN_RE.fullmatch(uroven) and STABILNE_ID_RE.fullmatch(uroven_id)):
            raise Odmietnute("zla_identita", "nespravna identita alebo uroven", 403)
        if not PRIPOJENIE_RE.fullmatch(pripojenie) or not re.fullmatch(r"[0-9]{1,9}", generacia) or not int(generacia):
            raise Odmietnute("zle_pripojenie", "nespravne pripojenie", 403)
        if not OPERACIA_RE.fullmatch(operacia):
            raise Odmietnute("zla_operacia", "zle id operacie")
        ctx = self._json(dict(agent_id=identita_id, agent_key=identita, level=uroven, level_id=uroven_id,
                              connection_id=pripojenie, generation=int(generacia), operation_id=operacia))
        with self._db() as cur:
            rows, = self._call(cur, "k7_bot_context", ctx, False)
        row = rows[0]
        project = row["project_key"]
        return {"identita": identita, "identita_id": identita_id, "uroven_id": uroven_id, "ctx": ctx,
                "pripojenie": pripojenie, "generacia": int(generacia), "projekty": {project},
                "operacie": {project: set(json.loads(row["operations"]))}}

    def zaznamenaj_ucastnika(self, ja):
        with self._db() as cur:
            self._call(cur, "k7_bot_context", ja["ctx"], True)

    @staticmethod
    def _sprava(row):
        return dict(json.loads(row["payload"]), id=row["public_id"],
                    createdAt=row["submitted_at"].replace(tzinfo=timezone.utc).isoformat())

    def _citaj(self, cur, ja, mode, **args):
        rows, = self._call(cur, "k7_bot_read", ja["ctx"], mode, self._json(args))
        return rows

    def _strana(self, cur, ja, mode, limit, cursor, **args):
        if cursor:
            at, mid = UloziskoSqlite._z_kurzora(cursor)
            try:
                instant = datetime.fromisoformat(at)
                if instant.utcoffset() is None or len(mid) != 40:
                    raise ValueError()
                args.update(cursor_time=instant.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"), cursor_id=mid)
            except (ValueError, OverflowError):
                raise Odmietnute("zly_kurzor", "zly kurzor") from None
        rows = self._citaj(cur, ja, mode, limit=limit + 1, **args)
        messages = [self._sprava(row) for row in rows[:limit]]
        count = v_bajtoch(messages)
        messages = messages[:count]
        next_cursor = UloziskoSqlite._kurzor(messages[-1]) if count and count < len(rows) else None
        return messages, next_cursor

    def neprecitane(self, ja, limit=20, po=None, vsetky=False):
        with self._db() as cur:
            messages, cursor = self._strana(cur, ja, "inbox", max(1, min(100, limit)), po, all=int(vsetky))
            if messages:
                self._call(cur, "k7_bot_take", ja["ctx"], self._json([m["id"] for m in messages]), False)
        return messages, cursor

    def sprava(self, ja, id_alebo_predpona):
        if not MSG_RE.fullmatch(id_alebo_predpona):
            raise nenajdene("zly_tvar")
        with self._db() as cur:
            rows = self._citaj(cur, ja, "message", id=id_alebo_predpona)
        if len(rows) != 1:
            raise nenajdene("nejednoznacne" if rows else "neexistuje")
        return self._sprava(rows[0])

    def vlakno(self, ja, projekt, vlakno, limit=30, pred=None):
        if projekt not in ja["projekty"]:
            raise nenajdene("mimo_urovne")
        with self._db() as cur:
            messages, cursor = self._strana(cur, ja, "thread", max(1, min(200, limit)), pred,
                                             project=projekt, thread=vlakno)
        return messages[::-1], cursor

    def zapis_spravu(self, ja, sprava, idem=None):
        if not sprava.get("threadId"):
            raise Odmietnute("chyba_vlakno", "chyba vlakno")
        for field in ("sessionId", "projectId", "threadId", "type", "subject", "replyToMessageId"):
            if sprava.get(field) is not None and not isinstance(sprava[field], str):
                raise Odmietnute("zle_telo", "neplatne pole spravy")
        with self._db() as cur:
            rows, = self._call(cur, "k7_bot_write", ja["ctx"], self._json(sprava), idem, str(uuid.uuid4()))
        return rows[0]["id"], bool(rows[0]["replayed"])

    def potvrd(self, ja, id_spravy):
        if len(id_spravy) != 40 or not MSG_RE.fullmatch(id_spravy):
            raise nenajdene("zly_tvar")
        with self._db() as cur:
            self._call(cur, "k7_bot_take", ja["ctx"], self._json([id_spravy]), True)
        return True

    def stav(self, ja):
        with self._db() as cur:
            rows = self._citaj(cur, ja, "state")
        agents = [{"id": row["agent_key"], "status": "active" if row["selectable"] else "offline",
                   "lastSeen": row["last_seen"].replace(tzinfo=timezone.utc).isoformat() if row["last_seen"] else None,
                   "role": row["role_key"]} for row in rows]
        agents.append({"id": "ceo", "status": "active", "lastSeen": None, "role": "owner"})
        return {"agents": agents, "projects": [{"id": rows[0]["project_key"], "name": rows[0]["project_name"],
                                                "agents": sorted(a["id"] for a in agents)}]}

    def ulohy(self, *_a, **_kw):
        raise Odmietnute("nepovolena_operacia", "operacia nie je v zozname povoleni", 403, "zoznam_povoleni")

    uloha = zapis_ulohu = zmen_ulohu = ulohy


class UloziskoSqlite(Ulozisko):
    """Plne funkcne ulozisko v jednom subore sqlite. Ku kazdej dvojici (sprava, prijemca) vedie tri stavy s casom:
    prevzate (most spravu vydal v inboxe), odpovedane (prisla odpoved s replyTo; uklada sa id odpovede), potvrdene (ack)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS spravy (id TEXT PRIMARY KEY, agentId TEXT NOT NULL, sessionId TEXT, projectId TEXT NOT NULL, threadId TEXT NOT NULL,
        type TEXT, subject TEXT, text TEXT NOT NULL, replyToMessageId TEXT, prijemcovia TEXT NOT NULL, createdAt TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS dorucenia (sprava_id TEXT NOT NULL, prijemca TEXT NOT NULL, prevzate TEXT, odpovedane TEXT, odpoved_id TEXT,
        potvrdene TEXT, PRIMARY KEY (sprava_id, prijemca));
    CREATE TABLE IF NOT EXISTS ulohy (id TEXT PRIMARY KEY, projectId TEXT, ownerAgentId TEXT, creatorAgentId TEXT, title TEXT NOT NULL,
        description TEXT, status TEXT NOT NULL, acceptedAt TEXT, createdAt TEXT NOT NULL, updatedAt TEXT NOT NULL, history TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ucastnici (id TEXT PRIMARY KEY, lastSeen TEXT NOT NULL, role TEXT);
    CREATE TABLE IF NOT EXISTS urovne (id TEXT PRIMARY KEY, meno TEXT NOT NULL UNIQUE, nadradena TEXT, projekty TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS principaly (uid INTEGER NOT NULL, uroven_id TEXT NOT NULL, PRIMARY KEY (uid, uroven_id));
    CREATE TABLE IF NOT EXISTS identity (id TEXT PRIMARY KEY, meno TEXT NOT NULL UNIQUE, uroven_id TEXT NOT NULL, zalozene TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS odvolania (pripojenie TEXT PRIMARY KEY, generacia INTEGER NOT NULL, ts TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS audit_zapisov (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, operacia TEXT NOT NULL,
        identita_id TEXT NOT NULL, pripojenie TEXT NOT NULL, generacia INTEGER NOT NULL, udalost TEXT NOT NULL, objekt TEXT NOT NULL,
        opakovane INTEGER NOT NULL);
    CREATE INDEX IF NOT EXISTS audit_zapisov_operacia ON audit_zapisov (operacia);
    CREATE TABLE IF NOT EXISTS roly (meno TEXT PRIMARY KEY, operacie TEXT NOT NULL, zapisane TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS povolenia (identita_id TEXT NOT NULL, uroven_id TEXT NOT NULL, rola TEXT NOT NULL, projekt TEXT NOT NULL,
        zdroj TEXT NOT NULL, zapisane TEXT NOT NULL, PRIMARY KEY (identita_id, uroven_id, rola, projekt));
    CREATE TABLE IF NOT EXISTS idempotencia (identita_id TEXT NOT NULL, kluc TEXT NOT NULL, druh TEXT NOT NULL, telo_hash TEXT NOT NULL,
        vysledok TEXT NOT NULL, ts TEXT NOT NULL, PRIMARY KEY (identita_id, kluc));
    CREATE INDEX IF NOT EXISTS dorucenia_prijemca ON dorucenia (prijemca, potvrdene);
    CREATE INDEX IF NOT EXISTS spravy_vlakno ON spravy (projectId, threadId, createdAt);
    """

    def __init__(self, cesta):
        self.cesta = cesta
        self.zamok = threading.RLock()
        d = os.path.dirname(cesta)
        if d:
            os.makedirs(d, mode=0o700, exist_ok=True)
        with closing(self._db()) as db, db:
            db.executescript(self.SCHEMA)

    def _db(self):
        db = sqlite3.connect(self.cesta, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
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

    # ---------- urovne, identity, principaly ----------
    def zapis_uroven(self, meno, nadradena_meno, projekty, uid=()):
        with self.zamok, closing(self._db()) as db, db:
            nad = None
            if nadradena_meno:
                x = db.execute("SELECT id FROM urovne WHERE meno = ?", (nadradena_meno,)).fetchone()
                if not x:
                    raise ValueError("nadradena uroven neexistuje")
                nad = x["id"]
            r = db.execute("SELECT id FROM urovne WHERE meno = ?", (meno,)).fetchone()
            uid_ = r["id"] if r else "lvl_" + secrets.token_hex(8)
            if nad == uid_:
                raise ValueError("uroven nemoze byt sama sebe nadradena")
            db.execute("INSERT INTO urovne (id, meno, nadradena, projekty) VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                       "nadradena = excluded.nadradena, projekty = excluded.projekty",
                       (uid_, meno, nad, json.dumps(sorted(set(projekty)), ensure_ascii=False)))
            for u in uid:
                db.execute("INSERT OR IGNORE INTO principaly (uid, uroven_id) VALUES (?, ?)", (int(u), uid_))
            return uid_

    def urovne(self):
        with self.zamok, closing(self._db()) as db:
            return {"urovne": [{"id": r["id"], "meno": r["meno"], "nadradena": r["nadradena"], "projekty": json.loads(r["projekty"]),
                                "uid": [x["uid"] for x in db.execute("SELECT uid FROM principaly WHERE uroven_id = ? ORDER BY uid", (r["id"],))]}
                               for r in db.execute("SELECT * FROM urovne ORDER BY meno")],
                    "identity": [dict(r) for r in db.execute("SELECT * FROM identity ORDER BY meno")]}

    @staticmethod
    def _predkovia(db, uroven_id):
        """Retaz nadradenych urovni od najblizsej (bez cyklu)."""
        vys, x = [], db.execute("SELECT nadradena FROM urovne WHERE id = ?", (uroven_id,)).fetchone()
        x = x["nadradena"] if x else None
        while x and x not in vys and x != uroven_id and len(vys) < 50:
            vys.append(x)
            n = db.execute("SELECT nadradena FROM urovne WHERE id = ?", (x,)).fetchone()
            x = n["nadradena"] if n else None
        return vys

    def _podriadene(self, db, uroven_id):
        """Uroven sama a vsetky jej podriadene."""
        vys = [uroven_id]
        for r in db.execute("SELECT id FROM urovne"):
            if r["id"] != uroven_id and uroven_id in self._predkovia(db, r["id"]):
                vys.append(r["id"])
        return vys

    # ---------- zoznam povoleni: identita -> uroven -> rola -> operacie ----------
    def zapis_rolu(self, meno, operacie):
        """Rola = vymenovany zoznam operacii z KATALOG_OPERACII; prazdna rola alebo neznama operacia = chyba."""
        if not ROLA_RE.match(meno or ""):
            raise ValueError("zle meno roly")
        ops = sorted({str(o).strip() for o in operacie if str(o).strip()})
        nezname = [o for o in ops if o not in KATALOG_OPERACII]
        if nezname:
            raise ValueError("nezname operacie: " + ",".join(nezname))
        if not ops:
            raise ValueError("rola bez operacii")
        with self.zamok, closing(self._db()) as db, db:
            self._uloz_rolu(db, meno, ops)
        return ops

    @staticmethod
    def _uloz_rolu(db, meno, ops):
        db.execute("INSERT INTO roly (meno, operacie, zapisane) VALUES (?, ?, ?) ON CONFLICT(meno) DO UPDATE SET "
                   "operacie = excluded.operacie, zapisane = excluded.zapisane", (meno, json.dumps(ops), teraz()))

    def zapis_povolenie(self, identita, uroven_meno, rola, projekty, zdroj="cli"):
        """Vazba identity na uroven a rolu pre vymenovane projekty urovne. Identita sa tu zalozi (s vlastnickou urovnou)
        alebo uz musi patrit tejto urovni. Vrati stabilne id identity."""
        with self.zamok, closing(self._db()) as db, db:
            return self._uloz_povolenie(db, identita, uroven_meno, rola, projekty, zdroj)

    def nacitaj_povolenia_naraz(self, roly, vazby, zdroj):
        """R7 k3: cely import (roly aj vazby) v jednej transakcii BEGIN IMMEDIATE. Chyba v ktoromkolvek riadku vrati
        vsetko spat: ziadna rola ani vazba zo suboru neostane ucinna."""
        with self.zamok, closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for meno, ops in roly.items():
                self._uloz_rolu(db, meno, sorted({str(o).strip() for o in ops if str(o).strip()}))
            for v in vazby:
                self._uloz_povolenie(db, v["identita"], v["uroven"], v["rola"], v["projekty"], v.get("zdroj") or zdroj)

    def _uloz_povolenie(self, db, identita, uroven_meno, rola, projekty, zdroj):
        if not IDENTITA_RE.match(identita or ""):
            raise ValueError("zly tvar identity")
        projekty = sorted({str(p).strip() for p in projekty if str(p).strip()})
        if not projekty or not all(PROJEKT_RE.match(p) for p in projekty):
            raise ValueError("chyba projekt alebo ma zly tvar")
        u = db.execute("SELECT * FROM urovne WHERE meno = ?", (uroven_meno or "",)).fetchone()
        if not u:
            raise ValueError("uroven neexistuje")
        mimo = [p for p in projekty if p not in json.loads(u["projekty"])]
        if mimo:
            raise ValueError("projekt mimo urovne: " + ",".join(mimo))
        if not db.execute("SELECT 1 FROM roly WHERE meno = ?", (rola or "",)).fetchone():
            raise ValueError("rola neexistuje")
        i = db.execute("SELECT * FROM identity WHERE meno = ?", (identita,)).fetchone()
        if i and i["uroven_id"] != u["id"]:
            raise ValueError("identita patri inej urovni")
        if not i:
            db.execute("INSERT INTO identity (id, meno, uroven_id, zalozene) VALUES (?, ?, ?, ?)",
                       ("idt_" + secrets.token_hex(8), identita, u["id"], teraz()))
            i = db.execute("SELECT * FROM identity WHERE meno = ?", (identita,)).fetchone()
        for p in projekty:
            db.execute("INSERT OR IGNORE INTO povolenia (identita_id, uroven_id, rola, projekt, zdroj, zapisane) VALUES (?, ?, ?, ?, ?, ?)",
                       (i["id"], u["id"], rola, p, str(zdroj)[:120], teraz()))
        return i["id"]

    def odober_povolenie(self, identita, uroven_meno, rola=None, projekt=None):
        with self.zamok, closing(self._db()) as db, db:
            i = db.execute("SELECT i.id FROM identity i JOIN urovne u ON u.id = i.uroven_id WHERE i.meno = ? AND u.meno = ?",
                           (identita or "", uroven_meno or "")).fetchone()
            if not i:
                return 0
            sql, par = "DELETE FROM povolenia WHERE identita_id = ?", [i["id"]]
            if rola:
                sql, par = sql + " AND rola = ?", par + [rola]
            if projekt:
                sql, par = sql + " AND projekt = ?", par + [projekt]
            return db.execute(sql, par).rowcount

    def povolenia(self):
        with self.zamok, closing(self._db()) as db:
            return {"roly": {r["meno"]: json.loads(r["operacie"]) for r in db.execute("SELECT * FROM roly ORDER BY meno")},
                    "povolenia": [dict(r) for r in db.execute(
                        "SELECT i.meno AS identita, p.identita_id, u.meno AS uroven, p.uroven_id, p.rola, p.projekt, p.zdroj, p.zapisane "
                        "FROM povolenia p JOIN identity i ON i.id = p.identita_id JOIN urovne u ON u.id = p.uroven_id "
                        "ORDER BY i.meno, p.rola, p.projekt")]}

    @staticmethod
    def _operacie(db, identita_id, uroven_id, projekty_urovne):
        """{projekt: {operacie}} z vyslovnych vazieb; rola musi existovat (JOIN), projekt musi byt stale v urovni."""
        vys = {}
        for r in db.execute("SELECT p.projekt, r.operacie FROM povolenia p JOIN roly r ON r.meno = p.rola "
                            "WHERE p.identita_id = ? AND p.uroven_id = ?", (identita_id, uroven_id)):
            if r["projekt"] in projekty_urovne:
                vys.setdefault(r["projekt"], set()).update(o for o in json.loads(r["operacie"]) if o in KATALOG_OPERACII)
        return vys

    def _ma_operaciu(self, db, identita_id, uroven_id, operacia):
        u = db.execute("SELECT projekty FROM urovne WHERE id = ?", (uroven_id,)).fetchone()
        if not u:
            return False
        return any(operacia in ops for ops in self._operacie(db, identita_id, uroven_id, set(json.loads(u["projekty"]))).values())

    def autorizuj(self, principal, operacia, uroven, identita, pripojenie):
        """Pravidla vzoru: principal (uid zo SO_PEERCRED) smie konat len za urovne, ktore ma v tabulke principaly.
        list -> vidi pripojenia svojej urovne a jej podriadenych; connect -> identita je nova (zalozi sa s vlastnickou
        urovnou) alebo uz patri tejto urovni; revoke/renew -> pripojenie zalozila tato uroven alebo jej podriadena a
        identita pripojenia sedi.
        v6: connect len pre identitu zo zoznamu povoleni tejto urovne s operaciou pripojenie.connect (neznama identita sa
        uz nezaklada); renew len ak ma identita na svojej urovni pripojenie.renew; revoke ostava bez roly (bezpecnost)."""
        def nie(kod):
            return {"allowed": False, "code": kod}
        if not isinstance(principal, dict) or isinstance(principal.get("uid"), bool) or not isinstance(principal.get("uid"), int):
            return nie("nepovolene-uid")
        if operacia not in OPERACIE:
            return nie("neznama-operacia")
        with self.zamok, closing(self._db()) as db, db:
            moje = {r["uroven_id"] for r in db.execute("SELECT uroven_id FROM principaly WHERE uid = ?", (principal["uid"],))}
            if not moje:
                return nie("nepovolene-uid")
            if operacia == "list" and not uroven:
                vidno = sorted({x for u in moje for x in self._podriadene(db, u)})
                return {"allowed": True, "level": None, "visible_level_ids": vidno}
            u = db.execute("SELECT * FROM urovne WHERE meno = ?", (uroven or "",)).fetchone()
            if not u:
                return nie("neznama-uroven")
            if u["id"] not in moje:
                return nie("nepovolena-uroven")
            lvl = {"id": u["id"], "name": u["meno"]}
            if operacia == "list":
                return {"allowed": True, "level": lvl, "visible_level_ids": self._podriadene(db, u["id"])}
            if not IDENTITA_RE.match(identita or ""):
                return nie("neznama-identita")
            i = db.execute("SELECT * FROM identity WHERE meno = ?", (identita,)).fetchone()
            if operacia == "connect":
                if i and i["uroven_id"] != u["id"]:
                    return nie("identita-inej-urovne")
                if not i:
                    return nie("neznama-identita")
                if not self._ma_operaciu(db, i["id"], u["id"], "pripojenie.connect"):
                    return nie("nepovolena-operacia")
                return {"allowed": True, "level": lvl, "identity": {"id": i["id"], "name": i["meno"]}}
            c = pripojenie if isinstance(pripojenie, dict) else {}
            if not i or c.get("identity_id") != i["id"] or not PRIPOJENIE_RE.match(str(c.get("id") or "")):
                return nie("nezname-pripojenie")
            if c.get("level_id") not in self._podriadene(db, u["id"]):
                return nie("cudzia-uroven")
            if operacia == "renew" and not self._ma_operaciu(db, i["id"], i["uroven_id"], "pripojenie.renew"):
                return nie("nepovolena-operacia")
            return {"allowed": True, "level": lvl, "identity": {"id": i["id"], "name": i["meno"]}}

    def odvolaj_pripojenie(self, pripojenie, generacia):
        with self.zamok, closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO odvolania (pripojenie, generacia, ts) VALUES (?, ?, ?) ON CONFLICT(pripojenie) DO UPDATE SET "
                       "generacia = MAX(odvolania.generacia, excluded.generacia), ts = excluded.ts", (pripojenie, generacia, teraz()))

    def over_kontext(self, identita, identita_id, uroven, uroven_id, pripojenie, generacia, operacia="-"):
        def zle(kod):
            return Odmietnute(kod, "poziadavka bota nesedi s autoritou jadra", 403)
        if not IDENTITA_RE.match(identita) or not STABILNE_ID_RE.match(identita_id) or not UROVEN_RE.match(uroven) \
                or not STABILNE_ID_RE.match(uroven_id):
            raise zle("zla_identita")
        if not PRIPOJENIE_RE.match(pripojenie) or not re.fullmatch(r"[0-9]{1,9}", generacia):
            raise zle("zle_pripojenie")
        if not OPERACIA_RE.match(operacia or ""):
            raise Odmietnute("zla_operacia", "zle id operacie", 400)
        with self.zamok, closing(self._db()) as db, db:
            u = db.execute("SELECT * FROM urovne WHERE id = ?", (uroven_id,)).fetchone()
            if not u or u["meno"] != uroven:
                raise zle("neznama_uroven")
            i = db.execute("SELECT * FROM identity WHERE id = ?", (identita_id,)).fetchone()
            if not i or i["meno"] != identita or i["uroven_id"] != uroven_id:
                raise zle("zla_identita")
            o = db.execute("SELECT generacia FROM odvolania WHERE pripojenie = ?", (pripojenie,)).fetchone()
            if o and int(generacia) <= o["generacia"]:
                raise Odmietnute("pripojenie_odvolane", "pripojenie bolo odvolane", 403)
            projekty = set(json.loads(u["projekty"]))
            return {"identita": identita, "identita_id": identita_id, "uroven_id": uroven_id, "projekty": projekty,
                    "operacie": self._operacie(db, identita_id, uroven_id, projekty), "pripojenie": pripojenie,
                    "generacia": int(generacia), "operacia": operacia}

    def zaznamenaj_ucastnika(self, ja):
        """Osobitny zapis lastSeen (a registracia ucastnika ako adresata) po uspesnom overeni kontextu. over_kontext je
        tym cisto citacie (podmienka 8 architekta k zoznamu povoleni, 7. 12. 2026). R7 k3: zapis bezi v transakcii
        BEGIN IMMEDIATE s opatovnym overenim odvolania (_zapis_zacni); odvolane pripojenie nezapise nic."""
        with self.zamok, closing(self._db()) as db, db:
            self._zapis_zacni(db, ja)
            db.execute("INSERT INTO ucastnici (id, lastSeen) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET lastSeen = excluded.lastSeen",
                       (ja["identita"], teraz()))

    @staticmethod
    def _audit_zapisu(db, ja, udalost, objekt, opakovane):
        """Audit vysledku zapisu bota v TEJ ISTEJ transakcii ako zapis, s id operacie brany (X-Nexus-Operacia): podla
        neho sa sparuje audit nastroja v brane s tym, co jadro naozaj zapisalo, aj pri opakovani (R12)."""
        db.execute("INSERT INTO audit_zapisov (ts, operacia, identita_id, pripojenie, generacia, udalost, objekt, opakovane) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (teraz(), ja.get("operacia") or "-", ja["identita_id"], ja.get("pripojenie") or "-",
                                                      int(ja.get("generacia") or 0), udalost, objekt, 1 if opakovane else 0))

    def audit_operacie(self, operacia):
        """Zaznamy auditu zapisov k id operacie (udalost, objekt, opakovane)."""
        with self.zamok, closing(self._db()) as db:
            return [(r["udalost"], r["objekt"], bool(r["opakovane"])) for r in
                    db.execute("SELECT * FROM audit_zapisov WHERE operacia = ? ORDER BY id", (operacia,))]

    @staticmethod
    def _zapis_zacni(db, ja):
        """Zaciatok zapisu bota: BEGIN IMMEDIATE (serializuje voci odvolaniu aj medzi procesmi) a v TEJ ISTEJ transakcii
        znova register odvolani pre id a generaciu pripojenia z kontextu. Odvolanie potvrdene po overeni hlaviciek,
        ale pred zapisom, zapis zastavi (N1)."""
        db.execute("BEGIN IMMEDIATE")
        pid, gen = (ja or {}).get("pripojenie"), (ja or {}).get("generacia")
        if not isinstance(pid, str) or isinstance(gen, bool) or not isinstance(gen, int):
            raise Odmietnute("zle_pripojenie", "kontext zapisu nema pripojenie", 403)
        o = db.execute("SELECT generacia FROM odvolania WHERE pripojenie = ?", (pid,)).fetchone()
        if o and gen <= o["generacia"]:
            raise Odmietnute("pripojenie_odvolane", "pripojenie bolo odvolane", 403)

    # ---------- spravy ----------
    @staticmethod
    def _in(projekty):
        p = sorted(projekty)
        return ("IN (%s)" % ", ".join("?" * len(p)) if p else "IN (NULL)"), p

    @staticmethod
    def _kurzor(m, pole="createdAt"):
        return base64.urlsafe_b64encode(("%s|%s" % (m[pole], m["id"])).encode()).decode().rstrip("=")

    @staticmethod
    def _z_kurzora(k, vzor=MSG_RE):
        try:
            c, _, i = base64.urlsafe_b64decode(k + "=" * (-len(k) % 4)).decode().partition("|")
        except Exception:
            raise Odmietnute("zly_kurzor", "zly kurzor", 400)
        if not c or not vzor.match(i):
            raise Odmietnute("zly_kurzor", "zly kurzor", 400)
        return c, i

    def neprecitane(self, ja, limit=20, po=None, vsetky=False):
        """Nepotvrdene spravy pre identitu v projektoch urovne (najstarsie prve), stranka po kurzore. Vydanim sa zapise 'prevzate'.
        R7 k3: vydanie aj zapis 'prevzate' bezia v transakcii BEGIN IMMEDIATE s opatovnym overenim odvolania (_zapis_zacni);
        po potvrdenom odvolani sa nevyda nic a nevznikne nove prevzatie ani v subehu."""
        sql_in, par_in = self._in(ja["projekty"])
        q = ("SELECT s.* FROM spravy s JOIN dorucenia d ON d.sprava_id = s.id WHERE d.prijemca = ?" + ("" if vsetky else " AND d.potvrdene IS NULL")
             + " AND s.projectId " + sql_in)
        par = [ja["identita"]] + par_in
        if po:
            c, i = self._z_kurzora(po)
            q, par = q + " AND (s.createdAt > ? OR (s.createdAt = ? AND s.id > ?))", par + [c, c, i]
        limit = max(1, min(100, int(limit)))
        with self.zamok, closing(self._db()) as db, db:
            self._zapis_zacni(db, ja)
            ms = [self._sprava(r) for r in db.execute(q + " ORDER BY s.createdAt, s.id LIMIT ?", par + [limit + 1])]
            viac = len(ms) > limit
            ms = ms[:limit]
            n = v_bajtoch(ms)                     # v6 N7: stranka obmedzena aj bajtmi; zvysok pride s kurzorom
            viac, ms = viac or n < len(ms), ms[:n]
            dalsi = self._kurzor(ms[-1]) if viac and ms else None
            t = teraz()
            db.executemany("UPDATE dorucenia SET prevzate = ? WHERE sprava_id = ? AND prijemca = ? AND prevzate IS NULL",
                           [(t, m["id"], ja["identita"]) for m in ms])
        return ms, dalsi

    def _viditelna(self, db, ja, mid):
        """Sprava, ktoru identita smie vidiet (je odosielatel alebo prijemca, projekt urovne); inak Odmietnute nenajdene."""
        r = db.execute("SELECT * FROM spravy WHERE id = ?", (mid,)).fetchone()
        if not r:
            raise nenajdene("neexistuje")
        if r["projectId"] not in ja["projekty"]:
            raise nenajdene("mimo_urovne")
        if r["agentId"] != ja["identita"] and not db.execute("SELECT 1 FROM dorucenia WHERE sprava_id = ? AND prijemca = ?",
                                                             (mid, ja["identita"])).fetchone():
            raise nenajdene("nie_je_ucastnik")
        return r

    def sprava(self, ja, id_alebo_predpona):
        if not MSG_RE.match(id_alebo_predpona or ""):
            raise nenajdene("zly_tvar")
        with self.zamok, closing(self._db()) as db:
            if len(id_alebo_predpona) == 12:   # msg_ + 8 hex: jednoznacna predpona medzi spravami identity
                sql_in, par_in = self._in(ja["projekty"])
                kand = [r["id"] for r in db.execute(
                    "SELECT DISTINCT s.id FROM spravy s LEFT JOIN dorucenia d ON d.sprava_id = s.id WHERE s.id LIKE ? AND s.projectId " + sql_in
                    + " AND (s.agentId = ? OR d.prijemca = ?) LIMIT 2", [id_alebo_predpona + "-%"] + par_in + [ja["identita"], ja["identita"]])]
                if len(kand) != 1:
                    raise nenajdene("nejednoznacne" if kand else "neexistuje")
                id_alebo_predpona = kand[0]
            return self._sprava(self._viditelna(db, ja, id_alebo_predpona))

    def vlakno(self, ja, projekt, vlakno, limit=30, pred=None):
        """Spravy jedneho vlakna (dvojica projekt + vlakno); identita ho vidi len ak je jeho ucastnikom. Najnovsie stranka
        obmedzena poctom aj bajtmi; vrati (spravy od najstarsej, kurzor starsich alebo None) (v6 N7)."""
        if projekt not in ja["projekty"]:
            raise nenajdene("mimo_urovne")
        limit = max(1, min(200, int(limit)))
        q, par = "SELECT * FROM spravy WHERE projectId = ? AND threadId = ?", [projekt, vlakno]
        if pred:
            c, i = self._z_kurzora(pred)
            q, par = q + " AND (createdAt < ? OR (createdAt = ? AND id < ?))", par + [c, c, i]
        with self.zamok, closing(self._db()) as db:
            if not self._ucastnik(db, ja["identita"], projekt, vlakno):
                raise nenajdene("nie_je_ucastnik")
            ms = [self._sprava(r) for r in db.execute(q + " ORDER BY createdAt DESC, id DESC LIMIT ?", par + [limit + 1])]
        viac = len(ms) > limit
        ms = ms[:limit]
        n = v_bajtoch(ms)
        viac, ms = viac or n < len(ms), ms[:n]
        return ms[::-1], (self._kurzor(ms[-1]) if viac and ms else None)

    @staticmethod
    def _ucastnik(db, identita, projekt, vlakno):
        return bool(db.execute("SELECT 1 FROM spravy x LEFT JOIN dorucenia d ON d.sprava_id = x.id WHERE x.projectId = ? AND x.threadId = ? "
                               "AND (x.agentId = ? OR d.prijemca = ?) LIMIT 1", (projekt, vlakno, identita, identita)).fetchone())

    @staticmethod
    def _projekt_znamy(db, projekt):
        """Projekt je znamy, ak v nom uz je sprava alebo uloha (zaklada ho vlastnik prvou spravou)."""
        return bool(projekt) and bool(db.execute("SELECT 1 FROM spravy WHERE projectId = ? UNION ALL SELECT 1 FROM ulohy WHERE projectId = ? LIMIT 1",
                                                 (projekt, projekt)).fetchone())

    def _idem(self, db, ja, idem, druh, telo):
        """Idempotencia: rovnaky kluc a rovnake telo -> povodny vysledok; rovnaky kluc a ine telo -> 409."""
        if not idem:
            return None, None
        h = sha(json.dumps(telo, sort_keys=True, ensure_ascii=False))
        r = db.execute("SELECT * FROM idempotencia WHERE identita_id = ? AND kluc = ?", (ja["identita_id"], idem)).fetchone()
        if r:
            if r["druh"] != druh or r["telo_hash"] != h:
                raise Odmietnute("konflikt_idempotencie", "kluc idempotencie bol pouzity pre inu poziadavku", 409)
            return r["vysledok"], h
        return None, h

    def zapis_spravu(self, ja, sprava, idem=None, overuj=True):
        """Ulozi spravu (vrati (id, opakovane)). Zapis bota (overuj=True): projekt urovne a znamy, adresati znami, vlakno
        povinne; odpoved len na spravu pre odosielatela v TOM ISTOM projekte a vlakne; do existujuceho vlakna pise len ucastnik."""
        komu = sorted({str(x) for x in sprava.get("to") or []})
        odpoved_na = sprava.get("replyToMessageId") or None
        projekt, vlakno = sprava.get("projectId"), sprava.get("threadId")
        if not vlakno:
            raise Odmietnute("chyba_vlakno", "chyba vlakno", 400)
        with self.zamok, closing(self._db()) as db, db:
            if overuj:
                self._zapis_zacni(db, ja)
                povodne, h = self._idem(db, ja, idem, "sprava", sprava)
                if povodne:
                    self._audit_zapisu(db, ja, "sprava", povodne, True)
                    return povodne, True
                if projekt not in ja["projekty"]:
                    raise Odmietnute("mimo_urovne", "projekt nepatri urovni bota", 403)
                if not self._projekt_znamy(db, projekt):
                    raise Odmietnute("neznamy_projekt", "projekt neexistuje")
                for k in sorted({k.split(":", 1)[0] for k in komu}):
                    if not db.execute("SELECT 1 FROM ucastnici WHERE id = ?", (k,)).fetchone():
                        raise Odmietnute("neznamy_adresat", "adresat neexistuje")
                if odpoved_na:
                    o = db.execute("SELECT s.projectId, s.threadId FROM spravy s JOIN dorucenia d ON d.sprava_id = s.id "
                                   "WHERE s.id = ? AND d.prijemca = ?", (odpoved_na, ja["identita"])).fetchone()
                    if not o or o["projectId"] not in ja["projekty"]:
                        raise nenajdene("odpoved_na_cudziu_spravu")
                    if o["projectId"] != projekt or o["threadId"] != vlakno:
                        raise Odmietnute("ine_vlakno", "odpoved musi ist do projektu a vlakna povodnej spravy", 400)
                elif (db.execute("SELECT 1 FROM spravy WHERE projectId = ? AND threadId = ? LIMIT 1", (projekt, vlakno)).fetchone()
                      and not self._ucastnik(db, ja["identita"], projekt, vlakno)):
                    raise Odmietnute("cudzie_vlakno", "odosielatel nie je ucastnikom vlakna", 403)
            else:
                h = None
            mid, t = "msg_" + str(uuid.uuid4()), teraz()
            db.execute("INSERT INTO spravy (id, agentId, sessionId, projectId, threadId, type, subject, text, replyToMessageId, prijemcovia, createdAt) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (mid, sprava["agentId"], sprava.get("sessionId"), projekt, vlakno, sprava.get("type") or "update", sprava.get("subject"),
                        sprava["text"], odpoved_na, json.dumps(komu, ensure_ascii=False), t))
            for p in sorted({k.split(":", 1)[0] for k in komu}):
                db.execute("INSERT OR IGNORE INTO dorucenia (sprava_id, prijemca) VALUES (?, ?)", (mid, p))
            if odpoved_na:
                db.execute("UPDATE dorucenia SET odpovedane = ?, odpoved_id = ? WHERE sprava_id = ? AND prijemca = ? AND odpovedane IS NULL",
                           (t, mid, odpoved_na, sprava["agentId"]))
            db.execute("INSERT INTO ucastnici (id, lastSeen) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET lastSeen = excluded.lastSeen",
                       (sprava["agentId"], t))
            if h:
                db.execute("INSERT INTO idempotencia (identita_id, kluc, druh, telo_hash, vysledok, ts) VALUES (?, ?, 'sprava', ?, ?, ?)",
                           (ja["identita_id"], idem, h, mid, t))
            if overuj:
                self._audit_zapisu(db, ja, "sprava", mid, False)
        return mid, False

    def potvrd(self, ja, id_spravy):
        with self.zamok, closing(self._db()) as db, db:
            self._zapis_zacni(db, ja)
            r = self._viditelna(db, ja, id_spravy)
            if not db.execute("SELECT 1 FROM dorucenia WHERE sprava_id = ? AND prijemca = ?", (r["id"], ja["identita"])).fetchone():
                raise nenajdene("nie_je_prijemca")
            db.execute("UPDATE dorucenia SET potvrdene = ? WHERE sprava_id = ? AND prijemca = ? AND potvrdene IS NULL",
                       (teraz(), r["id"], ja["identita"]))
            self._audit_zapisu(db, ja, "potvrdenie", r["id"], False)
        return True

    def stav(self, ja):
        with self.zamok, closing(self._db()) as db:
            ag = [{"id": r["id"], "status": "active", "lastSeen": r["lastSeen"], "role": r["role"] or ""}
                  for r in db.execute("SELECT * FROM ucastnici ORDER BY id")]
            clenovia = {}
            for r in db.execute("SELECT s.projectId p, s.agentId a FROM spravy s UNION SELECT s.projectId, d.prijemca FROM spravy s "
                                "JOIN dorucenia d ON d.sprava_id = s.id UNION SELECT projectId, ownerAgentId FROM ulohy WHERE projectId IS NOT NULL"):
                if r["p"] in ja["projekty"]:
                    clenovia.setdefault(r["p"], set()).add(r["a"])
        viditelni = {x for c in clenovia.values() for x in c} | {ja["identita"]}
        return {"agents": [a for a in ag if a["id"] in viditelni],
                "projects": [{"id": p, "name": p, "agents": sorted(x for x in c if x)} for p, c in sorted(clenovia.items())]}

    # ---------- ulohy ----------
    def ulohy(self, ja, vlastnik=None, projekt=None, limit=500, po=None):
        """Ulohy z projektov urovne od naposledy zmenenej; stranka obmedzena poctom aj bajtmi, vrati (ulohy, kurzor) (v6 N7)."""
        if projekt and projekt not in ja["projekty"]:
            return [], None
        sql_in, par_in = self._in(ja["projekty"])
        q, par = "SELECT * FROM ulohy WHERE projectId " + sql_in, list(par_in)
        if vlastnik:
            q, par = q + " AND ownerAgentId = ?", par + [vlastnik]
        if projekt:
            q, par = q + " AND projectId = ?", par + [projekt]
        if po:
            c, i = self._z_kurzora(po, TASK_RE)
            q, par = q + " AND (updatedAt < ? OR (updatedAt = ? AND id < ?))", par + [c, c, i]
        limit = max(1, min(1000, int(limit)))
        with self.zamok, closing(self._db()) as db:
            ts = [self._uloha(r) for r in db.execute(q + " ORDER BY updatedAt DESC, id DESC LIMIT ?", par + [limit + 1])]
        viac = len(ts) > limit
        ts = ts[:limit]
        n = v_bajtoch(ts)
        viac, ts = viac or n < len(ts), ts[:n]
        return ts, (self._kurzor(ts[-1], "updatedAt") if viac and ts else None)

    def _uloha_v_dosahu(self, db, ja, id_ulohy):
        if not TASK_RE.match(id_ulohy or ""):
            raise nenajdene("zly_tvar")
        r = db.execute("SELECT * FROM ulohy WHERE id = ?", (id_ulohy,)).fetchone()
        if not r:
            raise nenajdene("neexistuje")
        if r["projectId"] not in ja["projekty"]:
            raise nenajdene("mimo_urovne")
        return r

    def uloha(self, ja, id_ulohy):
        with self.zamok, closing(self._db()) as db:
            return self._uloha(self._uloha_v_dosahu(db, ja, id_ulohy))

    def zapis_ulohu(self, ja, uloha, idem=None):
        with self.zamok, closing(self._db()) as db, db:
            self._zapis_zacni(db, ja)
            povodne, h = self._idem(db, ja, idem, "uloha", uloha)
            if povodne:
                self._audit_zapisu(db, ja, "uloha", povodne, True)
                return povodne, True
            if uloha.get("projectId") not in ja["projekty"]:
                raise Odmietnute("mimo_urovne", "projekt nepatri urovni bota", 403)
            if not self._projekt_znamy(db, uloha.get("projectId")):
                raise Odmietnute("neznamy_projekt", "projekt neexistuje")
            if not db.execute("SELECT 1 FROM ucastnici WHERE id = ?", (uloha.get("ownerAgentId") or uloha["agentId"],)).fetchone():
                raise Odmietnute("neznamy_adresat", "vlastnik ulohy neexistuje")
            tid, t = "task_" + str(uuid.uuid4()), teraz()
            hist = [{"ts": t, "agentId": uloha["agentId"], "action": "create", "note": ""}]
            db.execute("INSERT INTO ulohy (id, projectId, ownerAgentId, creatorAgentId, title, description, status, acceptedAt, createdAt, updatedAt, history) "
                       "VALUES (?, ?, ?, ?, ?, ?, 'open', NULL, ?, ?, ?)",
                       (tid, uloha.get("projectId"), uloha.get("ownerAgentId") or uloha["agentId"], uloha["agentId"], uloha["title"],
                        uloha.get("description") or "", t, t, json.dumps(hist, ensure_ascii=False)))
            if h:
                db.execute("INSERT INTO idempotencia (identita_id, kluc, druh, telo_hash, vysledok, ts) VALUES (?, ?, 'uloha', ?, ?, ?)",
                           (ja["identita_id"], idem, h, tid, t))
            self._audit_zapisu(db, ja, "uloha", tid, False)
        return tid, False

    def zmen_ulohu(self, ja, id_ulohy, akcia, poznamka):
        if akcia not in AKCIE:
            raise Odmietnute("neznama_akcia", "neznama akcia", 400)
        with self.zamok, closing(self._db()) as db, db:
            self._zapis_zacni(db, ja)
            r = self._uloha_v_dosahu(db, ja, id_ulohy)
            if ja["identita"] not in (r["ownerAgentId"], r["creatorAgentId"]):
                raise Odmietnute("cudzia_uloha", "uloha patri inej identite", 403)
            t = teraz()
            hist = json.loads(r["history"]) + [{"ts": t, "agentId": ja["identita"], "action": akcia, "note": poznamka or ""}]
            db.execute("UPDATE ulohy SET status = ?, acceptedAt = ?, updatedAt = ?, history = ? WHERE id = ?",
                       (AKCIE[akcia] or r["status"], r["acceptedAt"] or (t if akcia == "accept" else None), t, json.dumps(hist, ensure_ascii=False), r["id"]))
            self._audit_zapisu(db, ja, "uloha." + akcia, r["id"], False)
            return self._uloha(db.execute("SELECT * FROM ulohy WHERE id = ?", (r["id"],)).fetchone())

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
class Privelke(Exception):
    pass


def aplikacia(ulozisko, token):
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def chyba(http, kod, text, dovod=""):
        """Chyba v tvare z TVAR-API.md: code = stabilny kod, audit_reason = interny dovod (len do auditu brany), error = text."""
        d = {"ok": False, "code": kod, "error": text}
        if dovod:
            d["audit_reason"] = dovod
        return JSONResponse(d, status_code=http)

    def odmietnute(e):
        return chyba(e.http, e.kod, e.text, e.dovod)

    def over_token(request):
        dany = request.headers.get("x-nexus-most-token", "")
        if not dany or not hmac.compare_digest(dany.encode("utf-8"), token.encode("utf-8")):
            return chyba(401, "zly_token", "chyba alebo zly token mosta")
        return None

    def smie(ja, operacia, projekt=None):
        """(kontext zuzeny na povolene projekty, None) alebo (None, 403 nepovolena_operacia)."""
        try:
            return obmedz(ja, operacia, projekt), None
        except Odmietnute as e:
            return None, odmietnute(e)

    def over(request):
        """Vrati (kontext ja, None) alebo (None, odpoved s chybou)."""
        zle = over_token(request)
        if zle:
            return None, zle
        h = request.headers
        try:
            ja = ulozisko.over_kontext(h.get("x-nexus-identity", ""), h.get("x-nexus-identity-id", ""), h.get("x-nexus-uroven", ""),
                                       h.get("x-nexus-uroven-id", ""), h.get("x-nexus-pripojenie", ""), h.get("x-nexus-generacia", ""),
                                       h.get("x-nexus-operacia", "-"))
        except Odmietnute as e:
            return None, odmietnute(e)
        try:
            ulozisko.zaznamenaj_ucastnika(ja)   # zapis az po uspesnom overeni, v transakcii s overenim odvolania (R7 k3)
        except Odmietnute as e:
            return None, odmietnute(e)
        return ja, None

    async def telo(request):
        """Telo JSON objekt; nad MAX_TELO -> Privelke uz pocas citania (Content-Length aj skutocna dlzka)."""
        try:
            if int(request.headers.get("content-length", "0") or 0) > MAX_TELO:
                raise Privelke()
        except ValueError:
            raise ValueError("zla dlzka tela")
        b = bytearray()
        async for kus in request.stream():
            b += kus
            if len(b) > MAX_TELO:
                raise Privelke()
        d = json.loads(bytes(b).decode("utf-8")) if b else {}
        if not isinstance(d, dict):
            raise ValueError("telo musi byt objekt JSON")
        return d

    async def nacitaj(request):
        """(telo, None) alebo (None, chybova odpoved 413/400)."""
        try:
            return await telo(request), None
        except Privelke:
            return None, chyba(413, "privelke_telo", "telo je privelke")
        except Exception:
            return None, chyba(400, "zle_telo", "telo nie je objekt JSON")

    def cislo(request, meno, predvolene):
        try:
            return int(request.query_params.get(meno, predvolene))
        except (ValueError, OverflowError):
            return predvolene

    def idem(request):
        k = request.headers.get("idempotency-key")
        if k is None:
            return None, None
        if not IDEM_RE.match(k):
            return None, chyba(400, "zly_kluc_idempotencie", "zly kluc idempotencie")
        return k, None

    async def autorizuj(request):
        zle = over_token(request)
        if zle:
            return zle
        d, zle = await nacitaj(request)
        if zle:
            return zle
        return JSONResponse(ulozisko.autorizuj(d.get("principal"), d.get("operation"), d.get("level") or "", d.get("identity") or "",
                                               d.get("connection")))

    async def zaloz_bota(request):
        """Bot vlastnika z konzoly cez branu: {principal, request_id, name, type, level_id}. Odpoved len id a mena."""
        zle = over_token(request)
        if zle:
            return zle
        d, zle = await nacitaj(request)
        if zle:
            return zle
        return JSONResponse(ulozisko.zaloz_bota(d.get("principal"), d.get("request_id"), d.get("name"), d.get("type"),
                                                d.get("level_id")))

    async def odvolanie(request):
        zle = over_token(request)
        if zle:
            return zle
        d, zle = await nacitaj(request)
        if zle:
            return zle
        g = d.get("revoked_generation")
        if not PRIPOJENIE_RE.match(str(d.get("connection") or "")) or isinstance(g, bool) or not isinstance(g, int) or g < 0:
            return chyba(400, "zle_odvolanie", "zle pripojenie alebo generacia")
        ulozisko.odvolaj_pripojenie(d["connection"], g)
        return JSONResponse({"ok": True})

    async def inbox(request):
        ja, zle = over(request)
        if zle:
            return zle
        if request.path_params["id"] != ja["identita"]:
            return chyba(404, "nenajdene", "nenajdene", "cudzi_inbox")
        ja, zle = smie(ja, "spravy.citat")
        if zle:
            return zle
        vsetky = request.query_params.get("unread", "true").lower() != "true"
        try:
            ms, dalsi = ulozisko.neprecitane(ja, cislo(request, "limit", 20), request.query_params.get("after") or None, vsetky)
        except Odmietnute as e:
            return odmietnute(e)
        return JSONResponse({"messages": ms, "nextCursor": dalsi, "nextCheckSeconds": DALSIA_KONTROLA_S})

    async def spravy(request):
        ja, zle = over(request)
        if zle:
            return zle
        if request.method == "GET":
            vlakno, projekt = request.query_params.get("thread") or "", request.query_params.get("project") or ""
            if not vlakno:
                return chyba(400, "chyba_vlakno", "chyba parameter thread")
            if not projekt:
                return chyba(400, "chyba_projekt", "chyba parameter project")
            ja, zle = smie(ja, "spravy.citat", projekt)
            if zle:
                return zle
            try:
                ms, starsi = ulozisko.vlakno(ja, projekt, vlakno, cislo(request, "limit", 30), request.query_params.get("before") or None)
            except Odmietnute as e:
                return odmietnute(e)
            return JSONResponse({"messages": ms, "olderCursor": starsi})
        k, zle = idem(request)
        if zle:
            return zle
        d, zle = await nacitaj(request)
        if zle:
            return zle
        if d.get("agentId") != ja["identita"]:
            return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
        ja, zle = smie(ja, "spravy.pisat", d.get("projectId"))
        if zle:
            return zle
        text, komu = d.get("text"), d.get("to")
        if not isinstance(text, str) or not text.strip():
            return chyba(400, "prazdny_text", "chyba text spravy")
        if not isinstance(komu, list) or not komu or not all(isinstance(x, str) and x.strip() for x in komu):
            return chyba(400, "chyba_adresat", "chyba adresat (to)")
        try:
            mid, opak = ulozisko.zapis_spravu(ja, {"agentId": ja["identita"], "sessionId": d.get("sessionId"), "projectId": d.get("projectId"),
                                                   "threadId": d.get("threadId") or None, "type": d.get("type") or "update", "subject": d.get("subject"),
                                                   "text": text, "to": [x.strip() for x in komu],
                                                   "replyToMessageId": d.get("replyToMessageId") or None}, k)
        except Odmietnute as e:
            return odmietnute(e)
        return JSONResponse({"ok": True, "messageId": mid, "id": mid, "replayed": opak})

    async def sprava(request):
        ja, zle = over(request)
        if zle:
            return zle
        ja, zle = smie(ja, "spravy.citat")
        if zle:
            return zle
        try:
            return JSONResponse({"message": ulozisko.sprava(ja, request.path_params["id"])})
        except Odmietnute as e:
            return odmietnute(e)

    async def potvrd(request):
        ja, zle = over(request)
        if zle:
            return zle
        d, zle = await nacitaj(request)
        if zle:
            return zle
        if d.get("agentId") not in (None, ja["identita"]):
            return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
        ja, zle = smie(ja, "spravy.potvrdit")
        if zle:
            return zle
        try:
            ulozisko.potvrd(ja, request.path_params["id"])
        except Odmietnute as e:
            return odmietnute(e)
        return JSONResponse({"ok": True})

    async def stav(request):
        ja, zle = over(request)
        if zle:
            return zle
        ja, zle = smie(ja, "spravy.citat")
        if zle:
            return zle
        return JSONResponse(ulozisko.stav(ja))

    async def ulohy(request):
        ja, zle = over(request)
        if zle:
            return zle
        if request.method == "GET":
            ja, zle = smie(ja, "ulohy.citat", request.query_params.get("project") or None)
            if zle:
                return zle
            try:
                ts, dalsi = ulozisko.ulohy(ja, request.query_params.get("owner") or None, request.query_params.get("project") or None,
                                           cislo(request, "limit", 500), request.query_params.get("after") or None)
            except Odmietnute as e:
                return odmietnute(e)
            return JSONResponse({"tasks": ts, "nextCursor": dalsi})
        k, zle = idem(request)
        if zle:
            return zle
        d, zle = await nacitaj(request)
        if zle:
            return zle
        if d.get("agentId") != ja["identita"]:
            return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
        if not isinstance(d.get("title"), str) or not d["title"].strip():
            return chyba(400, "chyba_nazov", "chyba nazov ulohy (title)")
        ja, zle = smie(ja, "ulohy.zalozit", d.get("projectId"))
        if zle:
            return zle
        try:
            tid, opak = ulozisko.zapis_ulohu(ja, {"agentId": ja["identita"], "projectId": d.get("projectId"), "ownerAgentId": d.get("ownerAgentId") or ja["identita"],
                                                  "title": d["title"], "description": d.get("description") or ""}, k)
        except Odmietnute as e:
            return odmietnute(e)
        return JSONResponse({"ok": True, "taskId": tid, "replayed": opak})

    async def uloha(request):
        ja, zle = over(request)
        if zle:
            return zle
        try:
            if request.method == "GET":
                return JSONResponse({"task": ulozisko.uloha(obmedz(ja, "ulohy.citat"), request.path_params["id"])})
            d, zle = await nacitaj(request)
            if zle:
                return zle
            if d.get("agentId") != ja["identita"]:
                return chyba(403, "chyba_odosielatela", "agentId nesedi s identitou")
            akcia = str(d.get("action") or "")
            if akcia in AKCIE:
                ja = obmedz(ja, "ulohy." + akcia)
            t = ulozisko.zmen_ulohu(ja, request.path_params["id"], str(d.get("action") or ""), str(d.get("note") or ""))
        except Odmietnute as e:
            return odmietnute(e)
        return JSONResponse({"ok": True, "task": t})

    async def zdravie(request):
        return JSONResponse({"ok": True, "most": "nexus-most"})

    async def chyba_uloziska(_request, exc):
        return odmietnute(exc)

    return Starlette(exception_handlers={Odmietnute: chyba_uloziska}, routes=[
        Route("/zdravie", zdravie, methods=["GET"]),
        Route("/api/levels/authorize", autorizuj, methods=["POST"]),
        Route("/api/connections/revoke", odvolanie, methods=["POST"]),
        Route("/api/bots/create", zaloz_bota, methods=["POST"]),
        Route("/api/agents/{id}/inbox", inbox, methods=["GET"]),
        Route("/api/messages", spravy, methods=["GET", "POST"]),
        Route("/api/messages/{id}", sprava, methods=["GET"]),
        Route("/api/messages/{id}/ack", potvrd, methods=["POST"]),
        Route("/api/state", stav, methods=["GET"]),
        Route("/api/tasks", ulohy, methods=["GET", "POST"]),
        Route("/api/tasks/{id}", uloha, methods=["GET", "PATCH"]),
    ])


def sluzba():
    import uvicorn
    os.umask(0o077)
    ulozisko = vytvor_ulozisko()
    token = zapis_token(TOKEN_SUBOR)
    uvicorn.run(aplikacia(ulozisko, token), host="127.0.0.1", port=PORT, log_level="warning", access_log=False)


def zname_identity(hodnota):
    """--zname-identity: agent_key z owner_manager_identity jadra, ciarkou, alebo @subor (jeden na riadok)."""
    if hodnota is None:
        raise ValueError("chyba zoznam agent_key jadra (--zname-identity); identitu mimo neho most nezalozi")
    if hodnota.startswith("@"):
        hodnota = open(hodnota[1:], encoding="utf-8").read().replace("\n", ",")
    vys = {x.strip() for x in hodnota.split(",") if x.strip()}
    if not vys or not all(IDENTITA_RE.match(x) for x in vys):
        raise ValueError("zoznam agent_key jadra je prazdny alebo ma zly tvar")
    return vys


def nacitaj_povolenia(u, subor, suchy=False, zname=None):
    """JSON {"roly": {meno: [operacie]}, "povolenia": [{identita, uroven, rola, projekty, zdroj?}]}. Najprv sa overi cely
    subor (katalog operacii, roly v subore alebo v ulozisku, existujuce urovne a ich projekty, identita presne ako
    agent_key v owner_manager_identity jadra zo zoznamu zname); az potom sa zapisuje. Neznama identita = chyba, nic sa
    nezapise ani nezalozi (aj pri --suchy)."""
    if zname is None:
        raise ValueError("chyba zoznam agent_key jadra (--zname-identity); identitu mimo neho most nezalozi")
    zname = set(zname)
    with open(subor, encoding="utf-8") as vstup:
        d = json.load(vstup)
    roly, vazby = d.get("roly") or {}, d.get("povolenia") or []
    if not isinstance(roly, dict) or not isinstance(vazby, list):
        raise ValueError("subor musi mat roly (objekt) a povolenia (zoznam)")
    for meno, ops in roly.items():
        if not ROLA_RE.match(meno) or not isinstance(ops, list) or not ops or any(o not in KATALOG_OPERACII for o in ops):
            raise ValueError("zla rola: " + str(meno))
    stav = u.urovne()
    urovne = {x["meno"]: set(x["projekty"]) for x in stav["urovne"]}
    id_urovne = {x["meno"]: x["id"] for x in stav["urovne"]}
    existuju = {i["meno"]: i["uroven_id"] for i in stav["identity"]}
    v_subore = {}
    zname_roly = set(roly) | set(u.povolenia()["roly"])
    for v in vazby:
        if not isinstance(v, dict) or not IDENTITA_RE.match(str(v.get("identita") or "")):
            raise ValueError("zla vazba: " + json.dumps(v, ensure_ascii=False)[:120])
        if v["identita"] not in zname:
            raise ValueError("neznama identita (nie je agent_key v owner_manager_identity jadra), nic nezapisane: " + v["identita"])
        if v.get("uroven") not in urovne:
            raise ValueError("uroven neexistuje: " + str(v.get("uroven")))
        # R7 k3: ta ista podmienka ako zapis (_uloz_povolenie): existujuca identita musi patrit tej istej urovni a subor
        # nesmie tu istu identitu viazat na dve urovne
        ciel = id_urovne[v["uroven"]]
        if existuju.get(v["identita"], ciel) != ciel or v_subore.setdefault(v["identita"], ciel) != ciel:
            raise ValueError("identita patri inej urovni, nic nezapisane: " + v["identita"])
        if v.get("rola") not in zname_roly:
            raise ValueError("rola neexistuje: " + str(v.get("rola")))
        if not v.get("projekty") or not set(v["projekty"]) <= urovne[v["uroven"]]:
            raise ValueError("projekt mimo urovne: " + str(v.get("identita")))
    if suchy:
        for v in vazby:
            print("identita %s: %s (uroven %s, rola %s, projekty %s)" % (
                v["identita"], "existuje" if v["identita"] in existuju else "zalozi sa (je v agent_key jadra)",
                v["uroven"], v["rola"], ",".join(v["projekty"])))
        print("subor je v poriadku: %d rol, %d vazieb (nic nezapisane)" % (len(roly), len(vazby)))
        return 0
    u.nacitaj_povolenia_naraz(roly, vazby, os.path.basename(subor))   # R7 k3: jedna transakcia
    print("zapisane: %d rol, %d vazieb" % (len(roly), len(vazby)))
    return 0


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
    r = sub.add_parser("uroven", help="zapise manazersku uroven (meno, nadradena, projekty, uid principalov); vypise jej stabilne id")
    r.add_argument("--meno", "--id", dest="meno", required=True)
    r.add_argument("--nadradena", default="")
    r.add_argument("--projekty", default="", help="zoznam projektov oddeleny ciarkou")
    r.add_argument("--uid", default="", help="uid principalov, ktori smu konat za uroven (ciarkou)")
    sub.add_parser("urovne", help="vypise urovne a identity")
    ro = sub.add_parser("rola", help="zapise rolu: vymenovane operacie z katalogu")
    ro.add_argument("--meno", required=True)
    ro.add_argument("--operacie", required=True, help="ciarkou; katalog: " + ",".join(KATALOG_OPERACII))
    po = sub.add_parser("povolenie", help="zapise vazbu identita -> uroven -> rola -> projekty")
    po.add_argument("--identita", required=True)
    po.add_argument("--uroven", required=True)
    po.add_argument("--rola", required=True)
    po.add_argument("--projekty", required=True)
    po.add_argument("--zdroj", default="cli")
    po.add_argument("--zname-identity", required=True, help="agent_key z owner_manager_identity jadra, ciarkou, alebo @subor")
    od = sub.add_parser("odober-povolenie", help="zmaze vazby identity (vsetky alebo podla roly a projektu)")
    od.add_argument("--identita", required=True)
    od.add_argument("--uroven", required=True)
    od.add_argument("--rola", default="")
    od.add_argument("--projekt", default="")
    sub.add_parser("povolenia", help="vypise roly a vazby")
    na = sub.add_parser("nacitaj-povolenia", help="nacita roly a vazby z JSON (roly, povolenia); --suchy len overi")
    na.add_argument("subor")
    na.add_argument("--suchy", action="store_true")
    na.add_argument("--zname-identity", required=True, help="agent_key z owner_manager_identity jadra, ciarkou, alebo @subor")
    a = p.parse_args(argv)
    if a.prikaz in (None, "sluzba"):
        return sluzba()
    u = UloziskoSqlite(SQLITE)
    if a.prikaz == "vloz":
        mid, _ = u.zapis_spravu(None, {"agentId": a.od, "projectId": a.projekt, "threadId": a.vlakno, "type": "question", "text": a.text, "to": [a.pre]},
                                overuj=False)
        print(mid)
        return 0
    if a.prikaz == "uroven":
        if not UROVEN_RE.match(a.meno) or (a.nadradena and not UROVEN_RE.match(a.nadradena)):
            print("zle meno urovne", file=sys.stderr)
            return 1
        try:
            uid = [int(x) for x in a.uid.replace(" ", "").split(",") if x]
            print(u.zapis_uroven(a.meno, a.nadradena, [x.strip() for x in a.projekty.split(",") if x.strip()], uid))
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 1
        return 0
    if a.prikaz == "urovne":
        print(json.dumps(u.urovne(), ensure_ascii=False, indent=1))
        return 0
    try:
        if a.prikaz == "rola":
            print(",".join(u.zapis_rolu(a.meno, a.operacie.split(","))))
            return 0
        if a.prikaz == "povolenie":
            if a.identita not in zname_identity(a.zname_identity):
                raise ValueError("neznama identita (nie je agent_key v owner_manager_identity jadra), nic nezapisane: " + a.identita)
            print(u.zapis_povolenie(a.identita, a.uroven, a.rola, a.projekty.split(","), a.zdroj))
            return 0
        if a.prikaz == "odober-povolenie":
            print(u.odober_povolenie(a.identita, a.uroven, a.rola or None, a.projekt or None))
            return 0
        if a.prikaz == "nacitaj-povolenia":
            return nacitaj_povolenia(u, a.subor, a.suchy, zname_identity(a.zname_identity))
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    if a.prikaz == "povolenia":
        print(json.dumps(u.povolenia(), ensure_ascii=False, indent=1))
        return 0
    st = u.stav_spravy(a.id)
    if not st:
        print("sprava neexistuje", file=sys.stderr)
        return 1
    print(json.dumps(st, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(hlavna())
