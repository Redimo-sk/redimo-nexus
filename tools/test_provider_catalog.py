#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the local owner role against a disposable, freshly initialized MariaDB."""
from contextlib import ExitStack
from pathlib import Path
import sys
import uuid
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from maria_owner import OwnerStore
from onboarding import Onboarding
from owner_setup import OwnerSetup


def main():
    owner = OwnerStore(sys.argv[1])
    service, setup = Onboarding(owner), OwnerSetup(owner)
    with patch("codex_adapter.available",return_value=False), patch("claude_native.available",return_value=False):
        slots = owner.state()["l0_providers"]
        assert {slot["provider_key"] for slot in slots} == {
            "codex","claude","qwen","grok","meta","mistral","deepseek","kimi","groq","cerebras"}
        for slot in slots:
            if slot["app_installed"]:
                # An optional official application can be installed on a developer machine.
                continue
            assert not slot["modes"]
            name = slot["provider_key"]
            assert not service.invoke({"provider":name,"action":"status"})["ready"]
            for mode in ("api","subscription"):
                for action in ("assign","connect","login","disconnect"):
                    request = dict(provider=name,mode=mode,action=action,api_consent=True,send_brief=True,
                                   request_id=str(uuid.uuid4()),credential="fixture",model="fixture")
                    try:
                        service.invoke(request)
                    except ValueError as exc:
                        assert str(exc) == "official_application_unavailable"
                    else:
                        raise AssertionError((name,mode,action))
        assert not service.status()["attempts"]
        assert not setup.snapshot()["ready_providers"]
    # The complete published methods remain visible even before an app is installed.
    for slot in slots:
        current=service.invoke({"provider":slot["provider_key"],"action":"access"})
        assert current["access"]==slot["access"]
        methods=current["access"]["methods"]
        assert methods and len({m["id"] for m in methods})==len(methods)
        assert all(m["label_sk"] and m["guide_sk"] and urlsplit(m["guide_url"]).scheme=="https" for m in methods)
    with patch('provider_prepare.request_install',return_value='pending') as install, patch('qwen_native.available',return_value=False):
        for consent in (None,False,1,'yes'):
            try:
                service.invoke({"provider":"qwen","action":"prepare","install_consent":consent})
            except ValueError:
                pass
            else:
                raise AssertionError('Accepted an unconfirmed installation')
        assert not install.called
        assert service.invoke({"provider":"qwen","action":"prepare","install_consent":True})["prepare_state"]=="pending"
        install.assert_called_once_with("qwen")

    # Two Kimi membership methods share a billing type but never share account state.
    with ExitStack() as stack:
        stack.enter_context(patch('kimi_native.available',return_value=True))
        stack.enter_context(patch('kimi_native.ready',return_value=True))
        connect=stack.enter_context(patch('kimi_native.connect'))
        login=stack.enter_context(patch('kimi_native.begin',return_value={"code":"fixture"}))
        for mode,method in [('api','moonshot_api'),('subscription','kimi_membership_key')]:
            data=dict(action='connect',provider='kimi',mode=mode,access_method=method,
                      api_consent=True,credential='synthetic',model='fixture')
            assert service.invoke(data)['ready']
            connect.assert_called_with('synthetic','fixture',method)
        assert service.invoke(dict(provider='kimi',action='login',mode='subscription',access_method='kimi_device'))=={'code':'fixture'}
        login.assert_called_once()
        for data in [dict(action='login',mode='subscription'),dict(action='connect',mode='subscription',
                access_method='moonshot_api',api_consent=True),dict(action='login',mode='api',access_method='moonshot_api')]:
            try:
                service.invoke(dict(provider='kimi',**data))
            except ValueError:
                pass
            else:
                raise AssertionError('Ambiguous or cross-account request was accepted')
        assert connect.call_count==2 and login.call_count==1
    assert not service.status()['attempts']
    print("PASS official-application gate: catalogue preserved, no fallback, no dispatch or recorded attempts")


if __name__=="__main__":
    main()
