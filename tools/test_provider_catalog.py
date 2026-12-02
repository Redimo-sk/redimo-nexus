#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the local owner role against a disposable, freshly initialized MariaDB."""
import json
from pathlib import Path
import sys
import time
import uuid
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import api_adapter
from maria_owner import OwnerStore
from onboarding import Onboarding, BRIEF
from owner_setup import OwnerSetup


def main():
    owner = OwnerStore(sys.argv[1])
    service, setup = Onboarding(owner), OwnerSetup(owner)
    slots = owner.state()["l0_providers"]
    assert {row["provider_key"] for row in slots} == {"codex","claude","qwen","grok",*api_adapter.DIRECT_CHAT}
    assert [row["provider_key"] for row in slots if row["subscription_mode"]] == ["codex"]
    rev = setup.snapshot()["revision"]
    for step, value in (("managers",3),("nodes",1),("path","migration")):
        result = setup.change(dict(step=step,value=value,request_id=str(uuid.uuid4()),expected_revision=rev))
        rev = result["revision"]

    sent = []
    transport = {"status":200}
    class TLS:
        def __init__(self,host,timeout):
            self.host = host
        def request(self,method,path,body,headers):
            assert headers["Authorization"] == "Bearer fixture-only"
            self.method = method
            provider,base,limit_field = next((p,b,l) for p,(h,b,l) in api_adapter.DIRECT_CHAT.items() if h==self.host)
            if method == "GET":
                assert path==base+"/models" and body is None
            else:
                assert method == "POST" and path==base+"/chat/completions"
                payload = json.loads(body)
                assert payload=={"model":"fixture","messages":[{"role":"user","content":BRIEF}],limit_field:2048}
                sent.append(provider)
        def getresponse(self):
            return self
        @property
        def status(self):
            return transport["status"]
        def read(self,limit):
            model={"object":"list","data":[{"id":"fixture","owned_by":"synthetic"}]}
            reply={"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"Syntetická odpoveď."}}]}
            return json.dumps(model if self.method=="GET" else reply).encode()
        def close(self):
            pass

    with patch.object(api_adapter.http.client,"HTTPSConnection",TLS):
        for provider in api_adapter.DIRECT_CHAT:
            connect=dict(action="connect",provider=provider,mode="api",api_consent=True,credential="fixture-only",model="fixture")
            for bad in (dict(connect,mode="subscription"),dict(connect,api_consent=False),dict(connect,provider="google"),
                        dict(connect,provider="arbitrary-proxy"),dict(connect,model="google/gemma-3"),
                        dict(connect,model="absent-model")):
                try: service.invoke(bad)
                except (ValueError,api_adapter.ProviderError): pass
                else: raise AssertionError("invalid connection accepted")
            assert service.invoke(connect)["ready"]
            assert setup.snapshot()["provider_states"][provider]=="ready"
            rid=str(uuid.uuid4())
            task=dict(action="assign",provider=provider,mode="api",send_brief=True,request_id=rid)
            assert service.invoke(task)==service.invoke(task)=={"request_id":rid}
            for _ in range(100):
                row=next(a for a in service.status()["attempts"] if a["request_id"]==rid)
                if row["status"]=="answered": break
                time.sleep(.025)
            assert row["reply"]=="Syntetická odpoveď." and row["mode"]=="api"
            for status in (302,401):
                transport["status"]=status
                try: service.invoke(connect)
                except api_adapter.ProviderError: pass
                else: raise AssertionError("redirect or rejected credential accepted")
                assert not service.invoke(dict(action="status",provider=provider))["ready"]
            transport["status"]=200
    assert sent==list(api_adapter.DIRECT_CHAT)
    print("PASS",len(slots),"slots;",len(sent),"distinct authenticated catalogues + explicit plans; no network, redirect or duplicate delivery")


if __name__=="__main__":
    main()
