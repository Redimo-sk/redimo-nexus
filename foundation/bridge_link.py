#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Provider link over the addressed-message bridge (bridge_read / bridge_ack / bridge_reply).

One link serves one connection: provider + sign-in method + account ordinal + manager level.
The bridge is the local MCP stdio process addressed_message_bridge.py started for an already
authorised work session (NEXUS_LEASE_SESSION). This module is the client side:

  BridgeStdio      starts the bridge process and speaks JSON-RPC 2.0, one message per line;
                   reads the single "bridge_peer <db id> <incarnation>" line from the child's private
                   stderr so the launcher can hand it to the registrar.
  MemoryBridge     the same contract in memory, for tests and for development without a database.
  CursorStore      the per-connection cursor and the pending answer, written atomically (0600).
  Link.step()      read one message -> ack -> run the provider -> reply -> store the cursor.

Order and retries follow the bridge contract: the cursor is stored only after the reply was
accepted; a retried read before a grant change returns the same message; ack and an equal reply
are idempotent. The call intent precedes the external effect. A missing result stays unknown. A typed answer is kept
on disk until the cursor moves, so a retry sends the same text. Message text and answers never go to logs:
the log carries codes, message ids and lengths only. Standard library only.
"""
from contextlib import contextmanager
import json
import math
import os
import select
import subprocess
import tempfile
import threading
import time

REPLY_MAX = 12000
CUT_MARK = "\n[…]"
PROTOCOL = "2025-06-18"


class BridgeError(Exception):
    """A tool error of the bridge ({"error","retry"}) or a broken channel (code bridge_channel)."""

    def __init__(self, code, retry=None):
        super().__init__(code)
        self.code = code
        self.retry = retry


# ---------------------------------------------------------------- bridge over MCP stdio

LINE_MAX = 1 << 20


def _read_line(fd, pending, deadline, limit=LINE_MAX):
    """One line from a pipe, waiting at most until `deadline` (time.monotonic()). Raises
    bridge_timeout when nothing completes a line in time, bridge_channel at EOF and
    bridge_protocol for a line longer than `limit`. Unconsumed bytes stay in `pending`."""
    while b"\n" not in pending:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise BridgeError("bridge_timeout")
        chunk = os.read(fd, 65536)
        if not chunk:
            raise BridgeError("bridge_channel")
        pending.extend(chunk)
        if len(pending) > limit and b"\n" not in pending:
            raise BridgeError("bridge_protocol")
    line, _, rest = bytes(pending).partition(b"\n")
    pending[:] = rest
    return line


class BridgeStdio:
    """Client of one addressed_message_bridge.py process (one session, one connection)."""

    def __init__(self, argv, env, session_id, connection_id, timeout=60.0, on_stderr=None):
        self.session = session_id
        self.connection = connection_id
        self.timeout = timeout
        self._id = 0
        self._lock = threading.Lock()
        self._on_stderr = on_stderr or (lambda line: None)
        self.proc = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, close_fds=True)
        self._out = bytearray()
        self.peer = self._read_peer()
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        try:
            self._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                         "clientInfo": {"name": "nexus-bridge-link", "version": "0.1.0"}})
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except BridgeError:
            self.close()
            raise

    def _read_peer(self):
        try:
            raw = _read_line(self.proc.stderr.fileno(), bytearray(), time.monotonic() + self.timeout, 4096)
        except BridgeError:
            raw = b""                             # no line in time, EOF or an oversized line
        parts = raw.decode("utf-8", "replace").strip().split()
        if len(parts) != 3 or parts[0] != "bridge_peer":
            self.close()
            raise BridgeError("bridge_peer_missing")
        return {"db_connection": parts[1], "incarnation": parts[2]}

    def _drain_stderr(self):
        try:
            for raw in self.proc.stderr:
                self._on_stderr(raw.decode("utf-8", "replace").strip()[:120])
        except (ValueError, OSError):
            pass                                  # pipe closed by close()

    def _send(self, message):
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            raise BridgeError("bridge_channel") from None

    def _request(self, method, params):
        with self._lock:
            self._id += 1
            rid = self._id
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            deadline = time.monotonic() + self.timeout
            while True:
                if time.monotonic() > deadline:
                    raise BridgeError("bridge_timeout")
                line = self._readline(deadline)
                if not line:
                    raise BridgeError("bridge_channel")
                try:
                    msg = json.loads(line)
                except ValueError:
                    raise BridgeError("bridge_protocol") from None
                if not isinstance(msg, dict) or msg.get("id") != rid:
                    continue                      # notifications or stale answers
                if "error" in msg:
                    raise BridgeError("bridge_rpc_%s" % msg["error"].get("code"))
                return msg.get("result") or {}

    def _readline(self, deadline):
        return _read_line(self.proc.stdout.fileno(), self._out, deadline)

    def _tool(self, name, arguments):
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        body = result.get("structuredContent")
        if body is None:
            try:
                body = json.loads(result["content"][0]["text"])
            except (KeyError, IndexError, TypeError, ValueError):
                raise BridgeError("bridge_protocol") from None
        if result.get("isError"):
            raise BridgeError(str(body.get("error", "bridge_error")), body.get("retry"))
        return body

    def read(self, after_id):
        body = self._tool("bridge_read", {"connection_id": self.connection, "after_id": after_id})
        return body.get("message"), body.get("after_id", after_id)

    def ack(self, message_id):
        return self._tool("bridge_ack", {"message_id": message_id, "connection_id": self.connection,
                                         "session_id": self.session})

    def reply(self, message_id, text):
        return self._tool("bridge_reply", {"message_id": message_id, "connection_id": self.connection,
                                           "session_id": self.session, "text": text})

    def close(self):
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        for pipe in (self.proc.stdout, self.proc.stderr):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass


@contextmanager
def registered_stdio(start, provider, worker, *, timeout=10.0, discard_worker_stderr=False):
    """Borrow the original worker pipes during a verified local launch. Linux only.

    The registrar owns the initial stderr handshake and live grant. The gateway owns
    both original Popen children throughout, including diagnostics and their shutdown.
    No process, registration identity, provider request or message is created here.

    After the handshake, use discard_worker_stderr=True for the registrar to
    drain worker stderr. Otherwise the caller must drain it while the worker
    runs to avoid blocking on a full pipe. Use exactly one reader at a time.
    """
    try:
        from local_bridge_registrar import registered
    except ModuleNotFoundError as e:
        if e.name != "local_bridge_registrar":
            raise
        raise BridgeError("bridge_registrar_unavailable") from None
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
        raise ValueError("invalid_bridge_timeout")
    opts = {"discard_worker_stderr": True} if discard_worker_stderr else {}
    with registered(start, provider, worker, **opts) as ended:
        link = _RegisteredStdio(start, provider, worker, ended, timeout)
        try:
            response = link._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "nexus-bridge-link", "version": "0.1.0"}})
            if (not isinstance(response, dict) or response.get("protocolVersion") != PROTOCOL
                    or not isinstance(response.get("capabilities"), dict)
                    or not isinstance(response["capabilities"].get("tools"), dict)):
                raise BridgeError("bridge_protocol")
            link._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            yield link
        finally:
            link.close()


class _RegisteredStdio(BridgeStdio):
    """One reader/writer of the verified worker's original stdin/stdout; never read stderr."""
    def __init__(self, start, provider, worker, ended, timeout):
        import stat
        if not worker.stdin or not worker.stdout or any(not stat.S_ISFIFO(os.fstat(p.fileno()).st_mode)
                                                         for p in (worker.stdin, worker.stdout)):
            raise BridgeError("bridge_channel")
        self._provider, self._worker = provider, worker
        self._start, self._ended, self.timeout = start, ended, timeout
        self.peer = None  # The registrar consumed and verified it. Never replay a descriptor.
        self._closed = threading.Event()
        self._id, self._lock, self._buf = 0, threading.Lock(), bytearray()

    @property
    def proc(self):
        return self._worker

    @property
    def session(self):
        return self._start.session

    @property
    def connection(self):
        return self._start.connection

    def close(self):
        self._closed.set()

    def _check(self):
        if (self._closed.is_set() or self._ended.is_set()
                or self._provider.poll() is not None or self._worker.poll() is not None):
            raise BridgeError("bridge_channel")

    def _wait(self, read, deadline):
        import select
        fd = (self.proc.stdout if read else self.proc.stdin).fileno()
        while True:
            self._check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                raise BridgeError("bridge_timeout")
            r, w, _ = select.select([fd] if read else [], [] if read else [fd], [], min(.1, remaining))
            if r or w:
                self._check()
                return fd

    def _send(self, message):
        data = memoryview((json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
        deadline = time.monotonic() + self.timeout
        try:
            while data:
                fd = self._wait(False, deadline)
                # POSIX guarantees atomic writes <= PIPE_BUF; this pipe has exactly one writer.
                count = os.write(fd, data[:512])
                if not count:
                    raise OSError("pipe closed")
                data = data[count:]
        except (OSError, ValueError):
            self.close()
            raise BridgeError("bridge_channel") from None

    def _readline(self, deadline):
        try:
            while True:
                self._check()
                end = self._buf.find(b"\n")
                if end >= 0:
                    line = bytes(self._buf[:end + 1])
                    del self._buf[:end + 1]
                    return line
                if len(self._buf) >= 1 << 20:
                    self.close()
                    raise BridgeError("bridge_protocol")
                fd = self._wait(True, deadline)
                chunk = os.read(fd, min(65536, (1 << 20) - len(self._buf)))
                if not chunk:
                    raise OSError("pipe closed")
                self._buf.extend(chunk)
        except (OSError, ValueError):
            self.close()
            raise BridgeError("bridge_channel") from None


# ---------------------------------------------------------------- bridge in memory

class MemoryBridge:
    """The bridge contract without a database: one message per read, cursor '<session>:<n>',
    ack only after a read in this session, reply only after ack, equal reply idempotent,
    different reply -> bridge_reply_conflict."""

    def __init__(self, session_id, connection_id):
        self.session = session_id
        self.connection = connection_id
        self.items = []            # (position, message_id, text)
        self.offered = set()
        self.acked = {}
        self.replies = {}
        self.fail_next = {}        # operation -> error code, consumed once

    def deliver(self, message_id, text):
        self.items.append((len(self.items) + 1, str(message_id), text))

    def _maybe_fail(self, op):
        code = self.fail_next.pop(op, None)
        if code:
            raise BridgeError(code)

    def read(self, after_id):
        self._maybe_fail("read")
        pos = 0
        if after_id != "0":
            prefix, _, ordinal = after_id.partition(":")
            if prefix != self.session or not ordinal.isdigit():
                raise BridgeError("bridge_cursor_invalid")
            pos = int(ordinal)
        for position, mid, text in self.items:
            if position > pos:
                self.offered.add(mid)
                return {"message_id": mid, "text": text}, "%s:%d" % (self.session, position)
        return None, after_id

    def ack(self, message_id):
        self._maybe_fail("ack")
        if message_id not in self.offered:
            raise BridgeError("bridge_unavailable")
        self.acked.setdefault(message_id, time.time())
        return {"message_id": message_id, "state": "received"}

    def reply(self, message_id, text):
        self._maybe_fail("reply")
        if message_id not in self.acked:
            raise BridgeError("bridge_unavailable")
        if message_id in self.replies and self.replies[message_id] != text:
            raise BridgeError("bridge_reply_conflict")
        self.replies.setdefault(message_id, text)
        return {"message_id": message_id, "state": "answered"}

    def close(self):
        pass


# ---------------------------------------------------------------- local state

def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path, data):
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _sync_dir(d)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


class CursorStore:
    """Private state per connection. Keep unresolved message IDs across session changes."""

    def __init__(self, directory, session_id):
        os.makedirs(directory, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
        self.path = os.path.join(directory, "state.json")
        self.marker = os.path.join(directory, ".outcomes-v2")
        self.session = session_id
        self.reload()

    def reload(self, connection=None):
        def require(ok):
            if not ok:
                raise BridgeError("bridge_state_unavailable")

        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except FileNotFoundError:
            require(not os.path.lexists(self.marker))
            d = {"session": self.session, "after_id": "0", "pending": None}
        except (ValueError, RecursionError):
            raise BridgeError("bridge_state_unavailable") from None
        require(isinstance(d, dict) and {"session", "after_id", "pending"} <= d.keys())
        sid, after, pending = d["session"], d["after_id"], d["pending"]
        require(isinstance(sid, str) and sid and isinstance(after, str) and (after == "0" or
                (after.startswith(sid + ":") and after[len(sid) + 1:].isascii() and after[len(sid) + 1:].isdigit())))
        legacy = "format" not in d
        if legacy:
            require(set(d) == {"session", "after_id", "pending"} and not os.path.lexists(self.marker))
            d.update(format=2, connection=connection, held={})
        else:
            require(d["format"] == 2 and isinstance(d.get("connection"), str) and d["connection"]
                    and (connection is None or d["connection"] == connection) and isinstance(d.get("held"), dict))
        require(all(isinstance(mid, str) and mid and isinstance(v, list) and len(v) == 2
                    and isinstance(v[0], str) and v[0] and v[1] in ("unknown", "no_reply")
                    for mid, v in d["held"].items()))
        if pending is not None:
            require(isinstance(pending, dict) and isinstance(pending.get("message_id"), str) and pending["message_id"])
            if legacy:
                require(set(pending) == {"message_id", "text"} and isinstance(pending["text"], str))
            else:
                require((pending.get("kind") == "started" and set(pending) == {"kind", "message_id"}) or
                        (pending.get("kind") == "answer" and set(pending) == {"kind", "message_id", "text"}
                         and isinstance(pending["text"], str) and pending["text"].strip()))
            if legacy or sid != self.session:
                # A legacy pending text may be an error code. Do not send it or call the provider again.
                d["held"][pending["message_id"]] = [sid, "unknown"]
                d["pending"] = None
        if sid != self.session:
            d.update(session=self.session, after_id="0")
        self.data = d

    @property
    def after_id(self):
        return self.data["after_id"]

    def save(self):
        _atomic_write(self.path, self.data)
        if not os.path.lexists(self.marker):
            # Production creates <existing owner state>/provider-bridge/<connection> on first use.
            parent = os.path.dirname(os.path.abspath(os.path.dirname(self.path)))
            _sync_dir(parent)
            _sync_dir(os.path.dirname(parent))
            _atomic_write(self.marker, 2)

    def prior(self, mid):
        pending = self.data["pending"]
        if pending and pending["message_id"] != mid:
            # The old offer disappeared before completion. Never transfer its answer to the new offer.
            self.data["held"][pending["message_id"]] = [self.session, "unknown"]
            self.data["pending"] = None
            self.save()
        held = self.data["held"].get(mid)
        if held:
            return held[1], None
        if self.data["pending"]:
            return ("answer", pending["text"]) if pending["kind"] == "answer" else ("unknown", None)
        return None, None

    def pending(self, mid, kind, **fields):
        self.data["pending"] = dict(message_id=mid, kind=kind, **fields)
        self.save()

    def advance(self, after_id, mid, outcome):
        if outcome in ("unknown", "no_reply"):
            self.data["held"].setdefault(mid, [self.session, outcome])
        self.data.update(after_id=after_id, pending=None)
        self.save()


# ---------------------------------------------------------------- the link

def fit_reply(text):
    if not isinstance(text, str) or not text.strip():
        raise ProviderOutcomeUnknown("provider_invalid_output")
    if len(text) <= REPLY_MAX:
        return text
    return text[:REPLY_MAX - len(CUT_MARK)] + CUT_MARK


class Link:
    """run(text) -> answer text; raises ProviderFailure(code) when the application failed."""

    def __init__(self, bridge, store, run, log=None):
        self.bridge = bridge
        self.store = store
        self.run = run
        self.log = log or (lambda event, **fields: None)

    def step(self):
        """Settle one offer under the caller's profile lock. A received message need not have an answer."""
        self.store.reload(self.bridge.connection)
        message, next_after = self.bridge.read(self.store.after_id)
        if not message:
            return "idle"
        mid = str(message["message_id"])
        self.bridge.ack(mid)
        kind, answer = self.store.prior(mid)
        if kind in ("unknown", "no_reply"):
            self.store.advance(next_after, mid, kind)
            self.log(kind, message_id=mid)
            return kind
        if kind is None:
            # Persist the intent before an external effect; only a typed answer is safe to replay.
            self.store.pending(mid, "started")
            try:
                answer = fit_reply(self.run(message["text"]))
            except ProviderFailure as err:
                self.store.advance(next_after, mid, err.outcome)
                self.log("provider_failed", message_id=mid, code=err.code)
                return err.outcome
            self.store.pending(mid, "answer", text=answer)
            self.log("provider_ok", message_id=mid, length=len(answer))
        try:
            self.bridge.reply(mid, answer)
            outcome = "answered"
        except BridgeError as err:
            if err.code != "bridge_reply_conflict":
                raise
            outcome = "already_answered"   # another reply was recorded earlier; never overwrite it
            self.log("reply_conflict", message_id=mid)
        self.store.advance(next_after, mid, outcome)
        self.log(outcome, message_id=mid)
        return outcome

    def serve(self, stop, idle_wait=2.0, max_wait=30.0):
        wait = idle_wait
        while not stop.is_set():
            try:
                outcome = self.step()
            except BridgeError as err:
                self.log("bridge_error", code=err.code)
                if err.code in ("bridge_channel", "bridge_peer_missing"):
                    raise
                outcome = "idle"
            if outcome == "idle":
                stop.wait(wait)
                wait = min(max_wait, wait * 2)
            else:
                wait = idle_wait


class ProviderFailure(Exception):
    outcome = "no_reply"

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class ProviderOutcomeUnknown(ProviderFailure):
    outcome = "unknown"
