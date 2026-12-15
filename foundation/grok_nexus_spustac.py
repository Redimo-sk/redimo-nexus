#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""B1 launcher of the bots "Grok v Nexuse" (type grok-nexus). Service redimo-nexus-grok-nexus.service.

Runs as nexus-grok-nexus with only CAP_SETUID, CAP_SETGID and CAP_SETPCAP. Before it reads any input it loads
bridge_launcher_seccomp: identity changes are possible only to the Grok holder of this installation (the holder
named for the Grok manager in /etc/redimo-nexus/bridge-launcher.json, whose Grok login A1 keeps in the holder's home).
Nexus holds no Grok login; this launcher never reads, copies or changes the holder's profile.

Waking comes from the Nexus database queue (b1_bot_queue: the head of each bot connection's queue), the same way
the manager launcher reads the head of its connection's queue; nothing outside Nexus wakes a bot. One cycle:
1. the gateway (b1.sock, SO_PEERCRED: only this account) lists the live internal connections; one the core does
   not know yet (new or refreshed) is announced to the core;
2. for a bot with an unacknowledged message whose connection and generation match the gateway: admission in the
   core (b1_bot_admission: the bots' share, the bot's own cap, 80 % and 95 % of the total, a fresh measurement);
3. a fresh grant for that connection and generation from the gateway (the previous grant of that connection dies);
4. the bot process (grok_nexus_bot.py) under the holder's uid: no capabilities, no groups, no new privileges, an
   empty bounding set; its first stdin line is its own profile. Its tool calls come back over its own pipe and go to
   the gateway with this bot's grant only, so a bot can never use another bot's grant, even under the same uid;
5. the run is recorded before the process starts (b1_bot_run_open, with this launcher instance; the process's pid and
   start time follow, b1_bot_run_proc) and charged once with a measurement taken after it ended (b1_bot_run_close).
   A run whose process does not end is stuck (b1_bot_run_stuck) and nothing else starts; a run left open is ended
   only when its process is proven dead and then charged (settle). One launcher per host; no run starts when the
   window resets sooner than a run's longest duration.
The launcher measures Grok itself (0090): before an admission whose newest measurement is older than a minute, and
after each run, one short measuring run of the same bot program under the holder's uid reads the holder's included
usage (the bots' own Grok profile under its lock, billing request only) and records it (b1_grok_window). Measuring
never overlaps a bot's run; a failed reading records nothing and is retried after a minute.
One bot runs at a time: all bots share one Grok profile and its lock. Logs carry codes, ids and counts only.
"""
import fcntl
import json
import os
import pwd
import re
import select
import signal
import socket
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bridge_launcher_seccomp as seccomp  # noqa: E402
import nexus_bridge_launcher as launcher  # noqa: E402

ACCOUNT = "nexus-grok-nexus"
GATEWAY = Path("/run/redimo-nexus-brana-boti/b1.sock")
DB_SOCKET = "/run/mysqld/mysqld.sock"
PYTHON = "/usr/bin/python3"
# Isolated Python omits the script directory; the bot imports its siblings from the fixed release path.
# grok_nexus_seccomp.py loads the bot's unix socket filter, then execs the bot (doplnok 2: no AF_UNIX socket).
SECCOMP = [PYTHON, "-I", "-B", str(HERE / "grok_nexus_seccomp.py"), "--"]
RUNNER = SECCOMP + [PYTHON, "-I", "-B", "-c", "import os,runpy,sys\nscript=sys.argv.pop(1)\nsys.path.insert(0,os.path.dirname(script))\n"
          "runpy.run_path(script,run_name='__main__')", str(HERE / "grok_nexus_bot.py")]
TOOLS = ("hub_inbox", "hub_reply", "hub_ack", "bot_register")
POLL_SECONDS = 2
RUN_SECONDS = 900
MEASURE_FRESH_SECONDS = 60   # measure before an admission whose newest measurement is older
MEASURE_RETRY_SECONDS = 60   # after a failed reading the next one waits this long (not after a run)
MEASURE_RUN_SECONDS = 45     # grok_billing.read itself gives up after 20 s
MEASURE_AGE_MS = 120000      # a reading older than this (or from the future) is not recorded; b1_grok_window agrees
RUNS_BATCH = 100             # b1_bot_runs_open returns at most this many rows
# one launcher per host: flock on the configuration directory (one inode in every network and mount namespace)
INSTANCE_LOCK = launcher.CONFIG.parent
GUARD_GRACE_SECONDS = 15     # a previous launcher's child without a recorded pid: its guard ends it within 10 s
RESET_MARGIN_SECONDS = RUN_SECONDS + 120   # no run starts when the window resets sooner than this
STUCK_LOG_SECONDS = 60
ANNOUNCE_SECONDS = 30
_PROC_UNREADABLE = object()   # /proc/<pid>/stat exists but cannot be read or parsed: no proof either way (R7 0090, 6)
LINE_LIMIT = 256 * 1024
# A bot's own provider conversation: a stable UUID per identity (never the manager's connection).
CONVERSATION_NS = uuid.UUID("6f1d0b52-4c1b-5d3e-9a57-b1b1b1b1b100")


# Binding key of B1 bots (doplnky 1 a 2). "A" (default, confirmed by Rozhranie 2): no task_agent_binding row; the
# identity is the bot's identity in the core. "B": key <holder>-grok-<bot>. The owner SQL 2-clen-a-vazby.sql accepts
# only keys ending in -grok (the Grok manager's <holder>-grok), so B fails closed until it has its own view and key
# function. Never <holder>-grok: that login belongs to the Grok manager.
BINDING_VARIANT = "A"


class VariantError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def binding_key(holder_name, agent_key, variant=None):
    """None for variant A (no binding row); variant B and unknown values refuse with a stable code."""
    variant = BINDING_VARIANT if variant is None else variant
    if variant == "A":
        return None
    if variant == "B":
        if not holder_name or not agent_key:
            raise VariantError("variant_b_kluc")
        # the key would be holder_name + "-grok-" + agent_key; no view or key function accepts it yet
        raise VariantError("variant_b_bez_pohladu")
    raise VariantError("variant_neznamy")


def log(event, **fields):
    print(json.dumps({"event": event, **fields}, separators=(",", ":"), sort_keys=True), flush=True)


class GatewayError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def gateway(request, path=None, timeout=60):
    """One JSON line to the gateway's B1 socket, one line back; ok false raises GatewayError(code)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        try:
            sock.connect(str(path or GATEWAY))
            sock.sendall(json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n")
            data = bytearray()
            while not data.endswith(b"\n"):
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
                if len(data) > 8 * LINE_LIMIT:
                    raise GatewayError("brana-odpoved")
        except OSError:
            raise GatewayError("brana-nedostupna") from None
    try:
        answer = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise GatewayError("brana-odpoved") from None
    if not isinstance(answer, dict) or not isinstance(answer.get("ok"), bool):
        raise GatewayError("brana-odpoved")
    if not answer["ok"]:
        raise GatewayError(str(answer.get("chyba") or "brana-odpoved"))
    return answer


class Database:
    """The launcher's own unix_socket account: EXECUTE on its b1_* procedures only (0089 and 0090)."""

    def __init__(self, socket_path=DB_SOCKET, user=ACCOUNT):
        self.socket_path, self.user = socket_path, user

    def call(self, sql, args=()):
        import pymysql
        try:
            connection = pymysql.connect(unix_socket=self.socket_path, user=self.user, database="nexus", charset="utf8mb4",
                                         autocommit=True, connect_timeout=3, read_timeout=15, write_timeout=15,
                                         cursorclass=pymysql.cursors.DictCursor)
        except pymysql.MySQLError as problem:
            problem.nexus_unsent = True   # no connection: the statement was not sent (a definite refusal)
            raise
        try:
            with connection.cursor() as cur:
                cur.execute(sql, args)
                rows = list(cur.fetchall() or ())
                while cur.nextset():
                    pass
                return rows
        except pymysql.MySQLError as problem:
            code = problem.args[0] if problem.args else None
            if type(code) is int and (1000 <= code < 2000 or code >= 3000):
                problem.nexus_answered = True   # the server answered with an error: the statement has ended
            raise   # client errors (0, 2000-2999: lost connection, timeout) leave the statement's outcome unknown
        finally:
            connection.close()


def holder(config_path=None):
    """(pwd entry, grok entry) of the single Grok holder in the manager launcher's configuration."""
    cfg = launcher.Config.load(config_path or launcher.CONFIG, provider="grok")
    if len(cfg.grok) != 1:
        raise ValueError("grok_holder_count")
    name, item = next(iter(cfg.grok.items()))
    return cfg.holders[name], item


def read_line(child, deadline):
    fd = child.stdout.fileno()
    while b"\n" not in child.nexus_buffer:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            raise TimeoutError()
        piece = os.read(fd, 65536)
        if not piece:
            raise EOFError()
        child.nexus_buffer += piece
        if len(child.nexus_buffer) > LINE_LIMIT:
            raise ValueError("bot_line")
    line, child.nexus_buffer = child.nexus_buffer.split(b"\n", 1)
    return json.loads(line)


STDERR_LIMIT = 16 * 1024
CODE_RE = re.compile(r"[a-z][a-z0-9_]{2,63}")
EXCEPTION_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]{0,63}(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,3})(?::|$)")


def child_code(child, problem):
    """Stable code why a bot run ended without its last line (stdout EOF, timeout or a broken line).

    The bot's stderr goes only into a code, never into the log: a code line the bot writes itself
    (for example grok_nexus_bot_identity), else the exception name of a Python traceback
    (bot_exc_<Name>), else the exit status (bot_exit_<n> or bot_signal_<n>), else bot_<problem>."""
    try:
        child.wait(3)
    except Exception:   # still running (timeout or a broken line): the caller stops it
        pass
    data = b""
    stream = getattr(child, "stderr", None)
    if stream is not None and child.returncode is not None:
        try:
            fd = stream.fileno()
            while len(data) < STDERR_LIMIT and select.select([fd], [], [], 0.2)[0]:
                piece = os.read(fd, STDERR_LIMIT - len(data))
                if not piece:
                    break
                data += piece
        except (OSError, ValueError):
            pass
    lines = [x.strip() for x in data.decode("utf-8", "replace").splitlines() if x.strip()]
    for line in lines:
        if CODE_RE.fullmatch(line):
            return line
    if lines and lines[0].startswith("Traceback"):
        found = EXCEPTION_RE.match(lines[-1])
        if found:
            return "bot_exc_" + found.group(1).rsplit(".", 1)[-1]
    if child.returncode is not None and child.returncode != 0:
        return ("bot_signal_%d" % -child.returncode) if child.returncode < 0 else ("bot_exit_%d" % child.returncode)
    return "bot_" + type(problem).__name__


def send(child, value, deadline):
    launcher.write_all(child.stdin, json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n", deadline)


class Launcher:
    # An open whose answer was lost keeps new runs waiting this long (R7 0090 po nasadení, 6). The client gives up after
    # 15 s; the statement on the server can still wait for its row lock (innodb_lock_wait_timeout, 50 s by default). The
    # bound only avoids a second run row next to a late one: a row of a lost open that appears even later is still ended
    # with 0 answers (proven_dead: a run of this instance never has a live process outside the stuck state).
    UNOPENED_SECONDS = 120

    def __init__(self, entry, grok, db, gateway_path=None, runner=None):
        self.entry, self.grok, self.db = entry, grok, db
        self.gateway_path = gateway_path
        self.runner = runner or RUNNER
        self.announced = {}
        self.turn = 0
        self.backoff = {}   # identity -> (monotonic time until which the bot is not woken, failed runs in a row)
        self.measure_after = 0.0   # monotonic time before which no measuring run starts (after a failed one)
        # R7 0090 kolo 2: this launcher instance (the lease of its runs), a process that did not end, runs whose
        # process this instance saw end (run id -> answers) and when the instance started (the guard's grace)
        self.instance = uuid.uuid4().hex
        self.stuck = None
        self.dead_runs = {}
        self.born = time.monotonic()
        self.stuck_logged = 0.0
        # R7 0090 po nasadení, 6: a run id whose b1_bot_run_open failed without a definite answer (run id -> monotonic
        # time). No process was started for it; while it is unresolved (no row seen, younger than UNOPENED_SECONDS) no
        # new run opens and the open is never repeated, so this holds at most one id.
        self.unopened = {}
        # R7 2001377 k1 (3): the lost open of a previous launcher instance is not in memory here; a statement of it can
        # still commit after this instance started (the old connection's statement may finish), so no run opens before
        # the same bound has passed since this instance started
        self.open_after = self.born + self.UNOPENED_SECONDS
        # A missing /proc/<pid> or another start time proves a process gone only when PID numbers are comparable
        # (proc_pid_proof); main() sets it at start, before seccomp; without the check no pid is proof (R7 2001377 k1, 1)
        self.pid_proof = False

    def gw(self, request, timeout=60):
        return gateway(request, self.gateway_path, timeout)

    def cycle(self):
        """One pass over the queue. True when a bot ran (look again soon)."""
        if not self.unstuck():
            return False   # a process that did not end after stop: no other process starts until it is proven dead
        if not self.settle():
            return False   # an earlier run is not charged yet: no new run until it is (fail closed)
        if self.stuck is not None:
            return False   # a measuring process in settle() did not end: nothing else starts (R7 0090 po nasadení, 5)
        live = {c["identita_id"]: c for c in self.gw({"op": "zoznam"})["pripojenia"]}
        rows = self.db.call("CALL b1_bot_queue()")
        known = {(r["identity_id"], r["connection_id"], r["generation"]) for r in rows}
        now = time.monotonic()
        for c in live.values():
            key = (c["identita_id"], c["pripojenie"], c["generacia"])
            if key not in known and now - self.announced.get(key, -ANNOUNCE_SECONDS) >= ANNOUNCE_SECONDS:
                self.announced[key] = now
                try:
                    self.gw({"op": "zverejni", "pripojenie": c["pripojenie"], "generacia": c["generacia"]})
                    log("bot_announced", connection=c["pripojenie"], generation=c["generacia"])
                except GatewayError as problem:
                    log("bot_announce_failed", connection=c["pripojenie"], code=problem.code)
        ready = [r for r in rows if r["head_any"] is not None and r["identity_id"] in live
                 and self.backoff.get(r["identity_id"], (0, 0))[0] <= now
                 and (live[r["identity_id"]]["pripojenie"], live[r["identity_id"]]["generacia"]) == (r["connection_id"], r["generation"])]
        if not ready:
            return False
        self.turn += 1
        ready = ready[self.turn % len(ready):] + ready[:self.turn % len(ready)]   # round robin between bots
        for r in ready:
            try:
                binding_key(self.entry.pw_name, r["agent_key"])
            except VariantError as problem:
                log("bot_waits", agent=r["agent_key"], code=problem.code)
                continue
            admission = self.admission(r)
            if admission is not None and ((admission["allowed"] or admission["code"] == "bez_merania")
                                          and stale(admission.get("measured_at"))):
                # R7 0090 po nasadení, 5: an old admission is never used after a failed measurement; a measuring process
                # that did not end stops the cycle (no other process starts until it is proven dead)
                if not self.measure():
                    if self.stuck is not None:
                        return False
                    log("bot_waits", agent=r["agent_key"], code="meranie_neuspesne")
                    continue
                admission = self.admission(r)
            if admission is None:
                continue
            if not admission["allowed"]:
                log("bot_waits", agent=r["agent_key"], code=admission["code"])
                continue
            if near_reset(admission.get("resets_at")):
                # a run must not cross the window's reset (R7 0090 kolo 2, 3): the bot waits for the new window
                log("bot_waits", agent=r["agent_key"], code="pred_resetom")
                continue
            if admission["direct_only"] and r["head_owner"] is None:
                log("bot_waits", agent=r["agent_key"], code="len_priame")
                continue
            if self.open_unresolved():
                log("bot_waits", agent=r["agent_key"], code="beh_neisty")
                return False   # an earlier open is unresolved: no new run (and no busy loop)
            if time.monotonic() < self.open_after:
                log("bot_waits", agent=r["agent_key"], code="beh_po_starte")
                return False   # a previous instance's lost open may still commit (R7 2001377 k1, 3)
            self.run(r, admission)
            return True
        return False

    def open_unresolved(self):
        """True while a lost open is younger than UNOPENED_SECONDS, counted from the start of its call (R7 2001377 k1,
        4): the one check of the bound, made right before every decision to open; older ones are dropped."""
        now = time.monotonic()
        for rid, began in list(self.unopened.items()):
            if now - began >= self.UNOPENED_SECONDS:
                self.unopened.pop(rid)
                log("bot_open_unresolved", code="beh_neisty_uplynul")
        return bool(self.unopened)

    def admission(self, r):
        """The admission row of a queued bot, or None (fail closed): a database outage or not exactly one row leaves the
        bot waiting with a code, never an exception out of the cycle."""
        try:
            rows = self.db.call("CALL b1_bot_admission(%s)", (r["identity_id"],))
        except Exception as problem:
            log("bot_waits", agent=r["agent_key"], code="prijatie_" + type(problem).__name__)
            return None
        if len(rows) != 1 or not isinstance(rows[0], dict):
            log("bot_waits", agent=r["agent_key"], code="prijatie_riadky")
            return None
        return rows[0]

    # Charge invariant (R7 0090 bod 1, decided by the architect): no lock spans measurement - run - measurement, so the
    # console's Grok manager is never blocked for minutes. Usage in one window only grows, so the charge after - before
    # is >= the bot's own usage: an error only ever goes up, and a run with another source's measurement inside it is
    # marked overlap. On a window change the charge is the new window's whole usage (never negative, never less than the
    # bot's usage in it). b1_bot_run_close computes it; b1_grok_window refuses older and regressive readings.
    # R7 kolo 2: a run is charged only with a measurement after its end; across a reset with (100 - before) + after.

    def settle(self):
        """Charge the runs left open. True when none is left (every page of b1_bot_runs_open is empty).

        A run without an end is ended only when its process is proven dead (proven_dead); a live one keeps every new
        run waiting (bot_stuck). A run of this instance without a process (a lost answer to its open) is ended with 0
        answers. Each page of ended runs is closed after a reading; b1_bot_run_close refuses a run without
        a valid measurement after its end and it stays open (R7 0090 kolo 2, 2, 6 and 7)."""
        for _ in range(1000):
            try:
                rows = self.db.call("CALL b1_bot_runs_open()")
                if not rows:
                    # an empty read is no proof that a lost open was not written: only the bound ends the wait
                    self.open_unresolved()
                    return True
                for row in rows:
                    if row["ended"]:
                        self.dead_runs.pop(row["run_id"], None)   # its end is recorded: the proof is no longer needed
                        continue
                    if not self.proven_dead(row):
                        self.note_stuck("beh_zije")
                        return False
                    # an open whose answer was lost is ended with 0 answers: its process never started
                    self.db.call("CALL b1_bot_run_end(%s,%s)", (row["run_id"], self.dead_runs.get(row["run_id"], 0)))
                    self.dead_runs.pop(row["run_id"], None)
                    self.unopened.pop(row["run_id"], None)
            except Exception as problem:
                log("bot_usage_unrecorded", code=type(problem).__name__)
                return False
            self.measure()   # a reading after the runs ended; the close needs a valid measurement taken after each end
            if self.stuck is not None:
                return False   # the measuring process did not end: nothing more until it is proven dead
            if not all([self.close_run(row["run_id"]) for row in rows]):
                return False
        return False

    def proven_dead(self, row):
        """True only with proof that the run's process no longer runs.

        Own run (same launcher instance): run() is synchronous and leaves every child it started either confirmed
        ended (dead_runs until its end is recorded) or held as stuck, and settle() runs only when nothing is stuck; so
        a run of this instance has no live process (R7 0090 po nasadení, 6: also an open whose answer was lost, which
        started none, whenever its row appears). A run of another instance: that
        launcher is gone (one launcher per host, single_instance: flock) and its process is proven gone when the recorded pid
        no longer exists or has another start time; without a recorded pid the previous launcher's life pipe closed
        with it and its guard ended the process, which the grace of GUARD_GRACE_SECONDS covers."""
        if row.get("launcher_id") == self.instance:
            return self.stuck is None
        pid = row.get("pid")
        if pid:
            if not self.pid_proof:
                return False   # PID numbers not comparable here: neither absence nor another start time (R7 2001377 k1, 1)
            started = proc_start(pid)
            if started is _PROC_UNREADABLE:
                return False   # EACCES, EIO, a partial read: no proof (R7 0090 po nasadení, 6)
            if started is None:
                return True    # gone (ENOENT, ESRCH) where /proc shows every process of this PID namespace
            return started != row.get("proc_start")
        return time.monotonic() - self.born >= GUARD_GRACE_SECONDS

    def hold(self, run_id, child, turns, agent):
        """A process that did not end after stop: no other process starts until it is proven dead (stuck state)."""
        self.stuck = (run_id, child, turns)
        self.stuck_logged = 0.0
        self.note_stuck("proces_nekonci", agent)
        if run_id is not None:
            try:
                self.db.call("CALL b1_bot_run_stuck(%s)", (run_id,))
            except Exception as problem:
                log("bot_usage_unrecorded", code=type(problem).__name__)

    def unstuck(self):
        """True when no process is stuck; a stuck one is stopped again and released only when its end is confirmed."""
        if self.stuck is None:
            return True
        run_id, child, turns = self.stuck
        if not stop(child):
            self.note_stuck("proces_nekonci")
            return False
        self.stuck = None
        if run_id is not None:
            self.dead_runs[run_id] = turns   # settle() ends and charges it
        log("bot_unstuck")
        return True

    def note_stuck(self, code, agent=None):
        now = time.monotonic()
        if now >= self.stuck_logged:
            self.stuck_logged = now + STUCK_LOG_SECONDS
            if agent:
                log("bot_stuck", agent=agent, code=code)
            else:
                log("bot_stuck", code=code)

    def record_proc(self, run_id, child):
        """pid and kernel start time of the run's process, so that a later launcher can prove it dead."""
        started = proc_start(child.pid)
        if started is None or started is _PROC_UNREADABLE:
            return
        try:
            self.db.call("CALL b1_bot_run_proc(%s,%s,%s)", (run_id, child.pid, started))
        except Exception as problem:
            log("bot_usage_unrecorded", code=type(problem).__name__)

    def close_run(self, run_id):
        """Charge one ended run (once); False leaves it open for settle()."""
        try:
            self.db.call("CALL b1_bot_run_close(%s)", (run_id,))
            return True
        except Exception as problem:
            log("bot_usage_unrecorded", code=type(problem).__name__)
            return False

    def measure(self):
        """One measuring run under the holder's uid; True when a measurement was recorded.

        Only between bot runs (this launcher runs one child at a time) and under the bots' profile lock in the child,
        which also takes the observation time there. The log gets the result and its time only; a failure records
        nothing and the next reading waits MEASURE_RETRY_SECONDS (a run's own measurement after it does not wait)."""
        now = time.monotonic()
        if now < self.measure_after or self.stuck is not None:
            return False   # never a second process next to one that did not end
        self.measure_after = now + MEASURE_RETRY_SECONDS
        env = dict(launcher.ENV_KEEP, HOME=self.entry.pw_dir, USER=self.entry.pw_name, LOGNAME=self.entry.pw_name)
        child, window, code = None, None, "meranie_odpoved"
        try:
            child = launcher.spawn(self.entry, self.runner, env)
            child.nexus_buffer = b""
            deadline = time.monotonic() + MEASURE_RUN_SECONDS
            send(child, {"meranie": True, "conversation": str(uuid.uuid5(CONVERSATION_NS, "meranie")),
                         "model": {"account": self.grok["account"], "owner_state": self.grok["owner_state"]}}, deadline)
            while True:
                event = read_line(child, deadline)
                if not isinstance(event, dict) or "nastroj" in event:
                    raise ValueError("bot_line")
                if "meranie" in event:
                    window = event["meranie"]
                elif "koniec" in event:
                    end = event["koniec"]
                    code = str(end.get("kod") or "ok") if isinstance(end, dict) else "ok"
                    break
        except (TimeoutError, EOFError, ValueError, OSError) as problem:
            window, code = None, child_code(child, problem) if child is not None else "meranie_spustenie"
        finally:
            if not stop(child):
                self.hold(None, child, 0, None)
                code = "meranie_zaseknute"
        sample = reading(window) if code == "ok" else None
        if sample is None:
            log("grok_measure_failed", code=code if code != "ok" else "meranie_odpoved")
            return False
        used, reset, observed = sample
        try:
            self.db.call("CALL b1_grok_window(%s,%s,%s)", (used, reset, observed))
        except Exception as problem:
            log("grok_measure_unrecorded", code=type(problem).__name__)
            return False
        log("grok_measured", used_pct=used, measured=observed.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        return True

    def run(self, r, admission):
        aid, cid, gen = r["identity_id"], r["connection_id"], r["generation"]
        if r["profile_version"] is None:
            log("bot_no_profile", agent=r["agent_key"])
            return
        if self.open_unresolved() or self.stuck is not None or time.monotonic() < self.open_after:
            log("bot_waits", agent=r["agent_key"],
                code="beh_neisty" if self.unopened else "proces_nekonci" if self.stuck is not None else "beh_po_starte")
            return   # never a blind second open next to an unresolved one, never a process next to a stuck one
        token = self.gw({"op": "grant", "pripojenie": cid, "generacia": gen})["token"]
        self.db.call("CALL b1_bot_profile_loaded(%s,%s,%s,%s,%s)", (aid, r["profile_version"], r["profile_sha256"], cid, gen))
        # The run is recorded before its process starts: if this launcher stops before the charge, the next one
        # charges it (settle). Without the record no bot process starts.
        run_id = uuid.uuid4().hex
        began = time.monotonic()   # the bound counts from the start of the call (R7 2001377 k1, 4)
        try:
            self.db.call("CALL b1_bot_run_open(%s,%s,%s,%s,%s)",
                         (run_id, aid, admission["resets_at"], admission["used_pct"], self.instance))
        except Exception as problem:
            if getattr(problem, "nexus_unsent", False) or getattr(problem, "nexus_answered", False):
                # definite: nothing was sent, or the server refused and the statement has ended (the procedure refuses
                # before its insert; a row it still wrote would be seen by the next settle and ended with 0 answers)
                log("bot_waits", agent=r["agent_key"], code="beh_" + type(problem).__name__)
                return
            # the statement may have been written (autocommit) with its answer lost: no process starts for this id,
            # it is proof for settle() if the row appears, and no new run opens until it is resolved (R7 0090, 6)
            self.unopened[run_id] = began
            log("bot_waits", agent=r["agent_key"], code="beh_neisty_" + type(problem).__name__)
            return
        env = dict(launcher.ENV_KEEP, HOME=self.entry.pw_dir, USER=self.entry.pw_name, LOGNAME=self.entry.pw_name)
        child, turns, outcome, dead = None, 0, "ok", True
        deadline = time.monotonic() + RUN_SECONDS
        log("bot_started", agent=r["agent_key"], connection=cid, generation=gen, profile=r["profile_version"],
            direct_only=bool(admission["direct_only"]))
        try:
            child = launcher.spawn(self.entry, self.runner, env)
            child.nexus_buffer = b""
            self.record_proc(run_id, child)
            send(child, {"identita": r["agent_key"], "conversation": str(uuid.uuid5(CONVERSATION_NS, aid)),
                         "profil": {"version": r["profile_version"], "sha256": r["profile_sha256"], "role": r["role_text"],
                                    "instructions": r["instructions"]},
                         "len_priame": bool(admission["direct_only"]),
                         "model": {"account": self.grok["account"], "owner_state": self.grok["owner_state"]}}, deadline)
            while True:
                event = read_line(child, deadline)
                if not isinstance(event, dict):
                    raise ValueError("bot_line")
                if "koniec" in event:
                    end = event["koniec"]
                    turns = end.get("odpovede") if isinstance(end, dict) and type(end.get("odpovede")) is int else 0
                    outcome = str(end.get("kod") or "ok") if isinstance(end, dict) else "ok"
                    break
                name, args = event.get("nastroj"), event.get("args")
                if name not in TOOLS or not isinstance(args, dict):
                    send(child, {"ok": False, "chyba": "nepovoleny-nastroj"}, deadline)
                    continue
                # The bot names only the tool: the connection, generation and grant are always this bot's.
                try:
                    answer = self.gw({"op": "nastroj", "pripojenie": cid, "generacia": gen, "token": token, "nazov": name,
                                      "args": args})
                    send(child, {"ok": True, "vysledok": answer.get("vysledok")}, deadline)
                except GatewayError as problem:
                    send(child, {"ok": False, "chyba": problem.code}, deadline)
                    if problem.code in ("grant-neplati", "cudzi-grant"):
                        outcome = problem.code
        except (TimeoutError, EOFError, ValueError, OSError) as problem:
            # why the bot ended early (doplnok 3): its own code line, exception name or exit status, never its text
            outcome = child_code(child, problem) if child is not None else "bot_spustenie"
        finally:
            token = None
            dead = stop(child)
            if dead:
                self.dead_runs[run_id] = max(0, min(int(turns), 1000))   # proof for settle() if the end is not recorded
            else:
                self.hold(run_id, child, max(0, min(int(turns), 1000)), r["agent_key"])
        if not dead:
            log("bot_finished", agent=r["agent_key"], connection=cid, answers=turns, code="bot_zaseknuty")
            return
        try:
            self.db.call("CALL b1_bot_run_end(%s,%s)", (run_id, self.dead_runs[run_id]))
            self.dead_runs.pop(run_id, None)
        except Exception as problem:   # the run stays open without an end; settle() ends and charges it
            log("bot_usage_unrecorded", agent=r["agent_key"], code=type(problem).__name__)
        else:
            self.measure_after = 0.0
            self.measure()   # the usage after the run
            self.close_run(run_id)   # refused without any valid measurement: settle() charges it later
        log("bot_finished", agent=r["agent_key"], connection=cid, answers=turns, code=outcome)
        if outcome == "ok":
            self.backoff.pop(aid, None)
        else:
            # a failed run does not wake the bot again at once: 60 s, doubling up to 15 min
            failures = self.backoff.get(aid, (0, 0))[1] + 1
            self.backoff[aid] = (time.monotonic() + min(60 * 2 ** (failures - 1), 900), failures)


def stop(child):
    """Stop a child process; True only when its end is confirmed (R7 0090 kolo 2, 5).

    launcher.stop closes the guard's life pipe, sends SIGTERM, then SIGKILL, and waits. Afterwards the exit status
    must be known (poll); otherwise the caller holds the stuck state: the run is neither ended nor charged and no
    other process starts until a later stop confirms the end."""
    if child is None:
        return True
    try:
        launcher.stop(child)
    except Exception as problem:
        log("child_stop_failed", code=type(problem).__name__)
    try:
        return child.poll() is not None
    except Exception:
        return False


def proc_start(pid):
    """Kernel start time of a process (/proc/<pid>/stat field 22, clock ticks since boot); None only when it does not
    exist (ENOENT, ESRCH); _PROC_UNREADABLE when it cannot be read or parsed (EACCES, EIO, partial data): no proof."""
    try:
        with open("/proc/%d/stat" % int(pid), "rb") as f:
            data = f.read()
    except (FileNotFoundError, ProcessLookupError):
        return None
    except (OSError, ValueError):
        return _PROC_UNREADABLE
    try:
        # R7 2001377 k1 (2): a complete record only (ends with a newline, field 23 follows field 22, digits only), so a
        # read cut inside field 22 never passes a prefix of the start time as the start time
        if not data.endswith(b"\n"):
            return _PROC_UNREADABLE
        fields = data[data.rindex(b")") + 2:].split()
        if len(fields) < 21 or not fields[19].isdigit():
            return _PROC_UNREADABLE
        return int(fields[19])
    except (ValueError, IndexError):
        return _PROC_UNREADABLE


PROC_HIDING = (b"hidepid=", b"subset=")   # procfs options that hide processes (ProtectProc=, ProcSubset=)
PID_INIT_INO = 0xEFFFFFFC   # PROC_PID_INIT_INO (include/linux/proc_ns.h): the inode of the initial PID namespace


def proc_pid_proof(root="/proc"):
    """True only when a missing /proc/<pid> or another start time proves a process gone (R7 2001377 k1, 1).

    All of: this process is in the initial PID namespace (its /proc/self/ns/pid is the kernel's fixed initial one,
    PROC_PID_INIT_INO; R7 2001377 k2: NSpid alone counts from the namespace of the mounted procfs, so a private
    namespace with its own /proc also lists one number), the procfs at /proc is of this namespace (/proc/self is this
    pid, NSpid lists this pid only), its mount hides nothing (no hidepid other than 0/off, no subset=pid: ProtectProc=,
    ProcSubset=), pid 1 is readable and this process is not pid 1. Only in the initial namespace does a recorded pid
    keep its meaning across launcher restarts. Any error or doubt: False."""
    try:
        if os.getpid() == 1 or os.readlink(os.path.join(root, "self")) != str(os.getpid()):
            return False
        if os.readlink(os.path.join(root, "self", "ns", "pid")) != "pid:[%d]" % PID_INIT_INO:
            return False
        with open(os.path.join(root, "self", "status"), "rb") as f:
            status = f.read(65536)
        nspid = [line.split()[1:] for line in status.split(b"\n") if line.startswith(b"NSpid:")]
        if len(nspid) != 1 or nspid[0] != [str(os.getpid()).encode()]:
            return False
        with open(os.path.join(root, "self", "mountinfo"), "rb") as f:
            mounts = f.read(4194304)
        options = None
        for line in mounts.split(b"\n"):
            fields = line.split(b" ")
            if len(fields) > 4 and fields[4] == b"/proc" and b"-" in fields:
                tail = fields[fields.index(b"-") + 1:]
                options = tail[2].split(b",") if len(tail) >= 3 and tail[0] == b"proc" else []   # the last mount wins
        if not options:
            return False
        for option in options:
            if option.startswith(PROC_HIDING) and option not in (b"hidepid=0", b"hidepid=off"):
                return False
        with open(os.path.join(root, "1", "stat"), "rb") as f:
            if not f.read(1):
                return False
    except (OSError, ValueError, IndexError):
        return False
    return True


def near_reset(resets_at):
    """True when the window resets sooner than a run's longest duration (or the reset time is unknown)."""
    if not isinstance(resets_at, datetime):
        return True
    return (resets_at - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds() < RESET_MARGIN_SECONDS


def single_instance(path=INSTANCE_LOCK):
    """Hold the host-wide launcher lock (flock on a directory, released only when this process ends) or None.

    settle() ends a previous launcher's run only with proof that its process is gone (lease: pid and start time);
    this lock adds that no two launchers run at once (R7 0090 kolo 2, 6). The directory is the same inode in every
    network and mount namespace (an abstract unix socket would be per network namespace); ProtectSystem leaves it
    read-only, which flock does not need. An unusable directory is no lock (None): the launcher does not start."""
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def reading(window):
    """(used_pct, resets_at, observed) of a measuring run's answer, or None.

    The observation time (measured_ms) is taken by the child right after the billing request, under the profile lock;
    it must be at most MEASURE_AGE_MS old and not in the future. Types are exact: no bool, no string numbers."""
    if not isinstance(window, dict) or set(window) != {"used_pct", "resets_at", "measured_ms"}:
        return None
    used, reset, at = window["used_pct"], window["resets_at"], window["measured_ms"]
    now_ms = int(time.time() * 1000)
    if (type(used) not in (int, float) or not 0 <= used <= 100 or type(reset) is not int or type(at) is not int
            or not now_ms - MEASURE_AGE_MS <= at <= now_ms + 1000):
        return None
    try:
        reset_at = datetime.fromtimestamp(reset, timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None
    observed = datetime.fromtimestamp(min(at, now_ms) / 1000, timezone.utc).replace(tzinfo=None)
    return used, reset_at, observed


def stale(measured_at):
    """No measurement, or the newest one is older than MEASURE_FRESH_SECONDS (naive UTC from the database)."""
    if measured_at is None:
        return True
    return (datetime.now(timezone.utc).replace(tzinfo=None) - measured_at).total_seconds() > MEASURE_FRESH_SECONDS


def main():
    if os.getuid() == 0 or os.getuid() != os.geteuid() or pwd.getpwuid(os.getuid()).pw_name != ACCOUNT:
        print("grok_nexus_launcher_identity", file=sys.stderr)
        return 2
    while True:
        try:
            entry, grok = holder()
            break
        except (OSError, ValueError, KeyError) as problem:
            # No Grok holder yet: bots wait (the card shows no answers); the owner decides the holder at installation.
            log("holder_unavailable", code=str(problem) if isinstance(problem, ValueError) else type(problem).__name__)
            time.sleep(60)
    instance = single_instance()   # before seccomp and before any run (settle needs it)
    if instance is None:
        log("launcher_busy")
        return 75
    pid_proof = proc_pid_proof()   # before seccomp
    seccomp.install([entry.pw_uid], [entry.pw_gid])
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    work = Launcher(entry, grok, Database())
    work.pid_proof = pid_proof
    log("launcher_ready", holder_uid=entry.pw_uid, pid_proof=pid_proof)
    delay = POLL_SECONDS
    while True:
        try:
            ran = work.cycle()
            delay = POLL_SECONDS
        except GatewayError as problem:
            log("cycle_unavailable", code=problem.code)
            ran, delay = False, min(delay * 2, 30)
        except Exception as problem:
            log("cycle_unavailable", code=type(problem).__name__)
            ran, delay = False, min(delay * 2, 30)
        if not ran:
            time.sleep(delay)


if __name__ == "__main__":
    sys.exit(main())
