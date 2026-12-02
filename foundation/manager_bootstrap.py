# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Only this release's public DB seed can enter an external preview."""
import hashlib
from owner_setup import SetupConflict

REVISION=1
DIGEST="0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa"

def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def is_public_brief(text):
    return isinstance(text,str) and digest(text)==DIGEST

def read(cur):
    cur.execute("SELECT guide,migration_task,brief_sha256 FROM owner_public_handbook WHERE revision=%s",(REVISION,))
    row=cur.fetchone()
    if row:
        text=row["guide"]+"\n\n"+row["migration_task"]
        if row["brief_sha256"]==DIGEST and is_public_brief(text):
            return {"revision":REVISION,"guide":row["guide"],"brief":text,"digest":DIGEST}
    raise SetupConflict("public_handbook_unverified")
