# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read-only, selected-profile ChatGPT quota observations. Never initiate login or a turn."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import re
import time
from uuid import UUID, uuid5
import codex_selected as c

_ID=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
def _int(value,lo,hi):
    return value if type(value) is int and lo<=value<=hi else None

def _buckets(data):
    buckets=data.get("rateLimitsByLimitId")
    if buckets is None:
        row=data.get("rateLimits")
        if not isinstance(row,dict):return
        key=row.get("limitId")
        if key is not None and not isinstance(key,str):return
        buckets={"default" if key is None else key:row}
    if not isinstance(buckets,dict) or len(buckets)>128:return
    for key,row in sorted(buckets.items(),key=lambda i:str(i[0])):
        if not isinstance(key,str) or not _ID.fullmatch(key) or not isinstance(row,dict):continue
        if row.get("limitId") not in (None,key):continue
        yield key,row


def _windows(data, extended=False, v3=False):
    out=[]
    for key,row in _buckets(data):
        # Explicit workspace pool membership is not supplied by this API. A
        # workspace-owner limit must not be copied as this connection's quota.
        if row.get("rateLimitReachedType") in ("workspace_owner_credits_depleted","workspace_owner_usage_limit_reached"):
            continue
        # Raw unknown labels and account/workspace details do not leave this adapter.
        bucket=key if key in ("codex","default") else "bucket-"+hashlib.sha256(key.encode()).hexdigest()[:24]
        for label in ("primary","secondary"):
            win=row.get(label)
            if not isinstance(win,dict):win={}
            pct=_int(win.get("usedPercent"),0,2147483647 if v3 else 100)
            if pct is None and not (extended and win.get("usedPercent") is None
                                    and _epoch(win.get("resetsAt")) is not None):
                out.append(dict(bucket=bucket,window=label,used_percent=None,window_minutes=None,reset_epoch_s=None))
                continue
            out.append(dict(bucket=bucket,window=label,used_percent=pct,
                            window_minutes=_int(win.get("windowDurationMins"),1,2147483647),
                            reset_epoch_s=_int(win.get("resetsAt"),1,253402300799)))
        individual=row.get("individualLimit")
        if extended and isinstance(individual,dict) and individual.get("limit")!="unlimited":
            pct=_int(individual.get("remainingPercent"),0,100)
            reset=_epoch(individual.get("resetsAt"))
            if pct is not None or (individual.get("remainingPercent") is None and reset is not None):
                out.append(dict(bucket=bucket,window="individual",remaining_percent=pct,window_minutes=None,reset_epoch_s=reset))
            if v3 and individual.get("unit","credits")=="credits" and reset is not None:
                used,cap=(_credits(individual.get(k)) for k in ("used","limit"))
                if used is not None or cap is not None:
                    out.append(dict(bucket=bucket,window="member-credits",used_credits=used,credit_limit=cap,
                                    window_minutes=None,reset_epoch_s=reset))
    return out if any(v.get("used_percent") is not None or v.get("remaining_percent") is not None or (extended and v["reset_epoch_s"] is not None) for v in out) else []

_PLANS=frozenset("""free go plus pro prolite promax team self_serve_business_prolite
self_serve_business_usage_based business ent26 enterprise_cbp_automation enterprise_cbp_usage_based
enterprise edu edu_plus edu_pro sci sci_plus""".split())
_REACHED=("rate_limit_reached","workspace_owner_credits_depleted","workspace_member_credits_depleted",
          "workspace_owner_usage_limit_reached","workspace_member_usage_limit_reached")

def _epoch(value):
    return _int(value,1,253402300799)

def _credits(value):
    # The pinned terminal labels these decimal strings as credits. Export only
    # finite nonnegative numbers which survive the JSON number round trip.
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,16})?",value):return None
    d=Decimal(value)
    if d>2**53-1:return None
    if d==d.to_integral_value():return int(d)
    f=float(d)
    return f if Decimal(str(f))==d else None

