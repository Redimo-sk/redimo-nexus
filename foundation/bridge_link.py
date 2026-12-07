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
are idempotent. The provider answer is kept on disk until the cursor moves, so a retry sends the
same text and never causes bridge_reply_conflict. Message text and answers never go to logs:
the log carries codes, message ids and lengths only. Standard library only.
"""
import json
import os
import select
import subprocess
import tempfile
import threading
import time

REPLY_MAX = 12000
CUT_MARK = "\n[…]"
EMPTY_REPLY = "provider_empty_output"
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
                line = _read_line(self.proc.stdout.fileno(), self._out, deadline)
                try:
                    msg = json.loads(line)
                except ValueError:
                    raise BridgeError("bridge_protocol") from None
                if not isinstance(msg, dict) or msg.get("id") != rid:
                    continue                      # notifications or stale answers
                if "error" in msg:
                    raise BridgeError("bridge_rpc_%s" % msg["error"].get("code"))
                return msg.get("result") or {}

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
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


class CursorStore:
    """state.json in the connection's state directory (0700): cursor and the pending answer.
    The cursor belongs to one session: a new session starts again from '0' (the bridge does not
    carry messages over to a new session)."""

    def __init__(self, directory, session_id):
        os.makedirs(directory, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
        self.path = os.path.join(directory, "state.json")
        self.session = session_id
        self.reload()

    def reload(self):
        """Read the state again; the link calls it before every step (another worker may have moved it)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (FileNotFoundError, ValueError):
            self.data = {}
        if self.data.get("session") != self.session:
            self.data = {"session": self.session, "after_id": "0", "pending": None}

    @property
    def after_id(self):
        return self.data["after_id"]

    def pending_for(self, message_id):
        p = self.data.get("pending")
        return p["text"] if p and p.get("message_id") == message_id else None

    def keep_pending(self, message_id, text):
        self.data["pending"] = {"message_id": message_id, "text": text}
        _atomic_write(self.path, self.data)

    def advance(self, after_id):
        self.data["after_id"] = after_id
        self.data["pending"] = None
        _atomic_write(self.path, self.data)


# ---------------------------------------------------------------- the link

def fit_reply(text):
    text = text if text.strip() else EMPTY_REPLY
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
        """One message. Returns 'idle', 'answered', 'already_answered' or raises BridgeError.
        The caller serialises steps of one connection (ProviderLink holds the profile lock)."""
        self.store.reload()
        message, next_after = self.bridge.read(self.store.after_id)
        if not message:
            return "idle"
        mid = str(message["message_id"])
        self.bridge.ack(mid)
        answer = self.store.pending_for(mid)
        if answer is None:
            try:
                answer = fit_reply(self.run(message["text"]))
                self.log("provider_ok", message_id=mid, length=len(answer))
            except ProviderFailure as err:
                answer = err.code                   # a fixed code, never application output
                self.log("provider_failed", message_id=mid, code=err.code)
            self.store.keep_pending(mid, answer)
        try:
            self.bridge.reply(mid, answer)
            outcome = "answered"
        except BridgeError as err:
            if err.code != "bridge_reply_conflict":
                raise
            outcome = "already_answered"   # another reply was recorded earlier; never overwrite it
            self.log("reply_conflict", message_id=mid)
        self.store.advance(next_after)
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
    def __init__(self, code):
        super().__init__(code)
        self.code = code
