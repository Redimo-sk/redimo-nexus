#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The schema gate of the owner store: only a register that shows a schema of this release opens reads and writes.
No database: the store's session and register check are replaced. tools/test-schema-migrations.sh repeats the
three cases against MariaDB (register not readable, installation before the runner, database reachable later)."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import maria_owner  # noqa: E402


class Error(Exception):
    pass


class Driver:
    MySQLError = Error


FP = ("instance-1", "nexus", "1", "/data/", "register-digest-1")


class Cursor:
    """The operation's own connection: answers the identity and register digest query."""
    def __init__(self, s):
        self.s = s

    def execute(self, sql, *args):
        assert sql == maria_owner.SCHEMA_FINGERPRINT, sql

    def fetchone(self):
        return dict(zip(("instance", "db", "server", "datadir", "register"), self.s.current))


def store(states):
    """A store whose register check returns (or raises) the given states in turn."""
    s = object.__new__(maria_owner.OwnerStore)
    s.driver = Driver
    s._schema = {"state": "unavailable", "reasons": ["schema register not checked yet"]}
    s._schema_at = None
    s._schema_lock = maria_owner.threading.Lock()
    s.sessions = 0
    s.current = FP
    queue = list(states)

    def check():
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return {"state": item, "reasons": [], "fingerprint": s.current if item == "ok" else None}

    @contextmanager
    def session():
        s.sessions += 1
        yield Cursor(s)
    s.schema_state = check
    s._session = session
    return s


class Gate(unittest.TestCase):
    def setUp(self):
        self.retry, self.refresh = maria_owner.SCHEMA_RETRY, maria_owner.SCHEMA_REFRESH
        maria_owner.SCHEMA_RETRY = maria_owner.SCHEMA_REFRESH = 0

    def tearDown(self):
        maria_owner.SCHEMA_RETRY, maria_owner.SCHEMA_REFRESH = self.retry, self.refresh

    def closed(self, s, state):
        with self.assertRaises(maria_owner.SchemaNotVerified) as ctx:
            with s.cursor():
                pass
        self.assertEqual(ctx.exception.state["state"], state)
        self.assertIsInstance(ctx.exception, maria_owner.DatabaseUnavailable)  # existing paths answer 503
        self.assertEqual(s.sessions, 0, "a closed store must not open a session")

    def test_every_state_but_ok_stays_closed(self):
        for state in ("unverifiable", "unregistered", "upgrade_pending", "incompatible"):
            self.closed(store([state]), state)

    def test_unreachable_database_closes_and_a_later_check_opens(self):
        s = store([maria_owner.DatabaseUnavailable(), "ok"])
        self.closed(s, "unavailable")
        with s.cursor():
            pass
        self.assertEqual(s.sessions, 1)

    def test_open_store_closes_when_the_register_stops_matching(self):
        s = store(["ok", "incompatible"])
        with s.cursor():
            pass
        self.closed_after_open(s)

    def closed_after_open(self, s):
        with self.assertRaises(maria_owner.SchemaNotVerified):
            with s.cursor():
                pass
        self.assertEqual(s.sessions, 1)

    def test_another_database_is_refused_at_once(self):
        # R7 V3 zmiešané-1 finding 1: the success is bound to the database the operation uses; no 60 s window.
        maria_owner.SCHEMA_REFRESH = 3600
        s = store(["ok", "ok"])
        with s.cursor():
            pass
        for changed in (("instance-2",) + FP[1:], FP[:4] + ("register-digest-2",), FP[:2] + ("2",) + FP[3:]):
            s.current = changed
            with self.assertRaises(maria_owner.SchemaNotVerified) as ctx:
                with s.cursor():
                    raise AssertionError("an operation ran on an unverified database")
            self.assertEqual(ctx.exception.state["state"], "unavailable")
            self.assertEqual(s.schema_status()["state"], "ok")  # a full check of the new database decides again
            s.current = FP
            s._schema["fingerprint"] = FP
        s.current = (None,) * 5   # register or identity gone: the digest query answers NULL
        with self.assertRaises(maria_owner.SchemaNotVerified):
            with s.cursor():
                pass

    def test_a_failing_check_closes_with_503_not_500(self):
        # claude-r7-cam B6: an error outside DatabaseUnavailable keeps the store closed.
        self.closed(store([ValueError("manifest")]), "unavailable")
        self.assertIn("schema check failed: KeyError", store([KeyError("x")]).schema_status()["reasons"][0])

    def test_check_waits_between_attempts(self):
        maria_owner.SCHEMA_RETRY = 3600
        s = store([maria_owner.DatabaseUnavailable(), "ok"])
        self.closed(s, "unavailable")
        self.closed(s, "unavailable")  # no new check before the retry interval

    def test_register_errors_are_told_apart(self):
        for code, state in ((1142, "unverifiable"), (1146, "unregistered")):
            s = object.__new__(maria_owner.OwnerStore)
            s.driver = Driver

            class Cursor:
                def execute(self, sql, code=code):
                    raise Error(code, "schema_migration")

            @contextmanager
            def session():
                yield Cursor()
            s._session = session
            self.assertEqual(maria_owner.OwnerStore.schema_state(s)["state"], state)


class GateHTTP(unittest.TestCase):
    """The owner handler answers 503 schema_unverified before any route while the store is closed, serves the
    console's own files, and opens when the store does. Real loopback HTTP, synthetic store."""

    def test_closed_store_answers_before_any_route(self):
        import contextlib
        from http.client import HTTPConnection
        from http.server import ThreadingHTTPServer
        import io
        import json
        import queue
        from unittest.mock import Mock, patch
        import nexus
        import onboarding
        state = {"state": "unverifiable"}
        started = queue.Queue()

        class Server(ThreadingHTTPServer):
            def serve_forever(self):
                started.put(self)
                super().serve_forever(.01)

        class Store:
            def __init__(self, *_):
                pass

            def schema_status(self):
                return {"state": state["state"], "reasons": []}

            @contextlib.contextmanager
            def cursor(self):
                if state["state"] != "ok":
                    raise AssertionError("closed store was used")
                yield Mock()

        def get(server, route):
            c = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            c.request("GET", route)
            r = c.getresponse()
            body = r.read()
            c.close()
            return r.status, body

        err = io.StringIO()
        with patch.object(nexus, "ThreadingHTTPServer", Server), patch.object(nexus, "HTTPServer", Server), \
                patch.object(nexus, "OwnerStore", Store), patch.object(onboarding, "Onboarding", Mock()), \
                patch.object(sys, "argv", ["nexus", "--no-browser", "--mariadb-socket", "fixture"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            t = __import__("threading").Thread(target=nexus.main, daemon=True)
            t.start()
            srv = started.get(timeout=5)
            try:
                self.assertIn("unverifiable", err.getvalue())  # the start names the state
                for route in ("/state", "/vault/status", "/notifications"):
                    status, body = get(srv, route)
                    self.assertEqual((status, json.loads(body)),
                                     (503, {"error": "schema_unverified", "state": "unverifiable"}), route)
                self.assertEqual(get(srv, "/")[0], 200)  # the console itself loads and shows the reason
                state["state"] = "ok"
                self.assertEqual(get(srv, "/state")[0], 403)  # open: the usual owner check answers again
            finally:
                srv.shutdown()
                t.join(3)


if __name__ == "__main__":
    unittest.main()