def _fact(key,label,value):
    return {"id":key,"label":label,"value":value,"secondary":True}

def _resets(summary,salt,stamp,v3=False):
    """Keep the upstream count even for capped detail lists. Never redeem a credit."""
    if not isinstance(summary,dict):return {},[],None
    count=_int(summary.get("availableCount"),0,2**53-1)
    if count is None:return {},[],None
    resets={"available":count}
    rows=summary.get("credits")
    if rows is None:return resets,[],None
    if not isinstance(rows,list):return resets,[],None
    facts=[] if v3 else [_fact("reset-details-returned","Počet vrátených položiek resetu",len(rows))]
    entries=[]
    seen=set()
    cutoff=None
    for row in rows:
        if not isinstance(row,dict):continue
        expiry=_epoch(row.get("expiresAt"))
        if expiry is not None:
            # Even a row omitted from the UI can invalidate the aggregate.
            if expiry<=stamp and row.get("status") not in ("redeemed","redeeming"):
                return {},[],None
            if expiry>stamp:cutoff=min(cutoff or expiry,expiry)
        if len(entries)>=64:continue
        raw_id=row.get("id")
        if not isinstance(raw_id,str) or not 1<=len(raw_id)<=256:continue
        key=hmac.digest(salt,b"reset-credit\0"+raw_id.encode(),"sha256").hex()[:32]
        if key in seen:continue
        seen.add(key)
        name="Reset · "+key[:8]
        entry={"id":"reset-"+key,"label":name}
        if expiry is not None:entry["expires_at"]=_time(expiry)
        prefix=entry["id"]+"-"
        if "expiresAt" in row and row["expiresAt"] is None:
            facts.append(_fact(prefix+"no-expiry",name+" bez expirácie",True))
        status=row.get("status")
        if status in ("available","redeeming","redeemed","unknown"):
            if v3:entry["state_label"]=status
            else:facts.append(_fact(prefix+"status",name+" · stav",status))
        reset_type=row.get("resetType")
        if reset_type in ("codexRateLimits","unknown"):
            if v3:entry["type_label"]=reset_type
            else:facts.append(_fact(prefix+"type",name+" · typ",reset_type))
        granted=_epoch(row.get("grantedAt"))
        if granted is not None:
            if v3:entry["granted_at"]=_time(granted)
            else:facts.append(_fact(prefix+"granted",name+" · pridelený",_time(granted)))
        entries.append(entry)
    if entries or (v3 and not rows):resets["entries"]=entries
    if v3 and len(rows)!=len(entries):facts.append(_fact("reset-details-returned","Počet vrátených položiek resetu",len(rows)))
    return resets,facts,cutoff

