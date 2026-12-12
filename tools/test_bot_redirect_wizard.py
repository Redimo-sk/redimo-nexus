# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""OAuth return addresses of the bot gateway in the console (2001291): the real bot_connect.py against a fake gateway
control socket that follows the contract of 2001161 (Grok Boti, e06a0ea7) with the source extension of me 419399:
redirect_stav / redirect_nastav, every address {adresa, zdroj: env | sprievodca}, revision over the union, the gateway's
own test (register, authorize S256, token) before it stores, bot_redirect_missing for a public grok-bot client.
Checks: empty list -> 409 bot_redirect_missing on create and refresh (B1 and mcp not stopped); an exact https
address saved only with a passed test; http, fragment, userinfo, '*', blanks, 2049 characters and duplicates refused
before the gateway; a failed test stores nothing (422); the node configuration's address shown with its source and
never removed by the wizard; a stale revision -> 409; 403; an older gateway (neznama-operacia) or an answer out of
contract hides only the wizard part; a success without the gateway's test or with another wizard list is refused.
Run: cd tools && python3 -B test_bot_redirect_wizard.py"""
import hashlib
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import bot_connect  # noqa: E402

LEVEL = "lvl_00000000000000aa"
CURSOR = "https://www.cursor.com/agents/mcp/oauth/callback"
GOOD = "https://bot.example.net/oauth/callback"


class Store:
    def __init__(self, kinds):
        self.kinds = kinds

    def cursor(self, **kw):
        store = self

        class Cur:
            def __enter__(self):
                self.rows = []
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, args=()):
                if "owner_console_bot_scope" in sql:
                    self.rows = [{"level_id": LEVEL, "level_name": "Boti"}]
                elif "owner_console_bot_directory" in sql:
                    self.rows = [{"name": n, "bot_type": t} for n, t in store.kinds.items()]
                else:
                    self.rows = [{"id": 1}]

            def fetchone(self):
                return self.rows[0] if self.rows else None

            def fetchall(self):
                return self.rows

            def nextset(self):
                return None

        return Cur()


def valid(uri):
    """The gateway's own rule (contract e06a0ea7), written separately from the console's."""
    if not isinstance(uri, str) or not uri.startswith("https://") or len(uri) > 2048:
        return False
    host = uri[8:].split("/")[0]
    return bool(host) and "@" not in host and "#" not in uri and "*" not in uri and \
        not any(c.isspace() or ord(c) < 32 for c in uri)


class Gateway:
    """Fake gateway: union of the node configuration (env) and the wizard part; the test fails for listed addresses."""

    def __init__(self, env=(), wizard=(), failing=(), old=False):
        self.env, self.wizard, self.failing, self.old = list(env), list(wizard), set(failing), old
        self.requests, self.override = [], None
        self.dir = tempfile.TemporaryDirectory(prefix="r2-redirect-")
        self.path = os.path.join(self.dir.name, "vlastnik.sock")
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(self.path)
        self.sock.listen(8)
        threading.Thread(target=self.serve, daemon=True).start()

    def union(self):
        rows = {u: "sprievodca" for u in self.wizard}
        rows.update({u: "env" for u in self.env})
        return [{"adresa": u, "zdroj": rows[u]} for u in sorted(rows)]

    def revision(self):
        return hashlib.sha256(json.dumps(self.union()).encode()).hexdigest()[:16]

    def state(self, **extra):
        return {"ok": True, "redirect": self.union(), "revizia": self.revision(), **extra}

    def answer(self, r):
        return self.override(r) if self.override else self.base(r)

    def base(self, r):
        op = r["op"]
        if r.get("za_uid") != 1000:
            return {"ok": False, "chyba": "nepovolene-uid"}
        if op == "stav":
            return {"ok": True, "verejna": "https://nexus.example.net", "pripojenia": []}
        if op.startswith("redirect_") and self.old:
            return {"ok": False, "chyba": "neznama-operacia"}
        if op == "redirect_stav":
            return self.state()
        if op == "redirect_nastav":
            uris = r["redirect"]
            if len(uris) > 5:
                return {"ok": False, "chyba": "vela-redirect"}
            for i, u in enumerate(uris):
                if not valid(u):
                    return {"ok": False, "chyba": "zly-redirect", "index": i}
            if r["revizia"] != self.revision():
                return {"ok": False, "chyba": "zmena-medzitym"}
            for i, u in enumerate(uris):
                if u not in self.wizard and u in self.failing:
                    return {"ok": False, "chyba": "skuska-neprela", "index": i}
            self.wizard = list(uris)
            return self.state(skuska="ok")
        if op in ("zaloz", "obnov"):
            if r.get("verejny_klient") and not self.union():
                return {"ok": False, "chyba": "bot_redirect_missing"}
            texts = [{"n": 1, "label": "Adresa", "secret": False, "value": "https://nexus.example.net/mcp"}]
            if op == "obnov":
                return {"ok": True, "nove": [{"pripojenie": "con_00000000000000b2", "generacia": 2,
                                              "plati_do": "2026-12-12T20:00:00+00:00", "texty": texts}]}
            if r["typ"] == "grok-nexus":
                return {"ok": True, "identita": r["meno"], "pripojenie": "con_00000000000000a1", "generacia": 1,
                        "stav": "spojene", "vnutorne": True}
            return {"ok": True, "identita": r["meno"], "pripojenie": "con_00000000000000a1", "generacia": 1,
                    "plati_do": "2026-12-12T20:00:00+00:00", "texty": texts}
        return {"ok": False, "chyba": "neznama-operacia"}

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn, conn.makefile("rb") as stream:
                request = json.loads(stream.readline())
                self.requests.append(request)
                conn.sendall(json.dumps(self.answer(request)).encode() + b"\n")

    def close(self):
        self.sock.close()
        self.dir.cleanup()


class RedirectWizard(unittest.TestCase):
    def gw(self, **kw):
        gw = Gateway(**kw)
        self.addCleanup(gw.close)
        patcher = mock.patch.object(bot_connect, "SOCKET", gw.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        return gw

    def post(self, data, kinds=None, uid=1000):
        return bot_connect.post(Store(kinds or {}), uid, dict(data, request_id=str(uuid.uuid4())))

    def get(self, kinds=None, uid=1000):
        return bot_connect.get(Store(kinds or {}), uid, "lang=sk")

    def create(self, kind, name="vonku"):
        return self.post({"action": "create", "type": kind, "name": name, "level_id": LEVEL})

    def save(self, uris, revision):
        return self.post({"action": "redirect", "uris": uris, "revision": revision})

    def test_default_is_no_address_and_grok_bot_needs_one(self):
        gw = self.gw()
        status, body = self.get()
        self.assertEqual((status, body["redirect"]["entries"]), (200, []))
        self.assertEqual(self.create("grok-bot"), (409, {"error": "bot_redirect_missing"}))
        self.assertEqual(self.create("grok-nexus", "iris")[0], 201)   # B1 never uses the address
        self.assertEqual(self.create("mcp")[0], 201)                 # no public OAuth client
        refresh = self.post({"action": "refresh", "connection_id": "con_00000000000000a1", "generation": 1},
                            kinds={"vonku": "grok-bot"})
        self.assertEqual(refresh, (409, {"error": "stale_generation"}))  # no row in stav: refused before obnov
        gw.override = lambda r: ({"ok": True, "verejna": "https://nexus.example.net", "pripojenia": [{
            "pripojenie": "con_00000000000000a1", "identita": "vonku", "uroven": "Boti", "stav": "spojene",
            "generacia": 1}]} if r["op"] == "stav" else gw.base(r))
        refresh = self.post({"action": "refresh", "connection_id": "con_00000000000000a1", "generation": 1},
                            kinds={"vonku": "grok-bot"})
        self.assertEqual(refresh, (409, {"error": "bot_redirect_missing"}))

    def test_exact_https_address_saved_only_after_the_gateway_test(self):
        gw = self.gw()
        revision = self.get()[1]["redirect"]["revision"]
        status, body = self.save([GOOD], revision)
        self.assertEqual(status, 200)
        self.assertEqual(body["test"], "passed")
        self.assertEqual(body["redirect"]["entries"], [{"uri": GOOD, "source": "wizard"}])
        self.assertEqual(gw.wizard, [GOOD])
        self.assertEqual(self.get()[1]["redirect"], body["redirect"])
        self.assertEqual(self.create("grok-bot")[0], 201)
        # removal: the wizard part without the address
        status, body = self.save([], body["redirect"]["revision"])
        self.assertEqual((status, body["redirect"]["entries"], gw.wizard), (200, [], []))

    def test_refused_before_the_gateway(self):
        gw = self.gw()
        revision = self.get()[1]["redirect"]["revision"]
        before = len(gw.requests)
        bad = ["http://bot.example.net/cb", GOOD + "#x", "https://user@bot.example.net/cb", "https://*.example.net/cb",
               "https://bot.example.net/c b", "https://bot.example.net/\x07", "https://bot.example.net/" + "a" * 2025,
               "https:///cb", "ftp://bot.example.net/cb", "", 7]
        self.assertEqual(len("https://bot.example.net/" + "a" * 2025), 2049)
        for uri in bad:
            self.assertEqual(self.save([uri], revision), (400, {"error": "invalid_redirect", "index": 0}), uri)
        self.assertEqual(self.save([GOOD, GOOD], revision), (400, {"error": "invalid_redirect", "index": 1}))
        many = ["https://bot.example.net/%d" % i for i in range(6)]
        self.assertEqual(self.save(many, revision), (400, {"error": "too_many_redirects"}))
        self.assertEqual(self.post({"action": "redirect", "uris": [GOOD], "revision": "x"}), (400, {}))
        self.assertEqual(self.post({"action": "redirect", "uris": [GOOD], "revision": revision, "extra": 1}), (400, {}))
        self.assertEqual(len(gw.requests), before)   # nothing reached the gateway
        self.assertEqual(gw.wizard, [])

    def test_gateway_proposal_passes_only_as_a_checked_different_address(self):
        # 2001344: navrh of zly-redirect (2001161) reaches the wizard only as a valid address other than the sent one.
        gw = self.gw()
        revision = self.get()[1]["redirect"]["revision"]
        sent = "https://bot.example.net"
        for navrh, passed in (("https://bot.example.net/", True), (sent, False), ("http://bot.example.net/", False),
                              ("https://bot.example.net/#x", False), (7, False), (None, False), ("", False),
                              ("https://bot.example.net/" + "a" * 2030, False)):
            answer = {"ok": False, "chyba": "zly-redirect", "index": 1}
            if navrh is not None:
                answer["navrh"] = navrh
            gw.override = lambda r, a=answer: a if r["op"] == "redirect_nastav" else gw.base(r)
            want = {"error": "invalid_redirect", "index": 1}
            if passed:
                want["navrh"] = navrh
            self.assertEqual(self.save([GOOD, sent], revision), (400, want), navrh)
        # navrh never comes with a failed test or other refusals
        gw.override = lambda r: ({"ok": False, "chyba": "skuska-neprela", "index": 0, "navrh": GOOD + "/"}
                                 if r["op"] == "redirect_nastav" else gw.base(r))
        self.assertEqual(self.save([GOOD], revision), (422, {"error": "redirect_test_failed", "index": 0}))
        self.assertEqual(gw.wizard, [])

    def test_failed_test_stores_nothing(self):
        gw = self.gw(failing=[GOOD])
        revision = self.get()[1]["redirect"]["revision"]
        self.assertEqual(self.save([GOOD], revision), (422, {"error": "redirect_test_failed", "index": 0}))
        self.assertEqual((gw.wizard, self.get()[1]["redirect"]["entries"]), ([], []))

    def test_node_configuration_address_shown_with_source_and_kept(self):
        gw = self.gw(env=[CURSOR])
        state = self.get()[1]["redirect"]
        self.assertEqual(state["entries"], [{"uri": CURSOR, "source": "env"}])
        self.assertEqual(self.create("grok-bot")[0], 201)   # the union is not empty
        status, body = self.save([GOOD], state["revision"])
        self.assertEqual(status, 200)
        self.assertEqual(body["redirect"]["entries"], [{"uri": GOOD, "source": "wizard"}, {"uri": CURSOR, "source": "env"}])
        status, body = self.save([], body["redirect"]["revision"])   # the wizard cannot remove the env address
        self.assertEqual(body["redirect"]["entries"], [{"uri": CURSOR, "source": "env"}])
        # the same address in both parts is listed once, as env
        status, body = self.save([CURSOR], body["redirect"]["revision"])
        self.assertEqual((status, body["redirect"]["entries"]), (200, [{"uri": CURSOR, "source": "env"}]))

    def test_stale_revision_and_owner_only(self):
        gw = self.gw()
        revision = self.get()[1]["redirect"]["revision"]
        gw.env.append(CURSOR)   # the node configuration changed meanwhile
        self.assertEqual(self.save([GOOD], revision), (409, {"error": "stale_revision"}))
        self.assertEqual(gw.wizard, [])
        self.assertEqual(self.post({"action": "redirect", "uris": [GOOD], "revision": "0" * 16}, uid=7), (403, {}))

    def test_older_or_broken_gateway_hides_only_the_wizard(self):
        self.gw(old=True)
        status, body = self.get()
        self.assertEqual((status, body["redirect"], body["bots"]), (200, None, []))
        gw = self.gw()
        for broken in ({"ok": True, "redirect": [GOOD], "revizia": "0" * 16},                       # no source
                       {"ok": True, "redirect": [{"adresa": "http://x.example", "zdroj": "env"}], "revizia": "0" * 16},
                       {"ok": True, "redirect": [], "revizia": "short"}):
            gw.override = lambda r, b=broken: b if r["op"] == "redirect_stav" else gw.base(r)
            status, body = self.get()
            self.assertEqual((status, body["redirect"]), (200, None), broken)
        gw.override = lambda r: {"ok": False, "chyba": "nepovolene-uid"}
        with self.assertRaises(bot_connect._Refused):
            self.get()

    def test_gateway_without_owner_is_not_a_refused_owner(self):
        gw = self.gw()
        revision = self.get()[1]["redirect"]["revision"]
        gw.override = lambda r: ({"ok": False, "chyba": "vlastnik-nenastaveny"} if r["op"] == "redirect_nastav"
                                 else gw.base(r))
        self.assertEqual(self.save([GOOD], revision), (409, {"error": "gateway_owner_missing"}))
        self.assertEqual(gw.wizard, [])

    def test_success_without_the_gateway_test_is_not_a_success(self):
        gw = self.gw()
        revision = self.get()[1]["redirect"]["revision"]
        gw.override = lambda r: ({**gw.state(), "redirect": [{"adresa": GOOD, "zdroj": "sprievodca"}]}
                                 if r["op"] == "redirect_nastav" else gw.base(r))
        with self.assertRaises(bot_connect.GatewayUnavailable):
            self.save([GOOD], revision)
        other = "https://other.example.net/cb"
        gw.override = lambda r: ({"ok": True, "skuska": "ok", "redirect": [{"adresa": other, "zdroj": "sprievodca"}],
                                  "revizia": "1" * 16} if r["op"] == "redirect_nastav" else gw.base(r))
        with self.assertRaises(bot_connect.GatewayUnavailable):
            self.save([GOOD], revision)
        gw.override = lambda r: ({"ok": False, "chyba": "skuska-neprela", "index": 3}
                                 if r["op"] == "redirect_nastav" else gw.base(r))
        with self.assertRaises(bot_connect.GatewayUnavailable):
            self.save([GOOD], revision)


if __name__ == "__main__":
    unittest.main(verbosity=1)
