# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Mistral limits v1/v2/v3. Only a supplied, already bound client may perform a read."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import re
from uuid import UUID, uuid5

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
    # Provider-attested type for this exact connection/generation. Do not infer it
    # from the method, CLI, user, key name, suffix or account's subscription.
    key_type: str | None = None

    @property
    def allowance(self):
        return {"Studio": "api_budget", "Vibe": "vibe_budget"}.get(self.key_type)
    def __post_init__(self):
        if self.key_type is not None and type(self.key_type) is not str:
            raise ValueError("invalid_mistral_key_type")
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
    evidence_ref: str | None = None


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


def _finite(value, *, version=1):
    pattern = (r"\d{1,20}(?:\.\d{1,15})?" if version == 1 else
               r"\d{1,32}(?:\.\d{1,32})?(?:[eE][+-]?\d{1,3})?")
    if type(value) not in (int, float, str) or (type(value) is str and not re.fullmatch(pattern, value)):
        raise ValueError("invalid_number")
    value = Decimal(str(value))
    if not value.is_finite():
        raise ValueError("invalid_number")
    return value


def _scope(active, capture, pool, *, version=1):
    if (active.allowance is None or not isinstance(pool, SharedPool) or not uid(pool.pool) or pool.pool != capture.pool or not uid(pool.evidence)
            or not isinstance(pool.members, tuple) or len(pool.members) < (1 if version == 3 else 2) or active not in pool.members
            or any(not isinstance(m, Binding) or m.allowance != active.allowance
                   for m in pool.members)):
        return None
    members = [m.member() for m in pool.members]
    if len({tuple(m.values()) for m in members}) != len(members):
        return None
    return dict(kind="organization" if version == 3 else "shared", pool_id=str(uuid5(UUID(pool.pool), active.allowance)), evidence_ref=pool.evidence, members=members)


def project(active, *, connected, capture=None, pool=None, now, version=1):
    """Call after re-reading the authorized generation and pool. One input, one row.
    For Vibe's account/read pass result.model_dump(mode='json', by_alias=False).
    For billing/budget use the decoded response of the same authorized request.
    Never pass an unbound profile, a previous login or caller-supplied pool evidence.
    """
    base = active.member()
    service_label = METHODS[active.method][2]
    if active.allowance is not None:
        service_label += " · " + active.key_type
    base.update(connection_label="Pripojenie Mistral", service_label=service_label)

    def state(status, reason):
        return {**base, "windows": [dict(window_id="service", label="Kvóta služby", status=status, reason=reason)]}

    if connected is not True:
        return state("unavailable", "not_connected")
    if active.allowance is None:
        return state("unknown", "ambiguous_profile")
    if capture is None:
        return state("unavailable", "source_unavailable")
    if not isinstance(capture, Capture) or capture.binding != active:
        return state("unknown", "ambiguous_profile")
    vibe = active.allowance == "vibe_budget"
    try:
        payload = capture.payload
        if capture.source == "vibe_account_read" and vibe:
            acc = payload["account"]
            if acc.get("status") != "ready":
                return state("unavailable", "source_unavailable")
            detail = acc.get("budget")
        elif capture.source == "billing_budget":
            detail = payload.get("vibe_budget" if vibe else "api_budget")
            if detail is not None and _finite(detail["initial_budget"], version=version) <= 0:
                return state("unknown", "not_reported")
        else:
            return state("unknown", "not_reported")
        if detail is None:
            return state("unknown", "not_reported")
        used = _finite(detail["usage_percentage"], version=version)
        # The billing endpoint documents 0..100. The official Vibe account
        # view preserves overage and its ACP command can display it.
        maximum = 9007199254740991 if version == 3 and capture.source == "vibe_account_read" else 100
        if not 0 <= used <= maximum or (version != 1 and Decimal(str(float(used))) != used):
            return state("unknown", "not_reported")
        reset = _reset(detail.get("reset_at"))
        current, measured, until = map(_utc, (now, capture.measured_at, capture.valid_until))
        if measured > current or until <= measured:
            return state("unknown", "not_reported")
        if current >= until or (reset is not None and current >= reset):
            return state("stale", "expired")
        scope = _scope(active, capture, pool, version=version)
        if scope is None:
            return state("unknown", "ambiguous_profile")
        window = dict(window_id="monthly-allowance", label="Mesačná spotreba Vibe" if vibe else "Mesačná spotreba API",
                      status="measured", quantity="used", unit="percent", value=float(used),
                      measured_at=_stamp(measured), valid_until=_stamp(until),
                      scope=scope)
        if reset is not None:
            window["resets_at"] = _stamp(reset)
        return {**base, "windows": [window]}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return state("unknown", "not_reported")


