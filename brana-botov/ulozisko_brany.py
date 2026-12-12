# -*- coding: utf-8 -*-
"""
ulozisko_brany - transakcne ulozisko brany cloudovych botov (v5).

Jeden subor SQLite (WAL, synchronous=FULL): pripojenia, klienti OAuth, kody, tokeny, spotrebovane obnovovacie tokeny,
register botov, evidencia odoslanych a audit. Kazda zmena stavu je jedna transakcia BEGIN IMMEDIATE (plati aj medzi
procesmi); auditna udalost zmeny ide do tej istej transakcie. Stav v pamati sa nedrzi - co nie je potvrdene na disku,
neplati. Subor aj adresar vznikaju s pravami 0600/0700 nezavisle od umask. Tajomstva (kody adries, autorizacne kody,
tokeny) su v stave len ako sha256.
"""
import contextlib, hashlib, json, os, secrets, sqlite3, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS pripojenia (
  id TEXT PRIMARY KEY,                 -- netajne id pripojenia (con_<hex>), smie ist do auditu a vypisov
  kod_hash TEXT NOT NULL UNIQUE,       -- sha256 kodu adresy
  identita TEXT NOT NULL, identita_id TEXT NOT NULL, uroven TEXT NOT NULL, uroven_id TEXT NOT NULL,
  stav TEXT NOT NULL CHECK (stav IN ('nove', 'spojene', 'odvolane')),
  generacia INTEGER NOT NULL, plati_do REAL NOT NULL, zalozene REAL NOT NULL, zalozil TEXT NOT NULL,
  spojene REAL, klient TEXT, ip TEXT, odvolane REAL, odvolal TEXT, nahrada_za TEXT, nahradene_cim TEXT,
  zdroj_hash TEXT NOT NULL, verejny_klient TEXT);
