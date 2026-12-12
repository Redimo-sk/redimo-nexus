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
  stav:  {"stav": "OVERENE"|"NEOVERENE", "dovod": <fixed code>};
  kvota: {"window": <included window or null>, "observed_at_ms": int, "end_ms": int|null} (R6a3c);
         Codex: {"windows": [{"window_key", "used_percent", "window_minutes", "resets_at"}], "observed_at": int s},
         read through a short app-server of the same profile (account/rateLimits/read) under the profile lock.
kvota_plan may add only an allowlisted Grok Build plan name.
kvota_detail (2001247, Grok only) adds "detail" only after authenticated billing (a "config" object): the keys of
grok_billing.billing_details (DETAIL_KEYS) and, from _x.ai/auth/info of the same ACP process, "registration":
{"subject", "email"} when grok_billing._registration accepts it. A failed identity read never costs the window.
The measurement reads only _x.ai/billing of the holder's profile under the profile lock, so it never runs beside the
holder's own CLI turn or login; it never writes the profile. No tier, account ID or raw billing leaves this process.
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
DETAIL_KEYS = frozenset(("plan", "start_ms", "end_ms", "cycle", "prepaidBalance", "onDemandCap", "onDemandUsed",
                         "monthlyLimit", "used", "unified", "on_demand_enabled"))
QUOTA_OPS = ("kvota", "kvota_plan", "kvota_detail")
QUOTA_SECONDS = 12  # inside the launcher's 20 s deadline, with the lock wait of at most BUSY_RETRY_SECONDS


class Stop(Exception):
    """A fixed code; never derived from the CLI output."""


def emit(sink, event):
    sink.write(json.dumps(event, separators=(",", ":")).encode("ascii") + b"\n")
    sink.flush()


def application(setup):
    from provider_bridge_catalog import PROVIDERS
    if (not isinstance(setup, dict) or set(setup) - {"provider"} != {"op", "connection", "account", "owner_state"}
            or setup.get("provider", "grok") not in ("grok", "codex")
            or setup["op"] not in ("login", "stav", *QUOTA_OPS) or not isinstance(setup["owner_state"], str)
            or (setup["op"] in ("kvota_plan", "kvota_detail") and setup.get("provider", "grok") != "grok")):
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


def quota(app, *, include_plan=False, detail=False):
    """R6a3c: the included window of the holder's own Grok profile, measured live through _x.ai/billing."""
    import grok_billing
    end = time.monotonic() + BUSY_RETRY_SECONDS
    while True:
        try:
            with app.locked_profile(blocking=False):
                return _codex_windows(app) if app.provider.key == "codex" else _billing(
                    app, grok_billing, include_plan=include_plan, detail=detail)
        except ProviderFailure as failure:
            if str(failure) != "provider_profile_busy":
                raise Stop("zlyhanie") from None
            if time.monotonic() >= end:
                raise Stop("profil_obsadeny") from None
            time.sleep(0.5)


def _billing(app, grok_billing, *, include_plan=False, detail=False):
    deadline = time.monotonic() + QUOTA_SECONDS
    with subprocess.Popen([str(app.provider.binary), "agent", "--no-leader", "stdio"], cwd=app.profile,
                          env=app._environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077,
                          preexec_fn=_die_with_parent) as process:
        try:
            buffer = bytearray()
            hello = grok_billing._request(process, buffer, 1, "initialize", {
                "protocolVersion": 1, "clientCapabilities": {},
                "clientInfo": {"name": "redimo-nexus", "version": "1"}}, deadline)
            if type(hello.get("protocolVersion")) is not int or hello["protocolVersion"] != 1:
                raise Stop("zlyhanie")
            result = grok_billing._request(process, buffer, 2, "_x.ai/billing", {}, deadline)
            # R7 2001247 kolo 1, nález 4: the window, period and observed_at_ms belong to the billing answer, not to
            # the end of the optional identity read that follows it.
            observed_ns = time.time_ns()
            registration = None
            if detail and isinstance(result.get("config"), dict):
                # auth/info may expose a cached or expired profile by itself: read it only after the same ACP
                # process returned authenticated billing; an optional identity read never costs the window.
                try:
                    info = grok_billing._request(process, buffer, 3, "_x.ai/auth/info", {},
                                                 min(deadline, time.monotonic() + 1.0))
                    registration = grok_billing._registration(info) if isinstance(info, dict) else None
                except (TimeoutError, EOFError, OSError, ValueError):
                    registration = None
        except TimeoutError:
            raise Stop("vyprsalo") from None
        except (EOFError, OSError, ValueError):
            raise Stop("zlyhanie") from None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    now = observed_ns / 1_000_000_000
    try:
        window = grok_billing.included_window(result, now)
    except (ValueError, OverflowError, OSError):
        window = None
    details = grok_billing.billing_details(result, now)
    response = {"window": window, "observed_at_ms": observed_ns // 1_000_000,
                "end_ms": details.get("end_ms")}
    if include_plan and isinstance(result.get("config"), dict) and "plan" in details:
        response["plan"] = details["plan"]
    if detail and isinstance(result.get("config"), dict):
        response["detail"] = {key: value for key, value in details.items() if key in DETAIL_KEYS}
        if registration is not None:
            response["detail"]["registration"] = {"subject": registration[0], "email": registration[1]}
    return response


def _codex_windows(app):
    """R6a-CX: Codex usage windows of the holder's own profile; never a turn, a login or account metadata.

    The holder's turns start a fresh client each time and hold the same profile lock, so this short app-server
    never runs beside them and cannot race a token rotation of the holder."""
    import codex_adapter
    from provider_bridge_catalog import CODEX_ROUTE
    with subprocess.Popen([str(app.provider.binary), *CODEX_ROUTE, "app-server", "--stdio"], cwd=app.profile,
                          env=app._environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077, bufsize=0,
                          preexec_fn=_die_with_parent) as process:
        try:
            rpc = codex_adapter._LoginAttempt(process)
            rpc.send("initialize", {"clientInfo": {"name": "redimo_nexus", "title": "REDIMO Nexus", "version": "1"}}, 1)
            rpc.send("initialized", {})
            result = rpc.send("account/rateLimits/read", {}, 2)
        except TimeoutError:
            raise Stop("vyprsalo") from None
        except (EOFError, OSError, ValueError):
            raise Stop("zlyhanie") from None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    # The same selection as codex_adapter.read_subscription_windows: the codex bucket, two windows, nothing else.
    buckets = result.get("rateLimitsByLimitId")
    snapshot = buckets.get("codex") if isinstance(buckets, dict) and buckets else result.get("rateLimits")
    if not isinstance(snapshot, dict) or snapshot.get("limitId") not in (None, "codex"):
        raise Stop("zlyhanie")
    windows = []
    for name in ("primary", "secondary"):
        window = snapshot.get(name)
        if not isinstance(window, dict):
            continue
        used = window.get("usedPercent")
        if type(used) is not int or not 0 <= used <= 100:
            continue
        minutes, reset = window.get("windowDurationMins"), window.get("resetsAt")
        windows.append({"window_key": name, "used_percent": used,
                        "window_minutes": minutes if type(minutes) is int and 0 < minutes <= 2147483647 else None,
                        "resets_at": reset if type(reset) is int and 0 < reset < 253402300800 else None})
    return {"windows": windows, "observed_at": int(time.time())}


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
    elif setup["op"] in QUOTA_OPS:
        emit(sink, quota(app, include_plan=setup["op"] == "kvota_plan", detail=setup["op"] == "kvota_detail"))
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
