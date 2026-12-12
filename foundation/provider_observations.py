# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Minimized non-inference observations. Persist only against the captured seat generation."""
from uuid import UUID
import subprocess
import time

import codex_adapter
import grok_account
import grok_holder_login
import meta_sessions
from l0_catalog import access_catalogue


def _binding(provider_key, mode, seat_id, generation):
    if seat_id is None and generation is None:
        return None
    if type(seat_id) is not int or not 1 <= seat_id < 2**64:
        raise ValueError("Invalid local seat ID")
    if type(generation) is int:
        valid = 1 <= generation < 2**64
    else:
        try:
            valid = isinstance(generation, str) and str(UUID(generation)) == generation
        except ValueError:
            valid = False
    if not valid or provider_key not in access_catalogue() or mode not in ("api", "subscription"):
        raise ValueError("Invalid local connection binding")
    return {"seat_id": seat_id, "connection_generation": generation,
            "provider_key": provider_key, "mode": mode}


def collect(provider_key, mode, *, seat_id=None, connection_generation=None):
    """Read the current session. A result without a DB binding is diagnostic only.

    The caller snapshots the active binding before collecting, compares all four
    fields during the DB write and invalidates the generation before any account
    transition (including restart). Unreported windows are unknown for this read.
    An observed allowance or percentage does not declare a model turn available.
    """
    result = {"binding": _binding(provider_key, mode, seat_id, connection_generation),
              "source": "external_monitor_required", "status": "unsupported",
              "observed_at": None, "windows": []}
    if mode != "subscription" or provider_key not in ("codex", "meta", "grok"):
        return result
    result.update(source={"codex":"codex_rate_limits","meta":"meta_allowance","grok":"grok_acp_billing"}[provider_key],
                  status="unavailable")
    try:
        if provider_key == "codex":
            if result["binding"] is not None:
                # Only the holder bridge resolves this generation to its selected
                # profile. A console measurement has no identity for this binding.
                sample = grok_holder_login.holder_quota("codex", connection_generation)
                if sample and sample[0]:
                    windows, observed_at = sample
                    result.update(status="observed", observed_at=observed_at, windows=windows)
            else:
                windows = codex_adapter.read_subscription_windows()
                if windows:
                    result.update(status="observed", observed_at=int(time.time()), windows=windows)
        elif provider_key == "grok":
            sample = grok_account.read_subscription_sample(connection_generation) or grok_holder_login.holder_quota("grok", connection_generation)
            if sample:
                window, ms, end_ms = sample
                result.update(observed_at_ms=ms, grok_reset_ms=end_ms)
                if window is not None:
                    result.update(status="observed", observed_at=ms // 1000, windows=[window])
        else:
            if connection_generation is None:
                return result
            observed = meta_sessions.sessions.get(connection_generation, meta_sessions.DEVICE).read_subscription_allowance()
            if observed is not None:
                result.update(status="observed", observed_at=observed["observed_at_ms"] // 1000,
                              observed_at_ms=observed["observed_at_ms"], windows=observed["windows"])
    except (OSError, EOFError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    return result
