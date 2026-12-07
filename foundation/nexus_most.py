#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Claude Code (or any MCP client with hooks) as a Nexus manager over the addressed message bridge.

    nexus-most mcp            MCP stdio server for the client: starts addressed_message_bridge.py as
                              its child, reads the child's "bridge_peer" line, hands it to the
                              configured registrar, then relays MCP lines both ways unchanged. It
                              watches bridge_read / bridge_ack / bridge_reply results and polls
                              bridge_read itself, so it always knows which message waits.
    nexus-most hook <event>   SessionStart, UserPromptSubmit or Stop: reads the hook JSON on stdin
                              and the waiting state; tells the model which message waits, with the
                              exact message, connection and session ids; Stop blocks while an
                              approved message has no reply.

Nothing is fixed in code. The profile (JSON, path in NEXUS_MOST_PROFILE) gives the connection,
the bridge command and environment, the registrar command and the state directory; the work
session comes from NEXUS_LEASE_SESSION of the launch. No account is judged: whoever is signed in
to the client answers. Message text never goes to the state file, logs or hook output; the model
reads it through bridge_read.

Profile keys: connection_id (UUID), bridge_command (argv list, without --connection-id),
bridge_env (object, optional), register_command (argv list; gets "bridge_peer <db> <incarnation>"
and the session on stdin, exit 0 = request accepted (a signal only: the evidence of the binding
stays with the launcher or registrar that owns both processes), exit 75 = registrar unavailable,
other = refused;
null or missing = no registrar in this deployment), state_dir (persistent directory, 0700),
poll_seconds (optional, default 5), timeout_seconds (optional, default 30).

