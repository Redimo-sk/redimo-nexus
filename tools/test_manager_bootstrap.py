#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Historical database outside the runner: units added by hand to an installation whose register came from an
older manifest. The runner does not support this path, so the service must refuse to read or write it
(the schema gate reports 'incompatible'). Use the owner role on a disposable DB."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from maria_owner import OwnerStore, SchemaNotVerified
from onboarding import Onboarding

def refused(action):
    try:
        action()
    except SchemaNotVerified as err:
        assert err.state["state"]=="incompatible", err.state
        assert err.state["reasons"], err.state
        return err.state
    raise AssertionError("schema gate left the historical database open")

if __name__=="__main__":
    store=OwnerStore(sys.argv[1])
    state=store.schema_status()
    assert state["state"]=="incompatible" and state["reasons"], state
    def read():
        Onboarding(store).status()
    def write():
        with store.cursor() as cur:
            cur.execute("UPDATE owner_migration_attempt SET reply='CHANGED' WHERE request_id=%s",(sys.argv[2],))
    refused(read)
    refused(write)
    print("PASS schema gate closes reads and writes on a hand-upgraded historical database (%d reasons)"
          % len(state["reasons"]))
