# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Task book core service: the one long-running process of the core identity.

It runs as its own OS account and logs in to the local MariaDB over the Unix socket as the
login of the same name (role nexus_task_core); there is no password, key or token. One
cycle every 5 s, at once again after a full dispatch batch, each step its own procedure call:

1. ``CoreTasks.reconcile_plans()``: the first-plan processor (``task_plan_reconcile``);
2. ``Dispatcher.run_once()``: outbox claim -> wake -> report, the only external effect;
3. ``Dispatcher.sweep()``: expired task leases (``task_core_sweep``).

A failed step is logged with a fixed code and the next step still runs. A lost database
connection closes both connections and retries after 1, 2, 4 ... 60 s. ``GET_LOCK`` on a
connection of its own keeps a second instance out; the server frees it on disconnect.
SIGTERM finishes the wake -> report pair in progress, starts no further one and exits 0.
The log carries fixed codes and counts only: never task, message or account data, and
never the text of a database error.
"""
import argparse
import os
import pwd
import re
import signal
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    # python3 -I leaves the script directory out of sys.path; the release directory holds the modules.
    sys.path.insert(0, HERE)

from task_book import CoreTasks, PyMySQLExecutor, TaskBookError  # noqa: E402
from task_dispatcher import Dispatcher  # noqa: E402
import task_wake_adapters  # noqa: E402

LOCK_NAME = "nexus_task_core"
INTERVAL = 5.0
BATCH = 20
LOCK_SECONDS = 60
BACKOFF_LIMIT = 60
# After a reconnect the server may still be closing the previous session that held the lock.
RELOCK_WAIT = 10
CODE = re.compile(r"[a-z0-9_]{1,64}")


def log(event, **fields):
    """One line on stderr (the journal): a fixed event code, then numbers or fixed codes only."""
    parts = ["task_core", event]
    for key, value in fields.items():
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            value = "other"
        elif isinstance(value, str) and not CODE.fullmatch(value):
            value = "other"
        parts.append(f"{key}={value}")
    print(" ".join(parts), file=sys.stderr, flush=True)


class LockLost(Exception):
    """The lock connection no longer holds the instance lock."""


class StopAwareCore:
    """The core client as Dispatcher.run_once sees it.

    After a stop request no further wake starts. Rows of the batch that were leased but not
    woken are reported as error/shutdown_not_sent at once, so none is left in_flight; the
    database schedules their next attempt as for any other error.
    """

    def __init__(self, core, stopping):
        self.core = core
        self.stopping = stopping
        self.claimed = 0
        self.unsent = 0

    def outbox_claim(self, batch, lock_seconds):
        rows = self.core.outbox_claim(batch, lock_seconds)
        self.claimed, self.unsent = len(rows), 0
        return self._rows(rows)

    def _rows(self, rows):
        for index, row in enumerate(rows):
            if self.stopping():
                for left in rows[index:]:
                    self.core.outbox_report(int(left["outbox_id"]), int(left["attempt_no"]), "error",
                                            None, "shutdown_not_sent")
                    self.unsent += 1
                return
            yield row

    def outbox_report(self, outbox_id, attempt_no, result, receipt_ref=None, error_code=None):
        return self.core.outbox_report(outbox_id, attempt_no, result, receipt_ref, error_code)

    def sweep(self):
        return self.core.sweep()


class Service:
    def __init__(self, socket, adapters):
        import pymysql
        self.driver = pymysql
        self.lost = (pymysql.err.OperationalError, pymysql.err.InterfaceError, LockLost)
        self.socket = socket
        self.user = pwd.getpwuid(os.getuid()).pw_name
        self.adapters = dict(adapters)
        self.stopping = False
        self.lock_conn = None
        self.work_conn = None
        self.guard = None
        self.dispatcher = None
        self.core = None

    def stop(self, _signum=None, _frame=None):
        self.stopping = True

    def connect(self):
        return self.driver.connect(unix_socket=self.socket, user=self.user, database="nexus", charset="utf8mb4",
                                   autocommit=True, connect_timeout=3, read_timeout=60, write_timeout=30)

    def disconnect(self):
        for connection in (self.work_conn, self.lock_conn):
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
        self.lock_conn = self.work_conn = None

    def acquire(self, wait):
        """Both connections and the instance lock; False when another instance holds the lock."""
        self.lock_conn = self.connect()
        with self.lock_conn.cursor() as cur:
            cur.execute("SELECT GET_LOCK(%s,%s)", (LOCK_NAME, wait))
            held = cur.fetchone()[0]
        if held != 1:
            self.disconnect()
            return False
        self.work_conn = self.connect()
        with self.work_conn.cursor() as cur:
            cur.execute("SET ROLE nexus_task_core")
        self.core = CoreTasks(PyMySQLExecutor(self.work_conn))
        self.guard = StopAwareCore(self.core, lambda: self.stopping)
        self.dispatcher = Dispatcher(self.guard, self.adapters, batch=BATCH, lock_seconds=LOCK_SECONDS)
        return True

    def holds_lock(self):
        with self.lock_conn.cursor() as cur:
            cur.execute("SELECT IS_USED_LOCK(%s)=CONNECTION_ID()", (LOCK_NAME,))
            return cur.fetchone()[0] == 1

    def step(self, name, call):
        try:
            return call()
        except self.lost:
            raise
        except TaskBookError as err:
            log("step_rejected", step=name, code=err.code)
        except self.driver.MySQLError as err:
            errno = err.args[0] if err.args and type(err.args[0]) is int else 0
            log("step_failed", step=name, errno=errno)
        except Exception:
            log("step_failed", step=name, errno=0)
        return None

    def cycle(self):
        """One cycle in the fixed order. True when the dispatch batch was full."""
        if not self.holds_lock():
            raise LockLost()
        # A failed claim must not repeat the previous cycle's full batch (no pause otherwise).
        self.guard.claimed = self.guard.unsent = 0
        counts = {}
        steps = (("plans", self.core.reconcile_plans), ("dispatch", self.dispatcher.run_once),
                 ("sweep", self.dispatcher.sweep))
        full = False
        for name, call in steps:
            if self.stopping:
                break
            result = self.step(name, call)
            if name == "dispatch":
                reports = result or []
                full = self.guard.claimed >= BATCH and not self.guard.unsent
                counts["woken"] = len(reports)
                counts["delivered"] = sum(1 for r in reports if r.get("outbox_state") == "delivered")
                counts["unsent"] = self.guard.unsent
            else:
                counts[name] = result or 0
        if any(counts.values()):
            log("cycle", **counts)
        return full

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while not self.stopping and time.monotonic() < end:
            time.sleep(min(0.2, max(0.0, end - time.monotonic())))

    def run(self, once=False):
        delay = 1
        first = True
        while not self.stopping:
            try:
                if self.lock_conn is None:
                    if not self.acquire(0 if first else RELOCK_WAIT):
                        log("already_running")
                        self.disconnect()
                        return 0
                    log("started" if first else "reconnected")
                    first = False
                    delay = 1
                full = self.cycle()
            except self.lost:
                self.disconnect()
                if once:
                    log("db_unavailable")
                    return 1
                log("db_unavailable", retry_in=delay)
                self.pause(delay)
                delay = min(delay * 2, BACKOFF_LIMIT)
                continue
            if once:
                break
            if not full:
                self.pause(INTERVAL)
        self.disconnect()
        log("stopped")
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Task book core service (dispatcher, sweep, first-plan processor).")
    parser.add_argument("--socket", default="/run/mysqld/mysqld.sock", help="local MariaDB Unix socket")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit (tests)")
    args = parser.parse_args(argv)
    if os.getuid() == 0 or os.geteuid() == 0:
        log("refused_root")
        return 2
    service = Service(args.socket, task_wake_adapters.ADAPTERS)
    signal.signal(signal.SIGTERM, service.stop)
    signal.signal(signal.SIGINT, service.stop)
    return service.run(once=args.once)


if __name__ == "__main__":
    sys.exit(main())
