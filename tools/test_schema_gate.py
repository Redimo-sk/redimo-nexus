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
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import maria_owner  # noqa: E402


class Error(Exception):
    pass


class Driver:
    MySQLError = Error


IDENTITY = ("instance-1", "nexus", "1", "/data/")


def unit(seq, sha="a" * 64):
    return {"unit_id": "%04d" % seq, "seq": seq, "file_name": "unit-%04d-%s.sql" % (seq, "x" * 40),
            "sha256": sha, "kind": "expand", "state": "applied"}


ROWS = [unit(n) for n in range(1, 30)]   # serialised well over 1024 B
FP = IDENTITY + (maria_owner.register_digest(ROWS),)


def result(identity, rows, units=None):
    """A SCHEMA_CHECK result: every register row carries the identity and the count of the same statement."""
    n = len(rows) if units is None else units
    return [dict(r, units=n, **dict(zip(maria_owner.IDENTITY_COLUMNS, identity))) for r in rows]


class Cursor:
    """The operation's own connection: answers the one identity-and-register statement."""
    def __init__(self, s):
        self.s = s

    def execute(self, sql, *args):
        assert sql == maria_owner.SCHEMA_CHECK, sql
        self.s.statements += 1

    def fetchall(self):
        return result(self.s.identity, self.s.rows, self.s.units)


def store(states):
    """A store whose register check returns (or raises) the given states in turn."""
    s = object.__new__(maria_owner.OwnerStore)
    s.driver = Driver
    s._schema = {"state": "unavailable", "reasons": ["schema register not checked yet"]}
    s._schema_at = None
    s._schema_lock = maria_owner.threading.Lock()
    s.sessions = 0
    s.identity, s.rows, s.units, s.statements = IDENTITY, list(ROWS), None, 0
    queue = list(states)

    def check():
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        fp = maria_owner.fingerprint_of(result(s.identity, s.rows, s.units))
        return {"state": item, "reasons": [], "fingerprint": fp if item == "ok" else None}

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
        last = dict(ROWS[-1], sha256="0" * 64)
        for identity, rows in ((("instance-2",) + IDENTITY[1:], ROWS), (IDENTITY, ROWS[:-1] + [last]),
                               (IDENTITY[:2] + ("2",) + IDENTITY[3:], ROWS)):
            s.identity, s.rows = identity, rows
            with self.assertRaises(maria_owner.SchemaNotVerified) as ctx:
                with s.cursor():
                    raise AssertionError("an operation ran on an unverified database")
            self.assertEqual(ctx.exception.state["state"], "unavailable")
            s.identity, s.rows = IDENTITY, list(ROWS)
            self.assertEqual(s.schema_status()["state"], "ok")  # a full check of the matching database opens again
        s.rows = []   # register empty or gone: no digest
        with self.assertRaises(maria_owner.SchemaNotVerified):
            with s.cursor():
                pass

    def test_digest_covers_the_whole_register(self):
        # R7 V3 zmiešané-1 finding 1: no GROUP_CONCAT (cut by group_concat_max_len); every row and column counts.
        self.assertGreater(len(repr(ROWS)), 1024)
        self.assertNotIn("GROUP_CONCAT", maria_owner.SCHEMA_CHECK.upper())
        base = maria_owner.register_digest(ROWS)
        for column in maria_owner.REGISTER_COLUMNS:
            changed = ROWS[:-1] + [dict(ROWS[-1], **{column: 999 if column == "seq" else "changed"})]
            self.assertNotEqual(maria_owner.register_digest(changed), base, column)
        self.assertNotEqual(maria_owner.register_digest(ROWS[:-1]), base)
        self.assertEqual(maria_owner.register_digest(list(reversed(ROWS))), base)  # order of the read does not count
        self.assertIsNone(maria_owner.register_digest([]))

    def test_verified_digest_is_the_one_of_the_approved_rows(self):
        # R7 V3 zmiešané-1 finding 2: the register changes after compare() read it (READ COMMITTED); the stored
        # fingerprint must still be the one of the approved rows, so the next operation closes.
        s = object.__new__(maria_owner.OwnerStore)
        s.driver = Driver
        approved = [dict(r) for r in ROWS]
        reads = []

        class Read:
            def execute(self, sql, *args):
                reads.append(sql)

            def fetchall(self):
                if len(reads) == 1:
                    return result(IDENTITY, approved)
                return result(IDENTITY, ROWS[:-1] + [dict(ROWS[-1], sha256="0" * 64)])  # a later read: new register

        @contextmanager
        def session():
            yield Read()
        s._session = session
        import nexus_migrate
        with unittest.mock.patch.object(nexus_migrate, "load_manifest", return_value=({}, None)), \
                unittest.mock.patch.object(nexus_migrate, "compare", return_value=([], [])):
            state = maria_owner.OwnerStore.schema_state(s)
        self.assertEqual(state["state"], "ok")
        self.assertEqual(state["fingerprint"], IDENTITY + (maria_owner.register_digest(approved),))
        self.assertEqual(reads, [maria_owner.SCHEMA_CHECK])

    def test_identity_and_register_come_from_one_statement(self):
        # R7 V3 cielená kontrola, blokujúci 2: one statement, one read view, at every isolation level.
        q = maria_owner.SCHEMA_CHECK
        for part in ("instance_identity", "schema_migration", "@@server_id", "@@datadir", "DATABASE()"):
            self.assertIn(part, q)
        maria_owner.SCHEMA_REFRESH = 3600
        s = store(["ok"])
        with s.cursor():
            pass
        self.assertEqual(s.statements, 1, "the operation's check must be a single statement")
        mixed = result(IDENTITY, ROWS[:1], len(ROWS)) + result(IDENTITY[:2] + ("2",) + IDENTITY[3:], ROWS[1:], len(ROWS))
        self.assertTrue(maria_owner.register_complete(mixed))   # complete, but from two identities
        self.assertIsNone(maria_owner.fingerprint_of(mixed))

    def test_a_cut_read_keeps_the_gate_closed(self):
        # R7 V3 cielená kontrola, blokujúci 1: sql_select_limit (or any cut) returns fewer rows than the register
        # holds; the explicit LIMIT overrides the setting and a short read never opens or stays open.
        self.assertIn("LIMIT 18446744073709551615", maria_owner.SCHEMA_CHECK)
        self.assertIsNone(maria_owner.fingerprint_of(result(IDENTITY, ROWS, len(ROWS) + 1)))
        self.assertIsNone(maria_owner.fingerprint_of([]))
        maria_owner.SCHEMA_REFRESH = 3600
        s = store(["ok"])
        with s.cursor():
            pass
        s.units = len(ROWS) + 1          # one unit more than the read returned
        with self.assertRaises(maria_owner.SchemaNotVerified):
            with s.cursor():
                raise AssertionError("an operation ran on a register read only in part")
        t = object.__new__(maria_owner.OwnerStore)
        t.driver = Driver

        class Cut:
            def execute(self, sql, *args):
                pass

            def fetchall(self):
                return result(IDENTITY, ROWS, len(ROWS) + 1)

        @contextmanager
        def session():
            yield Cut()
        t._session = session
        self.assertEqual(maria_owner.OwnerStore.schema_state(t)["state"], "unavailable")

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