Only the independent registrar may register the bridge peer. When it is not available the relay
does not start the bridge and the hooks report it with a fixed text; nothing here registers,
retries another way or blocks the client.
"""
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EVENTS = ("SessionStart", "UserPromptSubmit", "Stop")
OWN_PREFIX = "nexus-most-"
LINE_MAX = 1 << 20
REGISTRAR_UNAVAILABLE_EXIT = 75          # EX_TEMPFAIL: the registrar exists but cannot act now
UNAVAILABLE_TEXT = ("NEXUS bridge unavailable: the independent registrar is not available "
                    "(bridge_registrar_unavailable), so no message reaches this session. Do not "
                    "register or start the bridge another way; tell the owner the registrar is unavailable.")
REFUSED_TEXT = ("NEXUS bridge refused: the registrar did not register this session "
                "(bridge_registration_refused). Do not retry another way; tell the owner.")


class ProfileError(Exception):
    pass


def load_profile(path=None):
    path = Path(path or os.environ.get("NEXUS_MOST_PROFILE", ""))
    if not path.is_file():
        raise ProfileError("nexus_most_profile_missing")
    profile = json.loads(path.read_text(encoding="utf-8"))
    session = os.environ.get("NEXUS_LEASE_SESSION", "")
    connection = profile.get("connection_id", "")
    if not (isinstance(connection, str) and UUID.fullmatch(connection) and UUID.fullmatch(session)):
        raise ProfileError("nexus_most_identity_invalid")
    for key in ("bridge_command", "register_command"):
        value = profile.get(key)
        if key == "register_command" and value is None:
            profile[key] = None                  # this deployment has no registrar
            continue
        if not (isinstance(value, list) and value and all(isinstance(x, str) and x for x in value)):
            raise ProfileError("nexus_most_%s_invalid" % key)
    state_dir = Path(profile.get("state_dir", ""))
    if not state_dir.is_absolute() or str(state_dir).startswith(("/run/", "/dev/shm/")):
        raise ProfileError("nexus_most_state_dir_invalid")
    profile["session_id"] = session
    profile["state_dir"] = state_dir
    return profile


def registrar_available(profile):
    """True when the profile names a registrar program that exists and is executable."""
    command = profile.get("register_command")
    return bool(command) and shutil.which(command[0]) is not None


def state_path(profile):
    state_dir = profile["state_dir"]
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = state_dir.lstat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ProfileError("nexus_most_state_dir_unsafe")
    return state_dir / ("%s.%s.json" % (profile["session_id"], profile["connection_id"]))


def read_state(path):
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state.setdefault("cursor", "0")
    state.setdefault("waiting", {})          # message_id -> "offered" | "acked"
    state.setdefault("answered", [])
    state.setdefault("bridge", "starting")
    return state


def write_state(path, state):
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".state-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------------- MCP relay

class Relay:
    """One client <-> one bridge child. Lines are relayed byte for byte; own polls use string ids
    with OWN_PREFIX and their answers are never forwarded."""

    def __init__(self, profile, client_in, client_out):
        self.profile = profile
        self.session = profile["session_id"]
        self.connection = profile["connection_id"]
        self.timeout = float(profile.get("timeout_seconds", 30))
        self.poll = float(profile.get("poll_seconds", 5))
        self.path = state_path(profile)
        self.client_in, self.client_out = client_in, client_out
        self.lock = threading.Lock()          # state file and child stdin
        self.out_lock = threading.Lock()      # client stdout
        self.pending = {}                     # forwarded request id -> (tool name, arguments)
        self.own = 0
        self._own_after = {}                  # own poll id -> cursor it asked with
        self.stop = threading.Event()
        state = read_state(self.path)
        state.update(bridge="starting")
        write_state(self.path, state)

    # state -------------------------------------------------------------------------------
    def _update(self, change):
        with self.lock:
            state = read_state(self.path)
            change(state)
            write_state(self.path, state)

    def _observe(self, name, arguments, result):
        """Fold one tool result into the waiting state (ids only, never text)."""
        if not isinstance(result, dict) or result.get("isError"):
            return
        body = result.get("structuredContent")
        if body is None:
            try:
                body = json.loads(result["content"][0]["text"])
            except (KeyError, IndexError, TypeError, ValueError):
                return
        if not isinstance(body, dict):
            return

        def change(state):
            waiting = state["waiting"]
            if name == "bridge_read":
                message, after = body.get("message"), body.get("after_id")
                if isinstance(message, dict) and message.get("message_id") is not None and isinstance(after, str):
                    mid = str(message["message_id"])
                    if mid in state["answered"]:
                        if not waiting:
                            state["cursor"] = after      # answered earlier: move past it
                    elif mid not in waiting:
                        waiting[mid] = {"stage": "offered", "read_after": str(arguments.get("after_id", "0")),
                                        "next": after}
                elif message is None and isinstance(after, str) and not waiting:
                    state["cursor"] = after
            elif name == "bridge_ack":
                entry = waiting.get(str(arguments.get("message_id")))
                if entry:
                    entry["stage"] = "acked"
            elif name == "bridge_reply":
                mid = str(arguments.get("message_id"))
                entry = waiting.pop(mid, None)
                if mid not in state["answered"]:
                    state["answered"] = (state["answered"] + [mid])[-500:]
                if entry and not waiting:
                    state["cursor"] = entry["next"]
        self._update(change)

    # child -------------------------------------------------------------------------------
    def start_child(self):
        if not registrar_available(self.profile):
            self._update(lambda s: s.update(bridge="unavailable"))
            raise ProfileError("bridge_registrar_unavailable")      # the bridge is not even started
        argv = [*self.profile["bridge_command"], "--connection-id", self.connection]
        env = {"PATH": "/usr/bin:/bin", **{str(k): str(v) for k, v in self.profile.get("bridge_env", {}).items()},
               "NEXUS_LEASE_SESSION": self.session}
        self.child = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, close_fds=True)
        outcome = "refused"
        try:
            try:
                line = _read_line(self.child.stderr.fileno(), bytearray(), time.monotonic() + self.timeout, 4096)
            except (TimeoutError_, BridgeClosed):
                line = b""
            parts = line.decode("utf-8", "replace").split()
            if len(parts) != 3 or parts[0] != "bridge_peer" or not parts[1].isdigit() or not UUID.fullmatch(parts[2]):
                raise ProfileError("bridge_peer_missing")
            try:
                registered = subprocess.run(self.profile["register_command"],
                                            input=("bridge_peer %s %s\nsession %s\nconnection %s\n" % (
                                                parts[1], parts[2], self.session, self.connection)).encode(),
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            timeout=self.timeout, close_fds=True)
            except (FileNotFoundError, PermissionError):
                outcome = "unavailable"
                raise ProfileError("bridge_registrar_unavailable")
            if registered.returncode == REGISTRAR_UNAVAILABLE_EXIT:
                outcome = "unavailable"
                raise ProfileError("bridge_registrar_unavailable")
            if registered.returncode:
                raise ProfileError("bridge_registration_refused")
        except BaseException:
            self.child.kill()
            self.child.wait()
            self._update(lambda s: s.update(bridge=outcome))
            raise
        threading.Thread(target=self._drain, args=(self.child.stderr,), daemon=True).start()
        self._update(lambda s: s.update(bridge="ready", peer=parts[1]))

    @staticmethod
    def _drain(stream):
        try:
            for _ in stream:
                pass
        except (OSError, ValueError):
            pass

    def _to_child(self, data):
        with self.lock:
            self.child.stdin.write(data)
            self.child.stdin.flush()

    def _to_client(self, data):
        with self.out_lock:
            self.client_out.write(data)
            self.client_out.flush()

    # directions --------------------------------------------------------------------------
    def client_to_child(self):
        try:
            for raw in self.client_in:
                try:
                    message = json.loads(raw)
                except ValueError:
                    message = None
                if isinstance(message, dict) and message.get("method") == "tools/call" and "id" in message:
                    params = message.get("params") or {}
                    if isinstance(params, dict):
                        self.pending[json.dumps(message["id"])] = (params.get("name"), params.get("arguments") or {})
                self._to_child(raw if raw.endswith(b"\n") else raw + b"\n")
        except (OSError, ValueError):
            pass
        finally:
            self.stop.set()
            try:
                self.child.stdin.close()
            except OSError:
                pass

    def child_to_client(self):
        pending = bytearray()
        fd = self.child.stdout.fileno()
        try:
            while True:
                try:
                    line = _read_line(fd, pending, time.monotonic() + 3600)
                except TimeoutError_:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    message = None
                rid = message.get("id") if isinstance(message, dict) else None
                if isinstance(rid, str) and rid.startswith(OWN_PREFIX):
                    self._observe("bridge_read", {"after_id": self._own_after.pop(rid, "0")}, message.get("result"))
                    continue
                key = json.dumps(rid) if rid is not None else None
                if key in self.pending:
                    name, arguments = self.pending.pop(key)
                    if name in ("bridge_read", "bridge_ack", "bridge_reply"):
                        self._observe(name, arguments, message.get("result"))
                self._to_client(line + b"\n")
        except (BridgeClosed, OSError, ValueError):
            pass
        finally:
            self.stop.set()
            self._update(lambda s: s.update(bridge="closed"))

    def poller(self):
        """Ask the bridge itself whether a message waits; reads are idempotent for the session."""
        while not self.stop.wait(self.poll):
            state = read_state(self.path)
            if state["waiting"]:
                continue                       # the model has one in hand
            self.own += 1
            rid = "%s%d" % (OWN_PREFIX, self.own)
            self._own_after[rid] = state["cursor"]
            request = {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                       "params": {"name": "bridge_read",
                                  "arguments": {"connection_id": self.connection, "after_id": state["cursor"]}}}
            try:
                self._to_child(json.dumps(request, separators=(",", ":")).encode() + b"\n")
            except (OSError, ValueError):
                return

    def run(self):
        self.start_child()
        reader = threading.Thread(target=self.child_to_client, daemon=True)
        reader.start()
        threading.Thread(target=self.poller, daemon=True).start()
        self.client_to_child()
        try:
            self.child.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        reader.join(self.timeout)              # the last answers reach the client, state says closed
        return 0


class BridgeClosed(Exception):
    pass


class TimeoutError_(Exception):
    pass


def _read_line(fd, pending, deadline, limit=LINE_MAX):
    while b"\n" not in pending:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError_()
        chunk = os.read(fd, 65536)
        if not chunk:
            raise BridgeClosed()
        pending.extend(chunk)
        if len(pending) > limit and b"\n" not in pending:
            raise BridgeClosed()
    line, _, rest = bytes(pending).partition(b"\n")
    pending[:] = rest
    return line


# ------------------------------------------------------------------------- hooks

def hook(event, data, profile):
    """The hook answer (a dict for stdout) or None. Never blocks a Stop that already continues."""
    if event not in EVENTS or not isinstance(data, dict):
        return None
    state = read_state(state_path(profile))
    session, connection = profile["session_id"], profile["connection_id"]
    waiting = state["waiting"]
    blocked = state.get("bridge") if state.get("bridge") in ("unavailable", "refused") else None
    if blocked is None and not registrar_available(profile):
        blocked = "unavailable"
    if blocked:
        # Report, never work around it, and never hold the client in a Stop it cannot resolve.
        if event == "Stop":
            return None
        text = "%s Session %s, connection %s." % (
            UNAVAILABLE_TEXT if blocked == "unavailable" else REFUSED_TEXT, session, connection)
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
    if event == "Stop":
        if not waiting or data.get("stop_hook_active") is True:
            return None
    elif not waiting and event == "UserPromptSubmit":
        return None
    lines = ["NEXUS bridge: session %s, connection %s, bridge %s, waiting %d." % (
        session, connection, state.get("bridge"), len(waiting))]
    for mid, entry in sorted(waiting.items(), key=lambda item: int(item[0]) if item[0].isdigit() else 0)[:20]:
        if not isinstance(entry, dict):
            continue
        if entry.get("stage") == "offered":
            lines.append("message_id %s waits: call bridge_read {connection_id: %s, after_id: %s}, then "
                         "bridge_ack {message_id: %s, connection_id: %s, session_id: %s}." % (
                             mid, connection, json.dumps(entry.get("read_after", "0")), mid, connection, session))
        else:
            lines.append("message_id %s is acknowledged and has no reply: answer it with bridge_reply "
                         "{message_id: %s, connection_id: %s, session_id: %s, text}." % (mid, mid, connection, session))
    if not waiting:
        lines.append("No approved message waits. Check with bridge_read {connection_id: %s, after_id: %s}." % (
            connection, json.dumps(state["cursor"])))
    result = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "\n".join(lines)}}
    if event == "Stop":
        result = {"decision": "block", "reason": "\n".join(lines)}
    return result


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        profile = load_profile()
        if argv == ["mcp"]:
            return Relay(profile, sys.stdin.buffer, sys.stdout.buffer).run()
        if len(argv) == 2 and argv[0] == "hook" and argv[1] in EVENTS:
            raw = sys.stdin.buffer.read(262145)
            if len(raw) > 262144:
                return 0
            result = hook(argv[1], json.loads(raw or b"{}"), profile)
            if result:
                sys.stdout.write(json.dumps(result) + "\n")
            return 0
    except ProfileError as err:
        print(str(err), file=sys.stderr)       # a fixed code, never message text
        return 0 if argv[:1] == ["hook"] else 78
    except (ValueError, OSError, subprocess.SubprocessError, TimeoutError_, BridgeClosed):
        print("nexus_most_failed", file=sys.stderr)
        return 0 if argv[:1] == ["hook"] else 78
    print("usage: nexus-most mcp | nexus-most hook SessionStart|UserPromptSubmit|Stop", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
