# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read included subscription usage from the pinned Grok Build ACP extension."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
import json
import os
import select
import signal
import subprocess
import time

import grok_native as grok


def _request(process, buffer, number, method, params, deadline):
    frame = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
    process.stdin.write(json.dumps(frame).encode() + b"\n")
    process.stdin.flush()
    for _ in range(32):
        while b"\n" not in buffer:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([process.stdout], [], [], left)[0]:
                raise TimeoutError
            chunk = os.read(process.stdout.fileno(), 8192)
            if not chunk:
                raise EOFError
            buffer.extend(chunk)
            if len(buffer) > 131072:
                raise ValueError("oversized_grok_billing_response")
        end = buffer.index(b"\n")
        frame = json.loads(buffer[:end])
        del buffer[:end+1]
        if not isinstance(frame, dict) or frame.get("jsonrpc") != "2.0":
            raise ValueError("invalid_grok_billing_response")
        if "id" not in frame and isinstance(frame.get("method"), str):
            continue
        if (type(frame.get("id")) is not int or frame["id"] != number or "error" in frame
                or "method" in frame or not isinstance(frame.get("result"), dict)):
            raise ValueError("invalid_grok_billing_response")
        return frame["result"]
    raise ValueError("too_many_grok_notifications")


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("invalid_grok_period")
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("invalid_grok_period")
    return instant.timestamp()


def included_window(result, now):
    config = result.get("config")
    if not isinstance(config, dict):
        return None
    period = config.get("currentPeriod")
    if period is None:
        period = {"start": config.get("billingPeriodStart"), "end": config.get("billingPeriodEnd")}
    if not isinstance(period, dict):
        return None
    start, end = _timestamp(period.get("start")), _timestamp(period.get("end"))
    if not start <= now < end or end - start > 32 * 86400:
        return None
    used = config.get("creditUsagePercent")
    limit = config.get("monthlyLimit")
    consumed = config.get("used")
    if used is not None:
        if type(used) not in (int, float) or not 0 <= used <= 100:
            return None
        percent = Decimal(str(used))
    else:
        if not isinstance(limit, dict) or not isinstance(consumed, dict):
            return None
        total, spent = limit.get("val"), consumed.get("val")
        if type(total) is not int or type(spent) is not int or total <= 0 or spent < 0:
            return None
        percent = min(Decimal(100), Decimal(100) * spent / total)
    # A contradictory exhausted legacy allowance cannot authorize a positive one.
    if percent < 100 and isinstance(limit, dict):
        total = limit.get("val")
        if type(total) is not int or total <= 0:
            return None
        if isinstance(consumed, dict) and (type(consumed.get("val")) is not int
                                         or not 0 <= consumed["val"] < total):
            return None
    used_pct = percent.quantize(Decimal("0.1"), rounding=ROUND_CEILING)
    if used_pct == 100 and percent < 100:
        # A sub-tenth-percent balance cannot be represented faithfully in the DB.
        return None
    return {"kind": "credits", "used_pct": float(used_pct), "resets_at": int(end), "source": "device_app"}


def billing_details(result, now):
    """Allowlisted context only. Never copy account IDs, history or arbitrary labels."""
    c = result.get("config")
    if not isinstance(c, dict):
        return {}
    out = {}
    p = c.get("currentPeriod")
    if p is None:
        p = {"start": c.get("billingPeriodStart"), "end": c.get("billingPeriodEnd")}
    if isinstance(p, dict):
        try:
            end = _timestamp(p.get("end"))
            start = _timestamp(p["start"]) if p.get("start") is not None else None
            if now < end <= now + 32 * 86400 and (start is None or start <= now and end-start <= 32*86400):
                epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
                for key in (("start", "end") if start is not None else ("end",)):
                    out[key + "_ms"] = (datetime.fromisoformat(p[key]) - epoch) // timedelta(milliseconds=1)
                cycle = p.get("type")
                if cycle in ("USAGE_PERIOD_TYPE_WEEKLY", "USAGE_PERIOD_TYPE_MONTHLY"):
                    out["cycle"] = cycle.rsplit("_", 1)[-1].lower()
        except (ValueError, OverflowError, OSError):
            pass
    for key in ("prepaidBalance", "onDemandCap", "onDemandUsed", "monthlyLimit", "used"):
        amount = c.get(key)
        val = amount.get("val") if isinstance(amount, dict) else None
        if type(val) is int and 0 <= val <= 9007199254740991:
            out[key] = val
    for key, value in (("unified", c.get("isUnifiedBillingUser")),
                       ("on_demand_enabled", result.get("on_demand_enabled"))):
        if type(value) is bool:
            out[key] = value
    tier = result.get("subscription_tier")
    if isinstance(tier, str) and tier in (
        "Free", "Plus", "Premium", "Super", "Ultra", "Teams", "Enterprise", "Hobby",
        "Start", "Pro", "Pro+", "Teams Standard", "Teams Premium", "SuperGrok", "SuperGrok Heavy"):
        out["plan"] = tier
    return out


def read(home, *, with_details=False):
    deadline = time.monotonic() + 20
    with subprocess.Popen([str(grok.BINARY), "agent", "--no-leader", "stdio"], cwd=home,
                          env=grok.environment(home), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077) as process:
        try:
            buffer = bytearray()
            hello = _request(process, buffer, 1, "initialize", {"protocolVersion": 1, "clientCapabilities": {},
                             "clientInfo": {"name": "redimo-nexus", "version": "1"}}, deadline)
            if type(hello.get("protocolVersion")) is not int or hello["protocolVersion"] != 1:
                return None
            result = _request(process, buffer, 2, "_x.ai/billing", {}, deadline)
            now = time.time()
            if not with_details:
                return included_window(result, now)
            try:
                window = included_window(result, now)
            except (ValueError, OverflowError, OSError):
                window = None
            return window, billing_details(result, now)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