def _context(data,salt,stamp,account_plans,v3=False):
    context={}
    facts=[]
    # Only the canonical Codex bucket can supply context for this service.
    row=next((v for k,v in _buckets(data) if k in ("codex","default")
              and (k=="codex" or data.get("rateLimitsByLimitId") is None)),{})
    # A before/after plan change makes this snapshot ambiguous for plan only.
    inputs=(*account_plans,row.get("planType"))
    plans=[p for p in inputs if isinstance(p,str) and p in _PLANS]
    if len(account_plans)==2 and account_plans[0]!=account_plans[1]:plans=[]
    if plans and len(set(plans))==1:context["plan"]={"name":plans[0]}
    ordinary=data.get("ordinaryUsageAllowed")
    if type(ordinary) is bool:
        facts.append(_fact("ordinary-usage-allowed","Bežné čerpanie povolené",ordinary))
        if not ordinary:context["state"]="limited"
    reached=row.get("rateLimitReachedType")
    if reached in _REACHED:
        context["state"]="limited"
        facts.append(_fact("limit-reached-type","Dôvod obmedzenia Codexu",reached))
    spend=row.get("spendControlReached")
    if type(spend) is bool:
        facts.append(_fact("spend-control-reached","Dosiahnutý výdavkový limit",spend))
        if spend:context["state"]="limited"
    # Workspace-level flags are labelled as such; they do not prove a shared pool.
    credits=row.get("credits")
    if isinstance(credits,dict):
        for field,key,label in (("hasCredits","workspace-has-credits","Pracovný priestor má kredity"),
                                ("unlimited","workspace-unlimited","Neobmedzené kredity pracovného priestoru")):
            if type(credits.get(field)) is bool:facts.append(_fact(key,label,credits[field]))
        balance=_credits(credits.get("balance"))
        if credits.get("hasCredits") is True and credits.get("unlimited") is False and balance is not None:
            facts.append(dict(_fact("workspace-balance","Kredity pracovného priestoru · zostatok",balance),unit="credits"))
    resets,details,cutoff=_resets(data.get("rateLimitResetCredits"),salt,stamp,v3)
    individual=row.get("individualLimit")
    # These are service-member spend controls, never per-agent usage.
    if not v3 and isinstance(individual,dict) and individual.get("unit","credits")=="credits":
        reset=_epoch(individual.get("resetsAt"))
        if reset and reset>stamp:
            for field,key,label in (("used","member-credits-used","Člen · vyčerpané mesačné kredity"),
                                    ("limit","member-credit-limit","Člen · mesačný strop kreditov")):
                num=_credits(individual.get(field))
                if num is not None:
                    facts.append(dict(_fact(key,label,num),unit="credits"))
                    cutoff=min(cutoff or reset,reset)
    if resets:context["resets"]=resets
    if facts or details:context["facts"]=facts+details
    return context,cutoff

def _token_activity(reply):
    """Two account-wide aggregates only. Discard history, streaks and unrecognized fields."""
    summary=reply.get("summary") if isinstance(reply,dict) else None
    if not isinstance(summary,dict):return []
    facts=[]
    for field,key,label in (("lifetimeTokens","account-lifetime-tokens","Účet · celkový počet tokenov"),
                            ("peakDailyTokens","account-peak-daily-tokens","Účet · najvyšší denný počet tokenov")):
        amount=_int(summary.get(field),0,2**53-1)
        if amount is not None:facts.append(dict(_fact(key,label,amount),unit="tokens"))
    return facts

def _registration_account(binding, email):
    """Owner-visible label from the pinned native account, scoped to this local registration."""
    if not isinstance(email, str) or not 1 <= len(email) <= 128 or not email.isprintable():
        return None
    if email != email.strip() or email.count("@") != 1 or not all(email.split("@")):
        return None
    # The local connection UUID namespaces the local account row. No provider PII
    # enters the ID, and refreshing the same registration leaves the ID stable.
    ref = uuid5(UUID(binding.connection), f"codex-registration/{binding.owner}/{binding.account}")
    return {"id": str(ref), "label": email}


