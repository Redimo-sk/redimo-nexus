# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Anonymized protocol fixture with no filesystem profile, provider account, network or credentials."""
from dataclasses import replace
import json
from pathlib import Path
import sys
from threading import RLock
import time
from unittest.mock import patch
from uuid import UUID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import codex_limits as m

def main():
    key=lambda n:str(UUID(int=n))
    def binding(n):return m.c.Binding(key(n),key(n+10),1,n,"subscription","chatgpt_device")
    a,b=binding(1),binding(2)
    stale = replace(a, generation=key(92))
    grants={a.connection:a,b.connection:b};visible=dict(grants)
    registry=lambda _,cid:visible.get(cid)
    grant=lambda _,cid:grants.get(cid)
    calls=[];receipts=[];mode=[None]
    labels = {a: "fixture-a@example.invalid", b: "fixture-b@example.invalid"}
    class Rpc:
        def __init__(self,k):self.k=k;self.sampled=False;self.quota_read=False
        def send(self,op,args,timeout):
            calls.append(op)
            if op == "account/read":
                assert args == {"refreshToken": False}
                changed = ((mode[0] == "switch" and self.sampled) or
                           (mode[0] == "switch_after_quota" and self.quota_read))
                email = labels[b] if changed else labels[self.k]
                return {"account":{"type":"chatgpt","email":email,"planType":"plus"}}
            if op=="account/rateLimits/read":
                self.quota_read = True
                if mode[0] == "replace_during_native_read":
                    grants[a.connection] = visible[a.connection] = stale
                if mode[0] == "reset_projection":
                    now = int(time.time())
                    return {
                        "accountId": "fixture-" + self.k.connection,
                        "rateLimitsByLimitId": {"codex": {"primary": {
                            "usedPercent": 0, "windowDurationMins": 300, "resetsAt": now + 240}}},
                        "rateLimitResetCredits": {
                            "availableCount": 1 if self.k == a else 0,
                            "credits": [{"id": "synthetic-reset", "resetType": "codexRateLimits",
                                         "status": "available", "grantedAt": now - 60,
                                         "expiresAt": now + 180}] if self.k == a else []},
                        "nextChargeAt": now + 999, "price": 20, "currency": "USD",
                    }
                return {"accountId":"fixture-"+self.k.connection}
            assert op=="account/usage/read" and args=={}
            self.sampled=True
            if mode[0]=="withdraw":grants.pop(self.k.connection,None)
            if mode[0]=="unavailable":raise RuntimeError("fixture")
            return {"summary":{"lifetimeTokens":0 if self.k==a else 1250,
                               "peakDailyTokens":None if self.k==a else 75,
                               "currentStreakDays":10}, "dailyUsageBuckets":[{"startDate":"2026-12-01","tokens":70}],
                    "notExported":"synthetic-private-marker"}
    class Profile(m.c._Profile):
        def __init__(self, k):
            self.root = k
            self.binding = k
            self.lock = RLock()
            self.state = "ready"
            self._salt = b"nonpersonal-fixture"
            self._pin = self.rpc_account_pin(Rpc(k))
    profiles = m.c.SelectedAccounts()
    with patch.object(m.c, "_Profile", Profile):
        for k in (a, b):
            profiles.enroll(k)
    calls.clear()
    def save(k,t,fields):
        if grants.get(k.connection)!=k or mode[0]=="no_receipt":return None
        receipts.append(fields);return key(100+k.account)
    def get(k):
        return m.collect_limits_v3_with_account_usage(profiles,owner=1,connection=k.connection,resolve_visible=registry,
                                                      resolve_usage_grant=grant,record_if_usage_granted=save)
    def facts(result):
        return {f["id"]:f["value"] for f in result["services"][0].get("context",{}).get("facts",[])}
    with patch.object(m.c.native,"_auth_file",return_value=True),patch.object(m.c.native,"_start_server",side_effect=lambda k,_:Rpc(k)),patch.object(m.c.native,"_close_server"):
        def collect(k, version=m.collect_limits_v3, **overrides):
            options = dict(owner=1, connection=k.connection, resolve_visible=registry,
                           resolve_active=grant, record_if_current=save)
            return version(profiles, **dict(options, **overrides))
        def registration(result):
            return result["services"][0].get("context", {}).get("registration_account")
        assert registration(collect(a, m.collect_limits_v2)) is None
        first = registration(collect(a))
        assert calls == ["account/read", "account/rateLimits/read", "account/read"] * 2
        legacy = collect(a, m.collect_limits_v1)
        assert legacy["version"] == 1 and set(legacy) == {"version", "services"}
        assert "generation" not in legacy["services"][0] and "context" not in legacy["services"][0]
        second = registration(collect(b))
        assert first["label"] == labels[a] and second["label"] == labels[b]
        assert UUID(first["id"]) != UUID(second["id"])
        assert first["id"] != a.connection and second["id"] != b.connection
        assert registration(collect(a)) == first
        assert registration(collect(b)) == second
        assert collect(a, owner=7)["services"] == []
        assert registration(collect(a, resolve_visible=lambda *_: stale)) is None
        def reassign_while_recording(*_):
            grants[a.connection] = stale
            return key(101)
        assert registration(collect(a, record_if_current=reassign_while_recording)) is None
        grants[a.connection] = a

        def private(k, **overrides):
            options = {"expected_generation": k.generation, **overrides}
            return collect(k, m.collect_private_limits_v3, **options)

        for k in (a, b):
            # Visible and sampled bindings compare equal but are distinct objects.
            # The evidence transaction must receive the one used by the native read.
            def save_sample(sampled, stamp, fields):
                assert sampled is k
                return save(sampled, stamp, fields)
            result = private(k, resolve_visible=lambda *_: replace(k), record_if_current=save_sample)
            assert set(result) == {"connection_id", "generation", "evidence_ref", "provider_limits"}
            assert (result["connection_id"], result["generation"]) == (k.connection, k.generation)
            snapshot = result["provider_limits"]
            service = snapshot["services"][0]
            assert snapshot["version"] == 3 and service["connection_id"] == k.connection
            assert registration(snapshot)["label"] == labels[k]
            assert service["context"]["evidence_ref"] == result["evidence_ref"]
            assert "generation" not in service and "generation" not in service["context"]
        before = len(calls)
        for bad in (None, 1, "", key(0), stale.generation, b.generation):
            assert private(a, expected_generation=bad) is None
        assert private(a, owner=7) is None
        assert private(a, resolve_active=lambda *_: stale) is None
        assert private(stale, resolve_visible=lambda *_: stale, resolve_active=lambda *_: stale) is None
        assert len(calls) == before
        mode[0] = "replace_during_native_read"
        receipt_count = len(receipts)
        assert private(a) is None and len(receipts) == receipt_count
        mode[0] = None
        grants[a.connection] = visible[a.connection] = a
        assert private(a, record_if_current=reassign_while_recording) is None
        grants[a.connection] = a
        assert private(a, record_if_current=lambda *_: None) is None
        assert private(b)["generation"] == b.generation

        # R385: the newly active generation is itself a readable profile.
        replacement_profiles = m.c.SelectedAccounts()
        labels[stale] = "replacement@example.invalid"
        with patch.object(m.c, "_Profile", Profile):
            replacement_profiles.enroll(stale)
        before = len(calls), len(receipts)
        replaced = m.collect_private_limits_v3(
            replacement_profiles, owner=a.owner, connection=a.connection, expected_generation=a.generation,
            resolve_visible=registry, resolve_active=lambda *_: stale, record_if_current=save)
        assert replaced is None and (len(calls), len(receipts)) == before, "R385 replacement read before selection check"

        def verify_after_receipt(change, failure):
            written = False
            checks_after_write = 0
            clock = [1_900_000_000]

            def save_then_check(binding, stamp, fields):
                nonlocal written
                evidence = save(binding, stamp, fields)
                assert evidence
                written = True
                return evidence

            def current(owner, connection):
                nonlocal checks_after_write
                if written:
                    checks_after_write += 1
                    if checks_after_write == 2:
                        return change(connection, clock)
                return grant(owner, connection)

            receipt_count = len(receipts)
            with patch.object(m.time, "time", side_effect=lambda: clock[0]):
                result = private(a, resolve_active=current, record_if_current=save_then_check, fresh_seconds=10)
            assert written and len(receipts) == receipt_count + 1
            assert result is None and checks_after_write == 2, failure

        def replace_after_receipt(connection, clock):
            grants[connection] = stale
            return stale

        def expire_after_receipt(connection, clock):
            clock[0] += 10
            return grants[connection]

        verify_after_receipt(replace_after_receipt, "R385 replacement leaked after evidence write")
        grants[a.connection] = a
        verify_after_receipt(expire_after_receipt, "R385 expired observation leaked after evidence write")

        mode[0] = "reset_projection"
        with patch.object(m.time, "time", return_value=1_900_000_000):
            left, right = (private(k)["provider_limits"]["services"][0] for k in (a, b))
            # Exercise the actual authorized callback used by the private owner view.
            import owner_limit_cards as cards
            from types import SimpleNamespace
            link = SimpleNamespace(profiles=profiles, owner=1, profile_generation=a.generation,
                                   resolve_visible=registry, resolve_active=grant, record_if_current=save)
            selection = cards.Selection(1001, 1, 'codex', a.connection, 77, 1, 'demo', 'subscription', 'chatgpt_device')
            bound, entries = cards.codex_private(lambda selected:link)(selection)
            assert bound == selection and entries[0]['context']['resets']['available'] == 1
            changed = iter((link,None))
            assert cards.codex_private(lambda selected:next(changed))(selection) == (selection, [])
        assert left["windows"][0]["resets_at"] == m._time(1_900_000_240)
        assert left["context"]["resets"]["available"] == 1
        assert left["context"]["resets"]["entries"][0]["expires_at"] == m._time(1_900_000_180)
        assert right["context"]["resets"] == {"available": 0, "entries": []}
        for service in (left, right):
            context = service["context"]
            assert context["plan"] == {"name": "plus"}
            assert not any(f["id"].startswith("nexus.billing.") for f in context.get("facts", ()))
        mode[0] = None

        mode[0] = "switch_after_quota"
        assert registration(collect(a)) is None
        assert private(a) is None
        mode[0] = None
        source_label = labels[a]
        labels[a] = None
        assert registration(collect(a)) is None
        labels[a] = source_label
        for invalid in ("", "a@invalid\nextra", "a"*130+"@invalid", "local agent"):
            assert m._registration_account(a, invalid) is None
        sa,sb=get(a),get(b)
        assert facts(sa)=={"account-lifetime-tokens":0}
        assert facts(sb)=={"account-lifetime-tokens":1250,"account-peak-daily-tokens":75}
        assert sa["services"][0]["context"]["evidence_ref"]!=sb["services"][0]["context"]["evidence_ref"]
        assert all("account/usage/read" in s["services"][0]["context"]["source_label"] for s in (sa,sb))
        for flag in ("switch","no_receipt","unavailable","withdraw"):
            mode[0]=flag
            result = get(a)
            assert not facts(result)
            if flag != "unavailable":
                assert registration(result) is None
        mode[0]=None;before=len(calls);assert not facts(get(a)) and len(calls)==before
        assert facts(get(b))==facts(sb)
        for val in (None,False,-1,2**53,"17",1.3):
            assert not m._token_activity({"summary":{"lifetimeTokens":val}})
        assert all(f not in json.dumps(receipts) for f in ("dailyUsageBuckets","currentStreakDays","synthetic-private-marker"))
        assert all(label not in json.dumps(receipts) for label in labels.values())
        print(json.dumps({"version":3,"services":[sa["services"][0],sb["services"][0]]},ensure_ascii=False))

if __name__=="__main__":main()