CREATE INDEX IF NOT EXISTS pripojenia_identita ON pripojenia (identita_id, stav);
CREATE TABLE IF NOT EXISTS klienti (client_id TEXT PRIMARY KEY, pripojenie TEXT NOT NULL, data TEXT NOT NULL, ts REAL NOT NULL,
  verejny INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS klienti_pripojenie ON klienti (pripojenie);
CREATE TABLE IF NOT EXISTS kody (hash TEXT PRIMARY KEY, pripojenie TEXT NOT NULL, generacia INTEGER NOT NULL, client_id TEXT NOT NULL,
  data TEXT NOT NULL, exp REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tokeny (hash TEXT PRIMARY KEY, druh TEXT NOT NULL CHECK (druh IN ('at', 'rt')), pripojenie TEXT NOT NULL,
  generacia INTEGER NOT NULL, client_id TEXT NOT NULL, seria TEXT NOT NULL, scopes TEXT NOT NULL, zdroj_hash TEXT NOT NULL,
  exp REAL NOT NULL);
CREATE INDEX IF NOT EXISTS tokeny_seria ON tokeny (seria);
CREATE INDEX IF NOT EXISTS tokeny_pripojenie ON tokeny (pripojenie);
CREATE TABLE IF NOT EXISTS pouzite_rt (hash TEXT PRIMARY KEY, seria TEXT NOT NULL, pripojenie TEXT NOT NULL, exp REAL NOT NULL,
  client_id TEXT, generacia INTEGER, zdroj_hash TEXT);
CREATE TABLE IF NOT EXISTS boti (identita_id TEXT NOT NULL, tag TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (identita_id, tag));
CREATE TABLE IF NOT EXISTS dispecer (identita_id TEXT PRIMARY KEY, tag TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS odoslane (msg TEXT PRIMARY KEY, identita_id TEXT NOT NULL, bot TEXT NOT NULL, projekt TEXT, vlakno TEXT,
  ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS odoslane_vlakno ON odoslane (identita_id, projekt, vlakno);
-- odvolania, ktore jadro este nepotvrdilo: vznikaju v transakcii lokalneho odvolania, mazu sa az po overenom potvrdeni (N1)
CREATE TABLE IF NOT EXISTS cakajuce_odvolania (pripojenie TEXT PRIMARY KEY, generacia INTEGER NOT NULL, zalozene REAL NOT NULL,
  pokusov INTEGER NOT NULL DEFAULT 0, posledny REAL, kod TEXT);
-- B1 (boti grok-nexus): vnutorne pripojenia bez adresy a granty spustaca (len sha256, viazane na pripojenie a generaciu)
CREATE TABLE IF NOT EXISTS b1_pripojenia (pripojenie TEXT PRIMARY KEY, identita_id TEXT NOT NULL, zalozene REAL NOT NULL);
CREATE TABLE IF NOT EXISTS b1_granty (pripojenie TEXT PRIMARY KEY, generacia INTEGER NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  vydane REAL NOT NULL);
-- adresy navratu OAuth nastavene sprievodcom vlastnika (2001161); cast env je len v prostredi procesu
CREATE TABLE IF NOT EXISTS redirect_sprievodca (adresa TEXT PRIMARY KEY, zalozene REAL NOT NULL);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, udalost TEXT NOT NULL,
  pripojenie TEXT, zaznam TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_pripojenie ON audit (pripojenie, id);
CREATE INDEX IF NOT EXISTS audit_ts ON audit (ts);
"""


def sha(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def nove_id(predpona):
    return predpona + secrets.token_hex(8)


def sukromny_adresar(cesta):
    """Adresar 0700 vlastnika procesu (vytvori, inak overi a opravi prava)."""
    os.makedirs(cesta, mode=0o700, exist_ok=True)
    os.chmod(cesta, 0o700)


def fsync_adresar(cesta):
    fd = os.open(cesta, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Odmietnutie(Exception):
    """Odmietnutie vnutri transakcie: zmena aj audit sa POTVRDIA (napr. zneplatnena seria tokenov) a volajuci dostane
    povodnu chybu (chyba) az za transakciou - aj ked je to zmrazena vynimka SDK."""

    def __init__(self, chyba):
        super().__init__(str(chyba))
        self.chyba = chyba


class Ulozisko:
    def __init__(self, subor, retencia_dni=30, audit_dni=90, audit_max=500000, odoslane_dni=30):
        self.subor = subor
        self.retencia_s, self.audit_s, self.audit_max, self.odoslane_s = retencia_dni * 86400, audit_dni * 86400, audit_max, odoslane_dni * 86400
        adr = os.path.dirname(subor) or "."
        sukromny_adresar(adr)
        if not os.path.exists(subor):
            fd = os.open(subor, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            os.close(fd)
            fsync_adresar(adr)
        os.chmod(subor, 0o600)
        self._posledne_cistenie = 0.0
        with self.citaj() as db:
            db.executescript(SCHEMA)
            # v6 (N4): starsi subor dostane kontext spotrebovaneho RT; stare riadky bez neho sa neberu ako zhoda (fail-closed)
            stlpce = {r[1] for r in db.execute("PRAGMA table_info(pouzite_rt)")}
            for st, typ in (("client_id", "TEXT"), ("generacia", "INTEGER"), ("zdroj_hash", "TEXT")):
                if st not in stlpce:
                    db.execute("ALTER TABLE pouzite_rt ADD COLUMN %s %s" % (st, typ))
        for pripona in ("-wal", "-shm"):
            if os.path.exists(subor + pripona):
                os.chmod(subor + pripona, 0o600)

    def _spoj(self):
        db = sqlite3.connect(self.subor, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextlib.contextmanager
    def citaj(self):
        db = self._spoj()
        try:
            yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def transakcia(self):
        """BEGIN IMMEDIATE ... COMMIT. Vynimka = ROLLBACK, nic sa nezmeni; Odmietnutie = COMMIT a vynimka dalej.
        Po COMMIT je zmena na disku (synchronous=FULL)."""
        db = self._spoj()
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except Odmietnutie:
                db.execute("COMMIT")
                raise
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    # ---------- audit ----------
    @staticmethod
    def audit_v(db, udalost, zaznam, pripojenie=None):
        """Auditna udalost v transakcii volajuceho (zapise sa spolu so zmenou alebo vobec)."""
        db.execute("INSERT INTO audit (ts, udalost, pripojenie, zaznam) VALUES (?, ?, ?, ?)",
                   (time.time(), udalost, pripojenie, json.dumps(zaznam, ensure_ascii=False, separators=(",", ":"))))

    def audit(self, udalost, zaznam, pripojenie=None):
        with self.transakcia() as db:
            self.audit_v(db, udalost, zaznam, pripojenie)

    def audit_zaznamy(self, od_id=0, limit=100000):
        with self.citaj() as db:
            return [dict(json.loads(r["zaznam"]), _id=r["id"], _ts=r["ts"], _udalost=r["udalost"], _pripojenie=r["pripojenie"])
                    for r in db.execute("SELECT * FROM audit WHERE id > ? ORDER BY id LIMIT ?", (od_id, limit))]

    def posledne_volania(self):
        """Posledne volanie nastroja na kazdom pripojeni (z auditu, cez index)."""
        with self.citaj() as db:
            vys = {}
            for r in db.execute("SELECT a.pripojenie, a.ts, a.zaznam FROM audit a JOIN (SELECT pripojenie, MAX(id) m FROM audit "
                                "WHERE udalost = 'nastroj' AND pripojenie IS NOT NULL GROUP BY pripojenie) x ON x.m = a.id"):
                z = json.loads(r["zaznam"])
                vys[r["pripojenie"]] = {"ts": r["ts"], "nastroj": z.get("nastroj"), "ok": z.get("ok")}
            return vys

    # ---------- cistenie (retencia) ----------
    def vycisti(self, sila=False):
        t = time.time()
        if not sila and t - self._posledne_cistenie < 60:
            return
        self._posledne_cistenie = t
        with self.transakcia() as db:
            db.execute("DELETE FROM kody WHERE exp < ?", (t,))
            db.execute("DELETE FROM tokeny WHERE exp < ?", (t,))
            db.execute("DELETE FROM pouzite_rt WHERE exp < ?", (t,))
            # nove pripojenie po lehote: jeho klienti a kody neplatia; zaznam ostava na retenciu
            stare = [r["id"] for r in db.execute("SELECT id FROM pripojenia WHERE stav = 'nove' AND plati_do < ?", (t,))]
            for pid in stare:
                db.execute("DELETE FROM klienti WHERE pripojenie = ?", (pid,))
                db.execute("DELETE FROM kody WHERE pripojenie = ?", (pid,))
            hranica = t - self.retencia_s
            konce = [r["id"] for r in db.execute(
                "SELECT id FROM pripojenia WHERE (stav = 'odvolane' AND odvolane < ?) OR (stav = 'nove' AND plati_do < ?)", (hranica, hranica))]
            for pid in konce:
                for tab in ("klienti", "kody", "tokeny", "pouzite_rt", "b1_granty", "b1_pripojenia"):
                    db.execute("DELETE FROM %s WHERE pripojenie = ?" % tab, (pid,))
                db.execute("DELETE FROM pripojenia WHERE id = ?", (pid,))
            db.execute("DELETE FROM odoslane WHERE ts < ?", (t - self.odoslane_s,))
            db.execute("DELETE FROM audit WHERE ts < ?", (t - self.audit_s,))
            n = db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            if n > self.audit_max:
                db.execute("DELETE FROM audit WHERE id IN (SELECT id FROM audit ORDER BY id LIMIT ?)", (n - self.audit_max,))
