#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check old history after an additive upgrade. Use the owner role on a disposable DB."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from maria_owner import OwnerStore
from onboarding import Onboarding, BRIEF

if __name__=="__main__":
    store=OwnerStore(sys.argv[1])
    preview=Onboarding(store).status()
    legacy=next(row for row in preview["attempts"] if row["request_id"]==sys.argv[2])
    assert legacy["brief"]==BRIEF and legacy["reply"]=="ORIGINAL_REPLY"
    assert preview["brief"]!=BRIEF and preview["brief"].endswith(BRIEF)
    assert "SYNTHETIC_PRIVATE_" not in preview["brief"]
    print("PASS original historical brief and answer preserved across upgrade")
