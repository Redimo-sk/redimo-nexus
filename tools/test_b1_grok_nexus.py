# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""B1 "Grok v Nexuse" (grok-nexus): fast unit tests without root, systemd, MariaDB or network.

The real gateway code (brana_boti.py: control operations, internal connections, the B1 socket, grants, the real MCP
tool functions) runs against a small in-memory core that stands in only at the bridge boundary (_poziadavka_mosta).
The real console module (bot_connect.py) runs against a fake gateway socket and a fake store. The real launcher
(grok_nexus_spustac.Launcher) and the real bot process (grok_nexus_bot.py, as a child process) run with the model
replaced only at its boundary (grok_nexus_model.odpovedz). The full path with MariaDB, the bridge and the console is
tools/test-b1-grok-nexus.sh (disposable QA only).

Run: python3 -I tools/test_b1_grok_nexus.py --site <site-packages with mcp>   (memory capped at 2 GiB)
"""
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import resource
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
ROOT = Path(__file__).resolve().parents[1]
if "--site" in sys.argv:   # --site <site-packages with mcp> (the gateway's pinned wheels)
    i = sys.argv.index("--site")
    os.environ["B1_SITE"] = sys.argv[i + 1]
    del sys.argv[i:i + 2]
if os.environ.get("B1_SITE"):
    sys.path.insert(0, os.environ["B1_SITE"])
sys.path[:0] = [str(ROOT / "foundation"), str(ROOT / "brana-botov")]
WORK = tempfile.TemporaryDirectory(prefix="b1-unit-")
os.environ.update(NEXUS_BRANA_URL="", NEXUS_BRANA_BEZ_ADRESY="1", NEXUS_MOST_ULOZISKO="nexus",
                  NEXUS_BRANA_KONZOLA_UID="65534", NEXUS_BRANA_B1_SPUSTAC_UID="4242", NEXUS_BRANA_STAV=WORK.name,
                  NEXUS_BRANA_VLASTNIK_SOCK=WORK.name + "/vlastnik.sock", NEXUS_BRANA_B1_SOCK=WORK.name + "/b1.sock",
                  NEXUS_BRANA_MOST_TOKEN_SUBOR=WORK.name + "/most.token")
Path(WORK.name, "most.token").write_text("fixture-bridge-token-not-a-secret\n")

import brana_boti as brana  # noqa: E402
from ulozisko_brany import Ulozisko  # noqa: E402
import bot_connect  # noqa: E402
import grok_nexus_bot as runner  # noqa: E402
import grok_nexus_spustac as spustac  # noqa: E402

LEVEL = "lvl_00000000000000aa"
KONZOLA = {"uid": 1000, "cez": "konzola", "sluzba_uid": 65534, "gid": 65534, "pid": 1}


def run(coro):
    return asyncio.run(coro)


class Core:
    """In-memory stand-in for the Nexus core behind the bridge: identities, revocations, presence, messages, ACKs,
    idempotency. It enforces what the gateway relies on (revoked generation refused, inbox per identity and live
    connection, one answer per idempotency key)."""

    def __init__(self):
        self.ids, self.requests, self.revoked, self.presence = {}, {}, {}, {}
        self.messages, self.acks, self.idem, self.calls = [], set(), {}, []

    def post(self, to, text, sender="ceo"):
        mid = "msg_" + str(uuid.uuid4())
        self.messages.append({"id": mid, "agentId": sender, "sessionId": None, "projectId": "k7-skuska", "threadId": "k7-skuska",
                              "type": "update", "subject": None, "text": text, "replyToMessageId": None, "to": list(to),
                              "createdAt": "2026-12-09T12:%02d:00+00:00" % len(self.messages)})
        return mid

    def answers(self, mid):
        return [m for m in self.messages if m.get("replyToMessageId") == mid]

    async def __call__(self, metoda, cesta, hlavicky, telo=None, timeout=40):
        self.calls.append((metoda, cesta))
        if cesta == "/api/levels/authorize":
            name = telo.get("identity") or ""
            return {"allowed": True, "level": {"id": LEVEL, "name": "K7-skuska"}, "visible_level_ids": [LEVEL],
                    "identity": {"id": self.ids.get(name, "idt_ffffffffffffffff"), "name": name}}
        if cesta == "/api/bots/create":
            key = telo["request_id"]
            if key in self.requests:
                if self.requests[key] != (telo["name"], telo["type"]):
                    raise brana.MostOdmietol("request_conflict", 409)
                replayed = True
            else:
                if telo["name"] in self.ids:
                    raise brana.MostOdmietol("meno_obsadene", 409)
                self.requests[key] = (telo["name"], telo["type"])
                self.ids[telo["name"]] = "idt_%016x" % (len(self.ids) + 1)
                replayed = False
            return {"identity": {"id": self.ids[telo["name"]], "name": telo["name"]}, "level": {"id": LEVEL, "name": "K7-skuska"},
                    "replayed": replayed}
        if cesta == "/api/connections/revoke":
            self.revoked[telo["connection"]] = max(self.revoked.get(telo["connection"], 0), telo["revoked_generation"])
            return {"ok": True}
        name, aid = hlavicky["X-Nexus-Identity"], hlavicky["X-Nexus-Identity-Id"]
        cid, gen = hlavicky["X-Nexus-Pripojenie"], int(hlavicky["X-Nexus-Generacia"])
        if self.revoked.get(cid, 0) >= gen:
            raise brana.MostOdmietol("pripojenie_odvolane", 403)
        current = self.presence.get(aid)
        if current and current != (cid, gen) and self.revoked.get(current[0], 0) < current[1]:
            raise brana.MostOdmietol("zle_pripojenie", 403)
        if cesta == "/api/state":
            self.presence[aid] = (cid, gen)
            return {"agents": [], "projects": []}
        if self.presence.get(aid) != (cid, gen):
            raise brana.MostOdmietol("zle_pripojenie", 403)
        if cesta.startswith("/api/agents/"):
            mine = [m for m in self.messages if name in m["to"] and (name, m["id"]) not in self.acks]
            return {"messages": mine, "nextCursor": None, "nextCheckSeconds": 60}
        if cesta.endswith("/ack"):
            mid = cesta.split("/")[3]
            if not any(m["id"] == mid and name in m["to"] for m in self.messages):
                raise brana.MostOdmietol("nie_je_prijemca", 404)
            self.acks.add((name, mid))
            return {"ok": True}
        if metoda == "GET" and cesta.startswith("/api/messages/"):
            mid = cesta.split("/")[3]
            m = next((m for m in self.messages if m["id"] == mid and (name in m["to"] or m["agentId"] == name)), None)
            if m is None:
                raise brana.MostOdmietol("nenajdene", 404)
            return {"message": m}
        if metoda == "POST" and cesta == "/api/messages":
            key = hlavicky.get("Idempotency-Key")
            digest = hashlib.sha256(json.dumps(telo, sort_keys=True).encode()).hexdigest()
            if key and (aid, key) in self.idem:
                old, mid = self.idem[(aid, key)]
                if old != digest:
                    raise brana.MostOdmietol("konflikt_idempotencie", 409)
                return {"ok": True, "messageId": mid, "replayed": True}
            mid = self.post(telo["to"], telo["text"], sender=name)
            self.messages[-1]["replyToMessageId"] = telo.get("replyToMessageId")
            if key:
                self.idem[(aid, key)] = (digest, mid)
            return {"ok": True, "messageId": mid, "replayed": False}
        raise brana.MostOdmietol("nenajdene", 404)


class GatewayB1(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(prefix="b1-gw-")
        brana.UL = Ulozisko(os.path.join(self.dir.name, "brana.sqlite"))
        self.core = Core()
        patcher = mock.patch.object(brana, "_poziadavka_mosta", self.core)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.dir.cleanup)

    def create(self, name, typ="grok-nexus", rid=None):
        return run(brana.riadenie_op({"op": "zaloz", "poziadavka": rid or str(uuid.uuid4()), "meno": name, "typ": typ,
                                      "uroven_id": LEVEL, "texty": "sk"}, dict(KONZOLA)))

    def op(self, **p):
        return run(brana.b1_op(p, {"uid": 4242, "cez": "spustac-b1"}))

    def tool(self, cid, gen, token, nazov, /, **args):
        return self.op(op="nastroj", pripojenie=cid, generacia=gen, token=token, nazov=nazov, args=args)

    def grant(self, cid, gen):
        return self.op(op="grant", pripojenie=cid, generacia=gen)["token"]

    def test_create_internal_connection_without_address(self):
        a = self.create("iris")
        self.assertTrue(a["ok"])
        self.assertEqual((a["stav"], a["generacia"], a["vnutorne"], a["jadro"]), ("spojene", 1, True, "oznamene"))
        self.assertNotIn("adresa", a)
        self.assertNotIn("texty", a)
        self.assertEqual(self.core.presence[a["identita_id"]], (a["pripojenie"], 1))
        listing = self.op(op="zoznam")["pripojenia"]
        self.assertEqual([(c["identita"], c["generacia"]) for c in listing], [("iris", 1)])
        state = run(brana.riadenie_op({"op": "stav"}, dict(KONZOLA)))
        self.assertEqual(state["verejna"], "")
        self.assertEqual(state["pripojenia"][0]["stav"], "spojene")
        self.assertTrue(state["pripojenia"][0]["vnutorne"])

    def test_repeated_request_id_creates_one_bot(self):
        rid = str(uuid.uuid4())
        a, b = self.create("iris", rid=rid), self.create("iris", rid=rid)
        self.assertTrue(b["uz_vydane"])
        self.assertEqual(a["pripojenie"], b["pripojenie"])
        self.assertEqual(len(self.op(op="zoznam")["pripojenia"]), 1)
        self.assertEqual(self.create("iris", rid=str(uuid.uuid4()))["chyba"], "meno-obsadene")

    def test_without_public_address_only_internal_bots(self):
        self.assertEqual(self.create("vonku", typ="mcp")["chyba"], "bez-adresy")
        self.assertEqual(self.create("vonku2", typ="grok-bot")["chyba"], "bez-adresy")

    def test_tools_with_own_grant_and_one_answer_per_message(self):
        a = self.create("iris")
        token = self.grant(a["pripojenie"], 1)
        self.assertTrue(self.tool(a["pripojenie"], 1, token, "bot_register", tag="nexus", name="Grok v Nexuse", dispatcher=True)["ok"])
        mid = self.core.post(["iris"], "Ahoj Iris")
        inbox = self.tool(a["pripojenie"], 1, token, "hub_inbox", limit=20, len_priame=True)["vysledok"]
        self.assertEqual([m["id"] for m in inbox["spravy"]], [mid])
        r = self.tool(a["pripojenie"], 1, token, "hub_reply", bot="nexus", message_id=mid, text="Ahoj", idempotency_key="b1-" + mid)
        self.assertTrue(r["ok"] and r["vysledok"]["ack_povodnej"])
        again = self.tool(a["pripojenie"], 1, token, "hub_reply", bot="nexus", message_id=mid, text="Ahoj", idempotency_key="b1-" + mid)
        self.assertTrue(again["vysledok"]["opakovane"])
        other = self.tool(a["pripojenie"], 1, token, "hub_reply", bot="nexus", message_id=mid, text="Iné", idempotency_key="b1-" + mid)
        self.assertEqual(other["chyba"], "konflikt_idempotencie")
        self.assertEqual(len(self.core.answers(mid)), 1)

    def test_bot_cannot_use_grant_of_other_bot(self):
        a, b = self.create("iris"), self.create("grok-bot-b")
        ta, tb = self.grant(a["pripojenie"], 1), self.grant(b["pripojenie"], 1)
        # B's grant presented for A's connection, A's grant for B's connection: both refused (the grant names its connection)
        self.assertEqual(self.tool(a["pripojenie"], 1, tb, "hub_inbox")["chyba"], "cudzi-grant")
        self.assertEqual(self.tool(b["pripojenie"], 1, ta, "hub_inbox")["chyba"], "cudzi-grant")
        self.assertEqual(self.tool(a["pripojenie"], 1, "x" * 43, "hub_inbox")["chyba"], "cudzi-grant")
        # A can name a message of B, but the core does not let A acknowledge it
        mid = self.core.post(["grok-bot-b"], "Len pre B")
        self.assertTrue(self.tool(a["pripojenie"], 1, ta, "bot_register", tag="nexus", name="x")["ok"])
        self.assertFalse(self.tool(a["pripojenie"], 1, ta, "hub_ack", bot="nexus", message_id=mid)["ok"])
        self.assertNotIn(("grok-bot-b", mid), self.core.acks)
        # only tools of the role bot-zakladny
        self.assertEqual(self.tool(a["pripojenie"], 1, ta, "task_create", bot="nexus")["chyba"], "nepovoleny-nastroj")
        self.assertEqual(self.tool(a["pripojenie"], 1, ta, "hub_send", bot="nexus")["chyba"], "nepovoleny-nastroj")

    def test_new_grant_replaces_old(self):
        a = self.create("iris")
        old, new = self.grant(a["pripojenie"], 1), self.grant(a["pripojenie"], 1)
        self.assertEqual(self.tool(a["pripojenie"], 1, old, "hub_inbox")["chyba"], "cudzi-grant")
        self.assertTrue(self.tool(a["pripojenie"], 1, new, "hub_inbox")["ok"])

    def test_revoke_one_bot_others_live_also_after_restart(self):
        a, b = self.create("iris"), self.create("grok-bot-b")
        ta, tb = self.grant(a["pripojenie"], 1), self.grant(b["pripojenie"], 1)
        down = run(brana.riadenie_op({"op": "odvolaj", "uroven": "K7-skuska", "identita": "iris", "pripojenie": a["pripojenie"],
                                      "generacia": 1}, dict(KONZOLA)))
        self.assertTrue(down["ok"])
        self.assertEqual(down["jadro"], "oznamene")
        self.assertEqual(self.tool(a["pripojenie"], 1, ta, "hub_inbox")["chyba"], "grant-neplati")
        self.assertEqual(self.op(op="grant", pripojenie=a["pripojenie"], generacia=2)["chyba"], "grant-neplati")
        mid = self.core.post(["grok-bot-b"], "Stále tu?")
        self.assertTrue(self.tool(b["pripojenie"], 1, tb, "bot_register", tag="nexus", name="x")["ok"])
        self.assertTrue(self.tool(b["pripojenie"], 1, tb, "hub_reply", bot="nexus", message_id=mid, text="Áno",
                                  idempotency_key="b1-" + mid)["ok"])
        # restart of the gateway: a new process opens the same state file
        brana.UL = Ulozisko(brana.UL.subor)
        self.assertEqual(self.tool(a["pripojenie"], 1, ta, "hub_inbox")["chyba"], "grant-neplati")
        self.assertTrue(self.tool(b["pripojenie"], 1, tb, "hub_inbox")["ok"])
        self.assertEqual([c["identita"] for c in self.op(op="zoznam")["pripojenia"]], ["grok-bot-b"])
        # refresh of iris: a new internal connection, live at once, generation +1 from the revoked one
        new = run(brana.riadenie_op({"op": "obnov", "uroven": "K7-skuska", "identita": "iris", "pripojenie": a["pripojenie"],
                                     "generacia": 2, "typ": "grok-nexus", "texty": None}, dict(KONZOLA)))
        self.assertTrue(new["ok"])
        n = new["nove"][0]
        self.assertEqual((n["generacia"], n["vnutorne"]), (3, True))
        self.assertNotIn("adresa", n)
        self.assertEqual(self.core.presence[a["identita_id"]], (n["pripojenie"], 3))
        t3 = self.grant(n["pripojenie"], 3)
        self.assertTrue(self.tool(n["pripojenie"], 3, t3, "hub_inbox")["ok"])
        self.assertEqual(self.tool(a["pripojenie"], 2, ta, "hub_inbox")["chyba"], "grant-neplati")

    def test_refresh_of_live_bot_needs_current_generation(self):
        a = self.create("iris")
        stale = run(brana.riadenie_op({"op": "obnov", "uroven": "K7-skuska", "identita": "iris", "pripojenie": a["pripojenie"],
                                       "generacia": 7, "typ": "grok-nexus"}, dict(KONZOLA)))
        self.assertEqual(stale["chyba"], "stara-generacia")
        live = run(brana.riadenie_op({"op": "obnov", "uroven": "K7-skuska", "identita": "iris", "pripojenie": a["pripojenie"],
                                      "generacia": 1, "typ": "grok-nexus"}, dict(KONZOLA)))
        self.assertEqual(live["nove"][0]["generacia"], 3)

    def test_socket_accepts_only_the_launcher_uid(self):
        async def scenario(uid):
            with mock.patch.object(brana, "B1_SPUSTAC_UID", uid):
                server = await brana.b1_server()
                try:
                    reader, writer = await asyncio.open_unix_connection(brana.B1_SOCK)
                    writer.write(b'{"op":"zoznam"}\n')
                    await writer.drain()
                    line = await reader.readline()
                    writer.close()
                    return json.loads(line), oct(os.stat(brana.B1_SOCK).st_mode & 0o777)
                finally:
                    server.close()
        refused, mode = run(scenario(os.getuid() + 1))
        self.assertEqual(refused, {"ok": False, "chyba": "nepovolene-uid"})
        self.assertEqual(mode, "0o600")
        accepted, _ = run(scenario(os.getuid()))
        self.assertEqual(accepted, {"ok": True, "pripojenia": []})


class FakeStore:
    """Console store: the two console views, owner_b1_* procedures from a table of answers."""

    class driver:
        class MySQLError(Exception):
            pass

    def __init__(self, kinds, status_rows=None, signal=None):
        self.kinds, self.status_rows, self.signal, self.calls = kinds, status_rows or [], signal, []

    def cursor(self, **kw):
        store = self

        class Cur:
            def __enter__(self):
                self.rows = []
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, args=()):
                store.calls.append((sql, args))
                if "owner_console_threads" in sql:
                    self.rows = [{"id": 1}]
                elif "owner_console_bot_scope" in sql:
                    self.rows = [{"level_id": LEVEL, "level_name": "K7-skuska"}]
                elif "owner_console_bot_directory" in sql:
                    self.rows = [{"name": n, "bot_type": t} for n, t in store.kinds.items()]
                elif sql.startswith("CALL owner_b1_status"):
                    self.rows = store.status_rows
                elif sql.startswith("CALL owner_b1_") and store.signal:
                    raise FakeStore.driver.MySQLError(1644, store.signal)
                elif sql.startswith("CALL owner_b1_profile_set"):
                    self.rows = [{"version": 2, "sha256": "0" * 64}]
                else:
                    self.rows = []

            def fetchone(self):
                return self.rows[0] if self.rows else None

            def fetchall(self):
                return self.rows

            def nextset(self):
                return None

        return Cur()


class FakeGateway:
    """The gateway control socket, answering from a function."""

    def __init__(self, answer):
        self.answer, self.requests = answer, []
        self.dir = tempfile.TemporaryDirectory(prefix="b1-cs-")
        self.path = os.path.join(self.dir.name, "vlastnik.sock")
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(self.path)
        self.sock.listen(8)
        threading.Thread(target=self.serve, daemon=True).start()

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


def row(name, stav="spojene", gen=1, cid="con_00000000000000a1"):
    return {"pripojenie": cid, "identita": name, "uroven": "K7-skuska", "stav": stav, "generacia": gen,
            "zalozene": "2026-12-09T12:00:00+00:00", "plati_do": None, "spojene": "2026-12-09T12:00:00+00:00",
            "posledne_volanie": None, "nahradene_cim": None}


class ConsoleB1(unittest.TestCase):
    def gateway(self, answer):
        gw = FakeGateway(answer)
        self.addCleanup(gw.close)
        patcher = mock.patch.object(bot_connect, "SOCKET", gw.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        return gw

    def test_types_list_three_languages_and_no_public_address_needed(self):
        for lang, label in (("sk", "Grok v Nexuse"), ("cs", "Grok v Nexusu"), ("en", "Grok in Nexus")):
            item = bot_connect.TYPES[lang][-1]
            self.assertEqual(item, {"id": "grok-nexus", "label": label, "needs_texts": False, "needs_public_address": False})
        self.assertEqual(set(bot_connect.B1_LIMIT), {"sk", "cs", "en"})
        for lang in ("sk", "cs", "en"):
            self.assertEqual(set(bot_connect.B1_LIMIT[lang]), set(bot_connect.B1_LIMIT["sk"]))

    def test_create_grok_nexus_without_public_address(self):
        def answer(r):
            if r["op"] == "stav":
                return {"ok": True, "verejna": "", "pripojenia": []}
            self.assertEqual((r["op"], r["typ"], r["texty"]), ("zaloz", "grok-nexus", None))
            return {"ok": True, "identita": r["meno"], "pripojenie": "con_00000000000000a1", "generacia": 1, "stav": "spojene",
                    "vnutorne": True, "plati_do": None}
        gw = self.gateway(answer)
        store = FakeStore({})
        status, body = bot_connect.post(store, 1000, {"action": "create", "request_id": str(uuid.uuid4()), "type": "grok-nexus",
                                                      "name": "iris", "level_id": LEVEL})
        self.assertEqual(status, 201)
        self.assertEqual(body, {"connection_id": "con_00000000000000a1", "generation": 1, "name": "iris", "type": "grok-nexus",
                                "state": "connected"})
        self.assertEqual([r["op"] for r in gw.requests], ["zaloz"])   # no public address check for a bot in Nexus
        status, body = bot_connect.post(store, 1000, {"action": "create", "request_id": str(uuid.uuid4()), "type": "mcp",
                                                      "name": "vonku", "level_id": LEVEL})
        self.assertEqual((status, body), (409, {"error": "no_public_address"}))

    def test_replay_returns_same_bot_without_texts_flag(self):
        self.gateway(lambda r: {"ok": True, "uz_vydane": True, "identita": "iris", "pripojenie": "con_00000000000000a1",
                                "generacia": 1, "stav": "spojene", "plati_do": None})
        status, body = bot_connect.post(FakeStore({}), 1000, {"action": "create", "request_id": str(uuid.uuid4()),
                                                              "type": "grok-nexus", "name": "iris", "level_id": LEVEL})
        self.assertEqual((status, body["state"]), (200, "connected"))
        self.assertNotIn("texts_already_issued", body)

    def test_refresh_and_disconnect_without_public_address(self):
        def answer(r):
            if r["op"] == "stav":
                return {"ok": True, "verejna": "", "pripojenia": [row("iris", "odvolane", 2)]}
            if r["op"] == "obnov":
                self.assertIsNone(r["texty"])
                return {"ok": True, "nove": [{"pripojenie": "con_00000000000000b2", "generacia": 3, "vnutorne": True}]}
            return {"ok": True, "jadro": "oznamene"}
        self.gateway(answer)
        store = FakeStore({"iris": "grok-nexus"})
        status, body = bot_connect.post(store, 1000, {"action": "refresh", "request_id": str(uuid.uuid4()),
                                                      "connection_id": "con_00000000000000a1", "generation": 2})
        self.assertEqual((status, body["generation"], body["state"], body["replaces"]), (201, 3, "connected", "con_00000000000000a1"))
        self.assertNotIn("texts", body)

    def test_stale_generation_maps_to_409(self):
        self.gateway(lambda r: {"ok": True, "verejna": "", "pripojenia": [row("iris")]} if r["op"] == "stav"
                     else {"ok": False, "chyba": "stara-generacia"})
        status, body = bot_connect.post(FakeStore({"iris": "grok-nexus"}), 1000,
                                        {"action": "disconnect", "request_id": str(uuid.uuid4()),
                                         "connection_id": "con_00000000000000a1", "generation": 5})
        self.assertEqual((status, body), (409, {"error": "stale_generation"}))

    def test_card_shows_limit_sentence_reset_and_step(self):
        from datetime import datetime
        reset = datetime(2026, 12, 14, 8, 0)
        rows = [dict(name="iris", allowed=0, direct_only=0, code="strop_bota", bot_used=20.0, bot_cap=20.0, weight=1,
                     profile_version=2, profile_sha256="b" * 64, loaded_version=1, loaded_sha256="a" * 64, share_pct=40,
                     split_mode="equal", used_pct=50.0, resets_at=reset, measured_at=reset, bots_used=30.0),
                dict(name=None, allowed=None, direct_only=None, code=None, bot_used=None, bot_cap=None, weight=None,
                     profile_version=None, profile_sha256=None, loaded_version=None, loaded_sha256=None, share_pct=40,
                     split_mode="equal", used_pct=50.0, resets_at=reset, measured_at=reset, bots_used=30.0)]
        self.gateway(lambda r: {"ok": True, "verejna": "", "pripojenia": [row("iris")]})
        status, body = bot_connect.get(FakeStore({"iris": "grok-nexus"}, rows), 1000, "lang=sk")
        self.assertEqual(status, 200)
        bot = body["bots"][0]
        self.assertEqual(bot["state"], "connected")
        self.assertEqual(bot["limit"]["code"], "strop_bota")
        self.assertIn("14. 12. 2026 08:00 UTC", bot["limit"]["message"])
        self.assertTrue(bot["limit"]["step"])
        self.assertIn("verzie 1", bot["profile"]["message"])
        self.assertEqual(body["b1"]["share_pct"], 40)
        self.assertEqual([t["id"] for t in body["types"]], ["grok-bot", "mcp", "grok-nexus"])

    def test_card_status_with_driver_decimals_is_json(self):
        # MariaDB types the UNION columns of owner_b1_status: the driver may return DECIMAL (QA R6a3e, 11. 12.)
        from datetime import datetime
        from decimal import Decimal
        reset = datetime(2026, 12, 14, 8, 0)
        rows = [dict(name="iris", allowed=1, direct_only=0, code="ok", bot_used=Decimal("2.5"), bot_cap=Decimal("20.0"),
                     weight=Decimal("3"), profile_version=Decimal("2"), profile_sha256="b" * 64, loaded_version=Decimal("2"),
                     loaded_sha256="b" * 64, share_pct=Decimal("40"), split_mode="weight", used_pct=Decimal("12.5"),
                     resets_at=reset, measured_at=reset, bots_used=Decimal("2.5")),
                dict(name=None, allowed=None, direct_only=None, code=None, bot_used=None, bot_cap=None, weight=None,
                     profile_version=None, profile_sha256=None, loaded_version=None, loaded_sha256=None,
                     share_pct=Decimal("40"), split_mode="weight", used_pct=Decimal("12.5"), resets_at=reset,
                     measured_at=reset, bots_used=Decimal("2.5"))]
        self.gateway(lambda r: {"ok": True, "verejna": "", "pripojenia": [row("iris")]})
        status, body = bot_connect.get(FakeStore({"iris": "grok-nexus"}, rows), 1000, "lang=sk")
        self.assertEqual(status, 200)
        out = json.loads(json.dumps(body))
        self.assertEqual(out["bots"][0]["profile"], {"version": 2, "loaded_version": 2, "weight": 3})
        self.assertEqual((out["b1"]["share_pct"], out["b1"]["used_pct"], out["b1"]["bots_used_pct"]), (40, 12.5, 2.5))

    def test_card_blocks_when_limit_state_unavailable(self):
        self.gateway(lambda r: {"ok": True, "verejna": "", "pripojenia": [row("iris")]})
        store = FakeStore({"iris": "grok-nexus"}, signal="b1_nedostupne")
        store.status_rows = None
        with mock.patch.object(bot_connect, "_b1_call", side_effect=bot_connect._B1Error("b1_nedostupne")):
            status, body = bot_connect.get(store, 1000, "lang=en")
        self.assertEqual(body["bots"][0]["limit"]["code"], "nedostupne")
        self.assertFalse(body["bots"][0]["limit"]["allowed"])

    def test_owner_limit_and_profile_actions(self):
        store = FakeStore({"iris": "grok-nexus", "vonku": "mcp"})
        rid = str(uuid.uuid4())
        self.assertEqual(bot_connect.post(store, 1000, {"action": "limits", "request_id": rid, "share_pct": 81, "split_mode": "equal"}),
                         (422, {"error": "invalid_limit"}))
        self.assertEqual(bot_connect.post(store, 1000, {"action": "limits", "request_id": rid, "share_pct": True, "split_mode": "equal"}),
                         (422, {"error": "invalid_limit"}))
        self.assertEqual(bot_connect.post(store, 1000, {"action": "limits", "request_id": rid, "share_pct": 30, "split_mode": "weight"}),
                         (200, {"share_pct": 30, "split_mode": "weight"}))
        self.assertIn(("CALL owner_b1_set_limit(%s,%s,%s)", (1000, 30, "weight")), store.calls)
        self.assertEqual(bot_connect.post(store, 1000, {"action": "profile", "request_id": rid, "name": "vonku", "version": 1,
                                                        "role": "r", "instructions": ""})[0], 422)
        status, body = bot_connect.post(store, 1000, {"action": "profile", "request_id": rid, "name": "iris", "version": 1,
                                                      "role": "Asistent", "instructions": "Odpovedaj stručne."})
        self.assertEqual((status, body["version"]), (200, 2))
        stale = FakeStore({"iris": "grok-nexus"}, signal="stara_verzia")
        self.assertEqual(bot_connect.post(stale, 1000, {"action": "profile", "request_id": rid, "name": "iris", "version": 1,
                                                        "role": "Asistent", "instructions": ""}), (409, {"error": "stale_version"}))
        foreign = FakeStore({"iris": "grok-nexus"}, signal="nepovolene_uid")
        self.assertEqual(bot_connect.post(foreign, 1, {"action": "limits", "request_id": rid, "share_pct": 10, "split_mode": "equal"}),
                         (403, {}))

    def test_only_profile_may_use_the_larger_body(self):
        def handler(body):
            raw = json.dumps(body).encode()
            headers = mock.MagicMock()
            headers.get_all.return_value = [str(len(raw))]
            headers.get_content_type.return_value = "application/json"
            headers.__contains__ = lambda self, k: False
            return SimpleNamespace(headers=headers, rfile=io.BytesIO(raw))
        big = "x" * 5000
        with self.assertRaises(ValueError):
            bot_connect._read(handler({"action": "limits", "pad": big}))
        self.assertEqual(bot_connect._read(handler({"action": "profile", "instructions": big[:3900] + "é" * 90}))["action"], "profile")


PROFILE = {"version": 1, "role": "bot-zakladny", "instructions": "",
           "sha256": hashlib.sha256(b"bot-zakladny\n").hexdigest()}


class FakeLink:
    def __init__(self, setup, inbox, fail_reply=None):
        self.setup, self.inbox, self.fail_reply, self.calls = setup, inbox, fail_reply, []

    def line(self):
        return self.setup

    def write(self, value):
        self.calls.append(("write", value))

    def call(self, nazov, /, **args):
        self.calls.append((nazov, args))
        if nazov == "hub_inbox":
            return {"spravy": self.inbox}
        if nazov == "hub_reply" and self.fail_reply:
            raise runner.ToolError(self.fail_reply)
        if nazov == "hub_reply":
            return {"odoslane": "msg_x", "ack_povodnej": True}
        return {"ok": True}


class BotProcess(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(runner.model, "odpovedz", lambda setup, prompt: "Odpoveď na: " + prompt.splitlines()[-3])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_profile_hash_must_match_db_formula(self):
        # SHA2(CONCAT_WS(CHAR(10),role,instructions),256) in b1-grok-nexus.sql
        self.assertTrue(runner.profile_ok(PROFILE))
        self.assertFalse(runner.profile_ok(dict(PROFILE, instructions="zmena")))
        self.assertEqual(runner.serve(FakeLink({"profil": dict(PROFILE, sha256="0" * 64)}, [])), (0, "profil_neplatny"))

    def test_answers_each_message_once_with_idempotency_key(self):
        link = FakeLink({"profil": PROFILE, "len_priame": False}, [{"id": "msg_a", "od": "ceo", "text": "Ahoj"},
                                                                    {"id": "msg_b", "od": "eunomia", "text": "Čau"}])
        self.assertEqual(runner.serve(link), (2, "ok"))
        replies = [args for name, args in link.calls if name == "hub_reply"]
        self.assertEqual([r["idempotency_key"] for r in replies], ["b1-msg_a", "b1-msg_b"])
        self.assertNotIn("hub_ack", [n for n, _ in link.calls])   # hub_reply acknowledged both

    def test_direct_only_from_80_percent(self):
        link = FakeLink({"profil": PROFILE, "len_priame": True}, [{"id": "msg_a", "od": "eunomia", "text": "Čau"},
                                                                   {"id": "msg_b", "od": "ceo", "text": "Ahoj"}])
        self.assertEqual(runner.serve(link), (1, "ok"))
        self.assertEqual([a["message_id"] for n, a in link.calls if n == "hub_reply"], ["msg_b"])

    def test_already_answered_message_is_only_acknowledged(self):
        link = FakeLink({"profil": PROFILE}, [{"id": "msg_a", "od": "ceo", "text": "Ahoj"}], fail_reply="konflikt_idempotencie")
        self.assertEqual(runner.serve(link), (0, "ok"))
        self.assertIn(("hub_ack", {"bot": "nexus", "message_id": "msg_a"}), link.calls)

    def test_real_meraj_checks_the_billing_answer_and_takes_the_time_under_the_lock(self):
        # R7 0090 (5): the real meraj with a stubbed billing read; the time is taken inside the profile lock (2)
        import contextlib
        import grok_billing
        held = []

        @contextlib.contextmanager
        def lock():
            held.append("in")
            yield
            held.append("out")
        app = SimpleNamespace(profile="/p", locked_profile=lock)

        def read_inside(answer):
            def read(profile):
                self.assertEqual((profile, held), ("/p", ["in"]))
                return answer
            return read
        cases = [({"kind": "credits", "used_pct": 12.5, "resets_at": 1900000000, "source": "device_app"}, None),
                 ({"used_pct": 12.5}, "meranie_bez_okna"), ({"resets_at": 1900000000}, "meranie_bez_okna"),
                 ({"used_pct": "12.5", "resets_at": 1900000000}, "meranie_bez_okna"),
                 ({"used_pct": True, "resets_at": 1900000000}, "meranie_bez_okna"),
                 ({"used_pct": 101, "resets_at": 1900000000}, "meranie_bez_okna"),
                 ({"used_pct": 12.5, "resets_at": 1.9e9}, "meranie_bez_okna"), (None, "meranie_bez_okna")]
        for answer, code in cases:
            held.clear()
            with mock.patch.object(runner.model, "_application", lambda setup: app), \
                    mock.patch.object(grok_billing, "read", read_inside(answer)):
                if code is None:
                    before = int(time.time() * 1000)
                    got = runner.model.meraj({})
                    self.assertEqual((got["used_pct"], got["resets_at"]), (12.5, 1900000000))
                    self.assertTrue(before <= got["measured_ms"] <= int(time.time() * 1000))
                    self.assertEqual(set(got), {"used_pct", "resets_at", "measured_ms"})
                else:
                    with self.assertRaises(runner.model.Failure) as caught:
                        runner.model.meraj({})
                    self.assertEqual(str(caught.exception), code, answer)
            self.assertEqual(held, ["in", "out"])

        def broken(profile):
            raise OSError("x")
        with mock.patch.object(runner.model, "_application", lambda setup: app), \
                mock.patch.object(grok_billing, "read", broken):
            with self.assertRaises(runner.model.Failure) as caught:
                runner.model.meraj({})
        self.assertEqual(str(caught.exception), "meranie_zlyhalo")

    def test_measuring_run_writes_only_the_measurement_and_uses_no_tool(self):
        with mock.patch.object(runner.model, "meraj", lambda setup: {"used_pct": 7.5, "resets_at": 1900000000}):
            link = FakeLink({"meranie": True, "model": {"account": 1, "owner_state": "/x"}}, [])
            self.assertEqual(runner.serve(link), (0, "ok"))
        self.assertEqual(link.calls, [("write", {"meranie": {"used_pct": 7.5, "resets_at": 1900000000}})])

        def fail(setup):
            raise runner.model.Failure("meranie_zlyhalo")
        with mock.patch.object(runner.model, "meraj", fail):
            link = FakeLink({"meranie": True, "model": {"account": 1, "owner_state": "/x"}}, [])
            self.assertEqual(runner.serve(link), (0, "meranie_zlyhalo"))
        self.assertEqual(link.calls, [])

    def test_model_failure_leaves_message_unacknowledged(self):
        def fail(setup, prompt):
            raise runner.model.Failure("grok_zlyhal")
        with mock.patch.object(runner.model, "odpovedz", fail):
            link = FakeLink({"profil": PROFILE}, [{"id": "msg_a", "od": "ceo", "text": "Ahoj"}])
            self.assertEqual(runner.serve(link), (0, "grok_zlyhal"))
        self.assertEqual([n for n, _ in link.calls], ["bot_register", "hub_inbox"])


class FakeDb:
    def __init__(self, queue, admission, events=None):
        self.queue, self.admission, self.calls = queue, admission, []
        self.events = [] if events is None else events

    def call(self, sql, args=()):
        self.calls.append((sql, args))
        self.events.append(("db", sql.split("(")[0]))
        if sql.startswith("CALL b1_bot_queue"):
            return self.queue
        if sql.startswith("CALL b1_bot_admission"):
            answer = self.admission[args[0]]
            if isinstance(answer, list):
                answer = answer.pop(0) if len(answer) > 1 else answer[0]
            if isinstance(answer, Exception):
                raise answer
            return [] if answer is None else [answer]
        # b1_bot_run: opened runs are tracked, run_end ends them, a successful close removes them (100 per page)
        runs = self.__dict__.setdefault("open_runs", [])
        if sql.startswith("CALL b1_bot_runs_open"):
            return [dict(x) for x in runs[:100]]
        if sql.startswith("CALL b1_bot_run_open"):
            runs.append({"run_id": args[0], "ended": 0, "launcher_id": args[4], "pid": None, "proc_start": None,
                         "stuck": 0})
        if sql.startswith("CALL b1_bot_run_end"):
            for x in runs:
                if x["run_id"] == args[0]:
                    x["ended"] = 1
        if sql.startswith("CALL b1_bot_run_close"):
            if getattr(self, "close_fails", False):
                raise RuntimeError("bez_merania")
            self.open_runs[:] = [x for x in runs if x["run_id"] != args[0]]
        return []


def queue_row(aid, name, cid, head=1, head_owner=1):
    return {"identity_id": aid, "agent_key": name, "connection_id": cid, "generation": 1, "head_any": head,
            "head_owner": head_owner, "profile_version": 1, "profile_sha256": PROFILE["sha256"], "role_text": "bot-zakladny",
            "instructions": ""}


def admitted(allowed=True, direct=False, code="ok", reset_in=3 * 86400, fresh=False):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return {"allowed": allowed, "direct_only": direct, "code": code, "used_pct": 10.0,
            "resets_at": now + timedelta(seconds=reset_in), "measured_at": now if fresh else datetime(2026, 12, 9)}


STUB = ("import os,runpy,sys\nscript=sys.argv.pop(1)\nsys.path.insert(0,os.path.dirname(script))\n"
        "import grok_nexus_model as m\nm.odpovedz=lambda setup,prompt:'Odpoveď '+setup['identita']\n"
        "def _meraj(setup):\n    raise m.Failure('meranie_qa')\nm.meraj=_meraj\n"
        "runpy.run_path(script,run_name='__main__')")
# 0090: the measuring run answers 12.5 % with a reset in a day (the model boundary's meraj replaced, as odpovedz)
STUB_MEASURE = STUB.replace("def _meraj(setup):\n    raise m.Failure('meranie_qa')\n",
                            "import time\ndef _meraj(setup):\n    return {'used_pct':12.5,'resets_at':int(time.time())+86400,'measured_ms':int(time.time()*1000)}\n")


class LauncherB1(unittest.TestCase):
    """The real Launcher and the real bot process (child, same uid here); the model is the stub above."""

    def make(self, queue, admission, gateway_answer, stub=STUB):
        self.requests, self.events, self.alive, self.max_alive, self.spawns = [], [], [0], [0], [0]

        def fake_gateway(request, path=None, timeout=60):
            self.requests.append(request)
            self.events.append(("gw", request.get("op")))
            answer = gateway_answer(request)
            if not answer.get("ok"):
                raise spustac.GatewayError(answer.get("chyba"))
            return answer

        def fake_spawn(entry, argv, env):
            # The bot refuses root (grok_nexus_bot_identity). As root (QA container) the child gets an unprivileged
            # uid as the real launcher gives it the holder's uid; stderr is a pipe as in launcher.spawn.
            drop = dict(user=65534, group=65534, extra_groups=[]) if os.getuid() == 0 else {}
            child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env=dict(env, PATH="/usr/bin:/bin"), bufsize=0, cwd="/", **drop)
            self.alive[0] += 1
            self.spawns[0] += 1
            self.max_alive[0] = max(self.max_alive[0], self.alive[0])
            self.events.append(("spawn", None))
            return child

        def fake_stop(child):
            child.wait(10)
            child.stdin.close(), child.stdout.close(), child.stderr.close()
            self.alive[0] -= 1
            self.events.append(("stop", None))

        for name, value in (("gateway", fake_gateway),):
            patcher = mock.patch.object(spustac, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (("spawn", fake_spawn), ("stop", fake_stop)):
            patcher = mock.patch.object(spustac.launcher, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        entry = SimpleNamespace(pw_dir="/nonexistent", pw_name="holder", pw_uid=os.getuid(), pw_gid=os.getgid())
        runner_argv = [sys.executable, "-I", "-B", str(ROOT / "foundation/grok_nexus_seccomp.py"), "--",
                       sys.executable, "-I", "-B", "-c", stub, str(ROOT / "foundation/grok_nexus_bot.py")]
        self.db = FakeDb(queue, admission, self.events)
        work = spustac.Launcher(entry, {"account": 1, "owner_state": "/nonexistent"}, self.db, runner=runner_argv)
        self.assertFalse(work.pid_proof)   # R7 2001377 k1 (1): no proof until main() checks /proc
        work.pid_proof = True              # the fixtures model a host where PID numbers are comparable
        work.open_after = 0.0              # and a launcher past its start bound (R7 2001377 k1, 3)
        return work

    def test_each_bot_calls_tools_only_with_its_own_grant(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"},
                {"pripojenie": "con_00000000000000b1", "generacia": 1, "identita": "grok-bot", "identita_id": "idt_b"}]
        inbox = {"con_00000000000000a1": [{"id": "msg_a", "od": "ceo", "text": "Pre Iris"}],
                 "con_00000000000000b1": [{"id": "msg_b", "od": "ceo", "text": "Pre Grok-bot"}]}
        tokens = {}

        def answer(r):
            if r["op"] == "zoznam":
                return {"ok": True, "pripojenia": live}
            if r["op"] == "grant":
                tokens[r["pripojenie"]] = "t-" + r["pripojenie"]
                return {"ok": True, "token": tokens[r["pripojenie"]]}
            if r["op"] == "nastroj":
                self.assertEqual(r["token"], tokens[r["pripojenie"]])
                if r["nazov"] == "hub_inbox":
                    return {"ok": True, "vysledok": {"spravy": inbox[r["pripojenie"]]}}
                if r["nazov"] == "hub_reply":
                    return {"ok": True, "vysledok": {"ack_povodnej": True}}
                return {"ok": True, "vysledok": {}}
            return {"ok": True}
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1"), queue_row("idt_b", "grok-bot", "con_00000000000000b1")],
                         {"idt_a": admitted(fresh=True), "idt_b": admitted(fresh=True)}, answer)
        self.assertTrue(work.cycle())
        self.assertTrue(work.cycle())
        replies = [(r["pripojenie"], r["args"]["message_id"], r["args"]["text"]) for r in self.requests
                   if r.get("op") == "nastroj" and r["nazov"] == "hub_reply"]
        self.assertEqual(sorted(replies), [("con_00000000000000a1", "msg_a", "Odpoveď iris"),
                                           ("con_00000000000000b1", "msg_b", "Odpoveď grok-bot")])
        # each run is opened for its own bot and ended with its own answers (R7 0090: b1_bot_run instead of usage_record)
        opened = {args[0]: args[1] for sql, args in self.db.calls if sql.startswith("CALL b1_bot_run_open")}
        ended = {args[0]: args[1] for sql, args in self.db.calls if sql.startswith("CALL b1_bot_run_end")}
        self.assertEqual(sorted(opened.values()), ["idt_a", "idt_b"])
        self.assertEqual(ended, {rid: 1 for rid in opened})
        self.assertFalse(any(sql.startswith("CALL b1_bot_usage_record") for sql, _ in self.db.calls))
        loaded = [args for sql, args in self.db.calls if sql.startswith("CALL b1_bot_profile_loaded")]
        self.assertEqual(sorted((a[0], a[1], a[2]) for a in loaded), [("idt_a", 1, PROFILE["sha256"]), ("idt_b", 1, PROFILE["sha256"])])

    def test_early_bot_end_keeps_the_reason_as_code(self):
        """Doplnok 3: a bot that ends before its first line leaves a code from its stderr, never its text."""
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        cases = (("import sys\nsys.stderr.write('grok_nexus_bot_identity\\n')\nsys.exit(75)", "grok_nexus_bot_identity"),
                 ("import modul_ktory_neexistuje_b1", "bot_exc_ModuleNotFoundError"),
                 ("import os\nos._exit(3)", "bot_exit_3"))
        for code, expected in cases:
            with self.subTest(expected=expected):
                work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(fresh=True)},
                                 lambda r: {"ok": True, "pripojenia": live} if r["op"] == "zoznam" else {"ok": True, "token": "t"})
                work.runner = [sys.executable, "-I", "-B", "-c", code]
                out = io.StringIO()
                with mock.patch("sys.stdout", out):
                    self.assertTrue(work.cycle())
                finished = [json.loads(x) for x in out.getvalue().splitlines() if '"bot_finished"' in x]
                self.assertEqual([f["code"] for f in finished], [expected])
                self.assertNotIn("Traceback", out.getvalue())

    def test_bot_without_unix_socket_filter_does_not_run(self):
        """Doplnok 2: started without grok_nexus_seccomp.py the bot refuses to run (fail closed)."""
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(fresh=True)},
                         lambda r: {"ok": True, "pripojenia": live} if r["op"] == "zoznam" else {"ok": True, "token": "t"})
        work.runner = [sys.executable, "-I", "-B", "-c", STUB, str(ROOT / "foundation/grok_nexus_bot.py")]
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertTrue(work.cycle())
        finished = [json.loads(x) for x in out.getvalue().splitlines() if '"bot_finished"' in x]
        self.assertEqual([(f["code"], f["answers"]) for f in finished], [("grok_nexus_bot_unix_socket", 0)])
        self.assertFalse(any(r.get("op") == "nastroj" for r in self.requests))

    def variant_run(self, variant):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(fresh=True)},
                         lambda r: {"ok": True, "pripojenia": live} if r["op"] == "zoznam" else {"ok": True, "token": "t"})
        out = io.StringIO()
        with mock.patch.object(spustac, "BINDING_VARIANT", variant), mock.patch("sys.stdout", out):
            ran = work.cycle()
        return ran, [json.loads(x) for x in out.getvalue().splitlines()]

    def test_variant_a_default_runs_without_binding_row(self):
        self.assertEqual(spustac.BINDING_VARIANT, "A")
        self.assertIsNone(spustac.binding_key("nx-holder", "iris"))
        ran, events = self.variant_run("A")
        self.assertTrue(ran)
        self.assertIn("bot_started", [e["event"] for e in events])
        self.assertIn({"op": "grant", "pripojenie": "con_00000000000000a1", "generacia": 1}, self.requests)

    def test_variant_b_fails_closed_until_own_view(self):
        ran, events = self.variant_run("B")
        self.assertFalse(ran)
        self.assertEqual(events, [{"event": "bot_waits", "agent": "iris", "code": "variant_b_bez_pohladu"}])
        self.assertFalse(any(r.get("op") in ("grant", "nastroj") for r in self.requests))
        self.assertFalse(any(sql.startswith("CALL b1_bot_admission") for sql, _ in self.db.calls))
        with self.assertRaises(spustac.VariantError) as unknown:
            spustac.binding_key("nx-holder", "iris", "C")
        self.assertEqual(unknown.exception.code, "variant_neznamy")

    def test_limit_refusal_starts_no_bot(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")],
                         {"idt_a": admitted(False, code="strop_bota")}, lambda r: {"ok": True, "pripojenia": live})
        self.assertFalse(work.cycle())
        self.assertFalse(any(r.get("op") == "grant" for r in self.requests))
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1", head_owner=None)],
                         {"idt_a": admitted(True, True, "len_priame")}, lambda r: {"ok": True, "pripojenia": live})
        self.assertFalse(work.cycle())
        self.assertFalse(any(r.get("op") == "grant" for r in self.requests))

    def test_launcher_measures_grok_before_admission_and_after_the_run(self):
        # 0090: without a fresh measurement the launcher measures itself, then admits; after the run it measures again
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        def gw(r):
            if r["op"] == "zoznam":
                return {"ok": True, "pripojenia": live}
            if r["op"] == "grant":
                return {"ok": True, "token": "grant-a"}
            return {"ok": True, "vysledok": {"spravy": []} if r.get("nazov") == "hub_inbox" else {"ok": True}}
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")],
                         {"idt_a": [admitted(False, code="bez_merania"), admitted()]}, gw, stub=STUB_MEASURE)
        self.assertTrue(work.cycle())
        names = [sql.split("(")[0] for sql, _ in self.db.calls]
        self.assertEqual(names, ["CALL b1_bot_runs_open", "CALL b1_bot_queue", "CALL b1_bot_admission", "CALL b1_grok_window",
                                 "CALL b1_bot_admission", "CALL b1_bot_profile_loaded", "CALL b1_bot_run_open",
                                 "CALL b1_bot_run_proc", "CALL b1_bot_run_end", "CALL b1_grok_window",
                                 "CALL b1_bot_run_close"])
        run_ids = {args[0] for sql, args in self.db.calls if sql.startswith(("CALL b1_bot_run_open", "CALL b1_bot_run_end",
                                                                              "CALL b1_bot_run_close", "CALL b1_bot_run_proc"))}
        proc = [args for sql, args in self.db.calls if sql.startswith("CALL b1_bot_run_proc")][0]
        self.assertTrue(proc[1] > 1 and type(proc[2]) is int)   # pid and its kernel start time
        self.assertEqual(len(run_ids), 1)
        self.assertRegex(run_ids.pop(), r"^[0-9a-f]{32}$")
        from datetime import datetime, timezone
        for sql, args in self.db.calls:
            if sql.startswith("CALL b1_grok_window"):
                used, reset, observed = args
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                self.assertEqual(used, 12.5)
                self.assertTrue(now < reset and 0 <= (now - observed).total_seconds() < 30, (reset, observed))
        # the measurement is never during the bot's run: one child at a time, the grant only after the first one
        self.assertEqual(self.max_alive[0], 1)
        self.assertEqual(self.spawns[0], 3)
        kinds = [e for e in self.events if e[0] in ("spawn", "stop") or e == ("gw", "grant")
                 or e[1] in ("CALL b1_bot_run_open", "CALL b1_bot_run_end", "CALL b1_bot_run_close")]
        self.assertEqual(kinds, [("spawn", None), ("stop", None), ("gw", "grant"), ("db", "CALL b1_bot_run_open"),
                                 ("spawn", None), ("stop", None), ("db", "CALL b1_bot_run_end"), ("spawn", None),
                                 ("stop", None), ("db", "CALL b1_bot_run_close")])

    def test_second_admission_fails_closed_on_db_outage_or_no_row(self):
        # R7 0090 (4): after a successful measurement the second admission may fail; the bot waits, nothing raises
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        for second, code in ((OSError("db"), "prijatie_OSError"), (None, "prijatie_riadky")):
            work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")],
                             {"idt_a": [admitted(False, code="bez_merania"), second]},
                             lambda r: {"ok": True, "pripojenia": live}, stub=STUB_MEASURE)
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                self.assertFalse(work.cycle())
            self.assertFalse(any(r.get("op") == "grant" for r in self.requests))
            self.assertEqual(self.spawns[0], 1)   # only the measuring run
            waits = [json.loads(x) for x in out.getvalue().splitlines() if '"bot_waits"' in x]
            self.assertEqual(waits, [{"event": "bot_waits", "agent": "iris", "code": code}])

    def test_old_or_future_reading_is_not_recorded(self):
        # R7 0090 (2): the child's own observation time decides; older than 2 minutes or ahead of the clock: nothing
        for shift in ("-130000", "+60000"):
            stub = STUB.replace("def _meraj(setup):\n    raise m.Failure('meranie_qa')\n",
                                "import time\ndef _meraj(setup):\n    return {'used_pct':12.5,'resets_at':int(time.time())+86400,"
                                "'measured_ms':int(time.time()*1000)%s}\n" % shift)
            live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
            work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")],
                             {"idt_a": admitted(False, code="bez_merania")}, lambda r: {"ok": True, "pripojenia": live},
                             stub=stub)
            with mock.patch("sys.stdout", io.StringIO()):
                self.assertFalse(work.cycle())
            self.assertNotIn("CALL b1_grok_window", [sql.split("(")[0] for sql, _ in self.db.calls], shift)

    def test_open_runs_are_ended_measured_and_charged_before_any_new_run(self):
        # R7 0090 (3): a run left open by a stopped launcher is ended now and charged after a measurement; while one
        # cannot be charged (no valid measurement after its end) no new bot starts
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        grace = mock.patch.object(spustac, "GUARD_GRACE_SECONDS", 0)
        grace.start()
        self.addCleanup(grace.stop)
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted()},
                         lambda r: {"ok": True, "pripojenia": live})
        self.db.open_runs = [{"run_id": "a" * 32, "ended": 0}, {"run_id": "b" * 32, "ended": 1}]
        self.db.close_fails = True
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertFalse(work.cycle())
        self.assertEqual([(sql.split("(")[0], args) for sql, args in self.db.calls],
                         [("CALL b1_bot_runs_open", ()), ("CALL b1_bot_run_end", ("a" * 32, 0)),
                          ("CALL b1_bot_run_close", ("a" * 32,)), ("CALL b1_bot_run_close", ("b" * 32,))])
        self.assertFalse(any(r.get("op") in ("zoznam", "grant") for r in self.requests))
        self.assertEqual(self.spawns[0], 1)   # the measuring run only
        # with a measurement both are charged and the cycle goes on
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(False, code="vypnute")},
                         lambda r: {"ok": True, "pripojenia": live}, stub=STUB_MEASURE)
        self.db.open_runs = [{"run_id": "a" * 32, "ended": 0}, {"run_id": "b" * 32, "ended": 1}]
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertFalse(work.cycle())
        names = [(sql.split("(")[0], args) for sql, args in self.db.calls]
        self.assertEqual(self.db.open_runs, [])
        self.assertEqual([n for n, _ in names[:5]], ["CALL b1_bot_runs_open", "CALL b1_bot_run_end", "CALL b1_grok_window",
                                                     "CALL b1_bot_run_close", "CALL b1_bot_run_close"])
        self.assertEqual([a for _, a in names[3:5]], [("a" * 32,), ("b" * 32,)])
        self.assertIn("CALL b1_bot_queue", [n for n, _ in names])

    def test_child_that_does_not_end_is_stuck_until_its_end_is_confirmed(self):
        # R7 0090 kolo 2 (5): no run_end, no charge and no other process while the bot process lives; after a confirmed
        # end the run is ended with its answers and charged
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]

        def gw(r):
            if r["op"] == "zoznam":
                return {"ok": True, "pripojenia": live}
            return {"ok": True, "token": "grant-a"}
        from datetime import datetime, timezone
        fresh = dict(admitted(), measured_at=datetime.now(timezone.utc).replace(tzinfo=None))
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": fresh}, gw, stub=STUB_MEASURE)
        kept = []
        real_stop = spustac.launcher.stop

        def broken_stop(child):
            if child not in kept:
                kept.append(child)
                child.poll = lambda: None   # a process that survived SIGKILL's wait
            raise TimeoutError("still running")
        out = io.StringIO()
        with mock.patch.object(spustac.launcher, "stop", broken_stop), mock.patch("sys.stdout", out):
            work.cycle()
            spawns = self.spawns[0]
            self.assertFalse(work.cycle())   # still stuck: nothing else starts
            self.assertEqual(self.spawns[0], spawns)
        names = [sql.split("(")[0] for sql, _ in self.db.calls]
        self.assertIn("CALL b1_bot_run_stuck", names)
        self.assertNotIn("CALL b1_bot_run_end", names)
        self.assertNotIn("CALL b1_bot_run_close", names)
        self.assertIn('"bot_stuck"', out.getvalue())
        rid = [args[0] for sql, args in self.db.calls if sql.startswith("CALL b1_bot_run_open")][0]
        for child in kept:   # the process ends; the next stop confirms it
            del child.poll
            child.kill()
            child.wait(10)
        with mock.patch.object(spustac.launcher, "stop", lambda child: real_stop(child)), \
                mock.patch("sys.stdout", io.StringIO()):
            work.cycle()
        ended = [args for sql, args in self.db.calls if sql.startswith("CALL b1_bot_run_end")]
        self.assertEqual(ended[0][0], rid)
        self.assertIs(type(ended[0][1]), int)
        self.assertIn((rid,), [args for sql, args in self.db.calls if sql.startswith("CALL b1_bot_run_close")])

    def test_single_instance_lock(self):
        # R7 0090 kolo 2 (6): one launcher per host; the second one gets no lock and main() exits launcher_busy. The
        # lock is a flock on a directory (not an abstract socket, which is per network namespace); a child in its
        # own network namespace does not get it either (when the sandbox allows unshare)
        import subprocess
        import tempfile
        folder = tempfile.mkdtemp()
        first = spustac.single_instance(Path(folder))
        self.addCleanup(os.close, first)
        self.assertIsNotNone(first)
        self.assertIsNone(spustac.single_instance(Path(folder)))
        self.assertIsNone(spustac.single_instance(Path(folder) / "chyba"))
        self.assertEqual(spustac.INSTANCE_LOCK, spustac.launcher.CONFIG.parent)
        probe = ("import fcntl,os,sys\nfd=os.open(sys.argv[1],os.O_RDONLY|os.O_DIRECTORY)\n"
                 "try:\n    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)\n    print('volny')\n"
                 "except OSError:\n    print('drzany')\n")
        unshare = Path("/usr/bin/unshare")
        if os.getuid() == 0 and unshare.exists():
            got = subprocess.run([str(unshare), "--net", sys.executable, "-c", probe, folder], capture_output=True, text=True)
            if got.returncode == 0:
                self.assertEqual(got.stdout.strip(), "drzany")   # another network namespace: still held
        source = Path(spustac.__file__).read_text(encoding="utf-8")
        loop = source[source.index("def main():"):]
        self.assertLess(loop.index("single_instance()"), loop.index("seccomp.install("))
        self.assertLess(loop.index("single_instance()"), loop.index("Launcher(entry"))

    def test_settle_ends_a_previous_run_only_when_its_process_is_gone(self):
        # R7 0090 kolo 2 (6): a run of another launcher instance whose recorded process still lives is not ended and
        # no bot starts; the same pid with another start time (pid reused) is proof of its end
        import subprocess
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait(10)))
        started = spustac.proc_start(sleeper.pid)
        self.assertIsInstance(started, int)
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        for proc_start, ends in ((started, False), (started + 1, True)):
            work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(False, code="vypnute")},
                             lambda r: {"ok": True, "pripojenia": live}, stub=STUB_MEASURE)
            self.db.open_runs = [{"run_id": "c" * 32, "ended": 0, "launcher_id": "d" * 32, "pid": sleeper.pid,
                                  "proc_start": proc_start, "stuck": 0}]
            with mock.patch("sys.stdout", io.StringIO()) as out:
                self.assertFalse(work.cycle())
            names = [sql.split("(")[0] for sql, _ in self.db.calls]
            self.assertEqual("CALL b1_bot_run_end" in names, ends, proc_start)
            self.assertEqual("CALL b1_bot_queue" in names, ends, proc_start)
            self.assertEqual('"bot_stuck"' in out.getvalue(), not ends)
        self.assertIsNone(spustac.proc_start(2 ** 22 + 7))

    def test_open_runs_are_read_page_by_page_until_empty(self):
        # R7 0090 kolo 2 (7): 150 open runs, 100 per page; all are closed before the queue is read
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(False, code="vypnute")},
                         lambda r: {"ok": True, "pripojenia": live}, stub=STUB_MEASURE)
        self.db.open_runs = [{"run_id": "%032x" % i, "ended": 1} for i in range(150)]
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertFalse(work.cycle())
        names = [sql.split("(")[0] for sql, _ in self.db.calls]
        self.assertEqual(names.count("CALL b1_bot_run_close"), 150)
        self.assertEqual(names.count("CALL b1_bot_runs_open"), 3)   # 100, 50, empty
        self.assertGreater(names.index("CALL b1_bot_queue"), max(i for i, n in enumerate(names) if n == "CALL b1_bot_run_close"))

    def test_no_run_when_the_window_resets_sooner_than_a_run(self):
        # R7 0090 kolo 2 (3): a reset within RUN_SECONDS + margin keeps the bot waiting; a later one admits it
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        from datetime import datetime, timezone
        for reset_in, runs in ((300, False), (spustac.RESET_MARGIN_SECONDS + 600, True)):
            fresh = dict(admitted(reset_in=reset_in), measured_at=datetime.now(timezone.utc).replace(tzinfo=None))

            def gw(r):
                if r["op"] == "zoznam":
                    return {"ok": True, "pripojenia": live}
                return {"ok": True, "token": "grant-a"}
            work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": fresh}, gw, stub=STUB_MEASURE)
            with mock.patch("sys.stdout", io.StringIO()) as out:
                self.assertEqual(work.cycle(), runs)
            self.assertEqual(any(r.get("op") == "grant" for r in self.requests), runs)
            self.assertEqual('"code": "pred_resetom"' in out.getvalue() or '"code":"pred_resetom"' in out.getvalue(),
                             not runs)
        self.assertTrue(spustac.near_reset(None))

    def test_bot_spawn_failure_still_ends_and_charges_the_run(self):
        # R7 0090 (3): the spawn is inside the handled branch; the run is ended and charged, the cycle does not raise
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]

        def gw(r):
            if r["op"] == "zoznam":
                return {"ok": True, "pripojenia": live}
            return {"ok": True, "token": "grant-a"}
        from datetime import datetime, timezone
        fresh = dict(admitted(), measured_at=datetime.now(timezone.utc).replace(tzinfo=None))
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": fresh}, gw, stub=STUB_MEASURE)
        real = spustac.launcher.spawn
        calls = []

        def spawn(entry, argv, env):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("spawn")
            return real(entry, argv, env)
        with mock.patch.object(spustac.launcher, "spawn", spawn), mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertTrue(work.cycle())
        names = [sql.split("(")[0] for sql, _ in self.db.calls]
        self.assertEqual(names[-4:], ["CALL b1_bot_run_open", "CALL b1_bot_run_end", "CALL b1_grok_window",
                                      "CALL b1_bot_run_close"])
        finished = [json.loads(x) for x in out.getvalue().splitlines() if '"bot_finished"' in x]
        self.assertEqual([x["code"] for x in finished], ["bot_spustenie"])

    def test_failed_measurement_records_nothing_and_starts_no_bot(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")],
                         {"idt_a": admitted(False, code="bez_merania")}, lambda r: {"ok": True, "pripojenia": live})
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertFalse(work.cycle())
            # a second cycle within the retry minute starts no new measuring run
            self.assertFalse(work.cycle())
        self.assertNotIn("CALL b1_grok_window", [sql.split("(")[0] for sql, _ in self.db.calls])
        self.assertFalse(any(r.get("op") == "grant" for r in self.requests))
        self.assertEqual(self.spawns[0], 1)
        failed = [json.loads(x) for x in out.getvalue().splitlines() if '"grok_measure_failed"' in x]
        self.assertEqual(failed, [{"event": "grok_measure_failed", "code": "meranie_qa"}])

    def test_fresh_measurement_or_other_refusal_does_not_measure(self):
        from datetime import datetime, timezone
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        fresh = dict(admitted(False, code="strop_bota"), measured_at=datetime.now(timezone.utc).replace(tzinfo=None))
        for admission in (fresh, admitted(False, code="vypnute"), admitted(False, code="strop_botov")):
            work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admission},
                             lambda r: {"ok": True, "pripojenia": live})
            self.assertFalse(work.cycle())
            self.assertEqual(self.spawns[0], 0, admission["code"])

    def test_unknown_connection_is_announced_not_run(self):
        live = [{"pripojenie": "con_00000000000000c3", "generacia": 3, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted()},
                         lambda r: {"ok": True, "pripojenia": live})
        self.assertFalse(work.cycle())
        self.assertEqual([r["op"] for r in self.requests], ["zoznam", "zverejni"])

    def test_revoked_grant_stops_and_backs_off(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]

        def answer(r):
            if r["op"] == "zoznam":
                return {"ok": True, "pripojenia": live}
            if r["op"] == "grant":
                return {"ok": True, "token": "t"}
            return {"ok": False, "chyba": "grant-neplati"}
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(fresh=True)}, answer)
        self.assertTrue(work.cycle())
        self.assertIn("idt_a", work.backoff)
        self.assertFalse(work.cycle())   # not woken again at once


    # R7 0090 po nasadení (5, 6): a lost answer, an unreadable /proc and a failed measurement are never proof

    def lose(self, op, written, delay=0.0):
        """The first CALL op raises TimeoutError after (written) or before its write, delay seconds after it began."""
        real, state = self.db.call, {"n": 0}

        def call(sql, args=()):
            if sql.startswith("CALL " + op + "(") and state["n"] == 0:
                state["n"] += 1
                if written:
                    real(sql, args)
                else:
                    self.db.calls.append((sql, args))
                time.sleep(delay)
                state["raised_at"] = time.monotonic()
                raise TimeoutError()
            return real(sql, args)
        self.db.call = call
        return state

    def two_bots(self, stub=STUB_MEASURE):
        from datetime import datetime, timezone
        fresh = dict(admitted(), measured_at=datetime.now(timezone.utc).replace(tzinfo=None))
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"},
                {"pripojenie": "con_00000000000000b1", "generacia": 1, "identita": "grok-bot", "identita_id": "idt_b"}]
        return self.make([queue_row("idt_a", "iris", "con_00000000000000a1"),
                          queue_row("idt_b", "grok-bot", "con_00000000000000b1")],
                         {"idt_a": fresh, "idt_b": fresh}, lambda r: {"ok": True, "pripojenia": live, "token": "tok"},
                         stub=stub)

    def names(self, prefix):
        return [args for sql, args in self.db.calls if sql.startswith(prefix + "(")]

    def test_lost_answer_to_a_written_open_starts_no_process_and_is_ended_with_zero_answers(self):
        work = self.two_bots()
        self.lose("b1_bot_run_open", written=True)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertTrue(work.cycle())
            self.assertEqual(self.spawns[0], 0)            # no bot process for an open without an answer
            self.assertEqual(len(work.unopened), 1)
            lost = next(iter(work.unopened))
            self.assertTrue(work.cycle())                  # the same instance ends it with 0 answers, then serves a bot
        self.assertEqual(self.names("CALL b1_bot_run_end")[0], (lost, 0))
        self.assertIn((lost,), self.names("CALL b1_bot_run_close"))
        self.assertEqual(len(self.names("CALL b1_bot_run_open")), 2)
        self.assertEqual(out.getvalue().count('"bot_started"'), 1)
        self.assertEqual(work.unopened, {})
        self.assertEqual(self.db.open_runs, [])

    def test_unwritten_open_keeps_new_runs_waiting_only_for_the_bound(self):
        work = self.two_bots()
        self.lose("b1_bot_run_open", written=False)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertTrue(work.cycle())
            # empty reads are no proof: no blind second open, no new run, never more than one unresolved open
            for _ in range(3):
                self.assertFalse(work.cycle())
            self.assertEqual(len(self.names("CALL b1_bot_run_open")), 1)
            self.assertEqual(len(work.unopened), 1)
            self.assertEqual(self.spawns[0], 0)
            self.assertIn('"beh_neisty"', out.getvalue())
            lost = next(iter(work.unopened))
            work.unopened[lost] -= spustac.Launcher.UNOPENED_SECONDS   # the bound passed
            self.assertTrue(work.cycle())
        self.assertIn('"beh_neisty_uplynul"', out.getvalue())
        self.assertEqual(len(self.names("CALL b1_bot_run_open")), 2)
        self.assertEqual(out.getvalue().count('"bot_started"'), 1)
        self.assertEqual(len(self.names("CALL b1_bot_run_end")), 1)   # only the bot that ran

    def test_lost_open_row_appearing_after_the_bound_is_ended_with_zero_answers(self):
        work = self.two_bots()
        self.lose("b1_bot_run_open", written=False)
        with mock.patch("sys.stdout", io.StringIO()):
            work.cycle()
            lost = next(iter(work.unopened))
            work.unopened[lost] -= spustac.Launcher.UNOPENED_SECONDS
            work.cycle()                                   # the wait ends, the other bot runs
            # the earlier statement commits only now: a row of this instance that no process ever served
            self.db.open_runs.append({"run_id": lost, "ended": 0, "launcher_id": work.instance, "pid": None,
                                      "proc_start": None, "stuck": 0})
            work.cycle()
        self.assertIn((lost, 0), self.names("CALL b1_bot_run_end"))
        self.assertIn((lost,), self.names("CALL b1_bot_run_close"))
        self.assertNotIn(lost, [r["run_id"] for r in self.db.open_runs])

    def test_no_connection_or_server_refusal_is_a_definite_answer_to_the_open(self):
        for mark in ("nexus_unsent", "nexus_answered"):
            work = self.two_bots()
            real, state = self.db.call, {"done": False}

            def call(sql, args=(), mark=mark, real=real, state=state):
                if sql.startswith("CALL b1_bot_run_open(") and not state["done"]:
                    state["done"] = True
                    problem = RuntimeError("odmietnute")
                    setattr(problem, mark, True)
                    raise problem
                return real(sql, args)
            self.db.call = call
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                self.assertTrue(work.cycle())
                self.assertEqual(work.unopened, {}, mark)
                self.assertTrue(work.cycle())
            self.assertEqual(out.getvalue().count('"bot_started"'), 1, mark)

    def test_database_tells_a_server_answer_from_a_lost_one(self):
        try:
            import pymysql
        except ImportError:
            self.skipTest("pymysql")

        class Cursor:
            def __init__(self, problem):
                self.problem = problem

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, args):
                raise self.problem

        class Connection:
            def __init__(self, problem):
                self.problem = problem

            def cursor(self):
                return Cursor(self.problem)

            def close(self):
                pass
        for problem, answered in ((pymysql.err.OperationalError(1644, "zly_beh"), True),
                                  (pymysql.err.InternalError(1213, "deadlock"), True),
                                  (pymysql.err.OperationalError(2013, "Lost connection (timed out)"), False),
                                  (pymysql.err.InterfaceError(0, ""), False),
                                  (pymysql.err.OperationalError(4025, "check constraint"), True)):
            with mock.patch.object(pymysql, "connect", lambda p=problem, **kw: Connection(p)):
                with self.assertRaises(pymysql.MySQLError) as got:
                    spustac.Database().call("CALL b1_bot_run_open()")
            self.assertEqual(getattr(got.exception, "nexus_answered", False), answered, problem)
            self.assertFalse(getattr(got.exception, "nexus_unsent", False))
        with mock.patch.object(pymysql, "connect", side_effect=pymysql.err.OperationalError(2002, "no socket")):
            with self.assertRaises(pymysql.MySQLError) as got:
                spustac.Database().call("CALL b1_bot_runs_open()")
        self.assertTrue(got.exception.nexus_unsent)

    def test_end_recorded_with_lost_answer_drops_its_proof(self):
        work = self.two_bots()
        self.lose("b1_bot_run_end", written=True)
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertTrue(work.cycle())
            self.assertEqual(len(work.dead_runs), 1)
            work.cycle()
        self.assertEqual(work.dead_runs, {})
        self.assertEqual(self.db.open_runs, [])

    def test_unreadable_proc_is_no_proof_that_a_process_ended(self):
        for problem, expected in ((PermissionError(13, "x"), spustac._PROC_UNREADABLE),
                                  (OSError(5, "x"), spustac._PROC_UNREADABLE),
                                  (FileNotFoundError(2, "x"), None), (ProcessLookupError(3, "x"), None)):
            with mock.patch("builtins.open", side_effect=problem):
                self.assertIs(spustac.proc_start(4242), expected, problem)
        with mock.patch("builtins.open", mock.mock_open(read_data=b"1 (x) R 1")):
            self.assertIs(spustac.proc_start(4242), spustac._PROC_UNREADABLE)
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        for answer, pid_proof, ends in ((spustac._PROC_UNREADABLE, True, False), (None, False, False), (None, True, True)):
            work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(False, code="vypnute")},
                             lambda r: {"ok": True, "pripojenia": live}, stub=STUB_MEASURE)
            work.pid_proof = pid_proof
            self.db.open_runs = [{"run_id": "c" * 32, "ended": 0, "launcher_id": "d" * 32, "pid": 4242,
                                  "proc_start": 7, "stuck": 0}]
            with mock.patch.object(spustac, "proc_start", lambda pid, a=answer: a), \
                    mock.patch("sys.stdout", io.StringIO()) as out:
                self.assertFalse(work.cycle())
            self.assertEqual(bool(self.names("CALL b1_bot_run_end")), ends, (answer, pid_proof))
            self.assertEqual('"bot_stuck"' in out.getvalue(), not ends)

    def test_failed_measurement_never_uses_the_older_admission(self):
        # R7 0090 po nasadení (5): allowed by a measurement older than a minute, the new reading fails: no run
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted()},
                         lambda r: {"ok": True, "pripojenia": live, "token": "tok"})
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertFalse(work.cycle())
        self.assertFalse(any(r.get("op") == "grant" for r in self.requests))
        self.assertEqual(self.names("CALL b1_bot_run_open"), [])
        self.assertIn('"meranie_neuspesne"', out.getvalue())

    def keep_alive(self):
        """spustac.stop that leaves the child running (R7 2001377 k1, 5: a really live stuck process); killed at cleanup."""
        held = []

        def stop(child):
            if child is not None and child not in held:
                held.append(child)
            return False

        def cleanup():
            for child in held:
                if child.poll() is None:
                    child.kill()
                child.wait(10)
                for pipe in (child.stdin, child.stdout, child.stderr):
                    try:
                        pipe.close()
                    except Exception:
                        pass
        self.addCleanup(cleanup)
        return stop, held

    def test_measuring_process_that_does_not_end_stops_the_cycle(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted()},
                         lambda r: {"ok": True, "pripojenia": live, "token": "tok"})
        stop, held = self.keep_alive()
        with mock.patch.object(spustac, "stop", stop), mock.patch("sys.stdout", io.StringIO()):
            self.assertFalse(work.cycle())
            self.assertIsNotNone(work.stuck)
            self.assertIsNone(work.stuck[1].poll())   # the measuring process really still runs
            self.assertFalse(work.cycle())
            self.assertIsNone(held[0].poll())
        self.assertFalse(any(r.get("op") == "grant" for r in self.requests))
        self.assertEqual(self.spawns[0], 1)   # the measuring run only

    def test_measuring_process_stuck_in_settle_closes_nothing_and_measures_no_more(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": admitted(fresh=True)},
                         lambda r: {"ok": True, "pripojenia": live, "token": "tok"}, stub=STUB_MEASURE)
        self.db.open_runs = [{"run_id": "c" * 32, "ended": 1, "launcher_id": work.instance, "pid": None,
                              "proc_start": None, "stuck": 0}]
        stop, held = self.keep_alive()
        with mock.patch.object(spustac, "stop", stop), mock.patch("sys.stdout", io.StringIO()):
            self.assertFalse(work.cycle())
            self.assertIsNotNone(work.stuck)
            self.assertIsNone(held[0].poll())
            work.measure_after = 0.0   # even past the retry minute nothing measures next to it
            self.assertFalse(work.cycle())
        self.assertEqual(self.names("CALL b1_bot_run_close"), [])
        self.assertNotIn("CALL b1_bot_queue", [sql.split("(")[0] for sql, _ in self.db.calls])
        self.assertEqual(self.spawns[0], 1)
        self.assertEqual(len(self.db.open_runs), 1)

    def test_stuck_measurement_of_the_first_of_two_bots_stops_before_the_second(self):
        work = self.two_bots()
        for aid in ("idt_a", "idt_b"):
            self.db.admission[aid] = admitted()   # both allowed by an old measurement
        stop, held = self.keep_alive()
        with mock.patch.object(spustac, "stop", stop), mock.patch("sys.stdout", io.StringIO()):
            self.assertFalse(work.cycle())
        self.assertEqual(len(self.names("CALL b1_bot_admission")), 1)   # the second bot is not even looked at
        self.assertEqual(self.spawns[0], 1)
        self.assertFalse(any(r.get("op") == "grant" for r in self.requests))
        self.assertIsNone(held[0].poll())

    def test_failed_measurement_on_both_paths_never_runs_on_the_old_admission(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        for first in (admitted(), admitted(False, code="bez_merania")):
            work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")], {"idt_a": [first, admitted()]},
                             lambda r: {"ok": True, "pripojenia": live, "token": "tok"})
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                self.assertFalse(work.cycle())        # the reading fails
                self.assertFalse(work.cycle())        # within the retry minute: no reading, the old one is not used
                work.measure_after = 0.0
                self.assertFalse(work.cycle())        # it fails again
            self.assertFalse(any(r.get("op") == "grant" for r in self.requests), first["code"])
            self.assertEqual(self.names("CALL b1_bot_run_open"), [], first["code"])
            self.assertEqual(out.getvalue().count('"meranie_neuspesne"'), 3, first["code"])

    def test_other_start_time_or_missing_pid_is_no_proof_without_comparable_pids(self):
        live = [{"pripojenie": "con_00000000000000a1", "generacia": 1, "identita": "iris", "identita_id": "idt_a"}]
        for answer in (8, None):
            for pid_proof, ends in ((False, False), (True, True)):
                work = self.make([queue_row("idt_a", "iris", "con_00000000000000a1")],
                                 {"idt_a": admitted(False, code="vypnute")},
                                 lambda r: {"ok": True, "pripojenia": live}, stub=STUB_MEASURE)
                work.pid_proof = pid_proof
                self.db.open_runs = [{"run_id": "c" * 32, "ended": 0, "launcher_id": "d" * 32, "pid": 4242,
                                      "proc_start": 7, "stuck": 0}]
                with mock.patch.object(spustac, "proc_start", lambda pid, a=answer: a), \
                        mock.patch("sys.stdout", io.StringIO()) as out:
                    self.assertFalse(work.cycle())
                self.assertEqual(bool(self.names("CALL b1_bot_run_end")), ends, (answer, pid_proof))
                self.assertEqual('"bot_stuck"' in out.getvalue(), not ends, (answer, pid_proof))

    def test_cut_stat_record_is_unreadable(self):
        full = b"4242 (bot (x)) S " + b" ".join(str(n).encode() for n in range(4, 53)) + b"\n"
        fields = full[full.rindex(b")") + 2:].split()
        self.assertEqual(fields[19], b"22")
        cut22 = full[:full.index(b" 22 ") + 2]            # cut inside field 22: "2" of "22"
        for data, expected in ((full, 22), (full[:-1], spustac._PROC_UNREADABLE),
                               (cut22, spustac._PROC_UNREADABLE), (cut22 + b"\n", spustac._PROC_UNREADABLE),
                               (full[:full.index(b" 23 ")] + b"\n", spustac._PROC_UNREADABLE),
                               (full.replace(b" 22 ", b" 2x "), spustac._PROC_UNREADABLE)):
            with mock.patch("builtins.open", mock.mock_open(read_data=data)):
                self.assertEqual(spustac.proc_start(4242), expected, data[-30:])

    def proc_tree(self, nspid=None, link=None, options=b"rw", one=True, extra=b"", ns="pid:[4026531836]"):
        import tempfile
        root = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, root)
        me = root / str(os.getpid())
        me.mkdir()
        (root / "self").symlink_to(link or str(os.getpid()))
        (me / "ns").mkdir()
        if ns is not None:
            (me / "ns" / "pid").symlink_to(ns)
        nspid = [str(os.getpid())] if nspid is None else nspid
        (me / "status").write_bytes(b"Name:\tx\n" + (b"NSpid:\t" + "\t".join(nspid).encode() + b"\n" if nspid else b""))
        (me / "mountinfo").write_bytes(b"21 1 0:20 / /sys rw - sysfs sysfs rw\n"
                                       b"22 1 0:21 / /proc rw,nosuid shared:12 - proc proc " + options + b"\n" + extra)
        if one:
            (root / "1").mkdir()
            (root / "1" / "stat").write_bytes(b"1 (init) S 0\n")
        return str(root)

    def test_pid_proof_needs_the_initial_pid_namespace_and_a_procfs_that_hides_nothing(self):
        self.assertTrue(spustac.proc_pid_proof(self.proc_tree()))
        self.assertTrue(spustac.proc_pid_proof(self.proc_tree(options=b"rw,hidepid=0")))
        self.assertTrue(spustac.proc_pid_proof(self.proc_tree(options=b"rw,hidepid=off")))
        self.assertEqual(spustac.PID_INIT_INO, 4026531836)
        for case in (dict(nspid=[str(os.getpid()), "7"]),            # second process of a private PID namespace
                     dict(ns="pid:[4026532001]"),                    # R7 k2: own procfs of a private namespace, one NSpid
                     dict(ns=None),                                  # namespace link unreadable
                     dict(nspid=[]),                                 # no NSpid: no proof
                     dict(link="99999999"),                          # procfs of another PID namespace
                     dict(options=b"rw,hidepid=2"), dict(options=b"rw,hidepid=invisible"),
                     dict(options=b"rw,hidepid=1"), dict(options=b"rw,subset=pid"),
                     dict(one=False),                                # pid 1 unreadable
                     dict(extra=b"30 22 0:40 / /proc rw - proc proc rw,hidepid=2\n")):   # the last mount hides
            self.assertFalse(spustac.proc_pid_proof(self.proc_tree(**case)), case)
        self.assertFalse(spustac.proc_pid_proof("/nonexistent-proc"))
        tree = self.proc_tree()
        with mock.patch.object(spustac.os, "getpid", return_value=1):
            self.assertFalse(spustac.proc_pid_proof(tree))

    def test_pid_proof_is_false_for_a_process_above_pid_1_of_a_private_namespace(self):
        # R7 2001377 k2: a real private PID namespace with its own procfs (unshare -pf --mount-proc), the checking
        # process is not its pid 1 and NSpid lists one number; skipped where unshare is not permitted
        import shutil
        unshare = shutil.which("unshare")
        if unshare is None:
            self.skipTest("unshare")
        script = ("import json,os,sys;sys.path.insert(0,%r);import grok_nexus_spustac as s;"
                  "nspid=[l.split()[1:] for l in open('/proc/self/status') if l.startswith('NSpid')];"
                  "print(json.dumps([os.getpid(), nspid, s.proc_pid_proof()]))") % str(ROOT / "foundation")
        # R7 k3 (drobny): only an unusable unshare skips; once it works, the checked run must succeed
        probe = subprocess.run([unshare, "-pf", "--mount-proc", "true"], capture_output=True, text=True, timeout=60)
        if probe.returncode != 0:
            self.skipTest("unshare: " + probe.stderr.strip()[:80])
        run = subprocess.run([unshare, "-pf", "--mount-proc", "sh", "-c", '"$0" -I -B -c "$1"; exit $?', sys.executable, script],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        pid, nspid, proof = json.loads(run.stdout)
        self.assertGreater(pid, 1)                  # not the namespace's pid 1 (sh is)
        self.assertEqual(nspid, [[str(pid)]])       # NSpid lists one number: the case NSpid alone gets wrong
        self.assertIs(proof, False)

    def test_new_instance_waits_the_bound_for_a_lost_open_of_the_previous_one(self):
        work = self.two_bots()
        work.open_after = time.monotonic() + spustac.Launcher.UNOPENED_SECONDS   # as a freshly started launcher
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertFalse(work.cycle())
            self.assertEqual(self.names("CALL b1_bot_run_open"), [])
            self.assertIn('"beh_po_starte"', out.getvalue())
            # the previous instance's lost open commits late: a row without a process is ended with 0 answers
            self.db.open_runs.append({"run_id": "e" * 32, "ended": 0, "launcher_id": "f" * 32, "pid": None,
                                      "proc_start": None, "stuck": 0})
            work.born -= spustac.GUARD_GRACE_SECONDS
            work.open_after = 0.0
            self.assertTrue(work.cycle())
        self.assertIn(("e" * 32, 0), self.names("CALL b1_bot_run_end"))
        self.assertEqual(len(self.names("CALL b1_bot_run_open")), 1)
        self.assertEqual(out.getvalue().count('"bot_started"'), 1)
        fresh = self.two_bots()
        new = spustac.Launcher(fresh.entry, fresh.grok, fresh.db)
        self.assertGreaterEqual(new.open_after - new.born, spustac.Launcher.UNOPENED_SECONDS)

    def test_the_bound_counts_from_the_start_of_the_open_and_is_checked_before_opening(self):
        work = self.two_bots()
        state = self.lose("b1_bot_run_open", written=False, delay=0.05)
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertTrue(work.cycle())
        lost, began = next(iter(work.unopened.items()))
        self.assertLessEqual(began + 0.04, state["raised_at"])       # counted from before the call, not its failure
        out = io.StringIO()
        with mock.patch.object(work, "settle", lambda: True), mock.patch("sys.stdout", out):
            self.assertFalse(work.cycle())                           # within the bound: no run
            work.unopened[lost] -= spustac.Launcher.UNOPENED_SECONDS # it passes after settle()
            self.assertTrue(work.cycle())
        self.assertIn('"beh_neisty_uplynul"', out.getvalue())
        self.assertEqual(len(self.names("CALL b1_bot_run_open")), 2)


PROBE = r"""
import errno, json, socket, sys
out = {}
for name in sys.argv[1:]:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            s.connect(name)
        out[name] = "connected"
    except OSError as e:
        out[name] = errno.errorcode.get(e.errno, str(e.errno))
