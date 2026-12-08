# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Translate only the documented quota member from a private, already authorized agy status line.
No status-line installation, file scraping, user information, credential access, or I/O here.
The instance reader must minimize locally and provide binding and observed time from the actual
fresh quota observation. Repainting an old status line does not refresh its observed time.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
import re
from uuid import UUID

from antigravity_personal import Binding, PERSONAL, PROVIDER, _snapshot

STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,3})?(?:Z|[+-][0-9]{2}:[0-9]{2})")
# Published IDs must be known model-group/window identifiers, never arbitrary user text.
# Only gemini-weekly is attested by Google's published JSON example for this mapping.
BUCKETS = {"gemini-weekly": "Gemini · týždenný limit"}
MAX_SAFE = 9007199254740991

@dataclass(frozen=True)
class QuotaRead:
    binding: Binding
    evidence_ref: str         # instance-local opaque receipt UUID
    measured_at: str         # source observation, not UI polling time
    valid_until: str         # expiry of that evidence, assigned once by the producer
    quota: dict              # just the quota member, not the status-line payload

def instant(value):
    if not isinstance(value, str) or not STAMP.fullmatch(value):
        raise ValueError("invalid_time")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)

def stamp(t):
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")

def receipt_ref(value):
    try:
        return isinstance(value,str) and str(UUID(value))==value and UUID(value).int!=0
    except ValueError:
        return False

def number(n):
    return type(n) in (float,int) and 0 <= n <= MAX_SAFE and math.isfinite(n)

def window(bucket, item, read, start, end, now):
    base={"window_id":bucket,"label":BUCKETS[bucket]}
    uncertain={**base,"status":"unknown","reason":"not_reported"}
    if type(item) is not dict or item.get("disabled",False) is not False:
        return uncertain
    frac="remaining_fraction" in item
    if frac == ("remaining_amount" in item):
        return uncertain
    n=item.get("remaining_fraction") if frac else item.get("remaining_amount")
    if not number(n) or (frac and n>1) or (not frac and int(n)!=n):
        return uncertain
    reset=None
    try:
        if "reset_time" in item:
            reset=instant(item["reset_time"])
        elif "reset_in_seconds" in item:
            seconds=item["reset_in_seconds"]
            if type(seconds) is not int or seconds<0 or seconds>MAX_SAFE:
                return uncertain
            reset=start+timedelta(seconds=seconds)
    except (ValueError,TypeError,OverflowError):
        return uncertain
    if reset is not None and reset<=now:
        return {**base,"status":"stale","reason":"expired"}
    result={**base,"status":"measured","quantity":"remaining",
            "scope":{"kind":"connection","connection_id":read.binding.connection,
                     "evidence_ref":read.evidence_ref},"unit":"percent" if frac else "count",
            "value":float(Decimal(str(n))*100) if frac else int(n),
            "measured_at":stamp(start),"valid_until":stamp(min(end,reset) if reset else end)}
    if reset is not None:
        result["resets_at"]=stamp(reset)
    return result

def project(host,binding,read,*,now=None):
    """Project one minimised source receipt. Host checks current ownership again at atomic write."""
    def visible():return host.personal_state(binding,PROVIDER,PERSONAL)
    current=visible()
    if current=="not_visible":return {"version":1,"services":[]}
    if current=="disconnected":return _snapshot(binding,"unavailable","not_connected")
    if current!="active" or type(read) is not QuotaRead or read.binding!=binding or not receipt_ref(read.evidence_ref):
        return _snapshot(binding,"unknown","ambiguous_profile")
    if type(read.quota) is not dict or len(read.quota)>128:
        return _snapshot(binding,"unknown","not_reported")
    try:
        start,end=instant(read.measured_at),instant(read.valid_until)
        now=now if now is not None else datetime.now(timezone.utc)
        if now.tzinfo is None or start>now or end<=start:raise ValueError("invalid_interval")
        if end<=now:return _snapshot(binding,"stale","expired")
    except (TypeError,ValueError,OverflowError):
        return _snapshot(binding,"unknown","not_reported")
    result=_snapshot(binding,"unknown","not_reported")
    rows=[window(k,read.quota[k],read,start,end,now) for k in BUCKETS if k in read.quota]
    if rows:
        if set(read.quota)-BUCKETS.keys():rows.append(result["services"][0]["windows"][0])
        result["services"][0]["windows"]=rows
    if visible()!="active":return {"version":1,"services":[]}
    return result