def selected_sample(profiles, *, owner, connection, resolve_active, extended=False, v3=False,
                    account_usage=False, owner_registration=False, expected_binding=None):
    """Capture one observation for the authenticated controller's selected binding.

    The optional v3 display identity is for the owner view alone. The collector
    keeps it out of the evidence callback and rechecks the binding before display.
    """
    empty={"status":"unavailable","reason":"ambiguous_profile","binding":None,"observed_at":None,"windows":[]}
    if type(owner) is not int or owner<1 or type(connection) is not str:return empty
    try:
        if str(UUID(connection))!=connection or not UUID(connection).int:return empty
        binding=resolve_active(owner,connection)
        if type(binding) is not c.Binding or binding.owner!=owner or binding.connection!=connection:return empty
        if expected_binding is not None and binding != expected_binding:
            return empty
        with profiles._profile(binding) as p:
            if p.state!="ready" or p._pin is None or not c.native._auth_file(p.root):return dict(empty,reason="not_connected")
            rpc=c.native._start_server(p.root,"chatgpt")
            try:
                account_plans=[]
                registration = None
                def same():
                    nonlocal registration
                    if v3 and owner_registration:
                        now, plan, email = p.rpc_account_identity(rpc)
                        account_plans.append(plan)
                        registration = _registration_account(binding, email)
                    elif extended:
                        now,plan=p.rpc_account_pin_and_plan(rpc)
                        account_plans.append(plan)
                    else:
                        now=p.rpc_account_pin(rpc)
                    return now is not None and hmac.compare_digest(now,p._pin)
                if not same():return empty
                data=rpc.send("account/rateLimits/read",{},2)
                stamp=int(time.time())
                if not isinstance(data,dict) or not same():return empty
                activity=[]
                if v3 and account_usage:
                    if resolve_active(owner,connection)!=binding:return empty
                    try: usage=rpc.send("account/usage/read",{},2)
                    except (RuntimeError,TimeoutError,OSError): usage=None
                    if not same():return empty
                    activity=_token_activity(usage)
            finally:c.native._close_server(rpc)
            if resolve_active(owner,connection)!=binding:return empty
            # The opaque backend accountId is optional. When returned, remember only
            # a per-generation keyed tag to detect a switch. Never send it to the UI.
            issuer=data.get("accountId")
            old=getattr(p,"_limit_issuer_pin",None)
            if issuer is not None:
                if type(issuer) is not str or not 1<=len(issuer)<=256:return empty
                tag=hmac.digest(p._salt,b"rate-account\0"+issuer.encode(),"sha256")
                if old is not None and not hmac.compare_digest(tag,old):return empty
                p._limit_issuer_pin=tag
            elif old is not None:
                return empty
            windows=_windows(data,extended,v3)
            if extended:
                context,cutoff=_context(data,p._salt,stamp,account_plans,v3)
                if activity:context.setdefault("facts",[]).extend(activity)
                sample = {"status":"observed","binding":binding,"observed_at":stamp,"windows":windows,
                          "context":context,"context_cutoff":cutoff}
                if registration:
                    sample["registration_account"] = registration
                return sample
            return {"status":"observed" if windows else "unknown","reason":"not_reported","binding":binding,
                    "observed_at":int(time.time()) if windows else None,"windows":windows}
    except c.Unavailable:
        return dict(empty,reason="not_connected")
    except Exception:
        return dict(empty,reason="source_unavailable")