class OwnerRoutesHTTP(unittest.TestCase):
    """A permitted owner request on real loopback HTTP: the store closes on the operation's own connection
    (thread-primary, R7 V3 zmiešané-1 finding 4) or its schema check fails (B6, oprava-ostatné finding 2)."""

    def serve(self, make_store, routes):
        import contextlib
        from http.client import HTTPConnection
        from http.server import ThreadingHTTPServer
        import io
        import json
        import queue
        from unittest.mock import Mock, patch
        import agent_dispatch
        import lan_tls
        import nexus
        import onboarding
        import risk_consent
        started = queue.Queue()

        class Server(ThreadingHTTPServer):
            def serve_forever(self):
                started.put(self)
                super().serve_forever(.01)

        class Access:
            def __init__(self, *_):
                pass

            def uid(self, key):
                return 4242 if key == "owner-fixture" else None

            def close(self):
                pass

        class Consent:
            def __init__(self, *_):
                pass

            def snapshot(self, actor):
                return {"accepted": True}

        answers = {}
        with patch.object(nexus, "ThreadingHTTPServer", Server), patch.object(nexus, "HTTPServer", Server), \
                patch.object(nexus, "OwnerStore", lambda *_: make_store()), patch.object(nexus, "OwnerAccess", Access), \
                patch.object(onboarding, "Onboarding", Mock()), patch.object(risk_consent, "Consent", Consent), \
                patch.object(risk_consent, "unix_actor", lambda uid: "unix:fixture-owner"), \
                patch.object(lan_tls, "listener", lambda *a, **k: contextlib.nullcontext()), \
                patch.object(agent_dispatch, "maintenance", lambda *_: contextlib.nullcontext()), \
                patch.object(sys, "argv", ["nexus", "--no-browser", "--mariadb-socket", "fixture",
                                           "--owner-socket", "/nonexistent/fixture-owner.sock"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t = __import__("threading").Thread(target=nexus.main, daemon=True)
            t.start()
            srv = started.get(timeout=5)
            try:
                for route in routes:
                    c = HTTPConnection("127.0.0.1", srv.server_port, timeout=3)
                    c.request("GET", route, headers={"X-Nexus-Key": "owner-fixture"})
                    r = c.getresponse()
                    answers[route] = (r.status, json.loads(r.read() or b"null"))
                    c.close()
            finally:
                srv.shutdown()
                t.join(3)
        return answers

    def test_thread_primary_names_the_closed_schema(self):
        import contextlib

        class Store:
            def schema_status(self):
                return {"state": "ok", "reasons": []}

            @contextlib.contextmanager
            def cursor(self):
                raise AssertionError("no other route in this test")
                yield

            def thread_primary(self, thread):
                # cursor() found another database or a changed register on its own connection
                raise maria_owner.SchemaNotVerified({"state": "unavailable", "reasons": ["changed"]})
        answers = self.serve(Store, ["/thread-primary?thread=7"])
        self.assertEqual(answers["/thread-primary?thread=7"],
                         (503, {"error": "schema_unverified", "state": "unavailable"}))

    def test_a_failing_schema_check_answers_503(self):
        # B6 over HTTP: the store's own schema check raises outside DatabaseUnavailable; the client gets 503.
        made = []

        def make():
            s = store([ValueError("manifest")])
            made.append(s)
            return s
        routes = ["/state", "/thread-primary?thread=7", "/vault/status"]
        answers = self.serve(make, routes)
        for route in routes:
            self.assertEqual(answers[route], (503, {"error": "schema_unverified", "state": "unavailable"}), route)
        self.assertEqual(made[0].sessions, 0, "a closed store must not open a session")
        self.assertIn("schema check failed: ValueError", made[0].schema_status()["reasons"][0])


if __name__ == "__main__":
    unittest.main()
