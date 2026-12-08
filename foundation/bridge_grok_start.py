#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run the registered Grok provider under the configured holder's Unix identity."""
import json
import os
from pathlib import Path
import signal
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge_link import fit_reply
from provider_application import Connection, ProviderApplication, ProviderOutcomeUnknown, UUID
from provider_bridge_catalog import PROVIDERS


RUNTIME = Path("/run")
KEY_DIRECTORY = "redimo-nexus-grok-credentials"
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
MAX_FRAME = 1 << 20
MAX_KEY = 4096


def read_api_key(connection):
    """Read the vault's per-connection credential through non-writable directory handles."""
    if not UUID.fullmatch(connection.id):
        raise ValueError("provider_key_unavailable")
    runtime = os.open(RUNTIME, DIRECTORY_FLAGS)
    try:
        directory = os.open(KEY_DIRECTORY, DIRECTORY_FLAGS, dir_fd=runtime)
        try:
            for fd in (runtime, directory):
                info = os.fstat(fd)
                if info.st_uid != 0 or info.st_mode & 0o022:
                    raise ValueError("provider_key_unavailable")
            key_fd = os.open(connection.id + ".key", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory)
            with os.fdopen(key_fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or stat.S_IMODE(info.st_mode) != 0o600):
                    raise ValueError("provider_key_unavailable")
                raw = stream.read(MAX_KEY + 1)
        finally:
            os.close(directory)
    finally:
        os.close(runtime)
    key = raw.rstrip(b"\r\n")
    if len(raw) > MAX_KEY or not key or any(c < 33 or c > 126 for c in key):
        raise ValueError("provider_key_unavailable")
    return key.decode("ascii")


def frame(source):
    line = source.readline(MAX_FRAME + 1)
    if not line:
        return None
    if len(line) > MAX_FRAME or not line.endswith(b"\n"):
        raise ValueError("provider_input")
    return json.loads(line)


def send(sink, event):
    sink.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n")
    sink.flush()


def serve(source, sink):
    setup = frame(source)
    ctx = setup["context"]
    connection = Connection(ctx["connection"], "grok", ctx["mode"], setup["account"], "manager")
    owner_state = Path(setup["owner_state"])
    state = owner_state.stat()
    if state.st_uid != os.geteuid() or state.st_mode & 0o022:
        raise ValueError("provider_profile_unavailable")
    app = ProviderApplication(PROVIDERS["grok"], connection, owner_state, get_api_key=read_api_key)
    if app.provider.available is not None and not app.provider.available():
        raise ValueError("provider_unavailable")
    if ctx["mode"] == "api":
        read_api_key(connection)
    with app.locked_profile():
        pass  # Verify the profile before the launcher can acknowledge an owner message.
    send(sink, ctx)
    while (event := frame(source)) is not None:
        try:
            message = event["message"]
            part, = message["content"]
            prompt = part["text"]
            if (event["type"] != "user" or message["role"] != "user" or part["type"] != "text"
                    or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 12000):
                raise ValueError("provider_input")
            with app.locked_profile():
                answer = fit_reply(app.reply(prompt))
        except Exception as problem:
            code = "provider_outcome_unknown" if isinstance(problem, ProviderOutcomeUnknown) else "provider_failed"
            send(sink, dict(type="result", is_error=True, code=code))
            return 75
        send(sink, dict(type="result", result=answer))
    return 0


def terminate(_signum, _frame):
    # Unwind the active ACP turn so its finally block kills the agent process group.
    raise SystemExit(75)


def main():
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        print("grok_start_identity", file=sys.stderr)
        return 75
    signal.signal(signal.SIGTERM, terminate)
    try:
        return serve(sys.stdin.buffer, sys.stdout.buffer)
    except Exception:
        print("grok_start_unavailable", file=sys.stderr)
        return 75


if __name__ == "__main__":
    sys.exit(main())
