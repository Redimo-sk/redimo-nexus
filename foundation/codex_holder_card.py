# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Project an authorized Codex holder window sample into the private v3 card."""

from datetime import datetime, timezone
from uuid import UUID, uuid5


_MAX_EPOCH = 253402300800
_MAX_GENERATION = 2**53 - 1
_TITLES = {"primary": "Hlavné okno", "secondary": "Vedľajšie okno"}
_FIELDS = {"window_key", "used_percent", "window_minutes", "resets_at"}


def _utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def services(connection_id, generation, sample, now_ms, fresh_seconds):
    """Return v3 services for the caller's still-authorized chatgpt_device selection.

    The caller obtains sample from holder_quota("codex", connection_id) and
    verifies that the owner, connection and generation are current before and
    after the read. The legacy sample contains windows and an observation time.
    """
    if type(connection_id) is not str or len(connection_id) != 36:
        return []
    try:
        cid = UUID(connection_id)
    except ValueError:
        return []
    if (str(cid) != connection_id or not cid.int
            or type(generation) is not int or not 1 <= generation <= _MAX_GENERATION
            or type(now_ms) is not int or not 0 < now_ms < _MAX_EPOCH * 1000
            or type(fresh_seconds) is not int or not 1 <= fresh_seconds <= 120
            or type(sample) is not tuple or len(sample) != 2):
        return []
    windows, observed = sample
    if (type(windows) is not list or not 1 <= len(windows) <= len(_TITLES)
            or type(observed) is not int or not 0 < observed < _MAX_EPOCH - fresh_seconds):
        return []
    deadline = observed + fresh_seconds
    if not observed * 1000 <= now_ms < deadline * 1000:
        return []

    evidence_ref = "codex-holder-" + uuid5(cid, f"{generation}:{observed}").hex
    measured_at = _utc(observed)
    seen, result = set(), []
    for window in windows:
        if type(window) is not dict or set(window) != _FIELDS:
            return []
        key, used = window["window_key"], window["used_percent"]
        minutes, reset = window["window_minutes"], window["resets_at"]
        if (type(key) is not str or key not in _TITLES or key in seen
                or type(used) is not int or not 0 <= used <= 100
                or (minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 2147483647))
                or (reset is not None and (type(reset) is not int or not 0 < reset < _MAX_EPOCH))):
            return []
        seen.add(key)
        end = deadline if reset is None else min(deadline, reset)
        if end * 1000 <= now_ms:
            continue
        # V3 has no dedicated duration field. Keep the provider's exact minutes
        # in the visible label, including monthly or other nonstandard windows.
        label = _TITLES[key]
        if minutes is not None:
            label += f" · {minutes} min"
        row = {
            "window_id": "codex:" + key, "label": label,
            "status": "measured", "unit": "percent", "quantity": "used", "value": used,
            "scope": {"kind": "connection", "connection_id": connection_id, "evidence_ref": evidence_ref},
            "measured_at": measured_at, "valid_until": _utc(end),
        }
        if reset is not None:
            row["resets_at"] = _utc(reset)
        result.append(row)
    if not result:
        return []
    return [{
        "provider_id": "codex", "connection_id": connection_id, "generation": generation,
        "service_id": "codex", "access_mode": "subscription", "connection_state": "connected",
        "connection_label": "Codex", "service_label": "OpenAI Codex", "windows": result,
    }]
