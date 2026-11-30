#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""nexus-console, milestone M1: the web console of REDIMO Nexus.

One page (annex E) served under a base path (default /nexus/). The browser never sees a token: the console signs the
user in with OpenID Connect (authorization code flow with PKCE S256, public client), keeps the tokens in its own memory
and gives the browser only an HttpOnly session cookie. Data comes from the Core API through the console's proxy
(/nexus/api/v1/...), which forwards only GET with the user's access token; the core checks the token again.

Rules kept here (annex E.13, C.4.1):
- only GET and HEAD, plus POST /logout (with a CSRF token and an Origin check); every other method is refused;
- only users with the configured role get a session; everyone else sees "no access";
- strict Content-Security-Policy (script-src 'self'), no inline script, pages are built with textContent;
- no database, no export, no vault access; the only secret is the optional TLS key, taken from the environment;
- the attribution "Powered by REDIMO Nexus – Ing. Mgr. Milan Pleško – REDIMO – Redimo.sk" is part of every page, in a footer that no setting
  hides (ADDITIONAL-TERMS.md).

Dependencies: Python 3.12 standard library, PyJWT with cryptography.
Usage: nexus_console.py --config console.json            run the service
       nexus_console.py --config console.json --check    validate the configuration and the static files, then exit
"""
import argparse
import base64
import hashlib
import hmac
import http.server
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import signal
import socketserver
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

CONTENT_LENGTH = re.compile(r"[0-9]{1,9}")

import jwt

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
I18N = os.path.join(HERE, "i18n")
MODULES = os.path.join(HERE, "modules")
ATTRIBUTION = "Powered by REDIMO Nexus – Ing. Mgr. Milan Pleško – REDIMO – Redimo.sk"
# The footer that carries the attribution: a <footer> and its text paragraph, neither hidden nor styled inline. Theme
# style sheets are checked by the tests; no setting removes or replaces the footer.
_OPEN = r'(?:(?!hidden|style=)[^>])*>'
ATTRIBUTION_FOOTER = re.compile(r'<footer class="[^"]*\bnx-attribution\b[^"]*"' + _OPEN + r'\s*(?:<div' + _OPEN + r'\s*)?'
                                r'<p class="[^"]*\bnx-attribution__text\b[^"]*"' + _OPEN + re.escape(ATTRIBUTION) + '</p>')
CONSOLE_VERSION = "1.0.0-m1"
ALLOWED_ALGS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384")
FORBIDDEN_CONFIG_WORDS = re.compile(r"(?i)(password|passwd|secret|token|private|apikey|api_key)")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
NAME = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
LOCALE = re.compile(r"^[a-z]{2}$")
API_PATH = re.compile(r"^/api/v1/[A-Za-z0-9/_.:\-]{1,400}$")
STATIC_PATH = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_.\-/]{0,200}$")
REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{8,64}$")
EX_CONFIG = 78
TEXT_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
              ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}
BIN_TYPES = {".woff2": "font/woff2", ".webp": "image/webp", ".png": "image/png", ".ico": "image/x-icon"}


def now():
    return time.time()


def log(level, event, **kw):
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "level": level, "event": event}
    rec.update(kw)
    sys.stderr.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    sys.stderr.flush()


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def subject_ref(sub):
    """The audit and the logs never carry the subject itself, only a short hash (same form as the core)."""
    return "sub:" + hashlib.sha256(str(sub).encode("utf-8")).hexdigest()[:12]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are never followed: a 3xx answer comes back as HTTPError, so headers never move to another target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_url(req, timeout, context=None):
    handlers = [_NoRedirect()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


class ConfigError(Exception):
    pass


class TlsSetupError(Exception):
    pass


# ------------------------------------------------------------------ configuration

CLIENT_HEADER = "X-Nexus-Client"
IDENTITY_LINKS = ("home_url", "account_url", "admin_url")
NAVIGATION = {
    "nexus": ("prehlad", "rozhovory-a-ulohy", "organizacia", "zariadenia", "projekty", "schopnosti",
              "limity-a-platby", "pamat-a-znalosti", "zasady-a-pravidla", "kvalita-a-sulad", "bezpecnost", "prevadzka"),
    "obchod": ("prehlad", "klienti", "prilezitosti", "ponuky", "objednavky-a-zmluvy", "faktury", "cenniky-a-sablony",
               "ekonomika-a-dane", "marketing", "pravo"),
    "e-maily": ("prehlad", "dorucene", "na-schvalenie", "odoslane", "koncepty", "ucty-a-odosielatelia", "pravidla"),
}
NAV_ITEMS = frozenset(f"{agenda}/{slug}" for agenda, items in NAVIGATION.items() for slug in items)
NAV_ROUTES = frozenset(f"{item}/" for item in (*NAVIGATION, *NAV_ITEMS))
NAV_SPRITE = "static/theme/redimo/navigation.svg"  # Shared outlines for both theme packages.
NAV_ICONS = {
    "nav.home": "home", "nexus": "nexus", "obchod": "bag", "e-maily": "mail",
    "nav.client_zone": "users", "nav.admin": "settings",
    "nexus/prehlad": "home",
    "nexus/rozhovory-a-ulohy": "chat-check",
    "nexus/organizacia": "tree",
    "nexus/zariadenia": "monitor",
    "nexus/projekty": "folder",
    "nexus/schopnosti": "puzzle",
    "nexus/limity-a-platby": "gauge",
    "nexus/pamat-a-znalosti": "book",
    "nexus/zasady-a-pravidla": "scales",
    "nexus/kvalita-a-sulad": "badge-check",
    "nexus/bezpecnost": "shield",
    "nexus/prevadzka": "wrench",
    "obchod/prehlad": "home",
    "obchod/klienti": "users",
    "obchod/prilezitosti": "target",
    "obchod/ponuky": "file-star",
    "obchod/objednavky-a-zmluvy": "file-signature",
    "obchod/faktury": "receipt",
    "obchod/cenniky-a-sablony": "tag",
    "obchod/ekonomika-a-dane": "chart",
    "obchod/marketing": "megaphone",
    "obchod/pravo": "paragraph",
    "e-maily/prehlad": "home",
    "e-maily/dorucene": "inbox",
    "e-maily/na-schvalenie": "circle-check",
    "e-maily/odoslane": "send",
    "e-maily/koncepty": "pencil",
    "e-maily/ucty-a-odosielatelia": "mail-user",
    "e-maily/pravidla": "list-filter",
    "nav.search": "search", "nav.waiting": "bell", "nav.branch": "branch", "nav.language": "language",
    "nav.theme": "theme", "nav.account": "user", "nav.menu": "menu",
}


def norm_ip(value):
    """One IP address in a single canonical form (an IPv4-mapped IPv6 address as IPv4), or None.
    No zone index, no network, no surrounding text."""
    v = str(value)
    if "%" in v or "/" in v:
        return None
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def valid_identity_link(value):
    if not isinstance(value, str) or len(value) > 300 or re.search(r"[\s\x00-\x1f\x7f\\\ud800-\udfff]", value):
        return False
    try:
        url = urllib.parse.urlsplit(value)
        _ = url.port  # invalid port syntax or range raises ValueError
        host = urllib.parse.unquote(url.hostname or "", errors="strict")
    except ValueError:
        return False
    if url.scheme != "https" or not host or url.username is not None or url.password is not None:
        return False
    if url.netloc.startswith("["):
        # urlsplit validates the enclosed address, but may ignore junk after the bracket.
        return re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]*)?", url.netloc) is not None
    return re.search(r"[\s\x00-\x1f\x7f#%/:<>?@\[\]\\^|]", host) is None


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
    c.setdefault("base_path", "/nexus/")
    if not re.fullmatch(r"/([a-z0-9\-]+/)*", c["base_path"]):
        problems.append("base_path must look like /name/")
    origins = c.get("origins")
    if not isinstance(origins, list) or not origins:
        problems.append("origins must list the https origins the console is reached at")
    else:
        for o in origins:
            u = urllib.parse.urlsplit(str(o))
            if u.scheme != "https" and not (u.scheme == "http" and c.get("allow_plain_http")):
                problems.append("origins: %s is not https" % o)
            if u.path not in ("", "/") or u.query or u.fragment or not u.hostname:
                problems.append("origins: %s must be scheme://host[:port] only" % o)
    tp = c.setdefault("trusted_proxies", [])
    if not isinstance(tp, list):
        problems.append("trusted_proxies must be a list of single IP addresses")
    else:
        for p in tp:
            if norm_ip(p) is None:
                problems.append("trusted_proxies: %s is not a single IP address" % p)
    o = c.get("oidc", {})
    for k in ("issuer", "client_id"):
        if not o.get(k):
            problems.append("oidc.%s is required" % k)
    if o.get("issuer") and not str(o["issuer"]).startswith(("https://", "http://")):
        problems.append("oidc.issuer must be a URL")
    if str(o.get("issuer", "")).startswith("http://") and not o.get("allow_plain_http"):
        problems.append("oidc.issuer over plain http needs oidc.allow_plain_http (tests only)")
    for alg in o.get("algorithms", ["RS256"]):
        if alg not in ALLOWED_ALGS:
            problems.append("oidc.algorithms: %s is not allowed" % alg)
    roles = c.setdefault("roles", {})
    if not isinstance(roles, dict):
        problems.append("roles must be an object")
    else:
        ceo = roles.setdefault("ceo", "nexus-ceo")
        if not isinstance(ceo, str) or not ceo.strip():
            problems.append("roles.ceo must be a non-empty role name")
        admin = roles.get("admin", [])
        if not isinstance(admin, list) or not all(isinstance(role, str) and role.strip() for role in admin):
            problems.append("roles.admin must be a list of non-empty role names")
    core = c.get("core", {})
    if not str(core.get("base_url", "")).rstrip("/").endswith("/api/v1"):
        problems.append("core.base_url must end with /api/v1")
    u = urllib.parse.urlsplit(str(core.get("base_url", "")))
    if u.scheme == "http":
        try:
            if not ipaddress.ip_address(u.hostname or "").is_loopback:
                problems.append("core.base_url over plain http is allowed only on the loopback interface")
        except ValueError:
            problems.append("core.base_url over plain http needs a loopback IP address")
    if not isinstance(c.get("listen"), list) or not c["listen"]:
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
                problems.append("listen[%d]: a non-loopback listener needs tls" % i)
    locs = c.setdefault("locales", ["sk", "cs", "en"])
    if not isinstance(locs, list) or not locs or not all(isinstance(x, str) and LOCALE.match(x) for x in locs):
        problems.append("locales must be a list of two-letter codes")
    c.setdefault("default_locale", "sk")
    if c["default_locale"] not in (locs or []):
        problems.append("default_locale must be one of locales")
    c.setdefault("theme", "redimo")
    if not NAME.match(str(c["theme"])) or not os.path.isfile(os.path.join(STATIC, "theme", str(c["theme"]), "theme.json")):
        problems.append("theme %r has no static/theme/<name>/theme.json" % c.get("theme"))
    mods = c.setdefault("modules", [])
    if not isinstance(mods, list) or len(set(map(str, mods))) != len(mods):
        problems.append("modules must be a list of distinct names")
    links = c.setdefault("links", {})
    if not isinstance(links, dict):
        problems.append("links must be an object")
    else:
        for k in IDENTITY_LINKS:
            if k in links and not valid_identity_link(links[k]):
                problems.append("links.%s must be an HTTPS URL without credentials, at most 300 characters" % k)
    s = c.setdefault("session", {})
    for k, lo, hi, d in (("idle_s", 60, 86400, 1800), ("max_s", 300, 86400, 43200), ("max_sessions", 1, 200, 20)):
        v = s.setdefault(k, d)
        if not isinstance(v, int) or not lo <= v <= hi:
            problems.append("session.%s must be %d to %d" % (k, lo, hi))
    return c, problems


# ------------------------------------------------------------------ static files, catalogues, modules

class Assets:
    """Everything the browser loads, read once at start. Files are served from memory with a strong ETag."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.files = {}      # url path below the base path -> (bytes, content type, etag)
        self.modules = []    # public description of the enabled modules
        self.catalog = {}    # locale -> merged catalogue
        self._load_dir(STATIC, "static/")
        for loc in cfg["locales"]:
            self.catalog[loc] = self._read_json(os.path.join(I18N, loc + ".json"))
        for name in cfg["modules"]:
            self._load_module(name)
        self._check_catalogues()
        for loc, cat in self.catalog.items():
            self._put("i18n/%s.json" % loc, json.dumps(cat, ensure_ascii=False, sort_keys=True).encode("utf-8"), ".json")
        theme = self._read_json(os.path.join(STATIC, "theme", cfg["theme"], "theme.json"))
        self.theme = {"name": cfg["theme"], "styles": ["static/theme/%s/%s" % (cfg["theme"], x) for x in theme.get("styles", [])],
                      "scripts": ["static/theme/%s/%s" % (cfg["theme"], x) for x in theme.get("scripts", [])],
                      "head_scripts": ["static/theme/%s/%s" % (cfg["theme"], x) for x in theme.get("head_scripts", [])],
                      "brand": theme.get("brand", {}),
                      "fragments": {k: str(v) for k, v in theme.get("fragments", {}).items() if NAME.match(k) or re.fullmatch(r"[a-z_]{1,40}", k)}}
        for u in self.theme["styles"] + self.theme["scripts"] + self.theme["head_scripts"]:
            if u not in self.files:
                raise ConfigError("theme file %s is missing" % u)
        self.index = self._render_index()
        self._put("", self.index, ".html")
        self._put("index.html", self.index, ".html")
        links = cfg.get("links", {})
        self.public_config = {
            "version": CONSOLE_VERSION, "release": os.environ.get("NEXUS_RELEASE", "dev")[:40],
            "base_path": cfg["base_path"], "locales": cfg["locales"], "default_locale": cfg["default_locale"],
            "theme": self.theme["name"], "modules": self.modules, "attribution": ATTRIBUTION,
            "navigation": NAVIGATION, "nav_icons": NAV_ICONS, "nav_sprite": NAV_SPRITE,
            "links": {k: links[k] for k in IDENTITY_LINKS if k in links},
            "source_url": cfg.get("source_url", ""), "license": "AGPL-3.0-only",
            "refresh_s": int(cfg.get("refresh_s", 60)), "milestone": "M1"}
        branch = os.environ.get("NEXUS_BRANCH", "").strip()
        if branch:
            self.public_config["branch"] = branch[:60]
        self._put("config.json", json.dumps(self.public_config, ensure_ascii=False, sort_keys=True).encode("utf-8"), ".json")

    @staticmethod
    def _read_json(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            raise ConfigError("cannot read %s: %s" % (os.path.relpath(path, HERE), type(e).__name__))

    def _put(self, rel, data, ext):
        ctype = TEXT_TYPES.get(ext) or BIN_TYPES.get(ext)
        if ctype is None:
            raise ConfigError("file type %s is not served" % ext)
        self.files[rel] = (data, ctype, '"%s"' % hashlib.sha256(data).hexdigest()[:32])

    def _load_dir(self, root, prefix):
        for d, dirs, names in os.walk(root):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            for n in sorted(names):
                full = os.path.join(d, n)
                if n.startswith(".") or os.path.islink(full):
                    continue
                ext = os.path.splitext(n)[1].lower()
                if ext not in TEXT_TYPES and ext not in BIN_TYPES:
                    continue
                rel = prefix + os.path.relpath(full, root).replace(os.sep, "/")
                with open(full, "rb") as f:
                    self._put(rel, f.read(), ext)

    def _load_module(self, name):
        if not NAME.match(name):
            raise ConfigError("module name %r is invalid" % name)
        root = os.path.join(MODULES, name)
        m = self._read_json(os.path.join(root, "module.json"))
        if m.get("id") != name:
            raise ConfigError("module %s: module.json id must be %s" % (name, name))
        self._load_dir(os.path.join(root, "static"), "modules/%s/" % name)
        scripts = ["modules/%s/%s" % (name, x) for x in m.get("scripts", [])]
        styles = ["modules/%s/%s" % (name, x) for x in m.get("styles", [])]
        for u in scripts + styles:
            if u not in self.files:
                raise ConfigError("module %s: file %s is missing in static/" % (name, u))
        views = []
        for v in m.get("views", []):
            if not isinstance(v, dict) or not NAME.match(str(v.get("id", ""))) or not str(v.get("title_key", "")).startswith(name + "."):
                raise ConfigError("module %s: every view needs an id and a title_key starting with %s." % (name, name))
            view = {"id": v["id"], "title_key": v["title_key"], "icon": str(v.get("icon", ""))[:40],
                    "milestone": str(v.get("milestone", "M1"))[:4]}
            if "nav" in v:
                nav = v["nav"]
                if not isinstance(nav, str) or nav not in NAV_ITEMS:
                    raise ConfigError("module %s: view %s has unknown nav %r; expected a known agenda/slug" %
                                      (name, v["id"], nav))
                view["nav"] = nav
            views.append(view)
        api = [p for p in m.get("api_prefixes", [])]
        for p in api:
            if not re.fullmatch(r"/api/v1/%s(/.*)?" % re.escape(name.replace("_", "-")), str(p)):
                raise ConfigError("module %s: api prefix %s is outside /api/v1/%s/" % (name, p, name.replace("_", "-")))
        for loc in self.cfg["locales"]:
            path = os.path.join(root, "i18n", loc + ".json")
            cat = self._read_json(path)
            for k, v in cat.items():
                if not k.startswith(name + "."):
                    raise ConfigError("module %s: catalogue key %s must start with %s." % (name, k, name))
                if k in self.catalog[loc]:
                    raise ConfigError("module %s: catalogue key %s collides" % (name, k))
                self.catalog[loc][k] = v
        manifest = {"id": name, "version": str(m.get("version", "0"))[:20], "title_key": m.get("title_key", name + ".title"),
                    "scripts": scripts, "styles": styles, "views": views, "api_prefixes": api}
        self.modules.append(manifest)

    def _check_catalogues(self):
        keys = {loc: set(c) for loc, c in self.catalog.items()}
        base = keys[self.cfg["default_locale"]]
        for loc, ks in keys.items():
            missing = sorted(base - ks)
            extra = sorted(ks - base)
            if missing or extra:
                raise ConfigError("catalogue %s differs from %s: missing %s, extra %s" % (loc, self.cfg["default_locale"], missing[:5], extra[:5]))
            for k, v in self.catalog[loc].items():
                if not isinstance(v, str) or not v.strip():
                    raise ConfigError("catalogue %s: %s is empty" % (loc, k))

    def _render_index(self):
        """index.html of static/ with the theme and module files filled in. The template has exactly one marker each."""
        tpl = self.files.get("static/index.html")
        if tpl is None:
            raise ConfigError("static/index.html is missing")
        html = tpl[0].decode("utf-8")
        bp = self.cfg["base_path"]

        def tags(kind, urls):
            if kind == "css":
                return "".join('<link rel="stylesheet" href="%s%s">' % (bp, u) for u in urls)
            if kind == "head":
                return "".join('<script src="%s%s"></script>' % (bp, u) for u in urls)
            return "".join('<script type="module" src="%s%s"></script>' % (bp, u) for u in urls)
        theme_url = "%sstatic/theme/%s/" % (bp, self.cfg["theme"])
        for m in re.finditer(r"<!--FRAGMENT:([a-z_]{1,40})-->", html):
            rel = self.theme["fragments"].get(m.group(1))
            if rel is not None and "static/theme/%s/%s" % (self.cfg["theme"], rel) not in self.files:
                raise ConfigError("theme fragment %s is missing" % rel)
        def frag(m):
            rel = self.theme["fragments"].get(m.group(1))
            if rel is None:
                return ""
            data = self.files["static/theme/%s/%s" % (self.cfg["theme"], rel)][0].decode("utf-8")
            return data.replace("{{THEME}}", theme_url).replace("{{BASE}}", bp)
        html = re.sub(r"<!--FRAGMENT:([a-z_]{1,40})-->", frag, html)
        mod_css = [u for m in self.modules for u in m["styles"]]
        mod_js = [u for m in self.modules for u in m["scripts"]]
        for marker, value in (("<!--THEME_HEAD_SCRIPTS-->", tags("head", self.theme["head_scripts"])),
                              ("<!--THEME_STYLES-->", tags("css", self.theme["styles"])),
                              ("<!--MODULE_STYLES-->", tags("css", mod_css)),
                              ("<!--THEME_SCRIPTS-->", tags("js", self.theme["scripts"])),
                              ("<!--MODULE_SCRIPTS-->", tags("js", mod_js)),
                              ("{{BASE}}", bp)):
            if marker != "{{BASE}}" and html.count(marker) != 1:
                raise ConfigError("static/index.html must contain %s exactly once" % marker)
            html = html.replace(marker, value)
        if not ATTRIBUTION_FOOTER.search(html):
            raise ConfigError("static/index.html must show the attribution in its footer (ADDITIONAL-TERMS.md)")
        return html.encode("utf-8")


# ------------------------------------------------------------------ OpenID Connect

class Oidc:
    def __init__(self, c):
        self.c = c
        self.issuer = c["issuer"].rstrip("/")
        self.algs = [a for a in c.get("algorithms", ["RS256"]) if a in ALLOWED_ALGS]
        self.lock = threading.Lock()
        self.meta, self.meta_at = None, 0.0
        self.keys, self.keys_at, self.keys_try = {}, 0.0, -1e9
        self.ctx = ssl.create_default_context(cafile=c.get("ca_file") or None)

    def _get_json(self, url, data=None, timeout=8):
        headers = {"Accept": "application/json", "User-Agent": "nexus-console"}
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode("ascii")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
        try:
            with open_url(req, timeout, self.ctx if url.startswith("https") else None) as r:
                raw = r.read(1000001)
                status = r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(65537), e.code
        if len(raw) > 1000000:
            raise ValueError("answer too large")
        try:
            return status, json.loads(raw or b"{}")
        except ValueError:
            return status, {}

    def metadata(self):
        with self.lock:
            if self.meta and now() - self.meta_at < 3600:
                return self.meta
        st, m = self._get_json(self.issuer + "/.well-known/openid-configuration")
        if st != 200 or m.get("issuer", "").rstrip("/") != self.issuer:
            raise ValueError("discovery failed (%s)" % st)
        for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not str(m.get(k, "")).startswith(("https://", "http://" if self.c.get("allow_plain_http") else "https://")):
                raise ValueError("discovery: %s missing" % k)
        with self.lock:
            self.meta, self.meta_at = m, now()
        return m

    def key_for(self, kid):
        with self.lock:
            if kid in self.keys and now() - self.keys_at < 600:
                return self.keys[kid]
            fresh = now() - self.keys_try >= (2 if not self.keys else 30)
        if fresh:
            with self.lock:
                self.keys_try = now()
            st, js = self._get_json(self.metadata()["jwks_uri"])
            keys = {}
            for k in js.get("keys", []) if st == 200 else []:
                if isinstance(k, dict) and k.get("use") in (None, "sig") and k.get("kty") in ("RSA", "EC") and k.get("kid"):
                    try:
                        keys[k["kid"]] = (jwt.PyJWK(k), k.get("alg"))
                    except Exception:
                        continue
            if keys:
                with self.lock:
                    self.keys, self.keys_at = keys, now()
        with self.lock:
            return self.keys.get(kid)

    def verify(self, token, audience, nonce=None, typ=None):
        """Signature, issuer, audience, expiry; for the ID token also the nonce. Returns the claims."""
        if not isinstance(token, str) or len(token) > 16384:
            raise ValueError("token missing or too long")
        header = jwt.get_unverified_header(token)
        alg, kid = header.get("alg"), header.get("kid")
        if alg not in self.algs or not isinstance(kid, str):
            raise ValueError("unsupported token algorithm")
        found = self.key_for(kid)
        if found is None:
            raise ValueError("unknown signing key")
        key, key_alg = found
        if key_alg and key_alg != alg:
            raise ValueError("algorithm does not match the key")
        claims = jwt.decode(token, key.key, algorithms=[alg], audience=audience, issuer=self.issuer,
                            leeway=int(self.c.get("leeway_s", 30)), options={"require": ["exp", "iat", "iss", "sub"]})
        if nonce is not None and not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
            raise ValueError("nonce does not match")
        if typ is not None and claims.get("typ") is not None and str(claims["typ"]).lower() != typ:
            raise ValueError("wrong token type")
        return claims

    def roles(self, claims):
        out = set()
        for path in self.c.get("role_claims", ["realm_access.roles"]):
            v = claims
            for part in path.split("."):
                v = v.get(part) if isinstance(v, dict) else None
            if isinstance(v, list):
                out.update(str(x) for x in v)
        return out


# ------------------------------------------------------------------ sessions

class Sessions:
    def __init__(self, c):
        self.c = c
        self.lock = threading.Lock()
        self.items = {}     # session id hash -> dict
        self.pending = {}   # login state -> dict (10 minutes)

    @staticmethod
    def _h(sid):
        return hashlib.sha256(sid.encode("ascii", "replace")).hexdigest()

    MAX_PENDING, MAX_PENDING_PER_CLIENT = 50, 5

    def new_login(self, origin, back, client=""):
        """A new sign-in state, or None when the store is full or this client already has too many running sign-ins.
        Running sign-ins are never pushed out by new ones; states expire after 10 minutes."""
        state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        with self.lock:
            t = now()
            for k in [k for k, v in self.pending.items() if t - v["at"] > 600]:
                del self.pending[k]
            mine = sum(1 for v in self.pending.values() if v.get("client") == client)
            if len(self.pending) >= self.MAX_PENDING or mine >= self.MAX_PENDING_PER_CLIENT:
                return None
            self.pending[state] = {"nonce": nonce, "verifier": verifier, "origin": origin, "back": back, "at": t, "client": client}
        challenge = b64url(hashlib.sha256(verifier.encode("ascii")).digest())
        return state, nonce, challenge

    def take_login(self, state):
        with self.lock:
            p = self.pending.pop(state, None)
        if p is None or now() - p["at"] > 600:
            return None
        return p

    def create(self, data):
        sid = secrets.token_urlsafe(32)
        data.update(created=now(), last=now(), csrf=secrets.token_urlsafe(24))
        with self.lock:
            self._expire()
            while len(self.items) >= self.c["max_sessions"]:
                oldest = min(self.items, key=lambda k: self.items[k]["last"])
                del self.items[oldest]
            self.items[self._h(sid)] = data
        return sid, data

    def _expire(self):
        t = now()
        for k in [k for k, v in self.items.items() if t - v["last"] > self.c["idle_s"] or t - v["created"] > self.c["max_s"]]:
            del self.items[k]

    def get(self, sid):
        if not sid or len(sid) > 100:
            return None
        with self.lock:
            self._expire()
            s = self.items.get(self._h(sid))
            if s is not None:
                s["last"] = now()
            return s

    def drop(self, sid):
        with self.lock:
            return self.items.pop(self._h(sid or ""), None)


# ------------------------------------------------------------------ application

class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.bp = cfg["base_path"]
        self.assets = Assets(cfg)
        self.oidc = Oidc(cfg["oidc"])
        self.ceo_role = cfg["roles"]["ceo"]
        self.admin_roles = frozenset(cfg["roles"].get("admin", []))
        self.sessions = Sessions(cfg["session"])
        self.origins = [o.rstrip("/") for o in cfg["origins"]]
        # reverse proxies whose X-Nexus-Client header names the browser's address (exact addresses only)
        self.trusted_proxies = frozenset(norm_ip(p) for p in cfg.get("trusted_proxies", []))
        self.core = cfg["core"]["base_url"].rstrip("/")
        self.core_ctx = ssl.create_default_context(cafile=cfg["core"].get("ca_file") or None)
        self.cookie = cfg.get("cookie_name", "nexus_session")
        self.login_cookie = self.cookie + "_login"
        self.refresh_lock = threading.Lock()
        issuer = urllib.parse.urlsplit(cfg["oidc"]["issuer"])
        self.csp = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
                    "connect-src 'self'; manifest-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                    "form-action 'self' %s://%s" % (issuer.scheme, issuer.netloc))

    def navigation(self, ceo=False, admin=False):
        links = self.cfg["links"]
        nav = []
        if ceo:
            nav.append({"key": "nav.home", "href": self.bp, "external": False})
            for key, agenda in (("nav.nexus", "nexus"), ("nav.sales", "obchod"), ("nav.mail", "e-maily")):
                nav.append({"key": key, "href": self.bp + agenda + "/", "external": False, "agenda": agenda})
        elif "home_url" in links:
            nav.append({"key": "nav.home", "href": links["home_url"], "external": True})
        if "home_url" in links:
            nav.append({"key": "nav.client_zone", "href": links["home_url"], "external": True})
        if admin and "admin_url" in links:
            nav.append({"key": "nav.admin", "href": links["admin_url"], "external": True})
        return nav

    def origin_of(self, headers, tls):
        """The origin the browser used, only if it is one of the configured origins (no host header injection)."""
        host = headers.get("Host", "")
        cand = ("https://" if tls or self.cfg.get("behind_tls_proxy") else "http://") + host
        return cand if cand in self.origins else None

    def access_token(self, s):
        """The session's access token, refreshed when it expires within 30 s. None when the session is no longer valid."""
        if s.get("exp", 0) - now() > 30:
            return s["access_token"]
        with self.refresh_lock:
            if s.get("exp", 0) - now() > 30:
                return s["access_token"]
            if not s.get("refresh_token"):
                return None
            try:
                st, tok = self.oidc._get_json(self.oidc.metadata()["token_endpoint"], {
                    "grant_type": "refresh_token", "refresh_token": s["refresh_token"], "client_id": self.cfg["oidc"]["client_id"]})
                if st != 200 or not tok.get("access_token"):
                    return None
                claims = self.oidc.verify(tok["access_token"], self.cfg["oidc"].get("access_audience", "nexus-core"), typ="bearer")
                roles = self.oidc.roles(claims)
                if self.ceo_role not in roles:
                    return None
                s.update(access_token=tok["access_token"], refresh_token=tok.get("refresh_token", s["refresh_token"]),
                         exp=float(claims["exp"]), admin=not self.admin_roles.isdisjoint(roles))
                return s["access_token"]
            except Exception as e:
                log("warning", "refresh_failed", error=type(e).__name__)
                return None


class Handler(http.server.BaseHTTPRequestHandler):
    app = None
    server_version = "nexus-console"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, fmt, *args):
        pass

    # ---- responses
    def headers_common(self, ctype, cache="no-store"):
        a = self.app
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Security-Policy", a.csp)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        if self.is_tls() or a.cfg.get("behind_tls_proxy"):
            self.send_header("Strict-Transport-Security", "max-age=31536000")

    def client_ip(self):
        """The address the sign-in limit counts. It is the connection's peer, unless the peer is one of the configured
        trusted proxies: then it is the single address that proxy put in X-Nexus-Client. From any other peer the
        header is ignored. None when a trusted proxy sent no valid address, which means the proxy is misconfigured."""
        peer = norm_ip(self.client_address[0]) if self.client_address else None
        if peer is None or peer not in self.app.trusted_proxies:
            return peer or ""
        vals = self.headers.get_all(CLIENT_HEADER) or []
        if len(vals) != 1:
            return None
        return norm_ip(vals[0])

    def is_tls(self):
        return isinstance(self.connection, ssl.SSLSocket)

    def send_body(self, status, body, ctype, cache="no-store", extra=None):
        self.send_response(status)
        self.headers_common(ctype, cache)
        for k, v in (extra or []):
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.status_sent = status

    def send_json(self, status, obj, extra=None):
        self.send_body(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", extra=extra)

    def error_json(self, status, code, detail=""):
        self.send_json(status, {"error": {"code": code, "message_key": "error." + code, "detail": detail[:200],
                                          "request_id": self.rid, "retryable": status in (429, 502, 503, 504)}})

    def redirect(self, url, extra=None):
        self.send_response(302)
        self.headers_common("text/plain; charset=utf-8")
        self.send_header("Location", url)
        for k, v in (extra or []):
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()
        self.status_sent = 302

    def cookie_header(self, name, value, max_age, samesite):
        secure = "; Secure" if (self.is_tls() or self.app.cfg.get("behind_tls_proxy")) else ""
        return ("Set-Cookie", "%s=%s; Path=%s; Max-Age=%d; HttpOnly; SameSite=%s%s" % (name, value, self.app.bp, max_age, samesite, secure))

    def cookies(self):
        out = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                out.setdefault(k, v)
        return out

    def session(self):
        sid = self.cookies().get(self.app.cookie)
        return sid, self.app.sessions.get(sid)

    # ---- methods
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def refuse(self):
        self.rid = secrets.token_hex(8)
        self.status_sent = 405
        body = json.dumps({"error": {"code": "method_not_allowed", "message_key": "error.method_not_allowed", "detail": "",
                                     "request_id": self.rid, "retryable": False}}).encode("utf-8")
        self.send_response(405)
        self.headers_common("application/json; charset=utf-8")
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = do_CONNECT = refuse

    def framing_problem(self):
        """Ambiguous message framing is refused before any routing (request smuggling, unread bodies)."""
        if self.headers.get_all("Transfer-Encoding"):
            return 501, "invalid_request", "Transfer-Encoding is not supported"
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) > 1:
            return 400, "invalid_request", "more than one Content-Length"
        if lengths:
            v = lengths[0].strip(" \t")
            if not CONTENT_LENGTH.fullmatch(v):  # ASCII digits only (str.isdigit also takes other scripts)
                return 400, "invalid_request", "invalid Content-Length"
            self.body_length = int(v)
        return None

    def dispatch(self, method):
        a = self.app
        rin = self.headers.get("X-Request-Id") or ""
        self.rid = rin if REQUEST_ID.match(rin) else secrets.token_hex(8)
        self.status_sent = 500
        t0 = time.monotonic()
        path = "?"
        try:
            self.body_length = 0
            bad = self.framing_problem()
            if bad:
                self.close_connection = True
                return self.error_json(bad[0], bad[1], bad[2])
            if self.body_length:  # only logout reads a body: a connection that carried one is never reused
                self.close_connection = True
            if len(self.path) > 2048:
                self.close_connection = True
                return self.error_json(414, "invalid_request", "address too long")
            parts = urllib.parse.urlsplit(self.path)
            path = parts.path
            if method != "POST" and self.body_length:
                self.close_connection = True
                return self.error_json(413, "payload_too_large", "GET requests carry no body")
            if path == a.bp.rstrip("/"):
                return self.redirect(a.bp)
            if not path.startswith(a.bp):
                return self.error_json(404, "not_found")
            sub = path[len(a.bp):]
            if method == "POST":
                if sub == "logout":
                    return self.logout()
                return self.refuse()
            if sub == "login":
                return self.login(parts.query)
            if sub == "callback":
                return self.callback(parts.query)
            if sub == "session":
                return self.session_info()
            if sub == "healthz":
                return self.send_json(200, {"status": "ok", "version": CONSOLE_VERSION})
            if sub.startswith("api/v1/"):
                return self.proxy("/" + sub, parts.query)
            return self.static(sub)
        except Exception as e:  # never a stack trace to the browser
            log("error", "request_failed", error=type(e).__name__, request_id=self.rid)
            try:
                self.error_json(500, "internal_error", "")
            except Exception:
                pass
        finally:
            log("info", "request", method=method, path=path[:120], status=self.status_sent, request_id=self.rid,
                ms=int((time.monotonic() - t0) * 1000))

    # ---- static files
    def static(self, sub):
        a = self.app
        if sub and not STATIC_PATH.match(sub) or ".." in sub:
            return self.error_json(404, "not_found")
        if sub in NAV_ROUTES or sub == "static/index.html":
            sub = ""
        f = a.assets.files.get(sub)
        if f is None:
            return self.error_json(404, "not_found")
        data, ctype, etag = f
        cache = "no-cache" if sub in ("", "index.html", "config.json") or sub.startswith("i18n/") else "public, max-age=3600"
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.headers_common(ctype, cache)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.status_sent = 304
            return
        self.send_body(200, data, ctype, cache, extra=[("ETag", etag)])

    # ---- sign-in
    def login(self, query):
        a = self.app
        origin = a.origin_of(self.headers, self.is_tls())
        if origin is None:
            return self.error_json(400, "invalid_request", "unknown origin")
        client = self.client_ip()
        if client is None:
            log("warning", "proxy_client_missing")
            return self.error_json(400, "invalid_request", "the proxy did not name the client")
        try:
            meta = a.oidc.metadata()
        except Exception as e:
            log("warning", "discovery_failed", error=type(e).__name__)
            return self.error_json(503, "dependency_down", "identity provider unreachable")
        params = urllib.parse.parse_qs(query)
        back = params.get("return_to", [a.bp])[0]
        path = back.partition("?")[0]
        if (not path.startswith(a.bp) or (path != a.bp and path[len(a.bp):] not in NAV_ROUTES)
                or re.search(r"[\x00-\x20\x7f#\\]", back)):
            back = a.bp
        got = a.sessions.new_login(origin, back, client)
        if got is None:
            log("warning", "login_states_full")
            return self.error_json(429, "rate_limited", "too many sign-ins in progress, try again in a few minutes")
        state, nonce, challenge = got
        q = {"response_type": "code", "client_id": a.cfg["oidc"]["client_id"], "redirect_uri": origin + a.bp + "callback",
             "scope": a.cfg["oidc"].get("scope", "openid"), "state": state, "nonce": nonce,
             "code_challenge": challenge, "code_challenge_method": "S256"}
        loc = params.get("lang", [""])[0]
        if loc in a.cfg["locales"]:
            q["ui_locales"] = loc
        sep = "&" if "?" in meta["authorization_endpoint"] else "?"
        self.redirect(meta["authorization_endpoint"] + sep + urllib.parse.urlencode(q),
                      extra=[self.cookie_header(a.login_cookie, state, 600, "Lax")])

    def callback(self, query):
        a = self.app
        q = urllib.parse.parse_qs(query, max_num_fields=10)
        state = q.get("state", [""])[0]
        clear = self.cookie_header(a.login_cookie, "", 0, "Lax")
        if not state or not hmac.compare_digest(self.cookies().get(a.login_cookie, ""), state):
            return self.page(400, "error.login_state", extra=[clear])
        pend = a.sessions.take_login(state)
        if pend is None:
            return self.page(400, "error.login_state", extra=[clear])
        if q.get("error"):
            return self.page(403, "error.login_refused", extra=[clear])
        code = q.get("code", [""])[0]
        if not code or len(code) > 2048:
            return self.page(400, "error.login_state", extra=[clear])
        oc = a.cfg["oidc"]
        try:
            st, tok = a.oidc._get_json(a.oidc.metadata()["token_endpoint"], {
                "grant_type": "authorization_code", "code": code, "redirect_uri": pend["origin"] + a.bp + "callback",
                "client_id": oc["client_id"], "code_verifier": pend["verifier"]})
            if st != 200 or not tok.get("access_token") or not tok.get("id_token"):
                log("warning", "token_exchange_failed", status=st, error=str(tok.get("error", ""))[:40])
                return self.page(502, "error.login_failed", extra=[clear])
            idc = a.oidc.verify(tok["id_token"], oc["client_id"], nonce=pend["nonce"])
            acc = a.oidc.verify(tok["access_token"], oc.get("access_audience", "nexus-core"), typ="bearer")
        except Exception as e:
            log("warning", "login_failed", error=type(e).__name__)
            return self.page(502, "error.login_failed", extra=[clear])
        if acc.get("sub") != idc.get("sub") or acc.get("azp") not in (None, oc["client_id"]):
            return self.page(403, "error.login_failed", extra=[clear])
        roles = a.oidc.roles(acc)
        admin = not a.admin_roles.isdisjoint(roles)
        if a.ceo_role not in roles:
            log("info", "login_denied", actor=subject_ref(acc.get("sub")), reason="role_missing")
            return self.page(403, "error.no_access", extra=[clear], navigation=a.navigation(admin=admin))
        name = str(idc.get("given_name") or idc.get("name") or idc.get("preferred_username") or "")[:60]
        claim = idc.get("locale")
        locale = claim.partition("-")[0].lower() if isinstance(claim, str) else None
        sid, s = a.sessions.create({"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token"),
                                    "exp": float(acc["exp"]), "name": name, "admin": admin,
                                    "locale": locale if locale in a.cfg["locales"] else None,
                                    "actor": subject_ref(acc.get("sub")), "acr": str(acc.get("acr", ""))[:8]})
        log("info", "login", actor=s["actor"])
        # a page that moves on by itself: the strict session cookie is then sent, because the next request starts here
        self.page(200, "login.done", extra=[clear, self.cookie_header(a.cookie, sid, a.cfg["session"]["max_s"], "Strict")],
                  refresh=pend["back"])

    def page(self, status, key, extra=None, refresh=None, navigation=None):
        """A tiny page for sign-in results, in the default language; the text comes from the catalogue."""
        a = self.app
        cat = a.assets.catalog[a.cfg["default_locale"]]
        text = cat.get(key, key)
        back = cat.get("login.back", "")
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        css = "".join('<link rel="stylesheet" href="%s%s">' % (a.bp, u) for u in a.assets.theme["styles"])
        meta = '<meta http-equiv="refresh" content="0;url=%s">' % esc(refresh) if refresh else ""
        links = '<p><a class="nx-btn" href="%s">%s</a></p>' % (esc(refresh or a.bp), esc(back))
        script = ""
        if navigation:
            items = []
            for item in navigation:
                key = item["key"]
                label = esc(cat.get(key, key))
                icon = a.bp + NAV_SPRITE + "#" + NAV_ICONS[item.get("agenda", key)]
                items.append('<li><a class="nx-ctl nx-icon-control" href="%s" data-i18n-aria="%s" aria-label="%s">'
                             '<svg class="nx-nav-icon" aria-hidden="true" focusable="false"><use href="%s"></use></svg>'
                             '<span class="nx-nav-tooltip" role="tooltip">%s</span></a></li>' %
                             (esc(item["href"]), esc(key), label, esc(icon), label))
            links = '<nav class="nx-sections nx-message-nav" aria-label="%s"><ul class="nx-sections__list" role="list">%s</ul></nav>' % (
                esc(cat.get("nav.primary", "")), "".join(items))
            script = '<script type="module" src="%sstatic/app.js"></script>' % a.bp
        html = ('<!doctype html><html lang="%s" data-nx-theme-package="%s"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                '%s<title>REDIMO Nexus</title>%s<link rel="stylesheet" href="%sstatic/console.css"></head>'
                '<body class="nx-page"><main class="nx-message"><h1>REDIMO Nexus</h1><p>%s</p>%s</main>'
                '<footer class="nx-attribution"><p class="nx-attribution__text">%s</p></footer>%s</body></html>') % (
                    esc(a.cfg["default_locale"]), esc(a.assets.theme["name"]), meta, css, a.bp, esc(text), links, esc(ATTRIBUTION), script)
        self.send_body(status, html.encode("utf-8"), "text/html; charset=utf-8", extra=extra)

    def session_info(self):
        a = self.app
        sid, s = self.session()
        anonymous = {"authenticated": False, "login_url": a.bp + "login", "navigation": a.navigation()}
        if s is None:
            return self.send_json(200, anonymous)
        if a.access_token(s) is None:
            a.sessions.drop(sid)
            return self.send_json(200, {**anonymous, "reason": "expired"})
        info = {"authenticated": True, "name": s["name"], "csrf": s["csrf"], "acr": s["acr"],
                "navigation": a.navigation(ceo=True, admin=s.get("admin", False)),
                "expires_in": int(max(0, a.cfg["session"]["max_s"] - (now() - s["created"])))}
        if s.get("locale"):
            info["locale"] = s["locale"]
        self.send_json(200, info)

    def logout(self):
        a = self.app
        origin = self.headers.get("Origin", "")
        if origin.rstrip("/") not in a.origins or self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return self.error_json(403, "csrf", "cross-site request")
        sid, s = self.session()
        if s is None:  # nothing to end; the body is not read, so the connection is closed
            self.close_connection = True
            return self.redirect(a.bp, extra=[self.cookie_header(a.cookie, "", 0, "Strict")])
        length = self.body_length
        if length > 2048:
            self.close_connection = True
            return self.error_json(413, "payload_too_large")
        try:
            form = urllib.parse.parse_qs(self.rfile.read(length).decode("ascii", "replace"), max_num_fields=5) if length else {}
        except ValueError:  # more fields than allowed: refused, session and cookie stay as they are
            return self.error_json(400, "invalid_request", "the logout form is not valid")
        if not hmac.compare_digest(form.get("csrf", [""])[0].encode("utf-8", "replace"), s["csrf"].encode("ascii")):
            return self.error_json(403, "csrf", "the form token does not match")
        a.sessions.drop(sid)
        log("info", "logout", actor=s["actor"])
        try:
            meta = a.oidc.metadata()
            if meta.get("revocation_endpoint") and s.get("refresh_token"):
                a.oidc._get_json(meta["revocation_endpoint"], {"token": s["refresh_token"], "token_type_hint": "refresh_token",
                                                                "client_id": a.cfg["oidc"]["client_id"]}, timeout=4)
            end = meta.get("end_session_endpoint")
        except Exception:
            end = None
        dest = a.bp
        if end:
            # client_id and the registered return address only: the ID token never goes into a URL
            dest = end + ("&" if "?" in end else "?") + urllib.parse.urlencode({
                "client_id": a.cfg["oidc"]["client_id"], "post_logout_redirect_uri": origin.rstrip("/") + a.bp})
        self.redirect(dest, extra=[self.cookie_header(a.cookie, "", 0, "Strict")])

    # ---- Core API proxy
    def proxy(self, sub, query):
        a = self.app
        if not API_PATH.match(sub) or ".." in sub or len(query) > 1000:
            return self.error_json(404, "not_found")
        site = self.headers.get("Sec-Fetch-Site")
        if site not in (None, "same-origin") or self.headers.get("X-Nexus-Console") != "1":
            return self.error_json(403, "csrf", "the API answers only the console page")
        sid, s = self.session()
        if s is None:
            return self.error_json(401, "unauthenticated", "sign in again")
        token = a.access_token(s)
        if token is None:
            a.sessions.drop(sid)
            return self.error_json(401, "unauthenticated", "the session has expired")
        url = a.core + sub[len("/api/v1"):] + ("?" + query if query else "")
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json", "X-Request-Id": self.rid,
                   "User-Agent": "nexus-console"}
        inm = self.headers.get("If-None-Match")
        if inm and len(inm) < 100:
            headers["If-None-Match"] = inm
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with open_url(req, float(a.cfg["core"].get("timeout_s", 30)), a.core_ctx if url.startswith("https") else None) as r:
                status, body, rh = r.status, r.read(5000001), r.headers
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400 and e.code != 304:
                log("warning", "core_redirect_refused", status=e.code, request_id=self.rid)
                return self.error_json(502, "upstream_redirect", "the core answered with a redirect")
            status, body, rh = e.code, e.read(200001), e.headers
        except Exception as e:
            log("warning", "core_unreachable", error=type(e).__name__, request_id=self.rid)
            return self.error_json(503, "dependency_down", "the core does not answer")
        if len(body) > 5000000:
            return self.error_json(502, "upstream_too_large")
        extra = []
        for h in ("ETag", "Retry-After"):
            if rh.get(h):
                extra.append((h, rh[h]))
        if status == 304:
            self.send_response(304)
            self.headers_common("application/json; charset=utf-8")
            for k, v in extra:
                self.send_header(k, v)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.status_sent = 304
            return
        self.send_body(status, body, "application/json; charset=utf-8", extra=extra)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        log("warning", "connection_error", error=type(sys.exc_info()[1]).__name__)


