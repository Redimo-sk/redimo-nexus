#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Grok or Codex (R6a-CX) device login and sign-in state of the holder's persistent profile (R6a.2).

Started only by nexus_bridge_launcher.spawn() under the configured holder (setpriv, no capabilities or groups).
stdin carries one line from the launcher's own configuration: {"op": "login"|"stav", "connection", "account",
"owner_state"} and, for Codex, "provider": "codex" (codex_device_challenge decides the challenge and the verdict;
the state is `codex login status` of the same persistent profile). The profile is ProviderApplication(PROVIDERS["grok"], Connection(cid, "grok", "subscription",
account, "manager"), owner_state), the same one bridge_grok_start.py and v3.2 grok-profil.py read.

stdout carries at most these JSON lines and nothing else:
  login: {"url", "code", "seconds"} or {"error": <fixed code>}, then {"stav", "dovod"};
  stav:  {"stav": "OVERENE"|"NEOVERENE", "dovod": <fixed code>}.
The CLI output stays in this process: at most 8 KiB or 18 s are searched for the challenge, the rest is dropped.
SIGTERM, the alarm and the end of this process end the CLI (killpg in _execute, parent-death signal).
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_device_challenge as cdc  # noqa: E402
import grok_device_challenge as gdc  # noqa: E402
from provider_application import (Connection, ProviderApplication, ProviderFailure,  # noqa: E402
                                  _die_with_parent)

MAX_SETUP = 1024
STATE_SECONDS = 30
BUSY_RETRY_SECONDS = 5


class Stop(Exception):
    """A fixed code; never derived from the CLI output."""


def emit(sink, event):
    sink.write(json.dumps(event, separators=(",", ":")).encode("ascii") + b"\n")
    sink.flush()


def application(setup):
    from provider_bridge_catalog import PROVIDERS
    if (not isinstance(setup, dict) or set(setup) - {"provider"} != {"op", "connection", "account", "owner_state"}
            or setup.get("provider", "grok") not in ("grok", "codex")
            or setup["op"] not in ("login", "stav") or not isinstance(setup["owner_state"], str)):
        raise Stop("poziadavka")
    provider = setup.get("provider", "grok")
    owner_state = Path(setup["owner_state"])
    info = owner_state.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise Stop("profil_nedostupny")
    connection = Connection(setup["connection"], provider, "subscription", setup["account"], "manager")
    app = ProviderApplication(PROVIDERS[provider], connection, owner_state)
    if app.provider.available is not None and not app.provider.available():
        raise Stop("aplikacia_nedostupna")
    return app


def checks(app):
    return cdc if app.provider.key == "codex" else gdc


def state(app):
    """grok-profil.py stav (Codex: login status) under the profile lock; only the verdict leaves this function."""
    args = [*app.method.status[0]] if app.provider.key == "codex" else ["models"]
    rc = out = None
    end = time.monotonic() + BUSY_RETRY_SECONDS
    while True:
        try:
            with app.locked_profile(blocking=False):
                done = subprocess.run([str(app.provider.binary), *args], env=app._environment(),
                                      cwd=app.profile, stdin=subprocess.DEVNULL, capture_output=True,
                                      timeout=STATE_SECONDS, preexec_fn=_die_with_parent)
            rc, out = done.returncode, done.stdout + done.stderr
            break
        except ProviderFailure as failure:
            if str(failure) != "provider_profile_busy":
                break
            if time.monotonic() >= end:
                return {"stav": "NEOVERENE", "dovod": "profil_obsadeny"}
            time.sleep(0.5)
        except (OSError, subprocess.SubprocessError, ValueError):
            break
    verified, reason = checks(app).verdict(rc, out)
    return {"stav": "OVERENE" if verified else "NEOVERENE", "dovod": reason}


def login(app, sink):
    gdc = checks(app)  # the provider's fixed checks; same names in both modules
    raw = bytearray()
    sent = False

    def expire(_signum, _frame):
        raise Stop("vyprsalo" if sent else "challenge_timeout")

    def on_output(chunk):
        nonlocal sent
        if sent:
            return  # dropped: only the challenge may leave
        raw.extend(chunk[:gdc.MAX_OUTPUT - len(raw)])
        found = gdc.challenge(bytes(raw))
        if found:
            seconds = gdc.provider_seconds(bytes(raw))
            raw[:] = b"\0" * len(raw)
            raw.clear()
            sent = True
            emit(sink, dict(found, seconds=seconds))
            signal.alarm(seconds)
        elif len(raw) >= gdc.MAX_OUTPUT:
            raise Stop("challenge_neplatny")

    signal.signal(signal.SIGALRM, expire)
    signal.alarm(gdc.CHALLENGE_SECONDS)
    try:
        app.login(on_output, timeout=gdc.ATTEMPT_SECONDS, blocking=False, die_with_parent=True)
    except ProviderFailure as failure:
        code = str(failure)
        if code == "provider_profile_busy":
            raise Stop("profil_obsadeny") from None
        if not sent:
            raise Stop("challenge_neplatny") from None
        # A failed CLI exit still ends in the same state check below.
    finally:
        signal.alarm(0)
        raw.clear()
    if not sent:
        raise Stop("challenge_neplatny")
    emit(sink, state(app))


def serve(source, sink):
    line = source.readline(MAX_SETUP + 1)
    if len(line) > MAX_SETUP or not line.endswith(b"\n"):
        raise Stop("poziadavka")
    setup = json.loads(line)
    app = application(setup)
    if setup["op"] == "stav":
        emit(sink, state(app))
    else:
        login(app, sink)
    return 0


def terminate(_signum, _frame):
    # Unwind into _execute's finally, which kills the CLI's own process group.
    raise SystemExit(75)


def main():
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        return 75
    signal.signal(signal.SIGTERM, terminate)
    sink = sys.stdout.buffer
    try:
        return serve(sys.stdin.buffer, sink)
    except Stop as stop:
        code = str(stop)
    except (ProviderFailure, ValueError, OSError):
        code = "login_zlyhal"
    try:
        emit(sink, {"error": code})
    except OSError:
        pass
    return 75


if __name__ == "__main__":
    sys.exit(main())