def collect(connection_ids, *, authorized, read_existing=None, clock, version=1):
    """Produce a v1 (default), v2 or v3 snapshot. All callbacks belong to one local user's view.

    authorized(id) returns (Binding, connected, verified SharedPool or None),
    or None for a hidden/removed row. read_existing(binding) may consume a
    receipt only from the same authorized session. Absence of that hook is
    normal on legacy CLI/K9. No login, inference, fallback or disk cache.
    """
    if type(version) is not int or version not in (1, 2, 3):
        raise ValueError("unsupported_mistral_limits_version")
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
        if connected is True and binding.allowance is not None and read_existing is not None:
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
        fn = project if version == 1 else project_v2
        rows.append(fn(active, connected=enabled, capture=capture, pool=pool, now=clock(), version=version))
    return {"version": version, "services": rows}


_PLANS = {"FREE": "Free", "INDIVIDUAL": "Pro", "PRO": "Pro", "EDU": "Student",
          "STUDENT": "Student", "TEAM": "Team", "ENTERPRISE": "Enterprise"}


def _plan(name):
    return _PLANS.get(name.upper()) if isinstance(name, str) else None


def _fact(name, label, value, unit=None):
    fact = {"id": name, "label": label, "value": value}
    if unit:
        fact["unit"] = unit
    return fact


def project_v2(active, *, connected, capture=None, pool=None, now, version=2):
    """Project one bound Vibe read or a batch of authorized billing receipts.

    The instance supplies the same opaque evidence reference for one batch.
    Provider flags are never inferred from an SDK default, HTTP status or plan.
    """
    samples = capture if isinstance(capture, tuple) else (capture,)
    state = "connected" if connected is True else "disconnected" if connected is False else "unknown"
    def empty(reason="source_unavailable", status="unavailable"):
        row = project(active, connected=False, now=now)
        row.update(connection_state=state)
        row["windows"][0].update(status=status, reason=reason)
        return row
    if state != "connected":
        return empty("not_connected" if state == "disconnected" else "ambiguous_profile")
    if active.allowance is None:
        return empty("ambiguous_profile", "unknown")
    if not samples or samples == (None,):
        return empty()
    if any(not isinstance(c, Capture) or c.binding != active or not uid(c.evidence_ref) for c in samples):
        return empty("ambiguous_profile", "unknown")
    if (len({c.evidence_ref for c in samples}) != 1 or len({c.source for c in samples}) != len(samples)
            or not ({c.source for c in samples} <= {"billing_budget", "billing_subscription"}
                    or len(samples) == 1 and samples[0].source == "vibe_account_read")):
        return empty("ambiguous_profile", "unknown")
    current = _utc(now)
    vibe = active.allowance == "vibe_budget"
    facts, payg, plans, timestamps, deadlines = [], set(), set(), [], []
    billing_status = None
    row = empty("not_reported", "unknown")
    for c in samples:
        try:
            stamp, until = _utc(c.measured_at), _utc(c.valid_until)
            if not stamp <= current < until or not isinstance(c.payload, dict):
                if (c.source != "billing_subscription" or len(samples) == 1) and stamp < until <= current:
                    row = empty("expired", "stale")
                continue
            data = c.payload
            if c.source == "billing_subscription":
                name = _plan(data.get("plan_name"))
                flag = data.get("vibe_payg_enabled" if vibe else "payg_enabled")
                enterprise = data.get("enterprise")
                # Only the bound raw subscription receipt asserts an organization's
                # active licence. ACP display labels, spending and resets cannot.
                # PAYG and an Enterprise contract can coexist with a Free label.
                raw_plan = data.get("plan_name")
                if raw_plan in ("INDIVIDUAL", "EDU", "TEAM"):
                    billing_status = "active"
                elif raw_plan == "FREE" and enterprise is False and flag is False:
                    billing_status = "none"
                if name or type(flag) is bool or type(enterprise) is bool:
                    timestamps.append(stamp)
                    deadlines.append(until)
                    if type(enterprise) is bool:
                        facts.append(_fact("organization-enterprise", "Podniková úroveň organizácie", enterprise))
                    if name:
                        plans.add(name)
                    if type(flag) is bool:
                        payg.add(flag)
                continue
            if c.source == "vibe_account_read":
                account = data.get("account")
                if not vibe or not isinstance(account, dict) or account.get("status") != "ready":
                    continue
                p = account.get("plan")
                if isinstance(p, dict) and p.get("kind") == "chat":
                    name = _plan(p.get("title")) or _plan(p.get("name"))
                    if name:
                        plans.add(name)
                        timestamps.append(stamp)
                        deadlines.append(until)
                detail = account.get("budget")
            else:
                detail = data.get("vibe_budget" if vibe else "api_budget")
            row = project(active, connected=True, capture=c, pool=pool, now=now, version=version)
            row["connection_state"] = state
            scope = _scope(active, c, pool, version=version)
            if not isinstance(detail, dict):
                continue
            reset = _reset(detail.get("reset_at"))
            if reset is not None and current >= reset:
                continue
            horizon = min(until, reset) if reset else until
            flag = detail.get("payg_enabled")
            # Vibe 3.2.0 converts unknown to False in _budget_view. Only True survives unambiguously.
            if vibe and type(flag) is bool and (c.source == "billing_budget" or flag):
                payg.add(flag)
                timestamps.append(stamp)
                deadlines.append(horizon)
            # The explicit billing setting describes this bound organization's
            # configuration. Shared usage, reset dates and amounts require separate
            # evidence of the allowance and its visible members.
            if not scope:
                continue
            if reset and row["windows"][0]["status"] != "measured":
                row["windows"] = [dict(window_id="monthly-allowance", label="Obnova mesačného balíka Vibe" if vibe else "Obnova mesačného balíka API",
                    status="reset_only", scope=scope, measured_at=_stamp(stamp), valid_until=_stamp(until),
                    resets_at=_stamp(reset))]
            currency = detail.get("currency")
            if c.source == "billing_budget" and isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency):
                amount = _finite(detail.get("initial_budget"), version=version)
                if 0 <= amount <= 9007199254740991 and Decimal(str(float(amount))) == amount:
                    label = "Mesačný rozpočet Vibe" if vibe else "Mesačný rozpočet API"
                    if version == 3:
                        limit = dict(window_id="organization-initial-budget", label=label, status="capacity",
                                     scope=scope, measured_at=_stamp(stamp), valid_until=_stamp(horizon),
                                     value=float(amount), unit=currency)
                        if reset:
                            limit["resets_at"] = _stamp(reset)
                        row["windows"].append(limit)
                    else:
                        facts.append(_fact("organization-initial-budget", label, float(amount), currency))
                        timestamps.append(stamp)
                        deadlines.append(horizon)
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    if len(payg) == 1:
        label = "Platenie Vibe po vyčerpaní balíka" if vibe else "Platenie API podľa spotreby"
        facts.append(_fact("organization-payg", label, next(iter(payg))))
    if billing_status == "active" or (billing_status == "none" and True not in payg):
        facts.append(_fact("nexus.billing.status", "Predplatné organizácie Mistral", billing_status))
    if plans or facts:
        context = dict(connection_id=active.connection, evidence_ref=samples[0].evidence_ref,
                       measured_at=_stamp(min(timestamps)), valid_until=_stamp(min(deadlines)))
        if len(plans) == 1:
            context["plan"] = {"name": next(iter(plans))}
        if facts:
            context["facts"] = facts
        row["context"] = context
    return row


