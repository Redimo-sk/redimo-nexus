#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the local owner role against a disposable, freshly initialized MariaDB."""
from pathlib import Path
import sys
import uuid
from unittest.mock import patch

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
    print("PASS official-application gate: catalogue preserved, no fallback, no dispatch or recorded attempts")


if __name__=="__main__":
    main()