def tls_contexts(cfg):
    """Same key handling as nexus-core: the key comes as PEM or base64:PEM in an environment variable, is removed from
    os.environ and handed to OpenSSL through an anonymous memory file, so it never lies on a disk."""
    keys = {}
    for l in cfg["listen"]:
        name = (l.get("tls") or {}).get("key_env")
        if name and name not in keys:
            keys[name] = os.environ.pop(name, "")
    out = []
    try:
        for l in cfg["listen"]:
            t = l.get("tls")
            if not t:
                out.append(None)
                continue
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            if t.get("key_file"):
                try:
                    ctx.load_cert_chain(t["cert"], t["key_file"])
                except (OSError, ssl.SSLError) as e:
                    raise TlsSetupError("certificate or key file cannot be used (%s)" % type(e).__name__) from None
            else:
                raw = keys.get(t["key_env"], "").strip()
                if not raw:
                    raise TlsSetupError("variable %s is missing or empty" % t["key_env"])
                try:
                    data = base64.b64decode(raw[7:], validate=True) if raw.startswith("base64:") else raw.encode("ascii")
                except (ValueError, UnicodeEncodeError):
                    raise TlsSetupError("variable %s is not PEM or base64:PEM" % t["key_env"]) from None
                fd = os.memfd_create("nexus-console-tls-key", os.MFD_CLOEXEC)
                try:
                    view = memoryview(data)
                    while view:
                        view = view[os.write(fd, view):]
                    ctx.load_cert_chain(t["cert"], "/proc/self/fd/%d" % fd)
                except ssl.SSLError:
                    raise TlsSetupError("variable %s does not hold the key of the certificate" % t["key_env"]) from None
                except OSError as e:
                    raise TlsSetupError("certificate cannot be read (%s)" % (e.strerror or type(e).__name__)) from None
                finally:
                    os.close(fd)
                    data = view = None
            out.append(ctx)
    finally:
        keys.clear()
    return out


