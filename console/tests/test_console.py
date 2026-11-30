# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unit tests of nexus-console without network access: a fake identity provider and a fake core run on the loopback
interface. Only synthetic values (example.org, 127.0.0.1)."""
from contextlib import contextmanager
from html.parser import HTMLParser
import http.client
import http.server
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import nexus_console as nc  # noqa: E402
from test_localization import LocalizationTests  # noqa: E402

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = "test-key-1"

AGENDA_ITEMS = {
    "nexus": (
        "prehlad", "rozhovory-a-ulohy", "organizacia", "zariadenia", "projekty", "schopnosti", "limity-a-platby",
        "pamat-a-znalosti", "zasady-a-pravidla", "kvalita-a-sulad", "bezpecnost", "prevadzka",
    ),
    "obchod": (
        "prehlad", "klienti", "prilezitosti", "ponuky", "objednavky-a-zmluvy", "faktury", "cenniky-a-sablony",
        "ekonomika-a-dane", "marketing", "pravo",
    ),
    "e-maily": (
        "prehlad", "dorucene", "na-schvalenie", "odoslane", "koncepty", "ucty-a-odosielatelia", "pravidla",
    ),
}
NAV_KEYS = ("nav.home", "nav.nexus", "nav.sales", "nav.mail", "nav.client_zone", "nav.admin")
PORTAL_LINKS = {
    "home_url": "https://id.example.org/zona/",
    "account_url": "https://id.example.org/ucet/",
    "admin_url": "https://id.example.org/sprava/",
}


def free_server(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class FakeIdp(http.server.BaseHTTPRequestHandler):
    issuer = None
    nonce = None
    locale = None
    roles = ["nexus-ceo"]
    aud = ["nexus-core"]
    token_calls = []

    def log_message(self, *a):
        pass

    def send(self, obj, status=200):
        b = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urllib.parse.urlsplit(self.path).path
        base = urllib.parse.urlsplit(self.issuer).path
        if p == base + "/.well-known/openid-configuration":
            root = self.issuer
            return self.send({"issuer": root, "authorization_endpoint": root + "/auth", "token_endpoint": root + "/token",
                              "jwks_uri": root + "/certs", "end_session_endpoint": root + "/logout"})
        if p == base + "/certs":
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
            jwk.update(kid=KID, use="sig", alg="RS256")
            return self.send({"keys": [jwk]})
        self.send({}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(n).decode())
        FakeIdp.token_calls.append(form)
        t = int(time.time())
        common = {"iss": self.issuer, "sub": "00000000-0000-4000-8000-000000000001", "iat": t, "exp": t + 300}
        profile = dict(common, aud="nexus-console", nonce=FakeIdp.nonce, given_name="Test")
        if FakeIdp.locale is not None:
            profile["locale"] = FakeIdp.locale
        idt = jwt.encode(profile, KEY, "RS256", headers={"kid": KID})
        acc = jwt.encode(dict(common, aud=FakeIdp.aud, azp="nexus-console", typ="Bearer", realm_access={"roles": FakeIdp.roles}),
                         KEY, "RS256", headers={"kid": KID})
        self.send({"access_token": acc, "id_token": idt, "refresh_token": "r-synthetic", "token_type": "Bearer"})


class FakeCore(http.server.BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        FakeCore.seen.append((self.command, self.path, self.headers.get("Authorization", "")))
        if self.path.startswith("/api/v1/moved"):
            self.send_response(302)
            self.send_header("Location", "http://192.0.2.99/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        b = json.dumps({"data": {"ok": True}, "meta": {}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("ETag", '"abc"')
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


class NavigationLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("data-i18n", "").startswith("nav."):
            self.links.append((attrs["data-i18n"], attrs["href"]))


class ConsoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.idp = free_server(FakeIdp)
        FakeIdp.issuer = "http://127.0.0.1:%d/realms/test" % cls.idp.server_port
        cls.core = free_server(FakeCore)
        cls.port = cls._free_port()
        cls.cfg_obj = {
            "base_path": "/nexus/", "listen": [{"host": "127.0.0.1", "port": cls.port}],
            "origins": ["http://127.0.0.1:%d" % cls.port], "allow_plain_http": True,
            "oidc": {"issuer": FakeIdp.issuer, "client_id": "nexus-console", "allow_plain_http": True},
            "core": {"base_url": "http://127.0.0.1:%d/api/v1" % cls.core.server_port}, "theme": "redimo",
        }
        cfg, problems = cls._load(cls.cfg_obj)
        assert not problems, problems
        cls.app = nc.App(cfg)
        nc.TlsHandler.app = cls.app
        cls.srv = nc.Server(("127.0.0.1", cls.port), nc.TlsHandler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.srv, cls.idp, cls.core):
            s.shutdown()
            s.server_close()

    @staticmethod
    def _free_port():
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    @staticmethod
    def _load(obj):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(obj, f)
        try:
            return nc.load_config(f.name)
        finally:
            os.unlink(f.name)

    @contextmanager
    def with_config(self, **overrides):
        cfg, problems = self._load(dict(self.cfg_obj, **overrides))
        self.assertEqual(problems, [])
        with mock.patch.object(nc.TlsHandler, "app", nc.App(cfg)):
            yield

    def req(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": "127.0.0.1:%d" % self.port}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def login(self, roles=("nexus-ceo",), return_to=None):
        FakeIdp.roles = list(roles)
        args = {"lang": "en"}
        if return_to is not None:
            args["return_to"] = return_to
        r, _ = self.req("GET", "/nexus/login?" + urllib.parse.urlencode(args))
        self.assertEqual(r.status, 302)
        loc = urllib.parse.urlsplit(r.getheader("Location"))
        q = urllib.parse.parse_qs(loc.query)
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["ui_locales"], ["en"])
        self.assertTrue(r.getheader("Set-Cookie").startswith("nexus_session_login="))
        self.assertIn("SameSite=Lax", r.getheader("Set-Cookie"))
        FakeIdp.nonce = q["nonce"][0]
        state = q["state"][0]
        r, body = self.req("GET", "/nexus/callback?state=%s&code=c-synthetic" % state, {"Cookie": "nexus_session_login=" + state})
        cookies = r.headers.get_all("Set-Cookie") or []
        sid = None
        for ck in cookies:
            m = re.match(r"nexus_session=([^;]+);", ck)
            if m and m.group(1):
                sid = m.group(1)
                self.assertIn("HttpOnly", ck)
                self.assertIn("SameSite=Strict", ck)
        return r, body, sid

    # ---- configuration and assets

    def test_config_rejects_secrets_and_plain_http(self):
        bad = dict(self.cfg_obj, client_secret="x")
        self.assertTrue(any("secret" in p for p in self._load(bad)[1]))
        bad = dict(self.cfg_obj, origins=["http://nexus.example.org"], allow_plain_http=False)
        self.assertTrue(any("not https" in p for p in self._load(bad)[1]))
        bad = dict(self.cfg_obj, core={"base_url": "http://192.0.2.5:1/api/v1"})
        self.assertTrue(any("loopback" in p for p in self._load(bad)[1]))
        bad = dict(self.cfg_obj, listen=[{"host": "192.0.2.10", "port": 8443}])
        self.assertTrue(any("needs tls" in p for p in self._load(bad)[1]))

    def test_identity_links_are_optional_and_public(self):
        r, body = self.req("GET", "/nexus/config.json")
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(body)["links"], {})

        prefix = "https://id.example.org/zona/"
        links = {
            "home_url": prefix.ljust(300, "a"),
            "account_url": "https://id.example.org/ucet/?lang=sk#profil",
            "admin_url": "https://id.example.org:8443/sprava/",
        }
        for expected in (links, {"home_url": links["home_url"]}):
            with self.subTest(keys=tuple(expected)):
                cfg, problems = self._load(dict(self.cfg_obj, links=expected))
                self.assertEqual(problems, [])
                assets = nc.Assets(cfg)
                self.assertEqual(json.loads(assets.files["config.json"][0])["links"], expected)

    def test_config_rejects_invalid_identity_links(self):
        for container in ([], None, "https://id.example.org/"):
            with self.subTest(container=container):
                _, problems = self._load(dict(self.cfg_obj, links=container))
                self.assertIn("links must be an object", problems)
        invalid = (
            None, False, 1, "", "/zona/", "//id.example.org/zona/",
            "http://id.example.org/zona/", "https:///zona/",
            "https://example.org:invalid/", "https://[example.org/",
            "https://[2001:db8::1]extra/", "https://id%2fexample.org/", "https://id|example.org/",
            "https://user@example.org/", "https://user:sample@example.org/",
            "https://@example.org/", "https://id.example.org/".ljust(301, "a"),
            "https://id.example.org/zona/\n", "https://id.example.org\\zona/",
        )
        for key in ("home_url", "account_url", "admin_url"):
            for value in invalid:
                with self.subTest(key=key, value=value):
                    _, problems = self._load(dict(self.cfg_obj, links={key: value}))
                    self.assertEqual(len(problems), 1)
                    self.assertTrue(problems[0].startswith("links.%s must be an HTTPS URL" % key))

    def test_ordered_agendas_are_public(self):
        response, body = self.req("GET", "/nexus/config.json")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(body)["navigation"], {agenda: list(items) for agenda, items in AGENDA_ITEMS.items()})

    def test_roles_config_is_optional_and_validated(self):
        cfg, problems = self._load(self.cfg_obj)
        self.assertEqual(problems, [])
        self.assertEqual(cfg["roles"]["ceo"], "nexus-ceo")
        for invalid in (
            [], None, {"ceo": None}, {"ceo": ""}, {"ceo": ["nexus-ceo"]},
            {"admin": None}, {"admin": "portal-admin"}, {"admin": [""]}, {"admin": [4]},
        ):
            with self.subTest(invalid=invalid):
                _, problems = self._load(dict(self.cfg_obj, roles=invalid))
                self.assertTrue(any("roles" in problem for problem in problems))

    def test_view_nav_is_optional_validated_and_public(self):
        name = "test_navigation"
        cfg, problems = self._load(dict(self.cfg_obj, modules=[name]))
        self.assertEqual(problems, [])
        with tempfile.TemporaryDirectory() as root, mock.patch.object(nc, "MODULES", root):
            locale_dir = os.path.join(root, name, "i18n")
            os.makedirs(locale_dir)
            for loc in cfg["locales"]:
                with open(os.path.join(locale_dir, loc + ".json"), "w", encoding="utf-8") as f:
                    json.dump({name + ".title": "Example"}, f)
            root_view = {"id": "root", "title_key": name + ".title"}
            views = [root_view]
            for agenda, items in AGENDA_ITEMS.items():
                for item in items:
                    views.append({"id": item.replace("-", "_") + "_" + agenda.replace("-", "_"),
                                  "title_key": name + ".title", "nav": f"{agenda}/{item}"})
            path = os.path.join(root, name, "module.json")

            def manifest(views):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"id": name, "views": views}, f)

            manifest(views)
            public = nc.Assets(cfg).public_config["modules"][0]
            self.assertEqual(public["id"], name)
            self.assertNotIn("nav", public["views"][0])
            self.assertEqual([view["nav"] for view in public["views"][1:]], [view["nav"] for view in views[1:]])
            for invalid in ("nexus/neznama", "email/prehlad", "nexus/prehlad/", "", None, [], {}):
                with self.subTest(invalid=invalid):
                    manifest([dict(root_view, nav=invalid)])
                    with self.assertRaisesRegex(nc.ConfigError, rf"module {name}.*\bnav\b"):
                        nc.Assets(cfg)

            manifest([dict(root_view, nav="nexus/neznama")])
            with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
                json.dump(cfg, f)
                f.flush()
                with mock.patch.object(nc, "serve") as serve, mock.patch.object(nc, "log") as log:
                    self.assertEqual(nc.main(["--config", f.name]), 2)
                    serve.assert_not_called()
                    self.assertIn("nexus/neznama", log.call_args.kwargs["problem"])

    def test_both_themes_build(self):
        for theme in ("redimo", "neutral"):
            cfg, problems = self._load(dict(self.cfg_obj, theme=theme))
            self.assertEqual(problems, [])
            a = nc.Assets(cfg)
            html = a.index.decode()
            self.assertIn(nc.ATTRIBUTION, html)
            for marker in ("<!--THEME_", "<!--MODULE_", "<!--FRAGMENT:", "{{BASE}}", "{{THEME}}"):
                self.assertNotIn(marker, html)
            self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)[^>]*>", "no inline script")

    def test_catalogues_match(self):
        cats = {}
        for loc in ("sk", "cs", "en"):
            with open(os.path.join(ROOT, "i18n", loc + ".json"), encoding="utf-8") as f:
                cats[loc] = json.load(f)
        self.assertEqual(set(cats["sk"]), set(cats["cs"]))
        self.assertEqual(set(cats["sk"]), set(cats["en"]))
        nav_keys = set(NAV_KEYS) | {f"nav.{agenda}.{item}" for agenda, items in AGENDA_ITEMS.items() for item in items}
        for loc, c in cats.items():
            self.assertEqual(sorted(key for key in nav_keys if not c.get(key, "").strip()), [], loc)
            for k, v in c.items():
                ph = set(re.findall(r"\{(\w+)\}", cats["sk"][k]))
                self.assertEqual(ph, set(re.findall(r"\{(\w+)\}", v)), "%s %s placeholders" % (loc, k))

    def test_every_used_key_exists(self):
        with open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        with open(os.path.join(ROOT, "static", "index.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(ROOT, "i18n", "sk.json"), encoding="utf-8") as f:
            cat = json.load(f)
        used = set(re.findall(r"\bt\(\"([a-z0-9_.]+)\"", js)) | set(re.findall(r"\bempty\(\"([a-z0-9_.]+)\"", js))
        used |= set(re.findall(r"key: \"([a-z0-9_.]+)\"", js))
        used |= set(re.findall(r"data-i18n(?:-aria|-placeholder)?=\"([a-z0-9_.]+)\"", html))
        used |= {"view." + v for v in ("tree", "devices", "projects", "skills")} | {"filter." + v for v in ("problems", "sleeping", "manual")}
        used |= {"bar." + v for v in ("limits", "payments", "incidents", "approvals", "to_classify", "conflicts")}
        used |= {"theme." + v for v in ("light", "dark", "hc", "system")} | {"lang." + v for v in ("sk", "cs", "en")}
        used |= {"error.login_state", "error.login_refused", "error.login_failed", "error.no_access", "login.done", "login.back"}
        used = {k for k in used if not k.endswith(".")}
        self.assertEqual(sorted(used - set(cat)), [])

    def test_page_script_is_read_only(self):
        with open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("eval(", js)
        self.assertNotIn("new Function", js)
        self.assertNotRegex(js, r"method:\s*\"(POST|PUT|PATCH|DELETE)\"")

    # ---- HTTP behaviour

    def test_static_and_headers(self):
        r, body = self.req("GET", "/nexus/")
        self.assertEqual(r.status, 200)
        csp = r.getheader("Content-Security-Policy")
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        self.assertIn(nc.ATTRIBUTION.encode(), body)
        r, _ = self.req("GET", "/nexus/static/../nexus_console.py")
        self.assertEqual(r.status, 404)
        r, _ = self.req("GET", "/nexus/static/app.js")
        self.assertEqual(r.status, 200)
        etag = r.getheader("ETag")
        r, _ = self.req("GET", "/nexus/static/app.js", {"If-None-Match": etag})
        self.assertEqual(r.status, 304)
        r, _ = self.req("GET", "/elsewhere")
        self.assertEqual(r.status, 404)

    def test_navigation_paths_serve_app_and_keep_headers(self):
        root, index = self.req("GET", "/nexus/")
        self.assertEqual(root.status, 200)
        headers = (
            "Content-Type", "Cache-Control", "Content-Security-Policy", "X-Content-Type-Options",
            "Referrer-Policy", "X-Frame-Options", "Cross-Origin-Opener-Policy", "ETag",
        )
        routes = [f"/nexus/{agenda}/" for agenda in AGENDA_ITEMS]
        routes += [f"/nexus/{agenda}/{item}/" for agenda, items in AGENDA_ITEMS.items() for item in items]
        for path in routes:
            with self.subTest(path=path):
                response, body = self.req("GET", path)
                self.assertEqual(response.status, 200)
                self.assertEqual(body, index)
                self.assertEqual([response.getheader(key) for key in headers], [root.getheader(key) for key in headers])
        for path in ("/nexus/nexus/neznama/", "/nexus/obchod/dorucene/", "/nexus/e-maily/dorucene/dalsie/", "/nexus/neznama/"):
            with self.subTest(path=path):
                response, _ = self.req("GET", path)
                self.assertEqual(response.status, 404)

    def test_agenda_route_at_root_base_path(self):
        with self.with_config(base_path="/"):
            root, index = self.req("GET", "/")
            response, body = self.req("GET", "/obchod/objednavky-a-zmluvy/")
            self.assertEqual((root.status, response.status), (200, 200))
            self.assertEqual(body, index)
            response, _ = self.req("GET", "/nexus/obchod/objednavky-a-zmluvy/")
            self.assertEqual(response.status, 404)

    def test_writes_are_refused(self):
        for m in ("PUT", "PATCH", "DELETE", "OPTIONS"):
            r, _ = self.req(m, "/nexus/api/v1/summary")
            self.assertEqual(r.status, 405, m)
        r, _ = self.req("POST", "/nexus/api/v1/summary", {"Content-Length": "0"})
        self.assertEqual(r.status, 405)

    def test_api_needs_session_and_console_header(self):
        r, _ = self.req("GET", "/nexus/api/v1/summary", {"X-Nexus-Console": "1"})
        self.assertEqual(r.status, 401)
        r, _ = self.req("GET", "/nexus/api/v1/summary")
        self.assertEqual(r.status, 403)
        r, _ = self.req("GET", "/nexus/api/v1/summary", {"X-Nexus-Console": "1", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r.status, 403)

    def test_login_with_unknown_host_is_refused(self):
        r, _ = self.req("GET", "/nexus/login", {"Host": "evil.example.org"})
        self.assertEqual(r.status, 400)

    def test_callback_without_state_cookie(self):
        r, _ = self.req("GET", "/nexus/callback?state=x&code=y")
        self.assertEqual(r.status, 400)

    def test_login_without_role_is_refused(self):
        r, body, sid = self.login(roles=["someone-else"])
        self.assertEqual(r.status, 403)
        self.assertIsNone(sid)
        self.assertIn(nc.ATTRIBUTION.encode(), body)

    def test_first_level_navigation_order_roles_and_addresses(self):
        expected = list(zip(NAV_KEYS, (
            "/nexus/", "/nexus/nexus/", "/nexus/obchod/", "/nexus/e-maily/", PORTAL_LINKS["home_url"], PORTAL_LINKS["admin_url"],
        )))
        portal = [(NAV_KEYS[i], PORTAL_LINKS["home_url"]) for i in (0, 4)]
        for admin_configured in (False, True):
            config_roles = {"ceo": "console-manager"}
            if admin_configured:
                config_roles["admin"] = ["portal-admin", "portal-owner"]
            with self.with_config(roles=config_roles, links=PORTAL_LINKS):
                response, body = self.req("GET", "/nexus/session")
                self.assertEqual(response.status, 200)
                anonymous = json.loads(body)
                self.assertFalse(anonymous["authenticated"])
                self.assertEqual([(item["key"], item["href"]) for item in anonymous["navigation"]], portal)
                self.assertTrue(all(item["external"] for item in anonymous["navigation"]))
                for roles, console, admin in (
                    (["console-manager", "portal-owner"], True, admin_configured),
                    (["console-manager"], True, False),
                    (["portal-admin"], False, admin_configured),
                    (["nexus-ceo"], False, False),
                ):
                    with self.subTest(roles=roles, admin_configured=admin_configured):
                        response, body, sid = self.login(roles=roles)
                        if console:
                            self.assertEqual(response.status, 200)
                            self.assertTrue(sid)
                            response, body = self.req("GET", "/nexus/session", {"Cookie": "nexus_session=" + sid})
                            self.assertEqual(response.status, 200)
                            session = json.loads(body)
                            self.assertTrue(session["authenticated"])
                            self.assertEqual([(item["key"], item["href"]) for item in session["navigation"]],
                                             expected if admin else expected[:-1])
                            self.assertEqual([item["external"] for item in session["navigation"]],
                                             [False] * 4 + [True] * (1 + admin))
                            self.assertEqual([item["agenda"] for item in session["navigation"][1:4]], list(AGENDA_ITEMS))
                        else:
                            self.assertEqual(response.status, 403)
                            self.assertIsNone(sid)
                            parser = NavigationLinks()
                            parser.feed(body.decode())
                            self.assertEqual(parser.links, portal + (expected[-1:] if admin else []))
                            response, _ = self.req("GET", "/nexus/api/v1/summary", {"X-Nexus-Console": "1"})
                            self.assertEqual(response.status, 401)

    def test_login_restores_only_valid_deep_links(self):
        for return_to, expected in (
            ("/nexus/nexus/limity-a-platby/", "/nexus/nexus/limity-a-platby/"),
            ("/nexus/e-maily/odoslane/", "/nexus/e-maily/odoslane/"),
            ("https://outside.example.org/nexus/nexus/prehlad/", "/nexus/"),
            ("/nexus/nexus/neznama/", "/nexus/"),
        ):
            with self.subTest(return_to=return_to):
                response, body, sid = self.login(return_to=return_to)
                self.assertEqual(response.status, 200)
                self.assertTrue(sid)
                self.assertIn(f'http-equiv="refresh" content="0;url={expected}"'.encode(), body)

    def test_navigation_roles_follow_access_token_refresh(self):
        with self.with_config(roles={"ceo": "console-manager", "admin": ["portal-admin"]}, links=PORTAL_LINKS):
            response, _, sid = self.login(roles=["console-manager", "portal-admin"])
            self.assertEqual(response.status, 200)
            self.assertTrue(sid)
            cookie = {"Cookie": "nexus_session=" + sid}
            response, body = self.req("GET", "/nexus/session", cookie)
            self.assertEqual(response.status, 200)
            self.assertIn("nav.admin", [item["key"] for item in json.loads(body)["navigation"]])

            session = nc.TlsHandler.app.sessions.get(sid)
            session["exp"] = 0
            FakeIdp.roles = ["console-manager"]
            response, body = self.req("GET", "/nexus/session", cookie)
            self.assertEqual(response.status, 200)
            self.assertTrue(json.loads(body)["authenticated"])
            self.assertNotIn("nav.admin", [item["key"] for item in json.loads(body)["navigation"]])

            session["exp"] = 0
            FakeIdp.roles = ["portal-admin"]
            response, body = self.req("GET", "/nexus/session", cookie)
            self.assertEqual(response.status, 200)
            self.assertFalse(json.loads(body)["authenticated"])
            response, _ = self.req("GET", "/nexus/api/v1/summary", dict(cookie, **{"X-Nexus-Console": "1"}))
            self.assertEqual(response.status, 401)

    def test_session_locale_uses_supported_identity_profile_locale(self):
        self.addCleanup(setattr, FakeIdp, "locale", FakeIdp.locale)
        for claim, expected in (("cs-CZ", "cs"), ("sk", "sk"), ("de-DE", None), (None, None)):
            with self.subTest(claim=claim):
                FakeIdp.locale = claim
                response, _, sid = self.login()
                self.assertEqual(response.status, 200)
                self.assertTrue(sid)
                response, body = self.req("GET", "/nexus/session", {"Cookie": "nexus_session=" + sid})
                self.assertEqual(response.status, 200)
                session = json.loads(body)
                self.assertTrue(session["authenticated"])
                self.assertEqual(session.get("locale"), expected)
                self.assertEqual("locale" in session, expected is not None)

    def test_full_flow(self):
        FakeIdp.token_calls.clear()
        r, body, sid = self.login()
        self.assertEqual(r.status, 200, body[:200])
        self.assertTrue(sid)
        self.assertIn(b'http-equiv="refresh"', body)
        call = FakeIdp.token_calls[-1]
        self.assertEqual(call["grant_type"], ["authorization_code"])
        self.assertTrue(call["code_verifier"][0])
        self.assertNotIn("client_secret", call)
        cookie = {"Cookie": "nexus_session=" + sid}
        r, body = self.req("GET", "/nexus/session", cookie)
        info = json.loads(body)
        self.assertTrue(info["authenticated"])
        self.assertNotIn("access_token", json.dumps(info))
        FakeCore.seen.clear()
        r, body = self.req("GET", "/nexus/api/v1/summary?x=1", dict(cookie, **{"X-Nexus-Console": "1"}))
        self.assertEqual(r.status, 200)
        self.assertEqual(FakeCore.seen[-1][0], "GET")
        self.assertEqual(FakeCore.seen[-1][1], "/api/v1/summary?x=1")
        self.assertTrue(FakeCore.seen[-1][2].startswith("Bearer "))
        self.assertEqual(r.getheader("ETag"), '"abc"')
        # a redirect from the core is never followed (the bearer token must not travel on)
        FakeCore.seen.clear()
        r, _ = self.req("GET", "/nexus/api/v1/moved", dict(cookie, **{"X-Nexus-Console": "1"}))
        self.assertEqual(r.status, 502)
        self.assertEqual(len(FakeCore.seen), 1)
        # logout: a foreign origin is refused, the right origin with the CSRF token ends the session
        r, _ = self.req("POST", "/nexus/logout", dict(cookie, Origin="https://evil.example.org", **{"Content-Length": "0"}))
        self.assertEqual(r.status, 403)
        # a wrong form token changes nothing: 403, no cookie, the session stays
        bad = "csrf=wrong"
        r, _ = self.req("POST", "/nexus/logout", dict(cookie, Origin="http://127.0.0.1:%d" % self.port,
                                                      **{"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(bad))}), bad)
        self.assertEqual(r.status, 403)
        self.assertIsNone(r.getheader("Set-Cookie"))
        r, body = self.req("GET", "/nexus/session", cookie)
        self.assertTrue(json.loads(body)["authenticated"])
        # too many form fields: 400 before the token check, no cookie, the session stays
        many = "&".join("f%d=1" % i for i in range(6)) + "&csrf=" + urllib.parse.quote(info["csrf"])
        r, _ = self.req("POST", "/nexus/logout", dict(cookie, Origin="http://127.0.0.1:%d" % self.port,
                                                      **{"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(many))}), many)
        self.assertEqual(r.status, 400)
        self.assertIsNone(r.getheader("Set-Cookie"))
        r, body = self.req("GET", "/nexus/session", cookie)
        self.assertTrue(json.loads(body)["authenticated"])
        form = "csrf=" + urllib.parse.quote(info["csrf"])
        r, _ = self.req("POST", "/nexus/logout", dict(cookie, Origin="http://127.0.0.1:%d" % self.port,
                                                      **{"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(form))}), form)
        self.assertEqual(r.status, 302)
        loc = r.getheader("Location")
        self.assertTrue(loc.startswith(FakeIdp.issuer + "/logout?"))
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
        self.assertEqual(set(q), {"client_id", "post_logout_redirect_uri"}, "no ID token in the logout address")
        r, body = self.req("GET", "/nexus/session", cookie)
        self.assertFalse(json.loads(body)["authenticated"])

    def raw(self, data):
        import socket
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(data)
        out = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            out += chunk
        s.close()
        return out

    def test_ambiguous_framing_is_refused_and_closed(self):
        host = ("Host: 127.0.0.1:%d\r\n" % self.port).encode()
        cases = [
            (b"GET /nexus/healthz HTTP/1.1\r\n" + host + b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n", b" 501 "),
            (b"GET /nexus/healthz HTTP/1.1\r\n" + host + b"Content-Length: 0\r\nContent-Length: 5\r\n\r\n", b" 400 "),
            (b"POST /nexus/logout HTTP/1.1\r\n" + host + b"Content-Length: -1\r\n\r\n", b" 400 "),
            (b"POST /nexus/logout HTTP/1.1\r\n" + host + b"Content-Length: 1e3\r\n\r\n", b" 400 "),
            # a digit of another script (str.isdigit accepts it, int() would raise): 400, closed
            (b"POST /nexus/logout HTTP/1.1\r\n" + host + b"Content-Length: \xb2\r\n\r\n", b" 400 "),
            (b"GET /nexus/healthz HTTP/1.1\r\n" + host + b"Content-Length: 4\r\n\r\nabcd", b" 413 "),
            # refused before the body is read (cross-site logout, unknown path): the connection still ends after one answer
            (b"POST /nexus/logout HTTP/1.1\r\n" + host + b"Content-Length: 4\r\n\r\nabcd", b" 403 "),
            (b"POST /elsewhere HTTP/1.1\r\n" + host + b"Content-Length: 4\r\n\r\nabcd", b" 404 "),
        ]
        for req, status in cases:
            out = self.raw(req)  # returns only when the server closes the connection
            self.assertIn(status, out.split(b"\r\n", 1)[0], req[:80])
            self.assertEqual(out.count(b"HTTP/1.1 "), 1, "one answer, then the connection is closed")

    def test_sign_in_states_are_not_pushed_out(self):
        pending = self.app.sessions.pending
        saved = dict(pending)
        try:
            for _ in range(nc.Sessions.MAX_PENDING_PER_CLIENT):
                self.assertIsNotNone(self.app.sessions.new_login("http://o", "/nexus/", "192.0.2.7"))
            self.assertIsNone(self.app.sessions.new_login("http://o", "/nexus/", "192.0.2.7"), "per-client limit")
            first = set(pending)
            while len(pending) < nc.Sessions.MAX_PENDING:
                pending["filler-%d" % len(pending)] = {"at": time.time(), "client": "x%d" % len(pending)}
            self.assertIsNone(self.app.sessions.new_login("http://o", "/nexus/", "192.0.2.8"), "full store refuses")
            self.assertTrue(first <= set(pending), "running sign-ins stay")
            r, _ = self.req("GET", "/nexus/login")
            self.assertEqual(r.status, 429)
        finally:
            pending.clear()
            pending.update(saved)

    def _login_client(self, headers=None):
        """One sign-in start; returns the status and the client the new sign-in state was counted for."""
        before = set(self.app.sessions.pending)
        r, _ = self.req("GET", "/nexus/login", headers)
        new = [v for k, v in self.app.sessions.pending.items() if k not in before]
        return r.status, (new[0]["client"] if new else None)

    def test_client_header_is_ignored_without_a_trusted_proxy(self):
        pending = self.app.sessions.pending
        saved = dict(pending)
        try:
            pending.clear()
            st, client = self._login_client({"X-Nexus-Client": "192.0.2.50"})
            self.assertEqual((st, client), (302, "127.0.0.1"), "an untrusted peer cannot choose its address")
        finally:
            pending.clear()
            pending.update(saved)

    def test_trusted_proxy_names_the_client(self):
        pending = self.app.sessions.pending
        saved, saved_tp = dict(pending), self.app.trusted_proxies
        self.app.trusted_proxies = frozenset({"127.0.0.1"})
        try:
            pending.clear()
            self.assertEqual(self._login_client({"X-Nexus-Client": "192.0.2.50"}), (302, "192.0.2.50"))
            self.assertEqual(self._login_client({"X-Nexus-Client": "::ffff:192.0.2.9"}), (302, "192.0.2.9"))
            self.assertEqual(self._login_client({"X-Nexus-Client": "2001:DB8::1"}), (302, "2001:db8::1"))
            pending.clear()
            forms = ("192.0.2.60", "::ffff:192.0.2.60")  # one client, two spellings: both count against one limit
            for i in range(nc.Sessions.MAX_PENDING_PER_CLIENT):
                self.assertEqual(self._login_client({"X-Nexus-Client": forms[i % 2]}), (302, "192.0.2.60"))
            for f in forms:
                self.assertEqual(self._login_client({"X-Nexus-Client": f})[0], 429, "the limit counts per client: " + f)
            self.assertEqual(self._login_client({"X-Nexus-Client": "192.0.2.61"}), (302, "192.0.2.61"),
                             "another client behind the same proxy can still sign in")
            pending.clear()
            for bad in ({}, {"X-Nexus-Client": "999.1.1.1"}, {"X-Nexus-Client": "192.0.2.0/24"},
                        {"X-Nexus-Client": "fe80::1%lo"}, {"X-Nexus-Client": "192.0.2.5, 192.0.2.6"},
                        {"X-Nexus-Client": ""}):
                self.assertEqual(self._login_client(bad), (400, None), bad)
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.putrequest("GET", "/nexus/login", skip_host=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port)
            c.putheader("X-Nexus-Client", "192.0.2.5")
            c.putheader("x-nexus-client", "192.0.2.6")  # header names are case-insensitive: still two headers
            c.endheaders()
            r = c.getresponse()
            r.read()
            c.close()
            self.assertEqual(r.status, 400, "two client headers are refused")
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.putrequest("GET", "/nexus/login", skip_host=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port)
            c.putheader("X-Nexus-Client", "192.0.2.5 ")  # trailing space is kept by the parser and refused
            c.endheaders()
            r = c.getresponse()
            r.read()
            c.close()
            self.assertEqual(r.status, 400, "an address with a trailing space is refused")
            self.assertEqual(len(pending), 0)
        finally:
            self.app.trusted_proxies = saved_tp
            pending.clear()
            pending.update(saved)

    def test_trusted_proxies_are_single_addresses(self):
        for bad in (["192.0.2.0/24"], ["proxy.example.org"], ["fe80::1%eth0"], "192.0.2.1", [""]):
            _, problems = self._load(dict(self.cfg_obj, trusted_proxies=bad))
            self.assertTrue(any("trusted_proxies" in p for p in problems), bad)
        cfg, problems = self._load(dict(self.cfg_obj, trusted_proxies=["192.0.2.1", "2001:db8::2"]))
        self.assertEqual(problems, [])
        self.assertEqual(nc.App(cfg).trusted_proxies, frozenset({"192.0.2.1", "2001:db8::2"}))
        cfg, problems = self._load(self.cfg_obj)
        self.assertEqual((problems, cfg["trusted_proxies"]), ([], []), "default: no proxy is trusted")

    def test_wrong_audience_is_refused(self):
        FakeIdp.aud = ["something-else"]
        try:
            r, _, sid = self.login()
            self.assertEqual(r.status, 502)
            self.assertIsNone(sid)
        finally:
            FakeIdp.aud = ["nexus-core"]


if __name__ == "__main__":
    unittest.main()
