#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""nexus-core, milestone M1: the read-only Core API /api/v1/ of REDIMO Nexus.

Serves the register in the MariaDB schema `nexus` and a few legacy tables (project checklists, tasks of the old hub,
skills, quality matters) as JSON. Only GET is accepted. Every state value (limit, payment, device or session state)
carries measured_at, source and freshness; anything older than 24 h is returned as unverified_24h and missing values
are null with a reason, never an estimate. Callers prove themselves with an OpenID Connect access token (RS256, PS256
or ES256, keys from the identity provider's JWKS); in M1 only the D1 role (the CEO) gets data. No secret value is
ever returned, free text is masked (e-mail addresses, token-like strings, account and phone numbers).

The only write is the optional append-only audit log (table audit_log, hash chain), used for denied attempts and
for reads of the register by D1.

Dependencies: Python 3.12 standard library, PyMySQL, PyJWT with cryptography.
Usage: nexus_core.py --config core.json            run the service
       nexus_core.py --config core.json --check    validate the configuration and exit
       nexus_core.py --openapi [--module NAME]     print the OpenAPI description of the routes

Modules (core/modules/<name>.py, listed in the configuration under "modules") add read-only routes under
/api/v1/<name>/; see docs/modules.md.
"""
import argparse
import base64
import datetime as dt
import decimal
import gzip
import hashlib
import http.server
import importlib.util
import ipaddress
import json
import os
import queue
import re
import signal
import socketserver
import ssl
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid

import jwt
import pymysql
import pymysql.cursors

API = "/api/v1"
EMAIL_API_PATH = API + "/email"
API_VERSION = "1.0.0-m1"
UTC = dt.timezone.utc
HERE = os.path.dirname(os.path.abspath(__file__))
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
ALLOWED_ALGS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384")
TOKEN_CHARS = re.compile(r"^[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+$")
REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{8,64}$")
FORBIDDEN_CONFIG_WORDS = re.compile(r"(?i)(password|passwd|secret|token|private|apikey|api_key)")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
EX_CONFIG = 78
MODULE_NAME = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
MODULES_DIR = os.path.join(HERE, "modules")
DEFAULT_INTERVALS = {"register": 300, "seat_limit": 900, "device_seen": 900, "app_client": 3600, "payment": 86400, "live": 60, "legacy_hub": 900}
MASKS = (
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(r"(?:sk-[A-Za-z0-9_\-]{16,}|xai-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9\-]{10,}"
                r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,}|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,})"), "[secret]"),
    (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b"), "[account]"),
    (re.compile(r"(?<![\w+])\+\d{1,3}(?:[ \-]?\d){8,12}\b"), "[phone]"),
)


# ------------------------------------------------------------------ small helpers

def utcnow():
    return dt.datetime.now(UTC).replace(tzinfo=None)


def iso(v):
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        if v.tzinfo is not None:
            v = v.astimezone(UTC).replace(tzinfo=None)
        return v.isoformat(timespec="milliseconds") + "Z"
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v)


def num(v):
    if v is None:
        return None
    if isinstance(v, decimal.Decimal):
        return float(v)
    return v


def money(v):
    return None if v is None else format(v, "f") if isinstance(v, decimal.Decimal) else str(v)


def flag(v):
    return None if v is None else bool(v)


def mask(s, maxlen=None):
    """Free text from the register or the legacy tables, with personal and secret-like values replaced."""
    if s is None:
        return None
    s = str(s)
    for rx, repl in MASKS:
        s = rx.sub(repl, s)
    if maxlen and len(s) > maxlen:
        return s[:maxlen].rstrip() + "…"
    return s


def json_default(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return iso(v)
    if isinstance(v, decimal.Decimal):
        return format(v, "f")
    raise TypeError("not serialisable: %s" % type(v).__name__)


def dumps(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"), default=json_default)


def log(level, event, **kw):
    rec = {"ts": iso(utcnow()), "level": level, "event": event}
    rec.update(kw)
    sys.stdout.write(dumps(rec) + "\n")
    sys.stdout.flush()


def freshness(measured_at, interval_s, now):
    if measured_at is None:
        return "unknown"
    age = (now - measured_at).total_seconds()
    if age > 86400:
        return "unverified_24h"
    return "fresh" if age <= 2 * interval_s else "stale"


FRESH_ORDER = {"fresh": 0, "stale": 1, "unverified_24h": 2, "unknown": 3}


def state(value, measured_at, source, interval_s, now, reason=None):
    o = {"value": value, "measured_at": iso(measured_at), "source": source, "freshness": freshness(measured_at, interval_s, now)}
    if value is None:
        o["reason"] = reason or "not_measured"
    return o


def read_release():
    v = os.environ.get("NEXUS_RELEASE", "").strip()
    if not v:
        try:
            with open(os.path.join(HERE, "RELEASE"), encoding="ascii") as f:
                v = f.read().strip()
        except OSError:
            v = "dev"
    return v if re.fullmatch(r"[0-9a-f]{7,40}|dev", v) else "unknown"


RELEASE = read_release()


class ApiError(Exception):
    def __init__(self, status, code, detail="", retryable=False, headers=None):
        super().__init__(code)
        self.status, self.code, self.detail, self.retryable, self.headers = status, code, detail, retryable, headers or {}


class DependencyDown(Exception):
    pass


# ------------------------------------------------------------------ configuration

def load_config(path):
    with open(path, encoding="utf-8") as f:
        c = json.load(f)
    problems = []

    def walk(o, where):
        if isinstance(o, dict):
            for k, v in o.items():
                if FORBIDDEN_CONFIG_WORDS.search(k):
                    problems.append("key %s.%s looks like a secret; secrets belong in the vault" % (where, k))
                walk(v, where + "." + k)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, "%s[%d]" % (where, i))
    walk(c, "config")
    for k in ("listen", "db", "auth"):
        if k not in c:
            problems.append("missing section: %s" % k)
    db = c.get("db", {})
    for k in ("unix_socket", "user", "database", "legacy_database"):
        if not db.get(k):
            problems.append("db.%s is required" % k)
    for k in ("database", "legacy_database"):
        if db.get(k) and not IDENT.match(db[k]):
            problems.append("db.%s is not a plain identifier" % k)
    a = c.get("auth", {})
    for k in ("issuer", "jwks_uri", "audience", "d1_role"):
        if not a.get(k):
            problems.append("auth.%s is required" % k)
    if a.get("jwks_uri") and not re.match(r"^https?://", a["jwks_uri"]):
        problems.append("auth.jwks_uri must be http(s)")
    if a.get("jwks_uri", "").startswith("http://") and not a.get("allow_plain_http_jwks"):
        problems.append("auth.jwks_uri over plain http needs auth.allow_plain_http_jwks (tests only)")
    for alg in a.get("algorithms", ["RS256"]):
        if alg not in ALLOWED_ALGS:
            problems.append("auth.algorithms: %s is not allowed" % alg)
    if not isinstance(c.get("listen"), list) or not c.get("listen"):
        problems.append("listen must be a non-empty list")
    else:
        for i, l in enumerate(c["listen"]):
            try:
                loop = ipaddress.ip_address(str(l.get("host", ""))).is_loopback
            except ValueError:
                problems.append("listen[%d].host must be an IP address" % i)
                loop = True
            if not isinstance(l.get("port"), int) or not 1 <= l["port"] <= 65535:
                problems.append("listen[%d].port is invalid" % i)
            t = l.get("tls")
            if t is not None:
                if not isinstance(t, dict) or not t.get("cert") or bool(t.get("key_file")) == bool(t.get("key_env")):
                    problems.append("listen[%d].tls needs cert and exactly one of key_file or key_env" % i)
                elif t.get("key_env") and not ENV_NAME.match(str(t["key_env"])):
                    problems.append("listen[%d].tls.key_env is not a plain variable name" % i)
            if t is None and not loop and not l.get("allow_plain_http"):
                problems.append("listen[%d]: a non-loopback listener needs tls (or allow_plain_http for tests)" % i)
    for k, v in c.get("freshness_s", {}).items():
        if k not in DEFAULT_INTERVALS or not isinstance(v, int) or v <= 0:
            problems.append("freshness_s.%s is invalid" % k)
    mods = c.get("modules", [])
    if not isinstance(mods, list) or len(set(map(str, mods))) != len(mods):
        problems.append("modules must be a list of distinct names")
    else:
        for m in mods:
            if not isinstance(m, str) or not MODULE_NAME.match(m):
                problems.append("modules: %r is not a module name" % (m,))
            elif not module_file_ok(module_path(m)):
                problems.append("modules: %s has no file core/modules/%s.py" % (m, m))
    mc = c.get("module_config", {})
    if not isinstance(mc, dict) or any(k not in (mods if isinstance(mods, list) else []) for k in mc):
        problems.append("module_config may only hold sections of the listed modules")
    for p in c.get("checklist_exclude_prefixes", ["mailbox"]):
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", p):
            problems.append("checklist_exclude_prefixes: %r is invalid" % p)
    return c, problems


# ------------------------------------------------------------------ database

class DB:
    """Small pool of read-only connections (unix_socket login, session read only, statement timeout, UTC)."""

    def __init__(self, c):
        self.c = c
        self.idle = queue.LifoQueue()
        self.slots = threading.BoundedSemaphore(int(c.get("pool_size", 4)))

    def open(self, read_only=True):
        init = "SET SESSION time_zone='+00:00', SESSION max_statement_time=%d" % int(self.c.get("statement_timeout_s", 10))
        if read_only:
            init += ", SESSION tx_read_only=1"
        return pymysql.connect(unix_socket=self.c["unix_socket"], user=self.c["user"], database=self.c["database"], charset="utf8mb4",
                               autocommit=True, connect_timeout=int(self.c.get("connect_timeout_s", 5)),
                               read_timeout=int(self.c.get("read_timeout_s", 20)), write_timeout=int(self.c.get("read_timeout_s", 20)),
                               cursorclass=pymysql.cursors.DictCursor, init_command=init)

    def run(self, fn):
        if not self.slots.acquire(timeout=10):
            raise DependencyDown("pool_exhausted")
        try:
            for attempt in (1, 2):
                try:
                    con = self.idle.get_nowait()
                except queue.Empty:
                    try:
                        con = self.open()
                    except Exception as e:
                        raise DependencyDown("connect:%s" % type(e).__name__)
                try:
                    with con.cursor() as cur:
                        res = fn(cur)
                    self.idle.put(con)
                    return res
                except (pymysql.err.OperationalError, pymysql.err.InterfaceError) as e:
                    try:
                        con.close()
                    except Exception:
                        pass
                    if attempt == 2:
                        raise DependencyDown("query:%s:%s" % (type(e).__name__, e.args[0] if e.args else ""))
                except Exception:
                    try:
                        con.close()
                    except Exception:
                        pass
                    raise
        finally:
            self.slots.release()

    def all(self, sql, args=()):
        def q(cur):
            cur.execute(sql, args)
            return cur.fetchall()
        return self.run(q)

    def one(self, sql, args=()):
        rows = self.all(sql, args)
        return rows[0] if rows else None


class Audit:
    """Append-only audit log with a hash chain. A failed audit write is logged and never breaks a read."""

    # annex A.4.1: client_ip is outside the hash, because it is emptied after its retention period
    COLS = ("occurred_at", "origin", "actor_ref", "identity_id", "action", "object_type", "object_id", "request_id", "result", "detail_json")
    LOCK = "nexus.audit_log"

    def __init__(self, db, enabled):
        self.db, self.enabled = db, enabled
        self.lock = threading.Lock()
        self.con = None

    @classmethod
    def chain_hash(cls, prev, row):
        """hash = sha256(prev_hash + canonical JSON of the columns in COLS); occurred_at as ISO with milliseconds."""
        vals = [row.get(c) for c in cls.COLS]
        vals[0] = iso(vals[0])
        return hashlib.sha256((prev + dumps(vals)).encode("utf-8")).hexdigest()

    @classmethod
    def verify(cls, db):
        rows = db.all("SELECT id, %s, prev_hash, hash FROM audit_log ORDER BY id" % ", ".join(cls.COLS))
        prev = "0" * 64
        for r in rows:
            if r["prev_hash"] != prev or cls.chain_hash(prev, r) != r["hash"]:
                return {"rows": len(rows), "ok": False, "first_bad_id": r["id"]}
            prev = r["hash"]
        return {"rows": len(rows), "ok": True, "first_bad_id": None, "last_hash": prev}

    def write(self, **row):
        if not self.enabled:
            return
        with self.lock:
            try:
                if self.con is None:
                    self.con = self.db.open(read_only=False)
                with self.con.cursor() as cur:
                    cur.execute("SELECT GET_LOCK(%s, 5) AS l", (self.LOCK,))
                    if (cur.fetchone() or {}).get("l") != 1:
                        raise RuntimeError("audit lock not granted")
                    try:
                        cur.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1", ())
                        prev = (cur.fetchone() or {}).get("hash") or "0" * 64
                        t = row.get("occurred_at") or utcnow()
                        row = dict(row, occurred_at=t.replace(microsecond=t.microsecond // 1000 * 1000))
                        vals = [row.get(c) for c in self.COLS]
                        cur.execute("INSERT INTO audit_log (%s, client_ip, prev_hash, hash) VALUES (%s)"
                                    % (", ".join(self.COLS), ", ".join(["%s"] * (len(self.COLS) + 3))),
                                    vals + [row.get("client_ip"), prev, self.chain_hash(prev, row)])
                    finally:
                        cur.execute("DO RELEASE_LOCK(%s)", (self.LOCK,))
            except Exception as e:
                log("error", "audit_write_failed", error=type(e).__name__, detail=str(e)[:200])
                try:
                    if self.con is not None:
                        self.con.close()
                except Exception:
                    pass
                self.con = None


# ------------------------------------------------------------------ authentication

class Auth:
    def __init__(self, c):
        self.c = c
        self.algs = [a for a in c.get("algorithms", ["RS256"]) if a in ALLOWED_ALGS]
        self.lock = threading.Lock()
        self.keys, self.fetched_at, self.last_try = {}, 0.0, -1e9
        self.cache_s = float(c.get("jwks_cache_s", 600))

    def _fetch(self):
        ctx = ssl.create_default_context(cafile=self.c.get("ca_file") or None)
        req = urllib.request.Request(self.c["jwks_uri"], headers={"Accept": "application/json", "User-Agent": "nexus-core"})
        with urllib.request.urlopen(req, timeout=float(self.c.get("jwks_timeout_s", 5)), context=ctx) as r:
            body = r.read(1000001)
        if len(body) > 1000000:
            raise ValueError("jwks too large")
        keys = {}
        for k in json.loads(body).get("keys", []):
            if not isinstance(k, dict) or k.get("use") not in (None, "sig") or k.get("kty") not in ("RSA", "EC") or not k.get("kid"):
                continue
            try:
                keys[k["kid"]] = (jwt.PyJWK(k), k.get("alg"))
            except Exception:
                continue
        if not keys:
            raise ValueError("no usable signing keys")
        return keys

    def key_for(self, kid):
        now = time.monotonic()
        with self.lock:
            current = self.keys and now - self.fetched_at < self.cache_s
            if kid in self.keys and current:
                return self.keys[kid]
            if now - self.last_try >= (2 if not self.keys else 30):
                self.last_try = now
                try:
                    self.keys, self.fetched_at = self._fetch(), now
                except Exception as e:
                    log("warning", "jwks_fetch_failed", error=type(e).__name__)
                    if not self.keys or now - self.fetched_at > 86400:
                        raise DependencyDown("jwks")
            if not self.keys:
                raise DependencyDown("jwks")
            return self.keys.get(kid)

    def status(self):
        """For /health: are the identity provider's signing keys loaded and how old are they. Loads them when the cache
        is old (same throttle as for tokens); the empty key id never exists, so nothing else happens."""
        try:
            self.key_for("")
        except DependencyDown:
            pass
        with self.lock:
            if not self.keys:
                return {"state": "no_keys", "keys": 0, "age_s": None}
            age = int(time.monotonic() - self.fetched_at)
            return {"state": "ok" if age <= 2 * self.cache_s else "stale", "keys": len(self.keys), "age_s": age}

    def verify(self, token):
        if len(token) > 8192 or not TOKEN_CHARS.match(token):
            raise ApiError(401, "unauthenticated", "malformed token")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise ApiError(401, "unauthenticated", "malformed token")
        alg, kid = header.get("alg"), header.get("kid")
        if alg not in self.algs or not isinstance(kid, str):
            raise ApiError(401, "unauthenticated", "unsupported token")
        found = self.key_for(kid)
        if found is None:
            raise ApiError(401, "unauthenticated", "unknown signing key")
        key, key_alg = found
        if key_alg and key_alg != alg:
            raise ApiError(401, "unauthenticated", "algorithm does not match the key")
        try:
            claims = jwt.decode(token, key.key, algorithms=[alg], audience=self.c["audience"], issuer=self.c["issuer"],
                                leeway=int(self.c.get("leeway_s", 30)), options={"require": ["exp", "iat", "iss", "aud", "sub"]})
        except jwt.ExpiredSignatureError:
            raise ApiError(401, "unauthenticated", "token expired")
        except jwt.PyJWTError:
            raise ApiError(401, "unauthenticated", "token rejected")
        typ = claims.get("typ")
        if typ is not None and str(typ).lower() != "bearer":
            raise ApiError(401, "unauthenticated", "not an access token")
        who = {"sub": str(claims["sub"])[:190], "azp": claims.get("azp"), "acr": claims.get("acr")}
        allowed = self.c.get("allowed_azp")
        if allowed and claims.get("azp") not in allowed:
            raise ApiError(403, "scope_denied", "client is not allowed", headers={"_who": who})
        roles = set()
        for path in self.c.get("role_claims", ["realm_access.roles"]):
            v = claims
            for part in path.split("."):
                v = v.get(part) if isinstance(v, dict) else None
            if isinstance(v, list):
                roles.update(str(x) for x in v)
        if self.c["d1_role"] not in roles:
            raise ApiError(403, "trust_too_low", "the role for trust level D1 is missing", headers={"_who": who})
        who["trust"] = "D1"
        return who


class Bucket:
    def __init__(self, per_minute):
        self.rate, self.cap = per_minute / 60.0, float(per_minute)
        self.tokens, self.t = self.cap, time.monotonic()
        self.lock = threading.Lock()

    def take(self):
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.cap, self.tokens + (now - self.t) * self.rate)
            self.t = now
            if self.tokens >= 1:
                self.tokens -= 1
                return 0
            return int((1 - self.tokens) / self.rate) + 1


class FailedAuth:
    """Counts rejected tokens per client address in a sliding 10 minute window."""

    def __init__(self, limit):
        self.limit = limit
        self.hits = {}
        self.lock = threading.Lock()

    def blocked(self, ip):
        with self.lock:
            now = time.monotonic()
            h = [t for t in self.hits.get(ip, []) if now - t < 600]
            self.hits[ip] = h
            return len(h) >= self.limit

    def add(self, ip):
        with self.lock:
            self.hits.setdefault(ip, []).append(time.monotonic())
            if len(self.hits) > 10000:
                self.hits.clear()


# ------------------------------------------------------------------ routes and parameters

PATH_PARAM = {"id": r"[1-9][0-9]{0,17}", "key": r"[A-Za-z0-9._:\-]{1,160}", "task_id": r"[A-Za-z0-9._:\-]{1,64}"}
COMMON_LIST = {"limit": ("int:1:MAX", "page size, default from the configuration (50), at most 200"),
               "cursor": ("cursor", "opaque position returned as page.next_cursor")}
ACTIVE = ("enum:1|0|all", "1 = active records (default), 0 = retired, all = both")
QTEXT = ("text:80", "case-insensitive search in the name and the key")


class Route:
    def __init__(self, name, template, fn, summary, params=None, listing=False, auth="d1", etag=True, audit=True, obj_arg=None, sensitive=False):
        self.name, self.template, self.fn, self.summary = name, template, fn, summary
        self.params = dict(params or {})
        if listing:
            self.params.update(COMMON_LIST)
        self.listing, self.auth, self.etag, self.audit = listing, auth, etag, audit
        self.obj_arg, self.sensitive = obj_arg, bool(sensitive)  # audit: which path parameter names the object; mark reads of sensitive data
        self.regex = re.compile("^" + re.sub(r"\{(\w+)\}", lambda m: "(?P<%s>%s)" % (m.group(1), PATH_PARAM[m.group(1)]), template) + "$")
        if obj_arg is not None and obj_arg not in self.regex.groupindex:
            raise ValueError("route %s: obj_arg %r is not a path parameter of %s" % (name, obj_arg, template))


def parse_params(route, raw_qs, page_max):
    try:
        pairs = urllib.parse.parse_qsl(raw_qs, keep_blank_values=True, max_num_fields=30)
    except ValueError:
        raise ApiError(400, "invalid_request", "query string is not readable")
    email_route = route.name.startswith("email.")
    seen = {}
    for k, v in pairs:
        if k in seen:
            detail = "duplicate parameter" if email_route else "duplicate parameter: %s" % k[:40]
            raise ApiError(400, "invalid_request", detail)
        seen[k] = v
    out = {}
    for k, v in seen.items():
        spec = route.params.get(k)
        if spec is None:
            detail = "unknown parameter" if email_route else "unknown parameter: %s" % k[:40]
            raise ApiError(400, "invalid_request", detail)
        kind = spec[0].replace("MAX", str(page_max))
        out[k] = convert(kind, v, k, route.name)
    return out


def convert(kind, v, name, route_name):
    bad = ApiError(400, "invalid_request", "invalid value for %s" % name)
    parts = kind.split(":", 1)
    if parts[0] == "int":
        lo, hi = (int(x) for x in parts[1].split(":"))
        if not re.fullmatch(r"-?[0-9]{1,18}", v):
            raise bad
        n = int(v)
        if not lo <= n <= hi:
            raise bad
        return n
    if parts[0] == "enum":
        if v not in parts[1].split("|"):
            raise bad
        return v
    if parts[0] == "list":
        allowed = parts[1].split("|")
        vals = [x for x in v.split(",") if x]
        if not vals or len(vals) > 20 or any(x not in allowed for x in vals):
            raise bad
        return vals
    if parts[0] == "keys":
        vals = [x for x in v.split(",") if x]
        if not vals or len(vals) > 20 or any(not re.fullmatch(r"[A-Za-z0-9._:\-]{1,190}", x) for x in vals):
            raise bad
        return vals
    if parts[0] == "text":
        if len(v) > int(parts[1]) or any(ord(ch) < 32 for ch in v):
            raise bad
        return v.strip()
    if parts[0] == "cursor":
        try:
            if len(v) > 600 or not re.fullmatch(r"[A-Za-z0-9_\-]+", v):
                raise ValueError
            d = json.loads(base64.urlsafe_b64decode(v + "=" * (-len(v) % 4)))
            if not isinstance(d, dict) or d.get("r") != route_name or not isinstance(d.get("p"), list):
                raise ValueError
            return d["p"]
        except (ValueError, TypeError):
            raise ApiError(400, "invalid_request", "cursor is not valid for this list")
    raise bad


def enc_cursor(route_name, pos):
    raw = dumps({"r": route_name, "p": pos}).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# ------------------------------------------------------------------ request context

class Ctx:
    def __init__(self, app, route, params, path_args, who, request_id):
        self.app, self.route, self.params, self.args, self.who, self.request_id = app, route, params, path_args, who, request_id
        self.db, self.cfg, self.now, self.L = app.db, app.cfg, utcnow(), app.legacy
        self.meta_extra = {}
        self._register = None

    def interval(self, name):
        return int(self.cfg.get("freshness_s", {}).get(name, DEFAULT_INTERVALS[name]))

    def register(self):
        if self._register is None:
            r = self.app.register_snapshot()
            if r is None:
                self._register = {"import_run_id": None, "measured_at": None, "source": "nexus.import_run", "freshness": "unknown", "reason": "no_import_yet"}
            else:
                self._register = {"import_run_id": r["id"], "measured_at": iso(r["source_snapshot_at"]), "source": "nexus.import_run",
                                  "freshness": freshness(r["source_snapshot_at"], self.interval("register"), self.now)}
        return self._register

    def active_filter(self, alias="", default="1"):
        a = self.params.get("active", default)
        col = (alias + "." if alias else "") + "is_active"
        return [] if a == "all" else ["%s = %d" % (col, 1 if a == "1" else 0)]

    def page(self, select_sql, where, args, keys, desc=False):
        """Keyset pagination. keys: [(sql expression, row key, kind)] with kind int | str | dt; the order is stable."""
        limit = self.params.get("limit", min(int(self.cfg.get("page", {}).get("default", 50)), self.app.page_max))
        pos = self.params.get("cursor")
        where, args = list(where), list(args)
        if pos is not None:
            if len(pos) != len(keys):
                raise ApiError(400, "invalid_request", "cursor is not valid for this list")
            vals = []
            for (expr, rk, kind), v in zip(keys, pos):
                try:
                    if kind == "int":
                        if not isinstance(v, int) or isinstance(v, bool):
                            raise ValueError
                        vals.append(v)
                    elif kind == "dt":
                        vals.append(dt.datetime.fromisoformat(str(v).rstrip("Z")))
                    else:
                        if not isinstance(v, str) or len(v) > 200:
                            raise ValueError
                        vals.append(v)
                except (ValueError, TypeError):
                    raise ApiError(400, "invalid_request", "cursor is not valid for this list")
            op = "<" if desc else ">"
            ors = []
            for i in range(len(keys)):
                parts = ["%s = %%s" % keys[j][0] for j in range(i)] + ["%s %s %%s" % (keys[i][0], op)]
                ors.append("(" + " AND ".join(parts) + ")")
                args.extend(vals[:i] + [vals[i]])
            where.append("(" + " OR ".join(ors) + ")")
        order = ", ".join("%s %s" % (k[0], "DESC" if desc else "ASC") for k in keys)
        sql = select_sql + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY " + order + " LIMIT %s"
        rows = self.db.all(sql, args + [limit + 1])
        more = len(rows) > limit
        rows = rows[:limit]
        nxt = None
        if more and rows:
            last = rows[-1]
            pos = []
            for expr, rk, kind in keys:
                v = last[rk]
                pos.append(v.isoformat() if isinstance(v, dt.datetime) else v)
            nxt = enc_cursor(self.route.name, pos)
        return rows, {"limit": limit, "next_cursor": nxt}


# ------------------------------------------------------------------ shared builders

def latest_windows(ctx, seat_ids=None):
    sql = ("SELECT id, seat_id, window_kind, used_pct, remaining_amount, resets_at, window_absent, measured_at, measure_method, source, error_code "
           "FROM v_seat_limit_latest")
    args = []
    if seat_ids is not None:
        seat_ids = sorted(set(i for i in seat_ids if i))
        if not seat_ids:
            return {}
        sql += " WHERE seat_id IN (%s)" % ", ".join(["%s"] * len(seat_ids))
        args = seat_ids
    out = {}
    for r in ctx.db.all(sql + " ORDER BY seat_id, window_kind, id", args):
        out.setdefault(r["seat_id"], []).append(window_obj(ctx, r))
    return out


def window_obj(ctx, r):
    src = "%s:%s" % (r["source"], r["measure_method"])
    reason = "window_absent" if r["window_absent"] else (r["error_code"] or "not_measured")
    return {"window_kind": r["window_kind"],
            "used_pct": state(num(r["used_pct"]), r["measured_at"], src, ctx.interval("seat_limit"), ctx.now, reason=reason),
            "remaining_amount": money(r["remaining_amount"]), "resets_at": iso(r["resets_at"]),
            "window_absent": bool(r["window_absent"]), "error_code": r["error_code"]}


def limit_summary(ctx, windows):
    warn = float(ctx.cfg.get("thresholds", {}).get("limit_warn_pct", 80))
    if not windows:
        return {"level": "unknown", "max_used_pct": None, "window_kind": None, "measured_at": None, "freshness": "unknown", "reason": "not_measured"}
    worst_fresh = max((w["used_pct"]["freshness"] for w in windows), key=lambda f: FRESH_ORDER[f])
    vals = [(w["used_pct"]["value"], w) for w in windows if w["used_pct"]["value"] is not None]
    last = max((w["used_pct"]["measured_at"] or "" for w in windows), default=None) or None
    if not vals:
        return {"level": "unknown", "max_used_pct": None, "window_kind": None, "measured_at": last, "freshness": worst_fresh, "reason": "not_measured"}
    mx, w = max(vals, key=lambda x: x[0])
    level = "crit" if mx >= 100 else "warn" if mx >= warn else "ok"
    if level == "ok" and worst_fresh in ("unverified_24h", "unknown"):
        level = "warn"
    return {"level": level, "max_used_pct": mx, "window_kind": w["window_kind"], "measured_at": last, "freshness": worst_fresh,
            "source": w["used_pct"]["source"]}


def subscription_payment(ctx, s):
    nxt = s["renews_at"] or s["period_end"]
    return {"next_expected": iso(nxt), "basis": "renews_at" if s["renews_at"] else "period_end" if s["period_end"] else None,
            "days_until": (nxt - ctx.now.date()).days if nxt else None,
            "status": state(s["payment_status"], s["status_checked_at"], "nexus.subscription", ctx.interval("payment"), ctx.now,
                            reason="status_not_checked"),
            "evidence_level": s["evidence_level"],
            "price": {"amount": money(s["price_amount"]), "currency": s["currency"], "includes_vat": flag(s["price_includes_vat"]),
                      "cadence": s["cadence"]}}


SUB_COLS = ("s.id, s.subscription_key, s.provider_id, pv.provider_key, pv.display_name AS provider_name, s.plan_name, s.account_label, "
            "s.billing_kind, s.price_amount, s.currency, s.price_includes_vat, s.cadence, s.renews_at, s.period_end, s.payment_status, "
            "s.status_checked_at, s.evidence_level, s.payer_label, s.source_ref, s.is_active")


def sub_obj(ctx, s):
    return {"id": s["id"], "subscription_key": s["subscription_key"], "provider": {"id": s["provider_id"], "key": s["provider_key"], "name": s["provider_name"]},
            "plan_name": s["plan_name"], "account_label": mask(s["account_label"]), "billing_kind": s["billing_kind"],
            "payer_label": mask(s["payer_label"]), "payment": subscription_payment(ctx, s), "is_active": bool(s["is_active"])}


def device_state(ctx, d):
    return state(d["status"], d["last_seen_at"], "nexus.device:%s" % (d.get("last_seen_source") or "unknown"), ctx.interval("device_seen"), ctx.now,
                 reason="never_seen")


DEV_COLS = ("d.id, d.device_key, d.display_name, d.device_class, d.device_kind, d.parent_device_id, d.pve_vmid, d.os_name, d.os_version, "
            "d.agent_use, d.user_consent, d.consent_at, d.management, d.status, d.last_seen_at, d.last_seen_source, d.is_active")


def dev_obj(ctx, d):
    return {"id": d["id"], "device_key": d["device_key"], "display_name": mask(d["display_name"]), "device_class": d["device_class"],
            "device_kind": d["device_kind"], "parent_device_id": d["parent_device_id"], "pve_vmid": d["pve_vmid"],
            "os": {"name": d["os_name"], "version": d["os_version"]}, "agent_use": d["agent_use"],
            "user_consent": {"value": d["user_consent"], "at": iso(d["consent_at"])}, "management": d["management"],
            "status": device_state(ctx, d), "is_active": bool(d["is_active"])}


AGENT_COLS = ("a.id, a.agent_key, a.display_name, a.agent_kind, a.model_family, a.seat_id, a.primary_device_id, a.autonomy_level, "
              "a.trust_level_code, a.status, a.is_active, a.updated_at, d.device_key, d.display_name AS device_name, d.device_class, "
              "s.seat_key, s.product AS seat_product, s.plan_label AS seat_plan")
AGENT_FROM = "agent a LEFT JOIN device d ON d.id = a.primary_device_id LEFT JOIN seat s ON s.id = a.seat_id"


def agent_obj(ctx, a):
    reg = ctx.register()
    return {"id": a["id"], "agent_key": a["agent_key"], "display_name": mask(a["display_name"]), "agent_kind": a["agent_kind"],
            "model_family": a["model_family"], "autonomy_level": a["autonomy_level"], "trust_level": a["trust_level_code"],
            "status": {"value": a["status"], "measured_at": reg["measured_at"], "source": "nexus.agent (register)", "freshness": reg["freshness"]},
            "seat": None if not a["seat_id"] else {"id": a["seat_id"], "seat_key": a["seat_key"], "product": a["seat_product"], "plan_label": a["seat_plan"]},
            "device": None if not a["primary_device_id"] else {"id": a["primary_device_id"], "device_key": a["device_key"],
                                                                 "display_name": mask(a["device_name"]), "device_class": a["device_class"]},
            "is_active": bool(a["is_active"])}


def chk_link(alias_c="c", alias_p="p"):
    return ("({c}.canonical_project_id = {p}.checklist_project_ref OR {c}.coordination_channel = {p}.project_key "
            "OR {c}.coordination_channel = CONCAT('x-hub:', {p}.project_key))").format(c=alias_c, p=alias_p)


def chk_exclusions(ctx, alias="c"):
    """Checklists made from e-mails carry personal data and are no project checklists: never shown."""
    sql, args = [], []
    for p in ctx.cfg.get("checklist_exclude_prefixes", ["mailbox"]):
        sql.append("%s.checklist_key NOT LIKE %%s" % alias)
        args.append(p + "%")
    sql.append("(%s.metadata_json IS NULL OR (%s.metadata_json NOT LIKE %%s AND %s.metadata_json NOT LIKE %%s))" % (alias, alias, alias))
    args += ["%from_email%", "%gmail_message_id%"]
    return sql, args


def project_row(ctx, pid):
    p = ctx.db.one("SELECT id, project_key, display_name, org_unit_id, lead_role_id, production_touching, repo_ref, checklist_project_ref, status, "
                   "is_active, source_ref FROM project WHERE id = %s", (pid,))
    if not p:
        raise ApiError(404, "not_found", "no such project")
    return p


# ------------------------------------------------------------------ handlers

def h_health(ctx):
    try:
        ctx.db.one("SELECT 1 AS ok")
        db_ok = True
    except DependencyDown:
        db_ok = False
    data = {"status": "ok" if db_ok else "degraded", "db": "ok" if db_ok else "down", "qdrant": "not_used_in_m1", "outbox": "not_used_in_m1",
            "idp_keys": ctx.app.auth.status(), "server_time": iso(ctx.now), "release": RELEASE, "api_version": API_VERSION}
    if db_ok:
        data["register"] = ctx.register()
    return (200 if db_ok else 503), data, None


def h_tree(ctx):
    edges = ctx.db.all("SELECT node_type, node_id, parent_type, parent_id, label FROM v_org_tree_edge")
    seats = ctx.db.all("SELECT a.id AS agent_id, s.id, s.seat_key, s.product, s.plan_label, s.status, s.autonomy_level, s.trust_level_code "
                       "FROM agent a JOIN seat s ON s.id = a.seat_id WHERE a.is_active = 1 AND s.is_active = 1")
    nodes, out_edges = {}, set()

    def nid(t, i):
        return "%s:%s" % (t, i)

    want = {}
    for e in edges:
        want.setdefault(e["node_type"], set()).add(e["node_id"])
        if e["parent_type"] and e["parent_id"] is not None:
            want.setdefault(e["parent_type"], set()).add(e["parent_id"])
            out_edges.add((nid(e["parent_type"], e["parent_id"]), nid(e["node_type"], e["node_id"])))
    in_tree = want.get("agent", set())
    seats = [s for s in seats if s["agent_id"] in in_tree]
    for s in seats:
        out_edges.add((nid("agent", s["agent_id"]), nid("seat", s["id"])))
    reg = ctx.register()

    def fetch(table, cols, ids):
        ids = sorted(i for i in ids if i is not None)
        if not ids:
            return []
        return ctx.db.all("SELECT %s FROM %s WHERE id IN (%s)" % (cols, table, ", ".join(["%s"] * len(ids))), ids)

    for r in fetch("org_unit", "id, unit_key, display_name, unit_kind, sort_order, parent_id", want.get("org_unit", ())):
        nodes[nid("org_unit", r["id"])] = {"type": "org_unit", "ref": r["id"], "key": r["unit_key"], "label": mask(r["display_name"]),
                                          "attrs": {"unit_kind": r["unit_kind"], "sort_order": r["sort_order"]}}
    for r in fetch("`role`", "id, role_key, display_name, role_kind", want.get("role", ())):
        nodes[nid("role", r["id"])] = {"type": "role", "ref": r["id"], "key": r["role_key"], "label": mask(r["display_name"]),
                                      "attrs": {"role_kind": r["role_kind"]}}
    for r in fetch("person", "id, person_key, display_name, kind", want.get("person", ())):
        nodes[nid("person", r["id"])] = {"type": "person", "ref": r["id"], "key": r["person_key"], "label": mask(r["display_name"]),
                                        "attrs": {"kind": r["kind"]}}
    for r in fetch("agent", "id, agent_key, display_name, agent_kind, model_family, status, autonomy_level, trust_level_code", want.get("agent", ())):
        nodes[nid("agent", r["id"])] = {"type": "agent", "ref": r["id"], "key": r["agent_key"], "label": mask(r["display_name"]),
                                       "attrs": {"agent_kind": r["agent_kind"], "model_family": r["model_family"], "autonomy_level": r["autonomy_level"],
                                                 "trust_level": r["trust_level_code"],
                                                 "status": {"value": r["status"], "measured_at": reg["measured_at"], "source": "nexus.agent (register)",
                                                            "freshness": reg["freshness"]}}}
    for r in fetch("bot", "id, bot_key, display_name, bot_kind, status, controlled_by", want.get("bot", ())):
        nodes[nid("bot", r["id"])] = {"type": "bot", "ref": r["id"], "key": r["bot_key"], "label": mask(r["display_name"]),
                                     "attrs": {"bot_kind": r["bot_kind"], "controlled_by": r["controlled_by"],
                                               "status": {"value": r["status"], "measured_at": reg["measured_at"], "source": "nexus.bot (register)",
                                                          "freshness": reg["freshness"]}}}
    for r in fetch("project", "id, project_key, display_name, status, production_touching", want.get("project", ())):
        nodes[nid("project", r["id"])] = {"type": "project", "ref": r["id"], "key": r["project_key"], "label": mask(r["display_name"]),
                                         "attrs": {"status": r["status"], "production_touching": bool(r["production_touching"])}}
    for r in fetch("device", "id, device_key, display_name, device_class, device_kind, agent_use, status, last_seen_at, last_seen_source",
                   want.get("device", ())):
        nodes[nid("device", r["id"])] = {"type": "device", "ref": r["id"], "key": r["device_key"], "label": mask(r["display_name"]),
                                        "attrs": {"device_class": r["device_class"], "device_kind": r["device_kind"], "agent_use": r["agent_use"],
                                                  "status": device_state(ctx, r)}}
    lim = latest_windows(ctx, [s["id"] for s in seats])
    for s in seats:
        nodes[nid("seat", s["id"])] = {"type": "seat", "ref": s["id"], "key": s["seat_key"], "label": "%s%s" % (s["product"], (" · " + s["plan_label"]) if s["plan_label"] else ""),
                                      "attrs": {"status": s["status"], "autonomy_level": s["autonomy_level"], "trust_level": s["trust_level_code"],
                                                "limit": limit_summary(ctx, lim.get(s["id"], []))}}
    order = {"person": 0, "org_unit": 1, "role": 2, "project": 3, "agent": 4, "bot": 5, "seat": 6, "device": 7}
    node_list = []
    for k in sorted(nodes, key=lambda x: (order.get(x.split(":")[0], 9), int(x.split(":")[1]))):
        n = dict(nodes[k])
        n["id"] = k
        node_list.append(n)
    edge_list = [{"parent": p, "child": c} for p, c in sorted(out_edges) if p in nodes and c in nodes]
    children = {c for p, c in out_edges if p in nodes}
    roots = [n["id"] for n in node_list if n["id"] not in children and n["type"] in ("org_unit", "person")]
    return 200, {"nodes": node_list, "edges": edge_list, "roots": roots}, None


def h_summary(ctx):
    seats = ctx.db.all("SELECT id, status FROM seat WHERE is_active = 1")
    lim = latest_windows(ctx, [s["id"] for s in seats])
    counts = {"ok": 0, "warn": 0, "crit": 0, "unknown": 0}
    last = None
    for s in seats:
        sm = limit_summary(ctx, lim.get(s["id"], []))
        lvl = "crit" if s["status"] in ("exhausted", "blocked") else sm["level"]
        counts[lvl] += 1
        if sm["measured_at"] and (last is None or sm["measured_at"] > last):
            last = sm["measured_at"]
    warn_days = int(ctx.cfg.get("thresholds", {}).get("payment_warn_days", 7))
    p = ctx.db.one("SELECT SUM(COALESCE(renews_at, period_end) BETWEEN UTC_DATE() AND UTC_DATE() + INTERVAL %s DAY) AS due, "
                   "SUM(payment_status = 'failed') AS failed, SUM(payment_status = 'overdue') AS overdue, "
                   "SUM(evidence_level = 'unverified') AS unverified, MAX(status_checked_at) AS checked FROM subscription WHERE is_active = 1", (warn_days,))
    inc = ctx.db.one("SELECT COUNT(id) AS n FROM %s.qms_matters WHERE is_active = 1 AND status NOT IN ('vyriesena', 'zrusena')" % ctx.L)
    conf = ctx.db.one("SELECT SUM(decision = 'open') AS open_n, SUM(decision = 'deferred') AS deferred, COUNT(*) AS total FROM import_conflict")
    cls = ctx.db.one("SELECT COUNT(*) AS n FROM device WHERE is_active = 1 AND device_class = 'K7'")
    ni = ctx.db.one("SELECT COUNT(DISTINCT fingerprint) AS n FROM import_conflict WHERE entity_type = 'device' AND conflict_type = 'parse_error' "
                    "AND decision = 'not_imported'")
    reg = ctx.register()
    lim_fresh = freshness(dt.datetime.fromisoformat(last.rstrip("Z")) if last else None, ctx.interval("seat_limit"), ctx.now)
    data = {
        "limits": {"attention": counts["warn"] + counts["crit"], "by_level": counts, "seats": len(seats), "measured_at": last, "freshness": lim_fresh},
        "payments": {"attention": int(p["due"] or 0) + int(p["failed"] or 0) + int(p["overdue"] or 0), "due_within_days": warn_days,
                     "due": int(p["due"] or 0), "failed": int(p["failed"] or 0), "overdue": int(p["overdue"] or 0), "unverified": int(p["unverified"] or 0),
                     "measured_at": iso(p["checked"]), "freshness": freshness(p["checked"], ctx.interval("payment"), ctx.now)},
        "incidents": {"open": int(inc["n"] or 0), "source": "legacy:qms_matters", "measured_at": iso(ctx.now), "freshness": "fresh", "full_from": "M3"},
        "approvals": {"pending": None, "reason": "available_from_m2"},
        "to_classify": {"count": int(cls["n"] or 0), "device_class": "K7", "not_imported": int(ni["n"] or 0), "measured_at": reg["measured_at"],
                        "freshness": reg["freshness"]},
        "conflicts": {"open": int(conf["open_n"] or 0), "deferred": int(conf["deferred"] or 0), "total": int(conf["total"] or 0),
                      "measured_at": reg["measured_at"], "freshness": reg["freshness"]},
    }
    return 200, data, None


def h_persons(ctx):
    where, args = ctx.active_filter(), []
    if ctx.params.get("q"):
        where.append("(display_name LIKE %s OR person_key LIKE %s)")
        args += [like(ctx.params["q"])] * 2
    rows, page = ctx.page("SELECT id, person_key, display_name, kind, keycloak_subject IS NOT NULL AS has_login, is_active, valid_from, valid_to FROM person",
                          where, args, [("id", "id", "int")])
    data = [{"id": r["id"], "person_key": r["person_key"], "display_name": mask(r["display_name"]), "kind": r["kind"], "has_login": bool(r["has_login"]),
             "is_active": bool(r["is_active"]), "valid_from": iso(r["valid_from"]), "valid_to": iso(r["valid_to"])} for r in rows]
    return 200, data, page


def h_providers(ctx):
    where, args = ctx.active_filter(), []
    if ctx.params.get("q"):
        where.append("(display_name LIKE %s OR provider_key LIKE %s)")
        args += [like(ctx.params["q"])] * 2
    rows, page = ctx.page("SELECT id, provider_key, display_name, data_region, dpa_register_ref, is_active FROM provider", where, args, [("id", "id", "int")])
    return 200, [{"id": r["id"], "provider_key": r["provider_key"], "display_name": r["display_name"], "data_region": r["data_region"],
                  "dpa_register_ref": r["dpa_register_ref"], "is_active": bool(r["is_active"])} for r in rows], page


def h_subscriptions(ctx):
    where, args = ctx.active_filter("s"), []
    if ctx.params.get("provider"):
        where.append("pv.provider_key IN (%s)" % ", ".join(["%s"] * len(ctx.params["provider"])))
        args += ctx.params["provider"]
    if ctx.params.get("status"):
        where.append("s.payment_status IN (%s)" % ", ".join(["%s"] * len(ctx.params["status"])))
        args += ctx.params["status"]
    rows, page = ctx.page("SELECT %s FROM subscription s JOIN provider pv ON pv.id = s.provider_id" % SUB_COLS, where, args, [("s.id", "id", "int")])
    return 200, [sub_obj(ctx, r) for r in rows], page


SEAT_COLS = ("s.id, s.seat_key, s.subscription_id, s.provider_id, pv.provider_key, s.product, s.plan_label, s.holder_person_id, s.allowed_rule_id, "
             "s.autonomy_level, s.trust_level_code, s.primary_device_id, s.pii_allowed, s.status, s.is_active")


def seat_obj(ctx, r, windows):
    reg = ctx.register()
    return {"id": r["id"], "seat_key": r["seat_key"], "subscription_id": r["subscription_id"], "provider": {"id": r["provider_id"], "key": r["provider_key"]},
            "product": r["product"], "plan_label": r["plan_label"], "holder_person_id": r["holder_person_id"], "allowed_rule_id": r["allowed_rule_id"],
            "autonomy_level": r["autonomy_level"], "trust_level": r["trust_level_code"], "primary_device_id": r["primary_device_id"],
            "pii_allowed": bool(r["pii_allowed"]),
            "status": {"value": r["status"], "measured_at": reg["measured_at"], "source": "nexus.seat (register)", "freshness": reg["freshness"]},
            "limit": limit_summary(ctx, windows), "windows": windows, "is_active": bool(r["is_active"])}


def h_seats(ctx):
    where, args = ctx.active_filter("s"), []
    if ctx.params.get("provider"):
        where.append("pv.provider_key IN (%s)" % ", ".join(["%s"] * len(ctx.params["provider"])))
        args += ctx.params["provider"]
    rows, page = ctx.page("SELECT %s FROM seat s JOIN provider pv ON pv.id = s.provider_id" % SEAT_COLS, where, args, [("s.id", "id", "int")])
    lim = latest_windows(ctx, [r["id"] for r in rows])
    return 200, [seat_obj(ctx, r, lim.get(r["id"], [])) for r in rows], page


def h_seat_limits(ctx):
    sid = int(ctx.args["id"])
    seat = ctx.db.one("SELECT %s FROM seat s JOIN provider pv ON pv.id = s.provider_id WHERE s.id = %%s" % SEAT_COLS, (sid,))
    if not seat:
        raise ApiError(404, "not_found", "no such seat")
    latest = latest_windows(ctx, [sid]).get(sid, [])
    where, args = ["seat_id = %s"], [sid]
    if ctx.params.get("kind"):
        where.append("window_kind IN (%s)" % ", ".join(["%s"] * len(ctx.params["kind"])))
        args += ctx.params["kind"]
    rows, page = ctx.page("SELECT id, seat_id, window_kind, used_pct, remaining_amount, resets_at, window_absent, measured_at, measure_method, source, error_code "
                          "FROM seat_limit_window", where, args, [("id", "id", "int")], desc=True)
    data = {"seat": {"id": seat["id"], "seat_key": seat["seat_key"], "product": seat["product"], "plan_label": seat["plan_label"]},
            "limit": limit_summary(ctx, latest), "latest": latest, "history": [dict(window_obj(ctx, r), id=r["id"]) for r in rows]}
    return 200, data, page


def h_payments(ctx):
    within = ctx.params.get("within_days", 30)
    subs = ctx.db.all("SELECT %s FROM subscription s JOIN provider pv ON pv.id = s.provider_id WHERE s.is_active = 1 ORDER BY s.id" % SUB_COLS)
    lastpay = {r["subscription_id"]: r for r in ctx.db.all(
        "SELECT e.subscription_id, e.event_kind, e.occurred_at, e.amount, e.currency, e.evidence_source, e.verified_at FROM payment_event e "
        "JOIN (SELECT subscription_id, MAX(occurred_at) AS t FROM payment_event WHERE event_kind = 'charge' GROUP BY subscription_id) x "
        "ON x.subscription_id = e.subscription_id AND x.t = e.occurred_at WHERE e.event_kind = 'charge' ORDER BY e.id")}
    upcoming, problems = [], []
    today = ctx.now.date()
    for s in subs:
        o = sub_obj(ctx, s)
        lp = lastpay.get(s["id"])
        o["last_charge"] = None if not lp else {"occurred_at": iso(lp["occurred_at"]), "amount": money(lp["amount"]), "currency": lp["currency"],
                                                "evidence_source": lp["evidence_source"], "confirmed": lp["verified_at"] is not None
                                                and lp["evidence_source"] in ("bank_statement", "invoice", "receipt", "provider_portal")}
        nxt = s["renews_at"] or s["period_end"]
        if nxt and today <= nxt <= today + dt.timedelta(days=within):
            upcoming.append(o)
        if s["payment_status"] in ("failed", "overdue") or s["evidence_level"] == "unverified" or (nxt and nxt < today and s["payment_status"] != "paid"):
            problems.append(o)
    upcoming.sort(key=lambda o: (o["payment"]["next_expected"] or "", o["id"]))
    where, args = [], []
    if ctx.params.get("kind"):
        where.append("e.event_kind IN (%s)" % ", ".join(["%s"] * len(ctx.params["kind"])))
        args += ctx.params["kind"]
    rows, page = ctx.page("SELECT e.id, e.subscription_id, s.subscription_key, pv.provider_key, s.plan_name, e.event_kind, e.occurred_at, e.amount, e.currency, "
                          "e.amount_eur, e.evidence_source, e.verified_by IS NOT NULL AS has_verifier, e.verified_at, e.source FROM payment_event e "
                          "JOIN subscription s ON s.id = e.subscription_id JOIN provider pv ON pv.id = s.provider_id", where, args, [("e.id", "id", "int")], desc=True)
    events = [{"id": r["id"], "subscription": {"id": r["subscription_id"], "key": r["subscription_key"], "provider_key": r["provider_key"], "plan_name": r["plan_name"]},
               "event_kind": r["event_kind"], "occurred_at": iso(r["occurred_at"]), "amount": money(r["amount"]), "currency": r["currency"],
               "amount_eur": money(r["amount_eur"]), "evidence_source": r["evidence_source"],
               "verified": {"value": r["verified_at"] is not None, "at": iso(r["verified_at"])}, "source": r["source"]} for r in rows]
    return 200, {"within_days": within, "upcoming": upcoming, "problems": problems, "events": events}, page


def h_agents(ctx):
    where, args = ctx.active_filter("a"), []
    if ctx.params.get("q"):
        where.append("(a.display_name LIKE %s OR a.agent_key LIKE %s)")
        args += [like(ctx.params["q"])] * 2
    for p, col in (("family", "a.model_family"), ("kind", "a.agent_kind"), ("status", "a.status")):
        if ctx.params.get(p):
            where.append("%s IN (%s)" % (col, ", ".join(["%s"] * len(ctx.params[p]))))
            args += ctx.params[p]
    rows, page = ctx.page("SELECT %s FROM %s" % (AGENT_COLS, AGENT_FROM), where, args, [("a.id", "id", "int")])
    return 200, [agent_obj(ctx, r) for r in rows], page


def h_agent(ctx):
    aid = int(ctx.args["id"])
    a = ctx.db.one("SELECT %s FROM %s WHERE a.id = %%s" % (AGENT_COLS, AGENT_FROM), (aid,))
    if not a:
        raise ApiError(404, "not_found", "no such agent")
    o = agent_obj(ctx, a)
    if a["seat_id"]:
        seat = ctx.db.one("SELECT %s FROM seat s JOIN provider pv ON pv.id = s.provider_id WHERE s.id = %%s" % SEAT_COLS, (a["seat_id"],))
        if seat:
            o["seat"] = seat_obj(ctx, seat, latest_windows(ctx, [seat["id"]]).get(seat["id"], []))
            sub = ctx.db.one("SELECT %s FROM subscription s JOIN provider pv ON pv.id = s.provider_id WHERE s.id = %%s" % SUB_COLS, (seat["subscription_id"],))
            o["subscription"] = sub_obj(ctx, sub) if sub else None
    o["sessions"] = [{"id": r["id"], "product": r["product"], "version": r["version"], "device_id": r["device_id"], "device_key": r["device_key"],
                      "auth_state": state(r["auth_state"], r["last_reported_at"], "nexus.app_client", ctx.interval("app_client"), ctx.now, reason="never_reported"),
                      "is_active": bool(r["is_active"])}
                     for r in ctx.db.all("SELECT c.id, c.product, c.version, c.device_id, d.device_key, c.auth_state, c.last_reported_at, c.is_active "
                                         "FROM app_client c JOIN device d ON d.id = c.device_id WHERE c.agent_id = %s ORDER BY c.id", (aid,))]
    o["identities"] = [{"id": r["id"], "identity_key": r["identity_key"], "gateway": r["gateway"], "trust_level": r["trust_level_code"],
                        "auth_method": r["auth_method"], "credential": "vault_reference" if r["has_ref"] else "none", "state": r["state"],
                        "expires_at": iso(r["expires_at"]), "last_used_at": iso(r["last_used_at"])}
                       for r in ctx.db.all("SELECT id, identity_key, gateway, trust_level_code, auth_method, secret_ref IS NOT NULL AS has_ref, state, "
                                           "expires_at, last_used_at FROM identity WHERE agent_id = %s AND is_active = 1 ORDER BY id", (aid,))]
    o["projects"] = [{"project_id": r["project_id"], "project_key": r["project_key"], "display_name": mask(r["display_name"]), "member_role": r["member_role"]}
                     for r in ctx.db.all("SELECT m.project_id, p.project_key, p.display_name, m.member_role FROM project_member m JOIN project p ON p.id = m.project_id "
                                         "WHERE m.agent_id = %s AND m.is_active = 1 ORDER BY p.id", (aid,))]
    o["roles"] = [{"role_id": r["role_id"], "role_key": r["role_key"], "display_name": mask(r["display_name"]), "assignment_kind": r["assignment_kind"]}
                  for r in ctx.db.all("SELECT ra.role_id, r.role_key, r.display_name, ra.assignment_kind FROM role_assignment ra JOIN `role` r ON r.id = ra.role_id "
                                      "WHERE ra.agent_id = %s AND ra.is_active = 1 ORDER BY r.id", (aid,))]
    o["skills"] = {"items": [], "reason": "assignments_from_m3"}
    return 200, o, None


def h_devices(ctx):
    where, args = ctx.active_filter("d"), []
    if ctx.params.get("class"):
        where.append("d.device_class IN (%s)" % ", ".join(["%s"] * len(ctx.params["class"])))
        args += ctx.params["class"]
    if ctx.params.get("q"):
        where.append("(d.display_name LIKE %s OR d.device_key LIKE %s OR CAST(d.pve_vmid AS CHAR) = %s OR EXISTS (SELECT 1 FROM device_interface i "
                     "WHERE i.device_id = d.id AND (i.last_ip = %s OR i.mac = LOWER(%s))))")
        args += [like(ctx.params["q"])] * 2 + [ctx.params["q"]] * 3
    if "parent" in ctx.params:
        where.append("d.parent_device_id = %s")
        args.append(ctx.params["parent"])
    if ctx.params.get("to_classify") == "1":
        where.append("d.device_class = 'K7'")
    rows, page = ctx.page("SELECT %s FROM device d" % DEV_COLS, where, args, [("d.id", "id", "int")])
    return 200, [dev_obj(ctx, r) for r in rows], page


def h_device(ctx):
    did = int(ctx.args["id"])
    d = ctx.db.one("SELECT %s FROM device d WHERE d.id = %%s" % DEV_COLS, (did,))
    if not d:
        raise ApiError(404, "not_found", "no such device")
    o = dev_obj(ctx, d)
    o["interfaces"] = [{"mac": r["mac"], "kind": r["interface_kind"], "locally_administered": bool(r["mac_locally_administered"]),
                        "last_ip": state(r["last_ip"], r["last_seen_at"], "nexus.device_interface", ctx.interval("device_seen"), ctx.now, reason="no_address"),
                        "is_active": bool(r["is_active"])}
                       for r in ctx.db.all("SELECT mac, interface_kind, mac_locally_administered, last_ip, last_seen_at, is_active FROM device_interface "
                                           "WHERE device_id = %s ORDER BY id", (did,))]
    o["children"] = [{"id": r["id"], "device_key": r["device_key"], "display_name": mask(r["display_name"]), "pve_vmid": r["pve_vmid"],
                      "device_class": r["device_class"], "status": device_state(ctx, r)}
                     for r in ctx.db.all("SELECT id, device_key, display_name, pve_vmid, device_class, status, last_seen_at, last_seen_source FROM device "
                                         "WHERE parent_device_id = %s AND is_active = 1 ORDER BY pve_vmid, id", (did,))]
    o["parent"] = None
    if d["parent_device_id"]:
        p = ctx.db.one("SELECT id, device_key, display_name, device_class FROM device WHERE id = %s", (d["parent_device_id"],))
        o["parent"] = p and {"id": p["id"], "device_key": p["device_key"], "display_name": mask(p["display_name"]), "device_class": p["device_class"]}
    o["sessions"] = [{"id": r["id"], "product": r["product"], "version": r["version"], "agent_id": r["agent_id"], "agent_key": r["agent_key"],
                      "auth_state": state(r["auth_state"], r["last_reported_at"], "nexus.app_client", ctx.interval("app_client"), ctx.now, reason="never_reported"),
                      "is_active": bool(r["is_active"])}
                     for r in ctx.db.all("SELECT c.id, c.product, c.version, c.agent_id, a.agent_key, c.auth_state, c.last_reported_at, c.is_active "
                                         "FROM app_client c LEFT JOIN agent a ON a.id = c.agent_id WHERE c.device_id = %s ORDER BY c.id", (did,))]
    o["agents"] = [{"id": r["id"], "agent_key": r["agent_key"], "display_name": mask(r["display_name"]), "status": r["status"]}
                   for r in ctx.db.all("SELECT id, agent_key, display_name, status FROM agent WHERE primary_device_id = %s AND is_active = 1 ORDER BY id", (did,))]
    cap = ctx.db.one("SELECT measured_at, cpu_model, cpu_cores, cpu_threads, ram_total_mb, ram_free_mb, disk_total_gb, disk_used_pct, battery_pct, on_battery, "
                     "sessions_measured_max, sessions_allowed_max, p95_ram_per_session_mb, backup_state, backup_verified_at, source FROM device_capacity "
                     "WHERE device_id = %s ORDER BY measured_at DESC, id DESC LIMIT 1", (did,))
    if cap:
        src = "nexus.device_capacity:%s" % cap["source"]
        o["capacity"] = {"measured_at": iso(cap["measured_at"]), "source": src,
                         "freshness": freshness(cap["measured_at"], ctx.interval("device_seen"), ctx.now),
                         "cpu": {"model": cap["cpu_model"], "cores": cap["cpu_cores"], "threads": cap["cpu_threads"]},
                         "ram_mb": {"total": cap["ram_total_mb"], "free": cap["ram_free_mb"]}, "disk": {"total_gb": cap["disk_total_gb"], "used_pct": num(cap["disk_used_pct"])},
                         "battery": {"pct": num(cap["battery_pct"]), "on_battery": flag(cap["on_battery"])},
                         "sessions": {"measured_max": cap["sessions_measured_max"], "allowed_max": cap["sessions_allowed_max"],
                                      "p95_ram_per_session_mb": cap["p95_ram_per_session_mb"]},
                         "backup": {"state": cap["backup_state"], "verified_at": iso(cap["backup_verified_at"])}}
    else:
        o["capacity"] = {"measured_at": None, "source": "nexus.device_capacity", "freshness": "unknown", "reason": "no_measurement_before_nexus_node"}
    o["conflicts"] = [{"id": r["id"], "conflict_type": r["conflict_type"], "field_name": r["field_name"], "decision": r["decision"],
                       "proposed_resolution": mask(r["proposed_resolution"])}
                      for r in ctx.db.all("SELECT id, conflict_type, field_name, decision, proposed_resolution FROM import_conflict "
                                          "WHERE entity_type = 'device' AND entity_key = %s ORDER BY id", (d["device_key"],))]
    return 200, o, None


PROJ_COLS = "p.id, p.project_key, p.display_name, p.org_unit_id, p.lead_role_id, p.production_touching, p.repo_ref, p.checklist_project_ref, p.status, p.is_active"


def proj_obj(r):
    return {"id": r["id"], "project_key": r["project_key"], "display_name": mask(r["display_name"]), "org_unit_id": r["org_unit_id"],
            "lead_role_id": r["lead_role_id"], "production_touching": bool(r["production_touching"]), "repo_ref": mask(r["repo_ref"]),
            "status": r["status"], "is_active": bool(r["is_active"])}


def project_counts(ctx, ids):
    ids = sorted(set(ids))
    if not ids:
        return {}
    ph = ", ".join(["%s"] * len(ids))
    out = {i: {"members": 0, "checklists": 0, "tasks": 0} for i in ids}
    for r in ctx.db.all("SELECT project_id, COUNT(*) AS n FROM project_member WHERE is_active = 1 AND project_id IN (%s) GROUP BY project_id" % ph, ids):
        out[r["project_id"]]["members"] = int(r["n"])
    ex, exa = chk_exclusions(ctx)
    for r in ctx.db.all("SELECT p.id, COUNT(c.id) AS n FROM project p JOIN %s.project_checklists c ON %s AND %s WHERE p.id IN (%s) GROUP BY p.id"
                        % (ctx.L, chk_link(), " AND ".join(ex), ph), exa + ids):
        out[r["id"]]["checklists"] = int(r["n"])
    for r in ctx.db.all("SELECT p.id, COUNT(t.id) AS n FROM project p JOIN %s.xhub_tasks t ON t.project_id = p.project_key WHERE p.id IN (%s) GROUP BY p.id"
                        % (ctx.L, ph), ids):
        out[r["id"]]["tasks"] = int(r["n"])
    return out


def h_projects(ctx):
    where, args = ctx.active_filter("p"), []
    if ctx.params.get("q"):
        where.append("(p.display_name LIKE %s OR p.project_key LIKE %s)")
        args += [like(ctx.params["q"])] * 2
    rows, page = ctx.page("SELECT %s FROM project p" % PROJ_COLS, where, args, [("p.id", "id", "int")])
    cnt = project_counts(ctx, [r["id"] for r in rows])
    return 200, [dict(proj_obj(r), counts=cnt.get(r["id"])) for r in rows], page


def h_project(ctx):
    p = project_row(ctx, int(ctx.args["id"]))
    o = dict(proj_obj(p), counts=project_counts(ctx, [p["id"]]).get(p["id"]))
    o["members"] = [{"id": r["id"], "member_role": r["member_role"],
                     "member": {"type": "agent", "id": r["agent_id"], "key": r["agent_key"], "display_name": mask(r["agent_name"])} if r["agent_id"]
                     else {"type": "person", "id": r["person_id"], "key": r["person_key"], "display_name": mask(r["person_name"])} if r["person_id"]
                     else {"type": "bot", "id": r["bot_id"], "key": r["bot_key"], "display_name": mask(r["bot_name"])}}
                    for r in ctx.db.all("SELECT m.id, m.member_role, m.agent_id, a.agent_key, a.display_name AS agent_name, m.person_id, pe.person_key, "
                                        "pe.display_name AS person_name, m.bot_id, b.bot_key, b.display_name AS bot_name FROM project_member m "
                                        "LEFT JOIN agent a ON a.id = m.agent_id LEFT JOIN person pe ON pe.id = m.person_id LEFT JOIN bot b ON b.id = m.bot_id "
                                        "WHERE m.project_id = %s AND m.is_active = 1 ORDER BY m.id", (p["id"],))]
    ou = p["org_unit_id"] and ctx.db.one("SELECT id, unit_key, display_name FROM org_unit WHERE id = %s", (p["org_unit_id"],))
    o["org_unit"] = ou and {"id": ou["id"], "key": ou["unit_key"], "display_name": mask(ou["display_name"])}
    lr = p["lead_role_id"] and ctx.db.one("SELECT id, role_key, display_name FROM `role` WHERE id = %s", (p["lead_role_id"],))
    o["lead_role"] = lr and {"id": lr["id"], "key": lr["role_key"], "display_name": mask(lr["display_name"])}
    o["documents"] = {"repo_ref": mask(p["repo_ref"]), "items": [], "reason": "document_register_not_defined"}
    return 200, o, None


def h_project_checklists(ctx):
    p = project_row(ctx, int(ctx.args["id"]))
    ex, exa = chk_exclusions(ctx)
    where = [chk_link("c", "p"), "p.id = %s"] + ex
    rows, page = ctx.page("SELECT c.id, c.checklist_key, c.name, c.summary, c.scope, c.status, c.due_at, c.completed_at, c.planning_agent, "
                          "c.created_by_agent, c.created_at, c.updated_at FROM %s.project_checklists c JOIN project p ON 1 = 1" % ctx.L,
                          where, [p["id"]] + exa, [("c.id", "id", "int")])
    keys = [r["checklist_key"] for r in rows]
    states = {}
    if keys:
        for r in ctx.db.all("SELECT checklist_key, work_state, COUNT(*) AS n FROM %s.project_checklist_items WHERE checklist_key IN (%s) "
                            "GROUP BY checklist_key, work_state" % (ctx.L, ", ".join(["%s"] * len(keys))), keys):
            states.setdefault(r["checklist_key"], {})[r["work_state"] or "unknown"] = int(r["n"])
    data = [{"id": r["id"], "checklist_key": r["checklist_key"], "name": mask(r["name"], 255), "summary": mask(r["summary"], 1000), "scope": r["scope"],
             "status": state(r["status"], ctx.now, "live:project_checklists", ctx.interval("live"), ctx.now),
             "due_at": iso(r["due_at"]), "completed_at": iso(r["completed_at"]), "planning_agent": r["planning_agent"], "created_by_agent": r["created_by_agent"],
             "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"]), "items_by_state": states.get(r["checklist_key"], {})} for r in rows]
    return 200, {"project": {"id": p["id"], "project_key": p["project_key"]}, "checklists": data}, page


def h_checklist_items(ctx):
    key = ctx.args["key"]
    ex, exa = chk_exclusions(ctx)
    c = ctx.db.one("SELECT c.id, c.checklist_key, c.name, c.status, p.id AS project_id, p.project_key FROM %s.project_checklists c JOIN project p "
                   "ON p.is_active = 1 AND %s WHERE c.checklist_key = %%s AND %s ORDER BY p.id LIMIT 1" % (ctx.L, chk_link(), " AND ".join(ex)), [key] + exa)
    if not c:
        raise ApiError(404, "not_found", "no such project checklist")
    where, args = ["checklist_key = %s"], [key]
    if ctx.params.get("state"):
        where.append("work_state IN (%s)" % ", ".join(["%s"] * len(ctx.params["state"])))
        args += ctx.params["state"]
    rows, page = ctx.page("SELECT id, item_key, parent_item_key, sort_index AS sort_key, depth, title, description, work_state, review_state, "
                          "control_result, scheduled_start_at, due_at, review_due_at, started_at, completed_at, updated_by_agent, updated_at "
                          "FROM %s.project_checklist_items" % ctx.L, where, args, [("sort_index", "sort_key", "int"), ("id", "id", "int")])
    data = [{"id": r["id"], "item_key": r["item_key"], "parent_item_key": r["parent_item_key"], "sort_index": r["sort_key"], "depth": r["depth"],
             "title": mask(r["title"], 255), "description": mask(r["description"], 2000),
             "work_state": state(r["work_state"], ctx.now, "live:project_checklist_items", ctx.interval("live"), ctx.now),
             "review_state": r["review_state"], "control_result": r["control_result"], "scheduled_start_at": iso(r["scheduled_start_at"]),
             "due_at": iso(r["due_at"]), "review_due_at": iso(r["review_due_at"]), "started_at": iso(r["started_at"]), "completed_at": iso(r["completed_at"]),
             "updated_by_agent": r["updated_by_agent"], "updated_at": iso(r["updated_at"])} for r in rows]
    return 200, {"checklist": {"id": c["id"], "checklist_key": c["checklist_key"], "name": mask(c["name"], 255), "status": c["status"],
                               "project": {"id": c["project_id"], "project_key": c["project_key"]}}, "items": data}, page


TASK_COLS = "t.id, t.project_id, t.thread_id, t.status, t.title, t.owner_agent_id, t.created_at, t.updated_at, t.synced_at"
TASK_CREATED = "COALESCE(t.created_at, CAST('1970-01-01 00:00:00' AS DATETIME(3)))"


def hub_mirror_at(ctx):
    """Last write into the database copy of the old hub (xhub_tasks.synced_at): how current the task states are."""
    return ctx.app.cached("hub_mirror_at", 30, lambda: ctx.db.one("SELECT MAX(synced_at) AS t FROM %s.xhub_tasks" % ctx.L)["t"])


def task_obj(ctx, r, mirror_at):
    return {"id": r["id"], "source": "legacy_hub", "project_id": r["project_id"], "thread_id": mask(r["thread_id"]),
            "status": state(r["status"], mirror_at, "legacy_hub:xhub_tasks", ctx.interval("legacy_hub"), ctx.now, reason="no_status"),
            "title": mask(r["title"], 300), "owner_agent_id": r["owner_agent_id"], "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"]),
            "synced_at": iso(r["synced_at"])}


def h_tasks(ctx):
    where, args = [], []
    for p, col in (("project", "t.project_id"), ("status", "t.status"), ("owner", "t.owner_agent_id")):
        if ctx.params.get(p):
            where.append("%s IN (%s)" % (col, ", ".join(["%s"] * len(ctx.params[p]))))
            args += ctx.params[p]
    rows, page = ctx.page("SELECT %s, %s AS created_key FROM %s.xhub_tasks t" % (TASK_COLS, TASK_CREATED, ctx.L), where, args,
                          [(TASK_CREATED, "created_key", "dt"), ("t.id", "id", "str")], desc=True)
    mirror_at = hub_mirror_at(ctx)
    return 200, [task_obj(ctx, r, mirror_at) for r in rows], page


def h_task(ctx):
    t = ctx.db.one("SELECT %s FROM %s.xhub_tasks t WHERE t.id = %%s" % (TASK_COLS, ctx.L), (ctx.args["task_id"],))
    if not t:
        raise ApiError(404, "not_found", "no such task")
    o = task_obj(ctx, t, hub_mirror_at(ctx))
    n = ctx.db.one("SELECT COUNT(id) AS n FROM %s.xhub_task_history WHERE task_id = %%s" % ctx.L, (t["id"],))
    o["events_count"] = int(n["n"] or 0)
    return 200, o, None


def h_task_events(ctx):
    t = ctx.db.one("SELECT t.id FROM %s.xhub_tasks t WHERE t.id = %%s" % ctx.L, (ctx.args["task_id"],))
    if not t:
        raise ApiError(404, "not_found", "no such task")
    rows, page = ctx.page("SELECT id, task_id, ts, actor, entry_type, note, seq FROM %s.xhub_task_history" % ctx.L, ["task_id = %s"], [t["id"]],
                          [("id", "id", "int")])
    return 200, [{"id": r["id"], "at": iso(r["ts"]), "actor": mask(r["actor"]), "entry_type": r["entry_type"], "note": mask(r["note"], 1000), "seq": r["seq"],
                  "source": "legacy_hub"} for r in rows], page


SKILL_COLS = "id, name, category, emoji, description, command, status, requirements, created_at, updated_at"


def h_skills(ctx):
    where, args = [], []
    if ctx.params.get("q"):
        where.append("(name LIKE %s OR description LIKE %s)")
        args += [like(ctx.params["q"])] * 2
    if ctx.params.get("status"):
        where.append("status IN (%s)" % ", ".join(["%s"] * len(ctx.params["status"])))
        args += ctx.params["status"]
    rows, page = ctx.page("SELECT %s FROM %s.skills_registry" % (SKILL_COLS, ctx.L), where, args, [("id", "id", "int")])
    return 200, [{"id": r["id"], "name": r["name"], "category": r["category"], "emoji": r["emoji"], "description": mask(r["description"], 1000),
                  "command": mask(r["command"], 255), "status": state(r["status"], ctx.now, "legacy:skills_registry", ctx.interval("live"), ctx.now),
                  "requirements": mask(r["requirements"], 500), "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"]),
                  "source": "legacy:skills_registry"} for r in rows], page


def h_skill_versions(ctx):
    s = ctx.db.one("SELECT id FROM %s.skills_registry WHERE id = %%s" % ctx.L, (int(ctx.args["id"]),))
    if not s:
        raise ApiError(404, "not_found", "no such skill")
    ctx.meta_extra["reason"] = "skill_versions_from_m3"
    return 200, [], {"limit": 0, "next_cursor": None}


def h_skill_reports(ctx):
    ctx.meta_extra["reason"] = "install_reports_from_m3"
    return 200, [], {"limit": 0, "next_cursor": None}


def h_incidents(ctx):
    where, args = ctx.active_filter(), []
    if ctx.params.get("open") == "1":
        where.append("status NOT IN ('vyriesena', 'zrusena')")
    if ctx.params.get("area"):
        where.append("area IN (%s)" % ", ".join(["%s"] * len(ctx.params["area"])))
        args += ctx.params["area"]
    rows, page = ctx.page("SELECT id, matter_key, title, area, status, priority, owner_role, executor, due_date, next_step, nc_ref, is_active, created_at, updated_at "
                          "FROM %s.qms_matters" % ctx.L, where, args, [("id", "id", "int")], desc=True)
    return 200, [{"id": r["id"], "matter_key": r["matter_key"], "title": mask(r["title"], 300), "area": r["area"],
                  "status": state(r["status"], ctx.now, "legacy:qms_matters", ctx.interval("live"), ctx.now), "priority": r["priority"],
                  "owner_role": r["owner_role"], "executor": r["executor"], "due_date": iso(r["due_date"]), "next_step": mask(r["next_step"], 500),
                  "nc_ref": r["nc_ref"], "is_active": bool(r["is_active"]), "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"]),
                  "source": "legacy:qms_matters"} for r in rows], page


def h_conflicts(ctx):
    where, args = [], []
    for p, col in (("decision", "decision"), ("type", "conflict_type"), ("entity", "entity_type"), ("severity", "severity")):
        if ctx.params.get(p):
            where.append("%s IN (%s)" % (col, ", ".join(["%s"] * len(ctx.params[p]))))
            args += ctx.params[p]
    rows, page = ctx.page("SELECT id, import_run_id, conflict_type, severity, entity_type, entity_key, field_name, source_a, source_a_pk, value_a, source_b, "
                          "source_b_pk, value_b, value_hidden, proposed_resolution, rule_code, decision, decided_by, decided_at, decision_note, approval_ref, "
                          "created_at FROM import_conflict", where, args, [("id", "id", "int")])
    return 200, [{"id": r["id"], "import_run_id": r["import_run_id"], "conflict_type": r["conflict_type"], "severity": r["severity"],
                  "entity": {"type": r["entity_type"], "key": r["entity_key"]}, "field_name": r["field_name"],
                  "a": {"source": r["source_a"], "pk": mask(r["source_a_pk"]), "value": mask(r["value_a"], 500)},
                  "b": None if not r["source_b"] else {"source": r["source_b"], "pk": mask(r["source_b_pk"]), "value": mask(r["value_b"], 500)},
                  "value_hidden": bool(r["value_hidden"]), "proposed_resolution": mask(r["proposed_resolution"], 500), "rule_code": r["rule_code"],
                  "decision": {"value": r["decision"], "by": r["decided_by"], "at": iso(r["decided_at"]), "note": mask(r["decision_note"], 500),
                               "approval_ref": r["approval_ref"]}, "created_at": iso(r["created_at"])} for r in rows], page


HISTORY_TABLES = {"person": "person", "provider": "provider", "subscription": "subscription", "device": "device", "seat": "seat", "agent": "agent",
                  "app_client": "app_client", "bot": "bot", "identity": "identity", "org_unit": "org_unit", "role": "`role`", "project": "project"}


def h_history(ctx):
    et, eid = ctx.params.get("entity"), ctx.params.get("id")
    if not et or not eid:
        raise ApiError(400, "invalid_request", "entity and id are required")
    row = ctx.db.one("SELECT source_ref FROM %s WHERE id = %%s" % HISTORY_TABLES[et], (eid,))
    if not row:
        raise ApiError(404, "not_found", "no such record")
    ref = row["source_ref"] or ""
    if ":" not in ref:
        ctx.meta_extra["reason"] = "no_source_reference"
        return 200, {"entity": {"type": et, "id": eid}, "source": None, "versions": []}, {"limit": 0, "next_cursor": None}
    table, pk = ref.split(":", 1)
    rows, page = ctx.page("SELECT r.id, r.import_run_id, r.row_hash, r.row_json, r.created_at FROM import_record r", ["r.source_table = %s", "r.source_pk = %s"],
                          [table, pk], [("r.id", "id", "int")], desc=True)
    versions = []
    for r in rows:
        try:
            content = json.loads(r["row_json"])
        except ValueError:
            content = None
        if isinstance(content, dict):
            content = {k: (mask(v, 500) if isinstance(v, str) else v) for k, v in content.items()}
        versions.append({"id": r["id"], "import_run_id": r["import_run_id"], "recorded_at": iso(r["created_at"]), "row_hash": r["row_hash"], "row": content})
    return 200, {"entity": {"type": et, "id": eid}, "source": {"table": table, "pk": mask(pk)}, "versions": versions}, page


def h_project_limits(ctx):
    p = project_row(ctx, int(ctx.args["id"]))
    rows = ctx.db.all("SELECT DISTINCT a.id AS agent_id, a.agent_key, a.display_name, s.id AS seat_id FROM project_member m JOIN agent a ON a.id = m.agent_id "
                      "JOIN seat s ON s.id = a.seat_id WHERE m.project_id = %s AND m.is_active = 1 AND a.is_active = 1 ORDER BY a.id", (p["id"],))
    lim = latest_windows(ctx, [r["seat_id"] for r in rows])
    return 200, {"project": {"id": p["id"], "project_key": p["project_key"]},
                 "members": [{"agent": {"id": r["agent_id"], "key": r["agent_key"], "display_name": mask(r["display_name"])}, "seat_id": r["seat_id"],
                              "limit": limit_summary(ctx, lim.get(r["seat_id"], [])), "windows": lim.get(r["seat_id"], [])} for r in rows],
                 "tasks_waiting_for_limit": {"value": None, "reason": "task_book_from_m3"}}, None


def h_events(ctx):
    after = ctx.params.get("after", 0)
    wait = min(ctx.params.get("wait", 25), int(ctx.cfg.get("events_max_wait_s", 25)))
    sem = ctx.app.long_polls
    if wait > 0 and not sem.acquire(blocking=False):
        raise ApiError(429, "rate_limited", "too many waiting requests", retryable=True, headers={"Retry-After": "5"})
    try:
        deadline = time.monotonic() + wait
        while True:
            rows = ctx.db.all("SELECT id, finished_at, source_snapshot_at, counts_json FROM import_run WHERE run_mode = 'apply' AND result = 'ok' AND id > %s "
                              "ORDER BY id LIMIT 50", (after,))
            if rows or time.monotonic() >= deadline:
                break
            time.sleep(min(1.0, max(0.05, deadline - time.monotonic())))
    finally:
        if wait > 0:
            sem.release()
    events = []
    for r in rows:
        try:
            counts = json.loads(r["counts_json"] or "null")
        except ValueError:
            counts = None
        written = counts.get("written") if isinstance(counts, dict) else None
        events.append({"seq": r["id"], "type": "register_snapshot", "at": iso(r["finished_at"]), "snapshot_at": iso(r["source_snapshot_at"]),
                       "written": written if isinstance(written, dict) else None})
    last = events[-1]["seq"] if events else after
    return 200, {"events": events, "last_seq": last}, None


ROUTES = [
    Route("health", "/health", h_health, "Status of the core and its database (no register data).", auth="any", etag=False, audit=False),
    Route("tree", "/tree", h_tree, "Company tree: units, roles, persons, agents, bots, projects, seats with limit summary, devices."),
    Route("summary", "/summary", h_summary, "Counts for the console bar: limits, payments, incidents, approvals, devices to classify, conflicts."),
    Route("persons", "/persons", h_persons, "Persons of the register (no contact data).", {"active": ACTIVE, "q": QTEXT}, listing=True),
    Route("providers", "/providers", h_providers, "Providers of AI and other services.", {"active": ACTIVE, "q": QTEXT}, listing=True),
    Route("subscriptions", "/subscriptions", h_subscriptions, "Subscriptions with the expected next payment and its evidence level.",
          {"active": ACTIVE, "provider": ("keys", "provider keys, comma separated"),
           "status": ("list:paid|due|overdue|failed|cancelled|unknown", "payment status, comma separated")}, listing=True),
    Route("seats", "/seats", h_seats, "Seats with the latest limit windows.", {"active": ACTIVE, "provider": ("keys", "provider keys, comma separated")}, listing=True),
    Route("seat_limits", "/seats/{id}/limits", h_seat_limits, "Limit windows of one seat: latest per kind and history (newest first).",
          {"kind": ("list:five_hour|weekly|monthly|daily|credits", "window kinds, comma separated")}, listing=True),
    Route("payments", "/payments", h_payments, "Upcoming payments, payment problems and payment events (newest first).",
          {"within_days": ("int:1:366", "horizon for upcoming payments in days, default 30"),
           "kind": ("list:charge|refund|failed|overdue|plan_change|cancel|expected", "event kinds, comma separated")}, listing=True),
    Route("agents", "/agents", h_agents, "Agents with seat and primary device.",
          {"active": ACTIVE, "q": QTEXT, "family": ("list:anthropic|openai|xai|mistral|moonshot|alibaba|meta|google|microsoft|deepseek|typesafe|other", "model families"),
           "kind": ("list:deputy|lead|worker|reviewer|service", "agent kinds"), "status": ("list:active|paused|sleeping|retired|unverified", "status")}, listing=True),
    Route("agent", "/agents/{id}", h_agent, "One agent: seat and limits, subscription, sessions, identities (no secrets), projects, roles."),
    Route("devices", "/devices", h_devices, "Devices with class K1-K7, role and last sighting.",
          {"active": ACTIVE, "q": ("text:80", "name, key, VMID, address or MAC"), "class": ("list:K1|K2|K3|K4|K5|K6|K7", "device classes"),
           "parent": ("int:1:999999999999", "id of the parent device (server of a guest)"), "to_classify": ("enum:1", "only devices waiting for classification")},
          listing=True),
    Route("device", "/devices/{id}", h_device, "One device: interfaces, guests, sessions, agents, latest capacity, conflicts."),
    Route("projects", "/projects", h_projects, "Projects with counts of members, checklists and tasks.", {"active": ACTIVE, "q": QTEXT}, listing=True),
    Route("project", "/projects/{id}", h_project, "One project: members, unit, lead role, documents."),
    Route("project_checklists", "/projects/{id}/checklists", h_project_checklists, "Checklists of a project with item counts by state.", listing=True),
    Route("project_limits", "/projects/{id}/limits", h_project_limits, "Seats of the project members and their limit windows."),
    Route("checklist_items", "/checklists/{key}/items", h_checklist_items, "Items of a project checklist in their order.",
          {"state": ("list:PLANNED|READY|IN_PROGRESS|BLOCKED|DONE|RETURNED|CANCELLED", "work states")}, listing=True),
    Route("tasks", "/tasks", h_tasks, "Tasks of the old hub (source legacy_hub), newest first.",
          {"project": ("keys", "hub project ids"), "status": ("keys", "hub task states"), "owner": ("keys", "owner agent ids")}, listing=True),
    Route("task", "/tasks/{task_id}", h_task, "One task of the old hub."),
    Route("task_events", "/tasks/{task_id}/events", h_task_events, "History of one task of the old hub.", listing=True),
    Route("skills", "/skills", h_skills, "Skill catalogue (from the legacy registry).",
          {"q": QTEXT, "status": ("list:ready|not_configured|macos_only|unknown", "status")}, listing=True),
    Route("skill_versions", "/skills/{id}/versions", h_skill_versions, "Versions of a skill (tracked from M3; empty in M1).", listing=True),
    Route("skill_reports", "/skills/install-reports", h_skill_reports, "Skill installation reports from devices (from M3; empty in M1).", listing=True),
    Route("incidents", "/incidents", h_incidents, "Incidents; in M1 the quality matters, newest first.",
          {"active": ACTIVE, "open": ("enum:1", "only not resolved"), "area": ("keys", "areas")}, listing=True),
    Route("conflicts", "/conflicts", h_conflicts, "Register conflicts found by the import, with decision and its approval reference.",
          {"decision": ("list:open|auto_resolved|ceo_decided|deferred|not_imported", "decisions"), "type": ("keys", "conflict types"),
           "entity": ("keys", "entity types"), "severity": ("list:info|low|high|blocker", "severity")}, listing=True),
    Route("history", "/history", h_history, "Recorded source versions of one register record (newest first).",
          {"entity": ("enum:" + "|".join(sorted(HISTORY_TABLES)), "record type"), "id": ("int:1:999999999999", "record id")}, listing=True),
    Route("events", "/events", h_events, "Changes after a sequence number (register snapshots); waits up to 25 s when there is none.",
          {"after": ("int:0:999999999999", "last seen sequence number"), "wait": ("int:0:25", "seconds to wait, default 25")}, etag=False, audit=False),
]


# ------------------------------------------------------------------ HTTP

class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.legacy = cfg["db"]["legacy_database"]
        self.db = DB(cfg["db"])
        self.audit = Audit(self.db, bool(cfg.get("audit", {}).get("enabled", False)))
        self.auth = Auth(cfg["auth"])
        lim = cfg.get("limits", {})
        self.bucket = Bucket(int(lim.get("requests_per_minute", 240)))
        self.failed = FailedAuth(int(lim.get("failed_auth_per_10min", 30)))
        self.busy = threading.BoundedSemaphore(int(lim.get("max_concurrent", 32)))
        self.long_polls = threading.BoundedSemaphore(int(lim.get("max_long_polls", 8)))
        self.page_max = min(int(cfg.get("page", {}).get("max", 200)), 200)
        self.audit_reads = bool(cfg.get("audit", {}).get("reads", True))
        self._snap, self._snap_t = None, 0.0
        self.snap_lock = threading.Lock()
        self._cache = {}

    def cached(self, key, ttl, fn):
        with self.snap_lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
        v = fn()
        with self.snap_lock:
            self._cache[key] = (time.monotonic(), v)
        return v

    def register_snapshot(self):
        with self.snap_lock:
            if time.monotonic() - self._snap_t > 5:
                self._snap = self.db.one("SELECT id, source_snapshot_at, finished_at FROM import_run WHERE run_mode = 'apply' AND result = 'ok' "
                                         "ORDER BY id DESC LIMIT 1")
                self._snap_t = time.monotonic()
            return self._snap



# ------------------------------------------------------------------ modules

def module_path(name):
    """core/modules/<name>.py, or core/modules/<name>/__init__.py for a module that is a package."""
    single = os.path.join(MODULES_DIR, name + ".py")
    package = os.path.join(MODULES_DIR, name, "__init__.py")
    return package if not os.path.exists(single) and os.path.isfile(package) else single


def module_file_ok(path):
    """The module file and, for a package, its folder are plain entries inside MODULES_DIR: no symbolic link on the
    way, and the resolved path stays inside the folder of modules (code from elsewhere is never executed)."""
    root = os.path.realpath(MODULES_DIR)
    if not os.path.isfile(path) or os.path.islink(path):
        return False
    if os.path.basename(path) == "__init__.py" and os.path.islink(os.path.dirname(path)):
        return False
    real = os.path.realpath(path)
    return os.path.commonpath([root, real]) == root and real != root


class ModuleApi:
    """What a core module may use. A module is core/modules/<name>.py with a function routes(api) that returns
    a list of api.Route objects. Every route name starts with "<name>.", every template with "/<name>/"
    (underscores become hyphens), only the path parameters id, key and task_id exist, and every route needs a
    token with the D1 role. Handlers get the same context as core handlers (ctx.db.all/one, ctx.params, ctx.args,
    ctx.now, ctx.interval(kind)) and must return JSON-serialisable data; state values go through api.state()."""
    Route = Route
    ApiError = ApiError
    state = staticmethod(state)
    freshness = staticmethod(freshness)
    iso = staticmethod(iso)
    num = staticmethod(num)
    money = staticmethod(money)
    flag = staticmethod(flag)
    mask = staticmethod(mask)
    utcnow = staticmethod(utcnow)
    ACTIVE = None
    QTEXT = None
    API_VERSION = API_VERSION


LOADED_MODULES = []
MODULE_OBJECTS = {}


def load_modules(names, module_config=None):
    """Load the listed modules once and append their routes to ROUTES. Raises ValueError on any rule break.
    A module may define validate_config(section) -> list of problems and start(app), called once the App exists;
    its configuration section is module_config[<name>] (default {}), given to it as api.config."""
    ModuleApi.ACTIVE, ModuleApi.QTEXT = ACTIVE, QTEXT
    module_config = module_config or {}
    for name in names:
        if name in LOADED_MODULES:
            continue
        if not MODULE_NAME.match(name):
            raise ValueError("module name %r is invalid" % name)
        path = module_path(name)
        if not module_file_ok(path):
            raise ValueError("module %s: core/modules/%s.py is missing, a link or outside the modules folder" % (name, name))
        is_pkg = os.path.basename(path) == "__init__.py"
        spec = importlib.util.spec_from_file_location("nexus_module_" + name, path,
                                                      submodule_search_locations=[os.path.dirname(path)] if is_pkg else None)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod  # relative imports inside a package module
        spec.loader.exec_module(mod)
        if not callable(getattr(mod, "routes", None)):
            raise ValueError("module %s has no routes(api) function" % name)
        section = module_config.get(name, {})
        api = type("ModuleApi_" + name, (ModuleApi,), {"name": name, "config": section, "core": sys.modules[__name__]})
        if callable(getattr(mod, "validate_config", None)):
            probs = list(mod.validate_config(section) or [])
            if probs:
                raise ValueError("module %s configuration: %s" % (name, "; ".join(str(x)[:200] for x in probs[:5])))
        new = list(mod.routes(api))
        prefix = "/" + name.replace("_", "-")
        names_seen = {r.name for r in ROUTES}
        templates_seen = {r.template for r in ROUTES}
        for r in new:
            if not isinstance(r, Route):
                raise ValueError("module %s returned something that is not a Route" % name)
            if not r.name.startswith(name + ".") or not (r.template == prefix or r.template.startswith(prefix + "/")):
                raise ValueError("module %s route %s %s is outside its prefix %s" % (name, r.name, r.template, prefix))
            if r.auth != "d1":
                raise ValueError("module %s route %s must require the D1 role" % (name, r.name))
            if r.name in names_seen or r.template in templates_seen:
                raise ValueError("module %s route %s collides with an existing route" % (name, r.name))
            names_seen.add(r.name)
            templates_seen.add(r.template)
        ROUTES.extend(new)
        LOADED_MODULES.append(name)
        MODULE_OBJECTS[name] = mod
    return list(LOADED_MODULES)


def start_modules(app):
    for name in LOADED_MODULES:
        fn = getattr(MODULE_OBJECTS[name], "start", None)
        if callable(fn):
            fn(app)


def error_body(e, rid):
    return {"error": {"code": e.code, "message_key": "error." + e.code, "detail": e.detail, "request_id": rid, "retryable": e.retryable}}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "nexus-core"
    sys_version = ""
    timeout = 40
    app = None

    def log_message(self, fmt, *args):
        pass

    def is_email_request(self):
        # Apply email logging restrictions before route matching, including rejected targets.
        try:
            path = urllib.parse.unquote(urllib.parse.urlsplit(getattr(self, "path", "")).path)
        except ValueError:
            return False
        return path == EMAIL_API_PATH or path.startswith(EMAIL_API_PATH + "/")

    def send_json(self, status, body, rid, extra=None, etag=None):
        raw = dumps(body).encode("utf-8") if body is not None else b""
        enc = None
        hdrs = getattr(self, "headers", None)
        if raw and len(raw) > 1024 and hdrs is not None and "gzip" in (hdrs.get("Accept-Encoding") or ""):
            raw, enc = gzip.compress(raw, 6), "gzip"
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.send_header("X-Request-Id", rid)
        if etag:
            self.send_header("ETag", etag)
        if enc:
            self.send_header("Content-Encoding", enc)
            self.send_header("Vary", "Accept-Encoding")
        for k, v in (extra or {}).items():
            if not k.startswith("_"):
                self.send_header(k, v)
        if status != 304:
            self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if status != 304 and raw:
            self.wfile.write(raw)
        return len(raw)

    def refuse_method(self):
        rid = uuid.uuid4().hex
        e = ApiError(405, "method_not_allowed", "only GET is accepted")
        self.close_connection = True
        self.send_json(405, None if self.command == "HEAD" else error_body(e, rid), rid, {"Allow": "GET"})
        path = EMAIL_API_PATH if self.is_email_request() else self.path[:200]
        log("info", "request", request_id=rid, method=str(self.command)[:10], path=path, status=405)

    do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_TRACE = do_CONNECT = refuse_method

    def send_error(self, code, message=None, explain=None):
        """Malformed requests (request line, headers, unknown methods) get the same JSON error body as every other error."""
        rid = uuid.uuid4().hex
        email_request = self.is_email_request()
        detail = "" if email_request else str(message or "")[:200]
        e = ApiError(code, "method_not_allowed" if code == 501 else "invalid_request", detail)
        self.close_connection = True
        try:
            self.send_json(code, error_body(e, rid), rid)
        except Exception:
            pass
        method = None if email_request else str(getattr(self, "command", ""))[:10]
        log("info", "request", request_id=rid, method=method, status=code, code=e.code)

    def do_GET(self):
        app = self.app
        t0 = time.monotonic()
        email_request = self.is_email_request()
        rin = self.headers.get("X-Request-Id") or ""
        rid = rin if not email_request and REQUEST_ID.match(rin) else uuid.uuid4().hex
        ip = self.client_address[0]
        status, who, route, nbytes, code = 500, None, None, 0, None
        got = app.busy.acquire(blocking=False)
        try:
            if not got:
                raise ApiError(429, "rate_limited", "too many requests at once", retryable=True, headers={"Retry-After": "2"})
            wait = app.bucket.take()
            if wait:
                raise ApiError(429, "rate_limited", "request rate exceeded", retryable=True, headers={"Retry-After": str(wait)})
            if len(self.path) > 2048:
                raise ApiError(400, "invalid_request", "address too long")
            if (self.headers.get("Content-Length") or "0") not in ("0", "") or self.headers.get("Transfer-Encoding"):
                self.close_connection = True
                raise ApiError(413, "payload_too_large", "GET requests carry no body")
            parts = urllib.parse.urlsplit(self.path)
            if not parts.path.startswith(API + "/"):
                raise ApiError(404, "not_found", "unknown address")
            sub = parts.path[len(API):]
            match = None
            for r in ROUTES:
                m = r.regex.match(sub)
                if m:
                    route, match = r, m
                    break
            if route is None:
                raise ApiError(404, "not_found", "unknown address")
            loopback = ipaddress.ip_address(ip).is_loopback
            if route.auth == "any" and loopback and app.cfg.get("health_open_on_loopback", True):
                who = {"sub": "loopback", "trust": "D0-local"}
            else:
                if app.failed.blocked(ip):
                    raise ApiError(429, "rate_limited", "too many rejected tokens from this address", retryable=True, headers={"Retry-After": "600"})
                h = self.headers.get("Authorization") or ""
                if not h.startswith("Bearer ") or not h[7:].strip():
                    raise ApiError(401, "unauthenticated", "a bearer token is required", headers={"WWW-Authenticate": 'Bearer realm="nexus"'})
                try:
                    who = app.auth.verify(h[7:].strip())
                except ApiError as e:
                    if e.status == 401:
                        app.failed.add(ip)
                        e.headers.setdefault("WWW-Authenticate", 'Bearer realm="nexus", error="invalid_token"')
                    raise
            params = parse_params(route, parts.query, app.page_max)
            ctx = Ctx(app, route, params, match.groupdict(), who, rid)
            status, data, page = route.fn(ctx)
            body = {"data": data}
            if page is not None:
                body["page"] = page
            meta = {"request_id": rid, "generated_at": iso(ctx.now), "api_version": API_VERSION}
            if route.name != "health":
                meta["register"] = ctx.register()
            meta.update(ctx.meta_extra)
            body["meta"] = meta
            etag = None
            if route.etag and status == 200:
                # the time of this request (generated_at, live reads) is left out, so an unchanged answer keeps its tag
                stable = dumps([body["data"], body.get("page"), {k: v for k, v in meta.items() if k not in ("request_id", "generated_at")}])
                etag = '"%s"' % hashlib.sha256(stable.replace(iso(ctx.now), "").encode("utf-8")).hexdigest()[:32]
                inm = self.headers.get("If-None-Match")
                if inm and etag in [x.strip() for x in inm.split(",")]:
                    status = 304
            nbytes = self.send_json(status, body if status != 304 else None, rid, etag=etag)
        except ApiError as e:
            status, code = e.status, e.code
            if e.headers.get("_who"):
                who = e.headers["_who"]
            body = error_body(e, rid)
            nbytes = self.send_json(e.status, body, rid, e.headers)
        except DependencyDown as e:
            status, code = 503, "dependency_down"
            detail = {} if email_request else {"detail": str(e)[:200]}
            log("error", "dependency_down", request_id=rid, **detail)
            err = ApiError(503, "dependency_down", "a dependency of the core is not available", retryable=True)
            nbytes = self.send_json(503, error_body(err, rid), rid, {"Retry-After": "10"})
        except (BrokenPipeError, ConnectionResetError):
            status, code = 499, "client_closed"
        except Exception as e:
            status, code = 500, "internal_error"
            detail = {} if email_request else {"trace": traceback.format_exc(limit=6)[-1500:]}
            log("error", "unhandled", request_id=rid, error=type(e).__name__, **detail)
            err = ApiError(500, "internal_error", "unexpected error, see request_id in the log", retryable=True)
            try:
                nbytes = self.send_json(500, error_body(err, rid), rid)
            except Exception:
                pass
        finally:
            if got:
                app.busy.release()
        ms = int((time.monotonic() - t0) * 1000)
        sub_hash = hashlib.sha256(who["sub"].encode("utf-8")).hexdigest()[:12] if who and who.get("sub") else None
        trust = None if email_request else (who or {}).get("trust")
        log("info", "request", request_id=rid, method="GET", route=route.name if route else None, status=status, code=code, ms=ms, bytes=nbytes,
            client=ip, sub=sub_hash, trust=trust)
        if route is not None and (status in (401, 403) and self.headers.get("Authorization") or (route.audit and app.audit_reads and status == 200)):
            obj_id = None
            if route.name in ("agent", "device", "project", "project_checklists", "project_limits", "seat_limits", "skill_versions"):
                obj_id = (match.groupdict().get("id") if match else None)
            elif route.name in ("task", "task_events"):
                obj_id = match.groupdict().get("task_id") if match else None
            elif route.name == "checklist_items":
                obj_id = match.groupdict().get("key") if match else None
            elif route.obj_arg:
                obj_id = match.groupdict().get(route.obj_arg) if match else None
            azp = None if email_request else (who or {}).get("azp")
            app.audit.write(origin="core", actor_ref=("sub:" + sub_hash) if sub_hash else None, identity_id=None, action="GET " + route.template,
                            object_type=route.name, object_id=obj_id, request_id=rid, result="ok" if status == 200 else "denied",
                            detail_json=dumps(dict({"status": status, "code": code, "trust": trust, "azp": azp, "ms": ms},
                                                   **({"sensitive": True} if route.sensitive else {}))),
                            client_ip=None)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        # The transport has no matched route with which to assess exception text.
        e = sys.exc_info()[1]
        log("warning", "connection_error", client=client_address[0] if client_address else None, error=type(e).__name__)


def openapi():
    paths = {}
    for r in ROUTES:
        params = [{"name": m, "in": "path", "required": True, "schema": {"type": "string", "pattern": "^%s$" % PATH_PARAM[m]}}
                  for m in re.findall(r"\{(\w+)\}", r.template)]
        for name, (kind, desc) in sorted(r.params.items()):
            params.append({"name": name, "in": "query", "required": False, "description": desc, "schema": {"type": "string", "x-nexus-kind": kind}})
        responses = {"200": {"description": "data, optional page and meta", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Envelope"}}}},
                     "400": {"$ref": "#/components/responses/Error"}, "401": {"$ref": "#/components/responses/Error"},
                     "403": {"$ref": "#/components/responses/Error"}, "404": {"$ref": "#/components/responses/Error"},
                     "405": {"$ref": "#/components/responses/Error"}, "429": {"$ref": "#/components/responses/Error"},
                     "503": {"$ref": "#/components/responses/Error"}}
        if r.etag:
            responses["304"] = {"description": "not modified (If-None-Match matched the ETag)"}
        op = {"operationId": r.name, "summary": r.summary, "parameters": params, "responses": responses,
              "security": [] if r.auth == "any" else [{"bearer": []}]}
        if r.auth == "any":
            op["description"] = "Open without a token only on the loopback interface; elsewhere a valid token is required."
        paths[r.template] = {"get": op}
    return {
        "openapi": "3.1.0",
        "info": {"title": "REDIMO Nexus Core API", "version": API_VERSION, "x-nexus-modules": list(LOADED_MODULES),
                 "description": "Read-only Core API of milestone M1. Every state value carries measured_at, source and freshness "
                                "(fresh, stale, unverified_24h, unknown). Lists use keyset pagination with an opaque cursor."},
        "servers": [{"url": API}],
        "paths": paths,
        "components": {
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
            "schemas": {
                "State": {"type": "object", "required": ["value", "measured_at", "source", "freshness"],
                          "properties": {"value": {}, "measured_at": {"type": ["string", "null"], "format": "date-time"}, "source": {"type": "string"},
                                         "freshness": {"enum": ["fresh", "stale", "unverified_24h", "unknown"]}, "reason": {"type": "string"}}},
                "Page": {"type": "object", "properties": {"limit": {"type": "integer"}, "next_cursor": {"type": ["string", "null"]}}},
                "Envelope": {"type": "object", "required": ["data", "meta"],
                             "properties": {"data": {}, "page": {"$ref": "#/components/schemas/Page"}, "meta": {"type": "object"}}},
                "Error": {"type": "object", "required": ["error"],
                          "properties": {"error": {"type": "object", "required": ["code", "message_key", "detail", "request_id", "retryable"],
                                                   "properties": {"code": {"type": "string"}, "message_key": {"type": "string"}, "detail": {"type": "string"},
                                                                  "request_id": {"type": "string"}, "retryable": {"type": "boolean"}}}}}},
            "responses": {"Error": {"description": "error", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}},
        },
    }


class TlsSetupError(Exception):
    pass


def tls_contexts(cfg):
    """One server context per TLS listener. A key named by key_env comes from the vault through the environment
    (systemd: the vault helper in ExecStartPre=+, EnvironmentFile=, the file is removed right after the start). The value
    is PEM or "base64:" + base64 of the PEM. It is taken out of os.environ and handed to OpenSSL through an anonymous
    memory file, so the key never lies on a disk."""
    keys = {}
    for l in cfg["listen"]:
        name = (l.get("tls") or {}).get("key_env")
        if name and name not in keys:
            keys[name] = os.environ.pop(name, "")
    ctxs = []
    try:
        for l in cfg["listen"]:
            t = l.get("tls")
            if not t:
                ctxs.append(None)
                continue
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            if t.get("key_file"):
                try:
                    ctx.load_cert_chain(t["cert"], t["key_file"])
                except (OSError, ssl.SSLError) as e:
                    raise TlsSetupError("certificate %s or key file cannot be used (%s)" % (t["cert"], getattr(e, "strerror", None) or type(e).__name__)) from None
            else:
                raw = keys.get(t["key_env"], "").strip()
                if not raw:
                    raise TlsSetupError("variable %s is missing or empty" % t["key_env"])
                try:
                    data = base64.b64decode(raw[7:], validate=True) if raw.startswith("base64:") else raw.encode("ascii")
                except (ValueError, UnicodeEncodeError):
                    raise TlsSetupError("variable %s is not PEM or base64:PEM" % t["key_env"]) from None
                fd = os.memfd_create("nexus-tls-key", os.MFD_CLOEXEC)
                try:
                    view = memoryview(data)
                    while view:
                        view = view[os.write(fd, view):]
                    ctx.load_cert_chain(t["cert"], "/proc/self/fd/%d" % fd)
                except ssl.SSLError:
                    raise TlsSetupError("variable %s does not hold the key of %s" % (t["key_env"], t["cert"])) from None
                except OSError as e:
                    raise TlsSetupError("certificate %s cannot be read (%s)" % (t["cert"], e.strerror or type(e).__name__)) from None
                finally:
                    os.close(fd)
                    data = view = None
            ctxs.append(ctx)
    finally:
        keys.clear()
    return ctxs


def serve(cfg):
    app = App(cfg)
    start_modules(app)
    Handler.app = app
    servers = []
    for l, ctx in zip(cfg["listen"], tls_contexts(cfg)):
        srv = Server((l["host"], l["port"]), Handler)
        if ctx is not None:
            # the handshake runs in the request thread (with its timeout), not in the thread that accepts connections
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
        servers.append(srv)
    threads = [threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True) for s in servers]
    for t in threads:
        t.start()
    log("info", "started", release=RELEASE, api_version=API_VERSION, listen=["%s:%s%s" % (l["host"], l["port"], "/tls" if l.get("tls") else "") for l in cfg["listen"]],
        audit=app.audit.enabled)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.wait(1):
        pass
    for s in servers:
        s.shutdown()
        s.server_close()
    log("info", "stopped")


def main(argv=None):
    ap = argparse.ArgumentParser(description="nexus-core M1 (read-only Core API)")
    ap.add_argument("--config", help="configuration file (JSON, no secrets)")
    ap.add_argument("--check", action="store_true", help="validate the configuration and exit")
    ap.add_argument("--openapi", action="store_true", help="print the OpenAPI description and exit")
    ap.add_argument("--verify-audit", action="store_true", help="check the hash chain of the audit log and exit (0 = intact)")
    ap.add_argument("--module", action="append", default=[], help="with --openapi: include this module (repeatable)")
    a = ap.parse_args(argv)
    if a.openapi:
        try:
            load_modules(a.module)
        except ValueError as e:
            log("error", "module", problem=str(e))
            return 2
        sys.stdout.write(json.dumps(openapi(), ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        return 0
    if not a.config:
        ap.error("--config is required")
    cfg, problems = load_config(a.config)
    if not problems:
        try:
            load_modules(cfg.get("modules", []), cfg.get("module_config", {}))
        except Exception as e:  # a broken module must stop the start, never half-load
            problems.append("module: %s" % str(e)[:300])
    if problems:
        for p in problems:
            log("error", "config", problem=p)
        return 2
    if a.check:
        log("info", "config_ok", path=a.config, modules=list(LOADED_MODULES))
        return 0
    if a.verify_audit:
        res = Audit.verify(DB(cfg["db"]))
        sys.stdout.write(dumps(res) + "\n")
        return 0 if res["ok"] else 1
    try:
        serve(cfg)
    except TlsSetupError as e:
        log("error", "tls_setup", problem=str(e))
        return EX_CONFIG
    return 0


if __name__ == "__main__":
    sys.exit(main())
