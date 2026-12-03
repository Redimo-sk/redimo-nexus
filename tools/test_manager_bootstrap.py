#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Historical database outside the runner: the handbook units added by hand to an installation registered before
they existed. The runner does not support this path. That register predates the grant that lets the service read
it, so the schema gate reports 'unverifiable' and the service refuses to read or write; the runner's view (missing
handbook units) is checked by the calling script. Use the owner role on a disposable DB."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from maria_owner import OwnerStore, SchemaNotVerified
from onboarding import Onboarding

def refused(action):
    try:
        action()
    except SchemaNotVerified as err:
        assert err.state["state"]=="unverifiable", err.state
        assert err.state["reasons"], err.state
        return err.state
    raise AssertionError("schema gate left the historical database open")

if __name__=="__main__":
    store=OwnerStore(sys.argv[1])
    state=store.schema_status()
    assert state["state"]=="unverifiable" and state["reasons"], state
    def read():
        Onboarding(store).status()
    def write():
        with store.cursor() as cur:
            cur.execute("UPDATE owner_migration_attempt SET reply='CHANGED' WHERE request_id=%s",(sys.argv[2],))
    refused(read)
    refused(write)
    print("PASS schema gate closes reads and writes on a hand-upgraded historical database (%d reasons)"
          % len(state["reasons"]))