for kind, label in ((socket.SOCK_STREAM, "pair_stream"), (socket.SOCK_DGRAM, "pair_dgram")):
    try:
        a, b = socket.socketpair(socket.AF_UNIX, kind); a.close(); b.close(); out[label] = "ok"
    except OSError as e:
        out[label] = errno.errorcode.get(e.errno, str(e.errno))
try:
    socket.socket(socket.AF_INET, socket.SOCK_STREAM).close(); out["inet"] = "ok"
except OSError as e:
    out["inet"] = errno.errorcode.get(e.errno, str(e.errno))
try:
    out["dns"] = "ok" if socket.getaddrinfo("localhost", 443, type=socket.SOCK_STREAM) else "empty"
except OSError as e:
    out["dns"] = type(e).__name__
print(json.dumps(out, sort_keys=True))
"""


class IsolationB1(unittest.TestCase):
    """Doplnok 2: the bot process (here the same uid as the listening sockets) reaches no unix socket."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="b1-izolacia-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        # paths shaped like the real ones: MariaDB and the holder's MCP socket (synthetic, in a temporary dir)
        self.paths = [root / "run/mysqld/mysqld.sock", root / ("run/user/%d/redimo-nexus-mcp.sock" % os.getuid())]
        for path in self.paths:
            path.parent.mkdir(parents=True)
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(path))
            listener.listen(8)
            self.addCleanup(listener.close)

    def probe(self, filtered):
        wrap = [sys.executable, "-I", "-B", str(ROOT / "foundation/grok_nexus_seccomp.py"), "--"] if filtered else []
        # as root (QA container) the probe runs unprivileged, as the bot does under the holder's uid
        drop = dict(user=65534, group=65534, extra_groups=[]) if os.getuid() == 0 else {}
        if drop:
            for path in self.paths:
                os.chmod(path, 0o777)
                for folder in (path.parent, *path.parent.parents):
                    if str(folder).startswith(tempfile.gettempdir() + "/b1-izolacia-"):
                        os.chmod(folder, 0o755)
        done = subprocess.run(wrap + [sys.executable, "-I", "-B", "-c", PROBE] + [str(p) for p in self.paths],
                              capture_output=True, timeout=30, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                              cwd="/", **drop)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])
        return json.loads(done.stdout)

    def test_without_filter_the_test_sockets_are_reachable(self):
        seen = self.probe(False)
        self.assertEqual([seen[str(p)] for p in self.paths], ["connected", "connected"])

    def test_filter_refuses_db_and_mcp_sockets_and_keeps_network(self):
        seen = self.probe(True)
        self.assertEqual([seen[str(p)] for p in self.paths], ["EACCES", "EACCES"])
        self.assertEqual((seen["pair_stream"], seen["pair_dgram"]), ("ok", "EACCES"))
        self.assertEqual((seen["inet"], seen["dns"]), ("ok", "ok"))

    def test_filter_program_and_wrapper_usage(self):
        import grok_nexus_seccomp as sc
        raw = sc.program()
        self.assertEqual(len(raw) % 8, 0)
        self.assertLess(len(raw) // 8, 64)
        done = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "foundation/grok_nexus_seccomp.py"), "--", "relative"],
                              capture_output=True, timeout=30)
        self.assertEqual((done.returncode, done.stderr.strip()), (64, b"grok_nexus_seccomp_usage"))
        self.assertEqual(spustac.RUNNER[:len(spustac.SECCOMP)], spustac.SECCOMP)
        self.assertEqual(spustac.SECCOMP[3], str(ROOT / "foundation/grok_nexus_seccomp.py"))


