#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run the registered Grok or Codex provider (R6a-CX) under the configured holder's Unix identity."""
import json
import os
from pathlib import Path
import signal
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge_link import fit_reply
from provider_application import Connection, ProviderApplication, ProviderOutcomeUnknown
from provider_bridge_catalog import PROVIDERS

# Closed lists for the failure detail sent to the launcher log; never provider text or stderr.
ACP_STEPS = ("initialize", "session_load", "session_new", "prompt")
ACP_CODES = ("provider_failed", "provider_invalid_output", "provider_timeout", "provider_output_too_large")


MAX_FRAME = 1 << 20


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
    provider = setup.get("provider", "grok")
    if provider not in ("grok", "codex") or set(setup) - {"context", "account", "owner_state", "provider"}:
        raise ValueError("provider_input")
    if ctx["mode"] != "subscription":
        print("provider_api_via_k9", file=sys.stderr)
        return 75
    connection = Connection(ctx["connection"], provider, ctx["mode"], setup["account"], "manager")
    owner_state = Path(setup["owner_state"])
    state = owner_state.stat()
    if state.st_uid != os.geteuid() or state.st_mode & 0o022:
        raise ValueError("provider_profile_unavailable")
    app = ProviderApplication(PROVIDERS[provider], connection, owner_state)
    if app.provider.available is not None and not app.provider.available():
        raise ValueError("provider_unavailable")
    with app.locked_profile():
        pass  # Verify the profile before the launcher can acknowledge an owner message.
    if not app.signed_in():
        # Without a sign-in an acknowledged message could never be answered and is never retried.
        # The launcher maps this exact line to signed_out, backs off and leaves the message unread.
        print("provider_start_signed_out", file=sys.stderr)
        return 75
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
            step, inner = getattr(problem, "acp_step", None), str(problem)
            detail = {"detail": "acp_%s:%s" % (step, inner)} if step in ACP_STEPS and inner in ACP_CODES else {}
            send(sink, dict(type="result", is_error=True, code=code, **detail))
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