def _time(stamp):
    return datetime.fromtimestamp(stamp,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")

def collect_limits_v1(profiles, *, owner, connection, resolve_visible, resolve_active, record_if_current, fresh_seconds=120):
    """Existing v1 callback records the minimized list of window values."""
    return _collect_limits(profiles,1,owner=owner,connection=connection,resolve_visible=resolve_visible,
                           resolve_active=resolve_active,record_if_current=record_if_current,fresh_seconds=fresh_seconds)

def collect_limits_v2(profiles, *, owner, connection, resolve_visible, resolve_active, record_if_current, fresh_seconds=120):
    """One read per selected connection. record_if_current(binding, stamp, observation)
    atomically stores a minimized dict with windows, context and context_cutoff and
    returns an evidence UUID. Select one version per refresh to avoid double reads.
    """
    return _collect_limits(profiles,2,owner=owner,connection=connection,resolve_visible=resolve_visible,
                           resolve_active=resolve_active,record_if_current=record_if_current,fresh_seconds=fresh_seconds)

def collect_limits_v3(profiles, *, owner, connection, resolve_visible, resolve_active, record_if_current, fresh_seconds=120):
    """Opt-in v3 for a consumer that supports structured reset details and capacity."""
    return _collect_limits(profiles,3,owner=owner,connection=connection,resolve_visible=resolve_visible,
                           resolve_active=resolve_active,record_if_current=record_if_current,fresh_seconds=fresh_seconds)

def collect_private_limits_v3(profiles, *, owner, connection, expected_generation, resolve_visible,
                              resolve_active, record_if_current, fresh_seconds=120):
    """Return one owner-only measurement or None for a stale or unavailable selection.

    The private controller supplies the authenticated owner, authorized selection and
    resolvers. On success compare connection_id and generation with the still-selected
    registration before display. Only provider_limits is the v3 card payload.
    """
    if type(expected_generation) is not str:
        return None
    try:
        generation = UUID(expected_generation)
    except ValueError:
        return None
    if not generation.int or str(generation) != expected_generation:
        return None
    return _collect_limits(profiles, 3, owner=owner, connection=connection,
                           resolve_visible=resolve_visible, resolve_active=resolve_active,
                           record_if_current=record_if_current, fresh_seconds=fresh_seconds,
                           expected_generation=expected_generation)

def collect_limits_v3_with_account_usage(profiles, *, owner, connection, resolve_visible,
                                       resolve_usage_grant, record_if_usage_granted, fresh_seconds=120):
    """Explicit opt-in. The resolver returns the complete currently authorized binding for account activity.
    The receipt callback must atomically recheck that grant AND binding before storing permitted fields.
    The ordinary refresh paths never request account activity. No alternate profile or administrative API.
    """
    return _collect_limits(profiles,3,owner=owner,connection=connection,resolve_visible=resolve_visible,
                           resolve_active=resolve_usage_grant,record_if_current=record_if_usage_granted,
                           fresh_seconds=fresh_seconds,account_usage=True)

def _collect_limits(profiles, version, *, owner, connection, resolve_visible, resolve_active,
                    record_if_current, fresh_seconds=120, account_usage=False, expected_generation=None):
    """Emit the negotiated snapshot format for one visible local connection.
    Resolve callbacks belong to the authenticated controller. record_if_current
    atomically compares the complete active binding/generation and records this
    minimized observation in this instance. It returns a local evidence UUID.
    Do not cache this result across owners, revoked bindings or substitutions.
    """
    private = expected_generation is not None
    nothing = None if private else {"version":version,"services":[]}
    if type(owner) is not int or owner<1 or type(connection) is not str:return nothing
    try:
        if str(UUID(connection))!=connection or not UUID(connection).int:return nothing
        visible=resolve_visible(owner,connection)
    except Exception:return nothing
    if type(visible) is not c.Binding or (visible.owner,visible.connection)!=(owner,connection):return nothing
    if private and visible.generation != expected_generation:
        return None
    def emit(windows,state="unknown",context=None):
        service={"provider_id":"codex","connection_id":connection,
                "connection_label":"Codex "+connection[-8:],"service_id":"codex","service_label":"OpenAI Codex",
                "access_mode":"subscription","windows":windows}
        if version>=2:
            service["connection_state"]=state
            if context:service["context"]=context
        return {"version":version,"services":[service]}
    def unknown(reason,status="unknown"):
        if private:
            return None
        if version>=2:return emit([],"disconnected" if reason=="not_connected" else "unknown")
        return emit([{"window_id":"service","label":"OpenAI Codex","status":status,"reason":reason}])
    s=selected_sample(profiles,owner=owner,connection=connection,resolve_active=resolve_active,extended=version>=2,
                      v3=version==3,account_usage=account_usage,owner_registration=version==3,
                      expected_binding=visible if private else None)
    try:
        if resolve_visible(owner,connection)!=visible:return nothing
        if s["binding"] is not None and s["binding"]!=visible:return unknown("ambiguous_profile")
        if s["status"]!="observed":
            r=s["reason"]
            return unknown(r,"unavailable" if r in ("not_connected","source_unavailable") else "unknown")
        sampled_binding = s["binding"]
        if private and sampled_binding != visible:
            return None
        if type(fresh_seconds) is not int or not 1<=fresh_seconds<=120:return unknown("source_unavailable","unavailable")
        stamp=s["observed_at"]
        if resolve_active(owner,connection)!=visible:return unknown("ambiguous_profile")
        values=s["windows"]
        evidence_data=values if version==1 else {key:s[key] for key in ("windows","context","context_cutoff")}
        evidence=record_if_current(sampled_binding if private else visible,stamp,deepcopy(evidence_data))
        if type(evidence) is not str or str(UUID(evidence))!=evidence or not UUID(evidence).int:return unknown("source_unavailable","unavailable")
        if resolve_visible(owner,connection)!=visible:return nothing
        if resolve_active(owner,connection)!=visible:return unknown("ambiguous_profile")
        deadline=stamp+fresh_seconds
        if version>=2 and time.time()>=deadline:return unknown("expired")
        windows=[]
        for v in values:
            key=v["bucket"]+":"+v["window"]
            label=({"primary":"Hlavné okno","secondary":"Vedľajšie okno","individual":"Osobný výdavkový limit","member-credits":"Člen · mesačné kredity"}[v["window"]]
                   +(" · "+str(v["window_minutes"])+" min" if v["window_minutes"] is not None else ""))
            if v["bucket"].startswith("bucket-"):label+=" · "+v["bucket"][7:15]
            if v["window"]=="member-credits":
                reset=v["reset_epoch_s"]
                if reset<=time.time():
                    windows.append({"window_id":key,"label":label,"status":"stale","reason":"expired"});continue
                used,cap=v["used_credits"],v["credit_limit"]
                w={"window_id":key,"label":label,"unit":"credits","resets_at":_time(reset),
                   "scope":{"kind":"connection","connection_id":connection,"evidence_ref":"codex-usage-"+evidence},
                   "measured_at":_time(stamp),"valid_until":_time(min(deadline,reset))}
                if used is None:w.update(status="capacity",value=cap)
                else:
                    w.update(status="measured",quantity="used",value=used)
                    if cap is not None:w["total"]=cap
                windows.append(w);continue
            percent=v.get("remaining_percent") if v["window"]=="individual" else v["used_percent"]
            if percent is None and not (version>=2 and v["reset_epoch_s"] is not None):
                windows.append({"window_id":key,"label":label,"status":"unknown","reason":"not_reported"});continue
            reset=v["reset_epoch_s"]
            if reset is not None and reset<=(time.time() if version>=2 else stamp):
                windows.append({"window_id":key,"label":label,"status":"stale","reason":"expired"});continue
            w={"window_id":key,"label":label,"status":"measured","quantity":"used","unit":"percent","value":percent,
               "scope":{"kind":"connection","connection_id":connection,"evidence_ref":"codex-usage-"+evidence},
               "measured_at":_time(stamp),"valid_until":_time(stamp+fresh_seconds)}
            if version>=2:
                if percent is None:
                    w["status"]="reset_only"
                    for key in ("quantity","unit","value"):del w[key]
                elif v["window"]=="individual":w["quantity"]="remaining"
                if reset is not None:w["valid_until"]=_time(min(deadline,reset))
            if reset is not None:w["resets_at"]=_time(reset)
            windows.append(w)
        if version>=2:
            ctx=s["context"]
            if version == 3 and "registration_account" in s:
                # Only the authorized card gets the display identity. It is not
                # part of the stored quota observation passed to record_if_current.
                ctx = dict(ctx, registration_account=s["registration_account"])
            end=min(deadline,s["context_cutoff"] or deadline)
            if ctx and time.time()<end:
                ctx=dict(ctx,connection_id=connection,evidence_ref="codex-usage-"+evidence,measured_at=_time(stamp),
                         valid_until=_time(end),source_label=("Codex · account/rateLimits/read + account/usage/read" if account_usage and any(f["id"] in ("account-lifetime-tokens","account-peak-daily-tokens") for f in ctx.get("facts",[])) else "Codex · account/rateLimits/read"))
            else:ctx=None
            snapshot = emit(windows,"connected",ctx)
            if private:
                if (resolve_visible(owner, connection) != sampled_binding or
                        resolve_active(owner, connection) != sampled_binding or time.time() >= deadline):
                    return None
                return {"connection_id": sampled_binding.connection, "generation": sampled_binding.generation,
                        "evidence_ref": "codex-usage-" + evidence, "provider_limits": snapshot}
            return snapshot
        return emit(windows)
    except Exception:return unknown("source_unavailable","unavailable")