class Static(unittest.TestCase):
    def test_migration_appended_and_existing_units_unchanged(self):
        manifest = json.loads((ROOT / "foundation/schema-migrations.json").read_text())
        units = manifest["units"]
        ids = [u["id"] for u in units]
        self.assertEqual(units[ids.index("0089")]["file"], "b1-grok-nexus.sql")
        # R6a3e appends 0089 right after 0085; a later release keeps that prefix and appends after it (qms 7130).
        self.assertEqual(ids[ids.index("0085") + 1], "0089")
        for unit in units:
            data = (ROOT / "foundation" / unit["file"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), unit["sha256"], unit["file"])
        self.assertEqual(len({u["id"] for u in units}), len(units))
        # 0090 (the launcher's own measurement) is appended at the end, after 0086-0088 (architect 11. 12.)
        self.assertEqual(ids[-6:], ["0085", "0089", "0086", "0087", "0088", "0090"])
        self.assertEqual((units[-1]["file"], units[-1]["kind"]), ("b1-grok-measure.sql", "expand"))

    def test_measure_unit_grants_only_the_launcher_and_writes_only_measurements(self):
        import re
        text = (ROOT / "foundation/b1-grok-measure.sql").read_text()
        body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
        procedures = ["b1_grok_window", "b1_bot_run_open", "b1_bot_run_proc", "b1_bot_run_stuck", "b1_bot_run_end",
                      "b1_bot_run_close", "b1_bot_runs_open"]
        # R7 0090 kolo 2 (1, 2, 3): atomic checks, a charge only after the end, a reset charged with an upper bound
        self.assertEqual(body.count("SET TRANSACTION ISOLATION LEVEL READ COMMITTED;\n    START TRANSACTION;"), 2)
        self.assertIn("IF after_at IS NULL OR after_at<v_ended THEN", body)
        self.assertIn("CASE WHEN after_reset<>v_reset THEN (100-v_before)+after_used", body)
        self.assertIn("AND w.measured_at BETWEEN v_started AND after_at", body)
        self.assertIn("reset_crossed=(after_reset<>v_reset)", body)
        self.assertIn("OR EXISTS (SELECT 1 FROM b1_bot_run o WHERE o.run_id<>rid", body)
        self.assertEqual(re.findall(r"GRANT[^;]*;", body),
                         ["GRANT EXECUTE ON PROCEDURE nexus.%s TO 'nexus-grok-nexus'@'localhost';" % p for p in procedures])
        self.assertEqual(re.findall(r"CREATE OR REPLACE PROCEDURE (\w+)", body), procedures)
        self.assertEqual(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", body), ["b1_bot_run", "b1_bot_run_audit"])
        self.assertEqual(re.findall(r"INSERT INTO (\w+)", body),
                         ["seat_limit_window", "b1_bot_run", "b1_bot_run_audit", "b1_bot_run_audit", "b1_bot_usage"])
        self.assertEqual(re.findall(r"INSERT IGNORE INTO (\w+)", body), ["data_class"])
        self.assertIn("('b1_bot_run','','T1','while_active'", body)
        self.assertEqual(set(re.findall(r"UPDATE (\w+) SET", body)), {"b1_bot_run"})
        for forbidden in ("DELETE", "DROP", "ALTER", "CREATE USER", "TRIGGER", "REVOKE", "PREPARE", "EXECUTE IMMEDIATE"):
            self.assertNotIn(forbidden, body.upper(), forbidden)
        self.assertIn("'b1:spustac','device_app'", body)
        self.assertIn("SQL SECURITY DEFINER", body)

    def test_no_redimo_dependency_and_no_manager_login(self):
        for name in ("foundation/b1-grok-nexus.sql", "foundation/b1-grok-measure.sql", "foundation/grok_nexus_spustac.py",
                     "foundation/grok_nexus_bot.py",
                     "foundation/grok_nexus_model.py", "foundation/grokbot-grok-nexus.unit"):
            # statements only: comments and docstrings may name what B1 deliberately does not use
            text = "\n".join(line for line in (ROOT / name).read_text().splitlines()
                             if not line.lstrip().startswith(("--", "#")))
            if name.endswith(".py"):
                import ast
                tree = ast.parse(text)
                docs = [ast.get_docstring(node, clean=False) for node in ast.walk(tree)
                        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))]
                for doc in filter(None, docs):
                    text = text.replace(doc, "")
            for forbidden in ("192.168.", "x-hub", "X-Hub", ".230", "task_agent_binding", "-grok'", "api.x.ai", "XAI_API_KEY="):
                self.assertNotIn(forbidden, text, (name, forbidden))

    def test_copies_of_gateway_in_release_match(self):
        for name in ("brana_boti.py", "most.py", "texty.py", "ulozisko_brany.py"):
            self.assertEqual((ROOT / "brana-botov" / name).read_bytes(), (ROOT / "foundation" / ("grokbot-k7-" + name)).read_bytes(), name)

    def test_unit_hardening(self):
        unit = (ROOT / "foundation/grokbot-grok-nexus.unit").read_text()
        for line in ("NoNewPrivileges=yes", "ProtectSystem=strict", "CapabilityBoundingSet=CAP_SETUID CAP_SETGID CAP_SETPCAP",
                     "SecureBits=noroot noroot-locked", "UnsetEnvironment=LD_PRELOAD LD_LIBRARY_PATH PYTHONPATH PYTHONHOME PYTHONSTARTUP XAI_API_KEY",
                     "RestrictSUIDSGID=yes", "PrivateTmp=yes", "User=nexus-grok-nexus"):
            self.assertIn(line, unit)
        hidden = " ".join(x.split("=", 1)[1] for x in unit.splitlines() if x.startswith("InaccessiblePaths="))
        self.assertIn("-/usr/bin/sh", hidden.split())
        self.assertIn("-/var/lib/mysql", hidden.split())   # doplnok 2: no database files
        for line in ("RestrictNamespaces=yes", "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6"):
            self.assertIn(line, unit)   # the seccomp filter adds to the unit, it weakens nothing


if __name__ == "__main__":
    unittest.main(verbosity=2)
