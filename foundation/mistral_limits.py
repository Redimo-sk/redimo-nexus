# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Provider side of Nexus limits v1. No credential lookup, network, cache or UI."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import re
from uuid import UUID

METHODS = {
    "mistral_account": ("vibe-code", "subscription", "Vibe Code"),
    "mistral_api": ("vibe-code", "api", "Vibe Code"),
    "mistral_agents_api": ("agents-cli", "api", "Mistral Agents CLI"),
    "mistral_vault_api": ("chat-api", "api", "Mistral Chat API"),
}
# Receipts and memberships come only from the authorized instance runtime.
# Use locally allocated opaque references, never labels, URLs or provider identifiers.
def uid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except ValueError:
        return False


@dataclass(frozen=True)
class Binding:
    connection: str
    generation: int
    method: str
    def __post_init__(self):
        if not uid(self.connection) or type(self.generation) is not int or self.generation < 1 or self.method not in METHODS:
            raise ValueError("invalid_mistral_binding")

    def member(self):
        service, mode, _ = METHODS[self.method]
        return dict(provider_id="mistral", connection_id=self.connection, service_id=service, access_mode=mode)


@dataclass(frozen=True)
class SharedPool:
    # Complete, authorized service bindings for this specific org AND allowance.
    pool: str
    evidence: str
    members: tuple


@dataclass(frozen=True)
class Capture:
    binding: Binding
    pool: str
    source: str
    measured_at: datetime
    valid_until: datetime
    payload: dict


def _utc(d):
    if not isinstance(d, datetime) or d.utcoffset() is None:
        raise ValueError("timestamp_without_timezone")
    return d.astimezone(timezone.utc)


def _stamp(d):
    return _utc(d).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _reset(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)", value):
        raise ValueError("invalid_reset")
    return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _finite(value):
    if type(value) not in (int, float, str) or (type(value) is str and not re.fullmatch(r"\d{1,20}(?:\.\d{1,15})?", value)):
        raise ValueError("invalid_number")
    value = Decimal(str(value))
    if not value.is_finite():
        raise ValueError("invalid_number")
    return value


def project(active, *, connected, capture=None, pool=None, now):
    """Call after re-reading the authorized generation and pool. One input, one row.
    For Vibe's account/read pass result.model_dump(mode='json', by_alias=False).
    For billing/budget use the decoded response of the same authorized request.
    Never pass an unbound profile, a previous login or caller-supplied pool evidence.
    """
    base = active.member()
    base.update(connection_label="Pripojenie Mistral", service_label=METHODS[active.method][2])

    def state(status, reason):
        return {**base, "windows": [dict(window_id="service", label="Kvóta služby", status=status, reason=reason)]}

    if connected is not True:
        return state("unavailable", "not_connected")
    if capture is None:
        return state("unavailable", "source_unavailable")
    if not isinstance(capture, Capture) or capture.binding != active:
        return state("unknown", "ambiguous_profile")
    vibe = active.method in ("mistral_account", "mistral_api")
    try:
        payload = capture.payload
        if capture.source == "vibe_account_read" and vibe:
            acc = payload["account"]
            if acc.get("status") != "ready":
                return state("unavailable", "source_unavailable")
            detail = acc.get("budget")
        elif capture.source == "billing_budget":
            detail = payload.get("vibe_budget" if vibe else "api_budget")
            if detail is not None and _finite(detail["initial_budget"]) <= 0:
                return state("unknown", "not_reported")
        else:
            return state("unknown", "not_reported")
        if detail is None:
            return state("unknown", "not_reported")
        used = _finite(detail["usage_percentage"])
        if not 0 <= used <= 100:
            return state("unknown", "not_reported")
        reset = _reset(detail.get("reset_at"))
        current, measured, until = map(_utc, (now, capture.measured_at, capture.valid_until))
        if measured > current or until <= measured:
            return state("unknown", "not_reported")
        if current >= until or (reset is not None and current >= reset):
            return state("stale", "expired")
        if (not isinstance(pool, SharedPool) or not uid(pool.pool) or pool.pool != capture.pool or not uid(pool.evidence)
                or not isinstance(pool.members, tuple) or len(pool.members) < 2 or active not in pool.members
                or any(not isinstance(m, Binding) or (m.method in ("mistral_account","mistral_api")) != vibe for m in pool.members)):
            return state("unknown", "ambiguous_profile")
        members = [m.member() for m in pool.members]
        if len({tuple(m.values()) for m in members}) != len(members):
            return state("unknown", "ambiguous_profile")
        window = dict(window_id="monthly-allowance", label="Mesačná spotreba organizácie",
                      status="measured", quantity="used", unit="percent", value=float(used),
                      measured_at=_stamp(measured), valid_until=_stamp(until),
                      scope=dict(kind="shared", pool_id=pool.pool, evidence_ref=pool.evidence, members=members))
        if reset is not None:
            window["resets_at"] = _stamp(reset)
        return {**base, "windows": [window]}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return state("unknown", "not_reported")


def collect(connection_ids, *, authorized, read_existing=None, clock):
    """Produce a v1 snapshot. All callbacks belong to one local user's view.

    authorized(id) returns (Binding, connected, verified SharedPool or None),
    or None for a hidden/removed row. read_existing(binding) may consume a
    receipt only from the same authorized session. Absence of that hook is
    normal on legacy CLI/K9. No login, inference, fallback or disk cache.
    """
    rows = []
    seen = set()
    for connection in connection_ids:
        if not uid(connection) or connection in seen:
            raise ValueError("invalid_mistral_connection_list")
        seen.add(connection)
        first = authorized(connection)
        if first is None:
            continue
        binding, connected, _ = first
        if binding.connection != connection:
            raise ValueError("invalid_mistral_view")
        capture = None
        if connected is True and read_existing is not None:
            try:
                capture = read_existing(binding)
            except (OSError, PermissionError, TimeoutError, ValueError):
                pass
        current = authorized(connection)
        if current is None:
            continue
        active, enabled, pool = current
        if active.connection != connection:
            raise ValueError("invalid_mistral_view")
        if active != binding or not connected:
            capture = None
        if pool is not None:
            # Do not expose another binding's presence without current view permission.
            if (not isinstance(pool, SharedPool) or not isinstance(pool.members, tuple)
                    or any(not isinstance(member, Binding) or
                           authorized(member.connection) != (member, True, pool) for member in pool.members)):
                pool = None
        rows.append(project(active, connected=enabled, capture=capture, pool=pool, now=clock()))
    return {"version": 1, "services": rows}