class TlsHandler(Handler):
    def setup(self):
        super().setup()

    def handle(self):
        if isinstance(self.connection, ssl.SSLSocket):
            try:
                self.connection.settimeout(10)
                self.connection.do_handshake()
                self.connection.settimeout(self.timeout)
            except (ssl.SSLError, OSError):
                return
        super().handle()


def serve(cfg):
    app = App(cfg)
    TlsHandler.app = app
    servers = []
    for l, ctx in zip(cfg["listen"], tls_contexts(cfg)):
        srv = Server((l["host"], l["port"]), TlsHandler)
        if ctx is not None:
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
        servers.append(srv)
    threads = [threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True) for s in servers]
    for t in threads:
        t.start()
    log("info", "started", version=CONSOLE_VERSION, release=app.assets.public_config["release"], modules=cfg["modules"],
        listen=["%s:%s%s" % (l["host"], l["port"], "/tls" if l.get("tls") else "") for l in cfg["listen"]])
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
    ap = argparse.ArgumentParser(description="nexus-console M1")
    ap.add_argument("--config", required=True, help="configuration file (JSON, no secrets)")
    ap.add_argument("--check", action="store_true", help="validate the configuration and the static files, then exit")
    a = ap.parse_args(argv)
    try:
        cfg, problems = load_config(a.config)
    except (OSError, ValueError) as e:
        log("error", "config", problem="cannot read the configuration (%s)" % type(e).__name__)
        return 2
    if not problems:
        try:
            Assets(cfg)
        except ConfigError as e:
            problems.append(str(e))
    if problems:
        for p in problems:
            log("error", "config", problem=p)
        return 2
    if a.check:
        log("info", "config_ok", path=a.config, modules=cfg["modules"], theme=cfg["theme"])
        return 0
    try:
        serve(cfg)
    except TlsSetupError as e:
        log("error", "tls_setup", problem=str(e))
        return EX_CONFIG
    return 0


if __name__ == "__main__":
    sys.exit(main())
