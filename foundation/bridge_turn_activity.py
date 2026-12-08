#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The "working" mark of one acknowledged addressed message (unit 0069). Linux, PyMySQL.

Only the launcher that owns the provider process calls working(), and only around the provider run on
a message that this process has just acknowledged. While the provider runs, one thread of this module
holds a MariaDB user lock on its own connection of the local nexus-bridge-registrar login. The lock name
is derived in SQL from session, connection, message and the current 30 s bucket of the DB clock. The
thread takes the lock of each new bucket and then releases the previous one. The view
bridge_turn_activity accepts the current and the two previous buckets, so the mark disappears at most
90 s after the last renewal even if this process hangs, and immediately when its connection closes.

Opening a connection, read, delivery and ACK never call this module. No table, row, grant or login is
written; GET_LOCK needs no privilege. A failure here only hides the mark and never stops, delays or
changes the provider's work. Message text, answers and credentials never pass through this module.
"""
import contextlib
import re
import threading
import uuid

REGISTRAR = "nexus-bridge-registrar"
SOCKET = "/run/mysqld/mysqld.sock"
RENEW_SECONDS = 10.0
STOP_SECONDS = 10.0
# Must stay byte-equal to the name in bridge-turn-activity.sql (age 0); tools/test_bridge_turn_state.py checks it.
NAME_SQL = ("SELECT CONCAT('nexus.turn.',LEFT(SHA2(CONCAT_WS('/','turn-v1',%s,%s,%s,"
            "FLOOR(UNIX_TIMESTAMP(SYSDATE(6))/30)),256),48))")
MESSAGE_ID = re.compile(r"[1-9][0-9]{0,19}")


def _connect():
    import pymysql
    # No database: user locks need none, so the login keeps exactly its one reviewed procedure grant.
    return pymysql.connect(unix_socket=SOCKET, user=REGISTRAR, autocommit=True,
                           connect_timeout=3, read_timeout=4, write_timeout=4)


def _canonical_uuid(text):
    try:
        return isinstance(text, str) and str(uuid.UUID(text)) == text
    except (ValueError, TypeError):
        return False


class Mark:
    """One renewal thread with its own DB connection. Only that thread touches the connection."""

    def __init__(self, session, connection, message_id, alive, connect=_connect, renew=RENEW_SECONDS):
        self.args = (session, connection, int(message_id))
        self._alive, self._connect, self._renew = alive, connect, renew
        self._stop = threading.Event()
        self.held = None          # lock name currently held by this mark (for tests and diagnostics)
        self.errors = 0           # DB failures; the mark is then simply absent
        self._thread = threading.Thread(target=self._run, name="nexus-turn-activity", daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._thread.join(STOP_SECONDS)

    def _release(self, db):
        if db is None:
            return
        try:
            if self.held:
                with db.cursor() as cur:
                    cur.execute("SELECT RELEASE_LOCK(%s)", (self.held,))
                    cur.fetchall()
        except Exception:
            self.errors += 1
        finally:
            self.held = None
            try:
                db.close()
            except Exception:
                pass

    def _beat(self, db):
        with db.cursor() as cur:
            cur.execute(NAME_SQL, self.args)
            name = cur.fetchone()[0]
            if name == self.held:
                return
            # GET_LOCK is recursive per connection, so a held name is never taken twice.
            cur.execute("SELECT GET_LOCK(%s,0)", (name,))
            if cur.fetchone()[0] != 1:
                return            # someone else holds it: no mark, keep the previous bucket while it lasts
            old, self.held = self.held, name
            if old:
                cur.execute("SELECT RELEASE_LOCK(%s)", (old,))
                cur.fetchall()

    def _run(self):
        db = None
        try:
            while not self._stop.is_set() and self._alive():
                try:
                    if db is None:
                        db = self._connect()
                    self._beat(db)
                except Exception:
                    self.errors += 1
                    self.held = None
                    try:
                        if db is not None:
                            db.close()      # closing the connection drops every lock it held
                    except Exception:
                        pass
                    db = None
                self._stop.wait(self._renew)
        finally:
            self._release(db)


@contextlib.contextmanager
def working(session, connection, message_id, alive, *, connect=None, renew=RENEW_SECONDS):
    """Hold the mark while the body runs and alive() is true. Invalid input yields no mark."""
    message_id = str(message_id)
    if (not _canonical_uuid(session) or not _canonical_uuid(connection) or not MESSAGE_ID.fullmatch(message_id)
            or int(message_id) > 2 ** 64 - 1 or not callable(alive)):
        yield None
        return
    mark = Mark(session, connection, message_id, alive, connect or _connect, renew).start()
    try:
        yield mark
    finally:
        mark.stop()