async def read_billing(binding, *, client, client_binding, permitted, pool_id, evidence_ref, clock, valid_until):
    """Read on the existing, immutable per-connection platform client. No login.

    client_binding() rechecks this exact client's owner and active generation.
    permitted contains only paths allowed for this user view. The optional
    billing permission is separate from inference and an inference call is never made.
    Return minimized receipts for collect(..., version=2), not raw API responses.
    """
    paths = (("billing/subscription", "billing_subscription"), ("billing/budget", "billing_budget"))
    permitted = frozenset(permitted)
    if not uid(evidence_ref) or not permitted <= {path for path, _ in paths}:
        raise ValueError("invalid_mistral_read_scope")
    if binding.allowance is None:
        return ()
    results = []
    for path, source in paths:
        if path not in permitted:
            continue
        if client_binding() != binding:
            return ()
        try:
            try:
                response = await client.get(path, follow_redirects=False)
            except Exception:
                # Optional transport (including httpx2.RequestError), no error bodies or alternate identity.
                continue
            if client_binding() != binding or response.status_code == 401:
                return ()
            if response.status_code != 200:
                continue
            # Retain the wire precision for decimal money. Projection omits
            # amounts that the common JSON number cannot carry losslessly.
            data = response.json(parse_float=str)
            if not isinstance(data, dict):
                continue
            if source == "billing_subscription":
                data = {k: data[k] for k in ("plan_name", "enterprise", "vibe_payg_enabled" if binding.allowance == "vibe_budget" else "payg_enabled") if k in data}
            else:
                key = "vibe_budget" if binding.allowance == "vibe_budget" else "api_budget"
                detail = data.get(key)
                data = {key: {k: detail[k] for k in ("initial_budget", "currency", "usage_percentage", "reset_at",
                                                      "payg_enabled") if k in detail}} if isinstance(detail, dict) else {}
            results.append(Capture(binding, pool_id, source, clock(), valid_until, data, evidence_ref))
        except (OSError, ValueError, TimeoutError):
            continue
    return tuple(results) if client_binding() == binding else ()


async def read_vibe(binding, *, account_resource, client_binding, pool_id, evidence_ref, clock, valid_until):
    """Use the same account.read() as Vibe ACP /usage, only in its bound process."""
    if (binding.allowance != "vibe_budget" or binding.method not in ("mistral_account", "mistral_api") or not uid(evidence_ref)
            or client_binding() != binding):
        return ()
    try:
        account = await account_resource.read()
    except Exception:
        return ()
    if client_binding() != binding:
        return ()
    data = {"status": account.status}
    if account.plan is not None:
        data["plan"] = {"kind": account.plan.kind, "name": account.plan.name, "title": account.plan.title}
    if account.budget is not None:
        data["budget"] = {"usage_percentage": account.budget.usage_percentage,
                          "reset_at": account.budget.reset_at}
        if account.budget.payg_enabled is True:
            data["budget"]["payg_enabled"] = True
    return (Capture(binding, pool_id, "vibe_account_read", clock(), valid_until, {"account": data}, evidence_ref),)
